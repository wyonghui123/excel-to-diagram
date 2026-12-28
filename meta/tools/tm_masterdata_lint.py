# -*- coding: utf-8 -*-
"""TM 主数据静态 lint（MD-T10）。

规则编号：
  TM-1..TM-8   业务/SSOT 围栏（对应 spec 规则 1–8）
  MDM-9..14    MDM 元数据模型驱动门禁（对应 spec 规则 9–14）

输出契约：``run_lint(root) -> list[dict]``；每项
``{'rule': 'TM-1'/'MDM-9'..., 'file': 相对路径, 'message': 中文说明}``。

运行：
  python -m meta.tools.tm_masterdata_lint [--root .] [--json]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

from meta.core.identity_contract import canonical_business_key
from meta.core.backend_contracts import (
    BACKEND_SQLITE,
    schema_snapshot_file,
    schema_snapshot_name,
)

ROOT = Path(__file__).resolve().parents[2]

_CARRIER_SCENARIO_OBJECTS = {
    'carrier_capability', 'freight_order', 'shipment', 'delivery',
    'transfer_shipment',
}
_CARRIER_GUARD_OBJECTS = {
    'carrier_capability', 'freight_order', 'transport_handover', 'shipment',
    'delivery', 'transfer_shipment',
}
_CARRIER_GUARD_ALLOWED_PARAMS = {
    'carrier_field', 'name_field', 'party_field',
    'require_on_create', 'require_active_on_create',
}
_CARRIER_RELATION_TABLES = {
    'carriers', 'carrier_external_codes', 'carrier_transport_modes',
    'transport_modes', 'transport_services', 'transport_lanes',
    'transport_zones', 'transport_zone_members', 'transport_equipment_groups',
    'transport_appointments', 'transport_handovers', 'freight_orders',
    'freight_order_lines', 'carrier_qualifications', 'carrier_capability',
}
# doc_ref_id 为多态引用；matched_invoice_line_id 为跨域发票行逻辑引用（不建 DDL FK）
_DOC_REF_WHITELIST = {'doc_ref_id', 'tenant_id', 'matched_invoice_line_id'}
_NEW_OBJECT_TABLES = {
    'transport_zone': 'transport_zones',
    'transport_zone_member': 'transport_zone_members',
    'transport_equipment_group': 'transport_equipment_groups',
    'carrier_qualification': 'carrier_qualifications',
}
_RELATION_METADATA_OBJECTS = {
    'carrier_capability', 'freight_order', 'transport_handover', 'shipment',
    'delivery', 'transfer_shipment', 'resource', 'transport_lane',
    'transport_zone_member', 'transport_equipment_group',
    'carrier_qualification',
}
_EQUIPMENT_GROUP_FIELDS = (
    'max_weight', 'weight_uom_id', 'max_volume', 'volume_uom_id',
    'usable_length', 'usable_width', 'usable_height', 'length_uom_id',
    'is_temp_controlled', 'temp_min', 'temp_max',
)
_MIGRATIONS = (
    'v649__tm_masterdata_seeds.py',
    'v650__tm_carrier_ref_convergence.py',
    'v651__transport_zones_and_lane_period.py',
    'v652__tm_pricing_masterdata_seeds.py',
    'v653__transport_equipment_groups.py',
    'v654__carrier_qualifications.py',
)


def _rel(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def _issue(rule: str, path: Path, base: Path, message: str) -> dict:
    return {'rule': rule, 'file': _rel(path, base), 'message': message}


def _load_yaml(path: Path):
    try:
        data = yaml.safe_load(path.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        return None, 'YAML 解析失败: %s' % exc
    return data, None


def _enum_values(field: dict):
    values = []
    for item in (field.get('enum_values') or ()):
        if isinstance(item, dict):
            if 'value' in item:
                values.append(item.get('value'))
        else:
            values.append(item)
    return values


def _table_ddl(sql: str, table: str) -> str:
    match = re.search(
        r'CREATE TABLE(?: IF NOT EXISTS)?\s+"?%s"?\s*\((.*?)\n\)' % re.escape(table),
        sql, flags=re.S | re.I)
    if not match:
        return ''
    return match.group(0)


def _detail_field_ids(config: dict):
    found = set()
    detail = config.get('detail') if isinstance(config, dict) else None
    if isinstance(detail, dict):
        for field_id in detail.get('fields') or ():
            if isinstance(field_id, str):
                found.add(field_id)
        for key in ('tabs', 'facets', 'sections'):
            for item in detail.get(key) or ():
                if not isinstance(item, dict):
                    continue
                for field_id in item.get('fields') or ():
                    if isinstance(field_id, str):
                        found.add(field_id)
    return found


def _form_field_ids(config: dict):
    found = set()
    form = config.get('form') if isinstance(config, dict) else None
    if isinstance(form, dict):
        for section in form.get('sections') or ():
            if not isinstance(section, dict):
                continue
            for column in section.get('columns') or ():
                if not isinstance(column, dict):
                    continue
                for field_id in column.get('fields') or ():
                    if isinstance(field_id, str):
                        found.add(field_id)
    return found


def run_lint(root: Path | None = None) -> list:
    base = Path(root) if root else ROOT
    schemas_dir = base / 'meta' / 'schemas'
    sql_path = schema_snapshot_file(BACKEND_SQLITE, root=base)
    snapshot_name = schema_snapshot_name(BACKEND_SQLITE)
    problems = []
    schema_files = sorted(schemas_dir.glob('*.yaml')) if schemas_dir.exists() else []
    docs = {}
    schemas = {}
    schema_errors = {}
    for path in schema_files:
        data, error = _load_yaml(path)
        docs[path.name] = data
        if error:
            schema_errors[path.name] = error
            problems.append(_issue('TM-1', path, base, error))
            continue
        if isinstance(data, dict):
            object_id = str(data.get('id') or path.stem)
            schemas[object_id] = (path, data)

    # ---------------------------------------------------------------- TM-1
    for object_id in sorted(_CARRIER_SCENARIO_OBJECTS):
        if object_id not in schemas:
            continue
        path, data = schemas[object_id]
        business_key = canonical_business_key(data)
        if 'carrier_name' in [str(item) for item in business_key]:
            problems.append(_issue(
                'TM-1', path, base,
                '%s 的 semantics.business_key 不得以 carrier_name 为业务键'
                % object_id))
        for index in data.get('indexes') or ():
            if not isinstance(index, dict):
                continue
            if not index.get('unique'):
                continue
            fields = [str(item) for item in (index.get('fields') or [])]
            if 'carrier_name' in fields:
                problems.append(_issue(
                    'TM-1', path, base,
                    '%s 的唯一索引 %s 不得包含 carrier_name'
                    % (object_id, index.get('name') or index.get('fields'))))
        fields = {str(item.get('id')) for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        guard_names = [
            str(item.get('name') or '') for item in (data.get('guards') or ())
            if isinstance(item, dict)]
        for name in guard_names:
            if name != 'carrier_ref_consistent' and re.search(
                    r'carrier.*(?:ref|consistent)', name, flags=re.I):
                problems.append(_issue(
                    'TM-1', path, base,
                    '%s 不得使用对象专属承运商守卫 %s' % (object_id, name)))
        if object_id == 'carrier_capability':
            if 'carrier_id' not in fields:
                problems.append(_issue(
                    'TM-1', path, base,
                    'carrier_capability 必须声明 carrier_id 字段'))
            has_relation = any(
                str(rel.get('source_field') or '') == 'carrier_id'
                and str(rel.get('target') or '') == 'carrier'
                for rel in (data.get('relations') or ())
                if isinstance(rel, dict))
            if not has_relation:
                problems.append(_issue(
                    'TM-1', path, base,
                    'carrier_capability 必须声明 carrier_id → carrier 关系'))
        if 'carrier_ref_consistent' not in guard_names:
            problems.append(_issue(
                'TM-1', path, base,
                '%s 必须使用通用 carrier_ref_consistent 守卫' % object_id))

    # ---------------------------------------------------------------- TM-2
    schema_by_table = {}
    for object_id, (path, data) in schemas.items():
        table = str(data.get('table_name') or '')
        if table:
            schema_by_table[table] = (path, data)
    for table in sorted(_CARRIER_RELATION_TABLES):
        if table not in schema_by_table:
            continue
        path, data = schema_by_table[table]
        declared = set()
        for rel in data.get('relations') or ():
            if isinstance(rel, dict) and rel.get('source_field'):
                declared.add(str(rel.get('source_field')))
        missing = []
        for field in data.get('fields') or ():
            if not isinstance(field, dict):
                continue
            column = str(field.get('db_column') or field.get('id') or '')
            if not column.endswith('_id'):
                continue
            if column in _DOC_REF_WHITELIST:
                continue
            if column not in declared:
                missing.append(column)
        for column in missing:
            problems.append(_issue(
                'TM-2', path, base,
                '%s.%s 以 _id 结尾但缺少 relations 声明（检查项）'
                % (table, column)))

    # ---------------------------------------------------------------- TM-3
    from meta.core import guard_registry as _guard_registry
    endpoint_levels = tuple(_guard_registry._ENDPOINT_LEVELS)
    zone_member_levels = tuple(
        item for item in endpoint_levels if item != 'zone')
    for object_id, field_ids, expected in (
            ('transport_lane', ('from_level', 'to_level'),
             endpoint_levels),
            ('transport_zone_member', ('member_level',),
             zone_member_levels)):
        if object_id not in schemas:
            continue
        path, data = schemas[object_id]
        fields = {str(item.get('id')): item
                  for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        for field_id in field_ids:
            field = fields.get(field_id)
            if field is None:
                problems.append(_issue(
                    'TM-3', path, base,
                    '%s 缺少字段 %s' % (object_id, field_id)))
                continue
            actual = [str(item) for item in _enum_values(field)]
            if set(actual) != set(expected):
                problems.append(_issue(
                    'TM-3', path, base,
                    '%s.%s 枚举与 SSOT 端点层级不一致（实际 %s，期望 %s）'
                    % (object_id, field_id, actual, list(expected))))

    # ---------------------------------------------------------------- TM-4
    for path in schema_files:
        data = docs.get(path.name)
        if not isinstance(data, dict):
            data = {}
        table = str(data.get('table_name') or '')
        if path.stem == 'freight_order_stop' or table == 'freight_order_stops':
            problems.append(_issue(
                'TM-4', path, base, '不得新增停靠点计划对象 %s' % path.name))
        if table.startswith('freight_') and table not in (
                'freight_orders', 'freight_order_lines'):
            problems.append(_issue(
                'TM-4', path, base,
                '计划对象表名 %s 必须以 transport_freight_ 前缀命名' % table))

    # ---------------------------------------------------------------- TM-5
    seed_path = base / 'meta' / 'seeds' / 'tm_masterdata.yaml'
    if seed_path.exists():
        try:
            from meta.core.tm_masterdata_seed import (
                get_records, validate_seed_against_schemas)
            seed_problems = validate_seed_against_schemas(
                schema_dir=schemas_dir, path=seed_path)
            for message in seed_problems:
                problems.append(_issue('TM-5', seed_path, base, message))
            rows = get_records('transport_mode', seed_path)
            if len(rows) != 8:
                problems.append(_issue(
                    'TM-5', seed_path, base,
                    'transport_modes 种子必须恰好 8 条（当前 %d）' % len(rows)))
        except Exception as exc:  # noqa: BLE001
            problems.append(_issue(
                'TM-5', seed_path, base, '种子校验失败: %s' % exc))

    # ---------------------------------------------------------------- TM-6
    if 'delivery_restriction' in schemas:
        path, data = schemas['delivery_restriction']
        has_relation = any(
            isinstance(rel, dict)
            and rel.get('id') == 'delivery_restriction_to_service'
            for rel in (data.get('relations') or ()))
        has_guard = any(
            isinstance(item, dict)
            and item.get('name') == 'relation_target_exists'
            and str((item.get('params') or {}).get('relation_id') or '')
            == 'delivery_restriction_to_service'
            for item in (data.get('guards') or ()))
        if not has_relation:
            problems.append(_issue(
                'TM-6', path, base,
                'delivery_restriction 缺少 delivery_restriction_to_service 关系'))
        if not has_guard:
            problems.append(_issue(
                'TM-6', path, base,
                'delivery_restriction 缺少 relation_target_exists 守卫'
                '（relation_id=delivery_restriction_to_service）'))

    # ---------------------------------------------------------------- TM-7
    forbidden_guards = {
        'rate_record_no_overlap', 'rate_record_overlap',
        'carrier_capability_carrier_ref', 'freight_order_carrier_ref',
        'transport_handover_carrier_ref', 'carrier_ref',
    }
    guard_names_registered = set(getattr(_guard_registry, 'GUARDS', {}) or {})
    for name in sorted(guard_names_registered):
        if name == 'carrier_ref_consistent':
            continue
        if name in forbidden_guards or re.search(
                r'carrier.*(?:ref|consistent)', name, flags=re.I):
            problems.append(_issue(
                'TM-7', base / 'meta' / 'core' / 'guard_registry.py', base,
                '禁止注册重复/废弃守卫 %s' % name))
    registry_file = Path(_guard_registry.__file__)
    if registry_file.exists():
        text = registry_file.read_text(encoding='utf-8')
        count = len(re.findall(
            r"@register\(\s*['\"]carrier_ref_consistent['\"]\s*\)", text))
        if count > 1:
            problems.append(_issue(
                'TM-7', registry_file, base,
                'carrier_ref_consistent 只能注册一次（当前 %d）' % count))

    # ---------------------------------------------------------------- TM-8 / MDM-14
    services_dir = base / 'meta' / 'services'
    scan_files = []
    if services_dir.exists():
        scan_files.extend(sorted(services_dir.glob('transport_*.py')))
    registry_path = base / 'meta' / 'core' / 'guard_registry.py'
    if registry_path.exists():
        scan_files.append(registry_path)
    bare_compare = re.compile(
        r'(?:valid_from|valid_to)[\'"\]\)]*\s*(?:<=|>=|<|>)')
    for path in scan_files:
        if path.name in ('date_windows.py', 'transport_pricing_service.py'):
            continue
        text = path.read_text(encoding='utf-8')
        if 'valid_from' not in text and 'valid_to' not in text:
            continue
        has_date_window = bool(re.search(
            r'(?:from|import)\s+meta\.core\.date_windows|'
            r'from\s+meta\.core\.date_windows\s+import', text))
        if not has_date_window:
            problems.append(_issue(
                'MDM-14', path, base,
                '包含 valid_from/valid_to 但未导入 meta.core.date_windows'))
        in_docstring = False
        for lineno, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            delimiters = line.count('"""') + line.count("'''")
            if in_docstring:
                if delimiters % 2 == 1:
                    in_docstring = False
                continue
            if delimiters:
                if delimiters % 2 == 1:
                    in_docstring = True
                continue
            if not stripped or stripped.startswith('#'):
                continue
            if '# date-window-exempt:' in line:
                continue
            if bare_compare.search(line) and 'date_windows' not in line:
                problems.append(_issue(
                    'MDM-14', path, base,
                    '第 %d 行出现裸日期窗口比较：%s' % (lineno, line.strip())))

    # ---------------------------------------------------------------- MDM-9
    sql_exists = sql_path.exists()
    sql_text = sql_path.read_text(encoding='utf-8') if sql_exists else ''
    for object_id, expected_table in _NEW_OBJECT_TABLES.items():
        if object_id not in schemas:
            continue
        path, data = schemas[object_id]
        required_keys = (
            'id', 'name', 'table_name', 'description', 'display_name_field',
            'aspects', 'semantics', 'deletion_policy', 'audit', 'fields',
            'ui_view_config', 'category_config')
        for key in required_keys:
            if key not in data or data.get(key) in (None, '', []):
                problems.append(_issue(
                    'MDM-9', path, base,
                    '%s 缺少必填元数据块 %s' % (object_id, key)))
        semantics = data.get('semantics') or {}
        for key in ('meaning', 'category'):
            if key not in semantics or semantics.get(key) in (None, '', []):
                problems.append(_issue(
                    'MDM-9', path, base,
                    '%s 缺少 semantics.%s' % (object_id, key)))
        if not canonical_business_key(data):
            problems.append(_issue(
                'MDM-9', path, base,
                '%s 缺少 semantics.business_key' % object_id))
        policy = data.get('deletion_policy') or {}
        for key in ('id', 'mode', 'restrict_on', 'cascade_delete'):
            if key not in policy:
                problems.append(_issue(
                    'MDM-9', path, base,
                    '%s 缺少 deletion_policy.%s' % (object_id, key)))
        audit = data.get('audit') or {}
        if not audit.get('enabled'):
            problems.append(_issue(
                'MDM-9', path, base, '%s audit 未启用' % object_id))
        for stage in ('create', 'update', 'delete'):
            if stage not in audit:
                problems.append(_issue(
                    'MDM-9', path, base,
                    '%s audit 缺少 %s 段' % (object_id, stage)))
        fields = {str(item.get('id')) for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        for required_field in ('id', 'created_at', 'updated_at'):
            if required_field not in fields:
                problems.append(_issue(
                    'MDM-9', path, base,
                    '%s fields 缺少 %s 声明' % (object_id, required_field)))
        actual_table = str(data.get('table_name') or '')
        if actual_table != expected_table:
            problems.append(_issue(
                'MDM-9', path, base,
                '%s table_name=%r 与期望复数表名 %r 不一致'
                % (object_id, actual_table, expected_table)))
        category = data.get('category_config') or {}
        for action_name in ('create', 'update', 'delete'):
            expected_perm = '%s:%s' % (object_id, action_name)
            actual_perm = str(category.get('%s_permission' % action_name) or '')
            if actual_perm != expected_perm:
                problems.append(_issue(
                    'MDM-9', path, base,
                    '%s category_config.%s_permission=%r 必须为 %r'
                    % (object_id, action_name, actual_perm, expected_perm)))
        if category.get('owner_auto_permission') is not False:
            problems.append(_issue(
                'MDM-9', path, base,
                '%s category_config.owner_auto_permission 必须为 false'
                % object_id))
        if sql_exists and ('CREATE TABLE IF NOT EXISTS %s' % expected_table
                           not in sql_text
                           and 'CREATE TABLE %s' % expected_table not in sql_text):
            problems.append(_issue(
                'MDM-9', path, base,
                '%s 缺少表 %s（YAML 改了未重新生成？）'
                % (snapshot_name, expected_table)))

    # ---------------------------------------------------------------- MDM-10
    docs_for_validator = [
        (name, data) for name, data in docs.items()
        if isinstance(data, dict)]
    try:
        from meta.tools.validate_ui_view_config import validate_docs
        validation = validate_docs(docs=docs_for_validator)
        for kind in ('schema', 'widget', 'field'):
            for label, where, message in validation.get(kind) or ():
                problems.append(_issue(
                    'MDM-10', schemas_dir / label, base,
                    'ui_view_config 校验失败(%s/%s): %s'
                    % (kind, where, message)))
    except Exception as exc:  # noqa: BLE001
        problems.append(_issue(
            'MDM-10', schemas_dir, base,
            'validate_docs 执行失败: %s' % exc))

    for object_id in sorted(_RELATION_METADATA_OBJECTS):
        if object_id not in schemas:
            continue
        path, data = schemas[object_id]
        fields = {str(item.get('id')): item
                  for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        config = data.get('ui_view_config') or {}
        form_ids = _form_field_ids(config)
        detail_ids = _detail_field_ids(config)
        for rel in data.get('relations') or ():
            if not isinstance(rel, dict):
                continue
            if rel.get('type') != 'reference':
                continue
            source = str(rel.get('source_field') or '')
            if not source.endswith('_id'):
                continue
            target = str(rel.get('target') or '')
            field = fields.get(source)
            if field is None:
                if data.get('view_definition'):
                    # 视图型对象（如 shipment）的派生引用列由 view_definition
                    # 提供，不要求同时声明为物理字段
                    continue
                problems.append(_issue(
                    'MDM-10', path, base,
                    '%s 关系 %s 的 source_field=%s 未声明字段'
                    % (object_id, rel.get('id'), source)))
                continue
            semantics = field.get('semantics') or {}
            display = semantics.get('display') or {}
            if display.get('type') != 'association' \
                    or str(display.get('target_type') or '') != target:
                problems.append(_issue(
                    'MDM-10', path, base,
                    '%s.%s 缺少 semantics.display（association→%s）'
                    % (object_id, source, target)))
            value_help = field.get('value_help') or {}
            source_cfg = value_help.get('source') or {}
            if source_cfg.get('type') != 'bo' \
                    or str(source_cfg.get('target_bo') or '') != target:
                problems.append(_issue(
                    'MDM-10', path, base,
                    '%s.%s 缺少 value_help.source.target_bo=%s'
                    % (object_id, source, target)))
            ui = field.get('ui') or {}
            if str(ui.get('relation') or '') != target:
                problems.append(_issue(
                    'MDM-10', path, base,
                    '%s.%s 缺少 ui.relation=%s'
                    % (object_id, source, target)))
            if config and source not in form_ids and source not in detail_ids:
                problems.append(_issue(
                    'MDM-10', path, base,
                    '%s.%s 未同步到 ui_view_config form/detail'
                    % (object_id, source)))
        if object_id == 'carrier_capability':
            carrier_name = fields.get('carrier_name')
            if carrier_name is None:
                problems.append(_issue(
                    'MDM-10', path, base,
                    'carrier_capability 缺少 carrier_name 字段'))
            else:
                sem = carrier_name.get('semantics') or {}
                readonly = bool(
                    sem.get('readonly') is True
                    or carrier_name.get('readonly') is True)
                if sem.get('derived') is not True or not readonly:
                    problems.append(_issue(
                        'MDM-10', path, base,
                        'carrier_capability.carrier_name 必须 derived'
                        ' 且 readonly'))
        if config and object_id in _RELATION_METADATA_OBJECTS:
            for field_id in fields:
                if field_id in ('id', 'created_at', 'updated_at'):
                    continue
                if field_id not in form_ids and field_id not in detail_ids:
                    # 仅关系字段强制同步；其他字段保持历史宽容
                    if any(
                            isinstance(rel, dict)
                            and str(rel.get('source_field') or '') == field_id
                            for rel in (data.get('relations') or ())):
                        problems.append(_issue(
                            'MDM-10', path, base,
                            '%s.%s 未出现在 ui_view_config'
                            % (object_id, field_id)))

    # ---------------------------------------------------------------- MDM-11
    yaml_guard_refs = []
    for object_id, (path, data) in sorted(schemas.items()):
        for item in data.get('guards') or ():
            if not isinstance(item, dict):
                continue
            name = str(item.get('name') or '')
            if name == 'carrier_ref_consistent':
                params = item.get('params') or {}
                if object_id not in _CARRIER_GUARD_OBJECTS:
                    problems.append(_issue(
                        'MDM-11', path, base,
                        '%s 不在 carrier_ref_consistent 白名单对象内' % object_id))
                if not str(params.get('carrier_field') or '').strip():
                    problems.append(_issue(
                        'MDM-11', path, base,
                        '%s 的 carrier_ref_consistent 缺少 params.carrier_field'
                        % object_id))
                actions = item.get('actions')
                if not isinstance(actions, list) or not actions:
                    problems.append(_issue(
                        'MDM-11', path, base,
                        '%s 的 carrier_ref_consistent 缺少必填 actions'
                        % object_id))
                extra = set(params) - _CARRIER_GUARD_ALLOWED_PARAMS
                if extra:
                    problems.append(_issue(
                        'MDM-11', path, base,
                        '%s 的 carrier_ref_consistent 含非法参数 %s'
                        % (object_id, sorted(extra))))
        yaml_guard_refs.append((path, data))
    try:
        from meta.core.declaration_refs import validate_guard_references
        for path, data in yaml_guard_refs:
            for issue in validate_guard_references(data, source=path.name):
                message = getattr(issue, 'message', None) or str(issue)
                problems.append(_issue('MDM-11', path, base, message))
    except Exception as exc:  # noqa: BLE001
        problems.append(_issue(
            'MDM-11', schemas_dir, base,
            '守卫引用校验执行失败: %s' % exc))

    # ---------------------------------------------------------------- MDM-12
    try:
        from meta.core.yaml_loader import FIELD_TYPE_MAP
        allowed_types = set(FIELD_TYPE_MAP.keys()) | set(FIELD_TYPE_MAP.values())
    except Exception:  # noqa: BLE001
        allowed_types = {
            'string', 'integer', 'number', 'boolean', 'date', 'datetime',
            'text', 'json', 'array', 'object'}
    alias_types = {'float', 'decimal', 'bool', 'int'}
    new_field_map = {
        'carrier_capability': {'carrier_id', 'carrier_name'},
        'freight_order': {'carrier_id', 'carrier_party_id'},
        'transport_handover': {'actual_carrier_id'},
        'shipment': {'carrier_id'},
        'delivery': {'carrier_id'},
        'transfer_shipment': {'carrier_id'},
        'resource': {'transport_equipment_group_id'},
        'transport_lane': {'valid_from', 'valid_to'},
    }
    for object_id in sorted(_NEW_OBJECT_TABLES):
        if object_id not in schemas:
            continue
        path, data = schemas[object_id]
        for field in data.get('fields') or ():
            if not isinstance(field, dict):
                continue
            field_id = str(field.get('id') or '')
            field_type = str(field.get('type') or '')
            if field_type not in allowed_types or field_type in alias_types:
                problems.append(_issue(
                    'MDM-12', path, base,
                    '%s.%s type=%r 非法（统一使用 number 等标准类型）'
                    % (object_id, field_id, field_type)))
            for item in field.get('enum_values') or ():
                if not isinstance(item, dict):
                    problems.append(_issue(
                        'MDM-12', path, base,
                        '%s.%s enum_values 项必须为映射且含 '
                        'value/label/color/category' % (object_id, field_id)))
                    continue
                for key in ('value', 'label', 'color', 'category'):
                    if key not in item or item.get(key) in (None, ''):
                        problems.append(_issue(
                            'MDM-12', path, base,
                            '%s.%s enum_values 项缺少 %s'
                            % (object_id, field_id, key)))
    for object_id, field_ids in new_field_map.items():
        if object_id not in schemas:
            continue
        path, data = schemas[object_id]
        fields = {str(item.get('id')): item
                  for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        for field_id in sorted(field_ids):
            field = fields.get(field_id)
            if field is None:
                continue
            field_type = str(field.get('type') or '')
            if field_type not in allowed_types or field_type in alias_types:
                problems.append(_issue(
                    'MDM-12', path, base,
                    '%s.%s type=%r 非法' % (object_id, field_id, field_type)))
            for item in field.get('enum_values') or ():
                if isinstance(item, dict):
                    for key in ('value', 'label', 'color', 'category'):
                        if key not in item or item.get(key) in (None, ''):
                            problems.append(_issue(
                                'MDM-12', path, base,
                                '%s.%s enum_values 项缺少 %s'
                                % (object_id, field_id, key)))
    if 'transport_equipment_group' in schemas:
        path, data = schemas['transport_equipment_group']
        fields = {str(item.get('id')): item
                  for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        for field_id in fields:
            if 'temperature' in field_id.lower():
                problems.append(_issue(
                    'MDM-12', path, base,
                    'transport_equipment_group 字段 %s 使用了 temperature_* '
                    '别名（统一为 temp_min/temp_max/is_temp_controlled）'
                    % field_id))
        for required in _EQUIPMENT_GROUP_FIELDS:
            if required not in fields:
                problems.append(_issue(
                    'MDM-12', path, base,
                    'transport_equipment_group 缺少容量/UoM/温控字段 %s'
                    % required))
    if 'carrier_capability' in schemas:
        path, data = schemas['carrier_capability']
        fields = {str(item.get('id')): item
                  for item in (data.get('fields') or ())
                  if isinstance(item, dict)}
        carrier_id = fields.get('carrier_id')
        if carrier_id is not None \
                and str(carrier_id.get('type') or '') != 'integer':
            problems.append(_issue(
                'MDM-12', path, base,
                'carrier_capability.carrier_id 必须为 integer'))

    # ---------------------------------------------------------------- MDM-13
    migrations_dir = base / 'meta' / 'migrations'
    if migrations_dir.exists():
        for filename in _MIGRATIONS:
            migration_path = migrations_dir / filename
            if not migration_path.exists():
                problems.append(_issue(
                    'MDM-13', migration_path, base,
                    '缺少迁移文件 %s' % filename))
                continue
            text = migration_path.read_text(encoding='utf-8')
            for token in ('MIGRATION_NAME', 'verify_conn', 'rollback'):
                if token not in text:
                    problems.append(_issue(
                        'MDM-13', migration_path, base,
                        '迁移文件缺少 %s' % token))
            if re.search(r'\bAUTOINCREMENT\b', text):
                problems.append(_issue(
                    'MDM-13', migration_path, base,
                    '迁移文件不得出现 SQLite 专有 DDL 词元 AUTOINCREMENT'))
    if sql_exists:
        for object_id in _NEW_OBJECT_TABLES:
            if object_id not in schemas:
                continue
            path, data = schemas[object_id]
            table = str(data.get('table_name') or '')
            ddl = _table_ddl(sql_text, table)
            if not ddl:
                continue
            for field in data.get('fields') or ():
                if not isinstance(field, dict):
                    continue
                column = str(field.get('db_column') or field.get('id') or '')
                if column and not re.search(
                        r'\b%s\b' % re.escape(column), ddl):
                    problems.append(_issue(
                        'MDM-13', path, base,
                        '%s.%s 未在 %s 的 %s 建表语句出现'
                        % (object_id, column, snapshot_name, table)))
        # 新增列（变更对象）在 schema 快照中的存在性
        required_columns = {
            'carrier_capability': ('carrier_id',),
            'freight_orders': ('carrier_id', 'carrier_party_id'),
            'transport_handovers': ('actual_carrier_id',),
            'transport_lanes': ('valid_from', 'valid_to'),
            'resources': ('transport_equipment_group_id',),
        }
        for table, columns in required_columns.items():
            ddl = _table_ddl(sql_text, table)
            if not ddl:
                continue
            for column in columns:
                if not re.search(r'\b%s\b' % re.escape(column), ddl):
                    problems.append(_issue(
                        'MDM-13', sql_path, base,
                        '%s 的 %s 缺少新增列 %s'
                        % (snapshot_name, table, column)))
    return problems


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    root = ROOT
    if '--root' in args:
        index = args.index('--root')
        if index + 1 < len(args):
            root = Path(args[index + 1])
    problems = run_lint(root)
    if '--json' in args:
        print(json.dumps(problems, ensure_ascii=False, indent=2))
    else:
        for item in problems:
            print('[%s] %s: %s'
                  % (item['rule'], item['file'], item['message']))
    return 1 if problems else 0


if __name__ == '__main__':
    raise SystemExit(main())
