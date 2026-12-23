# -*- coding: utf-8 -*-
"""[单据流 Phase 2] DOC_FLOW 冲销引擎三档（契约 = 数量语义主文档 §7）

三档模式（§7.1，SAP VBFA 对照见 §7.7）::

    A 全冲销   reverse_edge:  原边 status: active → reversed（边不删，视图不计）
    B 部分冲销 counter_edge:  反向新边（原边 target → 新退货单），quantity=退货量
    C 数量调整 red_ink_edge:  同方向红字新边，quantity_sign='red'（视图按 sign 减）

共同纪律:
- 单事务 + fail-closed；重复调用 = 幂等重放（零新增 / 零状态变更）
- **业务权威锚机器强制**（§7 + task-model 边界铁律 3）：B/C 必填 ref_id
  （退货单 / 红字单 ID），锚写入边 derive_key（'count:' / 'red:' 前缀），
  E7 对账可据此回查"哪张业务单据退货/调整了哪条边"
- **红字边身份**：rule_id 追加 ``#red:{红字单id}`` 锚定后缀——绕开 7 元组
  唯一键 uq_doc_flow_idem 的契约冲突（同源同目标同规则物理插不进第二行）。
  后缀使 7 元组本身即红字边业务身份：同单重放天然幂等、异单多笔调整
  天然支持。注意：**勿按 rule_id 相等性回查规则注册表**（注册表只有基名，
  后缀仅为边身份的一部分）。
- 聚合口径 = SUM(active normal) − SUM(active red)（§7.6），reversed 不计；
  A 档反转时**级联反转其 active 红字子边**（否则"0 − 红字"聚合为负）
- A 档 reversed_by 仅记日志：边表定稿 17 列无冲销审计位，权威锚 = 业务红字单

对应方案: docs/superpowers/specs/2026-09-08-doc-flow-quantity-semantics.md §7
          docs/superpowers/specs/2026-09-07-task-model-design.md §12.1（E6）
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from meta.core.doc_flow_derive_engine import (
    DOC_FLOW_EDGES_TABLE, DocFlowDeriveError, _QTY_EPSILON, _find_edge_by_key,
    _num, derive,
)
from meta.core.coercion import now_iso
from meta.core.doc_flow_identity import (
    DocFlowIdentityError, normalize_biz_ref, require_identity_columns,
    structured_rule_id,
)

logger = logging.getLogger(__name__)


@dataclass
class ReversalResult:
    """冲销操作结果（三档统一返回形态）。

    edge_id: A=被反转的原边；B/C=新建的反向边 / 红字边
    kind: 'reversed' / 'counter' / 'red_ink'
    replay: True = 幂等重放（零新增 / 零状态变更）
    cascaded_edges: A 档级联反转的红字子边 ID 列表
    """

    edge_id: str
    kind: str
    replay: bool = False
    cascaded_edges: List[str] = field(default_factory=list)


def _red_prefix(orig_edge_id: str) -> str:
    """红字锚前缀（legacy 形态唯一定义委托 legacy 适配器）。"""
    from meta.core.doc_flow_legacy_adapter import legacy_red_prefix
    return legacy_red_prefix(orig_edge_id)


def _counter_prefix(orig_edge_id: str) -> str:
    """反向边锚前缀（derive_key = 前缀 + 退货单 ID）。"""
    return "count:{0}:".format(orig_edge_id)


def _rev_prefix(orig_edge_id: str) -> str:
    """补偿边锚前缀（derive_key = 前缀 + 冲销单 ID）。"""
    return "rev:{0}:".format(orig_edge_id)


def _read_edge(app_ds, edge_id: str) -> Dict[str, Any]:
    """读边行；不存在 → EDGE_NOT_FOUND（fail-closed）。"""
    cols = ("id", "source_bo", "source_id", "source_item",
            "target_bo", "target_id", "target_item", "quantity",
            "quantity_sign", "rule_id", "status", "pool", "unit",
            "amount", "currency", "derive_key")
    rows = app_ds.execute(
        "SELECT {0} FROM doc_flow_edges WHERE id=?".format(", ".join(cols)),
        (edge_id,),
    ).fetchall()
    if not rows:
        raise DocFlowDeriveError(
            "EDGE_NOT_FOUND", "边不存在: {0}".format(edge_id)
        )
    return dict(zip(cols, rows[0]))


def _find_edge_by_derive_key(app_ds, derive_key: str) -> Optional[str]:
    rows = app_ds.execute(
        "SELECT id FROM doc_flow_edges WHERE derive_key=?", (derive_key,),
    ).fetchall()
    return rows[0][0] if rows else None


def _active_sum_by_prefix(app_ds, prefix: str, sign: str) -> float:
    """锚定前缀（derive_key）的 active 边数量合计（B/C 档上限守卫用）。"""
    rows = app_ds.execute(
        "SELECT COALESCE(SUM(quantity), 0) FROM doc_flow_edges"
        " WHERE quantity_sign=? AND status='active' AND substr(derive_key, 1, ?)=?",
        (sign, len(prefix), prefix),
    ).fetchall()
    return _num(rows[0][0]) if rows else 0.0


def reverse_edge(app_ds, edge_id: str, *,
                 reversed_by: str = "") -> ReversalResult:
    """A 档：全冲销——原边 status active → reversed（边保留，视图不计）。

    级联：该边名下（derive_key 'red:' 前缀锚定）的 active 红字子边在同一
    事务内一并置 reversed——防止"原边 0 − 红字"的负聚合（§7.6）。

    幂等：已 reversed 的边重复调用 → replay=True（零变更）。

    Args:
        edge_id: 目标边 ID（任何 active 边；红字边也可反转 = 撤销误调整）
        reversed_by: 执行者（仅记日志；权威锚 = 业务红字单，见模块 docstring）
    """
    with app_ds.transaction():
        edge = _read_edge(app_ds, edge_id)
        if edge["status"] == "reversed":
            return ReversalResult(edge_id=edge_id, kind="reversed", replay=True)
        if edge["status"] != "active":
            raise DocFlowDeriveError(
                "EDGE_STATUS_UNKNOWN",
                "边状态异常（拒绝翻转）: {0} status={1}".format(
                    edge_id, edge["status"]),
            )

        compensated = app_ds.execute(
            "SELECT 1 FROM doc_flow_edges WHERE reverses_edge_id=?"
            " AND edge_kind='reversal' AND status='active' LIMIT 1",
            (edge_id,),
        ).fetchall()
        if compensated:
            raise DocFlowDeriveError(
                "EDGE_HAS_COMPENSATION",
                "边已被补偿事实冲销，禁止原地翻转: {0}".format(edge_id),
            )

        cascaded: List[str] = []
        prefix = _red_prefix(edge_id)
        children = app_ds.execute(
            "SELECT id FROM doc_flow_edges"
            " WHERE quantity_sign='red' AND status='active'"
            " AND substr(derive_key, 1, ?)=?",
            (len(prefix), prefix),
        ).fetchall()
        for (child_id,) in children:
            cursor = app_ds.execute(
                "UPDATE doc_flow_edges SET status='reversed'"
                " WHERE id=? AND status='active'",
                (child_id,),
            )
            if cursor.rowcount != 1:
                raise DocFlowDeriveError(
                    "REVERSE_ROWCOUNT_MISMATCH",
                    "级联反转未命中唯一行: {0}".format(child_id),
                )
            cascaded.append(child_id)

        cursor = app_ds.execute(
            "UPDATE doc_flow_edges SET status='reversed'"
            " WHERE id=? AND status='active'",
            (edge_id,),
        )
        if cursor.rowcount != 1:
            raise DocFlowDeriveError(
                "REVERSE_ROWCOUNT_MISMATCH",
                "反转未命中唯一行: {0}".format(edge_id),
            )
        if reversed_by:
            logger.info("[DocFlow] 边 %s 被 %s 反转（级联红字 %d 条）",
                        edge_id, reversed_by, len(cascaded))
        return ReversalResult(edge_id=edge_id, kind="reversed",
                              replay=False, cascaded_edges=cascaded)


def release_target_edges(app_ds, target_bo: str, target_ids,
                         *, reversed_by: str = "") -> Dict[str, List[str]]:
    """下游单据取消 → 释放其名下正向边对上游的占用（边保留，视图不计）。

    边方向为「上游计划行 → 下游明细行」，故按 target 侧定位：
    target_bo / target_id ∈ target_ids 且 status='active' 且
    quantity_sign='normal' 的边逐条 reverse_edge。

    幂等：已 reversed 的边不再命中查询，重复取消不会二次翻转。

    Returns:
        {'released': [边 ID...], 'replay': [幂等重放的边 ID...]}
    """
    ids = [str(value) for value in (target_ids or []) if value not in (None, "")]
    if not target_bo or not ids:
        return {"released": [], "replay": []}
    placeholders = ", ".join(["?"] * len(ids))
    try:
        rows = app_ds.execute(
            "SELECT id FROM doc_flow_edges WHERE target_bo=?"
            " AND target_id IN ({0}) AND status='active'"
            " AND quantity_sign='normal' ORDER BY id".format(placeholders),
            tuple([target_bo] + ids),
        ).fetchall()
    except Exception as error:  # noqa: BLE001 - 单据流未启用的库无此表
        if "no such table" not in str(error) and "does not exist" not in str(error):
            raise
        logger.warning("[DocFlow] 边表不可读，跳过取消释放 %s: %s",
                       target_bo, error)
        return {"released": [], "replay": []}
    released: List[str] = []
    replay: List[str] = []
    with app_ds.transaction():
        for row in rows:
            edge_id = row["id"] if isinstance(row, dict) else row[0]
            result = reverse_edge(app_ds, edge_id, reversed_by=reversed_by)
            if result.replay:
                replay.append(edge_id)
            else:
                released.append(edge_id)
    logger.info("[DocFlow] 取消释放 %s 目标边：翻转 %d 条，重放 %d 条（%s）",
                target_bo, len(released), len(replay), reversed_by)
    return {"released": released, "replay": replay}


def red_ink_edge(app_ds, orig_edge_id: str, *, quantity: float, ref_id: str,
                 derived_by: str = "") -> ReversalResult:
    """C 档：数量调整——同方向红字新边（quantity_sign='red'，status=active）。

    参数:
        quantity: 调整量（>0；聚合按 −quantity 计，§7.4）
        ref_id: 红字单 ID（必填，业务权威锚；同 ref 重放 = 幂等）
    守卫:
        原边须 active 且 quantity_sign='normal'（RED_ORIG_NOT_ACTIVE_NORMAL）；
        Σ(本原边 active 红字) + 本次 ≤ 原边 quantity（RED_OVER_ORIGINAL）。
    """
    qty = _num(quantity)
    if not ref_id:
        raise DocFlowDeriveError(
            "REF_ID_REQUIRED",
            "红字边必须携带红字单 ID（ref_id，业务权威锚）",
        )
    if qty <= 0:
        raise DocFlowDeriveError(
            "INVALID_QUANTITY",
            "红字数量必须 > 0（同方向新增请走 derive），实际: {0}".format(quantity),
        )

    now = now_iso()
    with app_ds.transaction():
        orig = _read_edge(app_ds, orig_edge_id)

        # 幂等身份 = 7 元组（rule_id 含 #red:{ref} 锚定后缀）
        red_rule_id = "{0}#red:{1}".format(orig["rule_id"], ref_id)
        key = (orig["source_bo"], orig["source_id"], orig["source_item"],
               orig["target_bo"], orig["target_id"], orig["target_item"],
               red_rule_id)
        existing = _find_edge_by_key(app_ds, key)
        if existing:
            return ReversalResult(edge_id=existing, kind="red_ink", replay=True)

        if orig["status"] != "active" or orig["quantity_sign"] != "normal":
            raise DocFlowDeriveError(
                "RED_ORIG_NOT_ACTIVE_NORMAL",
                "红字仅可挂 active 正向边: {0} status={1} sign={2}".format(
                    orig_edge_id, orig["status"], orig["quantity_sign"]),
            )
        orig_qty = _num(orig["quantity"])
        red_total = _active_sum_by_prefix(
            app_ds, _red_prefix(orig_edge_id), "red"
        )
        if red_total + qty > orig_qty + _QTY_EPSILON:
            raise DocFlowDeriveError(
                "RED_OVER_ORIGINAL",
                "红字合计不得超过原边数量: 原边={0}, 已有红字={1}, 本次={2}".format(
                    orig_qty, red_total, qty),
            )

        edge_id = uuid.uuid4().hex
        try:
            app_ds.insert(DOC_FLOW_EDGES_TABLE, {
                "id": edge_id,
                "source_bo": orig["source_bo"],
                "source_id": str(orig["source_id"]),
                "source_item": orig["source_item"],
                "target_bo": orig["target_bo"],
                "target_id": str(orig["target_id"]),
                "target_item": orig["target_item"],
                "quantity": qty,
                "amount": 0,
                "currency": str(orig["currency"] or ""),
                "unit": str(orig["unit"] or ""),
                "quantity_sign": "red",
                "rule_id": red_rule_id,
                "derived_at": now,
                "derived_by": derived_by,
                "status": "active",
                "pool": orig["pool"],
                "source_instance_id": "",
                "target_instance_id": "",
                "derive_key": _red_prefix(orig_edge_id) + ref_id,
            })
        except Exception as e:  # noqa: BLE001 - 唯一索引冲突 → 幂等重放兜底
            existing = _find_edge_by_key(app_ds, key)
            if existing:
                logger.warning("[DocFlow] 红字边冲突但命中既有边（并发重放）: %s", e)
                return ReversalResult(edge_id=existing, kind="red_ink",
                                      replay=True)
            raise
        return ReversalResult(edge_id=edge_id, kind="red_ink", replay=False)


def counter_edge(app_ds, platform_ds, orig_edge_id: str, *,
                 return_rule_id: str, quantity: float, ref_id: str,
                 target_data: Optional[Dict[str, Any]] = None,
                 derived_by: str = "") -> ReversalResult:
    """B 档：部分冲销——以原边 target 三元组为源，走既有 derive 建反向边。

    退货单等目标单据由目标映射链正常落库（create/attach 语义同 derive）；
    "退货不冲订单行"（§7.3）：新边从交货侧起算，正向聚合 ≠ 回冲原边。

    参数:
        return_rule_id: 回流规则（source_bo 必须 = 原边 target_bo）
        quantity: 退货量（>0）
        ref_id: 退货单 ID（必填，业务权威锚；同 ref 重放 = 幂等）
    守卫:
        原边须 active 且 quantity_sign='normal'（COUNTER_ORIG_NOT_ACTIVE）；
        规则源 BO 错配 → COUNTER_RULE_MISMATCH；
        Σ(本原边 active 退货) + 本次 ≤ 原边 quantity（COUNTER_OVER_RETURN）；
        derive 自身的 Σ 校验（退货池 ≤ 交货行数量）照常生效。
    """
    qty = _num(quantity)
    if not ref_id:
        raise DocFlowDeriveError(
            "REF_ID_REQUIRED",
            "反向边必须携带退货单 ID（ref_id，业务权威锚）",
        )
    if qty <= 0:
        raise DocFlowDeriveError(
            "INVALID_QUANTITY",
            "退货数量必须 > 0（正向新增请走 derive），实际: {0}".format(quantity),
        )

    from meta.core.rule_provider import get_doc_flow_rule as get_rule
    rule = get_rule(platform_ds, return_rule_id)
    if rule is None:
        raise DocFlowDeriveError(
            "RULE_NOT_FOUND", "规则不存在: {0}".format(return_rule_id)
        )

    orig = _read_edge(app_ds, orig_edge_id)

    # 幂等：同退货单（ref）已落边 → 重放，不再校验后续守卫
    derive_key = _counter_prefix(orig_edge_id) + ref_id
    existing = _find_edge_by_derive_key(app_ds, derive_key)
    if existing:
        return ReversalResult(edge_id=existing, kind="counter", replay=True)

    if orig["status"] != "active" or orig["quantity_sign"] != "normal":
        raise DocFlowDeriveError(
            "COUNTER_ORIG_NOT_ACTIVE",
            "反向边仅可挂 active 正向边: {0} status={1} sign={2}".format(
                orig_edge_id, orig["status"], orig["quantity_sign"]),
        )
    if rule["source_bo"] != orig["target_bo"]:
        raise DocFlowDeriveError(
            "COUNTER_RULE_MISMATCH",
            "回流规则源 BO 必须等于原边目标 BO: 规则={0} 原边目标={1}".format(
                rule["source_bo"], orig["target_bo"]),
        )
    returned = _active_sum_by_prefix(
        app_ds, _counter_prefix(orig_edge_id), "normal"
    )
    if returned + qty > _num(orig["quantity"]) + _QTY_EPSILON:
        raise DocFlowDeriveError(
            "COUNTER_OVER_RETURN",
            "退货合计不得超过原边数量: 原边={0}, 已退={1}, 本次={2}".format(
                _num(orig["quantity"]), returned, qty),
        )

    result = derive(
        app_ds, platform_ds, return_rule_id,
        source_id=orig["target_id"], source_item=str(orig["target_item"] or ""),
        quantity=qty, target_data=dict(target_data or {}),
        derived_by=derived_by, derive_key=derive_key,
    )
    return ReversalResult(edge_id=result.edge_id, kind="counter",
                          replay=result.replay)


def compensate_edge(app_ds, orig_edge_id: str, *,
                    ref_id: str, derived_by: str = "") -> ReversalResult:
    """追加补偿事实：不改原边，新边 ``edge_kind='reversal'`` 指向原边。

    数量语义: 补偿边取原边反号（normal → red，red → normal），因此现有聚合
    口径 ``Σ(active normal) − Σ(active red)`` 无需改动即可归零；原边与既有
    红字子边全部保留，历史可重建（D3 / R-SF-03 / R-SF-04）。

    幂等: ``derive_key='rev:<原边id>:<ref_id>'`` 命中即重放；
    同一原边的 active 补偿合计不得超过原边数量（COMPENSATE_OVER_ORIGINAL）。
    """
    ref = str(ref_id or "")
    if not ref:
        raise DocFlowDeriveError(
            "REF_ID_REQUIRED", "补偿边必须携带冲销单 ID（ref_id，业务权威锚）"
        )

    with app_ds.transaction():
        orig = _read_edge(app_ds, orig_edge_id)
        if orig["status"] != "active":
            raise DocFlowDeriveError(
                "COMPENSATE_ORIG_REVERSED",
                "仅 active 边可被补偿: {0} status={1}".format(
                    orig_edge_id, orig["status"]),
            )

        derive_key = _rev_prefix(orig_edge_id) + ref
        existing = _find_edge_by_derive_key(app_ds, derive_key)
        if existing:
            return ReversalResult(edge_id=existing, kind="compensation",
                                  replay=True)

        orig_qty = _num(orig["quantity"])
        rows = app_ds.execute(
            "SELECT COALESCE(SUM(quantity), 0) FROM doc_flow_edges"
            " WHERE reverses_edge_id=? AND edge_kind='reversal'"
            " AND status='active'",
            (orig_edge_id,),
        ).fetchall()
        compensated = _num(rows[0][0]) if rows else 0.0
        if compensated + orig_qty > orig_qty + _QTY_EPSILON:
            raise DocFlowDeriveError(
                "COMPENSATE_OVER_ORIGINAL",
                "补偿合计不得超过原边数量: 原边={0}, 已补偿={1}".format(
                    orig_qty, compensated),
            )

        rev_sign = "red" if orig["quantity_sign"] == "normal" else "normal"
        edge_id = uuid.uuid4().hex
        row = {
            "id": edge_id,
            "source_bo": orig["source_bo"],
            "source_id": str(orig["source_id"]),
            "source_item": orig["source_item"],
            "target_bo": orig["target_bo"],
            "target_id": str(orig["target_id"]),
            "target_item": orig["target_item"],
            "quantity": orig_qty,
            # 金额随原边反号（价值合同：补偿后 v_doc_flow_consumed_amount 同步归零）
            "amount": _num(orig.get("amount")),
            "currency": str(orig["currency"] or ""),
            "unit": str(orig["unit"] or ""),
            "quantity_sign": rev_sign,
            "rule_id": "{0}#rev:{1}".format(orig["rule_id"], ref),
            "derived_at": now_iso(),
            "derived_by": derived_by,
            "status": "active",
            "pool": orig["pool"],
            "source_instance_id": "",
            "target_instance_id": "",
            "derive_key": derive_key,
            "edge_kind": "reversal",
            "reverses_edge_id": orig_edge_id,
        }
        try:
            app_ds.insert(DOC_FLOW_EDGES_TABLE, row)
        except Exception as e:  # noqa: BLE001 - 唯一索引冲突 → 幂等重放兜底
            existing = _find_edge_by_derive_key(app_ds, derive_key)
            if existing:
                logger.warning("[DocFlow] 补偿边冲突但命中既有边（并发重放）: %s", e)
                return ReversalResult(edge_id=existing, kind="compensation",
                                      replay=True)
            raise
        return ReversalResult(edge_id=edge_id, kind="compensation",
                              replay=False)


# ─────────────────────────────────────────────────────────────────────────────
# [S9 A3] 结构化追加写入原语（唯一新写入入口；原边不改/不级联/无前缀身份）
# ─────────────────────────────────────────────────────────────────────────────

_APPEND_KINDS = ("reversal", "red_ink", "counter")


def _ensure_identity_schema(app_ds) -> None:
    try:
        require_identity_columns(app_ds)
    except DocFlowIdentityError as err:
        raise DocFlowDeriveError(err.code, err.message)


def _read_orig_for_append(app_ds, edge_id: str) -> Dict[str, Any]:
    cols = ("id", "source_bo", "source_id", "source_item",
            "target_bo", "target_id", "target_item", "quantity",
            "amount", "quantity_sign", "rule_id", "status", "pool", "unit",
            "currency", "tenant_id", "edge_kind")
    rows = app_ds.execute(
        "SELECT {0} FROM doc_flow_edges WHERE id=?".format(", ".join(cols)),
        (edge_id,),
    ).fetchall()
    if not rows:
        raise DocFlowDeriveError(
            "EDGE_NOT_FOUND", "边不存在: {0}".format(edge_id))
    return dict(zip(cols, rows[0]))


def _find_structured_edge(app_ds, orig: Dict[str, Any], rule_id: str,
                          edge_kind: str, ref_type: str,
                          ref_id: str) -> Optional[str]:
    rows = app_ds.execute(
        "SELECT id FROM doc_flow_edges WHERE tenant_id=?"
        " AND rule_id=? AND source_bo=? AND source_id=?"
        " AND COALESCE(source_item,'')=? AND target_bo=? AND target_id=?"
        " AND COALESCE(target_item,'')=? AND reverses_edge_id=?"
        " AND biz_ref_type=? AND biz_ref_id=? AND edge_kind=? LIMIT 1",
        (int(orig.get("tenant_id") or 0), rule_id,
         orig["source_bo"], str(orig["source_id"]),
         str(orig["source_item"] or ""), orig["target_bo"],
         str(orig["target_id"]), str(orig["target_item"] or ""),
         str(orig["id"]), ref_type, ref_id, edge_kind),
    ).fetchall()
    return rows[0][0] if rows else None


def _linked_active_sum(app_ds, orig_id: str, edge_kind: str) -> float:
    rows = app_ds.execute(
        "SELECT COALESCE(SUM(quantity),0) FROM doc_flow_edges"
        " WHERE status='active' AND edge_kind=? AND reverses_edge_id=?",
        (edge_kind, orig_id),
    ).fetchall()
    return _num(rows[0][0]) if rows else 0.0


def _legacy_red_sum(app_ds, orig_id: str) -> float:
    """legacy 兼容：红字子边（quantity_sign='red'，旧 red:{id}: 前缀）计入守恒基数。"""
    prefix = _red_prefix(orig_id)
    rows = app_ds.execute(
        "SELECT COALESCE(SUM(quantity),0) FROM doc_flow_edges"
        " WHERE status='active' AND quantity_sign='red'"
        " AND COALESCE(edge_kind,'normal')='normal'"
        " AND substr(derive_key,1,?)=?",
        (len(prefix), prefix),
    ).fetchall()
    return _num(rows[0][0]) if rows else 0.0


def _append_fact(app_ds, orig_edge_id: str, *, edge_kind: str,
                 quantity: Optional[float], ref_type: str, ref_id: str,
                 derived_by: str = "") -> ReversalResult:
    if edge_kind not in _APPEND_KINDS:
        raise DocFlowDeriveError(
            "INVALID_EDGE_KIND",
            "追加事实类型非法: {0}".format(edge_kind))

    _ensure_identity_schema(app_ds)
    try:
        ref_type, ref_id = normalize_biz_ref(ref_type, ref_id)
    except DocFlowIdentityError as err:
        raise DocFlowDeriveError(err.code, err.message)

    with app_ds.transaction():
        orig = _read_orig_for_append(app_ds, orig_edge_id)
        try:
            rule_id = structured_rule_id(orig["rule_id"], ref_type, ref_id)
        except DocFlowIdentityError as err:
            raise DocFlowDeriveError(err.code, err.message)

        # 幂等重放：同结构化锚命中既有事实（零新增）
        existing = _find_structured_edge(
            app_ds, orig, rule_id, edge_kind, ref_type, ref_id)
        if existing:
            return ReversalResult(
                edge_id=existing, kind=edge_kind, replay=True)

        if orig["status"] != "active":
            raise DocFlowDeriveError(
                "DOC_FLOW_REVERSAL_EDGE_REVERSED",
                "对非 active 边执行冲销: {0} status={1}".format(
                    orig_edge_id, orig["status"]),
            )

        orig_qty = _num(orig["quantity"])
        if quantity is None:
            if edge_kind != "reversal":
                raise DocFlowDeriveError(
                    "INVALID_QUANTITY",
                    "{0} 必须提供 quantity".format(edge_kind))
            qty = orig_qty
        else:
            qty = _num(quantity)
        if qty <= 0:
            raise DocFlowDeriveError(
                "INVALID_QUANTITY",
                "追加事实数量必须 > 0，实际: {0}".format(quantity))

        if edge_kind == "red_ink":
            if orig["quantity_sign"] != "normal":
                raise DocFlowDeriveError(
                    "RED_ORIG_NOT_ACTIVE_NORMAL",
                    "红字仅可挂 active 正向边: {0} sign={1}".format(
                        orig_edge_id, orig["quantity_sign"]),
                )
            used = _linked_active_sum(app_ds, orig_edge_id, "red_ink") \
                + _legacy_red_sum(app_ds, orig_edge_id)
            sign = "red"
            amount = 0.0
        elif edge_kind == "counter":
            if orig["quantity_sign"] != "normal":
                raise DocFlowDeriveError(
                    "COUNTER_ORIG_NOT_ACTIVE",
                    "反向边仅可挂 active 正向边: {0} sign={1}".format(
                        orig_edge_id, orig["quantity_sign"]),
                )
            used = _linked_active_sum(app_ds, orig_edge_id, "counter")
            sign = "normal"
            amount = 0.0
        else:
            used = _linked_active_sum(app_ds, orig_edge_id, "reversal")
            sign = "red" if orig["quantity_sign"] == "normal" else "normal"
            orig_amount = _num(orig.get("amount"))
            amount = (orig_amount * qty / orig_qty) if orig_qty > 0 else 0.0

        reversible = max(orig_qty - used, 0.0)
        if used + qty > orig_qty + _QTY_EPSILON:
            raise DocFlowDeriveError(
                "DOC_FLOW_REVERSAL_OVER_QTY",
                "冲销数量超过可冲量: 原边={0}, 已占用={1}, 本次={2}".format(
                    orig_qty, used, qty),
            )

        edge_id = uuid.uuid4().hex
        row = {
            "id": edge_id,
            "source_bo": orig["source_bo"],
            "source_id": str(orig["source_id"]),
            "source_item": orig["source_item"],
            "target_bo": orig["target_bo"],
            "target_id": str(orig["target_id"]),
            "target_item": orig["target_item"],
            "quantity": qty,
            "amount": amount,
            "currency": str(orig["currency"] or ""),
            "unit": str(orig["unit"] or ""),
            "quantity_sign": sign,
            "rule_id": rule_id,
            "derived_at": now_iso(),
            "derived_by": derived_by,
            "status": "active",
            "pool": orig["pool"],
            "tenant_id": int(orig.get("tenant_id") or 0),
            "source_instance_id": "",
            "target_instance_id": "",
            "derive_key": "",
            "edge_kind": edge_kind,
            "reverses_edge_id": str(orig_edge_id),
            "biz_ref_type": ref_type,
            "biz_ref_id": ref_id,
        }
        try:
            app_ds.insert(DOC_FLOW_EDGES_TABLE, row)
        except Exception as error:  # noqa: BLE001 - 唯一索引冲突 → 幂等重放兜底
            existing = _find_structured_edge(
                app_ds, orig, rule_id, edge_kind, ref_type, ref_id)
            if existing:
                logger.warning(
                    "[DocFlow] 结构化追加边冲突但命中既有边（并发重放）: %s",
                    error)
                return ReversalResult(
                    edge_id=existing, kind=edge_kind, replay=True)
            raise
        logger.info(
            "[DocFlow] 追加 %s 边 %s：原边=%s qty=%s rule_id=%s ref=%s:%s"
            "（可冲 before=%s after=%s）",
            edge_kind, edge_id, orig_edge_id, qty, rule_id,
            ref_type, ref_id, reversible, reversible - qty)
        return ReversalResult(edge_id=edge_id, kind=edge_kind, replay=False)


def append_reversal(app_ds, orig_edge_id: str, *, biz_ref_type: str,
                    biz_ref_id: str, quantity: Optional[float] = None,
                    derived_by: str = "") -> ReversalResult:
    """A 档全额/部分反号追加补偿（原边保持 active，不级联改红字子边）。"""
    return _append_fact(
        app_ds, orig_edge_id, edge_kind="reversal", quantity=quantity,
        ref_type=biz_ref_type, ref_id=biz_ref_id, derived_by=derived_by)


def append_red_ink(app_ds, orig_edge_id: str, *, biz_ref_type: str,
                   biz_ref_id: str, quantity: float,
                   derived_by: str = "") -> ReversalResult:
    """C 档红字调整：追加 edge_kind=red_ink / quantity_sign=red 事实。"""
    return _append_fact(
        app_ds, orig_edge_id, edge_kind="red_ink", quantity=quantity,
        ref_type=biz_ref_type, ref_id=biz_ref_id, derived_by=derived_by)


def append_counter(app_ds, orig_edge_id: str, *, biz_ref_type: str,
                   biz_ref_id: str, quantity: float,
                   derived_by: str = "") -> ReversalResult:
    """B 档部分冲销/财务反向调整（需显式登记例外）：追加 edge_kind=counter。"""
    return _append_fact(
        app_ds, orig_edge_id, edge_kind="counter", quantity=quantity,
        ref_type=biz_ref_type, ref_id=biz_ref_id, derived_by=derived_by)