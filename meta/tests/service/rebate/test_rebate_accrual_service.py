# -*- coding: utf-8 -*-
"""返利应计 / 冲回 / 定时作业测试（W2：RB-13 ~ RB-15）。"""
import json
import sqlite3
from decimal import Decimal
from itertools import count

import pytest

from meta.handlers.rebate_handlers import RebateAccrualHandler, RebateExpiryHandler
from meta.services.rebate_accrual_service import (
    RebateAccrualError,
    RebateAccrualService,
)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

TABLES = [
    'rebate_contract_type',
    'rebate_contract',
    'rebate_eligibility',
    'rebate_condition',
    'rebate_accrual',
    'rebate_accrual_calendars',
    'rebate_settlement',
    'control_parameter_defs',
    'control_parameter_values',
    'rebate_volume_snapshot',
    'key_schemas',
    'rate_types',
    'rate_records',
    'customer_invoices',
    'customer_invoice_lines',
    'currencies',
    'items',
]

STANDARD_SCALE = [
    {'from': 0, 'to': 1000, 'rate': 1},
    {'from': 1000, 'rate': 2},
]

_TYPE_SEQ = count(1)
_RATE_SEQ = count(1)


def _d(value):
    return Decimal(str(value))


@pytest.fixture
def ds():
    conn = _tds.new_compat_conn()
    conn.row_factory = sqlite3.Row
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


@pytest.fixture
def service(ds):
    return RebateAccrualService(ds)


# ------------------------------------------------------------------ fixtures
def _seed_contract(ds, *, status='released', frequency='month',
                   tier_mode='whole_band', valid_to='2026-12-31',
                   version=1, parent_version_id=None, **overrides):
    type_id = ds.insert('rebate_contract_type', {
        'code': 'RB_STD_{0}'.format(next(_TYPE_SEQ)),
        'name': '标准客户返利',
        'direction': 'customer',
        'default_settlement_basis': 'invoice_date',
        'default_accrual_basis': 'invoice_date',
        'default_accrual_frequency': frequency,
        'default_tier_mode': tier_mode,
        'default_partial_mode': 'cumulative',
        'default_settlement_method': 'credit_note',
        'default_rounding_mode': 'half_up',
        'default_rounding_scale': 2,
        'allow_negative_rebate': 1,
        'status': 'active',
    })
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
        'accrual_frequency': frequency,
        'tier_mode': tier_mode,
        'achievement_mode': 'retrospective',
        'partial_mode': 'cumulative',
        'settlement_method': 'credit_note',
        'rounding_mode': 'half_up',
        'rounding_scale': 2,
        'status': status,
        'version': version,
        'parent_version_id': parent_version_id,
    }
    data.update(overrides)
    return ds.insert('rebate_contract', data)


def _seed_rate(ds, scale=None, calc_type='percent'):
    seq = next(_RATE_SEQ)
    type_id = ds.insert('rate_types', {
        'code': 'RT_ACC_{0}'.format(seq),
        'name': '应计费率',
        'rate_class': 'discount_surcharge',
        'calc_type': calc_type,
        'rate_source': 'rate_record',
        'sign': '+',
    })
    record_id = ds.insert('rate_records', {
        'code': 'RR_ACC_{0}'.format(seq),
        'rate_table_id': 0,
        'key_schema_id': 0,
        'keys': '{}',
        'rate_type_id': type_id,
        'scale': json.dumps(scale or STANDARD_SCALE),
        'scale_semantic': 'total',
    })
    return type_id, record_id


