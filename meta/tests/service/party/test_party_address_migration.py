# ALLOW_SQLITE_SYNTAX: 夹具经 new_compat_conn 翻译（AUTOINCREMENT→PG IDENTITY 等），双后端已验证。
# ALLOW_RAW_SQL: 建表 DDL 由 factories 助手执行，测试经兼容连接验证迁移。
"""v126 往来单位地址迁移测试（索引 / 幂等 / verify / rollback）

依据: docs/superpowers/specs/2026-10-25-sales-order-wave1-detailed-plan.md §5.6

口径:
  用最小表结构在隔离库重放 migrate，验证补齐四条索引、复跑只 SKIP、
  重复组合与同角色多默认时拒绝建索引。不写真实开发库。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v126__party_address as v126
from meta.tests import test_db_support as _tds
from meta.tests.factories._party_address_helpers import (
    create_tables,
    seed_party_address,
)

TABLE = v126.TABLE
UNIQUE_INDEX = v126.UNIQUE_INDEX


def _make_db(tmp_path):
    conn = _tds.new_compat_conn('party_address.db', tmp_path=tmp_path)
    create_tables(conn)
    return conn


def _index_sql(conn, name: str = UNIQUE_INDEX):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?",
        (name,)).fetchone()
    return row[0] if row else None


def test_fresh_creates_indexes(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert _index_sql(conn) is None

        assert v126.migrate_conn(conn) is True
        sql = _index_sql(conn)
        assert sql and 'UNIQUE' in sql.upper()
        assert 'PARTY_ID' in sql.upper() and 'ADDRESS_ID' in sql.upper()
        default_sql = _index_sql(conn, 'uidx_party_address_default')
        assert default_sql and 'IS_DEFAULT' in default_sql.upper()
        assert v126.verify_conn(conn) is True
    finally:
        conn.close()


def test_rerun_is_idempotent(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v126.migrate_conn(conn) is True
        before = _index_sql(conn)

        assert v126.migrate_conn(conn) is True
        assert _index_sql(conn) == before
    finally:
        conn.close()


def test_missing_table_fails(tmp_path):
    conn = _tds.new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v126.migrate_conn(conn) is False
        assert v126.verify_conn(conn) is False
    finally:
        conn.close()


def test_duplicate_triples_block_index(tmp_path):
    conn = _make_db(tmp_path)
    try:
        seed_party_address(conn, party_id=1, address_id=1, role='ship_to')
        seed_party_address(conn, party_id=1, address_id=1, role='ship_to')

        assert v126.migrate_conn(conn) is False
        assert _index_sql(conn) is None
    finally:
        conn.close()


def test_duplicate_defaults_block_index(tmp_path):
    conn = _make_db(tmp_path)
    try:
        seed_party_address(conn, party_id=1, address_id=1, role='ship_to',
                           is_default=1)
        seed_party_address(conn, party_id=1, address_id=2, role='ship_to',
                           is_default=1)

        assert v126.migrate_conn(conn) is False
        assert _index_sql(conn) is None
    finally:
        conn.close()


def test_rollback_drops_indexes_only(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v126.migrate_conn(conn) is True

        assert v126.rollback_conn(conn) is True
        assert _index_sql(conn) is None

        assert conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE,)).fetchone()
    finally:
        conn.close()
