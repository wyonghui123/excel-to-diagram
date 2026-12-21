# -*- coding: utf-8 -*-
"""治理控制面 API（/api/v2/governance，PR-1.1 / TG-1.1）。

端点（spec-saas-transport-agent-governance §5.3/§17.5，首批 changes/approvals）：
    POST /changes/plan                 预演（零写入）
    POST /changes                      创建 change（draft）
    GET  /changes / GET /changes/<code> 列表/详情
    POST /changes/<code>/submit        提交并策略评估
    POST /changes/<code>/execute       执行（需审批时校验审批单）
    POST /changes/<code>/cancel        取消未开始/执行中变更
    POST /changes/<code>/rollback      执行中变更回滚
    GET  /approvals / GET /approvals/<id> 审批列表/详情
    POST /approvals/<id>/decisions     审批决策

约束：
  · 所有端点 @login_required + @require_permission；权限码只从
    ``meta/core/governance_permissions_contract.py`` 引用；
  · 响应只用 ``ok()`` / ``error_response()``；
  · 总开关 ENABLE_CHANGE_CONTROL_PLANE 关闭时端点返回 404（行为不变）；
  · 业务规则（职责分离/自批/Agent 禁审/plan mismatch/并发/幂等）全在服务层。
"""
import logging
import os
from typing import Any, Dict, Optional

from flask import Blueprint, g, request

from meta.api._response_contract import error_response, ok
from meta.api.decorators import require_permission
from meta.core import approval_policy_contract as approval_policy
from meta.core import agent_governance_contract as agent_contract
from meta.core import change_control_contract as change_contract
from meta.core import effect_contract as effect_contract
from meta.core import fleet_rollout_contract as rollout_contract
from meta.core import governance_permissions_contract as gov_perm
from meta.core import package_registry_contract as registry_contract
from meta.core import policy_decision_contract as policy
from meta.core.agent_governance_contract import AgentGovernanceError
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.change_control_contract import ChangeControlError
from meta.core.effect_contract import EffectContractError
from meta.core.fleet_rollout_contract import FleetRolloutError
from meta.core.package_registry_contract import PackageRegistryError
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services.agent_governance_service import AgentGovernanceService
from meta.services.approval_service import ApprovalService
from meta.services.auth_middleware import login_required
from meta.services.change_control_service import (
    ChangeControlService,
    FLAG_NAME,
)
from meta.services.fleet_rollout_service import FleetRolloutService
from meta.services.package_registry_service import PackageRegistryService
from meta.services.release_flag_service import ReleaseFlagService

logger = logging.getLogger(__name__)

governance_bp = Blueprint(
    'governance_api', __name__, url_prefix='/api/v2/governance')

_PERMISSION_READ = gov_perm.PERMISSION_RULE_CENTER_READ
_PERMISSION_WRITE = gov_perm.PERMISSION_RULE_CENTER_WRITE
_PERMISSION_APPROVE = gov_perm.PERMISSION_GOVERNANCE_APPROVE

