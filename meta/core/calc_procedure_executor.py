# -*- coding: utf-8 -*-
"""
计算过程执行器（Calculation Procedure Executor）— 定价引擎 T2-2
================================================================

实现 Spec FR-005（可配置计算序列 + 可插拔算子）与 FR-006（计算基一等对象）。

[C5 硬约束 · 步骤须带类型]
  `element_type` 决定用哪个算子，**禁止 if-else 硬编码分支**（D7 / FR-005 AC）。
  故本模块用**注册表**（registry）而非条件链：新增算子 = 注册一个函数，
  **不改引擎**。这是"可插拔"的落地形式，也是 C5 的唯一合规实现。

[职责边界]
  本模块负责：按 seq 逐步执行、每步有条件地更新内存中间结果、记录小计、算基四字段。
  本模块**不管**：费率怎么查（FR-004 → `meta/core/lookup_resolver.py`）、
  结果落哪张单据（FR-011，受阻于 order_line）。

[T2 前提 · 纯函数]
  零外部依赖：不查库、不读 BO、不依赖 order_line、不依赖主数据。
  输入 = 过程定义（list[dict]）+ 单据行上下文（dict）+ 基数（Decimal/数值）。
  输出 = 内存结果对象（可回放，供 FR-010 落 calc_detail）。

[FR-006 互斥校验]
  `rolling = true` 与 `base_step` **互斥**——滚动时不指定具体前序步骤
  （对标 Oracle Running Net Price 是单一累加器对象）。

[D 2026-10-27] 取整方式的取值域校验改用平台级单一映射源
  `meta/core/rounding.py`（ROUNDING_MODES = none/round/ceil/floor），
  并让 `round` 算子在 `params.mode` 缺省时回落步骤所属费率类型的
  `rate_type.rounding`（此前该字段是死字段，与文档声称不符）。
  依据: docs/superpowers/specs/2026-10-27-sales-order-business-type-and-rounding-spec.md
        FR-006 / NFR-001

[WP2 2026-12-28 · Spec FR-008 / FR-009 / ADR-08]
  - 上下文 / 结果 / 全部算子 / `_safe_eval` 统一 Decimal，步骤间禁止 float()；
  - `round` 算子实现模式优先级（params > rate_type > pricing_period > 严格默认
    half_up）与 trace（input/output/scale/mode/source）；
  - 兼容期（AMOUNT_ROUNDING_STRICT=0）缺省模式保持旧行为（数值不变，含 10.005），
    严格模式（AMOUNT_ROUNDING_STRICT=1）按优先级取值，不静默跳过。
"""
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple

from meta.core.amount_types import (
    parse_decimal,
    resolve_amount_flags,
    to_trace_string,
)
from meta.core.rounding import (
    canonical_mode,
    is_valid_rounding_mode,
    round_by_mode,
    ROUNDING_MODES,
)
from meta.core.rate_record_match import ScaleConfigError, evaluate_scale_tiers

_DECIMAL_ZERO = Decimal("0")

# 计算基来源（FR-006 轴① · 通用化轴①）
BASE_PRICING_QUANTITY = "pricing_quantity"   # 定价数量（默认）
BASE_ACTIVITY_QUANTITY = "activity_quantity"  # 活动量：燃料/电量/工时（碳与作业成本）
BASE_VALUE = "value"
BASE_WEIGHT = "weight"
BASE_VOLUME = "volume"
BASE_ENERGY = "energy"
BASE_HOURS = "hours"
BASE_ATTRIBUTE = "attribute"
BASE_FORMULA = "formula"

# 结果语义（FR-005 · 通用化轴③）
RESULT_PRICE = "price"
RESULT_COST = "cost"
RESULT_EMISSION = "emission"
RESULT_TAX = "tax"
RESULT_HOURS = "hours"
RESULT_QUANTITY = "quantity"


class CalculationError(Exception):
    """计算过程失败（FR-006 互斥校验等结构性错误）。

    与 `ResolutionError`（FR-008 消解失败）**并列且不互相兜底**——
    两者语义不同：前者是"配置本身矛盾"，后者是"候选消解失败"。
    """


