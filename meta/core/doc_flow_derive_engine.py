# -*- coding: utf-8 -*-
"""[单据流 Phase 1] DOC_FLOW 派生引擎（同库同事务闭环）

调用契约（spec 2026-09-29 §6.2）::

    derive(app_ds, platform_ds, rule_id, source_id, source_item=...,
           quantity=..., target_data={...}, derived_by=...)

单事务管线（F5：app_ds 单库，绝不跨库；[L25 S5] 顺序为 spec §4.3 唯一真源）::

    BEGIN
      1. check   源行存在 + 数量充足性（Σ 校验兜底，见下）
      2. hook    check_hook（若声明，只读校验；拒绝 → 零写入）
      3. map     字段映射：引用类 *_id + copied_fields 直拷 + field_map
                 + transform/lookup_ref + target_data + 数量派生
      4. hook    form_services（S7 预留顺序位）→ map_hook（白名单复验覆盖）
      5. create  写目标单行（直写 INSERT——不复用 _do_create，见"实现裁定"）
      6. edge    写边（7 元组 + quantity + rule_id + derived_at/by，status=active）
      7. Σ 校验  active 正向 − active 红字 ≤ 源行数量，违反 → 整体回滚
      8. hook    create_hook（目标行存在后事务内 patch；失败 → 整体回滚）
    COMMIT

实现裁定（对 spec §6.2/§6.3 的落地细化，已记入 spec v1.1）:
- **直写目标行**：_do_create 绑定 ActionExecutor 实例与请求上下文（规则引擎/
  审计 v2/写守卫），且其事务边界（self.ds）与引擎入参 app_ds 未必同库——
  同事务要求下由引擎直写 INSERT；权限校验在入口 Action 层完成，审计由
  边表 derived_at/by + 目标行审计字段承担。
- **两种模式**：
  - create 模式（target_data 不含 id）：新建目标单行 → 一源行可多次部分派生
    （对应 SAP 分批交货，多条边合法）；
  - attach 模式（target_data 含 id）：挂到既有目标单 → 7 元组幂等重放安全
    （同 7 元组重复调用返回既有边、零新增、不报错，spec §6.3）。
- **幂等优先于写**：attach 模式在事务内先查 7 元组，命中即返回——目标行与
  边都不会重复；create 模式目标身份是新生成的，天然无重放。
- **红字分支一次写对**：Σ 公式内建 quantity_sign 分支，Phase 1 恒 normal、
  quantity 必须 > 0（红字/负数是 Phase 2 冲销引擎的专用入口）。
- **池隔离**：Σ 聚合按 rule.pool 过滤（主文档 §3.4 v1.4 多池修订）——
  异池规则的消耗互不串扰。

对应方案: docs/superpowers/specs/2026-09-08-doc-flow-quantity-semantics.md §3 / §6.5
          docs/superpowers/specs/2026-09-29-doc-flow-phase1-spec.md §6
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from meta.core.coercion import now_iso
from meta.core.doc_flow_identity import encode_doc_line, encode_document

logger = logging.getLogger(__name__)

#: 浮点比较容差（Σ 校验用，REAL 精度兜底）
_QTY_EPSILON = 1e-9

#: 永不从源行直拷的字段：status 属下游独立单据自身状态机（重置为初始态）；
#: line_no 由下游重新编号；remark 是本次业务备注；source_line_id 是多态溯源
#: 锚点，正确来源是 doc_flow_edges，而非上游行。
_COPY_NEVER = frozenset({"status", "line_no", "remark", "source_line_id"})

#: 统一审计字段：元数据模型统一存储，保持从源行拷贝（D4 决定，不改派生时刻）
_COPY_AUDIT = frozenset({"created_at", "updated_at"})

#: 边表物理表名（统一定义见 doc_flow_schema）
DOC_FLOW_EDGES_TABLE = "doc_flow_edges"


class DocFlowDeriveError(Exception):
    """派生失败（带稳定错误码，供上层 API/测试断言）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class DeriveResult:
    """derive 执行结果。"""

    edge_id: str
    target_id: Any
    replay: bool          # True = 幂等重放命中既有边（零新增）
    source_qty: float
    consumed_qty: float
    open_qty: float
    source_id: Any = None
    source_item: str = ""
    target_item: str = ""
    quantity: float = 0.0
    #: [M4 2026-11-16] 规则级 condition 不成立 ⇒ applied=False（不写边、不消耗池）
    applied: bool = True
    #: [M4 2026-11-16] 字段级钩子错误（transform / lookup），不阻断整行
    errors: List[Dict[str, Any]] = field(default_factory=list)
    #: [L25 S5] 本次派生执行的 code hook 追踪（check/map/create）
    hooks: List[Dict[str, Any]] = field(default_factory=list)
    #: [L25 S7-05] 有序表单服务逐步骤前后变化
    forms: List[Dict[str, Any]] = field(default_factory=list)
    #: [L25 S9-2c] 红字/部分冲销结构化事实（含原边/档位/业务锚/阻断与否）
    reversal: Optional[Dict[str, Any]] = None
    #: [L25 S9-3] 退货正向来源守卫结果（原单行/基准/可退余量）
    return_guard: Optional[Dict[str, Any]] = None


def _hook_tenant_id(rule: Dict[str, Any]) -> int:
    """hook 租户上下文：优先当前租户上下文，缺失回退规则租户（默认 0）。"""
    try:
        from meta.core.tenant_context import current_tenant_id
        current = current_tenant_id()
    except Exception:  # noqa: BLE001 - 无租户上下文
        current = None
    for candidate in (current, rule.get("tenant_id")):
        if candidate in (None, ""):
            continue
        try:
            return int(candidate)
        except (TypeError, ValueError):
            continue
    return 0


def _hook_derive_error(exc: Exception) -> "DocFlowDeriveError":
    """把 hook 稳定错误码转引擎错误（不丢失 code/message）。"""
    return DocFlowDeriveError(
        getattr(exc, "code", "DOC_FLOW_HOOK_ERROR") or "DOC_FLOW_HOOK_ERROR",
        getattr(exc, "message", None) or str(exc),
    )


def _num(value: Any) -> float:
    return float(value) if value is not None else 0.0


def _resolve_target_qty_field(rule, target_obj):
    """解析目标行数量字段：规则显式声明 → quantity → qty（名称兼容）。

    历史缺陷：数量列名硬编码 `quantity`，而 purchase_order_line /
    transfer_order_line / inventory_transaction / shipment_line 的列名是
    `qty`、receipt_line 是 `qty_received`——派生量从未真正写入目标行。
    """
    declared = str(rule.get("target_qty_field") or "").strip()
    if declared:
        field_def = target_obj.get_field(declared)
        if field_def is None:
            raise DocFlowDeriveError(
                "TARGET_QTY_FIELD_MISSING",
                f"target_qty_field {declared!r} 不在 {target_obj.id} 字段",
            )
        return field_def
    for name in ("quantity", "qty"):
        field_def = target_obj.get_field(name)
        if field_def is not None:
            return field_def
    return None


