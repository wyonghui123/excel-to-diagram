# -*- coding: utf-8 -*-
"""[单据流 Phase 2] DOC_FLOW 批量派生引擎（拆合层：1:n 拆单 / n:1 合并）

调用契约（spec 2026-09-29-doc-flow-phase2-spec.md §6.1）::

    derive_batch(app_ds, platform_ds, rule_id, items,
                 head_overrides=None, derived_by="")

    items: [{"source_id": ..., "source_item": "", "quantity": ...}, ...]
           quantity 缺省 = 源行未结量（源行数量 − 同池已消耗）

统一算法（裁定 B：拆与合共用一份 split_key）::

    事务外（F5：规则与业务数据异库，规则读绝不纳入数据事务）
      0. 读规则 → status=active 校验；声明校验（split_key 字段存在、
         target_line_bo 已注册、明细行 FK 可解析）
    事务内（app_ds 单库，整批一个事务，全成/全败 —— 裁定 §6.3）
      1. 逐项预读源行（分组键 + 源数量），算默认派生量
      2. 分组：
         - 头行模式 + split_key → GROUP BY 分单键值
         - 头行模式 + 无 split_key → 每行自成一组（Phase 1 兼容）
         - 单表模式（target_line_bo 空）→ 逐项独立，无单头
      3. 逐组：建单头（= 首行分单键值 + head_overrides）→ 组内逐行 _derive_core
         （_derive_core 内部做幂等预查 + 建明细行 + 写边 + Σ 校验）
    任一失败 → 异常上抛 → 整批回滚（不留"单据半成品"）

关键裁定:
- **裁定 C**（头行 FK 三级解析）：规则 ``head_fk_field`` > 明细行字段的
  ``semantics.parent_key`` > 命名约定 ``{头BO}_id`` / ``parent_id``；
  三级皆失败 → ``HEAD_FK_NOT_FOUND``（显式报错，不静默）。
- **幂等重放**：``head_overrides`` 含 ``id`` = 挂既有单头（attach）。此时逐行
  走 (源, 单头, 规则) 宽松幂等键，整批重放 → 零新增 + ``skipped_replays`` 计数；
  不含 ``id`` = create 模式（每组建新单头，天然无重放）。
- **不用 DeepInsertEngine**：深插引擎会触发规则引擎/审计/拦截器链，与派生语义
  无关；本引擎在 ``app_ds.transaction()`` 内直写（同 Phase 1 裁定）。

对应方案: docs/superpowers/specs/2026-09-29-doc-flow-phase2-spec.md §5/§6
          docs/superpowers/specs/2026-09-29-doc-flow-phase1-spec.md §6
"""
from __future__ import annotations

import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from meta.core.doc_flow_derive_engine import (
    DeriveResult, DocFlowDeriveError, _consumed_in_pool, _derive_core, _num,
    _read_source_fields, _row_exists,
)
from meta.core.coercion import now_iso

logger = logging.getLogger(__name__)

#: 头行模式下明细行指向单头的外键命名约定（裁定 C 三级解析的第 ③ 级）
_FK_NAME_CONVENTIONS = ("parent_id",)


@dataclass
class BatchDeriveResult:
    """derive_batch 执行结果（整批一个事务的汇总）。"""

    heads: List[Any] = field(default_factory=list)          # 单头 ID（单表模式 = 目标行 ID）
    total_edges: int = 0                                    # 本批新增边数
    skipped_replays: int = 0                                # 幂等命中的行数
    per_item_open_qty: List[float] = field(default_factory=list)
    results: List[DeriveResult] = field(default_factory=list)
    #: [L25 S7] 聚合/非键字段取首行等告警（simulate/调用方可解释）
    warnings: List[Dict[str, Any]] = field(default_factory=list)


# ─────────────────────────────────────────────────────────────────────────────
# 内部：头行 FK 解析 / 单头建行 / 分组
# ─────────────────────────────────────────────────────────────────────────────

def _resolve_head_fk(rule: Dict[str, Any], line_obj, head_obj) -> str:
    """解析明细行指向单头的外键列（裁定 C 三级，返回 db_column）。

    ① 规则显式声明 ``head_fk_field``；② 明细行字段 ``semantics.parent_key``；
    ③ 命名约定 ``{头BO}_id`` / ``parent_id``。三级皆无 → HEAD_FK_NOT_FOUND。
    """
    declared = (rule.get("head_fk_field") or "").strip()
    if declared:
        f = line_obj.get_field(declared)
        if f is None:
            raise DocFlowDeriveError(
                "HEAD_FK_NOT_FOUND",
                f"明细行 BO '{line_obj.id}' 缺少规则声明的外键字段 '{declared}'"
                "（head_fk_field 声明有误）",
            )
        return f.db_column

    for f in line_obj.get_persistent_fields():
        if getattr(f.semantics, "parent_key", False):
            return f.db_column

    for cand in ("{0}_id".format(head_obj.id),) + _FK_NAME_CONVENTIONS:
        f = line_obj.get_field(cand)
        if f is not None:
            return f.db_column

    raise DocFlowDeriveError(
        "HEAD_FK_NOT_FOUND",
        "明细行 BO '{0}' 无法解析指向单头 '{1}' 的外键列："
        "请在规则声明 head_fk_field，或在明细行字段标注 semantics.parent_key，"
        "或使用命名约定 '{1}_id' / 'parent_id'".format(line_obj.id, head_obj.id),
    )


def _read_item_context(app_ds, source_obj, rule, split_key, source_id,
                       extra_fields=()) -> Tuple[Tuple, float, Dict[str, Any]]:
    """读一项源行的 (分组键值 tuple, 源行数量, 原始值字典)。"""
    field_ids = tuple(set(split_key) | {rule["source_qty_field"]}
                      | set(extra_fields or ()))
    vals = _read_source_fields(
        app_ds, source_obj.table_name, source_id, field_ids, source_obj
    )
    key = tuple(vals.get(fid) for fid in split_key)
    return key, _num(vals.get(rule["source_qty_field"])), vals


def _sort_prepared(prepared: List[tuple], sort_specs: List[Dict[str, Any]],
                   source_obj) -> List[tuple]:
    """[S7-03] 按 sort_by 稳定排序（空值置后；多键逐层逆序稳定排序）。"""
    ordered = list(prepared)
    for spec in reversed(sort_specs):
        field_obj = source_obj.get_field(str(spec.get("field") or ""))
        if field_obj is None:
            continue
        fid = field_obj.id
        reverse = str(spec.get("direction") or "asc").lower() == "desc"

        def _key(entry, _fid=fid):
            vals = entry[4] if len(entry) > 4 else {}
            value = vals.get(_fid)
            return (value is None or value == "", value if value is not None else "")

        ordered.sort(key=_key, reverse=reverse)
    return ordered


def _aggregate_values(group: List[tuple], source_obj, agg_spec: Dict[str, Any]
                      ) -> Dict[str, Any]:
    """按 aggregation 声明对分组源值执行 sum/avg/count/min/max/join。"""
    out: Dict[str, Any] = {}
    for target_fid, spec in agg_spec.items():
        spec = spec or {}
        op = str(spec.get("op") or "").lower()
        src_name = str(spec.get("source_field") or "").strip()
        src_fid = None
        if src_name:
            field_obj = source_obj.get_field(src_name)
            src_fid = field_obj.id if field_obj is not None else src_name
        raw_values = [(entry[4] or {}).get(src_fid) for entry in group] \
            if src_fid else []
        if op == "count":
            out[target_fid] = (len(group) if not src_fid else
                               sum(1 for v in raw_values
                                   if v is not None and str(v).strip() != ""))
            continue
        numbers = []
        for value in raw_values:
            if value in (None, ""):
                continue
            try:
                numbers.append(float(value))
            except (TypeError, ValueError):
                numbers = []
                break
        if op == "sum":
            out[target_fid] = sum(numbers) if numbers else 0.0
        elif op == "avg":
            out[target_fid] = (sum(numbers) / len(numbers)) if numbers else 0.0
        elif op == "min":
            vals = [v for v in raw_values if v not in (None, "")]
            if numbers:
                out[target_fid] = min(numbers)
            else:
                out[target_fid] = min(vals) if vals else None
        elif op == "max":
            vals = [v for v in raw_values if v not in (None, "")]
            if numbers:
                out[target_fid] = max(numbers)
            else:
                out[target_fid] = max(vals) if vals else None
        elif op == "join":
            sep = str(spec.get("separator") or "")
            out[target_fid] = sep.join(
                str(v) for v in raw_values if v not in (None, ""))
    return out


def _group_by_key(prepared: List[tuple]) -> List[Tuple[Tuple, List[tuple]]]:
    """按分单键值分组，保持首次出现顺序（拆单结果稳定、可预期）。"""
    buckets: "OrderedDict[Tuple, List[tuple]]" = OrderedDict()
    for entry in prepared:
        buckets.setdefault(entry[1], []).append(entry)
    return list(buckets.items())


def _create_head(app_ds, head_obj, rule, key, head_overrides, now) -> Any:
    """建单头（同事务直写）：首行分单键值（经 field_map 改名）+ head_overrides。

    分单键字段**自动**进入头映射（spec §5.2），无需在 field_map 重复声明为头字段。
    """
    row_data: Dict[str, Any] = {}
    field_map = rule.get("field_map") or {}
    for idx, src_fid in enumerate(rule.get("split_key") or []):
        tgt_fid = field_map.get(src_fid, src_fid)
        f = head_obj.get_field(tgt_fid)
        if f is not None:
            row_data[f.db_column] = key[idx]
    for fid, value in head_overrides.items():
        if fid == "id":
            continue
        f = head_obj.get_field(fid)
        if f is not None:
            row_data[f.db_column] = value
    for audit_col in ("created_at", "updated_at"):
        f = head_obj.get_field(audit_col)
        if f is not None and f.db_column not in row_data:
            row_data[f.db_column] = now
    head_id = app_ds.insert(head_obj.table_name, row_data)
    if head_id is None:
        raise DocFlowDeriveError(
            "CREATE_TARGET_FAILED", f"单头写入失败: {head_obj.table_name}"
        )
    return head_id


# ─────────────────────────────────────────────────────────────────────────────
# 对外入口
# ─────────────────────────────────────────────────────────────────────────────

def _line_override_for(line_overrides: Optional[Dict[Any, Any]], source_id: Any,
                       source_item: str) -> Dict[str, Any]:
    """取源行级目标字段覆盖（键支持 ``(source_id, source_item)`` / ``source_id``）。"""
    if not line_overrides:
        return {}
    for key in ((str(source_id), source_item), str(source_id)):
        value = line_overrides.get(key)
        if isinstance(value, dict):
            return dict(value)
    return {}


