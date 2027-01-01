# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: WP5 隔离矩阵在临时 SQLite 库自建表/查询验证双租户隔离（不触碰共享库）
# ALLOW_SQLITE_SYNTAX: WP5 隔离矩阵在临时 SQLite 库自建表/种子验证双租户行为
# ALLOW_BROAD_RAISES: 唯一约束违约双后端异常类型不同（sqlite3.IntegrityError / psycopg2 UniqueViolation）。
"""WP5 双租户 + 故障注入隔离矩阵（spec-tenant-defense-hardening-2026-12-23）。

覆盖 B1 漏洞入口：合并 / 查重 / 外部身份与业务键唯一 / 税率解析 / 汇率与计量守卫 /
三守卫 / init_tax_seed 种子脚本；全部 SQLite 可运行（PG 后端可复用同一矩阵）。
"""

from __future__ import annotations

import pytest

from meta.core.tenant_context import tenant_scope
from meta.core.tenant_errors import (
    TenantContextMissingError,
    TenantEnforcementError,
    TenantScopeMisuseError,
    TenantScopeProbeError,
)
from meta.core.tenant_sql_guard import (
    apply_tenant_scope,
    reset_tenant_column_cache,
    tenant_condition,
    tenant_insert_parts,
    tenant_scoped_query,
    tenant_values_parts,
    verify_tenant_predicate,
)
from meta.services.currency_rate_guard_service import CurrencyRateGuardService
from meta.services.tax_guard_service import TaxGuardError, TaxGuardService
from meta.services.uom_conversion_guard_service import (
    UomConversionGuardError,
    UomConversionGuardService,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _strict_env(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '1')
    monkeypatch.setenv('TENANT_REQUIRE_CONTEXT', '1')
    monkeypatch.delenv('TENANT_ENFORCE_ENABLED', raising=False)
    reset_tenant_column_cache()
    yield
    reset_tenant_column_cache()


def _codes(ds, tid):
    with tenant_scope(tid):
        clause, params = tenant_condition('sales_orders', data_source=ds)
        sql = 'SELECT code FROM sales_orders'
        if clause:
            sql += ' WHERE ' + clause
        return {row['code'] for row in ds.query(sql, params)}


def test_tenant_pair_a_writes_b_cannot_see(tenant_pair):
    pair = tenant_pair
    ds, A, B = pair['ds'], pair['A'], pair['B']
    assert _codes(ds, A) == pair['a_codes']
    assert _codes(ds, B) == pair['b_codes']

    # A 写入的记录 B 不可见
    with tenant_scope(A):
        insert_cols, insert_params = tenant_insert_parts(
            ds, 'sales_orders', tenant_id=A)
        value_cols, value_params = tenant_values_parts(
            ds, 'sales_orders', tenant_id=A)
        assert 'tenant_id' in insert_cols and value_cols == ', ?'
        assert value_params == insert_params == [A]
        ds.execute(
            'INSERT INTO sales_orders (code, status%s) VALUES (?, ?%s)'
            % (insert_cols, value_cols),
            ['A-3', 'open'] + insert_params)
        ds.commit()
    assert 'A-3' in _codes(ds, A)
    assert 'A-3' not in _codes(ds, B)


def test_dedupe_and_merge_do_not_cross_tenants(tenant_pair):
    pair = tenant_pair
    ds, A, B = pair['ds'], pair['A'], pair['B']

    # 查重：A 用 B 的业务键查不到（不会误判重复）
    with tenant_scope(A):
        clause, params = tenant_condition('sales_orders', data_source=ds)
        rows = ds.query(
            'SELECT id FROM sales_orders WHERE code = ? AND ' + clause,
            ['B-1'] + params)
        assert rows == []

    # 合并：A 上下文按 B 的 id/code 更新不到任何行
    with tenant_scope(A):
        sql, params = apply_tenant_scope(
            'UPDATE sales_orders SET status = ? WHERE code = ?',
            ['merged-by-a', 'B-1'],
            table='sales_orders', data_source=ds)
        assert verify_tenant_predicate(sql, 'sales_orders')
        ds.execute(sql, params)
        ds.commit()
    with tenant_scope(B):
        rows = ds.query('SELECT status FROM sales_orders WHERE code = ?', ['B-1'])
        assert rows[0]['status'] == 'open'

    # B 自己合并成功且不影响 A
    with tenant_scope(B):
        sql, params = apply_tenant_scope(
            'UPDATE sales_orders SET status = ? WHERE code = ?',
            ['merged-by-b', 'B-1'],
            table='sales_orders', data_source=ds)
        ds.execute(sql, params)
        ds.commit()
    with tenant_scope(B):
        assert ds.query(
            'SELECT status FROM sales_orders WHERE code = ?', ['B-1']
        )[0]['status'] == 'merged-by-b'
    with tenant_scope(A):
        assert ds.query(
            'SELECT status FROM sales_orders WHERE code = ?', ['A-1']
        )[0]['status'] == 'open'


def test_external_identity_business_key_unique_per_tenant(tenant_pair):
    pair = tenant_pair
    ds, A, B = pair['ds'], pair['A'], pair['B']
    # 同一业务键 code 在不同租户可并存（唯一键含 tenant_id）
    with tenant_scope(B):
        ds.execute(
            'INSERT INTO sales_orders (code, status, tenant_id) VALUES (?, ?, ?)',
            ['A-1', 'open', B])
        ds.commit()
    with tenant_scope(A):
        clause, params = tenant_condition('sales_orders', data_source=ds)
        rows = ds.query(
            'SELECT id FROM sales_orders WHERE code = ? AND ' + clause,
            ['A-1'] + params)
        assert len(rows) == 1
    # 同租户内重复业务键仍被唯一约束拒绝（异常类型因后端而异，按消息判定）
    with tenant_scope(A):
        with pytest.raises(Exception) as exc_info:
            ds.execute(
                'INSERT INTO sales_orders (code, status, tenant_id) VALUES (?, ?, ?)',
                ['A-1', 'open', A])
        msg = str(exc_info.value).lower()
        assert 'unique' in msg or 'duplicate' in msg, msg
    # 无上下文严格模式下租户守卫不返回默认租户数据
    with tenant_scope(None):
        with pytest.raises(TenantContextMissingError):
            tenant_scoped_query(ds, 'SELECT code FROM sales_orders')


def test_three_guards_reject_missing_context_and_bad_tables(tenant_pair):
    ds = tenant_pair['ds']
    with tenant_scope(None):
        with pytest.raises(TenantContextMissingError):
            apply_tenant_scope('SELECT * FROM sales_orders', [], 'sales_orders', data_source=ds)
        with pytest.raises(TenantContextMissingError):
            tenant_condition('sales_orders', data_source=ds)
        with pytest.raises(TenantContextMissingError):
            tenant_scoped_query(ds, 'SELECT * FROM sales_orders')
    with tenant_scope(1):
        # 严格模式下平台表误用租户守卫必须拒绝，不得静默加谓词或放行
        with pytest.raises(TenantScopeMisuseError):
            apply_tenant_scope('SELECT * FROM menus', [], 'menus', data_source=ds)


def test_faulty_ds_fail_closed_and_no_default_tenant_side_effect(faulty_ds):
    with tenant_scope(1):
        with pytest.raises(TenantScopeProbeError):
            apply_tenant_scope(
                'SELECT * FROM sales_orders', [], 'sales_orders', data_source=faulty_ds)
        with pytest.raises(TenantScopeProbeError):
            tenant_condition('sales_orders', data_source=faulty_ds)
    with tenant_scope(None):
        calls_before = len(faulty_ds.calls)
        with pytest.raises(TenantContextMissingError):
            tenant_scoped_query(faulty_ds, 'SELECT * FROM sales_orders')
        assert len(faulty_ds.calls) == calls_before, '缺上下文不得回落到默认租户执行查询'
        with tenant_scope(1):
            with pytest.raises(TenantEnforcementError):
                tenant_scoped_query(faulty_ds, 'SELECT * FROM sales_orders')
        assert any(call[0] == 'execute' for call in faulty_ds.calls)


def test_domain_guards_fail_closed_on_faulty_ds(faulty_ds):
    with pytest.raises(TaxGuardError) as exc:
        TaxGuardService(faulty_ds).validate_tax_rate_write({
            'tax_code_id': 1, 'rate_percent': 13, 'effective_from': '2026-01-01'})
    assert exc.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'

    # 探测异常继承 BaseException：不得被 except Exception 吞成默认值/空列表
    with tenant_scope(1):
        with pytest.raises(TenantScopeProbeError):
            CurrencyRateGuardService(faulty_ds).validate_rate_write({
                'currency_id': 1, 'to_currency_id': 2,
                'rate_type': 'spot', 'valid_from': '2026-01-01'})
        with pytest.raises(UomConversionGuardError) as exc:
            UomConversionGuardService(faulty_ds)._tenant_scoped_one('SELECT 1', [])
        assert exc.value.rule == 'MASTER_DATA_GUARD_UNAVAILABLE'


def _seed_db(tmp_path):
    from meta.tests.test_db_support import make_ds

    ds = make_ds(tmp_path, 'tax_seed.db')
    ds.execute('CREATE TABLE regions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
               'code TEXT, level TEXT)')
    ds.execute("INSERT INTO regions (code, level) VALUES ('CN', 'country')")
    ds.execute(
        'CREATE TABLE tax_classifications ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, applicable_to TEXT, '
        'description TEXT, status TEXT, created_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'CREATE TABLE tax_codes ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, country_id INTEGER, '
        'tax_type TEXT, direction TEXT, tax_treatment TEXT, rate_source TEXT, rounding TEXT, '
        'exemption_reason TEXT, description TEXT, status TEXT, created_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'CREATE TABLE tax_rates ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT, tax_code_id INTEGER, effective_from TEXT, '
        'effective_to TEXT, rate_percent INTEGER, is_provisional INTEGER, legal_basis TEXT, '
        'description TEXT, created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.commit()
    return ds


def test_tax_seed_double_tenant_idempotent_and_missing_context(tmp_path):
    from meta.core.tax_rate_resolver import resolve_tax_rate
    from meta.scripts.init_tax_seed import init_tax_seed_data

    ds = _seed_db(tmp_path)
    for tid in (1, 2):
        first = init_tax_seed_data(ds, tenant_id=tid)
        assert first['classifications'] == (3, 0)
        assert first['tax_codes'] == (6, 0)
        assert first['tax_rates'] == (6, 0)
        second = init_tax_seed_data(ds, tenant_id=tid)
        assert second['classifications'] == (0, 3)
        assert second['tax_codes'] == (0, 6)
        assert second['tax_rates'] == (0, 6)

    for tid in (1, 2):
        rows = ds.query(
            'SELECT COUNT(*) AS c FROM tax_codes WHERE tenant_id = ?', [tid])
        assert rows[0]['c'] == 6
        rates = ds.query(
            'SELECT COUNT(*) AS c FROM tax_rates WHERE tenant_id = ?', [tid])
        assert rates[0]['c'] == 6

    # 税率解析按租户隔离：A 的 tax_code 在 B 上下文取不到自己行
    with tenant_scope(1):
        tid_a = ds.query(
            "SELECT id FROM tax_codes WHERE code = 'CN_VAT_13' AND tenant_id = 1"
        )[0]['id']
        assert resolve_tax_rate(ds, tid_a, '2024-01-01', tenant_id=1)['rate_percent'] == 13
        assert resolve_tax_rate(ds, tid_a, '2024-01-01', tenant_id=2) is None

    # 无上下文严格模式：种子脚本不得回落默认租户 1
    with tenant_scope(None):
        with pytest.raises(TenantContextMissingError):
            init_tax_seed_data(ds)
