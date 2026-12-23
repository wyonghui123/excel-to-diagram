# -*- coding: utf-8 -*-
"""执行面审批授权收敛点（PR-1.2 / TG-1.1 收敛，Spec §6.3/§6.5/§17.4）。

唯一职责：把「控制面 approved 审批单 OR 合法 break-glass env」解析成既有
执行面 ``release_gate.require_approval`` 可消费的 ``approval_env`` 映射。

约束（Spec §6.3/§17.9）：
  · 控制面 flag 关闭时行为 100% 等价旧路径：直接 ``release_gate.require_approval``；
  · flag 开启时只认 ``governance_approval_requests(status=approved, action/
    plan_hash/tenant/env 匹配且未过期)``，或显式 break-glass env（记录审计+告警）；
    都不满足 fail-closed（``CHANGE_REQUIRED``）；
  · 本模块是 ``approval_env`` 的唯一服务端注入点；不接受客户端伪造的
    ``approval_env`` 字段（API 边界直接拒绝）。
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

from meta.core import approval_policy_contract as approval_policy
from meta.core.change_control_contract import CHANGE_REQUIRED
from tools.lib import release_gate

logger = logging.getLogger(__name__)

FLAG_NAME = 'ENABLE_CHANGE_CONTROL_PLANE'

APPROVALS_TABLE = 'governance_approval_requests'
CHANGES_TABLE = 'governance_change_requests'


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def control_plane_enabled(data_source=None, env: Optional[Mapping[str, str]] = None, *,
                          tenant_id: Any = None,
                          ring_code: Optional[str] = None) -> bool:
    """控制面总开关（L23 D 23.13：统一走 ReleaseFlagService decision；异常按关闭）。"""
    try:
        from meta.services.release_flag_service import ReleaseFlagService
        ds = data_source if data_source is not None else _meta_db()
        decision = ReleaseFlagService(ds).resolve_for_decision(
            FLAG_NAME, tenant_id=tenant_id, ring_code=ring_code,
            env=os.environ if env is None else env)
        return bool(decision.get('value'))
    except Exception:  # noqa: BLE001 - flag 解析异常按关闭（旧 env 门禁仍生效）
        return False


def _query_one(ds, sql: str, params: Tuple[Any, ...]) -> Optional[Dict[str, Any]]:
    try:
        rows = ds.query(sql, params)
    except Exception:  # noqa: BLE001 - 控制面表不可用按无有效审批处理
        return None
    if not rows:
        return None
    return dict(rows[0])


def _load_change(ds, change_code: Any) -> Optional[Dict[str, Any]]:
    code = str(change_code or '').strip()
    if not code:
        return None
    return _query_one(
        ds, 'SELECT * FROM {0} WHERE change_code = ?'.format(CHANGES_TABLE),
        (code,))


def _load_approval_candidate(
    ds, *, approval_ref: Any = None, change_code: Any = None
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """按 approval_ref（id/approval:<id>/change_code）或 change_code 取审批单。"""
    row: Optional[Dict[str, Any]] = None
    change: Optional[Dict[str, Any]] = None
    ref = '' if approval_ref in (None, '') else str(approval_ref).strip()
    if ref:
        if ref.lower().startswith('approval:'):
            ref = ref.split(':', 1)[1].strip()
        if ref.isdigit():
            row = _query_one(
                ds,
                'SELECT * FROM {0} WHERE id = ?'.format(APPROVALS_TABLE),
                (int(ref),))
        if row is None:
            change = _load_change(ds, ref)
            if change and change.get('approval_request_id') is not None:
                row = _query_one(
                    ds,
                    'SELECT * FROM {0} WHERE id = ?'.format(APPROVALS_TABLE),
                    (change['approval_request_id'],))
    elif change_code not in (None, ''):
        change = _load_change(ds, change_code)
        if change and change.get('approval_request_id') is not None:
            row = _query_one(
                ds,
                'SELECT * FROM {0} WHERE id = ?'.format(APPROVALS_TABLE),
                (change['approval_request_id'],))
    if row is not None and change is None:
        change = _query_one(
            ds, 'SELECT * FROM {0} WHERE id = ?'.format(CHANGES_TABLE),
            (row.get('change_request_id'),))
    return row, change


def _declared_compensation_action(change_type: Any) -> str:
    """L23 B / 23.7：统一由 adapter capability 声明补偿动作（失败返回空）。"""
    try:
        from meta.services.effect_execution_service import (
            ensure_default_adapters)
        adapter = ensure_default_adapters().get(str(change_type or ''))
        return str(adapter.capability().get('compensation_action') or '')
    except Exception:  # noqa: BLE001 - 声明缺失则不放行
        return ''


def _validate_approval(
    row: Optional[Dict[str, Any]],
    change: Optional[Dict[str, Any]],
    *,
    action: str,
    plan_hash: Optional[str],
    tenant_id: Any,
    target_env: Optional[str],
    now_iso: str,
) -> Tuple[bool, Optional[str], str]:
    if row is None:
        return False, 'APPROVAL_NOT_FOUND', '未找到审批单'
    if change is None:
        return False, 'APPROVAL_INVALID', '审批单关联的变更不存在'
    if str(change.get('status') or '') not in (
            'approved', 'scheduled', 'applying'):
        return False, CHANGE_REQUIRED, (
            '变更状态非 approved/scheduled/applying: %s' % change.get('status'))
    status = str(row.get('status') or '')
    if status != 'approved':
        code = 'APPROVAL_EXPIRED' if status == 'expired' else CHANGE_REQUIRED
        return False, code, '审批单状态非 approved: %s' % status
    if approval_policy.is_expired(row.get('expires_at'), now=now_iso):
        return False, 'APPROVAL_EXPIRED', '审批单已过期'
    declared_comp = _declared_compensation_action(change.get('change_type'))
    if str(row.get('action') or '') != action:
        # 同一变更的补偿/回滚动作由 adapter 声明，复用原审批单
        if not (declared_comp and action == declared_comp):
            return False, 'APPROVAL_INVALID', (
                '审批动作不匹配: 期望 %s，实际 %s' % (action, row.get('action')))
    if plan_hash not in (None, '') and str(row.get('plan_hash') or '') != str(plan_hash):
        return False, 'CHANGE_PLAN_MISMATCH', '审批 plan_hash 与执行 plan_hash 不一致'
    if tenant_id not in (None, '') and int(row.get('tenant_id') or 0) != int(tenant_id):
        return False, 'APPROVAL_INVALID', '审批单租户与执行目标不一致'
    if target_env not in (None, '') and str(row.get('env') or '') not in (
            '', str(target_env)):
        return False, 'APPROVAL_INVALID', '审批单环境与执行目标不一致'
    return True, None, ''


_AUTO_APPROVED_ACTIONS = {
    'extension_package': ('package-install', 'package-upgrade'),
    'config_package': ('config-apply', 'config-revert'),
    'config_apply': ('config-apply', 'config-revert'),
    'seed': ('seed-apply',),
    'migration': ('migrate',),
    'code_release': ('prod-deploy', 'prod-rollback'),
}


def _validate_auto_approved_change(
    change: Mapping[str, Any],
    *,
    action: str,
    plan_hash: Optional[str],
    tenant_id: Any,
    target_env: Optional[str],
) -> Tuple[bool, Optional[str], str]:
    """策略 allow 自动通过（无审批单）的变更也可被执行面消费。

    仅接受 approved/scheduled/applying 且无 approval_request_id 的变更；
    动作需在 change_type 对应白名单内，并校验 plan_hash/tenant/env。
    """
    if str(change.get('status') or '') not in (
            'approved', 'scheduled', 'applying'):
        return False, CHANGE_REQUIRED, '变更未批准'
    if change.get('approval_request_id') not in (None, ''):
        return False, CHANGE_REQUIRED, '变更存在审批单，需按审批单校验'
    change_type = str(change.get('change_type') or '')
    allowed = tuple(_AUTO_APPROVED_ACTIONS.get(change_type) or ())
    declared_comp = _declared_compensation_action(change_type)
    if declared_comp and declared_comp not in allowed:
        allowed = allowed + (declared_comp,)
    if action not in allowed:
        return False, 'APPROVAL_INVALID', (
            '自动通过变更类型 %s 不允许动作 %s' % (change_type, action))
    if plan_hash not in (None, '') and str(
            change.get('plan_hash') or '') != str(plan_hash):
        return False, 'CHANGE_PLAN_MISMATCH', '变更 plan_hash 与执行 plan_hash 不一致'
    if tenant_id not in (None, '') and int(
            change.get('tenant_id') or 0) != int(tenant_id):
        return False, 'APPROVAL_INVALID', '变更租户与执行目标不一致'
    if target_env not in (None, '') and str(
            change.get('env') or '') not in ('', str(target_env)):
        return False, 'APPROVAL_INVALID', '变更环境与执行目标不一致'
    return True, None, ''


def _operator_name(env: Optional[Mapping[str, str]], actor: Any) -> str:
    if actor not in (None, ''):
        return str(actor)
    merged = dict(os.environ)
    if env:
        merged.update({str(k): str(v) for k, v in env.items()})
    return release_gate.operator(merged)


def _record_break_glass(
    ds,
    *,
    action: str,
    env_var: str,
    operator: str,
    reason: str,
    incident_ref: str,
    change_code: Optional[str],
    approval_ref: Any,
    tenant_id: Any,
    target_env: Optional[str],
    plan_hash: Optional[str],
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        'break_glass': True,
        'action': action,
        'env_var': env_var,
        'operator': operator,
        'reason': str(reason or 'break-glass env approval')[:500],
        'incident_ref': str(incident_ref or '')[:128],
        'change_code': change_code,
        'approval_ref': str(approval_ref) if approval_ref is not None else None,
        'tenant_id': tenant_id,
        'env': target_env,
        'plan_hash': plan_hash,
    }
    audited = False
    try:
        from meta.core.audit_service import AuditService
        audited = bool(AuditService(ds).log(
            object_type='governance_authorization',
            object_id=str(change_code or approval_ref or action),
            action='GOV_BREAK_GLASS_USED',
            user_id=operator, user_name=operator,
            extra_data=payload))
    except Exception:  # noqa: BLE001 - 审计失败不阻断业务，但必须告警日志
        audited = False
    if not audited:
        # 兼容旧库 audit_logs 缺列（如 cascade_root_id）导致 AuditService 降级：
        # 用最小列直写，确保 break-glass 审计证据不丢失。
        try:
            from datetime import datetime as _dt
            ds.insert('audit_logs', {
                'object_type': 'governance_authorization',
                'object_id': str(change_code or approval_ref or action),
                'action': 'GOV_BREAK_GLASS_USED',
                'field_name': 'break_glass',
                'old_value': '',
                'new_value': action,
                'user_id': operator,
                'user_name': operator,
                'created_at': _dt.now().isoformat(timespec='seconds'),
                'extra_data': json.dumps(payload, ensure_ascii=False),
            })
            audited = True
        except Exception:  # noqa: BLE001
            logger.warning('记录 break-glass 审计失败: %s', action)
    if not audited:
        logger.warning('break-glass 审计未持久化（业务继续 fail-safe 记录告警）: %s', action)
    alert: Dict[str, Any] = {}
    try:
        from tools.lib.package_delivery_ops import map_package_delivery_event
        alert = map_package_delivery_event({
            'event': 'break_glass_used',
            'tenant_id': tenant_id,
            'env': target_env,
            'package_code': change_code,
            'detail': '%s by %s (%s)' % (
                action, operator, payload['reason']),
        })
    except Exception:  # noqa: BLE001 - 映射失败不阻断，保留 warning 日志
        alert = {}
    logger.warning('GOV_BREAK_GLASS_USED action=%s operator=%s alert=%s',
                   action, operator, alert or 'unmapped')
    return alert


def merge_approval_env(
    original: Optional[Mapping[str, str]],
    resolved: Mapping[str, Any],
) -> Optional[Dict[str, str]]:
    """把本次解析结果合并回原 approval_env 映射。

    - flag 关闭且原映射为 None 时保持 None（等价读取 os.environ 旧行为）；
    - 否则保留原映射的其余审批变量（如 migrate/prod-rollback 二次门禁），
      并写入服务端解析出的动作变量。
    """
    if (str(resolved.get('source') or '') == 'legacy_env'
            and original is None):
        return None
    merged: Dict[str, str] = {
        str(k): str(v) for k, v in dict(original or {}).items()}
    merged.update({
        str(k): str(v) for k, v in dict(
            resolved.get('approval_env') or {}).items()})
    return merged


def resolve_execution_approval(
    action: str,
    *,
    plan_hash: Optional[str] = None,
    approval_ref: Any = None,
    change_code: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
    data_source=None,
    tenant_id: Any = None,
    target_env: Optional[str] = None,
    actor: Any = None,
    reason: str = '',
    incident_ref: str = '',
    now: Any = None,
) -> Dict[str, Any]:
    """解析执行面有效授权并返回服务端构造的 ``approval_env`` 映射。

    返回字段：``source``（legacy_env/governance_approval/break_glass）、
    ``approval_env``、``approval_label``（账本 approval 字段标签）、
    ``approval_ref``/``approval_request_id``/``change_code``/``plan_hash``/
    ``break_glass``/``alert``。
    """
    env_var = release_gate.APPROVAL_ENV_VARS.get(action)
    if not env_var:
        exc = release_gate.ReleaseGateError(
            '[%s] 未登记的受治理审批动作（fail-closed）。' % action,
            action=action)
        exc.code = CHANGE_REQUIRED
        raise exc
    ds = data_source if data_source is not None else _meta_db()

    # 1) 控制面关闭：原样旧 env 审批路径（行为不变）
    if not control_plane_enabled(ds):
        release_gate.require_approval(action, env_var, env=env)
        return {
            'action': action,
            'env_var': env_var,
            'source': 'legacy_env',
            'approved': True,
            'break_glass': False,
            'approval_ref': None,
            'approval_request_id': None,
            'change_code': change_code,
            'plan_hash': plan_hash,
            'approval_env': {env_var: '1'},
            'approval_label': env_var,
            'break_glass_alert': None,
        }

    # 2) 控制面开启：控制面 approved 审批单优先
    now_iso = str(now or _utc_now())
    row, change = _load_approval_candidate(
        ds, approval_ref=approval_ref, change_code=change_code)
    ok, fail_code, fail_reason = _validate_approval(
        row, change, action=action, plan_hash=plan_hash,
        tenant_id=tenant_id, target_env=target_env, now_iso=now_iso)
    if ok:
        ref_id = str(row['id'])
        resolved_change = str(
            (change or {}).get('change_code') or change_code or '')
        return {
            'action': action,
            'env_var': env_var,
            'source': 'governance_approval',
            'approved': True,
            'break_glass': False,
            'approval_ref': ref_id,
            'approval_request_id': row['id'],
            'change_code': resolved_change or None,
            'plan_hash': row.get('plan_hash') or plan_hash,
            'tenant_id': row.get('tenant_id'),
            'target_env': row.get('env'),
            'approval_env': {env_var: '1'},
            'approval_label': 'governance:%s' % ref_id,
            'break_glass_alert': None,
        }
    # 2b) 策略 allow 自动通过（无审批单）的变更：按变更快照校验后放行
    if row is None and change is not None:
        auto_ok, _auto_code, _auto_reason = _validate_auto_approved_change(
            change, action=action, plan_hash=plan_hash,
            tenant_id=tenant_id, target_env=target_env)
        if auto_ok:
            resolved_change = str(change.get('change_code') or change_code or '')
            return {
                'action': action,
                'env_var': env_var,
                'source': 'governance_approval',
                'approved': True,
                'auto_approved': True,
                'break_glass': False,
                'approval_ref': None,
                'approval_request_id': None,
                'change_code': resolved_change or None,
                'plan_hash': change.get('plan_hash') or plan_hash,
                'tenant_id': change.get('tenant_id'),
                'target_env': change.get('env'),
                'approval_env': {env_var: '1'},
                'approval_label': 'governance:auto:%s' % resolved_change,
                'break_glass_alert': None,
            }

    # 3) break-glass：仅合法 env=1（记录审计 + 高优告警映射）
    if release_gate.env_approval_granted(action, env=env):
        operator = _operator_name(env, actor)
        alert = _record_break_glass(
            ds, action=action, env_var=env_var, operator=operator,
            reason=reason, incident_ref=incident_ref,
            change_code=change_code or (change or {}).get('change_code'),
            approval_ref=approval_ref, tenant_id=tenant_id,
            target_env=target_env, plan_hash=plan_hash)
        return {
            'action': action,
            'env_var': env_var,
            'source': 'break_glass',
            'approved': True,
            'break_glass': True,
            'approval_ref': None,
            'approval_request_id': None,
            'change_code': change_code or (change or {}).get('change_code'),
            'plan_hash': plan_hash,
            'tenant_id': tenant_id,
            'target_env': target_env,
            'approval_env': {env_var: '1'},
            'approval_label': 'break-glass:%s' % env_var,
            'break_glass_alert': alert or None,
        }

    # 4) 都无效：fail-closed
    detail = fail_reason
    if fail_code and fail_code != CHANGE_REQUIRED:
        detail = '%s: %s' % (fail_code, fail_reason)
    exc = release_gate.ReleaseGateError(
        '[%s] 控制面已启用，缺少有效审批（%s）：%s；请提交并审批对应变更'
        '（approval_ref/change_code），或设置 %s=1 走 break-glass。'
        % (action, CHANGE_REQUIRED, detail or '无有效审批单', env_var),
        action=action, env_var=env_var)
    exc.code = CHANGE_REQUIRED
    exc.reason_code = fail_code
    raise exc


__all__ = [
    'FLAG_NAME',
    'control_plane_enabled',
    'merge_approval_env',
    'resolve_execution_approval',
]
