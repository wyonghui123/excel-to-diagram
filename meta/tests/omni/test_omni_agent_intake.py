# ALLOW_RAW_SQL: O-C4-T5 客服代理下单/补偿审批/case360 测试直建内存库表并直查审计与审批
# -*- coding: utf-8 -*-
"""O-C4-T5 · 客服代理下单、补偿/免费补发预算审批、case 360 只读聚合测试。"""
from __future__ import annotations

import json

import pytest

from meta.services.channel_common import OmniError
from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.services.omni_read_model_service import OmniReadModelService
from meta.tests.omni.test_omni_order_flow_service import (
    MOMENT, _create_order, _setup as _flow_setup,
)

pytestmark = pytest.mark.unit

CASES_DDL = """
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_no VARCHAR(40),
    case_type VARCHAR(40),
    status VARCHAR(40) DEFAULT 'open',
    title VARCHAR(200),
    source_object_type VARCHAR(60),
    source_object_id VARCHAR(40),
    created_at DATETIME,
    tenant_id INTEGER DEFAULT 1
);
"""

APPROVAL_COLUMNS = (
    ('approval_type', 'VARCHAR(40)'),
    ('object_type', 'VARCHAR(60)'),
    ('object_id', 'INTEGER'),
    ('requested_by', 'VARCHAR(200)'),
    ('created_at', 'DATETIME'),
    ('tenant_id', 'INTEGER DEFAULT 1'),
    ('reason', 'TEXT'),
)


def _base():
    conn, ds, shop_id = _flow_setup()
    conn.executescript(CASES_DDL)
    existing = {row[1] for row in conn.execute(
        'PRAGMA table_info("approvals")')}
    for name, col_type in APPROVAL_COLUMNS:
        if name not in existing:
            conn.execute('ALTER TABLE approvals ADD COLUMN %s %s'
                         % (name, col_type))
    conn.commit()
    return conn, ds, shop_id


def _audit_rows(ds, object_id, action):
    found = ds.query(
        'SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ? '
        'AND action = ? ORDER BY id',
        ['sales_order', object_id, action])
    return found


def _decode(value):
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    return json.loads(value)


