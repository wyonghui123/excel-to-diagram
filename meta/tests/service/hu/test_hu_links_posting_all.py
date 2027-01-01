# -*- coding: utf-8 -*-
"""HU 单据关联 / 收货发运过账 / 调拨 / 拆箱留痕（spec §11.5 / §11.15）。

合并自 test_hu_document_links.py / test_hu_posting.py / test_hu_transfer.py /
test_hu_unpack_trace.py，断言原样保留。

ALLOW_RAW_SQL: 测试替身直接造假单据、关系表与调拨单夹具，Factory 尚无对应支持；
仅豁免本文件。
"""

import importlib
import pathlib
import sqlite3

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

from meta.services.handling_unit_service import (  # noqa: E402
    HandlingUnitError,
    HandlingUnitService,
    document_links_ready,
)
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    link_receipt_serial,
    service,
)

LINK_DDL = """
CREATE TABLE IF NOT EXISTS document_hu_links (
    id INTEGER PRIMARY KEY,
    doc_type TEXT NOT NULL,
    doc_id INTEGER NOT NULL,
    line_id INTEGER,
    hu_id INTEGER NOT NULL,
    direction TEXT NOT NULL,
    link_type TEXT NOT NULL DEFAULT 'packed',
    tentative INTEGER NOT NULL DEFAULT 0,
    qty REAL,
    org_id INTEGER,
    created_at TEXT NOT NULL,
    created_by TEXT,
    updated_at TEXT,
    remark TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

LINK_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_document_hu_link ON document_hu_links(
    doc_type, doc_id, COALESCE(line_id, 0), hu_id, direction)
"""


def enable_links(conn):
    ds(conn).execute(LINK_DDL)
    ds(conn).execute(LINK_INDEX)
    assert document_links_ready(ds(conn))


def links_receipt_with_hu(conn, hu_no='HU-R'):
    ds(conn).execute(
        "INSERT INTO receipts (id, receipt_no, org_id, status) "
        "VALUES (1, 'RC-1', 1, 'posted')")
    ds(conn).execute(
        "INSERT INTO receipt_lines (id, receipt_id, item_id, qty_received, "
        "qty_rejected, hu_no, hu_type, putaway_location_id, status) "
        "VALUES (1, 1, 900, 1, 0, ?, 'carton', 7, 'open')", [hu_no])
    serial_id = add_serial(conn)
    ds(conn).execute(
        "INSERT INTO document_serial_links (doc_type, doc_id, line_id, "
        "serial_id, direction, created_at) "
        "VALUES ('receipt', 1, 1, ?, 'in', CURRENT_TIMESTAMP)", [serial_id])
    return serial_id


def _shipment_with_hu(conn, hu_no='HU-R', qty=1, lines=1):
    ds(conn).execute(
        "INSERT INTO shipments (id, delivery_no, ship_from_location_id, status) "
        "VALUES (1, 'DN-1', 7, 'confirmed')")
    for idx in range(1, lines + 1):
        ds(conn).execute(
            "INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, "
            "status) VALUES (?, 1, ?, ?, ?, 'confirmed')",
            [idx, 900 + idx - 1, qty, hu_no])


# --- 单据 ↔ 包装容器关系桥表（v216 / spec §11.15 D17-D19） ---


def test_pack_receipt_writes_link_and_forward_query():
    conn = build_db()
    add_item(conn)
    links_receipt_with_hu(conn)
    enable_links(conn)
    svc = service(conn)

    result = svc.pack_receipt(1)

    assert result['packed'] == 1
    links = svc.document_hus('receipt', 1)
    assert len(links) == 1
    link = links[0]
    assert link['hu_no'] == 'HU-R' and link['direction'] == 'in'
    assert link['link_type'] == 'packed' and link['qty'] == 1
    assert len(svc.hu_documents(link['hu_id'])) == 1


def test_ship_advances_link_to_shipped_and_reverse_steps_back():
    conn = build_db()
    add_item(conn)
    links_receipt_with_hu(conn)
    enable_links(conn)
    _shipment_with_hu(conn)
    svc = service(conn)

    svc.pack_receipt(1)
    hu = ds(conn).query(
        'SELECT id FROM handling_units WHERE hu_no = ?', ['HU-R'])[0]
    shipped = svc.ship_shipment(1)

    assert shipped['shipped'] == 1
    out_links = [row for row in svc.hu_documents(hu['id'])
                 if row['direction'] == 'out']
    assert out_links and out_links[0]['link_type'] == 'shipped'

    svc.reverse_document('shipment', 1)

    out_links = [row for row in svc.hu_documents(hu['id'])
                 if row['direction'] == 'out']
    assert out_links[0]['link_type'] == 'packed'


