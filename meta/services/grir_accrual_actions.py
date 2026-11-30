# -*- coding: utf-8 -*-
"""GR/IR 期间暂估 BO Action（spec-supplier-uninvoiced-ledger-2026-11-29 §13.8）。

声明于 `meta/schemas/grir_accrual_run.yaml` 的 `action_runtime:` 块，共 3 个：

  · `grir_accrual_run.generate` —— 按期间 + 组织 + 币种冻结快照（draft）
  · `grir_accrual_run.post`     —— draft → posted（分录随动作返回，不落表）
  · `grir_accrual_run.reverse`  —— posted → reversed（新建次期负数批次）
"""

import logging
from typing import Any, Dict

from meta.core.action_kernel import inject_user_context
from meta.services.grir_accrual_service import (
    GrirAccrualError,
    GrirAccrualService,
)

logger = logging.getLogger(__name__)


def _blank(value: Any) -> bool:
    return value is None or value == ''


def _run_id(params: Dict[str, Any]) -> Any:
    return (params.get('run_id') or params.get('grir_accrual_run_id')
            or params.get('id'))


def _ok(data: Any, message: str) -> Dict[str, Any]:
    return {'success': True, 'data': data, 'message': message}


def _fail(message: str, code: str) -> Dict[str, Any]:
    return {'success': False, 'data': None, 'message': message, 'code': code}


def _run(service_call, success_message):
    try:
        result = service_call()
    except GrirAccrualError as error:
        return _fail(error.message, error.rule or 'GRIR_FAILED')
    return _ok(result, success_message(result))


def generate_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`grir_accrual_run.generate`（同期间唯一）。"""
    inject_user_context()
    service = GrirAccrualService()
    return _run(
        lambda: service.generate(params or {}),
        lambda result: '暂估批次 %s 已生成（%s 行）' % (
            result.get('run_no'), result.get('line_count')))


def post_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`grir_accrual_run.post`（重复过账返回同一快照）。"""
    inject_user_context()
    params = params or {}
    run_id = _run_id(params)
    if _blank(run_id):
        return _fail('缺少 run_id', 'INVALID_ARGUMENT')
    service = GrirAccrualService()
    return _run(
        lambda: service.post(run_id),
        lambda result: '暂估批次 %s 已过账（%s 条分录）' % (
            result.get('run_no'), result.get('entry_count')))


def reverse_handler(params: Dict[str, Any], context=None) -> Dict[str, Any]:
    """BO Action：`grir_accrual_run.reverse`（红冲并生成次期批次）。"""
    inject_user_context()
    params = params or {}
    run_id = _run_id(params)
    if _blank(run_id):
        return _fail('缺少 run_id', 'INVALID_ARGUMENT')
    reason = params.get('reason') or params.get('remark') or ''
    service = GrirAccrualService()
    return _run(
        lambda: service.reverse(run_id, reason=reason),
        lambda result: '暂估批次 %s 已红冲' % result.get('run_no'))