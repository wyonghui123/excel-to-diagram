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
import pytest

from meta.core.audit_hash import (
    ZERO_HASH,
    compute_row_hash,
    insert_chained_record,
    reset_chain_cache,
)
from meta.services.audit_hash_chain import backfill_chain, verify_chain
from meta.tests.shared.db_schema import AUDIT_LOGS_DDL, create_audit_logs
from meta.tests.test_db_support import new_compat_conn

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
        'object_id': 1,
        'action': 'UPDATE',
        'field_name': 'name',
        'old_value': 'a',
        'new_value': 'b',
        'user_id': 1,
        'user_name': 'tester',
        'created_at': '2026-12-14 09:30:15',
        'log_category': 'business',
        'log_level': 'INFO',
        'status': 'written',
        'extra_data': None,
    }
    record.update(overrides)
    return record


@pytest.fixture()
def conn():
    connection = new_compat_conn('audit_hash_chain.db')
    create_audit_logs(connection)
    reset_chain_cache()
    try:
        yield connection
    finally:
        connection.close()
        reset_chain_cache()


def test_insert_chained_record_builds_continuous_chain(conn):
    ds = _MemDS(conn)
    ids = [insert_chained_record(ds, 'audit_logs', _record(object_id=i))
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
    ids = [insert_chained_record(ds, 'audit_logs', _record(object_id=i))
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
            'created_at': '2026-12-14 09:30:15', 'status': 'written',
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
    insert_chained_record(ds, 'audit_logs', _record(object_id=1))
    insert_chained_record(ds, 'audit_logs', _record(object_id=2))
    # 绕过串链的写入（如直连 INSERT 的旁路）→ 位于已串链行之后
    ds.insert('audit_logs', {
        'object_type': 'user', 'object_id': 3, 'action': 'CREATE',
        'created_at': '2026-12-14 09:30:15', 'status': 'written',
    })

    assert backfill_chain(conn) == 0
    # 未串链行不算篡改（交由 backfill / 人工处理）
    assert verify_chain(conn) == []


def test_compute_row_hash_is_stable_across_type_affinity(conn):
    """SQLite 把 '123' 存成 int：字符串与整数的 payload 必须一致，否则假篡改。"""
    record = _record(object_id='123', user_id=123)
    assert compute_row_hash(ZERO_HASH, record) == compute_row_hash(
        ZERO_HASH, dict(record, object_id=123, user_id='123'))


class _TxDS:
    """最小 DataSource 替身：只实现 execute / insert，**不**自动 commit（事务语义）。"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or ())

    def insert(self, table, data):
        columns = list(data)
        sql = "INSERT INTO {0} ({1}) VALUES ({2})".format(
            table, ", ".join(columns), ", ".join("?" for _ in columns))
        cur = self.conn.execute(sql, tuple(data.values()))
        return cur.lastrowid


def test_insert_after_rollback_keeps_chain_valid(conn):
    """D14-07：事务内写审计后 ROLLBACK，下一条审计不得指向已回滚的行。"""
    ds = _TxDS(conn)
    insert_chained_record(ds, 'audit_logs', _record(object_id=1))
    conn.commit()
    # 事务与回滚契约由同一连接验证
    conn.execute('BEGIN')
    insert_chained_record(ds, 'audit_logs', _record(object_id=2))
    conn.rollback()

    new_id = insert_chained_record(ds, 'audit_logs', _record(object_id=3))
    conn.commit()

    rows = conn.execute(
        "SELECT id, prev_hash, row_hash FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    assert rows[-1][0] == new_id
    assert rows[-1][1] == rows[0][2], '回滚后的 prev_hash 必须指向上一条已提交行'
    assert verify_chain(conn) == []


def test_two_data_sources_alternate_chain_isolated(conn):
    """D14-07：两个 DB 交替写审计，链不得串到另一个库。"""
    other_conn = new_compat_conn('audit_hash_chain_other.db')
    create_audit_logs(other_conn)
    try:
        ds_a, ds_b = _MemDS(conn), _MemDS(other_conn)
        insert_chained_record(ds_a, 'audit_logs', _record(object_id=101))
        insert_chained_record(ds_b, 'audit_logs', _record(object_id=201))
        insert_chained_record(ds_a, 'audit_logs', _record(object_id=102))
        insert_chained_record(ds_b, 'audit_logs', _record(object_id=202))

        rows_a = conn.execute(
            "SELECT prev_hash, row_hash FROM audit_logs ORDER BY id ASC").fetchall()
        rows_b = other_conn.execute(
            "SELECT prev_hash, row_hash FROM audit_logs ORDER BY id ASC").fetchall()
        assert rows_a[0][0] == ZERO_HASH and rows_b[0][0] == ZERO_HASH
        assert rows_a[1][0] == rows_a[0][1]
        assert rows_b[1][0] == rows_b[0][1]
        assert verify_chain(conn) == []
        assert verify_chain(other_conn) == []
    finally:
        other_conn.close()


def test_backfill_mixed_null_then_chained_keeps_boundary_continuous(conn):
    """D14-07：2 条 NULL + 1 条已串链行，backfill 后边界必须连续且 verify 通过。"""
    ds = _MemDS(conn)
    for i in range(2):
        ds.insert('audit_logs', {
            'object_type': 'user', 'object_id': i, 'action': 'CREATE',
            'created_at': '2026-12-14 09:30:15', 'status': 'written',
        })
    # 历史 NULL 行之前未串链，新写入的串链行从链起点开始（prev = ZERO）
    insert_chained_record(ds, 'audit_logs', _record(object_id=3))

    assert backfill_chain(conn) == 2

    rows = conn.execute(
        "SELECT id, prev_hash, row_hash FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    assert all(row[1] and row[2] for row in rows)
    assert rows[1][1] == rows[0][2]
    assert rows[2][1] == rows[1][2], '已串链行边界 prev_hash 必须接到补链尾部'
    assert verify_chain(conn) == []


class _WriteQueueStub:
    """WriteQueue 替身：同步在给定连接上执行回调（BEGIN/COMMIT 由回调自行处理）。"""

    def __init__(self, conn):
        self.conn = conn

    def submit_and_wait(self, func, *args, **kwargs):
        return func(self.conn)


def test_async_queue_flush_chains_rows_and_tamper_detected(conn):
    """D14-06：异步队列 flush 的批量记录必须进入 hash 链且可篡改检出。"""
    from meta.core.audit_async_queue import AuditAsyncQueue

    queue = AuditAsyncQueue(_WriteQueueStub(conn), batch_size=50)
    for i in range(3):
        queue.enqueue({
            'object_type': 'user', 'object_id': i, 'action': 'CREATE',
            'field_name': '', 'old_value': '', 'new_value': 'x',
            'user_id': 1, 'user_name': 'tester',
            'created_at': '2026-12-14 09:30:15', 'status': 'written',
        })
    queue._flush_now()

    rows = conn.execute(
        "SELECT id, prev_hash, row_hash FROM audit_logs ORDER BY id ASC"
    ).fetchall()
    assert len(rows) == 3
    assert all(row[1] and row[2] for row in rows), 'flush 行必须带 prev_hash/row_hash'
    assert rows[0][1] == ZERO_HASH
    assert rows[1][1] == rows[0][2]
    assert rows[2][1] == rows[1][2]
    assert verify_chain(conn) == []

    conn.execute("UPDATE audit_logs SET new_value='tampered' WHERE id=?", (rows[1][0],))
    conn.commit()
    tampered = verify_chain(conn)
    assert [item['id'] for item in tampered] == [rows[1][0]]
    assert tampered[0]['type'] == 'row_hash_mismatch'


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
    conn = new_compat_conn('audit_hash_chain_legacy.db')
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
    conn = new_compat_conn('audit_hash_chain_legacy_verify.db')
    conn.execute(_LEGACY_AUDIT_DDL)

    with pytest.raises(RuntimeError) as verify_err:
        verify_chain(conn)
    assert 'prev_hash' in str(verify_err.value)

    with pytest.raises(RuntimeError) as backfill_err:
        backfill_chain(conn)
    assert 'prev_hash' in str(backfill_err.value)

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
