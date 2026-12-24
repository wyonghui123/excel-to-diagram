# -*- coding: utf-8 -*-
"""[B1-5 2026-12-23] 租户守卫 fail-closed + 平台表口径 + 租户分类一致性测试。"""
import pytest

from meta.core import tenancy
from meta.core.tenant_sql_guard import (
    has_tenant_column,
    reset_tenant_column_cache,
)
from meta.core.tenant_tables_generated import (
    SCHEMA_EXEMPT_TABLES,
    SCHEMA_PLATFORM_TABLES,
    SCHEMA_TENANT_TABLES,
)
from meta.services.currency_rate_guard_service import (
    CurrencyRateGuardError,
    CurrencyRateGuardService,
)
from meta.services.tax_guard_service import TaxGuardError, TaxGuardService
from meta.services.uom_conversion_guard_service import (
    UomConversionGuardError,
    UomConversionGuardService,
)


class _ProbeCursor:
    """列探针查询返回 tenant_id 列；其余语句由 _BrokenDS 抛错。"""

    def fetchall(self):
        return [(0, 'tenant_id')]


class _BrokenDS:
    def query(self, sql, params=None):
        raise RuntimeError('db down')

    def execute(self, sql, params=None):
        if 'table_info' in sql or 'information_schema.columns' in sql:
            return _ProbeCursor()
        raise RuntimeError('db down')


def test_tax_guard_fail_closed_on_query_error():
    guard = TaxGuardService(_BrokenDS())
    with pytest.raises(TaxGuardError) as exc_info:
        guard.validate_tax_rate_write({
            'tax_code_id': 1, 'rate_percent': 13,
            'effective_from': '2026-01-01'})
    assert exc_info.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'

    # 重叠查询失败（G2 路径）同样阻断
    class _TaxCodeOnlyDS(_BrokenDS):
        def query(self, sql, params=None):
            if 'tax_codes' in sql:
                return [{'id': 1, 'code': 'VAT', 'status': 'active'}]
            raise RuntimeError('db down')

    guard = TaxGuardService(_TaxCodeOnlyDS())
    with pytest.raises(TaxGuardError) as exc_info:
        guard.validate_tax_rate_write({
            'tax_code_id': 1, 'rate_percent': 13,
            'effective_from': '2026-01-01'})
    assert exc_info.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'


def test_currency_rate_guard_fail_closed_on_query_error():
    guard = CurrencyRateGuardService(_BrokenDS())
    with pytest.raises(CurrencyRateGuardError) as exc_info:
        guard.validate_rate_write({
            'currency_id': 1, 'to_currency_id': 2,
            'rate_type': 'spot', 'valid_from': '2026-01-01'})
    assert exc_info.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'


def test_uom_guard_fail_closed_on_query_error():
    guard = UomConversionGuardService(_BrokenDS())
    with pytest.raises(UomConversionGuardError) as exc_info:
        guard._tenant_scoped_one('SELECT 1', [])
    assert exc_info.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'
    with pytest.raises(UomConversionGuardError) as exc_info:
        guard._tenant_scoped_rows('SELECT 1', [])
    assert exc_info.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'


def test_purchase_pricing_determinations_classification_aligned():
    # [WP3 2026-12-23] 平台归属改为 schema 显式 tenancy: platform，生成到 SCHEMA_PLATFORM_TABLES
    table = 'purchase_pricing_determinations'
    assert table in SCHEMA_PLATFORM_TABLES
    assert table not in SCHEMA_TENANT_TABLES
    assert table not in SCHEMA_EXEMPT_TABLES
    assert tenancy.is_tenant_scoped(table) is False
    assert tenancy.classify_table(table) == 'platform'


def test_tenant_classification_consistency():
    # [WP3 2026-12-23] 四类互斥：tenant / exempt / shared / platform
    assert set(SCHEMA_TENANT_TABLES) & set(tenancy.PLATFORM_TABLES) == set()
    assert set(SCHEMA_EXEMPT_TABLES) & set(tenancy.PLATFORM_TABLES) == set()
    assert set(SCHEMA_EXEMPT_TABLES) & set(SCHEMA_TENANT_TABLES) == set()


#: 已知历史无 tenant_id 列的表（当前无；出现后在此显式登记并注明原因）
KNOWN_LEGACY_NO_TENANT_COLUMN = frozenset()


def test_has_tenant_column_probe_regression():
    """探针防回归（后端无关连接 + 列探测）：租户表全部探测到 tenant_id，无列不误报。"""
    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('tenant_probe.db')
    for table in sorted(SCHEMA_TENANT_TABLES - KNOWN_LEGACY_NO_TENANT_COLUMN):
        conn.execute('CREATE TABLE "{0}" (id INTEGER PRIMARY KEY, '
                     'tenant_id INTEGER)'.format(table))
    conn.execute('CREATE TABLE "no_tenant_probe" (id INTEGER PRIMARY KEY)')
    conn.commit()
    reset_tenant_column_cache()
    missing = [table for table in sorted(
        SCHEMA_TENANT_TABLES - KNOWN_LEGACY_NO_TENANT_COLUMN)
        if not has_tenant_column(conn, table)]
    assert missing == []
    assert has_tenant_column(conn, 'no_tenant_probe') is False
    reset_tenant_column_cache()
    assert all(has_tenant_column(conn, t)
               for t in sorted(SCHEMA_TENANT_TABLES
                               - KNOWN_LEGACY_NO_TENANT_COLUMN))