# --------------------------------------------------------------- 客服代理下单
def test_agent_intake_routes_audits_and_idempotent():
    conn, ds, shop_id = _base()
    _create_order(conn, 200, shop_id)
    flow = OmniOrderFlowService(ds)
    result = flow.intake_order(
        200, source='agent', operator_id='cs01', moment=MOMENT)
    assert result['status'] == 'routed'
    assert result['routed'] is True
    order = ds.query('SELECT * FROM sales_orders WHERE id = 200')[0]
    assert order['status'] == 'confirmed'
    assert order['created_by'] == 'cs01'
    fos = ds.query('SELECT * FROM fulfillment_orders WHERE order_id = 200')
    assert len(fos) == 1
    audits = _audit_rows(ds, 200, 'omni_order_intake')
    assert audits
    extra = _decode(audits[-1]['extra_data'])
    assert extra['source'] == 'agent'
    assert extra['operator_id'] == 'cs01'
    assert audits[-1]['created_by'] == 'cs01'
    again = flow.intake_order(
        200, source='agent', operator_id='cs01', moment=MOMENT)
    assert again['status'] == 'routed'
    assert len(ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 200')) == 1


def test_agent_intake_requires_operator_and_holds_on_validation():
    conn, ds, shop_id = _base()
    _create_order(conn, 201, shop_id)
    flow = OmniOrderFlowService(ds)
    with pytest.raises(OmniError) as exc:
        flow.intake_order(201, source='agent', moment=MOMENT)
    assert exc.value.code == 'AGENT_OPERATOR_REQUIRED'
    assert exc.value.http_status == 400
    assert not ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 201')
    held = flow.intake_order(
        201, context={'payment_status': 'unpaid'}, source='agent',
        operator_id='cs02', moment=MOMENT)
    assert held['status'] == 'held'
    assert held['routed'] is False
    order = ds.query('SELECT * FROM sales_orders WHERE id = 201')[0]
    assert order['status'] == 'draft'
    assert not ds.query(
        'SELECT * FROM fulfillment_orders WHERE order_id = 201')
    assert not ds.query(
        "SELECT * FROM inventory_reservations WHERE demand_object_id = 201")
    audits = _audit_rows(ds, 201, 'omni_order_intake')
    assert audits
    extra = _decode(audits[-1]['extra_data'])
    assert extra['source'] == 'agent'
    assert extra['operator_id'] == 'cs02'


# --------------------------------------------------------- 补偿 / 免费补发审批
def _comp_order(conn, ds, order_id):
    _create_order(conn, order_id, None, with_ext=False)


def test_compensation_within_threshold_applies_and_audits():
    conn, ds, _shop = _base()
    _comp_order(conn, ds, 300)
    flow = OmniOrderFlowService(ds)
    tables_before = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    result = flow.request_compensation(
        300, amount=50, compensation_type='appeasement',
        operator_id='cs01', reason='物流延误安抚', moment=MOMENT)
    assert result['status'] == 'applied'
    assert result['approved'] is True
    assert result['requires_approval'] is False
    assert result['delegated'] == 'refund_credit_entry'
    assert result['approval_id'] is None
    audits = _audit_rows(ds, 300, 'omni_compensation_applied')
    assert len(audits) == 1
    new_value = _decode(audits[0]['new_value'])
    assert new_value['amount'] == 50.0
    assert new_value['delegated'] == 'refund_credit_entry'
    assert audits[0]['created_by'] == 'cs01'
    assert not ds.query('SELECT * FROM approvals')
    tables_after = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables_after == tables_before
    assert ds.query('SELECT * FROM inventory_locks') == []
    assert not ds.query(
        "SELECT * FROM sales_orders WHERE id = 300 AND status = 'cancelled'")


def test_compensation_over_threshold_requires_approval_then_applies():
    conn, ds, _shop = _base()
    _comp_order(conn, ds, 301)
    flow = OmniOrderFlowService(ds)
    pending = flow.request_compensation(
        301, amount=300, operator_id='cs01', moment=MOMENT)
    assert pending['status'] == 'pending_approval'
    assert pending['approved'] is False
    assert pending['requires_approval'] is True
    assert 'APPROVAL_THRESHOLD_EXCEEDED' in pending['reasons']
    assert 'BUDGET_AMOUNT_EXCEEDED' not in pending['reasons']
    approval_id = pending['approval_id']
    assert approval_id
    approvals = ds.query('SELECT * FROM approvals WHERE id = ?', [approval_id])
    assert len(approvals) == 1
    row = approvals[0]
    assert row['status'] == 'pending'
    assert row['approval_type'] == 'order_compensation'
    assert row['object_type'] == 'sales_order'
    assert int(row['object_id']) == 301
    assert row['requested_by'] == 'cs01'
    pending_audits = _audit_rows(ds, 301, 'omni_compensation_pending_approval')
    assert len(pending_audits) == 1
    assert _decode(pending_audits[0]['new_value'])['approval_id'] == approval_id
    assert not _audit_rows(ds, 301, 'omni_compensation_applied')
    ds.execute("UPDATE approvals SET status = 'approved' WHERE id = ?",
               [approval_id])
    applied = flow.request_compensation(
        301, amount=300, operator_id='cs01', approval_id=approval_id,
        moment=MOMENT)
    assert applied['status'] == 'applied'
    assert applied['approved'] is True
    assert applied['requires_approval'] is True
    assert applied['approval_id'] == approval_id
    assert applied['delegated'] == 'refund_credit_entry'
    assert len(_audit_rows(ds, 301, 'omni_compensation_applied')) == 1


def test_compensation_budget_reasons_and_delegation():
    conn, ds, _shop = _base()
    _comp_order(conn, ds, 302)
    flow = OmniOrderFlowService(ds)
    over = flow.request_compensation(
        302, amount=600, operator_id='cs01', moment=MOMENT)
    assert 'BUDGET_AMOUNT_EXCEEDED' in over['reasons']
    assert 'APPROVAL_THRESHOLD_EXCEEDED' in over['reasons']
    reship = flow.request_compensation(
        302, amount=0, compensation_type='zero_cost_reship',
        operator_id='cs01', moment=MOMENT)
    assert reship['status'] == 'applied'
    assert reship['delegated'] == 'reship_flow'


def test_compensation_buyer_risk_and_count_limit_force_approval():
    conn, ds, _shop = _base()
    _comp_order(conn, ds, 303)
    flow = OmniOrderFlowService(ds)
    black = flow.request_compensation(
        303, amount=10, operator_id='cs01',
        buyer_profile={'is_blacklisted': True}, moment=MOMENT)
    assert black['status'] == 'pending_approval'
    assert 'BUYER_RISK_FORCED_APPROVAL' in black['reasons']
    high = flow.request_compensation(
        303, amount=10, operator_id='cs01',
        buyer_profile={'refund_rate': 0.8}, moment=MOMENT)
    assert high['status'] == 'pending_approval'
    assert 'BUYER_RISK_FORCED_APPROVAL' in high['reasons']
    for seq in range(3):
        applied = flow.request_compensation(
            303, amount=10, operator_id='cs01',
            reason='第%d次' % (seq + 1), moment=MOMENT)
        assert applied['status'] == 'applied'
    capped = flow.request_compensation(
        303, amount=10, operator_id='cs01', moment=MOMENT)
    assert capped['status'] == 'pending_approval'
    assert 'BUDGET_COUNT_EXCEEDED' in capped['reasons']


def test_compensation_validation_and_approval_errors():
    conn, ds, _shop = _base()
    _comp_order(conn, ds, 304)
    _comp_order(conn, ds, 305)
    flow = OmniOrderFlowService(ds)
    with pytest.raises(OmniError) as exc:
        flow.request_compensation(304, amount=10, operator_id=None)
    assert exc.value.code == 'OPERATOR_REQUIRED'
    assert exc.value.http_status == 400
    with pytest.raises(OmniError) as exc:
        flow.request_compensation(
            304, amount=10, compensation_type='bogus', operator_id='cs01')
    assert exc.value.code == 'COMPENSATION_TYPE_INVALID'
    with pytest.raises(OmniError) as exc:
        flow.request_compensation(304, amount=-1, operator_id='cs01')
    assert exc.value.code == 'COMPENSATION_AMOUNT_INVALID'
    with pytest.raises(OmniError) as exc:
        flow.request_compensation(
            304, amount=300, operator_id='cs01', approval_id=999999)
    assert exc.value.code == 'COMPENSATION_APPROVAL_NOT_FOUND'
    assert exc.value.http_status == 404
    other = flow.request_compensation(
        305, amount=300, operator_id='cs01', moment=MOMENT)
    with pytest.raises(OmniError) as exc:
        flow.request_compensation(
            304, amount=300, operator_id='cs01',
            approval_id=other['approval_id'], moment=MOMENT)
    assert exc.value.code == 'COMPENSATION_APPROVAL_MISMATCH'
    assert exc.value.http_status == 409


# ------------------------------------------------------------------ case 360
def test_case360_readonly_aggregates_and_rebuildable():
    conn, ds, shop_id = _base()
    _create_order(conn, 400, shop_id, qty=2)
    flow = OmniOrderFlowService(ds)
    assert flow.intake_order(400, actor='tester', moment=MOMENT)['routed']
    conn.execute(
        "INSERT INTO cases (id, case_no, case_type, status, title, "
        "source_object_type, source_object_id, created_at, tenant_id) "
        "VALUES (9001, 'CASE-1', 'omni_after_sale', 'after_sale_prejudge', "
        "'退货申请', 'sales_order', '400', ?, 1)", [MOMENT])
    conn.execute(
        "INSERT INTO audit_logs (created_by, log_category, log_level, "
        "object_type, object_id, action, field_name, new_value, created_at) "
        "VALUES ('cs01', 'business', 'INFO', 'case', 9001, "
        "'after_sale_refund_requested', '1', ?, ?)",
        [json.dumps({'refund_seq': 1, 'amount': 199.0,
                     'mode': 'original', 'channel': 'online_original',
                     'status': 'requested'}), MOMENT])
    conn.commit()
    read_model = OmniReadModelService(ds)
    result = read_model.case_360(sales_order_id=400)
    assert result['sales_order_id'] == 400
    assert result['shop_id'] == shop_id
    assert result['order']['order_no'] == 'EC400'
    assert len(result['lines']) == 1
    assert len(result['cases']) == 1
    assert result['cases'][0]['case_no'] == 'CASE-1'
    assert result['after_sales'] == []
    assert len(result['fulfillments']) == 1
    assert len(result['fulfillments'][0]['lines']) == 1
    assert len(result['refunds']) == 1
    ref = result['refunds'][0]
    assert ref['case_id'] == 9001
    assert ref['amount'] == 199.0
    assert ref['mode'] == 'original'
    actions = [item['action'] for item in result['events']]
    assert 'omni_order_intake' in actions
    assert 'after_sale_refund_requested' in actions
    by_case = read_model.case_360(case_id=9001)
    assert by_case['sales_order_id'] == 400
    assert len(by_case['cases']) == 1
    assert read_model.case_360(sales_order_id=400) == result
    scoped_ok = read_model.case_360(
        sales_order_id=400, allowed_shop_ids=[shop_id])
    assert scoped_ok['order']['order_no'] == 'EC400'
    scoped_out = read_model.case_360(
        sales_order_id=400, allowed_shop_ids=[999999])
    assert scoped_out['order'] is None
    assert scoped_out['lines'] == []
    assert scoped_out['cases'] == []
    empty_scope = read_model.case_360(
        sales_order_id=400, allowed_shop_ids=[])
    assert empty_scope['order'] is None


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