def _next_line_no(app_ds, target_obj, target_table: str,
                  fk_column: str, fk_value: Any) -> int:
    """头行模式行号重编：取目标单当前最大行号 + 1（事务内，幂等重放已先返回）。"""
    line_field = target_obj.get_field("line_no")
    rows = app_ds.execute(
        "SELECT COALESCE(MAX({0}), 0) FROM {1} WHERE {2} = ?".format(
            line_field.db_column, target_table, fk_column),
        (fk_value,),
    ).fetchall()
    return int(_num(rows[0][0])) + 1 if rows else 1


def _consumed_in_pool(app_ds, source_bo: str, source_id: str,
                      source_item: str, pool: str) -> float:
    """指定池内该源行的已消耗量（委托共用助手，保持旧调用签名）。"""
    from meta.core.doc_flow_conversion import pool_consumed
    return pool_consumed(app_ds, source_bo, source_id, source_item, pool)


def _find_edge_by_key(app_ds, key: Tuple) -> Optional[str]:
    """按 7 元组幂等键查既有边 ID；不存在返回 None。"""
    (source_bo, source_id, source_item,
     target_bo, target_id, target_item, rule_id) = key
    rows = app_ds.execute(
        """SELECT id FROM doc_flow_edges
           WHERE source_bo=? AND source_id=? AND source_item=?
             AND target_bo=? AND target_id=? AND target_item=? AND rule_id=?
             AND status='active'
             AND COALESCE(edge_kind,'normal')='normal'
             AND COALESCE(reverses_edge_id,'')=''""",
        (source_bo, str(source_id), source_item,
         target_bo, str(target_id), target_item, rule_id),
    ).fetchall()
    return rows[0][0] if rows else None


def _find_edge_loose(app_ds, source_bo: str, source_id: Any, source_item: str,
                     target_bo: str, target_id: Any,
                     rule_id: str) -> Optional[Tuple[str, str, float]]:
    """按 (源, 目标单头, 规则) 宽松键查既有边 → (edge_id, target_item, quantity)。

    头行模式下明细行 ID 在幂等预查时刻尚未生成（spec §6.3），故退一格：
    同一源行 + 同一目标单头 + 同一规则 = 已派生过。

    quantity 一并取出，用于区分两种情况（spec §14.4 硬约束 2）：
    - 数量相同 = 真正的重放（同一次派生的重复调用）；
    - 数量不同 = 试图向同一单据追加第二行 → 显式拒绝，不静默吞掉。
    """
    rows = app_ds.execute(
        """SELECT id, target_item, quantity FROM doc_flow_edges
           WHERE source_bo=? AND source_id=? AND source_item=?
             AND target_bo=? AND target_id=? AND rule_id=?
             AND status='active'
             AND COALESCE(edge_kind,'normal')='normal'
             AND COALESCE(reverses_edge_id,'')=''
           ORDER BY derived_at LIMIT 1""",
        (source_bo, str(source_id), source_item,
         target_bo, str(target_id), rule_id),
    ).fetchall()
    return (rows[0][0], rows[0][1], _num(rows[0][2])) if rows else None


def _replay_result(app_ds, rule, source_bo_id: str, source_id: Any,
                   source_item: str, source_qty: float, edge_id: str,
                   target_id: Any, quantity: float,
                   target_item: str = "") -> "DeriveResult":
    """构造幂等重放结果（零新增：返回既有边 + 当前池消耗口径）。"""
    consumed = _consumed_in_pool(
        app_ds, source_bo_id, source_id, source_item, rule["pool"]
    )
    return DeriveResult(
        edge_id=edge_id, target_id=target_id, replay=True,
        source_qty=source_qty, consumed_qty=consumed,
        open_qty=source_qty - consumed,
        source_id=source_id,
        source_item=source_item,
        target_item=target_item,
        quantity=quantity,
    )


def _row_exists(app_ds, table: str, row_id: Any) -> bool:
    rows = app_ds.execute(
        "SELECT 1 FROM {0} WHERE id = ?".format(table), (row_id,)
    ).fetchall()
    return bool(rows)


def _read_source_fields(app_ds, table: str, source_id: Any,
                        field_ids: Tuple[str, ...], meta_obj) -> Dict[str, Any]:
    """读源行指定字段的值（按 db_column 取列，返回 {field_id: value}）。

    刻意显式列名而非 SELECT *：不依赖 cursor row_factory 的返回形态。
    """
    id_field = meta_obj.get_field("id")
    id_col = id_field.db_column if id_field else "id"
    cols, wanted = [], []
    for fid in field_ids:
        f = meta_obj.get_field(fid)
        if f is not None and f.db_column != id_col:
            cols.append(f.db_column)
            wanted.append(fid)
    if not cols:
        return {}
    select_cols = ", ".join([id_col] + cols)
    rows = app_ds.execute(
        "SELECT {0} FROM {1} WHERE {2} = ?".format(select_cols, table, id_col),
        (source_id,),
    ).fetchall()
    if not rows:
        return {}
    return dict(zip(wanted, rows[0][1:]))


