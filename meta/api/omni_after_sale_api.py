# -*- coding: utf-8 -*-
"""全渠道 O3 通退通换 API（统一售后入口 / 策略预判 / 验货 / 退款 / 平台协同）。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §6.4 / §7.4

路由:
  POST /api/omni/after-sales
  GET  /api/omni/after-sales/<case_id>
  POST /api/omni/after-sales/<case_id>/approve
  POST /api/omni/after-sales/<case_id>/reject
  POST /api/omni/after-sales/<case_id>/inspect
  POST /api/omni/after-sales/<case_id>/request-refund
  POST /api/omni/after-sales/<case_id>/platform-sync
  POST /api/omni/after-sales/<case_id>/platform-sla/check
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from meta.api._response_contract import error_response
from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.core.permission_gate import evaluate_code
from meta.services.auth_middleware import require_permission
from meta.services.channel_common import OmniError, as_int, write_audit
from meta.services.omni_after_sale_service import OmniAfterSaleService

omni_after_sale_bp = Blueprint('omni_after_sale', __name__,
                               url_prefix='/api/omni/after-sales')

_data_source = None
_service = None
_refund_port = None


def init_services(data_source=None, refund_port=None):
    global _data_source, _service, _refund_port
    if data_source is not None:
        _data_source = data_source
        _service = None
    if refund_port is not None:
        _refund_port = refund_port
        _service = None
    if _data_source is None:
        _data_source = get_data_source('sqlite', database=get_meta_db_path())


def _ds():
    if _data_source is None:
        init_services()
    return _data_source


def _svc():
    global _service
    if _service is None:
        _service = OmniAfterSaleService(_ds(), refund_port=_refund_port)
    return _service


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _actor() -> str:
    user = getattr(g, 'current_user', None) or {}
    if isinstance(user, dict):
        return str(user.get('username') or user.get('user_id')
                   or user.get('id') or 'system')
    return 'system'


def _fail(exc):
    if isinstance(exc, OmniError):
        return jsonify(exc.to_dict()), exc.http_status
    code = getattr(exc, 'code', None)
    if code:
        return jsonify({'success': False, 'code': code, 'message': str(exc),
                        'details': getattr(exc, 'details', {}) or {}}), 400
    return jsonify({'success': False, 'code': 'OMNI_AFTER_SALE_INTERNAL_ERROR',
                    'message': str(exc), 'details': {}}), 500


def _pii_masked(payload: dict) -> dict:
    """审计不落地址/手机号明文（PII），仅记录脱敏值。"""
    sensitive_keys = ('address', 'phone', 'mobile', 'receiver',
                      'contact', 'id_card', 'idcard')
    masked = {}
    for key, value in (payload or {}).items():
        low = str(key).lower()
        if any(token in low for token in sensitive_keys) and value:
            text = str(value)
            masked[key] = (text[:2] + '***') if len(text) > 2 else '***'
        else:
            masked[key] = value
    return masked


def _ensure_permission(code: str):
    user = getattr(g, 'current_user', None)
    if not evaluate_code(user, code):
        return error_response('您没有执行该操作的权限',
                              error_code='forbidden', status=403,
                              details={'required_permission': code})
    return None


def _allowed_org_ids():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_org_ids', 'manageable_org_ids', 'org_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    return None


def _allowed_location_ids():
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        return None
    for key in ('data_scope_location_ids', 'manageable_location_ids',
                'location_ids'):
        value = user.get(key)
        if value:
            return [as_int(item) for item in value if as_int(item)]
    return None


def _ensure_case_scope(case_id: int, detail: dict):
    """跨店/跨组织访问校验：按 case 组织与售后门店/门店数据范围。"""
    org_ids = _allowed_org_ids()
    loc_ids = _allowed_location_ids()
    case = (detail or {}).get('case') or {}
    org_id = as_int(case.get('org_id'))
    if org_ids is not None and org_id and org_id not in org_ids:
        return error_response('无权访问该售后单', error_code='OMNI_DATA_SCOPE_DENIED',
                              status=403, details={'case_id': case_id,
                                                   'org_id': org_id})
    if loc_ids is not None:
        snapshot = (detail or {}).get('prejudge') or {}
        location_ids = [as_int(snapshot.get('return_location_id')),
                        as_int(snapshot.get('store_location_id')),
                        as_int(snapshot.get('location_id'))]
        location_ids = [x for x in location_ids if x]
        if location_ids and not any(x in loc_ids for x in location_ids):
            return error_response('无权访问该门店售后单',
                                  error_code='OMNI_DATA_SCOPE_DENIED',
                                  status=403, details={'case_id': case_id,
                                                       'location_ids': location_ids})
    return None


def _audit_view(case_id: int, action: str, extra: dict = None):
    try:
        write_audit(_ds(), 'case', case_id, action, actor=_actor(),
                    extra=_pii_masked(extra or {}))
    except Exception:  # noqa: BLE001 - 审计失败不阻断只读查询
        pass


# ------------------------------------------------------------------ 创建 / 详情
@omni_after_sale_bp.route('', methods=['POST'])
@omni_after_sale_bp.route('/', methods=['POST'])
@require_permission('case:create')
def create_after_sale():
    payload = _body()
    try:
        detail = _svc().create_after_sale(payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': detail}), 201


@omni_after_sale_bp.route('/<int:case_id>', methods=['GET'])
@require_permission('case:read')
def get_after_sale(case_id: int):
    try:
        detail = _svc().get_after_sale(case_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    denied = _ensure_case_scope(case_id, detail)
    if denied is not None:
        _audit_view(case_id, 'after_sale_cross_scope_denied',
                    {'path': request.path, 'args': dict(request.args)})
        return denied
    reveal = str(request.args.get('reveal_sensitive') or '').lower() in (
        '1', 'true', 'yes')
    if reveal:
        denied = _ensure_permission('case:sensitive_read')
        if denied is not None:
            return denied
        _audit_view(case_id, 'after_sale_pii_reveal',
                    {'path': request.path, 'reveal_sensitive': True})
    return jsonify({'success': True, 'data': detail})


# ------------------------------------------------------------------ 审核 / 拒绝 / 验货 / 退款 / 平台
@omni_after_sale_bp.route('/<int:case_id>/approve', methods=['POST'])
@require_permission('case:update')
def approve_after_sale(case_id: int):
    payload = _body()
    try:
        detail = _svc().approve_after_sale(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    _audit_view(case_id, 'after_sale_approve_submitted',
                {'approved': payload.get('approved'), 'auto': payload.get('auto')})
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/reject', methods=['POST'])
@require_permission('case:update')
def reject_after_sale(case_id: int):
    payload = _body()
    try:
        detail = _svc().reject_after_sale(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    _audit_view(case_id, 'after_sale_reject_submitted',
                {'reason_code': payload.get('reason_code')})
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/inspect', methods=['POST'])
@require_permission('case:update')
def inspect_after_sale(case_id: int):
    payload = _body()
    try:
        detail = _svc().get_after_sale(case_id)
        denied = _ensure_case_scope(case_id, detail)
        if denied is not None:
            return denied
        detail = _svc().inspect_after_sale(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    _audit_view(case_id, 'after_sale_inspect_submitted', {
        'inspect_qty': payload.get('inspect_qty'),
        'defective_qty': payload.get('defective_qty'),
        'disposition': payload.get('disposition'),
        'note': payload.get('note'),
    })
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/request-refund', methods=['POST'])
@require_permission('case:update')
def request_refund(case_id: int):
    payload = _body()
    try:
        detail = _svc().request_refund(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    _audit_view(case_id, 'after_sale_refund_submitted',
                {'refund_seq': payload.get('refund_seq'),
                 'mode': payload.get('mode'),
                 'channel': payload.get('channel'),
                 'amount': payload.get('amount')})
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/first-scan-refund',
                          methods=['POST'])
@omni_after_sale_bp.route('/<int:case_id>/early-refund', methods=['POST'])
@require_permission('case:update')
def early_refund_first_scan(case_id: int):
    payload = _body()
    try:
        detail = _svc().early_refund_on_first_scan(
            case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    _audit_view(case_id, 'after_sale_early_refund_submitted', {
        'amount': payload.get('amount'),
        'risk_pass': payload.get('risk_pass'),
        'return_rate': payload.get('return_rate'),
    })
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/disposition', methods=['POST'])
@require_permission('case:update')
def assign_after_sale_disposition(case_id: int):
    payload = _body()
    try:
        detail = _svc().assign_disposition(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    _audit_view(case_id, 'after_sale_disposition_submitted', {
        'disposition': payload.get('disposition'),
        'target_location_id': payload.get('target_location_id'),
        'qty': payload.get('qty'),
    })
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/platform-sync', methods=['POST'])
@require_permission('case:update')
def record_platform_sync(case_id: int):
    payload = _body()
    try:
        detail = _svc().record_platform_sync(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': detail})


@omni_after_sale_bp.route('/<int:case_id>/platform-sla/check',
                          methods=['POST'])
@require_permission('case:update')
def check_platform_sla(case_id: int):
    payload = _body()
    try:
        detail = _svc().check_platform_sla(case_id, payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': detail})
