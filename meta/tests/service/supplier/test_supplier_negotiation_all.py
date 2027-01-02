# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批227 双后端化：询价单守卫/种子测试直连 SQLite 临时库，PG 下模块级 skip
# ALLOW_RAW_SQL: 批227 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""询价单守卫拦截器 + seeds 声明验收

合并自:
  · test_supplier_negotiation_guard.py（spec §17.3.1 守卫拦截）
  · test_supplier_negotiation_seeds.py（TP-29 seeds 声明与 v339 迁移对齐）

覆盖：
  · 通用创建拦截、非 draft 写拒绝、受保护字段回退、子对象父单状态校验；
  · supplier_negotiation 全量 seeds 声明与 v325 常量对齐、迁移幂等。
"""
import importlib
import importlib.util
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from meta.tests import test_db_support as _b227_tds

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b227_tds.current_backend() != 'sqlite',
        reason='批227: 询价单守卫/种子测试直连 SQLite 临时库，PG 下模块级 skip'),
]

from meta.core.exceptions import ValidationFailedError
from meta.core.seed_declaration import check_declaration, load_declarations
from meta.services.supplier_negotiation_guard_interceptor import (
    SupplierNegotiationGuardInterceptor,
)
from meta.services.supplier_negotiation_service import (
    create_negotiation,
    publish,
)
from meta.tests.service.supplier.test_supplier_sourcing_all import (
    DUE_FUTURE,
    STAMP,
    SUPPLIER_A,
    SUPPLIER_B,
    build_db,
)

PAYLOAD = {
    'title': '液压件年度询价',
    'negotiation_type': 'rfq',
    'purchase_org_id': 1,
    'buyer_user_id': 1,
    'currency_id': 1,
    'due_at': DUE_FUTURE,
    'visibility_mode': 'sealed',
    'lines': [
        {'description': '液压泵', 'uom_id': 3, 'qty': 10},
        {'description': '密封圈', 'uom_id': 3, 'qty': 5},
    ],
    'supplier_ids': [SUPPLIER_A, SUPPLIER_B],
}


def _context(ds, object_id, action, params=None, old_data=None, record_id=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id=object_id),
        action=action,
        params=dict(params or {}),
        old_data=old_data,
        object_id=record_id,
        data_source=ds,
    )


def _create(ds):
    return create_negotiation(ds, PAYLOAD, user_id='tester', now=STAMP)


def test_generic_header_create_is_blocked(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_create.db')
    interceptor = SupplierNegotiationGuardInterceptor()
    context = _context(ds, 'supplier_negotiation', 'crud_create', {})

    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(context)

    assert exc.value.details[0]['rule'] == 'create_via_action'


def test_header_update_rejected_after_publish(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_published.db')
    created = _create(ds)
    publish(ds, created['negotiation_id'], user_id='tester', now=STAMP)
    row = ds.query('SELECT * FROM supplier_negotiations WHERE id = ?',
                   [created['negotiation_id']])[0]
    interceptor = SupplierNegotiationGuardInterceptor()
    context = _context(ds, 'supplier_negotiation', 'crud_update',
                       {'title': '改标题'}, old_data=dict(row),
                       record_id=created['negotiation_id'])

    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(context)

    assert exc.value.details[0]['rule'] == 'not_draft'


def test_draft_header_update_restores_protected_fields(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_protected.db')
    created = _create(ds)
    row = ds.query('SELECT * FROM supplier_negotiations WHERE id = ?',
                   [created['negotiation_id']])[0]
    interceptor = SupplierNegotiationGuardInterceptor()
    context = _context(
        ds, 'supplier_negotiation', 'crud_update',
        {'title': '新标题', 'status': 'published', 'revision_no': 9},
        old_data=dict(row), record_id=created['negotiation_id'])

    interceptor.before_action(context)

    assert context.params['title'] == '新标题'
    assert context.params['status'] == 'draft'
    assert context.params['revision_no'] == 1


def test_line_write_requires_draft_parent(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_line.db')
    created = _create(ds)
    interceptor = SupplierNegotiationGuardInterceptor()

    # draft：允许新增行
    draft_ctx = _context(ds, 'supplier_negotiation_line', 'crud_create',
                         {'negotiation_id': created['negotiation_id'],
                          'description': '新增行', 'uom_id': 3, 'qty': 1})
    interceptor.before_action(draft_ctx)

    # 发布后：拒绝新增行
    publish(ds, created['negotiation_id'], user_id='tester', now=STAMP)
    published_ctx = _context(ds, 'supplier_negotiation_line', 'crud_create',
                             {'negotiation_id': created['negotiation_id'],
                              'description': '迟到行', 'uom_id': 3, 'qty': 1})
    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(published_ctx)

    assert exc.value.details[0]['rule'] == 'parent_not_draft'


# ---------------------------------------------- 来源: test_supplier_negotiation_seeds

MIGRATION = Path(__file__).resolve().parents[3] / 'migrations' / \
    'v339__supplier_negotiation_seed.py'

DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_bo TEXT, level TEXT, code TEXT, name TEXT, status TEXT,
    document_category TEXT, line_category TEXT, is_default INTEGER,
    default_type_id INTEGER, number_sequence_id INTEGER,
    document_role TEXT, direction INTEGER, delivery_relevant INTEGER,
    description TEXT);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, pattern TEXT, scope_fields TEXT, date_field TEXT,
    start_value INTEGER, on_exhaust TEXT, preview TEXT, status TEXT,
    description TEXT, created_at TEXT);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT, name TEXT, domain TEXT, target_bo TEXT,
    status TEXT DEFAULT 'active');
CREATE TABLE menus (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    page_type TEXT, object_types TEXT, primary_object_type TEXT,
    bo_bindings TEXT, required_permissions TEXT,
    required_any_permission INTEGER, data_permission_hint TEXT,
    page_config TEXT, parent_menu TEXT, icon TEXT, color TEXT,
    description TEXT, sort_order INTEGER, is_active INTEGER,
    show_in_sidebar INTEGER, auto_generated INTEGER);
CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE, name TEXT, scope_bo TEXT, trigger_action TEXT,
    priority INTEGER, status TEXT, description TEXT, created_at TEXT);
CREATE TABLE approval_policy_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER, group_no INTEGER, logic TEXT, field_id TEXT,
    operator TEXT, value_text TEXT, value_number REAL, value_json TEXT,
    created_at TEXT);
CREATE TABLE approval_policy_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER, step_no INTEGER, approver_type TEXT,
    approver_ref TEXT, approve_mode TEXT, created_at TEXT,
    stage_no INTEGER DEFAULT 1, action_type TEXT DEFAULT 'approve',
    routing_json TEXT, sla_hours INTEGER);
"""


