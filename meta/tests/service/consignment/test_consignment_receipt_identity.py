# -*- coding: utf-8 -*-
"""供应商寄售身份解析（ConsignmentService）单元测试。

依据: docs/specs/spec-supplier-consignment-2026-11-20.md §13 S1 / 验收 T1–T4
覆盖: legacy 灰度口径、document_type 口径、物料白名单、owner vendor 校验。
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

from meta.services.consignment_service import (  # noqa: E402
    CONSIGN_ITEM_NOT_ENABLED, CONSIGN_OWNER_NOT_VENDOR, ConsignmentError,
    ConsignmentService)

ITEM_WHITELISTED = 900
ITEM_PLAIN = 901
SUPPLIER_VENDOR = 500
SUPPLIER_NO_RELATION = 501
TYPE_STANDARD = 1
TYPE_CONSIGN = 9
ORDER_STANDARD = 1
ORDER_CONSIGN = 2
ORDER_NO_VENDOR = 3


class ConnDS:
    """把 sqlite3 连接包装成 DataSource.query 形状。"""

    def __init__(self, conn):
        self._conn = conn

    def query(self, sql, params=None):
        cur = self._conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description or []]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        cur = self._conn.execute(sql, list(params or []))
        return cur


SCHEMA = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    number_sequence_id INTEGER
);
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY,
    document_type_id INTEGER,
    supplier_party_id INTEGER
);
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    so_segment_enabled INTEGER DEFAULT 0,
    consignment_enabled INTEGER DEFAULT 0,
    hard_peg_default INTEGER DEFAULT 0,
    valuation_relevant INTEGER DEFAULT 1
);
CREATE TABLE party_relations (
    id INTEGER PRIMARY KEY,
    party1_id INTEGER,
    party2_id INTEGER,
    role TEXT,
    status TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    value_type TEXT,
    default_value TEXT,
    status TEXT
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY,
    control_parameter_id INTEGER,
    value TEXT,
    status TEXT
);
"""


def _db(identity_mode='legacy'):
    conn = _p2_mem_conn()
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, document_category) "
        "VALUES (?, 'PO_STD', 'purchase_order', 'header', 'standard')",
        (TYPE_STANDARD,))
    conn.execute(
        "INSERT INTO type_definitions (id, code, scope_bo, level, document_category) "
        "VALUES (?, 'PO_CONSIGN', 'purchase_order', 'header', 'consignment')",
        (TYPE_CONSIGN,))
    conn.execute(
        'INSERT INTO purchase_orders (id, document_type_id, supplier_party_id) '
        'VALUES (?, ?, ?)', (ORDER_STANDARD, TYPE_STANDARD, SUPPLIER_VENDOR))
    conn.execute(
        'INSERT INTO purchase_orders (id, document_type_id, supplier_party_id) '
        'VALUES (?, ?, ?)', (ORDER_CONSIGN, TYPE_CONSIGN, SUPPLIER_VENDOR))
    conn.execute(
        'INSERT INTO purchase_orders (id, document_type_id, supplier_party_id) '
        'VALUES (?, ?, ?)', (ORDER_NO_VENDOR, TYPE_CONSIGN, SUPPLIER_NO_RELATION))
    conn.execute('INSERT INTO items (id, consignment_enabled) VALUES (?, 1)',
                 (ITEM_WHITELISTED,))
    conn.execute('INSERT INTO items (id, consignment_enabled) VALUES (?, 0)',
                 (ITEM_PLAIN,))
    conn.execute(
        "INSERT INTO party_relations (party1_id, party2_id, role, status) "
        "VALUES (1, ?, 'vendor', 'active')", (SUPPLIER_VENDOR,))
    conn.execute(
        'INSERT INTO control_parameter_defs (code, name, value_type, '
        ' default_value, status) '
        "VALUES ('inventory.consignment_identity_mode', '寄售身份判定模式', "
        "'enum', ?, 'active')", (identity_mode,))
    conn.commit()
    return ConnDS(conn)


