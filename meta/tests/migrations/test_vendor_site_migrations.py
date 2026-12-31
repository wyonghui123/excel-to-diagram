# -*- coding: utf-8 -*-
"""v711 / v712：供应商地点有效状态视图 + 存量默认地点回填。"""

# ALLOW_SQLITE_SYNTAX: AUTOINCREMENT 由兼容层翻译为 PG 序列
# ALLOW_RAW_SQL: 迁移测试只在 tmp_path 临时库上直接建表并插入夹具数据。

from meta.migrations import v711__vendor_site_effective_view as v711
from meta.migrations import v712__vendor_site_backfill as v712
from meta.migrations._migration_schema import has_view
from meta.tests.test_db_support import new_compat_conn

DDL = """
CREATE TABLE vendor_sites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    party_relation_id INTEGER NOT NULL,
    location_id INTEGER NOT NULL,
    site_type TEXT,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT
);
CREATE UNIQUE INDEX uq_vendor_site
    ON vendor_sites (tenant_id, party_relation_id, location_id);

CREATE TABLE vendor_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER,
    relation_id INTEGER,
    default_outsourcing_location_id INTEGER
);

CREATE TABLE party_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party2_id INTEGER
);

CREATE TABLE locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER,
    location_type TEXT
);
"""


def _make_db(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    conn.executescript(DDL)
    conn.commit()
    return conn


# ── v711 视图 ──

def test_view_derives_effective_status(tmp_path):
    conn = _make_db(tmp_path)
    try:
        rows = [
            (1, 1, 'inactive', '2020-01-01', None),
            (2, 2, 'active', '2999-01-01', None),
            (3, 3, 'active', '2020-01-01', '2020-12-31'),
            (4, 4, 'active', '2020-01-01', None),
        ]
        for row in rows:
            conn.execute(
                'INSERT INTO vendor_sites (party_relation_id, location_id, status, '
                'valid_from, valid_to) VALUES (?, ?, ?, ?, ?)', row)
        conn.commit()

        assert v711.migrate_conn(conn) is True
        conn.commit()
        assert v711.verify_conn(conn) is True

        got = conn.execute(
            'SELECT party_relation_id, effective_status FROM v_vendor_site_effective '
            'ORDER BY party_relation_id').fetchall()
        assert [tuple(row) for row in got] == [
            (1, 'inactive'), (2, 'scheduled'), (3, 'expired'), (4, 'active')]

        # 幂等
        assert v711.migrate_conn(conn) is True
        conn.commit()
    finally:
        conn.close()


def test_view_skips_when_table_missing(tmp_path):
    conn = new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v711.migrate_conn(conn) is True
        assert v711.verify_conn(conn) is True
        assert has_view(conn, v711.VIEW_NAME) is False
    finally:
        conn.close()


def test_view_rollback(tmp_path):
    conn = _make_db(tmp_path)
    try:
        assert v711.migrate_conn(conn) is True
        conn.commit()

        assert v711.rollback_conn(conn) is True
        conn.commit()
        assert has_view(conn, v711.VIEW_NAME) is False
    finally:
        conn.close()


# ── v712 回填 ──

def _seed_account(conn, *, relation_id=1, party2_id=100, location_id=10,
                  location_type='supplier_site', party_id=100, tenant_id=1):
    conn.execute(
        'INSERT INTO party_relations (id, party2_id) VALUES (?, ?)',
        (relation_id, party2_id))
    conn.execute(
        'INSERT INTO locations (id, party_id, location_type) VALUES (?, ?, ?)',
        (location_id, party_id, location_type))
    conn.execute(
        'INSERT INTO vendor_accounts '
        '(tenant_id, relation_id, default_outsourcing_location_id) '
        'VALUES (?, ?, ?)', (tenant_id, relation_id, location_id))
    conn.commit()


def test_backfill_creates_binding(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _seed_account(conn)

        assert v712.migrate_conn(conn) is True
        conn.commit()
        assert v712.verify_conn(conn) is True
        rows = conn.execute(
            'SELECT party_relation_id, location_id, status FROM vendor_sites'
        ).fetchall()
        assert [tuple(row) for row in rows] == [(1, 10, 'active')]

        # 幂等：再跑一次不新增
        assert v712.migrate_conn(conn) is True
        conn.commit()
        assert conn.execute('SELECT COUNT(*) FROM vendor_sites').fetchone()[0] == 1
    finally:
        conn.close()


def test_backfill_filters_non_site_and_party_mismatch(tmp_path):
    conn = _make_db(tmp_path)
    try:
        _seed_account(conn, relation_id=1, party2_id=100, location_id=11,
                      location_type='warehouse', party_id=100)
        _seed_account(conn, relation_id=2, party2_id=200, location_id=12,
                      party_id=999)

        assert v712.migrate_conn(conn) is True
        conn.commit()
        assert v712.verify_conn(conn) is True
        assert conn.execute('SELECT COUNT(*) FROM vendor_sites').fetchone()[0] == 0
    finally:
        conn.close()


def test_backfill_skips_missing_tables(tmp_path):
    conn = new_compat_conn('empty.db', tmp_path=tmp_path)
    try:
        assert v712.migrate_conn(conn) is True
        conn.commit()
        assert v712.verify_conn(conn) is True
    finally:
        conn.close()
