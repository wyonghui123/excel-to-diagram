# -*- coding: utf-8 -*-
"""交付过账策略（T6 沉淀）：里程碑 → 事务类型 / 方向 / DOC_FLOW 边规则。

三服务（shipment / receipt / transfer_shipment）在过账时统一走本模块选策略，
禁止在各服务内散落 `ISSUE_TO_SHIP` / `RETURN_IN` / `RCV_PO` 等字面量分支。
本模块只做「选择」，实际过账仍由各服务执行（行为不变）。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PostingPlan:
    """一次过账的事实组合。"""
    milestone: str
    txn_type: str
    direction: str
    rule_id: str


# 发货面（shipment）
SHIPMENT_ISSUE = PostingPlan(
    milestone='shipped', txn_type='ISSUE_TO_SHIP', direction='out',
    rule_id='shipment_line_to_issue_txn')
SHIPMENT_RETURN_IN = PostingPlan(
    milestone='arrived', txn_type='RETURN_IN', direction='in',
    rule_id='shipment_line_to_return_in_txn')

# 收货面（receipt）
RECEIPT_INBOUND = PostingPlan(
    milestone='posted', txn_type='RCV_PO', direction='in',
    rule_id='receipt_line_to_inventory_txn')
RECEIPT_RETURN_OUT = PostingPlan(
    milestone='posted', txn_type='RETURN_TO_VENDOR', direction='out',
    rule_id='receipt_line_to_return_out_txn')


def shipment_plan(*, is_return: bool) -> PostingPlan:
    """正向销售交货 = 发运出库；退货交货 = 退货入库。"""
    return SHIPMENT_RETURN_IN if is_return else SHIPMENT_ISSUE


def receipt_plan(*, is_return: bool) -> PostingPlan:
    """标准收货 = 入库；采购退货 = 退回供应商（出库）。"""
    return RECEIPT_RETURN_OUT if is_return else RECEIPT_INBOUND


def milestone_for(plan: PostingPlan, applied: bool) -> str:
    """过账成功才推进计划里程碑；降级（开关关闭）返回空串。"""
    return plan.milestone if applied else ''
