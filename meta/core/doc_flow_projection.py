# -*- coding: utf-8 -*-
"""[S9 T1] DocFlow 只读投影：trace / edges 展示派生字段的单一实现。

约束（spec-doc-flow-reversal-return §12.2 / §12.7）：
- 纯函数、无状态、无缓存、不写库；边仍是唯一事实源，本模块只做响应投影；
- 数值符号/流向来自声明式元数据（``doc_flow_metrics.yaml``），禁止复制公式；
- 聚合分组用 ``reverses_edge_id`` 图关系上溯根原边（禁止字符串 split('#')
  拆结构化身份），legacy 后缀归并仅委托 ``doc_flow_legacy_adapter``；
- 列清单由 ``doc_flow_schema._build_edge_meta()`` 派生，不维护第二份列清单。
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from meta.core import doc_flow_legacy_adapter as legacy_adapter
from meta.core.doc_flow_metrics import (
    load_metric_config, signed_edge_qty,
)
from meta.core.doc_flow_schema import _build_edge_meta

# [Q-T3 companion] edges expand 单次返回上限与 trace 对齐，防止巨型对象拖垮响应
MAX_TRACE_EDGES = 1000

TRACE_SCHEMA_VERSION = "doc-flow-trace-v2"
_FACTS_LIMIT = 50
_BIZ_REFS_LIMIT = 50
_REVERSES_LIMIT = 50
_MAX_CHAIN_DEPTH = 8
_QTY_EPSILON = 1e-9
_EXCLUDED_COLUMNS = frozenset({"tenant_id"})


@lru_cache(maxsize=1)
def _schema_columns() -> Tuple[str, ...]:
    meta = _build_edge_meta()
    return tuple(f.db_column or f.id for f in meta.fields)


def edge_columns() -> Tuple[str, ...]:
    """边表只读投影列（由 schema 元数据派生，排除 tenant_id 等敏感列）。"""
    return tuple(c for c in _schema_columns() if c not in _EXCLUDED_COLUMNS)


def edge_select_sql() -> str:
    return ", ".join(edge_columns())


def row_to_edge(row: Any) -> Dict[str, Any]:
    return dict(zip(edge_columns(), row))


def config_context(config: Any = None) -> Dict[str, Any]:
    cfg = config if config is not None else load_metric_config()
    direction_map = dict(cfg.get("flow_direction_by_edge_kind") or {})
    sign_rules = dict(cfg.get("sign_by_edge_kind") or {})
    return {
        "config": cfg,
        "direction_map": direction_map,
        "sign_rules": sign_rules,
        "quantity_signs": list(cfg.get("quantity_signs") or []),
    }


def trace_legend(context: Dict[str, Any]) -> Dict[str, Any]:
    """只读图例：全部来自声明式元数据 owner，不在投影层写 literal 枚举。"""
    direction_map = context.get("direction_map") or {}
    return {
        "edge_kinds": list(direction_map.keys()),
        "quantity_signs": list(context.get("quantity_signs") or []),
        "flow_directions": dict(direction_map),
    }


def project_edge(row: Dict[str, Any], *,
                 context: Optional[Dict[str, Any]] = None,
                 config: Any = None) -> Dict[str, Any]:
    """单边响应投影：additive 输出 signed_qty/flow_direction/legacy/unknown_kind。"""
    ctx = context if context is not None else config_context(config)
    data = dict(row or {})
    edge_kind = str(data.get("edge_kind") or "normal").strip() or "normal"
    quantity_sign = str(data.get("quantity_sign") or "normal").strip() or "normal"
    quantity = data.get("quantity")
    signed = signed_edge_qty(
        edge_kind, quantity_sign, quantity,
        sign_rules=ctx.get("sign_rules"))
    classification = legacy_adapter.classify_edge(data)
    known_kind = edge_kind in (ctx.get("sign_rules") or {})
    known_sign = quantity_sign in (ctx.get("quantity_signs") or []) \
        if ctx.get("quantity_signs") else True
    data["signed_qty"] = round(float(signed), 9)
    data["flow_direction"] = (ctx.get("direction_map") or {}).get(
        edge_kind, "forward")
    data["legacy"] = bool(classification.get("legacy"))
    data["unknown_kind"] = not (known_kind and known_sign)
    return data


def _num(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _resolve_display_identity(row: Dict[str, Any],
                              rows_by_id: Dict[str, Dict[str, Any]]
                              ) -> Dict[str, Any]:
    """展示分组身份：图关系上溯根原边，禁止解析结构化 rule_id 字符串。"""
    raw_rule_id = str(row.get("rule_id") or "")
    legacy_check = legacy_adapter.classify_edge(row)
    if legacy_check.get("legacy"):
        base = legacy_adapter.legacy_rule_base(raw_rule_id)
        return {
            "display_rule_id": base,
            "originating_rule_id": base,
            "originating_edge_id": "",
            "orphan_compensation": False,
        }

    current = row
    seen = {str(row.get("id") or "")}
    depth = 0
    orphan = False
    while True:
        reverse_id = str(current.get("reverses_edge_id") or "").strip()
        if not reverse_id:
            break
        if reverse_id in seen or depth >= _MAX_CHAIN_DEPTH:
            orphan = True
            break
        parent = rows_by_id.get(reverse_id)
        if parent is None:
            orphan = True
            break
        seen.add(reverse_id)
        current = parent
        depth += 1
    if orphan:
        return {
            "display_rule_id": raw_rule_id,
            "originating_rule_id": raw_rule_id,
            "originating_edge_id": str(row.get("id") or ""),
            "orphan_compensation": True,
        }
    root_rule = str(current.get("rule_id") or "")
    return {
        "display_rule_id": root_rule,
        "originating_rule_id": root_rule,
        "originating_edge_id": str(current.get("id") or ""),
        "orphan_compensation": False,
    }


def aggregate_trace_edges(rows: List[Dict[str, Any]], peer_prefix: str, *,
                          rows_by_id: Optional[Dict[str, Dict[str, Any]]] = None,
                          context: Optional[Dict[str, Any]] = None
                          ) -> Dict[str, Any]:
    """trace 聚合：按 (peer, display_rule_id, pool)，净额按统一符号公式。"""
    ctx = context if context is not None else config_context()
    id_map = dict(rows_by_id or {})
    for row in rows:
        edge_id = str(row.get("id") or "")
        if edge_id:
            id_map.setdefault(edge_id, row)

    buckets: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    order: List[Tuple[Any, ...]] = []
    for row in rows:
        identity = _resolve_display_identity(row, id_map)
        display_rule_id = identity["display_rule_id"]
        pool = str(row.get("pool") or "default")
        key = (
            row.get("{0}_bo".format(peer_prefix)),
            str(row.get("{0}_id".format(peer_prefix))),
            row.get("{0}_item".format(peer_prefix)) or "",
            display_rule_id,
            pool,
        )
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "peer_bo": key[0], "peer_id": key[1], "peer_item": key[2],
                "rule_id": display_rule_id,
                "display_rule_id": display_rule_id,
                "originating_rule_id": identity["originating_rule_id"],
                "originating_edge_id": identity["originating_edge_id"],
                "orphan_compensation": False,
                "raw_rule_ids": [],
                "pool": pool,
                "quantity": 0.0, "unit": "",
                "gross_qty": 0.0, "red_qty": 0.0,
                "counter_qty": 0.0, "reversal_qty": 0.0,
                "edge_kinds": [],
                "biz_refs": [], "reverses_edge_ids": [],
                "facts": [], "facts_truncated": False,
                "edge_ids": [], "edge_count": 0, "raw_count": 0,
                "first_derived_at": None, "last_derived_at": None,
                "legacy": False, "has_retired": False,
            }
            buckets[key] = bucket
            order.append(key)

        projected = project_edge(row, context=ctx)
        projected_id = str(row.get("id") or "")
        raw_rule_id = str(row.get("rule_id") or "")
        if raw_rule_id and raw_rule_id not in bucket["raw_rule_ids"]:
            bucket["raw_rule_ids"].append(raw_rule_id)
        if identity.get("orphan_compensation"):
            bucket["orphan_compensation"] = True
        if projected.get("legacy"):
            bucket["legacy"] = True
        if row.get("unit") and not bucket["unit"]:
            bucket["unit"] = row["unit"]
        bucket["raw_count"] += 1
        if projected_id:
            bucket["edge_ids"].append(projected_id)

        derived_at = row.get("derived_at")
        if derived_at:
            first = bucket["first_derived_at"]
            last = bucket["last_derived_at"]
            if first is None or str(derived_at) < str(first):
                bucket["first_derived_at"] = derived_at
            if last is None or str(derived_at) > str(last):
                bucket["last_derived_at"] = derived_at

        if len(bucket["facts"]) < _FACTS_LIMIT:
            bucket["facts"].append({
                "edge_id": projected_id,
                "edge_kind": projected.get("edge_kind") or "normal",
                "quantity_sign": projected.get("quantity_sign") or "normal",
                "quantity": _num(row.get("quantity")),
                "signed_qty": projected.get("signed_qty"),
                "flow_direction": projected.get("flow_direction"),
                "reverses_edge_id": str(row.get("reverses_edge_id") or ""),
                "biz_ref_type": str(row.get("biz_ref_type") or ""),
                "biz_ref_id": str(row.get("biz_ref_id") or ""),
                "derived_at": row.get("derived_at"),
                "legacy": bool(projected.get("legacy")),
                "status": row.get("status") or "active",
                "unknown_kind": bool(projected.get("unknown_kind")),
            })
        else:
            bucket["facts_truncated"] = True

        reverse_id = str(row.get("reverses_edge_id") or "").strip()
        if reverse_id:
            if len(bucket["reverses_edge_ids"]) < _REVERSES_LIMIT:
                if reverse_id not in bucket["reverses_edge_ids"]:
                    bucket["reverses_edge_ids"].append(reverse_id)
            else:
                bucket["facts_truncated"] = True

        biz_ref_type = str(row.get("biz_ref_type") or "")
        biz_ref_id = str(row.get("biz_ref_id") or "")
        if biz_ref_type or biz_ref_id:
            ref = {
                "biz_ref_type": biz_ref_type,
                "biz_ref_id": biz_ref_id,
                "edge_kind": projected.get("edge_kind") or "normal",
                "quantity": _num(row.get("quantity")),
                "direction": projected.get("flow_direction"),
            }
            exists = any(
                (item.get("biz_ref_type"), item.get("biz_ref_id"),
                 item.get("edge_kind")) ==
                (ref["biz_ref_type"], ref["biz_ref_id"], ref["edge_kind"])
                for item in bucket["biz_refs"])
            if not exists:
                if len(bucket["biz_refs"]) < _BIZ_REFS_LIMIT:
                    bucket["biz_refs"].append(ref)
                else:
                    bucket["facts_truncated"] = True

        if (row.get("status") or "active") != "active":
            bucket["has_retired"] = True
            continue

        edge_kind = str(row.get("edge_kind") or "normal")
        quantity_sign = str(row.get("quantity_sign") or "normal")
        signed_qty = _num(projected.get("signed_qty"))
        abs_qty = abs(_num(row.get("quantity")))
        bucket["edge_count"] += 1
        bucket["quantity"] += signed_qty
        if edge_kind == "counter":
            bucket["counter_qty"] += abs_qty
        elif edge_kind == "reversal":
            bucket["reversal_qty"] += abs_qty
        elif edge_kind == "red_ink" or quantity_sign == "red":
            bucket["red_qty"] += abs_qty
        elif edge_kind == "normal":
            bucket["gross_qty"] += abs_qty
        elif signed_qty < 0:
            bucket["red_qty"] += abs_qty
        else:
            bucket["gross_qty"] += abs_qty
        if edge_kind not in bucket["edge_kinds"]:
            bucket["edge_kinds"].append(edge_kind)

    items: List[Dict[str, Any]] = []
    for key in order:
        bucket = buckets[key]
        bucket["quantity"] = round(bucket["quantity"], 6)
        for field in ("gross_qty", "red_qty", "counter_qty", "reversal_qty"):
            bucket[field] = round(bucket[field], 6)
        bucket["balanced"] = abs(bucket["quantity"]) < _QTY_EPSILON
        items.append(bucket)
    return {"items": items, "total": len(items)}
