# -*- coding: utf-8 -*-
"""HU 表结构 / 状态迁移 / 约束迁移 / 只读视图 / 主档服务（spec §11.2-§11.6 / §11.16.2）。

合并自 test_hu_document_link_view.py / test_hu_schema.py /
test_hu_constraints_migration.py / test_hu_service.py，断言原样保留。

ALLOW_RAW_SQL: 本文件必须用原生 DDL / PRAGMA / 视图 SQL 断言表结构、索引
与约束，并直接构造双父 / 重复事件脏数据核对清障结果；Factory 无法表达这些
结构，故按文件显式放行（仅豁免本文件）。
"""

import importlib
import sqlite3

import pytest
import yaml

pytestmark = pytest.mark.unit

from meta.services.handling_unit_service import (  # noqa: E402
    HandlingUnitError,
    HandlingUnitService,
)
from meta.tests.hu_test_doubles import (  # noqa: E402
    SCHEMA,
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)
from meta.tests.service.hu.test_hu_links_posting_all import (  # noqa: E402
    LINK_DDL,
    LINK_INDEX,
    enable_links,
)

V220 = importlib.import_module('meta.migrations.v220__document_hu_link_view')
HU_MIGRATION = importlib.import_module('meta.migrations.v211__handling_unit')
STATUS_MIGRATION = importlib.import_module(
    'meta.migrations.v217__handling_unit_status')

VIEW = V220.VIEW_NAME
SCHEMA_PATH = (
    __import__('pathlib').Path(__file__).resolve().parents[3]
    / 'schemas' / 'document_hu_link_view.yaml')

_MIGRATION = importlib.import_module('meta.migrations.v211__handling_unit')
_STATUS_MIGRATION = importlib.import_module(
    'meta.migrations.v217__handling_unit_status')

REQUIRED = {
    'handling_units': {
        'hu_no', 'hu_type', 'packaging_item_id', 'org_id', 'location_id',
        'parent_hu_id', 'root_hu_id', 'status', 'is_reusable', 'cycle_no',
        'gross_weight', 'tare_weight', 'net_weight', 'volume', 'uom_id',
        'source_doc_type', 'source_doc_id', 'sealed_at', 'shipped_at',
        'voided_at', 'remark', 'created_at', 'updated_at',
    },
    'handling_unit_items': {
        'hu_id', 'content_type', 'item_id', 'batch_id', 'serial_id',
        'child_hu_id', 'qty', 'uom_id', 'created_at',
    },
    'hu_transactions': {
        'hu_id', 'serial_id', 'child_hu_id', 'txn_type', 'from_hu_id',
        'to_hu_id', 'from_location_id', 'to_location_id', 'doc_type',
        'doc_id', 'line_id', 'txn_at', 'remark', 'created_at',
    },
}

_V423 = importlib.import_module('meta.migrations.v423__hu_ssot_constraints')

VALID_SSCC = '123456789012345675'
INVALID_SSCC = '123456789012345670'


# ----------------------------------------------------------------------
# 单据 ↔ 容器只读视图（v220 / spec §11.16.2）
# ----------------------------------------------------------------------
def _add_hu(conn, hu_id, hu_no, status='open', org_id=1, location_id=7):
    conn.execute(
        'INSERT INTO handling_units (id, hu_no, hu_type, org_id, location_id, '
        'status) VALUES (?, ?, ?, ?, ?, ?)',
        [hu_id, hu_no, 'carton', org_id, location_id, status])


def _add_link(conn, doc_type, doc_id, hu_id, line_id=1, direction='in',
              link_type='packed', qty=1):
    conn.execute(
        'INSERT INTO document_hu_links (doc_type, doc_id, line_id, hu_id, '
        'direction, link_type, tentative, qty, org_id, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 0, ?, 1, '2026-11-05 10:00:00')",
        [doc_type, doc_id, line_id, hu_id, direction, link_type, qty])


def _create_view(conn):
    conn.execute('CREATE VIEW %s AS\n%s' % (VIEW, V220.VIEW_SQL))


def _row(conn, sql, params=()):
    cursor = conn.execute(sql, params)
    columns = [item[0] for item in cursor.description]
    row = cursor.fetchone()
    return dict(zip(columns, row)) if row else None


