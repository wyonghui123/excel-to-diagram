# -*- coding: utf-8 -*-
"""v423 HU 约束迁移回归（Phase 3，spec FR-002/FR-015、TR-002）。

ALLOW_RAW_SQL: 需要直接构造双父 / 重复事件 / 重复冲销脏数据并核对清障结果，
仅豁免本文件。
"""

import importlib

import pytest

pytestmark = pytest.mark.unit

from meta.tests.hu_test_doubles import build_db, ds, service  # noqa: E402

_V423 = importlib.import_module('meta.migrations.v423__hu_ssot_constraints')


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