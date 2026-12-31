# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: v202 迁移文件库用例为 sqlite-only 保留，服务层用例已后端中性
"""序列号对象模型测试合并文件（v202 迁移 + YAML schema + SerialNumberService）。

合并自:
  - meta/tests/service/test_serial_number_migration.py
  - meta/tests/service/test_serial_number_schema.py
  - meta/tests/service/test_serial_number_service.py

覆盖：
  · 迁移（spec §7 / D14）：三表 + 11 索引 + items 三列 + 5 枚举 + 权限 + 三菜单、
    qty=1 回填 / qty>1 与重复号跳过、幂等重跑、verify、rollback。
  · schema 声明（spec §3 / §4）：只校验 YAML（不连 DB）——字段 / 索引 / 只读动作 /
    菜单承载 / 单据行快捷录入长度。
  · SerialNumberService（spec §5 / §3.5）：建档唯一键 / 初始状态 / 行级录号校验 /
    状态白名单 / 反冲 / 按号追溯 / 质量状态 / 退货 / 仅发货建档。

本文件含裸 SQL 构造测试数据，raw-SQL 守卫豁免: ALLOW_RAW_SQL
"""

import importlib
import os
import pathlib
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

from meta.services.serial_number_service import (  # noqa: E402
    SerialNumberError,
    SerialNumberService,
)
from meta.tests.receipt_test_doubles import MemDS  # noqa: E402
from meta.tests.test_db_support import new_compat_conn  # noqa: E402

pytestmark = pytest.mark.unit

_MIGRATION = importlib.import_module('meta.migrations.v202__serial_number_model')

_SCHEMA = """
CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT, org_id INTEGER);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY, batch_no TEXT, item_id INTEGER, org_id INTEGER
);
CREATE TABLE receipts (
    id INTEGER PRIMARY KEY, receipt_no TEXT, org_id INTEGER,
    inventory_org_id INTEGER, deliver_to_location_id INTEGER,
    actual_arrival_date TEXT, status TEXT
);
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY, receipt_id INTEGER, item_id INTEGER,
    serial_no TEXT, qty_received REAL, qty_rejected REAL DEFAULT 0,
    lot_no TEXT
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY, delivery_no TEXT, ship_from_location_id INTEGER,
    actual_ship_date TEXT, status TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY, delivery_id INTEGER, item_id INTEGER,
    serial_no TEXT, qty REAL
);
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY, name TEXT, category TEXT, mutability TEXT,
    dimension_schema TEXT, description TEXT, created_at TEXT
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id TEXT, code TEXT,
    name TEXT, name_en TEXT, sort_order INTEGER, is_active INTEGER,
    is_system INTEGER, created_at TEXT
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE NOT NULL,
    name TEXT, resource_type TEXT, action TEXT
);
CREATE TABLE permission_sets (
    id INTEGER PRIMARY KEY, code TEXT, is_active INTEGER DEFAULT 1
);
CREATE TABLE permission_set_permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, permission_set_id INTEGER,
    permission_code TEXT, permission_id INTEGER, granted INTEGER,
    created_at TEXT
);
CREATE TABLE menus (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    page_type TEXT, object_types TEXT, primary_object_type TEXT,
    bo_bindings TEXT, required_permissions TEXT, parent_menu TEXT,
    icon TEXT, color TEXT, description TEXT, sort_order INTEGER,
    is_active INTEGER, show_in_sidebar INTEGER, auto_generated INTEGER
);
CREATE TABLE menu_permissions (
    menu_code TEXT PRIMARY KEY, menu_name TEXT, menu_path TEXT,
    required_permissions TEXT, required_any_permission INTEGER,
    parent_menu TEXT, icon TEXT, sort_order INTEGER, is_active INTEGER,
    data_permission_hint TEXT
);
"""


