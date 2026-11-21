# -*- coding: utf-8 -*-
"""供应商寻源 BO Action：组合创建询价单。

依据: docs/specs/spec-supplier-sourcing-p0-impl-2026-11-21/spec.md §17.3.1

口径:
  · 头对象保持只读档位，创建统一经 `supplier_negotiation.create` action；
  · action 只做参数透传与回执封装，业务校验在服务层（单一事实）；
  · 组合创建（头 + 行 + 供应商）由服务在单事务内完成。
"""
from __future__ import annotations

from typing import Any, Dict

from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    create_from_requisition,
    create_negotiation,
)


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _user_id(params: Dict[str, Any], context: Dict[str, Any]) -> Any:
    for source in (context, params):
        for key in ('user_id', 'created_by'):
            value = source.get(key)
            if value not in (None, ''):
                return value
    return None


def supplier_negotiation_create_handler(params: Dict[str, Any],
                                        context: Dict[str, Any]) -> Dict[str, Any]:
    """BO Action 入口：创建询价单（头 + 行 + 受邀供应商）。"""
    payload = params if isinstance(params, dict) else {}
    try:
        data = create_negotiation(
            _get_ds(), payload,
            user_id=_user_id(payload, context or {}))
    except SupplierSourcingError as exc:
        return {
            'success': False,
            'data': None,
            'message': exc.message,
            'code': exc.code,
            'hint': exc.hint,
        }
    return {
        'success': True,
        'data': data,
        'message': '询价单已创建',
        'code': 'CREATED',
    }


def supplier_negotiation_create_from_requisition_handler(
        params: Dict[str, Any],
        context: Dict[str, Any]) -> Dict[str, Any]:
    """BO Action 入口：请购转寻源（选定行 → 创建询价单）。"""
    payload = params if isinstance(params, dict) else {}
    try:
        data = create_from_requisition(
            _get_ds(), payload,
            user_id=_user_id(payload, context or {}))
    except SupplierSourcingError as exc:
        return {
            'success': False,
            'data': None,
            'message': exc.message,
            'code': exc.code,
            'hint': exc.hint,
        }
    return {
        'success': True,
        'data': data,
        'message': '请购已转寻源',
        'code': 'CREATED',
    }
