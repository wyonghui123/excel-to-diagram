# -*- coding: utf-8 -*-
"""K7b 交付签收差异接入 Case 内核测试（spec-platform-case §11.5 八条 + 重复确认幂等）。

测试入口（唯一）::

    python d:\\filework\\test.py --single meta/tests/test_case_delivery_discrepancy.py

种子数据统一走 `_raw_sql_bridge.insert`，避免裸 SQL 关键字触发 conftest 整文件 skip。
审批三表 DDL 与 `test_case_approval.py` 同源（v178 + v278 补列）。
"""
from __future__ import annotations

import json

import pytest
import meta.services.equipment_case_executor  # noqa: F401  (跨层 hook 装配)
from meta.tests import test_db_support as _tds

from meta.core.event_outbox import ensure_outbox_table
from meta.services.case_service import CaseError, CaseService
from meta.services.delivery_discrepancy_confirm import confirm_received
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'cases', 'case_lines', 'case_actions', 'case_links',
    'case_types', 'number_sequences', 'holds',
    'control_parameter_defs', 'control_parameter_values', 'tasks',
    'deliveries', 'delivery_lines', 'type_definitions',
    'enum_types', 'enum_values',
]

#: v178 DDL + v278 新增列（resolver 的步骤 / 任务类型查询依赖）
APPROVAL_TABLES_DDL = (
    """
CREATE TABLE IF NOT EXISTS approval_policies (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    scope_bo VARCHAR(200) NOT NULL,
    trigger_action VARCHAR(200) NOT NULL DEFAULT 'submit',
    priority INTEGER NOT NULL DEFAULT 100,
    task_type VARCHAR(200) NOT NULL DEFAULT 'approval',
    effective_from DATETIME,
    effective_to DATETIME,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME
)
""",
    """
CREATE TABLE IF NOT EXISTS approval_policy_conditions (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    group_no INTEGER NOT NULL DEFAULT 1,
    logic VARCHAR(200) NOT NULL DEFAULT 'and',
    field_id VARCHAR(200) NOT NULL,
    operator VARCHAR(200) NOT NULL DEFAULT '=',
    value_text VARCHAR(200),
    value_number REAL,
    value_json TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (policy_id) REFERENCES approval_policies(id)
)
""",
    """
CREATE TABLE IF NOT EXISTS approval_policy_steps (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER NOT NULL,
    step_no INTEGER NOT NULL DEFAULT 1,
    stage_no INTEGER NOT NULL DEFAULT 1,
    action_type VARCHAR(200) NOT NULL DEFAULT 'approve',
    routing_json TEXT,
    approver_type VARCHAR(200) NOT NULL DEFAULT 'role',
    approver_ref VARCHAR(200),
    min_amount REAL,
    max_amount REAL,
    approve_mode VARCHAR(200) NOT NULL DEFAULT 'any',
    sla_hours INTEGER,
    created_at DATETIME,
    updated_at DATETIME,
    FOREIGN KEY (policy_id) REFERENCES approval_policies(id)
)
""",
)

ALLOWED_ACTIONS = (
    '["accept","credit_only","return_credit","replace","repair","scrap",'
    '"return_to_party","backorder_create","backorder_close"]'
)


def _add_delivery(ds, delivery_no, document_type_id, planned_qty=10,
                  arrived_qty=0, commit=True):
    """新增一张 inbound 交付 + 一行；返回 (delivery_id, line_id)。"""
    delivery = insert(
        ds, 'deliveries',
        tenant_id=1,
        delivery_no=delivery_no,
        doc_type='purchase_delivery',
        direction='inbound',
        status='shipped',
        document_type_id=document_type_id,
        org_id=1,
        created_at='2026-11-20 09:00:00',
        updated_at='2026-11-20 09:00:00')
    line = insert(
        ds, 'delivery_lines',
        tenant_id=1,
        delivery_id=delivery.lastrowid,
        line_no=1,
        item_id=101,
        uom_id=1,
        planned_qty=planned_qty,
        shipped_qty=planned_qty,
        arrived_qty=arrived_qty,
        status='draft')
    if commit:
        ds.commit()
    return delivery.lastrowid, line.lastrowid


