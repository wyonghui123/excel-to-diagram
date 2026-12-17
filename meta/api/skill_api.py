# -*- coding: utf-8 -*-
"""[Skills & Capability 2026-12-17] HCM 技能与能力自定义接口（/api/v1/skills/*）。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §8
口径:
  · 成功信封 ok({...})；错误信封 error_response(message, code, status)；
  · 权限：skill:manage / skill:verify / skill:read（见 §9）；
  · 业务错误统一由 `_handle` 转为统一信封。
"""
from __future__ import annotations

from functools import wraps
from typing import Any, Dict, List, Optional

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.services.auth_middleware import login_required

skill_bp = Blueprint('skill', __name__)

_data_source = None

#: 业务错误码 → HTTP 状态（未登记按 400）
_ERROR_STATUS = {
    'skill_not_found': 404,
    'skill_inactive': 422,
    'skill_deprecated': 409,
    'skill_merge_target_invalid': 422,
    'skill_relation_cycle': 422,
    'skill_relation_self': 422,
    'skill_relation_duplicate': 409,
    'skill_relation_type_invalid': 422,
    'skill_relation_not_found': 404,
    'skill_alias_conflict': 409,
    'skill_alias_not_found': 404,
    'skill_alias_invalid': 422,
    'skill_retire_has_active_references': 409,
    'skill_level_description_invalid': 422,
    'skill_external_mapping_duplicate': 409,
    'skill_external_mapping_not_found': 404,
    'skill_external_taxonomy_invalid': 422,
    'person_skill_not_found': 404,
    'person_skill_duplicate': 409,
    'person_skill_locked': 409,
    'person_skill_expiry_exceeds_default': 422,
    'person_skill_expiry_before_acquired': 422,
    'person_skill_level_invalid': 422,
    'person_skill_evidence_required': 422,
    'person_skill_status_invalid': 422,
    'skill_evidence_not_found': 404,
    'skill_evidence_duplicate': 409,
    'skill_evidence_not_pending': 409,
    'skill_evidence_type_invalid': 422,
    'skill_evidence_level_invalid': 422,
    'skill_evidence_title_invalid': 422,
    'skill_evidence_reason_required': 422,
    'skill_forbidden': 403,
    'skill_adjust_reason_required': 422,
    'skill_verify_reason_required': 422,
    'skill_retire_reason_required': 422,
    'resource_capability_person_moved': 409,
}


def init_skill_api(data_source=None) -> None:
    global _data_source
    _data_source = data_source


def _get_data_source():
    if _data_source is not None:
        return _data_source
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _actor(ds) -> Dict[str, Any]:
    user = getattr(g, 'current_user', None) or {}
    if not isinstance(user, dict):
        user = {}
    user_id = user.get('user_id')
    party_id = None
    if user_id not in (None, ''):
        try:
            rows = list(ds.query('SELECT id, party_id FROM users WHERE id = ? LIMIT 1',
                                 (int(user_id),)))
            if rows:
                party_id = rows[0].get('party_id')
        except Exception:  # noqa: BLE001
            party_id = None
    return {'user_id': user_id, 'party_id': party_id,
            'user': user}