def test_pack_line_supports_one_line_multi_hu_with_qty_guard():
    conn = build_db()
    add_item(conn)
    enable_links(conn)
    _shipment_with_hu(conn, hu_no='', qty=10, lines=1)
    svc = service(conn)
    hu_a = svc.create_hu({'hu_no': 'HU-A', 'org_id': 1, 'location_id': 7})
    hu_b = svc.create_hu({'hu_no': 'HU-B', 'org_id': 1, 'location_id': 7})

    first = svc.pack_line('shipment', 1, 1, hu_a['id'], qty=4)
    second = svc.pack_line('shipment', 1, 1, hu_b['id'], qty=6)

    assert first['qty'] == 4 and second['qty'] == 6
    links = svc.hu_documents(hu_a['id']) + svc.hu_documents(hu_b['id'])
    assert sorted(row['qty'] for row in links) == [4, 6]

    with pytest.raises(HandlingUnitError, match='超过单据行数量'):
        svc.pack_line('shipment', 1, 1, hu_a['id'], qty=1)

    # 已有整行/多容器后，不填数量必须拒绝
    with pytest.raises(HandlingUnitError, match='必须填写数量'):
        svc.pack_line('shipment', 1, 1, hu_a['id'])


def test_pack_line_requires_link_schema():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-A', 'org_id': 1, 'location_id': 7})
    with pytest.raises(HandlingUnitError, match='v216'):
        svc.pack_line('shipment', 1, 1, hu['id'], qty=1)


def test_document_hu_link_schema_loads():
    """YAML 能被 loader 正常解析，且表名/字段/索引与 v216 迁移一致。"""
    from meta.core.yaml_loader import get_yaml_schema_dir, load_yaml_file
    migration = importlib.import_module('meta.migrations.v216__document_hu_links')

    obj = load_yaml_file(str(
        pathlib.Path(get_yaml_schema_dir()) / 'document_hu_link.yaml'))
    assert obj is not None
    assert obj.id == 'document_hu_link'
    assert obj.table_name == migration.LINK_TABLE
    field_ids = {f.id for f in obj.fields}
    expect_columns = {
        'id', 'doc_type', 'doc_id', 'line_id', 'hu_id', 'direction',
        'link_type', 'tentative', 'qty', 'org_id', 'created_at',
    }
    assert expect_columns <= field_ids
    index_names = {index.name for index in obj.indexes}
    assert index_names == {name for _t, name, _sql in migration.INDEXES}


def test_migration_migrate_verify_backfill_and_rollback(tmp_path):
    """v216 前向/幂等/回填/回滚；唯一索引用 COALESCE 兜住 NULL 行号。"""
    migration = importlib.import_module('meta.migrations.v216__document_hu_links')
    v211 = importlib.import_module('meta.migrations.v211__handling_unit')
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    try:
        for _table, ddl in v211.TABLES:
            conn.executescript(ddl)
        conn.executescript(
            'CREATE TABLE receipt_lines (id INTEGER PRIMARY KEY, receipt_id INTEGER, '
            'item_id INTEGER, qty REAL, hu_no TEXT);')
        conn.execute(
            "INSERT INTO handling_units (hu_no, hu_type, org_id, status) "
            "VALUES ('HU-B', 'carton', 1, 'sealed')")
        hu_id = conn.execute(
            "SELECT id FROM handling_units WHERE hu_no = 'HU-B'").fetchone()[0]
        conn.execute(
            "INSERT INTO receipt_lines (id, receipt_id, item_id, qty, hu_no) "
            "VALUES (1, 1, 900, 5, 'HU-B')")
        conn.commit()

        assert migration.migrate_conn(conn) is True
        conn.commit()
        assert migration.verify_conn(conn) is True
        assert migration.migrate_conn(conn) is True
        conn.commit()
        assert migration.verify_conn(conn) is True

        link = conn.execute(
            'SELECT doc_type, doc_id, line_id, hu_id, direction, link_type, qty '
            'FROM document_hu_links').fetchone()
        assert link == ('receipt', 1, 1, hu_id, 'in', 'packed', 5)

        conn.execute(
            "INSERT INTO document_hu_links (doc_type, doc_id, line_id, hu_id, "
            "direction, link_type, tentative, created_at) "
            "VALUES ('receipt', 2, NULL, ?, 'in', 'packed', 0, '2026-11-05 00:00:00')",
            [hu_id])
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO document_hu_links (doc_type, doc_id, line_id, hu_id, "
                "direction, link_type, tentative, created_at) "
                "VALUES ('receipt', 2, NULL, ?, 'in', 'packed', 0, '2026-11-05 00:00:00')",
                [hu_id])
        conn.rollback()

        assert migration.rollback_conn(conn) is True
        conn.commit()
        assert not conn.schema_has_table('document_hu_links')
    finally:
        conn.close()


