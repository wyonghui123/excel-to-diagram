# -*- coding: utf-8 -*-
"""RB-27 返利域性能压测（执行计划 §W4 / T-13）。

验收口径：
- 10 万条事实行单合同聚合 P95 ≤ 5s；
- 应计计提吞吐 ≥ 1,000 合同/小时（即单合同均摊 ≤ 3.6s）。

本目录已被 pytest.ini ``norecursedirs`` 排除，不进日常回归；手动执行：
    python d:\\filework\\test.py --file meta\\tests\\performance\\test_rebate_performance.py

压测库为内存 SQLite，并按 ``generated_schema.sql`` 建索引（``with_indexes``），
度量的是生产同构的热路径：事实行扫描 + 资格匹配 + 汇率/含税口径计算。
"""
import json
import sqlite3

import pytest

from meta.services.rebate_accrual_service import RebateAccrualService
from meta.services.rebate_volume_service import RebateVolumeService
from meta.tests.performance.performance_base import PerformanceTimer
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables

pytestmark = [pytest.mark.performance, pytest.mark.slow]

#: RB-27 预算
P95_BUDGET_MS = 5000
CONTRACTS_PER_HOUR = 1000
PER_CONTRACT_BUDGET_S = 3600.0 / CONTRACTS_PER_HOUR

#: 10 万事实行规模
INVOICE_COUNT = 100
LINES_PER_INVOICE = 1000
FACT_LINE_TOTAL = INVOICE_COUNT * LINES_PER_INVOICE

#: 吞吐场景规模
THROUGHPUT_CONTRACTS = 100
THROUGHPUT_INVOICES_PER_CONTRACT = 10
THROUGHPUT_LINES_PER_INVOICE = 2

TABLES = [
    'rebate_contract_type',
    'rebate_contract',
    'rebate_eligibility',
    'rebate_condition',
    'rebate_accrual',
    'rebate_accrual_calendars',
    'rebate_settlement',
    'rebate_volume_snapshot',
    'control_parameter_defs',
    'control_parameter_values',
    'key_schemas',
    'rate_types',
    'rate_records',
    'customer_invoices',
    'customer_invoice_lines',
    'currencies',
    'items',
]

@pytest.fixture
def ds():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.row_factory = sqlite3.Row
    create_tables(conn, TABLES, with_indexes=True)
    yield MemDataSource(conn)
    conn.close()


