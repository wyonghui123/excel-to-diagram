# -*- coding: utf-8 -*-
"""控制参数解析 —— 「参数定义 + 参数取值」两表的唯一读取入口。

依据: meta/schemas/control_parameter_def.yaml / control_parameter_value.yaml 头注释

口径（与 YAML 头注释逐条对应）:
  ① 一次装载全部 active 定义与取值，在内存里匹配 —— 禁止逐参数、逐行发 SQL；
  ② 行匹配 = 本行所有非空维度都等于调用方传入值（调用方缺某维度则含该维度的行不命中）；
  ③ 候选按 (specificity_rank, id) 升序，首个命中获胜；
  ④ 全不命中回落 control_parameter_def.default_value；
  ⑤ 取值按 def.value_type 解释；解释失败记 ERROR 并回落默认值（不打断单据落库）。

性能口径: 实例级缓存 + 写入后 invalidate()。参照 SourcingResolver 的装载方式
（meta/services/sourcing_service.py），配置表小、装载成本低，内存匹配是毫秒级。

边界: 本服务只解析参数，不负责把结果快照到单据 —— 快照由单据写入方完成
（否则调整参数会改变历史单据的执行行为）。
"""

import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

from meta.core.rule_keys import (
    CONTROL_PARAMETER_DIM_FIELDS,
    DIMENSION_FIELDS,
    control_parameter_scope_key,
    normalize_control_parameter_rank,
)

logger = logging.getLogger(__name__)

#: 维度列（与 control_parameter_value 的字段一一对应；空 = 通配）
#: 由 meta.core.rule_keys.CONTROL_PARAMETER_DIM_FIELDS 唯一声明（M9d-1）

#: 控制参数值类型封闭词表（owner；与 control_parameter_def.value_type 枚举契约相等）
CONTROL_PARAMETER_VALUE_TYPES: Tuple[str, ...] = (
    'bool', 'enum', 'int', 'decimal', 'number', 'string', 'ref',
)
#: 布尔字面量单点 owner（解析 / 校验 / 前端口径共用）
CONTROL_PARAMETER_TRUE_LITERALS: Tuple[str, ...] = ('true', '1', 'yes', 'y', '是')
CONTROL_PARAMETER_FALSE_LITERALS: Tuple[str, ...] = ('false', '0', 'no', 'n', '否')
_TRUE_VALUES = CONTROL_PARAMETER_TRUE_LITERALS
_FALSE_VALUES = CONTROL_PARAMETER_FALSE_LITERALS


class ControlParameterError(ValueError):
    """参数定义或取值不合法。"""


class ControlParameterValueError(ValueError):
    """参数值无法按 value_type 解析 / 校验（`reason` 供写守卫映射）。"""

    def __init__(self, message: str, *, reason: str = 'invalid_value'):
        super().__init__(message)
        self.reason = reason


def parse_typed_value(definition: Dict[str, Any], raw: Any) -> Any:
    """按 value_type 解析原始值（唯一实现；resolver / guard / simulate 复用）。

    - 空值（None / 空白）返回 None；
    - 无法解析抛 :class:`ControlParameterValueError`（不在此处吞异常）。
    """
    value_type = str(definition.get('value_type') or 'string').strip().lower()
    if value_type not in CONTROL_PARAMETER_VALUE_TYPES:
        raise ControlParameterValueError(
            f'未知值类型: {value_type!r}', reason='invalid_type')
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    text = str(raw).strip()
    if value_type == 'bool':
        lowered = text.lower()
        if lowered in CONTROL_PARAMETER_TRUE_LITERALS:
            return True
        if lowered in CONTROL_PARAMETER_FALSE_LITERALS:
            return False
        raise ControlParameterValueError(
            f'取值「{raw}」不是布尔值（应为 true / false）')
    if value_type == 'int':
        try:
            return int(text)
        except (TypeError, ValueError) as exc:
            raise ControlParameterValueError(
                f'取值「{raw}」不是整数') from exc
    if value_type in ('decimal', 'number'):
        try:
            number = Decimal(text)
        except (InvalidOperation, ValueError) as exc:
            raise ControlParameterValueError(
                f'取值「{raw}」不是数值') from exc
        if not number.is_finite():
            raise ControlParameterValueError(f'取值「{raw}」不是数值')
        return float(number)
    if value_type == 'ref':
        try:
            return int(text)
        except (TypeError, ValueError) as exc:
            raise ControlParameterValueError(
                f'引用型参数取值「{raw}」必须是目标对象主键') from exc
    if value_type == 'enum':
        return text
    return raw  # string 原样返回


def validate_typed_value(definition: Dict[str, Any], raw: Any) -> Any:
    """写入前类型校验（含 ref / enum 定义契约）；不合法抛 ControlParameterValueError。"""
    parsed = parse_typed_value(definition, raw)
    if parsed is None:
        return None
    value_type = str(definition.get('value_type') or 'string').strip().lower()
    if value_type == 'ref' and not str(
            definition.get('target_bo') or '').strip():
        raise ControlParameterValueError(
            '引用型参数未配置目标对象，无法校验取值')
    if value_type == 'enum' and not str(
            definition.get('enum_type_id') or '').strip():
        raise ControlParameterValueError(
            '枚举型参数未配置枚举类型，无法校验取值')
    return parsed


