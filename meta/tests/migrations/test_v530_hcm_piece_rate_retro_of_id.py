# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写 piece_rate_records 最小 DDL。
# ALLOW_SQLITE_SYNTAX: 存量 DDL 在 PG 分支替换自增主键，PRAGMA table_info 由 compat 层支持。
"""v530：计件跨期补发字段 retro_of_id（加列 / 幂等 / 回滚重建）。"""

from meta.migrations import v530__hcm_piece_rate_retro_of_id as v530
from meta.tests.test_db_support import new_compat_conn

DDL = [
    # 存量库口径：无 retro_of_id；单行 DDL 顺带验证回滚的重建解析不依赖换行
    'CREATE TABLE piece_rate_records ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
    'employee_id INTEGER NOT NULL, work_date DATE NOT NULL, org_id INTEGER, '
    'item_id INTEGER, process_code VARCHAR(64), work_order_id INTEGER, '
    'work_order_operation_id INTEGER, time_entry_id INTEGER, '
    "source_type VARCHAR(16) NOT NULL DEFAULT 'MANUAL', "
    'origin_key VARCHAR(120) NOT NULL, good_qty REAL NOT NULL, '
    'defect_qty REAL NOT NULL DEFAULT 0, unit_price REAL NOT NULL, '
    'amount REAL NOT NULL, minutes INTEGER, reversal_of_id INTEGER, '
    "price_origin VARCHAR(16) NOT NULL DEFAULT 'INPUT' "
    "CHECK (price_origin IN ('RULE', 'INPUT')), "
    'rule_id INTEGER, rule_version INTEGER, rule_snapshot_json TEXT, '
    "status VARCHAR(16) NOT NULL DEFAULT 'DRAFT', "
    'created_at DATETIME, updated_at DATETIME, UNIQUE (tenant_id, origin_key))',
]


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    for ddl in DDL:
        if getattr(conn, 'is_pg_shim', False):
            ddl = ddl.replace(
                'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO piece_rate_records '
        '(tenant_id, employee_id, work_date, origin_key, good_qty, unit_price, '
        ' amount, status) '
        "VALUES (1, 1001, '2026-12-01', 'mes:legacy:1', 10, 2, 20, 'CONFIRMED')")
    conn.commit()
    return conn


def _columns(conn, table='piece_rate_records'):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table).fetchall()]


def test_加列_幂等_并保留存量行(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v530.verify_conn(conn) is False
        assert v530.migrate_conn(conn) is True
        conn.commit()
        assert v530.verify_conn(conn) is True
        assert 'retro_of_id' in _columns(conn)

        assert v530.migrate_conn(conn) is True
        conn.commit()
        assert _columns(conn).count('retro_of_id') == 1

        row = conn.execute(
            'SELECT retro_of_id, amount, status FROM piece_rate_records '
            "WHERE origin_key = 'mes:legacy:1'").fetchone()
        assert row == (None, 20, 'CONFIRMED')
    finally:
        conn.close()


def test_回滚移除列且保留数据与唯一约束(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v530.migrate_conn(conn) is True
        conn.commit()
        assert v530.rollback_conn(conn) is True
        conn.commit()
        assert 'retro_of_id' not in _columns(conn)

        assert conn.execute(
            'SELECT COUNT(*) FROM piece_rate_records').fetchone()[0] == 1
        sql = conn.schema_table_sql('piece_rate_records') or ''
        assert 'retro_of_id' not in sql
        if not getattr(conn, 'is_pg_shim', False):
            assert "CHECK (price_origin IN ('RULE', 'INPUT'))" in sql
            assert 'UNIQUE (tenant_id, origin_key)' in sql
        # 回滚可重放 / 列不存在时为空操作
        assert v530.rollback_conn(conn) is True
        conn.commit()
    finally:
        conn.close()
