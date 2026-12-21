# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例直接 UPDATE receipts.receipt_date 以补造会计时点（夹具默认不写该列），
# 文件级声明豁免 raw-SQL 守卫；不写进程级 env。
"""M5：GR/IR 期间暂估服务（generate / post / reverse / reconciliation）。

口径（Spec §13.8）：
  · 取数唯一来源 `v_supplier_uninvoiced_line`（accrual_eligible=1）；
  · 快照落库后不再回读视图；valuation_price 缺失跳过并计数（V-9）；
  · 负余量照收（§11.4）；分录不落表（V-8）；
  · 红冲走 ReversalOrchestrator 建次期负数批次。
"""

import pytest

from meta.migrations import v413__grir_accrual_run as v413
from meta.services.grir_accrual_service import (
    GRIR_INVALID,
    GRIR_NO_ELIGIBLE_LINES,
    GRIR_NOT_FOUND,
    GRIR_POSTING_IMBALANCE,
    GRIR_REVERSAL_PERIOD_EXISTS,
    GRIR_RUN_EXISTS,
    GRIR_STATE_INVALID,
    GrirAccrualError,
    GrirAccrualService,
)
from meta.tests.factories._vendor_invoice_helpers import (
    ORG_ID,
    PO_ID,
    PO_LINE_ID,
    RECEIPT_ID,
    RECEIPT_LINE_ID,
    SCHEDULE_ID,
    SUPPLIER_ACCOUNT_ID,
    insert_edge,
    make_env,
    seed_purchase_order,
    seed_receipt_line,
)

PERIOD = '2026-11'


@pytest.fixture()
def env(tmp_path):
    ds = make_env(tmp_path)
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() != _db.BACKEND_SQLITE:
        assert v413.migrate_conn(ds) is True
        return ds
    assert v413.migrate(tmp_path / 'vendor_invoice_match.db') is True
    return ds


def _seed_receipt(ds, *, receipt_date='2026-11-20', qty=10.0, unit_price=10.0,
                  po_id=PO_ID, po_line_id=PO_LINE_ID, schedule_id=SCHEDULE_ID,
                  receipt_id=RECEIPT_ID, receipt_line_id=RECEIPT_LINE_ID):
    """PO + 收货行，并补 receipt_date（视图 B2 的会计时点）。"""
    seed_purchase_order(ds, po_id=po_id, po_line_id=po_line_id,
                        schedule_id=schedule_id, unit_price=unit_price,
                        order_no='PO-{0}'.format(po_id))
    seed_receipt_line(ds, qty_received=qty, receipt_id=receipt_id,
                      receipt_line_id=receipt_line_id, schedule_id=schedule_id,
                      order_line_id=po_line_id)
    ds.execute('UPDATE receipts SET receipt_date = ? WHERE id = ?',
               [receipt_date, receipt_id])
    ds.commit()


def _generate(ds, **kwargs):
    kwargs.setdefault('org_id', ORG_ID)
    kwargs.setdefault('period_code', PERIOD)
    kwargs.setdefault('currency_code', 'CNY')
    return GrirAccrualService(ds).generate(**kwargs)


# ---------------------------------------------------------------- generate
def test_generate_freezes_view_snapshot(env):
    _seed_receipt(env)

    result = _generate(env)

    assert result['status'] == 'draft'
    assert result['run_no'] == 'GRIR-2026-11-10-CNY'
    assert result['as_of'] == '2026-11-30'
    assert result['line_count'] == 1
    assert result['total_amount'] == pytest.approx(100.0)
    assert result['skipped_price_missing'] == 0

    view_rows = env.query(
        'SELECT open_qty, valuation_price, open_amount '
        'FROM v_supplier_uninvoiced_line '
        'WHERE accrual_eligible = 1 AND tenant_id = ?', [ORG_ID])
    assert len(view_rows) == 1

    detail = GrirAccrualService(env).get_run(result['id'])
    line = detail['lines'][0]
    assert line['source_object'] == 'receipt_line'
    assert line['source_line_id'] == RECEIPT_LINE_ID
    assert line['supplier_account_id'] == SUPPLIER_ACCOUNT_ID
    assert line['qty_snapshot'] == pytest.approx(view_rows[0]['open_qty'])
    assert line['price_snapshot'] == pytest.approx(
        view_rows[0]['valuation_price'])
    assert line['amount_snapshot'] == pytest.approx(view_rows[0]['open_amount'])
    assert line['posting_date'] == '2026-11-20'
    assert line['accrual_account_id'] is None


