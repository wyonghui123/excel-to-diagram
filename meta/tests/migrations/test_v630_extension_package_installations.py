# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 迁移探针用例在用例级隔离库用 PRAGMA 查列/索引。
# ALLOW_RAW_SQL: 迁移探针用例在用例级隔离库插重复键验证唯一约束。
# ALLOW_BROAD_RAISES: 唯一约束冲突在 sqlite 抛 sqlite3.IntegrityError、PG 抛 psycopg 异常类，双后端统一断言需兜底 Exception 并校验 unique/duplicate 消息。
"""v630 迁移测试：extension_package_installations 安装态表/索引（AI-L6r）。"""
from __future__ import annotations

import pytest

from meta.migrations import v630__extension_package_installations as mig
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.unit


def test_migrate_creates_table_indexes_idempotently(tmp_path):
    conn = new_compat_conn('v630.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        # 幂等重跑
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True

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
        with pytest.raises(Exception) as exc:
            conn.execute(
                'INSERT INTO extension_package_installations (tenant_id, '
                "publisher, namespace, package_code, installed_version, "
                "package_type, status) VALUES (101, 'acme', 'acme.industry', "
                "'acme.industry.erp', '1.0.1', 'industry', 'installed')")
        msg = str(exc.value).lower()
        assert 'unique' in msg or 'duplicate' in msg
        conn.rollback()
        # 跨租户允许同包标识
        conn.execute(
            'INSERT INTO extension_package_installations (tenant_id, publisher, '
            "namespace, package_code, installed_version, package_type, status) "
            "VALUES (202, 'acme', 'acme.industry', 'acme.industry.erp', "
            "'1.0.0', 'industry', 'installed')")
        conn.commit()
    finally:
        conn.close()


def test_rollback_removes_table(tmp_path):
    conn = new_compat_conn('v630.db', tmp_path=tmp_path)
    try:
        assert mig.migrate_conn(conn) is True
        assert mig.verify_conn(conn) is True
        assert mig.rollback_conn(conn) is True
        assert mig.verify_conn(conn) is False
    finally:
        conn.close()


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
        'publisher', 'namespace', 'package_code']
