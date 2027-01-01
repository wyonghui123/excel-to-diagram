# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具建表 DDL 含 AUTOINCREMENT，由 new_compat_conn 在 PG 后端翻译为 IDENTITY（双后端已验）
"""返利结算与兑现测试（W3：RB-16 ~ RB-24）。"""
import json
from decimal import Decimal
from itertools import count

import pytest

from meta.handlers.rebate_handlers import RebateSettlementHandler
from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_fulfillment import (
    RebateFulfillmentError,
    RebateFulfillmentService,
)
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
    'vendor_invoices',
    'vendor_invoice_lines',
    'vendor_accounts',
    'party_relations',
    'type_definitions',
    'currencies',
    'currency_rates',
    'tax_codes',
    'tax_rates',
    'items',
    'control_parameter_defs',
    'control_parameter_values',
]

#: 审批策略三表不在 generated_schema.sql，DDL 与 v178/v278 保持一致
APPROVAL_TABLES_DDL = (
    'CREATE TABLE IF NOT EXISTS approval_policies ('
    'created_by VARCHAR(200), updated_by VARCHAR(200), '
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(200) UNIQUE NOT NULL, '
    'name VARCHAR(200) NOT NULL, scope_bo VARCHAR(200) NOT NULL, '
    "trigger_action VARCHAR(200) NOT NULL DEFAULT 'submit', "
    'priority INTEGER NOT NULL DEFAULT 100, '
    "task_type VARCHAR(200) NOT NULL DEFAULT 'approval', "
    'effective_from DATETIME, effective_to DATETIME, '
    "status VARCHAR(200) NOT NULL DEFAULT 'active', description TEXT, "
    'created_at DATETIME, updated_at DATETIME)',
    'CREATE TABLE IF NOT EXISTS approval_policy_conditions ('
    'created_by VARCHAR(200), updated_by VARCHAR(200), '
    'id INTEGER PRIMARY KEY AUTOINCREMENT, policy_id INTEGER NOT NULL, '
    'group_no INTEGER NOT NULL DEFAULT 1, '
    "logic VARCHAR(200) NOT NULL DEFAULT 'and', "
    'field_id VARCHAR(200) NOT NULL, '
    "operator VARCHAR(200) NOT NULL DEFAULT '=', "
    'value_text VARCHAR(200), value_number REAL, value_json TEXT, '
    'created_at DATETIME, updated_at DATETIME)',
    'CREATE TABLE IF NOT EXISTS approval_policy_steps ('
    'created_by VARCHAR(200), updated_by VARCHAR(200), '
    'id INTEGER PRIMARY KEY AUTOINCREMENT, policy_id INTEGER NOT NULL, '
    'step_no INTEGER NOT NULL DEFAULT 1, stage_no INTEGER NOT NULL DEFAULT 1, '
    "action_type VARCHAR(200) NOT NULL DEFAULT 'approve', routing_json TEXT, "
    "approver_type VARCHAR(200) NOT NULL DEFAULT 'role', "
    'approver_ref VARCHAR(200), min_amount REAL, max_amount REAL, '
    "approve_mode VARCHAR(200) NOT NULL DEFAULT 'any', sla_hours INTEGER, "
    'created_at DATETIME, updated_at DATETIME)',
)

STANDARD_SCALE = [{'from': 0, 'rate': 1}]

_TYPE_SEQ = count(1)
_RATE_SEQ = count(1)


def _d(value):
    return Decimal(str(value))


@pytest.fixture
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('rebate.db', tmp_path=tmp_path)
    create_tables(conn, TABLES)
    for ddl in APPROVAL_TABLES_DDL:
        conn.execute(ddl)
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


def _seed_invoice(ds, no, invoice_date, amount, item_id=1,
                  tax_code_id=1, tax_rate_percent=0, tax_amount=None):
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
        'tax_code_id': tax_code_id,
        'tax_rate_percent': tax_rate_percent,
        'tax_amount': (tax_amount if tax_amount is not None
                       else amount * (tax_rate_percent or 0) / 100),
        'item_id': item_id,
    })
    return inv


