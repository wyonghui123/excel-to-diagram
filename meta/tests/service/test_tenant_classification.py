# -*- coding: utf-8 -*-
"""租户表分类全覆盖测试（P0 契约冻结）

依据: docs/specs/spec-tenant-model-2026-11-17/tasks.md T0.2
规则: 任何新增表必须显式归入 PLATFORM / EXEMPT / TENANT_SCOPED 之一，
      否则本测试失败（阻止"新增表忘了隔离"）。
"""

import re
from pathlib import Path

import pytest

from meta.core import tenancy

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = PROJECT_ROOT / "meta" / "schemas" / "generated_schema.sql"


def _schema_tables() -> set:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    return set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([A-Za-z0-9_]+)", sql))


def test_schema_snapshot_exists():
    assert SCHEMA_PATH.is_file(), f"缺少 schema 快照: {SCHEMA_PATH}"


def test_every_table_is_classified():
    tables = _schema_tables()
    known = tenancy.ALL_TABLES
    missing = sorted(tables - known)
    assert not missing, f"以下表未分类，请加入 meta/core/tenancy.py: {missing}"


def test_sets_are_pairwise_disjoint():
    assert not (tenancy.PLATFORM_TABLES & tenancy.TENANT_SCOPED_TABLES)
    assert not (tenancy.PLATFORM_TABLES & tenancy.EXEMPT_TABLES)
    assert not (tenancy.TENANT_SCOPED_TABLES & tenancy.EXEMPT_TABLES)


def test_exempt_tables_keep_legacy_semantics():
    assert tenancy.EXEMPT_TABLES == frozenset({
        "attribute_definitions",
        "attribute_scopes",
        "batch_attribute_values",
        "item_attribute_values",
        "party_attribute_values",
    })


def test_core_business_tables_are_tenant_scoped():
    for table in ("users", "orgs", "sales_orders", "attachments", "audit_logs"):
        assert tenancy.is_tenant_scoped(table), f"{table} 必须参与租户隔离"
    for table in ("menus", "permissions", "business_objects"):
        assert not tenancy.is_tenant_scoped(table), f"{table} 属平台定义表"
    for table in ("attribute_definitions", "item_attribute_values"):
        assert not tenancy.is_tenant_scoped(table), f"{table} 属属性域例外表"


def test_undeclared_table_defaults_to_tenant_scoped():
    """B2 反向默认：未登记的新表按租户表处理，避免新 BO 静默变成跨租户可见。"""
    assert tenancy.is_tenant_scoped('zz_brand_new_bo_table') is True
    assert tenancy.is_tenant_scoped('') is False


def test_schema_declared_tenant_tables_are_registered():
    """schema 默认归类的表必须进入租户集合（平台表与 exempt 由加载时剔除）。"""
    from meta.core.tenant_tables_generated import SCHEMA_TENANT_TABLES

    effective = SCHEMA_TENANT_TABLES - tenancy.PLATFORM_TABLES - tenancy.EXEMPT_TABLES
    assert effective <= tenancy.TENANT_SCOPED_TABLES


def test_global_dictionaries_are_platform():
    """全局标准字典：所有租户共享同一份，不参与行级租户过滤（2026-11-18 复核）。"""
    for table in ("regions", "incoterms"):
        assert not tenancy.is_tenant_scoped(table), f"{table} 属全局标准字典"
        assert table in tenancy.PLATFORM_TABLES


def test_tenant_id_conventions():
    assert tenancy.PLATFORM_TENANT_ID == 0
    assert tenancy.DEFAULT_TENANT_ID == 1
    assert tenancy.TENANT_TYPES == ("platform", "self", "customer")


def test_resolve_tenant_db_returns_main_db_in_pool_mode():
    assert tenancy.resolve_tenant_db(tenancy.DEFAULT_TENANT_ID)
    with pytest.raises(ValueError):
        tenancy.resolve_tenant_db(None)
