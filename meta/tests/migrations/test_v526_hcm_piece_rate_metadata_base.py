# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在 tmp_path 临时库手写 enum_types / control_parameter_defs 最小 DDL。
"""v526：计件元数据底座（枚举字典 + 控制参数 + domain CHECK 放宽 hcm）。"""

import sqlite3

from meta.migrations import v526__hcm_piece_rate_metadata_base as v526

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
    # 存量库口径：domain CHECK 不含 hcm
    "CREATE TABLE control_parameter_defs ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(60) NOT NULL, "
    "name VARCHAR(100) NOT NULL, "
    "domain VARCHAR(200) NOT NULL DEFAULT 'sales' CHECK (domain IN "
    "('sales', 'procurement', 'inventory', 'tolerance', 'platform', 'demand', "
    "'billing', 'document')), "
    "value_type VARCHAR(200) NOT NULL DEFAULT 'string', enum_type_id INTEGER, "
    'target_bo VARCHAR(60), tolerance_direction VARCHAR(20), '
    'tolerance_basis VARCHAR(20), default_value TEXT, description TEXT, '
    'status VARCHAR(200) NOT NULL DEFAULT \'active\', created_at DATETIME, '
    'updated_at DATETIME, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE control_parameter_values ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER NOT NULL, '
    'dimension_json TEXT, value TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
]


def _make_db(tmp_path):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    try:
        for ddl in DDL:
            conn.execute(ddl)
        conn.execute(
            'INSERT INTO enum_types (id, name, category, mutability) '
            "VALUES ('piece_rate_source', '计件产量来源', 'business', 'extensible')")
        conn.execute(
            'INSERT INTO enum_types (id, name, category, mutability) '
            "VALUES ('payroll_item_code', '薪资项编码', 'business', 'extensible')")
        conn.execute(
            "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
            "default_value) VALUES ('allow_partial_delivery', '允许分批发货', "
            "'sales', 'bool', '0')")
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


def _codes(db_path, enum_type_id):
    return [row[0] for row in _rows(
        db_path, 'SELECT code FROM enum_values WHERE enum_type_id=? ORDER BY sort_order',
        (enum_type_id,))]


def _check_values(db_path, table):
    conn = sqlite3.connect(str(db_path))
    try:
        return v526._check_values(conn, table)
    finally:
        conn.close()


def test_播种枚举与参数(tmp_path):
    db_path = _make_db(tmp_path)
    assert v526.migrate(db_path) is True
    assert v526.verify(db_path) is True

    assert _codes(db_path, 'piece_rate_price_origin') == ['RULE', 'INPUT']
    assert len(_codes(db_path, 'piece_rate_warning_code')) == 7
    assert _codes(db_path, 'piece_rate_source') == ['RETRO']
    assert _codes(db_path, 'payroll_item_code') == [
        'ATT_PIECE_OT_PREMIUM', 'ATT_PIECE_RATE_RETRO']
    rows = _rows(db_path, 'SELECT code, domain, value_type, default_value '
                          'FROM control_parameter_defs WHERE domain=? ORDER BY code',
                 ('hcm',))
    assert [row[0] for row in rows] == [
        'attendance_piece_min_hourly_wage', 'attendance_piece_ot_mode',
        'attendance_piece_spike_factor', 'attendance_piece_spike_min_qty',
        'attendance_piece_spike_window_days']
    assert rows[1][3] == 'UNIT_PRICE_ADJUST'


def test_domain_CHECK_放宽且保留存量行(tmp_path):
    db_path = _make_db(tmp_path)
    assert v526.migrate(db_path) is True

    values = _check_values(db_path, 'control_parameter_defs')
    assert 'hcm' in values and 'document' in values
    kept = _rows(db_path, 'SELECT code FROM control_parameter_defs WHERE domain=?',
                 ('sales',))
    assert kept == [('allow_partial_delivery',)], '重建表不得丢存量参数'


def test_重复执行幂等(tmp_path):
    db_path = _make_db(tmp_path)
    assert v526.migrate(db_path) is True
    assert v526.migrate(db_path) is True
    assert len(_codes(db_path, 'piece_rate_warning_code')) == 7
    assert len(_rows(db_path, 'SELECT id FROM control_parameter_defs WHERE domain=?',
                     ('hcm',))) == 5


def test_回滚再迁移(tmp_path):
    db_path = _make_db(tmp_path)
    assert v526.migrate(db_path) is True
    assert v526.rollback(db_path) is True

    assert _codes(db_path, 'piece_rate_price_origin') == []
    assert _rows(db_path, 'SELECT id FROM control_parameter_defs WHERE domain=?',
                 ('hcm',)) == []
    assert 'hcm' not in _check_values(db_path, 'control_parameter_defs')

    assert v526.migrate(db_path) is True
    assert v526.verify(db_path) is True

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