def test_columns_and_yaml_definition_match():
    conn = build_db()
    enable_links(conn)
    _create_view(conn)

    columns = [row[1] for row in
               conn.execute('PRAGMA table_info(%s)' % VIEW).fetchall()]
    assert columns == V220.EXPECTED_COLUMNS
    assert len(columns) == 19

    definition = yaml.safe_load(SCHEMA_PATH.read_text(encoding='utf-8'))
    assert definition['object_type'] == 'view'
    assert definition['table_name'] == VIEW
    assert definition['view_definition'].strip() == V220.VIEW_SQL.strip()


def test_receipt_projects_doc_no_date_and_line_no():
    conn = build_db()
    enable_links(conn)
    _create_view(conn)

    conn.execute(
        "INSERT INTO receipts (id, receipt_no, org_id, status, receipt_date) "
        "VALUES (1, 'RC-1', 1, 'posted', '2026-11-01')")
    conn.execute(
        "INSERT INTO receipt_lines (id, receipt_id, line_no, item_id, "
        "qty_received, status) VALUES (10, 1, '10', 900, 1, 'posted')")
    _add_hu(conn, 1, 'HU-R', status='sealed')
    _add_link(conn, 'receipt', 1, 1, line_id=10)

    row = _row(conn, 'SELECT * FROM %s WHERE doc_type = ? AND doc_id = ?' % VIEW,
               ['receipt', 1])
    assert row['doc_no'] == 'RC-1'
    assert row['doc_date'] == '2026-11-01'
    assert row['line_no'] == '10'
    assert row['doc_status'] == 'posted'
    assert row['hu_no'] == 'HU-R'
    assert row['hu_status'] == 'sealed'
    assert row['direction'] == 'in'


def test_shipment_falls_back_to_line_id_and_planned_date():
    conn = build_db()
    enable_links(conn)
    _create_view(conn)

    conn.execute(
        "INSERT INTO shipments (id, delivery_no, ship_from_location_id, "
        "status, planned_ship_date) VALUES (2, 'DN-1', 7, 'confirmed', "
        "'2026-11-02')")
    _add_hu(conn, 2, 'HU-S')
    _add_link(conn, 'shipment', 2, 2, line_id=3, direction='out',
              link_type='shipped')

    row = _row(conn, 'SELECT * FROM %s WHERE doc_type = ? AND doc_id = ?' % VIEW,
               ['shipment', 2])
    assert row['doc_no'] == 'DN-1'
    assert row['doc_date'] == '2026-11-02'
    assert row['line_no'] == '3'
    assert row['direction'] == 'out'

    conn.execute(
        "UPDATE shipments SET actual_ship_date = '2026-11-03' WHERE id = 2")
    row = _row(conn, 'SELECT * FROM %s WHERE doc_id = 2' % VIEW)
    assert row['doc_date'] == '2026-11-03'


def test_transfer_projects_transfer_order_no_and_line_no():
    conn = build_db()
    enable_links(conn)
    _create_view(conn)

    conn.execute(
        "INSERT INTO transfer_orders (id, transfer_order_no, from_org_id, "
        "to_org_id, status, transfer_date) VALUES (3, 'TR-1', 1, 2, 'posted', "
        "'2026-11-04')")
    conn.execute(
        "INSERT INTO transfer_order_lines (id, transfer_order_id, line_no, "
        "item_id, qty, status) VALUES (20, 3, '20', 900, 5, 'posted')")
    _add_hu(conn, 3, 'HU-T')
    _add_link(conn, 'transfer_order', 3, 3, line_id=20, direction='out')

    row = _row(conn, 'SELECT * FROM %s WHERE doc_type = ? AND doc_id = ?' % VIEW,
               ['transfer_order', 3])
    assert row['doc_no'] == 'TR-1'
    assert row['doc_date'] == '2026-11-04'
    assert row['line_no'] == '20'


def test_hu_id_in_filter_covers_subtree():
    conn = build_db()
    enable_links(conn)
    _create_view(conn)

    for hu_id, hu_no in ((1, 'HU-P'), (2, 'HU-C1'), (3, 'HU-C2')):
        _add_hu(conn, hu_id, hu_no)
    _add_link(conn, 'receipt', 1, 2, line_id=1)
    _add_link(conn, 'receipt', 1, 3, line_id=2)

    rows = conn.execute(
        'SELECT hu_no, line_no FROM %s WHERE hu_id IN (?, ?) ORDER BY hu_id'
        % VIEW, [2, 3]).fetchall()
    assert [row[0] for row in rows] == ['HU-C1', 'HU-C2']
    assert _row(conn, 'SELECT * FROM %s WHERE hu_id = ?' % VIEW, [1]) is None


