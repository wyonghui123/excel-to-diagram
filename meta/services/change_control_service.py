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
from meta.core import effect_contract as ec
from meta.core import policy_decision_contract as policy
from meta.core.approval_policy_contract import ApprovalPolicyError
from meta.core.change_control_contract import ChangeControlError
from meta.core.policy_decision_contract import PolicyDecisionError
from meta.services.approval_service import ApprovalService
from meta.services.policy_decision_service import PolicyDecisionService

def _emit_governance_event(event: Mapping[str, Any], **kwargs: Any) -> None:
    try:
        from meta.core.governance_otel import record_governance_event
        record_governance_event(event, **kwargs)
    except Exception:  # noqa: BLE001 - 观测失败不阻断变更执行
        pass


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
    'decided_at', 'finished_at', 'updated_at', 'effect_kind',
    'parent_change_id',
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
                       summary_obj: Mapping[str, Any],
                       refs: Optional[Sequence[Mapping[str, Any]]] = None) -> str:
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
    if refs:
        basis['execution_refs'] = [
            [ref.get('ref_code'), ref.get('content_digest')] for ref in refs]
    if normalized.get('parent_change_id') is not None:
        basis['parent_change_id'] = normalized.get('parent_change_id')
    if normalized.get('compensation_plan') is not None:
        basis['compensation_plan'] = normalized.get('compensation_plan')
    raw = json.dumps(basis, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _normalize_execution_refs(
    normalized: Mapping[str, Any],
    targets: Sequence[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """校验并归一化 payload 中的 execution_ref/execution_refs（fail-closed）。"""
    change_type = str(normalized.get('change_type') or '')
    refs_payload = normalized.get('execution_refs')
    raw_single = normalized.get('execution_ref')
    refs: List[Any] = []
    if refs_payload is not None:
        if not isinstance(refs_payload, (list, tuple)) or not refs_payload:
            raise ec.EffectContractError(
                ec.EFFECT_INVALID, 'execution_refs 必须为非空列表')
        refs = list(refs_payload)
        if len(refs) != len(targets):
            raise ec.EffectContractError(
                ec.EFFECT_INVALID,
                'execution_refs 数量(%d)必须与 targets 数量(%d)一致'
                % (len(refs), len(targets)))
    elif raw_single is not None:
        if len(targets) != 1:
            raise ec.EffectContractError(
                ec.EFFECT_REF_TENANT_MISMATCH,
                '多目标变更必须提供与 targets 对齐的 execution_refs')
        refs = [raw_single]
    if not refs:
        return []
    result: List[Dict[str, Any]] = []
    plan_hashes = set()
    for index, (raw_ref, target) in enumerate(zip(refs, targets)):
        ref = ec.validate_execution_ref(
            raw_ref,
            expected_tenant_id=int(target.get('tenant_id') or 0),
            expected_env=str(target.get('env') or ''))
        if ref['effect_kind'] != change_type:
            raise ec.EffectContractError(
                ec.EFFECT_KIND_UNSUPPORTED,
                'execution_refs[%d].effect_kind=%s 与 change_type=%s 不一致'
                % (index, ref['effect_kind'], change_type))
        if ref.get('plan_hash'):
            plan_hashes.add(str(ref['plan_hash']))
        result.append(ref)
    if len(plan_hashes) > 1:
        # 多目标 resolver 计划可按目标计算；变更级 plan_hash 绑定全部 ref 摘要
        payload_plan_multi = str(normalized.get('plan_hash') or '')
        if payload_plan_multi and payload_plan_multi not in plan_hashes:
            raise ChangeControlError(
                cc.CHANGE_PLAN_MISMATCH,
                'execution_refs 的 plan_hash 与请求不一致')
    payload_plan = str(normalized.get('plan_hash') or '')
    if len(targets) == 1 and plan_hashes and payload_plan \
            and list(plan_hashes)[0] != payload_plan:
        raise ChangeControlError(
            cc.CHANGE_PLAN_MISMATCH,
            'execution_ref.plan_hash 与请求 plan_hash 不一致')
    return result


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


def _approval_action_for(row: Mapping[str, Any]) -> str:
    """补偿/回滚变更按 adapter capability 声明动作解析（23.7）。"""
    if row.get('parent_change_id') is not None or row.get(
            'compensation_plan_json'):
        try:
            from meta.services.effect_execution_service import (
                ensure_default_adapters)
            adapter = ensure_default_adapters().get(
                str(row.get('change_type') or ''))
            action = str(
                adapter.capability().get('compensation_action') or '')
            if action:
                return approval_policy.validate_action(action)
        except Exception:  # noqa: BLE001 - 声明缺失回落原动作（后续执行 fail-closed）
            pass
    return _approval_action(row.get('change_type'))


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
    def _flag_enabled(self, flag_name: str,
                      env: Optional[Mapping[str, str]] = None) -> bool:
        """统一 flag 决策入口（L23 D 23.13；fail-closed）。"""
        try:
            from meta.services.release_flag_service import ReleaseFlagService
            decision = ReleaseFlagService(self.ds).resolve_for_decision(
                flag_name, env=os.environ if env is None else env)
            return bool(decision.get('value'))
        except Exception:  # noqa: BLE001 - 表不可用/异常按默认关闭
            return False

    def is_enabled(self, env: Optional[Mapping[str, str]] = None) -> bool:
        """控制面总开关（发布列车 flag 通道；默认 off/fail-closed）。"""
        return self._flag_enabled(FLAG_NAME, env=env)

    def is_legacy_execution_payload_enabled(
            self, env: Optional[Mapping[str, str]] = None) -> bool:
        """旧 execution_payload 兼容过渡开关（默认 off/fail-closed）。"""
        return self._flag_enabled(
            'ENABLE_LEGACY_EXECUTION_PAYLOAD', env=env)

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
        raw_ref = row.get('execution_ref_json')
        item['execution_ref'] = _json_loads(raw_ref, None)
        item['compensation_plan'] = _json_loads(
            row.get('compensation_plan_json'), None)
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
        refs: Optional[Sequence[Mapping[str, Any]]] = None,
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
        if expected != actual:
            return False
        if refs:
            from meta.services.effect_execution_service import (
                EffectExecutionService)
            existing_refs = EffectExecutionService(self.ds).refs_for_change(
                existing['id'])
            expected_codes = sorted(
                (ref.get('ref_code'), ref.get('content_digest'))
                for ref in refs)
            actual_codes = sorted(
                (item.get('ref_code'), item.get('content_digest'))
                for item in existing_refs)
            if expected_codes != actual_codes:
                return False
        return True

    # ------------------------------------------------------------------ 预演
    def plan_change(self, payload: Any) -> Dict[str, Any]:
        """预演（零写入）：校验载荷、计算 plan_hash/risk_level 与策略预览。"""
        normalized = cc.validate_change_payload(payload)
        targets = normalized.get('targets') or (
            {'tenant_id': normalized['tenant_id'],
             'env': normalized['env'], 'ring_code': None},
        )
        refs = _normalize_execution_refs(normalized, targets)
        summary_obj = _summary_to_jsonable(normalized.get('plan_summary'))
        risk_level = _derive_risk_level(normalized, targets, summary_obj)
        ref_plan_values = {
            str(ref.get('plan_hash')) for ref in refs if ref.get('plan_hash')}
        ref_plan = (next(iter(ref_plan_values))
                    if len(ref_plan_values) == 1 else None)
        plan_hash = (normalized.get('plan_hash') or ref_plan
                     or _compute_plan_hash(normalized, targets, summary_obj,
                                           refs))
        preview = policy.evaluate_builtin(
            {'type': normalized['requested_by_type'],
             'id': normalized['requested_by'], 'status': 'active'},
            _change_action(normalized['change_type']),
            {'type': 'change_request'},
            env=normalized['env'], risk_level=risk_level,
            target_count=len(targets))
        result = {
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
        if refs:
            result['execution_refs'] = refs
            if len(refs) == 1:
                result['execution_ref'] = refs[0]
        return result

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
        refs = _normalize_execution_refs(normalized, targets)
        summary_obj = _summary_to_jsonable(normalized.get('plan_summary'))
        risk_level = _derive_risk_level(normalized, targets, summary_obj)
        ref_plan_values = {
            str(ref.get('plan_hash')) for ref in refs if ref.get('plan_hash')}
        ref_plan = (next(iter(ref_plan_values))
                    if len(ref_plan_values) == 1 else None)
        plan_hash = (normalized.get('plan_hash') or ref_plan
                     or _compute_plan_hash(normalized, targets, summary_obj,
                                           refs))
        key = str(idempotency_key or '').strip() or None
        if key:
            existing_rows = self.ds.query(
                'SELECT * FROM {0} WHERE tenant_id = ? '
                'AND request_idempotency_key = ?'.format(TABLE),
                (int(normalized['tenant_id']), key))
            if existing_rows:
                existing = dict(existing_rows[0])
                if not self._idempotency_matches(
                        existing, normalized, plan_hash, targets, refs):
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
        primary_ref = None
        if refs:
            primary_ref = next(
                (ref for ref in refs
                 if ref.get('tenant_id') == int(normalized['tenant_id'])
                 and ref.get('env') == normalized['env']),
                refs[0])
        parent_change_id = normalized.get('parent_change_id')
        if parent_change_id is not None:
            if isinstance(parent_change_id, bool) or not isinstance(
                    parent_change_id, int) or parent_change_id <= 0:
                raise ChangeControlError(
                    cc.CHANGE_INVALID, 'parent_change_id 必须为正整数')
        compensation_plan = None
        if normalized.get('compensation_plan') is not None:
            compensation_plan = ec.validate_compensation_plan(
                normalized.get('compensation_plan'))
            if parent_change_id is None:
                raise ChangeControlError(
                    cc.CHANGE_INVALID,
                    'compensation_plan 必须同时提供 parent_change_id')
            if str(compensation_plan.get('parent_change_id')) != str(
                    parent_change_id):
                raise ChangeControlError(
                    cc.CHANGE_INVALID,
                    'compensation_plan.parent_change_id 与 parent_change_id 不一致')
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
            'effect_kind': (primary_ref.get('effect_kind')
                            if primary_ref else None),
            'execution_ref_json': (
                json.dumps(primary_ref, ensure_ascii=False, sort_keys=True)
                if primary_ref else None),
            'parent_change_id': parent_change_id,
            'compensation_plan_json': (
                json.dumps(compensation_plan, ensure_ascii=False, sort_keys=True)
                if compensation_plan else None),
        }
        from meta.services.effect_execution_service import (
            EffectExecutionService)
        effect_service = EffectExecutionService(self.ds)
        try:
            with self.ds.transaction():
                change_id = self.ds.insert(TABLE, change_row)
                target_ids: List[int] = []
                for target in targets:
                    target_ids.append(self.ds.insert(TARGETS_TABLE, {
                        'change_request_id': change_id,
                        'tenant_id': int(target['tenant_id']),
                        'env': target['env'],
                        'ring_code': target.get('ring_code'),
                        'status': 'pending',
                    }))
                ref_rows: List[Dict[str, Any]] = []
                for ref, target_id in zip(refs, target_ids):
                    ref_row = effect_service.ref_row(
                        ref, change_id=change_id, target_id=target_id, now=now)
                    ref_rows.append(ref_row)
                    self.ds.execute(
                        'UPDATE {0} SET execution_ref_json = ? WHERE id = ?'
                        .format(TARGETS_TABLE),
                        (ref_row['execution_ref_json'], target_id))
                if ref_rows:
                    effect_service.insert_ref_rows(ref_rows)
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
                            existing, normalized, plan_hash, targets, refs):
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
                        'execution_ref_codes': [
                            ref.get('ref_code') for ref in refs],
                    })
        return self.get_change(change_code, tenant_id=None)

    # ------------------------------------------------------------ 补偿变更
    def create_compensation_change(
        self,
        parent_code: Any,
        *,
        target_receipt_ref: Any = None,
        baseline_snapshot_ref: Any = None,
        mode: str = 'compensate',
        irreversible_ack: bool = False,
        actor: Any = None,
    ) -> Dict[str, Any]:
        """为 applied/partially_applied 原变更创建补偿/回滚变更（23.7）。

        原变更只读保留；补偿计划需重新 submit→策略/审批→execute→verify。
        """
        parent = self._load_change_row(parent_code)
        if str(parent.get('status')) not in ('applied', 'partially_applied'):
            raise ChangeControlError(
                cc.CHANGE_INVALID_TRANSITION,
                '仅 applied/partially_applied 变更允许新建补偿变更，当前: %s'
                % parent.get('status'))
        if parent.get('parent_change_id') is not None:
            raise ChangeControlError(
                cc.CHANGE_INVALID, '补偿变更不可再创建补偿变更（保留证据链）')
        existing = self.ds.query(
            'SELECT change_code, status FROM {0} WHERE parent_change_id = ? '
            "AND status NOT IN ('cancelled', 'rejected')".format(TABLE),
            (int(parent['id']),))
        if existing:
            raise ec.EffectContractError(
                ec.EFFECT_COMPENSATION_UNAVAILABLE,
                '原变更已存在补偿变更: %s' % existing[0].get('change_code'))
        from meta.services.effect_execution_service import EffectExecutionService
        effect_service = EffectExecutionService(self.ds)
        adapter = effect_service.registry().get(
            str(parent.get('change_type') or ''))
        capability = adapter.capability()
        if not capability.get('compensatable') and not irreversible_ack:
            raise ec.EffectContractError(
                ec.EFFECT_IRREVERSIBLE_UNSUPPORTED,
                'effect_kind=%s 不可逆，需 irreversible_ack 与人工批准'
                % parent.get('change_type'))
        parent_targets = self._targets_for(parent['id'])
        if not parent_targets:
            raise ChangeControlError(cc.CHANGE_INVALID, '原变更无目标')
        ref_values: List[str] = []
        for target in parent_targets:
            if target.get('result_ref'):
                ref_values.append(str(target['result_ref']))
            else:
                receipt = _json_loads(target.get('receipt_json'), None)
                if isinstance(receipt, Mapping) and receipt.get('ledger_ref'):
                    ref_values.append(str(receipt.get('ledger_ref')))
        receipt_ref = (
            str(target_receipt_ref).strip() if target_receipt_ref else
            ','.join(dict.fromkeys(ref_values)))
        if not receipt_ref:
            raise ec.EffectContractError(
                ec.EFFECT_REF_REQUIRED,
                '原变更缺少可补偿账本/回执引用，拒绝创建补偿变更')
        if capability.get('snapshot_required') and not baseline_snapshot_ref:
            raise ec.EffectContractError(
                ec.EFFECT_REF_REQUIRED,
                'adapter 要求 baseline_snapshot_ref 才能补偿/恢复')
        plan = ec.validate_compensation_plan({
            'parent_change_id': int(parent['id']),
            'target_receipt_ref': receipt_ref,
            'baseline_snapshot_ref': baseline_snapshot_ref,
            'mode': mode,
            'preconditions': [],
            'irreversible_ack': bool(irreversible_ack),
        })
        actor_id, actor_type = _actor_fields(
            actor, default_id=parent.get('requested_by') or 'system')
        payload: Dict[str, Any] = {
            'change_type': parent.get('change_type'),
            'title': ('compensate %s' % parent.get('change_code'))[:200],
            'publisher': parent.get('publisher'),
            'namespace': parent.get('namespace'),
            'package_code': parent.get('package_code'),
            'package_version': parent.get('package_version'),
            'artifact_sha256': parent.get('artifact_sha256'),
            'tenant_id': int(parent.get('tenant_id') or 0),
            'env': parent.get('env'),
            'requested_by': actor_id or parent.get('requested_by') or 'system',
            'requested_by_type': actor_type or 'user',
            'source_system': 'compensation',
            'external_ref': parent.get('change_code'),
            'targets': [
                {'tenant_id': int(t.get('tenant_id') or 0),
                 'env': t.get('env'),
                 'ring_code': t.get('ring_code')}
                for t in parent_targets],
            'parent_change_id': int(parent['id']),
            'compensation_plan': plan,
        }
        created = self.create_change(payload)
        self._audit(created['change_code'], 'GOV_COMPENSATION_CREATED',
                    actor_id=actor_id, extra={
                        'parent_change_code': parent.get('change_code'),
                        'mode': plan.get('mode'),
                        'irreversible_ack': bool(irreversible_ack),
                        'target_receipt_ref': receipt_ref[:200],
                    })
        return created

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
                action=_approval_action_for(row),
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

    def _compensate_target(
        self,
        change: Mapping[str, Any],
        target: Mapping[str, Any],
        *,
        actor: Mapping[str, Any],
    ) -> Dict[str, Any]:
        """补偿变更逐目标执行：调用 adapter compensate（原变更只读保留）。"""
        from meta.services.effect_execution_service import (
            EffectExecutionService, parse_ref_json)
        parent_rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TABLE),
            (int(change.get('parent_change_id') or 0),))
        if not parent_rows:
            return {'status': 'failed',
                    'error_code': cc.CHANGE_INVALID,
                    'error_summary': '原变更不存在'}
        parent = dict(parent_rows[0])
        parent_targets = self._targets_for(parent['id'])
        match = next(
            (item for item in parent_targets
             if int(item.get('tenant_id') or 0) == int(
                 target.get('tenant_id') or 0)
             and str(item.get('env') or '') == str(target.get('env') or '')),
            None)
        if match is None:
            return {'status': 'failed',
                    'error_code': ec.EFFECT_REF_TENANT_MISMATCH,
                    'error_summary': '原变更缺少对应租户/环境目标'}
        receipt = _json_loads(match.get('receipt_json'), None)
        if not isinstance(receipt, Mapping):
            return {'status': 'failed',
                    'error_code': ec.EFFECT_COMPENSATION_UNAVAILABLE,
                    'error_summary': '原目标缺少执行回执，无法补偿'}
        effect_service = EffectExecutionService(self.ds)
        ref_row = effect_service.ref_for_target(parent['id'], match.get('id'))
        ref = ((ref_row or {}).get('execution_ref')
               or parse_ref_json(match.get('execution_ref_json'))
               or parse_ref_json(parent.get('execution_ref_json')))
        if not ref:
            return {'status': 'failed',
                    'error_code': ec.EFFECT_REF_UNRESOLVED,
                    'error_summary': '原目标缺少 ExecutionRef，无法补偿'}
        result = effect_service.compensate(
            parent, match, ref, receipt, actor=actor,
            extra={'compensation_change_code': change.get('change_code')})
        outcome = dict(result.get('outcome') or {})
        status = str(result.get('status') or 'compensation_failed')
        receipt_out = result.get('receipt')
        outcome['receipt'] = receipt_out
        if status == 'compensated':
            outcome['status'] = 'applied'
            outcome.setdefault(
                'result_ref',
                (receipt_out or {}).get('ledger_ref')
                or outcome.get('result_ref') or '')
        else:
            outcome['status'] = 'failed'
            outcome.setdefault(
                'error_code',
                ec.EFFECT_COMPENSATION_UNAVAILABLE if status
                == 'compensation_failed' else ec.EFFECT_IRREVERSIBLE_UNSUPPORTED)
            outcome.setdefault('error_summary', '补偿结果: %s' % status)
        return outcome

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
        is_compensation = bool(
            row.get('parent_change_id') is not None
            and row.get('compensation_plan_json'))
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
        from meta.services.effect_execution_service import (
            EffectExecutionService, parse_ref_json)
        effect_service = EffectExecutionService(self.ds)
        persisted_refs: Dict[int, Dict[str, Any]] = {}
        for item in effect_service.refs_for_change(row['id']):
            if item.get('target_id') is not None:
                persisted_refs[int(item['target_id'])] = (
                    item.get('execution_ref') or {})
        has_persisted_ref = bool(persisted_refs)
        if not is_compensation and not has_persisted_ref:
            # 兼容旧 execution_ref_json 列（单目标/变更级）
            row_ref = parse_ref_json(row.get('execution_ref_json'))
            for target in targets:
                target_ref = parse_ref_json(target.get('execution_ref_json'))
                if target_ref:
                    persisted_refs[int(target['id'])] = target_ref
                    has_persisted_ref = True
                elif len(targets) == 1 and row_ref:
                    persisted_refs[int(target['id'])] = row_ref
                    has_persisted_ref = True
        if not is_compensation and not has_persisted_ref:
            if not execution_payload:
                raise ec.EffectContractError(
                    ec.EFFECT_REF_REQUIRED,
                    '变更缺少已固化 ExecutionRef，拒绝无引用执行')
            if not self.is_legacy_execution_payload_enabled():
                raise ec.EffectContractError(
                    ec.EFFECT_REF_REQUIRED,
                    '旧 execution_payload 兼容路径已关闭，请提供 ExecutionRef')
            self._audit(row['change_code'], 'GOV_LEGACY_EXECUTION_PAYLOAD_USED',
                        actor_id=_actor_fields(actor)[0] or row.get('requested_by'),
                        extra={'change_code': row['change_code'],
                               'target_count': len(targets)})
        if not is_compensation and len(targets) == 1:
            single_ref = persisted_refs.get(int(targets[0]['id'])) or {}
            ref_plan = str(single_ref.get('plan_hash') or '')
            change_plan = str(row.get('plan_hash') or '')
            if ref_plan and change_plan and ref_plan != change_plan:
                raise ChangeControlError(
                    cc.CHANGE_PLAN_MISMATCH,
                    'execution_ref.plan_hash 与变更 plan_hash 不一致')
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
            receipt_obj: Optional[Dict[str, Any]] = None
            target_ref = persisted_refs.get(int(target['id']))
            try:
                if is_compensation:
                    outcome = self._compensate_target(
                        row, target,
                        actor={'id': actor_id, 'type': actor_type})
                    receipt_obj = outcome.get('receipt')
                elif target_ref:
                    exec_result = effect_service.execute(
                        row, target, target_ref,
                        actor={'id': actor_id, 'type': actor_type})
                    outcome = dict(exec_result.get('outcome') or {})
                    outcome['status'] = str(
                        exec_result.get('status') or outcome.get('status')
                        or 'failed')
                    receipt_obj = exec_result.get('receipt')
                else:
                    outcome = self._apply_target(
                        row, target,
                        actor={'id': actor_id, 'type': actor_type},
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
            if receipt_obj:
                try:
                    update['receipt_json'] = json.dumps(
                        ec.validate_receipt(receipt_obj),
                        ensure_ascii=False, sort_keys=True)
                except Exception:  # noqa: BLE001
                    update['receipt_json'] = json.dumps(
                        dict(receipt_obj), ensure_ascii=False, sort_keys=True,
                        default=str)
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
        error_code = None
        if final_status in ('failed', 'partially_applied'):
            for target in result.get('targets') or ():
                if target.get('error_code'):
                    error_code = target.get('error_code')
                    break
        _emit_governance_event({
            'event': ('change_compensated' if is_compensation
                      else 'change_executed'),
            'change_id': row.get('change_code'),
            'tenant_id': row.get('tenant_id'),
            'env': row.get('env'),
            'effect_kind': row.get('effect_kind') or row.get('change_type'),
            'outcome': final_status,
            'error_code': error_code,
        })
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
