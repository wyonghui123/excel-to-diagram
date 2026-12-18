# -*- coding: utf-8 -*-
"""跨组织调拨收货：目标组织序列号重建与回链（FR-011）。

ALLOW_RAW_SQL: 测试直接用内存库构造容器 / 内容 / 序列种子，便于聚焦克隆语义。
"""

import pytest

from meta.tests import hu_test_doubles as D
from meta.tests.hu_test_doubles import build_db, add_item, add_serial, service


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _seed(conn):
    add_item(conn, 900, '物料900')
    conn.execute('UPDATE items SET serial_tracked = 1 WHERE id = 900')
    src_serial = add_serial(conn, 'SN-X', item_id=900, org_id=1, location_id=7)
    conn.execute(
        "INSERT INTO handling_units (hu_no, hu_type, org_id, location_id, status) "
        "VALUES ('HU-X', 'carton', 1, 7, 'sealed')")
    src_hu = conn.execute(
        "SELECT id FROM handling_units WHERE hu_no = 'HU-X'").fetchone()[0]
    conn.execute(
        "INSERT INTO handling_unit_items (hu_id, content_type, item_id, "
        "serial_id, qty) VALUES (?, 'material', 900, ?, 1)",
        [src_hu, src_serial])
    return src_hu, src_serial


def _docs():
    return {'doc_type': 'receipt', 'doc_id': 1, 'line_id': 1}


@pytest.fixture
def alignment_on():
    from meta.core import feature_flags
    feature_flags.set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', True)
    yield
    feature_flags.set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)


def _target_serial(conn, target_id):
    row = conn.execute(
        'SELECT serial_id FROM handling_unit_items WHERE hu_id = ?',
        [target_id]).fetchone()
    serial = conn.execute(
        'SELECT * FROM serial_numbers WHERE id = ?', [row[0]]).fetchone()
    cols = [d[0] for d in conn.execute(
        'SELECT * FROM serial_numbers WHERE id = ?', [row[0]]).description]
    return dict(zip(cols, serial))


def test_cross_org_rebuilds_serial_and_links_source(alignment_on):
    conn = build_db()
    _src_hu, src_serial = _seed(conn)
    svc = service(conn)
    source = svc._get_hu(_src_hu)

    target_id = svc._clone_tree(source, 2, 9, _docs())
    serial = _target_serial(conn, target_id)
    assert serial['org_id'] == 2
    assert serial['serial_no'] == 'SN-X'
    assert serial['parent_serial_id'] == src_serial
    assert serial['relation_type'] == 'transfer'
    assert serial['id'] != src_serial


def test_cross_org_clone_is_idempotent(alignment_on):
    conn = build_db()
    _src_hu, _src_serial = _seed(conn)
    svc = service(conn)
    source = svc._get_hu(_src_hu)

    first = svc._clone_tree(source, 2, 9, _docs())
    second = svc._clone_tree(source, 2, 9, _docs())
    assert first == second
    count = conn.execute(
        "SELECT COUNT(*) FROM serial_numbers WHERE org_id = 2 AND serial_no = 'SN-X'"
    ).fetchone()[0]
    assert count == 1


def test_same_org_not_rebuilt(alignment_on):
    conn = build_db()
    src_hu, _src_serial = _seed(conn)
    svc = service(conn)
    source = svc._get_hu(src_hu)

    assert svc._clone_tree(source, 1, 7, _docs()) == src_hu
    assert conn.execute(
        "SELECT COUNT(*) FROM serial_numbers WHERE org_id = 1").fetchone()[0] == 1


def test_flag_off_keeps_old_behavior():
    from meta.core import feature_flags
    feature_flags.set_flag('ENABLE_BATCH_SERIAL_HU_ALIGNMENT', False)
    conn = build_db()
    src_hu, _src_serial = _seed(conn)
    svc = service(conn)
    source = svc._get_hu(src_hu)

    target_id = svc._clone_tree(source, 2, 9, _docs())
    row = conn.execute(
        'SELECT serial_id FROM handling_unit_items WHERE hu_id = ?',
        [target_id]).fetchone()
    assert row[0] is None
    assert conn.execute(
        'SELECT COUNT(*) FROM serial_numbers WHERE org_id = 2').fetchone()[0] == 0