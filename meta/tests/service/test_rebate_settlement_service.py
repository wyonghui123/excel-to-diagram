# -*- coding: utf-8 -*-
"""返利结算与兑现测试（W3：RB-16 ~ RB-24）。"""
import json
import sqlite3
from decimal import Decimal
from itertools import count

import pytest

from meta.handlers.rebate_handlers import RebateSettlementHandler
from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_settlement_run_service import RebateSettlementRunService
from meta.services.rebate_settlement_service import (
    RebateSettlementError,
    RebateSettlementService,
)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

TABLES = [
    'rebate_contract_type',
    'rebate_contract',
    'rebate_eligibility',
    'rebate_condition',
    'rebate_accrual',
    'rebate_settlement',
    'rebate_settlement_line',
    'rebate_settlement_calendar',
    'rebate_settlement_run',
    'rebate_volume_snapshot',
    'key_schemas',
    'rate_types',
    'rate_records',
    'customer_invoices',
    'customer_invoice_lines',
    'currencies',
    'items',
]

STANDARD_SCALE = [{'from': 0, 'rate': 1}]

_TYPE_SEQ = count(1)
_RATE_SEQ = count(1)


def _d(value):
    return Decimal(str(value))


@pytest.fixture
def ds():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.row_factory = sqlite3.Row
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


@pytest.fixture
def service(ds):
    return RebateSettlementService(ds)


# ------------------------------------------------------------------ fixtures
def _seed_contract(ds, *, status='released', partial_mode='cumulative',
                   approval_threshold=None, allow_clawback=None,
                   valid_to='2026-12-31', **overrides):
    type_data = {
        'code': 'RB_STD_{0}'.format(next(_TYPE_SEQ)),
        'name': '标准客户返利',
        'direction': 'customer',
        'default_settlement_basis': 'invoice_date',
        'default_accrual_basis': 'invoice_date',
        'default_accrual_frequency': 'month',
        'default_tier_mode': 'whole_band',
        'default_partial_mode': partial_mode,
        'default_settlement_method': 'credit_note',
        'default_rounding_mode': 'half_up',
        'default_rounding_scale': 2,
        'allow_negative_rebate': 1,
        'status': 'active',
    }
    if approval_threshold is not None:
        type_data['approval_threshold'] = approval_threshold
    if allow_clawback is not None:
        type_data['allow_clawback'] = 1 if allow_clawback else 0
    type_id = ds.insert('rebate_contract_type', type_data)
    data = {
        'code': 'RB-2026-0001',
        'contract_type_id': type_id,
        'direction': 'customer',
        'name': '2026 客户返利',
        'partner_id': 1001,
        'currency': 'CNY',
        'valid_from': '2026-01-01',
        'valid_to': valid_to,
        'settlement_basis': 'invoice_date',
        'accrual_basis': 'invoice_date',
        'accrual_frequency': 'month',
        'tier_mode': 'whole_band',
        'achievement_mode': 'retrospective',
        'partial_mode': partial_mode,
        'settlement_method': 'credit_note',
        'rounding_mode': 'half_up',
        'rounding_scale': 2,
        'status': status,
        'version': 1,
    }
    data.update(overrides)
    return ds.insert('rebate_contract', data)


def _seed_rate(ds, scale=None, calc_type='percent'):
    seq = next(_RATE_SEQ)
    type_id = ds.insert('rate_types', {
        'code': 'RT_SET_{0}'.format(seq),
        'name': '结算费率',
        'rate_class': 'discount_surcharge',
        'calc_type': calc_type,
        'rate_source': 'rate_record',
        'sign': '+',
    })
    record_id = ds.insert('rate_records', {
        'code': 'RR_SET_{0}'.format(seq),
        'rate_table_id': 0,
        'key_schema_id': 0,
        'keys': '{}',
        'rate_type_id': type_id,
        'scale': json.dumps(scale or STANDARD_SCALE),
        'scale_semantic': 'total',
    })
    return type_id, record_id


def _seed_conditions(ds, contract_id):
    for role in ('accrual', 'settlement'):
        type_id, record_id = _seed_rate(ds)
        ds.insert('rebate_condition', {
            'contract_id': contract_id,
            'role': role,
            'rate_type_id': type_id,
            'rate_record_id': record_id,
            'status': 'active',
        })


def _seed_eligibility(ds, contract_id):
    ds.insert('rebate_eligibility', {
        'contract_id': contract_id,
        'seq': 1,
        'match_level': 'all',
        'include_exclude': 'include',
        'amount_basis': 'net_value',
        'priority': 100,
        'status': 'active',
    })


def _seed_item(ds, item_id=1):
    if ds.find_by_id('items', item_id):
        return
    ds.insert('items', {
        'id': item_id,
        'code': 'I{0}'.format(item_id),
        'name': '物料{0}'.format(item_id),
        'item_group_id': 1,
        'base_uom': 1,
    })