def _file_db(path):
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.executescript(SCHEMA)
    for _table, ddl in HU_MIGRATION.TABLES:
        conn.executescript(ddl)
    for _table, _name, ddl in HU_MIGRATION.INDEXES:
        conn.execute(ddl)
    STATUS_MIGRATION._rebuild(conn, STATUS_MIGRATION.NEW_DDL)
    conn.executescript(LINK_DDL)
    conn.execute(LINK_INDEX)
    conn.commit()
    return conn


def test_migration_lifecycle_idempotent_and_rollback(tmp_path):
    db_path = tmp_path / 'view.db'
    conn = _file_db(db_path)
    conn.close()

    assert V220.migrate(db_path) is True
    assert V220.verify(db_path) is True
    assert V220.migrate(db_path) is True

    assert V220.rollback(db_path) is True
    assert V220.verify(db_path) is False


def test_migration_skips_without_base_tables(tmp_path):
    db_path = tmp_path / 'empty.db'
    sqlite3.connect(str(db_path)).close()

    assert V220.migrate(db_path) is True
    assert V220.verify(db_path) is True
    rows = sqlite3.connect(str(db_path)).execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'view' AND name = ?",
        [VIEW]).fetchall()
    assert rows == []


# ----------------------------------------------------------------------
# 包装容器表结构 / 迁移（spec §11.2 / §11.6）
# ----------------------------------------------------------------------
def _columns(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def test_tables_and_columns_exist():
    from meta.tests.hu_test_doubles import build_db
    conn = build_db()
    for table, cols in REQUIRED.items():
        assert _columns(conn, table) >= cols, table


def test_all_indexes_exist():
    from meta.tests.hu_test_doubles import build_db
    conn = build_db()
    names = {row[1] for row in conn.execute(
        "SELECT * FROM sqlite_master WHERE type='index'").fetchall()}
    for _table, name, _sql in _MIGRATION.INDEXES:
        assert name in names


def test_hu_no_unique_per_org():
    from meta.tests.hu_test_doubles import build_db, service
    conn = build_db()
    svc = service(conn)
    svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})
    with pytest.raises(Exception):
        service(conn).create_hu({'hu_no': 'HU-001', 'org_id': 1})
    # 跨组织允许同号
    service(conn).create_hu({'hu_no': 'HU-001', 'org_id': 2})


