# -*- coding: utf-8 -*-
"""销售报价单取价 / 金额服务验收（P0）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §6

覆盖:
  · SalesQuotationAmountService：行金额（含税 / 不含税）与抬头合计回写
  · SalesQuotationPricingService：_write_line 丢弃 price_trace、
    _write_order 只写允许字段、_aggregate_status 矩阵、
    refresh_quote_pricing_status 落库
  · 继承自订单服务的写入门槛：非草稿 / 手工价不高价（W1-R1 / W1-R2）
"""

import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.sales_quotation_amount_service import (
    SalesQuotationAmountService,
)
from meta.services.sales_quotation_pricing_service import (
    SalesQuotationPricingService,
)
from meta.tests.inventory_test_doubles import MemDS

SCHEMA = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY,
    quote_no TEXT,
    document_type_id INTEGER,
    quote_date TEXT,
    price_date TEXT,
    currency_id INTEGER,
    status TEXT,
    sales_org_id INTEGER,
    customer_account_id INTEGER,
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    exchange_rate REAL,
    exchange_rate_type TEXT,
    exchange_rate_date TEXT,
    pricing_status TEXT,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    updated_at TEXT
);
CREATE TABLE sales_quotation_lines (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER,
    line_no TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    qty REAL,
    unit_price REAL,
    price_source TEXT,
    tax_code_id INTEGER,
    net_amount REAL,
    tax_base_amount REAL,
    tax_rate_percent REAL,
    tax_amount REAL,
    gross_amount REAL,
    status TEXT,
    updated_at TEXT,
    -- [CPQ T1/T2/T6] 行折扣与快照列（与服务/迁移同步）
    discount_percent REAL,
    discount_amount REAL,
    is_price_override INTEGER DEFAULT 0,
    configuration_id INTEGER,
    config_snapshot TEXT,
    config_snapshot_version TEXT,
    price_snapshot TEXT
);
CREATE TABLE currencies (
    id INTEGER PRIMARY KEY,
    code TEXT,
    decimal_places INTEGER
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    document_category TEXT,
    status TEXT
);
CREATE TABLE tax_codes (
    id INTEGER PRIMARY KEY,
    code TEXT,
    rounding TEXT
);
CREATE TABLE tax_rates (
    id INTEGER PRIMARY KEY,
    tax_code_id INTEGER,
    rate_percent REAL,
    effective_from TEXT,
    effective_to TEXT
);
"""


class _DS(MemDS):
    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _build():
    conn = _p2_mem_conn()
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO currencies (id, code, decimal_places) "
                 "VALUES (1, 'CNY', 2)")
    conn.execute("INSERT INTO type_definitions (id, code, document_category, "
                 "status) VALUES (100, 'SQ_STD', 'standard', 'active')")
    conn.execute("INSERT INTO tax_codes (id, code, rounding) "
                 "VALUES (10, 'VAT13', 'round')")
    conn.execute("INSERT INTO tax_rates (id, tax_code_id, rate_percent, "
                 "effective_from, effective_to) "
                 "VALUES (1, 10, 13, '2000-01-01', NULL)")
    return conn, _DS(conn)


def _insert_quote(conn, quote_id=1, status='draft'):
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, document_type_id, '
        'quote_date, price_date, currency_id, status, sales_org_id, '
        'customer_account_id, pricing_status, net_amount, tax_amount, '
        'gross_amount) '
        "VALUES (?, ?, 100, '2026-11-17', '2026-11-17', 1, ?, 1, 500, "
        "'pending', 0, 0, 0)",
        [quote_id, 'SQ-202611-%05d' % quote_id, status])


def _insert_line(conn, line_id=11, quote_id=1, qty=2, unit_price=None,
                 price_source=None, tax_code_id=None, item_id=1,
                 line_type_id=200, line_no='10', status='open'):
    conn.execute(
        'INSERT INTO sales_quotation_lines (id, quote_id, line_no, '
        'line_type_id, item_id, qty, unit_price, price_source, tax_code_id, '
        'net_amount, tax_base_amount, tax_rate_percent, tax_amount, '
        'gross_amount, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, NULL, 0, 0, ?)',
        [line_id, quote_id, line_no, line_type_id, item_id, qty, unit_price,
         price_source, tax_code_id, status])


# ---------------------------------------------------------------------------
# 金额服务
# ---------------------------------------------------------------------------

def test_amount_without_tax():
    conn, ds = _build()
    _insert_quote(conn)
    _insert_line(conn, qty=2, unit_price=9.9)
    amount = SalesQuotationAmountService(ds)

    values = amount.recompute_line(11)
    assert float(values['net_amount']) == pytest.approx(19.8)
    assert float(values['tax_amount']) == pytest.approx(0)
    assert float(values['gross_amount']) == pytest.approx(19.8)
    assert values['tax_rate_percent'] is None

    row = ds.query('SELECT * FROM sales_quotation_lines WHERE id = 11')[0]
    assert row['net_amount'] == pytest.approx(19.8)
    assert row['gross_amount'] == pytest.approx(19.8)
    assert row['tax_rate_percent'] is None


def test_amount_with_tax_code():
    conn, ds = _build()
    _insert_quote(conn)
    _insert_line(conn, qty=3, unit_price=10, tax_code_id=10)
    amount = SalesQuotationAmountService(ds)

    values = amount.recompute_line(11)
    assert float(values['net_amount']) == pytest.approx(30)
    assert float(values['tax_amount']) == pytest.approx(3.9)
    assert float(values['gross_amount']) == pytest.approx(33.9)


def test_amount_header_sums_lines():
    conn, ds = _build()
    _insert_quote(conn)
    _insert_line(conn, line_id=11, qty=2, unit_price=10)
    _insert_line(conn, line_id=12, line_no='20', qty=1, unit_price=5)
    amount = SalesQuotationAmountService(ds)
    amount.recompute_line(11)
    amount.recompute_line(12)

    values = amount.recompute_order(1)
    assert float(values['net_amount']) == pytest.approx(25)
    assert float(values['gross_amount']) == pytest.approx(25)

    row = ds.query('SELECT * FROM sales_quotations WHERE id = 1')[0]
    assert row['net_amount'] == pytest.approx(25)
    assert row['gross_amount'] == pytest.approx(25)


def test_amount_missing_line_returns_none():
    conn, ds = _build()
    amount = SalesQuotationAmountService(ds)
    assert amount.recompute_line(999) is None
    assert amount.recompute_order(999) is None


# ---------------------------------------------------------------------------
# 取价服务
# ---------------------------------------------------------------------------

def test_aggregate_status_matrix():
    aggregate = SalesQuotationPricingService._aggregate_status
    assert aggregate([]) == 'determined'

    manual = {'item_id': 1, 'unit_price': 5, 'price_source': 'manual'}
    priced = {'item_id': 1, 'unit_price': 5, 'price_source': 'rate_table'}
    unpriced = {'item_id': 1, 'unit_price': None, 'price_source': None}
    text_line = {'item_id': None, 'unit_price': None, 'price_source': None}

    assert aggregate([unpriced]) == 'pending'
    assert aggregate([priced]) == 'determined'
    assert aggregate([manual]) == 'manual'
    assert aggregate([manual, priced]) == 'determined'
    assert aggregate([text_line]) == 'determined'
    assert aggregate([priced, unpriced]) == 'pending'


def test_write_line_drops_price_trace():
    conn, ds = _build()
    _insert_quote(conn)
    _insert_line(conn, unit_price=None, price_source=None)
    pricing = SalesQuotationPricingService(ds)

    # 表里没有 price_trace 列：若未丢弃会直接报错
    pricing._write_line(11, {
        'price_trace': {'reason': 'whatever'},
        'unit_price': 12.5,
        'price_source': 'rate_table',
    })
    row = ds.query('SELECT * FROM sales_quotation_lines WHERE id = 11')[0]
    assert row['unit_price'] == pytest.approx(12.5)
    assert row['price_source'] == 'rate_table'


def test_write_order_only_allowed_fields():
    conn, ds = _build()
    _insert_quote(conn)
    pricing = SalesQuotationPricingService(ds)

    pricing._write_order(1, {
        'pricing_status': 'determined',
        'exchange_rate': 7.1,
        'net_amount': 999,  # 不在允许列表 → 由金额服务负责，不得被取价覆盖
    })
    row = ds.query('SELECT * FROM sales_quotations WHERE id = 1')[0]
    assert row['pricing_status'] == 'determined'
    assert row['exchange_rate'] == pytest.approx(7.1)
    assert row['net_amount'] == pytest.approx(0)


def test_refresh_quote_pricing_status_persists():
    conn, ds = _build()
    _insert_quote(conn)
    _insert_line(conn, line_id=11, unit_price=10, price_source='rate_table')
    _insert_line(conn, line_id=12, line_no='20', item_id=None,
                 qty=1, unit_price=None, price_source=None)
    pricing = SalesQuotationPricingService(ds)

    assert pricing.refresh_quote_pricing_status(1) == 'determined'
    row = ds.query('SELECT pricing_status FROM sales_quotations WHERE id = 1')[0]
    assert row['pricing_status'] == 'determined'


def test_price_line_skips_non_draft_and_manual():
    conn, ds = _build()
    _insert_quote(conn, status='submitted')
    _insert_line(conn, qty=2, unit_price=None, price_source=None)
    pricing = SalesQuotationPricingService(ds)
    assert pricing.price_line(11) is None  # W1-R1：非草稿不自动取价

    conn.execute("UPDATE sales_quotations SET status='draft' WHERE id=1")
    conn.execute("UPDATE sales_quotation_lines SET unit_price=8.8, "
                 "price_source='manual' WHERE id=11")
    assert pricing.price_line(11) is None  # W1-R2：手工价不覆盖


def test_price_line_skips_line_without_item_or_qty():
    conn, ds = _build()
    _insert_quote(conn)
    _insert_line(conn, line_id=11, item_id=None, qty=1)
    _insert_line(conn, line_id=12, line_no='20', qty=0)
    pricing = SalesQuotationPricingService(ds)
    assert pricing.price_line(11) is None
    assert pricing.price_line(12) is None

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