def _seed_supplier_master(ds, supplier_account_id=2001, supplier_party_id=3001):
    """供应商方向主数据：币种 / 贷项类型 / 供应商账户 / 默认组织。"""
    ds.insert('currencies', {'id': 1, 'code': 'CNY', 'name': 'CNY'})
    ds.insert('type_definitions', {
        'code': 'VENDOR_CREDIT_MEMO',
        'name': '采购贷项凭证',
        'scope_bo': 'vendor_invoice',
        'level': 'header',
        'document_category': 'credit_memo',
        'direction': -1,
        'status': 'active',
    })
    relation_id = ds.insert('party_relations', {
        'party1_id': 1,
        'party2_id': supplier_party_id,
        'role': 'vendor',
        'internal_mark': 'external',
    })
    ds.insert('vendor_accounts', {
        'id': supplier_account_id,
        'relation_id': relation_id,
        'name': '供应商{0}'.format(supplier_account_id),
    })
    def_id = ds.insert('control_parameter_defs', {
        'code': 'default_org_id',
        'name': '默认组织',
        'value_type': 'int',
        'status': 'active',
    })
    ds.insert('control_parameter_values', {
        'control_parameter_id': def_id,
        'value': '1',
        'status': 'active',
    })


def _seed_vendor_invoice(ds, no, invoice_date, amount, item_id=1,
                         supplier_account_id=2001, supplier_party_id=3001):
    inv = ds.insert('vendor_invoices', {
        'invoice_no': no,
        'document_type_id': 1,
        'document_category': 'invoice',
        'direction': 1,
        'invoice_date': invoice_date,
        'status': 'posted',
        'supplier_account_id': supplier_account_id,
        'supplier_party_id': supplier_party_id,
        'currency_id': 1,
        'exchange_rate': 1,
        'org_id': 1,
    })
    ds.insert('vendor_invoice_lines', {
        'invoice_id': inv,
        'line_no': 1,
        'item_id': item_id,
        'qty': 1,
        'unit_price': amount,
        'net_amount': amount,
        'tax_amount': 0,
        'gross_amount': amount,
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


def _seed_approval_policy(ds):
    """F-3：两级审批策略（业务负责人 → 财务），金额分段。"""
    policy_id = ds.insert('approval_policies', {
        'code': 'RB_SETTLEMENT_APPROVAL',
        'name': '返利结算单审批（默认两级）',
        'scope_bo': 'rebate_settlement',
        'trigger_action': 'submit',
        'priority': 100,
        'status': 'active',
    })
    ds.insert('approval_policy_conditions', {
        'policy_id': policy_id,
        'group_no': 1,
        'logic': 'and',
        'field_id': 'gross_amount',
        'operator': '>=',
        'value_number': 0,
    })
    for stage_no, step_no, ref, min_amount, max_amount in (
            (1, 1, 'sales_manager', 0, 50000),
            (1, 2, 'sales_director', 50000, None),
            (2, 3, 'finance_manager', 0, 500000),
            (2, 4, 'finance_director', 500000, None)):
        ds.insert('approval_policy_steps', {
            'policy_id': policy_id,
            'step_no': step_no,
            'stage_no': stage_no,
            'approver_type': 'role',
            'approver_ref': ref,
            'approve_mode': 'any',
            'min_amount': min_amount,
            'max_amount': max_amount,
        })
    return policy_id


# ------------------------------------------------------------------ F-3 审批矩阵
def test_approval_policy_requires_two_stage_and_blocks_post(ds, service):
    _seed_approval_policy(ds)
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 100000)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(settlement['id'])

    assert row['approval_required'] == 1
    assert row['approval_status'] == 'pending'
    assert row['approval_policy_code'] == 'RB_SETTLEMENT_APPROVAL'
    assert json.loads(row['approval_snapshot'])['steps']

    with pytest.raises(RebateSettlementError) as exc:
        service.post(settlement['id'], actor='tester')
    assert exc.value.code == 'APPROVAL_REQUIRED'


def test_approval_direct_pass_for_approver_role(ds, service):
    _seed_approval_policy(ds)
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 100000)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(
        settlement['id'], approver_roles=['sales_manager'])

    assert row['approval_required'] == 1
    assert row['approval_status'] == 'approved'
    posted = service.post(settlement['id'], actor='tester')
    assert posted['settlement']['status'] == 'posted'