# ---------------------------------------------------------------------------
# Decimal 归一辅助（兼容旧 float/int/str 配置输入，禁止 bool/非有限值）
# ---------------------------------------------------------------------------
def _to_decimal(value: Any, *, field: str = "calc",
                default: Optional[Decimal] = None) -> Decimal:
    """把算子上下文/参数值归一为有限 Decimal。

    - bool 拒绝（避免 True 被当作 1 参与金额计算）；
    - None / 空白字符串 → `default`（缺省 Decimal("0")）；
    - 其余经 `amount_types.parse_decimal` 严格解析，非有限/非法抛
      `CalculationError`。
    """
    if isinstance(value, bool):
        raise CalculationError(f"{field} 非数值：{value!r}")
    if value is None or (isinstance(value, str) and not value.strip()):
        return _DECIMAL_ZERO if default is None else default
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise CalculationError(f"{field} 非有限数值：{value!r}")
        return value
    try:
        return parse_decimal(value, field=field)
    except Exception as exc:
        raise CalculationError(f"{field} 无法解析为数值：{value!r}") from exc


# ---------------------------------------------------------------------------
# 算子上下文 / 结果
# ---------------------------------------------------------------------------
@dataclass
class StepContext:
    """单个步骤的执行上下文（内存态）。

    `state` 是**跨步骤共享的中间结果**（对标 Oracle Pricing Algorithm
    逐步更新的内存 SDO）。算子只能通过它读写，不碰外部。

    `rounding_strict` 来自 `amount_types.resolve_amount_flags()`（集中开关），
    供 `round` 算子决定缺省模式行为（兼容 legacy-none / 严格 half_up）。
    """

    state: Dict[str, Any] = field(default_factory=dict)
    base: Decimal = _DECIMAL_ZERO
    running_net_amount: Decimal = _DECIMAL_ZERO
    trace: List[Dict[str, Any]] = field(default_factory=list)
    rounding_strict: bool = False
    current_seq: Optional[int] = None
    current_element_type: Optional[str] = None

    def __post_init__(self) -> None:
        self.base = _to_decimal(self.base, field="base")
        self.running_net_amount = _to_decimal(
            self.running_net_amount, field="running_net_amount")


@dataclass
class StepResult:
    """单步结果（可回放一条，对标 calc_detail 的一行）。

    金额内部保留 Decimal；`to_dict()` 输出 trace 字符串，保证持久化/JSON
    序列化不丢精度（由编排层在 API 出口统一转 float 兼容）。
    """

    seq: int
    element_type: str
    rate_type: Optional[str]
    amount: Decimal = _DECIMAL_ZERO
    running_net_amount: Decimal = _DECIMAL_ZERO
    subtotal_key: Optional[str] = None
    skip_running_price: bool = False
    skipped: bool = False
    skip_reason: Optional[str] = None
    trace: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "seq": self.seq,
            "element_type": self.element_type,
            "rate_type": self.rate_type,
            "amount": to_trace_string(self.amount),
            "running_net_amount": to_trace_string(self.running_net_amount),
            "subtotal_key": self.subtotal_key,
            "skip_running_price": self.skip_running_price,
            "skipped": self.skipped,
            "skip_reason": self.skip_reason,
            "trace": list(self.trace),
        }


# ---------------------------------------------------------------------------
# 算子注册表（C5 的落地形式：新增算子 = 注册，不改引擎）
# ---------------------------------------------------------------------------
Operator = Callable[[StepContext, Dict[str, Any]], Decimal]
OPERATORS: Dict[str, Operator] = {}

# 只读算子：只读 state / 净额，**不改金额**（返回 0）。
# 它们在累加之后补跑一次，以便读到"含本步"的 running_net_amount。
_READONLY_OPS = {"round", "aggregate", "derived", "track"}


