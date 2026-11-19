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

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core.yaml_loader import load_yaml_file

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

_SCHEMA_PATH = Path(__file__).resolve().parents[2] / "schemas" / "delivery.yaml"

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

        return cls(
            milestone_flow=_normalize_flow(_get(row, "milestone_flow")),
            asn_required=bool(_get(row, "asn_required") or False),
            pod_required=bool(_get(row, "pod_required") or False),
            rejection_enabled=bool(_get(row, "rejection_enabled") or False),
            carrier_required=bool(_get(row, "carrier_required") or False),
            putaway_required=bool(_get(row, "putaway_required") or False),
            advance_rule=rule,
        )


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