def test_generate_skips_lines_without_valuation_price(env):
    _seed_receipt(env)
    # 第二条 PO 无单价 → 视图 valuation_price 为 NULL，跳过并计数
    _seed_receipt(env, po_id=7002, po_line_id=7102, schedule_id=7202,
                  receipt_id=7302, receipt_line_id=7402, unit_price=None)

    result = _generate(env)

    assert result['line_count'] == 1
    assert result['total_amount'] == pytest.approx(100.0)
    assert result['skipped_price_missing'] == 1


def test_generate_keeps_negative_open_qty(env):
    _seed_receipt(env)
    # 已匹配 12 > 收货 10 → 视图 open_qty 为负，照收（§11.4）
    insert_edge(env, quantity=12.0, target_line_id=1)

    result = _generate(env)

    assert result['line_count'] == 1
    assert result['total_amount'] == pytest.approx(-20.0)
    line = GrirAccrualService(env).get_run(result['id'])['lines'][0]
    assert line['qty_snapshot'] == pytest.approx(-2.0)
    assert line['amount_snapshot'] == pytest.approx(-20.0)


def test_generate_rejects_duplicate_period(env):
    _seed_receipt(env)
    _generate(env)

    with pytest.raises(GrirAccrualError) as exc:
        _generate(env)
    assert exc.value.rule == GRIR_RUN_EXISTS


def test_generate_rejects_when_no_eligible_line(env):
    seed_purchase_order(env)  # 只有 PO，没有收货 → accrual_eligible=0

    with pytest.raises(GrirAccrualError) as exc:
        _generate(env)
    assert exc.value.rule == GRIR_NO_ELIGIBLE_LINES


def test_generate_validates_input(env):
    with pytest.raises(GrirAccrualError) as exc:
        _generate(env, org_id=None)
    assert exc.value.rule == GRIR_INVALID

    with pytest.raises(GrirAccrualError) as exc:
        _generate(env, period_code='2026-13')
    assert exc.value.rule == GRIR_INVALID


# ---------------------------------------------------------------- post
def test_post_returns_balanced_entries_and_replays(env):
    _seed_receipt(env)
    run = _generate(env)

    svc = GrirAccrualService(env)
    posted = svc.post(run['id'])

    assert posted['status'] == 'posted'
    assert posted['replay'] is False
    assert posted['entry_count'] == 2
    credit, debit = posted['entries']
    assert credit['direction'] == 'credit'
    assert credit['amount'] == pytest.approx(100.0)
    assert debit['direction'] == 'debit'
    assert debit['amount'] == pytest.approx(100.0)
    assert credit['transaction_type'] == 'AP_ACCRUAL'
    assert posted['posted_at']

    header = svc.get_run(run['id'])['header']
    assert header['status'] == 'posted'
    assert header['posted_at']

    replay = svc.post(run['id'])
    assert replay['replay'] is True
    assert replay['entry_count'] == 2


def test_post_negative_batch_emits_debit_only(env):
    _seed_receipt(env)
    insert_edge(env, quantity=12.0, target_line_id=1)
    run = _generate(env)

    posted = GrirAccrualService(env).post(run['id'])

    assert posted['status'] == 'posted'
    assert posted['entry_count'] == 1
    assert posted['entries'][0]['direction'] == 'debit'
    assert posted['entries'][0]['amount'] == pytest.approx(20.0)


def test_post_rejects_imbalance(env, monkeypatch):
    _seed_receipt(env)
    run = _generate(env)
    monkeypatch.setattr(
        GrirAccrualService, '_entries',
        lambda self, header, lines: [{'direction': 'credit', 'amount': 1.0}])

    with pytest.raises(GrirAccrualError) as exc:
        GrirAccrualService(env).post(run['id'])
    assert exc.value.rule == GRIR_POSTING_IMBALANCE