def _build_db(tmp_path):
    conn = new_compat_conn('v202.db', tmp_path=tmp_path)
    conn.executescript(_SCHEMA)
    conn.executescript("""
        INSERT INTO items (id, code) VALUES (900, 'ITM-900');
        INSERT INTO orgs (id, code) VALUES (1, 'SH'), (2, 'RCV');
        INSERT INTO locations (id, name, org_id) VALUES (7, 'SHIP', 1),
                                                       (8, 'STORE', 2);
        INSERT INTO batches (id, batch_no, item_id, org_id)
            VALUES (5, 'LOT-1', 900, 2);
        INSERT INTO receipts (id, receipt_no, org_id, inventory_org_id,
                              deliver_to_location_id, actual_arrival_date, status)
            VALUES (1, 'RC-1', 2, 2, 8, '2026-10-01', 'posted');
        INSERT INTO receipt_lines (id, receipt_id, item_id, serial_no,
                                   qty_received, qty_rejected, lot_no)
            VALUES (11, 1, 900, 'SN-R1', 1, 0, 'LOT-1'),
                   (12, 1, 900, 'SN-R1', 1, 0, NULL),
                   (13, 1, 900, 'SN-MULTI', 3, 0, NULL),
                   (14, 1, 900, 'SN-CSV,SN-CSV2', 1, 0, NULL);
        INSERT INTO shipments (id, delivery_no, ship_from_location_id,
                               actual_ship_date, status)
            VALUES (21, 'DN-1', 7, '2026-10-05', 'shipped');
        INSERT INTO shipment_lines (id, delivery_id, item_id, serial_no, qty)
            VALUES (31, 21, 900, 'SN-S1', 1),
                   (32, 21, 900, 'SN-SMULTI', 2);
        INSERT INTO permission_sets (id, code, is_active)
            VALUES (1, 'admin', 1), (2, 'default', 1);
        INSERT INTO menus (menu_code, menu_name, menu_path, sort_order,
                           parent_menu, is_active, show_in_sidebar,
                           auto_generated)
            VALUES ('master-data', '主数据', '/master-data', 100, '', 1, 1, 0),
                   ('procurement', '采购', '/procurement', 5, '', 1, 1, 0);
    """)
    conn.commit()
    return conn


def _rows(conn, sql, params=()):
    return conn.execute(sql, list(params)).fetchall()


def _migrated_db(tmp_path):
    conn = _build_db(tmp_path)
    assert _MIGRATION.migrate_conn(conn) is True
    conn.commit()
    return conn


def test_migrate_creates_model_enums_permissions_and_menus(tmp_path):
    conn = _migrated_db(tmp_path)
    try:
        for table, _ddl in _MIGRATION.TABLES:
            assert _rows(conn, "SELECT 1 FROM sqlite_master WHERE type='table' "
                               'AND name=?', (table,))
        for _table, name, _sql in _MIGRATION.INDEXES:
            assert _rows(conn, "SELECT 1 FROM sqlite_master WHERE type='index' "
                               'AND name=?', (name,))
        columns = {row[1] for row in _rows(conn, 'PRAGMA table_info(items)')}
        assert {'serial_tracked', 'require_on_receipt', 'require_on_issue'} <= columns

        assert len(_rows(conn, 'SELECT id FROM enum_types')) == 5
        assert len(_rows(conn, 'SELECT id FROM enum_values')) == 27
        assert len(_rows(conn, 'SELECT code FROM permissions')) == 8

        menus = {row[0]: row[1] for row in _rows(
            conn, 'SELECT menu_code, parent_menu FROM menus')}
        assert menus['serial-number-list'] == 'master-data'
        assert menus['serial-transaction-list'] == 'procurement'
        assert menus['document-serial-link-list'] == 'procurement'
        assert _rows(conn, "SELECT sort_order FROM menus "
                           "WHERE menu_code='serial-number-list'")[0][0] == 107

        assert _MIGRATION.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_backfills_only_single_qty_and_skips_duplicates(tmp_path):
    conn = _migrated_db(tmp_path)
    try:
        serials = {row[0]: row for row in _rows(
            conn, 'SELECT serial_no, usage_status, org_id, current_location_id, '
                  'batch_id FROM serial_numbers')}
        assert set(serials) == {'SN-R1', 'SN-S1'}
        assert serials['SN-R1'][1:] == ('in_stores', 2, 8, 5)
        assert serials['SN-S1'][1:] == ('shipped', 1, None, None)

        links = _rows(conn, 'SELECT doc_type, doc_id, line_id, direction '
                            'FROM document_serial_links ORDER BY doc_type')
        assert [(row[0], row[2], row[3]) for row in links] == [
            ('receipt', 11, 'in'), ('shipment', 31, 'out'),
        ]
        events = _rows(conn, 'SELECT txn_type FROM serial_transactions ORDER BY id')
        assert [row[0] for row in events] == ['receive', 'ship']
    finally:
        conn.close()


