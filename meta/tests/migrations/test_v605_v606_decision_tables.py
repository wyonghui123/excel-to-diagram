# ALLOW_RAW_SQL: 迁移用例在用例级隔离库验证新建表
# -*- coding: utf-8 -*-
"""v605 / v606 决策表与命名决策迁移测试（PG 兼容）。"""
import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v605__decision_table_tables as v605
from meta.migrations import v606__decision_definition_tables as v606
from meta.migrations._migration_schema import has_table
from meta.tests.test_db_support import new_compat_conn


def test_v605_decision_tables_migrate_verify_rollback(tmp_path):
    conn = new_compat_conn('decision_v605.db', tmp_path=tmp_path)
    try:
        assert v605.migrate_conn(conn) is True
        conn.commit()
        assert v605.verify_conn(conn) is True
        for table in v605.TABLES:
            assert has_table(conn, table)
        # 幂等重跑
        assert v605.migrate_conn(conn) is True
        conn.commit()
        assert v605.rollback_conn(conn) is True
        conn.commit()
        for table in v605.TABLES:
            assert not has_table(conn, table)
        assert v605.verify_conn(conn) is False

        # 非空拒滚
        assert v605.migrate_conn(conn) is True
        conn.commit()
        conn.execute(
            "INSERT INTO decision_tables (code, name, object_id, decision_type) "
            "VALUES ('dt_test', '测试决策表', 'bo_expense_claim', 'approval')")
        conn.commit()
        assert v605.rollback_conn(conn) is False
        assert has_table(conn, 'decision_tables')
    finally:
        conn.close()


def test_v606_decision_definitions_migrate_verify_rollback(tmp_path):
    conn = new_compat_conn('decision_v606.db', tmp_path=tmp_path)
    try:
        assert v606.migrate_conn(conn) is True
        conn.commit()
        assert v606.verify_conn(conn) is True
        for table in v606.TABLES:
            assert has_table(conn, table)
        # 幂等重跑
        assert v606.migrate_conn(conn) is True
        conn.commit()
        assert v606.rollback_conn(conn) is True
        conn.commit()
        for table in v606.TABLES:
            assert not has_table(conn, table)
        assert v606.verify_conn(conn) is False

        # 非空拒滚
        assert v606.migrate_conn(conn) is True
        conn.commit()
        conn.execute(
            "INSERT INTO decision_definitions (key, name, source_kind) "
            "VALUES ('dd_test', '测试命名决策', 'rule')")
        conn.commit()
        assert v606.rollback_conn(conn) is False
        assert has_table(conn, 'decision_definitions')
    finally:
        conn.close()