def _prepare_case_k7b_schema(source):
    """建表 + 固定种子/交付单（module 级只执行一次，用例复制模板库）。"""
    create_tables(source, TABLES, with_indexes=True)
    ensure_outbox_table(source)
    for ddl in APPROVAL_TABLES_DDL:
        source.execute(ddl)

    insert(
        source, 'number_sequences',
        tenant_id=1,
        code='CASE_NO',
        name='案例编号',
        pattern='CASE-{DATE:yyyymmdd}-{SEQ:4}',
        date_field='detected_date',
        start_value=1,
        on_exhaust='error',
        status='active')
    sequence_id = source.execute(
        "SELECT id FROM number_sequences WHERE code = 'CASE_NO'").fetchone()[0]

    insert(source, 'enum_types',
           id='CASE_DELIVERY_REASON',
           name='交付差异原因',
           category='business',
           mutability='extensible')
    insert(source, 'enum_values', rows=[
        {'enum_type_id': 'CASE_DELIVERY_REASON', 'code': 'SHORT',
         'name': '短交', 'is_active': 1},
        {'enum_type_id': 'CASE_DELIVERY_REASON', 'code': 'DAMAGE',
         'name': '破损', 'is_active': 1},
        {'enum_type_id': 'CASE_DELIVERY_REASON', 'code': 'OTHER',
         'name': '其他', 'is_active': 1},
    ])

    insert(
        source, 'case_types',
        tenant_id=1,
        code='DELIVERY_DISCREPANCY',
        name='交付签收差异',
        domain='delivery',
        source_object_types='["delivery","delivery_line"]',
        default_severity='major',
        stages='["triage","disposition","execution","verification"]',
        reason_enum_type_id='CASE_DELIVERY_REASON',
        allowed_action_codes=ALLOWED_ACTIONS,
        default_action_by_reason='{}',
        liability_mode='required',
        liability_party_types='["supplier","customer","carrier","internal","insurer"]',
        approval_action_codes='["scrap"]',
        approval_rules='[{"action_code":"credit_only","min_amount":500}]',
        due_days=30,
        action_due_days=7,
        close_requires_verification=0,
        close_evidence_required=0,
        number_sequence_id=sequence_id,
        status='active',
        sort_order=100)

    insert(
        source, 'approval_policies',
        code='CASE_ACT_APPROVAL',
        name='案例处置动作审批',
        scope_bo='case_action',
        trigger_action='case_action',
        priority=100,
        status='active',
        description='K7b 测试策略')

    insert(
        source, 'type_definitions',
        code='PURCHASE_DELIVERY',
        name='采购交付',
        scope_bo='delivery',
        level='header',
        backorder_policy='ask',
        tolerance_qty=0,
        tolerance_pct=0,
        status='active')
    type_def_id = source.execute(
        "SELECT id FROM type_definitions WHERE code = 'PURCHASE_DELIVERY'"
    ).fetchone()[0]

    _add_delivery(source, 'IN-001', type_def_id, commit=False)


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(scope="module")
def _env_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, 'case_k7b_tpl', _prepare_case_k7b_schema,
        filename='case_k7b.db')


@pytest.fixture()
def env(_env_template, tmp_path):
    from meta.tests.shared.db_schema import copy_sqlite_template
    ds = copy_sqlite_template(_env_template, tmp_path / 'case_k7b.db')
    type_def_id = ds.query(
        "SELECT id FROM type_definitions WHERE code = 'PURCHASE_DELIVERY'"
    )[0]['id']
    delivery_id = ds.query(
        "SELECT id FROM deliveries WHERE delivery_no = 'IN-001'")[0]['id']
    line_id = ds.query(
        "SELECT id FROM delivery_lines WHERE delivery_id = ?", [delivery_id])[0]['id']

    return {
        'ds': ds,
        'service': CaseService(ds),
        'type_def_id': type_def_id,
        'delivery_id': delivery_id,
        'line_id': line_id,
    }


def _open_case(env, delivery_id=None, line_id=None, qty=10,
               reason_code='SHORT'):
    payload = {
        'case_type_code': 'DELIVERY_DISCREPANCY',
        'source_object_type': 'delivery',
        'source_object_id': str(delivery_id or env['delivery_id']),
        'source_doc_no': 'IN-001',
        'reason_code': reason_code,
        'severity': 'major',
        'liability_party_type': 'supplier',
        'title': '收货短交',
        'lines': [{
            'line_no': 1,
            'source_line_type': 'delivery_line',
            'source_line_id': str(line_id or env['line_id']),
            'item_id': 101,
            'uom_id': 1,
            'qty_affected': qty,
            'batch_key': '',
        }],
    }
    return env['service'].open_case(payload, actor='tester')


def _case_line_id(env, case_id):
    rows = env['ds'].query(
        'SELECT id FROM case_lines WHERE case_id = ? ORDER BY id', [case_id])
    return rows[0]['id']


def _count(env, table, where='1 = 1', params=None):
    rows = env['ds'].query(
        'SELECT COUNT(*) AS total FROM {0} WHERE {1}'.format(table, where),
        params or [])
    return int(rows[0]['total'])


def _delivery_line(env, line_id):
    rows = env['ds'].query(
        'SELECT * FROM delivery_lines WHERE id = ?', [line_id])
    return rows[0]


