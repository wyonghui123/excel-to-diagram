# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件使用自建临时 SQLite 事实表夹具（无对应 Factory）
"""客户信用特批（Release Request）闭环契约测试。"""
from __future__ import annotations

import json
from decimal import Decimal

import pytest

from meta.services.customer_credit.check_service import (
    CustomerCreditCheckService,
)
from meta.services.customer_credit.common import CustomerCreditError
from meta.services.customer_credit.fingerprint import load_source_doc
from meta.services.customer_credit.release_actions import (
    approve_handler,
    cancel_request_handler,
    create_request_handler,
    reject_handler,
)
from meta.services.customer_credit.release_service import ReleaseService
from meta.tests.shared.customer_credit_env import (
    add_order,
    add_profile,
    build_env,
    counts,
    set_mode,
)

pytestmark = pytest.mark.unit
AS_OF = '2026-12-19'


def _setup_special(tmp_path, credit_limit=1000):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=credit_limit, control_strength='special_approval')
    add_order(ds, 1, gross_amount=1500, status='draft',
              lines=[{'id': 101, 'gross_amount': 1500}])
    return ds, ReleaseService(ds)


def test_full_flow_create_approve_release_consume(tmp_path, monkeypatch):
    ds, svc = _setup_special(tmp_path)
    fp = load_source_doc(ds, 'sales_order', 1)['fingerprint']
    req = svc.create_request('sales_order', 1, '客户大额订单申请特批',
                             actor_id=9, as_of_date=AS_OF)
    assert req['status'] == 'pending'
    assert req['source_fingerprint'] == fp
    assert req['requested_amount_base'] == 1500.0
    assert req['projected_exposure_base'] == 1500.0
    assert req['snapshot_json']['schema_version'] == 1
    log = ds.query('SELECT * FROM customer_credit_check_logs WHERE id = ?',
                   (int(req['check_log_id']),))[0]
    assert log['decision'] == 'require_approval'
    assert log['check_stage'] == 'simulate'
    assert log['source_fingerprint'] == fp

    # 重复申请拒绝
    with pytest.raises(CustomerCreditError) as exc:
        svc.create_request('sales_order', 1, '再次申请特批', as_of_date=AS_OF)
    assert exc.value.code == 'CREDIT_RELEASE_DUPLICATE'

    # 平台审批回调通过（action runtime handler）
    import meta.core.action_handler as ah
    monkeypatch.setattr(ah, 'resolve_action_ds', lambda: ds)
    res = approve_handler({'id': req['id'], 'actor_id': 7}, {})
    assert res['success'] is True
    assert res['data']['status'] == 'approved'
    assert res['data']['approver_id'] == 7
    assert res['data']['approved_at']

    # 提交动作匹配有效特批 → released，但 submit 不消费
    check_svc = CustomerCreditCheckService(ds)
    r_submit = check_svc.check_order(1, 'submit', as_of_date=AS_OF)
    assert r_submit['decision'] == 'released'
    assert r_submit['reason_code'] == 'CREDIT_LIMIT_EXCEEDED'
    assert r_submit['release_request_id'] == req['id']
    assert r_submit['action_allowed'] is True
    assert r_submit['error'] is None
    row = svc.get_request(req['id'])
    assert row['status'] == 'approved'
    assert row['consumed_at'] is None

    # 订单提交落库后 confirm → released 并消费
    ds.execute("UPDATE sales_orders SET status = 'submitted' WHERE id = 1")
    r_confirm = check_svc.check_order(1, 'confirm', as_of_date=AS_OF)
    assert r_confirm['decision'] == 'released'
    assert r_confirm['action_allowed'] is True
    consumed = svc.get_request(req['id'])
    assert consumed['status'] == 'consumed'
    assert consumed['consumed_at'] is not None
    assert consumed['consumed_by_action'] == 'order_confirm'

    # 重复消费拒绝
    with pytest.raises(CustomerCreditError) as exc2:
        svc.consume_release(req['id'], 'order_confirm')
    assert exc2.value.code == 'CREDIT_RELEASE_DUPLICATE_CONSUME'

    # 已消费后 confirm 再次检查 → 不再放行
    r_again = check_svc.check_order(1, 'confirm', as_of_date=AS_OF)
    assert r_again['decision'] == 'require_approval'
    assert r_again['release_request_id'] is None
    assert r_again['action_allowed'] is False
    assert r_again['error']['code'] == 'CREDIT_RELEASE_REQUIRED'


