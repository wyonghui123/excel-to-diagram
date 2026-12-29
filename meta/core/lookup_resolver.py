# -*- coding: utf-8 -*-
"""
查找序列引擎（Lookup Resolver）— 定价引擎 T2-1
==================================================

实现 Spec FR-004（查找序列与取数范式）、FR-005/FR-006/FR-007（候选消解、
加权与共享阶梯 Decimal 化）的**纯函数内核**。

[设计前提 · T2 批次]
  本模块**零外部依赖**：不查库、不读 BO、不依赖 order_line、不依赖主数据。
  输入是内存中的 list[dict]，输出是内存中的结果对象。
  理由：Spec §8.2 T2 的定位是"六家骨架里最难的部分，且完全不依赖 order_line"，
        且 FR-004/FR-008 的 AC 全部可用内存夹具验证（TR-006 验收矩阵即三候选夹具）。

[职责边界 · FR-004]
  本模块**只管"第几个槽位、用哪把键、命中哪一行"**：
    - 槽位次序     = lookup_sequence.steps[{seq, key_schema_id}]
    - 命中即停/累加 = rate_record.hit_policy（**下沉**，v1.6 · C-T0-4）
  本模块**不管**"怎么算"（FR-005 计算过程）、"按什么基准算"（FR-006 计算基）。

[确定性保证 · FR-004 AC]
  同 priority 候选必须有**确定 tie-break**：`priority` asc → `id` asc，
  **禁止依赖 dict/DB 的隐式返回顺序**（否则同数据两次取价结果可能不同，
  违反 Spec C4「可解释 = 可回放」）。

[回放骨架 · FR-004 AC 末条]
  每次查找都返回 `LookupTrace`，可回答"命中哪一行 / 为什么其它行被跳过"，
  供 FR-010（可解释 = 可回放）消费。本期只出结构，不落 calc_detail 表。

[阶梯 · FR-009 / FR-007]
  费率记录可自带档位表（`rate_record.scale`）与语义（`scale_semantic`）：
  `total` 整单取档 / `incremental` 逐档累进。
  **定档发生在"记录选定之后"**（对标 SAP：先由存取序列选中条件记录，再按数量
  落到 Staffel 的某一档），故消解范式（FR-008）只在**记录层**比较 `value`，
  不比较"定档后的金额"。若按定档后金额比优，须把阶梯上移到比较函数——本期不做。
  **本模块产出的是费率**（与未分档记录的 `value` 同量纲），金额 = 费率 × 数量，
  由计算过程（FR-005）完成；若此处返金额，同一个 `lookup_amount` 变量会时而费率
  时而金额，配置无法统一书写。

[Decimal · FR-004]
  `Candidate.value` / `allocation_weight` / `rate_qty`、阶梯边界与费率、
  `LookupResult.amount` / `rates` 全部为 `Decimal`。数据库边界由
  `PricingService` 负责装载，本模块只做纯内存类型归一。
"""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
import json
import logging

from meta.core.amount_types import to_api_number, to_trace_string
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rate_record_match import (
    ScaleConfigError,
    evaluate_scale_tiers,
    keys_match,
    order_key,
    validate_scale_intervals,
)

logger = logging.getLogger(__name__)

# 消解范式（FR-008 · Spec §9.3.1 B2 四范式）
RESOLUTION_PRECEDENCE = "precedence"   # 逐级覆盖，首个命中获胜（默认）
RESOLUTION_BEST = "best"               # 按度量取最优（须显式开启）
RESOLUTION_EXCLUSIVE = "exclusive"     # 排斥组内只保留获胜者
RESOLUTION_WEIGHTED = "weighted"       # 全部参与，加权累加

# 旧兼容加权标记（FR-006：任意候选带权重自动加权的历史行为仅兼容期保留）
RESOLUTION_WEIGHTED_LEGACY = "weighted_legacy"

# 命中策略（FR-004 · C-T0-4 · 缺省 exclusive 与 v1.5 行为一致）
HIT_POLICY_EXCLUSIVE = "exclusive"     # 命中即止
HIT_POLICY_ADDITIVE = "additive"       # 继续向后查并累加

# 阶梯语义（FR-009 · rate_record.scale_semantic · 空 = 不启用）
SCALE_TOTAL = "total"                  # 整单取档（按总量落在哪档取哪档费率）
SCALE_INCREMENTAL = "incremental"      # 逐档累进（分段计算后累加）
SCALE_SEMANTICS = frozenset({SCALE_TOTAL, SCALE_INCREMENTAL})

# 排斥组内消解方式（ADR-07 · exclusion_group.resolution）
EXCLUSION_FIRST_IN_SEQUENCE = "first_in_sequence"
EXCLUSION_KEEP_HIGHEST = "keep_highest"
EXCLUSION_RESOLUTIONS = frozenset({
    EXCLUSION_FIRST_IN_SEQUENCE, EXCLUSION_KEEP_HIGHEST,
})