def test_reject_returns_to_draft_and_allows_recalculate(ds, service):
    _seed_approval_policy(ds)
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 100000)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])
    rejected = service.reject(
        settlement['id'], 'finance_manager', reason='金额口径有误')

    assert rejected['status'] == 'draft'
    assert rejected['approval_status'] == 'rejected'
    assert rejected['reject_reason'] == '金额口径有误'

    again = service.calculate(settlement['id'])
    assert again['status'] == 'calculated'
    assert again['approval_status'] == 'pending'


# ------------------------------------------------------------------ 部分结算
def _seed_fx_currencies(ds):
    ds.insert('currencies', {'id': 1, 'code': 'CNY', 'name': 'CNY'})
    ds.insert('currencies', {'id': 2, 'code': 'USD', 'name': 'USD'})


def test_settlement_rate_uses_settlement_date_fx(ds, service):
    """F-4：结算币种≠合同币种时按结算日取汇率并落库。"""
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    _seed_fx_currencies(ds)
    ds.insert('currency_rates', {
        'currency_id': 1, 'to_currency_id': 2, 'rate_type': 'corporate',
        'valid_from': '2026-01-01', 'rate': 0.14,
    })

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31', currency='USD')
    row = service.calculate(settlement['id'])

    assert _d(row['settlement_rate']) == Decimal('0.14')
    assert str(row['rate_date'])[:10] == '2026-01-01'
    # 金额仍以合同币种计算（GL 口径）
    assert _d(row['net_amount']) == Decimal('10')


def test_settlement_rate_missing_fx_raises(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    _seed_fx_currencies(ds)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31', currency='USD')
    with pytest.raises(RebateSettlementError) as exc:
        service.calculate(settlement['id'])
    assert exc.value.code == 'MISSING_EXCHANGE_RATE'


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


# ------------------------------------------------------------------ 兑现形态（F-2）
def test_fulfillment_credit_note_records_doc_reference(ds):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    service = RebateSettlementService(ds, fulfillment_service=RebateFulfillmentService({
        'credit_note': lambda row: 888,
    }))
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])

    result = service.post(settlement['id'])
    row = result['settlement']
    assert result['credit_error'] is None
    assert row['status'] == 'closed'
    assert row['fulfillment_doc_type'] == 'customer_invoice'
    assert row['fulfillment_doc_id'] == 888
    assert row['credit_invoice_id'] == 888


def test_fulfillment_ap_offset_records_offset_reference(ds):
    contract_id = _ready_contract(ds, settlement_method='ap_offset')
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    service = RebateSettlementService(ds, fulfillment_service=RebateFulfillmentService({
        'ap_offset': lambda row: 3001,
    }))
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])

    row = service.post(settlement['id'])['settlement']
    assert row['settlement_method'] == 'ap_offset'
    assert row['fulfillment_doc_type'] == 'ap_offset'
    assert row['fulfillment_doc_id'] == 3001
    assert row['credit_invoice_id'] is None


def test_fulfillment_supplier_direction_uses_payable_reference():
    service = RebateFulfillmentService({
        'credit_note': lambda row: 7001,
    })
    result = service.issue({'id': 1, 'settlement_method': 'credit_note'},
                           direction='supplier')
    assert result['doc_type'] == 'supplier_invoice'
    assert result['doc_id'] == 7001