# --- 收货 / 完工 / 发运 / 红冲接线（spec §11.5） ---


def posting_receipt_with_hu(conn, hu_no='HU-R'):
    conn.execute(
        'INSERT INTO receipts (id, receipt_no, inventory_org_id, '
        "deliver_to_location_id, status) VALUES (1, 'RC-1', 1, 7, 'posted')")
    conn.execute(
        'INSERT INTO receipt_lines (id, receipt_id, item_id, uom_id, '
        'qty_received, qty_rejected, putaway_location_id, hu_no, hu_type, '
        "status) VALUES (1, 1, 900, 1, 1, 0, 7, ?, 'carton', 'posted')",
        [hu_no])


def test_pack_receipt_skips_without_hu_tables():
    conn = build_db(with_hu=False)
    result = service(conn).pack_receipt(1)
    assert result == {'skipped': True, 'packed': 0}


def test_pack_receipt_creates_hu_and_packs_serial():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn)
    link_receipt_serial(conn, 1, 1, serial_id)

    result = service(conn).pack_receipt(1)
    assert result['packed'] == 1

    hu = ds(conn).query('SELECT * FROM handling_units WHERE hu_no = ?',
                        ['HU-R'])[0]
    assert hu['org_id'] == 1
    assert hu['location_id'] == 7
    assert hu['source_doc_type'] == 'receipt'
    assert hu['status'] == 'sealed'
    contents = service(conn).hu_contents('HU-R', org_id=1)['items']
    assert contents[0]['serial_no'] == 'SN-001'

    # 重复过账同一单据：不重复装箱
    assert service(conn).pack_receipt(1)['packed'] == 1
    assert len(service(conn).hu_contents('HU-R', org_id=1)['items']) == 1


def test_pack_receipt_moves_sealed_hu_same_org():
    """同组织调拨收货：命中已密封 HU 时整体 move，不拆箱重装。"""
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-T', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    svc.seal(hu['id'])

    conn.execute(
        'INSERT INTO receipts (id, receipt_no, inventory_org_id, '
        "deliver_to_location_id, status) VALUES (1, 'RC-T', 1, 8, 'posted')")
    conn.execute(
        'INSERT INTO receipt_lines (id, receipt_id, item_id, uom_id, '
        'qty_received, qty_rejected, putaway_location_id, hu_no, hu_type, '
        "status) VALUES (1, 1, 900, 1, 1, 0, 8, 'HU-T', 'carton', 'posted')")

    result = svc.pack_receipt(1)
    assert result['packed'] == 1
    row = ds(conn).query('SELECT status, location_id FROM handling_units '
                         'WHERE id = ?', [hu['id']])[0]
    assert row['status'] == 'sealed'
    assert row['location_id'] == 8


def test_ship_shipment_requires_sealed_hu():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn, hu_no='HU-OPEN')
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)
    svc.pack_receipt(1)
    hu = ds(conn).query('SELECT id FROM handling_units WHERE hu_no = ?',
                        ['HU-OPEN'])[0]
    svc.unseal(hu['id'])
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "status) VALUES (1, 'DN-1', 7, 'confirmed')")
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, '
        "status) VALUES (1, 1, 900, 1, 'HU-OPEN', 'confirmed')")

    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_shipment(1)
    assert exc.value.rule == 'HU_SHIP_STATUS_INVALID'


