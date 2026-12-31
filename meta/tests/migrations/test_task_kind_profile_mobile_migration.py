# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写旧版 DDL 与种子，验证加列/seed/幂等。
# ALLOW_SQLITE_SYNTAX: 旧版 DDL 在 PG 分支替换为 BIGSERIAL，PRAGMA table_info 由 compat 层支持。
"""v456：task_kind_profiles 移动端字段（加列 + seed + 幂等）。"""

from meta.migrations import v456__task_kind_profile_mobile_fields as v456
from meta.tests.test_db_support import new_compat_conn

LEGACY_PROFILE_DDL = (
    'CREATE TABLE task_kind_profiles ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT,'
    'kind VARCHAR(40) NOT NULL, label VARCHAR(50) NOT NULL,'
    'category VARCHAR(20) NOT NULL,'
    'is_warehouse_task_required INTEGER NOT NULL DEFAULT 0,'
    'transaction_profile VARCHAR(30) NOT NULL,'
    "stock_mode VARCHAR(10) NOT NULL DEFAULT 'any',"
    'allowed_doc_ref_types VARCHAR(200), allowed_group_types VARCHAR(200),'
    "result_profile VARCHAR(30) NOT NULL DEFAULT 'none',"
    "phase VARCHAR(10) NOT NULL DEFAULT 'P1',"
    'is_enabled INTEGER NOT NULL DEFAULT 1,'
    'created_at DATETIME NOT NULL,'
    'tenant_id INTEGER NOT NULL DEFAULT 1,'
    'UNIQUE (tenant_id, kind))')

SEEDS = ('wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
         'wms_count', 'wms_pack')


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    ddl = LEGACY_PROFILE_DDL
    if getattr(conn, 'is_pg_shim', False):
        ddl = ddl.replace(
            'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
    conn.execute(ddl)
    for kind in SEEDS:
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'is_warehouse_task_required, transaction_profile, stock_mode, '
            'result_profile, phase, is_enabled, created_at, tenant_id) '
            "VALUES (?, ?, 'move', 1, 'move_pair', 'any', 'none', 'P1', 1, "
            "datetime('now'), 1)", [kind, kind])
    conn.commit()
    return conn


def _row(conn, kind):
    return conn.execute(
        'SELECT is_mobile_enabled, mobile_profile, is_offline_allowed '
        'FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
        [kind]).fetchone()


def _columns(conn):
    return {r[1] for r in conn.execute('PRAGMA table_info(task_kind_profiles)')}


def test_加列并按kind写入seed(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v456.migrate_conn(conn) is True
        conn.commit()
        assert {'is_mobile_enabled', 'mobile_profile',
                'is_offline_allowed'} <= _columns(conn)
        for kind in v456.MOBILE_SEEDS:
            assert _row(conn, kind) == (1, 'wms_default', 1)
        assert _row(conn, 'wms_count') == (0, 'count_default', 1)
        assert _row(conn, 'wms_pack') == (0, 'none', 0)
        assert v456.verify_conn(conn) is True
    finally:
        conn.close()


def test_重复执行幂等且终态一致(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v456.migrate_conn(conn) is True
        conn.commit()
        first = {kind: _row(conn, kind) for kind in SEEDS}
        assert v456.migrate_conn(conn) is True
        conn.commit()
        second = {kind: _row(conn, kind) for kind in SEEDS}
        assert first == second
        assert v456.verify_conn(conn) is True
    finally:
        conn.close()
