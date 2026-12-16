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
"""
from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from meta.core.datasource import get_data_source
from meta.core.db_path import get_meta_db_path
from meta.services.auth_middleware import require_permission
from meta.services.member_account_service import MemberAccountService
from meta.services.omni_common import OmniError, as_int

member_bp = Blueprint('member', __name__, url_prefix='/api/member')

_data_source = None
_service = None


def init_services(data_source=None):
    global _data_source, _service
    if data_source is not None:
        _data_source = data_source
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
        _service = MemberAccountService(_ds())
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
