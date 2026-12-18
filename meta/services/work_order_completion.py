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

from meta.core.control_parameter_service import ControlParameterResolver
from meta.core.rule_keys import DIMENSION_FIELDS
from meta.core.tenant_sql_guard import tenant_condition, tenant_scoped_query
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

#: 完工欠产容差（control_parameter_defs；domain='tolerance'、target_bo='work_order'）
TOLERANCE_PERCENT_CODE = 'wo_completion_short_tolerance_percent'
TOLERANCE_QTY_CODE = 'wo_completion_short_tolerance_qty'
TOLERANCE_CODES = (TOLERANCE_PERCENT_CODE, TOLERANCE_QTY_CODE)

#: 同一维度组合同时配 percent 与 qty 时的拒绝码（D15：不隐式覆盖）
TOLERANCE_BASIS_CONFLICT = 'TOLERANCE_BASIS_CONFLICT'


class ToleranceBasisConflictError(ValueError):
    """容差基准冲突：同一维度组合既有百分比又有数量容差，取哪个都是隐式覆盖。"""

    rule = TOLERANCE_BASIS_CONFLICT

    def __init__(self, message: str, *, scope: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.scope = scope or {}

def _tenant_scoped_completion_rows(ds: Any, marks: str, extra: str,
                                   params: Iterable[Any]) -> List[Dict[str, Any]]:
    """完工入库量查询（走租户作用域封装；SQL 模板集中在此函数）。"""
    sql = (
        'SELECT d.source_doc_id AS work_order_id, '
        'COALESCE(SUM(COALESCE(l.posted_qty, 0)), 0) AS qty '
        'FROM deliveries d JOIN delivery_lines l ON l.delivery_id = d.id '
        "WHERE d.doc_type = 'purchase_delivery' "
        "AND d.source_doc_type = 'work_order' "
        "AND d.status = 'posted' "
        "AND (d.cancelled_at IS NULL OR CAST(d.cancelled_at AS TEXT) = '') "
        "AND (d.reversed_at IS NULL OR CAST(d.reversed_at AS TEXT) = '') "
        "AND (l.status IS NULL OR l.status <> 'cancelled') "
        'AND d.source_doc_id IN (%s)'
        '%s'
        ' GROUP BY d.source_doc_id') % (marks, extra)
    return tenant_scoped_query(ds, sql, list(params))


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
    try:
        rows = _tenant_scoped_completion_rows(
            ds, _placeholders(len(ids)), extra, params)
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
        rows = _tenant_scoped_completion_rows(
            ds, _placeholders(1), '', [work_order_id])
    except Exception as error:  # noqa: BLE001 - 旧库缺表时降级
        logger.debug('[work_order_completion] 完工入库量查询跳过: %s', error)
        return None
    return float(rows[0]['qty'] or 0) if rows else 0.0


def planned_qty(ds: Any, work_order_id: Any) -> Optional[float]:
    """工单计划数量；缺工单 / 查询失败返回 None。"""
    try:
        rows = tenant_scoped_query(
            ds,
            'SELECT COALESCE(planned_qty, 0) AS qty FROM work_orders '
            'WHERE id = ?', [work_order_id])
    except Exception as error:  # noqa: BLE001
        logger.debug('[work_order_completion] 计划数量查询跳过: %s', error)
        return None
    return float(rows[0]['qty'] or 0) if rows else None


def _work_order_row(ds: Any, work_order_id: Any) -> Optional[Dict[str, Any]]:
    """工单行（`item_id` / `org_id` / `planned_qty` 供容差取维度）；缺表返回 None。"""
    if work_order_id in (None, ''):
        return None
    try:
        rows = tenant_scoped_query(
            ds, 'SELECT * FROM work_orders WHERE id = ?', [work_order_id])
    except Exception as error:  # noqa: BLE001 - 旧库 / 精简测试库缺表
        logger.debug('[work_order_completion] 工单行查询跳过: %s', error)
        return None
    return rows[0] if rows else None


def _tolerance_dims(work_order: Dict[str, Any]) -> Dict[str, Any]:
    """容差取值的维度（只传工单上真实存在的维度，缺维度行自然不命中）。"""
    return {field: work_order.get(field) for field in DIMENSION_FIELDS
            if work_order.get(field) not in (None, '')}


def _tolerance_candidate(resolver: ControlParameterResolver, code: str,
                         dims: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """单个容差参数的命中候选；未定义 / 未配置 / ≤0 视为未启用。"""
    info = resolver.candidates(code, dims)
    if not info.get('defined'):
        return None
    value = resolver.resolve(code, dims)
    if value in (None, ''):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        logger.warning('[work_order_completion] 容差 %s 取值非数值: %r', code, value)
        return None
    if value <= 0:
        return None
    definition = info.get('definition') or {}
    hit = info.get('hit')
    scope = ({field: hit.get(field) for field in DIMENSION_FIELDS
              if hit.get(field) not in (None, '')} if hit else {})
    basis = str(definition.get('tolerance_basis') or '')
    return {
        'code': code,
        'basis': basis or ('percent' if code == TOLERANCE_PERCENT_CODE
                           else 'absolute'),
        'value': value,
        'scope': scope,
        'rank': (int(hit['specificity_rank'])
                 if hit and hit.get('specificity_rank') is not None else None),
        'hit': bool(hit),
    }


def _specificity(candidate: Dict[str, Any]):
    """排序键：命中行优先 → 维度更多者优先 → specificity_rank 更小者优先。"""
    return (0 if candidate['hit'] else 1, -len(candidate['scope']),
            candidate['rank'] if candidate['rank'] is not None else 100)


def _choose_tolerance(percent: Optional[Dict[str, Any]],
                      absolute: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """percent / absolute 二选一；同维度组合或无法分先后 → TOLERANCE_BASIS_CONFLICT。"""
    if percent and absolute:
        same_scope = sorted(percent['scope'].items()) == sorted(
            absolute['scope'].items())
        if same_scope or _specificity(percent) == _specificity(absolute):
            raise ToleranceBasisConflictError(
                '同一维度组合同时配置了 %s 与 %s（不允许隐式覆盖）'
                % (TOLERANCE_PERCENT_CODE, TOLERANCE_QTY_CODE),
                scope=percent['scope'])
        return percent if _specificity(percent) < _specificity(absolute) else absolute
    return percent or absolute


def completion_tolerance(ds: Any, work_order: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """完工欠产容差**唯一口径**（P1-2 / spec §5）。

    · 取值：`control_parameter_defs` 的两个容差码经 `ControlParameterResolver`
      按维度由具体到宽命中（维度 = 工单 org_id / item_id 等，D15）；
    · 基准：百分比按计划量折算，数量直接作为上限；两者皆空/0 → 零容差；
    · `within` 是「可关」的唯一判定，closure / 预览都必须消费本函数结果，
      不得各自再算（D23 / F12）。
    """
    work_order = work_order or {}
    work_order_id = work_order.get('id')
    planned = work_order.get('planned_qty')
    planned = float(planned) if planned not in (None, '') else planned_qty(
        ds, work_order_id)
    completed = completion_qty(ds, work_order_id)

    short = None
    ratio = None
    if planned is not None and completed is not None:
        short = round(max(planned - completed, 0.0), 6)
        ratio = round(short / planned, 6) if planned else None
    undercompleted = bool(planned and completed is not None and 0 < completed < planned)

    basis = None
    value = None
    scope: Dict[str, Any] = {}
    allowed = 0.0
    table_check = getattr(ds, 'table_exists', None)
    if not callable(table_check) or table_check('control_parameter_defs'):
        resolver = ControlParameterResolver(ds)
        dims = _tolerance_dims(work_order)
        chosen = _choose_tolerance(
            _tolerance_candidate(resolver, TOLERANCE_PERCENT_CODE, dims),
            _tolerance_candidate(resolver, TOLERANCE_QTY_CODE, dims))
        if chosen:
            basis = chosen['basis']
            value = chosen['value']
            scope = chosen['scope']
            if chosen['code'] == TOLERANCE_PERCENT_CODE and planned:
                allowed = planned * value / 100.0
            elif chosen['code'] == TOLERANCE_QTY_CODE:
                allowed = value

    return {
        'basis': basis,
        'tolerance_value': value,
        'scope': scope,
        'allowed_short_qty': round(allowed, 6),
        'planned_qty': planned,
        'completed_qty': completed,
        'short_qty': short,
        'short_ratio': ratio,
        'within': short is None or short <= allowed + EPS,
        'undercompleted': undercompleted,
    }


def completion_summary(ds: Any, work_order_id: Any) -> Dict[str, Any]:
    """完工汇总：计划 / 已入库 / 缺口 + 欠产标志与容差（缺表时 completed_qty=None）。"""
    tolerance = completion_tolerance(
        ds, _work_order_row(ds, work_order_id) or {'id': work_order_id})
    return {'planned_qty': tolerance['planned_qty'],
            'completed_qty': tolerance['completed_qty'],
            'short_qty': tolerance['short_qty'],
            'undercompleted': tolerance['undercompleted'],
            'tolerance': tolerance}


def _open_component_count(ds: Any, work_order_id: Any) -> int:
    try:
        rows = tenant_scoped_query(
            ds,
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


def gate_reasons(ds: Any, work_order_id: Any, status: Any, *,
                 context: str = 'ship',
                 tolerance: Optional[Dict[str, Any]] = None) -> List[str]:
    """按策略表求原因码（顺序稳定：取消 → 未完工 → 领料未清 → 入库不足）。

    `context='close'` 时「入库不足」按容差放行（容差内不产出 `receipt_short`）；
    发运闸口（context='ship'）不看容差，保持 D9「不改变 severity」。
    """
    status = str(status or '')
    if status == WORK_ORDER_STATUS_CANCELLED:
        return ['wo_cancelled']

    reasons: List[str] = []
    if status not in COMPLETION_STATUSES:
        reasons.append('wo_not_resolved')
    if _open_component_count(ds, work_order_id):
        reasons.append('material_open')

    if tolerance is None:
        tolerance = completion_tolerance(
            ds, _work_order_row(ds, work_order_id) or {'id': work_order_id})
    planned = tolerance.get('planned_qty')
    completed = tolerance.get('completed_qty')
    if planned and completed is not None and completed + EPS < planned:
        if not (context == 'close' and tolerance.get('within')):
            reasons.append('receipt_short')
    return reasons


def gate_level(reasons: Iterable[str]) -> str:
    levels = {GATE_REASONS[code][0] for code in reasons if code in GATE_REASONS}
    if GATE_BLOCK in levels:
        return GATE_BLOCK
    if levels:
        return GATE_WARN
    return GATE_PASS


def gate_decision(ds: Any, work_order_id: Any, status: Any, *,
                  context: str = 'ship',
                  work_order: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """闸口决策：`{gate, reasons, messages, tolerance}`；block 阻断，warn 放行但暴露。

    `context='close'` 为关单放行唯一入口（D23）：closure 与预览都调它，
    不得各自判「容差内」。
    """
    row = work_order if work_order is not None else _work_order_row(ds, work_order_id)
    tolerance = completion_tolerance(ds, row or {'id': work_order_id})
    reasons = gate_reasons(ds, work_order_id, status, context=context,
                           tolerance=tolerance)
    return {
        'gate': gate_level(reasons),
        'reasons': reasons,
        'messages': [GATE_REASONS[code][1] for code in reasons
                     if code in GATE_REASONS],
        'tolerance': tolerance,
    }