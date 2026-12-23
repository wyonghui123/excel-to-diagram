# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写数据，验证字典约束。
"""[B1-T2] v534 参保城市字典迁移：建表 / 索引 / 幂等 / 回滚 / 版本化唯一键。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.2
  · 参数按 effective_from 版本化（年度调参插新行、不覆盖历史）
  · 唯一键只能是 (tenant_id, code, effective_from)：code 为行政区划码，
    跨年不变，单独唯一会与「插新行」互斥。
"""

import sqlite3

import pytest

from meta.migrations import v534__hcm_social_insurance_city as v534


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute('CREATE TABLE _anchor (id INTEGER PRIMARY KEY)')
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


def _insert(db_path, code, effective_from, tenant_id=1, status='active'):
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            'INSERT INTO social_insurance_cities '
            '(tenant_id, code, name, effective_from, status) VALUES (?, ?, ?, ?, ?)',
            (tenant_id, code, '上海', effective_from, status))
        conn.commit()
    finally:
        conn.close()


def _exists(db_path, table):
    rows = _q(db_path,
              "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
              (table,))
    return bool(rows)


def _columns(db_path, table='social_insurance_cities'):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()]
    finally:
        conn.close()


def _indexes(db_path, table='social_insurance_cities'):
    conn = sqlite3.connect(str(db_path))
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % table).fetchall()}
    finally:
        conn.close()


def test_建表并建索引(tmp_path):
    db_path = _make_db(tmp_path)
    assert not _exists(db_path, 'social_insurance_cities')

    assert v534.migrate(db_path) is True
    assert _exists(db_path, 'social_insurance_cities')
    assert v534.verify(db_path) is True

    columns = _columns(db_path)
    for column in ('code', 'name', 'province', 'min_wage_amount', 'si_base_lower',
                   'si_base_upper', 'effective_from', 'status'):
        assert column in columns
    assert _indexes(db_path) >= {
        'ux_social_insurance_city_code_effective',
        'idx_social_insurance_city_status',
    }

    # 字典可写入：默认状态 ACTIVE
    _insert(db_path, '310000', '2026-01-01')
    assert _q(db_path,
              "SELECT code, status FROM social_insurance_cities")[0] == ('310000', 'active')


def test_重放幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v534.migrate(db_path) is True
    assert v534.migrate(db_path) is True
    assert _columns(db_path).count('code') == 1
    assert v534.verify(db_path) is True


def test_回滚删表(tmp_path):
    db_path = _make_db(tmp_path)
    assert v534.migrate(db_path) is True
    assert v534.rollback(db_path) is True
    assert not _exists(db_path, 'social_insurance_cities')
    assert v534.rollback(db_path) is True


def test_表缺失时verify跳过(tmp_path):
    db_path = _make_db(tmp_path)
    assert v534.verify(db_path) is True


def test_同code同生效日重复被拒(tmp_path):
    db_path = _make_db(tmp_path)
    assert v534.migrate(db_path) is True
    _insert(db_path, '310000', '2026-01-01')
    with pytest.raises(sqlite3.IntegrityError):
        _insert(db_path, '310000', '2026-01-01')
    assert len(_q(db_path, 'SELECT id FROM social_insurance_cities')) == 1


def test_年度调参插新行不覆盖历史(tmp_path):
    db_path = _make_db(tmp_path)
    assert v534.migrate(db_path) is True
    _insert(db_path, '310000', '2025-07-01')
    _insert(db_path, '310000', '2026-07-01')
    rows = _q(db_path,
              'SELECT effective_from FROM social_insurance_cities '
              "WHERE code='310000' ORDER BY effective_from")
    assert [row[0] for row in rows] == ['2025-07-01', '2026-07-01']


def test_同code跨租户互不影响(tmp_path):
    db_path = _make_db(tmp_path)
    assert v534.migrate(db_path) is True
    _insert(db_path, '310000', '2026-01-01', tenant_id=1)
    _insert(db_path, '310000', '2026-01-01', tenant_id=2)
    assert len(_q(db_path, 'SELECT id FROM social_insurance_cities')) == 2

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
