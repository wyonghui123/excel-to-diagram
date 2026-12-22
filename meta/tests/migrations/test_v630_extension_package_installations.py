# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 迁移探针用例直接用 sqlite3 建临时库并查表/唯一键/索引。
"""v630 迁移测试：extension_package_installations 安装态表/索引（AI-L6r）。"""
from __future__ import annotations

import sqlite3

import pytest

from meta.migrations import v630__extension_package_installations as mig

pytestmark = pytest.mark.unit


def _make_db(tmp_path):
    db_path = tmp_path / 'v630.db'
    conn = sqlite3.connect(str(db_path))
    conn.commit()
    conn.close()
    return db_path


def test_migrate_creates_table_indexes_idempotently(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    # 幂等重跑
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True

    conn = sqlite3.connect(str(db_path))
    try:
        cols = [row[1] for row in conn.execute(
            'PRAGMA table_info(extension_package_installations)')]
        assert cols == list(mig.REQUIRED_COLUMNS)
        indexes = {row[1] for row in conn.execute(
            'PRAGMA index_list(extension_package_installations)')}
        assert set(mig.EXPECTED_INDEXES) <= indexes
        # 唯一键按租户+包标识收敛，重复插入 fail-closed
        conn.execute(
            'INSERT INTO extension_package_installations (tenant_id, publisher, '
            "namespace, package_code, installed_version, package_type, status) "
            "VALUES (101, 'acme', 'acme.industry', 'acme.industry.erp', "
            "'1.0.0', 'industry', 'installed')")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                'INSERT INTO extension_package_installations (tenant_id, '
                "publisher, namespace, package_code, installed_version, "
                "package_type, status) VALUES (101, 'acme', 'acme.industry', "
                "'acme.industry.erp', '1.0.1', 'industry', 'installed')")
        # 跨租户允许同包标识
        conn.execute(
            'INSERT INTO extension_package_installations (tenant_id, publisher, '
            "namespace, package_code, installed_version, package_type, status) "
            "VALUES (202, 'acme', 'acme.industry', 'acme.industry.erp', "
            "'1.0.0', 'industry', 'installed')")
    finally:
        conn.close()


def test_rollback_removes_table(tmp_path):
    db_path = _make_db(tmp_path)
    assert mig.migrate(db_path) is True
    assert mig.verify(db_path) is True
    assert mig.rollback(db_path) is True
    assert mig.verify(db_path) is False


def test_metadata_schema_matches_runtime_columns():
    from meta.core import schema_metadata
    from meta.core.schema_generator import RUNTIME_MANAGED_TABLES

    assert 'extension_package_installations' in RUNTIME_MANAGED_TABLES
    doc = schema_metadata.load_schema_document(
        'extension_package_installations')
    fields = schema_metadata.schema_fields('extension_package_installations')
    declared = {str(item.get('db_column') or item.get('id')) for item in fields}
    assert set(mig.REQUIRED_COLUMNS) == declared
    assert doc.get('table_name') == 'extension_package_installations'
    semantics = doc.get('semantics') or {}
    assert semantics.get('category') == 'business_config'
    assert semantics.get('business_key') == [
        'tenant_id', 'publisher', 'namespace', 'package_code']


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