def build_mapping_plan(rule, source_obj, target_obj):
    """构建单行映射计划（纯计算、无 IO；derive 与 simulate 共用）。"""
    target_qty_field = _resolve_target_qty_field(rule, target_obj)
    target_field_ids = tuple(
        f.id for f in target_obj.get_persistent_fields() if f.id != "id"
    )
    declared_copies = tuple(rule.get("copied_fields") or [])
    for fid in declared_copies:
        if target_obj.get_field(fid) is None or source_obj.get_field(fid) is None:
            raise DocFlowDeriveError(
                "COPY_FIELD_MISSING",
                f"copied_fields 声明 {fid!r} 须同时存在于源 {source_obj.id} "
                f"与目标 {target_obj.id}",
            )
    copy_field_ids = tuple(
        fid for fid in target_field_ids
        if fid != (target_qty_field.id if target_qty_field else None)
        and fid not in _COPY_NEVER
        and (fid.endswith("_id")
             or fid in declared_copies
             or fid in _COPY_AUDIT)
        and source_obj.get_field(fid) is not None
    )
    rename_pairs = []
    for src_fid, tgt_fid in (rule.get("field_map") or {}).items():
        if target_qty_field is not None and tgt_fid == target_qty_field.id:
            continue
        if (source_obj.get_field(src_fid) is not None
                and target_obj.get_field(tgt_fid) is not None):
            rename_pairs.append((src_fid, tgt_fid))
    hook_targets: Dict[str, List[str]] = {"transform": [], "lookup_ref": []}
    for hook_name in ("transform", "lookup_ref"):
        for tgt_fid in sorted((rule.get(hook_name) or {}).keys()):
            if target_qty_field is not None and tgt_fid == target_qty_field.id:
                continue
            if target_obj.get_field(tgt_fid) is None:
                raise DocFlowDeriveError(
                    "HOOK_FIELD_MISSING",
                    "%s 声明的目标字段 %r 不存在于目标 %s"
                    % (hook_name, tgt_fid, target_obj.id),
                )
            if tgt_fid in _COPY_NEVER:
                continue
            hook_targets[hook_name].append(tgt_fid)
    hooks_declared = bool(str(rule.get("condition") or "").strip()) or any(
        hook_targets.values())
    read_field_ids = tuple(
        set(copy_field_ids) | {rule["source_qty_field"]}
        | {src for src, _ in rename_pairs}
        | ({f.id for f in source_obj.get_persistent_fields()}
           if hooks_declared else set())
    )
    return {
        "target_qty_field": target_qty_field,
        "target_field_ids": target_field_ids,
        "copy_field_ids": copy_field_ids,
        "rename_pairs": rename_pairs,
        "hook_targets": hook_targets,
        "hooks_declared": hooks_declared,
        "read_field_ids": read_field_ids,
    }


def build_row_data(rule, plan, source_vals, target_obj, qty, target_data,
                   hooks, hook_ctx, hook_errors):
    """按优先级链生成目标行数据（db_column 键；无持久化；derive/simulate 共用）。"""
    target_qty_field = plan["target_qty_field"]
    qty_col = target_qty_field.db_column if target_qty_field else None
    target_field_ids = plan["target_field_ids"]
    copy_field_ids = plan["copy_field_ids"]
    rename_pairs = plan["rename_pairs"]
    hook_targets = plan["hook_targets"]

    row_data: Dict[str, Any] = {}
    for fid in copy_field_ids:
        if fid in source_vals:
            row_data[target_obj.get_field(fid).db_column] = source_vals[fid]
    for src_fid, tgt_fid in rename_pairs:
        if src_fid in source_vals:
            row_data[target_obj.get_field(tgt_fid).db_column] = source_vals[src_fid]
    for tgt_fid in hook_targets["transform"]:
        value, err = hooks.eval_transform(
            tgt_fid, (rule.get("transform") or {}).get(tgt_fid), hook_ctx)
        if err:
            hook_errors.append(err)
        elif value is not None:
            row_data[target_obj.get_field(tgt_fid).db_column] = value
    for tgt_fid in hook_targets["lookup_ref"]:
        col = target_obj.get_field(tgt_fid).db_column
        current = row_data.get(col, source_vals.get(tgt_fid))
        mapped, err = hooks.apply_lookup(
            tgt_fid, (rule.get("lookup_ref") or {}).get(tgt_fid), current)
        if err:
            hook_errors.append(err)
            if col not in row_data and current is not None:
                row_data[col] = current
        else:
            row_data[col] = mapped
    for fid in target_field_ids:
        if fid in target_data:
            row_data[target_obj.get_field(fid).db_column] = target_data[fid]
    if qty_col is not None and qty_col not in row_data:
        row_data[qty_col] = qty
    return row_data


