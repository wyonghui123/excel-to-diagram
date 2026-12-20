# ALLOW_RAW_SQL: 测试内以裸 SQL 构造内存库并断言转化结果
# -*- coding: utf-8 -*-
"""销售报价转化 / 修订 / 延期 / 复制 验收（P1）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §3.3 / §5.2 / §5.4 / §7.2 / §7.3 / §7.4

口径：不连真实库、不起 Flask；BO 框架用内存 FakeFramework 记录调用并落表，
取号用子类覆写（序列引擎另有迁移测试覆盖）。
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.sales_quotation_conversion_service import (
    QuotationConversionError,
    SalesQuotationConversionService,
)
from meta.tests.inventory_test_doubles import MemDS

SCHEMA = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY,
    quote_no TEXT,
    revision_no INTEGER DEFAULT 1,
    revised_from_id INTEGER,
    revised_at TEXT,
    document_type_id INTEGER,
    quote_date TEXT,
    price_date TEXT,
    valid_from TEXT,
    valid_to TEXT,
    status TEXT,
    approval_status TEXT DEFAULT 'not_required',
    pricing_status TEXT,
    customer_account_id INTEGER,
    contact_party_id INTEGER,
    salesperson_id INTEGER,
    territory_id INTEGER,
    org_id INTEGER,
    sales_org_id INTEGER,
    division_code TEXT,
    currency_id INTEGER,
    exchange_rate REAL,
    exchange_rate_type TEXT,
    exchange_rate_date TEXT,
    payment_term_id INTEGER,
    incoterm_code TEXT,
    project_id INTEGER,
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    header_discount_percent REAL,
    header_surcharge_percent REAL,
    description TEXT,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE sales_quotation_lines (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER,
    line_no TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    description TEXT,
    qty REAL,
    uom_id INTEGER,
    unit_price REAL,
    price_source TEXT,
    tax_code_id INTEGER,
    plant_location_id INTEGER,
    requested_date TEXT,
    service_start_date TEXT,
    service_end_date TEXT,
    configuration_id INTEGER,
    price_includes_tax INTEGER,
    price_transfer_mode TEXT,
    probable_win_percent REAL,
    remark TEXT,
    status TEXT,
    net_amount REAL,
    tax_base_amount REAL,
    tax_rate_percent REAL,
    tax_amount REAL,
    gross_amount REAL,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE sales_quotation_conversions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    quote_id INTEGER NOT NULL,
    order_id INTEGER UNIQUE NOT NULL,
    price_mode TEXT NOT NULL DEFAULT 'carry',
    converted_at TEXT,
    converted_by INTEGER,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    document_type_id INTEGER,
    order_date TEXT,
    quote_id INTEGER,
    status TEXT,
    approval_status TEXT,
    customer_account_id INTEGER,
    org_id INTEGER,
    sales_org_id INTEGER,
    currency_id INTEGER,
    contact_party_id INTEGER,
    salesperson_id INTEGER,
    territory_id INTEGER,
    division_code TEXT,
    exchange_rate REAL,
    exchange_rate_type TEXT,
    exchange_rate_date TEXT,
    payment_term_id INTEGER,
    incoterm_code TEXT,
    project_id INTEGER,
    price_list_id INTEGER,
    pricing_procedure_id INTEGER,
    header_discount_percent REAL,
    header_surcharge_percent REAL,
    description TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    quote_id INTEGER,
    quote_line_id INTEGER,
    line_no TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    description TEXT,
    qty REAL,
    uom_id INTEGER,
    unit_price REAL,
    price_source TEXT,
    tax_code_id INTEGER,
    plant_location_id INTEGER,
    requested_date TEXT,
    service_start_date TEXT,
    service_end_date TEXT,
    configuration_id INTEGER,
    price_includes_tax INTEGER,
    status TEXT,
    net_amount REAL,
    tax_base_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    header_discount_amount REAL,
    header_surcharge_amount REAL,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    scope_bo TEXT,
    level TEXT,
    line_category TEXT,
    is_default INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active',
    number_sequence_id INTEGER
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    domain TEXT,
    value_type TEXT,
    target_bo TEXT,
    default_value TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER,
    org_id INTEGER,
    document_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER,
    value TEXT,
    status TEXT DEFAULT 'active'
);
"""

TABLES = {
    'sales_quotation': 'sales_quotations',
    'sales_quotation_line': 'sales_quotation_lines',
    'sales_quotation_conversion': 'sales_quotation_conversions',
    'sales_order': 'sales_orders',
    'sales_order_line': 'sales_order_lines',
}


