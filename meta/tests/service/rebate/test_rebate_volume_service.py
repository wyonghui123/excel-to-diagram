# -*- coding: utf-8 -*-
"""返利业务量聚合 / 快照冻结测试（W2：RB-09 ~ RB-12）。"""
import json
import os
import sqlite3
from decimal import Decimal

import pytest

from meta.services.rebate_volume_service import (
    FACT_SCOPE_PUSHDOWN_ENV,
    FACT_SOURCE_CUSTOMER_INVOICE,
    RebateVolumeError,
    RebateVolumeService,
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
    'rebate_settlement',
    'rebate_volume_snapshot',
    'key_schemas',
    'rate_types',
    'rate_records',
    'customer_invoices',
    'customer_invoice_lines',
    'currencies',
    'currency_rates',
    'items',
    # 采购侧事实源（RB-25 / T-12）
    'purchase_orders',
    'purchase_order_lines',
    'deliveries',
    'delivery_lines',
    'vendor_invoices',
    'vendor_invoice_lines',
]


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
    return RebateVolumeService(ds)


# ------------------------------------------------------------------ fixtures
def _seed_contract(ds, *, status='released', currency='CNY',
                   allow_negative=1, **overrides):
    type_id = ds.insert('rebate_contract_type', {
        'code': 'RB_STD',
        'name': '标准客户返利',
        'direction': 'customer',
        'default_settlement_basis': 'invoice_date',
        'default_accrual_basis': 'invoice_date',
        'default_accrual_frequency': 'month',
        'default_tier_mode': 'whole_band',
        'default_partial_mode': 'cumulative',
        'default_settlement_method': 'credit_note',
        'default_rounding_mode': 'half_up',
        'default_rounding_scale': 2,
        'allow_negative_rebate': allow_negative,
        'status': 'active',
    })
    data = {
        'code': 'RB-2026-0001',
        'contract_type_id': type_id,
        'direction': 'customer',
        'name': '2026 客户返利',
        'partner_id': 1001,
        'currency': currency,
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
        'status': status,
        'version': 1,
    }
    data.update(overrides)
    return ds.insert('rebate_contract', data)


def _eligibility(ds, contract_id, **overrides):
    data = {
        'contract_id': contract_id,
        'seq': 1,
        'match_level': 'all',
        'include_exclude': 'include',
        'amount_basis': 'net_value',
        'priority': 100,
        'status': 'active',
    }
    data.update(overrides)
    return ds.insert('rebate_eligibility', data)


def _seed_currency(ds, code, currency_id):
    ds.insert('currencies', {'id': currency_id, 'code': code, 'name': code})


def _seed_item(ds, item_id, *, group_id=1, net_weight=None, volume=None):
    ds.insert('items', {
        'id': item_id,
        'code': 'I{0}'.format(item_id),
        'name': '物料{0}'.format(item_id),
        'item_group_id': group_id,
        'base_uom': 1,
        'net_weight': net_weight,
        'volume': volume,
    })


def _invoice(ds, no, invoice_date, *, currency_id=1, direction=1,
             exchange_rate=1, customer_account_id=1001):
    return ds.insert('customer_invoices', {
        'invoice_no': no,
        'document_type_id': 1,
        'direction': direction,
        'invoice_date': invoice_date,
        'status': 'posted',
        'customer_account_id': customer_account_id,
        'currency_id': currency_id,
        'exchange_rate': exchange_rate,
        'org_id': 1,
        'sales_org_id': 10,
    })


def _line(ds, invoice_id, item_id, qty, net_amount, unit_price=10,
          tax_code_id=1, tax_rate_percent=0, tax_amount=None):
    return ds.insert('customer_invoice_lines', {
        'invoice_id': invoice_id,
        'line_no': 1,
        'line_type_id': 1,
        'source_doc_type': 'manual',
        'description': '销售',
        'uom_id': 1,
        'qty': qty,
        'unit_price': unit_price,
        'net_amount': net_amount,
        'tax_code_id': tax_code_id,
        'tax_rate_percent': tax_rate_percent,
        'tax_amount': (tax_amount if tax_amount is not None
                       else net_amount * (tax_rate_percent or 0) / 100),
        'item_id': item_id,
    })


