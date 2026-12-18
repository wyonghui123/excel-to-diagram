# -*- coding: utf-8 -*-
"""返利三张报表测试（W4：RB-26）。"""
import json
import sqlite3
from decimal import Decimal
from itertools import count

import pytest

from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_report_service import RebateReportService
from meta.services.rebate_settlement_service import RebateSettlementService
from meta.services.rebate_volume_service import RebateVolumeService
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
    conn = _tds.new_compat_conn()
    conn.row_factory = sqlite3.Row
    create_tables(conn, TABLES)
    yield MemDataSource(conn)
    conn.close()


@pytest.fixture
def report(ds):
    return RebateReportService(ds)


def _seed_contract(ds, **overrides):
    type_id = ds.insert('rebate_contract_type', {
        'code': 'RB_RPT_{0}'.format(next(_TYPE_SEQ)),
        'name': '报表客户返利',
        'direction': 'customer',
        'default_settlement_basis': 'invoice_date',
        'default_accrual_basis': 'invoice_date',
        'default_accrual_frequency': 'month',
        'default_tier_mode': 'whole_band',
        'default_partial_mode': 'cumulative',
        'default_settlement_method': 'credit_note',
        'default_rounding_mode': 'half_up',
        'default_rounding_scale': 2,
        'allow_negative_rebate': 1,
        'status': 'active',
    })
    data = {
        'code': 'RB-RPT-2026-0001',
        'contract_type_id': type_id,
        'direction': 'customer',
        'name': '2026 客户返利',
        'partner_id': 1001,
        'currency': 'CNY',
        'valid_from': '2026-01-01',
        'valid_to': '2026-12-31',
        'settlement_basis': 'invoice_date',
        'accrual_basis': 'invoice_date',
        'accrual_frequency': 'month',
        'tier_mode': 'whole_band',
        'achievement_mode': 'retrospective',
        'partial_mode': 'cumulative',
        'settlement_method': 'credit_note',
        'rounding_mode': 'half_up',
        'rounding_scale': 2,
        'status': 'released',
        'version': 1,
    }
    data.update(overrides)
    return ds.insert('rebate_contract', data)


def _seed_rate(ds):
    seq = next(_RATE_SEQ)
    type_id = ds.insert('rate_types', {
        'code': 'RT_RPT_{0}'.format(seq),
        'name': '报表费率',
        'rate_class': 'discount_surcharge',
        'calc_type': 'percent',
        'rate_source': 'rate_record',
        'sign': '+',
    })
    record_id = ds.insert('rate_records', {
        'code': 'RR_RPT_{0}'.format(seq),
        'rate_table_id': 0,
        'key_schema_id': 0,
        'keys': '{}',
        'rate_type_id': type_id,
        'scale': json.dumps(STANDARD_SCALE),
        'scale_semantic': 'total',
    })
    return type_id, record_id


def _ready_contract(ds):
    contract_id = _seed_contract(ds)
    ds.insert('rebate_eligibility', {
        'contract_id': contract_id,
        'seq': 1,
        'match_level': 'all',
        'include_exclude': 'include',
        'amount_basis': 'net_value',
        'priority': 100,
        'status': 'active',
    })
    for role in ('accrual', 'settlement'):
        type_id, record_id = _seed_rate(ds)
        ds.insert('rebate_condition', {
            'contract_id': contract_id,
            'role': role,
            'rate_type_id': type_id,
            'rate_record_id': record_id,
            'status': 'active',
        })
    ds.insert('items', {
        'id': 1, 'code': 'I1', 'name': '物料1',
        'item_group_id': 1, 'base_uom': 1,
    })
    return contract_id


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


# ------------------------------------------------------------ 业务量报表
def test_volume_report_replays_snapshot_and_drilldown(ds, report):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-02-10', 1000)
    snapshot = RebateVolumeService(ds).create_snapshot(
        contract_id, '2026-02-01', '2026-02-28')

    live = report.volume_report(contract_id, '2026-02-01', '2026-02-28')
    assert _d(live['total_value']) == Decimal('1000')
    assert len(live['rows']) == 1
    assert _d(live['rows'][0]['value']) == Decimal('1000')

    frozen = report.volume_report(
        contract_id, None, None, snapshot_id=snapshot['id'])
    assert _d(frozen['total_value']) == _d(snapshot['total_volume'])
    assert _d(frozen['rows'][0]['value']) == Decimal('1000')

    facts = report.volume_drilldown(snapshot['id'], item_id=1)
    assert len(facts) == 1
    assert facts[0]['doc_no'] == 'INV-1'
    assert _d(facts[0]['value']) == Decimal('1000')


# ------------------------------------------------------------ 应计报表
def test_accrual_report_lists_periods_and_running_balance(ds, report):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    _seed_invoice(ds, 'INV-2', '2026-02-10', 500)
    accrual = RebateAccrualService(ds)
    accrual.accrue(contract_id, as_of='2026-01-31')
    accrual.accrue(contract_id, as_of='2026-02-28')

    result = report.accrual_report(contract_id)
    assert [r['period'] for r in result['rows']] == ['2026-01', '2026-02']
    assert _d(result['rows'][0]['running_balance']) == Decimal('10')
    assert _d(result['rows'][1]['running_balance']) == Decimal('15')
    assert _d(result['posted_total']) == Decimal('15')
    assert _d(result['balance']) == Decimal('15')

    january = report.accrual_report(
        contract_id, period_from='2026-01-01', period_to='2026-01-31')
    assert len(january['rows']) == 1
    assert january['rows'][0]['period'] == '2026-01'


# ------------------------------------------------------------ 结算报表
def test_settlement_report_and_replay_are_consistent(ds, report):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    settlement_service = RebateSettlementService(ds)
    settlement = settlement_service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    settlement_service.calculate(settlement['id'])
    settlement_service.post(settlement['id'], actor='tester')

    result = report.settlement_report(contract_id)
    assert result['settlement_count'] == 1
    assert _d(result['rows'][0]['net_amount']) == Decimal('10')
    assert _d(result['posted_net_total']) == Decimal('10')

    drilldown = report.settlement_drilldown(settlement['id'])
    line_total = sum(_d(line['amount']) for line in drilldown['lines'])
    assert line_total == _d(drilldown['settlement']['net_amount'])
    assert drilldown['snapshot'] is not None
    assert drilldown['replay']['matches'] is True
    assert _d(drilldown['replay']['replayed']['net_amount']) == Decimal('10')