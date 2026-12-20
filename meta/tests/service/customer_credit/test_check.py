# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件使用自建临时 SQLite 事实表夹具（无对应 Factory）
"""客户信用检查服务（Decision / Logs / Hooks）契约测试。"""
from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from meta.core.action_context import ActionContext
from meta.core.exceptions import ValidationFailedError
from meta.services.customer_credit.check_service import (
    CustomerCreditCheckService,
    derive_action_allowed,
)
from meta.services.customer_credit.common import CustomerCreditError
from meta.services.customer_credit.fingerprint import load_source_doc
from meta.tests.shared.customer_credit_env import (
    CID,
    SID,
    add_invoice,
    add_order,
    add_profile,
    add_rate,
    build_env,
    counts,
    set_mode,
    set_no_profile_policy,
)

pytestmark = pytest.mark.unit
AS_OF = '2026-12-19'


def _log_row(ds, log_id):
    rows = ds.query('SELECT * FROM customer_credit_check_logs WHERE id = ?', (log_id,))
    assert rows
    return rows[0]


def test_action_allowed_formula_matrix():
    # 不变量 §3.7
    assert derive_action_allowed('shadow', 'block') is True
    assert derive_action_allowed('enforce', 'block') is False
    assert derive_action_allowed('enforce', 'require_approval') is False
    assert derive_action_allowed('enforce', 'warn') is True
    assert derive_action_allowed('enforce', 'pass') is True
    assert derive_action_allowed('enforce', 'released') is True


