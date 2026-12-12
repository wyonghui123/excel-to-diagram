# -*- coding: utf-8 -*-
"""分期计划生成（ScheduleGenerator）—— CI 账单计划 / VI 期次的唯一分摊实现。

依据: docs/specs/plan-domain-capability-consolidation-2026-11-29.md
      CAP-02 / §12.3

口径（与 CI `_allocate_amounts` / VI `_allocate_schedule_amounts` 逐位一致，
由 golden 锁定）：
  · 前 N-1 期 = R(total × ratio / 100)，末期吸收尾差（保证 Σ == total × sign）；
  · `skip_non_positive=True` 时非正期次金额与比例顺延并入下一期，末期为兜底；
  · 全部期次非正 → 单期兜底（ratio=100、amount=0）；
  · `sign=-1` 供红字 / 镜像期次复用（配合 `skip_non_positive=False`，否则负额会被误合并）。

[裁决 2026-11-29] 规范原文要求「分摊必须复用 allocation_service.plan（最大余数法）」，
  但存量 CI / VI 的「末期吸收尾差」与最大余数法在尾部舍入边界上结果不同
  （例：JPY 113001 按 40/30/30 → 存量 45200/33900/33901，最大余数法 45201/33900/33900，
  已被 `test_customer_invoice_amount_schedule_all.py` 锁定）。本模块以“金额零变更”为
  最高约束，保留存量算法并把两处复制收敛到唯一实现；差异已记入规范 §12.3 裁决 3。
"""
from decimal import Decimal
from typing import Any, Dict, List

from meta.core.bo_error import BoDomainError
from meta.core.guard_support import as_decimal_or_raise
from meta.core.rounding import (
    DEFAULT_AMOUNT_DECIMALS,
    MAX_AMOUNT_DECIMALS,
    is_valid_rounding_mode,
    normalize_decimals,
    round_amount,
)

_ZERO = Decimal('0')
_HUNDRED = Decimal('100')


class ScheduleError(BoDomainError, ValueError):
    """分期计划入参非法。"""

    def __init__(self, message: str, *, rule: str = 'SCHEDULE_INVALID',
                 details: Dict[str, Any] = None,
                 code: str = None, field_name: str = None):
        super().__init__(message, code=code, rule=rule,
                         field_name=field_name, details=details)


def _decimal(value: Any, field: str = '') -> Decimal:
    if value is None or value == '':
        return _ZERO
    return as_decimal_or_raise(
        value, error_cls=ScheduleError, message='无法解析为数值: %r' % (value,),
        rule='SCHEDULE_NOT_NUMERIC', details={'field': field})


def _checked_decimals(value: Any) -> int:
    if value in (None, ''):
        return DEFAULT_AMOUNT_DECIMALS
    decimals = as_decimal_or_raise(
        value, error_cls=ScheduleError,
        message='精度入参非法: %r' % (value,),
        rule='SCHEDULE_DECIMALS_INVALID')
    if not decimals.is_finite():
        raise ScheduleError(
            '精度入参非法: %r' % (value,), rule='SCHEDULE_DECIMALS_INVALID')
    number = int(decimals)
    if number < 0 or number > MAX_AMOUNT_DECIMALS:
        raise ScheduleError(
            '精度越界（0~%d）: %r' % (MAX_AMOUNT_DECIMALS, value),
            rule='SCHEDULE_DECIMALS_INVALID')
    return normalize_decimals(number)


def _checked_rounding(value: Any) -> str:
    if not is_valid_rounding_mode(value):
        raise ScheduleError(
            '舍入方式非法: %r' % (value,), rule='SCHEDULE_ROUNDING_INVALID')
    return str(value).strip().lower()


def plan_periods(total: Any, ratios: List[Any], *,
                 decimals: Any = DEFAULT_AMOUNT_DECIMALS,
                 rounding: Any = 'round', skip_non_positive: bool = True,
                 sign: Any = 1) -> List[Dict[str, Any]]:
    """按比例生成分期金额。

    Args:
        total: 待分摊总额
        ratios: 各期比例（百分比，按调用方顺序；通常合计 100）
        decimals: 精度（币种 decimal_places）
        rounding: 舍入方向（none/round/ceil/floor）
        skip_non_positive: True = 非正期次顺延并入下一期（CI/VI 常规期次）；
            False = 保留全部期次（红字 / 镜像）
        sign: 1 / -1，目标合计 = total × sign

    Returns:
        [{'seq', 'index', 'ratio', 'amount'}] —— seq 从 1 起；
        index = 合并后保留期次在原 ratios 中的下标（供调用方回挂到期日 /
        付款条款行）；ratio = 合并后比例（顺延期次的比例已累加）。
    """
    decimals_value = _checked_decimals(decimals)
    rounding_value = _checked_rounding(rounding)
    target = _decimal(total, 'total') * _decimal(sign, 'sign')

    ratio_values = [_decimal(item, 'ratios[%d]' % index)
                    for index, item in enumerate(ratios or [])]
    if not ratio_values:
        raise ScheduleError('分期比例不能为空', rule='SCHEDULE_RATIOS_EMPTY')

    raw = []
    allocated = _ZERO
    last = len(ratio_values) - 1
    for index, ratio in enumerate(ratio_values):
        if index < last:
            amount = round_amount(
                target * ratio / _HUNDRED, decimals_value, rounding_value)
            allocated += amount
        else:
            amount = round_amount(
                target - allocated, decimals_value, rounding_value)
        raw.append({'index': index, 'ratio': ratio, 'amount': amount})

    if not skip_non_positive:
        return [
            {'seq': position + 1, 'index': item['index'],
             'ratio': item['ratio'], 'amount': item['amount']}
            for position, item in enumerate(raw)
        ]

    merged = []
    carry = _ZERO
    carry_ratio = _ZERO
    for item in raw:
        amount = item['amount'] + carry
        ratio = item['ratio'] + carry_ratio
        carry = _ZERO
        carry_ratio = _ZERO
        if amount <= 0:
            carry = amount
            carry_ratio = ratio
            continue
        merged.append({'index': item['index'], 'ratio': ratio, 'amount': amount})
    if carry != 0 and merged:
        merged[-1]['amount'] += carry
        merged[-1]['ratio'] += carry_ratio
    if not merged:
        merged = [{'index': raw[-1]['index'], 'ratio': _HUNDRED,
                   'amount': _ZERO}]

    return [
        {'seq': position + 1, 'index': item['index'],
         'ratio': item['ratio'], 'amount': item['amount']}
        for position, item in enumerate(merged)
    ]