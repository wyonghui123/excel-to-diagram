# ALLOW_RAW_SQL: O-C4-T2 测试直建内存库订单/规则并直查 holds/tasks/approvals/rule_hit_logs
# -*- coding: utf-8 -*-
"""O-C4-T2 · validate 规则执行、审单顺序与阻断零副作用测试。"""
from __future__ import annotations

import io
import json
from contextlib import redirect_stdout

import pytest

from meta.migrations import v589__ecommerce_delivery_restriction as v589
from meta.migrations import v594__omni_validate_rule_type as v594
from meta.migrations.v586__omni_policy_metadata import (
    migrate_conn as migrate_v586,
)
from meta.services.channel_rule_service import ChannelRuleService
from meta.services.omni_order_flow_service import OmniOrderFlowService
from meta.services.omni_order_rule_service import OmniOrderRuleService
from meta.tests.ecommerce.ecommerce_fixtures import (
    ITEM_ID, LOCATION_ID, build_ecom_ds,
)

pytestmark = pytest.mark.unit

MOMENT = '2026-12-15 10:00:00'
MOMENT_LATER = '2026-12-15 11:00:00'

EXTRA_DDL = """
CREATE TABLE IF NOT EXISTS inventory_reservations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    reservation_no TEXT,
    status TEXT DEFAULT 'active',
    demand_object_type TEXT,
    demand_object_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS inventory_locks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER DEFAULT 1,
    item_id INTEGER,
    location_id INTEGER,
    qty REAL,
    reason VARCHAR(200),
    status VARCHAR(20) DEFAULT 'active'
);
"""


def _setup():
    conn, ds, shop_id = build_ecom_ds(shop_active=True)
    conn.executescript(EXTRA_DDL)
    with redirect_stdout(io.StringIO()):
        migrate_v586(conn)
        v589.migrate_conn(conn)
        v594.migrate_conn(conn)
    conn.commit()
    return conn, ds, shop_id


def _create_order(conn, shop_id: int, order_id: int = 200,
                  qty: float = 2, net_amount: float = 200) -> None:
    conn.execute(
        "INSERT INTO sales_orders (id, order_no, document_type_id, order_date, "
        "customer_account_id, org_id, sales_org_id, currency_id, exchange_rate, "
        "net_amount, gross_amount, channel, order_source, source_order_no, "
        "status, created_at, updated_at, tenant_id) VALUES "
        "(?, ?, 1, '2026-12-15', 1, 1, 1, 1, 1, ?, ?, 'ecommerce', 'taobao', "
        "?, 'draft', ?, ?, 1)",
        [order_id, 'EC%s' % order_id, net_amount, net_amount,
         'EXT-%s' % order_id, MOMENT, MOMENT])
    conn.execute(
        "INSERT INTO sales_order_lines (order_id, line_no, line_type_id, "
        "item_id, qty, uom_id, unit_price, net_amount, gross_amount, status, "
        "created_at, updated_at) VALUES (?, '000001', 1, ?, ?, 3, 100, ?, ?, "
        "'open', ?, ?)",
        [order_id, ITEM_ID, qty, qty * 100, qty * 100, MOMENT, MOMENT])
    conn.execute(
        "INSERT INTO channel_order_exts (sales_order_id, shop_id, "
        "external_order_no, external_status, is_pre_sale, created_at, "
        "updated_at, tenant_id) VALUES (?, ?, ?, 'WAIT_SELLER_SEND_GOODS', "
        "0, ?, ?, 1)",
        [order_id, shop_id, 'EXT-%s' % order_id, MOMENT, MOMENT])
    conn.commit()


def _add_rule(conn, rule_key: str, priority: int, condition: dict,
              action: dict, channel: str = 'ecommerce') -> None:
    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, shop_id, priority, condition, action, is_stop_on_match, "
        "is_enabled, version, description, created_at, updated_at, tenant_id) "
        "VALUES (?, ?, 'validate', ?, NULL, ?, ?, ?, 1, 1, 1, 'test', ?, ?, 1)",
        [rule_key, rule_key, channel, priority,
         json.dumps(condition, ensure_ascii=False),
         json.dumps(action, ensure_ascii=False), MOMENT, MOMENT])
    conn.commit()


def _validate_logs(ds, order_id: int):
    return ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'validate' "
        "AND biz_object_id = ? ORDER BY id", [order_id])


