# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移测试在用例级隔离库手写依赖表最小 DDL。
# ALLOW_SQLITE_SYNTAX: 依赖表 DDL 在 PG 分支替换自增主键，PRAGMA 查询列/索引由 compat 层支持。
"""v531：计件稽核预警表（建表 / 幂等 / 回滚删除）。"""

from meta.migrations import v531__hcm_piece_rate_warning as v531
from meta.migrations._migration_schema import has_table
from meta.tests.test_db_support import new_compat_conn

DDL = [
    'CREATE TABLE attendance_payroll_inputs ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1, '
    "status VARCHAR(16) NOT NULL DEFAULT 'DRAFT')",
    'CREATE TABLE employees ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER NOT NULL DEFAULT 1)',
]


def _make_conn(tmp_path):
    conn = new_compat_conn('meta.db', tmp_path=tmp_path)
    pg = getattr(conn, 'is_pg_shim', False)
    for ddl in DDL:
        if pg:
            ddl = ddl.replace(
                'INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
        conn.execute(ddl)
    conn.commit()
    return conn


def _columns(conn, table='piece_rate_warnings'):
    return [row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table).fetchall()]


def test_建表_幂等_并落预警行(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v531.verify_conn(conn) is False
        assert v531.migrate_conn(conn) is True
        conn.commit()
        assert v531.verify_conn(conn) is True
        assert 'detail_json' in _columns(conn)

        # 重放幂等：不报错，表结构不变
        assert v531.migrate_conn(conn) is True
        conn.commit()
        assert _columns(conn).count('code') == 1

        conn.execute(
            'INSERT INTO piece_rate_warnings '
            '(tenant_id, period_start, period_end, batch_id, employee_id, work_date, '
            ' code, severity, actual_value, threshold_value, detail_json) '
            "VALUES (1, '2026-12-01', '2026-12-31', 1, 1001, '2026-12-05', "
            " 'PIECE_QTY_SPIKE', 'WARN', 120, 60, '{}')")
        conn.commit()
        assert conn.execute(
            'SELECT code, severity FROM piece_rate_warnings').fetchone() == (
            'PIECE_QTY_SPIKE', 'WARN')
    finally:
        conn.close()


def test_回滚删除表且可重放(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v531.migrate_conn(conn) is True
        conn.commit()
        assert v531.rollback_conn(conn) is True
        conn.commit()
        assert not v531.verify_conn(conn)
        assert not has_table(conn, 'piece_rate_warnings')
        # 回滚可重放 / 表不存在时为空操作
        assert v531.rollback_conn(conn) is True
        conn.commit()
    finally:
        conn.close()
