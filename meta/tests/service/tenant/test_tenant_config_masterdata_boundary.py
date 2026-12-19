# -*- coding: utf-8 -*-
"""B126 配置主数据消费路径跨租户负向边界用例（D2）。

覆盖 D2 修复后的配置主数据消费路径：租户 2 的配置主数据对租户 1
不可见、不可命中 / 不可被引用，写入不串租户，且无 tenant_id 旧库降级不变。

说明：独立成文件而非追加到 test_tenant_cross_tenant_boundary.py，避免与
并行 WIP 对该大文件的改动混入同一提交（每批可单独 revert）。
"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import types

import pytest

from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds

pytestmark = pytest.mark.unit


def _ds(tmp_path, name):
    # [P2-4] 后端无关：sqlite → 临时库文件；其他后端 → provider 每用例隔离环境
    return _tds.make_ds(tmp_path, name)


def _create(ds, *statements):
    with ds.transaction():
        for sql in statements:
            ds.execute(sql)


# ----------------------------------------------------------------------
# 1. 定价确定（pricing_determinations / calc_procedures / lookup_sequences
#    / rate_tables / customer_accounts / party_relations）
# ----------------------------------------------------------------------
_PRICING_DDL = (
    'CREATE TABLE pricing_determinations ('
    'id INTEGER PRIMARY KEY, code TEXT, status TEXT, valid_from TEXT, '
    'valid_to TEXT, sales_org_id INTEGER, order_type_id INTEGER, '
    'currency TEXT, calc_procedure_id INTEGER, lookup_sequence_id INTEGER, '
    'rate_table_id INTEGER, seq INTEGER, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE calc_procedures ('
    'id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE lookup_sequences ('
    'id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE rate_tables ('
    'id INTEGER PRIMARY KEY, code TEXT, status TEXT, currency TEXT, '
    'owner_org_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)',
    "INSERT INTO calc_procedures (id, code, tenant_id) VALUES "
    "(10, 'P_T2', 2), (11, 'P_T1', 1)",
    "INSERT INTO lookup_sequences (id, code, tenant_id) VALUES "
    "(20, 'S_T2', 2), (21, 'S_T1', 1)",
    "INSERT INTO rate_tables (id, code, status, currency, owner_org_id, tenant_id) VALUES "
    "(30, 'RT_T2', 'approved', 'USD', NULL, 2), "
    "(31, 'RT_T1', 'approved', 'USD', NULL, 1)",
    "INSERT INTO pricing_determinations (id, code, status, sales_org_id, "
    "order_type_id, currency, calc_procedure_id, lookup_sequence_id, "
    "rate_table_id, seq, tenant_id) VALUES "
    "(100, 'DET_T2', 'active', 1, 2, 'USD', 10, 20, 30, 10, 2), "
    "(101, 'DET_T1', 'active', 1, 2, 'USD', 11, 21, 31, 10, 1)",
)


def test_b126_pricing_determination_isolated(tmp_path):
    from meta.services.pricing_determination_service import (
        PricingDeterminationService, REASON_NO_DETERMINATION)

    ds = _ds(tmp_path, 'b126_pricing_det.db')
    _create(ds, *_PRICING_DDL)
    svc = PricingDeterminationService(ds)

    with tenant_scope(1):
        hit1 = svc.resolve(sales_org_id=1, order_type_id=2,
                           price_date='2026-06-01', currency='USD')
        # 跨租户 preferred_rate_table_id 不能命中租户 2 的价目表
        pinned = svc.resolve(sales_org_id=1, order_type_id=2,
                             price_date='2026-06-01', currency='USD',
                             preferred_rate_table_id=30)
    with tenant_scope(2):
        hit2 = svc.resolve(sales_org_id=1, order_type_id=2,
                           price_date='2026-06-01', currency='USD')
        pref2 = svc.resolve(sales_org_id=1, order_type_id=2,
                            price_date='2026-06-01', currency='USD',
                            preferred_rate_table_id=30)
    with tenant_scope(3):
        miss = svc.resolve(sales_org_id=1, order_type_id=2,
                           price_date='2026-06-01', currency='USD')

    assert hit1['matched'] is True
    assert hit1['rule']['id'] == 101
    assert hit1['procedure_code'] == 'P_T1'
    assert hit1['sequence_code'] == 'S_T1'
    assert hit1['rate_table']['id'] == 31
    assert pinned['matched'] is True
    assert pinned['rate_table']['id'] == 31

    assert hit2['matched'] is True
    assert hit2['rule']['id'] == 100
    assert hit2['procedure_code'] == 'P_T2'
    assert hit2['sequence_code'] == 'S_T2'
    assert hit2['rate_table']['id'] == 30
    assert pref2['matched'] is True
    assert pref2['rate_table']['id'] == 30

    assert miss['matched'] is False
    assert miss['reason'] == REASON_NO_DETERMINATION


def test_b126_pricing_determination_cross_tenant_refs_unresolved(tmp_path):
    from meta.services.pricing_determination_service import (
        PricingDeterminationService, REASON_NO_DETERMINATION)

    ds = _ds(tmp_path, 'b126_pricing_det_refs.db')
    _create(ds, *_PRICING_DDL)
    # 租户 1 规则错误指向租户 2 的过程 / 序列
    with tenant_scope(1):
        ds.execute(
            'UPDATE pricing_determinations SET calc_procedure_id = 10, '
            'lookup_sequence_id = 20 WHERE id = 101')
    svc = PricingDeterminationService(ds)
    with tenant_scope(1):
        hit = svc.resolve(sales_org_id=1, order_type_id=2,
                          price_date='2026-06-01', currency='USD')
    # 跨租户过程/序列不可见 → 规则不可解析（不泄露他租户定义）
    assert hit['matched'] is False
    assert hit['reason'] == REASON_NO_DETERMINATION
    assert hit['rule']['id'] == 101


def test_b126_customer_group_isolated(tmp_path):
    from meta.services.pricing_determination_service import PricingDeterminationService

    ds = _ds(tmp_path, 'b126_customer_group.db')
    _create(
        ds,
        'CREATE TABLE customer_accounts ('
        'id INTEGER PRIMARY KEY, relation_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE party_relations ('
        'id INTEGER PRIMARY KEY, group_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO customer_accounts (id, relation_id, tenant_id) VALUES (1, 5, 2)",
        "INSERT INTO party_relations (id, group_id, tenant_id) VALUES (5, 77, 2)",
    )
    svc = PricingDeterminationService(ds)
    with tenant_scope(1):
        assert svc._customer_group_id(1) is None
    with tenant_scope(2):
        assert svc._customer_group_id(1) == 77


# ----------------------------------------------------------------------
# 2. 行类型确定（line_type_assignments）含按租户缓存分桶
# ----------------------------------------------------------------------
def test_b126_line_type_isolated_and_cache_bucketed(tmp_path):
    from meta.services.line_type_service import LineTypeResolver

    ds = _ds(tmp_path, 'b126_line_type.db')
    _create(
        ds,
        'CREATE TABLE type_definitions ('
        'id INTEGER PRIMARY KEY, code TEXT, default_type_id INTEGER, '
        "scope_bo TEXT, level TEXT, status TEXT DEFAULT 'active')",
        'CREATE TABLE line_type_assignments ('
        'id INTEGER PRIMARY KEY, document_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, line_type_id INTEGER, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO type_definitions (id, code, scope_bo, level, status) VALUES "
        "(100, 'SO', 'sales_order', 'header', 'active')",
        "INSERT INTO type_definitions (id, code, status) VALUES "
        "(201, 'LT_T2', 'active'), (202, 'LT_T1', 'active')",
        "INSERT INTO line_type_assignments (id, document_type_id, item_group_id, "
        "specificity_rank, line_type_id, status, tenant_id) VALUES "
        "(1, 100, 10, 10, 201, 'active', 2), "
        "(2, 100, 10, 10, 202, 'active', 1)",
    )
    resolver = LineTypeResolver(ds)
    # 同一实例跨租户复用，验证缓存按 (tenant_id, include_draft) 分桶
    with tenant_scope(1):
        r1 = resolver.resolve(100, 10)
    with tenant_scope(2):
        r2 = resolver.resolve(100, 10)
    with tenant_scope(1):
        r1_again = resolver.resolve(100, 10)

    assert r1 and r1['line_type_id'] == 202
    assert r2 and r2['line_type_id'] == 201
    assert r1_again and r1_again['line_type_id'] == 202


# ----------------------------------------------------------------------
# 3. 汇率（currency_rates / currencies）
# ----------------------------------------------------------------------
def test_b126_currency_convert_and_guard_isolated(tmp_path):
    from meta.core.currency_convert import CurrencyRateMissing, resolve_rate
    from meta.services.currency_rate_guard_service import (
        CurrencyRateGuardService, CurrencyRateGuardError)

    ds = _ds(tmp_path, 'b126_currency.db')
    _create(
        ds,
        'CREATE TABLE currencies ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE currency_rates ('
        'id INTEGER PRIMARY KEY, currency_id INTEGER, to_currency_id INTEGER, '
        'rate_type TEXT, valid_from TEXT, rate REAL, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO currencies (id, code, status, tenant_id) VALUES "
        "(11, 'USD', 'active', 1), (12, 'CNY', 'active', 1), "
        "(21, 'USD', 'active', 2), (22, 'CNY', 'active', 2)",
        "INSERT INTO currency_rates (id, currency_id, to_currency_id, rate_type, "
        "valid_from, rate, status, tenant_id) VALUES "
        "(1, 21, 22, 'spot', '2026-01-01', 7.2, 'active', 2)",
    )
    with tenant_scope(1):
        with pytest.raises(CurrencyRateMissing):
            resolve_rate(ds, 11, 12, '2026-06-01')
        guard = CurrencyRateGuardService(ds)
        # 租户 1 不应看到租户 2 的同币对同日记录
        guard.validate_rate_write({
            'currency_id': 11, 'to_currency_id': 12, 'rate_type': 'spot',
            'valid_from': '2026-01-01', 'rate': 7.0})
    with tenant_scope(2):
        rate = resolve_rate(ds, 21, 22, '2026-06-01')
        assert float(rate) == pytest.approx(7.2)
        guard = CurrencyRateGuardService(ds)
        with pytest.raises(CurrencyRateGuardError):
            guard.validate_rate_write({
                'currency_id': 21, 'to_currency_id': 22, 'rate_type': 'spot',
                'valid_from': '2026-01-01', 'rate': 7.3})


def test_b126_exchange_rate_and_procedure_semantic_isolated(tmp_path):
    from meta.services.sales_order_pricing_service import SalesOrderPricingService
    from meta.services.sales_order_header_discount_service import (
        SalesOrderHeaderDiscountService, PROCESS_CODE)

    ds = _ds(tmp_path, 'b126_so_fx.db')
    _create(
        ds,
        'CREATE TABLE currencies ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE currency_rates ('
        'id INTEGER PRIMARY KEY, currency_id INTEGER, to_currency_id INTEGER, '
        'rate_type TEXT, valid_from TEXT, rate REAL, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE calc_procedures ('
        'id INTEGER PRIMARY KEY, code TEXT, result_semantic TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO currencies (id, code, status, tenant_id) VALUES "
        "(22, 'CNY', 'active', 1)",
        "INSERT INTO currency_rates (id, currency_id, to_currency_id, rate_type, "
        "valid_from, rate, status, tenant_id) VALUES "
        "(1, 11, 22, 'spot', '2026-01-01', 7.2, 'active', 2)",
        "INSERT INTO calc_procedures (id, code, result_semantic, tenant_id) VALUES "
        "(1, '%s', 'cost', 2)" % PROCESS_CODE,
    )
    svc = SalesOrderPricingService(ds)
    svc._currency_id = lambda code: 22 if code == 'CNY' else None
    order = {'currency_id': 11, 'exchange_rate': None}
    with tenant_scope(1):
        fx1 = svc._resolve_exchange_rate(order, 'CNY', '2026-06-01')
        sem1 = SalesOrderHeaderDiscountService(ds)._procedure_semantic()
    with tenant_scope(2):
        fx2 = svc._resolve_exchange_rate(order, 'CNY', '2026-06-01')
        sem2 = SalesOrderHeaderDiscountService(ds)._procedure_semantic()

    assert fx1[0] is None
    assert fx1[-1] is False
    assert float(fx2[0]) == pytest.approx(7.2)
    assert fx2[-1] is False
    assert sem1 == 'price'
    assert sem2 == 'cost'


# ----------------------------------------------------------------------
# 4. rate_records / rate_tables 消费路径（寄售、客户寄售、采购阶梯、委外）
# ----------------------------------------------------------------------
def test_b126_rate_record_price_consumers_isolated(tmp_path):
    from meta.services.consignment_consumption_service import (
        ConsignmentConsumptionService, RATE_TABLE_CODE)
    from meta.services.customer_consignment_service import (
        CustomerConsignmentService)
    from meta.services.purchase_pricing_service import tier_unit_price

    ds = _ds(tmp_path, 'b126_rate_consumers.db')
    _create(
        ds,
        'CREATE TABLE control_parameter_defs ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, tenant_id INTEGER)',
        'CREATE TABLE control_parameter_values ('
        'id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER, '
        'document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, value TEXT, status TEXT, tenant_id INTEGER)',
        'CREATE TABLE rate_tables ('
        'id INTEGER PRIMARY KEY, code TEXT, type TEXT, status TEXT, '
        'currency TEXT, party_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE rate_records ('
        'id INTEGER PRIMARY KEY, rate_table_id INTEGER, rate_type_id INTEGER, '
        'keys TEXT, rate REAL, rate_qty REAL, qty_from REAL, qty_to REAL, '
        'priority INTEGER, valid_from TEXT, valid_to TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO rate_tables (id, code, type, status, tenant_id) VALUES "
        "(40, '%s', 'consignment', 'approved', 2), "
        "(41, '%s', 'consignment', 'approved', 1), "
        "(50, 'RT_T2', 'purchase', 'active', 2)"
        % (RATE_TABLE_CODE, RATE_TABLE_CODE),
        "INSERT INTO rate_records (id, rate_table_id, keys, rate, rate_qty, "
        "priority, status, tenant_id) VALUES "
        "(1, 40, '{\"item_id\": 7}', 20, 1, 1, 'active', 2), "
        "(2, 41, '{\"item_id\": 7}', 10, 1, 1, 'active', 1), "
        "(3, 50, '{}', 30, 1, 1, 'active', 2)",
    )
    header = {'supplier_party_id': 3, 'org_id': 1}
    line = {'item_id': 7, 'unit_price': None}

    with tenant_scope(1):
        c1 = ConsignmentConsumptionService(ds)._price_from_rate_record(
            header, line, '2026-06-01')
        cc1 = CustomerConsignmentService(ds)._price_from_rate_record(
            header, line, '2026-06-01')
        t1 = tier_unit_price(ds, 50, 5)
    with tenant_scope(2):
        c2 = ConsignmentConsumptionService(ds)._price_from_rate_record(
            header, line, '2026-06-01')
        cc2 = CustomerConsignmentService(ds)._price_from_rate_record(
            header, line, '2026-06-01')
        t2 = tier_unit_price(ds, 50, 5)

    assert c1 and c1['unit_price'] == pytest.approx(10)
    assert cc1 and cc1['unit_price'] == pytest.approx(10)
    assert t1 is None
    assert c2 and c2['unit_price'] == pytest.approx(20)
    assert cc2 and cc2['unit_price'] == pytest.approx(20)
    assert t2 == pytest.approx(30)


def test_b126_purchase_rate_records_isolated_from_other_tenant(tmp_path):
    from meta.services.purchase_pricing_service import tier_unit_price

    ds = _ds(tmp_path, 'b126_purchase_records.db')
    _create(
        ds,
        'CREATE TABLE control_parameter_defs ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, tenant_id INTEGER)',
        'CREATE TABLE control_parameter_values ('
        'id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER, '
        'document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, value TEXT, status TEXT, tenant_id INTEGER)',
        'CREATE TABLE rate_tables ('
        'id INTEGER PRIMARY KEY, code TEXT, type TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE rate_records ('
        'id INTEGER PRIMARY KEY, rate_table_id INTEGER, rate REAL, rate_qty REAL, '
        'qty_from REAL, qty_to REAL, priority INTEGER, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO rate_tables (id, code, type, status, tenant_id) VALUES "
        "(60, 'RT_T1', 'purchase', 'active', 1)",
        "INSERT INTO rate_records (id, rate_table_id, rate, rate_qty, priority, "
        "status, tenant_id) VALUES (1, 60, 99, 1, 1, 'active', 2)",
    )
    with tenant_scope(1):
        assert tier_unit_price(ds, 60, 2) is None


def test_b126_subcontract_pricing_isolated(tmp_path):
    from meta.services.subcontract_pricing_service import (
        SubcontractPricingService, RATE_TYPE_PROCESSING)

    ds = _ds(tmp_path, 'b126_subcontract.db')
    _create(
        ds,
        'CREATE TABLE rate_types ('
        'id INTEGER PRIMARY KEY, code TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE rate_tables ('
        'id INTEGER PRIMARY KEY, type TEXT, status TEXT, party_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE rate_records ('
        'id INTEGER PRIMARY KEY, rate_table_id INTEGER, rate_type_id INTEGER, '
        'keys TEXT, rate REAL, value REAL, currency TEXT, priority INTEGER, '
        'valid_from TEXT, valid_to TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO rate_types (id, code, tenant_id) VALUES "
        "(1, '%s', 2), (2, '%s', 1)" % (RATE_TYPE_PROCESSING, RATE_TYPE_PROCESSING),
        "INSERT INTO rate_tables (id, type, status, party_id, tenant_id) VALUES "
        "(1, 'subcontract', 'approved', NULL, 2), "
        "(2, 'subcontract', 'approved', NULL, 1)",
        "INSERT INTO rate_records (id, rate_table_id, rate_type_id, keys, rate, "
        "currency, priority, status, tenant_id) VALUES "
        "(1, 1, 1, '{\"supplier_party_id\": 9, \"item_id\": 7, \"defect_type\": \"good\"}', "
        "12, 'CNY', 1, 'active', 2), "
        "(2, 2, 2, '{\"supplier_party_id\": 9, \"item_id\": 7, \"defect_type\": \"good\"}', "
        "15, 'CNY', 1, 'active', 1)",
    )
    svc = SubcontractPricingService(ds)
    with tenant_scope(1):
        r1 = svc.resolve(9, 7, 'good', '2026-06-01')
    with tenant_scope(2):
        r2 = svc.resolve(9, 7, 'good', '2026-06-01')
    assert r1.get('unit_price') == pytest.approx(15)
    assert r2.get('unit_price') == pytest.approx(12)


# ----------------------------------------------------------------------
# 5. 控制参数 / 组织作用域（tolerance / org_scope_service）
# ----------------------------------------------------------------------
def test_b126_tolerance_and_org_scope_isolated(tmp_path):
    from meta.core.tolerance import ToleranceResolver
    from meta.services.org_scope_service import (
        OrgScopeService, clear_org_scope_cache)

    ds = _ds(tmp_path, 'b126_tolerance_org.db')
    _create(
        ds,
        'CREATE TABLE control_parameter_defs ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, default_value TEXT, '
        'tolerance_basis TEXT, tolerance_direction TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE org_functions ('
        'id INTEGER PRIMARY KEY, function_type TEXT, org_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE host_docs ('
        'id INTEGER PRIMARY KEY, code TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO control_parameter_defs (id, code, status, default_value, "
        "tolerance_basis, tolerance_direction, tenant_id) VALUES "
        "(1, 'TOL_X', 'active', NULL, 'percent', 'upper', 2), "
        "(2, 'TOL_X', 'active', NULL, 'absolute', 'both', 1), "
        "(3, 'org_scope_enforce', 'active', 'enforce', NULL, NULL, 2), "
        "(4, 'org_scope_enforce', 'active', 'off', NULL, NULL, 1)",
        "INSERT INTO org_functions (id, function_type, org_id, tenant_id) VALUES "
        "(1, 'sales_org', 88, 2)",
        "INSERT INTO host_docs (id, code, tenant_id) VALUES (5, 'T2_DOC', 2)",
    )

    with tenant_scope(1):
        tol1 = ToleranceResolver(ds).definition('TOL_X')
        clear_org_scope_cache()
        oscope1 = OrgScopeService(ds)
        oscope1._permission_scope_values = lambda _uid: ({88}, set())
        mode1 = oscope1.mode()
        assert oscope1._fetch_row('host_docs', 5) is None
        assert oscope1.visible_org_ids_for_function(7, 'sales_org') == set()
    with tenant_scope(2):
        tol2 = ToleranceResolver(ds).definition('TOL_X')
        clear_org_scope_cache()
        oscope2 = OrgScopeService(ds)
        oscope2._permission_scope_values = lambda _uid: ({88}, set())
        mode2 = oscope2.mode()
        row2 = oscope2._fetch_row('host_docs', 5)
        assert oscope2.visible_org_ids_for_function(7, 'sales_org') == {88}

    assert tol1['tolerance_basis'] == 'absolute'
    assert tol2['tolerance_basis'] == 'percent'
    assert mode1 == 'off'
    assert mode2 == 'enforce'
    assert row2 and row2['code'] == 'T2_DOC'


# ----------------------------------------------------------------------
# 6. 规则目录（rule_catalog_service 配置主数据来源）
# ----------------------------------------------------------------------
def test_b126_rule_catalog_descriptors_isolated(tmp_path, monkeypatch):
    from meta.services import rule_catalog_service as RC
    from meta.services import control_parameter_service as CPS
    from meta.services import line_type_service as LTS

    ds = _ds(tmp_path, 'b126_rule_catalog.db')
    _create(
        ds,
        'CREATE TABLE control_parameter_defs ('
        'id INTEGER PRIMARY KEY, code TEXT, name TEXT, status TEXT, domain TEXT, '
        'value_type TEXT, default_value TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE control_parameter_values ('
        'id INTEGER PRIMARY KEY, control_parameter_id INTEGER, value TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE line_type_assignments ('
        'id INTEGER PRIMARY KEY, document_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, line_type_id INTEGER, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE sourcing_rules ('
        'id INTEGER PRIMARY KEY, code TEXT, name TEXT, status TEXT, '
        'rule_usage TEXT, effectivity_start TEXT, effectivity_end TEXT, '
        'description TEXT, updated_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE sourcing_rule_assignments ('
        'id INTEGER PRIMARY KEY, rule_id INTEGER, scope_type TEXT, '
        'scope_ref_id INTEGER, dest_org_id INTEGER, dest_location_id INTEGER, '
        'specificity_rank INTEGER, seq INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE sourcing_mode_policies ('
        'id INTEGER PRIMARY KEY, rule_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE number_sequences ('
        'id INTEGER PRIMARY KEY, code TEXT, name TEXT, pattern TEXT, '
        'date_field TEXT, start_value INTEGER, on_exhaust TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE type_definitions ('
        'id INTEGER PRIMARY KEY, scope_bo TEXT, code TEXT, name TEXT, '
        'number_sequence_id INTEGER)',
        "INSERT INTO control_parameter_defs (id, code, name, status, domain, "
        "value_type, default_value, tenant_id) VALUES "
        "(1, 'CP_T1', 'CP_T1_NAME', 'active', 'sales', 'string', 'a', 1), "
        "(2, 'CP_T2', 'CP_T2_NAME', 'active', 'sales', 'string', 'b', 2)",
        "INSERT INTO control_parameter_values (id, control_parameter_id, value, "
        "tenant_id) VALUES (1, 1, 'a', 1), (2, 2, 'b', 2)",
        "INSERT INTO line_type_assignments (id, document_type_id, item_group_id, "
        "specificity_rank, line_type_id, status, tenant_id) VALUES "
        "(1, 100, 10, 10, 202, 'active', 1), "
        "(2, 100, 10, 10, 201, 'active', 2)",
        "INSERT INTO sourcing_rules (id, code, name, status, tenant_id) VALUES "
        "(1, 'SRC_T1', 'SRC_T1_NAME', 'active', 1), "
        "(2, 'SRC_T2', 'SRC_T2_NAME', 'active', 2)",
        "INSERT INTO sourcing_rule_assignments (id, rule_id, scope_type, "
        "specificity_rank, seq, tenant_id) VALUES "
        "(1, 1, 'global', 10, 1, 1), (2, 2, 'global', 10, 1, 2)",
        "INSERT INTO number_sequences (id, code, name, pattern, status, tenant_id) VALUES "
        "(1, 'NUM_T1', 'NUM_T1_NAME', 'N-{seq}', 'active', 1), "
        "(2, 'NUM_T2', 'NUM_T2_NAME', 'N-{seq}', 'active', 2)",
    )

    monkeypatch.setattr(
        CPS, 'get_control_parameter_resolver',
        lambda: types.SimpleNamespace(ds=ds))
    monkeypatch.setattr(
        LTS, 'get_line_type_resolver', lambda: types.SimpleNamespace(ds=ds))
    monkeypatch.setattr(RC, '_meta_db', lambda: ds)

    with tenant_scope(1):
        cp1 = RC._control_parameter_descriptors()
        lt1 = RC._line_type_descriptors()
        src1 = RC._sourcing_descriptors()
        num1 = RC._numbering_descriptors()
    with tenant_scope(2):
        cp2 = RC._control_parameter_descriptors()
        lt2 = RC._line_type_descriptors()
        src2 = RC._sourcing_descriptors()
        num2 = RC._numbering_descriptors()

    names1 = {i['name'] for i in cp1}
    names2 = {i['name'] for i in cp2}
    # 参数定义口径 = 本租户 + 租户 1 模板（与 ControlParameterResolver 一致）
    assert 'CP_T1_NAME' in names1 and 'CP_T2_NAME' not in names1
    assert 'CP_T2_NAME' in names2 and 'CP_T1_NAME' in names2

    assert {i['factors']['line_type_id'] for i in lt1} == {202}
    assert {i['factors']['line_type_id'] for i in lt2} == {201}

    assert {i['name'] for i in src1} == {'SRC_T1_NAME'}
    assert {i['name'] for i in src2} == {'SRC_T2_NAME'}
    assert {i['factors']['scope_count'] for i in src1} == {1}
    assert {i['factors']['scope_count'] for i in src2} == {1}

    assert {i['name'] for i in num1} == {'NUM_T1_NAME'}
    assert {i['name'] for i in num2} == {'NUM_T2_NAME'}


# ----------------------------------------------------------------------
# 7. 寻源守卫拦截器（sourcing_guard_interceptor）
# ----------------------------------------------------------------------
def test_b126_sourcing_guard_isolated(tmp_path):
    from meta.core.exceptions import ValidationFailedError
    from meta.services.sourcing_guard_interceptor import SourcingGuardInterceptor

    ds = _ds(tmp_path, 'b126_sourcing_guard.db')
    _create(
        ds,
        'CREATE TABLE org_functions ('
        'id INTEGER PRIMARY KEY, function_type TEXT, org_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE items ('
        'id INTEGER PRIMARY KEY, code TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE sourcing_rule_lines ('
        'id INTEGER PRIMARY KEY, rule_id INTEGER, line_no INTEGER, '
        'source_type TEXT, source_ref_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE sourcing_rule_assignments ('
        'id INTEGER PRIMARY KEY, rule_id INTEGER, scope_type TEXT, '
        'scope_ref_id INTEGER, dest_org_id INTEGER, dest_location_id INTEGER, '
        'specificity_rank INTEGER, seq INTEGER, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE sourcing_mode_policies ('
        'id INTEGER PRIMARY KEY, rule_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO org_functions (id, function_type, org_id, tenant_id) VALUES "
        "(1, 'inventory', 88, 2)",
        "INSERT INTO items (id, code, tenant_id) VALUES (5, 'ITEM_T2', 2)",
        "INSERT INTO sourcing_rule_assignments (id, rule_id, scope_type, "
        "status, tenant_id) VALUES (1, 1, 'global', 'active', 2)",
    )

    def _ctx(obj_id, action, data):
        return types.SimpleNamespace(
            meta_object=types.SimpleNamespace(id=obj_id),
            action=action, params=dict(data), old_data={},
            data_source=ds, object_id=None)

    interceptor = SourcingGuardInterceptor()

    # 租户 2 的 org_functions 行对租户 1 不可见 → 引用校验失败
    line_data = {'source_type': 'internal_org', 'source_org_id': 88}
    with tenant_scope(1):
        with pytest.raises(ValidationFailedError):
            interceptor.before_action(
                _ctx('sourcing_rule_line', 'crud_create', line_data))
    with tenant_scope(2):
        interceptor.before_action(
            _ctx('sourcing_rule_line', 'crud_create', line_data))

    # 租户 2 的 items 行对租户 1 不可见 → 作用域引用校验失败
    assign_data = {'scope_type': 'item', 'scope_ref_id': 5,
                   'status': 'active'}
    with tenant_scope(1):
        with pytest.raises(ValidationFailedError):
            interceptor.before_action(
                _ctx('sourcing_rule_assignment', 'crud_create', assign_data))
    with tenant_scope(2):
        # 租户 2 已有一条 global active，带 item 作用域的写入仍应成功（不冲突）
        interceptor.before_action(
            _ctx('sourcing_rule_assignment', 'crud_create', assign_data))

    # 租户 1 写入同 global 作用域不应与租户 2 冲突
    with tenant_scope(1):
        interceptor.before_action(
            _ctx('sourcing_rule_assignment', 'crud_create',
                 {'scope_type': 'global', 'status': 'active'}))


# ----------------------------------------------------------------------
# 8. 销售配置守卫（sales_config_guard_service）
# ----------------------------------------------------------------------
def test_b126_sales_config_guard_isolated(tmp_path):
    from meta.services.sales_config_guard_service import (
        SalesConfigGuardService, SalesConfigGuardError)

    ds = _ds(tmp_path, 'b126_sales_config_guard.db')
    _create(
        ds,
        'CREATE TABLE control_parameter_defs ('
        'id INTEGER PRIMARY KEY, code TEXT, value_type TEXT, enum_type_id INTEGER, '
        'target_bo TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE control_parameter_values ('
        'id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER, '
        'document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, value TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE line_type_assignments ('
        'id INTEGER PRIMARY KEY, document_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, line_type_id INTEGER, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        "INSERT INTO control_parameter_defs (id, code, value_type, tenant_id) VALUES "
        "(1, 'CP_T1', 'string', 1), (2, 'CP_T2', 'string', 2)",
        "INSERT INTO control_parameter_values (id, control_parameter_id, "
        "specificity_rank, value, tenant_id) VALUES "
        "(1, 1, 100, 'x', 1), (2, 2, 100, 'y', 2)",
        "INSERT INTO line_type_assignments (id, document_type_id, item_group_id, "
        "specificity_rank, line_type_id, tenant_id) VALUES "
        "(1, 100, 10, 10, 201, 1), (2, 100, 10, 10, 202, 2)",
    )
    guard = SalesConfigGuardService(ds)

    # 租户 1：自己的重复行被拦；租户 2 的重复行不可见（不拦）
    with tenant_scope(1):
        with pytest.raises(SalesConfigGuardError):
            guard.validate_parameter_value_write({
                'control_parameter_id': 1, 'value': 'z'})
        guard.validate_parameter_value_write({
            'control_parameter_id': 2, 'value': 'z'})
        with pytest.raises(SalesConfigGuardError):
            guard.validate_assignment_write({
                'document_type_id': 100, 'item_group_id': 10,
                'specificity_rank': 10})
    with tenant_scope(2):
        with pytest.raises(SalesConfigGuardError):
            guard.validate_parameter_value_write({
                'control_parameter_id': 2, 'value': 'z'})
        guard.validate_parameter_value_write({
            'control_parameter_id': 1, 'value': 'z'})
        with pytest.raises(SalesConfigGuardError):
            guard.validate_assignment_write({
                'document_type_id': 100, 'item_group_id': 10,
                'specificity_rank': 10})

    # D4：租户 1 改自己的参数编码被拦；查不到租户 2 的定义时不拦
    with tenant_scope(1):
        with pytest.raises(SalesConfigGuardError):
            guard.validate_parameter_def_write(
                {'code': 'CHANGED', 'value_type': 'string'}, exclude_id=1)
        guard.validate_parameter_def_write(
            {'code': 'CHANGED', 'value_type': 'string'}, exclude_id=2)


# ----------------------------------------------------------------------
# 9. 规则配置发布流（rule_config_publish_service）
# ----------------------------------------------------------------------
def test_b126_rule_config_publish_isolated(tmp_path):
    from meta.services.rule_config_publish_service import (
        RuleConfigPublishService, RuleConfigNotFound)

    ds = _ds(tmp_path, 'b126_rule_config_publish.db')
    _create(
        ds,
        'CREATE TABLE type_definitions ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE item_groups ('
        'id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE line_type_assignments ('
        'id INTEGER PRIMARY KEY, document_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, line_type_id INTEGER, description TEXT, '
        'status TEXT, created_at TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        'CREATE TABLE audit_logs ('
        'id INTEGER PRIMARY KEY, object_type TEXT, object_id INTEGER, action TEXT, '
        'user_id INTEGER, user_name TEXT, old_data TEXT, new_data TEXT, '
        'created_at TEXT, trace_id TEXT, '
        'tenant_id INTEGER NOT NULL DEFAULT 1)',
        # CD-2：type_definitions 已租户化，租户 2 必须引用自租户类型
        "INSERT INTO type_definitions (id, code, status, tenant_id) VALUES "
        "(1, 'SO', 'active', 1), (3, 'LT', 'active', 1), "
        "(4, 'SO', 'active', 2), (5, 'LT', 'active', 2)",
        "INSERT INTO item_groups (id, code, status, tenant_id) VALUES "
        "(2, 'IG1', 'active', 1), (12, 'IG1', 'active', 2)",
    )
    svc = RuleConfigPublishService(ds)
    payload1 = {'document_type_id': 1, 'item_group_id': 2,
                'line_type_id': 3, 'specificity_rank': 100,
                'description': 't1'}
    payload2 = {'document_type_id': 4, 'item_group_id': 12,
                'line_type_id': 5, 'specificity_rank': 100,
                'description': 't2'}

    with tenant_scope(1):
        draft1 = svc.save_draft('line_type_assignment', payload1)
    with tenant_scope(2):
        draft2 = svc.save_draft('line_type_assignment', payload2)

    rows = ds.query(
        'SELECT id, status, tenant_id, description FROM line_type_assignments '
        'ORDER BY id')
    by_desc = {r.get('description'): r for r in rows}
    assert by_desc['t1']['tenant_id'] == 1
    assert by_desc['t2']['tenant_id'] == 2

    # 租户 1 不可见 / 不可发布 / 不可删除租户 2 的草稿
    with tenant_scope(1):
        with pytest.raises(RuleConfigNotFound):
            svc.publish('line_type_assignment', draft_id=draft2['id'])
        with pytest.raises(RuleConfigNotFound):
            svc.discard_draft('line_type:' + draft2['rule_key'])

    # 各自发布，互不 supersede
    with tenant_scope(1):
        svc.publish('line_type_assignment', draft_id=draft1['id'])
    with tenant_scope(2):
        svc.publish('line_type_assignment', draft_id=draft2['id'])
    rows = ds.query(
        'SELECT id, status, tenant_id FROM line_type_assignments ORDER BY id')
    assert len(rows) == 2
    for row in rows:
        assert row['status'] == 'active'
    assert {row['tenant_id'] for row in rows} == {1, 2}

    # 再次在租户 1 建草稿：租户 2 的 active 行不参与 supersede 冲突
    with tenant_scope(1):
        draft1b = svc.save_draft('line_type_assignment', payload1)
        svc.publish('line_type_assignment', draft_id=draft1b['id'])
    rows = ds.query(
        'SELECT id, status, tenant_id FROM line_type_assignments '
        'ORDER BY id')
    active_by_tenant = {}
    for row in rows:
        if row['status'] == 'active':
            active_by_tenant[row['tenant_id']] = \
                active_by_tenant.get(row['tenant_id'], 0) + 1
    assert active_by_tenant.get(1) == 1
    assert active_by_tenant.get(2) == 1


# ----------------------------------------------------------------------
# 10. 无 tenant_id 旧库降级行为不变
# ----------------------------------------------------------------------
def test_b126_legacy_table_without_tenant_column_still_works(tmp_path):
    from meta.services.line_type_service import LineTypeResolver

    ds = _ds(tmp_path, 'b126_legacy.db')
    _create(
        ds,
        'CREATE TABLE type_definitions ('
        'id INTEGER PRIMARY KEY, code TEXT, default_type_id INTEGER, '
        "scope_bo TEXT, level TEXT, status TEXT DEFAULT 'active')",
        'CREATE TABLE line_type_assignments ('
        'id INTEGER PRIMARY KEY, document_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, line_type_id INTEGER, status TEXT)',
        "INSERT INTO type_definitions (id, code, scope_bo, level, status) VALUES "
        "(100, 'SO', 'sales_order', 'header', 'active')",
        "INSERT INTO line_type_assignments (id, document_type_id, item_group_id, "
        "specificity_rank, line_type_id, status) VALUES "
        "(1, 100, 10, 10, 202, 'active')",
    )
    with tenant_scope(2):
        hit = LineTypeResolver(ds).resolve(100, 10)
    assert hit and hit['line_type_id'] == 202