def test_validate_allow_order_writes_applied_log_and_continues_to_review():
    conn, ds, shop_id = _setup()
    _add_rule(conn, 'VAL_ALLOW', 1,
              {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 0}]},
              {'type': 'allow_order', 'params': {}})
    _create_order(conn, shop_id, 200)
    service = OmniOrderRuleService(ds)
    result = service.run_order_rules(
        200, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    validation = result['validation']
    assert validation['status'] == 'allowed'
    assert validation['action'] == 'allow_order'
    assert validation['matched'] is True
    assert validation['error_code'] is None
    assert validation['trace_key'] == 'so:200:validate'
    assert result['review'] is not None
    logs = _validate_logs(ds, 200)
    assert len(logs) == 1
    assert logs[0]['outcome'] == 'applied'
    assert logs[0]['is_matched'] == 1
    assert logs[0]['trace_key'] == 'so:200:validate'
    assert int(logs[0]['rule_id']) > 0


def test_validate_hold_blocks_before_reservation_and_is_idempotent():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_HOLD_PO', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 1000}]},
        {'type': 'hold_for_validation', 'params': {
            'reason_code': 'PO_REQUIRED', 'hold_reason': '缺 PO 号',
            'sla_hours': 24, 'required_evidence': ['po_number']}})
    _create_order(conn, shop_id, 201, net_amount=2000)
    flow = OmniOrderFlowService(ds)
    result = flow.intake_order(
        201, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'held'
    assert result['routed'] is False
    assert result['error_code'] == 'VALIDATION_HOLD'
    assert result['reason_code'] == 'PO_REQUIRED'
    validation = result['validation']
    assert validation['status'] == 'held'
    assert validation['detail']['hold_type'] == 'validation'
    assert validation['detail']['hold_id']
    assert validation['detail']['task_id']

    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        "AND record_id = 201")
    assert len(holds) == 1
    assert holds[0]['code'] == 'PO_REQUIRED'
    assert holds[0]['rule_key'] == 'validation:PO_REQUIRED'
    assert holds[0]['released_at'] is None
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'validation_exception'")
    assert len(tasks) == 1
    inputs = json.loads(tasks[0]['inputs'])
    assert inputs['required_evidence'] == ['po_number']
    assert inputs['hold_type'] == 'validation'
    # 阻断时无预占/锁/履约行/decision_key
    assert ds.query('SELECT COUNT(*) AS c FROM fulfillment_orders')[0]['c'] == 0
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines')[0]['c'] == 0
    assert ds.query(
        'SELECT COUNT(*) AS c FROM inventory_reservations')[0]['c'] == 0
    assert ds.query('SELECT COUNT(*) AS c FROM inventory_locks')[0]['c'] == 0
    assert ds.query('SELECT COUNT(*) AS c FROM sales_orders '
                    "WHERE id = 201 AND status = 'confirmed'")[0]['c'] == 0

    logs = _validate_logs(ds, 201)
    assert len(logs) == 1
    assert logs[0]['outcome'] == 'blocked'
    assert logs[0]['is_matched'] == 1
    # 重复审单幂等：不重复建 hold/task/日志
    again = flow.intake_order(
        201, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT_LATER)
    assert again['status'] == 'held'
    assert len(ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        "AND record_id = 201")) == 1
    assert len(ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'validation_exception'")) == 1
    assert len(_validate_logs(ds, 201)) == 1


def test_validate_reject_delegates_to_domain_cancel_service(monkeypatch):
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_REJECT', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 500}]},
        {'type': 'reject_order', 'params': {
            'reason_code': 'RISK_REJECT', 'message': '高风险订单'}})
    _create_order(conn, shop_id, 202, net_amount=600)
    from meta.services.omni_order_change_service import OmniOrderChangeService

    calls = []
    original = OmniOrderChangeService.cancel_order

    def spy(self, sales_order_id, **kwargs):
        calls.append((sales_order_id, kwargs))
        return original(self, sales_order_id, **kwargs)

    monkeypatch.setattr(OmniOrderChangeService, 'cancel_order', spy)
    service = OmniOrderRuleService(ds)
    result = service.validate_order(
        202, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'rejected'
    assert result['error_code'] == 'VALIDATION_REJECTED'
    assert result['detail']['delegated'] == 'OmniOrderChangeService'
    assert len(calls) == 1
    order_id, kwargs = calls[0]
    assert order_id == 202
    assert kwargs.get('reason_code') == 'RISK_REJECT'
    assert kwargs.get('reason') == '高风险订单'
    order = ds.query('SELECT * FROM sales_orders WHERE id = 202')[0]
    assert order['status'] == 'cancelled'
    logs = _validate_logs(ds, 202)
    assert len(logs) == 1
    assert logs[0]['outcome'] == 'blocked'


def test_validate_require_approval_creates_approval_task_and_hold():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_APPROVAL', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 300}]},
        {'type': 'require_approval', 'params': {
            'approval_type': 'credit_override',
            'approvers_role': 'finance_manager', 'sla_hours': 8}})
    _create_order(conn, shop_id, 203, net_amount=400)
    service = OmniOrderRuleService(ds)
    result = service.validate_order(
        203, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'pending_approval'
    assert result['error_code'] == 'VALIDATION_HOLD'
    detail = result['detail']
    assert detail['approval_type'] == 'credit_override'
    assert detail['approval_id']
    assert detail['task_id']
    assert detail['hold_id']
    assert ds.query(
        'SELECT COUNT(*) AS c FROM approvals WHERE status = '
        "'pending'")[0]['c'] == 1
    tasks = ds.query(
        "SELECT * FROM tasks WHERE task_kind = 'validation_approval'")
    assert len(tasks) == 1
    assert ds.query(
        "SELECT COUNT(*) AS c FROM holds WHERE record_id = 203 "
        'AND released_at IS NULL')[0]['c'] == 1
    # 重复校验不重复建审批/任务/挂起
    again = service.validate_order(
        203, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT_LATER)
    assert again['status'] == 'pending_approval'
    assert ds.query(
        "SELECT COUNT(*) AS c FROM approvals WHERE status = 'pending'"
    )[0]['c'] == 1
    assert ds.query(
        "SELECT COUNT(*) AS c FROM tasks WHERE task_kind = "
        "'validation_approval'")[0]['c'] == 1


def test_validate_missing_field_fail_closed_default_hold():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_CREDIT', 1,
        {'all': [{'field': 'credit_status', 'op': 'eq', 'value': 'ok'}]},
        {'type': 'allow_order', 'params': {}})
    _create_order(conn, shop_id, 204, net_amount=100)
    service = OmniOrderRuleService(ds)
    result = service.validate_order(
        204, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'held'
    assert result['error_code'] == 'RULE_FIELD_MISSING'
    assert result['action'] == 'hold_for_validation'
    assert result['missing_fields'] == ['credit_status']
    holds = ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        'AND record_id = 204')
    assert len(holds) == 1
    assert holds[0]['code'] == 'RULE_FIELD_MISSING'
    logs = _validate_logs(ds, 204)
    assert len(logs) == 1
    assert logs[0]['outcome'] == 'fallback'
    assert logs[0]['is_matched'] == 0
    action_result = json.loads(logs[0]['action_result'])
    assert action_result['error_code'] == 'RULE_FIELD_MISSING'
    assert action_result['missing_fields'] == ['credit_status']


