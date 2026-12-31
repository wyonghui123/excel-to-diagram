# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库建 permissions 表并查询权限码。
# ALLOW_SQLITE_SYNTAX: permissions 表 DDL 在 PG 分支改用 BIGSERIAL 主键。
"""v352 ``seed_mdm_permissions`` 迁移断言（MDM-P1 单一事实复审）。

验证：6 条权限码播种、幂等、verify 覆盖缺失场景。
"""
from meta.migrations import v352__seed_mdm_permissions as v352
from meta.tests.test_db_support import new_compat_conn


def _make_conn(tmp_path, with_table=True):
    conn = new_compat_conn('v352.db', tmp_path=tmp_path)
    if with_table:
        pk = ('BIGSERIAL PRIMARY KEY' if getattr(conn, 'is_pg_shim', False)
              else 'INTEGER PRIMARY KEY AUTOINCREMENT')
        conn.execute(
            'CREATE TABLE permissions ('
            'id %s, '
            'code VARCHAR(200) UNIQUE NOT NULL, '
            'name VARCHAR(200) NOT NULL, '
            'resource_type VARCHAR(200), action VARCHAR(200), '
            "scope VARCHAR(200) DEFAULT 'all')" % pk)
    conn.commit()
    return conn


def _codes(conn):
    return {row[0] for row in conn.execute('SELECT code FROM permissions')}


def test_migrate_seeds_all_codes_and_is_idempotent(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v352.migrate_conn(conn) is True
        conn.commit()
        assert v352.verify_conn(conn) is True
        assert {code for code, _ in v352.SEED} <= _codes(conn)

        # 二次执行 no-op，不产生重复
        assert v352.migrate_conn(conn) is True
        conn.commit()
        total = conn.execute('SELECT COUNT(*) FROM permissions').fetchone()[0]
        assert total == len(v352.SEED)
    finally:
        conn.close()


def test_verify_fails_when_code_missing(tmp_path):
    conn = _make_conn(tmp_path)
    try:
        assert v352.verify_conn(conn) is False
        v352.migrate_conn(conn)
        conn.commit()
        assert v352.verify_conn(conn) is True
    finally:
        conn.close()


def test_migrate_skips_when_permissions_table_absent(tmp_path):
    conn = _make_conn(tmp_path, with_table=False)
    try:
        assert v352.migrate_conn(conn) is True
        conn.commit()
        assert v352.verify_conn(conn) is False
    finally:
        conn.close()
