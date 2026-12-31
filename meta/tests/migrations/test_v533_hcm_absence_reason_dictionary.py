# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移测试在用例级隔离库手写依赖表最小 DDL 并直连验证。
# ALLOW_RAW_SQL: 迁移测试在隔离库手写依赖表最小 DDL。
"""[R1-T3] v533 请假原因字典迁移：建表 / 补列 / 索引 / 幂等 / 回滚。

依据: docs/specs/spec-hcm-attendance-residuals-2026-12-11.md §1.4 / §1.5 T1
"""

from meta.migrations import v533__hcm_absence_reason_dictionary as v533
from meta.tests.test_db_support import new_compat_conn

DDL = [
    'CREATE TABLE absence_types ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE orgs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE absence_requests ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
    'employee_id INTEGER NOT NULL, absence_type_id INTEGER NOT NULL, '
    'reason VARCHAR(500))',
]


def _make_db(tmp_path, with_requests=True):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        if not with_requests and 'absence_requests' in ddl:
            continue
        conn.execute(ddl)
    conn.commit()
    return conn


def _q(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _exists(conn, table):
    rows = _q(conn,
              "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
              (table,))
    return bool(rows)


def _columns(conn, table='absence_reasons'):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table).fetchall()]


def _indexes(conn, table='absence_reasons'):
    return {row[1] for row in conn.execute(
        'PRAGMA index_list("%s")' % table).fetchall()}


def test_建表补列并建索引(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert not _exists(conn, 'absence_reasons')

        assert v533.migrate_conn(conn) is True
        assert _exists(conn, 'absence_reasons')
        assert v533.verify_conn(conn) is True

        # 补列：absence_requests.reason_id 可空
        assert 'reason_id' in _columns(conn, 'absence_requests')
        assert _indexes(conn, 'absence_requests') >= {'idx_absence_requests_reason'}
        assert _indexes(conn) >= {
            'uq_absence_reasons_code', 'idx_absence_reasons_type'}

        # 字典可写入：默认状态 ACTIVE、唯一键按租户
        conn.execute(
            'INSERT INTO absence_reasons (tenant_id, code, name) '
            "VALUES (1, 'ANNUAL_PERSONAL', '年假-个人事务')")
        conn.commit()
        assert _q(conn, 'SELECT code, status FROM absence_reasons')[0] == (
            'ANNUAL_PERSONAL', 'active')
    finally:
        conn.close()


def test_重放幂等(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v533.migrate_conn(conn) is True
        assert v533.migrate_conn(conn) is True
        assert _columns(conn).count('code') == 1
        assert _columns(conn, 'absence_requests').count('reason_id') == 1
        assert v533.verify_conn(conn) is True
    finally:
        conn.close()


def test_回滚删表且保留请求列(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v533.migrate_conn(conn) is True
        assert v533.rollback_conn(conn) is True
        assert not _exists(conn, 'absence_reasons')
        # 回滚不回收 reason_id（不丢租户数据；列由快照重放覆盖）
        assert 'reason_id' in _columns(conn, 'absence_requests')
        assert v533.rollback_conn(conn) is True
    finally:
        conn.close()


def test_请求表缺失时只建字典表(tmp_path):
    conn = _make_db(tmp_path, with_requests=False)
    try:
        assert v533.migrate_conn(conn) is True
        assert _exists(conn, 'absence_reasons')
        assert v533.verify_conn(conn) is True
    finally:
        conn.close()