def test_ship_shipment_marks_hu_and_serial_shipped():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn, hu_no='HU-R')
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)
    svc.pack_receipt(1)
    hu = ds(conn).query('SELECT id FROM handling_units WHERE hu_no = ?',
                        ['HU-R'])[0]
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "status) VALUES (1, 'DN-1', 7, 'confirmed')")
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, '
        "status) VALUES (1, 1, 900, 1, 'HU-R', 'confirmed')")
    result = svc.ship_shipment(1)
    assert result['shipped'] == 1

    hu_row = ds(conn).query('SELECT status, shipped_at FROM handling_units '
                            'WHERE id = ?', [hu['id']])[0]
    serial = ds(conn).query('SELECT usage_status, current_location_id '
                            'FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert hu_row['status'] == 'shipped'
    assert hu_row['shipped_at']
    assert serial['usage_status'] == 'shipped'
    assert serial['current_location_id'] is None


def test_reverse_shipment_restores_sealed_and_in_stores():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn, hu_no='HU-R')
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)
    svc.pack_receipt(1)
    hu = ds(conn).query('SELECT id FROM handling_units WHERE hu_no = ?',
                        ['HU-R'])[0]
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "status) VALUES (1, 'DN-1', 7, 'confirmed')")
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, '
        "status) VALUES (1, 1, 900, 1, 'HU-R', 'confirmed')")
    svc.ship_shipment(1)

    result = svc.reverse_document('shipment', 1)
    assert result['reversed'] >= 1
    hu_row = ds(conn).query('SELECT status, shipped_at FROM handling_units '
                            'WHERE id = ?', [hu['id']])[0]
    serial = ds(conn).query('SELECT usage_status, current_location_id '
                            'FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert hu_row['status'] == 'sealed'
    assert hu_row['shipped_at'] is None
    assert serial['usage_status'] == 'in_stores'
    assert serial['current_location_id'] == 7


def test_reverse_receipt_removes_packed_content():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn, hu_no='HU-R')
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)
    svc.pack_receipt(1)

    svc.reverse_document('receipt', 1)
    assert service(conn).hu_contents('HU-R', org_id=1)['items'] == []
    pack_events = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE txn_type = 'pack' ")
    assert pack_events[0]['n'] == 1


def test_linked_receipt_twice_is_idempotent():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn, hu_no='HU-R')
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)
    svc.pack_receipt(1)
    svc.pack_receipt(1)
    pack_events = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE txn_type = 'pack' ")
    assert pack_events[0]['n'] == 1


def test_ship_shipment_same_hu_two_lines_ships_once():
    """同一容器出现在同单据多行：只发一次，两个 line_id 都落事件（§11.15 P1-1）。"""
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    posting_receipt_with_hu(conn, hu_no='HU-R')
    link_receipt_serial(conn, 1, 1, serial_id)
    svc = service(conn)
    svc.pack_receipt(1)
    hu = ds(conn).query('SELECT id FROM handling_units WHERE hu_no = ?',
                        ['HU-R'])[0]
    conn.execute(
        'INSERT INTO shipments (id, delivery_no, ship_from_location_id, '
        "status) VALUES (1, 'DN-1', 7, 'confirmed')")
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, '
        "status) VALUES (1, 1, 900, 1, 'HU-R', 'confirmed')")
    conn.execute(
        'INSERT INTO shipment_lines (id, delivery_id, item_id, qty, hu_no, '
        "status) VALUES (2, 1, 901, 1, 'HU-R', 'confirmed')")

    result = svc.ship_shipment(1)

    assert result['shipped'] == 1
    events = ds(conn).query(
        "SELECT line_id FROM hu_transactions WHERE hu_id = ? "
        "AND txn_type = 'ship' ORDER BY line_id", [hu['id']])
    assert [row['line_id'] for row in events] == [1, 2]
    hu_row = ds(conn).query('SELECT status FROM handling_units WHERE id = ?',
                            [hu['id']])[0]
    assert hu_row['status'] == 'shipped'

    # 重复过账：容器已 shipped，整单按幂等跳过，不重复写事件
    again = svc.ship_shipment(1)
    assert again['shipped'] == 0 and again['skipped_lines'] == 2
    count = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE hu_id = ? "
        "AND txn_type = 'ship'", [hu['id']])[0]
    assert count['n'] == 2


# --- 包装容器调拨接线（spec §11.5 补充） ---


def test_ship_transfer_same_org_moves_sealed_hu():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 1, 7, 8, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-001', 'open')")

    result = svc.ship_transfer(1)

    assert result['moved'] == 1 and result['shipped'] == 0
    row = ds(conn).query(
        'SELECT location_id, status FROM handling_units WHERE id = ?',
        [hu['id']])[0]
    assert row['location_id'] == 8
    assert row['status'] == 'sealed'
    moves = ds(conn).query(
        "SELECT * FROM hu_transactions WHERE hu_id = ? AND txn_type = 'move'",
        [hu['id']])
    assert len(moves) == 1
    assert moves[0]['doc_type'] == 'transfer_order'
    assert moves[0]['to_location_id'] == 8