_HTTP_STATUS = {
    change_contract.CHANGE_INVALID: 400,
    change_contract.CHANGE_INVALID_TRANSITION: 409,
    change_contract.CHANGE_PLAN_MISMATCH: 409,
    change_contract.CHANGE_REQUIRED: 403,
    change_contract.CHANGE_CONCURRENT_APPLY: 409,
    change_contract.CHANGE_IDEMPOTENCY_CONFLICT: 409,
    change_contract.CHANGE_LEDGER_DIVERGENCE: 409,
    approval_policy.APPROVAL_SELF_NOT_ALLOWED: 403,
    approval_policy.APPROVAL_AGENT_NOT_ALLOWED: 403,
    approval_policy.APPROVAL_INVALID: 400,
    approval_policy.APPROVAL_DUPLICATE_DECISION: 409,
    approval_policy.APPROVAL_EXPIRED: 409,
    approval_policy.APPROVAL_QUORUM_NOT_MET: 409,
    policy.POLICY_DENIED: 403,
    policy.POLICY_INPUT_INVALID: 400,
    policy.POLICY_INVALID_SUMMARY: 400,
    policy.POLICY_ENGINE_UNAVAILABLE: 503,
    rollout_contract.ROLLOUT_INVALID: 400,
    rollout_contract.ROLLOUT_INVALID_TRANSITION: 409,
    rollout_contract.ROLLOUT_RING_INCOMPLETE: 400,
    rollout_contract.ROLLOUT_HEALTH_GATE_FAILED: 409,
    registry_contract.REGISTRY_INVALID: 400,
    registry_contract.REGISTRY_VERSION_IMMUTABLE: 409,
    registry_contract.REGISTRY_SIGNATURE_INVALID: 422,
    registry_contract.REGISTRY_DEPENDENCY_UNRESOLVED: 409,
    registry_contract.REGISTRY_CONSTRAINT_INVALID: 400,
    agent_contract.AGENT_SCOPE_DENIED: 403,
    agent_contract.AGENT_AUTONOMY_EXCEEDED: 403,
    agent_contract.AGENT_BUDGET_EXCEEDED: 409,
    agent_contract.AGENT_INVALID: 400,
    effect_contract.EFFECT_KIND_UNSUPPORTED: 400,
    effect_contract.EFFECT_REF_REQUIRED: 400,
    effect_contract.EFFECT_REF_UNRESOLVED: 422,
    effect_contract.EFFECT_REF_DIGEST_MISMATCH: 409,
    effect_contract.EFFECT_REF_TENANT_MISMATCH: 403,
    effect_contract.EFFECT_IRREVERSIBLE_UNSUPPORTED: 409,
    effect_contract.EFFECT_STATUS_UNKNOWN: 409,
    effect_contract.EFFECT_RECONCILE_REQUIRED: 409,
    effect_contract.EFFECT_LEASE_CONFLICT: 409,
    effect_contract.EFFECT_COMPENSATION_UNAVAILABLE: 409,
    effect_contract.EFFECT_INVALID: 400,
}


def _control_plane_enabled() -> bool:
    try:
        return ReleaseFlagService().effective(FLAG_NAME, env=os.environ)
    except Exception:  # noqa: BLE001 - flag 解析异常 fail-closed
        return False


def _feature_enabled(flag_name=None) -> bool:
    """总开关 + 分项能力开关（FLEET_ROLLOUT/REGISTRY/AGENT 独立默认 off）。"""
    if not _control_plane_enabled():
        return False
    if not flag_name or flag_name == FLAG_NAME:
        return True
    try:
        return bool(ReleaseFlagService().effective(flag_name, env=os.environ))
    except Exception:  # noqa: BLE001
        return False


def _disabled_response():
    return error_response(
        '变更控制面未启用', error_code='not_found', status=404)


def _actor() -> Dict[str, Any]:
    user = g.get('current_user') or {}
    user_id = user.get('user_id')
    username = user.get('username') or user.get('user_name')
    actor_id = str(user_id if user_id not in (None, '') else (username or ''))
    roles = user.get('roles') or user.get('role_codes') or user.get('permissions') or ''
    principal_type = user.get('principal_type') or (
        'agent' if str(actor_id).lower().startswith('agent:') else 'user')
    return {
        'id': actor_id,
        'type': str(principal_type or 'user').lower(),
        'roles': roles,
    }


def _error(exc: Exception):
    code = str(getattr(exc, 'code', None) or 'CHANGE_INVALID')
    message = str(getattr(exc, 'message', None) or str(exc))
    status = _HTTP_STATUS.get(code)
    if status is None:
        status = 403 if code.startswith(('POLICY_', 'AGENT_')) else 400
    return error_response(message, error_code=code, status=status)


def _idempotency_key() -> Optional[str]:
    value = request.headers.get('Idempotency-Key')
    if value:
        return value.strip() or None
    body = request.get_json(silent=True) or {}
    key = body.get('idempotency_key')
    return str(key).strip() or None if key is not None else None


