# -*- coding: utf-8 -*-
"""[P1-3] doc_flow 池注册表：唯一映射 + 闭合校验

spec-platform-metadata-completeness-2026-11-17 §5。

- `pool_for()` 只对「单池对象」返回池（合同行）；多池/未登记返回 None，
  调用方据此保持原有语义。
- `validate_pool_registry()` 保证 doc_flow_rule 里出现的池都已声明常量并
  登记到对应 source_bo，漏登记直接报错。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core import doc_flow_schema as dfs


def test_contract_lines_map_to_their_own_pools():
    assert dfs.pool_for('sales_contract_line') == dfs.POOL_SALES_CONTRACT
    assert dfs.pool_for('purchase_contract_line') == dfs.POOL_PURCHASE_CONTRACT


def test_multi_pool_and_unknown_sources_have_no_single_pool():
    assert dfs.pool_for('receipt_line') is None
    assert dfs.pool_for('shipment_line') is None
    assert dfs.pool_for('no_such_bo') is None


def test_every_declared_pool_has_a_source_mapping():
    mapped = {pool for pools in dfs.POOLS_BY_SOURCE_BO.values() for pool in pools}
    assert mapped == set(dfs.ALL_POOLS), (
        '池常量与 source_bo 映射不闭合：'
        '缺映射={0} 多登记={1}'.format(
            sorted(set(dfs.ALL_POOLS) - mapped), sorted(mapped - set(dfs.ALL_POOLS))))


def test_validate_accepts_contract_and_multi_pool_rules():
    assert dfs.validate_pool_registry([
        ('sales_contract_line', dfs.POOL_SALES_CONTRACT),
        ('purchase_contract_line', dfs.POOL_PURCHASE_CONTRACT),
        ('receipt_line', dfs.POOL_AP_MATCH),
        {'source_bo': 'transfer_order_line', 'pool': dfs.POOL_TRANSFER_MOVE},
    ]) is None


def test_validate_rejects_unregistered_pool():
    with pytest.raises(ValueError, match='未注册的池'):
        dfs.validate_pool_registry([('receipt_line', 'foo')])


def test_validate_rejects_unregistered_source_bo():
    with pytest.raises(ValueError, match='未登记 POOLS_BY_SOURCE_BO'):
        dfs.validate_pool_registry([('mystery_line', dfs.POOL_BILLING)])


def test_validate_rejects_pool_not_mapped_to_source():
    with pytest.raises(ValueError, match='未登记到 source_bo'):
        dfs.validate_pool_registry([('receipt_line', dfs.POOL_BILLING)])