def _derive_core(app_ds, rule, source_obj, target_obj, source_id, source_item,
                 qty, target_data, derived_by, now, *,
                 fk_column: Optional[str] = None, fk_value: Any = None,
                 edge_target_bo: Optional[str] = None,
                 edge_target_id: Any = None,
                 exact_idem: bool = True,
                 derive_key: str = "",
                 platform_ds=None,
                 force_target_id: Any = None,
                 structured_fact: Optional[Dict[str, Any]] = None,
                 biz_ref_type: str = "",
                 biz_ref_id: str = "",
                 return_guard: Optional[Dict[str, Any]] = None
                 ) -> DeriveResult:
    """事务内单行派生核心（**不含事务装饰**——调用方负责事务边界）。

    两种模式（同一份映射/边/Σ 逻辑，差异只在"目标身份从哪来"）：

    - **单表模式**（Phase 1 行为，``exact_idem=True``）：``target_obj`` = 规则
      ``target_bo``；目标身份 = ``target_data['id']``（attach，幂等重放）或新建行；
      edge 目标三元组在函数内确定，幂等按 **7 元组精确匹配**。
    - **头行模式**（Phase 2，``exact_idem=False``）：``target_obj`` = 明细行 BO；
      ``edge_target_bo/id`` = 单头（调用方给定），``fk_column/fk_value`` 写明细行
      归属外键；幂等按 **(源, 单头, 规则) 宽松匹配**——明细行 ID 此刻尚未生成
      （spec §6.3），命中即重放，不重复建行。

    映射优先级链（spec §5.1，修订版）：显式直拷白名单（引用类 *_id +
    规则 ``copied_fields`` + created_at/updated_at）→ field_map 改名 →
    target_data 静态覆盖 → 数量派生量；status / line_no / remark /
    source_line_id 永不直拷。
    """
    source_table = source_obj.table_name
    target_table = target_obj.table_name
    source_bo_id, target_bo_id = source_obj.id, target_obj.id

    plan = build_mapping_plan(rule, source_obj, target_obj)
    target_qty_field = plan["target_qty_field"]
    qty_col = target_qty_field.db_column if target_qty_field else None
    target_field_ids = plan["target_field_ids"]
    hook_targets = plan["hook_targets"]
    hooks_declared = plan["hooks_declared"]
    read_field_ids = plan["read_field_ids"]

    # ── 1. check：源行存在 + 读数量/映射源 + [S7-02] 来源类型匹配 ─────────
    from meta.core.doc_flow_type_fields import (
        apply_target_type_defaults, resolve_type_field, source_type_error,
    )
    _extra_type_ids = []
    for _kind in ("doc", "line"):
        _tf = resolve_type_field(source_obj, _kind)
        if _tf is not None and _tf.id not in read_field_ids:
            _extra_type_ids.append(_tf.id)
    source_vals = _read_source_fields(
        app_ds, source_table, source_id,
        tuple(read_field_ids) + tuple(_extra_type_ids), source_obj,
    )
    if not source_vals and not _row_exists(app_ds, source_table, source_id):
        raise DocFlowDeriveError(
            "SOURCE_ROW_NOT_FOUND",
            f"源行不存在: {source_bo_id}.id={source_id}",
        )
    _type_err = source_type_error(rule, source_obj, source_vals)
    if _type_err:
        raise DocFlowDeriveError("DOC_FLOW_RULE_INVALID", _type_err)
    source_qty = _num(source_vals.get(rule["source_qty_field"]))

    # 数量 > 0（红字/负数是 Phase 3 冲销专用入口；精确充足性由 Σ 校验权威判定）
    if qty <= 0:
        raise DocFlowDeriveError(
            "INVALID_QUANTITY",
            f"派生数量必须 > 0（红字冲销是专用入口），实际: {qty}",
        )

    # ── 1.5 condition：规则级前置判定（不成立 ⇒ 不写边、不消耗池）─────────
    hooks = None
    hook_ctx: Dict[str, Any] = {}
    hook_errors: List[Dict[str, Any]] = []
    if hooks_declared:
        from meta.core.doc_flow_mapping_hooks import DocFlowMappingHooks
        hooks = DocFlowMappingHooks(platform_ds)
        hook_ctx = DocFlowMappingHooks.build_context(
            source_vals,
            {"bo": edge_target_bo, "id": edge_target_id}
            if edge_target_bo is not None else {},
            derived_by,
            now,
        )
        if not hooks.eval_condition(rule.get("condition"), hook_ctx):
            consumed = _consumed_in_pool(
                app_ds, source_bo_id, source_id, source_item, rule["pool"]
            )
            return DeriveResult(
                edge_id="", target_id=None, replay=False, applied=False,
                source_qty=source_qty, consumed_qty=consumed,
                open_qty=source_qty - consumed,
                source_id=source_id, source_item=source_item, quantity=qty,
            )

    # ── 2. 目标身份 + 幂等重放预查 ───────────────────────────────────────
    attach_target_id = None
    target_item = ""
    if exact_idem:
        attach_target_id = target_data.get("id")
        target_item = str(target_data.get("item") or "")
        if attach_target_id is not None:
            if not _row_exists(app_ds, target_table, attach_target_id):
                raise DocFlowDeriveError(
                    "TARGET_ROW_NOT_FOUND",
                    f"目标行不存在: {target_bo_id}.id={attach_target_id}",
                )
            # structured_fact 的幂等分支在下方按结构化锚查询
            if structured_fact:
                # [S9-2c] 结构化锚重放：同目标单+同原边+同档位 → 返回既有事实
                if rule.get("target_line_bo"):
                    doc_bo, doc_id = str(rule["target_bo"]), edge_target_id
                else:
                    doc_bo, doc_id = str(rule["target_bo"]), attach_target_id
                bref_type, bref_id = "document", encode_document(
                    doc_bo, doc_id)
                existing = _find_structured_replay(
                    app_ds, str(structured_fact["orig_edge_id"]),
                    str(structured_fact["edge_kind"]), bref_type, bref_id)
                if existing:
                    return _replay_result(
                        app_ds, rule, source_bo_id, source_id,
                        source_item, source_qty, existing,
                        attach_target_id, quantity=qty,
                        target_item=target_item)
            else:
                existing = _find_edge_by_key(
                    app_ds, (source_bo_id, source_id, source_item,
                             target_bo_id, attach_target_id, target_item,
                             rule["rule_id"])
                )
                if existing:
                    return _replay_result(app_ds, rule, source_bo_id,
                                          source_id, source_item, source_qty,
                                          existing, attach_target_id,
                                          quantity=qty,
                                          target_item=target_item)
    else:
        if edge_target_id is None:
            raise DocFlowDeriveError(
                "HEAD_FK_NOT_FOUND", "头行模式缺少单头 ID（edge_target_id）"
            )
        found = _find_edge_loose(
            app_ds, source_bo_id, source_id, source_item,
            edge_target_bo, edge_target_id, rule["rule_id"],
        )
        if found:
            existing_edge_id, existing_item, existing_qty = found
            if abs(existing_qty - qty) > _QTY_EPSILON:
                raise DocFlowDeriveError(
                    "HEAD_LINE_MULTI_NOT_SUPPORTED",
                    (
                        "头行模式不支持同一源行向同一单据追加第二行"
                        f"（源行 {source_bo_id}.{source_id}/{source_item}，"
                        f"单头 {edge_target_bo}.{edge_target_id}，规则 {rule['rule_id']}；"
                        f"既有数量 {existing_qty}，本次请求 {qty}）。"
                        "请改用不同单头/规则，或以单表模式（target_line_bo 为空）派生。"
                    ),
                )
            return _replay_result(app_ds, rule, source_bo_id, source_id,
                                  source_item, source_qty,
                                  existing_edge_id, existing_item,
                                  quantity=qty, target_item=existing_item)

    # ── 2.5 [L25 S5] check_hook：创建前只读校验（可拒绝，零写入）──────────
    hook_tenant_id = _hook_tenant_id(rule)
    hook_source = {
        "bo": source_bo_id, "id": source_id,
        "item": source_item, "values": dict(source_vals),
    }
    hook_head = (
        {"bo": edge_target_bo, "id": edge_target_id}
        if edge_target_bo is not None else {}
    )
    hook_trace: List[Dict[str, Any]] = []
    check_hook_id = str(rule.get("check_hook") or "").strip()
    if check_hook_id:
        from meta.core.doc_flow_runtime_hooks import (
            DocFlowHookError, HookContext, run_check_hook,
        )
        try:
            check_result = run_check_hook(
                check_hook_id,
                HookContext(
                    stage="check", rule=rule, tenant_id=hook_tenant_id,
                    source=hook_source, head=hook_head,
                    target={"bo": target_bo_id,
                            "line_bo": rule.get("target_line_bo") or ""},
                    derived_by=derived_by, now=now),
                tenant_id=hook_tenant_id,
            )
        except DocFlowHookError as exc:
            raise _hook_derive_error(exc) from exc
        if check_result is not None:
            hook_trace.append(check_result)
            if not check_result.get("allowed"):
                issues = check_result.get("issues") or []
                first = issues[0] if issues else {}
                raise DocFlowDeriveError(
                    "DOC_FLOW_CHECK_REJECTED",
                    "check_hook %s 拒绝派生: %s"
                    % (check_hook_id, first.get("message")
                       or first.get("code") or "allowed=false"),
                )

    # ── 3. map + create：直拷 → 改名 → 声明式变换 → 表单服务 → map_hook ──
    form_trace: List[Dict[str, Any]] = []
    if force_target_id is not None:
        # [S7-04] 合并聚合：同组后续源行共享已有目标行，仅写边/Σ
        target_id = force_target_id
    elif exact_idem and attach_target_id is not None:
        target_id = attach_target_id
    else:
        row_data = build_row_data(
            rule, plan, source_vals, target_obj, qty, target_data,
            hooks, hook_ctx, hook_errors,
        )
        # ── 3.5 [L25 S7-05] form_services：按声明顺序执行（失败整单回滚）──
        if rule.get("form_services"):
            from meta.core.doc_flow_form_services import (
                FormServiceError, run_form_services,
            )
            try:
                row_data, form_trace = run_form_services(
                    rule, row_data, target_obj=target_obj,
                    source_vals=source_vals, user=derived_by, now=now)
            except FormServiceError as exc:
                raise _hook_derive_error(exc) from exc
        # ── 3.6 [L25 S5] map_hook：声明式映射后覆盖/补充（字段白名单复验）──
        map_hook_id = str(rule.get("map_hook") or "").strip()
        if map_hook_id:
            from meta.core.doc_flow_runtime_hooks import (
                DocFlowHookError, HookContext, run_map_hook,
            )
            field_by_col = {
                f.db_column: f.id for f in target_obj.get_persistent_fields()
            }
            candidate_fields = {
                field_by_col.get(col, col): value
                for col, value in row_data.items()
            }
            try:
                map_result = run_map_hook(
                    map_hook_id,
                    HookContext(
                        stage="map", rule=rule, tenant_id=hook_tenant_id,
                        source=hook_source, head=hook_head,
                        target={"bo": target_bo_id,
                                "line_bo": rule.get("target_line_bo") or "",
                                "fields": candidate_fields},
                        derived_by=derived_by, now=now),
                    target_obj, tenant_id=hook_tenant_id,
                )
            except DocFlowHookError as exc:
                raise _hook_derive_error(exc) from exc
            if map_result is not None:
                hook_trace.append({
                    k: v for k, v in map_result.items() if k != "db_values"
                })
                row_data.update(map_result.get("db_values") or {})
        # [S7-02] 目标类型默认值（不覆盖已映射的非空值）
        apply_target_type_defaults(rule, target_obj, row_data)
        if fk_column is not None:                        # 头行模式：归属外键
            row_data[fk_column] = fk_value
            line_field = target_obj.get_field("line_no")
            if line_field is not None and line_field.db_column not in row_data:
                # 行号由下游单据重编（不继承上游 line_no，避免唯一索引撞车）
                row_data[line_field.db_column] = _next_line_no(
                    app_ds, target_obj, target_table, fk_column, fk_value)
        for audit_col in ("created_at", "updated_at"):
            f = target_obj.get_field(audit_col)
            if f is not None and f.db_column not in row_data:
                row_data[f.db_column] = now
        if map_hook_id:
            from meta.core.doc_flow_runtime_hooks import (
                DocFlowHookError, check_required_fields,
            )
            try:
                check_required_fields(
                    target_obj, row_data, stage="map", hook_id=map_hook_id)
            except DocFlowHookError as exc:
                raise _hook_derive_error(exc) from exc
        target_id = app_ds.insert(target_table, row_data)
        if target_id is None:
            raise DocFlowDeriveError(
                "CREATE_TARGET_FAILED", f"目标单行写入失败: {target_table}"
            )

    # edge 目标三元组：单表模式 = 目标行本身；头行模式 = 单头 + 行项目
    if edge_target_bo is None:
        ed_bo, ed_id, ed_item = target_bo_id, target_id, target_item
    else:
        ed_bo, ed_id, ed_item = edge_target_bo, edge_target_id, str(target_id)

    # ── 4. 写边（append-only 事实流水，status=active）────────────────────
    edge_id = uuid.uuid4().hex
    structured_reversal: Optional[Dict[str, Any]] = None
    if structured_fact:
        # [S9-2c] 逆向档位：经统一追加原语写 red_ink/counter（结构化锚，原边不改）
        if rule.get("target_line_bo") and edge_target_id is not None:
            doc_bo, doc_id = str(rule["target_bo"]), edge_target_id
        else:
            doc_bo, doc_id = str(rule["target_bo"]), target_id
        bref_type = "document"
        try:
            bref_id = encode_document(doc_bo, doc_id)
            from meta.core.doc_flow_reversal import (
                append_counter, append_red_ink,
            )
            if str(structured_fact["edge_kind"]) == "red_ink":
                append_result = append_red_ink(
                    app_ds, str(structured_fact["orig_edge_id"]),
                    biz_ref_type=bref_type, biz_ref_id=bref_id,
                    quantity=qty, derived_by=derived_by)
            else:
                append_result = append_counter(
                    app_ds, str(structured_fact["orig_edge_id"]),
                    biz_ref_type=bref_type, biz_ref_id=bref_id,
                    quantity=qty, derived_by=derived_by)
        except Exception as exc:  # noqa: BLE001 - 结构化身份/守恒错误映射保留
            if isinstance(exc, DocFlowDeriveError):
                raise
            code = getattr(exc, "code", "") or "DOC_FLOW_REVERSAL_WRITE_FAILED"
            raise DocFlowDeriveError(code, str(exc)) from exc
        edge_id = append_result.edge_id
        structured_reversal = {
            "edge_kind": str(structured_fact["edge_kind"]),
            "original_edge_id": str(structured_fact["orig_edge_id"]),
            "edge_id": edge_id,
            "biz_ref_type": bref_type,
            "biz_ref_id": bref_id,
            "replay": bool(append_result.replay),
            "forced": bool(structured_fact.get("forced")),
            "downstream_blockers": list(
                structured_fact.get("downstream_blockers") or []),
            "reversible_before": structured_fact.get("reversible_before"),
        }
        if append_result.replay:
            return DeriveResult(
                edge_id=edge_id, target_id=target_id, replay=True,
                source_qty=source_qty, consumed_qty=0.0,
                open_qty=source_qty, source_id=source_id,
                source_item=source_item, target_item=ed_item,
                quantity=qty, reversal=structured_reversal,
            )
    else:
        try:
            app_ds.insert(DOC_FLOW_EDGES_TABLE, {
                "id": edge_id,
                "source_bo": source_bo_id,
                "source_id": str(source_id),
                "source_item": source_item,
                "target_bo": ed_bo,
                "target_id": str(ed_id),
                "target_item": ed_item,
                "quantity": qty,
                "amount": _num(target_data.get("amount")),
                "currency": str(target_data.get("currency") or ""),
                "unit": str(target_data.get("unit")
                            or source_vals.get("unit") or ""),
                "quantity_sign": "normal",
                "rule_id": rule["rule_id"],
                "derived_at": now,
                "derived_by": derived_by,
                "status": "active",
                "pool": rule["pool"],
                "tenant_id": hook_tenant_id or 1,
                "edge_kind": "normal",
                "reverses_edge_id": "",
                "biz_ref_type": str(biz_ref_type or ""),
                "biz_ref_id": str(biz_ref_id or ""),
                "source_instance_id": "",
                "target_instance_id": "",
                "derive_key": derive_key,
            })
        except Exception as e:  # noqa: BLE001 - 唯一索引冲突 → 幂等重放兜底
            existing = _find_edge_by_key(
                app_ds, (source_bo_id, source_id, source_item,
                         ed_bo, ed_id, ed_item, rule["rule_id"])
            )
            if existing:
                logger.warning("[DocFlow] 7 元组冲突但命中既有边（并发重放）: %s", e)
                return _replay_result(app_ds, rule, source_bo_id, source_id,
                                      source_item, source_qty, existing, target_id,
                                      quantity=qty, target_item=ed_item)
            raise

    # ── 5. Σ 校验（权威判定；违反 → 异常上抛 → 事务整体回滚）─────────────
    from meta.core.doc_flow_conversion import open_quantity
    state = open_quantity(
        app_ds, source_bo=source_bo_id, source_id=source_id,
        source_item=source_item, source_qty=source_qty, pool=rule["pool"])
    if structured_fact is None and \
            state.consumed_qty > state.source_qty + _QTY_EPSILON:
        raise DocFlowDeriveError(
            "OVER_DERIVE",
            "超额派生被拒（事务已回滚）: 源行 {0}.id={1} 数量={2}, "
            "本次后已消耗={3}, 超出={4}".format(
                source_bo_id, source_id, state.source_qty,
                state.consumed_qty,
                round(state.consumed_qty - state.source_qty, 9),
            ),
        )

    # ── 6. [L25 S5] create_hook：目标行存在后事务内 patch（失败整单回滚）──
    create_hook_id = str(rule.get("create_hook") or "").strip()
    if create_hook_id:
        from meta.core.doc_flow_runtime_hooks import (
            DocFlowHookError, HookContext, run_create_hook,
        )
        if edge_target_bo is None:
            header_obj, header_id = target_obj, target_id
            line_obj, line_id = None, None
        else:
            from meta.core.models import registry
            header_obj = registry.get(rule["target_bo"])
            header_id = edge_target_id
            line_obj, line_id = target_obj, target_id
        try:
            create_result = run_create_hook(
                create_hook_id,
                HookContext(
                    stage="create", rule=rule, tenant_id=hook_tenant_id,
                    source=hook_source, head=hook_head,
                    target={
                        "bo": rule["target_bo"],
                        "line_bo": rule.get("target_line_bo") or "",
                        "row_bo": target_obj.id,
                        "row_id": target_id,
                        "header_id": header_id,
                        "line_id": line_id,
                        "edge_id": edge_id,
                    },
                    derived_by=derived_by, now=now),
                header_obj=header_obj, header_id=header_id,
                line_obj=line_obj, line_id=line_id,
                tenant_id=hook_tenant_id,
            )
        except DocFlowHookError as exc:
            raise _hook_derive_error(exc) from exc
        if create_result is not None:
            hook_trace.append({
                k: v for k, v in create_result.items() if k != "patches"
            })
            for patch in create_result.get("patches") or []:
                db_values = patch.get("db_values") or {}
                if not db_values:
                    continue
                try:
                    updated = app_ds.update(
                        patch["table"], patch["id"], db_values)
                except Exception as exc:  # noqa: BLE001 - patch 失败回滚整单
                    raise DocFlowDeriveError(
                        "DOC_FLOW_HOOK_PATCH_INVALID",
                        "create_hook %s patch 写入失败: %s"
                        % (create_hook_id, exc)) from exc
                if updated is False:
                    raise DocFlowDeriveError(
                        "DOC_FLOW_HOOK_PATCH_INVALID",
                        "create_hook %s patch 目标行不存在: %s.%s"
                        % (create_hook_id, patch.get("table"),
                           patch.get("id")))

    return DeriveResult(
        edge_id=edge_id, target_id=target_id, replay=False,
        source_qty=state.source_qty, consumed_qty=state.consumed_qty,
        open_qty=state.open_qty,
        source_id=source_id,
        source_item=source_item,
        target_item=ed_item,
        quantity=qty,
        errors=hook_errors,
        hooks=hook_trace,
        forms=form_trace,
        reversal=structured_reversal,
        return_guard=return_guard,
    )


def _find_structured_replay(app_ds, orig_edge_id: str, edge_kind: str,
                            biz_ref_type: str, biz_ref_id: str
                            ) -> Optional[str]:
    """结构化锚重放查询（reverses_edge_id + edge_kind + biz_ref_*）。"""
    rows = app_ds.execute(
        "SELECT id FROM doc_flow_edges WHERE reverses_edge_id=? "
        "AND edge_kind=? AND biz_ref_type=? AND biz_ref_id=? "
        "AND status='active' LIMIT 1",
        (str(orig_edge_id), str(edge_kind), str(biz_ref_type),
         str(biz_ref_id)),
    ).fetchall()
    return rows[0][0] if rows else None


def _read_source_ref_values(app_ds, source_obj, source_id: Any,
                            field_names) -> Dict[str, Any]:
    """按字段名读源行值（退货来源引用字段；显式列名，无 SELECT *）。"""
    id_field = source_obj.get_field("id")
    id_col = id_field.db_column if id_field else "id"
    cols: List[str] = []
    keys: List[str] = []
    for name in field_names:
        if not name:
            continue
        field = source_obj.get_field(str(name))
        if field is not None:
            cols.append(field.db_column)
            keys.append(str(name))
    if not cols:
        return {}
    sql = "SELECT {0} FROM {1} WHERE {2} = ?".format(
        ", ".join(cols), source_obj.table_name, id_col)
    rows = app_ds.execute(sql, (source_id,)).fetchall()
    if not rows:
        return {}
    return dict(zip(keys, rows[0]))


def _resolve_origin_base_qty(app_ds, doc_type: str, doc_id: Any,
                             line_id: Any, base_field: str) -> Optional[float]:
    """从原单行元数据解析可退基准量（缺失/非数值 → None fail-closed）。"""
    from meta.core.models import registry
    candidates = [str(doc_type)]
    if str(doc_type) + "_line" not in candidates:
        candidates.append(str(doc_type) + "_line")
    for bo_id in candidates:
        bo = registry.get(bo_id)
        if bo is None:
            continue
        field = bo.get_field(base_field)
        if field is None:
            continue
        id_field = bo.get_field("id")
        id_col = id_field.db_column if id_field else "id"
        row_id = line_id if line_id not in (None, "") else doc_id
        try:
            rows = app_ds.execute(
                "SELECT {0} FROM {1} WHERE {2} = ?".format(
                    field.db_column, bo.table_name, id_col),
                (row_id,),
            ).fetchall()
        except Exception:  # noqa: BLE001 - 表缺失/查询失败 → fail-closed
            continue
        if not rows or rows[0][0] is None:
            continue
        try:
            return float(rows[0][0])
        except (TypeError, ValueError):
            return None
    return None


def _precheck_return_guard(app_ds, rule: Dict[str, Any], source_obj,
                           source_id: Any, source_item: str,
                           qty: float) -> Dict[str, Any]:
    """[S9-3] 退货正向来源引用 + 可退量守卫（严格消费 metrics returnable）。"""
    from meta.core.doc_flow_metrics import (
        DocFlowMetricsError, query_metrics,
    )
    mapping = rule.get("origin_ref_fields") or {}
    if not isinstance(mapping, dict) or not mapping:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_SOURCE_INVALID",
            "origin_ref_fields 声明非法（需 dict）")
    ref_fields = [str(mapping.get(key) or "").strip()
                  for key in ("doc_type", "doc_id", "line_id")]
    values = _read_source_ref_values(
        app_ds, source_obj, source_id, ref_fields)
    doc_type = str(values.get(ref_fields[0]) or "").strip()
    doc_id = str(values.get(ref_fields[1]) or "").strip()
    line_id = str(values.get(ref_fields[2]) or "").strip() \
        if ref_fields[2] else ""
    if not doc_type or not doc_id:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_ORIGIN_REQUIRED",
            "退货正向派生缺少原单引用: doc_type=%r doc_id=%r" % (
                doc_type, doc_id))
    base_field = str(rule.get("return_base_field") or "").strip()
    if not base_field:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_SOURCE_INVALID",
            "退货规则缺少 return_base_field，无法解析可退基准")
    base_qty = _resolve_origin_base_qty(
        app_ds, doc_type, doc_id, line_id, base_field)
    if base_qty is None:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_SOURCE_INVALID",
            "原单行可退基准不可解析: %s.%s=%s/%s" % (
                doc_type, base_field, doc_id, line_id))
    biz_ref_id = encode_doc_line(doc_type, doc_id, line_id)
    tenant_id = _hook_tenant_id(rule) or 1
    try:
        envelope = query_metrics(app_ds, {
            "tenant_id": tenant_id,
            "metric": "returnable",
            "subject": {
                "bo": "doc_line", "id": biz_ref_id,
                "base_qty": base_qty,
            },
        })
    except DocFlowMetricsError as exc:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_SOURCE_INVALID",
            "可退量指标不可解析: %s" % exc.message,
        ) from exc
    if envelope.get("status") != "resolved" \
            or envelope.get("remaining") is None:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_SOURCE_INVALID",
            "可退量基准不可解析（fail-closed）: %s" % (
                envelope.get("reason") or envelope.get("status")),
        )
    returnable = float(envelope["remaining"])
    if qty > returnable + _QTY_EPSILON:
        raise DocFlowDeriveError(
            "DOC_FLOW_RETURN_QTY_EXCEEDED",
            "退货数量超过可退量: 基准=%s 已退=%s 本次=%s 可退=%s" % (
                base_qty, envelope.get("used"),
                qty, returnable),
        )
    return {
        "origin": {
            "doc_type": doc_type, "doc_id": doc_id, "line_id": line_id,
        },
        "biz_ref_type": "doc_line",
        "biz_ref_id": biz_ref_id,
        "base_qty": base_qty,
        "returned_qty": float(envelope.get("used") or 0.0),
        "returnable_qty": returnable,
        "source_item": source_item,
    }


def _precheck_reversal_write(app_ds, rule: Dict[str, Any], source_id: Any,
                             source_item: str, target_data: Dict[str, Any]
                             ) -> Dict[str, Any]:
    """[S9-2c] 红字/部分冲销写前解析原边、下游阻断与可冲量预检（零写入）。"""
    from meta.core.doc_flow_identity import require_identity_columns
    from meta.core.doc_flow_metrics import (
        DocFlowMetricsError, query_metrics,
    )
    require_identity_columns(app_ds)
    edge_kind = str(rule.get("edge_kind") or "")
    explicit_id = str(
        target_data.get("original_edge_id")
        or target_data.get("reverses_edge_id") or "").strip()
    if explicit_id:
        rows = app_ds.execute(
            "SELECT id, source_bo, source_id, source_item, target_bo, "
            "target_id, target_item, pool, status, quantity, quantity_sign, "
            "edge_kind, tenant_id FROM doc_flow_edges WHERE id = ?",
            (explicit_id,),
        ).fetchall()
        if not rows:
            raise DocFlowDeriveError(
                "EDGE_NOT_FOUND", "原边不存在: %s" % explicit_id)
        orig = rows[0]
    else:
        rows = app_ds.execute(
            "SELECT id, source_bo, source_id, source_item, target_bo, "
            "target_id, target_item, pool, status, quantity, quantity_sign, "
            "edge_kind, tenant_id FROM doc_flow_edges WHERE status='active' "
            "AND COALESCE(edge_kind,'normal')='normal' AND source_bo=? "
            "AND source_id=? AND COALESCE(source_item,'')=? AND pool=? "
            "ORDER BY id",
            (str(rule.get("source_bo") or ""), str(source_id),
             str(source_item or ""), str(rule.get("pool") or "default")),
        ).fetchall()
        if not rows:
            raise DocFlowDeriveError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "无法定位原边（同源行+池无 active normal 边）: %s.%s/%s pool=%s"
                % (rule.get("source_bo"), source_id, source_item,
                   rule.get("pool")))
        if len(rows) > 1:
            raise DocFlowDeriveError(
                "DOC_FLOW_REVERSAL_ANCHOR_MISSING",
                "原边锚不唯一（候选 %d 条），请使用 reversal_anchor=explicit 提供 "
                "original_edge_id" % len(rows))
        orig = rows[0]
    orig_id = str(orig[0])
    if str(orig[8]) != "active":
        raise DocFlowDeriveError(
            "DOC_FLOW_REVERSAL_EDGE_REVERSED",
            "原边非 active: %s status=%s" % (orig_id, orig[8]))
    rule_tenant = _hook_tenant_id(rule) or 1
    orig_tenant = int(orig[12] or 0)
    if rule_tenant > 0 and orig_tenant > 0 and rule_tenant != orig_tenant:
        raise DocFlowDeriveError(
            "DOC_FLOW_FORBIDDEN", "跨租户冲销被拒")
    # 下游已消耗预检（默认阻断；显式 force 需记录审计）
    blocker_rows = app_ds.execute(
        "SELECT id FROM doc_flow_edges WHERE status='active' "
        "AND COALESCE(edge_kind,'normal')='normal' AND id <> ? "
        "AND source_bo=? AND source_id=? AND COALESCE(source_item,'')=? "
        "ORDER BY id LIMIT 20",
        (orig_id, str(orig[4]), str(orig[5]), str(orig[6] or "")),
    ).fetchall()
    blockers = [str(row[0]) for row in blocker_rows]
    forced = bool(target_data.get("force") is True)
    if blockers and not forced:
        raise DocFlowDeriveError(
            "DOC_FLOW_REVERSAL_DOWNSTREAM_BLOCKED",
            "原边目标已存在下游 active 边，默认阻断冲销: orig=%s blockers=%s"
            % (orig_id, blockers))
    try:
        env = query_metrics(app_ds, {
            "tenant_id": rule_tenant,
            "metric": "reversible",
            "subject": {
                "bo": str(orig[1]), "id": str(orig[2]),
                "item": str(orig[3] or ""), "pool": str(orig[7] or ""),
                "base_qty": float(orig[9] or 0.0),
            },
        })
    except DocFlowMetricsError as exc:
        raise DocFlowDeriveError(
            "DOC_FLOW_METRIC_BASIS_UNRESOLVED",
            "可冲量指标不可解析: %s" % exc.message,
        ) from exc
    reversible = env.get("remaining")
    if env.get("status") != "resolved" or reversible is None:
        raise DocFlowDeriveError(
            "DOC_FLOW_METRIC_BASIS_UNRESOLVED",
            "可冲量基准不可解析（fail-closed）: %s" % (
                env.get("reason") or env.get("status")),
        )
    return {
        "edge_kind": edge_kind,
        "orig_edge_id": orig_id,
        "downstream_blockers": blockers,
        "forced": forced,
        "reversible_before": float(reversible),
        "orig": {
            "id": orig_id, "source_bo": orig[1], "source_id": orig[2],
            "source_item": orig[3], "target_bo": orig[4],
            "target_id": orig[5], "target_item": orig[6],
            "pool": orig[7], "quantity": float(orig[9] or 0.0),
        },
    }


def derive(app_ds, platform_ds, rule_id: str, source_id: Any,
           source_item: str = "", quantity: Optional[float] = None,
           target_data: Optional[Dict[str, Any]] = None,
           derived_by: str = "",
           derive_key: str = "") -> DeriveResult:
    """执行一次派生（同库同事务：目标单行 + 边一起落，一起回滚）。

    Args:
        app_ds: 源/目标/边所在的同一应用库数据源（调用方保证与 BO 同库）
        platform_ds: 平台库数据源（读 doc_flow_rule；规则读取在数据事务之外
            ——规则与业务数据异库，F5 禁止纳入同一事务）
        rule_id: 复制规则 ID（须已注册且 status=active）
        source_id: 源单行记录 ID
        source_item: 源行项目标识（行级 BO 派生留空串即可）
        quantity: 本边消耗量（>0；红字/负数是 Phase 2 冲销专用入口）
        target_data: 目标单数据；含 `id` = attach 模式（挂既有目标单），
            否则 create 模式（新建目标单行，同名字段自动映射 + 此处覆盖）
        derived_by: 派生执行者（写边 derived_by）
        derive_key: 边业务幂等键（Phase 2 冲销引擎锚定用：'count:' 前缀；
            默认空串 = 普通派生）

    Raises:
        DocFlowDeriveError: RULE_NOT_FOUND / RULE_DEPRECATED / BO_NOT_REGISTERED /
            SOURCE_ROW_NOT_FOUND / TARGET_ROW_NOT_FOUND / INVALID_QUANTITY /
            SOURCE_QTY_FIELD_MISSING / OVER_DERIVE
    """
    from meta.core.rule_provider import get_doc_flow_rule as get_rule
    from meta.core.models import registry

    target_data = dict(target_data or {})

    # ── 前置 1：规则（平台库，数据事务之外）──────────────────────────────
    rule = get_rule(platform_ds, rule_id)
    if rule is None:
        raise DocFlowDeriveError("RULE_NOT_FOUND", f"规则不存在: {rule_id}")
    if rule["status"] != "active":
        raise DocFlowDeriveError(
            "RULE_DEPRECATED",
            f"规则 '{rule_id}' 已停用（deprecated 停新不禁旧，历史边不受影响）",
        )

    # ── 前置 2：BO 元数据 ────────────────────────────────────────────────
    source_obj = registry.get(rule["source_bo"])
    target_obj = registry.get(rule["target_bo"])
    missing_bo = [
        bo for bo, obj in ((rule["source_bo"], source_obj),
                           (rule["target_bo"], target_obj)) if obj is None
    ]
    if missing_bo:
        raise DocFlowDeriveError(
            "BO_NOT_REGISTERED", f"BO 未注册: {missing_bo}"
        )
    if source_obj.get_field(rule["source_qty_field"]) is None:
        raise DocFlowDeriveError(
            "SOURCE_QTY_FIELD_MISSING",
            f"源 BO '{source_obj.id}' 缺少数量字段 '{rule['source_qty_field']}'"
            "（规则的 source_qty_field 声明有误）",
        )

    now = now_iso()

    with app_ds.transaction():
        edge_kind = str(rule.get("edge_kind") or "normal").strip() or "normal"
        qty_value = _num(quantity)
        structured_fact: Optional[Dict[str, Any]] = None
        return_guard: Optional[Dict[str, Any]] = None
        biz_ref_type = ""
        biz_ref_id = ""
        if edge_kind in ("red_ink", "counter"):
            if qty_value <= 0:
                raise DocFlowDeriveError(
                    "INVALID_QUANTITY",
                    "红字/部分冲销数量必须 > 0，实际: {0}".format(quantity))
            structured_fact = _precheck_reversal_write(
                app_ds, rule, source_id, source_item, target_data)
        elif edge_kind == "normal" and (
                rule.get("origin_ref_fields")
                or str(rule.get("return_base_field") or "").strip()):
            if qty_value <= 0:
                raise DocFlowDeriveError(
                    "INVALID_QUANTITY",
                    "退货正向派生数量必须 > 0，实际: {0}".format(quantity))
            return_guard = _precheck_return_guard(
                app_ds, rule, source_obj, source_id, source_item, qty_value)
            biz_ref_type = return_guard["biz_ref_type"]
            biz_ref_id = return_guard["biz_ref_id"]
        return _derive_core(
            app_ds, rule, source_obj, target_obj, source_id, source_item,
            qty_value, target_data, derived_by, now, exact_idem=True,
            derive_key=derive_key,
            platform_ds=platform_ds,
            structured_fact=structured_fact,
            biz_ref_type=biz_ref_type,
            biz_ref_id=biz_ref_id,
            return_guard=return_guard,
        )
