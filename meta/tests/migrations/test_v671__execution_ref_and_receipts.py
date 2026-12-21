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
