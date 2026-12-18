# -*- coding: utf-8 -*-
"""P0-5 外部用工结算闭环测试（timesheet → invoice）。

覆盖（spec-hcm §3.4 / §5.5 / §15.1 / SS11）：
- 工时审批：行完整性、期间归属、周上限；total_hours 派生聚合；
- 结算单生成：仅 approved 工时、供应商/合同一致、发票号唯一；
- 金额对账：费率卡期望金额 vs 供应商账单，variance 必挂原因码；
- 结算单审批：matched / variance → approved；unmatched 拒绝；
- 幂等、事件与审计落库。

种子 DML 集中于 ``meta/tests/factories/external_worker_settlement_fixture.py``。
"""

import json
import unittest

from meta.core.event_outbox import OUTBOX_DDL
from meta.services import external_worker_settlement_service as svc
from meta.tests.shared.db_schema import create_audit_logs
from meta.tests.factories.external_worker_settlement_fixture import (
    clear_timesheet_lines,
    seed_engagement,
    seed_invoice,
    seed_rate_card_line,
    seed_timesheet,
    seed_timesheet_line,
    seed_time_entry,
    seed_work_order,
    set_timesheet_period,
    set_timesheet_status,
    set_work_order_cap,
    set_work_order_rate_card,
)
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path
import pytest

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

class _DS:
    """最小数据源适配器（sqlite3 内存库）。"""

    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, list(params or ()))
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        cursor = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cursor


class ExternalWorkerSettlementTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        self.conn.executescript(
            """
            CREATE TABLE engagements (
                id INTEGER PRIMARY KEY,
                supplier_party_id INTEGER NOT NULL,
                engagement_type VARCHAR(16) NOT NULL DEFAULT 'staff_aug',
                title VARCHAR(200),
                start_date DATETIME NOT NULL,
                status VARCHAR(16) NOT NULL DEFAULT 'active',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE external_work_orders (
                id INTEGER PRIMARY KEY,
                engagement_id INTEGER NOT NULL,
                work_order_no VARCHAR(64) NOT NULL,
                external_worker_id INTEGER NOT NULL,
                start_date DATETIME NOT NULL,
                rate_card_id INTEGER,
                max_hours_per_week REAL,
                status VARCHAR(16) NOT NULL DEFAULT 'open',
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE timesheets (
                id INTEGER PRIMARY KEY,
                timesheet_no VARCHAR(64) NOT NULL,
                external_work_order_id INTEGER NOT NULL,
                period_start DATETIME NOT NULL,
                period_end DATETIME NOT NULL,
                status VARCHAR(16) NOT NULL DEFAULT 'draft',
                total_hours REAL,
                created_at DATETIME,
                updated_at DATETIME,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE timesheet_lines (
                id INTEGER PRIMARY KEY,
                timesheet_id INTEGER NOT NULL,
                work_date DATETIME NOT NULL,
                hours REAL NOT NULL DEFAULT 0,
                ot_hours REAL DEFAULT 0,
                labor_type VARCHAR(20),
                time_entry_id INTEGER,
                task_desc TEXT,
                approver_id INTEGER,
                created_at DATETIME,
                updated_at DATETIME,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE time_entries (
                id INTEGER PRIMARY KEY,
                work_date DATETIME NOT NULL,
                minutes INTEGER NOT NULL,
                labor_type VARCHAR(20),
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE rate_card_lines (
                id INTEGER PRIMARY KEY,
                rate_card_id INTEGER NOT NULL,
                job_role VARCHAR(128) NOT NULL,
                rate_unit VARCHAR(16) NOT NULL DEFAULT 'hour',
                rate_amount REAL NOT NULL,
                ot_multiplier REAL DEFAULT 1,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE external_worker_invoices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                invoice_no VARCHAR(64) NOT NULL,
                supplier_party_id INTEGER NOT NULL,
                engagement_id INTEGER,
                period_start DATETIME NOT NULL,
                period_end DATETIME NOT NULL,
                amount REAL NOT NULL,
                tax_amount REAL DEFAULT 0,
                currency_code VARCHAR(3) NOT NULL,
                match_status VARCHAR(16) NOT NULL DEFAULT 'unmatched',
                variance_reason_code VARCHAR(32),
                payment_status VARCHAR(16) NOT NULL DEFAULT 'pending',
                source_timesheet_ids TEXT,
                created_at DATETIME,
                updated_at DATETIME,
                tenant_id INTEGER NOT NULL DEFAULT 1
            );
            """
        )
        create_audit_logs(self.conn)
        self.conn.executescript(OUTBOX_DDL)
        self.ds = _DS(self.conn)
        seed_engagement(self.conn)
        seed_work_order(self.conn)
        seed_timesheet(self.conn)
        seed_timesheet_line(self.conn)

    def tearDown(self):
        self.conn.close()

    def _approve(self, timesheet_id=141, **kwargs):
        kwargs.setdefault('data_source', self.ds)
        kwargs.setdefault('actor', 901)
        return svc.approve_timesheet(timesheet_id, **kwargs)

    def _create_invoice(self, **kwargs):
        kwargs.setdefault('data_source', self.ds)
        kwargs.setdefault('actor', 901)
        kwargs.setdefault('invoice_no', 'INV-0001')
        kwargs.setdefault('supplier_party_id', 501)
        kwargs.setdefault('period_start', '2026-01-05')
        kwargs.setdefault('period_end', '2026-01-11')
        kwargs.setdefault('currency_code', 'CNY')
        kwargs.setdefault('timesheet_ids', [141])
        return svc.create_external_invoice(**kwargs)

    def _approve_invoice(self, invoice_id=181, **kwargs):
        kwargs.setdefault('data_source', self.ds)
        kwargs.setdefault('actor', 901)
        return svc.approve_external_invoice(invoice_id, **kwargs)

    def _count(self, table):
        return self.conn.execute(
            'SELECT COUNT(*) FROM %s' % table).fetchone()[0]

    def _add_line(self, line_id, work_date, hours, ot_hours=0):
        seed_timesheet_line(self.conn, line_id=line_id,
                            work_date=work_date, hours=hours,
                            ot_hours=ot_hours)

    # ── 工时审批 ────────────────────────────────────────────────────────
    def test_approve_timesheet_aggregates_and_audits(self):
        self._add_line(152, '2026-01-06', 4, ot_hours=2)

        result = self._approve(timesheet_id=141)

        self.assertTrue(result['approved'])
        self.assertEqual(result['total_hours'], 14.0)
        timesheet = self.ds.query('SELECT * FROM timesheets WHERE id = 141')[0]
        self.assertEqual(timesheet['status'], 'approved')
        self.assertEqual(timesheet['total_hours'], 14.0)
        lines = self.ds.query(
            'SELECT * FROM timesheet_lines WHERE timesheet_id = 141')
        self.assertTrue(all(line['approver_id'] == 901 for line in lines))

        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action = 'APPROVE_TIMESHEET'")
        self.assertEqual(len(audit), 1)
        events = self.ds.query('SELECT * FROM event_outbox')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['event_name'],
                         'external_worker.timesheet_approved')

    def test_approve_timesheet_is_idempotent(self):
        first = self._approve()
        second = self._approve()
        self.assertTrue(first['approved'])
        self.assertFalse(second['approved'])
        self.assertTrue(second['reused'])
        self.assertEqual(self._count('audit_logs'), 1)
        self.assertEqual(len(self.ds.query('SELECT * FROM event_outbox')), 1)

    def test_approve_timesheet_rejects_draft(self):
        set_timesheet_status(self.conn, status='draft')
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code,
                         'WORKER_TIMESHEET_STATUS_INVALID')

    def test_approve_timesheet_rejects_invoiced(self):
        set_timesheet_status(self.conn, status='invoiced')
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code,
                         'WORKER_TIMESHEET_STATUS_INVALID')

    def test_approve_timesheet_requires_lines(self):
        clear_timesheet_lines(self.conn)
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code, 'WORKER_TIMESHEET_LINES_EMPTY')

    def test_approve_timesheet_rejects_negative_hours(self):
        seed_timesheet_line(self.conn, line_id=152, hours=-1)
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code, 'WORKER_TIMESHEET_LINE_INVALID')

    def test_approve_timesheet_rejects_date_out_of_period(self):
        seed_timesheet_line(self.conn, line_id=152, work_date='2026-02-01')
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code,
                         'WORKER_TIMESHEET_DATE_OUT_OF_PERIOD')

    def test_approve_timesheet_enforces_weekly_cap(self):
        set_work_order_cap(self.conn, max_hours_per_week=40)
        self._add_line(152, '2026-01-06', 35)
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code,
                         'WORKER_TIMESHEET_WEEKLY_CAP_EXCEEDED')

    def test_approve_timesheet_allows_under_cap(self):
        set_work_order_cap(self.conn, max_hours_per_week=40)
        self._add_line(152, '2026-01-06', 31)
        result = self._approve()
        self.assertTrue(result['approved'])
        self.assertEqual(result['total_hours'], 39.0)

    # ── 验收 40：混编桥 time_entry 恒等 ──────────────────────────────────
    def _bridge_line(self, entry_id=301, hours=8, labor_type='work'):
        clear_timesheet_lines(self.conn)
        seed_timesheet_line(self.conn, line_id=151, hours=hours,
                            labor_type=labor_type, time_entry_id=entry_id)

    def test_approve_timesheet_bridge_passes_when_time_entry_matches(self):
        seed_time_entry(self.conn)
        self._bridge_line()

        result = self._approve()

        self.assertTrue(result['approved'])
        self.assertEqual(result['total_hours'], 8.0)

    def test_approve_timesheet_bridge_rejects_hours_mismatch(self):
        seed_time_entry(self.conn, minutes=240)
        self._bridge_line(hours=8)

        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code,
                         'WORKER_TIMESHEET_TIME_ENTRY_MISMATCH')

    def test_approve_timesheet_bridge_rejects_missing_time_entry(self):
        self._bridge_line(entry_id=999)

        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertEqual(ctx.exception.code,
                         'WORKER_TIMESHEET_TIME_ENTRY_MISSING')

    def test_approve_timesheet_bridge_rejects_labor_type_mismatch(self):
        seed_time_entry(self.conn, labor_type='travel')
        self._bridge_line(labor_type='work')

        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve()
        self.assertIn('工时类型', ctx.exception.message)

    def test_approve_timesheet_bridge_does_not_backfill_labor_type(self):
        seed_time_entry(self.conn, labor_type='travel')
        self._bridge_line(labor_type=None)

        self._approve()

        line = self.ds.query(
            'SELECT labor_type FROM timesheet_lines WHERE id = 151')[0]
        self.assertIsNone(line['labor_type'])

    # ── 结算单生成 ──────────────────────────────────────────────────────
    def _approved_two_timesheets(self):
        seed_timesheet(self.conn, timesheet_id=142, timesheet_no='TS-0002')
        seed_timesheet_line(self.conn, line_id=152, timesheet_id=142,
                            work_date='2026-01-06', hours=4, ot_hours=2)
        set_timesheet_status(self.conn, timesheet_id=141, status='approved')
        set_timesheet_status(self.conn, timesheet_id=142, status='approved')

    def test_create_invoice_matched_from_rate_card(self):
        set_work_order_rate_card(self.conn)
        seed_rate_card_line(self.conn)
        self._approved_two_timesheets()

        result = self._create_invoice(
            amount=1500, timesheet_ids=[141, 142])

        self.assertEqual(result['match_status'], 'matched')
        self.assertEqual(result['expected_amount'], 1500.0)
        invoice = self.ds.query(
            'SELECT * FROM external_worker_invoices WHERE id = ?',
            [result['invoice_id']])[0]
        self.assertEqual(invoice['invoice_no'], 'INV-0001')
        self.assertEqual(json.loads(invoice['source_timesheet_ids']),
                         [141, 142])
        statuses = [row['status'] for row in self.ds.query(
            'SELECT status FROM timesheets ORDER BY id')]
        self.assertEqual(statuses, ['invoiced', 'invoiced'])

    def test_create_invoice_without_rate_is_unmatched(self):
        self._approved_two_timesheets()
        result = self._create_invoice(amount=1500, timesheet_ids=[141, 142])
        self.assertEqual(result['match_status'], 'unmatched')
        self.assertIsNone(result['expected_amount'])

    def test_create_invoice_requires_approved_timesheet(self):
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._create_invoice(amount=100)
        self.assertEqual(ctx.exception.code,
                         'WORKER_INVOICE_TIMESHEET_NOT_APPROVED')

    def test_create_invoice_variance_requires_reason(self):
        set_work_order_rate_card(self.conn)
        seed_rate_card_line(self.conn)
        set_timesheet_status(self.conn, status='approved')
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._create_invoice(amount=900, timesheet_ids=[141])
        self.assertEqual(ctx.exception.code,
                         'WORKER_INVOICE_VARIANCE_REASON_REQUIRED')

    def test_create_invoice_variance_with_reason(self):
        set_work_order_rate_card(self.conn)
        seed_rate_card_line(self.conn)
        set_timesheet_status(self.conn, status='approved')
        result = self._create_invoice(amount=900, timesheet_ids=[141],
                                      variance_reason_code='RATE_DIFF')
        self.assertEqual(result['match_status'], 'variance')
        invoice = self.ds.query(
            'SELECT * FROM external_worker_invoices WHERE id = ?',
            [result['invoice_id']])[0]
        self.assertEqual(invoice['variance_reason_code'], 'RATE_DIFF')

    def test_create_invoice_rejects_supplier_mismatch(self):
        set_timesheet_status(self.conn, status='approved')
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._create_invoice(amount=800, timesheet_ids=[141],
                                 supplier_party_id=999)
        self.assertEqual(ctx.exception.code,
                         'WORKER_INVOICE_SUPPLIER_MISMATCH')

    def test_create_invoice_rejects_duplicate_invoice_no(self):
        seed_timesheet(self.conn, timesheet_id=142, timesheet_no='TS-0002')
        seed_timesheet_line(self.conn, line_id=152, timesheet_id=142,
                            work_date='2026-01-06', hours=4)
        set_timesheet_status(self.conn, timesheet_id=141, status='approved')
        set_timesheet_status(self.conn, timesheet_id=142, status='approved')
        self._create_invoice(amount=800, timesheet_ids=[141])

        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._create_invoice(amount=400, timesheet_ids=[142])
        self.assertEqual(ctx.exception.code,
                         'WORKER_INVOICE_NO_DUPLICATED')

    def test_create_invoice_rejects_empty_timesheets(self):
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._create_invoice(amount=100, timesheet_ids=[])
        self.assertEqual(ctx.exception.code,
                         'WORKER_INVOICE_TIMESHEETS_REQUIRED')

    # ── 结算单审批 ──────────────────────────────────────────────────────
    def test_approve_invoice_matched(self):
        seed_invoice(self.conn)
        result = self._approve_invoice()
        self.assertTrue(result['approved'])
        invoice = self.ds.query(
            'SELECT * FROM external_worker_invoices WHERE id = 181')[0]
        self.assertEqual(invoice['match_status'], 'approved')
        audit = self.ds.query(
            "SELECT * FROM audit_logs WHERE action = 'APPROVE_EXTERNAL_INVOICE'")
        self.assertEqual(len(audit), 1)
        events = self.ds.query('SELECT * FROM event_outbox')
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['event_name'],
                         'external_worker.invoice_approved')

    def test_approve_invoice_is_idempotent(self):
        seed_invoice(self.conn)
        first = self._approve_invoice()
        second = self._approve_invoice()
        self.assertTrue(first['approved'])
        self.assertFalse(second['approved'])
        self.assertTrue(second['reused'])
        self.assertEqual(self._count('audit_logs'), 1)

    def test_approve_invoice_rejects_unmatched(self):
        seed_invoice(self.conn, match_status='unmatched')
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve_invoice()
        self.assertEqual(ctx.exception.code, 'WORKER_INVOICE_NOT_MATCHED')

    def test_approve_invoice_rejects_variance_without_reason(self):
        seed_invoice(self.conn, match_status='variance',
                     variance_reason_code=None)
        with self.assertRaises(svc.ExternalWorkerSettlementError) as ctx:
            self._approve_invoice()
        self.assertEqual(ctx.exception.code,
                         'WORKER_INVOICE_VARIANCE_REASON_REQUIRED')

    def test_approve_invoice_allows_variance_with_reason(self):
        seed_invoice(self.conn, match_status='variance',
                     variance_reason_code='RATE_DIFF')
        result = self._approve_invoice()
        self.assertTrue(result['approved'])


if __name__ == '__main__':
    unittest.main()

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
