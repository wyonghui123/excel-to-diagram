# -*- coding: utf-8 -*-
"""跨法人内部购销（ISO）纯策略函数。

依据:
  docs/specs/spec-intercompany-iso-so-po-2026-11-20.md v1.3 §1.4（P2-0 A/B/C）
  docs/specs/spec-internal-trade-ssot-2026-11-19.md v1.4 D15 / D16 / D17

定位:
  只承载「无 IO 的判定与守卫」，供 P2-2 配对服务 / P2-3 行守卫调用；
  不读数据库、不依赖框架，便于单测覆盖边界。

四个口径:
  · 所有权转移时点：内部单据类型属性 `title_transfer_point`，默认 departure；
  · AR 数量基准：pickup / departure → 发货量，arrival / acceptance → 收货量；
  · 直发：delivery.to_party_id 与 pair 买方主体不同即直发；
  · 退货 / 折让：实物退货由买方发起、价格调整由卖方发起；红字必须成对，
    对手单解析失败只标记 exception，不抛错也不平账。
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Mapping, Optional, Tuple

from meta.core.bo_error import BoDomainError
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise

TITLE_TRANSFER_POINTS = ('pickup', 'departure', 'arrival', 'acceptance')
DEFAULT_TITLE_TRANSFER_POINT = 'departure'

#: 买方承担在途的时点（AR 以发货量为准）
_BUYER_BORNE_POINTS = frozenset(('pickup', 'departure'))

#: 退货 / 折让方向：kind -> (发起方, 双腿)
_RETURN_LEGS = {
    'goods_return': ('buyer', (('ar', 'credit_memo'), ('ap', 'credit_memo'))),
    'price_adjustment': ('seller', (('ar', 'credit_memo'), ('ap', 'debit_memo'))),
}


class InternalTradePolicyError(BoDomainError, ValueError):
    """内部购销策略校验失败（配置非法 / 输入缺失）。"""


class ReturnQuantityError(InternalTradePolicyError):
    """累计退货数量越界。"""


class ReversalAmountError(InternalTradePolicyError):
    """累计红字金额越界。"""


@dataclass(frozen=True)
class ReturnPlan:
    """pair 内退货 / 折让的双腿计划。

    status='exception' 时 legs 仍表示计划方向，但调用方**不得自动过账**，
    须进入 exception 清单标记（对应 D17「禁止单边红字默认平账」）。
    """

    kind: str
    initiator: str
    legs: Tuple[Tuple[str, str], ...]
    status: str = 'paired'
    reason: Optional[str] = None


def _decimal(value: Any, label: str) -> Decimal:
    return as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=InternalTradePolicyError,
        message='%s 不是有效数值: %r' % (label, value))


def resolve_title_transfer_point(
        document_type_attributes: Optional[Mapping[str, Any]] = None) -> str:
    """解析所有权转移时点；缺省 departure，非法值拒绝。"""
    value = None
    if document_type_attributes:
        value = document_type_attributes.get('title_transfer_point')
    if value is None or value == '':
        return DEFAULT_TITLE_TRANSFER_POINT
    value = str(value)
    if value not in TITLE_TRANSFER_POINTS:
        raise InternalTradePolicyError(
            '非法 title_transfer_point=%r，允许值: %s' % (
                value, ', '.join(TITLE_TRANSFER_POINTS)))
    return value


def ar_quantity_basis(title_transfer_point: Optional[str] = None) -> str:
    """AR 开票数量基准：'shipped'（发货量）或 'received'（收货量）。"""
    point = title_transfer_point or DEFAULT_TITLE_TRANSFER_POINT
    if point not in TITLE_TRANSFER_POINTS:
        raise InternalTradePolicyError(
            '非法 title_transfer_point=%r，允许值: %s' % (
                point, ', '.join(TITLE_TRANSFER_POINTS)))
    return 'shipped' if point in _BUYER_BORNE_POINTS else 'received'


def resolve_title_transfer_point_from_param(
        data_source: Any, *, org_id: Any = None, document_type_id: Any = None,
        line_type_id: Any = None, item_group_id: Any = None) -> str:
    """服务层适配：从系统参数 `iso_title_transfer_point` 解析时点。

    参数缺失 / 解析异常一律回落 departure（纯函数口径不变）。
    """
    dims = {
        'org_id': org_id or 0,
        'document_type_id': document_type_id or 0,
        'line_type_id': line_type_id or 0,
        'item_group_id': item_group_id or 0,
    }
    value = None
    try:
        from meta.services.control_parameter_service import ControlParameterResolver
        value = ControlParameterResolver(data_source).resolve(
            'iso_title_transfer_point', dims)
    except Exception:
        value = None
    attributes = {'title_transfer_point': value} if value not in (None, '') else None
    return resolve_title_transfer_point(attributes)


def is_drop_ship(to_party_id: Optional[int],
                 buyer_party_id: Optional[int]) -> bool:
    """交货收货方与 pair 买方不一致 ⇒ 跨法人直发。

    to_party_id 为空视为「默认买方收货」，返回 False；buyer_party_id 为空
    表示无法判定，拒绝静默归类。
    """
    if buyer_party_id is None:
        raise InternalTradePolicyError('缺少 pair 买方主体，无法判定是否直发')
    if to_party_id is None:
        return False
    return int(to_party_id) != int(buyer_party_id)


def assert_return_quantity(requested_qty: Any, received_qty: Any,
                           returned_qty: Any) -> None:
    """累计退货守卫：0 < 本次退货 ≤ 累计收货 − 累计已退。"""
    requested = _decimal(requested_qty, 'requested_qty')
    received = _decimal(received_qty, 'received_qty')
    returned = _decimal(returned_qty, 'returned_qty')
    if requested <= 0:
        raise ReturnQuantityError('退货数量必须为正数，实际 %s' % requested)
    remaining = received - returned
    if remaining < 0:
        raise ReturnQuantityError(
            '累计已退 %s 超过累计收货 %s，基础数据异常' % (returned, received))
    if requested > remaining:
        raise ReturnQuantityError(
            '退货数量 %s 超过可退余量 %s（累计收货 %s − 累计已退 %s）' % (
                requested, remaining, received, returned))


def assert_reversal_amount(requested_amount: Any, invoiced_amount: Any,
                           reversed_amount: Any) -> None:
    """累计红字守卫：0 < 本次红字 ≤ 累计开票 − 累计已红字。"""
    requested = _decimal(requested_amount, 'requested_amount')
    invoiced = _decimal(invoiced_amount, 'invoiced_amount')
    reversed_ = _decimal(reversed_amount, 'reversed_amount')
    if requested <= 0:
        raise ReversalAmountError('红字金额必须为正数，实际 %s' % requested)
    remaining = invoiced - reversed_
    if remaining < 0:
        raise ReversalAmountError(
            '累计已红字 %s 超过累计开票 %s，基础数据异常' % (reversed_, invoiced))
    if requested > remaining:
        raise ReversalAmountError(
            '红字金额 %s 超过可红字余量 %s（累计开票 %s − 累计已红字 %s）' % (
                requested, remaining, invoiced, reversed_))


def plan_return(
    kind: str,
    *,
    counterpart_doc_id: Optional[int] = None,
    requested_qty: Any = None,
    received_qty: Any = None,
    returned_qty: Any = None,
    requested_amount: Any = None,
    invoiced_amount: Any = None,
    reversed_amount: Any = None,
) -> ReturnPlan:
    """生成 pair 内退货 / 折让的双腿计划并做数量 / 金额守卫。

    kind:
      · goods_return      实物退货，买方发起，AR / AP 均为红字（credit_memo）
      · price_adjustment  价格调整 / 折让，卖方发起，AR 红字 + AP 借项
    """
    if kind not in _RETURN_LEGS:
        raise InternalTradePolicyError(
            '非法退货类型 %r，允许值: %s' % (
                kind, ', '.join(sorted(_RETURN_LEGS))))
    initiator, legs = _RETURN_LEGS[kind]

    if kind == 'goods_return' and requested_qty is not None:
        assert_return_quantity(requested_qty, received_qty, returned_qty)
    if kind == 'price_adjustment' and requested_amount is not None:
        assert_reversal_amount(
            requested_amount, invoiced_amount, reversed_amount)

    if counterpart_doc_id is None:
        return ReturnPlan(
            kind=kind, initiator=initiator, legs=legs,
            status='exception', reason='counterpart_not_found')
    return ReturnPlan(kind=kind, initiator=initiator, legs=legs)
