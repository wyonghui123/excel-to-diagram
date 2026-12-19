# -*- coding: utf-8 -*-
"""规则模型 bundle 导出/校验/导入（spec-rule-model §13.3 / M7b）。

- 运行期唯一真源仍是 DB + RuleConfigPublishService；
- bundle 为确定性 canonical JSON，字段由 schema/RULE_TARGETS 派生；
- validate 零写入；import 只写 draft，绝不直接写 active；
- 缺失于 bundle 的现有配置不删除、不停用。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import rule_custom_fields, rule_package
from meta.core.decision_table_compiler import validate_table
from meta.core.decision_runtime import VALID_SOURCE_KINDS
from meta.core.rule_decisions import DECISION_TYPE_NAMES
from meta.core.rule_hit_policy import resolve_overlap_mode
from meta.core.rule_keys import normalize_previous_ids
from meta.core.rule_overlap_allowlist import (
    OverlapAllowlistError,
    load_overlap_allowlist,
)
from meta.core.rule_predicate import normalize_condition
from meta.core.rule_targets import RULE_TARGETS

BUNDLE_KIND = 'rule_model_bundle'
BUNDLE_VERSION = 1
RULE_MODEL_BUNDLE_INVALID = 'RULE_MODEL_BUNDLE_INVALID'
RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION = 'RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION'
RULE_MODEL_BUNDLE_KEY_INVALID = 'RULE_MODEL_BUNDLE_KEY_INVALID'
RULE_MODEL_BUNDLE_ERROR_CODES: Tuple[str, ...] = (
    RULE_MODEL_BUNDLE_INVALID,
    RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION,
    RULE_MODEL_BUNDLE_KEY_INVALID,
)


def _bundle_error(code: str, message: str) -> str:
    return '[%s] %s' % (code, message)

_TABLE_ENTRY_FIELDS = (
    'seq', 'condition', 'output', 'is_enabled', 'effective_from', 'effective_to')
_DEF_DEP_FIELDS = ('seq', 'depends_on_key')

BUNDLE_V1_TOP_FIELDS: Tuple[str, ...] = (
    'bundle_version', 'kind', 'tables', 'definitions')
BUNDLE_V2_EXTRA_FIELDS: Tuple[str, ...] = (
    'variants', 'required_custom_fields', 'package')
BUNDLE_V2_TOP_FIELDS: Tuple[str, ...] = (
    BUNDLE_V1_TOP_FIELDS + BUNDLE_V2_EXTRA_FIELDS)


@dataclass(frozen=True)
class BundleSectionSpec:
    """bundle 顶层字段契约：字段来源由 owner 派生，禁止函数内另写白名单。"""

    field: str
    kind: str
    required: bool
    source: str
    item_fields: Optional[Tuple[str, ...]] = None


def _variant_item_fields_live() -> Tuple[str, ...]:
    spec = RULE_TARGETS.get('decision_variant')
    if not spec:
        raise ValueError(
            'variants 字段 owner 未注册: RULE_TARGETS[decision_variant]')
    return tuple(spec.get('key_fields') or ()) + tuple(
        spec.get('value_fields') or ())


def _snapshot_variant_fields() -> Optional[Tuple[str, ...]]:
    try:
        return _variant_item_fields_live()
    except ValueError:
        return None


BUNDLE_SPECS: Dict[int, Dict[str, Any]] = {
    1: {
        'version': 1,
        'kind': BUNDLE_KIND,
        'top_fields': BUNDLE_V1_TOP_FIELDS,
        'sections': (
            BundleSectionSpec(
                field='tables', kind='array', required=True,
                source='RULE_TARGETS:decision_table'),
            BundleSectionSpec(
                field='definitions', kind='array', required=True,
                source='RULE_TARGETS:decision_definition'),
        ),
    },
    2: {
        'version': 2,
        'kind': BUNDLE_KIND,
        'top_fields': BUNDLE_V2_TOP_FIELDS,
        'sections': (
            BundleSectionSpec(
                field='tables', kind='array', required=True,
                source='RULE_TARGETS:decision_table'),
            BundleSectionSpec(
                field='definitions', kind='array', required=True,
                source='RULE_TARGETS:decision_definition'),
            BundleSectionSpec(
                field='variants', kind='array', required=False,
                source='RULE_TARGETS:decision_variant',
                item_fields=_snapshot_variant_fields()),
            BundleSectionSpec(
                field='required_custom_fields', kind='array', required=False,
                source='rule_custom_fields.BUNDLE_REQUIRED_FIELDS',
                item_fields=tuple(rule_custom_fields.BUNDLE_REQUIRED_FIELDS)),
            BundleSectionSpec(
                field='package', kind='object', required=False,
                source='rule_package.PACKAGE_MANIFEST_FIELDS',
                item_fields=tuple(rule_package.PACKAGE_MANIFEST_FIELDS)),
        ),
    },
}


def bundle_spec(version: int) -> Dict[str, Any]:
    spec = BUNDLE_SPECS.get(version)
    if spec is None:
        raise KeyError(version)
    return spec


def bundle_section_item_fields(section: str) -> Tuple[str, ...]:
    """v2 段元素字段的实时 owner 派生（校验用；与 BUNDLE_SPECS 快照做审计比对）。"""
    if section == 'variants':
        return _variant_item_fields_live()
    if section == 'required_custom_fields':
        return tuple(rule_custom_fields.BUNDLE_REQUIRED_FIELDS)
    if section == 'package':
        return tuple(rule_package.PACKAGE_MANIFEST_FIELDS)
    raise KeyError(section)


def _bundle_version_of(bundle: Mapping[str, Any]) -> Optional[int]:
    raw = bundle.get('bundle_version')
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw if raw in BUNDLE_SPECS else None


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False,
                      separators=(',', ':'), default=str)


def canonical_serialize(bundle: Mapping[str, Any]) -> str:
    """bundle canonical JSON 序列化（spec §13.3 接口名）。"""
    return canonical_json(bundle)


def bundle_hash(bundle: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        canonical_json(bundle).encode('utf-8')).hexdigest()


def _parse_json(raw: Any, default: Any) -> Any:
    if raw is None or raw == '':
        return default
    if isinstance(raw, (dict, list, int, float, bool)):
        return raw
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError):
        return raw


def _bool_enabled(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ('', '0', 'false', 'no', 'off')
    if value is None:
        return True
    return bool(value)


def _normalize_export_condition(value: Any) -> Any:
    if value is None or value == '':
        return None
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = value
    else:
        parsed = value
    try:
        return normalize_condition(parsed)
    except (TypeError, ValueError):
        return parsed


def _previous_ids_list(value: Any) -> List[str]:
    if value in (None, ''):
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            parsed = [part.strip() for part in value.split(',') if part.strip()]
        value = parsed
    try:
        return list(normalize_previous_ids(value))
    except ValueError:
        return [str(item).strip() for item in (value or []) if str(item).strip()]


def _entry_to_bundle(row: Mapping[str, Any]) -> Dict[str, Any]:
    condition = _parse_json(
        row.get('condition_json', row.get('condition')), None)
    output = _parse_json(
        row.get('output_json', row.get('output')), {})
    enabled = row.get('is_enabled', row.get('enabled', True))
    return {
        'seq': int(row.get('seq') or 0),
        'condition': _normalize_export_condition(condition),
        'output': output if isinstance(output, (dict, list)) else {},
        'is_enabled': _bool_enabled(enabled),
        'effective_from': row.get('effective_from'),
        'effective_to': row.get('effective_to'),
    }


def _sort_entries(entries: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    items = [dict(item) for item in entries]
    return sorted(items, key=lambda item: (
        int(item.get('seq') or 0), canonical_json(item)))


def _header_values(target: str, source: Mapping[str, Any]) -> Dict[str, Any]:
    spec = RULE_TARGETS[target]
    item: Dict[str, Any] = {}
    for key in spec['key_fields']:
        item[key] = source.get(key)
    for field in spec['value_fields']:
        raw = source.get(field)
        if field == 'previous_ids':
            item[field] = _previous_ids_list(raw)
        else:
            item[field] = raw
    return item


def _table_item_from_loaded(loaded: Mapping[str, Any]) -> Dict[str, Any]:
    item = _header_values('decision_table', loaded)
    item['entries'] = _sort_entries([
        _entry_to_bundle(entry)
        for entry in (loaded.get('entries') or [])
        if isinstance(entry, Mapping)
    ])
    return item


def _definition_item_from_loaded(loaded: Mapping[str, Any]) -> Dict[str, Any]:
    item = _header_values('decision_definition', loaded)
    deps = []
    for dep in (loaded.get('dependencies') or []):
        if not isinstance(dep, Mapping):
            continue
        deps.append({
            'seq': int(dep.get('seq') or 0),
            'depends_on_key': str(dep.get('depends_on_key') or ''),
        })
    item['dependencies'] = sorted(
        deps, key=lambda dep: (dep['seq'], dep['depends_on_key']))
    return item


def _variant_item_from_loaded(loaded: Mapping[str, Any]) -> Dict[str, Any]:
    item = _header_values('decision_variant', loaded)
    return item


def _bundle_item_from_loaded(target: str,
                             loaded: Mapping[str, Any]) -> Dict[str, Any]:
    if target == 'decision_table':
        return _table_item_from_loaded(loaded)
    if target == 'decision_variant':
        return _variant_item_from_loaded(loaded)
    return _definition_item_from_loaded(loaded)


def _canonical_bundle_item(target: str, item: Mapping[str, Any]) -> Dict[str, Any]:
    """把输入 bundle item 归一为与导出一致的比较形态（纯逻辑）。"""
    normalized = _header_values(target, item)
    if target == 'decision_variant':
        return normalized
    if target == 'decision_table':
        entries = []
        for raw in (item.get('entries') or []):
            if not isinstance(raw, Mapping):
                continue
            entries.append(_entry_to_bundle({
                'seq': raw.get('seq'),
                'condition': raw.get('condition', raw.get('condition_json')),
                'output': raw.get('output', raw.get('output_json')),
                'is_enabled': raw.get('is_enabled', raw.get('enabled', True)),
                'effective_from': raw.get('effective_from'),
                'effective_to': raw.get('effective_to'),
            }))
        normalized['entries'] = _sort_entries(entries)
    else:
        deps = []
        for raw in (item.get('dependencies') or []):
            if not isinstance(raw, Mapping):
                continue
            deps.append({
                'seq': int(raw.get('seq') or 0),
                'depends_on_key': str(raw.get('depends_on_key') or ''),
            })
        normalized['dependencies'] = sorted(
            deps, key=lambda dep: (dep['seq'], dep['depends_on_key']))
    return normalized


def _pick_rows(data_source, table: str, natural_key: str,
               names: Optional[Sequence[str]] = None) -> Dict[str, Dict[str, Any]]:
    from meta.core.tenant_sql_guard import tenant_scoped_query

    try:
        rows = tenant_scoped_query(
            data_source,
            'SELECT * FROM %s WHERE status IN (\'active\', \'draft\') '
            'ORDER BY id DESC' % table,
            ()) or []
    except Exception:  # noqa: BLE001 - 旧库/未迁移无该表时按空集处理
        rows = []
    wanted = set(str(item) for item in names) if names is not None else None
    picked: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        key = str(row.get(natural_key) or '')
        if not key or (wanted is not None and key not in wanted):
            continue
        existing = picked.get(key)
        if existing is None:
            picked[key] = dict(row)
        elif (str(row.get('status') or '') == 'active'
              and str(existing.get('status') or '') != 'active'):
            picked[key] = dict(row)
    return picked


def export_bundle(
        data_source, *,
        tables: Optional[Sequence[str]] = None,
        definitions: Optional[Sequence[str]] = None,
        bundle_version: int = BUNDLE_VERSION) -> Dict[str, Any]:
    """从当前 active（无 active 时 draft）导出确定性 bundle。"""
    from meta.services.rule_config_publish_service import (
        RuleConfigPublishService,
    )

    if bundle_version not in BUNDLE_SPECS:
        raise ValueError(_bundle_error(
            RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION,
            'bundle_version 必须是 %s 之一' % sorted(BUNDLE_SPECS)))
    service = RuleConfigPublishService(data_source=data_source)
    bundle: Dict[str, Any] = {
        'bundle_version': bundle_version,
        'kind': BUNDLE_KIND,
        'tables': [],
        'definitions': [],
    }
    if bundle_version == 2:
        bundle['variants'] = []
        bundle['required_custom_fields'] = []
    table_rows = _pick_rows(data_source, 'decision_tables', 'code', tables)
    for code in sorted(table_rows):
        loaded = service._load('decision_table', table_rows[code]['id'])
        if loaded:
            bundle['tables'].append(_table_item_from_loaded(loaded))
    def_rows = _pick_rows(
        data_source, 'decision_definitions', 'key', definitions)
    for key in sorted(def_rows):
        loaded = service._load('decision_definition', def_rows[key]['id'])
        if loaded:
            bundle['definitions'].append(_definition_item_from_loaded(loaded))
    if bundle_version == 2:
        variant_rows = _pick_rows(
            data_source, 'decision_variants', 'code')
        for code in sorted(variant_rows):
            loaded = service._load(
                'decision_variant', variant_rows[code]['id'])
            if loaded:
                bundle.setdefault('variants', []).append(
                    _variant_item_from_loaded(loaded))
        bundle['required_custom_fields'] = _derive_required_custom_fields(
            bundle, data_source)
    return bundle


def _bundle_custom_field_refs(bundle: Mapping[str, Any]) -> set:
    """从待导出/待校验规则（decision_table entries）派生 (object_id, field_id) 引用。"""
    refs = set()
    for table in bundle.get('tables') or []:
        if not isinstance(table, Mapping):
            continue
        object_id = str(table.get('object_id') or '').strip()
        if not object_id:
            continue
        for entry in table.get('entries') or []:
            if not isinstance(entry, Mapping):
                continue
            for key in ('condition', 'output'):
                for field_id in rule_custom_fields.referenced_field_ids(
                        entry.get(key)):
                    if rule_custom_fields.is_valid_field_id(field_id):
                        refs.add((object_id, field_id))
    return refs


def _derive_required_custom_fields(
        bundle: Mapping[str, Any],
        data_source=None,
) -> List[Dict[str, Any]]:
    """M9b-2：required_custom_fields 从规则实际引用派生（不靠人工声明）。"""
    refs = _bundle_custom_field_refs(bundle)
    if not refs:
        return []
    rows_by_object: Dict[str, Dict[str, Dict[str, Any]]] = {}
    if data_source is not None:
        try:
            from meta.services.rule_custom_field_service import (
                RuleCustomFieldService,
            )
            service = RuleCustomFieldService(data_source)
            for object_id in sorted({item[0] for item in refs}):
                rows_by_object[object_id] = {
                    row.get('field_id'): row
                    for row in service.list_fields(
                        object_id, include_inactive=True, include_draft=True)
                }
        except Exception:  # noqa: BLE001 - 导出阶段无 DB 元数据时保留占位
            rows_by_object = {}
    result: List[Dict[str, Any]] = []
    for object_id, field_id in sorted(refs):
        row = (rows_by_object.get(object_id) or {}).get(field_id)
        if row is None:
            for candidate in (rows_by_object.get(object_id) or {}).values():
                if field_id in (candidate.get('previous_ids') or []):
                    row = candidate
                    break
        result.append({
            'object_id': object_id,
            'field_id': field_id,
            'data_type': str((row or {}).get('data_type') or 'string'),
        })
    return result


def _validate_required_custom_fields(
        bundle: Mapping[str, Any],
        data_source,
        errors: List[str],
) -> None:
    """校验 required_custom_fields 与规则引用一致，且目标端字段存在/active/类型兼容。"""
    required_fields = bundle.get('required_custom_fields')
    if not isinstance(required_fields, list):
        return
    actual = []
    for item in required_fields:
        if not isinstance(item, Mapping):
            continue
        object_id = str(item.get('object_id') or '').strip()
        field_id = str(item.get('field_id') or '').strip()
        if object_id and field_id:
            actual.append((object_id, field_id))
    expected = _bundle_custom_field_refs(bundle)
    missing = sorted(expected - set(actual))
    extra = sorted(set(actual) - expected)
    if missing or extra:
        errors.append(_bundle_error(
            RULE_MODEL_BUNDLE_INVALID,
            'required_custom_fields 与规则实际引用不一致'
            '（missing=%s, extra=%s）'
            % ([('%s.%s' % pair) for pair in missing],
               [('%s.%s' % pair) for pair in extra])))
    if data_source is None:
        return
    try:
        from meta.services.rule_custom_field_service import (
            RuleCustomFieldService,
        )
        service = RuleCustomFieldService(data_source)
        for index, item in enumerate(required_fields):
            if not isinstance(item, Mapping):
                continue
            object_id = str(item.get('object_id') or '').strip()
            field_id = str(item.get('field_id') or '').strip()
            data_type = str(item.get('data_type') or '').strip().lower()
            row = service.get_field(
                object_id, field_id, include_inactive=True)
            if row is None:
                errors.append(_bundle_error(
                    rule_custom_fields.RULE_CUSTOM_FIELD_MISSING,
                    'required_custom_fields[%d] 字段不存在: %s.%s'
                    % (index, object_id, field_id)))
                continue
            if row.get('status') != 'active':
                errors.append(_bundle_error(
                    rule_custom_fields.RULE_CUSTOM_FIELD_INCOMPATIBLE,
                    'required_custom_fields[%d] 字段 %s.%s 状态为 %r（需 active）'
                    % (index, object_id, field_id, row.get('status'))))
            resolved_type = str(row.get('data_type') or '').strip().lower()
            if data_type and data_type != resolved_type:
                errors.append(_bundle_error(
                    rule_custom_fields.RULE_CUSTOM_FIELD_INCOMPATIBLE,
                    'required_custom_fields[%d] 字段 %s.%s 类型不兼容'
                    '（bundle=%s, 目标=%s）'
                    % (index, object_id, field_id, data_type, resolved_type)))
    except Exception as exc:  # noqa: BLE001 - 校验阶段 DB 不可用不误报缺失
        if 'no such table' not in str(exc).lower():
            raise


def _has_db_row(data_source, sql: str, params: tuple = ()) -> bool:
    if data_source is None:
        return False
    try:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        return bool(tenant_scoped_query(data_source, sql, params) or [])
    except Exception:  # noqa: BLE001
        return False


def _validate_bundle_definitions(
        definitions: Sequence[Mapping[str, Any]],
        table_codes: set, data_source, errors: List[str]) -> None:
    from meta.core.rule_keys import RULE_TYPES
    from meta.core.rule_type_registry import RULE_TYPE_SPECS

    keys = [str(item.get('key') or '') for item in definitions]
    key_set = set(keys)
    valid_rule_types = set(RULE_TYPES) | {spec.id for spec in RULE_TYPE_SPECS}
    graph: Dict[str, List[str]] = {}
    for index, item in enumerate(definitions):
        path = 'definitions[%d]' % index
        key = str(item.get('key') or '')
        source_kind = str(item.get('source_kind') or '')
        if source_kind not in VALID_SOURCE_KINDS:
            errors.append(
                '[DECISION_SOURCE_INVALID] %s.source_kind 非法: %r'
                % (path, source_kind))
        table_code = str(item.get('source_table_code') or '')
        object_id = str(item.get('source_object_id') or '')
        rule_type = str(item.get('source_rule_type') or '')
        key_prefix = str(item.get('source_rule_key_prefix') or '')
        if source_kind == 'decision_table':
            if not table_code:
                errors.append(path + '.source_table_code 不能为空')
            elif table_code not in table_codes and not _has_db_row(
                    data_source,
                    "SELECT id FROM decision_tables WHERE code = ? "
                    "AND status IN ('active', 'draft') LIMIT 1",
                    (table_code,)):
                errors.append(
                    '[DECISION_SOURCE_TABLE_UNKNOWN] %s: %s'
                    % (path, table_code))
            if object_id or rule_type or key_prefix:
                errors.append(path + ': decision_table 来源不得填写 rule_set 列')
        elif source_kind == 'rule_set':
            if not object_id:
                errors.append(path + '.source_object_id 不能为空')
            else:
                try:
                    from meta.core.models import registry
                    if registry.get(object_id) is None:
                        errors.append(
                            '[DECISION_SOURCE_OBJECT_UNKNOWN] %s: %s'
                            % (path, object_id))
                except Exception:  # noqa: BLE001
                    pass
            if bool(rule_type) == bool(key_prefix):
                errors.append(
                    '[DECISION_SOURCE_INVALID] %s: source_rule_type 与 '
                    'source_rule_key_prefix 必须且只能填一个' % path)
            elif rule_type and rule_type not in valid_rule_types:
                errors.append(
                    '[DECISION_SOURCE_INVALID] %s: source_rule_type 非法: %s'
                    % (path, rule_type))
            if table_code:
                errors.append(
                    '[DECISION_SOURCE_INVALID] %s: rule_set 来源不得填写 '
                    'source_table_code' % path)
        deps: List[str] = []
        seen = set()
        for dep_index, dep in enumerate(item.get('dependencies') or []):
            if not isinstance(dep, Mapping):
                errors.append('%s.dependencies[%d] 必须是对象'
                              % (path, dep_index))
                continue
            dep_key = str(dep.get('depends_on_key') or '').strip()
            if not dep_key:
                errors.append('%s.dependencies[%d] 不能为空'
                              % (path, dep_index))
                continue
            if dep_key == key:
                errors.append('[DECISION_DEP_CYCLE] %s 不能依赖自身' % key)
                continue
            if dep_key in seen:
                errors.append('[DECISION_DEP_DUPLICATE] %s 重复依赖 %s'
                              % (key, dep_key))
                continue
            seen.add(dep_key)
            deps.append(dep_key)
            if dep_key not in key_set and data_source is not None:
                try:
                    from meta.core.tenant_sql_guard import tenant_scoped_query
                    dep_rows = tenant_scoped_query(
                        data_source,
                        "SELECT status FROM decision_definitions WHERE key = ? "
                        "ORDER BY id DESC", (dep_key,)) or []
                except Exception:  # noqa: BLE001
                    dep_rows = []
                statuses = [str(row.get('status') or '') for row in dep_rows]
                if not statuses:
                    errors.append('[DECISION_DEP_UNKNOWN] %s 依赖不存在: %s'
                                  % (key, dep_key))
                elif not any(status in ('active', 'draft')
                             for status in statuses):
                    errors.append('[DECISION_DEP_DISABLED] %s 依赖已停用: %s'
                                  % (key, dep_key))
        graph[key] = deps

    # 跨 bundle 与本地 DB 合并依赖图后做环检测（bundle 覆盖同键定义）
    merged_graph: Dict[str, List[str]] = {}
    if data_source is not None:
        try:
            from meta.core.tenant_sql_guard import tenant_scoped_query
            def_rows = tenant_scoped_query(
                data_source, 'SELECT id, key FROM decision_definitions', ()) or []
            owner_by_id = {row.get('id'): str(row.get('key') or '')
                           for row in def_rows if row.get('key')}
            for owner in owner_by_id.values():
                merged_graph.setdefault(owner, [])
            dep_rows = tenant_scoped_query(
                data_source,
                'SELECT decision_id, depends_on_key FROM decision_dependencies '
                'ORDER BY decision_id ASC, seq ASC, id ASC', ()) or []
            for row in dep_rows:
                owner = owner_by_id.get(row.get('decision_id'))
                dep_key = str(row.get('depends_on_key') or '')
                if owner and dep_key and dep_key not in merged_graph[owner]:
                    merged_graph[owner].append(dep_key)
        except Exception:  # noqa: BLE001
            merged_graph = {}
    for key, deps in graph.items():
        if key:
            merged_graph[key] = list(deps)

    visiting, visited = set(), set()

    def _visit(node: str) -> bool:
        if node in visited:
            return False
        if node in visiting:
            return True
        visiting.add(node)
        for nxt in merged_graph.get(node, []):
            if _visit(nxt):
                return True
        visiting.remove(node)
        visited.add(node)
        return False

    for key in keys:
        if key and _visit(key):
            errors.append('[DECISION_DEP_CYCLE] 命名决策依赖成环')
            break


def _validate_previous_ids(
        target: str, key: str, item: Mapping[str, Any],
        all_keys: set, data_source, errors: List[str]) -> None:
    spec = RULE_TARGETS.get(target) or {}
    table = spec.get('table')
    natural = spec.get('natural_key')
    if not table or not natural:
        return
    raw = item.get('previous_ids')
    try:
        aliases = normalize_previous_ids(raw)
    except ValueError as exc:
        errors.append('%s previous_ids 非法: %s' % (key, exc))
        return
    if key and key in aliases:
        errors.append('[RULE_KEY_PREVIOUS_INVALID] %s previous_ids 不能包含当前键'
                      % key)
    if len(set(aliases)) != len(aliases):
        errors.append('[RULE_KEY_PREVIOUS_INVALID] %s previous_ids 重复' % key)
    if data_source is None:
        return
    try:
        from meta.core.tenant_sql_guard import tenant_scoped_query
        rows = tenant_scoped_query(
            data_source,
            'SELECT %s AS natural_key, status, previous_ids FROM %s '
            'WHERE previous_ids IS NOT NULL' % (natural, table), ()) or []
        current_rows = tenant_scoped_query(
            data_source,
            'SELECT previous_ids FROM %s WHERE %s = ? '
            "AND status IN ('active', 'draft')" % (table, natural),
            (key,)) or []
    except Exception:  # noqa: BLE001
        rows = []
        current_rows = []
    # 已存在键的别名只允许追加，不允许删除/改写既有别名
    if current_rows:
        existing_aliases = set(_previous_ids_list(
            current_rows[0].get('previous_ids')))
        removed = existing_aliases - set(aliases)
        if removed:
            errors.append(
                '[RULE_KEY_PREVIOUS_CONFLICT] %s previous_ids 不允许删除既有别名: %s'
                % (key, sorted(removed)))
    if not aliases and data_source is not None:
        try:
            from meta.core.tenant_sql_guard import tenant_scoped_query
            existing_rows = tenant_scoped_query(
                data_source,
                'SELECT status FROM %s WHERE %s = ?' % (table, natural),
                (key,)) or []
        except Exception:  # noqa: BLE001
            existing_rows = []
        if existing_rows and not any(
                str(row.get('status') or '') in ('active', 'draft')
                for row in existing_rows):
            errors.append(
                '[RULE_KEY_REUSED] %s 已发布并停用的键不得复用，'
                '请改用新键并声明 previous_ids' % key)
    alias_set = set(aliases)
    for row in rows:
        owner = str(row.get('natural_key') or '')
        existing_aliases = set(_previous_ids_list(row.get('previous_ids')))
        if key and key in existing_aliases and owner != key:
            errors.append(
                '[RULE_KEY_ALIAS_REUSED] %s 已被历史别名占用，不得复用' % key)
            continue
        if owner == key:
            continue
        conflict = alias_set & existing_aliases
        if conflict or owner in alias_set:
            errors.append(
                '[RULE_KEY_PREVIOUS_CONFLICT] %s previous_ids 冲突: %s'
                % (key, sorted(conflict or {owner})))
    for alias in aliases:
        if alias in all_keys:
            errors.append('[RULE_KEY_PREVIOUS_CONFLICT] %s alias 被当前 bundle 键占用: %s'
                          % (key, alias))
        elif not _has_db_row(
                data_source,
                'SELECT id FROM %s WHERE %s = ? LIMIT 1' % (table, natural),
                (alias,)):
            errors.append('[RULE_KEY_PREVIOUS_UNKNOWN] %s previous_ids 键不存在: %s'
                          % (key, alias))


def _validate_bundle_v2_sections(
        bundle: Mapping[str, Any], errors: List[str]) -> None:
    """bundle v2 可选段结构校验（字段白名单由 owner 实时派生）。"""
    variants = bundle.get('variants')
    if variants is not None:
        if not isinstance(variants, list):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID, 'variants 必须是数组'))
        else:
            try:
                allowed = set(bundle_section_item_fields('variants'))
            except ValueError as exc:
                allowed = set()
                if variants:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID, str(exc)))
                    # 保留 owner 缺失关键词供调用方/测试识别
            codes = set()
            for index, item in enumerate(variants):
                path = 'variants[%d]' % index
                if not isinstance(item, Mapping):
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID, path + ' 必须是对象'))
                    continue
                if allowed:
                    unknown = set(item) - allowed
                    if unknown:
                        errors.append(_bundle_error(
                            RULE_MODEL_BUNDLE_INVALID,
                            '%s 含未知字段: %s' % (path, sorted(unknown))))
                code = str(item.get('code') or '')
                if not code or not re.match(r'^[a-z][a-z0-9_]*$', code):
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_KEY_INVALID,
                        '%s code 必须是小写 slug: %r' % (path, code)))
                elif code in codes:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        '%s code 重复: %s' % (path, code)))
                if code:
                    codes.add(code)

    required_fields = bundle.get('required_custom_fields')
    if required_fields is not None:
        if not isinstance(required_fields, list):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                'required_custom_fields 必须是数组'))
        else:
            allowed = set(rule_custom_fields.BUNDLE_REQUIRED_FIELDS)
            seen = set()
            for index, item in enumerate(required_fields):
                path = 'required_custom_fields[%d]' % index
                if not isinstance(item, Mapping):
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID, path + ' 必须是对象'))
                    continue
                unknown = set(item) - allowed
                if unknown:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        '%s 含未知字段: %s' % (path, sorted(unknown))))
                missing = [
                    field for field in allowed
                    if not str(item.get(field) or '').strip()]
                if missing:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        '%s 缺少字段: %s' % (path, sorted(missing))))
                    continue
                key = (str(item.get('object_id')), str(item.get('field_id')))
                if key in seen:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        '%s 重复: %s.%s' % (path, key[0], key[1])))
                seen.add(key)

    package = bundle.get('package')
    if package is not None:
        if not isinstance(package, Mapping):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID, 'package 必须是对象'))
        else:
            allowed = set(rule_package.PACKAGE_MANIFEST_FIELDS)
            unknown = set(package) - allowed
            if unknown:
                errors.append(_bundle_error(
                    RULE_MODEL_BUNDLE_INVALID,
                    'package 含未知字段: %s' % sorted(unknown)))
            missing = [
                field for field in ('publisher', 'package_id', 'version',
                                    'layer')
                if not str(package.get(field) or '').strip()]
            if missing:
                errors.append(_bundle_error(
                    RULE_MODEL_BUNDLE_INVALID,
                    'package 缺少字段: %s' % sorted(missing)))
            layer = str(package.get('layer') or '')
            if layer and layer not in rule_package.PACKAGE_LAYERS:
                errors.append(_bundle_error(
                    RULE_MODEL_BUNDLE_INVALID,
                    'package.layer 非法: %r' % layer))
            raw_version = str(package.get('version') or '')
            if raw_version:
                try:
                    rule_package.parse_version(raw_version)
                except ValueError as exc:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID, str(exc)))
            requires = package.get('requires')
            if requires is not None:
                if not isinstance(requires, list):
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        'package.requires 必须是数组'))
                else:
                    req_allowed = set(rule_package.PACKAGE_REQUIRES_FIELDS)
                    for index, req in enumerate(requires):
                        path = 'package.requires[%d]' % index
                        if not isinstance(req, Mapping):
                            errors.append(_bundle_error(
                                RULE_MODEL_BUNDLE_INVALID,
                                path + ' 必须是对象'))
                            continue
                        extra = set(req) - req_allowed
                        if extra:
                            errors.append(_bundle_error(
                                RULE_MODEL_BUNDLE_INVALID,
                                '%s 含未知字段: %s'
                                % (path, sorted(extra))))
                        for field in ('publisher', 'package_id',
                                      'version_constraint'):
                            if not str(req.get(field) or '').strip():
                                errors.append(_bundle_error(
                                    RULE_MODEL_BUNDLE_INVALID,
                                    '%s 缺少 %s' % (path, field)))
                        constraint = str(req.get('version_constraint') or '')
                        if constraint:
                            try:
                                rule_package.parse_version_constraint(constraint)
                            except ValueError as exc:
                                errors.append(_bundle_error(
                                    RULE_MODEL_BUNDLE_INVALID, str(exc)))


def _bundle_target_available(
        target_type: str, key: str, table_codes: set, def_keys: set,
        data_source) -> bool:
    if target_type == 'decision_table':
        if key in table_codes:
            return True
    elif target_type == 'decision_definition':
        if key in def_keys:
            return True
    else:
        return True
    spec = RULE_TARGETS.get(target_type) or {}
    table = spec.get('table')
    column = spec.get('natural_key')
    if not table or not column:
        return True
    return _has_db_row(
        data_source,
        'SELECT id FROM %s WHERE %s = ? '
        "AND status IN ('active', 'draft') LIMIT 1" % (table, column),
        (key,))


def _validate_bundle_variants(
        normalized_variants: Sequence[Tuple[int, str, Dict[str, Any]]],
        table_codes: set, def_keys: set, data_source,
        errors: List[str]) -> None:
    """bundle v2 variants：复用 rule_customization owner 校验（§15.1.2/§15.7）。"""
    from meta.core import rule_customization as rc

    active_rows: List[Dict[str, Any]] = []
    if data_source is not None:
        try:
            from meta.core.tenant_sql_guard import tenant_scoped_query
            active_rows = list(tenant_scoped_query(
                data_source,
                "SELECT * FROM decision_variants WHERE status = 'active'",
                ()) or [])
        except Exception:  # noqa: BLE001
            active_rows = []
    for index, path, normalized in normalized_variants:
        for error_code, message in rc.validate_variant_payload(normalized):
            errors.append(_bundle_error(error_code, '%s: %s' % (path, message)))
        if not str(normalized.get('name') or '').strip():
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID, '%s 缺少 name' % path))
        target_type = str(normalized.get('target_type') or '')
        if target_type in rc.VARIANT_TARGET_TYPES:
            for role in ('base_key', 'variant_key'):
                key = str(normalized.get(role) or '').strip()
                if key and not _bundle_target_available(
                        target_type, key, table_codes, def_keys, data_source):
                    errors.append(_bundle_error(
                        rc.RULE_VARIANT_TARGET_UNAVAILABLE,
                        '%s: %s 目标不存在: %s' % (path, role, key)))
        for other_index, other_path, other in normalized_variants:
            if other_index <= index:
                continue
            if rc.variants_conflict(normalized, other):
                errors.append(_bundle_error(
                    rc.RULE_VARIANT_SCOPE_CONFLICT,
                    '%s 与 %s 作用域/生效期/优先级冲突' % (path, other_path)))
        for row in active_rows:
            if rc.variants_conflict(normalized, row):
                errors.append(_bundle_error(
                    rc.RULE_VARIANT_SCOPE_CONFLICT,
                    '%s 与已有 active 变体 %s 冲突'
                    % (path, row.get('code'))))


def validate_bundle(
        bundle: Any, *,
        data_source=None,
        overlap_mode: Optional[str] = None,
        allowlist: Optional[Mapping[str, Mapping[str, Any]]] = None,
        ) -> Dict[str, List[str]]:
    """只读校验 bundle：结构 + 编译器 + 定义图/来源/别名；零 DB 写。"""
    from meta.services.rule_config_publish_service import (
        RuleConfigPublishService,
    )

    errors: List[str] = []
    warnings: List[str] = []
    if not isinstance(bundle, Mapping):
        return {
            'errors': [_bundle_error(
                RULE_MODEL_BUNDLE_INVALID, 'bundle 顶层必须是 JSON 对象')],
            'warnings': [],
        }
    if bundle.get('kind') != BUNDLE_KIND:
        errors.append(_bundle_error(
            RULE_MODEL_BUNDLE_INVALID, 'kind 必须是 %s' % BUNDLE_KIND))
    version = _bundle_version_of(bundle)
    if version is None:
        errors.append(_bundle_error(
            RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION,
            'bundle_version 必须是 %s 之一' % sorted(BUNDLE_SPECS)))
    else:
        unknown_top = set(bundle) - set(BUNDLE_SPECS[version]['top_fields'])
        if unknown_top:
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                'bundle 含未知顶层字段: %s' % sorted(unknown_top)))
    tables = bundle.get('tables')
    definitions = bundle.get('definitions')
    if not isinstance(tables, list):
        errors.append(_bundle_error(
            RULE_MODEL_BUNDLE_INVALID, 'tables 必须是数组'))
        tables = []
    if not isinstance(definitions, list):
        errors.append(_bundle_error(
            RULE_MODEL_BUNDLE_INVALID, 'definitions 必须是数组'))
        definitions = []
    if version == 2:
        _validate_bundle_v2_sections(bundle, errors)
        _validate_required_custom_fields(bundle, data_source, errors)

    if allowlist is None:
        try:
            allowlist = load_overlap_allowlist()
        except OverlapAllowlistError as exc:
            errors.append('[RULE_OVERLAP_ALLOWLIST_INVALID] %s' % exc)
            allowlist = {}
    mode = resolve_overlap_mode(
        domain='decision_table', explicit=overlap_mode)

    service = RuleConfigPublishService(data_source=data_source)
    table_spec = RULE_TARGETS['decision_table']
    def_spec = RULE_TARGETS['decision_definition']
    table_keys = [key for key in table_spec['key_fields']]
    table_allowed = set(table_keys) | set(table_spec['value_fields']) | {'entries'}
    entry_allowed = set(_TABLE_ENTRY_FIELDS)

    # M9b-2：bundle 内 required_custom_fields 作为编译期目标端自定义字段契约
    custom_fields_by_object: Dict[str, List[Dict[str, Any]]] = {}
    custom_field_service = None
    if data_source is not None:
        try:
            from meta.services.rule_custom_field_service import (
                RuleCustomFieldService,
            )
            custom_field_service = RuleCustomFieldService(data_source)
        except Exception:  # noqa: BLE001
            custom_field_service = None
    for raw_item in bundle.get('required_custom_fields') or []:
        if not isinstance(raw_item, Mapping):
            continue
        object_id = str(raw_item.get('object_id') or '').strip()
        field_id = str(raw_item.get('field_id') or '').strip()
        if not object_id or not field_id:
            continue
        row = dict(raw_item)
        row.setdefault('status', 'active')
        if custom_field_service is not None:
            db_row = custom_field_service.get_field(
                object_id, field_id, include_inactive=True)
            if db_row is None or db_row.get('status') != 'active':
                continue
            row = db_row
        custom_fields_by_object.setdefault(object_id, []).append(row)

    table_codes = set()
    normalized_tables: List[Dict[str, Any]] = []
    for index, item in enumerate(tables):
        path = 'tables[%d]' % index
        if not isinstance(item, Mapping):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID, path + ' 必须是对象'))
            continue
        unknown = set(item) - table_allowed
        if unknown:
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                '%s 含未知字段: %s' % (path, sorted(unknown))))
        code = str(item.get('code') or '')
        if code and not re.match(r'^[a-z][a-z0-9_]*$', code):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_KEY_INVALID,
                '%s code 必须是小写 slug: %s' % (path, code)))
        if code in table_codes:
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                '%s code 重复: %s' % (path, code)))
        if code:
            table_codes.add(code)
        for e_idx, entry in enumerate(item.get('entries') or []):
            if isinstance(entry, Mapping):
                extra = set(entry) - entry_allowed
                if extra:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        '%s.entries[%d] 含未知字段: %s'
                        % (path, e_idx, sorted(extra))))
        normalized = service._normalize_decision('decision_table', dict(item))
        report = validate_table(
            normalized, normalized.get('entries') or [],
            custom_fields=custom_fields_by_object.get(
                str(normalized.get('object_id') or '')),
            overlap_mode=mode, allowlist=allowlist)
        for message in report.get('errors') or []:
            errors.append('%s: %s' % (path, message))
        for message in report.get('warnings') or []:
            warnings.append('%s: %s' % (path, message))
        normalized_tables.append(normalized)

    normalized_defs: List[Dict[str, Any]] = []
    def_allowed = set(def_spec['key_fields']) | set(
        def_spec['value_fields']) | {'dependencies'}
    def_keys = set()
    for index, item in enumerate(definitions):
        path = 'definitions[%d]' % index
        if not isinstance(item, Mapping):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID, path + ' 必须是对象'))
            continue
        unknown = set(item) - def_allowed
        if unknown:
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                '%s 含未知字段: %s' % (path, sorted(unknown))))
        key = str(item.get('key') or '')
        if key and not re.match(
                r'^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$', key):
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_KEY_INVALID,
                '%s key 必须是小写 slug（可含点分段）: %s' % (path, key)))
        if key in def_keys:
            errors.append(_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                '%s key 重复: %s' % (path, key)))
        if key:
            def_keys.add(key)
        for d_idx, dep in enumerate(item.get('dependencies') or []):
            if isinstance(dep, Mapping):
                extra = set(dep) - set(_DEF_DEP_FIELDS)
                if extra:
                    errors.append(_bundle_error(
                        RULE_MODEL_BUNDLE_INVALID,
                        '%s.dependencies[%d] 含未知字段: %s'
                        % (path, d_idx, sorted(extra))))
        normalized_defs.append(
            service._normalize_decision('decision_definition', dict(item)))

    _validate_bundle_definitions(
        normalized_defs, table_codes, data_source, errors)

    for normalized in normalized_tables:
        key = str(normalized.get('code') or '')
        if key:
            _validate_previous_ids(
                'decision_table', key, normalized, table_codes - {key},
                data_source, errors)
    for normalized in normalized_defs:
        key = str(normalized.get('key') or '')
        if key:
            _validate_previous_ids(
                'decision_definition', key, normalized, def_keys - {key},
                data_source, errors)
        for field in ('name', 'source_kind'):
            if not str(normalized.get(field) or '').strip():
                errors.append(_bundle_error(
                    RULE_MODEL_BUNDLE_INVALID, '%s 缺少 %s' % (key, field)))

    if version == 2:
        variant_codes = set()
        normalized_variants: List[Tuple[int, str, Dict[str, Any]]] = []
        for index, item in enumerate(bundle.get('variants') or []):
            if not isinstance(item, Mapping):
                continue
            path = 'variants[%d]' % index
            try:
                normalized = service._normalize(
                    'decision_variant', dict(item))
            except Exception as exc:  # noqa: BLE001 - owner 缺失/格式错误转结构化错误
                errors.append(_bundle_error(
                    RULE_MODEL_BUNDLE_INVALID,
                    '%s 归一失败: %s' % (path, exc)))
                continue
            if normalized.get('code'):
                variant_codes.add(str(normalized.get('code')))
            normalized_variants.append((index, path, normalized))
        _validate_bundle_variants(
            normalized_variants, table_codes, def_keys, data_source, errors)
        for _index, _path, normalized in normalized_variants:
            key = str(normalized.get('code') or '')
            if key:
                _validate_previous_ids(
                    'decision_variant', key, normalized,
                    variant_codes - {key}, data_source, errors)
    return {'errors': errors, 'warnings': warnings}


def _toposort_definitions(
        items: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    by_key = {str(item.get('key') or ''): item for item in items}
    result: List[Mapping[str, Any]] = []
    visiting, done = set(), set()

    def _visit(key: str) -> None:
        if key in done or key in visiting:
            return
        visiting.add(key)
        item = by_key.get(key)
        if item:
            for dep in item.get('dependencies') or []:
                if isinstance(dep, Mapping):
                    _visit(str(dep.get('depends_on_key') or ''))
            result.append(item)
        visiting.remove(key)
        done.add(key)

    for key in sorted(by_key):
        _visit(key)
    return result


def import_bundle(
        publish_service, bundle: Mapping[str, Any], *,
        user_id: Any = None, user_name: Optional[str] = None,
        overlap_mode: Optional[str] = None,
        allowlist: Optional[Mapping[str, Mapping[str, Any]]] = None,
        ) -> Dict[str, Any]:
    """校验后只写 draft；有效 active 不直接修改/删除，幂等 unchanged。"""
    report = validate_bundle(
        bundle, data_source=publish_service.ds,
        overlap_mode=overlap_mode, allowlist=allowlist)
    digest = bundle_hash(bundle)
    if report['errors']:
        return {
            'bundle_hash': digest,
            'status': 'invalid',
            'errors': report['errors'],
            'warnings': report['warnings'],
            'tables': [], 'definitions': [], 'variants': [],
        }
    if bundle.get('bundle_version') == 2 and bundle.get('package'):
        return {
            'bundle_hash': digest,
            'status': 'invalid',
            'errors': [_bundle_error(
                RULE_MODEL_BUNDLE_INVALID,
                'bundle v2 的 package 导入尚未启用（M9c Deferred，触发后开放）')],
            'warnings': report['warnings'],
            'tables': [], 'definitions': [], 'variants': [],
        }

    results: List[Dict[str, Any]] = []
    targets = [
        ('decision_table', 'code', 'tables'),
        ('decision_definition', 'key', 'definitions'),
    ]
    if bundle.get('bundle_version') == 2:
        targets.append(('decision_variant', 'code', 'variants'))
    for target, key_name, field in targets:
        raw_items = list(bundle.get(field) or [])
        if target == 'decision_definition':
            raw_items = list(_toposort_definitions(raw_items))
        else:
            raw_items = sorted(
                raw_items, key=lambda item: str(item.get(key_name) or ''))
        for raw in raw_items:
            key = str(raw.get(key_name) or '')
            canonical = canonical_json(
                _canonical_bundle_item(target, raw))
            baseline_rows = publish_service._active_rows(
                target, {key_name: key})
            baseline = None
            if baseline_rows:
                loaded = publish_service._load(
                    target, baseline_rows[0].get('id'))
                if loaded:
                    baseline = _bundle_item_from_loaded(target, loaded)
            if baseline is not None and \
                    canonical_json(baseline) == canonical:
                results.append({
                    'target': target, 'key': key, 'action': 'unchanged',
                    'status': 'active'})
                continue
            draft_row = publish_service._find_draft(target, {key_name: key})
            draft_id = None
            if draft_row:
                loaded = publish_service._load(
                    target, draft_row.get('id'))
                if loaded:
                    draft_item = _bundle_item_from_loaded(target, loaded)
                    if canonical_json(draft_item) == canonical:
                        results.append({
                            'target': target, 'key': key,
                            'action': 'unchanged', 'status': 'draft',
                            'draft_id': draft_row.get('id')})
                        continue
                draft_id = draft_row.get('id')
            envelope = publish_service.save_draft(
                target, dict(raw), user_id=user_id, user_name=user_name,
                audit_extra={
                    'rule_model_bundle_hash': digest,
                    'importer': user_name or user_id,
                })
            results.append({
                'target': target,
                'key': key,
                'action': 'updated' if (baseline is not None or draft_id)
                else 'created',
                'status': 'draft',
                'draft_id': envelope.get('id') or envelope.get('draft_id'),
            })
    return {
        'bundle_hash': digest,
        'status': 'ok',
        'errors': [],
        'warnings': report['warnings'],
        'tables': [item for item in results if item['target'] == 'decision_table'],
        'definitions': [
            item for item in results if item['target'] == 'decision_definition'],
        'variants': [
            item for item in results if item['target'] == 'decision_variant'],
    }
