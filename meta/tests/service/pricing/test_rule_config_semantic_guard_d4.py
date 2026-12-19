# -*- coding: utf-8 -*-
"""D4 规则化配置主数据语义守卫用例。

覆盖四类语义（每类至少 1 正 + 1 负）：
  ① 命中唯一性 / 优先级：同维度生效期重叠、seq / specificity_rank 可排序且唯一
  ② 引用完整性：定价过程 / 查找序列 / 价目表；寻源组织 / 仓库 / 供应商；参数 def / 行类型
  ③ 生效期与状态：半开区间边界日、边界倒置拒绝、过滤 inactive、停用≠删除
  ④ 解析确定性：同输入重复调用结果一致
"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core.datasource import get_data_source
from meta.core.tenant_context import tenant_scope
from meta.services.rule_config_semantic_guard import (
    RuleConfigSemanticError,
    SEMANTIC_DIMENSION_CONFLICT,
    SEMANTIC_DUPLICATE_PRIORITY,
    SEMANTIC_INVALID_EFFECTIVITY,
    SEMANTIC_INVALID_PRIORITY,
    SEMANTIC_REF_INACTIVE,
    SEMANTIC_REF_MISSING,
    is_effective,
    ranges_overlap,
    validate_control_parameter_value,
    validate_effectivity_range,
    validate_pricing_determination,
    validate_sourcing_assignment,
    validate_sourcing_rule,
    validate_sourcing_rule_line,
)
from meta.tests import test_db_support as _tds

@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


pytestmark = pytest.mark.unit

_DDL = (
    'CREATE TABLE calc_procedures (id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE lookup_sequences (id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE rate_tables (id INTEGER PRIMARY KEY, code TEXT, status TEXT, '
    'currency TEXT, owner_org_id INTEGER, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE pricing_determinations (id INTEGER PRIMARY KEY, code TEXT, '
    'status TEXT, valid_from TEXT, valid_to TEXT, sales_org_id INTEGER, '
    'order_type_id INTEGER, currency TEXT, calc_procedure_id INTEGER, '
    'lookup_sequence_id INTEGER, rate_table_id INTEGER, seq INTEGER, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE sourcing_rules (id INTEGER PRIMARY KEY, code TEXT, '
    'rule_usage TEXT, status TEXT, effectivity_start TEXT, effectivity_end TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE sourcing_rule_assignments (id INTEGER PRIMARY KEY, '
    'rule_id INTEGER, scope_type TEXT, scope_ref_id INTEGER, dest_org_id INTEGER, '
    'dest_location_id INTEGER, specificity_rank INTEGER, seq INTEGER, '
    'effectivity_start TEXT, effectivity_end TEXT, status TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE sourcing_rule_lines (id INTEGER PRIMARY KEY, rule_id INTEGER, '
    'source_type TEXT, source_org_id INTEGER, source_location_id INTEGER, '
    'supplier_party_id INTEGER, rank INTEGER, seq INTEGER, allocation_pct REAL, '
    'effectivity_start TEXT, effectivity_end TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY, item_group_id INTEGER, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE item_groups (id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE party_relations (id INTEGER PRIMARY KEY, party1_id INTEGER, '
    'party2_id INTEGER, role TEXT, status TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, code TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT, '
    'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY, '
    'control_parameter_id INTEGER, org_id INTEGER, document_type_id INTEGER, '
    'line_type_id INTEGER, item_group_id INTEGER, specificity_rank INTEGER, '
    'value TEXT, status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    "INSERT INTO calc_procedures (id, code) VALUES (10, 'P1')",
    "INSERT INTO lookup_sequences (id, code) VALUES (20, 'S1')",
    "INSERT INTO rate_tables (id, code, status, currency, owner_org_id) VALUES "
    "(30, 'RT_OK', 'approved', 'CNY', NULL), "
    "(31, 'RT_DRAFT', 'draft', 'CNY', NULL), "
    "(32, 'RT_OFF', 'inactive', 'CNY', NULL)",
    "INSERT INTO sourcing_rules (id, code, rule_usage, status) VALUES "
    "(50, 'SR1', 'fulfillment', 'draft'), "
    "(51, 'SR2', 'purchasing', 'active')",
    "INSERT INTO orgs (id, code) VALUES (1, 'ORG1')",
    "INSERT INTO locations (id, code) VALUES (1, 'LOC1')",
    "INSERT INTO items (id, item_group_id) VALUES (1, 1)",
    "INSERT INTO item_groups (id, code) VALUES (1, 'IG1')",
    "INSERT INTO party_relations (id, party1_id, party2_id, role, status) VALUES "
    "(1, 100, 0, 'vendor', 'active')",
    "INSERT INTO type_definitions (id, code) VALUES (1, 'SO'), (2, 'LINE_STD')",
    "INSERT INTO control_parameter_defs (id, code, status) VALUES "
    "(60, 'P_ACTIVE', 'active'), (61, 'P_OFF', 'inactive')",
)


def _setup(tmp_path, name='d4.db'):
    ds = _tds.new_compat_conn()
    with ds.transaction():
        for sql in _DDL:
            ds.execute(sql)
    return ds


def _insert_det(ds, row_id, code, *, start=None, end=None, seq=10,
                status='active', sales_org=1, order_type=2,
                procedure=10, sequence=20, table=30):
    with ds.transaction():
        ds.execute(
            'INSERT INTO pricing_determinations (id, code, status, valid_from, '
            'valid_to, sales_org_id, order_type_id, currency, calc_procedure_id, '
            'lookup_sequence_id, rate_table_id, seq) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [row_id, code, status, start, end, sales_org, order_type, 'CNY',
             procedure, sequence, table, seq])


def _assert_code(code, fn, *args, **kwargs):
    with pytest.raises(RuleConfigSemanticError) as exc:
        fn(*args, **kwargs)
    assert exc.value.code == code
    return exc.value


# ----------------------------------------------------------------------
# ① 命中唯一性 / 优先级
# ----------------------------------------------------------------------


def test_priority_positive_disjoint_windows_boundary_and_override(tmp_path):
    ds = _setup(tmp_path, 'prio_pos.db')
    base = dict(sales_org_id=1, order_type_id=2, currency='CNY',
                calc_procedure_id=10, lookup_sequence_id=20, rate_table_id=30)

    # [2026-01-01, 2026-07-01) 与 [2026-07-01, None) 恰在边界相接，不重叠
    validate_pricing_determination(
        ds, dict(base, status='active', valid_from='2026-01-01',
                 valid_to='2026-07-01', seq=10))
    _insert_det(ds, 101, 'DET_H1', start='2026-01-01', end='2026-07-01', seq=10)
    validate_pricing_determination(
        ds, dict(base, status='active', valid_from='2026-07-01',
                 valid_to=None, seq=10))

    # 停用行可与 active 重叠（停用≠删除）
    validate_pricing_determination(
        ds, dict(base, status='inactive', valid_from='2026-01-01',
                 valid_to=None, seq=10))

    # 更新自身（exclude_id）不与自己冲突
    validate_pricing_determination(
        ds, dict(base, status='active', valid_from='2026-01-01',
                 valid_to='2026-07-01', seq=10), exclude_id=101)

    # 不同维度键（order_type 不同）可并存
    validate_pricing_determination(
        ds, dict(base, order_type_id=3, status='active',
                 valid_from='2026-01-01', valid_to=None, seq=10))


def test_priority_negative_overlap_duplicate_seq_and_unorderable(tmp_path):
    ds = _setup(tmp_path, 'prio_neg.db')
    _insert_det(ds, 102, 'DET1', start='2026-01-01', end='2027-01-01', seq=10)
    base = dict(sales_org_id=1, order_type_id=2, currency='CNY',
                calc_procedure_id=10, lookup_sequence_id=20, rate_table_id=30)

    # 生效期重叠 + 不同 seq -> 维度歧义
    _assert_code(
        SEMANTIC_DIMENSION_CONFLICT, validate_pricing_determination, ds,
        dict(base, status='active', valid_from='2026-06-01',
             valid_to='2026-09-01', seq=20))

    # 生效期重叠 + 同 seq -> 优先级不唯一
    _assert_code(
        SEMANTIC_DUPLICATE_PRIORITY, validate_pricing_determination, ds,
        dict(base, status='active', valid_from='2026-06-01', seq=10))

    # 优先级不可排序：非整数 / 负数 / 布尔
    for bad in ('abc', '1.5', -1, True):
        _assert_code(
            SEMANTIC_INVALID_PRIORITY, validate_pricing_determination, ds,
            dict(base, status='active', valid_from='2026-06-01', seq=bad))

    # 参数取值：同参数同维度 + 同 rank 重复
    with ds.transaction():
        ds.execute(
            'INSERT INTO control_parameter_values (id, control_parameter_id, '
            'org_id, document_type_id, line_type_id, item_group_id, '
            'specificity_rank, value, status) '
            "VALUES (1, 60, NULL, 1, NULL, NULL, 100, 'A', 'active')")
    _assert_code(
        SEMANTIC_INVALID_PRIORITY, validate_control_parameter_value, ds,
        dict(control_parameter_id=60, document_type_id=1, value='B',
             specificity_rank='rank-x', status='active'))
    _assert_code(
        SEMANTIC_DUPLICATE_PRIORITY, validate_control_parameter_value, ds,
        dict(control_parameter_id=60, document_type_id=1, value='B',
             specificity_rank=100, status='active'))


# ----------------------------------------------------------------------
# ② 引用完整性
# ----------------------------------------------------------------------


def test_reference_positive_all_targets_valid(tmp_path):
    ds = _setup(tmp_path, 'ref_pos.db')
    validate_pricing_determination(
        ds, dict(code='D', status='active', sales_org_id=1, order_type_id=2,
                 calc_procedure_id=10, lookup_sequence_id=20, rate_table_id=30,
                 seq=10, valid_from='2026-01-01', valid_to='2027-01-01'))
    # lookup_sequence / rate_table 可选
    validate_pricing_determination(
        ds, dict(code='D2', status='active', sales_org_id=1, order_type_id=2,
                 calc_procedure_id=10, seq=10, valid_from='2026-01-01'))

    validate_sourcing_assignment(
        ds, dict(rule_id=50, scope_type='item', scope_ref_id=1,
                 dest_org_id=1, dest_location_id=1, specificity_rank=10,
                 seq=1, status='active'))
    validate_sourcing_assignment(
        ds, dict(rule_id=50, scope_type='global', status='active'))

    validate_sourcing_rule_line(
        ds, dict(rule_id=50, source_type='internal_org', source_org_id=1,
                 rank=1, seq=1, allocation_pct=100))
    validate_sourcing_rule_line(
        ds, dict(rule_id=50, source_type='supplier', supplier_party_id=100,
                 rank=2, seq=2, allocation_pct=100))

    validate_control_parameter_value(
        ds, dict(control_parameter_id=60, org_id=1, document_type_id=1,
                 line_type_id=2, item_group_id=1, specificity_rank=10,
                 value='X', status='active'))


def test_reference_negative_missing_or_inactive_refs(tmp_path):
    ds = _setup(tmp_path, 'ref_neg.db')
    base = dict(code='D', status='active', sales_org_id=1, order_type_id=2,
                calc_procedure_id=10, lookup_sequence_id=20, rate_table_id=30,
                seq=10, valid_from='2026-01-01', valid_to='2027-01-01')

    # 定价：过程缺失 / 序列缺失 / 价目表 draft 或 inactive
    _assert_code(SEMANTIC_REF_MISSING, validate_pricing_determination, ds,
                 dict(base, calc_procedure_id=999))
    _assert_code(SEMANTIC_REF_MISSING, validate_pricing_determination, ds,
                 dict(base, lookup_sequence_id=999))
    _assert_code(SEMANTIC_REF_INACTIVE, validate_pricing_determination, ds,
                 dict(base, rate_table_id=31))
    _assert_code(SEMANTIC_REF_INACTIVE, validate_pricing_determination, ds,
                 dict(base, rate_table_id=32))

    # 寻源：规则缺失 / 目标组织缺失 / 目标仓库缺失 / 供应商无 vendor 关系
    _assert_code(SEMANTIC_REF_MISSING, validate_sourcing_assignment, ds,
                 dict(rule_id=999, scope_type='global', status='active'))
    _assert_code(SEMANTIC_REF_MISSING, validate_sourcing_assignment, ds,
                 dict(rule_id=50, scope_type='global', dest_org_id=999,
                      status='active'))
    _assert_code(SEMANTIC_REF_MISSING, validate_sourcing_assignment, ds,
                 dict(rule_id=50, scope_type='global', dest_location_id=999,
                      status='active'))
    _assert_code(SEMANTIC_REF_MISSING, validate_sourcing_rule_line, ds,
                 dict(rule_id=50, source_type='internal_org',
                      source_org_id=999))
    _assert_code(SEMANTIC_REF_MISSING, validate_sourcing_rule_line, ds,
                 dict(rule_id=50, source_type='supplier',
                      supplier_party_id=777))

    # 参数：def inactive / def 缺失 / line_type 缺失
    _assert_code(SEMANTIC_REF_INACTIVE, validate_control_parameter_value, ds,
                 dict(control_parameter_id=61, value='A', status='active'))
    _assert_code(SEMANTIC_REF_MISSING, validate_control_parameter_value, ds,
                 dict(control_parameter_id=999, value='A', status='active'))
    _assert_code(SEMANTIC_REF_MISSING, validate_control_parameter_value, ds,
                 dict(control_parameter_id=60, line_type_id=999, value='A',
                      status='active'))


# ----------------------------------------------------------------------
# ③ 生效期与状态
# ----------------------------------------------------------------------


def test_effectivity_positive_half_open_boundary_semantics():
    # 起始日含、截止日不含
    assert is_effective('2026-01-01', '2026-07-01', '2026-01-01') is True
    assert is_effective('2026-01-01', '2026-07-01', '2026-06-30') is True
    assert is_effective('2026-01-01', '2026-07-01', '2026-07-01') is False
    assert is_effective('2026-01-01', '2026-07-01', '2025-12-31') is False
    # 单侧无界
    assert is_effective(None, None, '2026-03-01') is True
    assert is_effective('2026-01-01', None, '2026-03-01') is True
    assert is_effective(None, '2026-03-01', '2026-03-01') is False
    # 区间重叠：边界相接不算重叠
    assert ranges_overlap('2026-01-01', '2026-07-01',
                          '2026-07-01', None) is False
    assert ranges_overlap('2026-01-01', '2026-07-01',
                          '2026-06-01', None) is True
    # 生效期合法（含仅起 / 仅止）
    assert validate_effectivity_range('2026-01-01', None) == ('2026-01-01', None)


def test_effectivity_negative_inverted_range_and_inactive_filtered(tmp_path):
    ds = _setup(tmp_path, 'eff_neg.db')
    base = dict(code='D', status='active', sales_org_id=1, order_type_id=2,
                currency='CNY', calc_procedure_id=10, lookup_sequence_id=20,
                rate_table_id=30, seq=10)

    # 起止倒置 / 起止相同 / 非法日期 -> 拒绝
    _assert_code(SEMANTIC_INVALID_EFFECTIVITY,
                 validate_pricing_determination, ds,
                 dict(base, valid_from='2026-07-01', valid_to='2026-01-01'))
    _assert_code(SEMANTIC_INVALID_EFFECTIVITY,
                 validate_pricing_determination, ds,
                 dict(base, valid_from='2026-07-01', valid_to='2026-07-01'))
    _assert_code(SEMANTIC_INVALID_EFFECTIVITY,
                 validate_effectivity_range, 'not-a-date', None)

    # 停用≠删除：resolve 过滤 inactive，重新启用已有 active 记录可被守卫接受
    from meta.services.pricing_determination_service import (
        PricingDeterminationService, REASON_NO_DETERMINATION)

    svc = PricingDeterminationService(ds)
    with tenant_scope(1):
        _insert_det(ds, 201, 'DET_ACT', start='2026-01-01', end='2027-01-01',
                    seq=10)
        hit = svc.resolve(sales_org_id=1, order_type_id=2,
                          price_date='2026-06-01', currency='CNY')
        assert hit['matched'] is True
        assert hit['rule']['id'] == 201

        with ds.transaction():
            ds.execute(
                "UPDATE pricing_determinations SET status = 'inactive' "
                'WHERE id = 201')
        # 行仍在（停用≠删除）
        cursor = ds.execute(
            'SELECT COUNT(*) FROM pricing_determinations WHERE id = 201')
        assert int(cursor.fetchone()[0]) == 1
        miss = svc.resolve(sales_org_id=1, order_type_id=2,
                           price_date='2026-06-01', currency='CNY')
        assert miss['matched'] is False
        assert miss['reason'] == REASON_NO_DETERMINATION

    # 停用后同维度可新增 active
    validate_pricing_determination(
        ds, dict(base, valid_from='2026-01-01', valid_to='2027-01-01'))
    validate_sourcing_rule(
        ds, dict(code='SR3', rule_usage='fulfillment', status='active',
                 effectivity_start='2026-01-01', effectivity_end=None))
    # 与 SR2(purchasing active) 用途不同（非 all）不冲突
    validate_sourcing_rule(
        ds, dict(code='SR4', rule_usage='fulfillment', status='active',
                 effectivity_start='2026-01-01', effectivity_end='2026-06-01'))


def test_sourcing_rule_usage_overlap_conflict(tmp_path):
    ds = _setup(tmp_path, 'sr_conflict.db')
    # SR2 为 purchasing / active / 无起止
    _assert_code(SEMANTIC_DIMENSION_CONFLICT, validate_sourcing_rule, ds,
                 dict(code='SR_NEW', rule_usage='purchasing', status='active',
                      effectivity_start='2026-01-01', effectivity_end=None))
    # usage=all 与 purchasing 重叠 -> 冲突
    _assert_code(SEMANTIC_DIMENSION_CONFLICT, validate_sourcing_rule, ds,
                 dict(code='SR_ALL', rule_usage='all', status='active',
                      effectivity_start=None, effectivity_end=None))
    # 起止倒置 -> 拒绝
    _assert_code(SEMANTIC_INVALID_EFFECTIVITY, validate_sourcing_rule, ds,
                 dict(code='SR_BAD', rule_usage='fulfillment', status='active',
                      effectivity_start='2026-08-01',
                      effectivity_end='2026-01-01'))


# ----------------------------------------------------------------------
# ④ 解析确定性
# ----------------------------------------------------------------------


def test_determinism_repeated_resolve_and_guard_stable(tmp_path):
    from meta.services.pricing_determination_service import (
        PricingDeterminationService)

    ds = _setup(tmp_path, 'determinism.db')
    model = dict(code='DET_D', status='active', valid_from='2026-01-01',
                 valid_to='2027-01-01', sales_org_id=1, order_type_id=2,
                 currency='CNY', calc_procedure_id=10, lookup_sequence_id=20,
                 rate_table_id=30, seq=10)
    _insert_det(ds, 301, 'DET_D', start='2026-01-01', end='2027-01-01',
                seq=10)
    svc = PricingDeterminationService(ds)

    with tenant_scope(1):
        results = [
            svc.resolve(sales_org_id=1, order_type_id=2,
                        price_date='2026-06-01', currency='CNY')
            for _ in range(3)
        ]
    assert results[0] == results[1] == results[2]
    assert results[0]['matched'] is True
    assert results[0]['procedure_code'] == 'P1'
    assert results[0]['sequence_code'] == 'S1'
    assert results[0]['rate_table']['id'] == 30

    # 守卫对同一输入重复调用结果稳定（幂等，不产生副作用）
    for _ in range(3):
        validate_pricing_determination(ds, dict(model, code='DET_D2',
                                                valid_from='2027-01-01',
                                                valid_to='2028-01-01'))
