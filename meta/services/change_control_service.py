# -*- coding: utf-8 -*-
"""统一变更控制面：变更服务（ChangeControlService，PR-1.1 / TG-1.1）。

边界（spec-saas-transport-agent-governance §4.3.1–§4.3.2/§4.4.1/§5/§17.4）：
  · 只做编排/索引投影：表只存引用、hash、白名单摘要，不存配置 payload/密钥；
  · 词表/状态机/载荷校验只引用 ``meta/core/change_control_contract.py``；
  · 受保护动作经 ``PolicyDecisionService`` 评估（deny 零写入）；需要审批时
    由 ``ApprovalService`` 创建/复用审批单并驱动状态迁移；
  · 幂等：``request_idempotency_key``/``execute_idempotency_key`` 同租户唯一，
    重复 execute 返回同一结果；同 (tenant, env, package_code) 不允许并发 applying；
  · 执行面适配：PR-1.2 在 ``_apply_target`` 中接入既有 plan/apply/install/seed/flag；
    PR-1.1 基座默认记录控制面结果引用（不改业务数据、不复制执行逻辑）。
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from meta.core import approval_policy_contract as approval_policy
from meta.core import change_control_contract as cc
from meta.core import policy_decision_contract as policy
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.change_control_contract import ChangeControlError
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services.approval_service import ApprovalService
from meta.services.policy_decision_service import PolicyDecisionService

OBJECT_TYPE = 'change_request'
TABLE = 'governance_change_requests'
TARGETS_TABLE = 'governance_change_request_targets'
FLAG_NAME = 'ENABLE_CHANGE_CONTROL_PLANE'

_RISK_RANK = {'low': 0, 'medium': 1, 'high': 2, 'critical': 3}

_PUBLIC_CHANGE_FIELDS = (
    'id', 'change_code', 'change_type', 'title', 'publisher', 'namespace',
    'package_code', 'package_version', 'artifact_sha256', 'plan_hash',
    'risk_level', 'status', 'tenant_id', 'env', 'requested_by',
    'requested_by_type', 'source_system', 'external_ref',
    'approval_request_id', 'rollout_plan_id', 'created_at', 'submitted_at',
    'decided_at', 'finished_at', 'updated_at',
)

_TARGET_FIELDS = (
    'id', 'change_request_id', 'tenant_id', 'env', 'ring_code', 'status',
    'package_deployment_id', 'seed_deployment_id', 'installation_id',
    'release_id', 'result_ref', 'rollout_step_id', 'error_code',
    'error_summary', 'started_at', 'finished_at',
)

_CHANGE_ACTIONS = {
    'config_package': 'apply.config_package',
    'extension_package': 'apply.extension_package',
    'seed': 'apply.seed',
    'feature_flag': 'flag.set',
    'migration': 'migration',
    'code_release': 'release',
    'config_apply': 'config.apply',
}

#: change_type → release_gate.APPROVAL_ENV_VARS 的 action key（owner 校验）
_APPROVAL_ACTIONS = {
    'config_package': 'config-apply',
    'extension_package': 'package-install',
    'seed': 'seed-apply',
    'feature_flag': 'config-apply',
    'migration': 'migrate',
    'code_release': 'prod-deploy',
    'config_apply': 'config-apply',
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _actor_fields(
    actor: Any,
    *,
    default_id: str = '',
    default_type: str = 'user',
) -> Tuple[str, str]:
    if isinstance(actor, Mapping):
        actor_id = (
            actor.get('id') or actor.get('user_id')
            or actor.get('username') or actor.get('code') or default_id)
        actor_type = (
            actor.get('type') or actor.get('principal_type')
            or default_type)
        return str(actor_id or '').strip(), str(actor_type or 'user').strip().lower()
    if actor is not None and str(actor).strip():
        return str(actor).strip(), default_type
    return str(default_id or '').strip(), default_type


def _summary_to_jsonable(summary: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    if not summary:
        return {'components': [], 'totals': {}}
    components = []
    for item in summary.get('components') or ():
        components.append(dict(item))
    return {
        'components': components,
        'totals': dict(summary.get('totals') or {}),
    }


def _compute_plan_hash(normalized: Mapping[str, Any],
                       targets: Sequence[Mapping[str, Any]],
                       summary_obj: Mapping[str, Any]) -> str:
    basis = {
        'change_type': normalized.get('change_type'),
        'publisher': normalized.get('publisher'),
        'namespace': normalized.get('namespace'),
        'package_code': normalized.get('package_code'),
        'package_version': normalized.get('package_version'),
        'artifact_sha256': normalized.get('artifact_sha256'),
        'tenant_id': normalized.get('tenant_id'),
        'env': normalized.get('env'),
        'targets': [
            [target.get('tenant_id'), target.get('env'), target.get('ring_code')]
            for target in targets],
        'plan_summary': summary_obj,
    }
    raw = json.dumps(basis, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _derive_risk_level(normalized: Mapping[str, Any],
                       targets: Sequence[Mapping[str, Any]],
                       summary_obj: Mapping[str, Any]) -> str:
    """由服务端策略计算风险等级（不接受客户端直填）。"""
    risk = 'low'
    env = str(normalized.get('env') or '').lower()
    change_type = str(normalized.get('change_type') or '')
    if env == 'production':
        risk = 'medium'
    if change_type in ('migration', 'code_release'):
        risk = 'critical' if env == 'production' else 'high'
    if len(targets) > policy.CROSS_TENANT_BATCH_THRESHOLD:
        risk = 'high'
    totals = summary_obj.get('totals') or {}
    if any(int(totals.get(key) or 0) > 0
           for key in ('revert', 'delete', 'manual_merge')):
        if _RISK_RANK['high'] > _RISK_RANK[risk]:
            risk = 'high'
    return risk


def _change_action(change_type: Any) -> str:
    return _CHANGE_ACTIONS.get(str(change_type or ''), 'apply')


def _approval_action(change_type: Any) -> str:
    key = _APPROVAL_ACTIONS.get(str(change_type or ''), 'config-apply')
    return approval_policy.validate_action(key)


def _json_loads(raw: Any, default: Any) -> Any:
    if raw in (None, ''):
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return default


class ChangeControlService:
    """统一变更请求的创建/提交/执行/取消/回滚与查询（薄控制面）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------ flag
    def is_enabled(self, env: Optional[Mapping[str, str]] = None) -> bool:
        """控制面总开关（发布列车 flag 通道；默认 off/fail-closed）。"""
        from meta.core import feature_flags
        if env is None:
            env = os.environ
        try:
            overrides = feature_flags.load_feature_flag_overrides(self.ds)
        except Exception:  # noqa: BLE001 - 表不可用按默认关闭
            overrides = {}
        return bool(feature_flags.resolve_release_flag(
            FLAG_NAME, overrides=overrides, env=env))

    # ------------------------------------------------------------------ 内部
    def _audit(self, change_code: Any, action: str, *,
               actor_id: Any = None, actor_name: Any = None,
               extra: Optional[Mapping[str, Any]] = None) -> None:
        try:
            from meta.core.audit_service import AuditService
            payload = {'change_code': change_code}
            payload.update(dict(extra or {}))
            AuditService(self.ds).log(
                object_type=OBJECT_TYPE, object_id=change_code, action=action,
                user_id=actor_id, user_name=actor_name or actor_id,
                extra_data=payload)
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务
            pass

    def _load_change_row(self, code: Any, *, tenant_id: Optional[int] = None
                         ) -> Dict[str, Any]:
        code_text = str(code or '').strip()
        if not code_text:
            raise ChangeControlError(cc.CHANGE_INVALID, 'change_code 不能为空')
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_code = ?'.format(TABLE),
            (code_text,))
        if not rows:
            raise ChangeControlError(
                cc.CHANGE_INVALID, '变更请求不存在: %s' % code_text)
        row = dict(rows[0])
        if tenant_id is not None and int(row.get('tenant_id') or 0) != int(
                tenant_id):
            raise ChangeControlError(
                cc.CHANGE_INVALID, '变更请求不存在或无权限: %s' % code_text)
        return row

    def _change_dict(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        item = {key: row.get(key) for key in _PUBLIC_CHANGE_FIELDS}
        item['plan_summary'] = _json_loads(
            row.get('plan_summary_json'), {'components': [], 'totals': {}})
        return item

    def _target_dict(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        return {key: row.get(key) for key in _TARGET_FIELDS}

    def _targets_for(self, change_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_request_id = ? ORDER BY id ASC'
            .format(TARGETS_TABLE), (change_id,))
        return [dict(row) for row in rows or ()]

    def _idempotency_matches(
        self,
        existing: Mapping[str, Any],
        normalized: Mapping[str, Any],
        plan_hash: Optional[str],
        targets: Sequence[Mapping[str, Any]],
    ) -> bool:
        for key in ('change_type', 'env', 'title', 'package_code',
                    'package_version', 'artifact_sha256'):
            if str(existing.get(key) or '') != str(normalized.get(key) or ''):
                return False
        if str(existing.get('plan_hash') or '') != str(plan_hash or ''):
            return False
        existing_targets = self._targets_for(existing['id'])
        expected = sorted(
            (int(t.get('tenant_id') or 0), str(t.get('env') or ''),
             str(t.get('ring_code') or ''))
            for t in targets)
        actual = sorted(
            (int(t.get('tenant_id') or 0), str(t.get('env') or ''),
             str(t.get('ring_code') or ''))
            for t in existing_targets)
        return expected == actual

    # ------------------------------------------------------------------ 预演
    def plan_change(self, payload: Any) -> Dict[str, Any]:
        """预演（零写入）：校验载荷、计算 plan_hash/risk_level 与策略预览。"""
        normalized = cc.validate_change_payload(payload)
        targets = normalized.get('targets') or (
            {'tenant_id': normalized['tenant_id'],
             'env': normalized['env'], 'ring_code': None},
        )
        summary_obj = _summary_to_jsonable(normalized.get('plan_summary'))
        risk_level = _derive_risk_level(normalized, targets, summary_obj)
        plan_hash = normalized.get('plan_hash') or _compute_plan_hash(
            normalized, targets, summary_obj)
        preview = policy.evaluate_builtin(
            {'type': normalized['requested_by_type'],
             'id': normalized['requested_by'], 'status': 'active'},
            _change_action(normalized['change_type']),
            {'type': 'change_request'},
            env=normalized['env'], risk_level=risk_level,
            target_count=len(targets))
        return {
            'change_type': normalized['change_type'],
            'plan_hash': plan_hash,
            'plan_summary': summary_obj,
            'risk_level': risk_level,
            'targets': [dict(target) for target in targets],
            'policy_preview': {
                'effect': preview.get('effect'),
                'reason_codes': list(preview.get('reason_codes') or ()),
                'obligations': dict(preview.get('obligations') or {}),
                'engine': preview.get('engine'),
                'policy_set_version': preview.get('policy_set_version'),
            },
        }

    # ------------------------------------------------------------------ 创建
    def create_change(
        self,
        payload: Any,
        actor: Any = None,
        *,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """创建 change（draft）；校验白名单载荷、计算风险、幂等键收敛。"""
        data = dict(payload or {}) if isinstance(payload, Mapping) else payload
        if isinstance(data, dict) and actor is not None:
            actor_id, actor_type = _actor_fields(actor)
            if not data.get('requested_by') and actor_id:
                data['requested_by'] = actor_id
            if not data.get('requested_by_type') and actor_type:
                data['requested_by_type'] = actor_type
        normalized = cc.validate_change_payload(data)
        targets = normalized.get('targets') or (
            {'tenant_id': normalized['tenant_id'],
             'env': normalized['env'], 'ring_code': None},
        )
        summary_obj = _summary_to_jsonable(normalized.get('plan_summary'))
        risk_level = _derive_risk_level(normalized, targets, summary_obj)
        plan_hash = normalized.get('plan_hash') or _compute_plan_hash(
            normalized, targets, summary_obj)
        key = str(idempotency_key or '').strip() or None
        if key:
            existing_rows = self.ds.query(
                'SELECT * FROM {0} WHERE tenant_id = ? '
                'AND request_idempotency_key = ?'.format(TABLE),
                (int(normalized['tenant_id']), key))
            if existing_rows:
                existing = dict(existing_rows[0])
                if not self._idempotency_matches(
                        existing, normalized, plan_hash, targets):
                    raise ChangeControlError(
                        cc.CHANGE_IDEMPOTENCY_CONFLICT,
                        '相同 Idempotency-Key 对应不同请求体')
                result = self.get_change(
                    existing['change_code'], tenant_id=None)
                result['idempotent'] = True
                return result
        now = _utc_now()
        change_code = None
        for _ in range(5):
            candidate = cc.new_change_code(normalized['env'])
            if not self.ds.query(
                    'SELECT 1 FROM {0} WHERE change_code = ?'.format(TABLE),
                    (candidate,)):
                change_code = candidate
                break
        if not change_code:
            raise ChangeControlError(cc.CHANGE_INVALID, '无法生成唯一 change_code')
        change_row = {
            'change_code': change_code,
            'change_type': normalized['change_type'],
            'title': normalized['title'],
            'publisher': normalized.get('publisher'),
            'namespace': normalized.get('namespace'),
            'package_code': normalized.get('package_code'),
            'package_version': normalized.get('package_version'),
            'artifact_sha256': normalized.get('artifact_sha256'),
            'plan_hash': plan_hash,
            'plan_summary_json': json.dumps(summary_obj, ensure_ascii=False),
            'risk_level': risk_level,
            'status': 'draft',
            'tenant_id': int(normalized['tenant_id']),
            'env': normalized['env'],
            'requested_by': normalized['requested_by'],
            'requested_by_type': normalized['requested_by_type'],
            'source_system': normalized.get('source_system'),
            'external_ref': normalized.get('external_ref'),
            'created_at': now,
            'updated_at': now,
            'request_idempotency_key': key,
        }
        try:
            with self.ds.transaction():
                change_id = self.ds.insert(TABLE, change_row)
                for target in targets:
                    self.ds.insert(TARGETS_TABLE, {
                        'change_request_id': change_id,
                        'tenant_id': int(target['tenant_id']),
                        'env': target['env'],
                        'ring_code': target.get('ring_code'),
                        'status': 'pending',
                    })
        except Exception as exc:  # noqa: BLE001
            if key and (isinstance(exc, sqlite3.IntegrityError)
                        or 'unique' in str(exc).lower()):
                existing_rows = self.ds.query(
                    'SELECT * FROM {0} WHERE tenant_id = ? '
                    'AND request_idempotency_key = ?'.format(TABLE),
                    (int(normalized['tenant_id']), key))
                if existing_rows:
                    existing = dict(existing_rows[0])
                    if not self._idempotency_matches(
                            existing, normalized, plan_hash, targets):
                        raise ChangeControlError(
                            cc.CHANGE_IDEMPOTENCY_CONFLICT,
                            '相同 Idempotency-Key 对应不同请求体') from exc
                    result = self.get_change(existing['change_code'])
                    result['idempotent'] = True
                    return result
            raise ChangeControlError(
                cc.CHANGE_INVALID, '变更创建失败: %s' % exc) from exc
        self._audit(change_code, 'GOV_CHANGE_CREATED',
                    actor_id=normalized['requested_by'],
                    extra={
                        'change_type': normalized['change_type'],
                        'status': 'draft',
                        'tenant_id': int(normalized['tenant_id']),
                        'env': normalized['env'],
                        'risk_level': risk_level,
                        'target_count': len(targets),
                    })
        return self.get_change(change_code, tenant_id=None)

    # ------------------------------------------------------------------ 提交
    def submit_change(
        self,
        code: Any,
        *,
        actor: Any = None,
        comment: Optional[str] = None,
        tenant_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """提交 draft 变更：策略评估 → 需审批则创建审批单 / allow 则 approved。"""
        row = self._load_change_row(code, tenant_id=tenant_id)
        if row.get('status') != 'draft':
            raise ChangeControlError(
                cc.CHANGE_INVALID_TRANSITION,
                '仅 draft 可提交，当前状态: %s' % row.get('status'))
        cc.validate_transition('draft', 'submitted')
        now = _utc_now()
        self.ds.execute(
            'UPDATE {0} SET status = ?, submitted_at = ?, updated_at = ? '
            'WHERE id = ?'.format(TABLE), ('submitted', now, now, row['id']))
        targets = self._targets_for(row['id'])
        actor_id, actor_type = _actor_fields(
            actor, default_id=row.get('requested_by') or '',
            default_type=row.get('requested_by_type') or 'user')
        decision = PolicyDecisionService(self.ds).evaluate(
            {'type': actor_type, 'id': actor_id, 'status': 'active'},
            _change_action(row.get('change_type')),
            {'type': 'change_request', 'id': row.get('change_code')},
            tenant_id=row.get('tenant_id'), env=row.get('env'),
            risk_level=row.get('risk_level') or 'low',
            target_count=max(1, len(targets)),
            change_request_id=row['id'], now=now)
        effect = decision.get('effect')
        approval_request = None
        if effect == 'deny':
            cc.validate_transition('submitted', 'rejected')
            self.ds.execute(
                'UPDATE {0} SET status = ?, decided_at = ?, updated_at = ? '
                'WHERE id = ?'.format(TABLE),
                ('rejected', now, now, row['id']))
            self._audit(row['change_code'], 'GOV_CHANGE_REJECTED',
                        actor_id=actor_id, extra={
                            'status': 'rejected',
                            'policy_decision_id': decision.get('id'),
                            'reason_codes': decision.get('reason_codes'),
                        })
        elif effect == 'require_approval':
            approval_request = ApprovalService(self.ds).create_request(
                row['id'],
                action=_approval_action(row.get('change_type')),
                requested_by=row.get('requested_by'),
                plan_hash=row.get('plan_hash'),
                policy_decision_id=decision.get('id'),
                reason=comment or '',
                now=now)
            self._audit(row['change_code'], 'GOV_CHANGE_SUBMITTED',
                        actor_id=actor_id, extra={
                            'status': 'submitted',
                            'policy_decision_id': decision.get('id'),
                            'approval_request_id': approval_request.get('id'),
                        })
        else:
            cc.validate_transition('submitted', 'approved')
            self.ds.execute(
                'UPDATE {0} SET status = ?, decided_at = ?, updated_at = ? '
                'WHERE id = ?'.format(TABLE),
                ('approved', now, now, row['id']))
            self._audit(row['change_code'], 'GOV_CHANGE_APPROVED',
                        actor_id=actor_id, extra={
                            'status': 'approved',
                            'policy_decision_id': decision.get('id'),
                        })
        result = self.get_change(row['change_code'], tenant_id=tenant_id)
        result['policy_decision'] = decision
        result['approval_request'] = approval_request
        return result

    # ------------------------------------------------------------------ 执行
    def _apply_target(
        self,
        change: Mapping[str, Any],
        target: Mapping[str, Any],
        *,
        actor: Mapping[str, Any],
        execution_payload: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """执行面适配点（PR-1.2 分派既有 plan/apply/install/seed/flag）。

        控制面不存执行载荷；``execution_payload`` 由调用方在 execute 请求中
        临时传入（不落控制面表），按 ``change_type`` 分派到既有服务，并回填
        账本/安装态 id 作为可追溯引用。未提供执行载荷时保持仅记录引用。
        """
        result_ref = 'change:{0}:target:{1}'.format(
            change.get('change_code'), target.get('id'))
        payload = (dict(execution_payload)
                   if isinstance(execution_payload, Mapping) else {})
        if not payload:
            return {'status': 'applied', 'result_ref': result_ref[:256]}
        change_type = str(change.get('change_type') or '')
        tenant_id = int(target.get('tenant_id') or change.get('tenant_id') or 0)
        env = str(target.get('env') or change.get('env') or 'default')
        actor_id = str((actor or {}).get('id') or change.get('requested_by')
                       or 'system')
        change_code = change.get('change_code')
        if change_type in ('config_package', 'extension_package',
                           'config_apply'):
            manifest = payload.get('manifest')
            if not isinstance(manifest, Mapping):
                raise ChangeControlError(
                    cc.CHANGE_INVALID,
                    '%s 执行需在 execution.manifest 提供服务端校验的包清单'
                    % change_type)
            from meta.services.rule_package_delivery_service import (
                RulePackageDeliveryService)
            result = RulePackageDeliveryService(self.ds).apply_import(
                manifest, tenant_id=tenant_id, env=env,
                operator=actor_id, user_id=actor_id, user_name=actor_id,
                change_code=change_code,
                artifact_ref=payload.get('artifact_ref'),
                code_release_id=payload.get('code_release_id') or None)
            ledger = result.get('ledger') or {}
            installation = result.get('installation') or {}
            ledger_status = str(ledger.get('status') or '')
            outcome: Dict[str, Any] = {
                'status': ('applied' if ledger_status == 'applied'
                           else 'failed'),
                'result_ref': ('package_deployment:%s' % ledger.get('id')
                               if ledger.get('id') is not None
                               else result_ref)[:256],
            }
            if ledger.get('id') is not None:
                outcome['package_deployment_id'] = ledger.get('id')
            if installation.get('id') is not None:
                outcome['installation_id'] = installation.get('id')
            if outcome['status'] == 'failed':
                outcome['error_code'] = 'PACKAGE_DEPLOY_FAILED'
                outcome['error_summary'] = (
                    'package ledger status=%s' % (ledger_status or 'unknown'))
            return outcome
        if change_type == 'seed':
            manifest = payload.get('manifest')
            if not isinstance(manifest, Mapping):
                raise ChangeControlError(
                    cc.CHANGE_INVALID,
                    'seed 执行需在 execution.manifest 提供服务端校验的种子清单')
            from meta.services.master_data_seed_service import (
                MasterDataSeedService)
            rows = payload.get('rows') or []
            result = MasterDataSeedService(self.ds).apply_import(
                manifest, rows, tenant_id=tenant_id, env=env,
                operator=actor_id, user_id=actor_id, user_name=actor_id,
                change_code=change_code,
                approval_ref=payload.get('approval_ref'))
            ledger = result.get('ledger') or {}
            ledger_status = str(ledger.get('status') or '')
            outcome = {
                'status': ('applied' if ledger_status == 'applied'
                           else 'failed'),
                'result_ref': ('seed_deployment:%s' % ledger.get('id')
                               if ledger.get('id') is not None
                               else result_ref)[:256],
            }
            if ledger.get('id') is not None:
                outcome['seed_deployment_id'] = ledger.get('id')
            if outcome['status'] == 'failed':
                outcome['error_code'] = 'SEED_DEPLOY_FAILED'
                outcome['error_summary'] = (
                    'seed ledger status=%s' % (ledger_status or 'unknown'))
            return outcome
        if change_type == 'feature_flag':
            from meta.services.release_flag_service import ReleaseFlagService
            flag_name = payload.get('flag_name') or payload.get('flag')
            if not flag_name:
                raise ChangeControlError(
                    cc.CHANGE_INVALID,
                    'feature_flag 执行需提供 execution.flag_name')
            state = payload.get('state')
            service = ReleaseFlagService(self.ds)
            if state in (None, '', 'clear'):
                service.clear_override(flag_name)
                state_label = 'clear'
            else:
                service.set_override(
                    flag_name, state, updated_by=actor_id,
                    reason=str(payload.get('reason') or ''))
                state_label = str(state)
            return {
                'status': 'applied',
                'result_ref': ('feature_flag:%s:%s'
                               % (flag_name, state_label))[:256],
            }
        return {'status': 'applied', 'result_ref': result_ref[:256]}

    def execute_change(
        self,
        code: Any,
        *,
        idempotency_key: Optional[str] = None,
        actor: Any = None,
        tenant_id: Optional[int] = None,
        execution_payload: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """执行已批准的变更：校验审批/plan_hash/并发/策略后逐目标执行。"""
        row = self._load_change_row(code, tenant_id=tenant_id)
        status = row.get('status')
        key = str(idempotency_key or '').strip() or None
        if status in ('applied', 'partially_applied'):
            existing_key = str(row.get('execute_idempotency_key') or '')
            if key and existing_key and key != existing_key:
                raise ChangeControlError(
                    cc.CHANGE_IDEMPOTENCY_CONFLICT,
                    '变更已执行，幂等键与执行记录不一致')
            return self.get_change(row['change_code'], tenant_id=tenant_id)
        if status == 'applying':
            raise ChangeControlError(
                cc.CHANGE_CONCURRENT_APPLY, '变更正在执行中')
        if status in ('draft', 'submitted'):
            raise ChangeControlError(
                cc.CHANGE_REQUIRED, '变更尚未通过策略/审批，不可执行')
        if status not in ('approved', 'scheduled'):
            raise ChangeControlError(
                cc.CHANGE_INVALID_TRANSITION,
                '当前状态不可执行: %s' % status)
        if key:
            other = self.ds.query(
                'SELECT id FROM {0} WHERE tenant_id = ? '
                'AND execute_idempotency_key = ? AND id != ?'.format(TABLE),
                (int(row.get('tenant_id') or 0), key, row['id']))
            if other:
                raise ChangeControlError(
                    cc.CHANGE_IDEMPOTENCY_CONFLICT,
                    '幂等键已被其他变更占用')
        if row.get('approval_request_id'):
            req = ApprovalService(self.ds).get_request(
                row['approval_request_id'], tenant_id=row.get('tenant_id'))
            if req.get('status') != 'approved':
                if req.get('status') == 'expired':
                    raise ApprovalPolicyError(
                        approval_policy.APPROVAL_EXPIRED,
                        '审批单已过期')
                raise ChangeControlError(
                    cc.CHANGE_REQUIRED,
                    '审批单未通过: %s' % req.get('status'))
            req_plan = str(req.get('plan_hash') or '').strip()
            change_plan = str(row.get('plan_hash') or '').strip()
            if (req_plan or change_plan) and req_plan != change_plan:
                raise ChangeControlError(
                    cc.CHANGE_PLAN_MISMATCH,
                    '执行 plan_hash 与审批快照不一致')
        targets = self._targets_for(row['id'])
        now = _utc_now()
        actor_id, actor_type = _actor_fields(
            actor, default_id=row.get('requested_by') or '',
            default_type=row.get('requested_by_type') or 'user')
        decision = PolicyDecisionService(self.ds).evaluate(
            {'type': actor_type, 'id': actor_id, 'status': 'active'},
            _change_action(row.get('change_type')),
            {'type': 'change_request', 'id': row.get('change_code')},
            tenant_id=row.get('tenant_id'), env=row.get('env'),
            risk_level=row.get('risk_level') or 'low',
            target_count=max(1, len(targets)),
            change_request_id=row['id'], now=now)
        if decision.get('effect') == 'deny':
            raise PolicyDecisionError(
                policy.POLICY_DENIED,
                '策略拒绝执行: %s'
                % ','.join(decision.get('reason_codes') or ()))
        if row.get('package_code'):
            concurrent = self.ds.query(
                "SELECT id, change_code FROM {0} WHERE status = 'applying' "
                'AND package_code = ? AND env = ? AND tenant_id = ? AND id != ?'
                .format(TABLE),
                (row.get('package_code'), row.get('env'),
                 int(row.get('tenant_id') or 0), row['id']))
            if concurrent:
                raise ChangeControlError(
                    cc.CHANGE_CONCURRENT_APPLY,
                    '同 (tenant, env, package_code) 存在正在执行的变更')
        cc.validate_transition(status, 'applying')
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, execute_idempotency_key = ?, '
                'updated_at = ? WHERE id = ?'.format(TABLE),
                ('applying', key or row.get('execute_idempotency_key'),
                 now, row['id']))
            self.ds.execute(
                "UPDATE {0} SET status = 'in_progress', started_at = ? "
                "WHERE change_request_id = ? AND status = 'pending'".format(
                    TARGETS_TABLE), (now, row['id']))
        applied = 0
        failed = 0
        skipped = 0
        for target in targets:
            outcome: Dict[str, Any]
            try:
                outcome = self._apply_target(
                    row, target, actor={'id': actor_id, 'type': actor_type},
                    execution_payload=execution_payload)
            except Exception as exc:  # noqa: BLE001 - 单目标失败不阻断其他目标
                outcome = {
                    'status': 'failed',
                    'error_code': str(
                        getattr(exc, 'code', None) or cc.CHANGE_INVALID)[:48],
                    'error_summary': str(
                        getattr(exc, 'message', None) or exc)[:500],
                }
            target_status = str(outcome.get('status') or 'failed')
            if target_status not in ('applied', 'failed', 'skipped'):
                target_status = 'failed'
            finished_at = _utc_now()
            update: Dict[str, Any] = {
                'status': target_status,
                'finished_at': None if target_status == 'in_progress'
                else finished_at,
            }
            for field in ('result_ref', 'error_code', 'error_summary',
                          'package_deployment_id', 'seed_deployment_id',
                          'installation_id', 'release_id'):
                if field in outcome and outcome.get(field) is not None:
                    update[field] = outcome.get(field)
            assignments = ', '.join('%s = ?' % key for key in update)
            try:
                self.ds.execute(
                    'UPDATE {0} SET {1} WHERE id = ?'.format(
                        TARGETS_TABLE, assignments),
                    tuple(update.values()) + (target['id'],))
            except Exception:  # noqa: BLE001
                target_status = 'failed'
            if target_status == 'applied':
                applied += 1
            elif target_status == 'skipped':
                skipped += 1
            else:
                failed += 1
        if failed == 0:
            final_status = 'applied'
        elif applied > 0 or skipped > 0:
            final_status = 'partially_applied'
        else:
            final_status = 'failed'
        cc.validate_transition('applying', final_status)
        finished = _utc_now()
        self.ds.execute(
            'UPDATE {0} SET status = ?, finished_at = ?, updated_at = ? '
            'WHERE id = ?'.format(TABLE),
            (final_status, finished, finished, row['id']))
        self._audit(row['change_code'], 'GOV_CHANGE_%s' % final_status.upper(),
                    actor_id=actor_id, extra={
                        'status': final_status,
                        'policy_decision_id': decision.get('id'),
                        'applied': applied,
                        'failed': failed,
                        'skipped': skipped,
                    })
        result = self.get_change(row['change_code'], tenant_id=tenant_id)
        result['policy_decision'] = decision
        return result

    # ------------------------------------------------------------------ 取消
    def cancel_change(
        self,
        code: Any,
        *,
        actor: Any = None,
        reason: str = '',
        tenant_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """取消未开始/执行中变更（已有目标结果保留；pending 审批单转 cancelled）。"""
        row = self._load_change_row(code, tenant_id=tenant_id)
        status = row.get('status')
        cc.validate_transition(status, 'cancelled')
        now = _utc_now()
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'
                .format(TABLE), ('cancelled', now, row['id']))
            self.ds.execute(
                "UPDATE {0} SET status = 'cancelled', finished_at = ? "
                "WHERE change_request_id = ? AND status IN ('pending', "
                "'in_progress')".format(TARGETS_TABLE), (now, row['id']))
        cancelled = ApprovalService(self.ds).cancel_pending_for_change(
            row['id'], now=now)
        actor_id, _actor_type = _actor_fields(actor)
        self._audit(row['change_code'], 'GOV_CHANGE_CANCELLED',
                    actor_id=actor_id, extra={
                        'status': 'cancelled',
                        'reason': str(reason or '')[:500],
                        'cancelled_approvals': cancelled,
                    })
        return self.get_change(row['change_code'], tenant_id=tenant_id)

    # ------------------------------------------------------------------ 回滚
    def rollback_change(
        self,
        code: Any,
        *,
        actor: Any = None,
        reason: str = '',
        targets: Optional[Sequence[Any]] = None,
        tenant_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """执行中变更的显式回滚（applying → rolled_back）；终态需新建补偿变更。"""
        row = self._load_change_row(code, tenant_id=tenant_id)
        if row.get('status') != 'applying':
            raise ChangeControlError(
                cc.CHANGE_INVALID_TRANSITION,
                '仅 applying 状态可回滚；终态变更请新建变更做补偿')
        now = _utc_now()
        actor_id, actor_type = _actor_fields(
            actor, default_id=row.get('requested_by') or '',
            default_type=row.get('requested_by_type') or 'user')
        decision = PolicyDecisionService(self.ds).evaluate(
            {'type': actor_type, 'id': actor_id, 'status': 'active'},
            'rollback',
            {'type': 'change_request', 'id': row.get('change_code')},
            tenant_id=row.get('tenant_id'), env=row.get('env'),
            risk_level=row.get('risk_level') or 'low',
            target_count=max(1, len(self._targets_for(row['id']))),
            change_request_id=row['id'], now=now)
        if decision.get('effect') == 'deny':
            raise PolicyDecisionError(
                policy.POLICY_DENIED,
                '策略拒绝回滚: %s'
                % ','.join(decision.get('reason_codes') or ()))
        cc.validate_transition('applying', 'rolled_back')
        target_ids = None
        if targets:
            target_ids = [int(item) for item in targets]
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET status = ?, finished_at = ?, updated_at = ? '
                'WHERE id = ?'.format(TABLE),
                ('rolled_back', now, now, row['id']))
            if target_ids is None:
                self.ds.execute(
                    'UPDATE {0} SET status = ?, finished_at = ? '
                    'WHERE change_request_id = ?'.format(TARGETS_TABLE),
                    ('rolled_back', now, row['id']))
            else:
                for target_id in target_ids:
                    self.ds.execute(
                        'UPDATE {0} SET status = ?, finished_at = ? '
                        'WHERE id = ? AND change_request_id = ?'.format(
                            TARGETS_TABLE),
                        ('rolled_back', now, target_id, row['id']))
        self._audit(row['change_code'], 'GOV_CHANGE_ROLLED_BACK',
                    actor_id=actor_id, extra={
                        'status': 'rolled_back',
                        'reason': str(reason or '')[:500],
                        'policy_decision_id': decision.get('id'),
                    })
        return self.get_change(row['change_code'], tenant_id=tenant_id)

    # ------------------------------------------------------------------ 查询
    def get_change(self, code: Any, *,
                   tenant_id: Optional[int] = None) -> Dict[str, Any]:
        row = self._load_change_row(code, tenant_id=tenant_id)
        result = self._change_dict(row)
        result['targets'] = [
            self._target_dict(item) for item in self._targets_for(row['id'])]
        approval = None
        if row.get('approval_request_id'):
            try:
                approval = ApprovalService(self.ds).get_request(
                    row['approval_request_id'], tenant_id=None)
            except Exception:  # noqa: BLE001 - 关联审批单缺失不阻断详情
                approval = None
        result['approval'] = approval
        return result

    def list_changes(
        self,
        *,
        tenant_id: Optional[int] = None,
        env: Optional[str] = None,
        status: Optional[str] = None,
        package_code: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if tenant_id is not None:
            clauses.append('tenant_id = ?')
            params.append(int(tenant_id))
        if env is not None:
            clauses.append('env = ?')
            params.append(str(env))
        if status is not None:
            status_text = str(status).strip()
            if status_text not in cc.CHANGE_STATUSES:
                raise ChangeControlError(
                    cc.CHANGE_INVALID, '变更状态非法: %r' % (status,))
            clauses.append('status = ?')
            params.append(status_text)
        if package_code is not None:
            clauses.append('package_code = ?')
            params.append(str(package_code))
        where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
        try:
            size = max(1, min(int(limit), 500))
            start = max(0, int(offset))
        except (TypeError, ValueError):
            raise ChangeControlError(cc.CHANGE_INVALID, '分页参数非法')
        rows = self.ds.query(
            'SELECT * FROM {0}{1} ORDER BY id DESC LIMIT ? OFFSET ?'.format(
                TABLE, where), tuple(params + [size, start]))
        return [self._change_dict(row) for row in rows or ()]

    def get_policy_decisions(self, code: Any) -> List[Dict[str, Any]]:
        row = self._load_change_row(code)
        return PolicyDecisionService(self.ds).list_for_change(row['id'])


def get_change_control_service() -> ChangeControlService:
    return ChangeControlService()


__all__ = [
    'ChangeControlService',
    'ChangeControlError',
    'get_change_control_service',
    'FLAG_NAME',
    'OBJECT_TYPE',
]
