# -*- coding: utf-8 -*-
"""计价内核边界守卫（FR-003）。

销售/报价已委托 `PricingDeterminationService`；采购 `purchase_pricing_service`
与分包 `subcontract_pricing_service` 暂为 L4 域内策略（TBD-11），本期只冻结
「禁止新增域内折扣/税率/汇率算术」，不迁移算法。

规则（只减不增）：
  1. 采购/分包取价文件内不得出现「数字常量乘法」（如 `amount * 0.13`）；
  2. 不得对 `rate` / `tax_rate` / `exchange_rate` 做乘法
     （`rate / rate_qty` 这类单价换算允许）；
  3. 销售/报价保持委托内核，不得回退为本地算术。
"""
import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SERVICES = Path(__file__).resolve().parents[1] / 'services'

#: 存量冻结（只减不增）：文件 -> 允许的算术命中数
_BASELINE = {
    'purchase_pricing_service.py': 0,
    'subcontract_pricing_service.py': 0,
}

_RATE_NAMES = {'rate', 'tax_rate', 'exchange_rate', 'discount_rate'}


def _operand_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ''


def _mult_hits(tree):
    """返回 [(行号, 原因)]：命中的域内算术位置。"""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Mult):
            continue
        for operand in (node.left, node.right):
            if _operand_name(operand) in _RATE_NAMES:
                hits.append((node.lineno, 'rate 乘法'))
                break
            if (isinstance(operand, ast.Constant)
                    and isinstance(operand.value, (int, float))
                    and not isinstance(operand.value, bool)):
                hits.append((node.lineno, '数字常量乘法'))
                break
    return hits


def _scan(filename):
    path = _SERVICES / filename
    return _mult_hits(ast.parse(path.read_text(encoding='utf-8')))


def test_no_new_domain_pricing_arithmetic():
    grown = {}
    for filename, allowed in _BASELINE.items():
        hits = _scan(filename)
        if len(hits) > allowed:
            grown[filename] = hits
    assert not grown, (
        '采购/分包取价不得新增域内算术（TBD-11 前只冻结）；'
        '应复用 PricingDeterminationService / rate_record_match：{0}'.format(grown))


def test_sales_pricing_delegates_to_kernel():
    order = (_SERVICES / 'sales_order_pricing_service.py').read_text(
        encoding='utf-8')
    assert 'PricingDeterminationService' in order, (
        'sales_order_pricing_service 必须委托 PricingDeterminationService')
    quotation = (_SERVICES / 'sales_quotation_pricing_service.py').read_text(
        encoding='utf-8')
    assert 'SalesOrderPricingService' in quotation, (
        'sales_quotation_pricing_service 必须继承销售订单取价（共用内核）')


def test_guard_self_test():
    assert _mult_hits(ast.parse('total = amount * 0.13'))
    assert _mult_hits(ast.parse('gross = net * tax_rate'))
    assert not _mult_hits(ast.parse('unit = rate / rate_qty'))
    assert not _mult_hits(ast.parse('qty = 1 + 2'))