def test_migrate_is_idempotent(tmp_path):
    conn = _migrated_db(tmp_path)
    try:
        counts = {
            'serial_numbers': len(_rows(conn, 'SELECT 1 FROM serial_numbers')),
            'links': len(_rows(conn, 'SELECT 1 FROM document_serial_links')),
            'events': len(_rows(conn, 'SELECT 1 FROM serial_transactions')),
            'permissions': len(_rows(conn, 'SELECT 1 FROM permissions')),
            'menus': len(_rows(conn, 'SELECT 1 FROM menus')),
        }

        assert _MIGRATION.migrate_conn(conn) is True
        conn.commit()

        assert len(_rows(conn, 'SELECT 1 FROM serial_numbers')) == \
            counts['serial_numbers']
        assert len(_rows(conn, 'SELECT 1 FROM document_serial_links')) == \
            counts['links']
        assert len(_rows(conn, 'SELECT 1 FROM serial_transactions')) == \
            counts['events']
        assert len(_rows(conn, 'SELECT 1 FROM permissions')) == \
            counts['permissions']
        assert len(_rows(conn, 'SELECT 1 FROM menus')) == counts['menus']
        assert _MIGRATION.verify_conn(conn) is True
    finally:
        conn.close()


def test_rollback_removes_model_and_keep_item_columns_zeroed(tmp_path):
    conn = _migrated_db(tmp_path)
    try:
        assert _MIGRATION.rollback_conn(conn) is True
        conn.commit()
        assert _MIGRATION.verify_conn(conn) is False

        for table, _ddl in _MIGRATION.TABLES:
            assert not _rows(conn, "SELECT 1 FROM sqlite_master WHERE type='table' "
                                   'AND name=?', (table,))
        assert len(_rows(conn, 'SELECT 1 FROM permissions')) == 0
        menus = {row[0] for row in _rows(conn, 'SELECT menu_code FROM menus')}
        assert not ({'serial-number-list', 'serial-transaction-list',
                     'document-serial-link-list'} & menus)

        columns = {row[1] for row in _rows(conn, 'PRAGMA table_info(items)')}
        assert {'serial_tracked', 'require_on_receipt', 'require_on_issue'} <= columns
    finally:
        conn.close()


def test_migrate_returns_false_when_db_missing(tmp_path):
    assert _MIGRATION.migrate(tmp_path / 'missing.db') is False


# ================================================================
# 来源 2: test_serial_number_schema.py（YAML schema 声明）
# ================================================================

SCHEMA_DIR = pathlib.Path(__file__).resolve().parents[3] / 'schemas'

SERIAL_FIELDS = {
    'id', 'item_id', 'org_id', 'serial_no', 'uii', 'batch_id', 'revision',
    'usage_status', 'quality_status', 'current_location_id', 'parent_serial_id',
    'relation_type', 'parent_item_id', 'source_type', 'source_doc_type',
    'source_doc_id', 'received_at', 'produced_at', 'shipped_at', 'scrapped_at',
    'remark', 'created_at', 'updated_at',
}