def register_operator(element_type: str):
    """算子注册装饰器。`element_type` 重复注册会报错（防静默覆盖）。"""

    def deco(fn: Operator) -> Operator:
        if element_type in OPERATORS:
            raise CalculationError(f"算子已注册，不可覆盖：{element_type}")
        OPERATORS[element_type] = fn
        return fn

    return deco


def registered_operators() -> List[str]:
    return sorted(OPERATORS)


# ---------------------------------------------------------------------------
# 算子实现
# ---------------------------------------------------------------------------
@register_operator("list_price")
def _op_list_price(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """取价：直接用给定费率（由 FR-004 查表结果喂入 params['rate']）。"""
    rate = _to_decimal(params.get("rate", 0), field="list_price.rate")
    amount = rate * ctx.base
    ctx.state["list_price"] = amount
    return amount


def _tier_bounds(t: Dict[str, Any]) -> Tuple[Decimal, Decimal]:
    """档位区间 **含下不含上**，`to` 可空 / 可缺省 = 不封口。

    【修 2026-10-06 FR-009】原实现写 `float(t.get("to", float("inf")))` ——
    只兜"**缺键**"，兜不住"**显式 null**"。而 yaml 里顶档写 `to:`（留空）是合法
    写法，读出来就是 `None`，于是 `float(None)` 抛 `TypeError`。
    口径须与 `lookup_resolver.resolve_scale` 完全一致
    （由 `test_lookup_resolver.py::TestScaleParity` 逐例守护）。
    """
    lo, hi = t.get("from"), t.get("to")
    lo_d = _DECIMAL_ZERO if lo in (None, "") else _to_decimal(
        lo, field="tier.from")
    hi_d = Decimal("Infinity") if hi in (None, "") else _to_decimal(
        hi, field="tier.to")
    return lo_d, hi_d


@register_operator("tier")
def _op_tier(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """阶梯：按 params['tiers']（[{from,to,rate}]）选档。

    两语义（FR-005 / T0-7 `scale_semantic`）：
      total       = 整单取档（总量落在哪档取哪档的费率）
      incremental = 逐档累进（分段计算后累加）

    【与 FR-009 的关系】费率记录自带的档位表（`rate_record.scale`）由查找序列
    的 `resolve_scale` 定档、产出**费率**；本算子处理**过程内联**的档位、直接产出
    **金额**。两条路径的两个语义必须同义 —— 由 `TestScaleParity` 守护。
    """
    tiers = params.get("tiers") or []
    qty = params.get("quantity", ctx.base)
    qty_d = _DECIMAL_ZERO if qty is None else _to_decimal(
        qty, field="tier.quantity")
    semantic = params.get("semantic", "total")

    if not tiers:
        return _DECIMAL_ZERO

    try:
        raw = evaluate_scale_tiers(
            tiers, qty_d, semantic, raise_on_gap=False)
    except ScaleConfigError as exc:
        raise CalculationError(str(exc)) from exc

    amount = _to_decimal(raw["amount"], field="tier.amount")
    ctx.state["tier"] = amount
    return amount


@register_operator("attribute")
def _op_attribute(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """属性：按基数比例取属性值（如按重量的每吨属性费率）。"""
    attr = _to_decimal(params.get("value", 0), field="attribute.value")
    divisor = _to_decimal(
        params.get("divisor", 1), field="attribute.divisor",
        default=Decimal("1"))
    if divisor == 0:      # 旧行为：falsy divisor 回落 1.0
        divisor = Decimal("1")
    amount = attr * (ctx.base / divisor)
    ctx.state["attribute"] = amount
    return amount


@register_operator("formula")
def _op_formula(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """公式：仅允许白名单算子（FR-005 安全要求，对标 NFR-002 AST 白名单）。

    本期只支持四则 + 括号 + 变量引用，**不用 eval**——
    变量名限定在 state 白名单内，杜绝任意代码执行。
    """
    expr = params.get("expr")
    if not expr:
        raise CalculationError("formula 算子缺少 expr")
    # 【修 2026-10-06】查表产出（lookup_amount）**总是**并入白名单。
    # 原实现只传 {**state, "base", "running_net_amount"}，若未走查表
    # （无查找序列）则 lookup_amount 缺失，公式报"变量不在白名单"——
    # 但那是"没查表"的正常情形，不该是安全错误。
    # 注：lookup_hit_ids 是列表，_safe_eval 只接受数值，故不放进白名单。
    #
    # 【W2-C】`params["lookup_amount"]` 优先于共享 state：同一过程里的折扣/附加费
    # 步骤各自的费率类型有独立查找序列，命中值**按步注入**，不能共用价格步骤
    # 的查表结果（否则折扣步骤会拿到单价当百分比）。
    amount = _safe_eval(expr, {
        **ctx.state,
        "lookup_amount": params.get(
            "lookup_amount", ctx.state.get("lookup_amount", _DECIMAL_ZERO)),
        "base": ctx.base,
        "running_net_amount": ctx.running_net_amount,
    })
    ctx.state["formula"] = amount
    return amount


@register_operator("round")
def _op_round(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """取整：按优先级解析舍入模式并对当前累计值取整。

    [设计要点] 取整算子返回 **0** —— 它只**改 state['rounded']**（展示/入账值），
    **不参与累加**。否则会双重计入：净额已经含未取整值，再加一次取整差。
    对标 Oracle：取整发生在结果呈现层，不是累加器层。

    [D 2026-10-27] 取整方式的来源优先级（三级）：
        1. `params['mode']` —— 步骤显式配置（最高优先，与既有行为一致）
        2. `params['rate_type_rounding']` —— 步骤所属费率类型的 `rate_type.rounding`
        3. `'none'` —— 两者都缺省（兼容模式：数值不变）

    [WP2 · ADR-08] 优先级扩展为四级并记录 trace：
        params['mode'] > params['rate_type_rounding']
        > params['pricing_period_rounding'] > 严格默认 half_up
    - 兼容期（AMOUNT_ROUNDING_STRICT=0）：前三者都缺省时保持旧行为
      （source='legacy-none'，数值不变，含 10.005）；
    - 严格期（AMOUNT_ROUNDING_STRICT=1）：缺省走 half_up（source='default'），
      旧别名/非法值视为取整方式非法；
    - 每次 round 步骤 trace 记录 input/output/scale/mode/source。
    """
    params_mode = params.get("mode")
    rt_mode = params.get("rate_type_rounding")
    pp_mode = params.get("pricing_period_rounding")
    if params_mode not in (None, ""):
        raw_mode, source = params_mode, "params"
    elif rt_mode not in (None, ""):
        raw_mode, source = rt_mode, "rate_type"
    elif pp_mode not in (None, ""):
        raw_mode, source = pp_mode, "pricing_period"
    elif ctx.rounding_strict:
        raw_mode, source = "half_up", "default"
    else:
        raw_mode, source = None, "legacy-none"

    value = _to_decimal(
        params.get("value", ctx.running_net_amount),
        field="round.value", default=_DECIMAL_ZERO)
    try:
        digits = int(params.get("digits", 0) or 0)
    except (TypeError, ValueError) as exc:
        raise CalculationError(
            f"round 步精度非法：{params.get('digits')!r}"
            f"（seq={ctx.current_seq}）") from exc

    def _invalid_mode(mode_text: str) -> CalculationError:
        allowed = ("/".join(sorted(ROUNDING_MODES)) if not ctx.rounding_strict
                   else "half_up/half_even/toward_zero/away_from_zero/ceil/floor")
        return CalculationError(
            f"取整方式非法：{mode_text!r}（seq={ctx.current_seq}, "
            f"element_type={ctx.current_element_type or 'round'}）；"
            f"合法值：{allowed}")

    if raw_mode is None:
        mode_text = "none"
        out = value
        rounding_text = "none"
    else:
        mode_text = str(raw_mode).strip().lower()
        if ctx.rounding_strict:
            if not is_valid_rounding_mode(mode_text, allow_legacy=False):
                raise _invalid_mode(mode_text)
            canonical = canonical_mode(mode_text, strict=True)
            out = round_by_mode(value, digits, canonical)
            rounding_text = canonical
        else:
            if not is_valid_rounding_mode(mode_text, allow_legacy=True):
                raise _invalid_mode(mode_text)
            if mode_text == "none":
                out = value
                rounding_text = "none"
            else:
                canonical = canonical_mode(mode_text, strict=False, default=None)
                out = round_by_mode(value, digits, canonical)
                rounding_text = canonical

    ctx.state["rounded"] = out
    ctx.trace.append({
        "seq": ctx.current_seq,
        "element_type": "round",
        "input": to_trace_string(value),
        "output": to_trace_string(out),
        "scale": digits,
        "mode": mode_text,
        "rounding": rounding_text,
        "source": source,
    })
    return _DECIMAL_ZERO        # 不累加


@register_operator("aggregate")
def _op_aggregate(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """聚合：对已有中间结果做 sum / avg / min / max。

    `source` 可为 "running_net_amount"（对已累加净额做聚合）或 state 中的
    **列表**字段（需显式列出多个来源名，如 ["a","b","c"]）。
    """
    op = params.get("op", "sum")
    source = params.get("source")
    sources = params.get("sources")

    if sources:
        vals = []
        for s in sources:
            if s not in ctx.state:
                raise CalculationError(f"aggregate 源不存在：{s}")
            vals.append(_to_decimal(ctx.state[s], field=f"aggregate.{s}"))
    elif source == "running_net_amount":
        # 注意：此刻 running_net_amount **尚未含本步 amount**（累加在算子返回之后）。
        # 只读算子本步 amount 恒为 0，故等价于「当前净额 + 本步产出」。
        vals = [ctx.running_net_amount]
    elif source and source in ctx.state:
        v = ctx.state[source]
        raw_vals = v if isinstance(v, (list, tuple)) else [v]
        vals = [_to_decimal(x, field=f"aggregate.{source}") for x in raw_vals]
    else:
        raise CalculationError(f"aggregate 源不存在：{source}")

    if not vals:
        raise CalculationError("aggregate 无可用值")

    if op == "sum":
        out = sum(vals, _DECIMAL_ZERO)
    elif op == "avg":
        out = sum(vals, _DECIMAL_ZERO) / Decimal(len(vals))
    elif op == "min":
        out = min(vals)
    elif op == "max":
        out = max(vals)
    else:
        raise CalculationError(f"未知聚合方式：{op}")

    key = f"aggregate_{source or 'multi'}"
    ctx.state[key] = out
    ctx.state["aggregate"] = out
    return _DECIMAL_ZERO        # 聚合是只读操作，不累加


@register_operator("derived")
def _op_derived(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """派生：引用前序步骤结果（base_step），**只读不累加**。"""
    source = params.get("source")
    if not source or source not in ctx.state:
        raise CalculationError(f"derived 源不存在：{source}")
    out = _to_decimal(ctx.state[source], field=f"derived.{source}")
    ctx.state["derived"] = out
    return _DECIMAL_ZERO


@register_operator("manual")
def _op_manual(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """手工：取单据上手工填入的值（对标 rate_type.manual_allowed）。"""
    out = _to_decimal(params.get("value", 0), field="manual.value")
    ctx.state["manual"] = out
    return out


@register_operator("track")
def _op_track(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """跟踪：只记录，不改金额（对标 SAP 把中间值写入统计字段）。

    返回 0 —— **不改净额**。可跟 `label` 记录多个跟踪值，供 aggregate 汇总。
    """
    value = _to_decimal(params.get("value", 0), field="track.value")
    label = params.get("label")
    if label:
        tracked = ctx.state.setdefault("tracked_values", [])
        tracked.append(value)
        ctx.state[label] = value
    else:
        ctx.state["tracked"] = value
    return _DECIMAL_ZERO


@register_operator("quality_premium")
def _op_quality_premium(ctx: StepContext, params: Dict[str, Any]) -> Decimal:
    """质量溢价（FR-015 预留）：按 quality_level 映射溢价率。

    本期仅落骨架 + 可复现的线性映射，**不接质检取数**
    （质检是主数据模块职责，见 TR-002 责任方划分）。
    """
    level = _to_decimal(params.get("quality_level", 0),
                        field="quality_premium.quality_level")
    rate = _to_decimal(params.get("premium_rate", 0),
                       field="quality_premium.premium_rate")
    out = level * rate * ctx.base
    ctx.state["quality_premium"] = out
    return out


_SAFE_CHARS = set("0123456789.+-*/() \t")


def _eval_variable(name: str, value: Any) -> Decimal:
    """公式变量只接受数值（拒绝 bool / 非数值 / 非有限）。"""
    if isinstance(value, bool):
        raise CalculationError(f"变量非数值：{name}")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise CalculationError(f"变量非数值：{name}")
        return value
    if isinstance(value, (int, float)):
        dec = Decimal(str(value))
        if not dec.is_finite():
            raise CalculationError(f"变量非数值：{name}")
        return dec
    raise CalculationError(f"变量非数值：{name}")


def _safe_eval(expr: str, variables: Dict[str, Any]) -> Decimal:
    """受限表达式求值 —— **不使用 eval**（NFR-002 禁止 eval）。

    做法：白名单字符过滤 + 用 ast.parse 以 BinOp/Num/Name 白名单解析，
    变量名只能取自传入的 state 白名单。
    [WP2] 数值常量与变量统一转 Decimal（常量经 Decimal(str(node.value))，
    保证 0.1 + 0.2 == Decimal('0.3')，避免二进制浮点误差）。
    """
    import ast

    bad = set(expr) - _SAFE_CHARS - set("abcdefghijklmnopqrstuvwxyz_")
    if bad:
        raise CalculationError(f"表达式含非法字符：{sorted(bad)}")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise CalculationError(f"表达式语法非法：{exc.msg}") from exc

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(
                    node.value, (int, float)):
                raise CalculationError("只支持数值常量")
            dec = Decimal(str(node.value))
            if not dec.is_finite():
                raise CalculationError("只支持数值常量")
            return dec
        if isinstance(node, ast.Name):
            if node.id not in variables:
                raise CalculationError(f"变量不在白名单：{node.id}")
            return _eval_variable(node.id, variables[node.id])
        if isinstance(node, ast.BinOp):
            l, r = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Add):
                return l + r
            if isinstance(node.op, ast.Sub):
                return l - r
            if isinstance(node.op, ast.Mult):
                return l * r
            if isinstance(node.op, ast.Div):
                if r == 0:
                    raise CalculationError("除零")
                return l / r
            raise CalculationError("仅支持四则运算")
        raise CalculationError(f"不支持的语法节点：{type(node).__name__}")

    return ev(tree)


# ---------------------------------------------------------------------------
# 执行器
# ---------------------------------------------------------------------------
def execute(
    steps: List[Dict[str, Any]],
    base: Any = 0,
    initial_state: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """执行计算过程 —— FR-005 / FR-007。

    Args:
        steps:       有序步骤 [{seq, element_type, rate_type?, condition?, params{}}]
        base:        计算基数（由 FR-006 的 base_level/base_source 决定后传入）
        initial_state: 初始中间结果（如查表得到的候选费率）

    Returns:
        {"amount", "running_net_amount", "subtotals", "step_results",
         "state", "trace"}
        其中 amount/running_net_amount/subtotals/state 数值为 Decimal，
        step_results 中金额为 trace 字符串（持久化/JSON 安全），trace 为
        全量步骤 trace（含 round 输入输出/scale/mode/source）。

    Raises:
        CalculationError: 未知 element_type / rolling 与 base_step 互斥 / 公式非法
    """
    flags = resolve_amount_flags()
    ctx = StepContext(
        state=dict(initial_state or {}),
        base=base,
        rounding_strict=bool(flags.rounding_strict),
    )
    step_results: List[StepResult] = []
    subtotals: Dict[str, Decimal] = {}

    ordered = sorted(steps, key=lambda s: s["seq"])   # 步骤按 seq 升序

    for st in ordered:
        et = st.get("element_type")
        seq = st.get("seq")
        rate_type = st.get("rate_type")
        params = dict(st.get("params") or {})
        # 【W2-C】步骤级查表命中：由编排层按该步费率类型的查找序列算好后
        # 挂在步骤上（不写进 params 配置，避免把运行时结果固化进配置）。
        if "lookup_amount" in st:
            params["lookup_amount"] = st["lookup_amount"]
        # 【D 2026-10-27】步骤所属费率类型的舍入方式：由编排层（pricing_service）
        # 从 rate_types.rounding 带出并挂在步骤顶层，透传给 `round` 算子作为
        # `params.mode` 缺省时的回落值（显式 mode 优先）。
        if "rate_type_rounding" in st:
            params["rate_type_rounding"] = st["rate_type_rounding"]
        # 【WP2 · ADR-08】定价期间舍入方式（第三优先级，低于 params/rate_type）
        if "pricing_period_rounding" in st:
            params["pricing_period_rounding"] = st["pricing_period_rounding"]

        # element_type 必须在注册表中 —— 未知类型即报错，不静默跳过
        # （C5：步骤须带类型，未注册的类型说明配置漏了算子实现）
        if et not in OPERATORS:
            raise CalculationError(
                f"未注册的 element_type：{et}（seq={seq}）"
                f"；已注册：{registered_operators()}"
            )

        # 【修 2026-10-06】控制项从**步骤顶层**读，不从 params 读。
        # rolling / base_step / subtotal_key 是"步骤怎么参与累加"的控制项，
        # 不是算子的业务参数；混在 params 里会被算子误读，也让校验易漏。
        # 为兼容两种写法，两处都接受，但顶层优先。
        rolling = st.get("rolling", params.get("rolling", False))
        base_step = st.get("base_step", params.get("base_step"))
        subtotal_key = st.get("subtotal_key", params.get("subtotal_key"))

        # FR-006 互斥校验：rolling 与 base_step 不可共存
        if rolling and base_step:
            raise CalculationError(
                f"rolling=true 与 base_step 互斥（FR-006 AC，seq={seq}）"
            )

        # 条件执行：condition 为假则跳过（FR-005「每步有条件地更新」）
        cond = st.get("condition", params.get("condition"))
        if cond is False:
            step_results.append(StepResult(
                seq=seq, element_type=et, rate_type=rate_type,
                skipped=True, skip_reason="condition_false",
            ))
            continue

        ctx.current_seq = seq
        ctx.current_element_type = et
        trace_from = len(ctx.trace)

        amount_raw = OPERATORS[et](ctx, params)
        amount = _to_decimal(amount_raw, field=f"{et}.amount")

        # 步骤间 additive（FR-007「不累加就算不出净价」）
        if rolling:
            ctx.running_net_amount = amount          # 滚动：直接覆盖为当前值
        else:
            ctx.running_net_amount += amount         # 累加

        if subtotal_key:
            subtotals[subtotal_key] = ctx.running_net_amount

        # 【WP2】只读算子（round / aggregate / derived / track）只调用一次：
        # 其 amount 恒为 0，累加前后 running_net_amount 等价，不再重复调用
        # （避免 track 重复 append / trace 重复记录）。
        step_trace = ctx.trace[trace_from:]
        step_results.append(StepResult(
            seq=seq, element_type=et, rate_type=rate_type, amount=amount,
            running_net_amount=ctx.running_net_amount,
            subtotal_key=subtotal_key,
            skip_running_price=(et in _READONLY_OPS),
            trace=[dict(t) for t in step_trace],
        ))

    return {
        "amount": ctx.running_net_amount,
        "running_net_amount": ctx.running_net_amount,
        "subtotals": subtotals,
        "step_results": [r.to_dict() for r in step_results],
        "state": ctx.state,
        "trace": [dict(t) for t in ctx.trace],
    }
