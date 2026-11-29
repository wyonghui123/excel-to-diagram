# -*- coding: utf-8 -*-
"""[MODULE] 开票就绪判定原语（CAP-14 / U-D4）

[DESCRIPTION] 把「该锚点现在能不能开票」收敛为一处纯计算：
输入若干检查项 → 输出「可开票 + 不满足原因列表」。
查询、事务、错误码到异常的映射留在各服务编排层（销售发票 / 采购发票），
本模块不访问数据库、不抛领域异常，便于单测与只读预演（billing due list）。

[USAGE]
    from meta.core.billing_readiness import (
        evaluate, first, quantity_check, state_check)

    reason = first(evaluate([
        state_check('INVOICE_PLAN_STATE_INVALID', msg, status, BILLABLE),
        quantity_check('INVOICE_QTY_EXCEEDED', msg, requested, available,
                       tolerance=EPSILON, field='qty'),
    ]))
    if reason:
        raise SomeError(reason['message'], field_name=reason['field'],
                        rule=reason['code'])
"""

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, Optional


def _decimal(value: Any) -> Decimal:
    """宽容数值化：None/空串视为 0，字符串/浮点/Decimal 统一成 Decimal。"""
    if value is None or value == '':
        return Decimal('0')
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal('0')


def check(code: str, satisfied: Any, message: str = '',
          field: str = '') -> Dict[str, Any]:
    """构造单条检查项；satisfied 为假时 message 即不满足原因。"""
    return {'code': code, 'satisfied': bool(satisfied),
            'message': message, 'field': field}


def state_check(code: str, message: str, actual: Any, allowed: Iterable,
                field: str = '') -> Dict[str, Any]:
    """状态闸门：actual ∈ allowed。"""
    return check(code, actual in (allowed or ()), message, field)


def positive_check(code: str, message: str, value: Any,
                   field: str = 'qty') -> Dict[str, Any]:
    """大于 0 闸门（开票数量/金额前置）。"""
    return check(code, _decimal(value) > 0, message, field)


def quantity_check(code: str, message: str, requested: Any, available: Any,
                   *, tolerance: Any = 0,
                   field: str = 'qty') -> Dict[str, Any]:
    """余量闸门：requested <= available + tolerance（数量与金额通用）。"""
    within = _decimal(requested) <= _decimal(available) + _decimal(tolerance)
    return check(code, within, message, field)


def evaluate(checks: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """按顺序评估检查项，返回 {'billable': bool, 'reasons': [...]}。"""
    reasons = []
    for item in checks or ():
        if not item.get('satisfied'):
            reasons.append({'code': item.get('code', ''),
                            'message': item.get('message', ''),
                            'field': item.get('field', '')})
    return {'billable': not reasons, 'reasons': reasons}


def first(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """取第一条不满足原因（保持检查顺序，供编排层映射成领域异常）。"""
    reasons = (result or {}).get('reasons') or []
    return reasons[0] if reasons else None