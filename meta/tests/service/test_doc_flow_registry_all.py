# -*- coding: utf-8 -*-
"""[C2/P1-3 2026-11-21] doc_flow 池注册表回归（声明化 + 闭合校验）。

合并自:
  · test_doc_flow_registry.py（BO YAML doc_flow.pools 声明化，TP-08）
  · test_doc_flow_pool_registry.py（池常量映射与规则门禁）

验收口径（tasks-platform-modeling-capability-2026-11-21 §TP-08 /
spec-platform-metadata-completeness-2026-11-17 §5）：

1. 迁移前（Python 默认表）与迁移后（BO YAML doc_flow.pools 汇总）逐项相等；
2. 新增 1 个池只改 YAML：临时目录演练一个未在常量表里的池名，加载后
   ``get_pools`` / ``all_pools`` 立即可见，``validate_pool_registry`` 通过；
3. 未声明对象回落默认表（零行为变更）；
4. ``pool_for()`` 只对单池对象返回池；池常量与 source_bo 映射闭合，
   规则行引用未登记池 / source_bo 一律 fail-closed。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core import doc_flow_schema as dfs
from meta.core import doc_flow_registry as reg
from meta.core.doc_flow_schema import (
    _DEFAULT_POOLS_BY_SOURCE_BO,
    validate_pool_registry,
)
from meta.core.yaml_loader import load_yaml_directory

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'


@pytest.fixture(autouse=True)
def _isolate_registry():
    """每个用例前后清空声明，避免跨用例/跨文件污染。"""
    reg.reset()
    yield
    reg.reset()


def test_declarations_equal_python_defaults():
    """迁移后：12 个 source_bo 的 YAML 声明与默认表逐项相等。"""
    objects = load_yaml_directory(str(_SCHEMA_DIR))
    declared = reg.build(objects)

    assert set(declared) == set(_DEFAULT_POOLS_BY_SOURCE_BO), (
        'YAML 声明与默认表覆盖不一致：缺声明={0} 多声明={1}'.format(
            sorted(set(_DEFAULT_POOLS_BY_SOURCE_BO) - set(declared)),
            sorted(set(declared) - set(_DEFAULT_POOLS_BY_SOURCE_BO))))
    for source_bo, expected in _DEFAULT_POOLS_BY_SOURCE_BO.items():
        assert declared[source_bo] == tuple(expected), (
            '{0} 声明池 {1} 与默认表 {2} 不一致'.format(
                source_bo, declared[source_bo], tuple(expected)))


def test_get_pools_falls_back_to_defaults():
    """未刷新/未声明 → 回落默认表（存量行为不变）。"""
    assert reg.get_pools('receipt_line') == tuple(
        _DEFAULT_POOLS_BY_SOURCE_BO['receipt_line'])
    assert reg.get_pools('no_such_bo') == ()


def test_new_pool_only_in_yaml(tmp_path):
    """只改 YAML 新增池：加载即可用，无需改 Python 常量。"""
    source = _SCHEMA_DIR / 'requisition_line.yaml'
    text = source.read_text(encoding='utf-8')
    # 去掉迁移时追加在文件尾部的 doc_flow 声明，换成含新池的版本
    text = text.split('\ndoc_flow:')[0]
    text += ('\ndoc_flow:\n'
             '  pools:\n'
             '    - pool: purchasing\n'
             '    - pool: drill_brand_new_pool\n')
    assert re.search(r'(?m)^id: requisition_line$', text)

    drill_dir = tmp_path / 'schemas'
    drill_dir.mkdir()
    (drill_dir / 'requisition_line.yaml').write_text(text, encoding='utf-8')

    load_yaml_directory(str(drill_dir))

    assert reg.get_pools('requisition_line') == (
        'purchasing', 'drill_brand_new_pool')
    assert 'drill_brand_new_pool' in reg.all_pools()
    # 新池无需常量声明即可通过规则登记校验
    validate_pool_registry([
        ('requisition_line', 'drill_brand_new_pool'),
    ])
    # 未涉及的对象仍回落默认表
    assert reg.get_pools('receipt_line') == tuple(
        _DEFAULT_POOLS_BY_SOURCE_BO['receipt_line'])


def test_rule_row_referencing_undeclared_pool_still_blocked():
    """声明即注册，但规则行引用未声明到该 source_bo 的池仍被拦（门禁未丢）。"""
    with pytest.raises(ValueError):
        validate_pool_registry([('requisition_line', 'billing')])


def test_refresh_is_incremental_and_revertible():
    """分目录加载不互相抹除；删除声明后回落默认表。"""
    class _Obj:
        def __init__(self, object_id, pools):
            self.id = object_id
            self.doc_flow = {'pools': [{'pool': p} for p in pools]}

    reg.refresh([_Obj('alpha_line', ['billing'])])
    reg.refresh([_Obj('beta_line', ['ap_match'])])
    assert reg.get_pools('alpha_line') == ('billing',)
    assert reg.get_pools('beta_line') == ('ap_match',)

    reg.refresh([_Obj('alpha_line', [])])
    assert reg.get_pools('alpha_line') == ()


def test_validate_pool_registry_fail_closed():
    """未登记池 / 未登记 source_bo 仍 fail-closed。"""
    with pytest.raises(ValueError, match='未注册的池'):
        validate_pool_registry([('receipt_line', 'not_a_pool')])
    with pytest.raises(ValueError, match='未登记 POOLS_BY_SOURCE_BO'):
        validate_pool_registry([('mystery_line', 'billing')])


# ------------------------------------------- 池常量映射（pool_registry）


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
