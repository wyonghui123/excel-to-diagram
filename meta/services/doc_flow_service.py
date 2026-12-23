# -*- coding: utf-8 -*-
"""[单据流 Phase 3] 通用服务层（spec 2026-11-08-doc-flow-service-spec.md §6）。

职责：
- list_rules   : 规则目录 + UI 所需列元数据
- list_sources : 上游实例 + 已结量 / 未结量（单条 SQL，避免 N+1）
- derive       : 选择上游实例 -> 生成 / 追加下游对象（单事务）
- list_edges   : 单据流追溯（源侧 / 目标侧双口径）

约束：本模块不写业务常量，BO / 表 / 字段全部来自元数据与规则声明。
"""
from __future__ import annotations

import logging
import math
import uuid
from typing import Any, Dict, List, Optional, Tuple

from meta.core.doc_flow_batch_engine import derive_batch
from meta.core.doc_flow_conversion import (
    ConversionQtyError, open_quantity, resolve_quantity,
)
from meta.core.doc_flow_derive_engine import _num
from meta.core.doc_flow_schema import DOC_FLOW_CONSUMED_VIEW
from meta.core.models import registry
from meta.core.rule_provider import get_doc_flow_rule, list_doc_flow_rules
from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition

logger = logging.getLogger(__name__)

_QTY_EPSILON = 1e-9
_DEFAULT_PAGE_SIZE = 50
_MAX_PAGE_SIZE = 200
# [2026-11-12] 头→行追溯上限：超出只置 truncated，不报错
_MAX_TRACE_LINES = 500
_MAX_TRACE_EDGES = 1000

_ENGINE_ERROR_MAP = {
    "BATCH_EMPTY": ("DOC_FLOW_QTY_INVALID", 400),
    "RULE_NOT_FOUND": ("DOC_FLOW_RULE_NOT_FOUND", 404),
    "RULE_DEPRECATED": ("DOC_FLOW_RULE_NOT_FOUND", 404),
    "BO_NOT_REGISTERED": ("DOC_FLOW_RULE_INVALID", 409),
    "SOURCE_QTY_FIELD_MISSING": ("DOC_FLOW_RULE_INVALID", 409),
    "TARGET_LINE_BO_MISSING": ("DOC_FLOW_RULE_INVALID", 409),
    "HEAD_FK_NOT_FOUND": ("DOC_FLOW_RULE_INVALID", 409),
    "SPLIT_KEY_FIELD_MISSING": ("DOC_FLOW_SPLIT_KEY_FIELD_MISSING", 400),
    "SOURCE_ROW_NOT_FOUND": ("DOC_FLOW_SOURCE_NOT_FOUND", 404),
    "TARGET_ROW_NOT_FOUND": ("DOC_FLOW_TARGET_NOT_FOUND", 404),
    "INVALID_QUANTITY": ("DOC_FLOW_QTY_INVALID", 400),
    "OVER_DERIVE": ("DOC_FLOW_QTY_EXCEEDED", 409),
    "HEAD_LINE_MULTI_NOT_SUPPORTED": ("HEAD_LINE_MULTI_NOT_SUPPORTED", 409),
    # [L25 S5] code hook 运行期错误码（fail-closed）
    "DOC_FLOW_HOOK_UNAVAILABLE": ("DOC_FLOW_HOOK_UNAVAILABLE", 409),
    "DOC_FLOW_CHECK_REJECTED": ("DOC_FLOW_CHECK_REJECTED", 400),
    "DOC_FLOW_HOOK_RESULT_INVALID": ("DOC_FLOW_HOOK_RESULT_INVALID", 409),
    "DOC_FLOW_HOOK_FIELD_INVALID": ("DOC_FLOW_HOOK_FIELD_INVALID", 400),
    "DOC_FLOW_HOOK_PATCH_INVALID": ("DOC_FLOW_HOOK_PATCH_INVALID", 400),
    "DOC_FLOW_HOOK_ERROR": ("DOC_FLOW_HOOK_ERROR", 409),
    # [L25 S7-05] 有序表单服务错误码
    "DOC_FLOW_FORM_SERVICE_UNKNOWN": ("DOC_FLOW_FORM_SERVICE_UNKNOWN", 409),
    "DOC_FLOW_FORM_SERVICE_PARAMS": ("DOC_FLOW_FORM_SERVICE_PARAMS", 400),
    "DOC_FLOW_FORM_SERVICE_FIELD": ("DOC_FLOW_FORM_SERVICE_FIELD", 400),
    "DOC_FLOW_FORM_SERVICE_ERROR": ("DOC_FLOW_FORM_SERVICE_ERROR", 409),
    # [L25 S7] 类型/聚合/守恒错误
    "DOC_FLOW_RULE_INVALID": ("DOC_FLOW_RULE_INVALID", 409),
    "DOC_FLOW_QTY_CONSERVATION_VIOLATION": (
        "DOC_FLOW_QTY_CONSERVATION_VIOLATION", 409),
    # [L25 S9-2/S9-3/U4-02] 逆向/红字/退货/调整错误码（保留稳定码）
    "EDGE_NOT_FOUND": ("DOC_FLOW_REVERSAL_ANCHOR_MISSING", 409),
    "DOC_FLOW_REVERSAL_OVER_QTY": ("DOC_FLOW_REVERSAL_OVER_QTY", 409),
    "DOC_FLOW_REVERSAL_ANCHOR_MISSING": (
        "DOC_FLOW_REVERSAL_ANCHOR_MISSING", 409),
    "DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED": (
        "DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED", 409),
    "DOC_FLOW_REVERSAL_EDGE_REVERSED": (
        "DOC_FLOW_REVERSAL_EDGE_REVERSED", 409),
    "DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED": (
        "DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED", 409),
    "DOC_FLOW_RED_DOC_REQUIRED": ("DOC_FLOW_RED_DOC_REQUIRED", 409),
    "DOC_FLOW_RETURN_ORIGIN_REQUIRED": (
        "DOC_FLOW_RETURN_ORIGIN_REQUIRED", 409),
    "DOC_FLOW_RETURN_SOURCE_INVALID": (
        "DOC_FLOW_RETURN_SOURCE_INVALID", 409),
    "DOC_FLOW_RETURN_QTY_EXCEEDED": ("DOC_FLOW_RETURN_QTY_EXCEEDED", 409),
    "DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED": (
        "DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED", 409),
    "DOC_FLOW_METRIC_BASIS_UNRESOLVED": (
        "DOC_FLOW_METRIC_BASIS_UNRESOLVED", 409),
    "DOC_FLOW_METRIC_OVER_BASIS": ("DOC_FLOW_METRIC_OVER_BASIS", 409),
    "DOC_FLOW_REVERSAL_WRITE_FAILED": (
        "DOC_FLOW_REVERSAL_WRITE_FAILED", 409),
    "DOC_FLOW_FORBIDDEN": ("DOC_FLOW_FORBIDDEN", 403),
    "RED_ORIG_NOT_ACTIVE_NORMAL": (
        "DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED", 409),
    "DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED": (
        "DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED", 409),
    "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE": (
        "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE", 409),
}


def _current_tenant_id() -> int:
    try:
        from meta.core.tenant_context import current_tenant_id
        return int(current_tenant_id() or 0)
    except Exception:  # noqa: BLE001 - 无租户上下文默认平台基線
        return 0


def _selection_expression(rule: Dict[str, Any], mode: str, *,
                          query: bool = False) -> str:
    """选单/追加候选过滤表达式（query_sources 与 simulate 共用）。"""
    selection = rule.get("selection_conditions") or {}
    if not isinstance(selection, dict):
        selection = {}
    if mode == "push":
        return str(rule.get("condition") or "") if query else ""
    if mode == "select":
        return str(selection.get("select") or rule.get("condition") or "")
    return str(selection.get("append") or selection.get("select")
               or rule.get("condition") or "")


def _candidate_reject_reason(rule: Dict[str, Any], source_obj: Any,
                             values: Dict[str, Any], *, mode: str,
                             expression: str, hooks: Any, now: str,
                             check_type: bool = True) -> str:
    """统一候选过滤：返回空串=通过，否则返回拒绝原因（只读）。"""
    if check_type:
        from meta.core.doc_flow_type_fields import source_type_error
        if source_type_error(rule, source_obj, values):
            return "type_mismatch"
    if expression:
        from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
        ctx = DocFlowMappingHooks.build_context(values, {}, mode, now)
        if not hooks.eval_condition(expression, ctx):
            return "expression"
    return ""


#: append 目标头字段与源行分组键不一致时的候选阻断原因（规格 §11.6.5.1）
HEAD_CONTEXT_MISMATCH_REASON = "目标单头字段与源行分组键不一致"


def _head_context_mismatch(rule: Dict[str, Any],
                           split_values: Dict[str, Any],
                           head_context: Dict[str, Any]) -> bool:
    """按 split_key 对比源行分组键与目标头上下文（只读，缺值不阻断）。"""
    if not isinstance(head_context, dict) or not head_context:
        return False
    split_keys = [str(k) for k in (rule.get("split_key") or [])]
    if not split_keys:
        return False
    field_map = rule.get("field_map") or {}
    if not isinstance(field_map, dict):
        field_map = {}
    for src_fid in split_keys:
        tgt_fid = str(field_map.get(src_fid, src_fid))
        expected = None
        has_expected = False
        for key in (tgt_fid, src_fid):
            if key in head_context and head_context.get(key) not in (None, ""):
                expected = head_context.get(key)
                has_expected = True
                break
        if not has_expected:
            continue
        actual = (split_values or {}).get(src_fid)
        if str(actual) != str(expected):
            return True
    return False


#: 列清单由 doc_flow_schema 元数据派生（唯一 owner；禁止在本模块复制列定义）
from meta.core.doc_flow_projection import (
    aggregate_trace_edges as _projection_aggregate_trace_edges,
    config_context as _projection_config_context,
    edge_columns as _projection_edge_columns,
    edge_select_sql as _projection_edge_select_sql,
    MAX_TRACE_EDGES as _PROJECTION_MAX_TRACE_EDGES,
    project_edge as _project_flow_edge,
    row_to_edge as _projection_row_to_edge,
    trace_legend as _projection_trace_legend,
)

_EDGE_COLUMNS = _projection_edge_columns()


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