# --------------------------------------------------------- 采购侧事实（T-12）
def _seed_purchase_contract(ds, **overrides):
    type_id = ds.insert('rebate_contract_type', {
        'code': 'RB_SUP',
        'name': '标准采购返利',
        'direction': 'supplier',
        'default_settlement_basis': 'invoice_date',
        'default_accrual_basis': 'receipt_date',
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
        'code': 'RB-P-2026-0001',
        'contract_type_id': type_id,
        'direction': 'supplier',
        'name': '2026 采购返利',
        'partner_id': 2001,
        'currency': 'CNY',
        'valid_from': '2026-01-01',
        'valid_to': '2026-12-31',
        'settlement_basis': 'invoice_date',
        'accrual_basis': 'receipt_date',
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


def _purchase_order(ds, no='PO-1', currency_id=1, exchange_rate=1):
    return ds.insert('purchase_orders', {
        'order_no': no,
        'order_date': '2026-01-01',
        'status': 'confirmed',
        'supplier_party_id': 2001,
        'org_id': 1,
        'purchase_org_id': 1,
        'currency_id': currency_id,
        'exchange_rate': exchange_rate,
    })


def _purchase_order_line(ds, order_id, item_id, unit_price, qty=10):
    return ds.insert('purchase_order_lines', {
        'order_id': order_id,
        'line_no': '1',
        'line_type_id': 1,
        'item_id': item_id,
        'qty': qty,
        'uom_id': 1,
        'unit_price': unit_price,
        'net_amount': float(Decimal(str(qty)) * Decimal(str(unit_price))),
    })


def _delivery(ds, no, date, order_id, doc_type='purchase_delivery'):
    return ds.insert('deliveries', {
        'delivery_no': no,
        'doc_type': doc_type,
        'direction': 'outbound' if doc_type == 'purchase_return' else 'inbound',
        'planned_date': date,
        'status': 'posted',
        'from_party_id': 2001,
        'order_id': order_id,
        'org_id': 1,
        'purchase_org_id': 1,
    })


def _delivery_line(ds, delivery_id, item_id, arrived, order_line_id,
                   rejected=0):
    return ds.insert('delivery_lines', {
        'delivery_id': delivery_id,
        'line_no': 1,
        'order_line_id': order_line_id,
        'item_id': item_id,
        'uom_id': 1,
        'planned_qty': arrived,
        'arrived_qty': arrived,
        'rejected_qty': rejected,
    })


def _vendor_invoice(ds, no, invoice_date, direction=1, currency_id=1,
                    exchange_rate=1):
    return ds.insert('vendor_invoices', {
        'invoice_no': no,
        'document_type_id': 1,
        'direction': direction,
        'invoice_date': invoice_date,
        'status': 'posted',
        'supplier_account_id': 2001,
        'supplier_party_id': 2001,
        'currency_id': currency_id,
        'exchange_rate': exchange_rate,
        'org_id': 1,
        'purchase_org_id': 1,
    })


def _vendor_line(ds, invoice_id, item_id, qty, unit_price, net_amount=None):
    return ds.insert('vendor_invoice_lines', {
        'invoice_id': invoice_id,
        'line_no': 1,
        'item_id': item_id,
        'qty': qty,
        'uom_id': 1,
        'unit_price': unit_price,
        'net_amount': net_amount if net_amount is not None
        else float(Decimal(str(qty)) * Decimal(str(unit_price))),
    })


# ------------------------------------------------------------------ 聚合口径
def test_aggregate_matches_manual_sum(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    for no, amount in (('INV-1', 300), ('INV-2', 200)):
        inv = _invoice(ds, no, '2026-01-10')
        _line(ds, inv, 1, 3 if amount == 300 else 2, amount)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('500')
    assert _d(result['total_qty']) == Decimal('5')
    assert result['fact_count'] == 2
    assert result['currency'] == 'CNY'


def test_aggregate_requires_released(ds, service):
    contract_id = _seed_contract(ds, status='draft')
    _eligibility(ds, contract_id)
    with pytest.raises(RebateVolumeError) as exc:
        service.aggregate(contract_id, '2026-01-01', '2026-01-31')
    assert exc.value.code == 'CONTRACT_NOT_AGGREGATABLE'


def test_aggregate_priority_picks_first_include(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, seq=1, amount_basis='net_value', priority=10)
    _eligibility(ds, contract_id, seq=2, amount_basis='quantity', priority=20)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 3, 300)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('300')
    assert result['amount_basis'] == 'net_value'


def test_aggregate_exclude_rule_wins(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, seq=1, amount_basis='net_value')
    _eligibility(ds, contract_id, seq=2, include_exclude='exclude',
                 match_level='item', match_values='{"item_id": 1}')
    _seed_item(ds, 1)
    _seed_item(ds, 2)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 1, 100)
    _line(ds, inv, 2, 1, 400)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('400')
    assert result['fact_count'] == 1


def test_aggregate_credit_memo_reduces(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 3, 300)
    credit = _invoice(ds, 'CM-1', '2026-01-15', direction=-1)
    _line(ds, credit, 1, 1, 100)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('200')
    assert _d(result['total_qty']) == Decimal('2')


def test_aggregate_negative_disallowed(ds, service):
    contract_id = _seed_contract(ds, allow_negative=0)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 3, 300)
    credit = _invoice(ds, 'CM-1', '2026-01-15', direction=-1)
    _line(ds, credit, 1, 1, 100)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('300')
    assert result['fact_count'] == 1


