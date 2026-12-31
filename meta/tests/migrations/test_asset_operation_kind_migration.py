# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写 DDL 与种子，验证枚举/seed/回填/幂等。
# ALLOW_SQLITE_SYNTAX: 旧版基线 DDL 在 PG 分支替换为 BIGSERIAL，datetime('now') 由 compat 层翻译。
"""v457：资产作业纳入统一入口（枚举 + profile seed + 存量回填）。"""

from meta.migrations import v457__asset_operation_kind as v457
from meta.tests.test_db_support import new_compat_conn

LEGACY_DDL = (
    'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, category TEXT, '
    'mutability TEXT, dimension_schema TEXT, description TEXT, created_at DATETIME)',
    'CREATE TABLE enum_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'enum_type_id TEXT NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL, '
    'name_en TEXT NOT NULL, sort_order INTEGER NOT NULL, is_active INTEGER, '
    'is_system INTEGER, created_at DATETIME, UNIQUE (enum_type_id, code))',
    'CREATE TABLE task_kind_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'kind VARCHAR(40) NOT NULL, label VARCHAR(50) NOT NULL, '
    'category VARCHAR(20) NOT NULL, is_warehouse_task_required INTEGER NOT NULL DEFAULT 0, '
    'transaction_profile VARCHAR(30) NOT NULL, '
    "stock_mode VARCHAR(10) NOT NULL DEFAULT 'any', "
    'allowed_doc_ref_types VARCHAR(200), allowed_group_types VARCHAR(200), '
    "result_profile VARCHAR(30) NOT NULL DEFAULT 'none', "
    "phase VARCHAR(10) NOT NULL DEFAULT 'P1', is_enabled INTEGER NOT NULL DEFAULT 1, "
    'is_mobile_enabled INTEGER NOT NULL DEFAULT 0, '
    "mobile_profile VARCHAR(40) NOT NULL DEFAULT 'none', "
    'is_offline_allowed INTEGER NOT NULL DEFAULT 0, created_at DATETIME NOT NULL, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, UNIQUE (tenant_id, kind))',
    'CREATE TABLE tasks (id TEXT PRIMARY KEY, task_kind VARCHAR(40))',
    'CREATE TABLE asset_tasks (id TEXT PRIMARY KEY, task_id TEXT NOT NULL)',
)


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    pg = getattr(conn, 'is_pg_shim', False)
    for ddl in LEGACY_DDL:
        if pg:
            ddl = ddl.replace(
                'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
        conn.execute(ddl)
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability, description, "
        "created_at) VALUES ('task_kind', '作业动作类型', 'business', "
        "'extensible', 'x', datetime('now'))")
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
        "sort_order, is_active, is_system, created_at) "
        "VALUES ('task_kind', 'wms_pick', '拣货', 'Pick', 1, 1, 0, datetime('now'))")
    conn.execute(
        'INSERT INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, is_mobile_enabled, mobile_profile, '
        "is_offline_allowed, created_at, tenant_id) VALUES "
        "('wms_pick', '拣货', 'move', 1, 'move_pair', 'any', 'none', 'P0', 1, "
        "1, 'wms_default', 1, datetime('now'), 1)")
    conn.execute("INSERT INTO tasks (id, task_kind) VALUES ('T-ASSET', NULL)")
    conn.execute("INSERT INTO tasks (id, task_kind) VALUES ('T-WMS', 'wms_pick')")
    conn.execute("INSERT INTO asset_tasks (id, task_id) VALUES ('A1', 'T-ASSET')")
    conn.commit()
    return conn


def _profile(conn):
    return conn.execute(
        'SELECT is_warehouse_task_required, transaction_profile, result_profile, '
        'is_mobile_enabled, mobile_profile, is_offline_allowed '
        'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
        (v457.ASSET_KIND,)).fetchone()


def _kind(conn, task_id):
    return conn.execute('SELECT task_kind FROM tasks WHERE id = ?',
                        (task_id,)).fetchone()[0]


def test_注册枚举与seed并回填存量资产任务(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v457.migrate_conn(conn) is True
        conn.commit()
        assert _profile(conn) == (
            0, 'none', 'asset_result', 1, 'asset_default', 0)
        assert _kind(conn, 'T-ASSET') == 'asset_operation'
        assert _kind(conn, 'T-WMS') == 'wms_pick'
        assert v457.verify_conn(conn) is True
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v457.migrate_conn(conn) is True
        conn.commit()
        assert v457.migrate_conn(conn) is True
        conn.commit()
        assert _profile(conn) == (
            0, 'none', 'asset_result', 1, 'asset_default', 0)
        assert v457.verify_conn(conn) is True
    finally:
        conn.close()


def test_回滚恢复原状(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v457.migrate_conn(conn) is True
        conn.commit()
        assert v457.rollback_conn(conn) is True
        conn.commit()
        assert _profile(conn) is None
        assert _kind(conn, 'T-ASSET') is None
        codes = {r[0] for r in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id IN "
            "('task_kind', 'result_profile')")}
        assert 'asset_operation' not in codes
        assert 'asset_result' not in codes
    finally:
        conn.close()
