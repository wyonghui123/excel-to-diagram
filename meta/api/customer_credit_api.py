# -*- coding: utf-8 -*-
"""[CUSTOMER_CREDIT P0] 客户信用敞口查询 / 试算 / 覆盖率 API。

依据: docs/specs/spec-customer-credit-realtime-exposure-2026-12-18.md §7 / §12.4

路由:
  · GET  /api/v1/customer_credit_exposure       敞口查询（只读计算，不落日志）
  · GET  /api/v1/customer_credit_coverage       覆盖率与告警报表（只读）
  · GET  /api/v1/customer_credit_diagnostics    参数与档案解析诊断（只读）
  · POST /api/v1/customer_credit_checks:simulate 检查试算（仅追加 simulate 检查日志）
权限: 统一绑定 customer_credit_exposure:read（禁止复用不相关写权限）。
"""
from __future__ import annotations

from typing import Any, Dict

from flask import Blueprint, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.core.data_source_access import get_data_source
from meta.services.auth_middleware import get_current_user, login_required
from meta.services.customer_credit.check_service import CustomerCreditCheckService
from meta.services.customer_credit.common import (
    CustomerCreditError,
    jsonable,
)
from meta.services.customer_credit.exposure_service import (
    CustomerCreditExposureService,
)
from meta.services.customer_credit.settings import build_diagnostics

customer_credit_bp = Blueprint('customer_credit', __name__)

CREDIT_READ_PERMISSION = 'customer_credit_exposure:read'


def _json_error(exc: CustomerCreditError):
    return error_response(exc.message, error_code=exc.code,
                          status=exc.http_status or 400, details=exc.data)


def _actor_id() -> Any:
    try:
        user = get_current_user() or {}
    except Exception:  # noqa: BLE001
        return None
    return user.get('user_id') or user.get('id')


@customer_credit_bp.route('/api/v1/customer_credit_exposure', methods=['GET'])
@login_required
@require_permission(CREDIT_READ_PERMISSION)
def get_customer_credit_exposure():
    customer_account_id = request.args.get('customer_account_id', type=int)
    if customer_account_id in (None, ''):
        return error_response('customer_account_id 必填', error_code='invalid_argument',
                              status=400)
    sales_org_id = request.args.get('sales_org_id', type=int)
    as_of_date = request.args.get('as_of_date') or None
    include_details = str(request.args.get('include') or '').lower() in (
        'details', 'full', '1', 'true')
    service = CustomerCreditExposureService(get_data_source())
    try:
        result = service.compute_exposure(
            customer_account_id, sales_org_id, as_of_date)
    except CustomerCreditError as exc:
        return _json_error(exc)
    profile = result.get('profile') or {}
    payload: Dict[str, Any] = {
        'customer_account_id': result['customer_account_id'],
        'sales_org_id': result['sales_org_id'],
        'as_of_date': result['as_of_date'],
        'profile': {
            'profile_id': result.get('profile_id'),
            'scope': result.get('profile_scope'),
            'credit_status': profile.get('credit_status'),
            'credit_currency_id': result.get('credit_currency_id'),
            'credit_limit': profile.get('credit_limit'),
            'tolerance_pct': profile.get('tolerance_pct'),
            'effective_limit_base': jsonable(result.get('effective_limit_base')),
            'control_strength': profile.get('control_strength'),
        },
        'order_exposure_base': jsonable(result['order_exposure_base']),
        'invoice_exposure_base': jsonable(result['invoice_exposure_base']),
        'manual_exposure_base': 0.0,
        'total_exposure_base': jsonable(result['total_exposure_base']),
        'available_credit_base': jsonable(result.get('available_credit_base')),
        'overdue': {
            'max_overdue_days': result['overdue']['max_overdue_days'],
            'overdue_amount_base': jsonable(result['overdue']['overdue_amount_base']),
            'overdue_ratio': jsonable(result['overdue']['overdue_ratio']),
        },
        'warnings': jsonable(result.get('warnings') or []),
    }
    if include_details:
        payload['orders'] = jsonable(result.get('orders') or [])
        payload['invoices'] = jsonable(result.get('invoices') or [])
        payload['used_rates'] = jsonable(result.get('rate_snapshots') or [])
        payload['missing_rates'] = jsonable(result.get('missing_rates') or [])
    return ok(payload)