def test_serial_can_only_be_in_one_hu():
    from meta.tests.hu_test_doubles import add_item, add_serial, build_db, service
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu1 = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    hu2 = svc.create_hu({'hu_no': 'HU-002', 'org_id': 1, 'location_id': 7})
    svc.pack(hu1['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            'INSERT INTO handling_unit_items (hu_id, content_type, item_id, '
            'serial_id, qty, created_at) VALUES (?, ?, ?, ?, 1, ?)',
            [hu2['id'], 'material', 900, serial_id, '2026-11-04 10:00:00'])


def test_migration_migrate_and_verify(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        'CREATE TABLE receipt_lines (id INTEGER PRIMARY KEY);'
        'CREATE TABLE shipment_lines (id INTEGER PRIMARY KEY);')
    conn.close()
    assert _MIGRATION.migrate(db_path, skip_backup=True) is True
    assert _MIGRATION.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        # 单据行可选装箱列由迁移补齐
        assert 'hu_no' in _columns(conn, 'receipt_lines')
        assert 'hu_type' in _columns(conn, 'receipt_lines')
    finally:
        conn.close()


def test_status_fields_marked_immutable():
    """hu_no / status 等 8 个状态字段标 immutable（P1-3）。"""
    import yaml
    from pathlib import Path
    from meta.core.yaml_loader import get_yaml_schema_dir
    data = yaml.safe_load(
        (Path(get_yaml_schema_dir()) / 'handling_unit.yaml')
        .read_text(encoding='utf-8'))
    fields = {field['id']: field for field in data['fields']}
    for name in ('hu_no', 'status', 'parent_hu_id', 'root_hu_id', 'cycle_no',
                 'sealed_at', 'shipped_at', 'voided_at'):
        assert fields[name]['semantics']['immutable'] is True, name


def _status_sql(conn):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='handling_units'"
    ).fetchone()
    return row[0]


def test_status_migration_rebuilds_to_six_states(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    for _table, ddl in _MIGRATION.TABLES:
        conn.executescript(ddl)
    conn.execute(
        "INSERT INTO handling_units (hu_no, hu_type, org_id, status) "
        "VALUES ('HU-1', 'carton', 1, 'sealed')")
    conn.commit()
    conn.close()

    assert _STATUS_MIGRATION.migrate(db_path, skip_backup=True) is True
    assert _STATUS_MIGRATION.verify(db_path) is True
    assert _STATUS_MIGRATION.migrate(db_path, skip_backup=True) is True

    conn = sqlite3.connect(str(db_path))
    try:
        sql = _status_sql(conn)
        assert 'planned' in sql and 'in_transit' in sql
        assert conn.execute(
            "SELECT status FROM handling_units WHERE hu_no='HU-1'").fetchone()[0] \
            == 'sealed'
        conn.execute(
            "INSERT INTO handling_units (hu_no, hu_type, org_id, status) "
            "VALUES ('HU-2', 'carton', 1, 'in_transit')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO handling_units (hu_no, hu_type, org_id, status) "
                "VALUES ('HU-3', 'carton', 1, 'unknown')")
        conn.rollback()
        names = {row[1] for row in conn.execute(
            "SELECT * FROM sqlite_master WHERE type='index'").fetchall()}
        for name in ('uq_hu_no', 'idx_hu_parent', 'idx_hu_root',
                     'idx_hu_location', 'idx_hu_status'):
            assert name in names
    finally:
        conn.close()


def test_status_rollback_merges_transit_back_to_sealed(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    for _table, ddl in _MIGRATION.TABLES:
        conn.executescript(ddl)
    conn.execute(
        "INSERT INTO handling_units (hu_no, hu_type, org_id, status) "
        "VALUES ('HU-1', 'carton', 1, 'sealed')")
    conn.commit()
    conn.close()
    assert _STATUS_MIGRATION.migrate(db_path, skip_backup=True) is True

    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO handling_units (hu_no, hu_type, org_id, status, shipped_at) "
        "VALUES ('HU-T', 'carton', 1, 'in_transit', '2026-11-05 10:00:00')")
    conn.commit()
    conn.close()

    assert _STATUS_MIGRATION.rollback(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        sql = _status_sql(conn)
        assert 'in_transit' not in sql and 'planned' not in sql
        row = conn.execute(
            "SELECT status, shipped_at FROM handling_units WHERE hu_no='HU-T'"
        ).fetchone()
        assert row[0] == 'sealed' and row[1] is None
    finally:
        conn.close()


# ----------------------------------------------------------------------
# v423 HU 约束迁移回归（Phase 3，spec FR-002/FR-015、TR-002）
# ----------------------------------------------------------------------
def _index_exists(conn, name):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?",
        (name,)).fetchone()
    return row is not None


def test_clear_duplicate_event_keys_then_unique_index():
    conn = build_db()
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-M1', 'org_id': 1})
    conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, event_key) '
        "VALUES (?, 'move', '2026-01-01 00:00:00', 'dup-key')", [hu['id']])
    conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, event_key) '
        "VALUES (?, 'move', '2026-01-01 00:00:01', 'dup-key')", [hu['id']])
    conn.commit()

    result = _V423.enforce(conn)
    conn.commit()

    kept = conn.execute(
        "SELECT COUNT(*) FROM hu_transactions WHERE event_key = 'dup-key'"
    ).fetchone()[0]
    assert kept == 1
    assert result['cleared']['duplicate_event_keys'] == 1
    assert _index_exists(conn, 'uq_hu_txn_event_key')
    exceptions = conn.execute(
        "SELECT COUNT(*) FROM hu_exceptions WHERE error_code = 'DUPLICATE_EVENT'"
    ).fetchone()[0]
    assert exceptions >= 1


