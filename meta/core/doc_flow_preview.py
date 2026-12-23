# -*- coding: utf-8 -*-
"""[S9-1] DocFlow 逆向/退货只读预检（零写入）。

约束（对齐 spec-doc-flow-reversal-return §5.2 / §5.6 / AC-RR-11）：
- 仅 SELECT 边表，不写目标/边、不取号、不写审计；
- 数量口径全部复用 ``meta.core.doc_flow_metrics``，不复制公式；
- 目标能力/流向由 ``edge_kind`` 派生（配置元数据 ``flow_direction_by_edge_kind``），
  既有规则 ``direction``（push/pull）不参与逆向流向。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from meta.core.coercion import now_iso
from meta.core.doc_flow_metrics import (
    DocFlowMetricsError, load_metric_config, query_metrics,
)
from meta.core.doc_flow_schema import DOC_FLOW_EDGE_TABLE

_QTY_EPSILON = 1e-9

#: 档位 → (tier, edge_kind)；取消/全额冲销=A，部分冲销=B，红字调整=C
_TIER_KINDS: Dict[str, Tuple[str, str]] = {
    "a": ("A", "reversal"),
    "cancel": ("A", "reversal"),
    "full": ("A", "reversal"),
    "full_reversal": ("A", "reversal"),
    "reversal": ("A", "reversal"),
    "b": ("B", "counter"),
    "counter": ("B", "counter"),
    "partial": ("B", "counter"),
    "c": ("C", "red_ink"),
    "red": ("C", "red_ink"),
    "red_ink": ("C", "red_ink"),
}

_EDGE_PREVIEW_COLUMNS = (
    "id", "source_bo", "source_id", "source_item",
    "target_bo", "target_id", "target_item",
    "quantity", "quantity_sign", "status", "rule_id", "pool", "tenant_id",
    "edge_kind", "reverses_edge_id", "biz_ref_type", "biz_ref_id",
)


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _round(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), 9)


def _parse_quantity(payload: Dict[str, Any]) -> float:
    raw = payload.get("quantity")
    try:
        qty = float(raw)
    except (TypeError, ValueError):
        raise DocFlowMetricsError(
            "DOC_FLOW_QTY_INVALID", "quantity 必须是大于 0 的有限数", 400)
    if not math.isfinite(qty) or qty <= 0:
        raise DocFlowMetricsError(
            "DOC_FLOW_QTY_INVALID", "quantity 必须是大于 0 的有限数", 400)
    return qty


def _edge_row_to_dict(row: Tuple) -> Dict[str, Any]:
    return dict(zip(_EDGE_PREVIEW_COLUMNS, row))


def _read_edge(app_ds: Any, edge_id: str, tenant_id: Optional[int] = None
               ) -> Optional[Dict[str, Any]]:
    sql = "SELECT {0} FROM {1} WHERE id=?".format(
        ", ".join(_EDGE_PREVIEW_COLUMNS), DOC_FLOW_EDGE_TABLE)
    params: List[Any] = [str(edge_id)]
    if tenant_id is not None:
        sql += " AND tenant_id=?"
        params.append(int(tenant_id))
    rows = app_ds.execute(sql, tuple(params)).fetchall()
    if not rows:
        return None
    return _edge_row_to_dict(rows[0])


def _candidate_edges(app_ds: Any, tenant_id: int, subject: Dict[str, Any]
                     ) -> List[Dict[str, Any]]:
    rows = app_ds.execute(
        "SELECT {0} FROM {1} WHERE tenant_id=? AND source_bo=? AND source_id=?"
        " AND COALESCE(source_item,'')=? AND pool=?"
        " AND status='active' AND COALESCE(edge_kind,'normal')='normal'"
        " ORDER BY id".format(
            ", ".join(_EDGE_PREVIEW_COLUMNS), DOC_FLOW_EDGE_TABLE),
        (tenant_id, subject["bo"], str(subject["id"]),
         subject.get("item") or "", subject["pool"]),
    ).fetchall()
    return [_edge_row_to_dict(row) for row in rows]


def _downstream_blockers(app_ds: Any, edge: Dict[str, Any],
                         tenant_id: int) -> List[Dict[str, Any]]:
    target_bo = str(edge.get("target_bo") or "")
    target_id = str(edge.get("target_id") or "")
    if not target_bo or not target_id:
        return []
    rows = app_ds.execute(
        "SELECT id, source_bo, source_id, source_item, target_bo, target_id,"
        " quantity, rule_id FROM {0}"
        " WHERE tenant_id=? AND source_bo=? AND source_id=?"
        " AND COALESCE(source_item,'')=? AND status='active'"
        " AND COALESCE(edge_kind,'normal')='normal'"
        " AND id<>? ORDER BY id LIMIT 50".format(DOC_FLOW_EDGE_TABLE),
        (tenant_id, target_bo, target_id,
         str(edge.get("target_item") or ""), str(edge.get("id") or "")),
    ).fetchall()
    keys = ("edge_id", "source_bo", "source_id", "source_item",
            "target_bo", "target_id", "quantity", "rule_id")
    out = []
    for row in rows:
        item = dict(zip(keys, row))
        item["quantity"] = _num(item["quantity"])
        out.append(item)
    return out


def _subject_of_edge(edge: Dict[str, Any]) -> Dict[str, Any]:
    subject = {
        "bo": edge["source_bo"],
        "id": str(edge["source_id"]),
        "item": str(edge.get("source_item") or ""),
        "pool": str(edge.get("pool") or "default"),
    }
    return subject


def reversal_preview(app_ds: Any, payload: Dict[str, Any], *,
                     config: Any = None) -> Dict[str, Any]:
    """逆向预检（A/B/C 档）：返回可冲量/拟写边/池前后/下游阻断，零写入。"""
    payload = payload or {}
    cfg = load_metric_config(config)
    direction_map = cfg["flow_direction_by_edge_kind"]
    tier_raw = str(payload.get("tier") or "").strip().lower()
    if not tier_raw:
        tier_raw = "c" if str(payload.get("edge_kind") or "") == "red_ink" \
            else str(payload.get("edge_kind") or "reversal").strip().lower()
    if tier_raw not in _TIER_KINDS:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID",
            "tier 非法: %r（允许 A/B/C 或 cancel/counter/red_ink）" %
            payload.get("tier"), 400)
    tier, edge_kind = _TIER_KINDS[tier_raw]
    flow_direction = direction_map.get(edge_kind, "reverse")
    quantity = _parse_quantity(payload)
    raw_tenant = payload.get("tenant_id")
    tenant_id = int(raw_tenant) if raw_tenant not in (None, "") else 1

    original_edge_id = str(payload.get("original_edge_id") or "").strip()
    edge: Optional[Dict[str, Any]] = None
    if original_edge_id:
        edge = _read_edge(app_ds, original_edge_id, tenant_id)
        if edge is None:
            raise DocFlowMetricsError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "原边不存在或跨租户不可见: %s" % original_edge_id, 404,
                details={"candidate_edges": []})
        tenant_id = int(edge["tenant_id"])
    else:
        raw_subject = payload.get("subject")
        if not isinstance(raw_subject, dict):
            raise DocFlowMetricsError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "缺少 original_edge_id 或 subject（无法定位原边）", 400,
                details={"candidate_edges": []})
        subject = {
            "bo": str(raw_subject.get("bo") or "").strip(),
            "id": str(raw_subject.get("id") or "").strip(),
            "item": str(raw_subject.get("item") or ""),
            "pool": str(raw_subject.get("pool") or "default"),
        }
        if not subject["bo"] or not subject["id"]:
            raise DocFlowMetricsError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "subject 缺少 bo/id", 400, details={"candidate_edges": []})
        candidates = _candidate_edges(app_ds, tenant_id, subject)
        if len(candidates) != 1:
            raise DocFlowMetricsError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "无法唯一解析原边（候选 %d 条）；请显式传 original_edge_id" %
                len(candidates), 409,
                details={"candidate_edges": [c["id"] for c in candidates]})
        edge = candidates[0]

    original_kind = str(edge.get("edge_kind") or "normal")
    if original_kind not in cfg["sign_by_edge_kind"]:
        raise DocFlowMetricsError(
            "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE",
            "非数量事实边不支持调整: edge_kind=%s" % original_kind, 409,
            details={"original_edge_id": edge["id"],
                     "edge_kind": original_kind})

    base_qty = payload.get("base_qty")
    if base_qty in (None, ""):
        base_qty = _num(edge["quantity"])
    else:
        try:
            base_qty = float(base_qty)
        except (TypeError, ValueError):
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_INVALID", "base_qty 必须是数值", 400)

    subject = _subject_of_edge(edge)
    metric_subject = dict(subject, base_qty=base_qty)
    reversible_env = query_metrics(app_ds, {
        "tenant_id": tenant_id,
        "metric": "reversible",
        "subject": metric_subject,
    }, config=cfg)
    consumed_env = query_metrics(app_ds, {
        "tenant_id": tenant_id,
        "metric": "consumed",
        "subject": metric_subject,
    }, config=cfg)

    reversible_qty = reversible_env.get("remaining")
    pool_before = consumed_env.get("used")
    pool_after = pool_before
    if pool_before is not None and edge_kind in ("reversal", "red_ink"):
        pool_after = _num(pool_before) - quantity

    blockers = _downstream_blockers(app_ds, edge, tenant_id)
    warnings: List[str] = []
    edge_active = str(edge.get("status") or "") == "active"
    original_sign = str(edge.get("quantity_sign") or "normal")
    # red_ink/counter 只可挂正向原边；reversal 可补偿红字原边（按反号追加）
    requires_normal_orig = edge_kind in ("red_ink", "counter")
    sign_ok = (not requires_normal_orig) or original_sign == "normal"
    forced = payload.get("force") is True
    if not edge_active:
        warnings.append("edge_not_active")
    if requires_normal_orig and not sign_ok:
        warnings.append("edge_not_normal")
    if reversible_qty is None:
        warnings.append("basis_unresolved")
    elif quantity > _num(reversible_qty) + _QTY_EPSILON:
        warnings.append("over_qty")
    if blockers:
        warnings.append("downstream_blocked")
    allowed = (edge_active and sign_ok and reversible_qty is not None
               and quantity <= _num(reversible_qty) + _QTY_EPSILON
               and (not blockers or forced))
    if edge_kind == "red_ink":
        planned_sign = "red"
    elif edge_kind == "reversal":
        planned_sign = "normal" if original_sign == "red" else "red"
    else:
        planned_sign = "normal"
    planned_edge = {
        "edge_kind": edge_kind,
        "flow_direction": flow_direction,
        "quantity_sign": planned_sign,
        "quantity": _round(quantity),
        "reverses_edge_id": edge["id"],
        "source_bo": edge["source_bo"],
        "source_id": str(edge["source_id"]),
        "source_item": str(edge.get("source_item") or ""),
        "pool": edge.get("pool") or "default",
        "target_bo": edge["target_bo"],
        "target_id": str(edge["target_id"]),
    }
    status = "allowed" if allowed else (
        "basis_unresolved" if reversible_qty is None else "blocked")
    return {
        "simulated": True,
        "writes": 0,
        "tier": tier,
        "edge_kind": edge_kind,
        "flow_direction": flow_direction,
        "original_edge_id": edge["id"],
        "original_edge": {
            "id": edge["id"],
            "source_bo": edge["source_bo"],
            "source_id": str(edge["source_id"]),
            "source_item": str(edge.get("source_item") or ""),
            "target_bo": edge["target_bo"],
            "target_id": str(edge["target_id"]),
            "quantity": _num(edge["quantity"]),
            "quantity_sign": original_sign,
            "status": edge.get("status"),
            "pool": edge.get("pool") or "default",
            "rule_id": edge.get("rule_id"),
            "edge_kind": original_kind,
            "flow_direction": direction_map.get(original_kind, "forward"),
            "reverses_edge_id": str(edge.get("reverses_edge_id") or ""),
            "biz_ref_type": str(edge.get("biz_ref_type") or ""),
            "biz_ref_id": str(edge.get("biz_ref_id") or ""),
        },
        "subject": subject,
        "base_qty": _round(base_qty),
        "quantity": _round(quantity),
        "reversible_qty": _round(reversible_qty),
        "used": reversible_env.get("used"),
        "remaining": reversible_env.get("remaining"),
        "allowed": allowed,
        "blocked": bool(blockers),
        "downstream_blockers": blockers,
        "pool_before": _round(pool_before),
        "pool_after": _round(pool_after),
        "breakdowns": reversible_env.get("breakdowns") or [],
        "excluded": reversible_env.get("excluded") or {},
        "planned_edge": planned_edge,
        "warnings": warnings,
        "status": status,
        "as_of": now_iso(),
    }


def returnable_preview(app_ds: Any, payload: Dict[str, Any], *,
                       config: Any = None) -> Dict[str, Any]:
    """退货正向可退量预检：原单引用/基准不可解析时 fail-closed 返回 warning。"""
    payload = payload or {}
    cfg = load_metric_config(config)
    quantity = _parse_quantity(payload)
    raw_subject = payload.get("subject")
    if not isinstance(raw_subject, dict):
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "缺少 subject 对象", 400)
    bo = str(raw_subject.get("bo") or "").strip()
    rid = str(raw_subject.get("id") or "").strip()
    if not bo or not rid:
        raise DocFlowMetricsError(
            "DOC_FLOW_METRIC_INVALID", "subject 缺少 bo/id", 400)
    pool = raw_subject.get("pool")
    subject = {
        "bo": bo, "id": rid,
        "item": str(raw_subject.get("item") or ""),
    }
    if pool not in (None, ""):
        subject["pool"] = str(pool)
    raw_tenant = payload.get("tenant_id")
    tenant_id = int(raw_tenant) if raw_tenant not in (None, "") else 1
    base_qty = payload.get("base_qty")
    if base_qty in (None, ""):
        base_qty = raw_subject.get("base_qty")
    base_missing = base_qty in (None, "")
    if not base_missing:
        try:
            base_qty = float(base_qty)
        except (TypeError, ValueError):
            raise DocFlowMetricsError(
                "DOC_FLOW_METRIC_INVALID", "base_qty 必须是数值", 400)
        subject["base_qty"] = base_qty

    env_payload = {
        "tenant_id": tenant_id,
        "metric": "returnable",
        "subject": subject,
    }
    envelope = query_metrics(app_ds, env_payload, config=cfg)
    resolved = envelope.get("status") == "resolved"
    returnable_qty = envelope.get("remaining") if resolved else None
    warnings = list(envelope.get("warnings") or [])
    if base_missing and "base_qty_missing" not in warnings:
        warnings.append("base_qty_missing")
    if returnable_qty is None:
        warnings.append("basis_unresolved")
    elif quantity > _num(returnable_qty) + _QTY_EPSILON:
        warnings.append("over_return")
    deduped: List[str] = []
    for warning in warnings:
        if warning not in deduped:
            deduped.append(warning)
    allowed = returnable_qty is not None and \
        quantity <= _num(returnable_qty) + _QTY_EPSILON
    status = ("allowed" if allowed else
              ("basis_unresolved" if returnable_qty is None else "blocked"))
    return {
        "simulated": True,
        "writes": 0,
        "subject": subject,
        "quantity": _round(quantity),
        "base_qty": _round(None if base_qty in (None, "") else base_qty),
        "returnable_qty": _round(returnable_qty),
        "used": envelope.get("used"),
        "remaining": envelope.get("remaining"),
        "allowed": allowed,
        "breakdowns": envelope.get("breakdowns") or [],
        "excluded": envelope.get("excluded") or {},
        "warnings": deduped,
        "status": status,
        "reason": envelope.get("reason") or "",
        "as_of": now_iso(),
    }
