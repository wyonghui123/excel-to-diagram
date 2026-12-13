# -*- coding: utf-8 -*-
"""HCM 员工自助门户：档案变更明细契约守卫（T1）。

上游规格：
  docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md §4.2 / §10.9
  docs/specs/tasks-hcm-self-service-portal-2026-12-09.md §2 T1

守住四件事：
  1. 字段集合与门户规格 §4.2 一致（多 / 少一个都失败）；
  2. 子表归属与写入口边界：parent_object=service_request_line，
     skip_generic_api / skip_auto_menu 必须为真（禁止通用 CRUD 与自动菜单）；
  3. 枚举内联声明（不注册 enum_types），三组取值不得漂移；
  4. 生成物（generated_schema.sql / tenant_tables_generated.py）确实包含
     租户列、外键与两个索引——禁止手写 DDL。
"""
import os
import re
import sys

import yaml

_PROJECT_ROOT = os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from meta.core.declaration_schema import validate_declaration  # noqa: E402
from meta.core.yaml_loader import load_yaml_file  # noqa: E402

_SCHEMA_FILE = os.path.join(
    _PROJECT_ROOT, 'meta', 'schemas', 'person_change_request_line.yaml')
_GENERATED_SQL = os.path.join(
    _PROJECT_ROOT, 'meta', 'schemas', 'generated_schema.sql')
_TENANT_TABLES = os.path.join(
    _PROJECT_ROOT, 'meta', 'core', 'tenant_tables_generated.py')

#: 门户规格 §4.2 的业务字段（不含 audit_aspect 注入的 created_by / updated_by）
_EXPECTED_FIELDS = {
    'id', 'request_line_id', 'seq', 'target_object', 'target_id',
    'change_action', 'field_name', 'new_value', 'base_version',
    'apply_status', 'applied_at', 'remark', 'created_at', 'updated_at',
}

#: 内联枚举（不注册 enum_types，取值即 DDL CHECK 列表）
_EXPECTED_ENUMS = {
    'target_object': {'person_profile', 'person_contact', 'dependent'},
    'change_action': {'create', 'update'},
    'apply_status': {'pending', 'applied', 'failed'},
}


def _raw_schema():
    with open(_SCHEMA_FILE, 'r', encoding='utf-8') as stream:
        return yaml.safe_load(stream)


def _sql_text():
    with open(_GENERATED_SQL, 'r', encoding='utf-8') as stream:
        return stream.read()


def test_declaration_has_no_unknown_keys():
    """顶层键必须命中 declaration_schema 白名单（未知键会被静默丢弃）。"""
    issues = validate_declaration(_raw_schema(), source='person_change_request_line.yaml')
    assert issues == [], [(item.path, item.message) for item in issues]


def test_fields_match_portal_spec():
    raw = _raw_schema()
    declared = {field['id'] for field in raw['fields']}
    assert declared == _EXPECTED_FIELDS, {
        'missing': sorted(_EXPECTED_FIELDS - declared),
        'unexpected': sorted(declared - _EXPECTED_FIELDS),
    }

    by_id = {field['id']: field for field in raw['fields']}
    assert by_id['request_line_id'].get('required') is True
    assert by_id['request_line_id']['semantics'].get('parent_key') is True
    assert by_id['seq'].get('required') is True
    assert by_id['apply_status'].get('default') == 'pending'


def test_child_table_boundary_flags():
    raw = _raw_schema()
    assert raw['parent_object'] == 'service_request_line'
    assert raw['table_name'] == 'person_change_request_lines'
    assert raw.get('skip_generic_api') is True
    assert raw.get('skip_auto_menu') is True
    assert raw['hierarchy']['enabled'] is True
    assert raw['hierarchy']['parent_field'] == 'request_line_id'
    # 禁止下发权限 / 路由 / 菜单
    assert 'seeds' not in raw
    assert 'routes' not in raw
    # [HCM P1 T14] 自助端「申请明细 · 变更行」表格列由 ui_view_config.list 唯一声明；
    # 子表仍禁止借 ui 配置生成菜单 / 表单 / 路由入口。
    ui_cfg = raw.get('ui_view_config') or {}
    assert set(ui_cfg) <= {'skip_auto_menu', 'list'}


def test_enums_are_inline_not_registered():
    raw = _raw_schema()
    by_id = {field['id']: field for field in raw['fields']}
    for field_id, expected in _EXPECTED_ENUMS.items():
        values = {item['value'] for item in by_id[field_id].get('enum_values', [])}
        assert values == expected, (field_id, sorted(values))
        # 内联：值直接写在字段上，且不依赖顶层 enum_types 注册
    assert 'enum_types' not in raw


