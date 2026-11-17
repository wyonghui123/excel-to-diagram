# -*- coding: utf-8 -*-
"""采购合同期次开票（Wave B / 阶段 12）验收。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §4.3

覆盖:
  · advance → VENDOR_PREPAYMENT / prepayment 类别；其余 → VENDOR_INVOICE / invoice
  · 比例期次金额 = ratio/100 × 行净额；数量期次金额 = planned_qty × unit_price
  · 幂等：期次已挂发票返回 ALREADY_INVOICED，不重复开票
  · 前置失败：合同非 active / 期次非 planned / 缺里程碑 / 类型缺失 / 缺供应商档案
  · dry_run 只算不落库
  · 落库回写 contract_line_id / contract_schedule_id 与期次 invoiced
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.purchase_contract_invoice_action import (
    PurchaseContractInvoiceGenerator,
)
from meta.tests.inventory_test_doubles import MemDS

_HEADER_DDL = """
CREATE TABLE vendor_invoices (
  id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_no TEXT,
  document_type_id INTEGER NOT NULL, document_category TEXT NOT NULL DEFAULT 'invoice',
  direction INTEGER NOT NULL DEFAULT 1, invoice_date TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft', match_status TEXT DEFAULT 'unmatched',
  match_pricing_mode TEXT DEFAULT 'po_price',
  supplier_account_id INTEGER NOT NULL, supplier_party_id INTEGER NOT NULL,
  currency_id INTEGER NOT NULL, exchange_rate REAL, exchange_rate_type TEXT,
  exchange_rate_date TEXT, payment_term_id INTEGER, purchase_org_id INTEGER,
  org_id INTEGER NOT NULL, contract_id INTEGER,
  net_amount REAL DEFAULT 0, tax_amount REAL DEFAULT 0, gross_amount REAL DEFAULT 0,
  rounding_diff REAL DEFAULT 0, created_at TEXT
)
"""

_LINE_DDL = """
CREATE TABLE vendor_invoice_lines (
  id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL,
  line_no INTEGER NOT NULL, contract_line_id INTEGER, contract_schedule_id INTEGER,
  item_id INTEGER, description TEXT, qty REAL NOT NULL DEFAULT 0, uom_id INTEGER,
  unit_price REAL NOT NULL DEFAULT 0, price_includes_tax INTEGER NOT NULL DEFAULT 0,
  tax_code_id INTEGER, tax_rate_percent REAL, net_amount REAL NOT NULL DEFAULT 0,
  tax_amount REAL NOT NULL DEFAULT 0, gross_amount REAL NOT NULL DEFAULT 0,
  match_status TEXT DEFAULT 'unmatched', created_at TEXT, updated_at TEXT
)
"""

_TRACKING_DDL = """
CREATE TABLE purchase_contracts (
  id INTEGER PRIMARY KEY, contract_no TEXT, status TEXT NOT NULL,
  supplier_party_id INTEGER, supplier_account_id INTEGER, currency_id INTEGER,
  exchange_rate REAL, exchange_rate_type TEXT, exchange_rate_date TEXT,
  payment_term_id INTEGER, purchase_org_id INTEGER, org_id INTEGER
);
CREATE TABLE purchase_contract_lines (
  id INTEGER PRIMARY KEY, contract_id INTEGER, item_id INTEGER, description TEXT,
  uom_id INTEGER, unit_price REAL, tax_code_id INTEGER, tax_rate_percent REAL,
  net_amount REAL, contract_amount REAL, contract_qty REAL, status TEXT
);
CREATE TABLE purchase_contract_schedules (
  id INTEGER PRIMARY KEY AUTOINCREMENT, contract_line_id INTEGER NOT NULL,
  period_from TEXT NOT NULL, period_to TEXT, planned_qty REAL,
  ratio_percent REAL, milestone_type TEXT,
  status TEXT NOT NULL DEFAULT 'planned', invoice_id INTEGER,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE type_definitions (
  id INTEGER PRIMARY KEY, scope_bo TEXT, level TEXT, code TEXT,
  document_category TEXT, status TEXT DEFAULT 'active'
);
CREATE TABLE currencies (id INTEGER PRIMARY KEY, decimal_places INTEGER);
CREATE TABLE tax_rates (
  id INTEGER PRIMARY KEY, tax_code_id INTEGER, rate_percent REAL,
  effective_from TEXT, effective_to TEXT
);
CREATE TABLE tax_codes (id INTEGER PRIMARY KEY, rounding TEXT);
CREATE TABLE vendor_accounts (id INTEGER PRIMARY KEY, relation_id INTEGER);
CREATE TABLE party_relations (
  id INTEGER PRIMARY KEY, role TEXT, party2_id INTEGER
)
"""


def _build(contract_status='active', schedule_status='planned',
           milestone='advance', ratio=None, planned_qty=None,
           unit_price=100.0, contract_qty=10.0, line_net_amount=None,
           tax_code_id=None, with_type=True, supplier_account_id=5):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(_HEADER_DDL)
    conn.execute(_LINE_DDL)
    conn.executescript(_TRACKING_DDL)
    conn.executemany(
        'INSERT INTO type_definitions (id, scope_bo, level, code, '
        'document_category, status) VALUES (?, ?, ?, ?, ?, ?)',
        [(1, 'vendor_invoice', 'header', 'VENDOR_INVOICE', 'invoice', 'active'),
         (2, 'vendor_invoice', 'header', 'VENDOR_PREPAYMENT', 'prepayment', 'active')])
    if not with_type:
        conn.execute("DELETE FROM type_definitions WHERE code = 'VENDOR_INVOICE'")
    conn.execute('INSERT INTO currencies (id, decimal_places) VALUES (1, 2)')
    conn.execute(
        "INSERT INTO tax_rates (id, tax_code_id, rate_percent, effective_from, "
        "effective_to) VALUES (1, 1, 13, '2020-01-01', NULL)")
    conn.execute("INSERT INTO tax_codes (id, rounding) VALUES (1, 'half_up')")
    conn.execute(
        'INSERT INTO purchase_contracts (id, contract_no, status, '
        'supplier_party_id, supplier_account_id, currency_id, exchange_rate, '
        'exchange_rate_type, exchange_rate_date, payment_term_id, '
        'purchase_org_id, org_id) VALUES (1, ?, ?, 9, ?, 1, 1.0, ?, ?, 2, 3, 3)',
        ['PC-001', contract_status, supplier_account_id, 'spot', '2026-01-01'])
    conn.execute(
        'INSERT INTO purchase_contract_lines (id, contract_id, item_id, '
        'description, uom_id, unit_price, tax_code_id, tax_rate_percent, '
        'net_amount, contract_amount, contract_qty, status) '
        'VALUES (11, 1, 101, ?, 1, ?, ?, ?, ?, ?, ?, ?)',
        ['设备', unit_price, tax_code_id,
         None if tax_code_id is None else 13.0,
         line_net_amount,
         None if line_net_amount is None else line_net_amount, contract_qty, 'open'])
    conn.execute(
        'INSERT INTO purchase_contract_schedules (id, contract_line_id, '
        'period_from, period_to, planned_qty, ratio_percent, milestone_type, '
        'status) VALUES (21, 11, ?, ?, ?, ?, ?, ?)',
        ['2026-03-01', '2026-03-31', planned_qty, ratio, milestone, schedule_status])
    return MemDS(conn)


def _generator(ds):
    return PurchaseContractInvoiceGenerator(
        ds, number_allocator=lambda _date, _type: 'VPI-202611-00001')


def _row(ds, sql, params=None):
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def test_advance_generates_prepayment_invoice():
    ds = _build(milestone='advance', ratio=30, line_net_amount=1000.0)

    result = _generator(ds).generate(21)

    assert result['success'] is True, result
    data = result['data']
    assert data['document_type_code'] == 'VENDOR_PREPAYMENT'
    assert data['document_category'] == 'prepayment'
    assert data['invoice_no'] == 'VPI-202611-00001'
    header = _row(ds, 'SELECT * FROM vendor_invoices WHERE id = ?',
                  [data['invoice_id']])
    assert header['document_type_id'] == 2
    assert header['document_category'] == 'prepayment'
    assert header['contract_id'] == 1
    assert header['supplier_account_id'] == 5
    assert header['status'] == 'draft'
    schedule = _row(ds, 'SELECT status, invoice_id FROM '
                        'purchase_contract_schedules WHERE id = 21')
    assert schedule['status'] == 'invoiced'
    assert schedule['invoice_id'] == data['invoice_id']


def test_milestone_quantity_amount_and_refs():
    ds = _build(milestone='milestone', planned_qty=5, unit_price=100.0,
                tax_code_id=1)

    result = _generator(ds).generate(21, invoice_date='2026-04-01')

    assert result['success'] is True, result
    data = result['data']
    assert data['document_type_code'] == 'VENDOR_INVOICE'
    assert data['document_category'] == 'invoice'
    line = _row(ds, 'SELECT * FROM vendor_invoice_lines WHERE invoice_id = ?',
                [data['invoice_id']])
    assert line['contract_line_id'] == 11
    assert line['contract_schedule_id'] == 21
    assert line['qty'] == pytest.approx(5.0)
    assert line['net_amount'] == pytest.approx(500.0)
    assert line['tax_amount'] == pytest.approx(65.0)
    assert line['gross_amount'] == pytest.approx(565.0)
    header = _row(ds, 'SELECT net_amount, tax_amount, gross_amount FROM '
                      'vendor_invoices WHERE id = ?', [data['invoice_id']])
    assert header['net_amount'] == pytest.approx(500.0)
    assert header['gross_amount'] == pytest.approx(565.0)


def test_ratio_amount_uses_line_net_amount():
    ds = _build(milestone='final', ratio=25, line_net_amount=800.0,
                unit_price=100.0)

    result = _generator(ds).generate(21)

    assert result['success'] is True, result
    line = _row(ds, 'SELECT qty, unit_price, net_amount FROM vendor_invoice_lines '
                    'WHERE invoice_id = ?', [result['data']['invoice_id']])
    assert line['net_amount'] == pytest.approx(200.0)
    assert line['qty'] == pytest.approx(2.0)
    assert line['unit_price'] == pytest.approx(100.0)


def test_idempotent_returns_existing_invoice():
    ds = _build(milestone='advance', ratio=30, line_net_amount=1000.0)
    generator = _generator(ds)
    first = generator.generate(21)
    assert first['success'] is True

    second = generator.generate(21)

    assert second['success'] is True
    assert second['code'] == 'ALREADY_INVOICED'
    assert second['data']['invoice_id'] == first['data']['invoice_id']
    count = _row(ds, 'SELECT COUNT(*) AS n FROM vendor_invoices')
    assert count['n'] == 1


def test_contract_not_active_rejected():
    ds = _build(contract_status='draft', milestone='advance', ratio=30,
                line_net_amount=1000.0)

    result = _generator(ds).generate(21)

    assert result['success'] is False
    assert result['code'] == 'CONTRACT_NOT_ACTIVE'
    assert _row(ds, 'SELECT COUNT(*) AS n FROM vendor_invoices')['n'] == 0


def test_schedule_not_planned_rejected():
    ds = _build(schedule_status='cancelled', milestone='advance', ratio=30,
                line_net_amount=1000.0)

    result = _generator(ds).generate(21)

    assert result['success'] is False
    assert result['code'] == 'SCHEDULE_NOT_PLANNED'


def test_missing_milestone_rejected():
    ds = _build(milestone=None, ratio=30, line_net_amount=1000.0)

    result = _generator(ds).generate(21)

    assert result['success'] is False
    assert result['code'] == 'MILESTONE_REQUIRED'


def test_missing_invoice_type_rejected():
    ds = _build(milestone='milestone', planned_qty=5, with_type=False)

    result = _generator(ds).generate(21)

    assert result['success'] is False
    assert result['code'] == 'INVOICE_TYPE_MISSING'


def test_missing_vendor_account_rejected():
    ds = _build(milestone='advance', ratio=30, line_net_amount=1000.0,
                supplier_account_id=None)

    result = _generator(ds).generate(21)

    assert result['success'] is False
    assert result['code'] == 'VENDOR_ACCOUNT_MISSING'


def test_dry_run_does_not_write():
    ds = _build(milestone='milestone', planned_qty=5, unit_price=100.0)

    result = _generator(ds).generate(21, dry_run=True)

    assert result['success'] is True
    assert result['data']['dry_run'] is True
    assert result['data']['net_amount'] == pytest.approx(500.0)
    assert _row(ds, 'SELECT COUNT(*) AS n FROM vendor_invoices')['n'] == 0
    schedule = _row(ds, 'SELECT status, invoice_id FROM '
                        'purchase_contract_schedules WHERE id = 21')
    assert schedule['status'] == 'planned'
    assert schedule['invoice_id'] is None


def test_schedule_not_found():
    ds = _build()

    result = _generator(ds).generate(999)

    assert result['success'] is False
    assert result['code'] == 'SCHEDULE_NOT_FOUND'
