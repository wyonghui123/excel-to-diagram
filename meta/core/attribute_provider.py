# -*- coding: utf-8 -*-
"""扩展属性唯一读取入口（spec 2026-11-09 FR-006 / FR-007 / FR-009 / FR-011）。

调用方（规则表达式、trace、可配置变量清单）只通过本模块读取扩展属性，
禁止各自拼 SQL。职责：

- 对象 → 值表映射（item / party / batch），兼容两套物理表形状：
  * item_attribute_values：无 tenant_id，有 attr_code / 可空 attribute_id / org_id
  * party/batch_attribute_values：有 tenant_id / attribute_id / seq，无 attr_code
- 定义按「平台层 + 本租户层、租户优先」合并，只认 active；
  revision 作为 definition_version 供 trace 回放。
- 缺失 / 停用统一返回 ``source='missing'``，**不抛异常**，表达式按 None 参与比较。
- 进程级 TTL 缓存 + 显式失效 ``AttributeProvider.invalidate``：
  AttributeValueService 写入完成、定义停用 / 提升后必须调用。
- 请求级 memo：单次 ``resolve`` 内对同一 (对象, 编码) 只查一次库。

口径说明：平台无通用 app 上下文，缓存键保留 ``app_id`` 占位（默认空串），
由调用方按需传入；租户缺省取 ``current_tenant_id()``（无请求上下文时为默认
租户 1），显式传入仍优先（平台运维可用 ``tenant_scope(0)``）。
"""

import copy
import logging
import re
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from typing import Any, Dict, Iterable, List, Optional, Tuple
from meta.core.coercion import as_int
from meta.core.attribute_origin import effective_origin, row_layer_rank
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition

logger = logging.getLogger(__name__)

SOURCE_VALUE = 'value'
SOURCE_DEFAULT = 'default'      # P1 预留：默认值来源，当前不产生
SOURCE_MISSING = 'missing'

STATUS_ACTIVE = 'active'
STATUS_MISSING = 'missing'

#: 值列（一行只有一列非空，见 attribute_value_service.VALUE_COLUMNS）
VALUE_COLUMNS = (
    'value_text', 'value_number', 'value_boolean',
    'value_date', 'value_datetime',
)

#: 对象 → 值表 / 归属列（与 AttributeValueService 子类同源）
VALUE_TABLES: Dict[str, Dict[str, str]] = {
    'item': {'table': 'item_attribute_values', 'owner': 'item_id'},
    'party': {'table': 'party_attribute_values', 'owner': 'party_id'},
    'batch': {'table': 'batch_attribute_values', 'owner': 'batch_id'},
}

DEFAULT_TTL_SECONDS = 60.0
_MAX_CACHE_ENTRIES = 512

#: key = (ds_token, app_id, tenant_id, object_type, ids, codes, org_id)
_CACHE: 'OrderedDict[Tuple, Tuple[float, Dict[str, Any]]]' = OrderedDict()
_CACHE_LOCK = threading.Lock()
#: (ds_token, table) → 列名集合；表结构不随运行期变化，长 TTL 即可
_COLUMNS_CACHE: Dict[Tuple[str, str], Tuple[float, frozenset]] = {}

#: 数据源 → 稳定缓存令牌：用弱引用映射避免 id() 复用导致跨数据源串缓存
_DS_TOKENS: 'weakref.WeakKeyDictionary[Any, str]' = weakref.WeakKeyDictionary()
_DS_TOKENS_LOCK = threading.Lock()


def _ds_token(ds: Any) -> str:
    try:
        with _DS_TOKENS_LOCK:
            token = _DS_TOKENS.get(ds)
            if token is None:
                token = uuid.uuid4().hex
                _DS_TOKENS[ds] = token
            return token
    except TypeError:  # 不支持弱引用/哈希的数据源退回对象 id
        return 'id:%d' % id(ds)

#: promotion 落表后的物理列查询只接受安全标识符（防注入）
_SAFE_IDENTIFIER = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')