TX_FIELDS = {
    'id', 'serial_id', 'inventory_transaction_id', 'txn_type', 'txn_date',
    'org_from_id', 'org_to_id', 'location_from_id', 'location_to_id',
    'batch_from_id', 'batch_to_id', 'usage_from', 'usage_to', 'quality_from',
    'quality_to', 'doc_type', 'doc_id', 'line_id', 'remark', 'created_at',
}

LINK_FIELDS = {
    'id', 'doc_type', 'doc_id', 'line_id', 'serial_id', 'direction',
    'created_at',
}


def _load(name):
    return yaml.safe_load((SCHEMA_DIR / name).read_text(encoding='utf-8'))


def _fields(doc):
    return {f['id']: f for f in doc['fields']}


def _index_names(doc):
    return {index['name'] for index in doc.get('indexes') or []}


@pytest.fixture(scope='module')
def serial_doc():
    return _load('serial_number.yaml')


@pytest.fixture(scope='module')
def tx_doc():
    return _load('serial_transaction.yaml')


@pytest.fixture(scope='module')
def link_doc():
    return _load('document_serial_link.yaml')


# ---------------- serial_numbers 主档 ----------------

def test_serial_number_fields_complete(serial_doc):
    assert serial_doc['table_name'] == 'serial_numbers'
    assert serial_doc['display_name_field'] == 'serial_no'
    assert 'audit_aspect' in serial_doc['aspects']
    assert SERIAL_FIELDS <= set(_fields(serial_doc))


def test_serial_number_unique_key_and_partial_uii(serial_doc):
    fields = _fields(serial_doc)
    assert fields['serial_no']['max_length'] == 64
    assert fields['serial_no']['semantics']['business_key'] is True
    assert serial_doc['indexes'][0] == {
        'fields': ['item_id', 'org_id', 'serial_no'],
        'unique': True,
        'name': 'uq_serial_number',
        'description': '同一物料同一组织内序列号唯一',
    }
    uii_index = next(i for i in serial_doc['indexes']
                     if i['name'] == 'uq_serial_uii')
    assert uii_index['unique'] is True
    assert uii_index['type'] == 'partial'
    assert uii_index['condition'] == 'uii IS NOT NULL'


def test_serial_number_indexes_and_three_axis_status(serial_doc):
    assert _index_names(serial_doc) == {
        'uq_serial_number', 'uq_serial_uii', 'idx_serial_org_item',
        'idx_serial_parent', 'idx_serial_status',
    }
    fields = _fields(serial_doc)
    assert fields['usage_status']['default'] == 'defined'
    assert fields['quality_status']['default'] == 'unrestricted'
    assert {i['value'] for i in fields['usage_status']['enum_values']} == {
        'defined', 'in_stores', 'in_transit', 'issued', 'shipped',
        'consumed', 'returned', 'scrapped',
    }
    assert {i['value'] for i in fields['quality_status']['enum_values']} == {
        'unrestricted', 'inspection', 'blocked',
    }
    assert {i['value'] for i in fields['source_type']['enum_values']} == {
        'received', 'produced', 'opening', 'issue_created',
    }


def test_serial_number_three_state_ui(serial_doc):
    view = serial_doc['ui_view_config']
    assert view['skip_auto_menu'] is True
    assert [c['field'] for c in view['list']['columns']] == [
        'serial_no', 'item_id', 'org_id', 'batch_id', 'usage_status',
        'quality_status', 'current_location_id',
    ]
    assert [s['title'] for s in view['form']['sections']] == [
        '身份', '归属', '状态', '谱系', '来源',
    ]
    assert [t['id'] for t in view['detail']['tabs']] == [
        'basic', 'lineage', 'source',
    ]


def test_serial_number_four_permissions(serial_doc):
    actions = serial_doc['ui_view_config']['list']['actions']
    assert [a['permission'] for a in actions] == [
        'serial_number:create',
    ]
    category = serial_doc['category_config']
    assert category['create_permission'] == 'serial_number:create'
    assert category['update_permission'] == 'serial_number:update'
    assert category['delete_permission'] == 'serial_number:delete'


