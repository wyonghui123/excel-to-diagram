# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 DDL 与种子，验证 seed/幂等/回滚。
"""v460：上门服务允许离线确认 + 离线时效元数据。"""

import sqlite3

from meta.migrations import v460__service_visit_offline as v460

LEGACY_DDL = (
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
)


def _make_db(tmp_path, *, service_result='service_result'):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in LEGACY_DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'is_warehouse_task_required, transaction_profile, stock_mode, '
            'result_profile, phase, is_enabled, is_mobile_enabled, mobile_profile, '
            "is_offline_allowed, created_at, tenant_id) VALUES "
            "('acceptance', '验收', 'verify', 0, 'none', 'any', "
            "'acceptance_result', 'P1', 1, 1, 'acceptance_default', 0, "
            "datetime('now'), 1)")
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'is_warehouse_task_required, transaction_profile, stock_mode, '
            'result_profile, phase, is_enabled, is_mobile_enabled, mobile_profile, '
            "is_offline_allowed, created_at, tenant_id) VALUES "
            "('service_visit', '上门服务', 'verify', 0, 'wo_pair', 'none', "
            "?, 'P1', 1, 1, 'service_default', 0, datetime('now'), 1)",
            (service_result,))
        conn.commit()
    finally:
        conn.close()
    return db_path


def _profile(db_path, kind):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(
            'SELECT is_offline_allowed, offline_ttl_minutes '
            'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            (kind,)).fetchone()
    finally:
        conn.close()


def test_仅上门服务允许离线(tmp_path):
    db_path = _make_db(tmp_path)
    assert v460.migrate(db_path) is True

    assert _profile(db_path, 'service_visit') == (1, 4320)
    assert _profile(db_path, 'acceptance') == (0, 4320)
    assert v460.verify(db_path) is True


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v460.migrate(db_path) is True
    assert v460.migrate(db_path) is True

    assert _profile(db_path, 'service_visit') == (1, 4320)
    assert _profile(db_path, 'acceptance') == (0, 4320)
    assert v460.verify(db_path) is True


def test_回滚归零(tmp_path):
    db_path = _make_db(tmp_path)
    assert v460.migrate(db_path) is True
    assert v460.rollback(db_path) is True

    assert _profile(db_path, 'service_visit') == (0, 4320)
    assert _profile(db_path, 'acceptance') == (0, 4320)
    assert v460.verify(db_path) is False


def test_service_result异常时前置断言失败(tmp_path):
    db_path = _make_db(tmp_path, service_result='none')
    assert v460.migrate(db_path) is False
    conn = sqlite3.connect(str(db_path))
    try:
        columns = [row[1] for row in
                   conn.execute('PRAGMA table_info(task_kind_profiles)')]
    finally:
        conn.close()
    assert 'offline_ttl_minutes' not in columns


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
