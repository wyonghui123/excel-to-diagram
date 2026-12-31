# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY 等），双后端已验证。
# ALLOW_RAW_SQL: 迁移测试在用例级最小库直写父表 DDL，验证加列/索引/参数/幂等/回滚。
"""零售 G-03 迁移 v598：2 列 ALTER + 1 索引 + 4 控制参数。"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v598__retail_offline_and_adjustment_flags as v598  # noqa: E402
from meta.tests import test_db_support as _tds  # noqa: E402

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
    conn = _tds.new_compat_conn('retail_g03.db', tmp_path=tmp_path)
    for ddl in PARENT_DDL:
        conn.execute(ddl)
    conn.commit()
    return conn


def _columns(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info(%s)' % table).fetchall()}


def _indexes(conn, table):
    return {row[1] for row in conn.execute(
        'PRAGMA index_list(%s)' % table).fetchall()}


def _params(conn):
    return {row[0]: (row[1], row[2])
            for row in conn.execute(
                'SELECT code, value_type, default_value '
                'FROM control_parameter_defs').fetchall()}


def test_migrate_adds_columns_index_and_params(tmp_path):
    conn = _db(tmp_path)
    assert v598.migrate_conn(conn) is True
    conn.commit()
    assert v598.verify_conn(conn) is True
    assert 'is_offline' in _columns(conn, 'retail_transactions')
    assert 'affects_total' in _columns(conn, 'retail_transaction_discounts')
    assert 'ix_retail_transaction_offline' in _indexes(
        conn, 'retail_transactions')
    params = _params(conn)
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
    conn = _db(tmp_path)
    v598.migrate_conn(conn)
    conn.commit()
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


def test_migrate_is_idempotent_and_aligns_param_definition(tmp_path):
    conn = _db(tmp_path)
    assert v598.migrate_conn(conn) is True
    conn.commit()
    conn.execute(
        "UPDATE control_parameter_defs SET default_value = '999' "
        "WHERE code = 'retail.offline_max_hours'")
    conn.commit()
    assert v598.migrate_conn(conn) is True
    conn.commit()
    params = _params(conn)
    assert len(params) == 4
    assert params['retail.offline_max_hours'] == ('number', '24')


def test_rollback_restores_shape(tmp_path):
    conn = _db(tmp_path)
    assert v598.migrate_conn(conn) is True
    conn.commit()
    assert v598.rollback_conn(conn) is True
    assert 'is_offline' not in _columns(conn, 'retail_transactions')
    assert 'affects_total' not in _columns(conn, 'retail_transaction_discounts')
    assert 'ix_retail_transaction_offline' not in _indexes(
        conn, 'retail_transactions')
    assert _params(conn) == {}
    assert v598.verify_conn(conn) is False


def test_migrate_skips_when_target_tables_missing(tmp_path):
    conn = _tds.new_compat_conn('retail_g03_empty.db', tmp_path=tmp_path)
    conn.execute(
        'CREATE TABLE control_parameter_defs ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
        'domain TEXT, value_type TEXT, default_value TEXT, '
        'description TEXT, status TEXT, tenant_id INTEGER, created_at TEXT)')
    conn.commit()
    assert v598.migrate_conn(conn) is True
    conn.commit()
    assert len(_params(conn)) == 4