def test_ship_transfer_cross_org_ships_source_tree():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 2, 7, 9, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-001', 'open')")

    result = svc.ship_transfer(1)

    assert result['shipped'] == 1 and result['moved'] == 0
    hu_row = ds(conn).query(
        'SELECT status, location_id, shipped_at FROM handling_units WHERE id = ?',
        [hu['id']])[0]
    assert hu_row['status'] == 'shipped'
    assert hu_row['location_id'] is None
    assert hu_row['shipped_at'] is not None
    serial_row = ds(conn).query(
        'SELECT usage_status FROM serial_numbers WHERE id = ?', [serial_id])[0]
    assert serial_row['usage_status'] == 'shipped'


def test_cross_org_transit_completes_on_target_receipt():
    """目标组织收货复制子树后，源容器由 in_transit 转 shipped（v217）。"""
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 2, 7, 9, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-001', 'open')")
    assert svc.ship_transfer(1)['shipped'] == 1

    conn.execute(
        'INSERT INTO receipts (id, receipt_no, inventory_org_id, '
        "deliver_to_location_id, status) VALUES (1, 'R1', 2, 9, 'posted')")
    conn.execute(
        'INSERT INTO receipt_lines (id, receipt_id, item_id, qty_received, '
        "putaway_location_id, hu_no, status) "
        "VALUES (1, 1, 900, 1, 9, 'HU-001', 'open')")

    assert svc.pack_receipt(1)['packed'] == 1
    source = ds(conn).query(
        'SELECT status, shipped_at FROM handling_units WHERE id = ?',
        [hu['id']])[0]
    assert source['status'] == 'shipped'
    assert source['shipped_at'] is not None
    target = ds(conn).query(
        "SELECT * FROM handling_units WHERE hu_no = 'HU-001' AND org_id = 2")[0]
    assert target['status'] == 'sealed'


def test_ship_transfer_missing_hu_raises():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 1, 7, 8, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-404', 'open')")
    with pytest.raises(HandlingUnitError) as exc:
        svc.ship_transfer(1)
    assert exc.value.rule == 'HU_NOT_FOUND'


def test_ship_transfer_same_hu_multi_lines_moves_once():
    """同一容器出现在同单据多行：同组织只移库一次（§11.15 P1-1）。"""
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 1, 7, 8, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-001', 'open')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (2, 1, 901, 1, 'HU-001', 'open')")

    result = svc.ship_transfer(1)

    assert result['moved'] == 1
    moves = ds(conn).query(
        "SELECT * FROM hu_transactions WHERE hu_id = ? AND txn_type = 'move'",
        [hu['id']])
    assert len(moves) == 1


def test_ship_transfer_cross_org_is_idempotent():
    """跨组织重复发运：容器已 shipped 时按幂等跳过，不抛错（§11.15 P1-1）。"""
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute(
        'INSERT INTO transfer_orders (id, from_org_id, to_org_id, '
        'from_location_id, to_location_id, status) '
        "VALUES (1, 1, 2, 7, 9, 'released')")
    conn.execute(
        'INSERT INTO transfer_order_lines (id, transfer_order_id, item_id, qty, '
        "hu_no, status) VALUES (1, 1, 900, 1, 'HU-001', 'open')")

    first = svc.ship_transfer(1)
    again = svc.ship_transfer(1)

    assert first['shipped'] == 1
    assert again['shipped'] == 0 and again['skipped_lines'] == 1


