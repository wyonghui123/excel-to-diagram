# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在用例级临时库手写 DDL 与种子，验证列/索引与幂等回滚。
"""v497：打卡记录补录溯源字段（origin_type / origin_id + 唯一索引）。"""

import sqlite3

from meta.migrations import v497__hcm_attendance_punch_origin as v497
from meta.tests import test_db_support as _tds

DDL = [
    '''CREATE TABLE attendance_punch_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        employee_id INTEGER NOT NULL,
        punch_time DATETIME NOT NULL,
        punch_type VARCHAR(16) NOT NULL DEFAULT 'UNKNOWN',
        method VARCHAR(16) NOT NULL DEFAULT 'MANUAL',
        source VARCHAR(16) NOT NULL DEFAULT 'API',
        external_id VARCHAR(128),
        client_uuid VARCHAR(64),
        status VARCHAR(16) NOT NULL DEFAULT 'VALID',
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )''',
    'CREATE UNIQUE INDEX uq_attendance_punch_record_source_external '
    'ON attendance_punch_records(tenant_id, source, external_id)',
]


def _make_db(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.execute(
        "INSERT INTO attendance_punch_records (employee_id, punch_time) "
        "VALUES (1, '2026-12-09 08:00:00')")
    conn.commit()
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _indexes(conn, table):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?",
        (table,))}


def _count(conn):
    return conn.execute('SELECT COUNT(*) FROM attendance_punch_records').fetchone()[0]


def test_迁移加列与唯一索引(tmp_path):
    conn = _make_db(tmp_path)
    assert v497.migrate_conn(conn) is True
    assert v497.verify_conn(conn) is True

    columns = _columns(conn, 'attendance_punch_records')
    assert 'origin_type' in columns
    assert 'origin_id' in columns

    indexes = _indexes(conn, 'attendance_punch_records')
    assert 'uq_attendance_punch_record_origin' in indexes
    assert 'uq_attendance_punch_record_source_external' in indexes, '既有索引须保留'
    assert _count(conn) == 1, '存量打卡不可丢'


def test_溯源键唯一且允许多个空值(tmp_path):
    conn = _make_db(tmp_path)
    assert v497.migrate_conn(conn) is True
    # 原始打卡（两列为空）可多行并存
    conn.execute(
        "INSERT INTO attendance_punch_records (employee_id, punch_time) "
        "VALUES (1, '2026-12-09 18:00:00')")
    # 同一补签单只允许落一条打卡
    conn.execute(
        "INSERT INTO attendance_punch_records "
        "(employee_id, punch_time, source, method, origin_type, origin_id) "
        "VALUES (1, '2026-12-09 09:00:00', 'MANUAL', 'MANUAL', "
        "'MAKEUP_REQUEST', 7)")
    try:
        conn.execute(
            "INSERT INTO attendance_punch_records "
            "(employee_id, punch_time, source, method, origin_type, origin_id) "
            "VALUES (1, '2026-12-09 09:00:00', 'MANUAL', 'MANUAL', "
            "'MAKEUP_REQUEST', 7)")
        raise AssertionError('同一 origin_type + origin_id 应被唯一索引拒绝')
    except sqlite3.IntegrityError:
        conn.rollback()

    # 唯一键含 tenant_id：跨租户同单据 ID 不冲突
    conn.execute(
        "INSERT INTO attendance_punch_records "
        "(employee_id, punch_time, source, method, origin_type, origin_id, tenant_id) "
        "VALUES (1, '2026-12-09 09:00:00', 'MANUAL', 'MANUAL', "
        "'MAKEUP_REQUEST', 7, 2)")
    conn.commit()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    assert v497.migrate_conn(conn) is True
    assert v497.migrate_conn(conn) is True
    assert v497.verify_conn(conn) is True
    assert _count(conn) == 1


def test_回滚删列与索引(tmp_path):
    conn = _make_db(tmp_path)
    assert v497.migrate_conn(conn) is True
    assert v497.rollback_conn(conn) is True
    assert v497.verify_conn(conn) is False

    columns = _columns(conn, 'attendance_punch_records')
    assert 'origin_type' not in columns
    assert 'origin_id' not in columns
    indexes = _indexes(conn, 'attendance_punch_records')
    assert 'uq_attendance_punch_record_origin' not in indexes
    assert _count(conn) == 1


def test_回滚再迁移(tmp_path):
    conn = _make_db(tmp_path)
    assert v497.migrate_conn(conn) is True
    assert v497.rollback_conn(conn) is True
    assert v497.migrate_conn(conn) is True
    assert v497.verify_conn(conn) is True