def _seed_accrual_condition(ds, contract_id, scale=None, calc_type='percent'):
    type_id, record_id = _seed_rate(ds, scale=scale, calc_type=calc_type)
    ds.insert('rebate_condition', {
        'contract_id': contract_id,
        'role': 'accrual',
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


def _seed_invoice(ds, no, invoice_date, amount, direction=1):
    inv = ds.insert('customer_invoices', {
        'invoice_no': no,
        'document_type_id': 1,
        'direction': direction,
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
        'item_id': 1,
    })
    return inv


def _ready_contract(ds, **overrides):
    contract_id = _seed_contract(ds, **overrides)
    _seed_eligibility(ds, contract_id)
    _seed_accrual_condition(ds, contract_id)
    _seed_item(ds)
    return contract_id


def _enable_posting(ds, enabled='1', expense='100', payable='200'):
    """写入返利应计过账参数定义（默认值直接生效）。"""
    defs = [
        ('finance_rebate_posting_enabled', 'bool', enabled),
        ('rebate_accrual_expense_account_id', 'ref', expense),
        ('rebate_accrual_payable_account_id', 'ref', payable),
    ]
    for code, value_type, default_value in defs:
        ds.insert('control_parameter_defs', {
            'code': code,
            'name': code,
            'domain': 'billing',
            'value_type': value_type,
            'target_bo': 'rebate_accrual',
            'default_value': default_value,
            'status': 'active',
        })


# ------------------------------------------------------------------ 期间
@pytest.mark.parametrize('frequency,as_of,expected', [
    ('day', '2026-01-15', ('2026-01-15', '2026-01-15', '2026-01-15')),
    ('week', '2026-01-15', ('2026-W03', '2026-01-12', '2026-01-18')),
    ('month', '2026-01-15', ('2026-01', '2026-01-01', '2026-01-31')),
    ('quarter', '2026-05-10', ('2026-Q2', '2026-04-01', '2026-06-30')),
    ('year', '2026-05-10', ('2026', '2026-01-01', '2026-12-31')),
])
def test_period_of(service, frequency, as_of, expected):
    assert service.period_of(frequency, as_of) == expected


# ------------------------------------------------------------------ 计提
def test_accrue_monthly_then_idempotent(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)

    first = service.accrue(contract_id, as_of='2026-01-20')
    assert first['period'] == '2026-01'
    assert _d(first['amount']) == Decimal('3')
    assert first['status'] == 'posted'

    again = service.accrue(contract_id, as_of='2026-01-20')
    assert again['id'] == first['id']
    assert len(service.list_accruals(contract_id)) == 1


def test_accrue_cumulative_across_periods(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)
    _seed_invoice(ds, 'INV-2', '2026-02-10', 300)

    service.accrue(contract_id, as_of='2026-01-20')
    second = service.accrue(contract_id, as_of='2026-02-20')

    assert second['period'] == '2026-02'
    assert _d(second['amount']) == Decimal('3')
    assert _d(service.balance(contract_id)) == Decimal('6')


def test_whole_band_uses_top_tier(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1200)

    row = service.accrue(contract_id, as_of='2026-01-20')

    assert _d(row['amount']) == Decimal('24')


def test_progressive_accumulates_tiers(ds, service):
    contract_id = _ready_contract(ds, tier_mode='progressive')
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1200)

    row = service.accrue(contract_id, as_of='2026-01-20')

    assert _d(row['amount']) == Decimal('14')


def test_accrue_delta_after_period_posted(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)
    service.accrue(contract_id, as_of='2026-01-20')

    _seed_invoice(ds, 'INV-2', '2026-01-25', 600)
    delta = service.accrue(contract_id, as_of='2026-01-31')

    assert delta['accrual_type'] == 'delta'
    assert _d(delta['amount']) == Decimal('6')
    assert _d(service.balance(contract_id)) == Decimal('9')

    rerun = service.accrue(contract_id, as_of='2026-01-31')
    assert len(service.list_accruals(contract_id)) == 2
    assert _d(service.balance(contract_id)) == Decimal('9')
    assert rerun['id'] in {
        row['id'] for row in service.list_accruals(contract_id)}


def test_accrue_rejects_draft(ds, service):
    contract_id = _ready_contract(ds, status='draft')
    with pytest.raises(RebateAccrualError) as exc:
        service.accrue(contract_id, as_of='2026-01-20')
    assert exc.value.code == 'CONTRACT_NOT_ACCRUABLE'


# ------------------------------------------------------------------ 冲回
def test_reverse_zeroes_balance(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)
    service.accrue(contract_id, as_of='2026-01-20')

    reversed_rows = service.reverse(contract_id, actor='tester')

    assert len(reversed_rows) == 1
    assert reversed_rows[0]['status'] == 'reversed'
    assert _d(service.balance(contract_id)) == Decimal('0')


def test_reverse_without_posted(ds, service):
    contract_id = _ready_contract(ds)
    with pytest.raises(RebateAccrualError) as exc:
        service.reverse(contract_id)
    assert exc.value.code == 'ACCRUAL_NOT_FOUND'


# ------------------------------------------------------------------ 手工调整
def test_manual_adjust_and_guards(ds, service):
    contract_id = _ready_contract(ds)

    row = service.manual_adjust(contract_id, 5, '期初补提', period='2026-01')
    assert _d(row['amount']) == Decimal('5')
    assert _d(service.balance(contract_id)) == Decimal('5')

    with pytest.raises(RebateAccrualError) as exc:
        service.manual_adjust(contract_id, 8, '重复', period='2026-01')
    assert exc.value.code == 'ACCRUAL_DUPLICATE'

    with pytest.raises(RebateAccrualError) as exc:
        service.manual_adjust(contract_id, 0, '零金额', period='2026-02')
    assert exc.value.code == 'MANUAL_AMOUNT_INVALID'

    with pytest.raises(RebateAccrualError) as exc:
        service.manual_adjust(contract_id, 3, '', period='2026-02')
    assert exc.value.code == 'MANUAL_REASON_REQUIRED'


# ------------------------------------------------------------------ 版本族
def test_balance_covers_contract_family(ds, service):
    v1 = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)
    service.accrue(v1, as_of='2026-01-20')

    v2 = _seed_contract(ds, version=2, parent_version_id=v1,
                        code='RB-2026-0001-V2')

    assert _d(service.accrued_total(v2)) == Decimal('3')
    assert _d(service.balance(v2)) == Decimal('3')