def test_fulfillment_supplier_credit_memo_creates_payable_document(ds):
    from meta.services.rebate_fulfillment import build_default_fulfillment

    _seed_supplier_master(ds)
    contract_id = _ready_contract(ds, direction='supplier', partner_id=2001)
    _seed_vendor_invoice(ds, 'PZ-1', '2026-01-10', 1000)
    service = RebateSettlementService(
        ds, fulfillment_service=build_default_fulfillment(ds))
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])

    result = service.post(settlement['id'])
    row = result['settlement']
    assert result['credit_error'] is None
    assert row['status'] == 'closed'
    assert row['fulfillment_doc_type'] == 'supplier_invoice'
    assert row['credit_invoice_id'] is None

    memo = ds.find_by_id('vendor_invoices', row['fulfillment_doc_id'])
    assert memo['document_category'] == 'credit_memo'
    assert memo['direction'] == -1
    assert memo['status'] == 'draft'
    assert memo['supplier_account_id'] == 2001
    assert memo['supplier_party_id'] == 3001
    assert _d(memo['net_amount']) == -_line_total(ds, settlement['id'])

    lines = ds.find('vendor_invoice_lines', {'invoice_id': memo['id']})
    assert len(lines) == 1
    assert _d(memo['net_amount']) == sum(_d(l['net_amount']) for l in lines)
    assert _d(memo['gross_amount']) == sum(_d(l['gross_amount']) for l in lines)


def test_supplier_credit_memo_issuer_is_idempotent(ds):
    from meta.services.rebate_fulfillment import SupplierCreditMemoIssuer

    _seed_supplier_master(ds)
    contract_id = _ready_contract(ds, direction='supplier', partner_id=2001)
    _seed_vendor_invoice(ds, 'PZ-1', '2026-01-10', 1000)
    service = RebateSettlementService(ds)
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])
    settlement = service.get_settlement(settlement['id'])

    issuer = SupplierCreditMemoIssuer(ds)
    first = issuer(settlement)
    second = issuer(settlement)
    assert first == second
    rows = ds.find('vendor_invoices', {
        'invoice_no': 'VCM-RB-{0}'.format(settlement['id'])})
    assert len(rows) == 1


def test_fulfillment_missing_adapter_keeps_posted_and_retry(ds):
    contract_id = _ready_contract(ds, settlement_method='cash')
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    fulfillment = RebateFulfillmentService()
    service = RebateSettlementService(ds, fulfillment_service=fulfillment)
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])

    first = service.post(settlement['id'])
    assert first['credit_error']['code'] == 'CREDIT_ISSUE_FAILED'
    assert first['settlement']['status'] == 'posted'
    assert first['settlement']['fulfillment_doc_id'] is None

    fulfillment.register('cash', lambda row: 5001)
    retry = service.post(settlement['id'])
    assert retry['credit_error'] is None
    assert retry['settlement']['status'] == 'closed'
    assert retry['settlement']['fulfillment_doc_type'] == 'payment'
    assert retry['settlement']['fulfillment_doc_id'] == 5001


def test_fulfillment_direction_matrix_validation():
    service = RebateFulfillmentService()
    assert service.resolve_doc_type('customer', 'credit_note') == 'customer_invoice'
    assert service.resolve_doc_type('supplier', 'ap_offset') == 'ap_offset'
    with pytest.raises(RebateFulfillmentError) as error:
        service.resolve_doc_type('customer', 'barter')
    assert error.value.code == 'FULFILLMENT_METHOD_INVALID'
    with pytest.raises(RebateFulfillmentError) as error:
        service.resolve_doc_type('unknown', 'cash')
    assert error.value.code == 'FULFILLMENT_DIRECTION_INVALID'


