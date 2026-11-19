# -*- coding: utf-8 -*-
"""[T3 2026-11-19] 统一交付生命周期 — 里程碑派生 / 迁移校验 / 适用里程碑。

单一事实:
- 里程碑顺序与迁移表来自 `meta/schemas/delivery.yaml` 的 milestones / transitions
  段（经 yaml_loader 装载），本模块不复制常量表。
- 某单据类型启用哪些节点来自 type_definitions.milestone_flow（spec §4.5）。

分层纪律（复用 task_state_machine 的模式，不新建引擎）:
- 纯逻辑：不做 DB 读写、不发事件、不写审计；外部事实由调用方查好后传入。
- fail-closed：flow 外里程碑 / 表外迁移 / 终态迁出一律拒绝。

对应方案:
  docs/specs/spec-unified-delivery-2026-11-18.md §4.4 / §12 / §14 T3
  docs/specs/spec-delivery-t3-lifecycle-2026-11-19/spec.md
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core.yaml_loader import load_yaml_file

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# 常量（仅放 spec 固定语义；里程碑顺序一律读 YAML）
# ─────────────────────────────────────────────────────────────────────────────

DRAFT = "draft"
#: §4.4 默认最小链：只管到货、直送入库
DEFAULT_FLOW: Tuple[str, ...] = ("arrived", "posted")
#: 终态：进入后无出边
TERMINAL_STATES = frozenset({"reversed", "cancelled"})
#: §12.2 数量门槛三档
ADVANCE_RULES = ("all_lines", "any_line", "first_event")

DLV_STATE_INVALID = "DLV_STATE_INVALID"
DLV_STATE_REGRESS = "DLV_STATE_REGRESS"
DLV_MILESTONE_NOT_IN_FLOW = "DLV_MILESTONE_NOT_IN_FLOW"
DLV_INVALID_TRANSITION = "DLV_INVALID_TRANSITION"
DLV_CONFIG_INVALID = "DLV_CONFIG_INVALID"
DLV_TRANSIT_CONFIG_INVALID = "DLV_TRANSIT_CONFIG_INVALID"

#: §34.3 在途承载模式：none=不登记 / memo=台账登记 / inventory=在途库存
TRANSIT_MODES = ("none", "memo", "inventory")

#: §11.4 欠交策略：create=自动建后续交付单 / close=余量归零 / ask=待决策
BACKORDER_POLICIES = ("create", "close", "ask")
BACKORDER_POLICY_DEFAULT = "ask"

_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "delivery.yaml"

#: 配置缺失（旧库 / 测试库无 type_definitions 行）时按 doc_type 兜底，
#: 与 v296 种子同源，避免退回 DEFAULT_FLOW 丢失 released / shipped 节点。
_DOC_TYPE_FALLBACK_FLOW = {
    "sales_delivery": ("released", "shipped", "arrived"),
    "purchase_delivery": ("arrived", "posted"),
    "internal_transfer": ("shipped", "arrived"),
    "sales_return": ("arrived", "posted"),
    "purchase_return": ("released", "shipped", "posted"),
}

#: 里程碑 → 数量字段（advance_rule 门槛）
_QUANTITY_FIELD = {
    "shipped": "shipped_qty",
    "arrived": "arrived_qty",
    "posted": "posted_qty",
}

#: mtime → (里程碑顺序, {(from, to): action})
_definition_cache: Dict[float, Tuple[Tuple[str, ...], Dict[Tuple[str, str], str]]] = {}


class DeliveryStateError(Exception):
    """交付状态 / 配置非法（携带 `DLV_*` 错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__("{0}: {1}".format(code, message))


# ─────────────────────────────────────────────────────────────────────────────
# 元数据装载（delivery.yaml 为唯一事实源）
# ─────────────────────────────────────────────────────────────────────────────