# ------------------------------------------------------------------ 定时作业
def test_accrual_handler_processes_released(ds):
    released = _ready_contract(ds)
    _ready_contract(ds, status='draft', code='RB-DRAFT')
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)

    # 日历按 execution_date（期间末日）挑单，as_of 需覆盖 2026-01-31
    result = RebateAccrualHandler(ds).execute(
        {'as_of': '2026-01-31'}, {'data_source': ds})

    assert result.success is True
    assert result.data['accrued'] == 1
    assert result.data['errors'] == []
    assert len(ds.find('rebate_accrual', {'contract_id': released})) == 1


def test_expiry_handler_expires_due_contract(ds):
    contract_id = _seed_contract(ds, valid_to='2026-01-31')

    result = RebateExpiryHandler(ds).execute(
        {'as_of': '2026-02-01'}, {'data_source': ds})

    assert result.success is True
    assert result.data['expired'] == 1
    assert ds.find_by_id('rebate_contract', contract_id)['status'] == 'expired'


# ------------------------------------------------------------ F-6 应计日历
def test_ensure_calendar_generates_periods_and_is_idempotent(ds, service):
    contract_id = _ready_contract(ds)

    created = service.ensure_calendar(contract_id, through='2026-03-31')

    assert created == ['2026-M01', '2026-M02', '2026-M03']
    rows = service.list_calendar(contract_id)
    assert [row['period_code'] for row in rows] == created
    assert rows[0]['execution_date'] == '2026-01-31'
    assert rows[2]['execution_date'] == '2026-03-31'
    assert all(row['status'] == 'open' for row in rows)

    again = service.ensure_calendar(contract_id, through='2026-03-31')
    assert again == []
    assert len(service.list_calendar(contract_id)) == 3