def _handle(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        from meta.services.skill_service import SkillServiceError
        from meta.services.skill_evidence_service import SkillEvidenceError
        from meta.services.resource_capability_guard import ResourceCapabilityGuardError
        try:
            return fn(*args, **kwargs)
        except SkillEvidenceError as exc:
            return error_response(exc.message, code=exc.code,
                                  status=_ERROR_STATUS.get(exc.code,
                                                           exc.http_status))
        except ResourceCapabilityGuardError as exc:
            return error_response(str(exc), code=exc.code,
                                  status=exc.http_status)
        except SkillServiceError as exc:
            return error_response(exc.message, code=exc.code,
                                  status=_ERROR_STATUS.get(exc.code, 400))
        except ValueError as exc:
            return error_response(str(exc), code='skill_invalid_param', status=400)

    return wrapper


def _body() -> Dict[str, Any]:
    return request.get_json(silent=True) or {}


def _int_arg(name: str) -> Optional[int]:
    value = request.args.get(name)
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_scopes(raw: Optional[str]) -> List[Dict[str, Any]]:
    scopes: List[Dict[str, Any]] = []
    for part in str(raw or '').split(','):
        part = part.strip()
        if not part or ':' not in part:
            continue
        scope_type, scope_id = part.split(':', 1)
        try:
            scopes.append({'scope_type': scope_type.strip(),
                           'scope_id': int(scope_id.strip())})
        except ValueError:
            continue
    return scopes


# ── 核验队列与证据 ───────────────────────────────────────────────────────
@skill_bp.route('/api/v1/skills/verifications', methods=['GET'])
@login_required
@require_permission('skill:verify')
@_handle
def get_verifications():
    from meta.services import skill_evidence_service as svc
    ds = _get_data_source()
    result = svc.list_verifications(
        ds, status=request.args.get('status') or 'pending',
        skill_id=_int_arg('skill_id'),
        keyword=request.args.get('keyword') or None,
        page=_int_arg('page') or 1,
        page_size=_int_arg('page_size') or 20)
    return ok(result)


@skill_bp.route('/api/v1/skills/evidences/<int:evidence_id>/accept',
                methods=['POST'])
@login_required
@require_permission('skill:verify')
@_handle
def post_accept_evidence(evidence_id: int):
    from meta.services import skill_evidence_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.accept_evidence(ds, evidence_id, actor=_actor(ds),
                                 note=body.get('note'))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/evidences/<int:evidence_id>/reject',
                methods=['POST'])
@login_required
@require_permission('skill:verify')
@_handle
def post_reject_evidence(evidence_id: int):
    from meta.services import skill_evidence_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.reject_evidence(ds, evidence_id, body.get('reason'),
                                 actor=_actor(ds))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/person-skills/<int:person_skill_id>/verify',
                methods=['POST'])
@login_required
@require_permission('skill:verify')
@_handle
def post_verify_person_skill(person_skill_id: int):
    from meta.services import skill_evidence_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.verify_person_skill(
        ds, person_skill_id,
        verification_source=body.get('verification_source') or 'hr',
        actor=_actor(ds), note=body.get('note'))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/person-skills/<int:person_skill_id>/reject',
                methods=['POST'])
@login_required
@require_permission('skill:verify')
@_handle
def post_reject_person_skill(person_skill_id: int):
    from meta.services import skill_evidence_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.reject_person_skill(
        ds, person_skill_id, body.get('reason'), actor=_actor(ds))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/person-skills/<int:person_skill_id>/adjust-level',
                methods=['POST'])
@login_required
@require_permission('skill:verify')
@_handle
def post_adjust_level(person_skill_id: int):
    from meta.services import skill_evidence_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.adjust_level(
        ds, person_skill_id, body.get('level'), body.get('reason'),
        actor=_actor(ds))
    ds.commit()
    return ok(result)


# ── 批量刷新 / 治理 ───────────────────────────────────────────────────────
@skill_bp.route('/api/v1/skills/refresh-status', methods=['POST'])
@login_required
@require_permission('skill:manage')
@_handle
def post_refresh_status():
    from meta.services import skill_service
    ds = _get_data_source()
    body = _body()
    result = skill_service.refresh_person_skill_status(ds, as_of=body.get('as_of'))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/<int:skill_id>/merge', methods=['POST'])
