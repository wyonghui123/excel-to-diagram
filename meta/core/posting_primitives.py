# -*- coding: utf-8 -*-
"""[C4 2026-11-21] 正向过账原语注册表（声明式 entry 生成）。

背景（spec-platform-modeling-capability-2026-11-21 §6.4）：
  12 个文件引用 `InventoryPostingService`，其中 8 个领域服务各自手写 entry
  组装后调 `post()` —— 同一份「分录长什么样」的知识被复制了 8 遍。原语把这部分
  收敛到 L2：YAML 声明「用哪个原语 + 字段映射」，领域层只提供事实。

纪律：
  · 原语是**纯函数**：只读 `PostingContext`，返回 entry 列表；
  · **不调用** `InventoryPostingService.post` —— 过账仍由调用方执行，替换可回滚；
  · 未注册原语名 → `PostingPrimitiveError`（加载期另有 declaration_refs 报 ERROR）。

声明形态（`doc_effect.posting`）::

    posting:
      event_key: "receipt:{id}:post"
      primitives:
        - {name: inventory_in}
        - {name: ap_accrual, args: {amount: amount, partner: supplier_id}}

`primitives[*]` 只允许 `name` / `args` 两个键（未知键由 declaration_schema 报
ERROR）；`args` 合并进 `ctx.params`，其语义由原语自己定义：`inventory_in` /
`ap_accrual` 把参数当作**源字段名**（如 `qty: net` 表示数量取行上的 `net` 字段）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence


class PostingPrimitiveError(ValueError):
    """正向原语未注册 / 声明形态非法。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('[{0}] {1}'.format(code, message))


@dataclass(frozen=True)
class PostingContext:
    """一次过账调用的事实上下文（原语只读）。

    - ``bo``     ：业务对象 id（如 ``receipt``）
    - ``header`` ：单据头（只读快照）
    - ``lines``  ：待过账行（每行是已解析的业务事实，不再触发 DB 查询）
    - ``params`` ：调用方参数（transaction_type / direction / 业务日期等），
                   以及声明里透传的原语参数
    """

    bo: str
    header: Mapping[str, Any] = field(default_factory=dict)
    lines: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    params: Mapping[str, Any] = field(default_factory=dict)


Primitive = Callable[[PostingContext], List[Dict[str, Any]]]

REGISTRY: Dict[str, Primitive] = {}
#: 与 TP-02 引用校验的命名对齐（declaration_refs 读取本表做存在性检查）。
POSTING_PRIMITIVES = REGISTRY


def register(name: str) -> Callable[[Primitive], Primitive]:
    """注册正向原语；重复注册直接抛错（避免静默覆盖）。"""
    def decorator(func: Primitive) -> Primitive:
        key = str(name)
        if key in REGISTRY and REGISTRY[key] is not func:
            raise PostingPrimitiveError(
                'POSTING_PRIMITIVE_DUPLICATE',
                '正向原语 {0!r} 重复注册'.format(key))
        REGISTRY[key] = func
        return func
    return decorator


def get_primitive(name: str) -> Optional[Primitive]:
    """按名取原语；未注册返回 None。"""
    return REGISTRY.get(str(name or ''))


def _to_float(value: Any) -> float:
    if value in (None, ''):
        return 0.0
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return 0.0


def _first(line: Mapping[str, Any], key: str, default: Any = None) -> Any:
    value = line.get(key)
    return default if value in (None, '') else value


def _normalize_item(raw: Any) -> tuple[str, Dict[str, Any]]:
    """把声明项归一化为 `(name, args)`；支持字符串简写与 `{name, ...}` 映射。"""
    if isinstance(raw, str):
        return raw, {}
    if isinstance(raw, Mapping):
        name = str(raw.get('name') or raw.get('primitive') or '')
        pinned = raw.get('args')
        args: Dict[str, Any] = dict(pinned) if isinstance(pinned, Mapping) else {}
        for key, value in raw.items():
            if key in ('name', 'primitive', 'args'):
                continue
            args[str(key)] = value
        return name, args
    return '', {}


