# -*- coding: utf-8 -*-
"""平台化 P2（PF-14 ~ PF-16）通用件测试。"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.domain_error import DomainError
from meta.services.budget_limit_service import BudgetLimitService
from meta.services.external_transaction_service import (
    ExternalTransactionService,
    ExternalTransactionSpec,
)
from meta.services.summary_report_service import GroupSpec, SummaryReportService
from meta.tests.shared.expense_test_env import build_env


@pytest.fixture()
def env(tmp_path):
    adapter, _db_path = build_env(tmp_path)
    yield adapter
    adapter.disconnect()


class _FakeUsageProvider:
    provider_id = 'fake_usage'

    def compute_usage(self, ds, budget, as_of=None):
        return {'used_amount': 100.0, 'reserved_amount': 50.0,
                'as_of': as_of or '2026-12-18'}


# ── PF-14 动态预算 / 额度预检 ──────────────────────────────────────────────
def test_pf14_budget_limit_service_generic_provider_and_block():
    service = BudgetLimitService(
        None, budget_table='demo_budgets',
        providers={'fake_usage': _FakeUsageProvider()})
    budget = {'id': 1, 'budget_code': 'B1', 'budget_amount': 500.0}
    ok = service.check(budget, 60.0, provider_id='fake_usage', severity='block')
    assert ok['used_amount'] == 100.0
    assert ok['available_amount'] == 350.0
    assert ok['consumed_amount'] == 210.0
    assert ok['exceeded'] is False
    assert ok['violations'] == []
    over = service.check(budget, 400.0, provider_id='fake_usage', severity='block')
    assert over['exceeded'] is True
    assert over['severity'] == 'block'
    assert over['over_amount'] == 50.0
    assert over['violations'][0]['code'] == 'budget_exceeded'
    many = service.check_many(
        [budget, {'id': 2, 'budget_code': 'B2', 'budget_amount': 900.0}],
        current_amount_fn=lambda _b: 400.0, provider_id='fake_usage',
        severity_fn=lambda _b: 'block')
    assert many['blocked'] is True
    assert len(many['budgets']) == 2
    assert len(many['violations']) == 1
    with pytest.raises(KeyError):
        service.check(budget, 10.0, provider_id='missing')


# ── PF-15 外部流水导入 / 认领 / 核销 ───────────────────────────────────────
def test_pf15_external_transaction_import_dedupe_and_claim_guard(env):
    ds = env
    ds.execute(
        'CREATE TABLE IF NOT EXISTS demo_ext_txns (id INTEGER PRIMARY KEY '
        'AUTOINCREMENT, tenant_id INTEGER DEFAULT 1, provider TEXT, '
        'transaction_ref TEXT, status TEXT, matched_claim_id INTEGER, '
        'matched_line_id INTEGER, amount REAL, created_at TEXT, updated_at TEXT)')
    ds.commit()
    service = ExternalTransactionService(
        ds,
        ExternalTransactionSpec(
            table='demo_ext_txns', object_type='demo_ext_txn'),
        action_targets={'match': 'matched', 'ignore': 'ignored',
                        'claim': 'claimed'},
        allowed_providers=['visa'],
        from_states={'claim': ['imported', 'matched']})

    def prepare(item, provider):
        if item.get('amount') in (None, ''):
            return None, 'amount 必填'
        return {'provider': provider, 'amount': float(item['amount'])}, None

    batch = service.import_batch([
        {'provider': 'visa', 'transaction_ref': 'T1', 'amount': 10},
        {'provider': 'visa', 'transaction_ref': 'T1', 'amount': 10},
        {'provider': 'amex', 'transaction_ref': 'T2', 'amount': 20},
        {'provider': 'visa', 'transaction_ref': '', 'amount': 5},
        {'provider': 'visa', 'transaction_ref': 'T3'},
    ], prepare_item=prepare)
    assert batch['imported'] == 2
    assert batch['existing'] == 1
    assert len(batch['errors']) == 2
    by_ref = {item['transaction_ref']: item for item in batch['items']}
    assert by_ref['T2']['provider'] == 'other'  # 非法 provider 归一化为 other

    txn_id = int(by_ref['T1']['id'])
    matched = service.transition(txn_id, 'match', extra={})
    assert matched['status'] == 'matched'

    guard_calls = []

    def _unique_guard(_service, txn, claim_id, line_id):
        guard_calls.append((int(txn['id']), int(claim_id), int(line_id)))

    claimed = service.claim(txn_id, 88, 99, guards=[_unique_guard])
    assert claimed['status'] == 'claimed'
    assert claimed['matched_claim_id'] == 88
    assert claimed['matched_line_id'] == 99
    assert guard_calls == [(txn_id, 88, 99)]
    with pytest.raises(DomainError) as conflict:
        service.claim(txn_id, 88, 100)
    assert conflict.value.code == 'ext_txn_claim_conflict'
    # 状态机拦截：ignored 后不可认领
    txn2 = int(by_ref['T2']['id'])
    service.transition(txn2, 'ignore')
    with pytest.raises(DomainError) as invalid:
        service.claim(txn2, 1, 2)
    assert invalid.value.code == 'ext_txn_invalid_transition'


# ── PF-16 通用汇总报表聚合 ─────────────────────────────────────────────────
def test_pf16_summary_report_service_scope_filter_and_groups():
    service = SummaryReportService(None)
    rows = [
        {'id': 1, 'requester_employee_id': 10, 'org_id': 1,
         'status': 'approved', 'total_claimed_amount': 100.0,
         'total_approved_amount': 90.0},
        {'id': 2, 'requester_employee_id': 11, 'org_id': 1,
         'status': 'approved', 'total_claimed_amount': 200.0,
         'total_approved_amount': 200.0},
        {'id': 3, 'requester_employee_id': 12, 'org_id': 2,
         'status': 'draft', 'total_claimed_amount': 50.0,
         'total_approved_amount': 0.0},
    ]
    specs = [
        GroupSpec('by_status', 'status', key_as='status',
                  count_key='claim_count',
                  sum_fields=(('claimed_amount', 'total_claimed_amount'),
                              ('approved_amount', 'total_approved_amount'))),
        GroupSpec('by_org', 'org_id', key_coerce=int,
                  count_key='claim_count',
                  sum_fields=(('claimed_amount', 'total_claimed_amount'),)),
    ]
    built = service.build(rows, specs, scope_field='requester_employee_id',
                          visible_ids={10, 11})
    assert built['row_count'] == 2
    by_status = {item['status']: item for item in built['groups']['by_status']}
    assert by_status['approved']['claim_count'] == 2
    assert by_status['approved']['claimed_amount'] == 300.0
    assert 'draft' not in by_status
    assert built['groups']['by_org'] == [
        {'org_id': 1, 'claim_count': 2, 'claimed_amount': 300.0}]
    totals = service.totals(built['rows'], sum_fields=(
        ('claimed_amount', 'total_claimed_amount'),
        ('approved_amount', 'total_approved_amount')))
    assert totals['count'] == 2
    assert totals['claimed_amount'] == 300.0
    assert totals['approved_amount'] == 290.0
    # 组织过滤
    org_built = service.build(rows, specs, filters={'org_id': 2})
    assert org_built['row_count'] == 1
    assert org_built['groups']['by_org'][0]['org_id'] == 2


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