# ------------------------------------------------------------------ 种子
def _seed_type(ds, code='RB_PERF'):
    return ds.insert('rebate_contract_type', {
        'code': code,
        'name': '性能压测返利类型',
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


def _seed_contract(ds, type_id, code, partner_id=1001):
    return ds.insert('rebate_contract', {
        'code': code,
        'contract_type_id': type_id,
        'direction': 'customer',
        'name': code,
        'partner_id': partner_id,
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


def _seed_rate(ds):
    type_id = ds.insert('rate_types', {
        'code': 'RT_PERF',
        'name': '应计费率',
        'rate_class': 'discount_surcharge',
        'calc_type': 'percent',
        'rate_source': 'rate_record',
        'sign': '+',
    })
    record_id = ds.insert('rate_records', {
        'code': 'RR_PERF',
        'rate_table_id': 0,
        'key_schema_id': 0,
        'keys': '{}',
        'rate_type_id': type_id,
        'scale': json.dumps([{'from': 0, 'rate': 2}]),
        'scale_semantic': 'total',
    })
    return type_id, record_id


def _seed_condition(ds, contract_id, rate_type_id, rate_record_id):
    ds.insert('rebate_condition', {
        'contract_id': contract_id,
        'role': 'accrual',
        'rate_type_id': rate_type_id,
        'rate_record_id': rate_record_id,
        'status': 'active',
    })


def _seed_invoice(ds, no, invoice_date, customer_account_id=1001):
    return ds.insert('customer_invoices', {
        'invoice_no': no,
        'document_type_id': 1,
        'direction': 1,
        'invoice_date': invoice_date,
        'status': 'posted',
        'customer_account_id': customer_account_id,
        'currency_id': 1,
        'exchange_rate': 1,
        'org_id': 1,
        'sales_org_id': 10,
    })


def _bulk_lines(ds, invoice_ids, lines_per_invoice):
    """单事务写事实行；逐条自动提交会把压测变成提交开销测试。"""
    ds.begin_transaction()
    try:
        for invoice_id in invoice_ids:
            for line_no in range(1, lines_per_invoice + 1):
                ds.insert('customer_invoice_lines', {
                    'invoice_id': invoice_id,
                    'line_no': line_no,
                    'line_type_id': 1,
                    'source_doc_type': 'manual',
                    'item_id': (line_no % 100) + 1,
                    'description': 'perf',
                    'uom_id': 1,
                    'qty': 1,
                    'unit_price': 100,
                    'net_amount': 100,
                    'tax_code_id': 1,
                    'tax_rate_percent': 0,
                    'tax_amount': 0,
                })
        ds.commit()
    except Exception:
        ds.rollback()
        raise


# ------------------------------------------------------------------ 用例
def test_fact_indexes_present(ds):
    """索引存在性守卫：压测依赖发票状态/日期与行-发票关联索引。"""
    names = {row[0] for row in ds.conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'")}
    assert 'idx_customer_invoice_status_date' in names
    assert 'idx_customer_invoice_line_invoice' in names


def test_aggregate_100k_fact_lines_p95_within_5s(ds):
    type_id = _seed_type(ds)
    contract_id = _seed_contract(ds, type_id, 'RB-PERF-100K')
    _seed_eligibility(ds, contract_id)

    invoice_ids = [
        _seed_invoice(ds, 'INV-PERF-{0:04d}'.format(idx), '2026-06-15')
        for idx in range(INVOICE_COUNT)
    ]
    _bulk_lines(ds, invoice_ids, LINES_PER_INVOICE)

    service = RebateVolumeService(ds)
    for _ in range(2):  # 预热：SQLite 页缓存 / Python 分支
        service.aggregate(contract_id, '2026-01-01', '2026-12-31')

    timer = PerformanceTimer('aggregate_100k_fact_lines')
    result = None
    for _ in range(6):
        timer.start()
        result = service.aggregate(contract_id, '2026-01-01', '2026-12-31')
        timer.stop()

    metric = timer.get_metric()
    assert result['fact_count'] == FACT_LINE_TOTAL
    assert metric.percentile_95 <= P95_BUDGET_MS, (
        '10 万行聚合 P95 {0:.1f}ms 超过预算 {1}ms'.format(
            metric.percentile_95, P95_BUDGET_MS))


def test_accrual_throughput_at_least_1000_contracts_per_hour(ds):
    type_id = _seed_type(ds)
    rate_type_id, rate_record_id = _seed_rate(ds)

    contract_ids = []
    for idx in range(THROUGHPUT_CONTRACTS):
        contract_id = _seed_contract(
            ds, type_id, 'RB-PERF-T{0:04d}'.format(idx))
        _seed_eligibility(ds, contract_id)
        _seed_condition(ds, contract_id, rate_type_id, rate_record_id)
        contract_ids.append(contract_id)

    invoice_ids = [
        _seed_invoice(ds, 'INV-T-{0:05d}'.format(idx), '2026-03-15')
        for idx in range(THROUGHPUT_CONTRACTS * THROUGHPUT_INVOICES_PER_CONTRACT)
    ]
    _bulk_lines(ds, invoice_ids, THROUGHPUT_LINES_PER_INVOICE)

    service = RebateAccrualService(ds)
    service.accrue(contract_ids[0], '2026-03')  # 预热

    timer = PerformanceTimer('accrue_contracts')
    for contract_id in contract_ids:
        timer.start()
        result = service.accrue(contract_id, '2026-03')
        timer.stop()
        assert result.get('id'), '计提未落库: {0}'.format(result)

    metric = timer.get_metric()
    per_contract_s = metric.value / 1000.0
    throughput = CONTRACTS_PER_HOUR if per_contract_s <= 0 else 3600.0 / per_contract_s
    assert per_contract_s <= PER_CONTRACT_BUDGET_S, (
        '单合同均摊 {0:.3f}s 超过 {1:.1f}s（折算 {2:.0f} 合同/小时 < {3}）'.format(
            per_contract_s, PER_CONTRACT_BUDGET_S, throughput,
            CONTRACTS_PER_HOUR))