# ----------------------------------------------------------------------
# 缓存
# ----------------------------------------------------------------------
def _cache_get(key: Tuple) -> Optional[Dict[str, Any]]:
    now = time.time()
    with _CACHE_LOCK:
        item = _CACHE.get(key)
        if item is None:
            return None
        expires_at, value = item
        if expires_at <= now:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return value


def _cache_put(key: Tuple, value: Dict[str, Any]) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.time() + DEFAULT_TTL_SECONDS, value)
        _CACHE.move_to_end(key)
        while len(_CACHE) > _MAX_CACHE_ENTRIES:
            _CACHE.popitem(last=False)


def _as_int(value: Any, default: int = 0) -> int:
    return as_int(value, default=default)


def _value_of(row: Dict[str, Any]) -> Any:
    for column in VALUE_COLUMNS:
        if row.get(column) is not None:
            return row.get(column)
    return None


def _missing_entry(code: str, *, status: str = STATUS_MISSING,
                   definition: Optional[Dict[str, Any]] = None,
                   definition_id: Any = None) -> Dict[str, Any]:
    return {
        'code': code,
        'value': None,
        'source': SOURCE_MISSING,
        'status': status,
        'definition_id': definition.get('id') if definition else definition_id,
        'definition_version': (definition or {}).get('revision'),
    }