def test_fingerprint_change_and_status_change_invalidation(tmp_path):
    ds, svc = _setup_special(tmp_path)
    req = svc.create_request('sales_order', 1, '大额订单特批', as_of_date=AS_OF)
    svc.on_approved(req['id'], approver_id=7)
    # 改金额 → 指纹变化 → 放行失效
    ds.execute('UPDATE sales_orders SET gross_amount = 1600 WHERE id = 1')
    ds.execute('UPDATE sales_order_lines SET gross_amount = 1600 WHERE id = 101')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'require_approval'
    assert r['release_request_id'] is None
    assert r['action_allowed'] is False

    # 仅状态变化 → 指纹不变 → 仍可放行（同一业务状态下有效）
    ds.execute('UPDATE sales_orders SET gross_amount = 1500 WHERE id = 1')
    ds.execute('UPDATE sales_order_lines SET gross_amount = 1500 WHERE id = 101')
    ds.execute("UPDATE sales_orders SET status = 'submitted' WHERE id = 1")
    r2 = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r2['decision'] == 'released'
    assert r2['release_request_id'] == req['id']


def test_expiry_derived_not_stored_and_rejected(tmp_path):
    ds, svc = _setup_special(tmp_path)
    req = svc.create_request('sales_order', 1, '大额订单特批',
                             valid_until='2099-01-01 00:00:00',
                             as_of_date=AS_OF)
    svc.on_approved(req['id'], approver_id=7)
    ds.execute(
        "UPDATE customer_credit_release_requests SET valid_until = '2020-01-01 00:00:00' "
        "WHERE id = ?", (int(req['id']),))
    present = svc.present_request(svc.get_request(req['id']))
    assert present['status'] == 'approved'  # 存储状态不变，expired 实时派生
    assert present['display_status'] == 'expired'
    assert present['is_expired'] is True
    assert present['can_consume'] is False

    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'require_approval'
    assert r['action_allowed'] is False

    with pytest.raises(CustomerCreditError) as exc:
        svc.consume_release(req['id'], 'order_confirm')
    assert exc.value.code == 'CREDIT_RELEASE_EXPIRED'

    # 创建时 valid_until 必须晚于当前时间
    with pytest.raises(CustomerCreditError) as exc2:
        svc.create_request('sales_order', 1, '大额订单特批',
                           valid_until='2020-01-01 00:00:00')
    assert exc2.value.code == 'CREDIT_RELEASE_VALIDATION'


def test_block_and_frozen_cannot_create_release(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=1000, control_strength='block')
    add_order(ds, 1, gross_amount=1500, status='draft',
              lines=[{'id': 101, 'gross_amount': 1500}])
    svc = ReleaseService(ds)
    with pytest.raises(CustomerCreditError) as exc:
        svc.create_request('sales_order', 1, '大额订单特批', as_of_date=AS_OF)
    assert exc.value.code in ('CREDIT_RELEASE_NOT_ALLOWED', 'CREDIT_RELEASE_NOT_REQUIRED')

    # frozen 明确不可特批
    ds.execute("UPDATE customer_credit_profiles SET credit_status = 'frozen'")
    with pytest.raises(CustomerCreditError) as exc2:
        svc.create_request('sales_order', 1, '大额订单特批', as_of_date=AS_OF)
    assert exc2.value.code == 'CREDIT_RELEASE_NOT_ALLOWED'
    assert counts(ds, 'customer_credit_release_requests') == 0


