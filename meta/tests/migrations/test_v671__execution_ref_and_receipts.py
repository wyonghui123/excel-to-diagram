# -*- coding: utf-8 -*-
"""v671：L23 B 执行引用表 + 变更/目标/发布步骤执行列迁移契约测试。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from meta.migrations import v671__execution_ref_and_receipts as mig

pytestmark = pytest.mark.unit


def _bootstrap(db_path):
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE governance_change_requests (
            id INTEGER PRIMARY KEY, change_code TEXT UNIQUE NOT NULL);
        CREATE TABLE governance_change_request_targets (
            id INTEGER PRIMARY KEY, change_request_id INTEGER);
        CREATE TABLE rollout_steps (
            id INTEGER PRIMARY KEY, rollout_plan_id INTEGER);
        """)
    conn.commit()
    conn.close()


def test_v671_migrate_verify_idempotent_and_rollback(tmp_path: Path):
    db_path = tmp_path / 'v671.db'
    _bootstrap(db_path)
    assert mig.migrate(str(db_path)) is True
    assert mig.verify(str(db_path)) is True
    # 幂等重跑
    assert mig.migrate(str(db_path)) is True
    assert mig.verify(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert 'governance_execution_refs' in tables
        assert 'seed_manifest_batches' in tables
        columns = {
            row[1] for row in conn.execute(
                'PRAGMA table_info(governance_change_requests)').fetchall()}
        assert {'effect_kind', 'execution_ref_json', 'parent_change_id',
                'compensation_plan_json'} <= columns
        step_columns = {
            row[1] for row in conn.execute(
                'PRAGMA table_info(rollout_steps)').fetchall()}
        assert {'result_ref', 'execution_ref_json', 'receipt_json'} <= step_columns
    finally:
        conn.close()
    assert mig.rollback(str(db_path)) is True
    conn = sqlite3.connect(str(db_path))
    try:
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert 'governance_execution_refs' not in tables
        step_columns = {
            row[1] for row in conn.execute(
                'PRAGMA table_info(rollout_steps)').fetchall()}
        assert 'result_ref' not in step_columns
    finally:
        conn.close()


# --- P2 PG 兼容（批 67）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
