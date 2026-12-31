# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写 enum_types / enum_values 基线 DDL 并查询种子。
"""v559 —— schema lint 枚举种子迁移。

断言:
  1. 3 个新枚举类型 + 14 个枚举值播种成功；
  2. stock_segment_type 追加 supplier_custody（幂等，不重复）；
  3. 重复 migrate 为 no-op；rollback 恢复迁移前状态。
"""

import pytest

from meta.migrations import v559__schema_lint_enum_seed as v559
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit

_BASE_DDL = (
    'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, category TEXT, '
    'mutability TEXT, dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
    'name_en TEXT, sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
    'created_at TEXT)',
)

_SEGMENT_CODES = ('owned', 'project_task', 'customer_consignment', 'retail',
                  'speculative', 'customer_owned')


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in _BASE_DDL:
        conn.execute(ddl)
    # v205 已播种的 stock_segment_type 基线（不含 supplier_custody）
    conn.execute(
        "INSERT INTO enum_types (id, name, category, mutability) "
        "VALUES ('stock_segment_type', '库存段类型', 'business', 'extensible')")
    for i, code in enumerate(_SEGMENT_CODES):
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
            'sort_order, is_active, is_system) '
            "VALUES ('stock_segment_type', ?, ?, ?, ?, 1, 0)",
            (code, code, code.upper(), i + 1))
    conn.commit()
    return conn


def _count(conn, enum_type_id):
    return conn.execute(
        'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
        (enum_type_id,)).fetchone()[0]


def test_播种新枚举与追加值(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v559.migrate_conn(conn) is True
        conn.commit()
        assert v559.verify_conn(conn) is True

        types = {row[0] for row in conn.execute('SELECT id FROM enum_types')}
        assert {'stocking_type', 'freight_order_status',
                'piece_rate_warning_severity'} <= types

        assert _count(conn, 'stocking_type') == 7
        assert _count(conn, 'freight_order_status') == 4
        assert _count(conn, 'piece_rate_warning_severity') == 2
        assert _count(conn, 'stock_segment_type') == len(_SEGMENT_CODES) + 1

        codes = {row[0] for row in conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id='stocking_type'")}
        assert codes == {'standard', 'transit', 'qc_hold', 'receiving',
                         'line_side', 'service_van', 'returns'}
        assert conn.execute(
            "SELECT code FROM enum_values WHERE enum_type_id="
            "'stock_segment_type' AND code='supplier_custody'").fetchall()
        orders = [row[0] for row in conn.execute(
            "SELECT sort_order FROM enum_values "
            "WHERE enum_type_id='stocking_type' ORDER BY sort_order")]
        assert orders == list(range(1, 8))
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v559.migrate_conn(conn) is True
        conn.commit()
        first = (conn.execute('SELECT COUNT(*) FROM enum_types').fetchone()[0],
                 conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0])
        assert v559.migrate_conn(conn) is True
        conn.commit()
        second = (conn.execute('SELECT COUNT(*) FROM enum_types').fetchone()[0],
                  conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0])
        assert first == second
        assert v559.verify_conn(conn) is True
    finally:
        conn.close()


def test_回滚恢复迁移前(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v559.migrate_conn(conn) is True
        conn.commit()
        assert v559.rollback_conn(conn) is True
        conn.commit()
        assert [row[0] for row in conn.execute(
            'SELECT id FROM enum_types')] == ['stock_segment_type']
        assert _count(conn, 'stock_segment_type') == len(_SEGMENT_CODES)
        assert conn.execute(
            "SELECT code FROM enum_values WHERE code='supplier_custody'"
        ).fetchall() == []
    finally:
        conn.close()