def _seed_invoice(ds, no, invoice_date, amount, item_id=1):
    inv = ds.insert('customer_invoices', {
        'invoice_no': no,
        'document_type_id': 1,
        'direction': 1,
        'invoice_date': invoice_date,
        'status': 'posted',
        'customer_account_id': 1001,
        'currency_id': 1,
        'exchange_rate': 1,
        'org_id': 1,
        'sales_org_id': 10,
    })
    ds.insert('customer_invoice_lines', {
        'invoice_id': inv,
        'line_no': 1,
        'line_type_id': 1,
        'source_doc_type': 'manual',
        'description': '销售',
        'uom_id': 1,
        'qty': 1,
        'unit_price': amount,
        'net_amount': amount,
        'tax_code_id': 1,
        'tax_rate_percent': 0,
        'item_id': item_id,
    })
    return inv


def _ready_contract(ds, **overrides):
    contract_id = _seed_contract(ds, **overrides)
    _seed_eligibility(ds, contract_id)
    _seed_conditions(ds, contract_id)
    _seed_item(ds, 1)
    _seed_item(ds, 2)
    _seed_item(ds, 3)
    return contract_id


def _line_total(ds, settlement_id):
    rows = ds.find('rebate_settlement_line', {'settlement_id': settlement_id})
    return sum(_d(row['amount']) for row in rows)


# ------------------------------------------------------------------ 部分结算
def test_partial_settlement_calculates_and_allocates(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    assert settlement['status'] == 'draft'

    row = service.calculate(settlement['id'])
    assert row['status'] == 'calculated'
    assert _d(row['gross_amount']) == Decimal('10')
    assert _d(row['previously_settled']) == Decimal('0')
    assert _d(row['net_amount']) == Decimal('10')
    assert _line_total(ds, settlement['id']) == Decimal('10')


def test_second_cumulative_partial_nets_previous(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 500)
    _seed_invoice(ds, 'INV-2', '2026-02-10', 500)

    first = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(first['id'])
    service.post(first['id'], actor='tester')

    second = service.create_settlement(
        contract_id, 'partial', '2026-02-01', '2026-02-28')
    row = service.calculate(second['id'])

    # 累计口径：2 月区间业务量 500 → 本期应得 5；1 月已结 5。
    assert _d(row['gross_amount']) == Decimal('5')
    assert _d(row['previously_settled']) == Decimal('5')
    assert _d(row['net_amount']) == Decimal('0')
    assert ds.find('rebate_settlement_line', {'settlement_id': second['id']}) == []


def test_separate_partial_does_not_net_previous(ds, service):
    contract_id = _ready_contract(ds, partial_mode='separate')
    _seed_invoice(ds, 'INV-1', '2026-01-10', 500)
    _seed_invoice(ds, 'INV-2', '2026-02-10', 500)

    first = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(first['id'])
    service.post(first['id'], actor='tester')

    second = service.create_settlement(
        contract_id, 'partial', '2026-02-01', '2026-02-28')
    row = service.calculate(second['id'])

    # 单独式：本期区间 500 → 应得 5，不扣减前期已结。
    assert _d(row['gross_amount']) == Decimal('5')
    assert _d(row['previously_settled']) == Decimal('0')
    assert _d(row['net_amount']) == Decimal('5')


# ------------------------------------------------------------------ 最终 / 差额
def test_final_settlement_nets_previous_and_reverses_accrual(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    RebateAccrualService(ds).accrue(contract_id, as_of='2026-01-20')

    partial = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(partial['id'])
    service.post(partial['id'], actor='tester')

    final = service.create_settlement(
        contract_id, 'final', '2026-01-01', '2026-12-31')
    row = service.calculate(final['id'])
    assert _d(row['gross_amount']) == Decimal('10')
    assert _d(row['previously_settled']) == Decimal('10')
    assert _d(row['net_amount']) == Decimal('0')

    posted = service.post(final['id'], actor='tester')['settlement']
    assert posted['status'] == 'posted'
    assert _d(posted['accrual_reversed']) == Decimal('10')
    assert _d(RebateAccrualService(ds).balance(contract_id)) == Decimal('0')


def test_delta_settlement_nets_reference_gross(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    RebateAccrualService(ds).accrue(contract_id, as_of='2026-01-20')

    final = service.create_settlement(
        contract_id, 'final', '2026-01-01', '2026-12-31')
    service.calculate(final['id'])
    service.post(final['id'], actor='tester')

    _seed_invoice(ds, 'INV-2', '2026-02-10', 200)
    delta = service.create_settlement(
        contract_id, 'delta', reference_settlement_id=final['id'])
    row = service.calculate(delta['id'])

    # 全年业务量 1200 → 应得 12；引用单 gross 10 → 差额 2。
    assert _d(row['gross_amount']) == Decimal('12')
    assert _d(row['previously_settled']) == Decimal('10')
    assert _d(row['net_amount']) == Decimal('2')


def test_delta_requires_completed_reference(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    final = service.create_settlement(
        contract_id, 'final', '2026-01-01', '2026-12-31')
    service.calculate(final['id'])

    with pytest.raises(RebateSettlementError) as exc:
        service.create_settlement(
            contract_id, 'delta', reference_settlement_id=final['id'])
    assert exc.value.code == 'INVALID_DELTA_REFERENCE'


# ------------------------------------------------------------------ 取整分摊
def test_rounding_allocation_sums_to_net(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 333.33, item_id=1)
    _seed_invoice(ds, 'INV-2', '2026-01-11', 333.33, item_id=2)
    _seed_invoice(ds, 'INV-3', '2026-01-12', 333.33, item_id=3)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(settlement['id'])

    # 999.99 × 1% = 9.9999 → half_up 2 位 = 10.00。
    assert _d(row['net_amount']) == Decimal('10')
    assert _line_total(ds, settlement['id']) == Decimal('10')


# ------------------------------------------------------------------ 审批阈值
def test_approval_threshold_blocks_post(ds, service):
    contract_id = _ready_contract(ds, approval_threshold=5)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(settlement['id'])
    assert row['approval_required'] == 1

    with pytest.raises(RebateSettlementError) as exc:
        service.post(settlement['id'])
    assert exc.value.code == 'APPROVAL_REQUIRED'

    service.approve(settlement['id'], 'manager')
    posted = service.post(settlement['id'])['settlement']
    assert posted['status'] == 'posted'
    assert posted['approved_by'] == 'manager'


# ------------------------------------------------------------------ 过账 / 兑礼
def test_post_issues_credit_and_closes(ds):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    service = RebateSettlementService(ds, credit_issuer=lambda row: 888)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])
    result = service.post(settlement['id'])

    assert result['credit_error'] is None
    assert result['settlement']['status'] == 'closed'
    assert result['settlement']['credit_invoice_id'] == 888
    primitive = result['doc_effect']['primitives'][0]
    assert primitive['name'] == 'rebate_settlement_credit_note'
    assert _d(primitive['amount']) == Decimal('10')


def test_credit_failure_keeps_posted_then_retry(ds):
    contract_id = _ready_contract(ds)

    def boom(_row):
        raise RuntimeError('兑现通道超时')

    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    service = RebateSettlementService(ds, credit_issuer=boom)
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])

    first = service.post(settlement['id'])
    assert first['credit_error']['code'] == 'CREDIT_ISSUE_FAILED'
    assert first['settlement']['status'] == 'posted'
    assert first['settlement']['credit_invoice_id'] is None

    retry = service.post(settlement['id'], credit_issuer=lambda row: 999)
    assert retry['credit_error'] is None
    assert retry['settlement']['status'] == 'closed'
    assert retry['settlement']['credit_invoice_id'] == 999