def _empty_entry(code: str,
                 definition: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """已求值但无值行：定义 active → missing；定义停用 → inactive。"""
    if definition is None:
        return _missing_entry(code)
    status = str(definition.get('status') or STATUS_ACTIVE)
    if status != STATUS_ACTIVE:
        return _missing_entry(code, status=status, definition=definition)
    return {
        'code': code,
        'value': None,
        'source': SOURCE_MISSING,
        'status': STATUS_ACTIVE,
        'definition_id': definition.get('id'),
        'definition_version': definition.get('revision'),
    }


class AttributeProvider:
    """扩展属性读取器；同一 data_source 建议复用实例。"""

    def __init__(self, data_source: Any, *, tenant_id: Optional[int] = None,
                 app_id: str = ''):
        from meta.core.tenant_context import current_tenant_id

        self.ds = data_source
        self.tenant_id = _as_int(
            current_tenant_id() if tenant_id is None else tenant_id)
        self.app_id = app_id or ''

    # ------------------------------------------------------------------
    # 读取
    # ------------------------------------------------------------------
    def resolve(self, object_type: str, object_ids: Iterable[Any],
                codes: Iterable[str], *, tenant_id: Optional[int] = None,
                app_id: Optional[str] = None,
                org_id: Optional[int] = None) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """批量读取扩展属性。

        Returns:
            ``{str(owner_id): {code: entry}}``；entry 固定含
            ``code/value/source/status/definition_id/definition_version``。
            未知对象、缺表、无定义一律返回 missing，不抛异常。
        """
        tenant = self.tenant_id if tenant_id is None else _as_int(tenant_id)
        app = self.app_id if app_id is None else (app_id or '')
        ids = tuple(dict.fromkeys(
            str(oid) for oid in object_ids if oid is not None))
        code_list = tuple(dict.fromkeys(
            str(code) for code in codes if code))
        empty = {
            oid: {code: _missing_entry(code) for code in code_list}
            for oid in ids
        }
        if not ids or not code_list:
            return empty
        if VALUE_TABLES.get(object_type) is None or self.ds is None:
            return empty

        key = (_ds_token(self.ds), app, tenant, object_type, ids, code_list, org_id)
        cached = _cache_get(key)
        if cached is not None:
            return copy.deepcopy(cached)

        try:
            computed = self._load(
                object_type, ids, code_list, tenant, org_id)
        except Exception as exc:  # 属性读取失败不得打断规则求值
            logger.warning('[attribute_provider] 读取失败 %s: %s',
                           object_type, exc)
            computed = empty
        _cache_put(key, computed)
        return copy.deepcopy(computed)

    def resolve_one(self, object_type: str, object_id: Any, code: str,
                    **kwargs) -> Dict[str, Any]:
        entry = self.resolve(object_type, [object_id], [code], **kwargs)
        return entry.get(str(object_id), {}).get(code) or _missing_entry(code)

    def available_variables(self, bo_id: str, *,
                            tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """可配置变量清单：对象级 scope + active + descriptive/analytic。

        返回项含 ``code/label/data_type/scope_level``（另附 attribute_id /
        tenant_id），供视图下拉与规则编辑器使用；缺表返回空清单。
        """
        tenant = self.tenant_id if tenant_id is None else _as_int(tenant_id)
        if self.ds is None:
            return []
        def_cols = self._table_columns('attribute_definitions')
        scope_cols = self._table_columns('attribute_scopes')
        extra_select = ''
        if 'origin' in def_cols:
            extra_select += ', d.origin AS definition_origin'
        if 'origin' in scope_cols:
            extra_select += ', s.origin AS scope_origin'
        sql = (
            'SELECT d.id AS attribute_id, d.code, d.name AS label, '
            'd.data_type, d.usage_class, d.tenant_id, s.scope_type'
            + extra_select + ' '
            'FROM attribute_scopes s '
            'JOIN attribute_definitions d ON d.id = s.attribute_id '
            "WHERE s.scope_type = 'object' AND s.scope_ref = ? "
            "AND s.status = 'active' AND d.status = 'active' "
            "AND d.usage_class IN ('descriptive', 'analytic') "
            'AND s.tenant_id IN (0, ?) AND d.tenant_id IN (0, ?) '
            'ORDER BY s.seq, d.code, d.tenant_id'
        )
        try:
            rows = self.ds.query(sql, [bo_id, tenant, tenant]) or []
        except Exception as exc:
            logger.warning('[attribute_provider] 变量清单读取失败 %s: %s',
                           bo_id, exc)
            return []

        # 同 code 按来源层级取优（platform < extension < tenant），同层不累加
        resolved: Dict[str, Dict[str, Any]] = {}
        resolved_rank: Dict[str, int] = {}
        for row in rows:
            code = str(row.get('code'))
            rank = row_layer_rank({
                'tenant_id': row.get('tenant_id'),
                'origin': row.get('scope_origin') or row.get('definition_origin'),
            })
            if code in resolved_rank and rank < resolved_rank[code]:
                continue
            resolved_rank[code] = rank
            resolved[code] = {
                'attribute_id': row.get('attribute_id'),
                'code': row.get('code'),
                'label': row.get('label'),
                'data_type': row.get('data_type'),
                'scope_level': row.get('scope_type') or 'object',
                'tenant_id': row.get('tenant_id'),
                'origin': effective_origin({
                    'tenant_id': row.get('tenant_id'),
                    'origin': row.get('definition_origin')
                              or row.get('scope_origin'),
                }),
            }
        return sorted(resolved.values(), key=lambda item: str(item['code']))

    # ------------------------------------------------------------------
    # 失效（写入 / 定义变更后调用）
    # ------------------------------------------------------------------
    @staticmethod
    def invalidate(object_type: Optional[str] = None,
                   object_ids: Optional[Iterable[Any]] = None,
                   codes: Optional[Iterable[str]] = None) -> int:
        """清除匹配的缓存条目；无参清空全部。返回清除条数。"""
        code_set = {str(code) for code in codes} if codes else None
        id_set = ({str(oid) for oid in object_ids}
                  if object_ids is not None else None)
        with _CACHE_LOCK:
            keys = [
                key for key in _CACHE
                if (object_type is None or key[3] == object_type)
                and (id_set is None or id_set & set(key[4]))
                and (code_set is None or code_set & set(key[5]))
            ]
            for key in keys:
                _CACHE.pop(key, None)
        return len(keys)

    # ------------------------------------------------------------------
    # 载入
    # ------------------------------------------------------------------
    def _load(self, object_type: str, ids: Tuple[str, ...],
              codes: Tuple[str, ...], tenant: int,
              org_id: Optional[int]) -> Dict[str, Dict[str, Dict[str, Any]]]:
        cfg = VALUE_TABLES[object_type]
        definitions = self._load_definitions(tenant, codes)
        columns = self._table_columns(cfg['table'])
        if not columns:
            return {oid: {code: _missing_entry(code) for code in codes}
                    for oid in ids}

        defs_by_code = {
            code: row for code, row in definitions.items()
            if (row.get('status') or STATUS_ACTIVE) == STATUS_ACTIVE
        }
        result = {
            oid: {code: _empty_entry(code, definitions.get(code))
                  for code in codes}
            for oid in ids
        }
        if not defs_by_code:
            return result

        rows = self._load_rows(
            cfg, columns, ids, tuple(defs_by_code), tenant, org_id)
        layer_ids = self._layer_definition_ids(
            tenant, tuple(defs_by_code), defs_by_code)
        chosen_priority: Dict[Tuple[str, str], int] = {}
        for row in rows:
            oid = str(row.get('owner_id'))
            code = str(row.get('code'))
            target = result.get(oid, {}).get(code)
            if target is None:
                continue
            definition = defs_by_code.get(code)
            priority: Optional[int] = None
            if row.get('attribute_id') is not None and definition is not None:
                allowed = [
                    _as_int(item, -2)
                    for item in layer_ids.get(code) or (definition.get('id'),)]
                row_aid = _as_int(row.get('attribute_id'), -1)
                if row_aid not in allowed:
                    continue
                priority = allowed.index(row_aid)
            prev_priority = chosen_priority.get((oid, code))
            if prev_priority is not None:
                if priority is None:
                    priority = prev_priority
                if priority >= prev_priority:
                    continue
            value = _value_of(row)
            if value is None:
                continue
            if priority is not None:
                chosen_priority[(oid, code)] = priority
            target.update({
                'value': value,
                'source': SOURCE_VALUE,
                'status': STATUS_ACTIVE,
                'definition_id': (definition or {}).get('id',
                                                        row.get('attribute_id')),
                'definition_version': (definition or {}).get('revision'),
            })
        self._load_promoted(object_type, ids, codes, result)
        return result

    def _load_promoted(self, object_type: str, ids: Tuple[str, ...],
                       codes: Tuple[str, ...],
                       result: Dict[str, Dict[str, Dict[str, Any]]]) -> None:
        """已 active 的 promotion：物理列成为唯一 owner（TBD-003 cutover）。

        切表后即使物理列为 NULL 也不再回落值表；未 active 的 promotion 不参与
        （verified 前 Provider 仍读值表）。
        """
        placeholders = ','.join('?' for _ in codes)
        try:
            rows = self.ds.query(
                'SELECT attribute_code, target_table, target_column '
                "FROM attribute_promotion WHERE object_type = ? "
                "AND status = 'active' AND attribute_code IN (%s)" % placeholders,
                [object_type] + list(codes)) or []
        except Exception:
            # promotion 表尚未创建时按未提升处理
            return
        if not rows:
            return

        id_marks = ','.join('?' for _ in ids)
        for promo in rows:
            code = str(promo.get('attribute_code'))
            table = str(promo.get('target_table') or '')
            column = str(promo.get('target_column') or '')
            if not (_SAFE_IDENTIFIER.match(table)
                    and _SAFE_IDENTIFIER.match(column)):
                logger.warning('[attribute_provider] promotion 标识符非法: %r.%r',
                               table, column)
                continue
            try:
                promoted_sql, promoted_params = apply_tenant_scope(
                    'SELECT id AS owner_id, %s AS value FROM %s '
                    'WHERE id IN (%s)' % (column, table, id_marks),
                    list(ids), table, data_source=self.ds)
                values = self.ds.query(promoted_sql, promoted_params) or []
            except Exception as exc:
                logger.warning('[attribute_provider] 已提升属性读取失败 %s.%s: %s',
                               table, column, exc)
                continue
            found = {str(row.get('owner_id')): row.get('value')
                     for row in values}
            for oid, code_map in result.items():
                entry = code_map.get(code)
                if entry is None:
                    continue
                value = found.get(oid)
                entry.update({
                    'value': value,
                    'source': SOURCE_VALUE if value is not None else SOURCE_MISSING,
                })

    def _layer_definition_ids(
            self, tenant: int, codes: Tuple[str, ...],
            defs_by_code: Dict[str, Dict[str, Any]]
            ) -> Dict[str, Tuple[int, ...]]:
        """同 code 可见 active 定义 id 的层优先级列表（生效定义 id 在前）。

        CD-6a：值行按历史层定义 id 写入时，读取按层优先级回退；写路径仍只写生效定义 id。
        """
        if not codes:
            return {}
        placeholders = ','.join('?' for _ in codes)
        def_cols = self._table_columns('attribute_definitions')
        extra_cols = [
            col for col in ('origin', 'source_package_code',
                            'source_package_version')
            if col in def_cols]
        extra = (', ' + ', '.join(extra_cols)) if extra_cols else ''
        sql = (
            'SELECT id, tenant_id, code, revision, status'
            + extra + ' '
            'FROM attribute_definitions '
            "WHERE code IN (%s) AND tenant_id IN (0, ?) AND status = 'active'"
            % placeholders
        )
        try:
            rows = self.ds.query(sql, list(codes) + [tenant]) or []
        except Exception as exc:
            logger.warning('[attribute_provider] 属性层定义读取失败: %s', exc)
            return {}
        grouped: Dict[str, list] = {}
        for row in rows:
            code = str(row.get('code'))
            grouped.setdefault(code, []).append(row)
        result: Dict[str, Tuple[int, ...]] = {}
        for code, code_rows in grouped.items():
            ordered = sorted(
                code_rows,
                key=lambda row: (
                    row_layer_rank(row), _as_int(row.get('id'))),
                reverse=True)
            ids = tuple(_as_int(row.get('id')) for row in ordered)
            effective = defs_by_code.get(code) or {}
            eff_id = _as_int(effective.get('id'), -2)
            if eff_id in ids:
                ids = (eff_id,) + tuple(item for item in ids if item != eff_id)
            result[code] = ids
        return result

    def _load_definitions(self, tenant: int,
                          codes: Tuple[str, ...]) -> Dict[str, Dict[str, Any]]:
        placeholders = ','.join('?' for _ in codes)
        def_cols = self._table_columns('attribute_definitions')
        extra_cols = [
            col for col in ('origin', 'source_package_code',
                            'source_package_version')
            if col in def_cols]
        extra = (', ' + ', '.join(extra_cols)) if extra_cols else ''
        sql = (
            'SELECT id, tenant_id, code, name, data_type, status, revision'
            + extra + ' '
            'FROM attribute_definitions '
            'WHERE code IN (%s) AND tenant_id IN (0, ?)' % placeholders
        )
        try:
            rows = self.ds.query(sql, list(codes) + [tenant]) or []
        except Exception as exc:
            logger.warning('[attribute_provider] 属性定义读取失败: %s', exc)
            return {}

        # 来源层级 platform(0) < extension(1) < tenant(2)；同层按 id 升序覆盖（后装优先）
        ordered = sorted(
            rows,
            key=lambda row: (
                row_layer_rank(row),
                _as_int(row.get('id')),
            ))
        return {str(row.get('code')): row for row in ordered}

    def _load_rows(self, cfg: Dict[str, str], columns: Iterable[str],
                   ids: Tuple[str, ...], codes: Tuple[str, ...],
                   tenant: int, org_id: Optional[int]) -> List[Dict[str, Any]]:
        table = cfg['table']
        owner = cfg['owner']
        columns = set(columns)
        id_marks = ','.join('?' for _ in ids)
        code_marks = ','.join('?' for _ in codes)
        select_values = ', '.join('v.%s' % column for column in VALUE_COLUMNS)

        if 'attr_code' in columns:
            # item 形状：无 tenant_id，编码在值行上
            v_clause, v_params = tenant_condition(
                table, self.ds, column_prefix='v.')
            clause_sql = (' AND ' + v_clause) if v_clause else ''
            if org_id is None:
                order = 'v.%s, (v.org_id IS NOT NULL), v.id' % owner
                params: List[Any] = list(ids) + list(codes) + list(v_params)
            else:
                order = ('v.%s, CASE WHEN v.org_id = ? THEN 0 '
                         'WHEN v.org_id IS NULL THEN 1 ELSE 2 END, v.id' % owner)
                # 占位符顺序：WHERE ids → WHERE codes → WHERE tenant → ORDER BY org
                params = list(ids) + list(codes) + list(v_params) + [org_id]
            sql = (
                'SELECT v.%s AS owner_id, v.attr_code AS code, v.attribute_id, '
                '%s FROM %s v '
                'WHERE v.%s IN (%s) AND v.attr_code IN (%s)%s '
                'ORDER BY %s' % (
                    owner, select_values, table, owner, id_marks, code_marks,
                    clause_sql, order)
            )
        else:
            # party/batch 形状：编码在定义上，值行带 tenant_id / seq
            sql = (
                'SELECT v.%s AS owner_id, d.code AS code, v.attribute_id, '
                '%s FROM %s v '
                'JOIN attribute_definitions d ON d.id = v.attribute_id '
                'WHERE v.%s IN (%s) AND d.code IN (%s) '
                "AND d.status = 'active' AND d.tenant_id IN (0, ?) "
                'AND v.tenant_id IN (0, ?) '
                'ORDER BY v.%s, d.code, v.seq, v.id' % (
                    owner, select_values, table, owner, id_marks, code_marks,
                    owner)
            )
            params = list(ids) + list(codes) + [tenant, tenant]

        return self.ds.query(sql, params) or []

    def _table_columns(self, table: str) -> frozenset:
        key = (_ds_token(self.ds), table)
        now = time.time()
        cached = _COLUMNS_CACHE.get(key)
        if cached is not None and cached[0] > now:
            return cached[1]
        try:
            rows = self.ds.query('PRAGMA table_info(%s)' % table) or []
        except Exception as exc:
            logger.warning('[attribute_provider] 表结构读取失败 %s: %s',
                           table, exc)
            return frozenset()
        columns = frozenset(
            str(row.get('name')) for row in rows if row.get('name'))
        _COLUMNS_CACHE[key] = (now + 300.0, columns)
        return columns


class AttributeProxy(dict):
    """表达式里的惰性属性代理（``attrs.code`` / ``attrs['code']``）。

    子类 dict 是为了复用 SafeExpressionEvaluator 的 ``value.get(attr)`` 分支；
    每次读取按需调用 Provider 并把访问记录交给 RuleContext（未引用的变量
    不进入 trace 快照）。
    """

    def __init__(self, provider: Optional[AttributeProvider],
                 object_type: str, owner_id: Any,
                 collector: Any = None, path_prefix: str = 'attrs'):
        super().__init__()
        self._provider = provider
        self._object_type = object_type
        self._owner_id = owner_id
        self._collector = collector
        self._path_prefix = path_prefix

    def _lookup(self, code: str) -> Dict[str, Any]:
        entry = None
        if self._provider is not None and self._owner_id is not None:
            entry = self._provider.resolve_one(
                self._object_type, self._owner_id, code)
        if entry is None:
            entry = _missing_entry(code)
        if self._collector is not None:
            path = '%s.%s' % (self._path_prefix, code)
            self._collector.record_attribute_access(path, entry)
        return entry

    def get(self, code: str, default: Any = None) -> Any:
        if not isinstance(code, str):
            return default
        value = self._lookup(code).get('value')
        return default if value is None else value

    def __getitem__(self, code: str) -> Any:
        if not isinstance(code, str):
            return None
        return self._lookup(code).get('value')
