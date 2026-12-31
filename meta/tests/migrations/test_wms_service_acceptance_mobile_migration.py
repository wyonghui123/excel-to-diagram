# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库手写 DDL 与种子，验证 seed/幂等/回滚。
# ALLOW_RAW_SQL: 迁移测试在隔离库手写 DDL 与种子，验证 seed/幂等/回滚。
"""v459：验收 / 上门服务放开手持执行（acceptance + service_visit）。"""

from meta.migrations import v459__service_acceptance_mobile as v459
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


def _make_db(tmp_path, *, with_service=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in LEGACY_DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, is_mobile_enabled, mobile_profile, '
        "is_offline_allowed, created_at, tenant_id) VALUES "
        "('acceptance', '验收', 'verify', 0, 'none', 'any', "
        "'acceptance_result', 'P1', 1, 0, 'none', 0, datetime('now'), 1)")
    if with_service:
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'is_warehouse_task_required, transaction_profile, stock_mode, '
            'result_profile, phase, is_enabled, is_mobile_enabled, mobile_profile, '
            "is_offline_allowed, created_at, tenant_id) VALUES "
            "('service_visit', '上门服务', 'verify', 0, 'wo_pair', 'none', "
            "'service_result', 'P1', 1, 0, 'none', 0, datetime('now'), 1)")
    conn.commit()
    return conn


def _profile(conn, kind):
    return conn.execute(
        'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed, '
        'result_profile FROM task_kind_profiles '
        'WHERE tenant_id = 1 AND kind = ?', (kind,)).fetchone()


def test_放开验收与服务手持执行(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v459.migrate_conn(conn) is True
        assert _profile(conn, 'acceptance') == (
            1, 'acceptance_default', 0, 'acceptance_result')
        assert _profile(conn, 'service_visit') == (
            1, 'service_default', 0, 'service_result')
        assert v459.verify_conn(conn) is True
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v459.migrate_conn(conn) is True
        assert v459.migrate_conn(conn) is True
        assert _profile(conn, 'acceptance') == (
            1, 'acceptance_default', 0, 'acceptance_result')
        assert _profile(conn, 'service_visit') == (
            1, 'service_default', 0, 'service_result')
        assert v459.verify_conn(conn) is True
    finally:
        conn.close()


def test_回滚恢复禁用(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v459.migrate_conn(conn) is True
        assert v459.rollback_conn(conn) is True
        assert _profile(conn, 'acceptance') == (
            0, 'none', 0, 'acceptance_result')
        assert _profile(conn, 'service_visit') == (
            0, 'none', 0, 'service_result')
        assert v459.verify_conn(conn) is False
    finally:
        conn.close()


def test_profile缺失时不改数据(tmp_path):
    conn = _make_db(tmp_path, with_service=False)
    try:
        assert v459.migrate_conn(conn) is False
        # 先校验后更新：缺 service_visit 时 acceptance 也保持原样
        assert _profile(conn, 'acceptance') == (
            0, 'none', 0, 'acceptance_result')
    finally:
        conn.close()