def _load_definition() -> Tuple[Tuple[str, ...], Dict[Tuple[str, str], str]]:
    try:
        mtime = _SCHEMA_PATH.stat().st_mtime
    except OSError as exc:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID, "交付元数据缺失: {0}".format(_SCHEMA_PATH)) from exc

    cached = _definition_cache.get(mtime)
    if cached is not None:
        return cached

    obj = load_yaml_file(str(_SCHEMA_PATH))
    if obj is None or not obj.milestones:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID, "delivery.yaml 未声明 milestones 或装载失败")

    order = tuple(m.id for m in obj.milestones)
    rules = {(t.from_state, t.to_state): t.action for t in obj.transitions}
    definition = (order, rules)
    _definition_cache.clear()
    _definition_cache[mtime] = definition
    return definition


def milestone_order() -> Tuple[str, ...]:
    """delivery.yaml 声明的里程碑顺序（含 draft）。"""
    return _load_definition()[0]


def transition_rules() -> Dict[Tuple[str, str], str]:
    """delivery.yaml 声明的迁移表 `{(from, to): action}`（副本）。"""
    return dict(_load_definition()[1])


_metadata_cache: Dict[float, Tuple[Dict[str, Any], ...]] = {}


def milestone_metadata() -> Tuple[Dict[str, Any], ...]:
    """delivery.yaml 里程碑节点元数据（顺序同 milestone_order）。"""
    _load_definition()
    try:
        mtime = _SCHEMA_PATH.stat().st_mtime
    except OSError as exc:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID, "交付元数据缺失: {0}".format(_SCHEMA_PATH)) from exc

    cached = _metadata_cache.get(mtime)
    if cached is not None:
        return cached

    obj = load_yaml_file(str(_SCHEMA_PATH))
    meta = tuple({
        "id": m.id,
        "label": getattr(m, "label", None) or m.id,
        "stage": getattr(m, "stage", None),
        "reached_at_field": getattr(m, "reached_at_field", None),
        "evidence": list(getattr(m, "evidence", None) or []),
    } for m in obj.milestones)
    _metadata_cache.clear()
    _metadata_cache[mtime] = meta
    return meta


# ─────────────────────────────────────────────────────────────────────────────
# 配置对象（type_definitions 行 → 交付类型配置）
# ─────────────────────────────────────────────────────────────────────────────

def _get(source: Any, key: str, default: Any = None) -> Any:
    if source is None:
        return default
    if isinstance(source, Mapping):
        return source.get(key, default)
    return getattr(source, key, default)


def _normalize_flow(raw: Any) -> Tuple[str, ...]:
    """归一 milestone_flow：支持 `→` / `->` / `,` 分隔或序列。"""
    if raw is None:
        return ()
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return ()
        for sep in ("→", "->", ","):
            text = text.replace(sep, "\n")
        parts = [p.strip() for p in text.splitlines()]
    else:
        parts = [str(p).strip() for p in raw]
    parts = [p for p in parts if p]

    order = milestone_order()
    for part in parts:
        if part == DRAFT or part not in order:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "milestone_flow 含非法里程碑 {0!r}（合法值: {1}）".format(
                    part, [m for m in order if m != DRAFT]))
    return tuple(parts)


