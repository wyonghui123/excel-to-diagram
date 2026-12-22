# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在最小 sqlite 库上直写种子表 DDL，验证 v558 的建表/播种/幂等/回滚。
"""[B2-T10] v558 招聘 ATS 迁移：7 表 + 12 业务索引 + 10 枚举 + 21 权限
+ 4 参数 + 4 编号序列，全部幂等、可回滚。

依据: docs/specs/spec-hcm-recruiting-b2-2026-12-13.md §6.1（迁移内容）/ §12.1

口径:
  · 最小库只建 5 张被播种的表（enum_types / enum_values / permissions /
    control_parameter_defs / number_sequences），其余主数据表由真实外键
    引用但不需要存在（sqlite 建表时不校验 FK 目标）；
  · 两次 apply 不报错、计数不变 = 幂等；rollback 后表/种子全清；
  · 12 条业务索引按名称与唯一性断言（生成器自动补的 tenant/uid 索引不在此列）。
"""

import sqlite3

import pytest

from meta.migrations import v558__hcm_recruiting_b2 as v558

BASE_DDL = (
    """CREATE TABLE enum_types (
        id VARCHAR(64) PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        category VARCHAR(20),
        mutability VARCHAR(20),
        dimension_schema TEXT,
        description TEXT,
        created_at DATETIME
    )""",
    """CREATE TABLE enum_values (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        enum_type_id VARCHAR(64) NOT NULL,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(100),
        name_en VARCHAR(100),
        sort_order INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        is_system INTEGER DEFAULT 0,
        created_at DATETIME
    )""",
    """CREATE TABLE permissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(100) NOT NULL UNIQUE,
        name VARCHAR(200),
        resource_type VARCHAR(64),
        action VARCHAR(64)
    )""",
    """CREATE TABLE control_parameter_defs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(100) NOT NULL,
        name VARCHAR(200),
        description TEXT,
        domain VARCHAR(20),
        value_type VARCHAR(20),
        default_value TEXT,
        status VARCHAR(20),
        created_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE number_sequences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(40) NOT NULL UNIQUE,
        name VARCHAR(100),
        pattern VARCHAR(200),
        scope_fields TEXT,
        date_field VARCHAR(40),
        start_value INTEGER DEFAULT 1,
        on_exhaust VARCHAR(20),
        preview TEXT,
        status VARCHAR(20),
        description TEXT,
        created_at DATETIME
    )""",
)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / 'v558.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in BASE_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return path