def test_indexes_declared():
    raw = _raw_schema()
    declared = [(tuple(item['fields']), bool(item.get('unique')))
                for item in raw.get('indexes', [])]
    assert ((('request_line_id', 'seq'), True)) in declared
    assert ((('request_line_id', 'apply_status'), False)) in declared


def test_generated_ddl_contains_tenant_column_and_fk():
    sql = _sql_text()
    match = re.search(
        r'CREATE TABLE IF NOT EXISTS person_change_request_lines\s*\((.*?)\n\)',
        sql, re.S)
    assert match, 'generated_schema.sql 缺少 person_change_request_lines 建表语句'
    body = match.group(1)
    assert 'tenant_id INTEGER NOT NULL' in body
    assert re.search(
        r'FOREIGN KEY\s*\(\s*request_line_id\s*\)\s*'
        r'REFERENCES\s+service_request_lines\s*\(\s*id\s*\)', body), \
        '缺少 request_line_id → service_request_lines(id) 外键'

    assert re.search(
        r'CREATE UNIQUE INDEX IF NOT EXISTS uidx_person_change_request_line_seq\s+'
        r'ON person_change_request_lines\s*\(\s*tenant_id\s*,\s*request_line_id\s*,'
        r'\s*seq\s*\)', sql)
    assert re.search(
        r'CREATE INDEX IF NOT EXISTS idx_person_change_request_line_apply_status\s+'
        r'ON person_change_request_lines\s*\(\s*request_line_id\s*,\s*apply_status\s*\)',
        sql)


def test_tenant_table_registered():
    with open(_TENANT_TABLES, 'r', encoding='utf-8') as stream:
        text = stream.read()
    assert 'person_change_request_lines' in text, \
        'tenant_tables_generated.py 未登记新表（租户守卫会漏掉该表）'


def test_loaded_meta_object_flags():
    obj = load_yaml_file(_SCHEMA_FILE)
    assert obj is not None
    assert obj.id == 'person_change_request_line'
    assert obj.parent_object == 'service_request_line'
    assert obj.skip_generic_api is True
    assert obj.generic_api_mode == 'disabled'
    assert obj.hierarchy and obj.hierarchy.get('enabled') is True
    assert obj.hierarchy.get('parent_field') == 'request_line_id'
    apply_status = obj.get_field('apply_status')
    assert apply_status is not None and apply_status.default == 'pending'


# ---------------------------------------------------------------------------
# T3b: 执行器 ↔ 目录项闭合 + 白名单可写
# ---------------------------------------------------------------------------

def _ensure_registry():
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory

    if not registry._initialized:
        register_from_directory(get_yaml_schema_dir())


#: v483 上架 + v486 新增（含开闸 HR_QUALIFICATION_RENEWAL）后的 active 目录项
_ACTIVE_CATALOG_CODES = {
    'HR_PROFILE_CHANGE', 'HR_EMPLOYMENT_CERT', 'HR_INCOME_CERT',
    'HR_EXIT_CERT', 'HR_QUALIFICATION_RENEWAL',
}

#: v486 注册的三类证明文档类型
_CERT_TYPE_CODES = {
    'employment_certificate', 'income_certificate', 'exit_certificate',
}


def test_handlers_close_over_active_catalog_codes():
    from meta.migrations.v483__hcm_self_service_portal import (
        CATALOG_SEEDS as V483_SEEDS)
    from meta.migrations.v486__hcm_self_service_portal_p1 import (
        CATALOG_SEEDS as V486_SEEDS)
    from meta.services.self_service_handlers import HANDLERS

    active = {row[0] for row in V483_SEEDS if row[2] == 'active'}
    active |= {row[0] for row in V486_SEEDS if row[2] == 'active'}
    # v486 显式把 v483 的 inactive 资质续期开闸
    active.add('HR_QUALIFICATION_RENEWAL')

    assert active == _ACTIVE_CATALOG_CODES, sorted(active)
    assert set(HANDLERS) == active, {
        'missing_handler': sorted(active - set(HANDLERS)),
        'unexpected_handler': sorted(set(HANDLERS) - active),
    }


def test_handlers_close_over_document_type_registry():
    """三层闭合：active 目录项 ↔ handler ↔ 注册表中的 active 证明类型。"""
    from meta.migrations.v486__hcm_self_service_portal_p1 import (
        DOCUMENT_TYPE_SEEDS)
    from meta.services.self_service_handlers import HANDLERS, get_handler

    profile = get_handler('HR_PROFILE_CHANGE')
    assert profile is not None and profile.change_targets
    assert set(profile.change_targets) <= _EXPECTED_ENUMS['target_object']
    assert profile.document_type_code == ''

    bound_types = {handler.document_type_code
                   for handler in HANDLERS.values()
                   if handler.document_type_code}
    assert bound_types == _CERT_TYPE_CODES, sorted(bound_types)
    assert bound_types <= {row[0] for row in DOCUMENT_TYPE_SEEDS}

    for handler in HANDLERS.values():
        if handler.document_type_code:
            assert handler.change_targets == {}, handler.catalog_code