def test_default_credit_issuer_rejects_supplier_direction():
    from meta.services.rebate_fulfillment import CustomerCreditNoteIssuer

    class _StubDS:
        def find_by_id(self, table, key):
            return {'direction': 'supplier'}

    with pytest.raises(RebateFulfillmentError) as error:
        CustomerCreditNoteIssuer(_StubDS())({'id': 1, 'contract_id': 1})
    assert error.value.code == 'FULFILLMENT_ADAPTER_MISSING'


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

    result = run_service.run_batch('2026-01-31', actor='tester')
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


# ------------------------------------------------------------------ 含税口径 F-5
def test_tax_inclusive_contract_splits_net_tax_gross(ds, service):
    contract_id = _ready_contract(ds, tax_inclusive=1)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000,
                  tax_rate_percent=13, tax_amount=130)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(settlement['id'])

    # 业务量基数含税 1130（标准费率 1%）→ 应得 11.3；净额 10，税额 1.3。
    assert _d(row['gross_amount']) == Decimal('11.3')
    assert _d(row['net_amount']) == Decimal('10')
    assert _d(row['tax_amount']) == Decimal('1.3')

    line = ds.find('rebate_settlement_line',
                   {'settlement_id': settlement['id']})[0]
    assert _d(line['amount']) == Decimal('10')
    assert _d(line['tax_amount']) == Decimal('1.3')
    assert line['tax_rate_percent'] in (13, '13')
    assert line['tax_source'] == 'invoice_line'


def test_tax_exclusive_contract_tax_is_added_on_top(ds, service):
    contract_id = _ready_contract(ds, tax_inclusive=0)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000,
                  tax_rate_percent=13, tax_amount=130)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(settlement['id'])

    # 业务量基数不含税 1000 → 应得 10；税额 1.3 仅供贷项价税分离。
    assert _d(row['gross_amount']) == Decimal('10')
    assert _d(row['net_amount']) == Decimal('10')
    assert _d(row['tax_amount']) == Decimal('1.3')


def test_contract_default_tax_rate_fallback(service):
    """明细行无税率（如收货事实）时回退合同默认税码与税率。"""
    defaults = {'tax_code_id': 5, 'rate_percent': Decimal('9')}
    detail = {'tax_code_id': 1, 'tax_rate_percent': None}

    assert service._detail_tax_rate(detail, defaults) == Decimal('9')
    assert service._detail_tax_source(detail, defaults) == 'contract'


def test_tax_split_residual_lands_on_last_line(ds, service):
    contract_id = _ready_contract(ds, tax_inclusive=0)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000, tax_rate_percent=13,
                  item_id=1)
    _seed_invoice(ds, 'INV-2', '2026-01-10', 1000, tax_rate_percent=13,
                  item_id=2)

    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    row = service.calculate(settlement['id'])

    lines = ds.find('rebate_settlement_line',
                    {'settlement_id': settlement['id']})
    assert len(lines) == 2
    assert _d(row['tax_amount']) == sum(_d(l['tax_amount']) for l in lines)


