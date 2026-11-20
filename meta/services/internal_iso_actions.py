# -*- coding: utf-8 -*-
"""内部购销 BO Action：内部 PO → 内部 SO（`purchase_order.create_internal_so`）。

依据: docs/specs/spec-intercompany-iso-p2-2026-11-20/tasks.md T-2-1
定位: Action 只做参数校验与回执封装，业务规则全部在
      `internal_iso_pairing_service.InternalIsoPairingService`。
"""

from __future__ import annotations

from typing import Any, Dict

from meta.services.internal_iso_pairing_service import (
    InternalIsoPairingError,
    InternalIsoPairingService,
)


def _set_user_context() -> None:
    """把当前请求用户塞进 BO 框架上下文（审计 / 权限拦截器依赖）。"""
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
    except Exception:  # noqa: BLE001 - 无请求上下文（任务链路）时跳过审计用户
        pass


def create_internal_so_handler(
        params: Dict[str, Any], context: Any = None) -> Dict[str, Any]:
    """BO Action 入口：从内部采购订单派发内部销售订单。"""
    _set_user_context()

    purchase_order_id = (params.get('purchase_order_id')
                         or params.get('po_id')
                         or params.get('id'))
    if purchase_order_id in (None, ''):
        return {'success': False, 'data': None,
                'message': '缺少 purchase_order_id', 'code': 'INVALID_ARGUMENT'}

    try:
        result = InternalIsoPairingService().create_internal_so(
            int(purchase_order_id))
    except InternalIsoPairingError as e:
        return {'success': False, 'data': None,
                'message': e.message, 'code': e.code}

    message = ('已派发内部销售订单 %s' % result.get('order_no')
               if result.get('created')
               else '内部销售订单已存在：%s' % result.get('order_no'))
    return {'success': True, 'data': result, 'message': message}
