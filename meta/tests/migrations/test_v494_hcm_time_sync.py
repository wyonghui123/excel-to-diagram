# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 DDL 与种子，验证列/索引/枚举与幂等回滚。
"""v494：HCM 时间协同（time_entries 七列 + 唯一索引 + 两个枚举）。"""

import sqlite3

from meta.migrations import v494__hcm_time_sync as v494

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
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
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
    finally:
        conn.close()
    return db_path


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}
    finally:
        conn.close()


def _indexes(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name=?",
            (table,))}
    finally:
        conn.close()


def _enum_codes(db_path, enum_type_id):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[0] for row in conn.execute(
            'SELECT code FROM enum_values WHERE enum_type_id=?',
            (enum_type_id,))}
    finally:
        conn.close()


def test_迁移加列索引与枚举(tmp_path):
    db_path = _make_db(tmp_path)
    assert v494.migrate(db_path) is True
    assert v494.verify(db_path) is True

    columns = _columns(db_path, 'time_entries')
    for column in ('source_system', 'origin_key', 'started_at', 'ended_at',
                   'ot_minutes', 'approval_status', 'approval_ref'):
        assert column in columns, column

    indexes = _indexes(db_path, 'time_entries')
    assert 'uq_time_entry_origin_key' in indexes
    assert 'idx_time_entry_resource_started' in indexes
    assert 'idx_time_entry_resource_date' in indexes, '既有索引须保留'

    assert _enum_codes(db_path, 'source_system') == {
        'erp', 'hcm', 'hcm_device', 'device', 'supplier'}
    assert _enum_codes(db_path, 'approval_status') == {
        'not_submitted', 'submitted', 'approved', 'rejected',
        'cancelled', 'expired'}
    assert _enum_codes(db_path, 'labor_type') == {'work'}, '既有枚举须保留'


def test_origin_key_非空唯一且允许多个空值(tmp_path):
    db_path = _make_db(tmp_path)
    assert v494.migrate(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO time_entries (work_date, resource_id, minutes) "
            "VALUES ('2026-12-09', 1, 30)")
        conn.execute(
            "INSERT INTO time_entries (work_date, resource_id, minutes, origin_key) "
            "VALUES ('2026-12-09', 1, 30, 'erp:work_order:1:e1')")
        conn.execute(
            "INSERT INTO time_entries (work_date, resource_id, minutes, origin_key) "
            "VALUES ('2026-12-09', 1, 30, 'erp:work_order:1:e1')")
        raise AssertionError('重复 origin_key 应被唯一索引拒绝')
    except sqlite3.IntegrityError:
        pass
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v494.migrate(db_path) is True
    assert v494.migrate(db_path) is True
    assert v494.verify(db_path) is True
    assert _enum_codes(db_path, 'source_system') == {
        'erp', 'hcm', 'hcm_device', 'device', 'supplier'}


def test_回滚删列索引与枚举(tmp_path):
    db_path = _make_db(tmp_path)
    assert v494.migrate(db_path) is True
    assert v494.rollback(db_path) is True
    assert v494.verify(db_path) is False

    columns = _columns(db_path, 'time_entries')
    for column in ('source_system', 'origin_key', 'started_at', 'ended_at',
                   'ot_minutes', 'approval_status', 'approval_ref'):
        assert column not in columns, column
    indexes = _indexes(db_path, 'time_entries')
    assert 'uq_time_entry_origin_key' not in indexes
    assert 'idx_time_entry_resource_started' not in indexes

    conn = sqlite3.connect(str(db_path))
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM enum_types WHERE id IN "
            "('source_system', 'approval_status')").fetchone()[0] == 0
        assert conn.execute(
            'SELECT COUNT(*) FROM time_entries').fetchone()[0] == 1
    finally:
        conn.close()


def test_回滚再迁移(tmp_path):
    db_path = _make_db(tmp_path)
    assert v494.migrate(db_path) is True
    assert v494.rollback(db_path) is True
    assert v494.migrate(db_path) is True
    assert v494.verify(db_path) is True

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
