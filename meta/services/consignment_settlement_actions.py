# -*- coding: utf-8 -*-
"""寄售结算 BO Action（spec-supplier-consignment-2026-11-20 §5 / §13 S6）。

声明于 `meta/schemas/consignment_settlement.yaml` 的 `action_runtime:` 块，共 5 个：

  · `consignment_settlement.generate`        —— 按供应商 + 期间建草稿
  · `consignment_settlement.issue`           —— 草稿 → 已发布（冻结合计）
  · `consignment_settlement.reverse`         —— 草稿/已发布 → 已红冲（无匹配边）
  · `consignment_settlement.close`           —— 已发布 → 已关闭
  · `consignment_settlement.confirm_supplier`—— 登记供应商确认时间
"""

import logging
from typing import Any, Dict

from meta.services.consignment_settlement_service import (
    ConsignmentSettlementError,
    ConsignmentSettlementService,
)

logger = logging.getLogger(__name__)


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _settlement_id(params: Dict[str, Any]) -> Any:
    return (params.get('settlement_id') or params.get('consignment_settlement_id')
            or params.get('id'))


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _set_user_context() -> None:
    try:
        from flask import request
        from meta.services.auth_middleware import get_current_user
        from meta.core.bo_framework import bo_framework
        current_user = get_current_user()
        if not current_user:
            return
        bo_framework.set_user_context(
            user_id=current_user.get('user_id'),
            user_name=current_user.get('display_name') or current_user.get(
                'username', 'unknown'),
            ip_address=request.remote_addr,
        )
    except Exception:  # noqa: BLE001 - 无请求上下文（任务链路）时跳过
        pass


def _run(service_call, success_message):
    try:
        result = service_call()
    except ConsignmentSettlementError as error:
        return _fail(error.message, error.rule or 'CONSIGN_FAILED')
    return _ok(result, success_message(result))


def generate_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_settlement.generate`（期间唯一，重复即返回既有）。"""
    _set_user_context()
    service = ConsignmentSettlementService()
    return _run(
        lambda: service.generate(params or {}),
        lambda result: '寄售结算单 %s 已生成' % result.get('settlement_no'))


def issue_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_settlement.issue`（冻结合计并发布）。"""
    _set_user_context()
    params = params or {}
    settlement_id = _settlement_id(params)
    if _blank(settlement_id) and _blank(params.get('settlement_no')):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    service = ConsignmentSettlementService()
    return _run(
        lambda: service.issue(settlement_id=settlement_id,
                              settlement_no=params.get('settlement_no')),
        lambda result: '寄售结算单 %s 已发布' % result.get('settlement_no'))


def reverse_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_settlement.reverse`（无匹配边才允许）。"""
    _set_user_context()
    params = params or {}
    settlement_id = _settlement_id(params)
    if _blank(settlement_id) and _blank(params.get('settlement_no')):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    service = ConsignmentSettlementService()
    return _run(
        lambda: service.reverse(
            settlement_id=settlement_id,
            settlement_no=params.get('settlement_no'),
            reason=params.get('reason') or params.get('remark') or ''),
        lambda result: '寄售结算单 %s 已红冲' % result.get('settlement_no'))


def close_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`consignment_settlement.close`。"""
    _set_user_context()
    params = params or {}
    settlement_id = _settlement_id(params)
    if _blank(settlement_id) and _blank(params.get('settlement_no')):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    service = ConsignmentSettlementService()
    return _run(
        lambda: service.close(settlement_id=settlement_id,
                              settlement_no=params.get('settlement_no')),
        lambda result: '寄售结算单 %s 已关闭' % result.get('settlement_no'))


def confirm_supplier_handler(params: Dict[str, Any],
                             context=None) -> Dict[str, Any]:
    """BO Action：`consignment_settlement.confirm_supplier`。"""
    _set_user_context()
    params = params or {}
    settlement_id = _settlement_id(params)
    if _blank(settlement_id) and _blank(params.get('settlement_no')):
        return _fail('缺少 settlement_id', 'INVALID_ARGUMENT')
    service = ConsignmentSettlementService()
    return _run(
        lambda: service.confirm_supplier(
            settlement_id=settlement_id,
            settlement_no=params.get('settlement_no')),
        lambda result: '寄售结算单 %s 已登记供应商确认'
        % result.get('settlement_no'))
