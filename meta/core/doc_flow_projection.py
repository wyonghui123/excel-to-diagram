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
        "quantity_edge_kinds": sorted(str(k) for k in sign_rules),
        "non_quantity_edge_kinds": list(cfg.get("non_quantity_edge_kinds") or []),
        "external_flow_direction": "external",
        "unknown_flow_direction": "unknown",
        "quantity_signs": list(cfg.get("quantity_signs") or []),
    }


def trace_legend(context: Dict[str, Any]) -> Dict[str, Any]:
    """只读图例：全部来自声明式元数据 owner，不在投影层写 literal 枚举。"""
    direction_map = context.get("direction_map") or {}
    return {
        "edge_kinds": list(direction_map.keys()),
        "quantity_edge_kinds": list(context.get("quantity_edge_kinds") or []),
        "non_quantity_edge_kinds": list(context.get("non_quantity_edge_kinds") or []),
        "external_flow_direction": context.get("external_flow_direction") or "external",
        "unknown_flow_direction": context.get("unknown_flow_direction") or "unknown",
        "quantity_signs": list(context.get("quantity_signs") or []),
        "flow_directions": dict(direction_map),
    }


def project_edge(row: Dict[str, Any], *,
                 context: Optional[Dict[str, Any]] = None,
                 config: Any = None) -> Dict[str, Any]:
    """单边响应投影：additive 输出 signed_qty/flow_direction/quantity_fact/external。

    fail-closed：非数量事实边（``non_quantity_edge_kinds``）与未声明 edge_kind
    一律 ``quantity_fact=false`` / ``signed_qty=null``，不按正数计入任何数量口径。
    """
    ctx = context if context is not None else config_context(config)
    data = dict(row or {})
    edge_kind = str(data.get("edge_kind") or "normal").strip() or "normal"
    quantity_sign = str(data.get("quantity_sign") or "normal").strip() or "normal"
    quantity = data.get("quantity")
    sign_rules = ctx.get("sign_rules") or {}
    direction_map = ctx.get("direction_map") or {}
    non_quantity = set(ctx.get("non_quantity_edge_kinds") or [])
    classification = legacy_adapter.classify_edge(data)
    known_sign = quantity_sign in (ctx.get("quantity_signs") or []) \
        if ctx.get("quantity_signs") else True
    if edge_kind in non_quantity:
        signed = None
        quantity_fact = False
        external = True
        flow_direction = ctx.get("external_flow_direction") or "external"
        unknown_kind = False
    elif edge_kind in sign_rules:
        signed = signed_edge_qty(
            edge_kind, quantity_sign, quantity, sign_rules=sign_rules)
        quantity_fact = True
        external = False
        flow_direction = direction_map.get(
            edge_kind, ctx.get("unknown_flow_direction") or "unknown")
        unknown_kind = not known_sign
    else:
        signed = None
        quantity_fact = False
        external = False
        flow_direction = ctx.get("unknown_flow_direction") or "unknown"
        unknown_kind = True
    data["signed_qty"] = None if signed is None else round(float(signed), 9)
    data["quantity_fact"] = quantity_fact
    data["quantity_role"] = (
        "reference" if external else ("unknown" if unknown_kind else "fact"))
    data["external"] = external
    data["flow_direction"] = flow_direction
    data["legacy"] = bool(classification.get("legacy"))
    data["unknown_kind"] = unknown_kind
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
    """trace 聚合：数量事实边按 (peer, display_rule_id, pool) 归并净额。

    外部/非数量边独立归入 ``external_items``（按 peer_instance + edge_kind 归并），
    不并入本地净额（Phase 0 跨边界只读隔离）；未声明 edge_kind fail-closed 不计量。
    """
    ctx = context if context is not None else config_context()
    id_map = dict(rows_by_id or {})
    for row in rows:
        edge_id = str(row.get("id") or "")
        if edge_id:
            id_map.setdefault(edge_id, row)

    buckets: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    order: List[Tuple[Any, ...]] = []
    external_buckets: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    external_order: List[Tuple[Any, ...]] = []
    peer_instance_field = "{0}_instance_id".format(peer_prefix)

    def _fact(row: Dict[str, Any], projected: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "edge_id": str(row.get("id") or ""),
            "edge_kind": projected.get("edge_kind") or "normal",
            "quantity_sign": projected.get("quantity_sign") or "normal",
            "quantity": _num(row.get("quantity")),
            "signed_qty": projected.get("signed_qty"),
            "reference_qty": (
                abs(_num(row.get("quantity")))
                if not projected.get("quantity_fact") else None),
            "quantity_fact": bool(projected.get("quantity_fact")),
            "quantity_role": projected.get("quantity_role") or "fact",
            "external": bool(projected.get("external")),
            "flow_direction": projected.get("flow_direction"),
            "reverses_edge_id": str(row.get("reverses_edge_id") or ""),
            "biz_ref_type": str(row.get("biz_ref_type") or ""),
            "biz_ref_id": str(row.get("biz_ref_id") or ""),
            "source_instance_id": str(row.get("source_instance_id") or ""),
            "target_instance_id": str(row.get("target_instance_id") or ""),
            "pool": str(row.get("pool") or "default"),
            "sync_status": str(row.get("sync_status") or "unknown"),
            "derived_at": row.get("derived_at"),
            "legacy": bool(projected.get("legacy")),
            "status": row.get("status") or "active",
            "unknown_kind": bool(projected.get("unknown_kind")),
        }

    def _touch_time(bucket: Dict[str, Any], derived_at: Any) -> None:
        if not derived_at:
            return
        first = bucket.get("first_derived_at")
        last = bucket.get("last_derived_at")
        if first is None or str(derived_at) < str(first):
            bucket["first_derived_at"] = derived_at
        if last is None or str(derived_at) > str(last):
            bucket["last_derived_at"] = derived_at

    for row in rows:
        identity = _resolve_display_identity(row, id_map)
        display_rule_id = identity["display_rule_id"]
        pool = str(row.get("pool") or "default")
        projected = project_edge(row, context=ctx)
        projected_id = str(row.get("id") or "")
        raw_rule_id = str(row.get("rule_id") or "")
        peer_bo = row.get("{0}_bo".format(peer_prefix))
        peer_id = str(row.get("{0}_id".format(peer_prefix)))
        peer_item = row.get("{0}_item".format(peer_prefix)) or ""
        peer_instance_id = str(row.get(peer_instance_field) or "")

        if projected.get("external"):
            ext_key = (
                peer_instance_id,
                str(projected.get("edge_kind") or ""),
                display_rule_id,
                pool,
            )
            ext_bucket = external_buckets.get(ext_key)
            if ext_bucket is None:
                ext_bucket = {
                    "peer_bo": peer_bo, "peer_id": peer_id,
                    "peer_item": peer_item,
                    "peer_instance_id": peer_instance_id,
                    "peer_docs": [],
                    "edge_kind": projected.get("edge_kind") or "",
                    "rule_id": display_rule_id,
                    "display_rule_id": display_rule_id,
                    "originating_rule_id": identity["originating_rule_id"],
                    "originating_edge_id": identity["originating_edge_id"],
                    "orphan_compensation": False,
                    "raw_rule_ids": [],
                    "pool": pool,
                    "quantity_fact": False,
                    "quantity_role": "reference",
                    "external": True,
                    "signed_qty": None,
                    "reference_qty": 0.0,
                    "unit": "",
                    "edge_kinds": [],
                    "biz_refs": [],
                    "facts": [], "facts_truncated": False,
                    "edge_ids": [], "edge_count": 0, "raw_count": 0,
                    "first_derived_at": None, "last_derived_at": None,
                    "has_retired": False,
                }
                external_buckets[ext_key] = ext_bucket
                external_order.append(ext_key)
            if raw_rule_id and raw_rule_id not in ext_bucket["raw_rule_ids"]:
                ext_bucket["raw_rule_ids"].append(raw_rule_id)
            if identity.get("orphan_compensation"):
                ext_bucket["orphan_compensation"] = True
            if row.get("unit") and not ext_bucket["unit"]:
                ext_bucket["unit"] = row["unit"]
            ext_bucket["raw_count"] += 1
            if projected_id:
                ext_bucket["edge_ids"].append(projected_id)
            doc_ref = {"bo": peer_bo, "id": peer_id, "item": peer_item}
            if len(ext_bucket["peer_docs"]) < _FACTS_LIMIT:
                if all(
                        (d.get("bo"), d.get("id"), d.get("item")) !=
                        (doc_ref["bo"], doc_ref["id"], doc_ref["item"])
                        for d in ext_bucket["peer_docs"]):
                    ext_bucket["peer_docs"].append(doc_ref)
            else:
                ext_bucket["facts_truncated"] = True
            _touch_time(ext_bucket, row.get("derived_at"))
            if len(ext_bucket["facts"]) < _FACTS_LIMIT:
                ext_bucket["facts"].append(_fact(row, projected))
            else:
                ext_bucket["facts_truncated"] = True
            biz_ref_type = str(row.get("biz_ref_type") or "")
            biz_ref_id = str(row.get("biz_ref_id") or "")
            if biz_ref_type or biz_ref_id:
                ref = {
                    "biz_ref_type": biz_ref_type,
                    "biz_ref_id": biz_ref_id,
                    "edge_kind": projected.get("edge_kind") or "",
                    "quantity": _num(row.get("quantity")),
                    "direction": projected.get("flow_direction"),
                    "quantity_role": "reference",
                }
                exists = any(
                    (item.get("biz_ref_type"), item.get("biz_ref_id"),
                     item.get("edge_kind")) ==
                    (ref["biz_ref_type"], ref["biz_ref_id"], ref["edge_kind"])
                    for item in ext_bucket["biz_refs"])
                if not exists:
                    if len(ext_bucket["biz_refs"]) < _BIZ_REFS_LIMIT:
                        ext_bucket["biz_refs"].append(ref)
                    else:
                        ext_bucket["facts_truncated"] = True
            if (row.get("status") or "active") != "active":
                ext_bucket["has_retired"] = True
                continue
            edge_kind = str(projected.get("edge_kind") or "")
            ext_bucket["edge_count"] += 1
            ext_bucket["reference_qty"] += abs(_num(row.get("quantity")))
            if edge_kind not in ext_bucket["edge_kinds"]:
                ext_bucket["edge_kinds"].append(edge_kind)
            continue

        key = (peer_bo, peer_id, peer_item, display_rule_id, pool)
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
                "quantity_fact": True,
                "quantity": 0.0, "unit": "",
                "gross_qty": 0.0, "red_qty": 0.0,
                "counter_qty": 0.0, "reversal_qty": 0.0,
                "edge_kinds": [],
                "biz_refs": [], "reverses_edge_ids": [],
                "facts": [], "facts_truncated": False,
                "edge_ids": [], "edge_count": 0, "raw_count": 0,
                "first_derived_at": None, "last_derived_at": None,
                "legacy": False, "has_retired": False,
                "has_non_quantity": False,
            }
            buckets[key] = bucket
            order.append(key)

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
        _touch_time(bucket, row.get("derived_at"))

        if len(bucket["facts"]) < _FACTS_LIMIT:
            bucket["facts"].append(_fact(row, projected))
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
        if edge_kind not in bucket["edge_kinds"]:
            bucket["edge_kinds"].append(edge_kind)
        if not projected.get("quantity_fact"):
            # fail-closed：未声明 edge_kind 不计入任何数量桶（仅保留 facts 供展示/告警）
            bucket["has_non_quantity"] = True
            continue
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

    items: List[Dict[str, Any]] = []
    for key in order:
        bucket = buckets[key]
        bucket["quantity"] = round(bucket["quantity"], 6)
        for field in ("gross_qty", "red_qty", "counter_qty", "reversal_qty"):
            bucket[field] = round(bucket[field], 6)
        bucket["balanced"] = abs(bucket["quantity"]) < _QTY_EPSILON
        items.append(bucket)
    external_items: List[Dict[str, Any]] = []
    for key in external_order:
        ext_bucket = external_buckets[key]
        ext_bucket["reference_qty"] = round(ext_bucket["reference_qty"], 6)
        external_items.append(ext_bucket)
    return {
        "items": items,
        "total": len(items),
        "external_items": external_items,
        "external_total": len(external_items),
    }