class DocFlowServiceError(Exception):
    """服务层业务异常：code 直接作为 API 错误码。"""

    def __init__(self, code: str, message: str, status: int = 400,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details or {}


class DocFlowService:
    def __init__(self, app_ds, platform_ds):
        self.app_ds = app_ds
        self.platform_ds = platform_ds

    # ------------------------------------------------------------------ 规则
    def list_rules(self, source_bo: Optional[str] = None,
                   target_bo: Optional[str] = None) -> Dict[str, Any]:
        rules = list_doc_flow_rules(self.platform_ds, status="active")
        if source_bo:
            rules = [r for r in rules if r.get("source_bo") == source_bo]
        if target_bo:
            rules = [r for r in rules if r.get("target_bo") == target_bo]
        items = [self._rule_view(r) for r in rules]
        # [S7-06] 列表同样标记租户覆盖相对平台基线的过期状态
        for raw, item in zip(rules, items):
            item.update(self._scope_info(raw))
        return {"rules": items, "total": len(items)}

    def _scope_info(self, rule: Dict[str, Any]) -> Dict[str, Any]:
        """租户覆盖相对平台基线的来源/过期标记（只读）。"""
        from meta.core.doc_conversion_contract import (
            normalize_rule_declaration, rule_content_hash)
        from meta.core.doc_flow_rule_store import get_scope_rule
        rid = rule.get("rule_id") or ""
        tenant_id = int(rule.get("tenant_id") or 0)
        base_version = rule.get("base_version")
        base_hash = str(rule.get("base_hash") or "")
        platform_rule = (
            get_scope_rule(self.platform_ds, rid, 0)
            if tenant_id > 0 and base_hash else None)
        platform_hash = (
            rule_content_hash(normalize_rule_declaration(platform_rule))
            if platform_rule else "")
        stale = bool(tenant_id > 0 and base_hash and platform_hash
                     and base_hash != platform_hash)
        base = {
            "base_version": base_version,
            "base_hash": base_hash,
            "platform_hash": platform_hash,
            "stale": stale,
            "reason": "平台基线已更新，租户覆盖需复核" if stale else "",
        }
        return {
            "tenant_id": tenant_id,
            "base_version": base_version,
            "base_hash": base_hash,
            "stale": stale,
            "base": base,
        }

    def list_effective_rules(self, source_bo: Optional[str] = None,
                             target_bo: Optional[str] = None, *,
                             permissions_for: Any = None,
                             roles: Any = ()) -> Dict[str, Any]:
        """[S9-5-U1-02] 工作台只读有效规则 DTO（租户覆盖优先于平台基线）。"""
        from meta.core.doc_flow_workbench_contract import build_effective_rules
        rules = list_doc_flow_rules(self.platform_ds, status="active")
        if source_bo:
            rules = [r for r in rules if r.get("source_bo") == source_bo]
        if target_bo:
            rules = [r for r in rules if r.get("target_bo") == target_bo]
        items = build_effective_rules(
            rules, permissions_for=permissions_for, roles=roles)
        for raw, item in zip(rules, items):
            item.update(self._scope_info(raw))
        return {"rules": items, "total": len(items)}

    def _raise_workbench_issues(self, issues: List[Dict[str, Any]]) -> None:
        from meta.core.doc_flow_workbench_contract import WORKBENCH_ERRORS
        from meta.core.error_codes import ERROR_HTTP_STATUS
        first = issues[0] if issues else {}
        code = str(first.get("code") or "DOC_FLOW_WORKBENCH_PARAM_UNKNOWN")
        defaults = WORKBENCH_ERRORS.get(code) or {}
        message = str(first.get("message") or defaults.get("message") or code)
        details: Dict[str, Any] = {
            "issues": issues,
            "path": first.get("path") or "",
            "fix_hint": first.get("fix_hint") or defaults.get("fix_hint", ""),
        }
        ctx = first.get("context")
        if isinstance(ctx, dict):
            for key in ("group_key", "row", "field"):
                if key in ctx:
                    details[key] = ctx[key]
        status = int(ERROR_HTTP_STATUS.get(code, 400))
        raise DocFlowServiceError(code, message, status, details=details)

    def _rule_view(self, rule: Dict[str, Any]) -> Dict[str, Any]:
        source_obj = registry.get(rule.get("source_bo"))
        columns: List[Dict[str, str]] = []
        if source_obj is not None:
            for fid in rule.get("display_fields") or []:
                field = source_obj.get_field(fid)
                if field is not None:
                    columns.append({"field": fid, "label": field.name or fid})
        two_level = bool(rule.get("target_line_bo"))
        return {
            "rule_id": rule.get("rule_id"),
            "source_bo": rule.get("source_bo"),
            "target_bo": rule.get("target_bo"),
            "source_qty_field": rule.get("source_qty_field") or "quantity",
            "pool": rule.get("pool") or "default",
            "split_key": list(rule.get("split_key") or []),
            "target_line_bo": rule.get("target_line_bo") or "",
            "head_fk_field": rule.get("head_fk_field") or "",
            "display_fields": list(rule.get("display_fields") or []),
            "source_columns": columns,
            "allow_append": two_level,
            "append_label": "追加到当前单据" if two_level else "",
        }

    def _require_rule(self, rule_id: Optional[str]) -> Dict[str, Any]:
        rid = (rule_id or "").strip()
        rule = get_doc_flow_rule(self.platform_ds, rid) if rid else None
        if not rule:
            raise DocFlowServiceError(
                "DOC_FLOW_RULE_NOT_FOUND",
                "单据流规则不存在: {0}".format(rid), 404)
        if rule.get("status") != "active":
            raise DocFlowServiceError(
                "DOC_FLOW_RULE_NOT_FOUND",
                "单据流规则已停用: {0}".format(rid), 404)
        return rule

    def _source_meta(self, rule: Dict[str, Any]):
        obj = registry.get(rule.get("source_bo"))
        if obj is None:
            raise DocFlowServiceError(
                "DOC_FLOW_RULE_INVALID",
                "规则源对象未注册: {0}".format(rule.get("source_bo")), 409)
        id_field = obj.get_field("id")
        qty_field = obj.get_field(rule.get("source_qty_field") or "quantity")
        if id_field is None or qty_field is None:
            raise DocFlowServiceError(
                "DOC_FLOW_RULE_INVALID",
                "规则源字段缺失: {0}".format(rule.get("source_qty_field")), 409)
        return obj, id_field, qty_field

    # ------------------------------------------------------------------ 上游
    def list_sources(self, rule_id: str, filters: Optional[Dict[str, Any]] = None,
                     include_zero_open: bool = False, page: int = 1,
                     page_size: int = _DEFAULT_PAGE_SIZE,
                     source_item: str = "") -> Dict[str, Any]:
        rule = self._require_rule(rule_id)
        obj, id_field, qty_field = self._source_meta(rule)
        page = max(1, int(page or 1))
        page_size = min(_MAX_PAGE_SIZE, max(1, int(page_size or _DEFAULT_PAGE_SIZE)))
        # [S7-02] 文档/行类型映射：rule 声明作为筛选约束；空值不限制
        type_keys = ("source_doc_type", "target_doc_type",
                     "source_line_type", "target_line_type")
        type_mapping = {k: str(rule.get(k) or "").strip() for k in type_keys}
        type_filters = {
            k: str((filters or {}).get(k) or "").strip() for k in type_keys
        }
        if any(type_filters[k] and type_mapping[k]
               and type_filters[k] != type_mapping[k] for k in type_keys):
            return {"items": [], "total": 0, "page": page,
                    "page_size": page_size, "type_mapping": type_mapping,
                    "type_mismatch": True}
        rules_rule_id = str((filters or {}).get("rule_id") or "").strip()
        if rules_rule_id and rules_rule_id != str(rule.get("rule_id")):
            return {"items": [], "total": 0, "page": page,
                    "page_size": page_size, "type_mapping": type_mapping}

        used = {"source_id", "quantity", "consumed_qty"}
        display_fields: List[str] = []
        for fid in rule.get("display_fields") or []:
            field = obj.get_field(fid)
            if field is None or field.db_column in used:
                continue
            used.add(field.db_column)
            display_fields.append(fid)
        display_cols = [obj.get_field(fid).db_column for fid in display_fields]

        select_cols = [
            "s.{0} AS source_id".format(id_field.db_column),
            "s.{0} AS quantity".format(qty_field.db_column),
            "COALESCE(c.consumed_qty, 0) AS consumed_qty",
        ] + ["s.{0} AS {0}".format(col) for col in display_cols]

        # [L25 B2] 消耗视图 join 与 metrics 同租户谓词（防跨租户串数）
        view_tenant_id = _current_tenant_id() or 1
        from_sql = (
            " FROM {table} s LEFT JOIN {view} c"
            " ON c.source_bo = ? AND c.source_item = ? AND c.pool = ?"
            " AND c.tenant_id = ?"
            " AND c.source_id = CAST(s.{id_col} AS TEXT)"
        ).format(table=obj.table_name, view=DOC_FLOW_CONSUMED_VIEW,
                 id_col=id_field.db_column)

        where = ["1 = 1"]
        params: List[Any] = [
            rule.get("source_bo"), source_item or "",
            rule.get("pool") or "default", view_tenant_id,
        ]
        if not include_zero_open:
            where.append(
                "(s.{0} - COALESCE(c.consumed_qty, 0)) > ?".format(
                    qty_field.db_column))
            params.append(_QTY_EPSILON)
        # [S7-02] 类型筛选：规则声明的源类型或显式筛选参数均按源类型字段过滤；
        # BO 未声明物理类型字段时保持旧规则兼容（不阻断、不过滤）。
        from meta.core.doc_flow_type_fields import resolve_type_field
        for filter_key, kind in (("source_doc_type", "doc"),
                                 ("source_line_type", "line")):
            declared = type_mapping.get(filter_key)
            requested = type_filters.get(filter_key)
            if declared and requested and declared != requested:
                continue  # 上方已返回 type_mismatch 空结果
            wanted = requested or declared
            if not wanted:
                continue
            field = resolve_type_field(obj, kind)
            if field is not None:
                where.append("CAST(s.{0} AS TEXT) = ?".format(field.db_column))
                params.append(wanted)
        for key, value in (filters or {}).items():
            if value in (None, "") or key in type_keys or key == "rule_id":
                continue
            field = obj.get_field(key)
            if field is None:
                continue
            where.append("CAST(s.{0} AS TEXT) LIKE ?".format(field.db_column))
            params.append("%{0}%".format(value))
        tenant_sql, tenant_params = tenant_condition(
            obj.table_name, self.app_ds, column_prefix="s.")
        if tenant_sql:
            where.append(tenant_sql)
            params.extend(tenant_params)
        where_sql = " WHERE " + " AND ".join(where)

        count_rows = self.app_ds.execute(
            "SELECT COUNT(*)" + from_sql + where_sql, tuple(params)).fetchall()
        total = int(count_rows[0][0]) if count_rows else 0

        rows = self.app_ds.execute(
            "SELECT " + ", ".join(select_cols) + from_sql + where_sql +
            " ORDER BY s.{0} LIMIT ? OFFSET ?".format(id_field.db_column),
            tuple(params + [page_size, (page - 1) * page_size]),
        ).fetchall()

        keys = ["source_id", "quantity", "consumed_qty"] + display_cols
        items: List[Dict[str, Any]] = []
        for row in rows:
            record = dict(zip(keys, row))
            quantity = _num(record.get("quantity"))
            consumed = _num(record.get("consumed_qty"))
            display_parts = [
                str(record.get(col)).strip()
                for col in display_cols
                if record.get(col) not in (None, "")
            ]
            split_values = {}
            for key in rule.get("split_key") or []:
                field = obj.get_field(key)
                if field is not None:
                    split_values[key] = record.get(field.db_column)
            display_values = {
                fid: record.get(obj.get_field(fid).db_column)
                for fid in display_fields
            }
            items.append({
                "source_id": record.get("source_id"),
                "source_item": source_item or "",
                "quantity": quantity,
                "consumed_qty": consumed,
                "open_qty": round(quantity - consumed, 6),
                "display": " / ".join(display_parts),
                "display_values": display_values,
                "split_key_values": split_values,
            })
        return {"items": items, "total": total,
                "page": page, "page_size": page_size,
                "type_mapping": type_mapping}

    def query_sources(self, rule_id: str,
                      payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """[S7-03] 只读选单/追加选单查询：过滤表达式 + 类型映射 + 稳定排序。

        不写任何表；追加模式仅返回未结量（已耗池数量前置排除，不重复消耗）。
        """
        from meta.core.coercion import now_iso
        from meta.core.doc_flow_derive_engine import _read_source_fields
        from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
        from meta.core.doc_flow_workbench_contract import (
            build_source_columns, validate_workbench_payload,
        )
        payload = payload or {}
        rule = self._require_rule(rule_id)
        issues = validate_workbench_payload(payload, rule, context="query")
        if issues:
            self._raise_workbench_issues(issues)
        obj, _id_field, _qty_field = self._source_meta(rule)
        mode = str(payload.get("mode") or "select").strip().lower()
        if mode not in ("push", "select", "append"):
            raise DocFlowServiceError(
                "DOC_FLOW_SELECTION_INVALID",
                "mode 仅支持 push/select/append，实际: %r" % mode, 400)
        selection = rule.get("selection_conditions") or {}
        if not isinstance(selection, dict):
            selection = {}
        expression = _selection_expression(rule, mode, query=True)
        head_ctx = payload.get("head_context")
        head_ctx = head_ctx if isinstance(head_ctx, dict) else {}
        target_bo = str(payload.get("target_bo") or head_ctx.get("target_bo") or "")
        target_id = payload.get("target_id")
        if target_id in (None, ""):
            target_id = head_ctx.get("target_id") or head_ctx.get("id")
        linked_ids = self._linked_source_ids(rule, target_id)
        columns = build_source_columns(rule)
        limit = int(payload.get("limit") or 200)
        listed = self.list_sources(
            rule_id, filters=payload.get("filters"),
            include_zero_open=False, page=1, page_size=200,
            source_item=payload.get("source_item") or "")
        if listed.get("type_mismatch"):
            return {"rule_id": rule_id, "mode": mode, "items": [],
                    "total": 0, "page": 1,
                    "page_size": min(200, max(1, limit)),
                    "type_mapping": listed.get("type_mapping"),
                    "expression": expression, "columns": columns,
                    "target_bo": target_bo,
                    "target_id": "" if target_id in (None, "") else str(target_id),
                    "already_linked_checked": target_id not in (None, ""),
                    "append_mode": mode == "append"}
        all_field_ids = [f.id for f in obj.get_persistent_fields()]
        hooks = DocFlowMappingHooks(self.platform_ds)
        entries: List[Dict[str, Any]] = []
        filtered = 0
        for row in listed.get("items") or []:
            source_id = row.get("source_id")
            values = _read_source_fields(
                self.app_ds, obj.table_name, source_id, all_field_ids, obj)
            reason = _candidate_reject_reason(
                rule, obj, values, mode=mode, expression=expression,
                hooks=hooks, now=now_iso(), check_type=True)
            if reason:
                filtered += 1
                continue
            entries.append({"row": row, "values": values})

        for spec in reversed([s for s in (rule.get("sort_by") or [])
                              if isinstance(s, dict)]):
            field = obj.get_field(str(spec.get("field") or ""))
            if field is None:
                continue
            reverse = str(spec.get("direction") or "asc").lower() == "desc"

            def _sort_key(entry, _fid=field.id):
                value = (entry["values"] or {}).get(_fid)
                return (value is None or value == "", value if value is not None else "")

            entries.sort(key=_sort_key, reverse=reverse)

        items: List[Dict[str, Any]] = []
        for entry in entries:
            item = dict(entry["row"])
            source_id = item.get("source_id")
            linked = str(source_id) in linked_ids
            item["remaining"] = item.get("open_qty")
            item["already_linked"] = linked
            head_mismatch = (
                mode == "append" and _head_context_mismatch(
                    rule, item.get("split_key_values") or {}, head_ctx))
            item["head_context_match"] = not head_mismatch
            item["eligible"] = not linked and not head_mismatch
            if linked:
                item["blocked_reason"] = "DOC_FLOW_SOURCE_ALREADY_LINKED"
            elif head_mismatch:
                item["blocked_reason"] = HEAD_CONTEXT_MISMATCH_REASON
            else:
                item["blocked_reason"] = ""
            items.append(item)
        # [S9-5 U2] 服务端分页：显式 page/page_size 时按分页切片（total 为过滤后总数）；
        #   未传时保持 legacy limit 截断语义。
        total_items = len(items)
        page_raw = payload.get("page")
        size_raw = payload.get("page_size")
        if page_raw not in (None, "") or size_raw not in (None, ""):
            page_num = max(1, int(page_raw or 1))
            page_size = max(1, min(200, int(size_raw or 50)))
            start = (page_num - 1) * page_size
            items = items[start:start + page_size]
        else:
            page_num = 1
            page_size = min(200, max(1, limit))
            items = items[:page_size]
        return {
            "rule_id": rule_id,
            "mode": mode,
            "items": items,
            "total": total_items,
            "page": page_num,
            "page_size": page_size,
            "filtered": filtered,
            "expression": expression,
            "sort_by": rule.get("sort_by") or [],
            "type_mapping": listed.get("type_mapping") or {},
            "append_mode": mode == "append",
            "columns": columns,
            "target_bo": target_bo,
            "target_id": "" if target_id in (None, "") else str(target_id),
            "already_linked_checked": target_id not in (None, ""),
        }

    def _linked_source_ids(self, rule: Dict[str, Any],
                           target_id: Any) -> set:
        """当前目标单据已挂载的上游 source_id（仅 active 有效边，只读）。"""
        if target_id in (None, ""):
            return set()
        from meta.core.doc_flow_metrics import (
            load_metric_config, quantity_edge_kind_predicate_sql,
        )
        from meta.core.doc_flow_schema import DOC_FLOW_EDGE_TABLE
        predicate = quantity_edge_kind_predicate_sql(
            load_metric_config()["sign_by_edge_kind"])
        sql = (
            "SELECT DISTINCT source_id FROM %s "
            "WHERE source_bo = ? AND target_bo = ? AND target_id = ? "
            "AND rule_id = ? AND status = 'active' AND %s"
            % (DOC_FLOW_EDGE_TABLE, predicate))
        rows = self.app_ds.execute(sql, (
            str(rule.get("source_bo") or ""),
            str(rule.get("target_bo") or ""),
            str(target_id),
            str(rule.get("rule_id") or ""),
        )).fetchall()
        linked = set()
        for row in rows or []:
            value = row[0] if not isinstance(row, dict) else row.get("source_id")
            if value is not None:
                linked.add(str(value))
        return linked

    # ------------------------------------------------------------------ 校验/试算
    def validate_rule_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """只读校验规则（payload.rule 或 payload.rule_id），返回 valid/issues。"""
        from meta.core.doc_conversion_contract import (
            normalize_rule_declaration, validate_rule_definition,
        )
        payload = payload or {}
        rule = payload.get('rule')
        if isinstance(rule, dict):
            normalized = normalize_rule_declaration(rule)
        else:
            rule_id = payload.get('rule_id') or ''
            if not rule_id:
                raise DocFlowServiceError(
                    'DOC_FLOW_RULE_INVALID', '缺少 rule 或 rule_id', 400)
            normalized = self._require_rule(rule_id)
        issues = validate_rule_definition(
            normalized, data_source=self.platform_ds, check_schema=True)
        from meta.core.doc_flow_runtime_hooks import (
            STAGE_FIELD, hook_availability,
        )
        tenant_id = _current_tenant_id()
        hooks = {
            stage: hook_availability(
                stage, normalized.get(STAGE_FIELD[stage]),
                tenant_id=tenant_id)
            for stage in ('check', 'map', 'create')
        }
        return {
            'valid': not issues,
            'ok': not issues,
            'rule_id': normalized.get('rule_id') or '',
            'issues': issues,
            'hooks': hooks,
        }

    def simulate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """只读试算：不写目标/边/取号/审计，返回逐源行映射预览与告警。"""
        from meta.core.doc_conversion_contract import validate_rule_definition
        from meta.core.doc_flow_derive_engine import (
            _read_source_fields, build_mapping_plan, build_row_data,
        )
        from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
        payload = payload or {}
        rule = self._require_rule(payload.get('rule_id'))
        from meta.services.doc_flow_permissions import check_rule_derive_permissions
        check_rule_derive_permissions(rule)
        from meta.core.doc_flow_workbench_contract import validate_workbench_payload
        contract_issues = validate_workbench_payload(
            payload, rule, context='simulate')
        if contract_issues:
            self._raise_workbench_issues(contract_issues)
        issues = validate_rule_definition(
            rule, data_source=self.platform_ds, check_schema=True)
        if issues:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_INVALID',
                '规则校验失败: %s' % (issues[0].get('message') or ''),
                400, details={'issues': issues})
        source_obj = registry.get(rule.get('source_bo'))
        target_bo_id = rule.get('target_line_bo') or rule.get('target_bo')
        target_obj = registry.get(target_bo_id)
        if source_obj is None or target_obj is None:
            raise DocFlowServiceError(
                'DOC_FLOW_RULE_INVALID', '源/目标 BO 未注册，无法试算', 409)

        raw_sources = payload.get('sources') or []
        if not isinstance(raw_sources, list) or not raw_sources:
            raise DocFlowServiceError(
                'DOC_FLOW_QTY_INVALID', 'sources 不能为空', 400)
        target_data = {}
        target_payload = payload.get('target')
        if isinstance(target_payload, dict) and isinstance(target_payload.get('data'), dict):
            target_data = dict(target_payload['data'])
        plan = build_mapping_plan(rule, source_obj, target_obj)
        hooks = DocFlowMappingHooks(self.platform_ds)
        hook_declared = plan['hooks_declared']
        from meta.core.coercion import now_iso
        from meta.core.doc_flow_runtime_hooks import (
            DocFlowHookError, HookContext, check_required_fields,
            hook_availability, run_check_hook, run_map_hook,
        )
        # [S7-03] 选单/追加过滤 + 排序（simulate 展示过滤/排序结果）
        mode = str(payload.get('mode') or 'push').strip().lower()
        if mode not in ('push', 'select', 'append'):
            raise DocFlowServiceError(
                'DOC_FLOW_SELECTION_INVALID',
                'mode 仅支持 push/select/append，实际: %r' % mode, 400)
        selection = rule.get('selection_conditions') or {}
        if not isinstance(selection, dict):
            selection = {}
        # 未配置 select/append 时回落到现有 condition（§4.9.2）
        selection_expr = _selection_expression(rule, mode, query=False)
        sort_by = [s for s in (rule.get('sort_by') or [])
                   if isinstance(s, dict)]
        if sort_by:
            sort_ids = []
            for spec in sort_by:
                field = source_obj.get_field(str(spec.get('field') or ''))
                if field is not None and field.id not in sort_ids:
                    sort_ids.append(field.id)
            decorated = []
            for raw in raw_sources:
                if not isinstance(raw, dict) or raw.get('source_id') in (None, ''):
                    raise DocFlowServiceError(
                        'DOC_FLOW_SOURCE_NOT_FOUND', 'source_id 不能为空', 404)
                vals = _read_source_fields(
                    self.app_ds, source_obj.table_name, raw.get('source_id'),
                    tuple(sort_ids), source_obj)
                decorated.append((raw, vals))
            for spec in reversed(sort_by):
                field = source_obj.get_field(str(spec.get('field') or ''))
                if field is None:
                    continue
                reverse = str(spec.get('direction') or 'asc').lower() == 'desc'

                def _pkey(pair, _fid=field.id):
                    value = (pair[1] or {}).get(_fid)
                    return (value is None or value == '',
                            value if value is not None else '')

                decorated.sort(key=_pkey, reverse=reverse)
            raw_sources = [pair[0] for pair in decorated]
        filtered_warnings: List[Dict[str, Any]] = []
        hook_tenant_id = _current_tenant_id()
        hook_availability_map = {
            stage: hook_availability(
                stage, rule.get('%s_hook' % stage),
                tenant_id=hook_tenant_id)
            for stage in ('check', 'map', 'create')
        }
        field_by_col = {
            f.db_column: f.id for f in target_obj.get_persistent_fields()
        }
        previews: List[Dict[str, Any]] = []
        warnings: List[Dict[str, Any]] = []
        sim_entries: List[Dict[str, Any]] = []
        # simulate 额外读取 split_key 与聚合源字段（展示聚合结果口径与运行期一致）
        aggregation_decl = rule.get('aggregation') or {}
        read_ids = list(plan['read_field_ids'])
        for key in rule.get('split_key') or []:
            split_field = source_obj.get_field(str(key))
            if split_field is not None and split_field.id not in read_ids:
                read_ids.append(split_field.id)
        from meta.core.doc_flow_type_fields import resolve_type_field
        for rule_key, kind in (('source_doc_type', 'doc'),
                               ('source_line_type', 'line')):
            if str(rule.get(rule_key) or '').strip():
                type_field = resolve_type_field(source_obj, kind)
                if type_field is not None and type_field.id not in read_ids:
                    read_ids.append(type_field.id)
        if isinstance(aggregation_decl, dict):
            for agg_spec in aggregation_decl.values():
                if not isinstance(agg_spec, dict):
                    continue
                src = str(agg_spec.get('source_field') or '').strip()
                src_field = source_obj.get_field(src) if src else None
                if src_field is not None and src_field.id not in read_ids:
                    read_ids.append(src_field.id)

        for raw in raw_sources:
            if not isinstance(raw, dict) or raw.get('source_id') in (None, ''):
                raise DocFlowServiceError(
                    'DOC_FLOW_SOURCE_NOT_FOUND', 'source_id 不能为空', 404)
            source_id = raw.get('source_id')
            source_item = raw.get('source_item') or ''
            values = _read_source_fields(
                self.app_ds, source_obj.table_name, source_id,
                tuple(read_ids), source_obj)
            if not values:
                raise DocFlowServiceError(
                    'DOC_FLOW_SOURCE_NOT_FOUND',
                    '源行不存在: %s.id=%s' % (source_obj.id, source_id), 404)
            qty = raw.get('quantity')
            if qty is None:
                qty = values.get(rule.get('source_qty_field') or 'quantity')
            qty = _num(qty)
            if not math.isfinite(qty) or qty <= 0:
                raise DocFlowServiceError(
                    'DOC_FLOW_QTY_INVALID', 'quantity 必须是大于 0 的有限数', 400)
            ctx = DocFlowMappingHooks.build_context(values, {}, 'simulate', '')
            reject_reason = _candidate_reject_reason(
                rule, source_obj, values, mode='simulate',
                expression=selection_expr, hooks=hooks, now=now_iso(),
                check_type=True)
            if reject_reason:
                filtered_warnings.append({
                    'code': 'DOC_FLOW_SOURCE_FILTERED',
                    'source_id': source_id,
                    'mode': mode,
                    'reason': reject_reason,
                    'message': (
                        '源类型与规则类型映射不一致，已从试算结果排除'
                        if reject_reason == 'type_mismatch'
                        else '不满足选单过滤表达式，已从试算结果排除'),
                    'severity': 'info',
                })
                continue
            condition_ok = (hooks.eval_condition(rule.get('condition'), ctx)
                            if hook_declared else True)
            row_warnings: List[Dict[str, Any]] = []
            row_issues: List[Dict[str, Any]] = []
            row_hooks: Dict[str, Any] = {}
            fields: Dict[str, Any] = {}
            allowed = True
            if condition_ok:
                hook_source = {
                    'bo': source_obj.id, 'id': source_id,
                    'item': source_item, 'values': dict(values),
                }
                hook_head: Dict[str, Any] = {}
                check_hook_id = str(rule.get('check_hook') or '').strip()
                if check_hook_id:
                    try:
                        check_out = run_check_hook(
                            check_hook_id,
                            HookContext(
                                stage='check', rule=rule,
                                tenant_id=hook_tenant_id,
                                source=hook_source, head=hook_head,
                                target={
                                    'bo': rule.get('target_bo'),
                                    'line_bo': rule.get('target_line_bo') or '',
                                },
                                derived_by='simulate', now=now_iso()),
                            tenant_id=hook_tenant_id)
                    except DocFlowHookError as exc:
                        raise DocFlowServiceError(
                            exc.code, exc.message, 409,
                            details=exc.details) from exc
                    if check_out is not None:
                        row_hooks['check'] = check_out
                        if not check_out.get('allowed'):
                            allowed = False
                            row_issues.extend(check_out.get('issues') or [])
                if allowed:
                    hook_errors: List[Dict[str, Any]] = []
                    row_data = build_row_data(
                        rule, plan, values, target_obj, qty, target_data,
                        hooks, ctx, hook_errors,
                    )
                    row_forms: List[Dict[str, Any]] = []
                    if rule.get('form_services'):
                        from meta.core.doc_flow_form_services import (
                            FormServiceError, run_form_services,
                        )
                        try:
                            row_data, row_forms = run_form_services(
                                rule, row_data, target_obj=target_obj,
                                source_vals=values, user='simulate',
                                now=now_iso())
                        except FormServiceError as exc:
                            raise DocFlowServiceError(
                                exc.code, exc.message, 409,
                                details=exc.details) from exc
                    row_hooks['forms'] = row_forms
                    map_hook_id = str(rule.get('map_hook') or '').strip()
                    if map_hook_id:
                        candidate = {
                            field_by_col.get(col, col): value
                            for col, value in row_data.items()
                        }
                        try:
                            map_out = run_map_hook(
                                map_hook_id,
                                HookContext(
                                    stage='map', rule=rule,
                                    tenant_id=hook_tenant_id,
                                    source=hook_source, head=hook_head,
                                    target={
                                        'bo': rule.get('target_bo'),
                                        'line_bo': rule.get('target_line_bo') or '',
                                        'fields': candidate,
                                    },
                                    derived_by='simulate', now=now_iso()),
                                target_obj, tenant_id=hook_tenant_id)
                        except DocFlowHookError as exc:
                            raise DocFlowServiceError(
                                exc.code, exc.message, 409,
                                details=exc.details) from exc
                        if map_out is not None:
                            row_hooks['map'] = {
                                k: v for k, v in map_out.items()
                                if k != 'db_values'
                            }
                            row_data.update(map_out.get('db_values') or {})
                        try:
                            check_required_fields(
                                target_obj, row_data, stage='map',
                                hook_id=map_hook_id)
                        except DocFlowHookError as exc:
                            raise DocFlowServiceError(
                                exc.code, exc.message, 400,
                                details=exc.details) from exc
                    row_warnings = [
                        dict(err, severity='warning') for err in hook_errors
                    ]
                    fields = {
                        field_by_col.get(col, col): value
                        for col, value in row_data.items()
                    }
                else:
                    row_warnings = [
                        dict(issue,
                             severity=issue.get('severity') or 'error')
                        for issue in row_issues
                    ]
                create_hook_id = str(rule.get('create_hook') or '').strip()
                if create_hook_id:
                    row_hooks['create'] = {
                        'hook_id': create_hook_id,
                        'stage': 'create',
                        'skipped': True,
                        'reason': 'create_hook 依赖持久化目标行，simulate 不创建目标',
                    }
                    row_warnings.append({
                        'code': 'DOC_FLOW_HOOK_SKIPPED',
                        'stage': 'create',
                        'hook_id': create_hook_id,
                        'message': 'create_hook 在 simulate 中跳过（不伪造持久化目标）',
                        'severity': 'warning',
                    })
            previews.append({
                'source_id': source_id,
                'source_item': source_item,
                'condition': condition_ok,
                'allowed': allowed,
                'quantity': qty,
                'fields': fields,
                'hooks': row_hooks,
                'forms': row_hooks.get('forms', []),
                'issues': row_issues,
                'warnings': row_warnings,
            })
            sim_entries.append({
                'source_id': source_id,
                'allowed': allowed,
                'condition': condition_ok,
                'quantity': qty,
                'values': values,
            })
            warnings.extend(row_warnings)
        # [S7-04] simulate 输出聚合结果（与运行期共用 _aggregate_values，零写入）
        aggregation_previews: List[Dict[str, Any]] = []
        if isinstance(aggregation_decl, dict) and aggregation_decl:
            from meta.core.doc_flow_batch_engine import _aggregate_values
            split_key = [str(k) for k in (rule.get('split_key') or [])]
            groups: Dict[Any, Dict[str, Any]] = {}
            for entry in sim_entries:
                if not entry['allowed'] or not entry['condition']:
                    continue
                key_vals = {}
                key_parts = []
                for key in split_key:
                    field_obj = source_obj.get_field(key)
                    val = ((entry['values'] or {}).get(field_obj.id)
                           if field_obj is not None else None)
                    key_vals[key] = val
                    key_parts.append((key, val if not isinstance(val, (dict, list))
                                      else str(val)))
                try:
                    group_key = tuple(key_parts)
                    hash(group_key)
                except TypeError:
                    group_key = str(key_parts)
                bucket = groups.setdefault(group_key, {
                    'split': key_vals, 'rows': [], 'ids': [],
                    'quantity_total': 0.0,
                })
                bucket['rows'].append(((), None, 0, 0, entry['values'] or {}))
                bucket['ids'].append(entry['source_id'])
                bucket['quantity_total'] += _num(entry.get('quantity'))
                bucket.setdefault('fields', set())
                for preview in previews:
                    if preview.get('source_id') == entry['source_id']:
                        bucket['fields'].update((preview.get('fields') or {}).keys())
            agg_targets = set(aggregation_decl)
            split_set = set(split_key)
            for bucket in groups.values():
                target_fields = _aggregate_values(
                    bucket['rows'], source_obj, aggregation_decl)
                non_agg = sorted(
                    fid for fid in (bucket.get('fields') or set())
                    if fid not in agg_targets and fid not in split_set)
                entry_preview = {
                    'split_key_values': bucket['split'],
                    'source_ids': bucket['ids'],
                    'row_count': len(bucket['rows']),
                    'quantity_total': round(bucket['quantity_total'], 6),
                    'target_fields': target_fields,
                }
                if len(bucket['rows']) > 1 and non_agg:
                    warn = {
                        'code': 'DOC_FLOW_AGGREGATE_FIRST_ROW',
                        'fields': non_agg,
                        'group': bucket['split'],
                        'message': '合并分组中非聚合/非键字段取首行值: %s'
                                   % ','.join(non_agg),
                        'severity': 'warning',
                    }
                    entry_preview['warnings'] = [warn]
                    warnings.append(warn)
                aggregation_previews.append(entry_preview)
        # [S9-5-U1-04] 分组草稿 + summary + group_overrides 复算（零写入）
        from meta.core.doc_flow_workbench_contract import (
            build_target_fields, canonical_group_key,
        )
        two_level = bool(rule.get('target_line_bo'))
        split_key_fields = [str(k) for k in (rule.get('split_key') or [])]
        grouped = bool(two_level and split_key_fields)
        agg_by_key = {
            canonical_group_key(p.get('split_key_values') or {}): p
            for p in aggregation_previews
        } if grouped else {}
        group_buckets: Dict[str, Dict[str, Any]] = {}
        group_order: List[str] = []
        for entry in sim_entries:
            if not entry['allowed'] or not entry['condition']:
                continue
            if grouped:
                split_vals = {}
                for key in split_key_fields:
                    field_obj = source_obj.get_field(key)
                    split_vals[key] = (
                        (entry['values'] or {}).get(field_obj.id)
                        if field_obj is not None else None)
                group_key = canonical_group_key(split_vals)
            else:
                split_vals = {}
                group_key = 'row:%s' % entry['source_id']
            bucket = group_buckets.get(group_key)
            if bucket is None:
                bucket = {
                    'group_key': group_key,
                    'split_key_values': split_vals,
                    'source_ids': [],
                    'quantity_total': 0.0,
                    'fields': {},
                }
                group_buckets[group_key] = bucket
                group_order.append(group_key)
            bucket['source_ids'].append(entry['source_id'])
            bucket['quantity_total'] += _num(entry.get('quantity'))
            for preview in previews:
                if preview.get('source_id') == entry['source_id']:
                    for fid, value in (preview.get('fields') or {}).items():
                        bucket['fields'].setdefault(fid, value)
        head_fields_meta = (
            build_target_fields(rule.get('target_bo'), scope='head')
            if registry.get(rule.get('target_bo')) is not None else [])
        allowed_head_fields = sorted({
            f['field'] for f in head_fields_meta if f.get('editable')
        })
        override_issues = validate_workbench_payload(
            payload, rule, context='simulate', group_keys=group_order,
            allowed_head_fields=allowed_head_fields)
        if override_issues:
            self._raise_workbench_issues(override_issues)
        base_head = dict(target_data or {})
        overrides = {
            str(o.get('group_key')): o
            for o in (payload.get('group_overrides') or [])
            if isinstance(o, dict)
        }
        groups_out: List[Dict[str, Any]] = []
        for gk in group_order:
            bucket = group_buckets[gk]
            agg_match = agg_by_key.get(gk)
            target_fields = (
                dict(agg_match.get('target_fields') or {})
                if agg_match is not None else dict(bucket['fields']))
            group = {
                'group_key': gk,
                'split_key_values': bucket['split_key_values'],
                'source_ids': list(bucket['source_ids']),
                'row_count': len(bucket['source_ids']),
                'quantity_total': round(bucket['quantity_total'], 6),
                'target_fields': target_fields,
                'head': dict(base_head),
                'head_overrides': {},
                'excluded': False,
                'warnings': list(agg_match.get('warnings') or [])
                            if agg_match is not None else [],
            }
            override = overrides.get(gk)
            if override:
                head_override = override.get('head')
                if isinstance(head_override, dict) and head_override:
                    group['head'].update(head_override)
                    group['head_overrides'] = dict(head_override)
                if override.get('exclude') is True:
                    group['excluded'] = True
            groups_out.append(group)
        groups_by_key = {g['group_key']: g for g in groups_out}
        for gk, agg_preview in agg_by_key.items():
            agg_preview['group_key'] = gk
            agg_preview['excluded'] = bool(
                groups_by_key.get(gk, {}).get('excluded'))
        excluded_ids = {
            sid for g in groups_out if g['excluded'] for sid in g['source_ids']
        }
        if excluded_ids:
            for preview in previews:
                if preview.get('source_id') in excluded_ids:
                    preview['excluded'] = True
        included_groups = [g for g in groups_out if not g['excluded']]
        excluded_groups = [g for g in groups_out if g['excluded']]
        summary = {
            'group_count': len(groups_out),
            'included_group_count': len(included_groups),
            'excluded_group_count': len(excluded_groups),
            'row_count': sum(g['row_count'] for g in groups_out),
            'included_row_count': sum(g['row_count'] for g in included_groups),
            'excluded_row_count': sum(g['row_count'] for g in excluded_groups),
            'group_quantity_total': round(
                sum(g['quantity_total'] for g in groups_out), 6),
            'quantity_total': round(
                sum(g['quantity_total'] for g in included_groups), 6),
            'excluded_quantity_total': round(
                sum(g['quantity_total'] for g in excluded_groups), 6),
            'preview_count': len(previews),
            'warning_count': len(filtered_warnings) + len(warnings),
            'writes': 0,
        }
        return {
            'ok': True,
            'rule_id': rule.get('rule_id'),
            'source_bo': rule.get('source_bo'),
            'target_bo': rule.get('target_bo'),
            'target_line_bo': rule.get('target_line_bo') or '',
            'two_level': two_level,
            'mode': mode,
            'sort_by': sort_by,
            'aggregation': aggregation_decl,
            'aggregation_previews': aggregation_previews,
            'groups': groups_out,
            'summary': summary,
            'selection_conditions': selection,
            'hooks': hook_availability_map,
            'previews': previews,
            'issues': [],
            'warnings': filtered_warnings + warnings,
            'writes': 0,
        }

    # ------------------------------------------------------------------ 派生
    def derive(self, payload: Dict[str, Any],
               derived_by: str = "",
               trace_id: str = "") -> Dict[str, Any]:
        payload = payload or {}
        rule = self._require_rule(payload.get("rule_id"))
        from meta.services.doc_flow_permissions import check_rule_derive_permissions
        check_rule_derive_permissions(rule)
        raw_target = payload.get("target")
        if raw_target is not None and not isinstance(raw_target, dict):
            raise DocFlowServiceError(
                "DOC_FLOW_TARGET_MODE_INVALID",
                "target 必须是对象", 400)
        target = raw_target or {}
        mode = str(target.get("mode") or payload.get("mode") or "create").strip()
        two_level = bool(rule.get("target_line_bo"))

        if mode not in ("create", "append"):
            raise DocFlowServiceError(
                "DOC_FLOW_TARGET_MODE_INVALID",
                "target.mode 仅支持 create / append", 400)
        if mode == "append" and not two_level:
            raise DocFlowServiceError(
                "DOC_FLOW_TARGET_MODE_INVALID",
                "单表模式不支持追加，请使用 create", 400)
        if mode == "append" and target.get("id") in (None, ""):
            raise DocFlowServiceError(
                "DOC_FLOW_TARGET_MODE_INVALID",
                "append 模式必须提供目标单据 ID", 400)

        from meta.core.doc_flow_workbench_contract import (
            build_target_fields, canonical_group_key, validate_workbench_payload,
        )
        from meta.core.doc_flow_derive_engine import _read_source_fields
        contract_issues = validate_workbench_payload(payload, rule, context="derive")
        if contract_issues:
            self._raise_workbench_issues(contract_issues)

        raw_sources = payload.get("sources") or []
        if not isinstance(raw_sources, list) or not raw_sources:
            raise DocFlowServiceError(
                "DOC_FLOW_QTY_INVALID", "sources 不能为空", 400)

        normalized: List[Dict[str, Any]] = []
        seen = set()
        for raw in raw_sources:
            if not isinstance(raw, dict):
                raise DocFlowServiceError(
                    "DOC_FLOW_QTY_INVALID", "sources 元素必须是对象", 400)
            source_id = raw.get("source_id")
            if source_id in (None, ""):
                raise DocFlowServiceError(
                    "DOC_FLOW_SOURCE_NOT_FOUND", "source_id 不能为空", 404)
            source_item = raw.get("source_item") or ""
            key = (str(source_id), source_item)
            if key in seen:
                raise DocFlowServiceError(
                    "DOC_FLOW_DUPLICATE_SOURCE",
                    "同一源行重复出现: {0}/{1}".format(source_id, source_item), 400)
            seen.add(key)
            quantity = raw.get("quantity")
            if quantity is not None:
                quantity = _num(quantity)
                if not math.isfinite(quantity) or quantity <= 0:
                    raise DocFlowServiceError(
                        "DOC_FLOW_QTY_INVALID",
                        "quantity 必须是大于 0 的有限数", 400)
            normalized.append({"source_id": source_id,
                               "source_item": source_item,
                               "quantity": quantity})

        source_obj = registry.get(rule.get("source_bo"))
        target_obj = registry.get(rule.get("target_bo"))
        if source_obj is None or target_obj is None:
            raise DocFlowServiceError(
                "DOC_FLOW_RULE_INVALID", "源/目标 BO 未注册，无法派生", 409)

        # [S9-5-U3-04] 服务端分组（与 simulate 同口径），校验 group_overrides /
        # target.data 可编辑字段，校验先于写事务 → 失败零写入。
        split_key_fields = [str(k) for k in (rule.get("split_key") or [])]
        grouped = bool(two_level and split_key_fields)
        read_ids: List[str] = []
        for key in split_key_fields:
            field_obj = source_obj.get_field(key)
            if field_obj is not None and field_obj.id not in read_ids:
                read_ids.append(field_obj.id)
        source_group_keys: List[str] = []
        group_order: List[str] = []
        for item in normalized:
            if grouped:
                vals = _read_source_fields(
                    self.app_ds, source_obj.table_name, item["source_id"],
                    tuple(read_ids), source_obj)
                split_vals = {}
                for key in split_key_fields:
                    field_obj = source_obj.get_field(key)
                    split_vals[key] = (
                        (vals or {}).get(field_obj.id)
                        if field_obj is not None else None)
                group_key = canonical_group_key(split_vals)
            else:
                group_key = "row:%s" % item["source_id"]
            source_group_keys.append(group_key)
            if group_key not in group_order:
                group_order.append(group_key)

        head_editable = sorted({
            f["field"] for f in build_target_fields(
                rule.get("target_bo"), scope="head") if f.get("editable")
        })
        line_editable = (
            sorted({
                f["field"] for f in build_target_fields(
                    rule.get("target_line_bo"), scope="line")
                if f.get("editable")
            }) if two_level else list(head_editable))
        allowed_head = [] if mode == "append" else list(head_editable)
        if two_level:
            allowed_target = sorted(
                set(allowed_head) | set(line_editable))
        else:
            allowed_target = list(head_editable)
        override_issues = validate_workbench_payload(
            payload, rule, context="derive", group_keys=group_order,
            allowed_head_fields=allowed_head,
            allowed_target_fields=allowed_target)
        if override_issues:
            self._raise_workbench_issues(override_issues)

        target_data = (dict(target.get("data"))
                       if isinstance(target.get("data"), dict) else {})
        head_data: Dict[str, Any] = {}
        line_data: Dict[str, Any] = {}
        if two_level and mode != "append":
            for fid, value in target_data.items():
                if (fid in allowed_head
                        and target_obj.get_field(fid) is not None):
                    head_data[fid] = value
                else:
                    line_data[fid] = value
        else:
            line_data = dict(target_data)

        override_map: Dict[str, Dict[str, Any]] = {}
        for entry in payload.get("group_overrides") or []:
            if isinstance(entry, dict):
                override_map[str(entry.get("group_key"))] = entry
        excluded_keys = {
            gk for gk, entry in override_map.items()
            if entry.get("exclude") is True
        }

        kept: List[Dict[str, Any]] = []
        line_overrides: Dict[Any, Dict[str, Any]] = {}
        for item, group_key in zip(normalized, source_group_keys):
            if group_key in excluded_keys:
                continue
            kept.append(item)
            if line_data:
                line_overrides[str(item["source_id"])] = dict(line_data)
        if not kept:
            raise DocFlowServiceError(
                "DOC_FLOW_QTY_INVALID", "排除分组后没有可派生的源行", 400)

        group_head_overrides: Dict[str, Dict[str, Any]] = {}
        for group_key, entry in override_map.items():
            if group_key in excluded_keys:
                continue
            head_override = entry.get("head")
            if not isinstance(head_override, dict) or not head_override:
                continue
            if two_level and mode != "append":
                group_head_overrides[group_key] = dict(head_override)
            elif not two_level and group_key.startswith("row:"):
                sid = group_key[len("row:"):]
                merged = dict(line_overrides.get(sid) or line_data)
                merged.update(head_override)
                line_overrides[sid] = merged

        head_overrides: Optional[Dict[str, Any]] = None
        if mode == "append":
            head_overrides = {"id": target.get("id")}
        elif head_data:
            head_overrides = dict(head_data)

        with self.app_ds.transaction():
            self._validate_derive_preconditions(
                rule, kept, mode=mode, target_id=target.get("id"),
                source_obj=source_obj)
            self._assert_open_qty(rule, kept)
            try:
                batch = derive_batch(
                    self.app_ds, self.platform_ds, rule["rule_id"],
                    kept, head_overrides=head_overrides,
                    derived_by=derived_by,
                    line_overrides=line_overrides or None,
                    group_head_overrides=group_head_overrides or None)
            except Exception as exc:
                self._raise_mapped(exc)
        view = self._derive_view(rule, batch)
        if rule.get("origin_ref_fields") or str(
                rule.get("return_base_field") or "").strip():
            self._audit_doc_flow(
                "doc_flow.derive", rule, derived_by=derived_by,
                trace_id=trace_id,
                details={
                    "action": "return_forward",
                    "edge_kind": "normal",
                    "origin_ref_fields": rule.get("origin_ref_fields") or {},
                    "return_base_field": rule.get("return_base_field") or "",
                    "target_ids": list((view.get("target") or {}).get("ids") or []),
                    "writes": int((view.get("totals") or {}).get("written") or 0),
                    "idempotent": False,
                })
        self._emit_created_event(rule, view, trace_id, derived_by)
        return view

    def _audit_doc_flow(self, action: str, rule: Dict[str, Any], *,
                        derived_by: str, trace_id: str,
                        details: Dict[str, Any]) -> None:
        """[L25 U4-02/S9-2c] 审计复用 audit_logs：原边/新边/档位/锚/qty/pool/
        下游阻断/idempotent；审计失败只记日志，不阻断已提交业务。"""
        try:
            rows = self.platform_ds.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='audit_logs' LIMIT 1").fetchall()
            if not rows:
                return
            from meta.core.audit_service import write_business_audit
            extra = {
                "actor": derived_by or "",
                "tenant_id": _current_tenant_id() or 1,
                "rule_id": rule.get("rule_id"),
                "source_bo": rule.get("source_bo"),
                "target_bo": rule.get("target_bo"),
                "pool": rule.get("pool") or "default",
                "trace_id": trace_id or "",
            }
            extra.update(details or {})
            resource_id = str(
                extra.get("new_edge_id") or extra.get("target_id") or
                extra.get("rule_id") or "")
            write_business_audit(
                self.platform_ds, "doc_flow_edge", resource_id, action,
                user_id=derived_by or "", extra=extra)
        except Exception as exc:  # noqa: BLE001 - 审计不阻断业务
            logger.warning("[DocFlow] 审计写入失败（不阻断）: %s", exc)

    def _emit_created_event(self, rule: Dict[str, Any], view: Dict[str, Any],
                            trace_id: str, derived_by: str) -> None:
        """S4：派生提交成功后发 `doc_flow.created`（失败只记日志，不影响派生）。

        一期按目标单头建实例：取首个新建目标行 + `target.ids[0]` 作为事件主体，
        `row_count` 记录本次新建行数；纯幂等重放不发事件。
        """
        created = list(view.get("created") or [])
        if not created:
            return
        target_ids = list((view.get("target") or {}).get("ids") or [])
        event_payload = {
            "rule_id": rule.get("rule_id"),
            "source_bo": rule.get("source_bo"),
            "source_id": created[0].get("source_id"),
            "target_bo": rule.get("target_bo"),
            "target_id": target_ids[0] if target_ids else created[0].get("target_id"),
            "target_line_bo": rule.get("target_line_bo") or "",
            "row_count": len(created),
            "trace_id": trace_id or uuid.uuid4().hex,
        }
        try:
            from meta.core.workflow_trigger import start_runs_for_event
            start_runs_for_event(
                self.platform_ds, event_name="doc_flow.created",
                payload=event_payload, created_by=derived_by)
        except Exception as exc:  # noqa: BLE001 - 触发失败不得回滚业务派生
            logger.warning(
                "[DocFlow] doc_flow.created 事件触发失败（不影响派生）: %s", exc)

    def _validate_derive_preconditions(self, rule: Dict[str, Any],
                                       items: List[Dict[str, Any]], *,
                                       mode: str, target_id: Any,
                                       source_obj: Any) -> None:
        """[U3/S9-5] 写事务内按与 sources/query 同源逻辑复验前置条件。

        - pull(select)/append 复验 selection_conditions 表达式与类型映射；
        - append 额外按当前目标单头（DB 实值）复验 split_key 分组键一致性；
        - 未结量由 _assert_open_qty / 引擎负责；幂等重放仍交由引擎 7 元组判定。
        """
        selection_mode = (
            "append" if mode == "append"
            else ("select" if str(rule.get("direction") or "").strip().lower() == "pull"
                  else "push"))
        if selection_mode not in ("append", "select"):
            return
        expression = _selection_expression(rule, selection_mode, query=False)
        split_keys = [str(k) for k in (rule.get("split_key") or [])]
        field_map = rule.get("field_map") or {}
        if not isinstance(field_map, dict):
            field_map = {}
        check_head = bool(
            mode == "append" and split_keys and target_id not in (None, ""))
        if not expression and not check_head:
            return
        from meta.core.coercion import now_iso
        from meta.core.doc_flow_derive_engine import _read_source_fields
        from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
        all_ids = tuple(f.id for f in source_obj.get_persistent_fields())
        head_vals: Dict[str, Any] = {}
        if check_head:
            head_obj = registry.get(rule.get("target_bo"))
            if head_obj is not None:
                tgt_ids = []
                for src_fid in split_keys:
                    tgt_fid = str(field_map.get(src_fid, src_fid))
                    if (head_obj.get_field(tgt_fid) is not None
                            and tgt_fid not in tgt_ids):
                        tgt_ids.append(tgt_fid)
                if tgt_ids:
                    head_vals = _read_source_fields(
                        self.app_ds, head_obj.table_name, target_id,
                        tuple(tgt_ids), head_obj) or {}
        hooks = DocFlowMappingHooks(self.platform_ds)
        now = now_iso()
        for item in items:
            source_id = item.get("source_id")
            values = _read_source_fields(
                self.app_ds, source_obj.table_name, source_id, all_ids,
                source_obj) if all_ids else {}
            if expression:
                reason = _candidate_reject_reason(
                    rule, source_obj, values, mode=selection_mode,
                    expression=expression, hooks=hooks, now=now,
                    check_type=True)
                if reason:
                    raise DocFlowServiceError(
                        "DOC_FLOW_SELECTION_INVALID",
                        "上游行 %s 不满足选单/追加前置条件: %s"
                        % (source_id, reason), 409,
                        details={
                            "source_id": source_id,
                            "reason": reason,
                            "expression": expression,
                        })
            if head_vals:
                for src_fid in split_keys:
                    tgt_fid = str(field_map.get(src_fid, src_fid))
                    if tgt_fid not in head_vals:
                        continue
                    expected = head_vals.get(tgt_fid)
                    actual = (values or {}).get(src_fid)
                    if expected not in (None, "") and str(actual) != str(expected):
                        raise DocFlowServiceError(
                            "DOC_FLOW_HEAD_CONTEXT_MISMATCH",
                            HEAD_CONTEXT_MISMATCH_REASON, 409,
                            details={
                                "source_id": source_id,
                                "field": tgt_fid,
                                "expected": expected,
                                "actual": actual,
                            })

    def _assert_open_qty(self, rule: Dict[str, Any],
                         items: List[Dict[str, Any]]) -> None:
        obj, id_field, qty_field = self._source_meta(rule)
        pool = rule.get("pool") or "default"
        for item in items:
            sql, sql_params = apply_tenant_scope(
                "SELECT {0} FROM {1} WHERE {2} = ?".format(
                    qty_field.db_column, obj.table_name, id_field.db_column),
                [item["source_id"]], obj.table_name, data_source=self.app_ds)
            rows = self.app_ds.execute(sql, tuple(sql_params)).fetchall()
            if not rows:
                raise DocFlowServiceError(
                    "DOC_FLOW_SOURCE_NOT_FOUND",
                    "上游记录不存在: {0}".format(item["source_id"]), 404)
            total_qty = _num(rows[0][0])
            try:
                state = open_quantity(
                    self.app_ds, source_bo=rule.get("source_bo"),
                    source_id=item["source_id"],
                    source_item=item["source_item"],
                    source_qty=total_qty, pool=pool)
                item["quantity"] = resolve_quantity(
                    state, item["quantity"], source_id=item["source_id"],
                    source_item=item["source_item"])
            except ConversionQtyError as exc:
                raise DocFlowServiceError(
                    exc.code, exc.message, exc.status, exc.details) from exc

    def _raise_mapped(self, exc: Exception) -> None:
        code = getattr(exc, "code", "")
        mapped = _ENGINE_ERROR_MAP.get(code)
        if mapped is None:
            raise exc
        new_code, status = mapped
        message = getattr(exc, "message", None) or str(exc)
        raise DocFlowServiceError(new_code, message, status)

    def _derive_view(self, rule: Dict[str, Any], batch) -> Dict[str, Any]:
        created: List[Dict[str, Any]] = []
        replayed: List[Dict[str, Any]] = []
        for result in batch.results:
            entry = {
                "source_id": result.source_id,
                "source_item": result.source_item,
                "target_id": result.target_id,
                "target_item": result.target_item,
                "quantity": result.quantity,
                "edge_id": result.edge_id,
            }
            (replayed if result.replay else created).append(entry)
        return {
            "target": {"bo": rule.get("target_bo"), "ids": list(batch.heads)},
            "created": created,
            "replayed": replayed,
            "totals": {
                "requested": len(created) + len(replayed),
                "written": batch.total_edges,
                "replayed": batch.skipped_replays,
            },
        }

    # ------------------------------------------------------------------ 追溯
    def list_edges(self, source_bo: Optional[str] = None,
                   source_id: Any = None,
                   source_item: Optional[str] = None,
                   target_bo: Optional[str] = None,
                   target_id: Any = None,
                   expand: Any = False,
                   edge_ids: Any = None) -> Dict[str, Any]:
        ctx = _projection_config_context()
        tenant_id = _current_tenant_id() or 1
        has_source = bool(source_bo and source_id not in (None, ""))
        has_target = bool(target_bo and target_id not in (None, ""))

        # [S9 T2] edge_ids 精确下钻（互斥 scope 过滤；上限 200）
        if edge_ids not in (None, ""):
            if has_source or has_target:
                raise DocFlowServiceError(
                    "DOC_FLOW_EDGE_IDS_INVALID",
                    "edge_ids 与 source/target 过滤互斥", 400)
            if isinstance(edge_ids, str):
                raw_ids = edge_ids.split(",")
            elif isinstance(edge_ids, (list, tuple)):
                raw_ids = list(edge_ids)
            else:
                raw_ids = []
            parsed = []
            for item in raw_ids:
                text = str(item or "").strip()
                if text and text not in parsed:
                    parsed.append(text)
            if not parsed:
                raise DocFlowServiceError(
                    "DOC_FLOW_EDGE_IDS_INVALID",
                    "edge_ids 不能为空", 400)
            if len(parsed) > 200:
                raise DocFlowServiceError(
                    "DOC_FLOW_EDGE_IDS_INVALID",
                    "edge_ids 最多 200 个", 400)
            placeholders = ", ".join("?" * len(parsed))
            rows = self.app_ds.execute(
                "SELECT " + _projection_edge_select_sql() +
                " FROM doc_flow_edges WHERE tenant_id = ? AND id IN (" +
                placeholders + ") ORDER BY derived_at, id",
                tuple([tenant_id] + parsed),
            ).fetchall()
            items = [_project_flow_edge(_projection_row_to_edge(row),
                                        context=ctx) for row in rows]
            return {"items": items, "total": len(items)}

        if not has_source and not has_target:
            raise DocFlowServiceError(
                "DOC_FLOW_EDGE_FILTER_REQUIRED",
                "必须提供 source_bo+source_id 或 target_bo+target_id", 400)

        # [S9 T2] expand=true：复用 trace 的 scope 解析，返回头→行关联边
        if _parse_bool(expand):
            scope_bo = source_bo if has_source else target_bo
            scope_id = source_id if has_source else target_id
            scope = self._resolve_scope(scope_bo, scope_id)
            clauses: List[str] = []
            params: List[Any] = [tenant_id]
            for pair_bo, pair_ids in scope["pairs"]:
                if not pair_ids:
                    continue
                placeholders = ", ".join("?" * len(pair_ids))
                clauses.append(
                    "((source_bo = ? AND source_id IN ({0})) OR "
                    "(target_bo = ? AND target_id IN ({0})))".format(
                        placeholders))
                params.append(pair_bo)
                params.extend(pair_ids)
                params.append(pair_bo)
                params.extend(pair_ids)
            if clauses:
                rows = self.app_ds.execute(
                    "SELECT " + _projection_edge_select_sql() +
                    " FROM doc_flow_edges WHERE tenant_id = ? AND (" +
                    " OR ".join(clauses) + ") ORDER BY derived_at, id LIMIT ?",
                    tuple(params + [_PROJECTION_MAX_TRACE_EDGES + 1]),
                ).fetchall()
            else:
                rows = []
            edges_truncated = len(rows) > _PROJECTION_MAX_TRACE_EDGES
            if edges_truncated:
                rows = rows[:_PROJECTION_MAX_TRACE_EDGES]
            items = [_project_flow_edge(_projection_row_to_edge(row),
                                        context=ctx) for row in rows]
            if scope["expanded"]:
                scope_mode = "head_expanded"
            elif (scope["root_object"]
                  and scope["object"] != scope["root_object"]):
                scope_mode = "line_to_head"
            else:
                scope_mode = "direct"
            return {
                "items": items, "total": len(items),
                "expanded": scope["expanded"],
                "line_scope": {
                    "object": scope["line_object"],
                    "count": len(scope["line_ids"]),
                    "ids": scope["line_ids"],
                },
                "truncated": bool(scope["truncated"] or edges_truncated),
                "scope_mode": scope_mode,
            }

        where = ["tenant_id = ?"]
        params: List[Any] = [tenant_id]
        if has_source:
            where.extend(["source_bo = ?", "source_id = ?"])
            params.extend([source_bo, str(source_id)])
            if source_item is not None:
                where.append("source_item = ?")
                params.append(source_item)
        else:
            where.extend(["target_bo = ?", "target_id = ?"])
            params.extend([target_bo, str(target_id)])
        rows = self.app_ds.execute(
            "SELECT " + _projection_edge_select_sql() + " FROM doc_flow_edges"
            " WHERE " + " AND ".join(where) +
            " ORDER BY derived_at, id",
            tuple(params),
        ).fetchall()
        items = [_project_flow_edge(_projection_row_to_edge(row),
                                    context=ctx) for row in rows]
        return {"items": items, "total": len(items)}

    # -------------------------------------------------------------- 头→行追溯
    # [2026-11-12] 单端点追溯：请求 id 可以是单据头 id，也可以是行 id。
    # 解析规则只读 parent_object + hierarchy.parent_field（MetaObject 的
    # get_aggregate_root / get_aggregate_children / get_aggregate_parent_field），
    # 不读 doc_flow_rule.target_line_bo——规则层声明只是 P1 一致性 lint 的对象。

    def trace_records(self, bo: str, record_id: Any) -> Dict[str, Any]:
        """返回聚合后的上下游 + 展开信息（trace spec + S9 T1 trace v2 additive）。"""
        from meta.core.doc_flow_projection import TRACE_SCHEMA_VERSION
        ctx = _projection_config_context()
        tenant_id = _current_tenant_id() or 1
        scope = self._resolve_scope(bo, record_id)
        up_rows = self._query_trace_edges(scope["pairs"], "target", tenant_id)
        down_rows = self._query_trace_edges(scope["pairs"], "source", tenant_id)
        rows_by_id = self._load_trace_root_rows(up_rows + down_rows, tenant_id)
        upstream = self._aggregate_edges(
            up_rows, "source", context=ctx, rows_by_id=rows_by_id)
        downstream = self._aggregate_edges(
            down_rows, "target", context=ctx, rows_by_id=rows_by_id)
        if scope["expanded"]:
            scope_mode = "head_expanded"
        elif (scope["root_object"]
              and scope["object"] != scope["root_object"]):
            scope_mode = "line_to_head"
        else:
            scope_mode = "direct"
        external_up = list(upstream.get("external_items") or [])
        external_down = list(downstream.get("external_items") or [])
        return {
            "schema_version": TRACE_SCHEMA_VERSION,
            "legend": _projection_trace_legend(ctx),
            "scope_mode": scope_mode,
            "object": scope["object"],
            "root_object": scope["root_object"],
            "root_id": scope["root_id"],
            "upstream": upstream,
            "downstream": downstream,
            "external_relations": {
                "upstream": external_up,
                "downstream": external_down,
                "total": len(external_up) + len(external_down),
            },
            "expanded": scope["expanded"],
            "line_scope": {
                "object": scope["line_object"],
                "count": len(scope["line_ids"]),
                "ids": scope["line_ids"],
            },
            "truncated": scope["truncated"],
        }

    def _resolve_scope(self, bo: str, record_id: Any) -> Dict[str, Any]:
        """把「头 id 或行 id」解析为 [(对象, [id...])]，供边查询使用。"""
        obj = registry.get(bo)
        if obj is None:
            raise DocFlowServiceError(
                "DOC_FLOW_BO_NOT_FOUND", "对象不存在: {0}".format(bo), 404)
        rid = str(record_id)
        root = obj.get_aggregate_root()

        if root is None:
            # 非单据对象（主数据 / 架构链 / 无父行级）：退化为直接按 id 查
            return self._scope_payload(obj.id, "", "", [(obj.id, [rid])])
        if root.id != obj.id:
            head_id = self._head_id_of_line(obj, rid)
            if not head_id:
                # 历史脏数据：行反查不到头，仍按行直查，不报错
                return self._scope_payload(obj.id, root.id, "",
                                           [(obj.id, [rid])])
            rid = head_id

        payload = self._scope_payload(obj.id, root.id, rid,
                                      [(root.id, [rid])])
        children = root.get_aggregate_children()
        if not children:
            return payload

        pairs: List[Tuple[str, List[str]]] = [(root.id, [rid])]
        line_ids: List[str] = []
        line_object = ""
        remaining = _MAX_TRACE_LINES
        truncated = False
        for child in children:
            fk = child.get_aggregate_parent_field()
            id_field = child.get_field("id")
            if not fk or id_field is None or not child.table_name:
                logger.warning("聚合子对象缺少父字段/表名: %s", child.id)
                continue
            try:
                sql, sql_params = apply_tenant_scope(
                    "SELECT CAST({id_col} AS TEXT) FROM {table}"
                    " WHERE CAST({fk} AS TEXT) = ?".format(
                        id_col=id_field.db_column,
                        table=child.table_name, fk=fk),
                    [rid], child.table_name, data_source=self.app_ds)
                rows = self.app_ds.execute(sql, tuple(sql_params)).fetchall()
            except Exception:
                # 跨应用子表可能不在当前库（如未安装的服务应用），追溯降级跳过
                logger.warning("聚合子对象查询失败，已跳过: %s", child.id,
                               exc_info=True)
                continue
            child_ids = sorted({
                str(row[0]) for row in rows if row and row[0] not in (None, "")
            })
            if not child_ids:
                continue
            if len(child_ids) > remaining:
                child_ids = child_ids[:remaining]
                truncated = True
            if not child_ids:
                truncated = True
                break
            remaining -= len(child_ids)
            pairs.append((child.id, child_ids))
            line_ids.extend(child_ids)
            if not line_object:
                line_object = child.id

        if not line_ids:
            return payload
        payload.update({
            "pairs": pairs,
            "line_object": line_object,
            "line_ids": line_ids,
            "expanded": True,
            "truncated": truncated,
        })
        return payload

    @staticmethod
    def _scope_payload(object_id: str, root_object: str, root_id: str,
                       pairs: List[Tuple[str, List[str]]]) -> Dict[str, Any]:
        return {
            "object": object_id,
            "root_object": root_object,
            "root_id": root_id,
            "pairs": pairs,
            "line_object": "",
            "line_ids": [],
            "expanded": False,
            "truncated": False,
        }

    def _head_id_of_line(self, obj, rid: str) -> str:
        """行 id → 所属单据头 id；解析不到返回空串。"""
        fk = obj.get_aggregate_parent_field()
        id_field = obj.get_field("id")
        if not fk or id_field is None or not obj.table_name:
            return ""
        try:
            sql, sql_params = apply_tenant_scope(
                "SELECT CAST({fk} AS TEXT) FROM {table}"
                " WHERE CAST({id_col} AS TEXT) = ?".format(
                    fk=fk, table=obj.table_name, id_col=id_field.db_column),
                [rid], obj.table_name, data_source=self.app_ds)
            rows = self.app_ds.execute(sql, tuple(sql_params)).fetchall()
        except Exception:
            logger.warning("行对象反查单据头失败: %s", obj.id, exc_info=True)
            return ""
        if not rows or rows[0][0] in (None, ""):
            return ""
        return str(rows[0][0])

    def _query_trace_edges(self, pairs: List[Tuple[str, List[str]]],
                           side: str, tenant_id: int = 1
                           ) -> List[Dict[str, Any]]:
        """按 (对象, id 列表) 批量取边；side 取 'source' 或 'target'（RESERVED 注释保留）。"""
        groups: List[str] = []
        params: List[Any] = [tenant_id]
        for pair_bo, pair_ids in pairs:
            if not pair_ids:
                continue
            placeholders = ", ".join("?" * len(pair_ids))
            groups.append("({0}_bo = ? AND {0}_id IN ({1}))".format(
                side, placeholders))
            params.append(pair_bo)
            params.extend(pair_ids)
        if not groups:
            return []
        rows = self.app_ds.execute(
            "SELECT " + _projection_edge_select_sql() + " FROM doc_flow_edges"
            " WHERE tenant_id = ? AND (" + " OR ".join(groups) + ")"
            " ORDER BY derived_at, id LIMIT ?",
            tuple(params + [_MAX_TRACE_EDGES]),
        ).fetchall()
        return [_projection_row_to_edge(row) for row in rows]

    def _load_trace_root_rows(self, rows: List[Dict[str, Any]],
                              tenant_id: int) -> Dict[str, Dict[str, Any]]:
        """批量加载 reverses_edge_id 根边（供展示归并；单次查询，非 N+1）。"""
        id_map: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            edge_id = str(row.get("id") or "")
            if edge_id:
                id_map[edge_id] = row
        needed = sorted({
            str(row.get("reverses_edge_id") or "").strip()
            for row in rows
            if str(row.get("reverses_edge_id") or "").strip()
        } - set(id_map))
        if not needed:
            return id_map
        missing = needed[:_MAX_TRACE_EDGES]
        placeholders = ", ".join("?" * len(missing))
        result = self.app_ds.execute(
            "SELECT " + _projection_edge_select_sql() + " FROM doc_flow_edges"
            " WHERE tenant_id = ? AND id IN (" + placeholders + ")",
            tuple([tenant_id] + missing),
        ).fetchall()
        for row in result:
            item = _projection_row_to_edge(row)
            edge_id = str(item.get("id") or "")
            if edge_id:
                id_map.setdefault(edge_id, item)
        return id_map

    def _aggregate_edges(self, rows: List[Dict[str, Any]],
                         peer_prefix: str, *,
                         context: Optional[Dict[str, Any]] = None,
                         rows_by_id: Optional[Dict[str, Dict[str, Any]]] = None
                         ) -> Dict[str, Any]:
        ctx = context if context is not None else _projection_config_context()
        return _projection_aggregate_trace_edges(
            rows, peer_prefix, rows_by_id=rows_by_id, context=ctx)


    # ------------------------------------------------------------------ S9 只读
    def _authorize_metrics_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """租户上下文校验：缺省注入当前租户；显式跨租户拒绝。"""
        if not isinstance(payload, dict):
            raise DocFlowServiceError(
                "DOC_FLOW_METRIC_INVALID", "请求体必须是 JSON 对象", 400)
        data = dict(payload)
        current = _current_tenant_id() or 1
        raw = data.get("tenant_id")
        if raw in (None, ""):
            data["tenant_id"] = current
            return data
        try:
            tenant_id = int(raw)
        except (TypeError, ValueError):
            raise DocFlowServiceError(
                "DOC_FLOW_METRIC_INVALID", "tenant_id 必须是整数", 400)
        if tenant_id != current:
            raise DocFlowServiceError(
                "DOC_FLOW_FORBIDDEN", "跨租户访问被拒", 403,
                details={"tenant_id": tenant_id})
        return data

    def query_metrics(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """[S9-1] 通用累计指标只读查询（声明式元数据驱动，零写入）。"""
        from meta.core.doc_flow_metrics import DocFlowMetricsError, query_metrics
        data = self._authorize_metrics_payload(payload)
        try:
            return query_metrics(self.app_ds, data)
        except DocFlowMetricsError as error:
            raise DocFlowServiceError(
                error.code, error.message, error.status, error.details)

    def reversal_preview(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """[S9-1] 逆向预检（只读，零写入）。"""
        from meta.core.doc_flow_metrics import DocFlowMetricsError
        from meta.core.doc_flow_preview import reversal_preview
        from meta.services.doc_flow_permissions import (
            check_rule_derive_permissions,
        )
        data = self._authorize_metrics_payload(payload)
        rule_id = str(data.get("rule_id") or "").strip()
        if rule_id:
            rule = self._require_rule(rule_id)
            check_rule_derive_permissions(rule)
        try:
            return reversal_preview(self.app_ds, data)
        except DocFlowMetricsError as error:
            raise DocFlowServiceError(
                error.code, error.message, error.status, error.details)

    def returnable_preview(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """[S9-1] 退货正向可退量预检（只读，零写入）。"""
        from meta.core.doc_flow_metrics import DocFlowMetricsError
        from meta.core.doc_flow_preview import returnable_preview
        from meta.services.doc_flow_permissions import (
            check_rule_derive_permissions,
        )
        data = self._authorize_metrics_payload(payload)
        rule_id = str(data.get("rule_id") or "").strip()
        if rule_id:
            rule = self._require_rule(rule_id)
            check_rule_derive_permissions(rule)
        try:
            return returnable_preview(self.app_ds, data)
        except DocFlowMetricsError as error:
            raise DocFlowServiceError(
                error.code, error.message, error.status, error.details)

    # ------------------------------------------------------------------ 调整
    def adjust_preview(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """[L25 U4-02] 生单后调整预检（零写入）：退货/可退量走 returnable，
        其余走逆向预检。写路径未开放时 UI 仅展示本结果。"""
        payload = payload or {}
        action = str(payload.get("action") or "").strip().lower()
        if action in ("return", "returnable"):
            return self.returnable_preview(payload)
        return self.reversal_preview(payload)

    def adjust_apply(self, payload: Dict[str, Any], *,
                     derived_by: str = "",
                     trace_id: str = "") -> Dict[str, Any]:
        """[L25 U4-02] 调整命令：调增走 normal 派生，调减经结构化追加原语
        （red_ink/counter）与原边同事务；禁止 UPDATE 分配量。"""
        payload = dict(payload or {})
        rule_id = str(payload.get("rule_id") or "").strip()
        if not rule_id:
            raise DocFlowServiceError(
                "DOC_FLOW_RULE_NOT_FOUND", "缺少 rule_id", 404)
        rule = self._require_rule(rule_id)
        from meta.services.doc_flow_permissions import (
            check_rule_derive_permissions,
        )
        check_rule_derive_permissions(rule)
        edge_kind = str(rule.get("edge_kind") or "normal").strip() or "normal"
        action = str(payload.get("action") or "").strip().lower()
        if not action:
            action = "increase" if edge_kind == "normal" else "decrease"

        if action == "increase":
            if edge_kind != "normal":
                raise DocFlowServiceError(
                    "DOC_FLOW_ADJUST_ACTION_INVALID",
                    "调增仅适用于 edge_kind=normal 规则", 400)
            forward = dict(payload)
            for key in ("action", "reason", "force", "original_edge_id",
                        "edge_id", "tier", "edge_kind"):
                forward.pop(key, None)
            raw_t = forward.get("target")
            if isinstance(raw_t, dict):
                forward["target"] = {
                    k: v for k, v in raw_t.items() if k != "force"}
            view = self.derive(forward, derived_by=derived_by,
                               trace_id=trace_id)
            self._audit_doc_flow(
                "doc_flow.adjust_apply", rule, derived_by=derived_by,
                trace_id=trace_id,
                details={
                    "action": "increase",
                    "edge_kind": "normal",
                    "target_ids": list((view.get("target") or {}).get("ids") or []),
                    "writes": int((view.get("totals") or {}).get("written") or 0),
                    "idempotent": False,
                })
            return view

        if action not in ("decrease", "red_ink", "counter"):
            raise DocFlowServiceError(
                "DOC_FLOW_ADJUST_ACTION_INVALID",
                "调整动作非法: %r（仅 increase/decrease）" % action, 400)
        if edge_kind not in ("red_ink", "counter"):
            raise DocFlowServiceError(
                "DOC_FLOW_ADJUST_ACTION_INVALID",
                "调减需使用 edge_kind=red_ink/counter 的规则，当前=%s"
                % edge_kind, 400)
        requested_kind = str(payload.get("edge_kind") or "").strip()
        if requested_kind and requested_kind != edge_kind:
            raise DocFlowServiceError(
                "DOC_FLOW_ADJUST_ACTION_INVALID",
                "所选规则 edge_kind=%s 与请求 edge_kind=%s 不一致"
                % (edge_kind, requested_kind), 400)
        requested_tier = str(payload.get("tier") or "").strip().lower()
        if requested_tier:
            from meta.core.doc_flow_preview import _TIER_KINDS
            tier_spec = _TIER_KINDS.get(requested_tier)
            if tier_spec is None or tier_spec[1] != edge_kind:
                raise DocFlowServiceError(
                    "DOC_FLOW_ADJUST_ACTION_INVALID",
                    "档位 %s 与规则 edge_kind=%s 不匹配"
                    % (requested_tier, edge_kind), 400)

        raw_target = payload.get("target")
        target = raw_target if isinstance(raw_target, dict) else {}
        force = bool(payload.get("force") is True or target.get("force") is True)
        reason = str(payload.get("reason") or "").strip()
        if force and not reason:
            raise DocFlowServiceError(
                "DOC_FLOW_ADJUST_REASON_REQUIRED",
                "强冲（force=true）必须填写 reason", 400)

        orig_edge_id = str(
            payload.get("original_edge_id") or payload.get("edge_id")
            or "").strip()
        sources = payload.get("sources")
        if not isinstance(sources, list):
            sources = []
        if orig_edge_id:
            tenant_id = _current_tenant_id() or 1
            rows = self.app_ds.execute(
                "SELECT source_id, source_item, quantity, "
                "COALESCE(edge_kind, 'normal') FROM doc_flow_edges "
                "WHERE id = ? AND tenant_id = ?",
                (orig_edge_id, tenant_id)).fetchall()
            if not rows:
                raise DocFlowServiceError(
                    "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                    "原边不存在: %s" % orig_edge_id, 409)
            orig_kind = str(rows[0][3] or "normal")
            from meta.core.doc_flow_metrics import load_metric_config
            if orig_kind not in load_metric_config()["sign_by_edge_kind"]:
                raise DocFlowServiceError(
                    "DOC_FLOW_EXTERNAL_EDGE_NOT_ADJUSTABLE",
                    "非数量事实边不支持调整: edge_kind=%s" % orig_kind, 409,
                    details={"original_edge_id": orig_edge_id,
                             "edge_kind": orig_kind})
            if not sources:
                qty = payload.get("quantity")
                if qty is None:
                    qty = rows[0][2]
                sources = [{
                    "source_id": rows[0][0],
                    "source_item": rows[0][1] or "",
                    "quantity": _num(qty),
                }]
        if not sources:
            raise DocFlowServiceError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "调整命令必须提供 original_edge_id 或 sources", 409)
        if len(sources) != 1:
            raise DocFlowServiceError(
                "DOC_FLOW_GROUP_OVERRIDE_INVALID",
                "单次调整仅支持一条原边/一个源行", 400)
        src = sources[0] if isinstance(sources[0], dict) else {}
        source_id = src.get("source_id")
        if source_id in (None, ""):
            raise DocFlowServiceError(
                "DOC_FLOW_SOURCE_NOT_FOUND", "source_id 不能为空", 404)
        qty = _num(src.get("quantity") if src.get("quantity") is not None
                   else payload.get("quantity"))
        if not math.isfinite(qty) or qty <= 0:
            raise DocFlowServiceError(
                "DOC_FLOW_QTY_INVALID", "quantity 必须是大于 0 的有限数", 400)

        target_data: Dict[str, Any] = {}
        if isinstance(target.get("data"), dict):
            target_data.update(target["data"])
        if str(target.get("mode") or "").strip() == "append" \
                and target.get("id") not in (None, ""):
            target_data["id"] = target.get("id")
        elif target.get("id") not in (None, ""):
            target_data["id"] = target.get("id")
        if orig_edge_id:
            target_data["original_edge_id"] = orig_edge_id
        if force:
            target_data["force"] = True

        from meta.core.doc_flow_derive_engine import derive as engine_derive
        try:
            with self.app_ds.transaction():
                result = engine_derive(
                    self.app_ds, self.platform_ds, rule_id,
                    source_id, str(src.get("source_item") or ""), qty,
                    target_data=target_data,
                    derived_by=derived_by or "adjust")
        except Exception as exc:  # noqa: BLE001 - 错误码映射保留
            self._raise_mapped(exc)
            raise
        reversal = result.reversal or {}
        view = {
            "adjust": {
                "action": action,
                "rule_id": rule_id,
                "original_edge_id": (reversal.get("original_edge_id")
                                     or orig_edge_id),
                "edge_kind": reversal.get("edge_kind") or edge_kind,
                "new_edge_id": result.edge_id,
                "target_id": result.target_id,
                "replay": bool(result.replay),
                "biz_ref_type": reversal.get("biz_ref_type") or "",
                "biz_ref_id": reversal.get("biz_ref_id") or "",
                "forced": bool(reversal.get("forced")),
                "reason": reason if force else "",
                "downstream_blockers": reversal.get(
                    "downstream_blockers") or [],
                "quantity": qty,
            },
            "writes": 0 if result.replay else 1,
        }
        self._audit_doc_flow(
            "doc_flow.adjust_apply", rule, derived_by=derived_by,
            trace_id=trace_id,
            details={
                "action": action,
                "edge_kind": view["adjust"]["edge_kind"],
                "original_edge_id": view["adjust"]["original_edge_id"],
                "new_edge_id": view["adjust"]["new_edge_id"],
                "target_id": view["adjust"]["target_id"],
                "biz_ref_type": view["adjust"]["biz_ref_type"],
                "biz_ref_id": view["adjust"]["biz_ref_id"],
                "quantity": qty,
                "downstream_blockers": view["adjust"]["downstream_blockers"],
                "forced": view["adjust"]["forced"],
                "reason": view["adjust"]["reason"],
                "idempotent": bool(result.replay),
            })
        if not result.replay and result.target_id is not None:
            self._emit_created_event(
                rule,
                {"created": [{"source_id": source_id,
                              "target_id": result.target_id}],
                 "target": {"ids": [result.target_id]}},
                trace_id, derived_by)
        return view


# ─────────────────────────────────────────────────────────────────────────────
# 服务单例（启动期注入；API 与 BO Action handler 共用，避免反向 import）
# ─────────────────────────────────────────────────────────────────────────────

_service: Optional[DocFlowService] = None


def init_doc_flow_service(service: DocFlowService) -> None:
    """由 server / app_builder 在启动期注入单例。"""
    global _service
    _service = service


def get_doc_flow_service() -> DocFlowService:
    if _service is None:
        raise DocFlowServiceError(
            "DOC_FLOW_SERVICE_UNAVAILABLE", "单据流服务未初始化", 500)
    return _service