class ControlParameterResolver:
    """参数解析器。

    `_fetch_defs` / `_fetch_values` 可覆写（单测注入，不依赖真实库）。
    `data_source` 未注入时懒取平台库。
    """

    def __init__(self, data_source=None):
        self._ds = data_source
        self._defs_by_code: Optional[Dict[str, Dict[str, Any]]] = None
        self._values_by_param: Dict[bool, Dict[Any, List[Dict[str, Any]]]] = {}
        self._cache_tenant: Optional[int] = None

    # ------------------------------------------------------------------
    # 数据源与缓存
    # ------------------------------------------------------------------

    @property
    def ds(self):
        """懒取默认数据源（避免 import 期连库）。"""
        if self._ds is None:
            from meta.core.datasource import get_platform_data_source
            self._ds = get_platform_data_source()
        return self._ds

    def invalidate(self) -> None:
        """配置写入后调用，丢弃缓存。"""
        self._defs_by_code = None
        self._values_by_param = {}
        self._cache_tenant = None

    def _tenant_id(self) -> int:
        from meta.core.tenant_context import current_tenant_id
        return int(current_tenant_id())

    def _tenant_scope_clause(self, table: str) -> Tuple[str, list]:
        """本租户 + 租户 1 模板行；旧库无列时原样返回。"""
        from meta.core.tenant_sql_guard import has_tenant_column
        if not has_tenant_column(self.ds, table):
            return '', []
        return ' AND tenant_id IN (?, ?)', [self._tenant_id(), 1]

    def _fetch_defs(self) -> List[Dict[str, Any]]:
        clause, params = self._tenant_scope_clause('control_parameter_defs')
        sql = "SELECT * FROM control_parameter_defs WHERE 1 = 1" + clause
        if clause:
            sql += ' ORDER BY tenant_id'
        rows = self.ds.query(sql, params) or []
        # 精简夹具可能无 status 列（视为 active）；真实表过滤非 active
        return [row for row in rows
                if str(row.get('status') or 'active').strip().lower() == 'active']

    def _fetch_values(self, include_draft: bool = False) -> List[Dict[str, Any]]:
        clause, params = self._tenant_scope_clause('control_parameter_values')
        sql = "SELECT * FROM control_parameter_values WHERE 1 = 1" + clause
        if clause:
            sql += ' ORDER BY tenant_id, id'
        rows = self.ds.query(sql, params) or []
        allowed = {'active', 'draft'} if include_draft else {'active'}
        return [row for row in rows
                if str(row.get('status') or 'active').strip().lower() in allowed]

    def _ensure_loaded(self, include_draft: bool = False
                       ) -> Tuple[Dict[str, Dict[str, Any]],
                                  Dict[Any, List[Dict[str, Any]]]]:
        tenant_id = self._tenant_id()
        if self._cache_tenant is not None and self._cache_tenant != tenant_id:
            self.invalidate()
        self._cache_tenant = tenant_id
        if self._defs_by_code is None:
            try:
                self._defs_by_code = {row['code']: row for row in (self._fetch_defs() or [])}
            except Exception as e:
                logger.error(f'[control_parameter] 装载参数定义失败: {e}')
                self._defs_by_code = {}
        mode = bool(include_draft)
        if mode not in self._values_by_param:
            grouped: Dict[Any, List[Dict[str, Any]]] = {}
            try:
                for row in (self._fetch_values(mode) or []):
                    grouped.setdefault(row.get('control_parameter_id'), []).append(row)
            except Exception as e:
                logger.error(f'[control_parameter] 装载参数取值失败: {e}')
                grouped = {}
            for rows in grouped.values():
                # 租户优先：本租户覆盖行必须排在租户 1 模板行之前，否则同维度时
                # 旧库模板行（id 更小）会抢先命中，租户级参数永远不生效。
                rows.sort(key=lambda r: (-_tenant_pref(r, tenant_id),
                                         _rank(r), r.get('id') or 0))
            self._values_by_param[mode] = grouped
        return self._defs_by_code, self._values_by_param[mode]

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------

    def resolve(self, code: str, dims: Dict[str, Any]) -> Any:
        """解析单个参数，返回按 value_type 解释后的值（无定义时返回 None）。"""
        return self.resolve_many([code], dims).get(code)

    def resolve_many(self, codes: Iterable[str], dims: Dict[str, Any],
                     domain: Optional[str] = None) -> Dict[str, Any]:
        """批量解析：一次装载、内存匹配，返回 {code: value}。

        `domain` 非空时，不属于该域的参数视为无定义（返回 None）。
        """
        defs, values = self._ensure_loaded()
        result: Dict[str, Any] = {}
        for code in codes:
            definition = defs.get(code)
            if not definition or (domain and definition.get('domain') != domain):
                result[code] = None
                continue
            hit = self._match(values.get(definition.get('id'), []), dims)
            raw = hit.get('value') if hit else definition.get('default_value')
            result[code] = self._convert(definition, raw)
        return result

    def explain(self, code: str, dims: Dict[str, Any]) -> Dict[str, Any]:
        """返回命中链，供实施排查「为什么这个参数取了这个值」。"""
        defs, values = self._ensure_loaded()
        definition = defs.get(code)
        if not definition:
            return {'code': code, 'value': None, 'source': {'type': 'missing'},
                    'candidates': []}

        rows = values.get(definition.get('id'), [])
        matched = [r for r in rows if self._matches(r, dims)]
        hit = matched[0] if matched else None
        raw = hit.get('value') if hit else definition.get('default_value')
        return {
            'code': code,
            'value': self._convert(definition, raw),
            'source': ({'type': 'value', 'value_id': hit.get('id'),
                        'specificity_rank': hit.get('specificity_rank')}
                       if hit else {'type': 'default'}),
            'candidates': [
                {'value_id': r.get('id'),
                 'specificity_rank': r.get('specificity_rank'),
                 'scope_key': control_parameter_scope_key(r),
                 'dims': {f: r.get(f) for f in CONTROL_PARAMETER_DIM_FIELDS},
                 'value': r.get('value')}
                for r in matched
            ],
        }

    # ------------------------------------------------------------------
    # 规则试算（FR-017）：暴露完整候选集，命中判定仍复用 _match
    # ------------------------------------------------------------------

    def candidates(self, code: str, dims: Dict[str, Any],
                   include_draft: bool = False) -> Dict[str, Any]:
        """返回某参数的全部候选行（含未命中行），供试算展示候选集。"""
        defs, values = self._ensure_loaded(include_draft)
        definition = defs.get(code)
        if not definition:
            return {'code': code, 'defined': False, 'rows': [], 'hit': None,
                    'default_value': None, 'value_type': None}
        rows = values.get(definition.get('id'), [])
        decorated = [
            dict(row, scope_key=control_parameter_scope_key(row))
            for row in rows
        ]
        hit = self._match(decorated, dims)
        return {
            'code': code,
            'defined': True,
            'definition': definition,
            'rows': decorated,
            'hit': hit,
            'default_value': definition.get('default_value'),
            'value_type': definition.get('value_type'),
        }

    # ------------------------------------------------------------------
    # 匹配与类型解释
    # ------------------------------------------------------------------

    def _match(self, rows: List[Dict[str, Any]], dims: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        for row in rows:
            if self._matches(row, dims):
                return row
        return None

    @staticmethod
    def _matches(row: Dict[str, Any], dims: Dict[str, Any]) -> bool:
        for field in CONTROL_PARAMETER_DIM_FIELDS:
            expected = row.get(field)
            if expected is None:
                continue  # 该维度通配
            if field not in dims:
                return False  # 行要求该维度，但调用方没提供
            if not _same(dims.get(field), expected):
                return False
        return True

    def _convert(self, definition: Dict[str, Any], raw: Any) -> Any:
        try:
            return parse_typed_value(definition, raw)
        except (TypeError, ValueError) as e:
            value_type = str(definition.get('value_type') or 'string')
            logger.error('[control_parameter] 参数 %s 取值 %r 与值类型 %s 不符: %s',
                         definition.get('code'), raw, value_type, e)
            fallback = definition.get('default_value')
            if fallback is not None and str(fallback) != str(raw):
                return self._convert(
                    {**definition, 'value_type': value_type,
                     'default_value': None}, fallback)
            return None


def _same(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is None and right is None
    return str(left).strip() == str(right).strip()


def _rank(row: Dict[str, Any]) -> int:
    try:
        return normalize_control_parameter_rank(row.get('specificity_rank'))
    except ValueError:
        return 100


def _tenant_pref(row: Dict[str, Any], tenant_id: int) -> int:
    """本租户行优先（1），租户 1 模板行退后（0）；无 tenant_id 列的旧库按本租户处理。"""
    row_tenant = row.get('tenant_id')
    return 1 if row_tenant is None or int(row_tenant) == int(tenant_id) else 0


_resolver: Optional[ControlParameterResolver] = None


def get_control_parameter_resolver() -> ControlParameterResolver:
    """进程级单例（懒创建）。"""
    global _resolver
    if _resolver is None:
        _resolver = ControlParameterResolver()
    return _resolver


def list_active_parameter_values(data_source, tenant_id: int) -> List[Dict[str, Any]]:
    """CD-4 包导出/升级计划读取租户 active 控制参数取值（唯一读 owner）。"""
    rows = data_source.query(
        "SELECT * FROM control_parameter_values "
        "WHERE tenant_id = ? AND status = 'active'",
        (int(tenant_id),))
    return [dict(row) for row in rows or ()]