def _receipt(order_id, item_id, supplier=SUPPLIER_VENDOR, **extra):
    header = {'order_id': order_id, 'supplier_party_id': supplier}
    header.update(extra)
    return header


# ---------------- legacy 灰度口径 ----------------

def test_legacy_mode_uses_item_flag():
    svc = ConsignmentService(_db('legacy'))
    result = svc.resolve_receipt_consignment(
        _receipt(ORDER_STANDARD, ITEM_WHITELISTED), item_id=ITEM_WHITELISTED)
    assert result['is_consignment'] is True
    assert result['owner_party_id'] == SUPPLIER_VENDOR
    assert result['mode'] == 'legacy'


def test_legacy_mode_plain_item_is_owned():
    svc = ConsignmentService(_db('legacy'))
    result = svc.resolve_receipt_consignment(
        _receipt(ORDER_STANDARD, ITEM_PLAIN), item_id=ITEM_PLAIN)
    assert result['is_consignment'] is False
    assert result['owner_party_id'] == 0


def test_legacy_mode_ignores_document_type():
    """招生策：legacy 下即使 PO 类型为 consignment，也只有物料开关生效。"""
    svc = ConsignmentService(_db('legacy'))
    result = svc.resolve_receipt_consignment(
        _receipt(ORDER_CONSIGN, ITEM_PLAIN), item_id=ITEM_PLAIN)
    assert result['is_consignment'] is False


# ---------------- document_type 口径 ----------------

def test_document_type_mode_consignment_order():
    svc = ConsignmentService(_db('document_type'))
    result = svc.resolve_receipt_consignment(
        _receipt(ORDER_CONSIGN, ITEM_WHITELISTED), item_id=ITEM_WHITELISTED)
    assert result['is_consignment'] is True
    assert result['owner_party_id'] == SUPPLIER_VENDOR
    assert result['document_category'] == 'consignment'
    assert result['mode'] == 'document_type'


def test_document_type_mode_standard_order_is_owned_even_if_item_flag_on():
    svc = ConsignmentService(_db('document_type'))
    result = svc.resolve_receipt_consignment(
        _receipt(ORDER_STANDARD, ITEM_WHITELISTED), item_id=ITEM_WHITELISTED)
    assert result['is_consignment'] is False
    assert result['owner_party_id'] == 0


def test_document_type_mode_requires_item_whitelist():
    svc = ConsignmentService(_db('document_type'))
    with pytest.raises(ConsignmentError) as exc:
        svc.resolve_receipt_consignment(
            _receipt(ORDER_CONSIGN, ITEM_PLAIN), item_id=ITEM_PLAIN)
    assert exc.value.rule == CONSIGN_ITEM_NOT_ENABLED


def test_document_type_mode_requires_vendor_relation():
    svc = ConsignmentService(_db('document_type'))
    with pytest.raises(ConsignmentError) as exc:
        svc.resolve_receipt_consignment(
            _receipt(ORDER_NO_VENDOR, ITEM_WHITELISTED,
                     supplier=SUPPLIER_NO_RELATION),
            item_id=ITEM_WHITELISTED)
    assert exc.value.rule == CONSIGN_OWNER_NOT_VENDOR


def test_document_type_mode_missing_order_is_not_consignment():
    svc = ConsignmentService(_db('document_type'))
    result = svc.resolve_receipt_consignment(
        {'order_id': 404, 'supplier_party_id': SUPPLIER_VENDOR},
        item_id=ITEM_WHITELISTED)
    assert result['is_consignment'] is False


def test_resolve_po_consignment_by_type_id_without_order_lookup():
    svc = ConsignmentService(_db('document_type'))
    result = svc.resolve_po_consignment(
        document_type_id=TYPE_CONSIGN, supplier_party_id=SUPPLIER_VENDOR)
    assert result['is_consignment'] is True
    assert result['document_category'] == 'consignment'
    assert result['owner_party_id'] == SUPPLIER_VENDOR

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