@customer_credit_bp.route('/api/v1/customer_credit_diagnostics', methods=['GET'])
@login_required
@require_permission(CREDIT_READ_PERMISSION)
def get_customer_credit_diagnostics():
    customer_account_id = request.args.get('customer_account_id', type=int)
    sales_org_id = request.args.get('sales_org_id', type=int)
    payload = build_diagnostics(
        get_data_source(), customer_account_id, sales_org_id)
    return ok(jsonable(payload))


@customer_credit_bp.route('/api/v1/customer_credit_coverage', methods=['GET'])
@login_required
@require_permission(CREDIT_READ_PERMISSION)
def get_customer_credit_coverage():
    customer_account_id = request.args.get('customer_account_id', type=int)
    sales_org_id = request.args.get('sales_org_id', type=int)
    as_of_date = request.args.get('as_of_date') or None
    service = CustomerCreditExposureService(get_data_source())
    try:
        report = service.coverage_report(customer_account_id, sales_org_id,
                                         as_of_date)
    except CustomerCreditError as exc:
        return _json_error(exc)
    return ok(jsonable(report))


@customer_credit_bp.route('/api/v1/customer_credit_checks:simulate',
                          methods=['POST'])
@login_required
@require_permission(CREDIT_READ_PERMISSION)
def simulate_customer_credit_check():
    body = request.get_json(silent=True) or {}
    source_doc_type = body.get('source_doc_type')
    source_doc_id = body.get('source_doc_id')
    action = body.get('action')
    if not source_doc_type or source_doc_id in (None, '') or not action:
        return error_response(
            'source_doc_type / source_doc_id / action 必填',
            error_code='invalid_argument', status=400)
    service = CustomerCreditCheckService(get_data_source())
    try:
        result = service.simulate(
            source_doc_type, source_doc_id, action,
            operator_id=_actor_id(), as_of_date=body.get('as_of_date'))
    except CustomerCreditError as exc:
        return _json_error(exc)
    payload = {
        'skipped': bool(result.get('skipped')),
        'check_log_id': result.get('check_log_id'),
        'check_no': result.get('check_no'),
        'source_doc_type': result.get('source_doc_type', source_doc_type),
        'source_doc_id': result.get('source_doc_id', source_doc_id),
        'customer_account_id': result.get('customer_account_id'),
        'sales_org_id': result.get('sales_org_id'),
        'profile_id': result.get('profile_id'),
        'scope': result.get('profile_scope'),
        'as_of_date': result.get('as_of_date'),
        'decision': result.get('decision'),
        'reason_code': result.get('reason_code'),
        'enforcement_mode': result.get('enforcement_mode'),
        'action_allowed': bool(result.get('action_allowed')),
        'release_required': bool(result.get('release_required')),
        'release_request_id': result.get('release_request_id'),
        'effective_limit_base': jsonable(result.get('effective_limit_base')),
        'current_exposure_base': jsonable(result.get('current_exposure_base')),
        'projected_exposure_base': jsonable(result.get('projected_exposure_base')),
        'projected_available_credit_base': jsonable(
            result.get('projected_available_credit_base')),
        'doc_amount_base': jsonable(result.get('doc_amount_base')),
        'rule_results': jsonable(result.get('rule_results') or []),
        'explain': (result.get('exposure_detail') or {}).get('warnings', []),
        'exposure_detail': jsonable(result.get('exposure_detail') or {}),
        'error': (jsonable(result.get('error'))
                  if result.get('error') else None),
        'warnings': jsonable(result.get('warnings') or []),
    }
    return ok(payload)


__all__ = ['customer_credit_bp']