def test_post_rejects_missing_run(env):
    with pytest.raises(GrirAccrualError) as exc:
        GrirAccrualService(env).post(999999)
    assert exc.value.rule == GRIR_NOT_FOUND


# ---------------------------------------------------------------- reverse
def test_reverse_creates_next_period_negative_batch(env):
    _seed_receipt(env)
    run = _generate(env)
    svc = GrirAccrualService(env)
    svc.post(run['id'])
    origin_line_id = svc.get_run(run['id'])['lines'][0]['id']

    result = svc.reverse(run['id'], reason='期末结转')

    assert result['status'] == 'reversed'
    assert result['replay'] is False
    reversal = result['reversal_run']
    assert reversal['reversal_of'] == run['id']
    assert reversal['reason'] == '期末结转'
    assert reversal['period_code'] == '2026-12'
    assert reversal['as_of'] == '2026-12-01'
    assert reversal['status'] == 'posted'
    assert reversal['total_amount'] == pytest.approx(-100.0)

    reversal_lines = svc.get_run(reversal['id'])['lines']
    assert len(reversal_lines) == 1
    assert reversal_lines[0]['amount_snapshot'] == pytest.approx(-100.0)
    assert reversal_lines[0]['posting_date'] == '2026-12-01'
    assert reversal_lines[0]['reversed_by_line_id'] == origin_line_id

    assert svc.get_run(run['id'])['header']['status'] == 'reversed'


def test_reverse_is_idempotent(env):
    _seed_receipt(env)
    run = _generate(env)
    svc = GrirAccrualService(env)
    svc.post(run['id'])
    svc.reverse(run['id'])

    replay = svc.reverse(run['id'])

    assert replay['status'] == 'reversed'
    assert replay['replay'] is True
    assert replay['reversal_run'] == {}


def test_reverse_rejects_draft_and_missing(env):
    _seed_receipt(env)
    run = _generate(env)
    svc = GrirAccrualService(env)

    with pytest.raises(GrirAccrualError) as exc:
        svc.reverse(run['id'])
    assert exc.value.rule == GRIR_STATE_INVALID

    with pytest.raises(GrirAccrualError) as exc:
        svc.reverse(999999)
    assert exc.value.rule == GRIR_NOT_FOUND


def test_reverse_rejects_existing_next_period_batch(env):
    _seed_receipt(env)
    run = _generate(env)
    svc = GrirAccrualService(env)
    svc.post(run['id'])
    _generate(env, period_code='2026-12')  # 次期已被占用

    with pytest.raises(GrirAccrualError) as exc:
        svc.reverse(run['id'])
    assert exc.value.rule == GRIR_REVERSAL_PERIOD_EXISTS


# ---------------------------------------------------------------- 读取 / 勾稽
def test_reconciliation_matches_view_sum(env):
    _seed_receipt(env)
    _generate(env)

    rec = GrirAccrualService(env).reconciliation(
        org_id=ORG_ID, currency_code='CNY', as_of='2026-11-30')

    view_total = env.query(
        'SELECT SUM(open_amount) AS amount FROM v_supplier_uninvoiced_line '
        'WHERE accrual_eligible = 1 AND tenant_id = ? '
        'AND posting_date <= ?', [ORG_ID, '2026-11-30'])[0]['amount']
    assert rec['items'][0]['supplier_account_id'] == SUPPLIER_ACCOUNT_ID
    assert rec['items'][0]['open_amount'] == pytest.approx(view_total)
    assert rec['totals']['open_amount'] == pytest.approx(100.0)
    assert rec['totals']['line_count'] == 1


def test_list_runs_filters(env):
    _seed_receipt(env)
    run = _generate(env)

    svc = GrirAccrualService(env)
    listed = svc.list_runs(period_code=PERIOD, org_id=ORG_ID)
    assert listed['total'] == 1
    assert listed['rows'][0]['id'] == run['id']

    assert svc.list_runs(period_code='2026-12')['total'] == 0
    assert svc.list_runs(status='posted')['total'] == 0

# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