class FakeFramework:
    """最小 BO 框架替身：crud_create / crud_update 落同一内存库。"""

    def __init__(self, conn):
        self.conn = conn
        self.calls = []
        self._next_id = 1000

    @contextmanager
    def transaction(self):
        self.conn.execute('BEGIN')
        try:
            yield
        except Exception:
            self.conn.rollback()
            raise
        else:
            self.conn.commit()

    def _columns(self, table):
        return [row[1] for row in self.conn.execute(
            'PRAGMA table_info(%s)' % table).fetchall()]

    def execute(self, bo, action, data):
        table = TABLES[bo]
        self.calls.append((bo, action, dict(data)))
        if action == 'crud_create':
            cols = [c for c in data if c in self._columns(table)]
            values = [data[c] for c in cols]
            if 'id' not in cols:
                self._next_id += 1
                cols.append('id')
                values.append(self._next_id)
            cur = self.conn.execute(
                'INSERT INTO %s (%s) VALUES (%s)'
                % (table, ', '.join(cols), ', '.join('?' * len(cols))), values)
            new_id = data.get('id') or cur.lastrowid
            return SimpleNamespace(success=True, message='ok',
                                   data={'id': new_id, **data})
        if action == 'crud_update':
            record_id = data['id']
            payload = {k: v for k, v in data.items()
                       if k != 'id' and k in self._columns(table)}
            if payload:
                self.conn.execute(
                    'UPDATE %s SET %s WHERE id = ?'
                    % (table, ', '.join('%s = ?' % k for k in payload)),
                    list(payload.values()) + [record_id])
            return SimpleNamespace(success=True, message='ok',
                                   data={'id': record_id})
        return SimpleNamespace(success=False, message='unsupported action',
                               data=None)


class _Service(SalesQuotationConversionService):
    """覆写取号：本文件只测转化语义，取号由迁移/编号测试覆盖。"""

    def __init__(self, ds, framework, seq=None):
        super().__init__(ds, framework)
        self._seq = seq or {}
        self._counter = 0

    def _allocate_no(self, bo, document_type_id, business_date, date_field):
        self._counter += 1
        prefix = self._seq.get(bo, 'DOC')
        return '%s-202611-%05d' % (prefix, self._counter)


def _build():
    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('sales_quotation_conversion.db')
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO type_definitions (id, code, scope_bo, level, "
                 "line_category, is_default) VALUES "
                 "(1, 'SQ_STD', 'sales_quotation', 'header', NULL, 1),"
                 "(11, 'SQL_STD', 'sales_quotation', 'line', 'material', 1),"
                 "(12, 'SQL_SVC', 'sales_quotation', 'line', 'service', 0),"
                 "(13, 'SQL_TXT', 'sales_quotation', 'line', 'text', 0),"
                 "(2, 'SO_STD', 'sales_order', 'header', NULL, 1),"
                 "(21, 'STD', 'sales_order', 'line', 'material', 1),"
                 "(22, 'SVC', 'sales_order', 'line', 'service', 0),"
                 "(23, 'TXT', 'sales_order', 'line', 'text', 0)")
    conn.execute(
        "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
        "target_bo, default_value) VALUES "
        "('quote_allow_multiple_conversion', '允许多次转化', 'sales', 'bool', "
        "'sales_quotation', '0'),"
        "('quote_conversion_qty_tolerance', '累计数量容差', 'sales', 'number', "
        "'sales_quotation', '100')")
    ds = MemDS(conn)
    framework = FakeFramework(conn)
    return conn, ds, framework


def _quote(conn, quote_id=1, status='accepted', valid_to=None, revision_no=1,
           pricing_status='determined'):
    today = date.today()
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, revision_no, '
        'document_type_id, quote_date, price_date, valid_from, valid_to, '
        'status, pricing_status, customer_account_id, org_id, sales_org_id, '
        'currency_id, payment_term_id, exchange_rate, project_id, description) '
        "VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, 500, 9, 9, 1, 3, 7.1, 77, "
        "'报价备注')",
        [quote_id, 'SQ-202611-%05d' % quote_id, revision_no,
         today.isoformat(), today.isoformat(), today.isoformat(),
         valid_to or (today + timedelta(days=30)).isoformat(), status,
         pricing_status])


def _line(conn, line_id=11, quote_id=1, line_type_id=11, item_id=900,
          qty=2, unit_price=10, price_source='manual', status='open',
          line_no='10'):
    conn.execute(
        'INSERT INTO sales_quotation_lines (id, quote_id, line_no, '
        'line_type_id, item_id, description, qty, uom_id, unit_price, '
        'price_source, tax_code_id, status, price_transfer_mode, '
        'net_amount, tax_base_amount, tax_amount, gross_amount) '
        "VALUES (?, ?, ?, ?, ?, '行描述', ?, 3, ?, ?, 7, ?, 'carry', 20, 20, 0, 20)",
        [line_id, quote_id, line_no, line_type_id, item_id, qty, unit_price,
         price_source, status])


