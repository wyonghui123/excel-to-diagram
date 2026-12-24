# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: L3a 租户隔离测试在临时 SQLite 库自建 items 表验证缓存/查询隔离（不触碰共享库）
# ALLOW_SQLITE_SYNTAX: 临时 SQLite 库自建表/种子验证双租户行为
"""L3a EnrichmentEngine 租户隔离测试：缓存桶按租户分键 + 租户表查询追加 tenant 谓词。"""

from __future__ import annotations

import pytest

from meta.core.enrichment_engine import EnrichmentEngine
from meta.core.redundancy_registry import (
    RedundancyDef,
    RedundancyRegistry,
    RedundancyType,
)
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_errors import TenantContextMissingError
from meta.core.tenant_sql_guard import reset_tenant_column_cache

pytestmark = pytest.mark.unit

# 含「无租户上下文 fail-closed」用例：PG 会话级租户绑定须 opt-out（见 conftest._p2_auto_seed_session）
P2_NO_SESSION_TENANT = True


@pytest.fixture(autouse=True)
def _strict_env(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '1')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '1')
    monkeypatch.delenv('TENANT_ENFORCE_ENABLED', raising=False)
    monkeypatch.delenv('META_ENRICHMENT_CACHE_DISABLED', raising=False)
    reset_tenant_column_cache()
    try:
        yield
    finally:
        reset_tenant_column_cache()


@pytest.fixture()
def engine_ds(tmp_path):
    from meta.tests.test_db_support import make_ds

    ds = make_ds(tmp_path, 'enrich_tenant.db')
    ds.execute(
        'CREATE TABLE items ('
        'id INTEGER PRIMARY KEY, name TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute("INSERT INTO items (id, name, tenant_id) VALUES (1, 'A-Item', 1)")
    ds.execute("INSERT INTO items (id, name, tenant_id) VALUES (2, 'B-Item', 2)")
    ds.commit()
    registry = RedundancyRegistry()
    registry._redundancies['sales_order'] = {
        'item_name': RedundancyDef(
            object_type='sales_order',
            field_id='item_name',
            redundancy_type=RedundancyType.VIRTUAL,
            source_field='item_id',
            derived_from='item.name'),
    }
    engine = EnrichmentEngine(ds, registry)
    try:
        yield engine, ds
    finally:
        close = getattr(ds, 'close', None)
        if callable(close):
            close()


def test_cache_bucket_isolated_by_tenant(engine_ds):
    """A 租户缓存命中的显示名不得泄漏给 B 租户（桶键按租户隔离）。"""
    engine, _ds = engine_ds
    with tenant_scope(1):
        rec_a = engine.enrich_one('sales_order', {'item_id': 1})
        assert rec_a['item_name'] == 'A-Item'

    with tenant_scope(2):
        # B 查 A 的 id：既不得命中 A 的缓存，也不得读到 A 的行
        rec_b = engine.enrich_one('sales_order', {'item_id': 1})
        assert rec_b.get('item_name') is None
        rec_b2 = engine.enrich_one('sales_order', {'item_id': 2})
        assert rec_b2['item_name'] == 'B-Item'


def test_query_scoped_to_tenant(engine_ds):
    """租户表查询必须追加 tenant_id 谓词，跨租户 id 不可见。"""
    engine, _ds = engine_ds
    with tenant_scope(1):
        assert engine.enrich_one(
            'sales_order', {'item_id': 2}).get('item_name') is None
    with tenant_scope(2):
        assert engine.enrich_one(
            'sales_order', {'item_id': 2})['item_name'] == 'B-Item'


def test_missing_context_fail_closed(engine_ds):
    """严格模式缺租户上下文 fail-closed，不得读默认租户数据。"""
    engine, _ds = engine_ds
    with pytest.raises(TenantContextMissingError):
        engine.enrich_one('sales_order', {'item_id': 1})
