# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库手写 DDL 与种子，验证 seed/幂等/回滚。
# ALLOW_RAW_SQL: 迁移测试在隔离库手写 DDL 与种子，验证 seed/幂等/回滚。
"""v460：上门服务允许离线确认 + 离线时效元数据。"""

from meta.migrations import v460__service_visit_offline as v460
from meta.tests.test_db_support import new_compat_conn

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
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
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
    return conn


def _profile(conn, kind):
    return conn.execute(
        'SELECT is_offline_allowed, offline_ttl_minutes '
        'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
        (kind,)).fetchone()


def test_仅上门服务允许离线(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v460.migrate_conn(conn) is True
        assert _profile(conn, 'service_visit') == (1, 4320)
        assert _profile(conn, 'acceptance') == (0, 4320)
        assert v460.verify_conn(conn) is True
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v460.migrate_conn(conn) is True
        assert v460.migrate_conn(conn) is True
        assert _profile(conn, 'service_visit') == (1, 4320)
        assert _profile(conn, 'acceptance') == (0, 4320)
        assert v460.verify_conn(conn) is True
    finally:
        conn.close()


def test_回滚归零(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v460.migrate_conn(conn) is True
        assert v460.rollback_conn(conn) is True
        assert _profile(conn, 'service_visit') == (0, 4320)
        assert _profile(conn, 'acceptance') == (0, 4320)
        assert v460.verify_conn(conn) is False
    finally:
        conn.close()


def test_service_result异常时前置断言失败(tmp_path):
    conn = _make_db(tmp_path, service_result='none')
    try:
        assert v460.migrate_conn(conn) is False
        columns = [row[1] for row in
                   conn.execute('PRAGMA table_info(task_kind_profiles)')]
        assert 'offline_ttl_minutes' not in columns
    finally:
        conn.close()
