# -*- coding: utf-8 -*-
"""HU 五方一致性扫描 / 事件唯一写入口 / 嵌套移库（Phase 0-1，spec §11.7 / §11.13）。

合并自 test_hu_consistency.py / test_hu_event_service.py / test_hu_nesting.py，
断言原样保留。

ALLOW_RAW_SQL: 一致性检查与迁移幂等回填必须用原生 INSERT/UPDATE 造非法脏数据
（服务层会拒绝这些状态）；仅豁免本文件。
"""

import importlib
import sqlite3

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

from meta.services.handling_unit_service import HandlingUnitError  # noqa: E402
from meta.services.hu_consistency_service import HuConsistencyService  # noqa: E402
from meta.services.hu_event_service import (  # noqa: E402
    HuEventService,
    event_key,
    reset_stats,
    stats,
)
from meta.core.exception_queue import HuExceptionService  # noqa: E402
from meta.tests.hu_test_doubles import (  # noqa: E402
    add_item,
    add_serial,
    build_db,
    ds,
    service,
)

_V421 = importlib.import_module('meta.migrations.v421__hu_ssot_hardening')

NOW = '2026-01-01 00:00:00'
EVT_NOW = '2026-01-01 00:00:00'


# ----------------------------------------------------------------------
# 五方一致性只读扫描（Phase 0）
# ----------------------------------------------------------------------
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


# ----------------------------------------------------------------------
# HU 事件唯一写入口 + 异常队列（Phase 1）
# ----------------------------------------------------------------------
def _evt_insert_hu(conn, hu_no='HU-EVT', org_id=1, location_id=7):
    cursor = conn.execute(
        'INSERT INTO handling_units (hu_no, org_id, location_id, status, '
        'created_at) VALUES (?, ?, ?, ?, ?)',
        [hu_no, org_id, location_id, 'open', EVT_NOW])
    hu_id = cursor.lastrowid
    conn.execute('UPDATE handling_units SET root_hu_id = ? WHERE id = ?',
                 [hu_id, hu_id])
    return hu_id


def _insert_txn(conn, hu_id, txn_type='create', doc_type='receipt',
                doc_id=10, line_id=1, child_hu_id=None):
    conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, doc_type, doc_id, '
        'line_id, child_hu_id, txn_at, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [hu_id, txn_type, doc_type, doc_id, line_id, child_hu_id, EVT_NOW,
         EVT_NOW])


def test_append_event_is_idempotent():
    conn = build_db()
    svc = HuEventService(ds(conn))

    first = svc.append_event(1, 'create', doc_type='receipt', doc_id=10)
    again = svc.append_event(1, 'create', doc_type='receipt', doc_id=10)

    assert first['created'] is True
    assert again['created'] is False
    assert first['txn_id'] == again['txn_id']
    assert conn.execute(
        'SELECT COUNT(*) FROM hu_transactions').fetchone()[0] == 1


def test_child_hu_id_partitions_event_key():
    conn = build_db()
    svc = HuEventService(ds(conn))

    left = svc.append_event(1, 'pack', doc_type='receipt', doc_id=10,
                            line_id=1, child_hu_id=100)
    right = svc.append_event(1, 'pack', doc_type='receipt', doc_id=10,
                             line_id=1, child_hu_id=101)

    assert left['txn_id'] != right['txn_id']
    assert left['event_key'] != right['event_key']


def test_event_key_helper_matches_canonical_fields():
    base = event_key(1, 'pack', 'receipt', 10, 1, None, None)
    assert base == event_key(1, 'pack', 'receipt', 10, 1, None, None)
    assert base != event_key(1, 'pack', 'receipt', 10, 1, None, 100)
    assert base != event_key(1, 'pack', 'receipt', 10, 2, None, None)
    assert base != event_key(1, 'ship', 'receipt', 10, 1, None, None)
    assert len(base) == 40


def test_append_event_updates_last_event_id():
    conn = build_db()
    hu_id = _evt_insert_hu(conn)

    result = HuEventService(ds(conn)).append_event(hu_id, 'create')

    row = conn.execute('SELECT last_event_id FROM handling_units WHERE id = ?',
                       [hu_id]).fetchone()
    assert row[0] == result['txn_id']


def test_append_event_legacy_fallback_is_counted():
    conn = build_db()
    try:
        conn.execute('ALTER TABLE hu_transactions DROP COLUMN event_key')
    except sqlite3.OperationalError:  # SQLite < 3.35 不支持 DROP COLUMN
        pytest.skip('当前 SQLite 不支持 DROP COLUMN')
    reset_stats()
    svc = HuEventService(ds(conn))

    first = svc.append_event(1, 'create', doc_type='receipt', doc_id=10)
    again = svc.append_event(1, 'create', doc_type='receipt', doc_id=10)

    assert first['txn_id'] == again['txn_id']
    assert again['created'] is False
    assert stats()['legacy_writes'] == 2