def build_entries(posting_decl: Optional[Mapping[str, Any]],
                  ctx: PostingContext) -> List[Dict[str, Any]]:
    """按声明顺序调用原语并汇总 entry 列表。

    声明缺省（无 `primitives` / `faces`）时返回空列表——调用方按「无正向过账面」
    处理；原语名未注册时抛 `PostingPrimitiveError`（加载期已 fail-closed）。
    """
    decl = posting_decl if isinstance(posting_decl, Mapping) else {}
    items = decl.get('primitives')
    if items is None:
        items = decl.get('faces')
    if not isinstance(items, (list, tuple)):
        return []

    entries: List[Dict[str, Any]] = []
    for raw in items:
        name, args = _normalize_item(raw)
        primitive = get_primitive(name)
        if primitive is None:
            raise PostingPrimitiveError(
                'POSTING_PRIMITIVE_UNKNOWN',
                '正向原语 {0!r} 未注册（在 posting_primitives.REGISTRY 注册）'
                .format(name))
        merged = dict(ctx.params or {})
        merged.update(args)
        one_ctx = PostingContext(
            bo=ctx.bo, header=ctx.header, lines=ctx.lines, params=merged)
        produced = primitive(one_ctx) or []
        entries.extend(dict(entry) for entry in produced)
    return entries


# ─────────────────────────────────────────────────────────────────────────────
# 首批原语：inventory_in / ap_accrual
# ─────────────────────────────────────────────────────────────────────────────

@register('inventory_in')
def inventory_in(ctx: PostingContext) -> List[Dict[str, Any]]:
    """生成入库类库存分录（收货标准 / 在途到货 / 退货入库同形）。

    参数（均可省略，值为**行字段名**）：
      qty     数量字段（默认 `qty`）
      item    物料字段（默认 `item_id`）
      location 库位字段（默认 `location_id`）
      org     库存组织字段（默认 `org_id`）
    固定参数：transaction_type / direction / transaction_date / org_id /
    location_id / remark（由调用方按单据语义给出）。

    行可携带 `segment` 字典（`StockSegmentService.resolve_segment` 结果），
    原语按既有口径 `entry.update(segment)` 合并，段字段覆盖同名键。
    """
    params = ctx.params or {}
    qty_key = str(params.get('qty') or 'qty')
    item_key = str(params.get('item') or 'item_id')
    location_key = str(params.get('location') or 'location_id')
    org_key = str(params.get('org') or 'org_id')

    entries: List[Dict[str, Any]] = []
    for line in ctx.lines or ():
        qty = _to_float(line.get(qty_key))
        if qty <= 0:
            continue
        entry: Dict[str, Any] = {
            'transaction_type': _first(line, 'transaction_type')
            or params.get('transaction_type') or 'RCV_TO',
            'direction': _first(line, 'direction')
            or params.get('direction') or 'in',
            'transaction_date': _first(line, 'transaction_date')
            or params.get('transaction_date'),
            'org_id': _first(line, org_key, params.get('org_id')),
            'location_id': _first(line, location_key, params.get('location_id')),
            'item_id': line.get(item_key),
            'uom_id': line.get('uom_id'),
            'qty': qty,
            'batch_id': line.get('batch_id'),
            'stock_status': _first(line, 'stock_status') or 'unrestricted',
            'source_line_id': line.get('source_line_id', line.get('id')),
            'remark': _first(line, 'remark') or params.get('remark') or '',
        }
        entry.update(line.get('segment') or {})
        entries.append(entry)
    return entries


