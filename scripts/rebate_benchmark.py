# -*- coding: utf-8 -*-
"""[W4 2026-12-02] 返利性能压测（RB-27 / T-13）

验收口径：
  - 10 万行事实：单合同聚合 P95 ≤ 5s。
  - ≥ 1,000 合同/小时：批量聚合 1,000 份合同的总耗时 ≤ 3,600s。
  - 聚合查询命中事实表索引（不出现全表扫描 SCAN）。

用法（在 excel-to-diagram 目录执行）：
    python scripts/rebate_benchmark.py
    python scripts/rebate_benchmark.py --rows 100000 --contracts 1000

退出码 0 = 全部达标；1 = 有指标未达标。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.services.rebate_volume_service import RebateVolumeService  # noqa: E402
from meta.tests.performance.performance_base import PerformanceTimer  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402

TABLES = [
    'rebate_contract_type',
    'rebate_contract',
    'rebate_eligibility',
    'rebate_condition',
    'customer_invoices',
    'customer_invoice_lines',
    'rebate_settlement',
    'currencies',
    'items',
]

INVOICE_INSERT = (
    'INSERT INTO customer_invoices (id, invoice_no, document_type_id,'
    ' direction, invoice_date, status, customer_account_id, currency_id,'
    ' exchange_rate, org_id, sales_org_id)'
    ' VALUES (?, ?, 1, 1, ?, ?, 1001, 1, 1, 1, 10)')

LINE_INSERT = (
    'INSERT INTO customer_invoice_lines (invoice_id, line_no, line_type_id,'
    ' source_doc_type, description, uom_id, qty, unit_price, net_amount,'
    ' tax_code_id, tax_rate_percent, item_id)'
    ' VALUES (?, ?, 1, ?, ?, 1, ?, ?, ?, 1, 0, ?)')


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.row_factory = sqlite3.Row
    create_tables(conn, TABLES, with_indexes=True)
    return conn


def seed_contract(ds: MemDataSource, code: str, status: str = 'released') -> int:
    type_id = ds.insert('rebate_contract_type', {
        'code': 'TYPE_' + code,
        'name': '性能返利类型',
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
    contract_id = ds.insert('rebate_contract', {
        'code': code,
        'contract_type_id': type_id,
        'direction': 'customer',
        'name': '性能返利合同',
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
        'status': status,
        'version': 1,
    })
    ds.insert('rebate_eligibility', {
        'contract_id': contract_id,
        'seq': 1,
        'match_level': 'all',
        'include_exclude': 'include',
        'amount_basis': 'net_value',
        'priority': 100,
        'status': 'active',
    })
    return contract_id


def seed_facts(conn: sqlite3.Connection, invoice_count: int,
               lines_per_invoice: int) -> int:
    invoices = []
    lines = []
    for index in range(1, invoice_count + 1):
        invoices.append((
            index, 'INV-{0:07d}'.format(index), '2026-01-10', 'posted'))
        base = (index - 1) * lines_per_invoice
        for offset in range(1, lines_per_invoice + 1):
            lines.append((
                index, offset, 'manual', '性能数据',
                1, 100, 100, (base + offset) % 10 + 1))
    conn.executemany(INVOICE_INSERT, invoices)
    conn.executemany(LINE_INSERT, lines)
    return len(lines)


def check_index(conn: sqlite3.Connection) -> tuple[bool, str]:
    rows = conn.execute(
        'EXPLAIN QUERY PLAN'
        ' SELECT l.id FROM customer_invoice_lines l'
        ' JOIN customer_invoices i ON i.id = l.invoice_id'
        ' WHERE i.status = ? AND i.invoice_date >= ? AND i.invoice_date <= ?',
        ('posted', '2026-01-01', '2026-01-31')).fetchall()
    detail = ' | '.join(str(row['detail']) for row in rows)
    upper = detail.upper()
    uses_index = 'USING INDEX' in upper or 'USING COVERING INDEX' in upper
    header_searched = 'SEARCH I' in upper and 'SCAN CUSTOMER_INVOICES' not in upper
    passed = uses_index and header_searched
    return passed, detail


def main() -> int:
    parser = argparse.ArgumentParser(description='返利业务量聚合压测')
    parser.add_argument('--rows', type=int, default=100000,
                        help='单合同压测事实行数（默认 100000）')
    parser.add_argument('--iterations', type=int, default=5,
                        help='P95 采样次数（默认 5）')
    parser.add_argument('--contracts', type=int, default=1000,
                        help='吞吐压测合同数（默认 1000）')
    parser.add_argument('--contract-rows', type=int, default=10000,
                        help='吞吐压测事实总行数（默认 10000）')
    parser.add_argument('--p95-limit-ms', type=float, default=5000,
                        help='单次聚合 P95 上限（毫秒，默认 5000）')
    args = parser.parse_args()

    failures = []

    # ---- 场景一：单合同 10 万行聚合 P95 ----
    conn = connect()
    try:
        ds = MemDataSource(conn)
        contract_id = seed_contract(ds, 'PERF-100K')
        fact_count = seed_facts(
            conn, invoice_count=max(1, args.rows // 100), lines_per_invoice=100)
        service = RebateVolumeService(ds)
        timer = PerformanceTimer('rebate_aggregate')
        service.aggregate(contract_id, '2026-01-01', '2026-01-31')  # warmup
        for _ in range(args.iterations):
            timer.start()
            result = service.aggregate(contract_id, '2026-01-01', '2026-01-31')
            timer.stop()
        metric = timer.get_metric()
        print('[P95] rows={0} fact_count={1} P95={2:.1f}ms mean={3:.1f}ms'
              .format(fact_count, result['fact_count'],
                      metric.percentile_95, metric.value))
        if result['fact_count'] != fact_count:
            failures.append('事实行数不符：{0} != {1}'
                            .format(result['fact_count'], fact_count))
        if metric.percentile_95 > args.p95_limit_ms:
            failures.append('P95 {0:.1f}ms > {1:.0f}ms'
                            .format(metric.percentile_95, args.p95_limit_ms))

        index_ok, plan = check_index(conn)
        print('[INDEX] {0} :: {1}'.format('PASS' if index_ok else 'FAIL', plan))
        if not index_ok:
            failures.append('聚合查询未命中索引')
    finally:
        conn.close()

    # ---- 场景二：批量合同吞吐（合同/小时）----
    conn = connect()
    try:
        ds = MemDataSource(conn)
        codes = ['PERF-C{0:04d}'.format(i) for i in range(args.contracts)]
        contract_ids = [seed_contract(ds, code) for code in codes]
        per_invoice = max(1, args.contract_rows // max(1, args.contracts))
        seed_facts(conn, invoice_count=max(1, args.contract_rows // 100),
                   lines_per_invoice=100)
        service = RebateVolumeService(ds)
        started = time.perf_counter()
        for contract_id in contract_ids:
            service.aggregate(contract_id, '2026-01-01', '2026-01-31')
        elapsed = time.perf_counter() - started
        rate = len(contract_ids) / elapsed * 3600 if elapsed else float('inf')
        print('[THROUGHPUT] contracts={0} rows={1} elapsed={2:.2f}s '
              'rate={3:.0f}/hour'
              .format(len(contract_ids), args.contract_rows, elapsed, rate))
        if elapsed > 3600:
            failures.append('批量耗时 {0:.1f}s 超过 1 小时'.format(elapsed))
        if rate < 1000:
            failures.append('吞吐 {0:.0f} 合同/小时 < 1,000'.format(rate))
    finally:
        conn.close()

    if failures:
        print('[RESULT] FAIL')
        for failure in failures:
            print('  - ' + failure)
        return 1
    print('[RESULT] PASS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())