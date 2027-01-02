# ALLOW_RAW_SQL: 任务类型扩展迁移测试在临时 sqlite 库重建 tasks 表并直查数据
# -*- coding: utf-8 -*-
"""O2/P1 P0 修复 · v590 tasks.task_kind CHECK 扩展与画像补种。"""
from __future__ import annotations

# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL/元数据查询由 compat 翻译），SQLite 走临时库
import io
from contextlib import redirect_stdout

import pytest

from meta.migrations import v590__omni_task_kind_extension as v590
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


def _old_db():
    conn = _tds.new_compat_conn('omni_task_kind.db')
    # 既有生产库形态：tasks 只允许 14 个仓储/生产/服务值 + 唯一索引 + 存量数据
    conn.executescript("""
        CREATE TABLE tasks (
            id VARCHAR(200) PRIMARY KEY,
            code VARCHAR(200),
            title VARCHAR(200) NOT NULL,
            executor_type VARCHAR(200) NOT NULL DEFAULT 'human',
            status VARCHAR(200) NOT NULL DEFAULT 'pending',
            task_kind VARCHAR(40) CHECK (task_kind IN (
                'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move',
                'wms_stage', 'wms_pack', 'production_operation',
                'vas_operation', 'wms_inspection', 'wms_count', 'acceptance',
                'data_collection', 'service_visit', 'asset_operation')),
            created_at DATETIME,
            tenant_id INTEGER NOT NULL DEFAULT 1,
            uid TEXT(40)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_code
            ON tasks(tenant_id, code);
        INSERT INTO tasks (id, code, title, status, task_kind, created_at, uid)
        VALUES ('T-OLD', 'OLD-1', '存量拣货任务', 'pending', 'wms_pick',
                '2026-12-15 00:00:00', 'uid-old');
        CREATE TABLE enum_types (
            id VARCHAR(60) PRIMARY KEY, name VARCHAR(100), category VARCHAR(20),
            mutability VARCHAR(20), dimension_schema TEXT, description TEXT,
            created_at DATETIME
        );
        CREATE TABLE enum_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(60),
            code VARCHAR(60), name VARCHAR(100), name_en VARCHAR(100),
            sort_order INTEGER DEFAULT 0, is_active INTEGER DEFAULT 1,
            is_system INTEGER DEFAULT 0, created_at DATETIME
        );
        INSERT INTO enum_types (id, name, category, mutability, description)
        VALUES ('task_kind', '作业动作类型', 'business', 'extensible', '');
        INSERT INTO enum_values (enum_type_id, code, name, name_en, sort_order)
        VALUES ('task_kind', 'wms_pick', '拣货', 'wms_pick', 1);
        CREATE TABLE task_kind_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind VARCHAR(40) NOT NULL, label VARCHAR(50) NOT NULL,
            category VARCHAR(20) NOT NULL,
            is_warehouse_task_required INTEGER NOT NULL DEFAULT 0,
            transaction_profile VARCHAR(30) NOT NULL,
            stock_mode VARCHAR(10) NOT NULL DEFAULT 'any',
            allowed_doc_ref_types VARCHAR(200),
            allowed_group_types VARCHAR(200),
            result_profile VARCHAR(30) NOT NULL DEFAULT 'none',
            is_mobile_enabled INTEGER NOT NULL DEFAULT 0,
            mobile_profile VARCHAR(40) NOT NULL DEFAULT 'none',
            is_offline_allowed INTEGER NOT NULL DEFAULT 0,
            offline_ttl_minutes INTEGER NOT NULL DEFAULT 4320,
            phase VARCHAR(10) NOT NULL DEFAULT 'P1',
            is_enabled INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL,
            tenant_id INTEGER NOT NULL DEFAULT 1,
            UNIQUE (tenant_id, kind)
        );
        CREATE TABLE menus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            menu_code VARCHAR(200) UNIQUE NOT NULL,
            menu_name VARCHAR(200) NOT NULL, menu_path VARCHAR(500),
            page_type VARCHAR(200) NOT NULL DEFAULT 'object_list',
            object_types TEXT, primary_object_type VARCHAR(100),
            bo_bindings TEXT, required_permissions TEXT,
            required_any_permission INTEGER DEFAULT 0,
            data_permission_hint TEXT, page_config TEXT,
            parent_menu VARCHAR(200), icon VARCHAR(200), color VARCHAR(50),
            description VARCHAR(500), sort_order INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1, show_in_sidebar INTEGER DEFAULT 1,
            auto_generated INTEGER DEFAULT 0
        );
    """)
    return conn


def test_v590_rebuilds_task_kind_check_and_keeps_data():
    conn = _old_db()
    with redirect_stdout(io.StringIO()):
        result = v590.migrate_conn(conn)
    assert result['rebuilt'] is True
    assert result['enum_values'] == len(v590.NEW_TASK_KINDS)
    # 存量数据保留
    old = conn.execute('SELECT * FROM tasks WHERE id = ?', ('T-OLD',)).fetchone()
    assert old is not None
    # CHECK 已包含全渠道/渠道任务类型，可真实落库
    conn.execute(
        "INSERT INTO tasks (id, code, title, executor_type, task_kind, "
        "status, created_at, tenant_id) VALUES "
        "('T-NEW1', 'N1', '门店拣货', 'human', 'store_pick', 'pending', "
        "'2026-12-15 00:00:00', 1)")
    conn.execute(
        "INSERT INTO tasks (id, code, title, executor_type, task_kind, "
        "status, created_at, tenant_id) VALUES "
        "('T-NEW2', 'N2', '短拣', 'human', 'store_short_pick', 'pending', "
        "'2026-12-15 00:00:00', 1)")
    conn.execute(
        "INSERT INTO tasks (id, code, title, executor_type, task_kind, "
        "status, created_at, tenant_id) VALUES "
        "('T-NEW3', 'N3', '渠道异常', 'human', 'channel_order_exception', "
        "'pending', '2026-12-15 00:00:00', 1)")
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='tasks'"
    ).fetchone()[0]
    for code, _label in v590.NEW_TASK_KINDS:
        assert "'%s'" % code in sql
    # 13 全渠道画像 + 16 B2C 画像 = 29
    count = conn.execute(
        'SELECT COUNT(*) FROM task_kind_profiles').fetchone()[0]
    assert count == 29
    # 索引重建
    indexes = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='index' "
        "AND tbl_name='tasks'").fetchall()}
    assert 'uq_tasks_code' in indexes
    assert 'idx_tasks_kind_status' in indexes
    assert v590.verify_conn(conn) is True
    # 幂等重跑
    with redirect_stdout(io.StringIO()):
        second = v590.migrate_conn(conn)
    assert second['rebuilt'] is False
    assert second['enum_values'] == 0
    assert second['task_kind_profiles'] == 0
    assert v590.verify_conn(conn) is True


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