def _load_migration():
    spec = importlib.util.spec_from_file_location('v339_seed', MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_db(tmp_path):
    db_path = tmp_path / 'seed.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(DDL)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _count(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
    finally:
        conn.close()


def test_declaration_counts_and_bo():
    decl = load_declarations()['supplier_negotiation']
    assert [item['code'] for item in decl.types] == [
        'SN_RFQ', 'SN_RFI', 'SNL_GOODS', 'SNL_SERVICE']
    assert len(decl.permissions) == 11
    assert len(decl.control_parameters) == 3
    assert len(decl.menus) == 1
    assert len(decl.approval) == 1
    assert decl.approval[0]['code'] == 'SN_AWARD'
    # [TP-32 2026-11-21] RFQ / RFI 双序列已声明，首条保持兼容字段
    assert [item['code'] for item in decl.numberings] == ['RFQ', 'RFI']
    assert decl.numbering['code'] == 'RFQ'


def test_migration_matches_v325_constants():
    v325 = importlib.import_module('meta.migrations.v325__supplier_sourcing')
    module = _load_migration()

    assert {item['code'] for item in module.TYPES_HEADER} == \
        {item[0] for item in v325.HEADER_TYPES}
    assert {item['code'] for item in module.TYPES_LINE} == \
        {item[0] for item in v325.LINE_TYPES}
    assert set(module.PERMISSIONS) == {item[0] for item in v325.PERMISSIONS}
    assert [item['code'] for item in module.CONTROL_PARAMETERS] == \
        [item[0] for item in v325.PARAMS]

    menu = module.MENUS[0]
    for key in ('menu_code', 'menu_name', 'menu_path', 'parent_menu',
                'icon', 'color', 'sort_order', 'description'):
        assert menu[key] == v325.MENU[key], key
    assert module.APPROVALS[0]['code'] == v325.POLICY_CODE


def test_migration_idempotent_and_gate_clean(tmp_path):
    v325 = importlib.import_module('meta.migrations.v325__supplier_sourcing')
    module = _load_migration()
    db_path = _make_db(tmp_path)

    # [TP-32 2026-11-21] 模拟 v325 已落地 RFQ + RFI 两条序列；
    # v339 只声明 RFQ，RFI 由 v325 负责，声明侧校验需要两条都在。
    conn = sqlite3.connect(str(db_path))
    try:
        v325._do_sequences(conn)
        conn.commit()
    finally:
        conn.close()

    assert module.migrate(db_path) is True
    assert module.migrate(db_path) is True

    counts = {table: _count(db_path, table) for table in (
        'type_definitions', 'number_sequences', 'permissions',
        'control_parameter_defs', 'menus', 'approval_policies',
        'approval_policy_conditions', 'approval_policy_steps')}
    assert counts == {
        'type_definitions': 4, 'number_sequences': 2, 'permissions': 11,
        'control_parameter_defs': 3, 'menus': 1, 'approval_policies': 1,
        'approval_policy_conditions': 1, 'approval_policy_steps': 1,
    }

    decl = load_declarations()['supplier_negotiation']
    conn = sqlite3.connect(str(db_path))
    try:
        errors = [item for item in check_declaration(decl, conn)
                  if item.level == 'ERROR']
    finally:
        conn.close()
    assert errors == []