# 跳过原因（回放用；命名与 DefaultExecutor.SKIP_REASONS 风格一致）
SKIP_HIT_BY_EARLIER = "hit_by_earlier_slot"   # 被更小 seq 的槽位抢先命中
SKIP_NOT_IN_GROUP = "not_in_slot_key"          # 键值不匹配本槽位
SKIP_DISABLED = "record_inactive"              # 记录已停用
SKIP_INVALID_WEIGHT = "weight_sum_not_normalized"  # 权重和 ≠ 1（拒绝计算）
SKIP_EXCLUDED_BY_GROUP = "excluded_by_group"   # 被排斥组内胜者淘汰（ADR-07）

_DECIMAL_ZERO = Decimal("0")
_DECIMAL_ONE = Decimal("1")


class ResolutionError(Exception):
    """消解失败。用于「拒绝计算并报错」而非静默降级（FR-008 AC）。"""


def _decimal_or_none(value: Any) -> Optional[Decimal]:
    """容错解析为有限 Decimal；空值/非法/非有限/bool -> None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8").strip()
        except UnicodeDecodeError:
            return None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    return dec if dec.is_finite() else None


def _coerce_decimal(value: Any, default: Decimal) -> Decimal:
    """宽容归一为 Decimal；空值/非法回落 default。"""
    dec = _decimal_or_none(value)
    return default if dec is None else dec


def _strict_decimal(value: Any, *, record_id: Any, field_name: str) -> Decimal:
    """严格解析费率记录数值字段；空值/非法/非有限抛 ResolutionError。"""
    message = f"费率记录 {record_id} 的 {field_name} 非数值：{value!r}"
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ResolutionError(message)
    if isinstance(value, bool):
        raise ResolutionError(message)
    try:
        dec = as_decimal_or_raise(
            value, default=REQUIRE_VALUE, message=message)
    except ValueError as exc:
        raise ResolutionError(message) from exc
    if not dec.is_finite():
        raise ResolutionError(message)
    return dec


def _trace_safe(value: Any) -> Any:
    """trace 数值转换：Decimal/float -> 十进制字符串；int/bool/str/None 保留。"""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return to_trace_string(value)
    if isinstance(value, float):
        return to_trace_string(Decimal(str(value)))
    if isinstance(value, dict):
        return {k: _trace_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_trace_safe(v) for v in value]
    return value


def _api_safe(value: Any) -> Any:
    """API 兼容数值转换：Decimal -> float；int/bool/str/None 保留。"""
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, Decimal):
        return to_api_number(value)
    if isinstance(value, float):
        return value
    if isinstance(value, dict):
        return {k: _api_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_api_safe(v) for v in value]
    return value


@dataclass
class Candidate:
    """一条候选费率记录（内存态，非 BO 记录）。

    对应 `rate_record` 表的取数字段。刻意不引入 BO 依赖（T2 前提）。
    """

    id: int
    priority: int = 100
    hit_policy: str = HIT_POLICY_EXCLUSIVE
    allocation_weight: Optional[Decimal] = None
    value: Decimal = _DECIMAL_ZERO
    inactive: bool = False
    key_schema_id: Optional[int] = None
    keys: Dict[str, Any] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)
    # 阶梯（FR-009）：档位表 + 语义 + 分档基数字段。空 scale = 不分档
    scale: List[Dict[str, Any]] = field(default_factory=list)
    scale_semantic: Optional[str] = None
    scale_divisor: Optional[str] = None
    # 【补 2026-10-07 FR-009 收口】定价数量（如"每 10 个"填 10）。空/非正 = 1。
    rate_qty: Decimal = _DECIMAL_ONE
    # FR-004 / ADR-07：排斥组与费率类型元数据（由 PricingService 装载 enrich）
    rate_unit: Optional[str] = None
    display_scale: Optional[str] = None
    rate_type_id: Optional[int] = None
    exclusion_group_id: Optional[int] = None
    exclusion_group: Optional[dict] = None   # {members:[...], resolution:'...'}
    rate_type_code: Optional[str] = None

    def __post_init__(self) -> None:
        if self.priority is None or self.priority == "":
            self.priority = 100
        else:
            try:
                self.priority = int(self.priority)
            except (TypeError, ValueError):
                self.priority = 100
        if not self.hit_policy:
            self.hit_policy = HIT_POLICY_EXCLUSIVE

        value_d = _decimal_or_none(self.value)
        if value_d is None:
            if isinstance(self.value, str) and self.value.strip():
                raise ResolutionError(
                    f"费率记录 {self.id} 的 value 非数值：{self.value!r}")
            value_d = _DECIMAL_ZERO
        self.value = value_d

        if self.allocation_weight is None or (
                isinstance(self.allocation_weight, str)
                and not self.allocation_weight.strip()):
            self.allocation_weight = None
        else:
            weight_d = _decimal_or_none(self.allocation_weight)
            if weight_d is None:
                raise ResolutionError(
                    f"费率记录 {self.id} 的 allocation_weight 非数值："
                    f"{self.allocation_weight!r}")
            self.allocation_weight = weight_d

        if self.rate_qty is None or (
                isinstance(self.rate_qty, str) and not self.rate_qty.strip()):
            self.rate_qty = _DECIMAL_ONE
        else:
            qty_d = _decimal_or_none(self.rate_qty)
            if qty_d is None:
                raise ResolutionError(
                    f"费率记录 {self.id} 的 rate_qty 非数值：{self.rate_qty!r}")
            self.rate_qty = qty_d

        if self.exclusion_group_id in (None, ""):
            self.exclusion_group_id = None
        else:
            try:
                self.exclusion_group_id = int(self.exclusion_group_id)
            except (TypeError, ValueError) as exc:
                raise ResolutionError(
                    f"费率记录 {self.id} 的 exclusion_group_id 非整数："
                    f"{self.exclusion_group_id!r}") from exc

        if not isinstance(self.keys, dict):
            self.keys = {}

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Candidate":
        """从费率记录 dict 构造，缺省值对齐 T0 表声明（rate_record.yaml）。

        【修 2026-10-06】`keys` / `hit_policy` 等字段从 sqlite 读出来可能是
        **json 文本**（`keys` 是 json 列，`hit_policy` 若被当 json 存亦然），
        故此处统一做一次反序列化——否则 `keys` 会是 str，
        下游 `ck[k]` 报 "string indices must be integers"。
        """
        record_id = d.get("id")
        keys = d.get("keys")
        if isinstance(keys, str):
            try:
                keys = json.loads(keys) if keys else {}
            except (TypeError, ValueError):
                keys = {}

        # 【FR-009 2026-10-06】`scale` 同样是 json 列，须反序列化。
        # **与 keys 不同：解析失败必须报错，不能静默当"不分档"** ——
        #   keys 解析失败 → 该候选匹配不上（保守，不会算错价）；
        #   scale 解析失败 → 静默按不分档取 `value`（对分档记录 value 多半是 0），
        #   **会静默算出错误价格**。故此处抛配置矛盾（HTTP 层映射 422）。
        scale = d.get("scale")
        if scale in (None, ""):
            scale = []                       # 未声明阶梯 → 不分档（合法）
        elif isinstance(scale, str):
            try:
                scale = json.loads(scale)
            except (TypeError, ValueError) as exc:
                raise ResolutionError(
                    f"费率记录 {record_id} 的 scale 不是合法 json：{exc}"
                ) from exc
        if not isinstance(scale, list) or any(not isinstance(t, dict) for t in scale):
            raise ResolutionError(
                f"费率记录 {record_id} 的 scale 须为档位对象数组"
                "（形如 [{\"from\":0,\"to\":10,\"rate\":100}]）"
            )
        if scale:
            try:
                validate_scale_intervals(scale, record_id)
            except ScaleConfigError as exc:
                raise ResolutionError(str(exc)) from exc

        def _optional_decimal(key: str, default: Optional[Decimal]) -> Optional[Decimal]:
            raw = d.get(key)
            if raw is None or (isinstance(raw, str) and not raw.strip()):
                return default
            return _strict_decimal(raw, record_id=record_id, field_name=key)

        priority_d = _optional_decimal("priority", Decimal("100"))
        priority = int(priority_d)

        value_raw = d.get("value")
        if value_raw is None or (isinstance(value_raw, str) and not value_raw.strip()):
            value_d = _optional_decimal("rate", _DECIMAL_ZERO)
        else:
            value_d = _strict_decimal(
                value_raw, record_id=record_id, field_name="value")

        weight_d = _optional_decimal("allocation_weight", None)
        rate_qty_d = _optional_decimal("rate_qty", _DECIMAL_ONE)
        if rate_qty_d <= 0:
            logger.warning(
                "[lookup] 费率记录 %s 的 rate_qty=%s 非正，按 1 处理",
                record_id, rate_qty_d)
            rate_qty_d = _DECIMAL_ONE

        group = d.get("exclusion_group")
        if isinstance(group, str):
            stripped = group.strip()
            if not stripped:
                group = None
            else:
                try:
                    group = json.loads(stripped)
                except (TypeError, ValueError) as exc:
                    raise ResolutionError(
                        f"费率记录 {record_id} 的 exclusion_group 不是合法 json："
                        f"{exc}") from exc
        if group is not None and not isinstance(group, dict):
            raise ResolutionError(
                f"费率记录 {record_id} 的 exclusion_group 须为对象"
                "（含 members/resolution）")

        raw_group_id = d.get("exclusion_group_id")
        group_id: Optional[int]
        if raw_group_id in (None, ""):
            group_id = None
        else:
            try:
                group_id = int(raw_group_id)
            except (TypeError, ValueError) as exc:
                raise ResolutionError(
                    f"费率记录 {record_id} 的 exclusion_group_id 非整数："
                    f"{raw_group_id!r}") from exc

        return cls(
            id=record_id,
            priority=priority,
            hit_policy=d.get("hit_policy") or HIT_POLICY_EXCLUSIVE,
            allocation_weight=weight_d,
            value=value_d,
            inactive=d.get("inactive", False) or d.get("status") == "inactive",
            key_schema_id=d.get("key_schema_id"),
            keys=keys or {},
            raw=d,
            scale=scale,
            scale_semantic=(d.get("scale_semantic") or None),
            scale_divisor=(d.get("scale_divisor") or None),
            rate_qty=rate_qty_d,
            rate_unit=(d.get("rate_unit") or None),
            display_scale=(
                None if d.get("display_scale") in (None, "")
                else str(d.get("display_scale"))),
            rate_type_id=d.get("rate_type_id"),
            exclusion_group_id=group_id,
            exclusion_group=group,
            rate_type_code=(d.get("rate_type_code") or None),
        )

    def per_unit_rate(self, rate: Optional[Any] = None) -> Decimal:
        """把「每 `rate_qty` 个」的单价折算成「每 1 个」的单价。

        【FR-009 · 2026-10-07 补】`rate_record.rate_qty` 声明「如"每 10 个"填 10」，
        而引擎契约是「金额 = **每单位**费率 × 数量」，故折算必须发生在喂给
        `rate_<id>` / `LookupResult.rates` 之前。

        【为何 `rate_qty <= 0` 兜底为 1 而非报错】存量与配置语义都是「空 = 1」
        （rate_record.yaml 声明）；负数/0 属配置矛盾，旧兼容期按 1 处理 + WARNING，
        P2 再收紧为配置错误。
        """
        r = self.value if rate is None else rate
        rate_d = _coerce_decimal(r, _DECIMAL_ZERO)
        if self.rate_qty > 0:
            divisor = self.rate_qty
        else:
            logger.warning(
                "[lookup] 费率记录 %s 的 rate_qty=%s 非正，按 1 处理",
                self.id, self.rate_qty)
            divisor = _DECIMAL_ONE
        return rate_d / divisor


@dataclass
class LookupTrace:
    """查找回放骨架（FR-004 AC「可回答命中哪一行 / 为什么其它行被跳过」）。"""

    slot_seq: int
    key_schema_id: int
    hit_ids: List[int] = field(default_factory=list)
    skipped: List[Tuple[int, str]] = field(default_factory=list)  # (candidate_id, reason)
    weighted: bool = False
    # 阶梯定档留痕（FR-009 / FR-010）：每条获胜候选一条，记"落到哪一档、定出什么费率"
    scales: List[Dict[str, Any]] = field(default_factory=list)
    # ADR-07 / FR-005/FR-006/FR-007：additive trace 字段
    resolution: Optional[str] = None
    group_filter: str = "none"
    group_decisions: List[Dict[str, Any]] = field(default_factory=list)
    weighted_details: List[Dict[str, Any]] = field(default_factory=list)
    scale_details: List[Dict[str, Any]] = field(default_factory=list)

    def _payload(self) -> Dict[str, Any]:
        return {
            "slot_seq": self.slot_seq,
            "key_schema_id": self.key_schema_id,
            "hit_ids": list(self.hit_ids),
            "skipped": [{"candidate_id": c, "reason": r} for c, r in self.skipped],
            "weighted": self.weighted,
            "scales": [dict(s) for s in self.scales],
            "resolution": self.resolution,
            "group_filter": self.group_filter,
            "group_decisions": [dict(d) for d in self.group_decisions],
            "weighted_details": [dict(w) for w in self.weighted_details],
            "scale_details": [dict(s) for s in self.scale_details],
        }

    def to_dict(self) -> Dict[str, Any]:
        """落库/回放形态：数值统一转 trace 十进制字符串。"""
        return _trace_safe(self._payload())

    def to_api_dict(self) -> Dict[str, Any]:
        """既有 API/trace 消费方兼容形态：数值保持 float。"""
        return _api_safe(self._payload())


@dataclass
class LookupResult:
    """查找结果。

    [语义]  `amount` 是"本槽位贡献的金额"（加权时 = Σ(rateᵢ×weightᵢ)，
            否则 = 命中行的 value 之和）。
            步骤间如何累加由 FR-005 计算过程负责，本模块**不越界**。
    """

    amount: Decimal = _DECIMAL_ZERO
    hit_ids: List[int] = field(default_factory=list)
    candidates: List[Candidate] = field(default_factory=list)
    traces: List[LookupTrace] = field(default_factory=list)
    # 【FR-009】每条获胜候选**本槽位实际采用的费率**（分档记录 = 定档后费率，
    # 非分档 = `Candidate.value`）。存在的理由：分档记录的 `c.value` 是**无意义**的
    # 占位（额度类费率分档后 value 多半为 0），下游若继续读 `c.value`
    # 会把 0 当单价写回单据。故一律改读本表——单一真相源。
    rates: Dict[int, Decimal] = field(default_factory=dict)

    @property
    def hit(self) -> bool:
        return bool(self.hit_ids)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "amount": to_trace_string(self.amount),
            "hit_ids": list(self.hit_ids),
            "traces": [t.to_dict() for t in self.traces],
            "rates": {
                int(k): to_trace_string(v) for k, v in self.rates.items()
            },
        }


def _sort_key(c: Candidate) -> Tuple[Any, ...]:
    """确定性排序：priority asc → id asc（FR-004 AC「同 priority 须有确定 tie-break」）。

    **不依赖** dict/DB 隐式顺序 —— 这是"同数据两次取价结果相同"的唯一保证。
    """
    return order_key(c.priority, c.id)


def _matches(cand: Candidate, wanted: Dict[str, Any], strict: bool) -> bool:
    """键值匹配（委托 `rate_record_match.keys_match`）。"""
    return keys_match(cand.keys, wanted) is not None


def resolve_scale(cand: Candidate, qty: Optional[Any]) -> Dict[str, Any]:
    """按量定档 —— FR-009 / FR-007。返回 `{semantic, qty, rate, raw_rate, tier, segments}`。

    **产出的是费率**（见模块头 [阶梯]）：金额 = 费率 × 数量，由计算过程完成。

    - `total`（整单取档）：费率 = 命中档位的 `rate`
      —— 金额 = `rate × qty`
    - `incremental`（逐档累进）：费率 = 分段金额 ÷ `qty`（等效均价）
      —— 金额 = Σ `段长 × 段费率`

    与 `calc_procedure_executor._op_tier` 共享 `rate_record_match.evaluate_scale_tiers`
    原语；两者一致性由 `test_lookup_resolver.py::TestScaleParity` 逐例守护。

    【FR-009 · 2026-10-07 补】返回的 `rate` 一律经 `per_unit_rate()` 折算成
    **每 1 个**的单价。本函数是所有费率出口的**唯一收口**。

    Raises:
        ResolutionError: 语义非法 / 声明了阶梯但未给数量 / 数量不落在任何档位内。
    """
    tiers = cand.scale or []
    semantic = cand.scale_semantic
    if not tiers or not semantic:
        # 空 scale = 不分档；空 scale_semantic = 阶梯不启用（rate_record.yaml 声明）
        rate = cand.per_unit_rate()
        return {"semantic": None, "qty": qty, "rate": rate,
                "raw_rate": rate, "tier": None, "segments": []}
    if semantic not in SCALE_SEMANTICS:
        raise ResolutionError(
            f"未知的阶梯语义：{semantic!r}（可选 {sorted(SCALE_SEMANTICS)}）"
        )
    if qty is None:
        raise ResolutionError(
            f"费率记录 {cand.id} 声明了阶梯（scale_semantic={semantic}），"
            "但未提供阶梯基数（数量）"
        )
    qty_d = _decimal_or_none(qty)
    if qty_d is None:
        raise ResolutionError(
            f"费率记录 {cand.id} 的阶梯基数（数量）非数值：{qty!r}")

    try:
        raw = evaluate_scale_tiers(
            tiers, qty_d, semantic, record_id=cand.id, raise_on_gap=True)
    except ScaleConfigError as exc:
        raise ResolutionError(str(exc)) from exc

    raw_rate = raw["rate"]
    rate = cand.per_unit_rate(raw_rate)
    tier = raw["tier"]
    if tier is not None:
        tier = {
            "from": tier["from"],
            "to": tier["to"],
            "rate": cand.per_unit_rate(tier["rate"]),
        }
    segments = []
    for seg in raw["segments"]:
        seg_rate = cand.per_unit_rate(seg["rate"])
        segments.append({
            "from": seg["from"],
            "to": seg["to"],
            "qty": seg["qty"],
            "rate": seg_rate,
            "amount": seg["qty"] * seg_rate,
        })
    return {
        "semantic": raw["semantic"],
        "qty": raw["qty"],
        "rate": rate,
        "raw_rate": raw_rate,
        "tier": tier,
        "segments": segments,
    }


def _candidate_rate_type_code(cand: Candidate) -> Optional[str]:
    """候选的费率类型编码（enrich 字段优先，兼容回退 raw）。"""
    if cand.rate_type_code:
        return str(cand.rate_type_code)
    raw = cand.raw if isinstance(cand.raw, dict) else {}
    value = raw.get("rate_type_code")
    return str(value) if value not in (None, "") else None


def _is_tiered(cand: Candidate) -> bool:
    """是否声明了阶梯（value 为占位值，不能参与记录层比优）。"""
    return bool(cand.scale and cand.scale_semantic)


def _parse_group_members(group: Dict[str, Any], group_id: Any) -> List[str]:
    """解析排斥组 members（有序费率类型编码数组）；不能为空。"""
    raw_members = group.get("members")
    if isinstance(raw_members, str):
        stripped = raw_members.strip()
        if not stripped:
            raw_members = []
        else:
            try:
                raw_members = json.loads(stripped)
            except (TypeError, ValueError):
                raw_members = [part.strip() for part in stripped.split(",")
                               if part.strip()]
    if not isinstance(raw_members, (list, tuple)) or not raw_members:
        raise ResolutionError(
            f"排斥组 {group_id} 配置错误：members 不能为空（须为有序费率类型编码数组）")
    members = [str(m).strip() for m in raw_members]
    if any(not m for m in members):
        raise ResolutionError(
            f"排斥组 {group_id} 配置错误：members 含空编码")
    return members


def _resolve_exclusive(live: List[Candidate],
                       trace: Optional[LookupTrace]) -> List[Candidate]:
    """`exclusive` 真消解（ADR-07）：组内收窄为 1 胜者，组外/最终按 precedence。"""
    grouped: Dict[Any, List[Candidate]] = {}
    for c in live:
        if c.exclusion_group_id is None:
            continue
        if not isinstance(c.exclusion_group, dict):
            raise ResolutionError(
                f"候选 {c.id} 声明了排斥组 {c.exclusion_group_id}，但组配置未加载"
                "（exclusion_groups 缺失或引用无效）")
        grouped.setdefault(c.exclusion_group_id, []).append(c)
    if not grouped:
        # 兼容期：无 exclusion_group 配置时与 precedence 同解
        if trace is not None:
            trace.group_filter = "none"
        return live[:1]
    if trace is not None:
        trace.group_filter = "applied"

    group_winners: List[Candidate] = []
    for group_id in sorted(grouped, key=lambda gid: str(gid)):
        group_cands = grouped[group_id]
        group = group_cands[0].exclusion_group or {}
        members = _parse_group_members(group, group_id)
        resolution = group.get("resolution")
        resolution = (str(resolution).strip()
                      if resolution not in (None, "") else
                      EXCLUSION_FIRST_IN_SEQUENCE)
        if resolution not in EXCLUSION_RESOLUTIONS:
            raise ResolutionError(
                f"排斥组 {group_id} 配置错误：未知 resolution={resolution!r}"
                f"（可选 {sorted(EXCLUSION_RESOLUTIONS)}）")
        for c in group_cands:
            code = _candidate_rate_type_code(c)
            if code is None or code not in members:
                raise ResolutionError(
                    f"排斥组 {group_id} 配置错误：费率类型 {code!r} 不在 "
                    f"members {members} 内")

        if len(group_cands) == 1:
            winner = group_cands[0]
        elif resolution == EXCLUSION_FIRST_IN_SEQUENCE:
            winner = min(
                group_cands,
                key=lambda c: (members.index(_candidate_rate_type_code(c)),
                               _sort_key(c)))
        else:
            tiered = [c.id for c in group_cands if _is_tiered(c)]
            if tiered:
                raise ResolutionError(
                    f"排斥组 {group_id} 的 keep_highest 不可用于分档费率记录"
                    f"（id={tiered}）：value 为占位值，请改用 first_in_sequence"
                    " 或去分档")
            winner = min(
                group_cands,
                key=lambda c: (-c.value, _sort_key(c)))

        losers = [c for c in group_cands if c is not winner]
        if trace is not None:
            trace.group_decisions.append({
                "group_id": group_id,
                "members": list(members),
                "resolution": resolution,
                "winner_id": winner.id,
                "winner_rate_type_code": _candidate_rate_type_code(winner),
                "losers": [c.id for c in losers],
            })
            for c in losers:
                trace.skipped.append((c.id, SKIP_EXCLUDED_BY_GROUP))
        group_winners.append(winner)

    ungrouped = [c for c in live if c.exclusion_group_id is None]
    survivors = sorted(group_winners + ungrouped, key=_sort_key)
    return survivors[:1]


def resolve_candidates(
    candidates: List[Candidate],
    resolution: str = RESOLUTION_PRECEDENCE,
    measure: Optional[str] = None,
    *,
    trace: Optional[LookupTrace] = None,
) -> List[Candidate]:
    """候选消解 —— FR-008 四范式 / ADR-07。

    权重兼容：旧行为「全组带 allocation_weight 时任意范式退化为加权」继续保留，
    但 trace 标记 `resolution='weighted_legacy'` 并打 WARNING（P2 移除）；
    显式 `weighted` 严格要求全部候选有权重且 `Σweight == 1`（Decimal 精确比较）。

    `exclusive` 按候选 enrich 的 `exclusion_group` 分组消解；无组配置时与
    `precedence` 同解并在 trace 记录 `group_filter='none'`。
    """
    live = [c for c in candidates if not c.inactive]
    if not live:
        return []
    live.sort(key=_sort_key)

    has_weight = [c.allocation_weight is not None for c in live]
    if all(has_weight):
        if resolution == RESOLUTION_WEIGHTED:
            winners = _resolve_weighted(live)
            if trace is not None:
                trace.resolution = RESOLUTION_WEIGHTED
                trace.weighted = True
            return winners
        # 旧兼容：任意范式下全组带权重 → 自动加权（trace/WARNING 显式标记）
        logger.warning(
            "[lookup] 组内候选全部带 allocation_weight，resolution=%s 按旧兼容"
            " 行为退化为加权（weighted_legacy）", resolution)
        winners = _resolve_weighted(live)
        if trace is not None:
            trace.resolution = RESOLUTION_WEIGHTED_LEGACY
            trace.weighted = True
        return winners
    if any(has_weight):
        raise ResolutionError(
            "weighted 范式下同组候选不可混用：部分候选缺 allocation_weight"
        )

    if resolution == RESOLUTION_WEIGHTED:
        if trace is not None:
            trace.resolution = RESOLUTION_WEIGHTED
        return _resolve_weighted(live)

    if resolution == RESOLUTION_PRECEDENCE:
        if trace is not None:
            trace.resolution = RESOLUTION_PRECEDENCE
            trace.group_filter = "none"
        return live[:1]

    if resolution == RESOLUTION_EXCLUSIVE:
        if trace is not None:
            trace.resolution = RESOLUTION_EXCLUSIVE
        return _resolve_exclusive(live, trace)

    if resolution == RESOLUTION_BEST:
        if trace is not None:
            trace.resolution = RESOLUTION_BEST
            trace.group_filter = "none"
        if not measure:
            # 「Best Price 绝不隐式默认」——开启时须显式定义度量（FR-008 AC）
            raise ResolutionError("best 范式必须显式定义度量（measure），绝不隐式默认")
        tiered = [c.id for c in live if _is_tiered(c)]
        if tiered:
            raise ResolutionError(
                f"best 范式不可用于分档费率记录（id={tiered}）：其 value 为占位值，"
                "比优须按定档后费率，本期未实现——请改用 precedence"
            )
        if measure == "min_amount":
            return [min(live, key=lambda c: (c.value, _sort_key(c)))]
        if measure == "max_amount":
            return [min(live, key=lambda c: (-c.value, _sort_key(c)))]
        raise ResolutionError(f"未知的度量：{measure}")

    raise ResolutionError(f"未知的消解范式：{resolution}")


def _resolve_weighted(cands: List[Candidate]) -> List[Candidate]:
    """加权累加分支：严格权重校验，不满足则**拒绝计算并报错**。

    FR-008 / FR-006 / ADR-07：
      - 全部候选须带 `allocation_weight`；
      - 权重必须 > 0；
      - 权重和必须**精确等于 1**（Decimal 精确比较，不接受浮点 epsilon）；
      - 分档记录本期拒绝参与加权（value 为占位值）。
    """
    total = _DECIMAL_ZERO
    for c in cands:
        if c.allocation_weight is None:
            raise ResolutionError(
                "weighted 范式下同组候选不可混用：存在 allocation_weight 为空的候选"
            )
        if c.allocation_weight <= 0:
            raise ResolutionError(
                f"权重必须为正：candidate_id={c.id} "
                f"allocation_weight={to_trace_string(c.allocation_weight)}")
        if _is_tiered(c):
            raise ResolutionError(
                f"weighted 范式不可用于分档费率记录（id={c.id}）：其 value 为占位值，"
                "分档后加权本期未实现——请改用 precedence")
        total += c.allocation_weight
    if total != _DECIMAL_ONE:
        raise ResolutionError(
            f"权重和须归一：Σallocation_weight = {to_trace_string(total)} ≠ 1"
            "（拒绝计算，不静默缩放）"
        )
    return list(cands)


def _build_weighted_details(
    cands: List[Candidate],
    rates: Optional[Dict[int, Any]] = None,
) -> List[Dict[str, Any]]:
    """trace 明细：每个候选的费率/权重/贡献（contribution = rate × weight）。"""
    details: List[Dict[str, Any]] = []
    for c in cands:
        if rates is not None and c.id in rates:
            rate_d = _coerce_decimal(rates[c.id], _DECIMAL_ZERO)
        else:
            rate_d = c.per_unit_rate()
        weight_d = c.allocation_weight or _DECIMAL_ZERO
        details.append({
            "candidate_id": c.id,
            "rate": rate_d,
            "weight": weight_d,
            "contribution": rate_d * weight_d,
        })
    return details


def apply_weighted(
    cands: List[Candidate],
    base: Any,
    rates: Optional[Dict[int, Any]] = None,
) -> Decimal:
    """加权累加：`Σ(rateᵢ × base × weightᵢ)`（FR-008 AC）。

    TR-006 验收：权重 0.5 / 0.3 / 0.2 → 100×.5 + 200×.3 + 300×.2 = 170
    （50+60+60=170）。base 传 1 即"单件加权费率"。

    Args:
        rates: 可选 `{candidate_id: 实际采用费率}` —— 分档记录须传
               （其 `value` 是无意义占位）。不给则退回 `Candidate.per_unit_rate()`。
    """
    if not cands:
        return _DECIMAL_ZERO
    _resolve_weighted(cands)  # 复用校验，不通过直接抛
    base_d = _coerce_decimal(base, _DECIMAL_ZERO)
    total = _DECIMAL_ZERO
    for c in cands:
        if rates is not None and c.id in rates:
            rate_d = _coerce_decimal(rates[c.id], _DECIMAL_ZERO)
        else:
            rate_d = c.per_unit_rate()
        weight_d = c.allocation_weight or _DECIMAL_ZERO
        total += rate_d * base_d * weight_d
    return total


def lookup(
    candidates: List[Candidate],
    steps: List[Dict[str, Any]],
    slot_keys: List[Dict[str, Any]],
    resolution: str = RESOLUTION_PRECEDENCE,
    measure: Optional[str] = None,
    scale_qty: Optional[Any] = None,
) -> LookupResult:
    """查找序列主入口 —— FR-004。

    按 `steps` 的次序逐槽位取数，每槽独立执行消解；槽位之间 additive
    （D2「分层默认：槽位内 exclusive / 步骤间 additive」——不累加就算不出净价）。
    """
    result = LookupResult()
    # 【修 2026-10-06】槽位与键值必须成对排序。原实现只对 steps 排序、slot_keys
    # 保持原序 → 键值与槽位错配（steps 顺序变了，slot_keys 没跟着变）。
    # 正确做法：把 (step, keys) 打成对一起按 seq 排序。
    #
    # 【W2-F】`slot_keys` 中为 `None` 的项 = 该槽位无可用因子值（如订单无客户），
    # 直接剔除该对。**不可**把后面的键值往前挪：`zip` 是按位置配对的，
    # 少一项就会让第 2 槽用上第 1 槽的键值。
    pairs = sorted(
        ((step, wanted) for step, wanted in zip(steps, slot_keys)
         if wanted is not None),
        key=lambda p: p[0]["seq"],
    )  # 槽位按 seq 升序，忽略调用方顺序

    for step, wanted in pairs:
        ks = step["key_schema_id"]
        trace = LookupTrace(
            slot_seq=step["seq"], key_schema_id=ks, resolution=resolution)

        in_slot = []
        for c in candidates:
            if c.inactive:
                trace.skipped.append((c.id, SKIP_DISABLED))
                continue
            # 先按 key_schema_id 粗筛（走 idx_rate_record_lookup 索引），
            # 再在结果集内比对 keys{}（json 不可索引，C-T0-12 的既定代价）
            if c.key_schema_id is not None and c.key_schema_id != ks:
                trace.skipped.append((c.id, SKIP_NOT_IN_GROUP))
                continue
            if not _matches(c, wanted, strict=False):
                trace.skipped.append((c.id, SKIP_NOT_IN_GROUP))
                continue
            in_slot.append(c)

        if not in_slot:
            result.traces.append(trace)
            continue

        winners = resolve_candidates(
            in_slot, resolution, measure, trace=trace)
        trace.hit_ids = [c.id for c in winners]

        # 【FR-009 2026-10-06】定档：算出"本槽位实际采用的费率"并留痕。
        # 分档记录的 `c.value` 是**无意义占位**，故此后累加一律走 `slot_rates`，
        # 不再读 `c.value`（否则分档记录会被当 0 费率算，静默算错价）。
        slot_rates: Dict[int, Decimal] = {}
        for c in winners:
            sc = resolve_scale(c, scale_qty)
            slot_rates[c.id] = sc["rate"]
            if sc["semantic"]:
                trace.scales.append({"candidate_id": c.id, **sc})
                trace.scale_details.append({
                    "candidate_id": c.id,
                    "semantic": sc["semantic"],
                    "qty": sc["qty"],
                    "rate_before_qty": sc["raw_rate"],
                    "rate_after_rate_qty": sc["rate"],
                    "raw_rate": sc["raw_rate"],
                    "rate": sc["rate"],
                    "rate_qty": c.rate_qty,
                    "tier": sc["tier"],
                    "segments": sc["segments"],
                })

        if trace.weighted or resolution == RESOLUTION_WEIGHTED or (
                winners and all(c.allocation_weight is not None for c in winners)):
            trace.weighted = True
            trace.weighted_details = _build_weighted_details(winners, slot_rates)
            result.amount += apply_weighted(
                winners, _DECIMAL_ONE, slot_rates)
        else:
            result.amount += sum(slot_rates.values(), _DECIMAL_ZERO)

        result.rates.update(slot_rates)
        result.hit_ids.extend(trace.hit_ids)
        result.candidates.extend(winners)
        result.traces.append(trace)

        # 【修 2026-10-06】命中即停：整段 break，**不再累加后续槽位**。
        if any(c.hit_policy == HIT_POLICY_EXCLUSIVE for c in winners):
            hit_index = pairs.index((step, wanted))
            for later_step, _later_keys in pairs[hit_index + 1:]:
                ltrace = LookupTrace(
                    slot_seq=later_step["seq"],
                    key_schema_id=later_step["key_schema_id"],
                    resolution=resolution,
                )
                for c in candidates:
                    ltrace.skipped.append((c.id, SKIP_HIT_BY_EARLIER))
                result.traces.append(ltrace)
            break

    return result