@register('ap_accrual')
def ap_accrual(ctx: PostingContext) -> List[Dict[str, Any]]:
    """生成应付暂估分录（收货 / 服务验收确认成本侧的声明式口径）。

    参数（均可省略，值为**行字段名**）：
      amount  金额字段（默认 `amount`）
      partner 供应商字段（默认 `supplier_id`）
      qty     数量字段（默认 `qty`）
    非正金额行跳过（对齐库存「净收为 0 的行跳过」口径）。
    """
    params = ctx.params or {}
    amount_key = str(params.get('amount') or 'amount')
    partner_key = str(params.get('partner') or 'supplier_id')
    qty_key = str(params.get('qty') or 'qty')

    entries: List[Dict[str, Any]] = []
    for line in ctx.lines or ():
        amount = _to_float(line.get(amount_key))
        if amount <= 0:
            continue
        entries.append({
            'transaction_type': 'AP_ACCRUAL',
            'direction': 'credit',
            'accrual_date': _first(line, 'accrual_date')
            or params.get('accrual_date') or params.get('transaction_date'),
            'partner_id': _first(line, partner_key)
            or params.get('partner_id') or params.get('supplier_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty': _to_float(line.get(qty_key)),
            'amount': amount,
            'currency': _first(line, 'currency') or params.get('currency') or 'CNY',
            'source_line_id': line.get('source_line_id', line.get('id')),
            'remark': _first(line, 'remark') or params.get('remark') or '',
        })
    return entries


def _rebate_settlement_entry(ctx: PostingContext,
                             direction: str) -> List[Dict[str, Any]]:
    params = ctx.params or {}
    amount_key = str(params.get('amount') or 'amount')
    partner_key = str(params.get('partner') or 'partner_id')
    entries: List[Dict[str, Any]] = []
    for line in ctx.lines or ():
        amount = abs(_to_float(line.get(amount_key)))
        if amount == 0:
            continue
        entries.append({
            'transaction_type': 'REBATE_SETTLEMENT',
            'direction': direction,
            'settlement_date': _first(line, 'settlement_date')
            or params.get('settlement_date') or params.get('transaction_date'),
            'partner_id': _first(line, partner_key)
            or params.get('partner_id'),
            'amount': amount,
            'currency': _first(line, 'currency') or params.get('currency') or 'CNY',
            'source_line_id': line.get('source_line_id', line.get('id')),
            'remark': _first(line, 'remark') or params.get('remark') or '',
        })
    return entries


@register('rebate_settlement_credit_note')
def rebate_settlement_credit_note(ctx: PostingContext) -> List[Dict[str, Any]]:
    """返利结算贷项分录（客户返利净额 ≥ 0）。"""
    return _rebate_settlement_entry(ctx, 'credit')


@register('rebate_settlement_debit_note')
def rebate_settlement_debit_note(ctx: PostingContext) -> List[Dict[str, Any]]:
    """返利结算借项分录（负净额 clawback，方向 debit）。"""
    return _rebate_settlement_entry(ctx, 'debit')


@register('ap_accrual_debit')
def ap_accrual_debit(ctx: PostingContext) -> List[Dict[str, Any]]:
    """生成应付暂估的借方分录（GR/IR 期间暂估我方成本侧）。

    与 `ap_accrual` 组成借贷两条；本原语只产出 debit 方向：
      · 金额取 **abs**（红冲批次行为负数，借贷方向由方向字段表达）；
      · 金额为 0 的行跳过。
    参数口径与 `ap_accrual` 一致（amount / partner / qty 均为行字段名）。
    """
    params = ctx.params or {}
    amount_key = str(params.get('amount') or 'amount')
    partner_key = str(params.get('partner') or 'supplier_id')
    qty_key = str(params.get('qty') or 'qty')

    entries: List[Dict[str, Any]] = []
    for line in ctx.lines or ():
        amount = abs(_to_float(line.get(amount_key)))
        if amount == 0:
            continue
        entries.append({
            'transaction_type': 'AP_ACCRUAL',
            'direction': 'debit',
            'accrual_date': _first(line, 'accrual_date')
            or params.get('accrual_date') or params.get('transaction_date'),
            'partner_id': _first(line, partner_key)
            or params.get('partner_id') or params.get('supplier_id'),
            'item_id': line.get('item_id'),
            'uom_id': line.get('uom_id'),
            'qty': _to_float(line.get(qty_key)),
            'amount': amount,
            'currency': _first(line, 'currency') or params.get('currency') or 'CNY',
            'source_line_id': line.get('source_line_id', line.get('id')),
            'remark': _first(line, 'remark') or params.get('remark') or '',
        })
    return entries