def test_create_requires_enforce_and_require_approval(tmp_path):
    ds, svc = _setup_special(tmp_path, credit_limit=10000)
    # 未超限 → 无需特批
    add_order(ds, 2, gross_amount=100, status='draft',
              lines=[{'id': 201, 'gross_amount': 100}])
    with pytest.raises(CustomerCreditError) as exc:
        svc.create_request('sales_order', 2, '不超限申请特批', as_of_date=AS_OF)
    assert exc.value.code == 'CREDIT_RELEASE_NOT_REQUIRED'
    # shadow 模式不可创建
    set_mode(ds, 'shadow')
    with pytest.raises(CustomerCreditError) as exc2:
        svc.create_request('sales_order', 1, '影子里创建特批', as_of_date=AS_OF)
    assert exc2.value.code == 'CREDIT_RELEASE_INVALID'


def test_cancel_and_reject_and_handlers(tmp_path, monkeypatch):
    ds, svc = _setup_special(tmp_path)
    import meta.core.action_handler as ah
    monkeypatch.setattr(ah, 'resolve_action_ds', lambda: ds)

    res_create = create_request_handler({
        'source_doc_type': 'sales_order', 'source_doc_id': 1,
        'reason': '大额订单申请特批', 'actor_id': 9,
        'as_of_date': AS_OF,
    }, {})
    assert res_create['success'] is True
    rid = res_create['data']['id']

    res_cancel = cancel_request_handler({'id': rid}, {})
    assert res_cancel['success'] is True
    assert res_cancel['data']['status'] == 'cancelled'
    # 幂等撤销
    assert cancel_request_handler({'id': rid}, {})['data']['status'] == 'cancelled'
    # 已撤销不可消费
    with pytest.raises(CustomerCreditError) as exc:
        svc.consume_release(rid, 'order_confirm')
    assert exc.value.code == 'CREDIT_RELEASE_STATE_INVALID'

    # 新建并驳回
    res_create2 = create_request_handler({
        'source_doc_type': 'sales_order', 'source_doc_id': 1,
        'reason': '再次申请特批', 'actor_id': 9, 'as_of_date': AS_OF,
    }, {})
    rid2 = res_create2['data']['id']
    res_reject = reject_handler({'id': rid2, 'reason': '额度不足', 'actor_id': 8}, {})
    assert res_reject['success'] is True
    assert res_reject['data']['status'] == 'rejected'
    assert res_reject['data']['reject_reason'] == '额度不足'
    # 已驳回不可通过
    res_approve = approve_handler({'id': rid2, 'actor_id': 8}, {})
    assert res_approve['success'] is False
    assert res_approve['error']['code'] == 'CREDIT_RELEASE_STATE_INVALID'


def test_consumed_cannot_be_cancelled(tmp_path):
    ds, svc = _setup_special(tmp_path)
    req = svc.create_request('sales_order', 1, '大额订单特批', as_of_date=AS_OF)
    svc.on_approved(req['id'], approver_id=7)
    ds.execute("UPDATE sales_orders SET status = 'submitted' WHERE id = 1")
    r = CustomerCreditCheckService(ds).check_order(1, 'confirm', as_of_date=AS_OF)
    assert r['decision'] == 'released'
    assert svc.get_request(req['id'])['status'] == 'consumed'
    with pytest.raises(CustomerCreditError) as exc:
        svc.cancel_request(req['id'])
    assert exc.value.code == 'CREDIT_RELEASE_STATE_INVALID'


def test_invoice_release_flow_consumes_on_post(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=100, control_strength='special_approval')
    from meta.tests.shared.customer_credit_env import add_invoice
    add_invoice(ds, 300, gross_amount=500, status='submitted',
                lines=[{'gross_amount': 500, 'source_doc_type': 'manual'}],
                schedules=[{'amount': 500, 'due_date': '2026-12-31'}])
    svc = ReleaseService(ds)
    req = svc.create_request('customer_invoice', 300, '发票超限特批',
                             as_of_date=AS_OF)
    svc.on_approved(req['id'], approver_id=7)
    r = CustomerCreditCheckService(ds).check_invoice(300, as_of_date=AS_OF)
    assert r['decision'] == 'released'
    assert r['action_allowed'] is True
    row = svc.get_request(req['id'])
    assert row['status'] == 'consumed'
    assert row['consumed_by_action'] == 'invoice_post'


# --- P2 PG 兼容（批 59）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