# ------------------------------------------------------------------ 唯一性红线
def test_final_settlement_only_settles_once(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    RebateAccrualService(ds).accrue(contract_id, as_of='2026-01-20')

    first = service.create_settlement(
        contract_id, 'final', '2026-01-01', '2026-01-31')
    service.calculate(first['id'])
    service.post(first['id'])

    with pytest.raises(RebateSettlementError) as error:
        service.create_settlement(
            contract_id, 'final', '2026-02-01', '2026-02-28')
    assert error.value.code == 'FINAL_ALREADY_SETTLED'


def test_final_settlement_blocks_partial_posting(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    RebateAccrualService(ds).accrue(contract_id, as_of='2026-01-20')

    final = service.create_settlement(
        contract_id, 'final', '2026-01-01', '2026-01-31')
    service.calculate(final['id'])
    service.post(final['id'])

    partial = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(partial['id'])
    with pytest.raises(RebateSettlementError) as error:
        service.post(partial['id'])
    assert error.value.code == 'FINAL_ALREADY_SETTLED'


def test_delta_settlement_single_post_per_reference(ds, service):
    contract_id = _ready_contract(ds)
    _seed_invoice(ds, 'INV-1', '2026-01-10', 1000)
    RebateAccrualService(ds).accrue(contract_id, as_of='2026-01-20')

    base = service.create_settlement(
        contract_id, 'final', '2026-01-01', '2026-01-31')
    service.calculate(base['id'])
    service.post(base['id'])

    delta = service.create_settlement(
        contract_id, 'delta', reference_settlement_id=base['id'])
    service.calculate(delta['id'])
    service.post(delta['id'])
    assert service.get_settlement(delta['id'])['status'] in ('posted', 'closed')

    with pytest.raises(RebateSettlementError) as error:
        service.create_settlement(
            contract_id, 'delta', reference_settlement_id=base['id'])
    assert error.value.code == 'DELTA_ALREADY_SETTLED'


# ------------------------------------------------------------------ 借项方向
def test_supplier_debit_memo_for_negative_net_settlement(ds):
    from meta.services.rebate_fulfillment import SupplierCreditMemoIssuer

    _seed_supplier_master(ds)
    ds.insert('type_definitions', {
        'code': 'VENDOR_DEBIT_MEMO',
        'name': '采购借项凭证',
        'scope_bo': 'vendor_invoice',
        'level': 'header',
        'document_category': 'debit_memo',
        'direction': 1,
        'status': 'active',
    })
    contract_id = _ready_contract(ds, direction='supplier', partner_id=2001)
    _seed_vendor_invoice(ds, 'PZ-1', '2026-01-10', 1000)
    service = RebateSettlementService(ds)
    settlement = service.create_settlement(
        contract_id, 'partial', '2026-01-01', '2026-01-31')
    service.calculate(settlement['id'])
    settlement = service.get_settlement(settlement['id'])
    settlement['net_amount'] = -_d(settlement['net_amount'])

    doc_id = SupplierCreditMemoIssuer(ds)(settlement)
    memo = ds.find_by_id('vendor_invoices', doc_id)
    assert memo['document_category'] == 'debit_memo'
    assert memo['direction'] == 1
    assert _d(memo['net_amount']) > 0
    assert _d(memo['net_amount']) == _line_total(ds, settlement['id'])


def test_customer_issuer_uses_debit_memo_for_negative_net(monkeypatch):
    from meta.services.customer_invoice_service import CustomerInvoiceService
    from meta.services.rebate_fulfillment import CustomerCreditNoteIssuer

    calls = {}

    def _fake_debit(self, payload):
        calls['debit'] = payload
        return {'id': 9001}

    def _fake_credit(self, payload):
        calls['credit'] = payload
        return {'id': 9002}

    monkeypatch.setattr(CustomerInvoiceService, 'create_debit_memo', _fake_debit)
    monkeypatch.setattr(
        CustomerInvoiceService, 'create_credit_on_account', _fake_credit)

    class _StubDS:
        def find_by_id(self, table, key):
            if table == 'rebate_contract':
                return {'direction': 'customer', 'partner_id': 10,
                        'org_id': 1, 'currency': 'CNY', 'tax_code_id': 5}
            if table == 'items':
                return {'base_uom': 7}
            return None

        def find(self, table, filters):
            if table == 'rebate_settlement_line':
                return [{'line_no': 1, 'item_id': 1, 'tax_code_id': 5,
                         'volume_qty': 1, 'amount': 100,
                         'tax_rate_percent': 13}]
            if table == 'currencies':
                return [{'id': 1, 'code': 'CNY'}]
            return []

    settlement = {
        'id': 1, 'code': 'RB-1', 'contract_id': 10,
        'net_amount': -100, 'currency': 'CNY', 'period_to': '2026-01-31',
    }
    result = CustomerCreditNoteIssuer(_StubDS())(settlement)
    assert result == 9001
    assert 'credit' not in calls
    assert calls['debit']['lines'][0]['unit_price'] == '100.000000'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield