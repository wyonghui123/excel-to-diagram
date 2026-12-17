# -*- coding: utf-8 -*-
"""零售离线 POS 策略 —— 唯一校验入口（G-03 / R-18 / T4 / D-R102）。

口径:
  · 白名单矩阵唯一真源 = 控制参数 ``retail.offline_action_matrix``（只有白名单维度，
    无任何黑名单键；未列入即拒）；
  · 默认值唯一真源 = 迁移种子 ``control_parameter_defs.default_value``：本模块
    **不内置**第二份默认矩阵 / 默认阈值；参数缺失或 JSON 非法 → fail-closed
    （矩阵按空集全拒，阈值 / 时长按 0）；
  · 能力名与载荷事实的映射固定在本模块（唯一一份，不入配置）；
  · 审计经 ``retail_audit.log_retail_event``（不直插 audit_logs），失败不影响业务；
  · 错误码只新增 ``OFFLINE_ACTION_FORBIDDEN``（HTTP 400）。
"""
from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.coercion import as_bool, as_float, as_int
from meta.core.parameter_reader import read_parameter
from meta.services.retail_audit import log_retail_event
from meta.services.retail_common import RetailError

logger = logging.getLogger(__name__)

#: 关键控制参数 code（唯一真源 = 迁移种子 / 控制参数表）
MATRIX_PARAM = 'retail.offline_action_matrix'
THRESHOLD_PARAM = 'retail.offline_price_diff_threshold'
MAX_HOURS_PARAM = 'retail.offline_max_hours'
ALLOW_RETURN_PARAM = 'retail.allow_offline_return'

#: 白名单维度（固定三键，缺键 / 非 list → 该维度空集）
MATRIX_DIMS = ('actions', 'tx_tenders', 'refund_tenders')

#: 能力码（与载荷事实的映射固定在本模块）
ACTION_TX_SUBMIT = 'tx_submit'
ACTION_PRICE_OVERRIDE = 'price_override'
ACTION_MANUAL_DISCOUNT = 'manual_discount'
ACTION_RETURN_ORIGINAL = 'return_original'
ACTION_RETURN_CROSS_STORE = 'return_cross_store'
ACTION_RETURN_NO_RECEIPT = 'return_no_receipt'
ACTION_RETURN_PRICE_ADJUST = 'return_price_adjust'
ACTION_RETURN_TENDER_OVERRIDE = 'return_tender_override'

#: 离线改价来源（与 retail_transaction_service.MANUAL_PRICE_SOURCE 同值）
MANUAL_PRICE_SOURCE = 'manual'
#: 离线价保退货类型
RETURN_TYPE_PRICE_ADJUST = 'price_adjust'
#: 非原路退款模式
REFUND_MODE_OVERRIDE = 'override'

OFFLINE_FORBIDDEN_CODE = 'OFFLINE_ACTION_FORBIDDEN'


def _warn(message: str, *args: Any) -> None:
    logger.warning('[retail_offline_policy] ' + message, *args)


def _empty_matrix() -> Dict[str, List[str]]:
    return {dim: [] for dim in MATRIX_DIMS}


def _normalize_matrix(raw: Any) -> Dict[str, List[str]]:
    """矩阵归一：缺键 / 非 list → 该维度空集；非字符串元素丢弃（fail-closed）。"""
    matrix = _empty_matrix()
    if not isinstance(raw, dict):
        return matrix
    for dim in MATRIX_DIMS:
        value = raw.get(dim)
        if not isinstance(value, list):
            continue
        matrix[dim] = [str(entry).strip() for entry in value
                       if isinstance(entry, str) and str(entry).strip()]
    return matrix


def load_matrix(ds) -> Dict[str, List[str]]:
    """读取离线动作白名单矩阵（唯一真源 = 控制参数）；缺失 / 非法 → 空矩阵全拒。"""
    raw = read_parameter(ds, MATRIX_PARAM)
    if raw is None:
        _warn('控制参数 %s 缺失，按空矩阵 fail-closed（全部拒绝）', MATRIX_PARAM)
        return _empty_matrix()
    if isinstance(raw, dict):
        return _normalize_matrix(raw)
    try:
        parsed = json.loads(str(raw))
    except (TypeError, ValueError) as error:
        _warn('控制参数 %s JSON 非法（%s），按空矩阵 fail-closed（全部拒绝）',
              MATRIX_PARAM, error)
        return _empty_matrix()
    if not isinstance(parsed, dict):
        _warn('控制参数 %s 非 JSON 对象，按空矩阵 fail-closed（全部拒绝）',
              MATRIX_PARAM)
        return _empty_matrix()
    return _normalize_matrix(parsed)


def max_hours(ds) -> float:
    """离线补传最大小时数；缺失 / 非法 → 0（任何非零时长视为超窗）。"""
    raw = read_parameter(ds, MAX_HOURS_PARAM)
    if raw is None:
        _warn('控制参数 %s 缺失，按 0 fail-closed', MAX_HOURS_PARAM)
        return 0.0
    try:
        value = float(raw)
    except (TypeError, ValueError):
        _warn('控制参数 %s 非法（%r），按 0 fail-closed', MAX_HOURS_PARAM, raw)
        return 0.0
    if value < 0:
        _warn('控制参数 %s 为负（%s），按 0 fail-closed', MAX_HOURS_PARAM, raw)
        return 0.0
    return value