def test_off_mode_skips_compute_and_log(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'off')
    add_profile(ds, credit_limit=100)
    add_order(ds, 1, gross_amount=500, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['skipped'] is True
    assert r['action_allowed'] is True
    assert counts(ds, 'customer_credit_check_logs') == 0


def test_shadow_no_profile_default_logs_without_blocking(tmp_path):
    ds = build_env(tmp_path)
    add_order(ds, 1, gross_amount=500, status='draft',
              lines=[{'id': 101, 'gross_amount': 500}])
    r = CustomerCreditCheckService(ds).check_order(
        1, 'submit', as_of_date=AS_OF, operator_id=7)
    assert r['decision'] == 'pass'
    assert r['reason_code'] == 'NO_PROFILE'
    assert r['profile_scope'] == 'NONE'
    assert r['profile_id'] is None
    assert r['enforcement_mode'] == 'shadow'
    assert r['action_allowed'] is True
    row = _log_row(ds, r['check_log_id'])
    assert row['source_doc_type'] == 'sales_order'
    assert row['source_doc_id'] == 1
    assert row['enforcement_mode'] == 'shadow'
    assert row['profile_id'] is None
    assert row['profile_scope'] == 'NONE'
    assert int(row['is_action_allowed']) == 1
    assert int(row['operator_id']) == 7
    detail = json.loads(row['exposure_detail_json'])
    assert detail['schema_version'] == 1
    rules = json.loads(row['rule_results_json'])
    assert rules['schema_version'] == 1


def test_no_profile_policy_block_in_enforce(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    set_no_profile_policy(ds, 'block')
    add_order(ds, 1, gross_amount=500, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'block'
    assert r['reason_code'] == 'NO_PROFILE'
    assert r['action_allowed'] is False
    assert r['error']['code'] == 'CREDIT_NO_PROFILE'
    assert r['is_action_allowed'] is False


def test_frozen_blocks_in_enforce_and_logs_but_shadow_allows(tmp_path):
    ds = build_env(tmp_path)
    add_profile(ds, credit_status='frozen', credit_limit=10000)
    add_order(ds, 1, gross_amount=100, status='draft')
    set_mode(ds, 'enforce')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'block'
    assert r['reason_code'] == 'FROZEN'
    assert r['action_allowed'] is False
    assert r['error']['code'] == 'CREDIT_FROZEN'
    row = _log_row(ds, r['check_log_id'])
    assert row['decision'] == 'block'
    assert row['profile_id'] is not None

    set_mode(ds, 'shadow')
    r2 = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r2['decision'] == 'block'
    assert r2['action_allowed'] is True


def test_exempt_passes_even_over_limit(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_status='exempt', credit_limit=10)
    add_order(ds, 1, gross_amount=100000, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'pass'
    assert r['reason_code'] == 'EXEMPT'
    assert r['action_allowed'] is True
    assert r['projected_exposure_base'] == Decimal('100000.0000')


def test_credit_limit_rule_with_tolerance(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=1000, tolerance_pct=10, control_strength='block')
    add_order(ds, 1, gross_amount=1100, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['effective_limit_base'] == Decimal('1100.0000')
    assert r['decision'] == 'pass'
    assert r['action_allowed'] is True

    add_order(ds, 2, gross_amount=1100.01, status='draft')
    r2 = CustomerCreditCheckService(ds).check_order(2, 'submit', as_of_date=AS_OF)
    assert r2['decision'] == 'block'
    assert r2['reason_code'] == 'CREDIT_LIMIT_EXCEEDED'
    assert r2['action_allowed'] is False
    assert r2['error']['code'] == 'CREDIT_LIMIT_EXCEEDED'
    assert r2['error']['data']['check_log_id'] == r2['check_log_id']
    assert r2['error']['data']['rule_results'][0]['rule_code'] == 'credit_limit'
    assert r2['error']['data']['rule_results'][0]['result'] == 'exceeded'


def test_single_order_limit_rule(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=10000, single_order_limit=500)
    add_order(ds, 1, gross_amount=501, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'block'
    assert r['reason_code'] == 'SINGLE_ORDER_LIMIT_EXCEEDED'
    assert r['error']['code'] == 'CREDIT_SINGLE_ORDER_LIMIT_EXCEEDED'


def test_overdue_threshold_rule(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=10000, overdue_days_threshold=5)
    add_invoice(ds, 100, gross_amount=100, status='posted',
                schedules=[{'amount': 100, 'due_date': '2026-12-01'}])
    add_order(ds, 1, gross_amount=50, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'block'
    assert r['reason_code'] == 'OVERDUE_DAYS'
    assert r['overdue_days_max'] == 18
    assert r['overdue_amount_base'] == Decimal('100.0000')
    assert r['error']['code'] == 'CREDIT_OVERDUE'

    # 阈值 null 不启用
    ds.execute(
        'UPDATE customer_credit_profiles SET overdue_days_threshold = NULL WHERE id = ?',
        (int(ds.query('SELECT id FROM customer_credit_profiles')[0]['id']),))
    r2 = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r2['decision'] == 'pass'


def test_control_strength_warn_and_special_approval(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=100, control_strength='warn')
    add_order(ds, 1, gross_amount=500, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'warn'
    assert r['reason_code'] == 'CREDIT_LIMIT_EXCEEDED'
    assert r['action_allowed'] is True
    assert r['error'] is None

    ds.execute("UPDATE customer_credit_profiles SET control_strength = 'special_approval'")
    r2 = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r2['decision'] == 'require_approval'
    assert r2['action_allowed'] is False
    assert r2['release_required'] is True
    assert r2['error']['code'] == 'CREDIT_RELEASE_REQUIRED'


def test_rate_missing_fail_closed_and_shadow_does_not_block(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=100000)
    add_order(ds, 1, currency_id=2, gross_amount=100, status='draft')
    r = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r['decision'] == 'block'
    assert r['reason_code'] == 'CURRENCY_RATE_MISSING'
    assert r['action_allowed'] is False
    assert r['error']['code'] == 'CREDIT_CURRENCY_RATE_MISSING'

    set_mode(ds, 'shadow')
    r2 = CustomerCreditCheckService(ds).check_order(1, 'submit', as_of_date=AS_OF)
    assert r2['decision'] == 'block'
    assert r2['action_allowed'] is True


def test_blocked_log_preserved_after_business_transaction_rollback(tmp_path):
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=100)
    add_order(ds, 1, gross_amount=500, status='draft')
    result_holder = {}
    with pytest.raises(RuntimeError):
        with ds.transaction():
            r = CustomerCreditCheckService(ds).check_order(
                1, 'submit', as_of_date=AS_OF, persist=True)
            result_holder['r'] = r
            assert r['action_allowed'] is False
            raise RuntimeError('simulate business action abort')
    r = result_holder['r']
    rows = ds.query(
        'SELECT * FROM customer_credit_check_logs WHERE check_no = ?',
        (r['check_no'],))
    assert len(rows) == 1
    assert int(rows[0]['id']) == int(r['check_log_id'])
    assert rows[0]['decision'] == 'block'
    assert int(rows[0]['is_action_allowed']) == 0


def test_order_guard_interceptor_blocks_and_allows(tmp_path):
    from meta.services.customer_credit_guard_interceptor import (
        CustomerCreditOrderGuardInterceptor,
    )
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=100)
    add_order(ds, 1, gross_amount=500, status='draft')

    ctx = ActionContext(
        meta_object=SimpleNamespace(id='sales_order'),
        action='crud_update',
        params={'id': 1, 'status': 'submitted'},
        data_source=ds,
        user_id=3,
        old_data={'id': 1, 'status': 'draft', 'customer_account_id': CID,
                  'sales_org_id': SID, 'currency_id': 1, 'gross_amount': 500,
                  'document_category': 'standard'},
    )
    interceptor = CustomerCreditOrderGuardInterceptor()
    assert interceptor.should_execute(ctx) is True
    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(ctx)
    detail = exc.value.details[0]
    assert detail['rule'] == 'CREDIT_LIMIT_EXCEEDED'
    assert detail['params']['release_required'] is False
    assert detail['params']['check_log_id'] is not None

    # 放宽额度后放行
    ds.execute('UPDATE customer_credit_profiles SET credit_limit = 10000')
    interceptor.before_action(ctx)
    assert counts(ds, 'customer_credit_check_logs', "WHERE decision = 'pass'") >= 1

    # 非提交/确认动作不触发
    ctx2 = ActionContext(
        meta_object=SimpleNamespace(id='sales_order'), action='crud_update',
        params={'id': 1, 'status': 'closed'}, data_source=ds,
        old_data=ctx.old_data)
    interceptor.before_action(ctx2)


def test_invoice_post_hook_raises_domain_error(tmp_path):
    from meta.services.customer_invoice.common import CustomerInvoiceError
    from meta.services.customer_invoice.lifecycle_mixin import InvoiceLifecycleMixin
    ds = build_env(tmp_path)
    set_mode(ds, 'enforce')
    add_profile(ds, credit_limit=100)
    add_invoice(ds, 100, gross_amount=500, status='submitted',
                lines=[{'gross_amount': 500, 'source_doc_type': 'manual'}],
                schedules=[{'amount': 500, 'due_date': '2026-12-31'}])
    fake_service = SimpleNamespace(ds=ds)
    header = {'id': 100}
    with pytest.raises(CustomerInvoiceError) as exc:
        InvoiceLifecycleMixin._run_customer_credit_guard_for_post(
            fake_service, header)
    assert exc.value.code == 'CREDIT_LIMIT_EXCEEDED'
    assert exc.value.details['check_log_id'] is not None
    assert counts(ds, 'customer_credit_check_logs',
                  "WHERE source_doc_type = 'customer_invoice' AND source_doc_id = 100") == 1


def test_fingerprint_ignores_flow_fields_and_changes_with_amount(tmp_path):
    ds = build_env(tmp_path)
    add_order(ds, 1, gross_amount=1000, status='draft', approval_status=None,
              lines=[{'id': 101, 'gross_amount': 1000}])
    fp1 = load_source_doc(ds, 'sales_order', 1)['fingerprint']
    ds.execute(
        "UPDATE sales_orders SET status = 'submitted', approval_status = 'pending', "
        "updated_at = '2026-12-19 10:00:00' WHERE id = 1")
    fp2 = load_source_doc(ds, 'sales_order', 1)['fingerprint']
    assert fp1 == fp2
    # 演示: 动作/状态/审批/更新时间都不进指纹
    ds.execute("UPDATE sales_orders SET gross_amount = 1200 WHERE id = 1")
    ds.execute("UPDATE sales_order_lines SET gross_amount = 1200 WHERE id = 101")
    fp3 = load_source_doc(ds, 'sales_order', 1)['fingerprint']
    assert fp3 != fp1


def test_invoice_shadow_mode_allows_post_with_log(tmp_path):
    ds = build_env(tmp_path)
    add_invoice(ds, 100, gross_amount=500, status='submitted',
                lines=[{'gross_amount': 500, 'source_doc_type': 'manual'}],
                schedules=[{'amount': 500, 'due_date': '2026-12-31'}])
    r = CustomerCreditCheckService(ds).check_invoice(100, as_of_date=AS_OF)
    assert r['check_stage'] == 'invoice_post'
    assert r['source_doc_type'] == 'customer_invoice'
    assert r['action_allowed'] is True
    assert r['decision'] == 'pass'
    assert counts(ds, 'customer_credit_check_logs') == 1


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
