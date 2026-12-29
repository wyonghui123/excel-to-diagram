# -*- coding: utf-8 -*-
"""全渠道 O4 会员账户 / OneID 身份 API。

依据: docs/specs/spec-omnichannel-module-scope-2026-12-15.md §6.5 / §7.5

路由:
  POST /api/member/accounts
  GET  /api/member/accounts/<member_id>
  POST /api/member/accounts/<member_id>/merge
  POST /api/member/accounts/<member_id>/unmerge
  POST /api/member/accounts/<member_id>/unbind-identity
  POST /api/member/accounts/<member_id>/status
  POST /api/member/identities/bind
  POST /api/member/identities/<identity_id>/rebind
  POST /api/member/ledger/entries
  GET  /api/member/accounts/<member_id>/ledger
  POST /api/member/accounts/<member_id>/recompute
  POST /api/member/consents
  GET  /api/member/accounts/<member_id>/consents
  POST /api/member/pii/reveal
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.services.auth_middleware import (
    login_required, require_permission, require_permission_any,
)
from meta.services.member_account_service import MemberAccountService
from meta.services.member_attribution_service import MemberAttributionService
from meta.services.member_consent_service import MemberConsentService
from meta.services.member_growth_service import MemberGrowthService
from meta.services.member_resolve_service import MemberResolveService
from meta.services.omni_common import OmniError, as_int

member_bp = Blueprint('member', __name__, url_prefix='/api/member')

_data_source = None
_service = None
_growth_service = None
_consent_service = None
_attribution_service = None
_resolve_service = None


def init_services(data_source=None):
    global _data_source, _service, _growth_service, _consent_service
    global _attribution_service, _resolve_service
    if data_source is not None:
        _data_source = data_source
        _service = None
        _growth_service = None
        _consent_service = None
        _attribution_service = None
        _resolve_service = None
    if _data_source is None:
        _data_source = get_data_source('sqlite', database=get_meta_db_path())


def _ds():
    if _data_source is None:
        init_services()
    return _data_source


def _svc():
    global _service
    if _service is None:
        _service = MemberAccountService(_ds())
    return _service


def _growth_svc():
    global _growth_service
    if _growth_service is None:
        _growth_service = MemberGrowthService(_ds())
    return _growth_service


def _consent_svc():
    global _consent_service
    if _consent_service is None:
        _consent_service = MemberConsentService(_ds())
    return _consent_service


def _attribution_svc():
    global _attribution_service
    if _attribution_service is None:
        _attribution_service = MemberAttributionService(_ds())
    return _attribution_service


def _resolve_svc():
    global _resolve_service
    if _resolve_service is None:
        _resolve_service = MemberResolveService(_ds())
    return _resolve_service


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
    return jsonify({'success': False, 'code': 'MEMBER_INTERNAL_ERROR',
                    'message': str(exc), 'details': {}}), 500


# ------------------------------------------------------------------ 账户
@member_bp.route('/accounts', methods=['POST'])
@require_permission('member_account:create')
def register_account():
    try:
        account = _svc().register(_body(), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': account}), 201


@member_bp.route('/accounts/<int:member_id>', methods=['GET'])
@require_permission('member_account:read')
def get_account(member_id: int):
    try:
        account = _svc().get_account(member_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': account})


@member_bp.route('/accounts/<int:member_id>/merge', methods=['POST'])
@require_permission('member_account:update')
def merge_account(member_id: int):
    payload = _body()
    target_id = payload.get('target_member_id') or payload.get('target_id')
    try:
        result = _svc().merge_accounts(
            member_id, target_id, payload.get('reason'), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@member_bp.route('/accounts/<int:member_id>/unmerge', methods=['POST'])
@require_permission('member_account:update')
def unmerge_account(member_id: int):
    payload = _body()
    try:
        result = _svc().unmerge_account(
            member_id, payload.get('reason'), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@member_bp.route('/accounts/<int:member_id>/unbind-identity',
                 methods=['POST'])
@require_permission('member_identity:update')
def unbind_identity(member_id: int):
    payload = _body()
    try:
        identity_id = as_int(payload.get('identity_id'))
        if not identity_id:
            raise OmniError('MEMBER_IDENTITY_REQUIRED', 'identity_id 必填')
        identity = _svc().identity.get_identity(identity_id)
        if as_int(identity.get('member_id')) != member_id:
            raise OmniError('MEMBER_IDENTITY_NOT_FOUND', '身份不属于该会员',
                            details={'identity_id': identity_id,
                                     'member_id': member_id}, http_status=404)
        result = _svc().identity.unbind_identity(
            identity_id, payload.get('reason'), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@member_bp.route('/accounts/<int:member_id>/status', methods=['POST'])
@require_permission('member_account:update')
def change_account_status(member_id: int):
    payload = _body()
    try:
        result = _svc().change_status(
            member_id, payload.get('status') or payload.get('target_status'),
            payload.get('reason'), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 身份
@member_bp.route('/identities/bind', methods=['POST'])
@require_permission('member_identity:create')
def bind_identity():
    try:
        result = _svc().identity.bind_identity(_body(), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result}), 201


@member_bp.route('/identities/<int:identity_id>/rebind', methods=['POST'])
@require_permission('member_identity:update')
def rebind_identity(identity_id: int):
    payload = _body()
    payload['identity_id'] = identity_id
    try:
        result = _svc().identity.rebind_identity(payload, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 积分 / 成长账本
@member_bp.route('/ledger/entries', methods=['POST'])
@require_permission('member_growth_ledger:adjust')
def post_ledger_entry():
    try:
        result = _growth_svc().post_entry(_body(), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    status = 200 if result.get('idempotent') else 201
    return jsonify({'success': True, 'data': result}), status


@member_bp.route('/accounts/<int:member_id>/ledger', methods=['GET'])
@require_permission('member_growth_ledger:read')
def list_ledger_entries(member_id: int):
    try:
        result = _growth_svc().list_entries(
            member_id, change_type=request.args.get('change_type'),
            limit=request.args.get('limit') or 100)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@member_bp.route('/accounts/<int:member_id>/recompute', methods=['POST'])
@require_permission('member_growth_ledger:adjust')
def recompute_member(member_id: int):
    try:
        result = _growth_svc().recompute_member(member_id, actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@member_bp.route('/points/expire', methods=['POST'])
@require_permission('member_growth_ledger:adjust')
def expire_member_points():
    """MP-T9 积分过期任务手工触发（薄封装，业务逻辑在服务层）。"""
    payload = _body()
    dry_run = payload.get('dry_run')
    if isinstance(dry_run, str):
        dry_run = dry_run.strip().lower() in ('1', 'true', 'yes')
    max_expire = payload.get('max_expire')
    try:
        result = _growth_svc().expire_points(
            payload.get('moment'), actor=_actor(),
            batch_size=payload.get('batch_size') or 200,
            max_expire=(as_int(max_expire) if max_expire is not None
                        else None),
            dry_run=bool(dry_run),
            cursor=payload.get('cursor'))
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 同意/授权
@member_bp.route('/consents', methods=['POST'])
@require_permission_any('member_consent:create', 'member_consent:update')
def record_member_consent():
    try:
        result = _consent_svc().record_consent(_body(), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


@member_bp.route('/accounts/<int:member_id>/consents', methods=['GET'])
@require_permission('member_consent:read')
def list_member_consents(member_id: int):
    try:
        result = _consent_svc().list_consents(member_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 会员归属留痕
@member_bp.route('/accounts/<int:member_id>/attribution', methods=['POST'])
@require_permission('member_attribution:create')
def append_member_attribution(member_id: int):
    payload = _body()
    try:
        result = _attribution_svc().append_event(
            member_id=member_id, action=payload.get('action'),
            shop_id=payload.get('shop_id'),
            channel=payload.get('channel') or 'global',
            staff_ref=payload.get('staff_ref'),
            source_doc_type=payload.get('source_doc_type') or 'manual',
            source_doc_id=payload.get('source_doc_id'),
            reason=payload.get('reason'), biz_key=payload.get('biz_key'),
            occurred_at=payload.get('occurred_at'), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    status = 200 if result.get('idempotent') else 201
    return jsonify({'success': True, 'data': result}), status


@member_bp.route('/accounts/<int:member_id>/attribution', methods=['GET'])
@require_permission('member_attribution:read')
def list_member_attribution(member_id: int):
    try:
        result = _attribution_svc().history(
            member_id, page=request.args.get('page') or 1,
            page_size=request.args.get('page_size') or 20)
        result['current_attribution'] = _attribution_svc().current_attribution(
            member_id)
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ 会员识别（M1 · MP-T14）
@member_bp.route('/resolve', methods=['POST'])
@require_permission('member_account:resolve')
def resolve_member():
    payload = _body()
    try:
        result = _resolve_svc().resolve(
            identifier_type=payload.get('identifier_type'),
            identifier=payload.get('identifier'),
            channel=payload.get('channel') or 'global',
            shop_id=payload.get('shop_id'), actor=_actor())
    except Exception as exc:  # noqa: BLE001
        return _fail(exc)
    return jsonify({'success': True, 'data': result})


# ------------------------------------------------------------------ PII 明文查看
@member_bp.route('/pii/reveal', methods=['POST'])
@login_required
def reveal_member_pii():
    from meta.api.pii_reveal_api import reveal_pii_payload
    payload = _body()
    payload.setdefault('object_type', 'member_account')
    payload.setdefault('field', 'primary_phone')
    if payload.get('record_id') is None and payload.get('member_id'):
        payload['record_id'] = payload.get('member_id')
    return reveal_pii_payload(payload, forced_object_type='member_account')