def price_diff_threshold(ds) -> Decimal:
    """离线价差记录阈值；缺失 / 非法 → 0（任何非零差异留痕）。"""
    raw = read_parameter(ds, THRESHOLD_PARAM)
    if raw is None:
        _warn('控制参数 %s 缺失，按 0 fail-closed', THRESHOLD_PARAM)
        return Decimal('0')
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        _warn('控制参数 %s 非法（%r），按 0 fail-closed', THRESHOLD_PARAM, raw)
        return Decimal('0')
    if not value.is_finite() or value < 0:
        _warn('控制参数 %s 非法（%r），按 0 fail-closed', THRESHOLD_PARAM, raw)
        return Decimal('0')
    return value


def allow_offline_return(ds) -> bool:
    """离线退货总开关（与退货模块同源参数，不新增参数）。"""
    raw = read_parameter(ds, ALLOW_RETURN_PARAM, False)
    return bool(as_bool(raw))


def policy_view(ds, store_id: Any = None) -> Dict[str, Any]:
    """策略下发视图（``GET /stores/<id>``）；客户端据此启停离线入口。"""
    matrix = load_matrix(ds)
    return {
        'allow_offline_return': allow_offline_return(ds),
        'action_matrix': matrix,
        'price_diff_threshold': float(price_diff_threshold(ds)),
        'offline_max_hours': float(max_hours(ds)),
    }


def _audit_forbidden(ds, *, object_type: str, object_id: Any, action: str,
                     store_id: Any, reason: str,
                     actor: Optional[str] = None,
                     extra: Optional[Dict[str, Any]] = None) -> None:
    after: Dict[str, Any] = {
        'action': action,
        'is_offline': True,
        'reason': reason,
    }
    if extra:
        after.update(extra)
    log_retail_event(
        ds, object_type=object_type, object_id=object_id,
        action='offline_action_forbidden', actor=actor,
        device_id=(extra or {}).get('device_id'),
        register_id=(extra or {}).get('register_id'),
        store_id=store_id, after=after, reason_code=OFFLINE_FORBIDDEN_CODE)


def _deny(ds, *, object_type: str, object_id: Any, action: str,
          store_id: Any, message: str, details: Dict[str, Any],
          actor: Optional[str] = None,
          extra: Optional[Dict[str, Any]] = None) -> None:
    _audit_forbidden(ds, object_type=object_type, object_id=object_id,
                     action=action, store_id=store_id, reason=message,
                     actor=actor, extra=extra)
    raise RetailError(OFFLINE_FORBIDDEN_CODE, message, details)


def assert_capability(ds, action: str, *, matrix: Optional[Dict[str, List[str]]] = None,
                      object_type: str = 'retail_transaction',
                      object_id: Any = None, store_id: Any = None,
                      actor: Optional[str] = None,
                      extra: Optional[Dict[str, Any]] = None) -> None:
    """白名单能力校验：``action`` 未列入 ``matrix['actions']`` 即拒。"""
    matrix = matrix if matrix is not None else load_matrix(ds)
    if action in matrix.get('actions', ()):
        return
    _deny(ds, object_type=object_type, object_id=object_id, action=action,
          store_id=store_id, message='离线动作 %s 未列入白名单' % action,
          details={'action': action}, actor=actor, extra=extra)


def _actor_from_payload(payload: Dict[str, Any]) -> Optional[str]:
    raw = (payload.get('operated_by_employee_id')
           or payload.get('created_by') or payload.get('actor'))
    return str(raw) if raw not in (None, '') else None


def _assert_lines_and_discounts(ds, payload: Dict[str, Any], matrix: Dict[str, List[str]],
                                store_id: Any, actor: Optional[str],
                                scope_extra: Dict[str, Any]) -> None:
    for line in payload.get('lines') or ():
        if not isinstance(line, dict):
            continue
        if str(line.get('price_source') or '').strip() == MANUAL_PRICE_SOURCE:
            assert_capability(
                ds, ACTION_PRICE_OVERRIDE, matrix=matrix,
                store_id=store_id, actor=actor, extra=scope_extra)
            break
    for discount in payload.get('discounts') or ():
        if not isinstance(discount, dict):
            continue
        if str(discount.get('source') or '').strip() == 'manual':
            assert_capability(
                ds, ACTION_MANUAL_DISCOUNT, matrix=matrix,
                store_id=store_id, actor=actor, extra=scope_extra)
            break


