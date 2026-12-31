# ALLOW_SQLITE_SYNTAX: 迁移测试夹具经 new_compat_conn 翻译（AUTOINCREMENT 由兼容层改写为 PG IDENTITY），
# 兼容层翻译 sqlite_master/PRAGMA，双后端（SQLite/PG）均已验证。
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
from meta.tests import test_db_support as _tds


def _make_db(tmp_path):
    conn = _tds.new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.execute('CREATE TABLE _anchor (id INTEGER PRIMARY KEY)')
    conn.commit()
    return conn


def _q(conn, sql, params=()):
    return conn.execute(sql, params).fetchall()


def _insert(conn, code, effective_from, tenant_id=1, status='active'):
    conn.execute(
        'INSERT INTO social_insurance_cities '
        '(tenant_id, code, name, effective_from, status) VALUES (?, ?, ?, ?, ?)',
        (tenant_id, code, '上海', effective_from, status))
    conn.commit()


def _exists(conn, table):
    rows = _q(conn,
              "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
              (table,))
    return bool(rows)


def _columns(conn, table='social_insurance_cities'):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table).fetchall()]


def _indexes(conn, table='social_insurance_cities'):
    return {row[1] for row in conn.execute(
        'PRAGMA index_list("%s")' % table).fetchall()}


def test_建表并建索引(tmp_path):
    conn = _make_db(tmp_path)
    assert not _exists(conn, 'social_insurance_cities')

    assert v534.migrate_conn(conn) is True
    assert _exists(conn, 'social_insurance_cities')
    assert v534.verify_conn(conn) is True

    columns = _columns(conn)
    for column in ('code', 'name', 'province', 'min_wage_amount', 'si_base_lower',
                   'si_base_upper', 'effective_from', 'status'):
        assert column in columns
    assert _indexes(conn) >= {
        'ux_social_insurance_city_code_effective',
        'idx_social_insurance_city_status',
    }

    # 字典可写入：默认状态 ACTIVE
    _insert(conn, '310000', '2026-01-01')
    assert _q(conn,
              "SELECT code, status FROM social_insurance_cities")[0] == ('310000', 'active')


def test_重放幂等(tmp_path):
    conn = _make_db(tmp_path)
    assert v534.migrate_conn(conn) is True
    assert v534.migrate_conn(conn) is True
    assert _columns(conn).count('code') == 1
    assert v534.verify_conn(conn) is True


def test_回滚删表(tmp_path):
    conn = _make_db(tmp_path)
    assert v534.migrate_conn(conn) is True
    assert v534.rollback_conn(conn) is True
    assert not _exists(conn, 'social_insurance_cities')
    assert v534.rollback_conn(conn) is True


def test_表缺失时verify跳过(tmp_path):
    conn = _make_db(tmp_path)
    assert v534.verify_conn(conn) is True


def test_同code同生效日重复被拒(tmp_path):
    conn = _make_db(tmp_path)
    assert v534.migrate_conn(conn) is True
    _insert(conn, '310000', '2026-01-01')
    with pytest.raises(sqlite3.IntegrityError):
        _insert(conn, '310000', '2026-01-01')
    assert len(_q(conn, 'SELECT id FROM social_insurance_cities')) == 1


def test_年度调参插新行不覆盖历史(tmp_path):
    conn = _make_db(tmp_path)
    assert v534.migrate_conn(conn) is True
    _insert(conn, '310000', '2025-07-01')
    _insert(conn, '310000', '2026-07-01')
    rows = _q(conn,
              'SELECT effective_from FROM social_insurance_cities '
              "WHERE code='310000' ORDER BY effective_from")
    assert [row[0] for row in rows] == ['2025-07-01', '2026-07-01']


def test_同code跨租户互不影响(tmp_path):
    conn = _make_db(tmp_path)
    assert v534.migrate_conn(conn) is True
    _insert(conn, '310000', '2026-01-01', tenant_id=1)
    _insert(conn, '310000', '2026-01-01', tenant_id=2)
    assert len(_q(conn, 'SELECT id FROM social_insurance_cities')) == 2