def test_validate_no_rules_skips_with_single_idempotent_log():
    conn, ds, shop_id = _setup()
    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, shop_id, priority, condition, action, is_stop_on_match, "
        "is_enabled, version, description, created_at, updated_at, tenant_id) "
        "VALUES ('REVIEW_AUTO', 'REVIEW_AUTO', 'review', 'ecommerce', NULL, 1, "
        "?, ?, 1, 1, 1, 'test', ?, ?, 1)",
        [json.dumps({'all': [
            {'field': 'order_amount', 'op': 'gte', 'value': 0}]}),
         json.dumps({'type': 'auto_confirm', 'params': {}}),
         MOMENT, MOMENT])
    conn.commit()
    _create_order(conn, shop_id, 206)
    service = OmniOrderRuleService(ds)
    result = service.run_order_rules(
        206, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    validation = result['validation']
    assert validation['status'] == 'allowed'
    assert validation['skipped'] is True
    assert validation['error_code'] is None
    assert result['review']['status'] == 'confirmed'
    order = ds.query('SELECT * FROM sales_orders WHERE id = 206')[0]
    assert order['status'] == 'confirmed'
    logs = _validate_logs(ds, 206)
    assert len(logs) == 1
    assert logs[0]['trace_key'] == 'so:206:validate'
    assert logs[0]['rule_id'] == 0 and logs[0]['rule_version'] == 0
    assert logs[0]['is_matched'] == 0
    assert logs[0]['outcome'] == 'skipped'
    # 重复审单不重复写 skip 日志
    service.validate_order(206, actor='tester', moment=MOMENT_LATER)
    assert len(_validate_logs(ds, 206)) == 1


def test_validate_api_error_codes(monkeypatch):
    from flask import Flask

    from meta.api.omni_api import init_services, omni_bp, omni_compat_bp
    from meta.services.auth_middleware import token_blacklist_service
    from meta.services.token_service import TokenService

    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_HOLD', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
        {'type': 'hold_for_validation',
         'params': {'reason_code': 'PO_REQUIRED'}})
    _create_order(conn, shop_id, 207)
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: {
            'user_id': 1, 'username': 'omni_admin',
            'permissions': ['sales_order:read', 'sales_order:update'],
            'token_version': 0}))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(omni_bp)
    app.register_blueprint(omni_compat_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer omni-test-token'})
    hold_resp = client.post('/api/omni/orders/207/validate', json={})
    assert hold_resp.status_code == 409
    assert hold_resp.get_json()['code'] == 'VALIDATION_HOLD'
    intake = client.post('/api/omni/orders/207/intake', json={})
    assert intake.status_code == 409
    assert intake.get_json()['code'] == 'VALIDATION_HOLD'

    conn.execute(
        "INSERT INTO order_processing_rules (rule_key, name, rule_type, "
        "channel, shop_id, priority, condition, action, is_stop_on_match, "
        "is_enabled, version, description, created_at, updated_at, tenant_id) "
        "VALUES ('VAL_REJECT', 'VAL_REJECT', 'validate', 'ecommerce', NULL, "
        "0, ?, ?, 1, 1, 1, 'test', ?, ?, 1)",
        [json.dumps({'all': [
            {'field': 'order_amount', 'op': 'gte', 'value': 100}]}),
         json.dumps({'type': 'reject_order',
                     'params': {'reason_code': 'RISK_REJECT'}}),
         MOMENT, MOMENT])
    conn.commit()
    _create_order(conn, shop_id, 208)
    reject_resp = client.post('/api/omni/orders/208/validate', json={})
    assert reject_resp.status_code == 409
    assert reject_resp.get_json()['code'] == 'VALIDATION_REJECTED'
    assert LOCATION_ID  # 夹具常量使用校验


def _review_logs(ds, order_id: int):
    return ds.query(
        "SELECT * FROM rule_hit_logs WHERE rule_type = 'review' "
        "AND biz_object_id = ? ORDER BY id", [order_id])


def test_platform_review_runs_validate_then_review_single_skip_log():
    conn, ds, shop_id = _setup()
    _create_order(conn, shop_id, 210)
    service = ChannelRuleService(ds)
    result = service.review_order(
        210, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['action'] == 'auto_confirm'
    assert result['status'] == 'confirmed'
    validation = result['validation']
    assert validation['status'] == 'allowed'
    assert validation['skipped'] is True
    assert validation['trace_key'] == 'so:210:validate'
    validate_logs = _validate_logs(ds, 210)
    assert len(validate_logs) == 1
    assert validate_logs[0]['trace_key'] == 'so:210:validate'
    assert validate_logs[0]['rule_id'] == 0
    assert validate_logs[0]['rule_version'] == 0
    assert validate_logs[0]['is_matched'] == 0
    assert validate_logs[0]['outcome'] == 'skipped'
    review_logs = _review_logs(ds, 210)
    assert review_logs
    # validate 先于 review 仅一次
    assert validate_logs[0]['id'] < review_logs[0]['id']
    again = service.review_order(
        210, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT_LATER)
    assert again['validation']['status'] == 'allowed'
    assert len(_validate_logs(ds, 210)) == 1


def test_platform_review_validate_hold_blocks_review_and_side_effects():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_PLATFORM_HOLD', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
        {'type': 'hold_for_validation',
         'params': {'reason_code': 'PLATFORM_PO_REQUIRED'}})
    _create_order(conn, shop_id, 211)
    service = ChannelRuleService(ds)
    result = service.review_order(
        211, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT)
    assert result['status'] == 'held'
    assert result['action'] == 'hold_for_validation'
    assert result['error_code'] == 'VALIDATION_HOLD'
    assert result['reason_code'] == 'PLATFORM_PO_REQUIRED'
    assert result['review'] is None
    assert result['routed'] is False
    assert result['validation']['status'] == 'held'
    assert result['detail']['hold_type'] == 'validation'
    assert _review_logs(ds, 211) == []
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_orders')[0]['c'] == 0
    assert ds.query(
        'SELECT COUNT(*) AS c FROM fulfillment_order_lines')[0]['c'] == 0
    assert ds.query(
        'SELECT COUNT(*) AS c FROM inventory_reservations')[0]['c'] == 0
    assert ds.query('SELECT COUNT(*) AS c FROM inventory_locks')[0]['c'] == 0
    order = ds.query('SELECT * FROM sales_orders WHERE id = 211')[0]
    assert order['status'] == 'draft'
    again = service.review_order(
        211, context={'payment_status': 'paid'}, actor='tester',
        moment=MOMENT_LATER)
    assert again['status'] == 'held'
    assert len(_validate_logs(ds, 211)) == 1
    assert len(ds.query(
        "SELECT * FROM holds WHERE object_type = 'sales_order' "
        'AND record_id = 211')) == 1


def test_platform_review_snapshot_fields_drive_validate():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_SNAPSHOT', 1,
        {'all': [
            {'field': 'channel', 'op': 'eq', 'value': 'ecommerce'},
            {'field': 'shop_id', 'op': 'eq', 'value': shop_id},
            {'field': 'order_source', 'op': 'eq', 'value': 'taobao'},
            {'field': 'order_amount', 'op': 'gte', 'value': 200},
            {'field': 'line_qty', 'op': 'eq', 'value': 2},
            {'field': 'payment_status', 'op': 'eq', 'value': 'paid'},
            {'field': 'risk_level', 'op': 'eq', 'value': 0},
        ]},
        {'type': 'allow_order', 'params': {}})
    _create_order(conn, shop_id, 212, qty=2, net_amount=200)
    service = ChannelRuleService(ds)
    result = service.review_order(212, actor='tester', moment=MOMENT)
    assert result['validation']['matched'] is True
    assert result['validation']['action'] == 'allow_order'
    assert result['status'] == 'confirmed'


