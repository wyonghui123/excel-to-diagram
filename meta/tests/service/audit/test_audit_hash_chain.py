# ALLOW_RAW_SQL: 本文件用裸 SQL 构造 audit_logs 行以验证 hash 链（守卫豁免）
# -*- coding: utf-8 -*-
"""审计 hash 链（FR-014）契约测试。

覆盖三件事：
  1. 写入端串链：``insert_chained_record`` 产出的 prev_hash/row_hash 连续，
     ``verify_chain`` 通过（链起点 = 64 个 0）；
  2. 篡改检出：改写已串链行的内容 → ``row_hash_mismatch``，且只命中被改行；
  3. 历史补齐：未串链（row_hash IS NULL）的历史行可被 ``backfill_chain`` 补链；
     位于已串链行之后的空洞不补（否则制造断链），且不计为篡改。

注意：``insert_chained_record`` 有进程内链缓存，每个用例开头必须
``reset_chain_cache()``，否则会串到上一个用例的 DB。
"""
import sqlite3

import pytest

from meta.core.audit_hash import (
    ZERO_HASH,
    compute_row_hash,
    insert_chained_record,
    reset_chain_cache,
)
from meta.services.audit_hash_chain import backfill_chain, verify_chain
from meta.tests.shared.db_schema import AUDIT_LOGS_DDL, create_audit_logs

pytestmark = pytest.mark.unit


class _MemDS:
    """最小 DataSource 替身：只实现 execute / insert（写后自动 commit）。"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or ())

    def insert(self, table, data):
        columns = list(data)
        sql = "INSERT INTO {0} ({1}) VALUES ({2})".format(
            table, ", ".join(columns), ", ".join("?" for _ in columns))
        cur = self.conn.execute(sql, tuple(data.values()))
        self.conn.commit()
        return cur.lastrowid


def _record(**overrides):
    record = {
        'object_type': 'user',
        'object_id': '1',
        'action': 'UPDATE',
        'field_name': 'name',
        'old_value': 'a',
        'new_value': 'b',
        'user_id': '1',
        'user_name': 'tester',
        'created_at': '2026-12-14T00:00:00',
        'log_category': 'business',
        'log_level': 'INFO',
        'status': 'written',
        'extra_data': None,
    }
    record.update(overrides)
    return record


@pytest.fixture()
def conn():
    connection = sqlite3.connect(':memory:')
    create_audit_logs(connection)
    reset_chain_cache()
    try:
        yield connection
    finally:
        connection.close()
        reset_chain_cache()


def test_insert_chained_record_builds_continuous_chain(conn):
    ds = _MemDS(conn)
    ids = [insert_chained_record(ds, 'audit_logs', _record(object_id=str(i)))
           for i in range(3)]

    rows = conn.execute(
        "SELECT id, prev_hash, row_hash FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    assert [row[0] for row in rows] == ids
    assert rows[0][1] == ZERO_HASH
    assert rows[1][1] == rows[0][2]
    assert rows[2][1] == rows[1][2]
    assert all(len(row[2]) == 64 for row in rows)
    assert verify_chain(conn) == []


def test_tamper_is_detected_on_exact_row(conn):
    ds = _MemDS(conn)
    ids = [insert_chained_record(ds, 'audit_logs', _record(object_id=str(i)))
           for i in range(3)]

    conn.execute("UPDATE audit_logs SET new_value='tampered' WHERE id=?", (ids[1],))
    conn.commit()

    tampered = verify_chain(conn)
    assert [item['id'] for item in tampered] == [ids[1]]
    assert tampered[0]['type'] == 'row_hash_mismatch'


def test_backfill_fills_legacy_null_rows(conn):
    ds = _MemDS(conn)
    for i in range(3):
        ds.insert('audit_logs', {
            'object_type': 'user', 'object_id': i, 'action': 'CREATE',
            'created_at': '2026-12-14T00:00:00', 'status': 'written',
        })
    assert conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE row_hash IS NULL"
    ).fetchone()[0] == 3

    assert backfill_chain(conn) == 3

    rows = conn.execute(
        "SELECT prev_hash, row_hash FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    assert rows[0][0] == ZERO_HASH
    assert rows[1][0] == rows[0][1]
    assert verify_chain(conn) == []


def test_backfill_skips_gap_after_chained_rows(conn):
    ds = _MemDS(conn)
    insert_chained_record(ds, 'audit_logs', _record(object_id='1'))
    insert_chained_record(ds, 'audit_logs', _record(object_id='2'))
    # 绕过串链的写入（如直连 INSERT 的旁路）→ 位于已串链行之后
    ds.insert('audit_logs', {
        'object_type': 'user', 'object_id': 3, 'action': 'CREATE',
        'created_at': '2026-12-14T00:00:00', 'status': 'written',
    })

    assert backfill_chain(conn) == 0
    # 未串链行不算篡改（交由 backfill / 人工处理）
    assert verify_chain(conn) == []


def test_compute_row_hash_is_stable_across_type_affinity(conn):
    """SQLite 把 '123' 存成 int：字符串与整数的 payload 必须一致，否则假篡改。"""
    record = _record(object_id='123', user_id=123)
    assert compute_row_hash(ZERO_HASH, record) == compute_row_hash(
        ZERO_HASH, dict(record, object_id=123, user_id='123'))


#: 老 DDL：v2 列齐全但**没有** prev_hash/row_hash（v318 迁移前的真实形态）
_LEGACY_AUDIT_DDL = AUDIT_LOGS_DDL.replace(
    '    prev_hash CHAR(64),\n    row_hash CHAR(64),\n', '')
assert 'row_hash' not in _LEGACY_AUDIT_DDL, '老 DDL 构造失效：链列未被移除'


def test_insert_degrades_on_legacy_schema():
    """老库无 prev_hash/row_hash 时必须降级为普通插入，审计行不能丢。

    回归：v5.58 接线后 `meta/scripts/init_database.py` 建出的极简库插入直接报
    `no such column: row_hash`，审计行静默丢失（variant materialize 用例转红）。
    """
    reset_chain_cache()
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute(_LEGACY_AUDIT_DDL)
    ds = _MemDS(conn)

    row_id = insert_chained_record(ds, 'audit_logs', _record())

    assert row_id
    stored = conn.execute(
        'SELECT object_type, new_value FROM audit_logs WHERE id = ?', (row_id,)).fetchone()
    assert stored['object_type'] == 'user'
    assert stored['new_value'] == 'b'


def test_verify_and_backfill_reject_legacy_schema():
    """老库跑离线 CLI 要给可执行提示，而不是裸的 `no such column`。"""
    reset_chain_cache()
    conn = sqlite3.connect(':memory:')
    conn.execute(_LEGACY_AUDIT_DDL)

    with pytest.raises(RuntimeError) as verify_err:
        verify_chain(conn)
    assert 'prev_hash' in str(verify_err.value)

    with pytest.raises(RuntimeError) as backfill_err:
        backfill_chain(conn)
    assert 'prev_hash' in str(backfill_err.value)