def test_due_calendar_only_picks_executed_until_as_of(ds, service):
    contract_id = _ready_contract(ds)
    service.ensure_calendar(contract_id, through='2026-03-31')

    due = service.due_calendar('2026-02-15')

    assert [row['period_code'] for row in due] == ['2026-M01']


def test_calendar_row_skips_non_accruable_contract(ds, service):
    contract_id = _ready_contract(ds)
    service.ensure_calendar(contract_id, through='2026-01-31')
    ds.update('rebate_contract', contract_id, {'status': 'expired'})

    row = service.list_calendar(contract_id)[0]
    result = service.accrue_calendar_row(row)

    assert result['calendar_status'] == 'skipped'
    assert service.list_calendar(contract_id)[0]['status'] == 'skipped'
    assert ds.find('rebate_accrual', {'contract_id': contract_id}) == []


def test_reopen_for_backdate_only_reopens_accrued(ds, service):
    contract_id = _ready_contract(ds)
    service.ensure_calendar(contract_id, through='2026-02-28')
    jan, feb = service.list_calendar(contract_id)
    ds.update('rebate_accrual_calendars', jan['id'], {'status': 'accrued'})
    ds.update('rebate_accrual_calendars', feb['id'], {'status': 'skipped'})

    reopened = service.reopen_for_backdate(
        contract_id, '2026-01-01', '2026-02-28')

    assert reopened == 1
    statuses = {row['period_code']: row['status']
                for row in service.list_calendar(contract_id)}
    assert statuses == {'2026-M01': 'open', '2026-M02': 'skipped'}


# ------------------------------------------------------------ F-1 应计过账
def test_accrual_posts_balanced_gl_entries(ds, service):
    _enable_posting(ds)
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)

    row = service.accrue(contract_id, as_of='2026-01-20')

    assert row['gl_batch_id'] == 'REB-ACC-{0}'.format(row['id'])
    entries = row['gl_entries']
    assert len(entries) == 2
    debit = [e for e in entries if e['direction'] == 'debit'][0]
    credit = [e for e in entries if e['direction'] == 'credit'][0]
    assert debit['account_id'] == 100
    assert credit['account_id'] == 200
    assert _d(debit['amount']) == _d(credit['amount']) == Decimal('3')

    again = service.post(row['id'])
    assert again['gl_batch_id'] == row['gl_batch_id']


def test_accrual_warns_when_accounts_missing(ds, service):
    _enable_posting(ds, expense=None, payable=None)
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)

    row = service.accrue(contract_id, as_of='2026-01-20')

    assert row.get('gl_warning') == 'REBATE_GL_ACCOUNT_MISSING'
    assert row.get('gl_batch_id') is None
    assert ds.find_by_id('rebate_accrual', row['id'])['gl_batch_id'] is None


def test_gl_disabled_by_default(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)

    row = service.accrue(contract_id, as_of='2026-01-20')

    assert row.get('gl_batch_id') is None
    assert 'gl_entries' not in row
    assert 'gl_warning' not in row


def test_next_period_reverses_prior_and_keeps_net_cumulative(ds, service):
    _enable_posting(ds)
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 300)
    first = service.accrue(contract_id, as_of='2026-01-20')

    _seed_invoice(ds, 'INV-2', '2026-02-10', 300)
    second = service.accrue(contract_id, as_of='2026-02-20')

    rows = service.list_accruals(contract_id)
    assert sorted(row['accrual_type'] for row in rows) == [
        'periodic', 'periodic', 'reversal']
    reversal = [row for row in rows if row['accrual_type'] == 'reversal'][0]
    assert _d(reversal['amount']) == Decimal('-3')
    assert reversal['reversal_of_accrual_id'] == first['id']
    assert reversal['gl_batch_id'] == 'REB-ACC-{0}'.format(reversal['id'])
    assert _d(second['amount']) == Decimal('6')
    assert _d(service.balance(contract_id)) == Decimal('6')