# ---------------- 事件账 / 对象清单（只读面） ----------------

@pytest.mark.parametrize('doc_name,fields,permission_prefix', [
    ('serial_transaction.yaml', TX_FIELDS, 'serial_transaction'),
    ('document_serial_link.yaml', LINK_FIELDS, 'document_serial_link'),
])
def test_readonly_objects(doc_name, fields, permission_prefix):
    doc = _load(doc_name)
    assert fields <= set(_fields(doc))
    assert doc['import_export']['auto_crud'] is False
    assert doc['ui_view_config']['skip_auto_menu'] is True
    assert {a['id'] for a in doc['actions']} == {
        '%s_read' % permission_prefix, '%s_list' % permission_prefix,
    }
    assert doc['authorization']['permissions']['read'] == \
        '%s:read' % permission_prefix
    assert doc['authorization']['permissions']['list'] == \
        '%s:read' % permission_prefix


def test_transaction_indexes(tx_doc):
    assert _index_names(tx_doc) == {
        'idx_serial_tx_serial_date', 'idx_serial_tx_inv_tx', 'idx_serial_tx_doc',
    }


def test_document_link_unique_and_indexes(link_doc):
    assert _index_names(link_doc) == {
        'uq_document_serial_link', 'idx_document_serial_doc',
        'idx_document_serial_serial',
    }
    unique = next(i for i in link_doc['indexes']
                  if i['name'] == 'uq_document_serial_link')
    assert unique['fields'] == ['doc_type', 'line_id', 'serial_id']
    assert unique['unique'] is True


# ---------------- 单据行快捷录入（D7） ----------------

@pytest.mark.parametrize('doc_name', ['receipt_line.yaml', 'shipment_line.yaml'])
def test_line_serial_no_is_quick_entry_only(doc_name):
    field = _fields(_load(doc_name))['serial_no']
    assert field['max_length'] == 200
    assert 'qty=1' in field['description']
    assert 'qty>1' in field['description']


def test_items_serial_switches():
    fields = _fields(_load('items.yaml'))
    for column in ('serial_tracked', 'require_on_receipt', 'require_on_issue'):
        assert fields[column]['type'] == 'boolean'
        assert fields[column]['default'] is False
        assert fields[column]['ui']['fieldGroup'] == '序列号'


# ================================================================
# 来源 3: test_serial_number_service.py（SerialNumberService）
# 重命名: _MIGRATION → _SVC_MIGRATION, _SCHEMA → _SVC_SCHEMA
# ================================================================

_SVC_MIGRATION = importlib.import_module(
    'meta.migrations.v202__serial_number_model')

_SVC_SCHEMA = """
CREATE TABLE items (
    id INTEGER PRIMARY KEY,
    serial_tracked INTEGER DEFAULT 0,
    require_on_receipt INTEGER DEFAULT 0,
    require_on_issue INTEGER DEFAULT 0
);
CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT);
CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT, org_id INTEGER);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY, batch_no TEXT, item_id INTEGER, org_id INTEGER
);
CREATE TABLE receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, receipt_no TEXT, org_id INTEGER,
    inventory_org_id INTEGER, deliver_to_location_id INTEGER,
    actual_arrival_date TEXT, status TEXT
);
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, receipt_id INTEGER, item_id INTEGER,
    qty_received REAL, qty_rejected REAL DEFAULT 0, serial_no TEXT,
    lot_no TEXT, putaway_location_id INTEGER, status TEXT
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_no TEXT,
    ship_from_location_id INTEGER, actual_ship_date TEXT, status TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, delivery_id INTEGER, item_id INTEGER,
    qty REAL, serial_no TEXT, status TEXT
);
CREATE TABLE inventory_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, source_event_key TEXT,
    source_line_id INTEGER
);
"""


