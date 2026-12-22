# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 enum_types / enum_values 基线 DDL。
"""v559 —— schema lint 枚举种子迁移。

依据:
  meta/tools/schema_lint.py（LINT-2）
  meta/migrations/v559__schema_lint_enum_seed.py

断言:
  1. 3 个新枚举类型 + 13 个枚举值播种成功；
  2. stock_segment_type 追加 supplier_custody（幂等，不重复）；
  3. 重复 migrate 为 no-op；rollback 恢复迁移前状态。
"""

import sqlite3

import pytest

from meta.migrations import v559__schema_lint_enum_seed as v559

pytestmark = pytest.mark.unit

_BASE_DDL = (
    'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, category TEXT, '
    'mutability TEXT, dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
    'name_en TEXT, sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
    'created_at TEXT)',
)

_SEGMENT_CODES = ('owned', 'project_task', 'customer_consignment', 'retail', 'speculative', 'customer_owned')


def _make_db(tmp_path):
    path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in _BASE_DDL:
            conn.execute(ddl)
        # v205 已播种的 stock_segment_type 基线（不含 supplier_custody）
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability) "
            "VALUES ('stock_segment_type', '库存段类型', 'business', 'extensible')")
        conn.executemany(
            'INSERT INTO enum_values (enum_type_id, code, name, name_en, sort_order, '
            "is_active, is_system) VALUES ('stock_segment_type', ?, ?, ?, ?, 1, 0)",
            [(code, code, code.upper(), i + 1) for i, code in enumerate(_SEGMENT_CODES)])
        conn.commit()
    finally:
        conn.close()
    return path


def _q(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _count(path, enum_type_id):
    return _q(path, 'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
              (enum_type_id,))[0][0]


def test_播种新枚举与追加值(tmp_path):
    path = _make_db(tmp_path)
    assert v559.migrate(path) is True
    assert v559.verify(path) is True

    types = {row[0] for row in _q(path, 'SELECT id FROM enum_types')}
    assert {'stocking_type', 'freight_order_status',
            'piece_rate_warning_severity'} <= types

    assert _count(path, 'stocking_type') == 7
    assert _count(path, 'freight_order_status') == 4
    assert _count(path, 'piece_rate_warning_severity') == 2
    assert _count(path, 'stock_segment_type') == len(_SEGMENT_CODES) + 1

    codes = {row[0] for row in _q(
        path, "SELECT code FROM enum_values WHERE enum_type_id='stocking_type'")}
    assert codes == {'standard', 'transit', 'qc_hold', 'receiving',
                     'line_side', 'service_van', 'returns'}
    assert _q(path, "SELECT code FROM enum_values WHERE enum_type_id="
                    "'stock_segment_type' AND code='supplier_custody'")
    # sort_order 连续
    orders = [row[0] for row in _q(
        path, "SELECT sort_order FROM enum_values WHERE enum_type_id='stocking_type' "
        'ORDER BY sort_order')]
    assert orders == list(range(1, 8))


def test_重复执行幂等(tmp_path):
    path = _make_db(tmp_path)
    assert v559.migrate(path) is True
    first = (_q(path, 'SELECT COUNT(*) FROM enum_types')[0][0],
             _q(path, 'SELECT COUNT(*) FROM enum_values')[0][0])
    assert v559.migrate(path) is True
    second = (_q(path, 'SELECT COUNT(*) FROM enum_types')[0][0],
              _q(path, 'SELECT COUNT(*) FROM enum_values')[0][0])
    assert first == second
    assert v559.verify(path) is True


def test_回滚恢复迁移前(tmp_path):
    path = _make_db(tmp_path)
    assert v559.migrate(path) is True
    assert v559.rollback(path) is True
    assert [row[0] for row in _q(path, 'SELECT id FROM enum_types')] == ['stock_segment_type']
    assert _count(path, 'stock_segment_type') == len(_SEGMENT_CODES)
    assert _q(path, "SELECT code FROM enum_values WHERE code='supplier_custody'") == []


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