def _config_number(value: Any, default: float, label: str) -> float:
    """解析交付差异配置数值：空值取默认；非数值 fail-closed。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        raise DeliveryStateError(
            DLV_CONFIG_INVALID,
            "{0}={1!r} 非法（应为数值）".format(label, value))


@dataclass(frozen=True)
class DeliveryTypeConfig:
    """单据类型的交付执行配置（type_definitions，scope_bo='delivery'）。"""

    milestone_flow: Tuple[str, ...] = ()
    asn_required: bool = False
    pod_required: bool = False
    rejection_enabled: bool = False
    carrier_required: bool = False
    putaway_required: bool = False
    advance_rule: str = "all_lines"
    #: [T13a] 在途配置（配置期来源；建单时快照到 deliveries）
    transit_mode: str = "none"
    transit_location_id: Any = None
    transit_org_id: Any = None
    transit_overdue_days: Any = None
    #: [K7a] 签收差异配置（spec §11.4）
    tolerance_qty: float = 0.0
    tolerance_pct: float = 0.0
    backorder_policy: str = "ask"
    claim_window_days: int = 30

    @classmethod
    def from_row(cls, row: Any) -> "DeliveryTypeConfig":
        if row is None:
            return cls()
        if isinstance(row, cls):
            return row

        rule = str(_get(row, "advance_rule") or "all_lines").strip()
        if rule not in ADVANCE_RULES:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "advance_rule={0!r} 非法（合法值: {1}）".format(rule, list(ADVANCE_RULES)))

        # [T13a] 在途承载模式：空值按 none；非法值直接拒绝装载
        transit_mode = str(_get(row, "transit_mode") or "none").strip().lower()
        if transit_mode not in TRANSIT_MODES:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "transit_mode={0!r} 非法（合法值: {1}）".format(
                    transit_mode, list(TRANSIT_MODES)))

        # [K7a] 签收差异配置：空值取默认；范围外 fail-closed
        backorder_policy = str(
            _get(row, "backorder_policy")
            or BACKORDER_POLICY_DEFAULT).strip().lower()
        if backorder_policy not in BACKORDER_POLICIES:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "backorder_policy={0!r} 非法（合法值: {1}）".format(
                    backorder_policy, list(BACKORDER_POLICIES)))

        tolerance_qty = _config_number(
            _get(row, "tolerance_qty"), 0.0, "tolerance_qty")
        if tolerance_qty < 0:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "tolerance_qty={0} 不可为负".format(tolerance_qty))

        tolerance_pct = _config_number(
            _get(row, "tolerance_pct"), 0.0, "tolerance_pct")
        if not 0 <= tolerance_pct <= 100:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "tolerance_pct={0} 必须在 0..100".format(tolerance_pct))

        claim_window_days = _config_number(
            _get(row, "claim_window_days"), 30.0, "claim_window_days")
        if claim_window_days < 0:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "claim_window_days={0} 不可为负".format(claim_window_days))

        cfg = cls(
            milestone_flow=_normalize_flow(_get(row, "milestone_flow")),
            asn_required=bool(_get(row, "asn_required") or False),
            pod_required=bool(_get(row, "pod_required") or False),
            rejection_enabled=bool(_get(row, "rejection_enabled") or False),
            carrier_required=bool(_get(row, "carrier_required") or False),
            putaway_required=bool(_get(row, "putaway_required") or False),
            advance_rule=rule,
            transit_mode=transit_mode,
            transit_location_id=_get(row, "transit_location_id"),
            transit_org_id=_get(row, "transit_org_id"),
            transit_overdue_days=_get(row, "transit_overdue_days"),
            tolerance_qty=tolerance_qty,
            tolerance_pct=tolerance_pct,
            backorder_policy=backorder_policy,
            claim_window_days=int(claim_window_days),
        )
        lint_config(cfg)
        return cfg


def lint_config(cfg: DeliveryTypeConfig,
                direction: Optional[str] = None) -> List[str]:
    """交付类型配置 lint（spec §4.5 L1–L7，加载期执行）。

    L1–L5 违规抛 `DLV_CONFIG_INVALID`；L6 只在给定 `direction` 时产出警告；
    L7（doc_type 唯一方向）由既有的 category → direction 校验负责。
    未配置 `milestone_flow`（旧库 NULL）按默认链处理，不参与 L1/L2。
    """
    flow = cfg.milestone_flow

    # L1：只含 flow 里程碑子集且顺序固定（子集由 _normalize_flow 保证）
    if flow:
        order = [m for m in milestone_order() if m != DRAFT]
        positions = [order.index(m) for m in flow]
        if positions != sorted(positions):
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "L1 milestone_flow 顺序必须固定为 {0}，实际 {1}".format(
                    order, list(flow)))

        # L2：至少含到货或过账之一
        if "arrived" not in flow and "posted" not in flow:
            raise DeliveryStateError(
                DLV_CONFIG_INVALID,
                "L2 milestone_flow 至少需含 arrived / posted，实际 {0}".format(
                    list(flow)))

    # L3 / L4 / L5：开关必须与 flow 节点匹配
    if cfg.asn_required and "shipped" not in flow:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID,
            "L3 asn_required=1 要求 milestone_flow 含 shipped，实际 {0}".format(
                list(flow)))
    if cfg.pod_required and "arrived" not in flow:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID,
            "L4 pod_required=1 要求 milestone_flow 含 arrived，实际 {0}".format(
                list(flow)))
    if cfg.putaway_required and "posted" not in flow:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID,
            "L5 putaway_required=1 要求 milestone_flow 含 posted，实际 {0}".format(
                list(flow)))

    # L6：拒收只对入库方向生效（警告，不阻断加载）
    warnings: List[str] = []
    if cfg.rejection_enabled and direction is not None \
            and str(direction).strip().lower() != "inbound":
        message = ("L6 rejection_enabled=1 但 direction={0!r}，"
                   "拒收配置不会生效".format(direction))
        warnings.append(message)
        logger.warning('[delivery] %s', message)

    # [T13a] L8 / L9：inventory 模式必须绑定在途库位（内部调拨还需在途组织）
    if cfg.transit_mode == "inventory":
        if cfg.transit_location_id in (None, "", 0):
            raise DeliveryStateError(
                DLV_TRANSIT_CONFIG_INVALID,
                "L8 transit_mode=inventory 要求 transit_location_id 非空")
        if direction is not None \
                and str(direction).strip().lower() == "internal" \
                and cfg.transit_org_id in (None, "", 0):
            raise DeliveryStateError(
                DLV_TRANSIT_CONFIG_INVALID,
                "L9 direction=internal 且 transit_mode=inventory "
                "要求 transit_org_id 非空")
    return warnings


def _coerce_config(cfg: Any) -> DeliveryTypeConfig:
    if cfg is None:
        return DeliveryTypeConfig()
    if isinstance(cfg, DeliveryTypeConfig):
        return cfg
    return DeliveryTypeConfig.from_row(cfg)


def _effective_flow(cfg: DeliveryTypeConfig) -> Tuple[str, ...]:
    return cfg.milestone_flow or DEFAULT_FLOW


# ─────────────────────────────────────────────────────────────────────────────
# 里程碑达成判定
# ─────────────────────────────────────────────────────────────────────────────

def _num(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _lines_reached(lines: Optional[Sequence[Any]], milestone: str, rule: str) -> bool:
    if lines is None or rule == "first_event":
        return True
    qty_field = _QUANTITY_FIELD.get(milestone)
    if qty_field is None:
        return True

    valid: List[Any] = []
    for line in lines:
        if _get(line, "is_deleted") or _get(line, "cancelled_at"):
            continue
        if _num(_get(line, "planned_qty")) <= 0:
            continue
        valid.append(line)
    if not valid:
        return True

    def _met(line: Any) -> bool:
        return _num(_get(line, qty_field)) >= _num(_get(line, "planned_qty"))

    if rule == "any_line":
        return any(_met(line) for line in valid)
    # all_lines（默认）
    return all(_met(line) for line in valid)


def _milestone_fact(delivery: Any, milestone: str,
                    cfg: DeliveryTypeConfig) -> bool:
    if milestone == "released":
        return bool(_get(delivery, "released_at"))
    if milestone == "shipped":
        if not _get(delivery, "shipped_at"):
            return False
        return bool(_get(delivery, "asn_no")) if cfg.asn_required else True
    if milestone == "arrived":
        if not _get(delivery, "arrived_at"):
            return False
        return bool(_get(delivery, "pod_received_at")) if cfg.pod_required else True
    if milestone == "posted":
        direction = str(_get(delivery, "direction") or "").strip()
        if direction == "outbound":
            return bool(_get(delivery, "posted_out_at"))
        if direction == "inbound":
            return bool(_get(delivery, "posted_in_at"))
        if direction == "internal":
            return (bool(_get(delivery, "posted_out_at"))
                    and bool(_get(delivery, "posted_in_at")))
        # 方向未落库时回退单侧时刻（兼容旧数据）
        return bool(_get(delivery, "posted_at"))
    if milestone == "closed":
        return bool(_get(delivery, "closed_at"))
    raise DeliveryStateError(DLV_STATE_INVALID, "未知里程碑 {0!r}".format(milestone))


def milestone_reached(delivery: Any, milestone: str, cfg: Any = None,
                      lines: Optional[Sequence[Any]] = None) -> bool:
    """单个里程碑是否达成（时间戳 + 开关 + advance_rule 数量门槛）。"""
    cfg = _coerce_config(cfg)
    if milestone == DRAFT:
        return True
    if not _milestone_fact(delivery, milestone, cfg):
        return False
    return _lines_reached(lines, milestone, cfg.advance_rule)


def derive_status(delivery: Any, cfg: Any = None,
                  lines: Optional[Sequence[Any]] = None) -> str:
    """派生状态（§12.2）：reversed > cancelled > 最远达成里程碑 > draft。"""
    cfg = _coerce_config(cfg)
    if _get(delivery, "reversed_at"):
        return "reversed"
    if _get(delivery, "cancelled_at"):
        return "cancelled"

    flow = _effective_flow(cfg)
    reached = DRAFT
    for milestone in milestone_order():
        if milestone == DRAFT or milestone not in flow:
            continue
        if milestone_reached(delivery, milestone, cfg, lines):
            reached = milestone
    return reached


# ─────────────────────────────────────────────────────────────────────────────
# 迁移校验（§12.3）
# ─────────────────────────────────────────────────────────────────────────────

def is_terminal(state: str) -> bool:
    return state in TERMINAL_STATES


def _index(order: Tuple[str, ...], state: str) -> int:
    try:
        return order.index(state)
    except ValueError:
        raise DeliveryStateError(
            DLV_STATE_INVALID,
            "未知状态 {0!r}（合法值: {1}）".format(state, list(order)))


def applicable_milestones(cfg: Any = None) -> Tuple[str, ...]:
    """draft + 本类型启用的里程碑（按 YAML 顺序）。"""
    cfg = _coerce_config(cfg)
    flow = _effective_flow(cfg)
    result = [DRAFT]
    for milestone in milestone_order():
        if milestone != DRAFT and milestone in flow:
            result.append(milestone)
    return tuple(result)


def assert_transition(from_state: str, to_state: str, cfg: Any = None) -> str:
    """校验迁移合法性，返回 action；非法抛 DeliveryStateError（`DLV_*`）。"""
    order, rules = _load_definition()
    cfg = _coerce_config(cfg)

    if from_state in TERMINAL_STATES:
        raise DeliveryStateError(
            DLV_INVALID_TRANSITION,
            "终态 {0!r} 不可迁出（to={1!r}）".format(from_state, to_state))

    _index(order, from_state)
    if to_state not in TERMINAL_STATES:
        _index(order, to_state)

    action = rules.get((from_state, to_state))
    if action is None:
        raise DeliveryStateError(
            DLV_INVALID_TRANSITION,
            "非法迁移: {0} → {1}（不在 delivery.yaml transitions 表中）".format(
                from_state, to_state))

    if to_state not in TERMINAL_STATES:
        flow = _effective_flow(cfg)
        if to_state not in flow:
            raise DeliveryStateError(
                DLV_MILESTONE_NOT_IN_FLOW,
                "目标里程碑 {0!r} 不在本类型 flow {1} 中".format(
                    to_state, list(flow)))
        if _index(order, to_state) < _index(order, from_state):
            raise DeliveryStateError(
                DLV_STATE_REGRESS,
                "状态不可回退: {0} → {1}".format(from_state, to_state))

    return action


# ─────────────────────────────────────────────────────────────────────────────
# 服务层写入口（T4：写时间戳 → 派生状态 → 条件 UPDATE，§12.4）
# ─────────────────────────────────────────────────────────────────────────────

def delivery_facts(ds: Any, delivery_id: Any) -> Optional[Dict[str, Any]]:
    """读取交付头物理事实（deliveries，非兼容视图）。

    用 `SELECT *` 读取：旧库 / 测试夹具可能尚未补齐 T1 新增时间戳列，
    缺失列按不存在处理（`.get` 返回 None）。
    """
    if delivery_id is None or delivery_id == "":
        return None
    rows = ds.query("SELECT * FROM deliveries WHERE id = ?", [delivery_id])
    return rows[0] if rows else None


def table_columns(ds: Any, table: str) -> set:
    """读取物理表列名（旧库 / 夹具缺列时用于降级判定）。"""
    try:
        rows = ds.query("PRAGMA table_info(%s)" % table)
    except Exception:  # noqa: BLE001 - 非 SQLite / 表缺失
        return set()
    return {str(row.get("name")) for row in rows}


def load_type_config(ds: Any, document_type_id: Any = None,
                     doc_type: Any = None,
                     direction: Any = None) -> DeliveryTypeConfig:
    """按单据类型装载交付配置；缺失时按 doc_type 兜底（与 v296 种子同源）。

    加载即执行 L1–L5 校验；给定 `direction` 时追加 L6 警告。
    """
    row = None
    try:
        if document_type_id is not None and document_type_id != "":
            rows = ds.query(
                "SELECT * FROM type_definitions WHERE id = ?", [document_type_id])
        elif doc_type:
            rows = ds.query(
                "SELECT * FROM type_definitions WHERE code = ? "
                "AND level = 'header' ORDER BY id LIMIT 1", [doc_type])
        else:
            rows = []
        row = rows[0] if rows else None
    except Exception:  # noqa: BLE001 - 旧库缺表 / 缺列按配置缺失处理
        row = None

    if row is None and doc_type in _DOC_TYPE_FALLBACK_FLOW:
        cfg = DeliveryTypeConfig(milestone_flow=_DOC_TYPE_FALLBACK_FLOW[doc_type])
    else:
        cfg = DeliveryTypeConfig.from_row(row)
    lint_config(cfg, direction)
    return cfg


def apply_transit_defaults(ds: Any, delivery_id: Any, *,
                           document_type_id: Any = None,
                           doc_type: Any = None,
                           direction: Any = None,
                           explicit: Any = None) -> Dict[str, Any]:
    """[T13a] 建单后写入在途快照（§34.3）。

    快照来源 = 类型配置；调用方显式给出 `transit_mode` 时不覆盖。
    **写 `deliveries` 物理表**：兼容视图（shipments / receipts）可能未暴露
    新列，写视图会被触发器丢弃或直接报列不存在。
    """
    if "transit_mode" not in table_columns(ds, "deliveries"):
        return {}
    if explicit and _get(explicit, "transit_mode"):
        return {}
    cfg = load_type_config(ds, document_type_id, doc_type, direction)
    values = {
        "transit_mode": cfg.transit_mode or "none",
        "transit_location_id": cfg.transit_location_id,
        "transit_org_id": cfg.transit_org_id,
    }
    ds.execute(
        "UPDATE deliveries SET transit_mode = ?, transit_location_id = ?, "
        "transit_org_id = ? WHERE id = ?",
        [values["transit_mode"], values["transit_location_id"],
         values["transit_org_id"], delivery_id])
    return values


#: 灰度比对计数（doc_type → 累计分歧数），供观察期监控读取（T8）
_gray_counts: Dict[str, int] = {}


def gray_mismatch_counts() -> Dict[str, int]:
    """当前进程灰度分歧计数（只读副本）。"""
    return dict(_gray_counts)


def reset_gray_counts() -> None:
    """清零灰度计数（观察期重新开始 / 测试隔离）。"""
    _gray_counts.clear()


def _load_delivery_lines(ds: Any) -> Dict[Any, List[Any]]:
    try:
        rows = ds.query("SELECT * FROM delivery_lines")
    except Exception:  # noqa: BLE001 - 旧库 / 夹具无行表
        return {}
    grouped: Dict[Any, List[Any]] = {}
    for row in rows:
        grouped.setdefault(_get(row, "delivery_id"), []).append(row)
    return grouped


def gray_scan(ds: Any, *, limit: Optional[int] = None) -> Dict[str, Any]:
    """[T8] 灰度比对：派生状态 vs 落库 status，只告警不回写。

    逐单读取类型配置（缺配置按 doc_type 兜底），分歧累计到进程内计数并打
    `[delivery][gray]` WARN；观察期连续为 0 后再决定关闭双写 / 兼容视图。
    返回 `{'scanned', 'mismatches', 'counts'}`。
    """
    sql = "SELECT * FROM deliveries"
    if limit:
        sql += " LIMIT {0}".format(int(limit))
    try:
        rows = ds.query(sql)
    except Exception as exc:  # noqa: BLE001 - 旧库无 deliveries
        logger.warning('[delivery][gray] 无法读取 deliveries: %s', exc)
        return {'scanned': 0, 'mismatches': 0, 'counts': {}}

    lines_by_delivery = _load_delivery_lines(ds)
    mismatches = 0
    for row in rows:
        try:
            cfg = load_type_config(ds, _get(row, "document_type_id"),
                                   _get(row, "doc_type"), _get(row, "direction"))
            derived = derive_status(
                row, cfg, lines_by_delivery.get(_get(row, "id")))
        except DeliveryStateError as error:
            logger.warning('[delivery][gray] 配置非法跳过 id=%s: %s',
                           _get(row, "id"), error)
            continue
        stored = str(_get(row, "status") or DRAFT)
        if derived == stored:
            continue
        mismatches += 1
        doc_type = str(_get(row, "doc_type") or "")
        _gray_counts[doc_type] = _gray_counts.get(doc_type, 0) + 1
        logger.warning(
            '[delivery][gray] 派生值 %s ≠ 落库值 %s id=%s doc_type=%s count=%s',
            derived, stored, _get(row, "id"), doc_type, _gray_counts[doc_type])
    return {'scanned': len(rows), 'mismatches': mismatches,
            'counts': dict(_gray_counts)}


def advance_milestone(ds: Any, delivery_id: Any, fields: Mapping[str, Any], *,
                      cfg: Any = None,
                      lines: Optional[Sequence[Any]] = None,
                      allowed_from: Optional[Sequence[str]] = None) -> str:
    """写里程碑时间戳并派生状态（唯一推进入口，§12.4 条件更新）。

    - `fields`：本次写入的物理列（时间戳 / pod_ref 等），不得含 `status`；
    - `allowed_from`：允许的来源物理状态（None 表示不限制）；
    - 派生值 = `derive_status(事实 ∪ fields)`；
    - `rowcount=0`（视图路径 / 并发）回查目标时间戳，已达成按幂等返回。
    """
    if "status" in fields:
        raise DeliveryStateError(
            DLV_CONFIG_INVALID, "advance_milestone 禁止直接写 status")

    facts = delivery_facts(ds, delivery_id)
    if facts is None:
        raise DeliveryStateError(
            DLV_STATE_INVALID, "交付单不存在: {0}".format(delivery_id))

    current = str(facts.get("status") or DRAFT)
    if allowed_from is not None and current not in allowed_from:
        raise DeliveryStateError(
            DLV_STATE_INVALID,
            "当前状态 {0!r} 不允许推进（允许: {1}）".format(
                current, list(allowed_from)))

    merged = dict(facts)
    merged.update(fields)
    if cfg is None:
        cfg = load_type_config(
            ds, facts.get("document_type_id"), facts.get("doc_type"))
    new_status = derive_status(merged, cfg, lines)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    columns = list(fields)
    assignments = ", ".join("{0} = ?".format(name) for name in columns)
    sql = ("UPDATE deliveries SET {0}, status = ?, updated_at = ? "
           "WHERE id = ? AND status = ?").format(assignments)
    params = [fields[name] for name in columns] + [new_status, now,
                                                  delivery_id, current]
    cursor = ds.execute(sql, params)
    if int(getattr(cursor, "rowcount", 0) or 0) == 0:
        latest = delivery_facts(ds, delivery_id)
        if latest is not None and latest.get("status") == new_status \
                and all(latest.get(name) for name in columns
                        if str(name).endswith("_at")):
            return new_status
        raise DeliveryStateError(
            DLV_STATE_INVALID,
            "状态推进未命中唯一行（并发或状态已变化）id={0}".format(delivery_id))
    return new_status
