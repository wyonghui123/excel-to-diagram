# ALLOW_RAW_SQL: 迁移用例在临时库自建控制参数 / ALTER 目标最小表
# -*- coding: utf-8 -*-
"""零售 G-03 迁移 v598：2 列 ALTER + 1 索引 + 4 控制参数。"""

import sqlite3
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v598__retail_offline_and_adjustment_flags as v598  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT = REPO_ROOT / 'meta' / 'schemas' / 'generated_schema.sql'

PARENT_DDL = (
    'CREATE TABLE IF NOT EXISTS control_parameter_defs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, domain TEXT, '
    'value_type TEXT, default_value TEXT, description TEXT, status TEXT, '
    'tenant_id INTEGER, created_at TEXT, UNIQUE (tenant_id, code))',
    'CREATE TABLE IF NOT EXISTS retail_transactions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, store_id INTEGER, '
    'receipt_no TEXT, business_date DATETIME, status TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE IF NOT EXISTS retail_transaction_discounts ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER, '
    'line_no INTEGER, source TEXT, amount REAL, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
)


def _db(tmp_path):
    path = tmp_path / 'retail_g03.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return str(path)


def _columns(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA table_info("%s")' % table).fetchall()}
    finally:
        conn.close()


def _indexes(path, table):
    conn = sqlite3.connect(path)
    try:
        return {row[1] for row in conn.execute(
            'PRAGMA index_list("%s")' % table).fetchall()}
    finally:
        conn.close()


def _params(path):
    conn = sqlite3.connect(path)
    try:
        return {row[0]: (row[1], row[2])
                for row in conn.execute(
                    'SELECT code, value_type, default_value '
                    'FROM control_parameter_defs').fetchall()}
    finally:
        conn.close()


def test_migrate_adds_columns_index_and_params(tmp_path):
    path = _db(tmp_path)
    assert v598.migrate(path) is True
    assert v598.verify(path) is True
    assert 'is_offline' in _columns(path, 'retail_transactions')
    assert 'affects_total' in _columns(path, 'retail_transaction_discounts')
    assert 'ix_retail_transaction_offline' in _indexes(
        path, 'retail_transactions')
    params = _params(path)
    assert set(params) == {code for code, *_rest in v598.PARAMS}
    assert len(params) == 4
    assert params['retail.offline_action_matrix'] == (
        'string', v598.DEFAULT_MATRIX)
    assert params['retail.offline_price_diff_threshold'] == ('decimal', '0.01')
    assert params['retail.offline_max_hours'] == ('number', '24')
    assert params['retail.require_idempotency_key'] == ('bool', 'false')


def test_columns_match_snapshot(tmp_path):
    snapshot = SNAPSHOT.read_text(encoding='utf-8')
    assert 'is_offline INTEGER NOT NULL DEFAULT 0' in snapshot
    assert 'affects_total INTEGER NOT NULL DEFAULT 1' in snapshot
    assert ' '.join(v598.INDEX_SQL.split()) in ' '.join(snapshot.split())


def test_default_values_for_existing_rows(tmp_path):
    path = _db(tmp_path)
    v598.migrate(path)
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            'INSERT INTO retail_transactions (store_id, receipt_no) '
            "VALUES (10, 'R1')")
        conn.execute(
            'INSERT INTO retail_transaction_discounts '
            '(transaction_id, line_no, source, amount) '
            "VALUES (1, 1, 'manual', 1.5)")
        conn.commit()
        assert conn.execute(
            'SELECT is_offline FROM retail_transactions').fetchone()[0] == 0
        assert conn.execute(
            'SELECT affects_total FROM retail_transaction_discounts'
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_migrate_is_idempotent_and_aligns_param_definition(tmp_path):
    path = _db(tmp_path)
    assert v598.migrate(path) is True
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "UPDATE control_parameter_defs SET default_value = '999' "
            "WHERE code = 'retail.offline_max_hours'")
        conn.commit()
    finally:
        conn.close()
    assert v598.migrate(path) is True
    params = _params(path)
    assert len(params) == 4
    assert params['retail.offline_max_hours'] == ('number', '24')


def test_rollback_restores_shape(tmp_path):
    path = _db(tmp_path)
    assert v598.migrate(path) is True
    assert v598.rollback(path) is True
    assert 'is_offline' not in _columns(path, 'retail_transactions')
    assert 'affects_total' not in _columns(path, 'retail_transaction_discounts')
    assert 'ix_retail_transaction_offline' not in _indexes(
        path, 'retail_transactions')
    assert _params(path) == {}
    assert v598.verify(path) is False


def test_migrate_skips_when_target_tables_missing(tmp_path):
    path = tmp_path / 'empty.db'
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            'CREATE TABLE control_parameter_defs ('
            'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
            'domain TEXT, value_type TEXT, default_value TEXT, '
            'description TEXT, status TEXT, tenant_id INTEGER, created_at TEXT)')
        conn.commit()
    finally:
        conn.close()
    assert v598.migrate(str(path)) is True
    assert len(_params(str(path))) == 4