def test_handling_unit_service_writes_through_event_service():
    conn = build_db()
    hu = service(conn).create_hu(
        {'hu_no': 'HU-SSOT', 'org_id': 1, 'location_id': 7})

    txn = conn.execute(
        'SELECT id, event_key FROM hu_transactions WHERE hu_id = ?',
        [hu['id']]).fetchone()
    last = conn.execute(
        'SELECT last_event_id FROM handling_units WHERE id = ?',
        [hu['id']]).fetchone()

    assert txn is not None and txn[1]
    assert last[0] == txn[0]


def test_migration_is_idempotent_and_backfills_duplicates(tmp_path):
    conn = build_db()
    hu_id = _evt_insert_hu(conn)
    _insert_txn(conn, hu_id)
    _insert_txn(conn, hu_id)  # 历史重复事件

    db_path = str(tmp_path / 'arch.db')
    target = sqlite3.connect(db_path)
    conn.backup(target)
    target.close()

    assert _V421.migrate(db_path, skip_backup=True) is True
    assert _V421.migrate(db_path, skip_backup=True) is True
    assert _V421.verify(db_path)['ok'] is True

    check = sqlite3.connect(db_path)
    try:
        filled = check.execute(
            'SELECT COUNT(*) FROM hu_transactions '
            'WHERE event_key IS NOT NULL').fetchone()[0]
        exceptions = check.execute(
            "SELECT COUNT(*) FROM hu_exceptions "
            "WHERE error_code = 'DUPLICATE_EVENT'").fetchone()[0]
    finally:
        check.close()
    assert filled == 1
    assert exceptions == 1


def test_migration_enqueues_dual_parent():
    conn = build_db()
    parent_a = _evt_insert_hu(conn, 'HU-A')
    parent_b = _evt_insert_hu(conn, 'HU-B')
    child = _evt_insert_hu(conn, 'HU-C')
    for parent in (parent_a, parent_b):
        conn.execute(
            'INSERT INTO handling_unit_items (hu_id, content_type, '
            'child_hu_id, qty, created_at) VALUES (?, ?, ?, 0, ?)',
            [parent, 'hu', child, EVT_NOW])

    assert _V421.enqueue_dual_parent(conn) == 1
    rows = conn.execute(
        "SELECT hu_id FROM hu_exceptions WHERE error_code = 'DUAL_PARENT'"
    ).fetchall()
    assert [row[0] for row in rows] == [child]


def test_migration_enqueues_duplicate_reversal():
    conn = build_db()
    hu_id = _evt_insert_hu(conn)
    origin = conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, created_at) '
        'VALUES (?, ?, ?, ?)', [hu_id, 'pack', EVT_NOW, EVT_NOW]).lastrowid
    for _ in range(2):
        conn.execute(
            'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, created_at, '
            'reversal_of_hu_transaction_id) VALUES (?, ?, ?, ?, ?)',
            [hu_id, 'reverse', EVT_NOW, EVT_NOW, origin])

    assert _V421.enqueue_duplicate_reversals(conn) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM hu_exceptions "
        "WHERE error_code = 'DUPLICATE_REVERSAL'").fetchone()[0] == 1


def test_exception_service_dedupes_and_resolves():
    conn = build_db()
    svc = HuExceptionService(ds(conn))

    first = svc.enqueue('reverse', 'HU_REVERSE_FAILED',
                        error_message='boom', hu_txn_id=5)
    again = svc.enqueue('reverse', 'HU_REVERSE_FAILED',
                        error_message='boom again', hu_txn_id=5)

    assert first == again
    assert len(svc.list(status='pending')) == 1
    assert svc.resolve(first, resolved_by='tester') is True
    assert svc.list(status='pending') == []
    assert len(svc.list(status='resolved')) == 1


def test_exception_service_is_noop_without_table():
    conn = build_db(with_hu=False)
    assert HuExceptionService(ds(conn)).enqueue('x', 'Y') is None
    assert HuExceptionService(ds(conn)).list() == []


# ----------------------------------------------------------------------
# 包装容器嵌套 / 移库 / 合并 / 拆分 / 汇总（spec §11.7 / §11.13）
# ----------------------------------------------------------------------
def _sealed_carton(conn, hu_no, serial_no):
    add_serial(conn, serial_no=serial_no)
    svc = service(conn)
    hu = svc.create_hu({'hu_no': hu_no, 'org_id': 1, 'location_id': 7})
    serial_id = ds(conn).query(
        'SELECT id FROM serial_numbers WHERE serial_no = ?', [serial_no])[0]['id']
    svc.pack(hu['id'], [{'serial_id': serial_id}])
    svc.seal(hu['id'])
    return hu


