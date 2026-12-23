# -*- coding: utf-8 -*-
"""[EM-P0 2026-12-18] 企业级主数据治理登记表（只读）。

职责：
  · 读取 ``meta/config/masterdata_scope.yaml``：kinds / domains / sharings /
    required_first_batch（只列 schema id，不承载 domain/kind/owner/sharing）。
  · 从对象声明（MetaObject 或原始 YAML 映射）派生只读登记清单：每个对象只输出
    schema 中实际声明的画像与 CDE / change_fields / mastered_by / DQ 规则。
  · 提供校验（L1–L11）：schema 加载期与 ``meta/tools/lint_metamodel.py`` 共用。

不变量（spec §2.1）：
  · 不写业务表、不落新表、不修改历史值；
  · 对象标识统一使用 schema ``id``（文件 ``items.yaml`` → id ``item``）；
  · 代码/工具不得为单个对象硬编码 domain/kind/owner/sharing/change_fields；
  · ``master_data_profile`` 与 ``bo_capabilities`` / ``bo_category`` 能力语义正交。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import yaml_compat as yaml

SCOPE_CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'masterdata_scope.yaml'
REGISTRY_MANIFEST_PATH = (
    Path(__file__).resolve().parents[1] / 'generated' / 'masterdata_registry.json')
RULES_DIR = Path(__file__).resolve().parents[1] / 'quality' / 'rules'

#: [B1-0a 2026-12-23] 键白名单唯一真源 = declaration_schema.KNOWN_KEYS；
#: 本模块不再维护手写副本（改 KNOWN_KEYS 即同步）。
from meta.core.declaration_schema import KNOWN_KEYS as _KNOWN_KEYS

PROFILE_KEYS = frozenset(_KNOWN_KEYS['master_data_profile'])
PROFILE_REQUIRED_KEYS = ('kind', 'domain', 'owner', 'sharing')

COMPOSE_TOKENS = frozenset({
    'source', 'most_recent', 'most_frequent', 'tiebreaker_keep_local',
})
CONFLICT_TOKENS = frozenset({'reject', 'accept_with_flag', 'manual'})

#: 不允许作为 ``master_data_profile`` 对象的能力类型（L11）
FORBIDDEN_BO_TYPES = frozenset({'transaction', 'support'})

#: CDE 字段可用的时间戳列（L7：``most_recent`` 必须真实可命中）
TIMESTAMP_FIELDS = ('updated_at', 'modified_at', 'version')

#: ``change_fields`` 不得引用的审计/主键字段（L8）
AUDIT_FIELDS = frozenset({
    'id', 'created_at', 'updated_at', 'modified_at', 'deleted_at',
    'created_by', 'updated_by', 'uid', 'version', 'tenant_id',
})


class MasterDataScopeError(ValueError):
    """``masterdata_scope.yaml`` 缺失或结构非法。"""


def _normalize_str_list(value: Any) -> List[str]:
    if not isinstance(value, list) or not value:
        return []
    result = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            return []
        result.append(item.strip())
    if len(set(result)) != len(result):
        return []
    return result


def load_scope_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """加载并校验 ``masterdata_scope.yaml``。

    返回 ``{version, kinds, domains, sharings, required_first_batch}``，
    各词表保持配置顺序（list）。
    """
    target = Path(path) if path is not None else SCOPE_CONFIG_PATH
    try:
        text = target.read_text(encoding='utf-8')
    except OSError as exc:
        raise MasterDataScopeError(
            '主数据范围配置不可读 {0}: {1}'.format(target, exc))
    try:
        data = yaml.safe_load(text)
    except Exception as exc:
        raise MasterDataScopeError(
            '主数据范围配置 YAML 解析失败 {0}: {1}'.format(target, exc))
    if not isinstance(data, dict):
        raise MasterDataScopeError('主数据范围配置必须是映射: {0}'.format(target))
    if data.get('version') != 1:
        raise MasterDataScopeError(
            '主数据范围配置 version 必须为 1: {0!r}'.format(data.get('version')))
    normalized: Dict[str, Any] = {'version': 1}
    for key in ('kinds', 'domains', 'sharings', 'required_first_batch'):
        values = _normalize_str_list(data.get(key))
        if not values:
            raise MasterDataScopeError(
                '主数据范围配置 {0} 必须是非空、唯一的字符串列表'.format(key))
        normalized[key] = values
    return normalized


# ── 对象/字段归一化（同时兼容 MetaObject 与原始 YAML 映射）─────────────────

def _sem_dict(sem: Any) -> Dict[str, Any]:
    if isinstance(sem, dict):
        return sem
    if sem is None:
        return {}
    result: Dict[str, Any] = {}
    for key in ('cde', 'primary_key', 'business_key', 'virtual', 'audit_field',
                'category', 'meaning', 'sensitive', 'pii'):
        if hasattr(sem, key):
            value = getattr(sem, key)
            if value is not None:
                result[key] = value
    return result


def _field_raw(field: Any) -> Dict[str, Any]:
    if isinstance(field, dict):
        out = dict(field)
        out['semantics'] = _sem_dict(field.get('semantics'))
        return out
    semantics = _sem_dict(getattr(field, 'semantics', None))
    storage = getattr(field, 'storage', None)
    storage_val = getattr(storage, 'value', storage)
    field_type = getattr(field, 'field_type', None)
    type_val = getattr(field_type, 'value', field_type)
    return {
        'id': getattr(field, 'id', ''),
        'name': getattr(field, 'name', ''),
        'db_column': getattr(field, 'db_column', ''),
        'field_type': type_val,
        'storage': storage_val,
        'virtual': bool(semantics.get('virtual')) or str(storage_val or '') == 'virtual',
        'computed': bool(getattr(field, 'computed', False)),
        'semantics': semantics,
    }


def _obj_as_raw(obj: Any) -> Dict[str, Any]:
    if isinstance(obj, dict):
        return obj
    raw = getattr(obj, 'raw_declaration', None)
    if isinstance(raw, dict) and raw.get('id') == getattr(obj, 'id', None):
        out = dict(raw)
        if not out.get('master_data_profile'):
            profile = getattr(obj, 'master_data_profile', None)
            if profile:
                out['master_data_profile'] = profile
        return out
    semantics_obj = getattr(obj, 'semantics', None)
    semantics = _sem_dict(semantics_obj)
    category = getattr(semantics_obj, 'category', None) if semantics_obj is not None else None
    if category is None:
        category = semantics.get('category')
    if hasattr(category, 'value'):
        category = category.value
    tenancy_obj = getattr(obj, 'tenancy', None)
    tenancy = getattr(tenancy_obj, 'value', tenancy_obj)
    ui = getattr(obj, 'ui_view_config', None)
    return {
        'id': getattr(obj, 'id', ''),
        'name': getattr(obj, 'name', ''),
        'table_name': getattr(obj, 'table_name', ''),
        'bo_category': getattr(obj, 'bo_category', None),
        'semantics': {'category': category} if category else {},
        'fields': [_field_raw(f) for f in (getattr(obj, 'fields', None) or [])],
        'mastered_by': list(getattr(obj, 'mastered_by', None) or []),
        'master_data_profile': dict(getattr(obj, 'master_data_profile', None) or {}),
        'temporal_semantics': getattr(obj, 'temporal_semantics', '') or '',
        'tenancy': tenancy,
        'tenancy_reason': getattr(obj, 'tenancy_reason', ''),
        'skip_generic_api': bool(getattr(obj, 'skip_generic_api', False)),
        'ui_view_config': ui if isinstance(ui, dict) else None,
        'indexes': [],
        'alternative_keys': [],
    }


def _label_of(obj: Any, fallback: str = '') -> str:
    if isinstance(obj, tuple) and len(obj) == 2:
        return str(obj[0])
    if isinstance(obj, dict):
        return str(obj.get('_label') or fallback or (str(obj.get('id', '?')) + '.yaml'))
    source = getattr(obj, 'source_file', '') or ''
    return Path(str(source)).name if source else (fallback or (str(getattr(obj, 'id', '?')) + '.yaml'))


def _fields_index(raw: Mapping[str, Any]) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    for item in raw.get('fields') or []:
        if isinstance(item, dict):
            fid = item.get('id') or item.get('name')
        else:
            fid = getattr(item, 'id', '')
            item = _field_raw(item)
        if fid:
            result[str(fid)] = item
    return result


def _is_virtual(field: Mapping[str, Any]) -> bool:
    sem = _sem_dict(field.get('semantics'))
    return bool(field.get('virtual')) or str(field.get('storage') or '') == 'virtual' \
        or bool(sem.get('virtual'))


def _is_computed(field: Mapping[str, Any]) -> bool:
    return bool(field.get('computed')) or bool(field.get('computed_from'))


def cde_fields(obj: Any) -> List[str]:
    """返回对象声明的 CDE 字段（``semantics.cde: true``，按声明顺序）。"""
    raw = _obj_as_raw(obj)
    result = []
    for fid, field in _fields_index(raw).items():
        sem = _sem_dict(field.get('semantics'))
        if sem.get('cde') and not _is_virtual(field):
            result.append(fid)
    return result


def profile_of(obj: Any) -> Dict[str, Any]:
    raw = _obj_as_raw(obj)
    profile = raw.get('master_data_profile')
    return dict(profile) if isinstance(profile, dict) else {}


def temporal_semantics_of(obj_or_id: Any) -> str:
    """[B1-0c 2026-12-23] 有效期端点语义唯一读取入口。

    接受 MetaObject / 原始 YAML 映射 / schema id（如 ``'tax_rate'``）。
    未声明返回 ``''``；非法值返回 ``''``（加载期已由 yaml_loader 拦截）。
    """
    from meta.core.declaration_schema import TEMPORAL_SEMANTICS_VALUES
    value: Any = None
    if isinstance(obj_or_id, str):
        try:
            from meta.core.models import registry
            obj = registry.get(obj_or_id)
        except Exception:
            obj = None
        if obj is not None:
            raw = _obj_as_raw(obj)
            value = raw.get('temporal_semantics')
            if value is None:
                value = getattr(obj, 'temporal_semantics', None)
        else:
            # registry 未加载（单测/脚本）→ 直接读 schema 源文件（同一真源）
            try:
                path = Path(__file__).resolve().parents[1] / 'schemas' / (
                    obj_or_id + '.yaml')
                if path.is_file():
                    with open(path, encoding='utf-8') as fh:
                        data = yaml.safe_load(fh) or {}
                    if isinstance(data, dict):
                        value = data.get('temporal_semantics')
            except Exception:
                value = None
    elif isinstance(obj_or_id, dict):
        value = obj_or_id.get('temporal_semantics')
    else:
        value = getattr(obj_or_id, 'temporal_semantics', None)
        if value is None:
            value = _obj_as_raw(obj_or_id).get('temporal_semantics')
    if isinstance(value, str) and value in TEMPORAL_SEMANTICS_VALUES:
        return value
    return ''


def masterdata_change_fields(obj: Any) -> List[str]:
    """变更事件/分发关键字段：显式 ``change_fields`` 优先，否则回退 CDE 字段。"""
    raw = _obj_as_raw(obj)
    profile = raw.get('master_data_profile')
    if isinstance(profile, dict) and profile.get('change_fields') is not None:
        fields = profile.get('change_fields')
        if isinstance(fields, list):
            return [str(item) for item in fields if isinstance(item, str) and item.strip()]
        return []
    return cde_fields(raw)


def _rules_index() -> Dict[str, List[str]]:
    index: Dict[str, List[str]] = {}
    if not RULES_DIR.is_dir():
        return index
    for path in sorted(RULES_DIR.glob('*.yaml')):
        try:
            payload = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        except Exception:
            continue
        rules = payload.get('rules') if isinstance(payload, dict) else None
        for rule in rules or []:
            if not isinstance(rule, dict):
                continue
            target = rule.get('object')
            if target:
                index.setdefault(str(target), []).append(str(rule.get('id') or path.stem))
    return {key: sorted(set(value)) for key, value in index.items()}


def _bo_type_id(raw: Mapping[str, Any]) -> Optional[str]:
    from meta.core.bo_capabilities import type_for_category
    sem = _sem_dict(raw.get('semantics'))
    category = sem.get('category')
    if category is None:
        return None
    if hasattr(category, 'value'):
        category = category.value
    definition = type_for_category(str(category))
    return definition.id if definition else None


def _bo_category_value(obj: Any, raw: Mapping[str, Any]) -> Optional[str]:
    value = raw.get('bo_category')
    if value is None and not isinstance(obj, dict):
        value = getattr(obj, 'bo_category', None)
    if hasattr(value, 'value'):
        value = value.value
    return str(value) if value is not None else None


def _resolve_tenancy(obj: Any, raw: Mapping[str, Any]) -> str:
    if not isinstance(obj, dict):
        try:
            from meta.core.tenancy import resolve_tenancy
            return str(resolve_tenancy(obj))
        except Exception:
            pass
    return str(raw.get('tenancy') or '')


def _file_name_of(obj: Any) -> str:
    raw = _obj_as_raw(obj)
    source = getattr(obj, 'source_file', '') if not isinstance(obj, dict) else ''
    if not source:
        source = raw.get('_source_file') or ''
    return Path(str(source)).name if source else ''


def collect_registry(objects: Iterable[Any], scope: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """从对象声明派生只读登记清单（按 schema id 排序）。"""
    _ = scope  # scope 仅由调用方校验；清单字段全部来自对象声明
    entries: List[Dict[str, Any]] = []
    rules_by_object = _rules_index()
    for obj in objects:
        raw = _obj_as_raw(obj)
        oid = raw.get('id')
        profile = raw.get('master_data_profile')
        if not isinstance(profile, dict) or not profile:
            continue
        supervisor = raw.get('mastered_by')
        mastered = [dict(item) for item in supervisor if isinstance(item, dict)] \
            if isinstance(supervisor, list) else []
        entries.append({
            'id': str(oid or ''),
            'file_name': _file_name_of(obj),
            'table_name': str(raw.get('table_name') or ''),
            'bo_category': _bo_category_value(obj, raw),
            'bo_type': _bo_type_id(raw),
            'kind': profile.get('kind'),
            'domain': profile.get('domain'),
            'owner': profile.get('owner'),
            'sharing': profile.get('sharing'),
            'temporal_semantics': temporal_semantics_of(raw),
            'tenancy': _resolve_tenancy(obj, raw),
            'ui_view_config': bool(raw.get('ui_view_config')),
            'cde_fields': cde_fields(raw),
            'change_fields': masterdata_change_fields(raw),
            'mastered_by': mastered,
            'dq_rules': list(rules_by_object.get(str(oid or ''), [])),
        })
    entries.sort(key=lambda item: item['id'])
    return entries


# ── 校验 L1–L11 ──────────────────────────────────────────────────────────

def _add(violations: List[Tuple[str, str, str]], label: str, where: str, message: str) -> None:
    violations.append((label, where, message))


def _iter_inputs(objects: Iterable[Any]):
    for item in objects:
        if isinstance(item, tuple) and len(item) == 2:
            label, obj = str(item[0]), item[1]
        else:
            label, obj = _label_of(item), item
        raw = _obj_as_raw(obj)
        if not isinstance(raw, dict) or not raw.get('id'):
            continue
        yield label, obj, raw


def _has_rule_file(oid: str, cache: Dict[str, bool]) -> bool:
    if oid in cache:
        return cache[oid]
    path = RULES_DIR / ('%s.yaml' % oid)
    ok = False
    if path.is_file():
        try:
            payload = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
            rules = payload.get('rules') if isinstance(payload, dict) else None
            ok = isinstance(rules, list) and any(
                isinstance(rule, dict) and str(rule.get('object') or '') == oid
                for rule in rules)
        except Exception:
            ok = False
    cache[oid] = ok
    return ok


def _validate_profile(oid: str, label: str, raw: Mapping[str, Any],
                      scope: Mapping[str, Any],
                      violations: List[Tuple[str, str, str]]) -> bool:
    profile = raw.get('master_data_profile')
    if 'master_data_profile' in raw and profile is not None and not isinstance(profile, dict):
        _add(violations, label, oid, 'L1: master_data_profile 必须是映射')
        return False
    if not isinstance(profile, dict):
        return False
    if not profile:
        _add(violations, label, oid, 'L1: master_data_profile 不得为空映射')
        return False
    unknown = set(profile) - PROFILE_KEYS
    if unknown:
        _add(violations, label, oid,
             'L1: master_data_profile 未知键: %s' % ', '.join(sorted(unknown)))
    for key in PROFILE_REQUIRED_KEYS:
        value = profile.get(key)
        if not isinstance(value, str) or not value.strip():
            _add(violations, label, oid,
                 'L1: master_data_profile.%s 必须是非空字符串' % key)
    for key, allowed_key in (('kind', 'kinds'), ('domain', 'domains'),
                             ('sharing', 'sharings')):
        value = profile.get(key)
        if isinstance(value, str) and value.strip() and value not in scope[allowed_key]:
            _add(violations, label, oid,
                 'L1: master_data_profile.%s=%r 不在允许集合内' % (key, value))

    # L2：sharing 与真实租户作用域一致
    sharing = profile.get('sharing')
    table = str(raw.get('table_name') or '')
    tenancy = str(raw.get('tenancy') or '').lower()
    try:
        from meta.core.tenant_tables_generated import SCHEMA_SHARED_TABLES
        shared_tables = SCHEMA_SHARED_TABLES
    except Exception:
        shared_tables = set()
    # 平台层表（tenancy: platform，无租户维度）与共享表同口径：sharing=shared 允许
    is_shared = table in shared_tables or tenancy in ('shared', 'platform')
    if sharing == 'shared' and not is_shared:
        _add(violations, label, oid,
             "L2: sharing=shared 但表 %r 不在共享表白名单/tenancy=shared" % table)
    if sharing == 'tenant' and is_shared:
        _add(violations, label, oid,
             "L2: sharing=tenant 但表 %r 命中共享表/tenancy=shared" % table)

    # [B1-0b 2026-12-23] merge 块声明校验（与加载期 / declaration_schema 同源）
    if 'merge' in profile:
        from meta.core.declaration_schema import (
            ERROR as _DECL_ERROR,
            validate_master_data_profile_merge,
        )
        for issue in validate_master_data_profile_merge(profile, label):
            if issue.level == _DECL_ERROR:
                _add(violations, label, oid, 'L12: %s' % issue.message)

    # L3：UI 视图配置
    ui = raw.get('ui_view_config')
    skip_generic = bool(raw.get('skip_generic_api'))
    if not isinstance(ui, dict) or not ui:
        _add(violations, label, oid,
             'L3: 声明 master_data_profile 必须有非空 ui_view_config')
    else:
        if skip_generic:
            for section in ('list', 'detail'):
                if not isinstance(ui.get(section), dict) or not ui.get(section):
                    _add(violations, label, oid,
                         'L3: skip_generic_api=true 需要 ui_view_config.%s' % section)
        # L9：禁止占位符/空字段表
        try:
            payload = json.dumps(ui, ensure_ascii=False, default=str)
        except Exception:
            payload = str(ui)
        if '[...]' in payload or payload.strip() in ('{}', 'null'):
            _add(violations, label, oid,
                 'L9: ui_view_config 不得包含 [...] 占位符')
        if skip_generic is False:
            pass
    return True


def _validate_temporal_semantics(oid: str, label: str, raw: Mapping[str, Any],
                                 fields: Mapping[str, Any],
                                 violations: List[Tuple[str, str, str]]) -> None:
    """[B1-0c 2026-12-23] temporal_semantics 声明与有效期字段一致性（L13）。

    - 声明值必须在闭集内；
    - 语义必须与字段形态匹配：half_open ↔ effective_from；as_of_latest ↔ valid_from；
    - 解析器目标对象必须显式声明：tax_rate=half_open、currency_rate=as_of_latest。
    """
    from meta.core.declaration_schema import TEMPORAL_SEMANTICS_VALUES
    declared = raw.get('temporal_semantics')
    has_effective = 'effective_from' in fields
    has_valid = 'valid_from' in fields
    if declared not in (None, ''):
        if not isinstance(declared, str) or declared not in TEMPORAL_SEMANTICS_VALUES:
            _add(violations, label, oid,
                 'L13: temporal_semantics 取值非法: %r' % (declared,))
        elif declared == 'half_open' and not has_effective:
            _add(violations, label, oid,
                 'L13: temporal_semantics=half_open 但对象无 effective_from 字段')
        elif declared == 'as_of_latest' and not has_valid:
            _add(violations, label, oid,
                 'L13: temporal_semantics=as_of_latest 但对象无 valid_from 字段')
    required = {'tax_rate': 'half_open', 'currency_rate': 'as_of_latest'}
    expected = required.get(oid)
    if expected and declared != expected:
        _add(violations, label, oid,
             'L13: %s 必须声明 temporal_semantics: %s（实际 %r）' % (oid, expected, declared))


def validate_registry(objects: Iterable[Any], rules: Any = None,
                      scope: Optional[Mapping[str, Any]] = None,
                      manifest: Optional[Sequence[Mapping[str, Any]]] = None,
                      ) -> List[Tuple[str, str, str]]:
    """校验主数据治理画像 / MDM 声明（L1–L11）。

    返回 ``[(label, where, message), ...]``（空列表 = 通过）。
    ``objects`` 可为 MetaObject 列表、原始 YAML 映射列表或 ``(label, raw)`` 元组
    列表。``rules`` 保留参数位（传 None 时按规则文件校验）。
    """
    if scope is None:
        try:
            scope = load_scope_config()
        except MasterDataScopeError as exc:
            return [('masterdata_scope.yaml', 'config', 'L10: %s' % exc)]
    violations: List[Tuple[str, str, str]] = []
    items = list(_iter_inputs(objects))
    by_id: Dict[str, Tuple[str, Any, Dict[str, Any]]] = {}
    by_file: Dict[str, str] = {}
    for label, obj, raw in items:
        oid = str(raw.get('id'))
        by_id[oid] = (label, obj, raw)
        by_file[label] = oid

    # 规则文件存在性缓存
    rule_cache: Dict[str, bool] = {}

    for label, obj, raw in items:
        oid = str(raw.get('id'))
        profile_present = _validate_profile(oid, label, raw, scope, violations)
        fields = _fields_index(raw)
        _validate_temporal_semantics(oid, label, raw, fields, violations)
        cde = [fid for fid, field in fields.items()
               if _sem_dict(field.get('semantics')).get('cde') and not _is_virtual(field)]
        mastered = raw.get('mastered_by')
        if mastered is not None and not isinstance(mastered, list):
            _add(violations, label, oid, 'L6: mastered_by 必须是列表')
            mastered_list: List[Any] = []
        else:
            mastered_list = list(mastered or [])
        if mastered_list and not profile_present:
            # 既有 MDM 声明未登记画像时不阻断旧测试，但 L5 仍要求 CDE/DQ。
            pass

        # L11：能力类型兼容
        if profile_present:
            from meta.core.bo_capabilities import type_for_category
            sem = _sem_dict(raw.get('semantics'))
            category = sem.get('category')
            if hasattr(category, 'value'):
                category = category.value
            definition = type_for_category(str(category)) if category else None
            if definition is None:
                _add(violations, label, oid,
                     'L11: semantics.category=%r 无法解析为合法 BO 类型' % category)
            elif definition.id in FORBIDDEN_BO_TYPES:
                _add(violations, label, oid,
                     'L11: 能力类型 %s 不得声明 master_data_profile（category=%s）'
                     % (definition.id, category))

        # L5：CDE 对象完整性（有 cde 字段或 mastered_by 的对象）
        if cde or mastered_list:
            if not cde:
                _add(violations, label, oid,
                     'L5: 首次登记的主数据对象必须至少有 1 个 semantics.cde: true 字段')
            if not mastered_list:
                _add(violations, label, oid,
                     'L5: CDE 对象必须至少声明 1 条 mastered_by')
            elif not _has_rule_file(oid, rule_cache):
                _add(violations, label, oid,
                     'L5: 缺少可加载的观测规则 meta/quality/rules/%s.yaml' % oid)

        # L6/L7：mastered_by 契约
        seen_fields = set()
        for index, item in enumerate(mastered_list):
            if not isinstance(item, dict):
                _add(violations, label, oid,
                     'L6: mastered_by[%d] 必须是映射' % index)
                continue
            field_id = item.get('field')
            if not isinstance(field_id, str) or not field_id:
                _add(violations, label, oid,
                     'L6: mastered_by[%d] 缺少 field' % index)
                continue
            if field_id in seen_fields:
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 重复声明' % field_id)
            seen_fields.add(field_id)
            field = fields.get(field_id)
            if field is None:
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 不存在' % field_id)
                continue
            if _is_virtual(field):
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 不得为虚拟字段' % field_id)
            if not _sem_dict(field.get('semantics')).get('cde'):
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 必须标注 semantics.cde: true' % field_id)
            compose = item.get('compose')
            if not isinstance(compose, list) or not compose:
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 缺少 compose（禁止隐式合并）' % field_id)
                compose = []
            elif len(set(compose)) != len(compose):
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 的 compose 存在重复 token' % field_id)
            for token in compose:
                if token not in COMPOSE_TOKENS:
                    _add(violations, label, oid,
                         'L6: mastered_by 字段 %s 未知 compose token: %r'
                         % (field_id, token))
            source = item.get('source')
            if not isinstance(source, str) or not source.strip():
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 缺少 source' % field_id)
            elif source == '*' and compose and compose[0] == 'source':
                _add(violations, label, oid,
                     "L6: mastered_by 字段 %s 的 source='*' 时 compose 不得以 source 开头"
                     % field_id)
            on_conflict = item.get('on_conflict')
            if on_conflict not in CONFLICT_TOKENS:
                _add(violations, label, oid,
                     'L6: mastered_by 字段 %s 的 on_conflict 非法: %r'
                     % (field_id, on_conflict))
            # L7：most_recent 必须能命中时间戳/版本列
            if 'most_recent' in compose:
                ticks = [name for name in TIMESTAMP_FIELDS if name in fields]
                if not ticks:
                    _add(violations, label, oid,
                         'L7: mastered_by 字段 %s 使用 most_recent 但对象缺少 '
                         'updated_at/modified_at/version' % field_id)

        # L8：profile.change_fields
        if profile_present:
            profile = raw.get('master_data_profile') or {}
            if 'change_fields' in profile:
                change_fields = profile.get('change_fields')
                if (not isinstance(change_fields, list) or not change_fields
                        or any(not isinstance(v, str) or not v.strip()
                               for v in change_fields)):
                    _add(violations, label, oid,
                         'L8: change_fields 必须是非空字符串列表')
                elif len(set(change_fields)) != len(change_fields):
                    _add(violations, label, oid, 'L8: change_fields 存在重复字段')
                else:
                    for field_id in change_fields:
                        if field_id in AUDIT_FIELDS:
                            _add(violations, label, oid,
                                 'L8: change_fields 不得包含审计/主键字段 %s' % field_id)
                            continue
                        field = fields.get(field_id)
                        if field is None:
                            _add(violations, label, oid,
                                 'L8: change_fields 字段 %s 不存在' % field_id)
                        elif _is_virtual(field):
                            _add(violations, label, oid,
                                 'L8: change_fields 字段 %s 不得为虚拟字段' % field_id)
                        elif _is_computed(field):
                            _add(violations, label, oid,
                                 'L8: change_fields 字段 %s 不得为计算字段' % field_id)

        # L9：首批登记对象的通用声明约束（tenancy exempt / skip_generic_api）
        if profile_present:
            tenancy_raw = str(raw.get('tenancy') or '').strip().lower()
            if tenancy_raw == 'exempt':
                reason = raw.get('tenancy_reason')
                if not isinstance(reason, str) or not reason.strip():
                    _add(violations, label, oid,
                         'L9: tenancy: exempt 必须填写 tenancy_reason')
            if raw.get('skip_generic_api'):
                ui = raw.get('ui_view_config')
                if not isinstance(ui, dict) or not ui.get('list') or not ui.get('detail'):
                    if not (isinstance(ui, dict) and ui):
                        _add(violations, label, oid,
                             'L9: skip_generic_api: true 需要 ui_view_config.list/detail')

    # L4：required_first_batch 全部存在且带 profile
    for required in scope.get('required_first_batch') or []:
        entry = by_id.get(required)
        if entry is None:
            hint = ''
            if ('%s.yaml' % required) in by_file:
                hint = '（文件 %s.yaml 的 schema id 为 %s，请使用 schema id）' % (
                    required, by_file['%s.yaml' % required])
            _add(violations, 'masterdata_scope.yaml', required,
                 'L4: required_first_batch 对象 %s 不存在%s' % (required, hint))
            continue
        label, _obj, raw = entry
        if not isinstance(raw.get('master_data_profile'), dict) \
                or not raw.get('master_data_profile'):
            _add(violations, label, required,
                 'L4: required_first_batch 对象 %s 缺少 master_data_profile' % required)

    # L10：manifest 漂移（仅在提供 manifest 时校验；工具 --check 使用）
    if manifest is not None:
        actual = {str(row['id']): row for row in collect_registry(objects, scope)}
        expected = {str(row.get('id')): row for row in manifest}
        for oid in sorted(set(actual) | set(expected)):
            if oid not in expected:
                _add(violations, 'masterdata_registry.json', oid,
                     'L10: registry manifest 缺少对象 %s' % oid)
            elif oid not in actual:
                _add(violations, 'masterdata_registry.json', oid,
                     'L10: registry manifest 含未登记对象 %s' % oid)
            elif actual[oid] != expected[oid]:
                _add(violations, 'masterdata_registry.json', oid,
                     'L10: registry manifest 与 schema 声明漂移 %s' % oid)
    return violations


def build_manifest(objects: Iterable[Any],
                   scope: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    """构建可落盘的只读 registry manifest（无时间戳，确定性排序）。"""
    config = dict(scope) if scope is not None else load_scope_config()
    entries = collect_registry(objects, config)
    return {
        'version': 1,
        'scope_version': config.get('version', 1),
        'object_count': len(entries),
        'objects': entries,
    }