def _set_param(conn, code, value):
    conn.execute('UPDATE control_parameter_defs SET default_value=? '
                 'WHERE code=?', [str(value), code])


# ---------------------------------------------------------------------------
# 转化
# ---------------------------------------------------------------------------

def test_convert_copies_header_and_lines_with_backlinks():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn, 11, qty=2, unit_price=10)
    _line(conn, line_id=12, line_type_id=12, item_id=None, qty=1,
          unit_price=300, line_no='20')
    service = _Service(ds, fw, {'sales_order': 'SO'})

    result = service.convert(1)

    assert result['order_id']
    assert result['order_no'].startswith('SO-202611-')
    assert result['price_mode'] == 'carry'
    assert result['conversion_id']
    assert [row['quote_line_id'] for row in result['lines']] == [11, 12]

    order = ds.query('SELECT * FROM sales_orders WHERE id = ?',
                     [result['order_id']])[0]
    assert order['status'] == 'draft'
    assert order['quote_id'] == 1
    assert order['customer_account_id'] == 500
    assert order['document_type_id'] == 2
    assert order['project_id'] == 77

    lines = ds.query('SELECT * FROM sales_order_lines WHERE order_id = ? '
                     'ORDER BY line_no', [result['order_id']])
    assert len(lines) == 2
    assert lines[0]['quote_line_id'] == 11
    assert lines[0]['quote_id'] == 1
    assert lines[0]['line_type_id'] == 21
    assert lines[0]['price_source'] == 'manual'
    assert lines[1]['line_type_id'] == 22  # service 行映射到 SVC
    assert lines[1]['qty'] == pytest.approx(1)

    conversion = ds.query('SELECT * FROM sales_quotation_conversions')[0]
    assert conversion['quote_id'] == 1
    assert conversion['order_id'] == result['order_id']
    assert conversion['price_mode'] == 'carry'


def test_convert_rejects_non_accepted():
    conn, ds, fw = _build()
    _quote(conn, status='submitted')
    service = _Service(ds, fw)
    with pytest.raises(QuotationConversionError) as exc:
        service.convert(1)
    assert exc.value.code == 'SQ_ERR_NOT_ACCEPTED'


def test_convert_rejects_expired_quote():
    conn, ds, fw = _build()
    _quote(conn, valid_to=(date.today() - timedelta(days=1)).isoformat())
    service = _Service(ds, fw)
    with pytest.raises(QuotationConversionError) as exc:
        service.convert(1)
    assert exc.value.code == 'SQ_ERR_QUOTE_EXPIRED'


def test_convert_rejects_unpriced_line():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn, unit_price=None, price_source=None)
    service = _Service(ds, fw)
    with pytest.raises(QuotationConversionError) as exc:
        service.convert(1)
    assert exc.value.code == 'SQ_ERR_PRICE_MISSING'


def test_convert_rejects_second_conversion_by_default():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn)
    service = _Service(ds, fw)
    service.convert(1)
    with pytest.raises(QuotationConversionError) as exc:
        service.convert(1)
    assert exc.value.code == 'SQ_ERR_ALREADY_CONVERTED'


def test_convert_allows_multiple_and_controls_cumulative_qty():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn, qty=10, unit_price=10)
    _set_param(conn, 'quote_allow_multiple_conversion', 1)
    _set_param(conn, 'quote_conversion_qty_tolerance', 100)
    service = _Service(ds, fw)

    first = service.convert(1, lines=[{'quote_line_id': 11, 'qty': 6}])
    assert first['lines'][0]['qty'] == pytest.approx(6)

    with pytest.raises(QuotationConversionError) as exc:
        service.convert(1, lines=[{'quote_line_id': 11, 'qty': 5}])
    assert exc.value.code == 'SQ_ERR_CONVERT_QTY_EXCEEDED'

    # 容差放宽到 120% 后可以再转 5（累计 11 ≤ 12）
    _set_param(conn, 'quote_conversion_qty_tolerance', 120)
    second = service.convert(1, lines=[{'quote_line_id': 11, 'qty': 5}])
    assert second['order_id'] != first['order_id']
    assert len(ds.query('SELECT * FROM sales_quotation_conversions')) == 2


def test_convert_repricing_mode_drops_price():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn, unit_price=10, price_source='manual')
    service = _Service(ds, fw, {'sales_order': 'SO'})

    result = service.convert(1, price_mode='repricing')
    line = ds.query('SELECT * FROM sales_order_lines WHERE order_id = ?',
                    [result['order_id']])[0]
    assert line['unit_price'] is None
    assert line['price_source'] is None
    conversion = ds.query('SELECT price_mode FROM sales_quotation_conversions')[0]
    assert conversion['price_mode'] == 'repricing'