def assert_transaction(ds, payload: Dict[str, Any], *, store_id: Any,
                       actor: Optional[str] = None) -> None:
    """离线交易提交校验（仅 ``is_offline=true`` 调用）。"""
    payload = dict(payload or {})
    if not str(payload.get('occurred_at') or '').strip():
        raise RetailError(
            'RETAIL_TXN_REQUIRED_FIELD', '离线交易必须给出 occurred_at',
            {'field_name': 'occurred_at'})

    actor = actor or _actor_from_payload(payload)
    object_id = (payload.get('local_seq') or payload.get('receipt_no')
                 or store_id)
    scope_extra = {
        'device_id': payload.get('device_id'),
        'register_id': payload.get('register_id'),
    }
    matrix = load_matrix(ds)
    assert_capability(
        ds, ACTION_TX_SUBMIT, matrix=matrix, store_id=store_id,
        object_id=object_id, actor=actor, extra=scope_extra)
    _assert_lines_and_discounts(ds, payload, matrix, store_id, actor,
                                scope_extra)

    allowed_tenders = set(matrix.get('tx_tenders', ()))
    for payment in payload.get('payments') or ():
        if not isinstance(payment, dict):
            continue
        tender_type = str(payment.get('tender_type') or '').strip()
        if not tender_type or tender_type in allowed_tenders:
            continue
        _deny(ds, object_type='retail_transaction', object_id=object_id,
              action='tender', store_id=store_id,
              message='离线收款渠道 %s 未列入白名单' % tender_type,
              details={'action': 'tender', 'tender_type': tender_type},
              actor=actor, extra=scope_extra)


def assert_return(ds, payload: Dict[str, Any], *, store_id: Any,
                  original_transaction: Optional[Dict[str, Any]] = None,
                  actor: Optional[str] = None) -> None:
    """离线退货校验（仅 ``is_offline=true`` 调用）；顺序固定、白名单外硬拒。"""
    payload = dict(payload or {})
    actor = actor or _actor_from_payload(payload)
    object_id = (payload.get('original_transaction_id')
                 or payload.get('local_seq') or store_id)
    scope_extra = {'device_id': payload.get('device_id')}
    matrix = load_matrix(ds)

    assert_capability(
        ds, ACTION_RETURN_ORIGINAL, matrix=matrix,
        object_type='retail_return', object_id=object_id,
        store_id=store_id, actor=actor, extra=scope_extra)

    original_id = as_int(payload.get('original_transaction_id'))
    if not original_id:
        assert_capability(
            ds, ACTION_RETURN_NO_RECEIPT, matrix=matrix,
            object_type='retail_return', object_id=object_id,
            store_id=store_id, actor=actor, extra=scope_extra)
    elif original_transaction is not None:
        original_store_id = as_int(original_transaction.get('store_id'))
        if original_store_id and original_store_id != as_int(store_id):
            assert_capability(
                ds, ACTION_RETURN_CROSS_STORE, matrix=matrix,
                object_type='retail_return', object_id=object_id,
                store_id=store_id, actor=actor, extra=scope_extra)

    return_type = str(payload.get('return_type') or '').strip()
    if return_type == RETURN_TYPE_PRICE_ADJUST:
        assert_capability(
            ds, ACTION_RETURN_PRICE_ADJUST, matrix=matrix,
            object_type='retail_return', object_id=object_id,
            store_id=store_id, actor=actor, extra=scope_extra)

    mode = str(payload.get('refund_tender_mode') or '').strip()
    if mode == REFUND_MODE_OVERRIDE:
        assert_capability(
            ds, ACTION_RETURN_TENDER_OVERRIDE, matrix=matrix,
            object_type='retail_return', object_id=object_id,
            store_id=store_id, actor=actor, extra=scope_extra)
        allowed_tenders = set(matrix.get('refund_tenders', ()))
        for payment in payload.get('payments') or ():
            if not isinstance(payment, dict):
                continue
            tender_type = str(payment.get('tender_type') or '').strip()
            if not tender_type or tender_type in allowed_tenders:
                continue
            _deny(ds, object_type='retail_return', object_id=object_id,
                  action='refund_tender', store_id=store_id,
                  message='离线非原路退款渠道 %s 未列入白名单' % tender_type,
                  details={'action': 'refund_tender',
                           'tender_type': tender_type},
                  actor=actor, extra=scope_extra)


class RetailOfflinePolicy:
    """策略门面（全部委托模块级唯一实现）。"""

    load_matrix = staticmethod(load_matrix)
    max_hours = staticmethod(max_hours)
    price_diff_threshold = staticmethod(price_diff_threshold)
    allow_offline_return = staticmethod(allow_offline_return)
    policy_view = staticmethod(policy_view)
    assert_capability = staticmethod(assert_capability)
    assert_transaction = staticmethod(assert_transaction)
    assert_return = staticmethod(assert_return)


__all__ = (
    'MATRIX_PARAM', 'THRESHOLD_PARAM', 'MAX_HOURS_PARAM', 'ALLOW_RETURN_PARAM',
    'OFFLINE_FORBIDDEN_CODE', 'load_matrix', 'max_hours',
    'price_diff_threshold', 'allow_offline_return', 'policy_view',
    'assert_capability', 'assert_transaction', 'assert_return',
    'RetailOfflinePolicy',
)