def test_reverse_posted_settlement_returns_negative_effect(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])
    service.post(settlement['id'])

    result = service.reverse(settlement['id'])
    assert result['settlement']['status'] == 'reversed'
    assert _d(result['doc_effect']['primitives'][0]['amount']) == Decimal('-10')


# ------------------------------------------------------------------ 日历 / 取消
def _seed_calendar(ds, contract_id, *, seq=1, settlement_type='partial',
                   period_from='2026-01-01', period_to='2026-01-31',
                   execution_date='2026-01-31'):
    return ds.insert('rebate_settlement_calendar', {
        'contract_id': contract_id,
        'seq': seq,
        'settlement_type': settlement_type,
        'period_from': period_from,
        'period_to': period_to,
        'reference_date_type': 'none',
        'execution_date': execution_date,
        'status': 'open',
    })


def test_calendar_settled_and_cancel_reopens(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    calendar_id = _seed_calendar(ds, contract_id)

    settlement = service.create_settlement(
        contract_id, 'partial', calendar_id=calendar_id)
    assert ds.find_by_id('rebate_settlement_calendar',
                         calendar_id)['status'] == 'settled'

    service.cancel(settlement['id'])
    assert ds.find_by_id('rebate_settlement_calendar',
                         calendar_id)['status'] == 'open'


# ------------------------------------------------------------------ 批处理
def test_run_service_check_and_post(ds):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    _seed_calendar(ds, contract_id)
    run_service = RebateSettlementRunService(ds)

    checked = run_service.check('2026-01-31')
    assert checked['total_count'] == 1
    assert checked['rows'][0]['action'] == 'would_settle'
    assert _d(checked['rows'][0]['estimated_gross']) == Decimal('10')

    result = run_service.post('2026-01-31', actor='tester')
    run = result['run']
    assert run['status'] == 'posted'
    assert run['total_count'] == 1
    assert run['success_count'] == 1
    settlement = ds.find_by_id('rebate_settlement', result['rows'][0]['settlement_id'])
    assert settlement['status'] == 'calculated'


def test_settlement_handler_runs_batch(ds):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    _seed_calendar(ds, contract_id)

    result = RebateSettlementHandler(ds).execute(
        {'as_of': '2026-01-31'}, {'data_source': ds})

    assert result.success is True
    assert result.data['status'] == 'posted'
    assert result.data['success'] == 1