# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库建 reason_codes/enum/编号最小表并插旧库种子行，
# 用文件自身声明豁免 raw-SQL 守卫；不写进程级 env，避免 --all 同进程泄漏。
"""v414：设备停机台账建表 + reason_codes.scope 扩 equipment + 字典/原因码/编号播种。"""

import sqlite3

from meta.migrations import v414__equipment_runtime_p1 as v414


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    # 旧库：reason_codes.scope 的 CHECK 不含 equipment
    conn.execute(
        "CREATE TABLE reason_codes ("
        " id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " scope VARCHAR(20) NOT NULL CHECK ("
        "scope IN ('production', 'quality', 'wms', 'transport', 'common')),"
        " code VARCHAR(30) NOT NULL,"
        " name VARCHAR(100) NOT NULL,"
        " category VARCHAR(30),"
        " description VARCHAR(255),"
        " is_active INTEGER NOT NULL DEFAULT 1,"
        " sort_order INTEGER,"
        " created_at DATETIME,"
        " updated_at DATETIME)")
    conn.execute(
        "INSERT INTO reason_codes (scope, code, name, category, is_active, "
        "sort_order) VALUES ('production', 'SCRAP_X', '旧原因', 'scrap', 1, 10)")
    conn.execute(
        'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
        'category TEXT, mutability TEXT, dimension_schema TEXT, '
        'description TEXT, created_at TEXT)')
    conn.execute(
        'CREATE TABLE enum_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'enum_type_id TEXT, code TEXT, name TEXT, name_en TEXT, '
        'sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
        'created_at TEXT)')
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('reason_code_scope', '原因码适用范围', 'business', 'extensible')")
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name, sort_order, is_active) "
        "VALUES ('reason_code_scope', 'production', '生产', 0, 1)")
    conn.execute(
        'CREATE TABLE number_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'code TEXT UNIQUE, name TEXT, pattern TEXT, date_field TEXT, '
        'start_value INTEGER, on_exhaust TEXT, status TEXT, description TEXT, '
        'created_at TEXT)')
    conn.commit()
    conn.close()
    return db_path


def _query(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _columns(db_path, table):
    return {row[1] for row in _query(db_path, 'PRAGMA table_info(%s)' % table)}


def test_migrate_creates_table_and_seeds(tmp_path):
    db_path = _make_db(tmp_path)

    assert v414.migrate(db_path) is True
    assert v414.verify(db_path) is True

    columns = _columns(db_path, 'equipment_downtimes')
    for name in ('downtime_no', 'equipment_id', 'start_at', 'end_at',
                 'downtime_type', 'source', 'reason_code_id', 'reason_code',
                 'reason_name', 'work_order_id', 'comment', 'tenant_id'):
        assert name in columns

    index_sql = _query(
        db_path,
        "SELECT sql FROM sqlite_master WHERE type='index' "
        "AND name='uk_equipment_downtime_open'")
    assert index_sql and 'end_at IS NULL' in index_sql[0][0]

    assert _query(db_path, "SELECT COUNT(*) FROM reason_codes "
                           "WHERE scope='equipment'")[0][0] == len(v414.REASON_SEEDS)
    # 旧原因码保留
    assert _query(db_path, "SELECT COUNT(*) FROM reason_codes "
                           "WHERE scope='production' AND code='SCRAP_X'")[0][0] == 1

    # CHECK 已支持 equipment（重建后可写入）
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO reason_codes (scope, code, name, category, is_active) "
            "VALUES ('equipment', 'TMP_TEST', '临时', 'downtime', 1)")
        conn.commit()
    finally:
        conn.close()

    assert _query(db_path, "SELECT COUNT(*) FROM number_sequences "
                           "WHERE code='EQUIPMENT_DOWNTIME_NO'")[0][0] == 1
    assert _query(
        db_path,
        "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='equipment_downtime_type'"
    )[0][0] == len(v414.DOWNTIME_TYPE_VALUES)
    assert _query(
        db_path,
        "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='reason_code_scope' "
        "AND code='equipment'")[0][0] == 1


def test_migrate_is_idempotent(tmp_path):
    db_path = _make_db(tmp_path)

    assert v414.migrate(db_path) is True
    assert v414.migrate(db_path) is True
    assert v414.verify(db_path) is True

    assert _query(db_path, "SELECT COUNT(*) FROM reason_codes "
                           "WHERE scope='equipment'")[0][0] == len(v414.REASON_SEEDS)
    assert _query(
        db_path,
        "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='equipment_downtime_type'"
    )[0][0] == len(v414.DOWNTIME_TYPE_VALUES)
    assert _query(db_path, "SELECT COUNT(*) FROM number_sequences "
                           "WHERE code='EQUIPMENT_DOWNTIME_NO'")[0][0] == 1


def test_rollback_removes_seeds_and_empty_table(tmp_path):
    db_path = _make_db(tmp_path)
    assert v414.migrate(db_path) is True

    assert v414.rollback(db_path) is True

    assert not _query(db_path, "SELECT name FROM sqlite_master WHERE type='table' "
                               "AND name='equipment_downtimes'")
    assert _query(db_path, "SELECT COUNT(*) FROM reason_codes "
                           "WHERE scope='equipment'")[0][0] == 0
    assert _query(db_path, "SELECT COUNT(*) FROM number_sequences "
                           "WHERE code='EQUIPMENT_DOWNTIME_NO'")[0][0] == 0
    assert _query(
        db_path,
        "SELECT COUNT(*) FROM enum_values WHERE enum_type_id='equipment_downtime_type'"
    )[0][0] == 0
    # 旧数据不受影响
    assert _query(db_path, "SELECT COUNT(*) FROM reason_codes "
                           "WHERE scope='production' AND code='SCRAP_X'")[0][0] == 1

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