@login_required
@require_permission('skill:manage')
@_handle
def post_merge_skill(skill_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.merge_skill(ds, skill_id, body.get('target_skill_id'),
                             actor=_actor(ds))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/<int:skill_id>/retire', methods=['POST'])
@login_required
@require_permission('skill:manage')
@_handle
def post_retire_skill(skill_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.retire_skill(ds, skill_id, body.get('reason'),
                              actor=_actor(ds))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/<int:skill_id>/relations', methods=['POST'])
@login_required
@require_permission('skill:manage')
@_handle
def post_add_relation(skill_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.add_relation(
        ds, skill_id, body.get('to_skill_id'), body.get('relation_type'),
        strength=body.get('strength'), description=body.get('description'))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/relations/<int:relation_id>', methods=['DELETE'])
@login_required
@require_permission('skill:manage')
@_handle
def delete_relation(relation_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    result = svc.remove_relation(ds, relation_id)
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/<int:skill_id>/aliases', methods=['POST'])
@login_required
@require_permission('skill:manage')
@_handle
def post_add_alias(skill_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.add_alias(ds, skill_id, body.get('alias'),
                           locale=body.get('locale'),
                           source=body.get('source') or 'manual')
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/aliases/<int:alias_id>', methods=['DELETE'])
@login_required
@require_permission('skill:manage')
@_handle
def delete_alias(alias_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    result = svc.delete_alias(ds, alias_id)
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/<int:skill_id>/proficiency-levels',
                methods=['PUT'])
@login_required
@require_permission('skill:manage')
@_handle
def put_proficiency_levels(skill_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    body = _body()
    result = svc.set_proficiency_levels(ds, skill_id, body.get('levels') or [])
    ds.commit()
    return ok({'skill_id': skill_id, 'levels': result})


# ── 匹配 / 差距 / 团队盘点 ────────────────────────────────────────────────
@skill_bp.route('/api/v1/skills/match', methods=['GET'])
@login_required
@require_permission('skill:read')
@_handle
def get_match():
    from meta.services import skill_service
    ds = _get_data_source()
    result = skill_service.evaluate_skill_match(
        ds, _int_arg('holder_party_id'), request.args.get('scope_type'),
        _int_arg('scope_id'), as_of=request.args.get('as_of'))
    return ok(result)


@skill_bp.route('/api/v1/skills/gaps', methods=['GET'])
@login_required
@require_permission('skill:read')
@_handle
def get_gaps():
    from meta.services import skill_service
    ds = _get_data_source()
    holder_party_id = _int_arg('holder_party_id')
    scopes = _parse_scopes(request.args.get('scopes'))
    if not scopes and holder_party_id is not None:
        scopes = skill_service.resolve_holder_scopes(ds, holder_party_id)
    result = skill_service.compute_skill_gaps(
        ds, holder_party_id, scopes, as_of=request.args.get('as_of'))
    return ok(result)


@skill_bp.route('/api/v1/skills/team-overview', methods=['GET'])
@login_required
@require_permission('skill:read')
@_handle
def get_team_overview():
    from meta.services import skill_service
    ds = _get_data_source()
    org_id = _int_arg('org_id')
    items = skill_service.team_skill_overview(
        ds, org_id, as_of=request.args.get('as_of')) if org_id else []
    return ok({'org_id': org_id, 'items': items})


# ── 外部税则映射（P1） ────────────────────────────────────────────────────
@skill_bp.route('/api/v1/skills/<int:skill_id>/external-mappings',
                methods=['GET', 'POST'])
@login_required
@require_permission('skill:manage')
@_handle
def external_mappings(skill_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    if request.method == 'GET':
        return ok({'items': svc.list_external_mappings(ds, skill_id)})
    body = _body()
    result = svc.add_external_mapping(
        ds, skill_id, body.get('taxonomy'), body.get('external_code'),
        external_name=body.get('external_name'),
        confidence=body.get('confidence'),
        mapped_at=body.get('mapped_at'))
    ds.commit()
    return ok(result)


@skill_bp.route('/api/v1/skills/external-mappings/<int:mapping_id>',
                methods=['DELETE'])
@login_required
@require_permission('skill:manage')
@_handle
def delete_external_mapping(mapping_id: int):
    from meta.services import skill_governance_service as svc
    ds = _get_data_source()
    result = svc.delete_external_mapping(ds, mapping_id)
    ds.commit()
    return ok(result)


# ── 注册 ─────────────────────────────────────────────────────────────────
def register_skill_api(app, data_source=None) -> None:
    init_skill_api(data_source)
    app.register_blueprint(skill_bp)