def _event_payload(env, event_name):
    rows = env['ds'].query(
        'SELECT payload FROM event_outbox WHERE event_name = ? '
        'ORDER BY id DESC LIMIT 1', [event_name])
    return _tds.loads_json(rows[0]['payload']) if rows else {}


def _expect_code(excinfo, code):
    assert excinfo.value.code == code, (
        '期望 %s，实际 %s: %s' % (code, excinfo.value.code, excinfo.value))


def test_split_scrap_and_return_credit_keeps_conservation(env):
    """验收 1：一行 10 拆 6 报废 + 4 退货，Σ=10 且已处置量=10。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])

    scrap = service.propose_action(case['id'], {
        'action_code': 'scrap', 'case_line_id': line_id, 'qty': 6,
        'reason_code': 'DAMAGE'}, actor='tester')
    assert scrap['status'] == 'approval_pending'
    service.approve_action(scrap['id'], actor='approver')
    service.execute_action(scrap['id'], actor='tester')
    assert _delivery_line(env, env['line_id'])['rejection_disposition'] == 'scrap'

    credit = service.propose_action(case['id'], {
        'action_code': 'return_credit', 'case_line_id': line_id, 'qty': 4,
        'reason_code': 'DAMAGE'}, actor='tester')
    executed = service.execute_action(credit['id'], actor='tester')

    rows = env['ds'].query(
        "SELECT qty, status FROM case_actions WHERE case_id = ? "
        "AND action_group = 'disposition'", [case['id']])
    assert len(rows) == 2
    assert sum(float(row['qty']) for row in rows) == 10.0
    assert all(row['status'] == 'executed' for row in rows)

    line = env['ds'].query(
        'SELECT qty_dispositioned FROM case_lines WHERE id = ?', [line_id])[0]
    assert float(line['qty_dispositioned']) == 10.0
    assert executed['external_ref']
    assert _delivery_line(env, env['line_id'])['rejection_disposition'] == 'return_credit'


def test_repeated_execute_reuses_direction_delivery(env):
    """验收 2：同一动作重复 execute 只生成一张方向单，第二次同一 external_ref。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])
    action = service.propose_action(case['id'], {
        'action_code': 'return_credit', 'case_line_id': line_id, 'qty': 10,
        'reason_code': 'DAMAGE'}, actor='tester')

    first = service.execute_action(action['id'], actor='tester')
    second = service.execute_action(action['id'], actor='tester')

    assert first['external_ref'] == second['external_ref']
    delivery_no = 'DSP-{0}-1'.format(action['id'])
    assert _count(env, 'deliveries',
                  'delivery_no = ?', [delivery_no]) == 1
    assert _count(env, 'deliveries') == 2  # 原交付 + 1 张方向单


def test_scrap_requires_approval_before_execute(env):
    """验收 3：scrap 未审批执行 → CASE_APPROVAL_REQUIRED。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])
    action = service.propose_action(case['id'], {
        'action_code': 'scrap', 'case_line_id': line_id, 'qty': 6,
        'reason_code': 'DAMAGE'}, actor='tester')
    assert action['status'] == 'approval_pending'

    with pytest.raises(CaseError) as excinfo:
        service.execute_action(action['id'], actor='tester')
    _expect_code(excinfo, 'CASE_APPROVAL_REQUIRED')


def test_credit_only_amount_threshold_switches_approval(env):
    """验收 4：credit_only 600 → 进审批；100 → 自动批准。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])

    pending = service.propose_action(case['id'], {
        'action_code': 'credit_only', 'case_line_id': line_id, 'qty': 1,
        'amount': 600, 'batch_key': 'B1',
        'external_ref': 'FIN-600'}, actor='tester')
    assert pending['status'] == 'approval_pending'
    assert pending['approval_task_id']

    auto = service.propose_action(case['id'], {
        'action_code': 'credit_only', 'case_line_id': line_id, 'qty': 1,
        'amount': 100, 'batch_key': 'B2',
        'external_ref': 'FIN-100'}, actor='tester')
    assert auto['status'] == 'approved'
    assert auto['decided_by'] == 'system:auto'


def test_credit_only_has_no_inventory_side_effect(env):
    """验收 5：credit_only 执行后 side_effects 为空，不产生 deliveries 行。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])
    action = service.propose_action(case['id'], {
        'action_code': 'credit_only', 'case_line_id': line_id, 'qty': 1,
        'amount': 100, 'external_ref': 'FIN-100'}, actor='tester')

    booked = _count(env, 'deliveries')
    executed = service.execute_action(action['id'], actor='tester')

    assert executed['status'] == 'executed'
    assert executed['external_ref'] == 'FIN-100'
    assert _count(env, 'deliveries') == booked
    payload = _event_payload(env, 'case.action_executed')
    assert payload.get('side_effects') == []


def test_disposition_qty_exceeded(env):
    """验收 6：处置数量超过 qty_affected → CASE_QTY_EXCEEDED（propose 时）。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])
    service.propose_action(case['id'], {
        'action_code': 'scrap', 'case_line_id': line_id, 'qty': 6,
        'reason_code': 'DAMAGE'}, actor='tester')

    with pytest.raises(CaseError) as excinfo:
        service.propose_action(case['id'], {
            'action_code': 'return_credit', 'case_line_id': line_id, 'qty': 5,
            'reason_code': 'DAMAGE'}, actor='tester')
    _expect_code(excinfo, 'CASE_QTY_EXCEEDED')


