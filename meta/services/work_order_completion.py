# -*- coding: utf-8 -*-
"""生产工单「完工口径 + 发运闸口策略」单一事实源（P2-g）。

依据: docs/superpowers/specs/2026-10-29-so-wave3/spec.md §10 P2-d / P2-g

本模块是以下三处唯一的口径 / 策略 / 事件名来源：
  · produce 闸口 —— `fulfillment_action_registrations.work_order_produce_handler`
  · 关单门禁   —— `work_order_closure_service._completion_short`
  · 完工-发运影子 / 三方对账 —— `fulfillment_completion_shadow_service`

口径:
  · 完工入库量 = 以该工单为来源（`source_doc_type='work_order'`）、已过账
    （`status='posted'`）的收货单（`doc_type='purchase_delivery'`）行
    `posted_qty` 净额之和；已过账即已扣拒收，取消 / 红冲单不计入。
  · 计划数量 = `work_orders.planned_qty`（work_orders 无 qty 列）。
  · 闸口等级 / 原因码 / 事件名只在 `GATE_REASONS` / `NOT_READY_EVENT` 声明一次，
    调用方不得自行硬编码（新增原因只改本表）。

分层: L2 services；只读 SQL，不建任务 / 不发事件（发事件由 produce handler 负责）。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Iterable, List, Optional

from meta.core.tenant_sql_guard import tenant_condition
from meta.core.work_order_status import (
    WORK_ORDER_STATUS_CANCELLED,
    WORK_ORDER_STATUS_CLOSED,
    WORK_ORDER_STATUS_RESOLVED,
)

logger = logging.getLogger(__name__)

GATE_PASS = 'pass'
GATE_WARN = 'warn'
GATE_BLOCK = 'block'

#: produce 未就绪事件（warn / block 均写；等级由回执 `gate` 字段区分）
NOT_READY_EVENT = 'wo.not_ready_to_ship'

#: 系统视为「已完工」的工单状态（技术完成 / 关单）
COMPLETION_STATUSES = (WORK_ORDER_STATUS_RESOLVED, WORK_ORDER_STATUS_CLOSED)

#: 新建工单放行原因码（非闸口判定结果，仅用于回执可读性）
REASON_CODE_CREATED = 'wo_created'

#: 闸口策略表：原因码 → (等级, 人类可读消息)
GATE_REASONS = {
    REASON_CODE_CREATED: (GATE_WARN, '生产工单已按需求来源新建'),
    'wo_cancelled': (GATE_BLOCK, '工单已取消'),
    'wo_not_resolved': (GATE_WARN, '工单尚未完工'),
    'material_open': (GATE_WARN, '组件领料未退清'),
    'receipt_short': (GATE_BLOCK, '完工入库量不足'),
}

EPS = 1e-6

_COMPLETION_SQL = (
    'SELECT d.source_doc_id AS work_order_id, '
    'COALESCE(SUM(COALESCE(l.posted_qty, 0)), 0) AS qty '
    'FROM deliveries d JOIN delivery_lines l ON l.delivery_id = d.id '
    "WHERE d.doc_type = 'purchase_delivery' "
    "AND d.source_doc_type = 'work_order' "
    "AND d.status = 'posted' "
    "AND (d.cancelled_at IS NULL OR d.cancelled_at = '') "
    "AND (d.reversed_at IS NULL OR d.reversed_at = '') "
    "AND (l.status IS NULL OR l.status <> 'cancelled') "
    'AND d.source_doc_id IN (%s)'
    '%s'
    ' GROUP BY d.source_doc_id')


def _placeholders(count: int) -> str:
    return ','.join('?' for _ in range(count))


def _ids(work_order_ids: Iterable[Any]) -> List[int]:
    values = []
    for value in work_order_ids or ():
        if value in (None, ''):
            continue
        values.append(int(value))
    return values


def completion_by_work_order(
        ds: Any, work_order_ids: Iterable[Any], *,
        scope_tenant: bool = False) -> Dict[int, float]:
    """批量完工入库量（工单 id → 数量）；查询失败降级为 `{}` 并留痕。

    `scope_tenant=True` 时对 deliveries / delivery_lines 追加租户条件
    （作业 / 对账全量扫描用；单工单闸口不需要）。
    """
    ids = _ids(work_order_ids)
    if not ids:
        return {}
    extra = ''
    params: List[Any] = list(ids)
    if scope_tenant:
        cond_d, params_d = tenant_condition(
            'deliveries', ds, column_prefix='d.')
        cond_l, params_l = tenant_condition(
            'delivery_lines', ds, column_prefix='l.')
        if cond_d:
            extra += ' AND ' + cond_d
            params.extend(params_d)
        if cond_l:
            extra += ' AND ' + cond_l
            params.extend(params_l)
    sql = _COMPLETION_SQL % (_placeholders(len(ids)), extra)
    try:
        rows = ds.query(sql, params)
    except Exception as error:  # noqa: BLE001 - 旧库 / 精简测试库缺表
        logger.warning('[work_order_completion] 完工入库量查询降级为空: %s',
                       error)
        return {}
    return {int(row['work_order_id']): float(row['qty'] or 0) for row in rows}


def completion_qty(ds: Any, work_order_id: Any) -> Optional[float]:
    """单工单完工入库量；缺表 / 查询失败返回 None（调用方应跳过校验）。"""
    if work_order_id in (None, ''):
        return None
    try:
        rows = ds.query(
            _COMPLETION_SQL % (_placeholders(1), ''), [work_order_id])
    except Exception as error:  # noqa: BLE001 - 旧库缺表时降级
        logger.debug('[work_order_completion] 完工入库量查询跳过: %s', error)
        return None
    return float(rows[0]['qty'] or 0) if rows else 0.0


def planned_qty(ds: Any, work_order_id: Any) -> Optional[float]:
    """工单计划数量；缺工单 / 查询失败返回 None。"""
    try:
        rows = ds.query(
            'SELECT COALESCE(planned_qty, 0) AS qty FROM work_orders '
            'WHERE id = ?', [work_order_id])
    except Exception as error:  # noqa: BLE001
        logger.debug('[work_order_completion] 计划数量查询跳过: %s', error)
        return None
    return float(rows[0]['qty'] or 0) if rows else None


def completion_summary(ds: Any, work_order_id: Any) -> Dict[str, Any]:
    """完工汇总：计划 / 已入库 / 缺口；缺表时 completed_qty=None。"""
    planned = planned_qty(ds, work_order_id)
    completed = completion_qty(ds, work_order_id)
    short = None
    if planned is not None and completed is not None:
        short = round(max(planned - completed, 0.0), 6)
    return {'planned_qty': planned, 'completed_qty': completed,
            'short_qty': short}


def _open_component_count(ds: Any, work_order_id: Any) -> int:
    try:
        rows = ds.query(
            'SELECT COUNT(*) AS cnt FROM work_order_components '
            'WHERE work_order_id = ? '
            'AND COALESCE(qty_issued, 0) > COALESCE(qty_returned, 0)',
            [work_order_id])
    except Exception as error:  # noqa: BLE001 - 表未就绪 / 测试替身
        # 闸口假通过不可接受：降级必须留痕
        logger.warning('[work_order_completion] 组件未清数量查询降级为 0: %s',
                       error)
        return 0
    return int((rows[0] or {}).get('cnt') or 0) if rows else 0


def gate_reasons(ds: Any, work_order_id: Any,
                 status: Any) -> List[str]:
    """按策略表求原因码（顺序稳定：取消 → 未完工 → 领料未清 → 入库不足）。"""
    status = str(status or '')
    if status == WORK_ORDER_STATUS_CANCELLED:
        return ['wo_cancelled']

    reasons: List[str] = []
    if status not in COMPLETION_STATUSES:
        reasons.append('wo_not_resolved')
    if _open_component_count(ds, work_order_id):
        reasons.append('material_open')

    summary = completion_summary(ds, work_order_id)
    planned = summary['planned_qty']
    completed = summary['completed_qty']
    if planned and completed is not None and completed + EPS < planned:
        reasons.append('receipt_short')
    return reasons


def gate_level(reasons: Iterable[str]) -> str:
    levels = {GATE_REASONS[code][0] for code in reasons if code in GATE_REASONS}
    if GATE_BLOCK in levels:
        return GATE_BLOCK
    if levels:
        return GATE_WARN
    return GATE_PASS


def gate_decision(ds: Any, work_order_id: Any, status: Any) -> Dict[str, Any]:
    """发运闸口决策：`{gate, reasons, messages}`；block 阻断，warn 放行但暴露。"""
    reasons = gate_reasons(ds, work_order_id, status)
    return {
        'gate': gate_level(reasons),
        'reasons': reasons,
        'messages': [GATE_REASONS[code][1] for code in reasons
                     if code in GATE_REASONS],
    }