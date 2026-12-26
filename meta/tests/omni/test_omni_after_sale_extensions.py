# ALLOW_RAW_SQL: O-C4-T3 售后扩展动作测试直查 rule_hit_log/inventory_transactions/余额
# -*- coding: utf-8 -*-
"""O-C4-T3 · after_sale 扩展动作（退货费 / 扣款 / 首扫即退 / 处置映射）测试。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from meta.services.omni_after_sale_service import OmniAfterSaleService
from meta.services.omni_common import OmniError
from meta.tests.inventory_test_doubles import ITEM_ID, LOCATION_ID, UOM_ID
from meta.tests.omni import test_omni_after_sale_service as legacy
from meta.tests.omni.omni_fixtures import add_rule

MOMENT = legacy.MOMENT
_STATE = {'ds': None}


def _build():
    conn, ds = legacy._build()
    # legacy 夹具里 holds.record_id 为 TEXT，与 canonical schema（INTEGER）不一致，PG 严格类型比较会报错
    conn.execute('DROP TABLE IF EXISTS holds')
    conn.execute(
        'CREATE TABLE holds (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1, object_type VARCHAR(200) NOT NULL, '
        'record_id INTEGER NOT NULL, rule_key VARCHAR(200) NOT NULL, '
        'code VARCHAR(200), reason VARCHAR(200), applied_by VARCHAR(200), '
        'applied_at DATETIME NOT NULL, released_by VARCHAR(200), released_at DATETIME)')
    _STATE['ds'] = ds
    return conn, ds


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    import meta.services.equipment_case_executor  # noqa: F401
    import meta.services.inventory_case_executor  # noqa: F401
    from meta.core import bo_framework as _bf_mod
    from meta.services import sales_order_return_actions as _so_ra
    from meta.services.document_number_service import DocumentNumberService

    seq = {'n': 0}

    def _fake_allocate(self, object_type, payload, *, required=False):
        seq['n'] += 1
        return 'SO-AS-%04d' % seq['n']

    monkeypatch.setattr(DocumentNumberService, 'allocate_for', _fake_allocate)
    monkeypatch.setattr(_so_ra, 'ensure_idempotency_table', lambda ds: None)
    table_map = {
        'sales_order': 'sales_orders',
        'sales_order_line': 'sales_order_lines',
        'sales_order_schedule': 'sales_order_schedules',
    }

    def _fake_execute(object_type, action, params=None):
        if action != 'crud_create':
            raise AssertionError('unexpected bo action: %s' % action)
        ds = _STATE['ds']
        table = table_map[object_type]
        cols = set(ds.get_table_columns(table))
        data = {k: v for k, v in (params or {}).items() if k in cols}
        new_id = ds.insert(table, data)
        return SimpleNamespace(success=True, data={'id': new_id}, message='')

    monkeypatch.setattr(_bf_mod.bo_framework, 'execute', _fake_execute)
    yield


def _batch(**extra):
    actions = [
        {'type': 'allow_return', 'params': {'window_days': 30}},
        {'type': 'allow_exchange', 'params': {'allowed': True,
                                              'window_days': 30}},
        {'type': 'route_return_location', 'params': {}},
        {'type': 'refund_mode', 'params': {'mode': 'original'}},
        {'type': 'require_inspection', 'params': {'required': True}},
        {'type': 'require_platform_sync', 'params': {'required': False}},
    ]
    for key, value in extra.items():
        actions.append({'type': key, 'params': value})
    return {'type': 'batch', 'params': {'actions': actions}}


def _payload(**overrides):
    return legacy._order_payload(**overrides)


def _action_logs(ds, case_no: str, action_type: str):
    return ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'after_sale' "
        "AND trace_key LIKE ? ORDER BY id",
        ['after_sale:%s:%s%%' % (case_no, action_type)])


# ------------------------------------------------------------------ 分段资格 / 更严窗口
def test_segment_eligibility_and_stricter_window():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds)
    # 分段规则：VIP（高退货率/激活保修）放宽窗口到 15 天，但平台更严窗口 7 天优先
    add_rule(
        ds, 'AS_SEG_VIP', 'after_sale',
        {'all': [
            {'field': 'buyer_tier', 'op': 'eq', 'value': 'vip'},
            {'field': 'return_rate', 'op': 'lte', 'value': 0.2},
        ]},
        _batch(**{'allow_return': {'window_days': 15,
                                   'platform_window_days': 7}}),
        priority=1, channel='all', is_stop_on_match=1)
    add_rule(
        ds, 'AS_WARRANTY', 'after_sale',
        {'all': [{'field': 'warranty_status', 'op': 'eq', 'value': 'active'}]},
        _batch(**{'allow_return': {'window_days': 30}}),
        priority=0, channel='all', is_stop_on_match=1)

    # VIP 10 天前签收：平台更严窗口 7 天生效 → 过期
    vip = svc.create_after_sale(_payload(
        request_seq='seg-vip', delivered_at='2026-12-06 10:00:00',
        buyer_tier='vip', return_rate=0.1), actor='tester')
    assert vip['prejudge']['window_days'] == 7
    assert vip['prejudge']['decision'] == 'rejected'
    assert vip['prejudge']['rejection_code'] == 'AFTER_SALE_WINDOW_EXPIRED'

    # 保修 active：优先级更高规则放宽到 30 天 → 受理
    warranty = svc.create_after_sale(_payload(
        request_seq='seg-war', delivered_at='2026-12-06 10:00:00',
        buyer_tier='vip', return_rate=0.1, warranty_status='active'),
        actor='tester')
    assert warranty['prejudge']['window_days'] == 30
    assert warranty['prejudge']['decision'] == 'accepted'

    # 普通客户：兜底策略窗口 7 天 → 10 天前签收过期
    normal = svc.create_after_sale(_payload(
        request_seq='seg-normal', delivered_at='2026-12-06 10:00:00',
        buyer_tier='normal'), actor='tester')
    assert normal['prejudge']['window_days'] == 7
    assert normal['prejudge']['decision'] == 'rejected'


# ------------------------------------------------------------------ 退货费
def test_apply_return_fee_flows_into_refund_request():
    conn, ds = _build()
    port = legacy._StubRefundPort()
    svc = OmniAfterSaleService(ds, refund_port=port)
    add_rule(
        ds, 'AS_FEE', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        _batch(**{'apply_return_fee': {
            'fee_type': 'restocking', 'rate': 0.1, 'cap_amount': 15,
            'waive_on': 'quality_issue'}}),
        priority=1, channel='all', is_stop_on_match=1)
    created = svc.create_after_sale(_payload(
        request_seq='fee-1', amount=200, is_quality_issue=False),
        actor='tester')
    case_id = created['case']['id']
    case_no = created['case']['case_no']
    assert created['prejudge']['return_fee']['amount'] == 15.0
    seen = _action_logs(ds, case_no, 'apply_return_fee')
    assert len(seen) == 1
    assert seen[0]['outcome'] == 'applied'
    svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 2, 'disposition': 'restock',
        'location_id': LOCATION_ID}, actor='inspector')
    refund = svc.request_refund(case_id, {'as_of': MOMENT, 'amount': 200},
                                actor='finance')
    assert refund['refund']['return_fee'] == 15.0
    assert refund['refund']['net_amount'] == 185.0
    sent = port.calls[-1]
    assert sent['gross_amount'] == 200.0
    assert sent['return_fee'] == 15.0
    assert sent['net_amount'] == 185.0

    waived = svc.create_after_sale(_payload(
        request_seq='fee-2', amount=200, is_quality_issue=True,
        line_id=1), actor='tester')
    assert waived['prejudge']['return_fee']['waived'] is True
    assert waived['prejudge']['return_fee']['amount'] == 0.0


# ------------------------------------------------------------------ 扣款（证据 / 审批）
def test_chargeback_requires_evidence_and_deducts_refund():
    conn, ds = _build()
    port = legacy._StubRefundPort()
    svc = OmniAfterSaleService(ds, refund_port=port)
    add_rule(
        ds, 'AS_CHARGEBACK', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        _batch(**{'chargeback_deduction': {
            'reason': 'damaged', 'require_evidence': True,
            'amount_rule': {'mode': 'per_unit', 'amount': 10}}}),
        priority=1, channel='all', is_stop_on_match=1)
    created = svc.create_after_sale(_payload(
        request_seq='cb-1', amount=200), actor='tester')
    case_id = created['case']['id']
    case_no = created['case']['case_no']
    svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    with pytest.raises(OmniError) as exc:
        svc.inspect_after_sale(case_id, {
            'as_of': MOMENT, 'inspect_qty': 2, 'defective_qty': 1,
            'disposition': 'restock', 'location_id': LOCATION_ID},
            actor='inspector')
    assert exc.value.code == 'AFTER_SALE_CHARGEBACK_NO_EVIDENCE'
    assert not ds.query(
        "SELECT * FROM inventory_transactions WHERE source_doc_type = "
        "'after_sale' AND source_doc_id = ?", [case_id])
    blocked_logs = _action_logs(ds, case_no, 'chargeback_deduction')
    assert blocked_logs and blocked_logs[-1]['outcome'] == 'blocked'

    inspected = svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 2, 'defective_qty': 1,
        'disposition': 'restock', 'location_id': LOCATION_ID,
        'evidence': ['inspect-photo-1.jpg']}, actor='inspector')
    chargeback = inspected['inspection']['chargeback']
    assert chargeback['status'] == 'applied'
    assert chargeback['amount'] == 10.0
    assert chargeback['evidence'] == ['inspect-photo-1.jpg']
    logs = _action_logs(ds, case_no, 'chargeback_deduction')
    assert logs[-1]['outcome'] == 'applied'

    refund = svc.request_refund(case_id, {'as_of': MOMENT, 'amount': 100},
                                actor='finance')
    assert refund['refund']['chargeback_deduction'] == 10.0
    assert refund['refund']['net_amount'] == 90.0
    assert port.calls[-1]['chargeback_deduction'] == 10.0
    assert port.calls[-1]['net_amount'] == 90.0


def test_chargeback_over_threshold_enters_approval_without_deduction():
    conn, ds = _build()
    port = legacy._StubRefundPort()
    svc = OmniAfterSaleService(ds, refund_port=port)
    add_rule(
        ds, 'AS_CHARGEBACK_APPROVAL', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        _batch(**{
            'refund_mode': {'mode': 'original', 'approval_threshold': 5},
            'chargeback_deduction': {
                'reason': 'short_qty', 'require_evidence': True,
                'amount_rule': {'mode': 'fixed', 'amount': 10}}}),
        priority=1, channel='all', is_stop_on_match=1)
    created = svc.create_after_sale(_payload(
        request_seq='cb-app-1', amount=200), actor='tester')
    case_id = created['case']['id']
    svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    svc.approve_after_sale(case_id, {'as_of': MOMENT, 'approved': True},
                           actor='manager')
    pending = svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 2, 'defective_qty': 1,
        'disposition': 'restock', 'location_id': LOCATION_ID,
        'evidence': ['photo-2.jpg']}, actor='inspector')
    chargeback = pending['inspection']['chargeback']
    assert chargeback['status'] == 'pending_approval'
    assert chargeback['approval_task_id']
    tasks = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                     [chargeback['approval_task_id']])
    assert len(tasks) == 1
    refund = svc.request_refund(case_id, {'as_of': MOMENT, 'amount': 100},
                                actor='finance')
    assert refund['refund']['chargeback_deduction'] == 0.0
    assert refund['refund']['net_amount'] == 100.0


# ------------------------------------------------------------------ 首扫即退
def test_early_refund_first_scan_thresholds_and_fallback():
    conn, ds = _build()
    port = legacy._StubRefundPort()
    svc = OmniAfterSaleService(ds, refund_port=port)
    add_rule(
        ds, 'AS_FIRST_SCAN', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        _batch(**{'early_refund_on_first_scan': {
            'max_amount': 100, 'max_rate': 0.2,
            'require_risk_pass': True, 'sla_hours': 4}}),
        priority=1, channel='all', is_stop_on_match=1)
    created = svc.create_after_sale(_payload(
        request_seq='scan-1', amount=100, return_rate=0.1), actor='tester')
    case_id = created['case']['id']
    case_no = created['case']['case_no']
    with pytest.raises(OmniError) as no_risk:
        svc.early_refund_on_first_scan(case_id, {
            'as_of': MOMENT, 'return_rate': 0.1}, actor='cs')
    assert no_risk.value.code == 'AFTER_SALE_EARLY_REFUND_BLOCKED'
    assert no_risk.value.details['reason'] == 'RISK_NOT_PASSED'
    assert no_risk.value.details['fallback'] == 'refund_after_receipt'
    assert not port.calls
    logs = _action_logs(ds, case_no, 'early_refund_on_first_scan')
    assert logs and logs[-1]['outcome'] == 'blocked'

    with pytest.raises(OmniError) as high_rate:
        svc.early_refund_on_first_scan(case_id, {
            'as_of': MOMENT, 'return_rate': 0.5, 'risk_pass': True},
            actor='cs')
    assert high_rate.value.code == 'AFTER_SALE_EARLY_REFUND_BLOCKED'
    assert high_rate.value.details['reason'] == 'RETURN_RATE_EXCEEDED'

    passed = svc.early_refund_on_first_scan(case_id, {
        'as_of': MOMENT, 'return_rate': 0.1, 'risk_pass': True},
        actor='cs')
    assert passed['refund']['early_refund'] is True
    assert passed['refund']['status'] == 'pending_l1'
    assert passed['refund']['net_amount'] == 100.0
    assert len(port.calls) == 1
    assert port.calls[0]['trigger'] == 'first_scan'
    assert port.calls[0]['sla_hours'] == 4
    applied_logs = _action_logs(ds, case_no, 'early_refund_on_first_scan')
    assert applied_logs[-1]['outcome'] == 'applied'
    again = svc.early_refund_on_first_scan(case_id, {
        'as_of': MOMENT, 'return_rate': 0.1, 'risk_pass': True},
        actor='cs')
    assert again['idempotent'] is True
    assert len(port.calls) == 1

    over = svc.create_after_sale(_payload(
        request_seq='scan-2', amount=200, return_rate=0.1), actor='tester')
    with pytest.raises(OmniError) as high_amount:
        svc.early_refund_on_first_scan(over['case']['id'], {
            'as_of': MOMENT, 'return_rate': 0.1, 'risk_pass': True},
            actor='cs')
    assert high_amount.value.details['reason'] == 'AMOUNT_EXCEEDS_MAX'
    assert high_amount.value.details['fallback'] == 'refund_after_receipt'


def test_early_refund_approval_threshold_blocks_until_approved():
    conn, ds = _build()
    port = legacy._StubRefundPort()
    svc = OmniAfterSaleService(ds, refund_port=port)
    add_rule(
        ds, 'AS_FIRST_SCAN_APPROVAL', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        _batch(**{'early_refund_on_first_scan': {
            'max_amount': 5000, 'max_rate': 0.5,
            'require_risk_pass': True, 'sla_hours': 2}}),
        priority=1, channel='all', is_stop_on_match=1)
    created = svc.create_after_sale(_payload(
        request_seq='scan-app-1', amount=1500, return_rate=0.1),
        actor='tester')
    case_id = created['case']['id']
    with pytest.raises(OmniError) as blocked:
        svc.early_refund_on_first_scan(case_id, {
            'as_of': MOMENT, 'return_rate': 0.1, 'risk_pass': True},
            actor='cs')
    assert blocked.value.code == 'AFTER_SALE_EARLY_REFUND_BLOCKED'
    assert blocked.value.details['reason'] == 'APPROVAL_REQUIRED'
    tasks = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                     ['after_sale_early_refund_approval:%s' % case_id])
    assert len(tasks) == 1
    assert not port.calls
    passed = svc.early_refund_on_first_scan(case_id, {
        'as_of': MOMENT, 'return_rate': 0.1, 'risk_pass': True,
        'approved': True}, actor='manager')
    assert passed['refund']['status'] == 'pending_l1'
    assert len(port.calls) == 1


# ------------------------------------------------------------------ 处置映射
def test_assign_disposition_maps_to_inventory_posting():
    conn, ds = _build()
    svc = OmniAfterSaleService(ds)
    add_rule(
        ds, 'AS_DISPOSITION', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        _batch(**{'assign_disposition': {
            'disposition': 'quarantine', 'target_location_id': LOCATION_ID}}),
        priority=1, channel='all', is_stop_on_match=1)
    created = svc.create_after_sale(_payload(
        request_seq='disp-1', amount=200), actor='tester')
    case_id = created['case']['id']
    case_no = created['case']['case_no']
    svc.approve_after_sale(case_id, {'as_of': MOMENT}, actor='approver')
    inspected = svc.inspect_after_sale(case_id, {
        'as_of': MOMENT, 'inspect_qty': 2}, actor='inspector')
    inspection = inspected['inspection']
    assert inspection['disposition'] == 'quarantine'
    assert inspection['disposition_source'] == 'rule'
    assert inspection['stock_status'] == 'inspection'
    assert inspection['location_id'] == LOCATION_ID
    assert inspection['postings'][0]['posted'] is True
    txns = ds.query(
        "SELECT * FROM inventory_transactions WHERE source_doc_type = "
        "'after_sale' AND source_doc_id = ?", [case_id])
    assert len(txns) == 1
    assert txns[0]['stock_status'] == 'inspection'
    balance = ds.query(
        "SELECT qty_on_hand FROM inventory_balances WHERE location_id = ? "
        "AND item_id = ? AND stock_status = 'inspection'",
        [LOCATION_ID, ITEM_ID])
    assert balance and as_float(balance[0]['qty_on_hand']) == 2.0
    logs = _action_logs(ds, case_no, 'assign_disposition')
    assert logs and logs[-1]['outcome'] == 'applied'
    action_result = logs[-1]['action_result']
    assert 'postings' in action_result or 'result' in action_result

    # 显式处置：return_to_vendor → blocked 入库，仍只经 InventoryPostingService
    assigned = svc.assign_disposition(
        case_id, {'as_of': MOMENT, 'disposition': 'return_to_vendor',
                  'qty': 1, 'target_location_id': LOCATION_ID},
        actor='warehouse')
    assert assigned['stock_status'] == 'blocked'
    assert assigned['postings'][0]['posted'] is True
    blocked_txn = ds.query(
        "SELECT * FROM inventory_transactions WHERE source_doc_type = "
        "'after_sale' AND source_doc_id = ? AND stock_status = 'blocked'",
        [case_id])
    assert len(blocked_txn) == 1


def as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
