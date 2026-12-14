# ALLOW_RAW_SQL: 迁移用例在临时库自建 permissions 最小表
# -*- coding: utf-8 -*-
"""零售 R3.1 迁移 v567：促销审批入口 2 个权限码（migrate / verify / rollback / 幂等）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.7（A 审批）
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v567__retail_promotion_approval as v567  # noqa: E402

PARENT_DDL = (
    'CREATE TABLE IF NOT EXISTS permissions ('
    'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, '
    'resource_type TEXT, action TEXT)',
)


def _db(tmp_path):
    path = tmp_path / 'retail_r31.db'
    conn = sqlite3.connect(str(path))
    try:
        for ddl in PARENT_DDL:
            conn.execute(ddl)
        conn.commit()
    finally:
        conn.close()
    return str(path)


def _codes(path):
    conn = sqlite3.connect(path)
    try:
        return {row[0] for row in conn.execute(
            'SELECT code FROM permissions').fetchall()}
    finally:
        conn.close()


def test_migrate_seeds_two_permission_codes(tmp_path):
    path = _db(tmp_path)
    assert v567.migrate(path) is True
    assert v567.verify(path) is True
    assert _codes(path) == {code for code, _, _ in v567.PERMISSION_SEED}


def test_migrate_is_idempotent(tmp_path):
    path = _db(tmp_path)
    assert v567.migrate(path) is True
    assert v567.migrate(path) is True
    assert len(_codes(path)) == len(v567.PERMISSION_SEED)


def test_verify_fails_without_permissions(tmp_path):
    path = _db(tmp_path)
    assert v567.verify(path) is False


def test_rollback_removes_unbound_permissions(tmp_path):
    path = _db(tmp_path)
    assert v567.migrate(path) is True
    assert v567.rollback(path) is True
    assert _codes(path) == set()


def test_migrate_skips_missing_permission_table(tmp_path):
    path = tmp_path / 'empty.db'
    sqlite3.connect(str(path)).close()
    assert v567.migrate(path) is True
    assert v567.verify(path) is True