def test_aggregate_multi_currency_uses_header_rate(ds, service):
    contract_id = _seed_contract(ds, currency='CNY')
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2, exchange_rate=7.8)
    _line(ds, inv, 1, 1, 100)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('780')
    assert _d(result['exchange_rate']) == Decimal('7.8')


def test_aggregate_missing_exchange_rate(ds, service):
    contract_id = _seed_contract(ds, currency='CNY')
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2, exchange_rate=0)
    _line(ds, inv, 1, 1, 100)

    with pytest.raises(RebateVolumeError) as exc:
        service.aggregate(contract_id, '2026-01-01', '2026-01-31')
    assert exc.value.code == 'MISSING_EXCHANGE_RATE'


def test_aggregate_excludes_rebate_credit_invoice(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 3, 300)
    ds.insert('rebate_settlement', {
        'code': 'STL-1',
        'contract_id': contract_id,
        'settlement_type': 'partial',
        'period_from': '2026-01-01',
        'period_to': '2026-01-31',
        'contract_version': 1,
        'currency': 'CNY',
        'credit_invoice_id': inv,
    })

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('0')
    assert result['fact_count'] == 0


def test_aggregate_weight_basis(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, amount_basis='weight')
    _seed_item(ds, 1, net_weight=2.5)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 4, 400)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('10')


def test_aggregate_missing_eligibility(ds, service):
    contract_id = _seed_contract(ds)
    with pytest.raises(RebateVolumeError) as exc:
        service.aggregate(contract_id, '2026-01-01', '2026-01-31')
    assert exc.value.code == 'ELIGIBILITY_MISSING'


# --------------------------------------------------------- 采购两段口径（T-12）
def test_purchase_accrual_uses_receipts_and_settlement_uses_invoices(ds,
                                                                    service):
    contract_id = _seed_purchase_contract(ds)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    order_id = _purchase_order(ds)
    order_line = _purchase_order_line(ds, order_id, item_id=1,
                                     unit_price=100, qty=10)
    delivery = _delivery(ds, 'GR-1', '2026-01-10', order_id)
    _delivery_line(ds, delivery, 1, arrived=10, order_line_id=order_line,
                   rejected=2)  # 合格到货 8
    invoice = _vendor_invoice(ds, 'VI-1', '2026-02-05')
    _vendor_line(ds, invoice, 1, qty=8, unit_price=100)

    accrual = service.aggregate(contract_id, '2026-01-01', '2026-01-31',
                                use_accrual_basis=True)
    assert accrual['date_basis'] == 'receipt_date'
    assert _d(accrual['total_value']) == Decimal('800')
    assert _d(accrual['total_qty']) == Decimal('8')
    # 二月没有收货，应计口径不再取到一月的收货事实。
    feb = service.aggregate(contract_id, '2026-02-01', '2026-02-28',
                            use_accrual_basis=True)
    assert _d(feb['total_value']) == Decimal('0')

    settlement = service.aggregate(contract_id, '2026-02-01', '2026-02-28',
                                   use_accrual_basis=False)
    assert settlement['date_basis'] == 'invoice_date'
    assert _d(settlement['total_value']) == Decimal('800')
    assert _d(settlement['total_qty']) == Decimal('8')

    snapshot = service.create_snapshot(
        contract_id, '2026-01-01', '2026-01-31', use_accrual_basis=True)
    assert snapshot['accrual_basis'] == 'receipt_date'
    assert snapshot['settlement_basis'] == 'invoice_date'
    assert _d(snapshot['total_volume']) == Decimal('800')
    assert snapshot['rate_date'] == '2026-01-31'


