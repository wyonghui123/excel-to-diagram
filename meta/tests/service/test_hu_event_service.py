# -*- coding: utf-8 -*-
"""HU 事件唯一写入口 + 异常队列（Phase 1）。

ALLOW_RAW_SQL: 迁移清障与幂等回填必须直接造历史脏数据（重复事件 / 双父），
服务层会拒绝这些状态；仅豁免本文件。
"""

import importlib
import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.services.hu_event_service import (  # noqa: E402
    HuEventService,
    event_key,
    reset_stats,
    stats,
)
from meta.services.hu_exception_service import HuExceptionService  # noqa: E402
from meta.tests.hu_test_doubles import build_db, ds, service  # noqa: E402

_V421 = importlib.import_module('meta.migrations.v421__hu_ssot_hardening')

NOW = '2026-01-01 00:00:00'


def _insert_hu(conn, hu_no='HU-EVT', org_id=1, location_id=7):
    cursor = conn.execute(
        'INSERT INTO handling_units (hu_no, org_id, location_id, status, '
        'created_at) VALUES (?, ?, ?, ?, ?)',
        [hu_no, org_id, location_id, 'open', NOW])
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
        [hu_id, txn_type, doc_type, doc_id, line_id, child_hu_id, NOW, NOW])


# ----------------------------------------------------------------------
# HuEventService
# ----------------------------------------------------------------------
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
    hu_id = _insert_hu(conn)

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


# ----------------------------------------------------------------------
# v421 迁移
# ----------------------------------------------------------------------
def test_migration_is_idempotent_and_backfills_duplicates(tmp_path):
    conn = build_db()
    hu_id = _insert_hu(conn)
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
    parent_a = _insert_hu(conn, 'HU-A')
    parent_b = _insert_hu(conn, 'HU-B')
    child = _insert_hu(conn, 'HU-C')
    for parent in (parent_a, parent_b):
        conn.execute(
            'INSERT INTO handling_unit_items (hu_id, content_type, '
            'child_hu_id, qty, created_at) VALUES (?, ?, ?, 0, ?)',
            [parent, 'hu', child, NOW])

    assert _V421.enqueue_dual_parent(conn) == 1
    rows = conn.execute(
        "SELECT hu_id FROM hu_exceptions WHERE error_code = 'DUAL_PARENT'"
    ).fetchall()
    assert [row[0] for row in rows] == [child]


def test_migration_enqueues_duplicate_reversal():
    conn = build_db()
    hu_id = _insert_hu(conn)
    origin = conn.execute(
        'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, created_at) '
        'VALUES (?, ?, ?, ?)', [hu_id, 'pack', NOW, NOW]).lastrowid
    for _ in range(2):
        conn.execute(
            'INSERT INTO hu_transactions (hu_id, txn_type, txn_at, created_at, '
            'reversal_of_hu_transaction_id) VALUES (?, ?, ?, ?, ?)',
            [hu_id, 'reverse', NOW, NOW, origin])

    assert _V421.enqueue_duplicate_reversals(conn) == 1
    assert conn.execute(
        "SELECT COUNT(*) FROM hu_exceptions "
        "WHERE error_code = 'DUPLICATE_REVERSAL'").fetchone()[0] == 1


# ----------------------------------------------------------------------
# HuExceptionService
# ----------------------------------------------------------------------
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