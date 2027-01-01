# -*- coding: utf-8 -*-
"""M7c 审批条件 mode=all/any_group（一层 OR-of-AND）测试。"""
import os
import tempfile
from pathlib import Path

# 与 test_approval_flow_all.py 一致：本文件用内存 schema 验证迁移/审批条件
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core.approval_condition import (
    APPROVAL_CONDITION_GROUP_INVALID,
    APPROVAL_CONDITION_LOGIC_INVALID,
    APPROVAL_CONDITION_MODE_INVALID,
    build_approval_condition_ast,
    evaluate_approval_conditions,
)
from meta.core.rule_dry_run import dry_run_approval
from meta.migrations import v608__approval_condition_mode as v608
from meta.services import approval_policy_admin_service as admin
from meta.services.document_approval_service import DocumentApprovalResolver
from meta.tests import test_db_support as _tds
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, document_type_id INTEGER,
    status TEXT, approval_status TEXT, gross_amount REAL, net_amount REAL
);
CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, scope_bo TEXT,
    trigger_action TEXT, task_type TEXT, status TEXT, priority INTEGER,
    effective_from TEXT, effective_to TEXT, description TEXT,
    condition_mode VARCHAR(16) NOT NULL DEFAULT 'all',
    version INTEGER DEFAULT 1, created_by TEXT, updated_by TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE TABLE approval_policy_conditions (
    id INTEGER PRIMARY KEY, policy_id INTEGER, group_no INTEGER,
    logic TEXT, field_id TEXT, operator TEXT, value_number REAL,
    value_text TEXT, value_json TEXT,
    created_by TEXT, updated_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE approval_policy_steps (
    id INTEGER PRIMARY KEY, policy_id INTEGER, step_no INTEGER,
    stage_no INTEGER, approver_type TEXT, approver_ref TEXT,
    min_amount REAL, max_amount REAL, approve_mode TEXT, action_type TEXT,
    routing_json TEXT, sla_hours INTEGER,
    created_by TEXT, updated_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, domain TEXT,
    value_type TEXT, target_bo TEXT, default_value TEXT, description TEXT,
    status TEXT
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER,
    document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER,
    specificity_rank INTEGER, value TEXT, status TEXT, description TEXT
);
INSERT INTO control_parameter_defs
    (id, code, name, domain, value_type, target_bo, default_value, status)
VALUES (1, 'approval_enabled', '启用审批', 'procurement', 'bool',
        'purchase_order', 'true', 'active');
INSERT INTO purchase_orders
    (id, order_no, org_id, document_type_id, status, approval_status,
     gross_amount, net_amount)
VALUES (1, 'PO-1', 1, 1, 'draft', 'not_required', 5000.0, 5000.0);
"""


def _mem_ds():
    conn = _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='m7c_')), 'mem.db'))
    conn.executescript(_SCHEMA)
    return MemDataSource(conn)


def _payload(mode='any_group', conditions=None):
    conditions = conditions or [
        {'field_id': 'gross_amount', 'operator': 'ge', 'value': 10000,
         'group_no': 1},
        {'field_id': 'status', 'operator': 'eq', 'value': 'urgent',
         'group_no': 1},
        {'field_id': 'net_amount', 'operator': 'ge', 'value': 5000,
         'group_no': 2},
    ]
    return {
        'code': 'po_or_policy',
        'name': '采购审批 OR',
        'scope_bo': 'purchase_order',
        'trigger_action': 'submit',
        'priority': 100,
        'status': 'active',
        'condition_mode': mode,
        'conditions': conditions,
        'steps': [{'step_no': 1, 'stage_no': 1, 'approver_type': 'role',
                   'approver_ref': 'manager', 'approve_mode': 'any'}],
    }


def test_admin_condition_mode_and_group_validation():
    ds = _mem_ds()
    saved = admin.save_policy(ds, _payload(), actor='tester')
    assert saved['condition_mode'] == 'any_group'
    assert saved['condition_groups'] == [
        {'group_no': 1, 'condition_ids': [1, 2]},
        {'group_no': 2, 'condition_ids': [3]},
    ]
    listed = admin.list_policies(ds)['items'][0]
    assert listed['condition_mode'] == 'any_group'
    assert ' OR ' in listed['condition_summary']
    assert admin.options()['condition_modes'] == ['all', 'any_group']

    # 旧载荷不传 condition_mode 默认 all
    legacy = admin.save_policy(ds, {
        'code': 'po_legacy', 'name': '旧策略', 'scope_bo': 'purchase_order',
        'conditions': [{'field_id': 'gross_amount', 'operator': 'ge',
                        'value': 1}],
        'steps': [],
    }, actor='tester')
    assert legacy['condition_mode'] == 'all'

    with pytest.raises(ValueError) as exc:
        admin.save_policy(ds, _payload(mode='or'))
    assert APPROVAL_CONDITION_MODE_INVALID in str(exc.value)

    with pytest.raises(ValueError) as exc:
        admin.save_policy(ds, _payload(conditions=[
            {'field_id': 'gross_amount', 'operator': 'ge', 'value': 1,
             'logic': 'or', 'group_no': 1}]))
    assert APPROVAL_CONDITION_LOGIC_INVALID in str(exc.value)

    with pytest.raises(ValueError) as exc:
        admin.save_policy(ds, _payload(conditions=[
            {'field_id': 'gross_amount', 'operator': 'ge', 'value': 1,
             'group_no': 0}]))
    assert APPROVAL_CONDITION_GROUP_INVALID in str(exc.value)


def test_any_group_evaluates_one_level_dnf_and_matches_resolver_and_dry_run():
    conditions = [
        {'id': 1, 'field_id': 'gross_amount', 'operator': 'ge',
         'value_number': 10000, 'group_no': 1},
        {'id': 2, 'field_id': 'status', 'operator': 'eq',
         'value_text': 'urgent', 'group_no': 1},
        {'id': 3, 'field_id': 'net_amount', 'operator': 'ge',
         'value_number': 5000, 'group_no': 2},
    ]
    ast = build_approval_condition_ast(conditions, 'any_group')
    assert ast['logic'] == 'or'
    assert [child['logic'] for child in ast['children']] == ['and', 'and']
    # 组1 不满足（gross=5000, status=draft），组2 满足（net=5000）
    assert evaluate_approval_conditions(
        {'gross_amount': 5000, 'status': 'draft', 'net_amount': 5000},
        conditions, 'any_group').passed is True
    # 两组都不满足
    assert evaluate_approval_conditions(
        {'gross_amount': 5000, 'status': 'draft', 'net_amount': 1000},
        conditions, 'any_group').passed is False
    # all 模式旧语义：全部 AND，组1不满足 -> 不命中
    assert evaluate_approval_conditions(
        {'gross_amount': 5000, 'status': 'urgent', 'net_amount': 5000},
        conditions, 'all').passed is False
    # 空条件通过
    assert evaluate_approval_conditions({}, [], 'any_group').passed is True

    ds = _mem_ds()
    admin.save_policy(ds, _payload(), actor='tester')
    result = DocumentApprovalResolver(ds).resolve('purchase_order', 1)
    assert result['required'] is True
    snapshot = result['snapshot']
    assert snapshot['condition_mode'] == 'any_group'
    assert snapshot['condition_groups'] == [
        {'group_no': 1, 'condition_ids': [1, 2]},
        {'group_no': 2, 'condition_ids': [3]},
    ]
    assert [item['field'] for item in snapshot['conditions_explain']] == [
        'gross_amount', 'status', 'net_amount']

    preview = dry_run_approval(
        'purchase_order',
        {'gross_amount': 12000, 'status': 'draft', 'net_amount': 5000},
        policies=[{
            'id': 1, 'code': 'po_or_policy', 'name': 'OR', 'status': 'active',
            'scope_bo': 'purchase_order', 'trigger_action': 'submit',
            'condition_mode': 'any_group', 'conditions': conditions,
            'steps': [{'step_no': 1, 'stage_no': 1,
                       'approver_type': 'role', 'approver_ref': 'manager',
                       'approve_mode': 'any'}],
        }])
    assert preview['required'] is True
    assert preview['condition_mode'] == 'any_group'
    assert len(preview['condition_groups']) == 2
    assert len(preview['conditions_explain']) == 3


def test_v608_migration_adds_default_all_and_rolls_back(tmp_path):
    conn = _tds.new_compat_conn('v608.db', tmp_path=tmp_path)
    try:
        conn.executescript("""
        CREATE TABLE approval_policies (
            id INTEGER PRIMARY KEY, code TEXT, name TEXT,
            scope_bo TEXT, trigger_action TEXT, task_type TEXT, priority INTEGER,
            status TEXT, description TEXT, effective_from TEXT, effective_to TEXT,
            version INTEGER, created_by TEXT, updated_by TEXT,
            created_at TEXT, updated_at TEXT
        );
        INSERT INTO approval_policies (code, name, scope_bo)
        VALUES ('legacy', '旧策略', 'purchase_order');
        """)
        conn.commit()
        assert v608.migrate_conn(conn) is True
        conn.commit()
        assert v608.verify_conn(conn) is True
        value = conn.execute(
            'SELECT condition_mode FROM approval_policies WHERE code=?',
            ('legacy',)).fetchone()[0]
        assert value == 'all'
        assert v608.rollback_conn(conn) is True
        conn.commit()
        assert v608.verify_conn(conn) is False
        assert conn.execute(
            'SELECT COUNT(*) FROM approval_policies WHERE code=?',
            ('legacy',)).fetchone()[0] == 1
    finally:
        conn.close()


# ----------------------------------------------------------------------
# M9a-4：审批条件引用 context.* 事实 + 排序 parity
# ----------------------------------------------------------------------
def test_m9a4_approval_conditions_use_registered_context_facts():
    ds = _mem_ds()
    admin.save_policy(ds, {
        'code': 'po_ctx', 'name': '上下文策略', 'scope_bo': 'purchase_order',
        'trigger_action': 'submit', 'priority': 50, 'status': 'active',
        'conditions': [
            {'field_id': 'context.org_id', 'operator': 'eq', 'value': '1'},
            {'field_id': 'context.role_code', 'operator': 'eq',
             'value': 'buyer'},
        ],
        'steps': [{'step_no': 1, 'stage_no': 1, 'approver_type': 'role',
                   'approver_ref': 'manager', 'approve_mode': 'any'}],
    }, actor='tester')

    resolver = DocumentApprovalResolver(ds)
    miss = resolver.resolve('purchase_order', 1)
    assert miss['required'] is False
    assert miss['reason'] == 'no_policy'

    hit = resolver.resolve(
        'purchase_order', 1, customization_context={'role_code': 'buyer'})
    assert hit['required'] is True
    snapshot = hit['snapshot']
    assert [item['field'] for item in snapshot['conditions_explain']] == [
        'context.org_id', 'context.role_code']
    assert snapshot['conditions_explain'][0]['actual'] == '1'
    assert snapshot['conditions_explain'][1]['actual'] == 'buyer'
    assert snapshot['customization']['org_id'] == '1'
    assert snapshot['customization']['role_code'] == 'buyer'
    assert snapshot['customization']['tenant_id'].startswith('***')

    preview = dry_run_approval(
        'purchase_order', {'org_id': 1, 'status': 'draft'},
        policies=[{
            'id': 1, 'code': 'po_ctx', 'name': '上下文策略',
            'status': 'active', 'scope_bo': 'purchase_order',
            'trigger_action': 'submit',
            'conditions': [
                {'field_id': 'context.org_id', 'operator': 'eq', 'value': '1'},
                {'field_id': 'context.role_code', 'operator': 'eq',
                 'value': 'buyer'}],
            'steps': [{'step_no': 1, 'stage_no': 1, 'approver_type': 'role',
                       'approver_ref': 'manager', 'approve_mode': 'any'}],
        }],
        customization_context={'role_code': 'buyer'})
    assert preview['required'] is True
    assert preview['customization']['role_code'] == 'buyer'


def test_m9a4_policy_ordering_parity_with_hit_policy_owner():
    from meta.core.rule_hit_policy import sort_rules

    ds = _mem_ds()
    for code, priority, effective_from in (
            ('po_low', 10, '2026-01-01 00:00:00'),
            ('po_high_old', 100, '2026-01-01 00:00:00'),
            ('po_high_new', 100, '2026-06-01 00:00:00')):
        admin.save_policy(ds, {
            'code': code, 'name': code, 'scope_bo': 'purchase_order',
            'trigger_action': 'submit', 'priority': priority,
            'status': 'active', 'effective_from': effective_from,
            'conditions': [],
            'steps': [{'step_no': 1, 'stage_no': 1, 'approver_type': 'role',
                       'approver_ref': 'manager', 'approve_mode': 'any'}],
        }, actor='tester')

    result = DocumentApprovalResolver(ds).resolve('purchase_order', 1)
    rows = ds.query(
        "SELECT * FROM approval_policies WHERE status = 'active'", [])
    assert result['policy_code'] == sort_rules(rows)[0]['code']
    assert result['policy_code'] == 'po_high_new'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
