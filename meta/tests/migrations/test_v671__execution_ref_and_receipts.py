# ALLOW_RAW_SQL: 迁移用例在用例级隔离库自建 v671 前置最小旧表
# -*- coding: utf-8 -*-
"""v671：L23 B 执行引用表 + 变更/目标/发布步骤执行列迁移契约测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from meta.migrations import v671__execution_ref_and_receipts as mig
from meta.migrations._migration_schema import has_table, table_columns
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def _make_conn(tmp_path: Path):
    conn = new_compat_conn('v671.db', tmp_path=tmp_path)
    for stmt in (
            'CREATE TABLE governance_change_requests ('
            'id INTEGER PRIMARY KEY, change_code TEXT UNIQUE NOT NULL)',
            'CREATE TABLE governance_change_request_targets ('
            'id INTEGER PRIMARY KEY, change_request_id INTEGER)',
            'CREATE TABLE rollout_steps ('
            'id INTEGER PRIMARY KEY, rollout_plan_id INTEGER)'):
        conn.execute(stmt)
    conn.commit()
    return conn


def test_v671_migrate_verify_idempotent_and_rollback(tmp_path: Path):
    conn = _make_conn(tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        conn.commit()
        assert mig.verify_conn(conn) is True
        # 幂等重跑
        assert mig.migrate_conn(conn) is True
        conn.commit()
        assert mig.verify_conn(conn) is True

        assert has_table(conn, 'governance_execution_refs')
        assert has_table(conn, 'seed_manifest_batches')
        columns = set(table_columns(conn, 'governance_change_requests'))
        assert {'effect_kind', 'execution_ref_json', 'parent_change_id',
                'compensation_plan_json'} <= columns
        step_columns = set(table_columns(conn, 'rollout_steps'))
        assert {'result_ref', 'execution_ref_json', 'receipt_json'} <= step_columns

        assert mig.rollback_conn(conn) is True
        conn.commit()
        assert not has_table(conn, 'governance_execution_refs')
        assert 'result_ref' not in set(table_columns(conn, 'rollout_steps'))
    finally:
        conn.close()