def test_purchase_returns_and_vendor_credit_reduce(ds, service):
    contract_id = _seed_purchase_contract(ds)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    order_id = _purchase_order(ds)
    order_line = _purchase_order_line(ds, order_id, item_id=1, unit_price=100)
    receipt = _delivery(ds, 'GR-1', '2026-01-10', order_id)
    _delivery_line(ds, receipt, 1, arrived=10, order_line_id=order_line)
    purchase_return = _delivery(ds, 'PR-1', '2026-01-20', order_id,
                                doc_type='purchase_return')
    _delivery_line(ds, purchase_return, 1, arrived=2,
                   order_line_id=order_line)

    accrual = service.aggregate(contract_id, '2026-01-01', '2026-01-31',
                                use_accrual_basis=True)
    assert _d(accrual['total_value']) == Decimal('800')  # (10-2) * 100

    invoice = _vendor_invoice(ds, 'VI-1', '2026-02-05')
    _vendor_line(ds, invoice, 1, qty=10, unit_price=100)
    credit = _vendor_invoice(ds, 'VCM-1', '2026-02-10', direction=-1)
    _vendor_line(ds, credit, 1, qty=2, unit_price=100)

    settlement = service.aggregate(contract_id, '2026-02-01', '2026-02-28',
                                   use_accrual_basis=False)
    assert _d(settlement['total_value']) == Decimal('800')  # 1000 - 200


# ------------------------------------------------------------------ 快照冻结
def test_snapshot_freezes_aggregate(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 3, 300)

    snapshot = service.create_snapshot(
        contract_id, '2026-01-01', '2026-01-31')
    assert _d(snapshot['total_volume']) == Decimal('300')
    assert snapshot['amount_basis'] == 'net_value'
    assert snapshot['accrual_basis'] == 'invoice_date'
    assert snapshot['settlement_basis'] == 'invoice_date'

    extra = _invoice(ds, 'INV-2', '2026-01-20')
    _line(ds, extra, 1, 2, 200)

    frozen = service.get_snapshot(snapshot['id'])
    assert _d(frozen['total_volume']) == Decimal('300')
    assert _d(service.aggregate(contract_id, '2026-01-01', '2026-01-31')
              ['total_value']) == Decimal('500')


def test_ensure_snapshot_requires_existing(ds, service):
    with pytest.raises(RebateVolumeError) as exc:
        service.ensure_snapshot(None)
    assert exc.value.code == 'SNAPSHOT_REQUIRED'

    with pytest.raises(RebateVolumeError) as exc:
        service.ensure_snapshot(999999)
    assert exc.value.code == 'SNAPSHOT_NOT_FOUND'


# ------------------------------------------- 合同范围下推（TBD-6 / B1）
def _key_schema(ds, code, fields):
    return ds.insert('key_schemas', {
        'code': code,
        'name': code,
        'key_fields': json.dumps(fields),
    })


def _aggregate_with_pushdown(service, contract_id, period_from, period_to,
                             enabled, **kwargs):
    previous = os.environ.get(FACT_SCOPE_PUSHDOWN_ENV)
    os.environ[FACT_SCOPE_PUSHDOWN_ENV] = '1' if enabled else '0'
    try:
        return service.aggregate(contract_id, period_from, period_to, **kwargs)
    finally:
        if previous is None:
            os.environ.pop(FACT_SCOPE_PUSHDOWN_ENV, None)
        else:
            os.environ[FACT_SCOPE_PUSHDOWN_ENV] = previous


def _assert_equivalent(service, contract_id, period_from='2026-01-01',
                       period_to='2026-01-31', **kwargs):
    """oracle：下推开关两态必须给出完全一致的结果。"""
    pushed = _aggregate_with_pushdown(
        service, contract_id, period_from, period_to, True, **kwargs)
    plain = _aggregate_with_pushdown(
        service, contract_id, period_from, period_to, False, **kwargs)
    assert pushed['fact_count'] == plain['fact_count']
    assert _d(pushed['total_value']) == _d(plain['total_value'])
    assert _d(pushed['total_qty']) == _d(plain['total_qty'])
    assert pushed['details'] == plain['details']
    return pushed