def _count(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()[0]


def test_建表与索引与种子齐备(db_path):
    assert v558.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        for table in v558.TABLE_ORDER:
            assert v558._has_table(conn, table), table
            columns = set(v558._column_names(conn, table))
            missing = [c for c in v558.REQUIRED_COLUMNS[table] if c not in columns]
            assert not missing, '%s 缺列 %s' % (table, missing)

        indexes = set()
        for table in v558.TABLE_ORDER:
            indexes |= set(v558._index_names(conn, table))
        for name in v558.BUSINESS_INDEXES:
            assert name in indexes, '缺业务索引 %s' % name

        # 唯一索引确实唯一
        for table, name in (
                ('offers', 'ux_offer_application'),
                ('offers', 'ux_offer_hire_employee'),
                ('candidates', 'ux_candidate_phone'),
                ('interviews', 'ux_interview_application_round'),
                ('job_applications', 'ux_job_application_attempt'),
                ('offer_revisions', 'ux_offer_revision'),
                ('interview_participants', 'ux_interview_participant')):
            rows = conn.execute('PRAGMA index_list("%s")' % table).fetchall()
            match = [row for row in rows if row[1] == name]
            assert match, (table, name)
            assert match[0][2] == 1, '%s 应为唯一索引' % name

        assert _count(conn, 'SELECT COUNT(*) FROM enum_types') == 10
        assert _count(conn, 'SELECT COUNT(*) FROM enum_values') == sum(
            len(values) for _id, _name, values in v558.NEW_ENUMS)
        assert _count(conn, 'SELECT COUNT(*) FROM permissions') == 21
        assert _count(conn, 'SELECT COUNT(*) FROM control_parameter_defs') == 4
        assert _count(conn, 'SELECT COUNT(*) FROM number_sequences') == 4

        # 参数口径（§12.3）
        params = dict(conn.execute(
            'SELECT code, value_type || "/" || default_value '
            'FROM control_parameter_defs WHERE tenant_id=1').fetchall())
        assert params['hcm_recruiting_candidate_retention_months'] == 'int/12'
        assert params['hcm_recruiting_offer_expire_days'] == 'int/14'
        assert params['hcm_recruiting_replacement_occupies_headcount'] == 'bool/false'
        assert params['hcm_recruiting_stage_sla_days'] == 'int/7'

        # 编号口径：4 位流水 + 对应日期列
        sequences = dict(conn.execute(
            'SELECT code, pattern || "|" || date_field || "|" || start_value '
            'FROM number_sequences').fetchall())
        assert sequences['RQ'] == 'RQ-{DATE:yyyymm}-{SEQ:4}|created_at|1'
        assert sequences['CD'] == 'CD-{DATE:yyyymm}-{SEQ:4}|created_at|1'
        assert sequences['JA'] == 'JA-{DATE:yyyymm}-{SEQ:4}|applied_at|1'
        assert sequences['OF'] == 'OF-{DATE:yyyymm}-{SEQ:4}|issued_at|1'
    finally:
        conn.close()

    assert v558.verify(str(db_path)) is True


def test_重复执行幂等(db_path):
    assert v558.migrate(str(db_path)) is True
    assert v558.migrate(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        assert _count(conn, 'SELECT COUNT(*) FROM enum_types') == 10
        assert _count(conn, 'SELECT COUNT(*) FROM permissions') == 21
        assert _count(conn, 'SELECT COUNT(*) FROM control_parameter_defs') == 4
        assert _count(conn, 'SELECT COUNT(*) FROM number_sequences') == 4
        # 每枚举类型内 code 不重复
        duplicated = conn.execute(
            'SELECT enum_type_id, code FROM enum_values '
            'GROUP BY enum_type_id, code HAVING COUNT(*) > 1').fetchall()
        assert duplicated == []
    finally:
        conn.close()

    assert v558.verify(str(db_path)) is True


def test_migrate_conn_内存库可重复调用():
    conn = sqlite3.connect(':memory:')
    try:
        for ddl in BASE_DDL:
            conn.execute(ddl)
        assert v558.migrate_conn(conn) is True
        assert v558.migrate_conn(conn) is True
        assert _count(conn, 'SELECT COUNT(*) FROM permissions') == 21
        assert _count(conn, 'SELECT COUNT(*) FROM enum_types') == 10
        assert _count(conn, 'SELECT COUNT(*) FROM control_parameter_defs') == 4
        assert _count(conn, 'SELECT COUNT(*) FROM number_sequences') == 4
    finally:
        conn.close()


def test_rollback全清(db_path):
    assert v558.migrate(str(db_path)) is True
    assert v558.rollback(str(db_path)) is True

    conn = sqlite3.connect(str(db_path))
    try:
        for table in v558.TABLE_ORDER:
            assert not v558._has_table(conn, table), table
        assert _count(conn, 'SELECT COUNT(*) FROM enum_types') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM enum_values') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM permissions') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM control_parameter_defs') == 0
        assert _count(conn, 'SELECT COUNT(*) FROM number_sequences') == 0
    finally:
        conn.close()

    # 回滚后再迁移仍可用（迁移器支持降级后重放）
    assert v558.migrate(str(db_path)) is True
    assert v558.verify(str(db_path)) is True


def test_verify_缺种子时报错(db_path):
    assert v558.migrate(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute("DELETE FROM permissions WHERE code='offer:issue'")
        conn.commit()
    finally:
        conn.close()
    assert v558.verify(str(db_path)) is False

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