def _tenant_arg():
    raw = request.args.get('tenant_id')
    if raw in (None, ''):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ChangeControlError(
            change_contract.CHANGE_INVALID, 'tenant_id 必须为整数')


# ----------------------------------------------------------------------
# Changes
# ----------------------------------------------------------------------
@governance_bp.route('/changes/plan', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def plan_change():
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = ChangeControlService()
        return ok(service.plan_change(payload))
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to plan change: %s', exc)
        return error_response('变更预演失败', status=500)


@governance_bp.route('/changes', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def create_change():
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = ChangeControlService()
        created = service.create_change(
            payload, actor=_actor(), idempotency_key=_idempotency_key())
        return ok(created)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to create change: %s', exc)
        return error_response('创建变更失败', status=500)


@governance_bp.route('/changes', methods=['GET'])
@login_required
@require_permission(_PERMISSION_READ)
def list_changes():
    if not _control_plane_enabled():
        return _disabled_response()
    try:
        service = ChangeControlService()
        items = service.list_changes(
            tenant_id=_tenant_arg(),
            env=request.args.get('env') or None,
            status=request.args.get('status') or None,
            package_code=request.args.get('package_code') or None,
            limit=request.args.get('limit', 100, type=int),
            offset=request.args.get('offset', 0, type=int))
        return ok({'items': items, 'total': len(items)})
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to list changes: %s', exc)
        return error_response('查询变更列表失败', status=500)


@governance_bp.route('/changes/<code>', methods=['GET'])
@login_required
@require_permission(_PERMISSION_READ)
def get_change(code: str):
    if not _control_plane_enabled():
        return _disabled_response()
    try:
        service = ChangeControlService()
        return ok(service.get_change(code, tenant_id=_tenant_arg()))
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to get change: %s', exc)
        return error_response('查询变更详情失败', status=500)


@governance_bp.route('/changes/<code>/submit', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def submit_change(code: str):
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = ChangeControlService()
        result = service.submit_change(
            code, actor=_actor(), comment=payload.get('comment'),
            tenant_id=_tenant_arg())
        return ok(result)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to submit change: %s', exc)
        return error_response('提交变更失败', status=500)


@governance_bp.route('/changes/<code>/execute', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def execute_change(code: str):
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        if payload.get('rings') is not None:
            if not _feature_enabled('ENABLE_FLEET_ROLLOUT'):
                return _disabled_response()
            rollout = FleetRolloutService()
            plan = rollout.create_plan(
                code, payload.get('rings'),
                strategy=payload.get('strategy') or 'all_at_once',
                auto_rollback=bool(payload.get('auto_rollback', True)),
                health_gate_ref=payload.get('health_gate_ref') or '',
                actor=_actor())
            return ok(rollout.start(
                plan['id'], actor=_actor(),
                reason=payload.get('reason') or ''))
        service = ChangeControlService()
        existing = service.get_change(code, tenant_id=_tenant_arg())
        if existing.get('rollout_plan_id'):
            if not _feature_enabled('ENABLE_FLEET_ROLLOUT'):
                return _disabled_response()
            rollout = FleetRolloutService()
            return ok(rollout.start(
                existing['rollout_plan_id'], actor=_actor(),
                reason=payload.get('reason') or ''))
        execution_payload = payload.get('execution')
        if not isinstance(execution_payload, dict):
            execution_payload = payload or None
        result = service.execute_change(
            code, idempotency_key=_idempotency_key(), actor=_actor(),
            tenant_id=_tenant_arg(), execution_payload=execution_payload)
        return ok(result)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError, FleetRolloutError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to execute change: %s', exc)
        return error_response('执行变更失败', status=500)


@governance_bp.route('/changes/<code>/compensations', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def create_compensation_change(code: str):
    """为 applied/partially_applied 变更新建补偿/回滚变更（23.7）。"""
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = ChangeControlService()
        created = service.create_compensation_change(
            code,
            target_receipt_ref=payload.get('target_receipt_ref'),
            baseline_snapshot_ref=payload.get('baseline_snapshot_ref'),
            mode=payload.get('mode') or 'compensate',
            irreversible_ack=bool(payload.get('irreversible_ack', False)),
            actor=_actor())
        return ok(created)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to create compensation change: %s', exc)
        return error_response('创建补偿变更失败', status=500)


@governance_bp.route('/changes/<code>/cancel', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def cancel_change(code: str):
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = ChangeControlService()
        result = service.cancel_change(
            code, actor=_actor(), reason=payload.get('reason') or '',
            tenant_id=_tenant_arg())
        return ok(result)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to cancel change: %s', exc)
        return error_response('取消变更失败', status=500)


@governance_bp.route('/changes/<code>/rollback', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def rollback_change(code: str):
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = ChangeControlService()
        result = service.rollback_change(
            code, actor=_actor(), reason=payload.get('reason') or '',
            targets=payload.get('targets'), tenant_id=_tenant_arg())
        return ok(result)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to rollback change: %s', exc)
        return error_response('回滚变更失败', status=500)


# ----------------------------------------------------------------------
# Approvals
# ----------------------------------------------------------------------
@governance_bp.route('/approvals', methods=['GET'])
@login_required
@require_permission(_PERMISSION_READ)
def list_approvals():
    if not _control_plane_enabled():
        return _disabled_response()
    try:
        service = ApprovalService()
        items = service.list_requests(
            status=request.args.get('status') or None,
            tenant_id=_tenant_arg(),
            env=request.args.get('env') or None,
            assignee=request.args.get('assignee') or None,
            limit=request.args.get('limit', 100, type=int),
            offset=request.args.get('offset', 0, type=int))
        return ok({'items': items, 'total': len(items)})
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to list approvals: %s', exc)
        return error_response('查询审批列表失败', status=500)


@governance_bp.route('/approvals/<int:approval_id>', methods=['GET'])
@login_required
@require_permission(_PERMISSION_READ)
def get_approval(approval_id: int):
    if not _control_plane_enabled():
        return _disabled_response()
    try:
        service = ApprovalService()
        return ok(service.get_request(
            approval_id, tenant_id=_tenant_arg()))
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to get approval: %s', exc)
        return error_response('查询审批详情失败', status=500)


@governance_bp.route('/approvals/<int:approval_id>/decisions', methods=['POST'])
@login_required
@require_permission(_PERMISSION_APPROVE)
def create_approval_decision(approval_id: int):
    if not _control_plane_enabled():
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    actor = _actor()
    try:
        service = ApprovalService()
        result = service.decide(
            approval_id,
            actor_id=actor.get('id'),
            decision=payload.get('decision'),
            comment=payload.get('comment') or '',
            actor_roles=actor.get('roles'),
            principal_type=actor.get('type'))
        return ok(result)
    except (ChangeControlError, ApprovalPolicyError, EffectContractError,
            PolicyDecisionError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to create approval decision: %s', exc)
        return error_response('审批决策失败', status=500)


# ----------------------------------------------------------------------
# Rollouts（PR-1.3 / TG-1.2）
# ----------------------------------------------------------------------
def _rollout_action(plan_id: int, action: str):
    if not _feature_enabled('ENABLE_FLEET_ROLLOUT'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        service = FleetRolloutService()
        handler = getattr(service, action)
        result = handler(
            plan_id, actor=_actor(), reason=payload.get('reason') or '')
        return ok(result)
    except (FleetRolloutError, ChangeControlError) as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to %s rollout: %s', action, exc)
        return error_response('rollout 操作失败', status=500)


@governance_bp.route('/rollouts/<int:plan_id>/start', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def start_rollout(plan_id: int):
    return _rollout_action(plan_id, 'start')


@governance_bp.route('/rollouts/<int:plan_id>/pause', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def pause_rollout(plan_id: int):
    return _rollout_action(plan_id, 'pause')


@governance_bp.route('/rollouts/<int:plan_id>/resume', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def resume_rollout(plan_id: int):
    return _rollout_action(plan_id, 'resume')


@governance_bp.route('/rollouts/<int:plan_id>/cancel', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def cancel_rollout(plan_id: int):
    return _rollout_action(plan_id, 'cancel')


@governance_bp.route('/rollouts/<int:plan_id>/rollback', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def rollback_rollout(plan_id: int):
    return _rollout_action(plan_id, 'rollback')


# ----------------------------------------------------------------------
# Package Registry（PR-1.4 / TG-1.3）
# ----------------------------------------------------------------------
@governance_bp.route('/registry/artifacts', methods=['GET'])
@login_required
@require_permission(gov_perm.PERMISSION_RULE_CENTER_READ)
def list_registry_artifacts():
    if not _feature_enabled('ENABLE_PACKAGE_REGISTRY'):
        return _disabled_response()
    try:
        items = PackageRegistryService().list_artifacts(
            publisher=request.args.get('publisher'),
            namespace=request.args.get('namespace'),
            package_code=request.args.get('package_code'),
            status=request.args.get('status'),
            limit=request.args.get('limit', 100),
            offset=request.args.get('offset', 0))
        return ok({'items': items, 'total': len(items)})
    except PackageRegistryError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to list registry artifacts: %s', exc)
        return error_response('查询制品失败', status=500)


@governance_bp.route('/registry/artifacts/<int:artifact_id>', methods=['GET'])
@login_required
@require_permission(gov_perm.PERMISSION_RULE_CENTER_READ)
def get_registry_artifact(artifact_id: int):
    if not _feature_enabled('ENABLE_PACKAGE_REGISTRY'):
        return _disabled_response()
    try:
        return ok(PackageRegistryService().get_artifact(artifact_id))
    except PackageRegistryError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to get registry artifact: %s', exc)
        return error_response('查询制品失败', status=500)


@governance_bp.route('/registry/artifacts', methods=['POST'])
@login_required
@require_permission(gov_perm.PERMISSION_REGISTRY_PUBLISH)
def register_registry_artifact():
    if not _feature_enabled('ENABLE_PACKAGE_REGISTRY'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        return ok(PackageRegistryService().publish_artifact(
            payload, actor=_actor()))
    except PackageRegistryError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to register registry artifact: %s', exc)
        return error_response('登记制品失败', status=500)


@governance_bp.route('/registry/artifacts/<int:artifact_id>/verify',
                      methods=['POST'])
@login_required
@require_permission(gov_perm.PERMISSION_REGISTRY_PUBLISH)
def verify_registry_artifact(artifact_id: int):
    if not _feature_enabled('ENABLE_PACKAGE_REGISTRY'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        return ok(PackageRegistryService().verify_artifact(
            artifact_id, policy=payload.get('policy'),
            env=payload.get('env') or 'production', actor=_actor()))
    except PackageRegistryError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to verify registry artifact: %s', exc)
        return error_response('校验制品失败', status=500)


# ----------------------------------------------------------------------
# Agent Governance（PR-1.5 / TG-1.4）
# ----------------------------------------------------------------------
def _agent_error(exc) -> Any:
    return _error(exc)


@governance_bp.route('/agents', methods=['POST'])
@login_required
@require_permission(gov_perm.PERMISSION_GOVERNANCE_ADMIN)
def create_agent_principal():
    if not _feature_enabled('ENABLE_AGENT_GOVERNANCE'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        return ok(AgentGovernanceService().create_principal(
            payload.get('principal_code'), display_name=payload.get('display_name') or '',
            owner_user_id=payload.get('owner_user_id') or '',
            autonomy_level=payload.get('autonomy_level') or 'read_only',
            scope=payload.get('scope'), principal_type=payload.get('principal_type') or 'agent',
            credential_mode=payload.get('credential_mode') or 'short_lived',
            actor=_actor()))
    except AgentGovernanceError as exc:
        return _agent_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to create agent principal: %s', exc)
        return error_response('创建 Agent 主体失败', status=500)


@governance_bp.route('/agents', methods=['GET'])
@login_required
@require_permission(gov_perm.PERMISSION_RULE_CENTER_READ)
def list_agent_principals():
    if not _feature_enabled('ENABLE_AGENT_GOVERNANCE'):
        return _disabled_response()
    try:
        items = AgentGovernanceService().list_principals(
            status=request.args.get('status'))
        return ok({'items': items, 'total': len(items)})
    except AgentGovernanceError as exc:
        return _agent_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to list agent principals: %s', exc)
        return error_response('查询 Agent 主体失败', status=500)


@governance_bp.route('/agents/<code>', methods=['PATCH'])
@login_required
@require_permission(gov_perm.PERMISSION_GOVERNANCE_ADMIN)
def update_agent_principal(code):
    if not _feature_enabled('ENABLE_AGENT_GOVERNANCE'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        return ok(AgentGovernanceService().update_principal(
            code,
            display_name=payload.get('display_name'),
            owner_user_id=payload.get('owner_user_id'),
            autonomy_level=payload.get('autonomy_level'),
            scope=payload.get('scope'),
            status=payload.get('status'),
            actor=_actor()))
    except AgentGovernanceError as exc:
        return _agent_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to update agent principal: %s', exc)
        return error_response('更新 Agent 主体失败', status=500)


@governance_bp.route('/agents/<code>/runs', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def start_agent_run(code):
    if not _feature_enabled('ENABLE_AGENT_GOVERNANCE'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        return ok(AgentGovernanceService().start_run(
            code,
            task_ref=payload.get('task_ref') or '',
            tenant_id=payload.get('tenant_id'),
            env=payload.get('env'),
            worktree=payload.get('worktree'),
            branch=payload.get('branch'),
            commit_sha=payload.get('commit_sha'),
            requested_autonomy=payload.get('autonomy_level'),
            parent_run_id=payload.get('parent_run_id'),
            change_request_id=payload.get('change_request_id'),
            evidence_uri=payload.get('evidence_uri') or '',
            actor=_actor()))
    except AgentGovernanceError as exc:
        return _agent_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to start agent run: %s', exc)
        return error_response('启动 Agent run 失败', status=500)


@governance_bp.route('/runs/<int:run_id>/finish', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def finish_agent_run(run_id: int):
    if not _feature_enabled('ENABLE_AGENT_GOVERNANCE'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        return ok(AgentGovernanceService().finish_run(
            run_id,
            status=payload.get('status') or 'succeeded',
            token_usage=payload.get('token_usage'),
            cost_usd=payload.get('cost_usd'),
            evidence_uri=payload.get('evidence_uri'),
            error_code=payload.get('error_code'),
            actor=_actor()))
    except AgentGovernanceError as exc:
        return _agent_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to finish agent run: %s', exc)
        return error_response('结束 Agent run 失败', status=500)


@governance_bp.route('/runs/<int:run_id>/tool-calls', methods=['POST'])
@login_required
@require_permission(_PERMISSION_WRITE)
def record_agent_tool_call(run_id: int):
    if not _feature_enabled('ENABLE_AGENT_GOVERNANCE'):
        return _disabled_response()
    payload = request.get_json(silent=True) or {}
    try:
        evidence = payload.get('evidence') if isinstance(
            payload.get('evidence'), dict) else payload
        action_name = payload.get('action')
        if isinstance(evidence, dict):
            evidence = {k: v for k, v in evidence.items()
                        if k not in ('action', 'reason', 'actor')}
        return ok(AgentGovernanceService().record_tool_call(
            run_id, evidence, action_name=action_name, actor=_actor()))
    except AgentGovernanceError as exc:
        return _agent_error(exc)
    except Exception as exc:  # noqa: BLE001
        logger.exception('Failed to record agent tool call: %s', exc)
        return error_response('记录工具调用失败', status=500)


__all__ = ['governance_bp']