def test_nested_parent_sets_root_and_exploded_path():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, 'HU-C', 'SN-C')
    pallet = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(pallet['id'], [{'child_hu_id': carton['id']}])

    child = ds(conn).query('SELECT * FROM handling_units WHERE id = ?',
                           [carton['id']])[0]
    assert child['parent_hu_id'] == pallet['id']
    assert child['root_hu_id'] == pallet['id']

    exploded = svc.hu_contents('HU-P', org_id=1, mode='exploded')
    assert len(exploded['items']) == 1
    leaf = exploded['items'][0]
    assert leaf['serial_no'] == 'SN-C'
    assert [p['hu_no'] for p in leaf['path']] == ['HU-P', 'HU-C']


def test_hu_stock_sums_leaf_material_only():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, 'HU-C', 'SN-C')
    pallet = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(pallet['id'], [{'child_hu_id': carton['id']}])

    stock = svc.hu_stock(pallet['id'], mode='exploded')
    assert stock['total_qty'] == 1.0
    assert stock['rows'][0]['item_id'] == 900


def test_move_updates_whole_subtree():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, 'HU-C', 'SN-C')
    pallet = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(pallet['id'], [{'child_hu_id': carton['id']}])

    result = svc.move(pallet['id'], 8)
    assert result['moved'] == 2
    rows = ds(conn).query(
        'SELECT location_id FROM handling_units WHERE id IN (?, ?) '
        'ORDER BY id', [pallet['id'], carton['id']])
    assert [row['location_id'] for row in rows] == [8, 8]
    moves = ds(conn).query(
        "SELECT COUNT(*) AS n FROM hu_transactions WHERE txn_type = 'move'")
    assert moves[0]['n'] == 2


def test_consolidate_moves_content_and_voids_source():
    conn = build_db()
    add_item(conn)
    source_serial = add_serial(conn, serial_no='SN-S')
    svc = service(conn)
    source = svc.create_hu({'hu_no': 'HU-S', 'org_id': 1, 'location_id': 7})
    svc.pack(source['id'], [{'serial_id': source_serial}])
    target = svc.create_hu({'hu_no': 'HU-T', 'org_id': 1, 'location_id': 7})

    result = svc.consolidate([source['id']], target['id'])
    assert result['moved'] == 1
    assert svc.hu_contents('HU-T', org_id=1)['items'][0]['serial_no'] == 'SN-S'
    source_row = ds(conn).query('SELECT status FROM handling_units WHERE id = ?',
                                [source['id']])[0]
    assert source_row['status'] == 'void'
    with pytest.raises(HandlingUnitError) as exc:
        svc.consolidate([source['id']], target['id'])
    assert exc.value.rule == 'HU_STATUS_INVALID'


def test_split_moves_selected_lines():
    conn = build_db()
    add_item(conn)
    add_serial(conn, serial_no='SN-1')
    add_serial(conn, serial_no='SN-2')
    svc = service(conn)
    source = svc.create_hu({'hu_no': 'HU-S', 'org_id': 1, 'location_id': 7})
    rows = ds(conn).query('SELECT id FROM serial_numbers ORDER BY id')
    svc.pack(source['id'], [{'serial_id': rows[0]['id']},
                            {'serial_id': rows[1]['id']}])
    target = svc.create_hu({'hu_no': 'HU-T', 'org_id': 1})

    line = ds(conn).query(
        'SELECT id FROM handling_unit_items WHERE hu_id = ? AND serial_id = ?',
        [source['id'], rows[1]['id']])[0]
    result = svc.split(source['id'], [line['id']], target['id'])
    assert result['moved'] == 1
    assert ds(conn).query(
        'SELECT hu_id FROM handling_unit_items WHERE id = ?', [line['id']])[0][
            'hu_id'] == target['id']
    assert target['id'] == ds(conn).query(
        'SELECT root_hu_id FROM handling_units WHERE id = ?', [target['id']])[0][
            'root_hu_id']


def test_where_used_returns_ancestor_path():
    conn = build_db()
    add_item(conn)
    svc = service(conn)
    carton = _sealed_carton(conn, 'HU-C', 'SN-C')
    pallet = svc.create_hu({'hu_no': 'HU-P', 'org_id': 1, 'location_id': 7})
    svc.pack(pallet['id'], [{'child_hu_id': carton['id']}])

    result = svc.hu_where_used('SN-C', org_id=1)
    match = result['matches'][0]
    assert match['current_hu']['hu_no'] == 'HU-C'
    assert match['current_hu']['root_hu_no'] == 'HU-P'
    assert [p['hu_no'] for p in match['path']] == ['HU-P', 'HU-C']