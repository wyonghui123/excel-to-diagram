# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写依赖表最小 DDL。
"""[R1-T3] v533 请假原因字典迁移：建表 / 补列 / 索引 / 幂等 / 回滚。

依据: docs/specs/spec-hcm-attendance-residuals-2026-12-11.md §1.4 / §1.5 T1
"""

import sqlite3

from meta.migrations import v533__hcm_absence_reason_dictionary as v533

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
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            if not with_requests and 'absence_requests' in ddl:
                continue
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return db_path


def _q(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _exists(db_path, table):
    rows = _q(db_path,
              "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
              (table,))
    return bool(rows)


def _columns(db_path, table='absence_reasons'):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()]
    finally:
        conn.close()


def _indexes(db_path, table='absence_reasons'):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % table).fetchall()}
    finally:
        conn.close()


def test_建表补列并建索引(tmp_path):
    db_path = _make_db(tmp_path)
    assert not _exists(db_path, 'absence_reasons')

    assert v533.migrate(db_path) is True
    assert _exists(db_path, 'absence_reasons')
    assert v533.verify(db_path) is True

    # 补列：absence_requests.reason_id 可空
    assert 'reason_id' in _columns(db_path, 'absence_requests')
    assert _indexes(db_path, 'absence_requests') >= {'idx_absence_requests_reason'}
    assert _indexes(db_path) >= {
        'uq_absence_reasons_code', 'idx_absence_reasons_type'}

    # 字典可写入：默认状态 ACTIVE、唯一键按租户
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO absence_reasons (tenant_id, code, name) '
            "VALUES (1, 'ANNUAL_PERSONAL', '年假-个人事务')")
        conn.commit()
    finally:
        conn.close()
    assert _q(db_path, 'SELECT code, status FROM absence_reasons')[0] == (
        'ANNUAL_PERSONAL', 'active')


def test_重放幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v533.migrate(db_path) is True
    assert v533.migrate(db_path) is True
    assert _columns(db_path).count('code') == 1
    assert _columns(db_path, 'absence_requests').count('reason_id') == 1
    assert v533.verify(db_path) is True


def test_回滚删表且保留请求列(tmp_path):
    db_path = _make_db(tmp_path)
    assert v533.migrate(db_path) is True
    assert v533.rollback(db_path) is True
    assert not _exists(db_path, 'absence_reasons')
    # 回滚不回收 reason_id（不丢租户数据；列由快照重放覆盖）
    assert 'reason_id' in _columns(db_path, 'absence_requests')
    assert v533.rollback(db_path) is True


def test_请求表缺失时只建字典表(tmp_path):
    db_path = _make_db(tmp_path, with_requests=False)
    assert v533.migrate(db_path) is True
    assert _exists(db_path, 'absence_reasons')
    assert v533.verify(db_path) is True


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