def derive_batch(app_ds, platform_ds, rule_id: str, items: List[Dict[str, Any]],
                 head_overrides: Optional[Dict[str, Any]] = None,
                 derived_by: str = "",
                 line_overrides: Optional[Dict[Any, Any]] = None,
                 group_head_overrides: Optional[Dict[str, Any]] = None,
                 ) -> BatchDeriveResult:
    """批量派生（拆/合统一入口；整批一个事务，全成/全败）。

    Args:
        app_ds: 源/目标/边所在的同一应用库数据源（F5 同库前提）
        platform_ds: 平台库数据源（读 doc_flow_rule；事务之外）
        rule_id: 复制规则 ID（须 status=active）
        items: 待派生项列表 ``[{"source_id", "source_item", "quantity"}]``；
            ``quantity`` 缺省 = 源行未结量
        head_overrides: 单头静态覆盖（字段 ID → 值）；
            含 ``id`` = attach 既有单头（幂等重放），不含 = 每组建新单头
        derived_by: 派生执行者（写边 derived_by）
        line_overrides: 行级目标字段覆盖（字段 ID → 值），按源行键匹配
        group_head_overrides: 按服务端分组键（``canonical_group_key`` / ``row:<id>``）
            追加的单头覆盖（仅头行模式生效，优先级高于 ``head_overrides``）

    Returns:
        BatchDeriveResult

    Raises:
        DocFlowDeriveError: BATCH_EMPTY / RULE_NOT_FOUND / RULE_DEPRECATED /
            BO_NOT_REGISTERED / SOURCE_QTY_FIELD_MISSING /
            SPLIT_KEY_FIELD_MISSING / TARGET_LINE_BO_MISSING / HEAD_FK_NOT_FOUND /
            SOURCE_ROW_NOT_FOUND / TARGET_ROW_NOT_FOUND / INVALID_QUANTITY /
            OVER_DERIVE（后四者由 _derive_core 逐行抛出）
    """
    from meta.core.rule_provider import get_doc_flow_rule as get_rule
    from meta.core.models import registry
    from meta.core.doc_flow_workbench_contract import canonical_group_key

    if not items:
        raise DocFlowDeriveError("BATCH_EMPTY", "批量派生的 items 为空")

    head_overrides = dict(head_overrides or {})
    line_overrides = dict(line_overrides or {})
    group_head_overrides = dict(group_head_overrides or {})

    # ── 事务外：规则 + BO 元数据 + 声明校验（F5：规则读绝不纳入数据事务）──
    rule = get_rule(platform_ds, rule_id)
    if rule is None:
        raise DocFlowDeriveError("RULE_NOT_FOUND", f"规则不存在: {rule_id}")
    if rule["status"] != "active":
        raise DocFlowDeriveError(
            "RULE_DEPRECATED",
            f"规则 '{rule_id}' 已停用（deprecated 停新不禁旧，历史边不受影响）",
        )
    # [L25 S9-2c 收口] 逆向规则不走正向批量派生（防绕过结构化追加原语写 normal 边）
    edge_kind = str(rule.get("edge_kind") or "normal").strip() or "normal"
    if edge_kind != "normal":
        raise DocFlowDeriveError(
            "DOC_FLOW_REVERSAL_BATCH_UNSUPPORTED",
            "规则 '%s' 的 edge_kind=%s 不支持批量派生/正向 /derive；"
            "红字/部分冲销须经 /api/v2/doc-flow/adjust/apply 按原边逐条追加"
            % (rule_id, edge_kind),
        )

    source_obj = registry.get(rule["source_bo"])
    head_obj = registry.get(rule["target_bo"])
    missing_bo = [
        bo for bo, obj in ((rule["source_bo"], source_obj),
                           (rule["target_bo"], head_obj)) if obj is None
    ]
    if missing_bo:
        raise DocFlowDeriveError("BO_NOT_REGISTERED", f"BO 未注册: {missing_bo}")
    if source_obj.get_field(rule["source_qty_field"]) is None:
        raise DocFlowDeriveError(
            "SOURCE_QTY_FIELD_MISSING",
            f"源 BO '{source_obj.id}' 缺少数量字段 '{rule['source_qty_field']}'",
        )

    split_key = list(rule.get("split_key") or [])
    for fid in split_key:
        if source_obj.get_field(fid) is None:
            raise DocFlowDeriveError(
                "SPLIT_KEY_FIELD_MISSING",
                f"源 BO '{source_obj.id}' 缺少分单键字段 '{fid}'"
                "（规则的 split_key 声明有误）",
            )
    # [S7-03/04] 排序与合并聚合声明校验（运行期 fail-closed；发布期另有静态校验）
    sort_by = [dict(s) for s in (rule.get("sort_by") or [])
               if isinstance(s, dict)]
    for spec in sort_by:
        if source_obj.get_field(str(spec.get("field") or "")) is None:
            raise DocFlowDeriveError(
                "DOC_FLOW_RULE_INVALID",
                "sort_by 字段不在源 BO: %r" % spec.get("field"))
        if str(spec.get("direction") or "asc").lower() not in ("asc", "desc"):
            raise DocFlowDeriveError(
                "DOC_FLOW_RULE_INVALID",
                "sort_by direction 仅支持 asc/desc")
    aggregation = (rule.get("aggregation")
                   if isinstance(rule.get("aggregation"), dict) else {})
    agg_source_fields = set()
    if aggregation:
        if not split_key:
            raise DocFlowDeriveError(
                "DOC_FLOW_RULE_INVALID",
                "aggregation 需同时声明 split_key 分组键")
        for tfid, spec in aggregation.items():
            spec = spec if isinstance(spec, dict) else {}
            op = str(spec.get("op") or "").lower()
            if op not in ("sum", "avg", "count", "min", "max", "join"):
                raise DocFlowDeriveError(
                    "DOC_FLOW_RULE_INVALID",
                    "aggregation[%s] op 非法: %r" % (tfid, op))
            if op != "count":
                sf = str(spec.get("source_field") or "").strip()
                field_obj = source_obj.get_field(sf) if sf else None
                if field_obj is None:
                    raise DocFlowDeriveError(
                        "DOC_FLOW_RULE_INVALID",
                        "aggregation[%s] source_field 不在源 BO: %r"
                        % (tfid, sf))
                agg_source_fields.add(field_obj.id)
            if op == "join" and not str(spec.get("separator") or ""):
                raise DocFlowDeriveError(
                    "DOC_FLOW_RULE_INVALID",
                    "aggregation[%s] join 必须声明 separator" % tfid)
    sort_field_ids = {
        source_obj.get_field(str(s.get("field"))).id for s in sort_by
    } | agg_source_fields

    line_bo = (rule.get("target_line_bo") or "").strip()
    two_level = bool(line_bo)
    if two_level:
        line_obj = registry.get(line_bo)
        if line_obj is None:
            raise DocFlowDeriveError(
                "TARGET_LINE_BO_MISSING", f"明细行 BO 未注册: {line_bo}"
            )
        fk_column = _resolve_head_fk(rule, line_obj, head_obj)
    else:
        line_obj, fk_column = head_obj, None

    attach_head_id = head_overrides.get("id")
    now = now_iso()

    with app_ds.transaction():
        # ── 1. 逐项预读（分组键/排序键/聚合源字段 + 源数量），默认量 = 未结量 ─
        prepared = []
        for item in items:
            source_id = item.get("source_id")
            source_item = item.get("source_item", "") or ""
            key, source_qty, _vals = _read_item_context(
                app_ds, source_obj, rule, split_key, source_id,
                extra_fields=sort_field_ids,
            )
            qty = item.get("quantity")
            if qty is None:
                consumed = _consumed_in_pool(
                    app_ds, source_obj.id, source_id, source_item, rule["pool"]
                )
                qty = source_qty - consumed
            prepared.append((item, key, source_qty, _num(qty), _vals))

        if sort_by:
            prepared = _sort_prepared(prepared, sort_by, source_obj)

        # ── 2. 分组 ───────────────────────────────────────────────────────
        if two_level and split_key:
            groups = _group_by_key(prepared)
        else:
            groups = [(None, [p]) for p in prepared]

        # ── 3. 逐组建单头 → 逐行派生（aggregation 时组内合并到同一目标行）──
        heads: List[Any] = []
        results: List[DeriveResult] = []
        warnings: List[Dict[str, Any]] = []
        for key, group in groups:
            if two_level:
                if attach_head_id is not None:
                    head_id = attach_head_id
                    if not _row_exists(app_ds, head_obj.table_name, head_id):
                        raise DocFlowDeriveError(
                            "TARGET_ROW_NOT_FOUND",
                            f"单头不存在: {head_obj.id}.id={head_id}",
                        )
                else:
                    group_head = dict(head_overrides)
                    if split_key:
                        override_key = canonical_group_key({
                            fid: key[idx] for idx, fid in enumerate(split_key)
                        })
                    else:
                        override_key = "row:%s" % group[0][0].get("source_id")
                    override_head = group_head_overrides.get(override_key)
                    if isinstance(override_head, dict):
                        group_head.update(override_head)
                    head_id = _create_head(
                        app_ds, head_obj, rule, key, group_head, now
                    )
                if head_id not in heads:
                    heads.append(head_id)
                line_target_data: Dict[str, Any] = {}
            else:
                head_id = None
                line_target_data = dict(head_overrides)

            group_line_id = None
            for item, _key, _sq, qty, _vals in group:
                item_source_id = item.get("source_id")
                item_source_item = item.get("source_item", "") or ""
                if two_level:
                    row_target_data = _line_override_for(
                        line_overrides, item_source_id, item_source_item)
                else:
                    row_target_data = dict(line_target_data)
                    row_target_data.update(_line_override_for(
                        line_overrides, item_source_id, item_source_item))
                res = _derive_core(
                    app_ds, rule, source_obj, line_obj,
                    item_source_id, item_source_item,
                    qty, row_target_data, derived_by, now,
                    fk_column=fk_column,
                    fk_value=head_id,
                    edge_target_bo=head_obj.id if two_level else None,
                    edge_target_id=head_id if two_level else None,
                    exact_idem=not two_level,
                    platform_ds=platform_ds,
                    force_target_id=group_line_id if aggregation else None,
                )
                if res.applied and not two_level and res.target_id not in heads:
                    heads.append(res.target_id)
                results.append(res)
                if aggregation and res.applied and group_line_id is None:
                    group_line_id = res.target_id

            # ── 3.5 [S7-04] 分组聚合写入 + 数量守恒（不隐式调尾差） ────────
            if aggregation and group_line_id is not None:
                agg_vals = _aggregate_values(group, source_obj, aggregation)
                db_values: Dict[str, Any] = {}
                for tfid, value in agg_vals.items():
                    field_obj = line_obj.get_field(tfid)
                    if field_obj is None:
                        raise DocFlowDeriveError(
                            "DOC_FLOW_RULE_INVALID",
                            "aggregation 目标字段不在目标 BO: %r" % tfid)
                    db_values[field_obj.db_column] = value
                if db_values:
                    updated = app_ds.update(
                        line_obj.table_name, group_line_id, db_values)
                    if updated is False:
                        raise DocFlowDeriveError(
                            "TARGET_ROW_NOT_FOUND",
                            "aggregation 写入目标行失败: %s.%s"
                            % (line_obj.table_name, group_line_id))
                qty_field = (line_obj.get_field(
                    str(rule.get("target_qty_field") or "").strip())
                    or line_obj.get_field("quantity")
                    or line_obj.get_field("qty"))
                if qty_field is not None:
                    rows = app_ds.execute(
                        "SELECT %s FROM %s WHERE id = ?"
                        % (qty_field.db_column, line_obj.table_name),
                        (group_line_id,)).fetchall()
                    actual_qty = _num(rows[0][0]) if rows else 0.0
                    expected_qty = sum(_num(e[3]) for e in group)
                    if abs(actual_qty - expected_qty) > 1e-6:
                        raise DocFlowDeriveError(
                            "DOC_FLOW_QTY_CONSERVATION_VIOLATION",
                            "分组聚合数量不守恒: 目标行 %s=%s，组内派生量合计 %s"
                            "（请用 aggregation 对目标数量字段声明 sum，"
                            "禁止隐式调差）"
                            % (qty_field.id, actual_qty, expected_qty))
                if len(group) > 1:
                    agg_target_ids = set(aggregation)
                    mapped = []
                    try:
                        plan = __import__(
                            "meta.core.doc_flow_derive_engine", fromlist=[
                                "build_mapping_plan"]).build_mapping_plan(
                            rule, source_obj, line_obj)
                        mapped = list(plan.get("target_field_ids") or [])
                    except Exception:  # noqa: BLE001
                        mapped = []
                    first_row_fields = [
                        fid for fid in mapped
                        if fid not in agg_target_ids and fid not in split_key
                    ]
                    if first_row_fields:
                        warnings.append({
                            "code": "DOC_FLOW_AGGREGATE_FIRST_ROW",
                            "message": "非聚合/非分组字段按分组首行取值: %s"
                                       % ",".join(first_row_fields),
                            "fields": first_row_fields,
                        })

        return BatchDeriveResult(
            heads=heads,
            total_edges=sum(1 for r in results if r.applied and not r.replay),
            skipped_replays=sum(1 for r in results if r.replay),
            per_item_open_qty=[r.open_qty for r in results],
            results=results,
            warnings=warnings,
        )