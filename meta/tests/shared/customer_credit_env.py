# -*- coding: utf-8 -*-
"""客户信用 P0 测试夹具：临时 SQLite 文件库 + 最小事实表 + v617 迁移 + 数据构造助手。"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from meta.core.sql_adapters import SQLiteAdapter
from meta.migrations import v617__customer_credit_phase0 as v617
from meta.services.customer_credit.profile_service import ProfileService

BASE_DDL = """
CREATE TABLE currencies (
    id INTEGER PRIMARY KEY, code TEXT, name TEXT, decimal_places INTEGER DEFAULT 2,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE customer_sales_orgs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_account_id INTEGER, sales_org_id INTEGER,
    currency_id INTEGER, status TEXT DEFAULT 'active',
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE currency_rates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    currency_id INTEGER NOT NULL, to_currency_id INTEGER NOT NULL,
    rate REAL NOT NULL, rate_type TEXT DEFAULT 'spot', valid_from TEXT NOT NULL,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    currency_id INTEGER NOT NULL,
    gross_amount REAL,
    document_category TEXT DEFAULT 'standard',
    status TEXT DEFAULT 'draft',
    approval_status TEXT,
    updated_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    line_no INTEGER,
    gross_amount REAL,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE customer_invoices (
    id INTEGER PRIMARY KEY,
    invoice_no TEXT,
    customer_account_id INTEGER NOT NULL,
    sales_org_id INTEGER,
    currency_id INTEGER NOT NULL,
    gross_amount REAL,
    document_category TEXT DEFAULT 'invoice',
    direction INTEGER DEFAULT 1,
    status TEXT DEFAULT 'draft',
    reversal_of_invoice_id INTEGER,
    posting_date TEXT,
    updated_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE customer_invoice_lines (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL,
    line_no INTEGER,
    gross_amount REAL,
    source_doc_type TEXT,
    source_doc_id INTEGER,
    source_line_id INTEGER,
    shipment_line_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE customer_invoice_schedules (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL,
    due_date TEXT,
    amount REAL,
    amount_applied REAL DEFAULT 0,
    status TEXT DEFAULT 'open',
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY,
    delivery_id INTEGER,
    order_line_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_id INTEGER,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE tasks (
    id VARCHAR(64) PRIMARY KEY,
    title TEXT,
    description TEXT,
    type TEXT,
    status TEXT DEFAULT 'pending',
    priority TEXT,
    executor_type TEXT DEFAULT 'role',
    executor_assignee TEXT,
    doc_ref_type TEXT,
    doc_ref_id TEXT,
    inputs TEXT,
    created_by TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    name TEXT
);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    mutability TEXT,
    dimension_schema TEXT,
    description TEXT,
    created_at TEXT
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT,
    code TEXT,
    name TEXT,
    name_en TEXT,
    sort_order INTEGER,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 1,
    created_at TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    code TEXT,
    name TEXT,
    domain TEXT DEFAULT 'platform',
    value_type TEXT DEFAULT 'string',
    default_value TEXT,
    description TEXT,
    status TEXT DEFAULT 'active',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER DEFAULT 1,
    control_parameter_id INTEGER,
    value TEXT,
    status TEXT DEFAULT 'active'
);
"""

CID = 1001
SID = 10


def _is_pg_backend():
    from meta.core import db_backends as _db
    return _db.resolve_test_backend() == _db.BACKEND_PG


def _pg_init_schema(adapter):
    from meta.tests.test_db_support import _AdapterCompatConnection
    conn = _AdapterCompatConnection(adapter)
    conn.executescript(BASE_DDL)
    conn.execute("INSERT INTO currencies (id, code, name) VALUES (1, 'CNY', '人民币')")
    conn.execute("INSERT INTO currencies (id, code, name) VALUES (2, 'USD', '美元')")
    conn.execute(
        "INSERT INTO customer_sales_orgs (customer_account_id, sales_org_id, currency_id) "
        "VALUES (?, ?, 1)", (CID, SID))
    conn.commit()
    assert v617.migrate_pg(adapter) is True


def _pg_template_schema():
    import uuid
    from meta.tests import pg_test_provider as _pg
    prefix = _pg._schema_prefix()
    target = prefix + 'credit_tpl'
    if _pg._schema_exists(target) and _pg._template_has_tables(target):
        return target
    staging = prefix + 'credit_tplb_' + uuid.uuid4().hex[:8]
    _pg._create_schema(staging)
    adapter = None
    try:
        adapter, _app = _pg._connect_adapter(staging)
        _pg_init_schema(adapter)
    except Exception:
        if adapter is not None:
            try:
                adapter.disconnect()
            except Exception:  # noqa: BLE001
                pass
        _pg._safe_drop_schema(staging)
        raise
    else:
        adapter.disconnect()
    cur = _pg._admin().cursor()
    try:
        cur.execute('ALTER SCHEMA %s RENAME TO %s' % (
            _pg._quote_ident(staging), _pg._quote_ident(target)))
    except Exception:
        _pg._safe_drop_schema(staging)
        if not _pg._schema_exists(target):
            raise
    finally:
        cur.close()
    return target


def _build_env_pg():
    from meta.tests import test_db_support as _tds
    from meta.tests import pg_test_provider as _pg
    template = _pg_template_schema()
    adapter, schema, _app = _pg._create_case_schema()
    try:
        _pg._clone_template_into(adapter, template, schema)
    except Exception:
        try:
            adapter.disconnect()
        except Exception:  # noqa: BLE001
            pass
        _pg._safe_drop_schema(schema)
        raise
    return _tds._AdapterCompatConnection(adapter)


def build_env(tmp_path) -> SQLiteAdapter:
    if _is_pg_backend():
        return _build_env_pg()
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    db_path = tmp_path / 'customer_credit.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(BASE_DDL)
        conn.execute("INSERT INTO currencies (id, code, name) VALUES (1, 'CNY', '人民币')")
        conn.execute("INSERT INTO currencies (id, code, name) VALUES (2, 'USD', '美元')")
        conn.execute(
            "INSERT INTO customer_sales_orgs (customer_account_id, sales_org_id, currency_id) "
            "VALUES (?, ?, 1)", (CID, SID))
        conn.commit()
    finally:
        conn.close()
    assert v617.migrate(db_path) is True
    assert v617.verify(db_path) is True
    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))
    adapter.execute('PRAGMA foreign_keys = OFF')
    return adapter


def set_param(ds: SQLiteAdapter, code: str, value: Any) -> None:
    ds.execute(
        'UPDATE control_parameter_defs SET default_value = ? WHERE code = ?',
        (str(value), code))
    try:
        defs = ds.query(
            'SELECT id FROM control_parameter_defs WHERE code = ?', (code,))
        for row in defs or []:
            ds.execute(
                'DELETE FROM control_parameter_values WHERE control_parameter_id = ?',
                (int(row['id']),))
    except Exception:  # noqa: BLE001
        pass


def set_mode(ds: SQLiteAdapter, mode: str) -> None:
    set_param(ds, 'credit.enforcement_mode', mode)


def set_no_profile_policy(ds: SQLiteAdapter, policy: str) -> None:
    set_param(ds, 'credit.no_profile_policy', policy)


def add_rate(ds: SQLiteAdapter, from_currency: int, to_currency: int,
             rate: float, rate_type: str = 'spot',
             valid_from: str = '2026-01-01 00:00:00') -> None:
    ds.execute(
        'INSERT INTO currency_rates (currency_id, to_currency_id, rate, rate_type, valid_from) '
        'VALUES (?, ?, ?, ?, ?)',
        (from_currency, to_currency, rate, rate_type, valid_from))


def add_profile(ds: SQLiteAdapter, **overrides) -> Dict[str, Any]:
    data = {
        'customer_account_id': CID,
        'sales_org_id': SID,
        'credit_status': 'normal',
        'credit_currency_id': 1,
        'credit_limit': 1000,
        'tolerance_pct': 0,
        'control_strength': 'block',
    }
    data.update(overrides)
    return ProfileService(ds).create_profile(data)


def add_order(ds: SQLiteAdapter, order_id: int, *, customer_account_id: int = CID,
              sales_org_id: Optional[int] = SID, currency_id: int = 1,
              gross_amount: Optional[float] = 1000.0,
              document_category: str = 'standard',
              status: str = 'submitted', approval_status: Optional[str] = None,
              lines: Optional[Iterable[Dict[str, Any]]] = None) -> int:
    ds.execute(
        'INSERT INTO sales_orders (id, order_no, customer_account_id, sales_org_id, '
        'currency_id, gross_amount, document_category, status, approval_status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (order_id, 'SO-%s' % order_id, customer_account_id, sales_org_id,
         currency_id, gross_amount, document_category, status, approval_status))
    if lines is None and gross_amount is not None:
        lines = [{'gross_amount': gross_amount}]
    for idx, line in enumerate(lines or [], 1):
        line_id = line.get('id') or (order_id * 100 + idx)
        ds.execute(
            'INSERT INTO sales_order_lines (id, order_id, line_no, gross_amount) '
            'VALUES (?, ?, ?, ?)',
            (line_id, order_id, idx, line.get('gross_amount', 0)))
    return order_id


def add_invoice(ds: SQLiteAdapter, invoice_id: int, *, customer_account_id: int = CID,
                sales_org_id: Optional[int] = SID, currency_id: int = 1,
                gross_amount: Optional[float] = 100.0,
                document_category: str = 'invoice', direction: int = 1,
                status: str = 'posted', reversal_of_invoice_id: Optional[int] = None,
                lines: Optional[Iterable[Dict[str, Any]]] = None,
                schedules: Optional[Iterable[Dict[str, Any]]] = None) -> int:
    ds.execute(
        'INSERT INTO customer_invoices (id, invoice_no, customer_account_id, '
        'sales_org_id, currency_id, gross_amount, document_category, direction, '
        'status, reversal_of_invoice_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (invoice_id, 'INV-%s' % invoice_id, customer_account_id, sales_org_id,
         currency_id, gross_amount, document_category, direction, status,
         reversal_of_invoice_id))
    for idx, line in enumerate(lines or [], 1):
        line_id = line.get('id') or (invoice_id * 100 + idx)
        ds.execute(
            'INSERT INTO customer_invoice_lines (id, invoice_id, line_no, gross_amount, '
            'source_doc_type, source_doc_id, source_line_id, shipment_line_id, '
            'schedule_id, order_line_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (line_id, invoice_id, idx, line.get('gross_amount', 0),
             line.get('source_doc_type'), line.get('source_doc_id'),
             line.get('source_line_id'), line.get('shipment_line_id'),
             line.get('schedule_id'), line.get('order_line_id')))
    if schedules is None and gross_amount is not None:
        schedules = [{'amount': gross_amount}]
    for idx, sched in enumerate(schedules or [], 1):
        sched_id = sched.get('id') or (invoice_id * 100 + idx)
        ds.execute(
            'INSERT INTO customer_invoice_schedules (id, invoice_id, due_date, '
            'amount, amount_applied, status) VALUES (?, ?, ?, ?, ?, ?)',
            (sched_id, invoice_id, sched.get('due_date', '2026-12-31'),
             sched.get('amount', 0), sched.get('amount_applied', 0),
             sched.get('status', 'open')))
    return invoice_id


def counts(ds: SQLiteAdapter, table: str, where: str = '',
           params: tuple = ()) -> int:
    rows = ds.query('SELECT COUNT(*) AS cnt FROM %s %s' % (table, where), params)
    return int((rows[0] or {}).get('cnt') or 0) if rows else 0