def test_convert_line_subset_and_qty_guard():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn, 11, qty=5)
    _line(conn, line_id=12, line_no='20', qty=5)
    service = _Service(ds, fw, {'sales_order': 'SO'})

    result = service.convert(1, lines=[{'quote_line_id': 11, 'qty': 3}])
    assert len(result['lines']) == 1

    with pytest.raises(QuotationConversionError) as exc:
        service.convert(1, lines=[{'quote_line_id': 12, 'qty': 6}])
    assert exc.value.code == 'SQ_ERR_QTY_EXCEEDED'


# ---------------------------------------------------------------------------
# 修订 / 延期 / 复制
# ---------------------------------------------------------------------------

def test_revise_closes_old_and_copies_lines():
    conn, ds, fw = _build()
    _quote(conn, status='submitted', revision_no=2)
    _line(conn, unit_price=12.5)
    service = _Service(ds, fw, {'sales_quotation': 'SQ'})

    result = service.revise(1)

    new_id = result['quote_id']
    assert result['revision_no'] == 3
    new = ds.query('SELECT * FROM sales_quotations WHERE id = ?', [new_id])[0]
    assert new['status'] == 'draft'
    assert new['revised_from_id'] == 1
    assert new['revision_no'] == 3
    assert new['quote_no'].startswith('SQ-202611-')
    assert new['valid_to'] is not None

    old = ds.query('SELECT status FROM sales_quotations WHERE id = 1')[0]
    assert old['status'] == 'revised'

    copied = ds.query('SELECT * FROM sales_quotation_lines WHERE quote_id = ?',
                      [new_id])
    assert len(copied) == 1
    assert copied[0]['unit_price'] == pytest.approx(12.5)
    assert copied[0]['price_source'] == 'manual'
    assert copied[0]['qty'] == pytest.approx(2)


def test_revise_rejects_converted_quote():
    conn, ds, fw = _build()
    _quote(conn)
    _line(conn)
    service = _Service(ds, fw)
    service.convert(1)
    with pytest.raises(QuotationConversionError) as exc:
        service.revise(1)
    assert exc.value.code == 'SQ_ERR_CONVERTED_NO_REVISE'


def test_renew_extends_and_revives_expired():
    conn, ds, fw = _build()
    today = date.today()
    _quote(conn, status='submitted',
           valid_to=(today + timedelta(days=5)).isoformat())
    service = _Service(ds, fw)

    result = service.renew(1, (today + timedelta(days=90)).isoformat())
    assert result['status'] == 'submitted'
    row = ds.query('SELECT valid_to, status FROM sales_quotations WHERE id = 1')[0]
    assert row['valid_to'] == (today + timedelta(days=90)).isoformat()

    with pytest.raises(QuotationConversionError) as exc:
        service.renew(1, (today + timedelta(days=10)).isoformat())
    assert exc.value.code == 'SQ_ERR_RENEW_NOT_EXTENDED'

    _quote(conn, quote_id=2, status='expired',
           valid_to=(today - timedelta(days=1)).isoformat())
    revived = service.renew(2, (today + timedelta(days=30)).isoformat())
    assert revived['status'] == 'submitted'


def test_renew_rejects_draft():
    conn, ds, fw = _build()
    _quote(conn, status='draft')
    service = _Service(ds, fw)
    with pytest.raises(QuotationConversionError) as exc:
        service.renew(1, (date.today() + timedelta(days=10)).isoformat())
    assert exc.value.code == 'SQ_ERR_RENEW_STATE'


def test_copy_resets_revision_chain():
    conn, ds, fw = _build()
    _quote(conn, revision_no=3)
    _line(conn, unit_price=8)
    service = _Service(ds, fw, {'sales_quotation': 'SQ'})

    result = service.copy(1)
    new = ds.query('SELECT * FROM sales_quotations WHERE id = ?',
                   [result['quote_id']])[0]
    assert new['status'] == 'draft'
    assert new['revision_no'] == 1
    assert new['revised_from_id'] is None
    copied = ds.query('SELECT * FROM sales_quotation_lines WHERE quote_id = ?',
                      [result['quote_id']])
    assert len(copied) == 1
    # 原单不变
    old = ds.query('SELECT status FROM sales_quotations WHERE id = 1')[0]
    assert old['status'] == 'accepted'


def test_copy_of_expired_quote_gets_fresh_validity():
    conn, ds, fw = _build()
    _quote(conn, status='expired',
           valid_to=(date.today() - timedelta(days=30)).isoformat())
    service = _Service(ds, fw, {'sales_quotation': 'SQ'})
    result = service.copy(1)
    new = ds.query('SELECT valid_to FROM sales_quotations WHERE id = ?',
                   [result['quote_id']])[0]
    assert new['valid_to'] >= date.today().isoformat()


# --- P2 PG 兼容（批 54）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