def test_clear_duplicate_reversals_then_unique_index():
    conn = build_db()
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-M2', 'org_id': 1})
    conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, '
        "reversal_of_hu_transaction_id) VALUES (?, 'seal', "
        "'2026-01-01 00:00:00', 999)", [hu['id']])
    conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, '
        "reversal_of_hu_transaction_id) VALUES (?, 'seal', "
        "'2026-01-01 00:00:01', 999)", [hu['id']])
    conn.commit()

    result = _V423.enforce(conn)
    conn.commit()

    pointed = conn.execute(
        'SELECT COUNT(*) FROM hu_transactions '
        'WHERE reversal_of_hu_transaction_id = 999').fetchone()[0]
    assert pointed == 1
    assert result['cleared']['duplicate_reversals'] == 1
    assert _index_exists(conn, 'uq_hu_txn_reversal_of')
    exceptions = conn.execute(
        'SELECT COUNT(*) FROM hu_exceptions '
        "WHERE error_code = 'DUPLICATE_REVERSAL'").fetchone()[0]
    assert exceptions >= 1


def test_clear_dual_parent_keeps_earliest_and_single_parent_index():
    conn = build_db()
    svc = service(conn)
    parent1 = svc.create_hu({'hu_no': 'HU-M3-P1', 'org_id': 1})
    parent2 = svc.create_hu({'hu_no': 'HU-M3-P2', 'org_id': 1})
    child = svc.create_hu({'hu_no': 'HU-M3-C', 'org_id': 1})
    for parent in (parent1, parent2):
        conn.execute(
            'INSERT INTO handling_unit_items (hu_id, content_type, child_hu_id, qty) '
            "VALUES (?, 'hu', ?, 0)", [parent['id'], child['id']])
    conn.commit()

    result = _V423.enforce(conn)
    conn.commit()

    rows = ds(conn).query(
        'SELECT * FROM handling_unit_items WHERE child_hu_id = ?',
        [child['id']])
    assert len(rows) == 1
    assert rows[0]['hu_id'] == parent1['id']
    child_row = ds(conn).query('SELECT * FROM handling_units WHERE id = ?',
                               [child['id']])[0]
    assert child_row['parent_hu_id'] == parent1['id']
    assert child_row['root_hu_id'] == parent1['id']
    assert result['cleared']['dual_parent'] == 1
    assert _index_exists(conn, 'uq_hu_child_single_parent')


def test_enforce_is_idempotent():
    conn = build_db()
    first = _V423.enforce(conn)
    second = _V423.enforce(conn)
    conn.commit()
    assert len(first['indexes_created']) == 3
    assert second['indexes_created'] == []
    for name, _table, _column, _predicate in _V423.INDEXES:
        assert _index_exists(conn, name)


# ----------------------------------------------------------------------
# HandlingUnitService 主档 / 装箱 / 状态机（spec §11.3 / §11.4）
# ----------------------------------------------------------------------
def test_create_hu_writes_create_event():
    conn = build_db()
    svc = service(conn)
    result = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})

    row = ds(conn).query('SELECT * FROM handling_units WHERE id = ?',
                         [result['id']])[0]
    assert row['status'] == 'open'
    assert row['root_hu_id'] == result['id']
    assert row['cycle_no'] == 1
    events = ds(conn).query(
        'SELECT txn_type, to_hu_id FROM hu_transactions WHERE hu_id = ?',
        [result['id']])
    assert [e['txn_type'] for e in events] == ['create']


def test_create_hu_rejects_duplicate_no():
    conn = build_db()
    service(conn).create_hu({'hu_no': 'HU-001', 'org_id': 1})
    with pytest.raises(HandlingUnitError) as exc:
        service(conn).create_hu({'hu_no': 'HU-001', 'org_id': 1})
    assert exc.value.rule == 'HU_NO_DUPLICATE'


def test_create_hu_sscc_checksum():
    conn = build_db()
    service(conn).create_hu({'hu_no': VALID_SSCC, 'org_id': 1})
    with pytest.raises(HandlingUnitError) as exc:
        service(conn).create_hu({'hu_no': INVALID_SSCC, 'org_id': 1})
    assert exc.value.rule == 'HU_SSCC_CHECKSUM_INVALID'


def test_pack_serial_content_and_location():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})

    result = svc.pack(hu['id'], [{'content_type': 'material',
                                 'serial_id': serial_id}])
    contents = svc.hu_contents('HU-001', org_id=1)
    assert result['location_id'] == 7
    assert contents['hu']['location_id'] == 7
    assert len(contents['items']) == 1
    assert contents['items'][0]['serial_no'] == 'SN-001'
    assert contents['items'][0]['qty'] == 1


def test_pack_rejects_serial_not_in_stores():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn, status='defined', location_id=None)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'serial_id': serial_id}])
    assert exc.value.rule == 'HU_SERIAL_NOT_IN_STORES'


