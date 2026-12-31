# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在用例级临时库手写 DDL 与种子，验证列/索引/枚举与幂等回滚。
"""v494：HCM 时间协同（time_entries 七列 + 唯一索引 + 两个枚举）。"""

import sqlite3

from meta.migrations import v494__hcm_time_sync as v494
from meta.tests import test_db_support as _tds

DDL = [
    '''CREATE TABLE time_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        work_date DATE NOT NULL,
        resource_id INTEGER NOT NULL,
        minutes INTEGER NOT NULL,
        project_task_id INTEGER,
        work_order_id INTEGER,
        work_order_operation_id INTEGER,
        resource_assignment_id INTEGER,
        entry_type VARCHAR(20) NOT NULL DEFAULT 'manual',
        billable INTEGER NOT NULL DEFAULT 1,
        labor_type VARCHAR(20) NOT NULL DEFAULT 'work',
        note VARCHAR(200),
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )''',
    'CREATE INDEX idx_time_entry_resource_date ON time_entries(resource_id, work_date)',
    '''CREATE TABLE enum_types (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT, mutability TEXT,
        dimension_schema TEXT, description TEXT, created_at DATETIME
    )''',
    '''CREATE TABLE enum_values (
        enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT, name_en TEXT,
        sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0,
        created_at DATETIME
    )''',
]


def _make_db(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO time_entries (work_date, resource_id, minutes) '
        "VALUES ('2026-12-09', 1, 60)")
    conn.execute(
        "INSERT INTO enum_types (id, name, category) "
        "VALUES ('labor_type', '工时类型', 'business')")
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name) "
        "VALUES ('labor_type', 'work', '作业')")
    conn.commit()
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _indexes(conn, table):
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?",
        (table,))}


def _enum_codes(conn, enum_type_id):
    return {row[0] for row in conn.execute(
        'SELECT code FROM enum_values WHERE enum_type_id=?',
        (enum_type_id,))}


def test_迁移加列索引与枚举(tmp_path):
    conn = _make_db(tmp_path)
    assert v494.migrate_conn(conn) is True
    assert v494.verify_conn(conn) is True

    columns = _columns(conn, 'time_entries')
    for column in ('source_system', 'origin_key', 'started_at', 'ended_at',
                   'ot_minutes', 'approval_status', 'approval_ref'):
        assert column in columns, column

    indexes = _indexes(conn, 'time_entries')
    assert 'uq_time_entry_origin_key' in indexes
    assert 'idx_time_entry_resource_started' in indexes
    assert 'idx_time_entry_resource_date' in indexes, '既有索引须保留'

    assert _enum_codes(conn, 'source_system') == {
        'erp', 'hcm', 'hcm_device', 'device', 'supplier'}
    assert _enum_codes(conn, 'approval_status') == {
        'not_submitted', 'submitted', 'approved', 'rejected',
        'cancelled', 'expired'}
    assert _enum_codes(conn, 'labor_type') == {'work'}, '既有枚举须保留'


def test_origin_key_非空唯一且允许多个空值(tmp_path):
    conn = _make_db(tmp_path)
    assert v494.migrate_conn(conn) is True
    conn.execute(
        "INSERT INTO time_entries (work_date, resource_id, minutes) "
        "VALUES ('2026-12-09', 1, 30)")
    conn.execute(
        "INSERT INTO time_entries (work_date, resource_id, minutes, origin_key) "
        "VALUES ('2026-12-09', 1, 30, 'erp:work_order:1:e1')")
    try:
        conn.execute(
            "INSERT INTO time_entries (work_date, resource_id, minutes, origin_key) "
            "VALUES ('2026-12-09', 1, 30, 'erp:work_order:1:e1')")
        raise AssertionError('重复 origin_key 应被唯一索引拒绝')
    except sqlite3.IntegrityError:
        conn.rollback()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    assert v494.migrate_conn(conn) is True
    assert v494.migrate_conn(conn) is True
    assert v494.verify_conn(conn) is True
    assert _enum_codes(conn, 'source_system') == {
        'erp', 'hcm', 'hcm_device', 'device', 'supplier'}


def test_回滚删列索引与枚举(tmp_path):
    conn = _make_db(tmp_path)
    assert v494.migrate_conn(conn) is True
    assert v494.rollback_conn(conn) is True
    assert v494.verify_conn(conn) is False

    columns = _columns(conn, 'time_entries')
    for column in ('source_system', 'origin_key', 'started_at', 'ended_at',
                   'ot_minutes', 'approval_status', 'approval_ref'):
        assert column not in columns, column
    indexes = _indexes(conn, 'time_entries')
    assert 'uq_time_entry_origin_key' not in indexes
    assert 'idx_time_entry_resource_started' not in indexes

    assert conn.execute(
        "SELECT COUNT(*) FROM enum_types WHERE id IN "
        "('source_system', 'approval_status')").fetchone()[0] == 0
    assert conn.execute(
        'SELECT COUNT(*) FROM time_entries').fetchone()[0] == 1


def test_回滚再迁移(tmp_path):
    conn = _make_db(tmp_path)
    assert v494.migrate_conn(conn) is True
    assert v494.rollback_conn(conn) is True
    assert v494.migrate_conn(conn) is True
    assert v494.verify_conn(conn) is True