def test_certificate_handlers_have_no_hardcoded_type_attributes():
    """属性（前缀 / 有效期 / 模板）只能来自注册表：handler 源码不得出现常量或渲染。"""
    import inspect

    from meta.services import self_service_handlers

    source = inspect.getsource(self_service_handlers)
    for token in ('DOC_TYPE_', '_render_certificate_html', '_add_one_year',
                  'person_documents', 'EC-'):
        assert token not in source, token


def test_whitelist_fields_exist_and_are_writable():
    from meta.services.self_service_handlers import HANDLERS, is_writable_field

    _ensure_registry()
    for code, handler in HANDLERS.items():
        for target_object, actions in handler.change_targets.items():
            for action, fields in actions.items():
                if action == 'required_on_create':
                    continue
                for field_name in fields:
                    assert is_writable_field(target_object, field_name), (
                        code, target_object, action, field_name)


def test_generic_bo_and_v1_api_disabled_for_change_request_line():
    """明细表不得暴露通用 CRUD 端点（T1 验收：404 GENERIC_API_DISABLED）。"""
    from flask import Flask
    from meta.api.bo_api import bo_bp
    from meta.api.manage_api import manage_bp

    object_id = 'person_change_request_line'

    app_v2 = Flask('bo_disabled')
    app_v2.register_blueprint(bo_bp)
    resp = app_v2.test_client().get('/api/v2/bo/%s' % object_id)
    assert resp.status_code == 404
    assert resp.get_json().get('error_code') == 'GENERIC_API_DISABLED'

    app_v1 = Flask('v1_disabled')
    app_v1.register_blueprint(manage_bp)
    resp = app_v1.test_client().get('/api/v1/%s' % object_id)
    assert resp.status_code == 404
    assert resp.get_json().get('error_code') == 'GENERIC_API_DISABLED'


def test_old_value_not_persisted_in_change_lines():
    """#15 旧值不落快照：明细表只有申请值，不允许 old/current/snapshot 列。"""
    from meta.tests.shared.schema_subset import table_ddl

    ddl = table_ddl('person_change_request_lines').lower()
    for forbidden in ('old_value', 'current_value', 'snapshot'):
        assert forbidden not in ddl, forbidden


def test_event_constants_registered():
    """#18 事件脱敏：5 个 service.request_* 常量登记在 ALL_EVENTS。"""
    from meta.core import event_names as ev

    names = {
        ev.SERVICE_REQUEST_SUBMITTED,
        ev.SERVICE_REQUEST_APPROVED,
        ev.SERVICE_REQUEST_REJECTED,
        ev.SERVICE_REQUEST_COMPLETED,
        ev.SERVICE_REQUEST_CANCELLED,
    }
    assert len(names) == 5
    assert names <= ev.ALL_EVENTS
    assert all(name.startswith('service.request_') for name in names)


def test_event_payload_only_business_keys(monkeypatch):
    """#18 事件脱敏：payload 只带业务键，敏感字段即使出现在 request 行也不带出。"""
    from meta.core import event_names as ev
    from meta.core import event_outbox
    from meta.services import employee_self_service_service as service

    captured = {}

    monkeypatch.setattr(event_outbox, 'ensure_outbox_table', lambda ds: None)

    def _fake_enqueue(ds, contract, entity_id, payload,
                      transaction_id='', dedupe_key=None):
        captured['entity_id'] = entity_id
        captured['payload'] = payload
        return 'evt-1'

    monkeypatch.setattr(event_outbox, 'enqueue_event', _fake_enqueue)

    request_row = {
        'id': 7,
        'request_no': 'SR-0007',
        'status': 'submitted',
        'requester_party_id': 101,
        # 以下均为不应进入事件的字段
        'title': '改手机号',
        'description': '私密说明',
        'new_value': '13900002222',
        'mobile': '13900002222',
        'id_number': '110101199001011234',
    }
    service._emit_event(object(), ev.SERVICE_REQUEST_SUBMITTED, request_row,
                        extra={'approval_task_id': 'task-1'})

    payload = captured['payload']
    assert captured['entity_id'] == 7
    assert set(payload) == {
        'request_id', 'request_no', 'status',
        'requester_party_id', 'approval_task_id'}
    for forbidden in ('new_value', 'mobile', 'id_number', 'description'):
        assert forbidden not in payload