def test_pack_rejects_serial_already_packed():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu1 = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    hu2 = svc.create_hu({'hu_no': 'HU-002', 'org_id': 1, 'location_id': 7})
    svc.pack(hu1['id'], [{'serial_id': serial_id}])
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu2['id'], [{'serial_id': serial_id}])
    assert exc.value.rule == 'HU_SERIAL_ALREADY_PACKED'


def test_pack_rejects_location_mismatch():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn, location_id=8)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'serial_id': serial_id}])
    assert exc.value.rule == 'HU_CONTENT_LOCATION_MISMATCH'


def test_pack_rejects_serial_other_org():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn, org_id=2, location_id=9)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'serial_id': serial_id}])
    assert exc.value.rule == 'HU_ORG_MISMATCH'


def test_seal_requires_content_and_location():
    conn = build_db()
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})
    with pytest.raises(HandlingUnitError) as exc:
        svc.seal(hu['id'])
    assert exc.value.rule == 'HU_CONTENT_EMPTY'


def test_seal_infers_location_from_serial():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})
    svc.pack(hu['id'], [{'serial_id': serial_id}])

    result = svc.seal(hu['id'])
    assert result['status'] == 'sealed'
    assert result['location_id'] == 7
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(hu['id'], [{'serial_id': add_serial(conn, serial_no='SN-002')}])
    assert exc.value.rule == 'HU_STATUS_INVALID'


def test_unseal_returns_open():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    svc.seal(hu['id'])
    assert svc.unseal(hu['id'])['status'] == 'open'


def test_reuse_requires_reusable_and_empty():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    plain = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})
    svc.pack(plain['id'], [{'serial_id': serial_id}])
    svc.seal(plain['id'])
    with pytest.raises(HandlingUnitError) as exc:
        svc.reuse(plain['id'])
    assert exc.value.rule == 'HU_NOT_REUSABLE'

    reusable = svc.create_hu({'hu_no': 'HU-002', 'org_id': 1,
                              'location_id': 7, 'is_reusable': True})
    svc.ds.execute(
        "INSERT INTO handling_unit_items (hu_id, content_type, item_id, qty, "
        "created_at) VALUES (?, 'material', 900, 1, 'now')", [reusable['id']])
    svc.seal(reusable['id'])
    with pytest.raises(HandlingUnitError) as exc:
        service(conn).reuse(reusable['id'])
    assert exc.value.rule == 'HU_NOT_EMPTY'


def test_reuse_reusable_empty_increments_cycle():
    conn = build_db()
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7,
                        'is_reusable': True,
                        'source_doc_type': 'manual'})
    svc.ds.execute(
        "INSERT INTO handling_unit_items (hu_id, content_type, item_id, qty, "
        "created_at) VALUES (?, 'material', 900, 1, 'now')", [hu['id']])
    svc.seal(hu['id'])
    svc.unseal(hu['id'])
    svc.unpack(hu['id'])
    result = svc.reuse(hu['id'])
    assert result['status'] == 'open'
    assert result['cycle_no'] == 2


def test_void_requires_empty():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    with pytest.raises(HandlingUnitError) as exc:
        svc.void_hu(hu['id'])
    assert exc.value.rule == 'HU_NOT_EMPTY'

    svc.unpack(hu['id'])
    assert svc.void_hu(hu['id'], '测试作废')['status'] == 'void'


def test_pack_child_rejects_cycle():
    conn = build_db()
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    child = svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7})
    svc.ds.execute(
        "INSERT INTO handling_unit_items (hu_id, content_type, item_id, qty, "
        "created_at) VALUES (?, 'material', 900, 1, 'now')", [child['id']])
    svc.seal(child['id'])
    svc.pack(parent['id'], [{'child_hu_id': child['id']}])
    svc.seal(parent['id'])
    svc.unseal(child['id'])
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(child['id'], [{'child_hu_id': parent['id']}])
    assert exc.value.rule == 'HU_PARENT_CYCLE'


def test_pack_child_requires_sealed():
    conn = build_db()
    svc = service(conn)
    parent = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    child = svc.create_hu({'hu_no': 'HU-C', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError) as exc:
        svc.pack(parent['id'], [{'child_hu_id': child['id']}])
    assert exc.value.rule == 'HU_CHILD_STATUS_INVALID'