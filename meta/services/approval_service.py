# -*- coding: utf-8 -*-
"""统一变更控制面：审批服务（ApprovalService，PR-1.1 / TG-1.1）。

边界（spec-saas-transport-agent-governance §4.3.3/§4.4.2/§6.4/§17.4）：
  · 词表/状态机/quorum/过期计算只引用 ``meta/core/approval_policy_contract.py``；
  · 服务层硬校验（RBAC 装饰器不豁免）：申请人≠审批人、Agent 不可审批、
    plan_hash 绑定、重复票（唯一键兜底）、过期 fail-closed、quorum 判定；
  · ``approval_decisions`` append-only（只 INSERT，不 UPDATE/DELETE）；
  · 审批通过/拒绝驱动 ``change_requests`` 状态迁移并写 ``GOV_*`` 审计。
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

from meta.core import approval_policy_contract as approval
from meta.core import governance_permissions_contract as gov_perm
from meta.core import policy_decision_contract as policy
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.change_control_contract import (
    CHANGE_INVALID,
    CHANGE_PLAN_MISMATCH,
    ChangeControlError,
    validate_transition as validate_change_transition,
)
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services.policy_decision_service import PolicyDecisionService

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'approval_request'
TABLE = 'governance_approval_requests'
DECISIONS_TABLE = 'governance_approval_decisions'
CHANGES_TABLE = 'governance_change_requests'

#: 服务层审批资格标记（RBAC 装饰器不豁免；Agent 永不通过）
_APPROVER_ROLE_MARKERS = (
    '*',
    gov_perm.PERMISSION_GOVERNANCE_APPROVE,
    'release_approver',
)


def _normalize_roles(actor_roles: Any) -> Tuple[str, ...]:
    if actor_roles in (None, ''):
        return ()
    if isinstance(actor_roles, (list, tuple, set, frozenset)):
        raw = ','.join(str(item or '') for item in actor_roles)
    else:
        raw = str(actor_roles)
    parts = [part.strip() for part in re.split(r'[,\s;]+', raw) if part.strip()]
    return tuple(dict.fromkeys(parts))


def _emit_governance_event(event: Mapping[str, Any], **kwargs: Any) -> None:
    try:
        from meta.core.governance_otel import record_governance_event
        record_governance_event(event, **kwargs)
    except Exception:  # noqa: BLE001 - 观测失败不阻断审批业务
        logger.debug('approval governance event emit failed', exc_info=True)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _is_unique_violation(exc: Exception) -> bool:
    text = str(exc).lower()
    return 'unique' in text or 'duplicate' in text or isinstance(
        exc, sqlite3.IntegrityError)


class ApprovalService:
    """审批单与审批决策（quorum/过期/职责分离，服务层硬校验）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------ 内部
    def _load_change(self, change_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(CHANGES_TABLE),
            (change_id,))
        if not rows:
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID, '变更请求不存在: %r' % (change_id,))
        return dict(rows[0])

    def _load_request_row(self, approval_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TABLE), (approval_id,))
        if not rows:
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID, '审批单不存在: %r' % (approval_id,))
        return dict(rows[0])

    def _decision_rows(self, approval_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE approval_request_id = ? ORDER BY id ASC'
            .format(DECISIONS_TABLE), (approval_id,))
        return [dict(row) for row in rows or ()]

    def _audit(self, object_id: Any, action: str, *,
               user_id: Any = None, user_name: Any = None,
               extra: Optional[Mapping[str, Any]] = None) -> None:
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type=OBJECT_TYPE, object_id=object_id, action=action,
                user_id=user_id, user_name=user_name,
                extra_data=dict(extra or {}))
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务
            pass

    def _request_dict(self, row: Mapping[str, Any], *,
                      include_decisions: bool = False) -> Dict[str, Any]:
        item = dict(row)
        if include_decisions:
            decisions = self._decision_rows(item.get('id'))
            item['decisions'] = decisions
            progress = self._approval_progress(item, decisions)
            item['approval_progress'] = progress
            item['next_actions'] = list(progress.get('next_actions') or ())
        return item

    def _approval_progress(
        self, row: Mapping[str, Any],
        decisions: Optional[List[Mapping[str, Any]]] = None,
        *,
        now: Any = None,
    ) -> Dict[str, Any]:
        """机器可读审批进度/下一步（待谁审批/缺几票/过期时间/补件要求）。"""
        decisions = decisions or []
        approve_count = sum(
            1 for item in decisions if item.get('decision') == 'approve')
        reject_count = sum(
            1 for item in decisions if item.get('decision') == 'reject')
        required = int(row.get('required_approvals') or 0)
        remaining = max(required - approve_count, 0)
        expires_at = row.get('expires_at')
        expired = approval.is_expired(expires_at, now=now)
        status = str(row.get('status') or '')
        blocking: List[str] = []
        supplementary: List[str] = []
        next_actions: List[str] = []
        if status == 'pending':
            if expired:
                blocking.append('approval_expired')
                supplementary.append('resubmit_expired_approval')
                next_actions.append('create_new_change')
            elif remaining > 0:
                blocking.append('quorum_not_met')
                supplementary.append(
                    'collect_%d_more_human_approval(s)' % remaining)
                next_actions.append('obtain_approval')
            else:
                next_actions.append('await_approval_decision')
            if not str(row.get('plan_hash') or '').strip():
                supplementary.append('bind_plan_hash')
                next_actions.append('bind_plan_hash')
        elif status == 'approved':
            next_actions.append('execute_change')
        elif status == 'rejected':
            blocking.append('approval_rejected')
            next_actions.append('create_new_change')
        elif status == 'expired':
            blocking.append('approval_expired')
            next_actions.append('create_new_change')
        elif status == 'cancelled':
            blocking.append('approval_cancelled')
            next_actions.append('create_new_change')
        pending_approver = {
            'approver_type': 'human',
            'eligible_role': 'release_approver',
            'required_permission': gov_perm.PERMISSION_GOVERNANCE_APPROVE,
            'excluded_principal': row.get('requested_by'),
            'agent_forbidden': True,
            'remaining_approvals': remaining,
            'expires_at': expires_at,
        }
        return {
            'approval_request_id': row.get('id'),
            'approval_status': status,
            'approve_count': approve_count,
            'reject_count': reject_count,
            'required_approvals': required,
            'required_percent': row.get('required_percent'),
            'remaining_approvals': remaining,
            'quorum_rule': row.get('quorum_rule'),
            'quorum_met': status == 'approved',
            'expires_at': expires_at,
            'expired': bool(expired),
            'requested_by': row.get('requested_by'),
            'pending_approver': pending_approver,
            'supplementary_requirements': supplementary,
            'blocking_reasons': blocking,
            'next_actions': next_actions,
        }

    # -------------------------------------------------------------- 审批资格
    def _directory_roles(self, approver_id: str) -> Tuple[str, ...]:
        """从既有用户/权限表解析审批人角色与权限码（不存在/停用/无权限 fail-closed）。"""
        identifier = str(approver_id or '').strip()
        if not identifier:
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID, '审批人不能为空')
        try:
            if identifier.isdigit():
                users = self.ds.query(
                    'SELECT id, username, status FROM users WHERE id = ?',
                    (int(identifier),))
            else:
                users = self.ds.query(
                    'SELECT id, username, status FROM users WHERE username = ?',
                    (identifier,))
        except Exception as exc:  # noqa: BLE001 - 目录不可用 fail-closed
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批人目录不可用，无法校验审批资格: %s' % exc) from exc
        if not users:
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批人不存在（需具备 governance:approve 权限的人类用户）: %s'
                % identifier)
        user = dict(users[0])
        status = str(user.get('status') or '').strip().lower()
        if status != 'active':
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批人已停用/非 active，禁止审批: %s（status=%s）'
                % (identifier, status or 'unknown'))
        user_id = user.get('id')
        codes: List[str] = []
        try:
            perm_rows = self.ds.query(
                'SELECT DISTINCT p.code AS code FROM user_permission_sets ups '
                'JOIN permission_set_permissions psp '
                'ON psp.permission_set_id = ups.permission_set_id '
                'AND COALESCE(psp.granted, 1) = 1 '
                'JOIN permissions p ON p.id = psp.permission_id '
                'WHERE ups.user_id = ?', (user_id,))
            codes.extend(str(dict(row).get('code') or '') for row in perm_rows or ())
            set_rows = self.ds.query(
                'SELECT DISTINCT ps.code AS code FROM user_permission_sets ups '
                'JOIN permission_sets ps ON ps.id = ups.permission_set_id '
                'WHERE ups.user_id = ?', (user_id,))
            codes.extend(str(dict(row).get('code') or '') for row in set_rows or ())
        except Exception as exc:  # noqa: BLE001 - 权限表不可用 fail-closed
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批人权限解析失败（fail-closed）: %s' % exc) from exc
        roles = tuple(code for code in codes if code.strip())
        if not any(marker in roles for marker in _APPROVER_ROLE_MARKERS):
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批人无 governance:approve 权限/ release_approver 角色: %s'
                % identifier)
        return roles

    def _validate_approver_authority(
        self, approver: str, actor_roles: Any) -> Tuple[str, ...]:
        """校验审批人资格：优先使用凭证角色/权限快照，否则回查用户目录。"""
        roles = _normalize_roles(actor_roles)
        if roles:
            if not any(marker in roles for marker in _APPROVER_ROLE_MARKERS):
                raise ApprovalPolicyError(
                    approval.APPROVAL_INVALID,
                    '审批人无 governance:approve 权限/ release_approver 角色: %s'
                    % approver)
            return roles
        return self._directory_roles(approver)

    # ------------------------------------------------------------------ 创建
    def create_request(
        self,
        change_id: Any,
        *,
        action: Any,
        requested_by: Optional[str] = None,
        quorum_rule: Optional[str] = None,
        required_approvals: Optional[int] = None,
        required_percent: Optional[int] = None,
        plan_hash: Optional[str] = None,
        ttl_hours: Optional[int] = None,
        policy_decision_id: Optional[int] = None,
        reason: str = '',
        now: Any = None,
    ) -> Dict[str, Any]:
        """创建（或复用未过期）审批单；固化 plan_hash 与策略推导 quorum。"""
        action_key = approval.validate_action(action)
        change = self._load_change(change_id)
        requester = str(
            requested_by or change.get('requested_by') or '').strip()
        if not requester:
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID, '审批单缺少申请人')
        if requester != str(change.get('requested_by') or ''):
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批单申请人必须与变更申请人一致')
        now_iso = str(now or _utc_now())

        # plan_hash 绑定：与变更 plan_hash 不一致直接拒绝
        change_plan = str(change.get('plan_hash') or '').strip()
        bound_plan = str(plan_hash or change_plan).strip()
        if plan_hash is not None and plan_hash != '':
            if change_plan and str(plan_hash).strip() != change_plan:
                raise ChangeControlError(
                    CHANGE_PLAN_MISMATCH,
                    '审批 plan_hash 与变更 plan_hash 不一致')
        else:
            bound_plan = change_plan or None

        derived = approval.required_quorum(
            change.get('risk_level') or 'low', change.get('env') or 'default')
        rule = quorum_rule if quorum_rule is not None else derived['quorum_rule']
        count = (required_approvals if required_approvals is not None
                 else derived['required_approvals'])
        percent = (required_percent if required_percent is not None
                   else derived.get('required_percent'))
        config = approval.validate_quorum(rule, count, percent)
        # 高风险最低票数不可被客户端下调（服务层硬校验）
        if int(derived['required_approvals']) >= 2:
            if config['quorum_rule'] != 'all_of' \
                    or int(config['required_approvals']) < int(
                        derived['required_approvals']):
                raise ApprovalPolicyError(
                    approval.APPROVAL_INVALID,
                    '高风险变更必须 all_of 且至少 %s 票'
                    % derived['required_approvals'])

        # 复用未过期的同动作 pending 审批单
        existing_rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_request_id = ? AND action = ? '
            "AND status = 'pending' ORDER BY id DESC".format(TABLE),
            (change_id, action_key))
        for existing in existing_rows or ():
            existing_plan = str(existing.get('plan_hash') or '') or None
            if existing_plan != bound_plan:
                continue
            if approval.is_expired(existing.get('expires_at'), now=now_iso):
                self._mark_expired(existing['id'], now_iso)
                continue
            reused = self._request_dict(existing, include_decisions=True)
            reused['created'] = False
            if change.get('approval_request_id') != existing['id']:
                self.ds.execute(
                    'UPDATE {0} SET approval_request_id = ?, updated_at = ? '
                    'WHERE id = ?'.format(CHANGES_TABLE),
                    (existing['id'], now_iso, change_id))
            return reused

        expires_at = approval.expires_at_for(
            ({'ttl_hours': ttl_hours} if ttl_hours is not None
             else {'risk_level': change.get('risk_level') or 'low'}),
            now=now_iso)
        row = {
            'change_request_id': int(change_id),
            'action': action_key,
            'tenant_id': int(change.get('tenant_id') or 0),
            'env': str(change.get('env') or 'default'),
            'quorum_rule': config['quorum_rule'],
            'required_approvals': int(config['required_approvals']),
            'required_percent': config['required_percent'],
            'plan_hash': bound_plan,
            'status': 'pending',
            'requested_by': requester,
            'requested_at': now_iso,
            'expires_at': expires_at,
            'decided_at': None,
            'updated_at': now_iso,
            'policy_decision_id': policy_decision_id,
            'reason': str(reason or '')[:500],
        }
        try:
            with self.ds.transaction():
                approval_id = self.ds.insert(TABLE, row)
                self.ds.execute(
                    'UPDATE {0} SET approval_request_id = ?, updated_at = ? '
                    'WHERE id = ?'.format(CHANGES_TABLE),
                    (approval_id, now_iso, change_id))
        except Exception as exc:  # noqa: BLE001
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批单创建失败: %s' % exc) from exc
        created = self._request_dict(
            self._load_request_row(approval_id), include_decisions=True)
        created['created'] = True
        self._audit(approval_id, 'GOV_APPROVAL_REQUESTED', user_id=requester,
                    user_name=requester, extra={
                        'approval_request_id': approval_id,
                        'change_request_id': int(change_id),
                        'action': action_key,
                        'quorum_rule': config['quorum_rule'],
                        'required_approvals': config['required_approvals'],
                        'expires_at': expires_at,
                    })
        return created

    # ------------------------------------------------------------------ 查询
    def get_request(self, approval_id: Any, *,
                    tenant_id: Optional[int] = None) -> Dict[str, Any]:
        row = self._load_request_row(approval_id)
        if tenant_id is not None and int(row.get('tenant_id') or 0) != int(
                tenant_id):
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID, '审批单不存在或无权限')
        return self._request_dict(row, include_decisions=True)

    def list_requests(
        self,
        *,
        status: Optional[str] = None,
        tenant_id: Optional[int] = None,
        env: Optional[str] = None,
        assignee: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if status is not None:
            status_text = str(status).strip()
            if status_text not in approval.APPROVAL_STATUSES:
                raise ApprovalPolicyError(
                    approval.APPROVAL_INVALID, '审批状态非法: %r' % (status,))
            clauses.append('status = ?')
            params.append(status_text)
        if tenant_id is not None:
            clauses.append('tenant_id = ?')
            params.append(int(tenant_id))
        if env is not None:
            clauses.append('env = ?')
            params.append(str(env))
        if assignee is not None:
            clauses.append(
                "(status = 'pending' OR id IN (SELECT approval_request_id "
                'FROM {0} WHERE approver_id = ?))'.format(DECISIONS_TABLE))
            params.append(str(assignee))
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        try:
            size = max(1, min(int(limit), 500))
            start = max(0, int(offset))
        except (TypeError, ValueError):
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID, '分页参数非法')
        sql = ('SELECT * FROM {0}{1} ORDER BY id DESC LIMIT ? OFFSET ?'
               .format(TABLE, where))
        rows = self.ds.query(sql, tuple(params + [size, start]))
        return [self._request_dict(row) for row in rows or ()]

    def evaluate_quorum(self, approval_id: Any) -> Dict[str, Any]:
        row = self._load_request_row(approval_id)
        decisions = self._decision_rows(approval_id)
        approve_count = sum(
            1 for item in decisions if item.get('decision') == 'approve')
        reject_count = sum(
            1 for item in decisions if item.get('decision') == 'reject')
        met = approval.quorum_met(
            row.get('quorum_rule'), int(row.get('required_approvals') or 0),
            approve_count, reject_count,
            required_percent=row.get('required_percent'),
            total_approvers=approve_count + reject_count)
        return {
            'approval_request_id': row['id'],
            'status': row.get('status'),
            'quorum_rule': row.get('quorum_rule'),
            'required_approvals': int(row.get('required_approvals') or 0),
            'required_percent': row.get('required_percent'),
            'approve_count': approve_count,
            'reject_count': reject_count,
            'quorum_met': bool(met),
        }

    # ------------------------------------------------------------------ 过期
    def _mark_expired(self, approval_id: Any, now_iso: str) -> bool:
        approval.validate_transition('pending', 'expired')
        cursor = self.ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ? '
            "AND status = 'pending'".format(TABLE),
            ('expired', now_iso, approval_id))
        changed = getattr(cursor, 'rowcount', 1)
        if changed is not None and int(changed) == 0:
            return False
        self._audit(approval_id, 'GOV_APPROVAL_EXPIRED', extra={
            'approval_request_id': approval_id,
            'status': 'expired',
        })
        return True

    def expire_stale(
        self, *, now: Any = None, tenant_id: Optional[int] = None,
        env: Optional[str] = None,
    ) -> List[int]:
        """把已过期的 pending 审批单转 expired（幂等）；返回本次过期 id 列表。"""
        now_iso = str(now or _utc_now())
        clauses = ["status = 'pending'", 'expires_at IS NOT NULL']
        params: List[Any] = []
        if tenant_id is not None:
            clauses.append('tenant_id = ?')
            params.append(int(tenant_id))
        if env not in (None, ''):
            clauses.append('env = ?')
            params.append(str(env))
        rows = self.ds.query(
            'SELECT id, expires_at, tenant_id, env FROM {0} WHERE {1}'
            .format(TABLE, ' AND '.join(clauses)), tuple(params))
        expired: List[int] = []
        for row in rows or ():
            if approval.is_expired(row.get('expires_at'), now=now_iso):
                if self._mark_expired(row['id'], now_iso):
                    expired.append(int(row['id']))
        return expired

    def run_expire_stale(
        self, *, now: Any = None, tenant_id: Optional[int] = None,
        env: Optional[str] = None,
    ) -> Dict[str, Any]:
        """运营批量处置过期审批（幂等 + 告警形状 + 可观测 + 失败告警）。"""
        now_iso = str(now or _utc_now())
        alerts: List[Dict[str, Any]] = []
        try:
            expired = self.expire_stale(
                now=now_iso, tenant_id=tenant_id, env=env)
        except Exception as exc:  # noqa: BLE001 - 批处理失败必须告警且可观测
            logger.warning('expire_stale batch failed: %s', exc, exc_info=True)
            alert: Dict[str, Any] = {}
            try:
                from tools.lib.package_delivery_ops import (
                    map_package_delivery_event)
                alert = map_package_delivery_event({
                    'event': 'approval_expire_failed',
                    'tenant_id': tenant_id,
                    'env': env,
                    'detail': str(exc)[:200],
                })
                alerts.append(alert)
            except Exception:  # noqa: BLE001
                alert = {}
            _emit_governance_event({
                'event': 'approval_expire_failed',
                'tenant_id': tenant_id,
                'env': env,
                'outcome': 'failed',
                'error_code': 'APPROVAL_EXPIRE_FAILED',
            })
            return {
                'ok': False,
                'evaluated_at': now_iso,
                'expired_ids': [],
                'expired_count': 0,
                'alerts': alerts,
                'error': str(exc),
            }
        # 逐单生成告警形状（复用既有 ops 告警形状，不新造阈值）
        rows_by_id: Dict[int, Dict[str, Any]] = {}
        try:
            from tools.lib.package_delivery_ops import map_package_delivery_event
            for approval_id in expired:
                try:
                    row = self._load_request_row(approval_id)
                except Exception:  # noqa: BLE001
                    row = {'id': approval_id}
                rows_by_id[int(approval_id)] = row
                alerts.append(map_package_delivery_event({
                    'event': 'approval_expired',
                    'tenant_id': row.get('tenant_id'),
                    'env': row.get('env'),
                    'detail': 'approval_request_id=%s action=%s expires_at=%s'
                              % (approval_id, row.get('action'),
                                 row.get('expires_at')),
                }))
        except Exception:  # noqa: BLE001 - 告警映射失败不阻断处置
            logger.debug('approval_expired alert mapping failed', exc_info=True)
        if expired:
            self._audit(expired[0], 'GOV_APPROVAL_EXPIRE_BATCH', extra={
                'expired_ids': expired,
                'expired_count': len(expired),
                'evaluated_at': now_iso,
                'tenant_id': tenant_id,
                'env': env,
            })
            _emit_governance_event({
                'event': 'approval_expired',
                'tenant_id': tenant_id,
                'env': env,
                'approval_ref': ','.join(str(item) for item in expired)[:256],
                'outcome': 'expired',
            })
        return {
            'ok': True,
            'evaluated_at': now_iso,
            'expired_ids': [int(item) for item in expired],
            'expired_count': len(expired),
            'alerts': alerts,
            'error': None,
        }

    def cancel_pending_for_change(self, change_id: Any, *,
                                  now: Any = None) -> List[int]:
        """变更取消时把其 pending 审批单转 cancelled；返回取消 id 列表。"""
        now_iso = str(now or _utc_now())
        rows = self.ds.query(
            'SELECT id FROM {0} WHERE change_request_id = ? '
            "AND status = 'pending'".format(TABLE), (change_id,))
        cancelled: List[int] = []
        for row in rows or ():
            approval.validate_transition('pending', 'cancelled')
            self.ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ? '
                "AND status = 'pending'".format(TABLE),
                ('cancelled', now_iso, row['id']))
            self._audit(row['id'], 'GOV_APPROVAL_CANCELLED', extra={
                'approval_request_id': row['id'],
                'change_request_id': int(change_id),
                'status': 'cancelled',
            })
            cancelled.append(int(row['id']))
        return cancelled

    # ------------------------------------------------------------------ 决策
    def decide(
        self,
        approval_id: Any,
        *,
        actor_id: Any,
        decision: Any,
        comment: str = '',
        actor_roles: Any = '',
        principal_type: Optional[str] = None,
        actor_type: Optional[str] = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        """记录审批票并驱动 quorum/变更状态迁移（职责分离硬校验）。"""
        now_iso = str(now or _utc_now())
        approver = str(actor_id or '').strip()
        ptype = str(
            principal_type or actor_type
            or ('agent' if approver.lower().startswith('agent:') else 'user')
        ).strip().lower()
        row = self._load_request_row(approval_id)
        change = self._load_change(row['change_request_id'])

        # 1) 职责分离 / Agent 不可审批 / decision 合法性（零写入拒绝）
        decision_value = approval.validate_decision(
            decision, approver_id=approver,
            requested_by=row.get('requested_by') or change.get('requested_by'),
            principal_type=ptype)

        # 2) 重复票优先
        existing = self._decision_rows(approval_id)
        if any(str(item.get('approver_id')) == approver for item in existing):
            raise ApprovalPolicyError(
                approval.APPROVAL_DUPLICATE_DECISION,
                '同一审批人不可重复决策: %s' % approver)

        # 3) 审批单/变更状态校验
        if row.get('status') != 'pending':
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '审批单已终结，不可再决策: %s' % row.get('status'))
        if change.get('status') != 'submitted':
            raise ApprovalPolicyError(
                approval.APPROVAL_INVALID,
                '变更状态不允许审批: %s' % change.get('status'))

        # 4) 过期 fail-closed（写 expired 状态但不写审批票）
        if approval.is_expired(row.get('expires_at'), now=now_iso):
            self._mark_expired(approval_id, now_iso)
            raise ApprovalPolicyError(
                approval.APPROVAL_EXPIRED, '审批单已过期: %s' % approval_id)

        # 5) plan_hash 绑定校验
        req_plan = str(row.get('plan_hash') or '').strip()
        change_plan = str(change.get('plan_hash') or '').strip()
        if (req_plan or change_plan) and req_plan != change_plan:
            raise ChangeControlError(
                CHANGE_PLAN_MISMATCH, '审批单 plan_hash 与变更不一致')

        # 6) 审批人资格（角色/权限/用户目录：不存在/停用/无权限 fail-closed）
        resolved_roles = self._validate_approver_authority(
            approver, actor_roles)

        # 6b) 审批动作本身的策略决定（主体/禁止类校验；deny 即拒绝）
        policy_result = PolicyDecisionService(self.ds).evaluate(
            {'type': ptype, 'id': approver, 'status': 'active'},
            'approve',
            {'type': 'approval_request', 'id': str(approval_id)},
            tenant_id=row.get('tenant_id'),
            env=row.get('env'),
            risk_level=change.get('risk_level') or 'low',
            target_count=1,
            change_request_id=change['id'],
            now=now_iso)
        if policy_result.get('effect') == 'deny':
            raise PolicyDecisionError(
                policy.POLICY_DENIED,
                '策略拒绝该审批动作: %s'
                % ','.join(policy_result.get('reason_codes') or ()))

        roles_text = ','.join(resolved_roles)[:200]

        approve_count = sum(
            1 for item in existing if item.get('decision') == 'approve')
        reject_count = sum(
            1 for item in existing if item.get('decision') == 'reject')
        if decision_value == 'approve':
            approve_count += 1
        else:
            reject_count += 1

        if decision_value == 'reject':
            new_status = 'rejected'
        else:
            met = approval.quorum_met(
                row.get('quorum_rule'),
                int(row.get('required_approvals') or 0),
                approve_count, reject_count,
                required_percent=row.get('required_percent'),
                total_approvers=approve_count + reject_count)
            new_status = 'approved' if met else 'pending'

        try:
            with self.ds.transaction():
                decision_row = {
                    'approval_request_id': int(approval_id),
                    'approver_id': approver[:64],
                    'approver_roles': roles_text,
                    'decision': decision_value,
                    'comment': str(comment or '')[:500],
                    'policy_decision_id': policy_result.get('id'),
                    'created_at': now_iso,
                }
                decision_id = self.ds.insert(DECISIONS_TABLE, decision_row)
                if new_status != 'pending':
                    approval.validate_transition('pending', new_status)
                    self.ds.execute(
                        'UPDATE {0} SET status = ?, decided_at = ?, updated_at = ? '
                        'WHERE id = ?'.format(TABLE),
                        (new_status, now_iso, now_iso, approval_id))
                    change_target = ('approved' if new_status == 'approved'
                                     else 'rejected')
                    validate_change_transition(change['status'], change_target)
                    self.ds.execute(
                        'UPDATE {0} SET status = ?, decided_at = ?, updated_at = ? '
                        'WHERE id = ?'.format(CHANGES_TABLE),
                        (change_target, now_iso, now_iso, change['id']))
        except Exception as exc:  # noqa: BLE001
            if _is_unique_violation(exc):
                raise ApprovalPolicyError(
                    approval.APPROVAL_DUPLICATE_DECISION,
                    '同一审批人不可重复决策: %s' % approver) from exc
            raise
        decision_record = {
            'id': decision_id,
            'approval_request_id': int(approval_id),
            'approver_id': approver[:64],
            'approver_roles': roles_text,
            'decision': decision_value,
            'comment': str(comment or '')[:500],
            'policy_decision_id': policy_result.get('id'),
            'created_at': now_iso,
        }
        quorum = {
            'approval_request_id': int(approval_id),
            'status': new_status,
            'quorum_rule': row.get('quorum_rule'),
            'required_approvals': int(row.get('required_approvals') or 0),
            'required_percent': row.get('required_percent'),
            'approve_count': approve_count,
            'reject_count': reject_count,
            'quorum_met': new_status == 'approved',
        }
        self._audit(approval_id, 'GOV_APPROVAL_DECISION', user_id=approver,
                    user_name=approver, extra={
                        'approval_request_id': int(approval_id),
                        'change_request_id': change['id'],
                        'approver_id': approver,
                        'decision': decision_value,
                        'approval_status': new_status,
                        'policy_decision_id': policy_result.get('id'),
                    })
        if new_status in ('approved', 'rejected'):
            self._audit(
                approval_id, 'GOV_APPROVAL_%s' % new_status.upper(),
                user_id=approver, user_name=approver, extra={
                    'approval_request_id': int(approval_id),
                    'change_request_id': change['id'],
                    'approval_status': new_status,
                    'change_status': new_status,
                })
        duration_ms = None
        try:
            requested_at = str(row.get('requested_at') or '').strip()
            if requested_at:
                from meta.core.approval_policy_contract import _parse_now
                duration_ms = max(
                    0.0,
                    (_parse_now(now_iso) - _parse_now(requested_at))
                    .total_seconds() * 1000)
        except Exception:  # noqa: BLE001 - 时延观测失败不影响审批结果
            duration_ms = None
        _emit_governance_event({
            'event': 'approval_decided',
            'approval_ref': str(approval_id),
            'change_id': change.get('change_code'),
            'tenant_id': row.get('tenant_id'),
            'env': row.get('env'),
            'outcome': decision_value,
            'policy_version': policy_result.get('policy_version'),
            'effect_kind': change.get('effect_kind') or change.get('change_type'),
            'agent_id': approver if ptype == 'agent' else None,
        }, duration_ms=duration_ms)
        return {
            'approval_request_id': int(approval_id),
            'change_request_id': int(change['id']),
            'decision': decision_record,
            'quorum': quorum,
            'approval_status': new_status,
            'change_status': new_status if new_status != 'pending' else 'submitted',
            'policy_decision': policy_result,
            'approval': self._request_dict(
                self._load_request_row(approval_id), include_decisions=True),
            'approval_progress': self._approval_progress(
                self._load_request_row(approval_id),
                self._decision_rows(approval_id), now=now_iso),
        }


def get_approval_service() -> ApprovalService:
    return ApprovalService()


__all__ = [
    'ApprovalService',
    'ApprovalPolicyError',
    'get_approval_service',
    'OBJECT_TYPE',
    'TABLE',
    'DECISIONS_TABLE',
]