def _db():
    conn = new_compat_conn('serial_number.db')
    conn.executescript(_SVC_SCHEMA)
    for _table, ddl in _SVC_MIGRATION.TABLES:
        conn.executescript(ddl)
    conn.execute('INSERT INTO orgs (id, code) VALUES (1, ?)', ['ORG1'])
    conn.execute(
        'INSERT INTO locations (id, name, org_id) VALUES (7, ?, 1)', ['LOC7'])
    conn.commit()
    return conn


def _add_item(conn, item_id=900, tracked=1, receipt=0, issue=0):
    conn.execute(
        'INSERT INTO items (id, serial_tracked, require_on_receipt, '
        'require_on_issue) VALUES (?, ?, ?, ?)',
        [item_id, tracked, receipt, issue])


def _svc(conn):
    return SerialNumberService(MemDS(conn))


def _find(conn, serial_no):
    return MemDS(conn).query(
        'SELECT * FROM serial_numbers WHERE serial_no = ?', [serial_no])


def _txns(conn, serial_id):
    return MemDS(conn).query(
        'SELECT * FROM serial_transactions WHERE serial_id = ? ORDER BY id',
        [serial_id])


# ---------------- 建档 ----------------

def test_create_serial_writes_create_event():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    result = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})

    row = _find(conn, 'SN-001')[0]
    assert row['usage_status'] == 'defined'
    assert row['quality_status'] == 'unrestricted'
    assert row['source_type'] == 'received'
    events = _txns(conn, result['id'])
    assert [e['txn_type'] for e in events] == ['create']
    assert events[0]['usage_to'] == 'defined'