def test_backorder_create_close_and_pending_decision(env):
    """验收 7：backorder 按 open_qty 建单；close 后 open_qty=0；ask → pending_decision。"""
    service = env['service']
    case = _open_case(env)
    line_id = _case_line_id(env, case['id'])

    create = service.propose_action(case['id'], {
        'action_code': 'backorder_create', 'case_line_id': line_id,
        'reason_code': 'SHORT'}, actor='tester')
    created = service.execute_action(create['id'], actor='tester')
    result = _tds.loads_json(created['result'])

    expected_no = 'BK-{0}-{1}'.format(env['delivery_id'], env['line_id'])
    assert result['delivery_no'] == expected_no
    assert float(result['open_qty']) == 10.0
    backorder_line = env['ds'].query(
        'SELECT planned_qty FROM delivery_lines WHERE delivery_id = ?',
        [result['delivery_id']])[0]
    assert float(backorder_line['planned_qty']) == 10.0

    close = service.propose_action(case['id'], {
        'action_code': 'backorder_close', 'case_line_id': line_id},
        actor='tester')
    closed = service.execute_action(close['id'], actor='tester')
    assert _tds.loads_json(closed['result'])['open_qty'] == 0

    source_line = _delivery_line(env, env['line_id'])
    assert float(source_line['planned_qty']) == float(source_line['arrived_qty'])
    assert source_line['rejection_disposition'] == 'backorder_close'

    new_delivery_id, new_line_id = _add_delivery(
        env['ds'], 'IN-002', env['type_def_id'], planned_qty=10, arrived_qty=0)
    confirmed = confirm_received(
        env['ds'], new_delivery_id,
        lines=[{'line_id': new_line_id, 'arrived_qty': 8,
                'variance_reason': 'SHORT'}],
        actor='receiver')
    assert confirmed['status'] == 'arrived'
    assert confirmed['pending_decision'] is True
    assert len(confirmed['case_ids']) == 1


def test_confirm_received_rolls_back_without_case(env):
    """验收 8：事务内 open_case 失败 → cases / case_actions / outbox 均无新增。"""
    delivery_id, line_id = _add_delivery(
        env['ds'], 'IN-003', env['type_def_id'], planned_qty=10, arrived_qty=0)
    cases_before = _count(env, 'cases')
    actions_before = _count(env, 'case_actions')
    outbox_before = _count(env, 'event_outbox')

    with pytest.raises(CaseError) as excinfo:
        confirm_received(
            env['ds'], delivery_id,
            lines=[{'line_id': line_id, 'arrived_qty': 8,
                    'variance_reason': 'NOT_A_REASON'}],
            actor='receiver')
    _expect_code(excinfo, 'CASE_REASON_INVALID')

    assert _count(env, 'cases') == cases_before
    assert _count(env, 'case_actions') == actions_before
    assert _count(env, 'event_outbox') == outbox_before
    assert float(_delivery_line(env, line_id)['arrived_qty'] or 0) == 0.0


def test_confirm_received_is_idempotent_per_line(env):
    """重复 confirm_received 同一交付行不重复开案（case_ids 长度不变）。"""
    delivery_id, line_id = _add_delivery(
        env['ds'], 'IN-004', env['type_def_id'], planned_qty=10, arrived_qty=0)

    first = confirm_received(
        env['ds'], delivery_id,
        lines=[{'line_id': line_id, 'arrived_qty': 7,
                'variance_reason': 'DAMAGE'}], actor='receiver')
    second = confirm_received(
        env['ds'], delivery_id,
        lines=[{'line_id': line_id, 'arrived_qty': 7,
                'variance_reason': 'DAMAGE'}], actor='receiver')

    assert len(first['case_ids']) == 1
    assert second['case_ids'] == first['case_ids']
    assert _count(env, 'cases') == 1
    assert _count(
        env, 'cases',
        "source_object_type = 'delivery_line' AND source_object_id = ?",
        [str(line_id)]) == 1


def test_open_case_recovers_registry_after_clear(env):
    """注册表被其他测试清空后，装载 case_type 仍能自动补登记（防全量并行假失败）。"""
    from meta.core.case_kernel.executors import clear_registry

    clear_registry()
    case = _open_case(env)
    assert case['case_no'].startswith('CASE-')