def test_scope_pushdown_include_item_matches_python(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, match_level='item',
                 match_values='{"item_id": [1, 2]}')
    for item_id in (1, 2, 3):
        _seed_item(ds, item_id, group_id=7)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    for item_id in (1, 2, 3):
        _line(ds, inv, item_id, 1, 100)

    result = _assert_equivalent(service, contract_id)

    assert result['fact_count'] == 2


def test_scope_pushdown_item_group_uses_item_join(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, match_level='category',
                 match_values='{"item_group_id": [7]}')
    _seed_item(ds, 1, group_id=7)
    _seed_item(ds, 2, group_id=8)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 1, 100)
    _line(ds, inv, 2, 1, 200)

    scope = service.build_fact_scope(
        service.get_contract(contract_id), FACT_SOURCE_CUSTOMER_INVOICE)
    assert scope['complete'] is True
    assert scope['joins'] == 'LEFT JOIN items sub ON sub.id = l.item_id'
    assert 'sub.item_group_id' in scope['where']

    result = _assert_equivalent(service, contract_id)

    assert result['fact_count'] == 1


def test_scope_pushdown_exclude_matches_python(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, seq=1)
    _eligibility(ds, contract_id, seq=2, include_exclude='exclude',
                 match_level='item', match_values='{"item_id": 1}')
    _seed_item(ds, 1)
    _seed_item(ds, 2)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 1, 100)
    _line(ds, inv, 2, 1, 400)

    result = _assert_equivalent(service, contract_id)

    assert result['fact_count'] == 1
    assert _d(result['total_value']) == Decimal('400')


def test_scope_pushdown_receipt_matches_python(ds, service):
    contract_id = _seed_purchase_contract(ds)
    key_id = _key_schema(ds, 'SUP', ['supplier_party_id'])
    _eligibility(ds, contract_id, match_level='category',
                 key_schema_id=key_id,
                 match_values='{"supplier_party_id": [2001]}')
    _seed_item(ds, 1)
    order_id = _purchase_order(ds)
    order_line = _purchase_order_line(ds, order_id, 1, 10, qty=1)
    delivery = _delivery(ds, 'GR-1', '2026-01-10', order_id)
    _delivery_line(ds, delivery, 1, 1, order_line)

    result = _assert_equivalent(service, contract_id, use_accrual_basis=True)

    assert result['fact_count'] == 1


def test_scope_pushdown_vendor_invoice_matches_python(ds, service):
    contract_id = _seed_purchase_contract(ds)
    key_id = _key_schema(ds, 'SUP', ['supplier_party_id'])
    _eligibility(ds, contract_id, seq=1, match_level='category',
                 key_schema_id=key_id,
                 match_values='{"supplier_party_id": [2001]}')
    _eligibility(ds, contract_id, seq=2, include_exclude='exclude',
                 match_level='item', match_values='{"item_id": 2}')
    _seed_item(ds, 1)
    _seed_item(ds, 2)
    inv = _vendor_invoice(ds, 'VI-1', '2026-02-05')
    _vendor_line(ds, inv, 1, 1, 100)
    _vendor_line(ds, inv, 2, 1, 200)

    result = _assert_equivalent(
        service, contract_id, period_to='2026-02-28')

    assert result['fact_count'] == 1


def test_build_fact_scope_disabled_returns_incomplete(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, match_level='item',
                 match_values='{"item_id": [1]}')
    contract = service.get_contract(contract_id)

    previous = os.environ.get(FACT_SCOPE_PUSHDOWN_ENV)
    os.environ[FACT_SCOPE_PUSHDOWN_ENV] = '0'
    try:
        scope = service.build_fact_scope(
            contract, FACT_SOURCE_CUSTOMER_INVOICE)
    finally:
        if previous is None:
            os.environ.pop(FACT_SCOPE_PUSHDOWN_ENV, None)
        else:
            os.environ[FACT_SCOPE_PUSHDOWN_ENV] = previous

    assert scope['complete'] is False
    assert scope['where'] is None


