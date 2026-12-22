# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 enum_types / piece_rate_records 最小 DDL。
"""v528：计件单价规则表 + 记录单价快照列 + 两个枚举类型。"""

import sqlite3

from meta.migrations import v528__hcm_piece_rate_rule as v528

DDL = [
    'CREATE TABLE enum_types ('
    'id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL, '
    'category VARCHAR(200) NOT NULL, mutability VARCHAR(200) NOT NULL, '
    'dimension_schema TEXT, description TEXT, created_at DATETIME)',
    'CREATE TABLE enum_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200) NOT NULL, '
    'code VARCHAR(64) NOT NULL, name VARCHAR(200) NOT NULL, name_en VARCHAR(200), '
    'sort_order INTEGER, is_active INTEGER DEFAULT 1, is_system INTEGER DEFAULT 0, '
    'created_at DATETIME)',
    # 存量库口径：无 rule_id / rule_version / price_origin / rule_snapshot_json
    'CREATE TABLE piece_rate_records ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1, '
    'employee_id INTEGER NOT NULL, work_date DATE NOT NULL, '
    'org_id INTEGER, item_id INTEGER, process_code VARCHAR(64), '
    'work_order_id INTEGER, work_order_operation_id INTEGER, time_entry_id INTEGER, '
    "source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL', "
    'origin_key VARCHAR(120) NOT NULL, good_qty REAL NOT NULL, '
    'defect_qty REAL NOT NULL DEFAULT 0, unit_price REAL NOT NULL, '
    'amount REAL NOT NULL, minutes INTEGER, '
    "status VARCHAR(16) NOT NULL DEFAULT 'DRAFT', reversal_of_id INTEGER, "
    'created_at DATETIME, updated_at DATETIME, UNIQUE (tenant_id, origin_key))',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO enum_types (id, name, category, mutability) '
            "VALUES ('piece_rate_price_origin', '计件单价来源', 'business', 'extensible')")
        conn.execute(
            'INSERT INTO piece_rate_records '
            '(tenant_id, employee_id, work_date, origin_key, good_qty, unit_price, amount) '
            "VALUES (1, 1001, '2026-12-01', 'mes:legacy:1', 10, 2, 20)")
        conn.commit()
    finally:
        conn.close()
    return db_path


def _rows(db_path, sql, params=()):
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _columns(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return [row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()]
    finally:
        conn.close()


def _codes(db_path, enum_type_id):
    return [row[0] for row in _rows(
        db_path, 'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        (enum_type_id,))]


def test_建表加列播种枚举(tmp_path):
    db_path = _make_db(tmp_path)
    assert v528.migrate(db_path) is True
    assert v528.verify(db_path) is True

    tables = {row[0] for row in _rows(
        db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {'piece_rate_rules', 'piece_rate_rule_tiers'} <= tables

    columns = _columns(db_path, 'piece_rate_records')
    for column, _ddl in v528.RECORD_COLUMNS:
        assert column in columns

    assert _codes(db_path, 'piece_rate_rule_status') == ['DRAFT', 'ACTIVE', 'ARCHIVED']
    assert _codes(db_path, 'piece_rate_tier_mode') == ['NONE', 'MARGINAL']
    # 不重复播种 v526 已存在的枚举类型
    assert _codes(db_path, 'piece_rate_price_origin') == []


def test_存量行按INPUT回填(tmp_path):
    db_path = _make_db(tmp_path)
    assert v528.migrate(db_path) is True

    row = _rows(db_path, 'SELECT rule_id, rule_version, price_origin, '
                         'rule_snapshot_json, amount FROM piece_rate_records '
                         "WHERE origin_key = 'mes:legacy:1'")[0]
    assert row[0] is None and row[1] is None
    assert row[2] == 'INPUT'
    assert row[3] is None
    assert row[4] == 20, '加列不得动存量金额'


def test_price_origin_CHECK列级约束(tmp_path):
    db_path = _make_db(tmp_path)
    assert v528.migrate(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='piece_rate_records'"
        ).fetchone()[0]
        assert "CHECK (price_origin IN ('RULE', 'INPUT'))" in sql
    finally:
        conn.close()


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v528.migrate(db_path) is True
    assert v528.migrate(db_path) is True
    assert v528.verify(db_path) is True
    assert len(_codes(db_path, 'piece_rate_rule_status')) == 3
    assert len(_codes(db_path, 'piece_rate_tier_mode')) == 2


def test_回滚删除新增对象并保留存量数据(tmp_path):
    db_path = _make_db(tmp_path)
    assert v528.migrate(db_path) is True
    assert v528.rollback(db_path) is True

    tables = {row[0] for row in _rows(
        db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'piece_rate_rules' not in tables
    assert 'piece_rate_rule_tiers' not in tables

    columns = _columns(db_path, 'piece_rate_records')
    for column, _ddl in v528.RECORD_COLUMNS:
        assert column not in columns
    assert _rows(db_path, 'SELECT COUNT(*) FROM piece_rate_records')[0][0] == 1
    assert _codes(db_path, 'piece_rate_rule_status') == []
    assert _codes(db_path, 'piece_rate_tier_mode') == []
    # 回滚可重放
    assert v528.rollback(db_path) is True


def test_未迁移时verify失败(tmp_path):
    db_path = _make_db(tmp_path)
    assert v528.verify(db_path) is False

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
