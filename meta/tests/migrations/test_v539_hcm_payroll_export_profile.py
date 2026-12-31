# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT / PRAGMA / sqlite_master 由兼容层改写），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在临时库手写枚举 / 依赖表结构。
"""[B1-T5] v539 薪资导出方案迁移：建表 / 索引 / 目标系统与文件格式枚举 / 5 条默认列映射 /
employee_payroll_profiles 补 payroll_export_profile_id（含索引）/ 幂等 / 回滚。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.5
"""

import json

import pytest

from meta.migrations import v539__hcm_payroll_export_profile as v539
from meta.services.payroll_export_profile_service import allowed_source_fields
from meta.tests import test_db_support as _tds


def _make_conn(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, '
        'category TEXT, mutability TEXT, dimension_schema TEXT, '
        'description TEXT, created_at TEXT)')
    conn.execute(
        'CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
        'name_en TEXT, sort_order INTEGER, is_active INTEGER, '
        'is_system INTEGER, created_at TEXT)')
    # 薪资关系表最小结构（真实 DDL 见 generated_schema.sql）
    conn.execute(
        'CREATE TABLE employee_payroll_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, '
        'employee_id INTEGER NOT NULL, status VARCHAR(16) NOT NULL DEFAULT \'ACTIVE\', '
        'tenant_id INTEGER NOT NULL DEFAULT 1)')
    conn.commit()
    return conn


@pytest.fixture
def conn(tmp_path):
    c = _make_conn(tmp_path)
    yield c
    c.close()


def _q(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _columns(conn, table):
    return {row[1] for row in _q(conn, 'PRAGMA table_info("%s")' % table)}


def _indexes(conn, table):
    return {row[1] for row in _q(conn, 'PRAGMA index_list("%s")' % table)}


def test_建表索引与补列(conn):
    assert v539.migrate_conn(conn) is True

    columns = _columns(conn, 'payroll_export_profiles')
    for name in v539.REQUIRED_COLUMNS:
        assert name in columns, name
    indexes = _indexes(conn, 'payroll_export_profiles')
    for name in v539.REQUIRED_INDEXES:
        assert name in indexes, name

    assert v539.PROFILE_COLUMN in _columns(conn, 'employee_payroll_profiles')
    assert v539.PROFILE_INDEX in _indexes(conn, 'employee_payroll_profiles')
    assert v539.verify_conn(conn) is True


def test_目标系统与文件格式枚举(conn):
    v539.migrate_conn(conn)
    systems = [row[0] for row in _q(
        conn, 'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        ('payroll_target_system',))]
    assert systems == ['GENERIC_CSV', 'SAP_HCM', 'WORKDAY', 'YONYOU', 'KINGDEE']
    formats = [row[0] for row in _q(
        conn, 'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        ('payroll_export_file_format',))]
    assert formats == ['CSV', 'XLSX', 'JSON']


def test_默认列映射种子且只在DTO白名单内(conn):
    v539.migrate_conn(conn)
    rows = _q(conn, 'SELECT code, target_system, column_mapping_json FROM '
                    'payroll_export_profiles WHERE tenant_id=? ORDER BY code', (1,))
    assert [row[0] for row in rows] == ['GENERIC_CSV', 'KINGDEE', 'SAP_HCM',
                                        'WORKDAY', 'YONYOU']
    for code, target_system, mapping_json in rows:
        assert target_system == code
        entries = json.loads(mapping_json)
        assert entries, code
        sources = {e['source_field'] for e in entries}
        assert sources <= allowed_source_fields(), code
        assert {'employee_no', 'item_code'} <= sources, code
        assert sources & {'quantity', 'amount'}, code


def test_重复执行幂等(conn):
    v539.migrate_conn(conn)
    before = _q(conn, 'SELECT COUNT(*) FROM payroll_export_profiles')[0][0]
    v539.migrate_conn(conn)
    assert _q(conn, 'SELECT COUNT(*) FROM payroll_export_profiles')[0][0] == before == 5
    assert len(_q(conn, 'SELECT code FROM enum_values WHERE enum_type_id=?',
                  ('payroll_target_system',))) == 5


def test_回滚(conn):
    v539.migrate_conn(conn)
    assert v539.rollback_conn(conn) is True
    conn.commit()
    tables = {row[0] for row in _q(conn,
                                   "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'payroll_export_profiles' not in tables
    assert not _q(conn, 'SELECT 1 FROM enum_types WHERE id=?',
                  ('payroll_target_system',))
    assert v539.PROFILE_INDEX not in _indexes(conn, 'employee_payroll_profiles')


def test_快照建表时_verify_跳过(tmp_path):
    conn = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v539.verify_conn(conn) is True
    finally:
        conn.close()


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