def test_scope_pushdown_null_value_falls_back(ds, service):
    contract_id = _seed_contract(ds)
    _eligibility(ds, contract_id, match_level='item',
                 match_values='{"item_id": [1, null]}')
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-1', '2026-01-10')
    _line(ds, inv, 1, 1, 100)

    scope = service.build_fact_scope(
        service.get_contract(contract_id), FACT_SOURCE_CUSTOMER_INVOICE)
    assert scope['complete'] is False

    result = _assert_equivalent(service, contract_id)
    assert result['fact_count'] == 1


# ------------------------------------------------- 折算时点（F-4 / TBD-2）
def _seed_rate_table(ds, rate_type, currency_id, to_currency_id, rate,
                     valid_from):
    ds.insert('currency_rates', {
        'currency_id': currency_id,
        'to_currency_id': to_currency_id,
        'rate_type': rate_type,
        'valid_from': valid_from,
        'rate': rate,
    })


def test_fixed_conversion_uses_contract_rate(ds, service):
    contract_id = _seed_contract(ds, currency='CNY',
                                 conversion_date_type='fixed',
                                 fixed_rate=7.5)
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2,
                   exchange_rate=7.8)
    _line(ds, inv, 1, 1, 100)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('750')
    assert result['rate_source'] == 'fixed_rate'

    snapshot = service.create_snapshot(
        contract_id, '2026-01-01', '2026-01-31')
    assert snapshot['rate_source'] == 'fixed_rate'


def test_fixed_conversion_missing_rate_raises(ds, service):
    contract_id = _seed_contract(ds, currency='CNY',
                                 conversion_date_type='fixed',
                                 fixed_rate=0)
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2,
                   exchange_rate=7.8)
    _line(ds, inv, 1, 1, 100)

    with pytest.raises(RebateVolumeError) as exc:
        service.aggregate(contract_id, '2026-01-01', '2026-01-31')
    assert exc.value.code == 'MISSING_EXCHANGE_RATE'


def test_settlement_date_conversion_uses_currency_rates(ds, service):
    contract_id = _seed_contract(ds, currency='CNY',
                                 conversion_date_type='settlement_date')
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_rate_table(ds, 'corporate', 2, 1, 8.5, '2026-01-01')
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2,
                   exchange_rate=0)
    _line(ds, inv, 1, 1, 100)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('850')
    assert result['rate_source'] == 'corporate'
    assert result['rate_date'] == '2026-01-01'


def test_settlement_date_conversion_missing_rate_raises(ds, service):
    contract_id = _seed_contract(ds, currency='CNY',
                                 conversion_date_type='settlement_date')
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2,
                   exchange_rate=0)
    _line(ds, inv, 1, 1, 100)

    with pytest.raises(RebateVolumeError) as exc:
        service.aggregate(contract_id, '2026-01-01', '2026-01-31')
    assert exc.value.code == 'MISSING_EXCHANGE_RATE'


def test_document_date_conversion_keeps_fact_rate(ds, service):
    contract_id = _seed_contract(ds, currency='CNY')
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_currency(ds, 'EUR', 2)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-EUR', '2026-01-10', currency_id=2,
                   exchange_rate=7.8)
    _line(ds, inv, 1, 1, 100)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert result['rate_source'] == 'fact_document_date'
    assert result['rate_date'] == '2026-01-10'


# ------------------------------------------------- 含税口径（F-5 / TBD-9）
def test_tax_inclusive_volume_uses_gross_base(ds, service):
    contract_id = _seed_contract(ds, tax_inclusive=1)
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-T', '2026-01-10')
    _line(ds, inv, 1, 1, 100, tax_rate_percent=13, tax_amount=13)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('113')
    detail = result['details'][0]
    assert detail['tax_source'] == 'invoice_line'
    assert _d(detail['tax_rate_percent']) == Decimal('13')
    assert _d(detail['tax_amount']) == Decimal('13')


def test_tax_exclusive_volume_uses_net_base(ds, service):
    contract_id = _seed_contract(ds, tax_inclusive=0)
    _eligibility(ds, contract_id)
    _seed_currency(ds, 'CNY', 1)
    _seed_item(ds, 1)
    inv = _invoice(ds, 'INV-T', '2026-01-10')
    _line(ds, inv, 1, 1, 100, tax_rate_percent=13, tax_amount=13)

    result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')

    assert _d(result['total_value']) == Decimal('100')