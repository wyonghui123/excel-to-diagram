# -*- coding: utf-8 -*-
"""[C2/P1-3 2026-11-21] doc_flow 池注册表回归（声明化 + 闭合校验）。

合并自:
  · test_doc_flow_registry.py（BO YAML doc_flow.pools 声明化，TP-08）
  · test_doc_flow_pool_registry.py（池常量映射与规则门禁）

验收口径（tasks-platform-modeling-capability-2026-11-21 §TP-08 /
spec-platform-metadata-completeness-2026-11-17 §5 / DTBO-06 2026-12-24）：

1. 池唯一真源 = BO YAML 顶层 ``doc_flow.pools``（已删除 Python 默认表）；
2. 新增 1 个池只改 YAML：临时目录演练新池名，加载后
   ``get_pools`` / ``all_pools`` 立即可见，``validate_pool_registry`` 通过；
3. 未加载/未声明对象不回落任何默认表 → ``get_pools`` 返回空元组（fail-closed）；
4. ``pool_for()`` 只对单池对象返回池；池常量与 YAML 声明闭合，
   规则行引用未登记池 / source_bo 一律 fail-closed。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core import doc_flow_schema as dfs
from meta.core import doc_flow_registry as reg
from meta.core.doc_flow_schema import validate_pool_registry
from meta.core.yaml_loader import load_yaml_directory

_SCHEMA_DIR = Path(__file__).resolve().parents[3] / 'schemas'


@pytest.fixture(autouse=True)
def _isolate_registry():
    """每个用例前后清空声明，避免跨用例/跨文件污染。"""
    reg.reset()
    yield
    reg.reset()


def _load_all_declarations():
    objects = load_yaml_directory(str(_SCHEMA_DIR))
    reg.refresh(objects)
    return reg.build(objects)


def test_yaml_declarations_cover_all_registered_pools():
    """YAML doc_flow.pools 汇总的池集合必须与 ALL_POOLS 常量闭合。"""
    declared = _load_all_declarations()
    assert declared, 'YAML 未解析到任何 doc_flow.pools 声明'
    mapped = {pool for pools in declared.values() for pool in pools}
    assert mapped == set(dfs.ALL_POOLS), (
        '池常量与 YAML 声明不闭合：缺映射={0} 多登记={1}'.format(
            sorted(set(dfs.ALL_POOLS) - mapped), sorted(mapped - set(dfs.ALL_POOLS))))
    assert declared['receipt_line'] == (
        dfs.POOL_INVENTORY_RECEIPT, dfs.POOL_AP_MATCH, dfs.POOL_INVENTORY_RETURN_OUT)


def test_get_pools_has_no_default_fallback():
    """未刷新/未声明 → 空元组（不再回落默认表）。"""
    assert reg.get_pools('receipt_line') == ()
    assert reg.get_pools('no_such_bo') == ()


def test_new_pool_only_in_yaml(tmp_path):
    """只改 YAML 新增池：加载即可用，无需改 Python 常量。"""
    source = _SCHEMA_DIR / 'requisition_line.yaml'
    text = source.read_text(encoding='utf-8')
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
    validate_pool_registry([
        ('requisition_line', 'drill_brand_new_pool'),
    ])
    # 未加载/未声明的对象不回落默认表
    assert reg.get_pools('receipt_line') == ()


def test_rule_row_referencing_undeclared_pool_still_blocked():
    """声明即注册，但规则行引用未声明到该 source_bo 的池仍被拦（门禁未丢）。"""
    with pytest.raises(ValueError):
        validate_pool_registry([('requisition_line', 'billing')])


def test_refresh_is_incremental_and_revertible():
    """分目录加载不互相抹除；删除声明后返回空。"""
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
    _load_all_declarations()
    with pytest.raises(ValueError, match='未注册的池'):
        validate_pool_registry([('receipt_line', 'not_a_pool')])
    with pytest.raises(ValueError, match='未登记 POOLS_BY_SOURCE_BO'):
        validate_pool_registry([('mystery_line', 'billing')])


# ------------------------------------------- 池常量映射（pool_registry）


def test_contract_lines_map_to_their_own_pools():
    _load_all_declarations()
    assert dfs.pool_for('sales_contract_line') == dfs.POOL_SALES_CONTRACT
    assert dfs.pool_for('purchase_contract_line') == dfs.POOL_PURCHASE_CONTRACT


def test_multi_pool_and_unknown_sources_have_no_single_pool():
    _load_all_declarations()
    assert dfs.pool_for('receipt_line') is None
    assert dfs.pool_for('shipment_line') is None
    assert dfs.pool_for('no_such_bo') is None


def test_every_declared_pool_has_a_source_mapping():
    declared = _load_all_declarations()
    mapped = {pool for pools in declared.values() for pool in pools}
    assert mapped == set(dfs.ALL_POOLS), (
        '池常量与 source_bo 映射不闭合：'
        '缺映射={0} 多登记={1}'.format(
            sorted(set(dfs.ALL_POOLS) - mapped), sorted(mapped - set(dfs.ALL_POOLS))))


def test_validate_accepts_contract_and_multi_pool_rules():
    _load_all_declarations()
    assert dfs.validate_pool_registry([
        ('sales_contract_line', dfs.POOL_SALES_CONTRACT),
        ('purchase_contract_line', dfs.POOL_PURCHASE_CONTRACT),
        ('receipt_line', dfs.POOL_AP_MATCH),
        {'source_bo': 'transfer_order_line', 'pool': dfs.POOL_TRANSFER_MOVE},
    ]) is None


def test_validate_rejects_unregistered_pool():
    _load_all_declarations()
    with pytest.raises(ValueError, match='未注册的池'):
        dfs.validate_pool_registry([('receipt_line', 'foo')])


def test_validate_rejects_unregistered_source_bo():
    _load_all_declarations()
    with pytest.raises(ValueError, match='未登记 POOLS_BY_SOURCE_BO'):
        dfs.validate_pool_registry([('mystery_line', dfs.POOL_BILLING)])


def test_validate_rejects_pool_not_mapped_to_source():
    _load_all_declarations()
    with pytest.raises(ValueError, match='未登记到 source_bo'):
        dfs.validate_pool_registry([('receipt_line', dfs.POOL_BILLING)])
