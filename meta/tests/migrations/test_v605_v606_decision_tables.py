# -*- coding: utf-8 -*-
"""v605/v606 决策表 + 命名决策迁移三件套（migrate → 重复 migrate → verify → rollback）。"""
import sqlite3

import pytest

from meta.migrations import (
    v605__decision_table_tables as v605,
    v606__decision_definition_tables as v606,
    v607__decision_previous_ids as v607,
)

pytestmark = pytest.mark.unit


def _tables(db_path):
    conn = sqlite3.connect(str(db_path))
    try:
        return {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()


def test_v605_v606_migrate_idempotent_verify_and_rollback(tmp_path):
    db_path = tmp_path / 'decision_tables.db'
    sqlite3.connect(str(db_path)).close()

    assert v605.migrate(db_path) is True
    assert v605.migrate(db_path) is True  # 幂等
    assert v605.verify(db_path) is True
    assert v606.migrate(db_path) is True
    assert v606.migrate(db_path) is True
    assert v606.verify(db_path) is True

    tables = _tables(db_path)
    assert {'decision_tables', 'decision_table_entries',
            'decision_definitions', 'decision_dependencies'} <= tables

    assert v606.rollback(db_path) is True
    assert v605.rollback(db_path) is True
    remaining = _tables(db_path)
    assert not ({'decision_tables', 'decision_table_entries',
                 'decision_definitions', 'decision_dependencies'} & remaining)


def test_v607_previous_ids_migrate_idempotent_verify(tmp_path):
    db_path = tmp_path / 'decision_previous_ids.db'
    sqlite3.connect(str(db_path)).close()
    assert v605.migrate(db_path) is True
    assert v606.migrate(db_path) is True
    assert v607.migrate(db_path) is True
    assert v607.migrate(db_path) is True
    assert v607.verify(db_path) is True
    conn = sqlite3.connect(str(db_path))
    try:
        for table in v607.TABLES:
            cols = {row[1] for row in conn.execute(
                'PRAGMA table_info(%s)' % table).fetchall()}
            assert 'previous_ids' in cols
    finally:
        conn.close()
