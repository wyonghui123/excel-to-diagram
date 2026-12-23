# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 DDL 与种子，验证枚举/seed/回填/幂等。
"""v457：资产作业纳入统一入口（枚举 + profile seed + 存量回填）。"""

import sqlite3

from meta.migrations import v457__asset_operation_kind as v457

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


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in LEGACY_DDL:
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
    finally:
        conn.close()
    return db_path


def _profile(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            'SELECT is_warehouse_task_required, transaction_profile, result_profile, '
            'is_mobile_enabled, mobile_profile, is_offline_allowed '
            'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            (v457.ASSET_KIND,)).fetchone()
    finally:
        conn.close()


def _kind(db_path, task_id):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute('SELECT task_kind FROM tasks WHERE id = ?',
                            (task_id,)).fetchone()[0]
    finally:
        conn.close()


def test_注册枚举与seed并回填存量资产任务(tmp_path):
    db_path = _make_db(tmp_path)
    assert v457.migrate(db_path) is True

    assert _profile(db_path) == (0, 'none', 'asset_result', 1, 'asset_default', 0)
    assert _kind(db_path, 'T-ASSET') == 'asset_operation'
    assert _kind(db_path, 'T-WMS') == 'wms_pick'
    assert v457.verify(db_path) is True


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v457.migrate(db_path) is True
    assert v457.migrate(db_path) is True
    assert _profile(db_path) == (0, 'none', 'asset_result', 1, 'asset_default', 0)
    assert v457.verify(db_path) is True


def test_回滚恢复原状(tmp_path):
    db_path = _make_db(tmp_path)
    assert v457.migrate(db_path) is True
    assert v457.rollback(db_path) is True

    assert _profile(db_path) is None
    assert _kind(db_path, 'T-ASSET') is None
    conn = sqlite3.connect(str(db_path))
    try:
        codes = {r[0] for r in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id IN "
            "('task_kind', 'result_profile')")}
    finally:
        conn.close()
    assert 'asset_operation' not in codes
    assert 'asset_result' not in codes


# --- P2 PG 兼容（批 68）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