def test_pack_receipt_clones_cross_org_tree():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)

    child = svc.create_hu({'hu_no': 'C1', 'org_id': 1, 'location_id': 7})
    svc.pack(child['id'], [{'content_type': 'material',
                            'serial_id': serial_id}])
    svc.seal(child['id'])
    parent = svc.create_hu({'hu_no': 'P1', 'org_id': 1, 'location_id': 7})
    svc.pack(parent['id'], [{'content_type': 'hu',
                             'child_hu_id': child['id']}])
    svc.seal(parent['id'])
    # 源组织已发运
    svc.ship_hu(parent['id'], None, {'doc_type': 'transfer_order',
                                     'doc_id': 1, 'line_id': 1})

    conn.execute(
        'INSERT INTO receipts (id, receipt_no, inventory_org_id, '
        "deliver_to_location_id, status) VALUES (1, 'R1', 2, 9, 'posted')")
    conn.execute(
        'INSERT INTO receipt_lines (id, receipt_id, item_id, qty_received, '
        "putaway_location_id, hu_no, status) "
        "VALUES (1, 1, 900, 1, 9, 'P1', 'open')")

    result = svc.pack_receipt(1)

    assert result['packed'] == 1
    cloned_parent = ds(conn).query(
        "SELECT * FROM handling_units WHERE hu_no = 'P1' AND org_id = 2")[0]
    assert cloned_parent['status'] == 'sealed'
    assert cloned_parent['location_id'] == 9
    cloned_child = ds(conn).query(
        "SELECT * FROM handling_units WHERE hu_no = 'C1' AND org_id = 2")[0]
    assert cloned_child['parent_hu_id'] == cloned_parent['id']
    assert cloned_child['root_hu_id'] == cloned_parent['id']
    materials = ds(conn).query(
        'SELECT * FROM handling_unit_items WHERE hu_id = ? '
        "AND content_type = 'material'", [cloned_child['id']])
    assert len(materials) == 1
    assert materials[0]['serial_id'] is None
    assert materials[0]['qty'] == 1


def test_pack_receipt_clone_is_idempotent():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    serial_id = add_serial(conn, 'SN-001', org_id=1, location_id=7)
    source = svc.create_hu({'hu_no': 'P1', 'org_id': 1, 'location_id': 7})
    svc.pack(source['id'], [{'content_type': 'material',
                             'serial_id': serial_id}])
    svc.seal(source['id'])
    svc.ship_hu(source['id'], None, {'doc_type': 'transfer_order',
                                     'doc_id': 1, 'line_id': 1})

    conn.execute(
        'INSERT INTO receipts (id, receipt_no, inventory_org_id, '
        "deliver_to_location_id, status) VALUES (1, 'R1', 2, 9, 'posted')")
    conn.execute(
        'INSERT INTO receipt_lines (id, receipt_id, item_id, qty_received, '
        "putaway_location_id, hu_no, status) "
        "VALUES (1, 1, 900, 1, 9, 'P1', 'open')")

    svc.pack_receipt(1)
    svc.pack_receipt(1)

    cloned = ds(conn).query(
        "SELECT * FROM handling_units WHERE hu_no = 'P1' AND org_id = 2")[0]
    items = ds(conn).query(
        'SELECT * FROM handling_unit_items WHERE hu_id = ?', [cloned['id']])
    assert len(items) == 1


def test_ship_transfer_skips_when_schema_missing():
    conn = build_db(with_hu=False)
    svc = HandlingUnitService(ds(conn))
    result = svc.ship_transfer(1)
    assert result['skipped'] is True


# --- 拆箱归属留痕（FR-007） ---


def _count(conn, table, where='1 = 1', params=None):
    return ds(conn).query(
        'SELECT COUNT(*) AS total FROM %s WHERE %s' % (table, where),
        params or [])[0]['total']


def test_unpack_writes_serial_id_without_serial_events():
    conn = build_db()
    add_item(conn)
    first = add_serial(conn, serial_no='SN-1')
    second = add_serial(conn, serial_no='SN-2')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-U', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': first}, {'serial_id': second}])

    result = svc.unpack(hu['id'])

    assert result['unpacked'] == 2
    rows = ds(conn).query(
        "SELECT serial_id FROM hu_transactions WHERE txn_type = 'unpack' "
        'ORDER BY id')
    assert len(rows) == 2
    assert sorted(row['serial_id'] for row in rows) == [first, second]
    assert _count(conn, 'serial_transactions') == 0
    for serial_id in (first, second):
        serial = ds(conn).query(
            'SELECT usage_status, current_location_id FROM serial_numbers '
            'WHERE id = ?', [serial_id])[0]
        assert serial['usage_status'] == 'in_stores'
        assert serial['current_location_id'] == 7


def test_unpack_keeps_serial_state_and_clears_contents():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn, serial_no='SN-1')
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-U', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    line_id = ds(conn).query(
        'SELECT id FROM handling_unit_items WHERE hu_id = ?', [hu['id']])[0]['id']

    svc.unpack(hu['id'], lines=[line_id])

    assert _count(conn, 'handling_unit_items', 'hu_id = ?', [hu['id']]) == 0
    events = ds(conn).query(
        'SELECT serial_id, from_hu_id FROM hu_transactions '
        "WHERE txn_type = 'unpack'")
    assert events == [{'serial_id': serial_id, 'from_hu_id': hu['id']}]