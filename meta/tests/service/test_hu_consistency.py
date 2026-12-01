# -*- coding: utf-8 -*-
"""HU 五方一致性只读扫描（Phase 0）。

ALLOW_RAW_SQL: 一致性检查针对“脏数据”本身，必须用原生 INSERT/UPDATE 造
反例（服务层会拒绝这些非法状态）；仅豁免本文件。
"""

import pytest

pytestmark = pytest.mark.unit

from meta.services.hu_consistency_service import HuConsistencyService  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)

NOW = '2026-01-01 00:00:00'


def _codes(result):
    return {item['code'] for item in result['findings']}


def _insert_hu(conn, hu_no, org_id=1, location_id=7, parent_hu_id=None,
               status='open', root_hu_id=None):
    cur = conn.execute(
        'INSERT INTO handling_units (hu_no, org_id, location_id, '
        'parent_hu_id, root_hu_id, status, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        [hu_no, org_id, location_id, parent_hu_id, root_hu_id, status, NOW])
    hu_id = cur.lastrowid
    if root_hu_id is None:
        conn.execute('UPDATE handling_units SET root_hu_id = ? WHERE id = ?',
                     [hu_id, hu_id])
    conn.commit()
    return hu_id


def _link_child(conn, parent_id, child_id):
    conn.execute(
        'INSERT INTO handling_unit_items (hu_id, content_type, child_hu_id, '
        'qty, created_at) VALUES (?, ?, ?, 0, ?)',
        [parent_id, 'hu', child_id, NOW])
    conn.execute('UPDATE handling_units SET parent_hu_id = ? WHERE id = ?',
                 [parent_id, child_id])
    conn.commit()


def test_clean_sealed_hu_has_no_findings():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-001', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])

    result = HuConsistencyService(ds(conn)).scan()

    assert result['summary']['total'] == 0, result['findings']
    # v421 起测试库已具备 reversal_of_hu_transaction_id，不再跳过
    assert result['summary']['checks']['DUP_REVERSAL'] == 'ok'


def test_scan_detects_shell_hu():
    conn = build_db()
    parent = _insert_hu(conn, 'HU-P')
    _insert_hu(conn, 'HU-C', parent_hu_id=parent)

    result = HuConsistencyService(ds(conn)).scan()

    assert 'SHELL_HU' in _codes(result)


def test_scan_detects_dual_parent():
    conn = build_db()
    parent_a = _insert_hu(conn, 'HU-A')
    parent_b = _insert_hu(conn, 'HU-B')
    child = _insert_hu(conn, 'HU-C')
    _link_child(conn, parent_a, child)
    _link_child(conn, parent_b, child)

    result = HuConsistencyService(ds(conn)).scan()

    codes = _codes(result)
    assert 'DUAL_PARENT' in codes
    assert 'ORPHAN_CHILD_LINK' in codes


def test_scan_detects_empty_sealed():
    conn = build_db()
    _insert_hu(conn, 'HU-EMPTY', status='sealed')

    result = HuConsistencyService(ds(conn)).scan()

    assert 'EMPTY_SEALED' in _codes(result)


def test_scan_detects_root_mismatch():
    conn = build_db()
    hu_id = _insert_hu(conn, 'HU-ROOT')
    conn.execute('UPDATE handling_units SET root_hu_id = 999 WHERE id = ?',
                 [hu_id])
    conn.commit()

    result = HuConsistencyService(ds(conn)).scan()

    assert 'ROOT_MISMATCH' in _codes(result)


def test_scan_detects_serial_location_mismatch():
    conn = build_db()
    add_item(conn)
    serial_id = add_serial(conn)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': 'HU-SN', 'org_id': 1, 'location_id': 7})
    svc.pack(hu['id'], [{'content_type': 'material', 'serial_id': serial_id}])
    svc.seal(hu['id'])
    conn.execute('UPDATE serial_numbers SET current_location_id = 8 '
                 'WHERE id = ?', [serial_id])
    conn.commit()

    result = HuConsistencyService(ds(conn)).scan()

    assert 'SERIAL_LOCATION_MISMATCH' in _codes(result)


def test_scan_detects_orphan_link():
    conn = build_db()
    conn.execute(
        'CREATE TABLE document_hu_links (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'doc_type TEXT, doc_id INTEGER, line_id INTEGER, hu_id INTEGER, '
        'direction TEXT, link_type TEXT, org_id INTEGER)')
    conn.execute(
        "INSERT INTO document_hu_links (doc_type, doc_id, hu_id, direction, "
        "link_type, org_id) VALUES ('receipt', 1, 999, 'in', 'packed', 1)")
    conn.commit()

    result = HuConsistencyService(ds(conn)).scan()

    assert 'LINK_ORPHAN' in _codes(result)


def test_scan_detects_duplicate_event():
    conn = build_db()
    hu_id = _insert_hu(conn, 'HU-EVT')
    for _ in range(2):
        conn.execute(
            "INSERT INTO hu_transactions (hu_id, txn_type, doc_type, doc_id, "
            "line_id, txn_at, created_at) VALUES (?, 'pack', 'receipt', 1, 1, "
            "?, ?)", [hu_id, NOW, NOW])
    conn.commit()

    result = HuConsistencyService(ds(conn)).scan()

    assert 'DUP_EVENT' in _codes(result)


def test_scan_marks_legacy_in_transit():
    conn = build_db()
    _insert_hu(conn, 'HU-TRANSIT', status='in_transit')

    result = HuConsistencyService(ds(conn)).scan()

    assert 'IN_TRANSIT_LEGACY' in _codes(result)
    assert result['summary']['by_severity']['info'] >= 1


def test_scan_tolerates_absent_tables():
    conn = build_db()
    result = HuConsistencyService(ds(conn)).scan()
    checks = result['summary']['checks']
    assert checks['LINK_ORPHAN'].startswith('skipped')
    assert checks['BALANCE_SHORTAGE'].startswith('skipped')