def test_create_serial_rejects_duplicate_key():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    service.create_serial({'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    with pytest.raises(SerialNumberError) as exc:
        service.create_serial(
            {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    assert exc.value.rule == 'SERIAL_DUPLICATE'


def test_create_serial_rejects_untracked_item():
    conn = _db()
    _add_item(conn, tracked=0)
    service = _svc(conn)
    with pytest.raises(SerialNumberError) as exc:
        service.create_serial(
            {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    assert exc.value.rule == 'SERIAL_ITEM_NOT_TRACKED'


# ---------------- 行级录号校验 ----------------

def test_validate_line_serials_requires_exact_count():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    service.create_serial({'item_id': 900, 'org_id': 1, 'serial_no': 'SN-1'})
    service.create_serial({'item_id': 900, 'org_id': 1, 'serial_no': 'SN-2'})
    with pytest.raises(SerialNumberError) as exc:
        service.validate_line_serials(900, 1, 3, ['SN-1', 'SN-2'], 'out')
    assert exc.value.rule == 'SERIAL_COUNT_MISMATCH'


def test_validate_line_serials_rejects_duplicates_in_line():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    service.create_serial({'item_id': 900, 'org_id': 1, 'serial_no': 'SN-1'})
    with pytest.raises(SerialNumberError) as exc:
        service.validate_line_serials(900, 1, 2, ['SN-1', 'SN-1'], 'in')
    assert exc.value.rule == 'SERIAL_DUPLICATE_IN_LINE'


def test_validate_line_serials_out_requires_in_store():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    service.create_serial({'item_id': 900, 'org_id': 1, 'serial_no': 'SN-1'})
    with pytest.raises(SerialNumberError) as exc:
        service.validate_line_serials(900, 1, 1, ['SN-1'], 'out')
    assert exc.value.rule == 'SERIAL_NOT_AVAILABLE'


def test_validate_line_serials_untracked_item_must_be_empty():
    conn = _db()
    _add_item(conn, tracked=0)
    service = _svc(conn)
    with pytest.raises(SerialNumberError) as exc:
        service.validate_line_serials(900, 1, 1, ['SN-1'], 'in')
    assert exc.value.rule == 'SERIAL_ITEM_NOT_TRACKED'


# ---------------- 状态白名单 ----------------

def test_change_status_follows_whitelist():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_status(serial['id'], 'in_stores', '收货')
    service.change_status(serial['id'], 'issued', '领用')
    result = service.change_status(serial['id'], 'shipped', '发运')
    assert result['to_status'] == 'shipped'
    assert _find(conn, 'SN-001')[0]['shipped_at']


def test_change_status_rejects_illegal_jump():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    with pytest.raises(SerialNumberError) as exc:
        service.change_status(serial['id'], 'shipped', '跳步')
    assert exc.value.rule == 'SERIAL_STATUS_TRANSITION_INVALID'


def test_scrapped_is_terminal():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_status(serial['id'], 'scrapped', '报废')
    with pytest.raises(SerialNumberError) as exc:
        service.change_status(serial['id'], 'in_stores', '复活')
    assert exc.value.rule == 'SERIAL_STATUS_TRANSITION_INVALID'
    assert _find(conn, 'SN-001')[0]['scrapped_at']


# ---------------- 反冲 / 追溯 ----------------

def test_reverse_serial_event_rolls_back_status_without_deleting_link():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_status(serial['id'], 'in_stores', '收货')
    conn.execute(
        'INSERT INTO inventory_transactions (id, source_event_key, source_line_id) '
        'VALUES (42, ?, 1)', ['receipt:1:post'])
    MemDS(conn).execute(
        'INSERT INTO serial_transactions (serial_id, inventory_transaction_id, '
        'txn_type, txn_date, location_to_id, usage_from, usage_to, doc_type, '
        'doc_id, line_id) VALUES (?, 42, ?, ?, 7, ?, ?, ?, 1, 1)',
        [serial['id'], 'receive', '2026-11-01 10:00:00', 'defined', 'in_stores',
         'receipt'])
    MemDS(conn).execute(
        'INSERT INTO document_serial_links (doc_type, doc_id, line_id, serial_id, '
        'direction) VALUES (?, 1, 1, ?, ?)',
        ['receipt', serial['id'], 'in'])

    result = service.reverse_serial_event(42)
    assert result['reversed'] == 1
    assert _find(conn, 'SN-001')[0]['usage_status'] == 'defined'
    assert MemDS(conn).query(
        'SELECT COUNT(*) AS cnt FROM document_serial_links')[0]['cnt'] == 1
    adjust = [e for e in _txns(conn, serial['id']) if e['txn_type'] == 'adjust']
    assert len(adjust) == 1
    assert adjust[0]['usage_to'] == 'defined'


def test_trace_serial_returns_timeline_and_documents_across_orgs():
    conn = _db()
    _add_item(conn)
    conn.execute('INSERT INTO orgs (id, code) VALUES (2, ?)', ['ORG2'])
    _svc(conn).create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    _svc(conn).create_serial(
        {'item_id': 900, 'org_id': 2, 'serial_no': 'SN-001'})

    result = _svc(conn).trace_serial('SN-001')
    assert result['serial_no'] == 'SN-001'
    assert {m['org_id'] for m in result['matches']} == {1, 2}
    assert all(len(m['transactions']) == 1 for m in result['matches'])

    scoped = _svc(conn).trace_serial('SN-001', org_id=1)
    assert [m['org_id'] for m in scoped['matches']] == [1]


# ---------------- P6b：质量状态 / 退货 / 仅发货建档 ----------------

def test_change_quality_status_only_touches_quality_axis():
    conn = _db()
    _add_item(conn)
    serial = _svc(conn).create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})

    result = _svc(conn).change_quality_status(
        serial['id'], 'inspection', '质检中')
    row = _find(conn, 'SN-001')[0]
    assert result['to'] == 'inspection'
    assert row['quality_status'] == 'inspection'
    assert row['usage_status'] == 'defined'

    events = [e for e in _txns(conn, serial['id'])
              if e['txn_type'] == 'status_change']
    assert events[-1]['quality_from'] == 'unrestricted'
    assert events[-1]['quality_to'] == 'inspection'


def test_change_quality_status_rejects_unknown_value_and_scrapped():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})

    with pytest.raises(SerialNumberError) as exc:
        service.change_quality_status(serial['id'], 'frozen')
    assert exc.value.rule == 'SERIAL_QUALITY_STATUS_INVALID'

    service.change_status(serial['id'], 'scrapped', '报废')
    with pytest.raises(SerialNumberError) as exc:
        service.change_quality_status(serial['id'], 'unrestricted')
    assert exc.value.rule == 'SERIAL_STATUS_TRANSITION_INVALID'


def test_change_quality_status_release_requires_override():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_quality_status(serial['id'], 'blocked', '冻结')

    with pytest.raises(SerialNumberError) as exc:
        service.change_quality_status(serial['id'], 'unrestricted', '解冻放行')
    assert exc.value.rule == 'QUALITY_OVERRIDE_FORBIDDEN'
    assert _find(conn, 'SN-001')[0]['quality_status'] == 'blocked'


def test_change_quality_status_override_requires_reason():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_quality_status(serial['id'], 'inspection', '质检中')

    with pytest.raises(SerialNumberError) as exc:
        service.change_quality_status(
            serial['id'], 'unrestricted', '放行',
            doc={'has_override': True, 'user_id': 1})
    assert exc.value.rule == 'QUALITY_OVERRIDE_REASON_REQUIRED'

    result = service.change_quality_status(
        serial['id'], 'unrestricted', '客户特批放行',
        doc={'has_override': True, 'user_id': 1})
    assert result['to'] == 'unrestricted'
    assert _find(conn, 'SN-001')[0]['quality_status'] == 'unrestricted'


def test_change_quality_status_release_with_accepted_inspection():
    conn = _db()
    conn.execute('CREATE TABLE inspections (id INTEGER PRIMARY KEY, '
                 'serial_id INTEGER, status TEXT)')
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_quality_status(serial['id'], 'inspection', '质检中')
    conn.execute("INSERT INTO inspections (id, serial_id, status) "
                 "VALUES (1, ?, 'accepted')", [serial['id']])

    result = service.change_quality_status(
        serial['id'], 'unrestricted', '检验合格')
    assert result['to'] == 'unrestricted'


def test_return_serial_moves_issued_to_returned_then_in_stores():
    conn = _db()
    _add_item(conn)
    service = _svc(conn)
    serial = service.create_serial(
        {'item_id': 900, 'org_id': 1, 'serial_no': 'SN-001'})
    service.change_status(serial['id'], 'in_stores', '入库')
    service.change_status(serial['id'], 'issued', '领用')

    returned = service.return_serial(serial['id'], reason='客户退回')
    assert returned['to_status'] == 'returned'
    assert _find(conn, 'SN-001')[0]['usage_status'] == 'returned'

    stored = service.return_serial(
        serial['id'], location_id=7, to_stores=True, reason='退回入库')
    assert stored['to_status'] == 'in_stores'
    assert _find(conn, 'SN-001')[0]['current_location_id'] == 7
    assert [e['txn_type'] for e in _txns(conn, serial['id'])][-2:] == [
        'return', 'return']


def test_issue_created_shipment_creates_serials_on_register(monkeypatch):
    conn = _db()
    _add_item(conn, tracked=1, receipt=0, issue=1)
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "actual_ship_date, status) VALUES (1, ?, 7, ?, 'draft')",
        ['DN-001', '2026-11-04'])
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, serial_no, '
        "status) VALUES (10, 1, 900, 2, NULL, 'open')")
    service = _svc(conn)

    # D1 默认 block 阻断零号发运；仅发货建档链路需显式放行到 warn 才可走
    monkeypatch.setattr(service, '_param', lambda code, org_id: 'warn')
    service.precheck_shipment(1)
    result = service.register_shipment(1)

    rows = MemDS(conn).query(
        'SELECT * FROM serial_numbers ORDER BY serial_no')
    assert result['registered'] == 2
    assert len(rows) == 2
    assert {row['usage_status'] for row in rows} == {'shipped'}
    assert {row['source_type'] for row in rows} == {'issue_created'}
    assert MemDS(conn).query(
        'SELECT COUNT(*) AS cnt FROM document_serial_links')[0]['cnt'] == 2


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