def test_platform_review_snapshot_overrides_drive_validate():
    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_TAG_RISK', 1,
        {'all': [
            {'field': 'item_tag', 'op': 'eq', 'value': 'fragile'},
            {'field': 'risk_level', 'op': 'gte', 'value': 80},
        ]},
        {'type': 'hold_for_validation',
         'params': {'reason_code': 'FRAGILE_RISK'}})
    _create_order(conn, shop_id, 213)
    service = ChannelRuleService(ds)
    result = service.review_order(
        213, context={'item_tag': 'fragile', 'risk_level': 90},
        actor='tester', moment=MOMENT)
    assert result['validation']['status'] == 'held'
    assert result['reason_code'] == 'FRAGILE_RISK'
    assert result['review'] is None


def test_platform_review_api_validation_error_codes(monkeypatch):
    from flask import Flask

    from meta.api.ecommerce_api import ecommerce_bp
    from meta.api.ecommerce_api import init_services as init_ecom_services
    from meta.services.auth_middleware import token_blacklist_service
    from meta.services.token_service import TokenService

    conn, ds, shop_id = _setup()
    _add_rule(
        conn, 'VAL_API_HOLD', 1,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
        {'type': 'hold_for_validation',
         'params': {'reason_code': 'API_HOLD'}})
    _create_order(conn, shop_id, 214)
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: {
            'user_id': 1, 'username': 'ecom_admin',
            'permissions': ['sales_order:update', 'sales_order:read'],
            'token_version': 0, 'shop_ids': [shop_id]}))
    monkeypatch.setattr(token_blacklist_service, 'is_blacklisted',
                        lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_ecom_services(ds)
    app.register_blueprint(ecommerce_bp)
    client = app.test_client()
    client.environ_base.update(
        {'HTTP_AUTHORIZATION': 'Bearer ecom-test-token'})
    hold = client.post('/api/ecommerce/orders/214/review',
                       json={'now': MOMENT})
    assert hold.status_code == 409
    body = hold.get_json()
    assert body['code'] == 'VALIDATION_HOLD'
    assert body['details']['status'] == 'held'

    conn.execute(
        "DELETE FROM order_processing_rules WHERE rule_type = 'validate'")
    _add_rule(
        conn, 'VAL_API_REJECT', 0,
        {'all': [{'field': 'order_amount', 'op': 'gte', 'value': 100}]},
        {'type': 'reject_order',
         'params': {'reason_code': 'API_REJECT'}})
    _create_order(conn, shop_id, 215)
    rejected = client.post('/api/ecommerce/orders/215/review',
                           json={'now': MOMENT})
    assert rejected.status_code == 409
    assert rejected.get_json()['code'] == 'VALIDATION_REJECTED'

    conn.execute(
        "DELETE FROM order_processing_rules WHERE rule_type = 'validate'")
    _add_rule(
        conn, 'VAL_API_MISSING', 0,
        {'all': [{'field': 'credit_status', 'op': 'eq', 'value': 'ok'}]},
        {'type': 'allow_order', 'params': {}})
    _create_order(conn, shop_id, 216)
    missing = client.post('/api/ecommerce/orders/216/review',
                          json={'now': MOMENT})
    assert missing.status_code == 409
    assert missing.get_json()['code'] == 'RULE_FIELD_MISSING'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
