# -*- coding: utf-8 -*-
"""统一变更控制面：策略决策服务（PolicyDecisionService，PR-1.1 / TG-1.1）。

边界（spec-saas-transport-agent-governance §4.3.4/§6.1/§17.4）：
  · 只调用 ``meta/core/policy_decision_contract.py`` 的确定性内置策略
    ``evaluate_builtin``（不引入脚本/表达式求值/外部引擎）；
  · 每次评估写 ``policy_decisions``（append-only）并记业务审计，摘要只存
    稳定原因码/白名单输入摘要，不存 payload/密钥；
  · 任意异常/未知情形 fail-closed 返回 ``deny``；落库失败按引擎不可用拒绝
    （``POLICY_ENGINE_UNAVAILABLE``），调用方不得继续执行受保护动作。
"""
from __future__ import annotations

import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

from meta.core import policy_decision_contract as policy
from meta.core.policy_decision_contract import PolicyDecisionError

OBJECT_TYPE = 'policy_decision'
TABLE = 'governance_policy_decisions'
MAX_ACTION_LENGTH = 48


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _action_name(action: Any) -> str:
    if isinstance(action, Mapping):
        name = action.get('name') or action.get('action')
    else:
        name = action
    return str(name or '').strip()


def _subject_fields(subject: Any) -> Dict[str, str]:
    if isinstance(subject, Mapping):
        return {
            'type': str(subject.get('type') or 'user').strip().lower(),
            'id': str(subject.get('id') or subject.get('subject_id') or '').strip(),
        }
    return {'type': 'user', 'id': str(subject or '').strip()}


def _resource_fields(resource: Any) -> Dict[str, str]:
    if isinstance(resource, Mapping):
        return {
            'type': str(resource.get('type') or '').strip(),
            'id': str(
                resource.get('id') if resource.get('id') is not None
                else resource.get('resource_id') or '').strip(),
        }
    return {'type': '', 'id': str(resource or '').strip()}


def _input_hash(action_name: str, subject: Mapping[str, str],
                resource: Mapping[str, str], *, tenant_id: Any, env: Any,
                risk_level: Any, target_count: Any) -> str:
    payload = {
        'action': action_name,
        'subject': {'type': subject['type'], 'id': subject['id']},
        'resource': {'type': resource['type'], 'id': resource['id']},
        'tenant_id': tenant_id,
        'env': env,
        'risk_level': risk_level,
        'target_count': target_count,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _new_decision_code(now_iso: str) -> str:
    day = str(now_iso)[:10].replace('-', '') or datetime.now(
        timezone.utc).strftime('%Y%m%d')
    return 'PD-%s-%s' % (day, secrets.token_hex(4))


class PolicyDecisionService:
    """策略评估与决策日志落库（append-only；fail-closed）。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    def _emit(self, result: Mapping[str, Any], started: float) -> None:
        try:
            from meta.core.governance_otel import record_governance_event
            reasons = list(result.get('reason_codes') or ())
            record_governance_event({
                'event': 'policy_decision',
                'change_id': result.get('change_request_id'),
                'tenant_id': result.get('tenant_id'),
                'env': result.get('env'),
                'agent_id': (
                    result.get('subject_id')
                    if str(result.get('subject_type') or '') == 'agent'
                    else None),
                'outcome': result.get('effect'),
                'error_code': (
                    reasons[0] if result.get('effect') == 'deny'
                    and reasons else None),
                'policy_version': result.get('policy_version'),
            }, duration_ms=(time.perf_counter() - started) * 1000)
        except Exception:  # noqa: BLE001 - 观测失败不阻断策略决策
            pass

    def evaluate(
        self,
        subject: Any,
        action: Any,
        resource: Any,
        *,
        tenant_id: Optional[int] = None,
        env: Optional[str] = None,
        risk_level: str = 'low',
        target_count: int = 1,
        change_request_id: Optional[int] = None,
        persist: bool = True,
        now: Any = None,
        config_version: Optional[str] = None,
    ) -> Dict[str, Any]:
        """评估受治理动作并落库决策日志；返回含 decision_code/effect 的结果。"""
        started = time.perf_counter()
        subject_fields = _subject_fields(subject)
        resource_fields = _resource_fields(resource)
        action_name = _action_name(action)
        if not action_name or len(action_name) > MAX_ACTION_LENGTH:
            decision = {
                'effect': 'deny',
                'reason_codes': (policy.POLICY_INPUT_INVALID,),
                'engine': 'builtin',
                'policy_set_version': policy.BUILTIN_POLICY_SET_VERSION,
                'policy_version': policy.BUILTIN_POLICY_SET_VERSION,
                'config_version': str(
                    config_version or policy.DEFAULT_CONFIG_VERSION),
                'risk_level': 'low',
                'obligations': {},
                'input_summary': {},
                'next_actions': ('fix_reason',),
            }
        else:
            decision = policy.evaluate_builtin(
                subject, action, resource, env=env, risk_level=risk_level,
                target_count=target_count, config_version=config_version)
        effect = str(decision.get('effect') or 'deny')
        if effect not in policy.EFFECTS:
            decision = policy.engine_unavailable_decision()
            effect = decision['effect']
        # fail-closed：任何异常/输入非法/reason 非白名单都按 deny 处理
        try:
            summary = policy.validate_summary_json({
                'reason_codes': list(decision.get('reason_codes') or ()),
                'obligations': dict(decision.get('obligations') or {}),
                'input_summary': dict(decision.get('input_summary') or {}),
                'policy_version': decision.get('policy_version'),
                'config_version': decision.get('config_version'),
                'next_actions': list(decision.get('next_actions') or ()),
            })
        except PolicyDecisionError:
            decision = policy.engine_unavailable_decision()
            effect = decision['effect']
            summary = {
                'reason_codes': (policy.POLICY_ENGINE_UNAVAILABLE,),
                'obligations': {},
                'input_summary': {},
                'policy_version': policy.BUILTIN_POLICY_SET_VERSION,
                'config_version': str(
                    config_version or policy.DEFAULT_CONFIG_VERSION),
                'next_actions': ('contact_admin',),
            }
        now_iso = str(now or _utc_now())
        hash_value = _input_hash(
            action_name or 'invalid', subject_fields, resource_fields,
            tenant_id=tenant_id, env=env, risk_level=risk_level,
            target_count=target_count)
        decision_code = _new_decision_code(now_iso)
        result: Dict[str, Any] = {
            'id': None,
            'decision_code': decision_code,
            'change_request_id': change_request_id,
            'action': action_name,
            'subject_type': subject_fields['type'],
            'subject_id': subject_fields['id'],
            'resource_type': resource_fields['type'],
            'resource_id': resource_fields['id'],
            'tenant_id': tenant_id,
            'env': env,
            'effect': effect,
            'reason_codes': list(summary['reason_codes']),
            'obligations': dict(summary['obligations']),
            'input_summary': dict(summary['input_summary']),
            'risk_level': decision.get('risk_level', risk_level),
            'input_hash': hash_value,
            'policy_set_version': str(
                decision.get('policy_set_version')
                or policy.BUILTIN_POLICY_SET_VERSION),
            'policy_version': summary['policy_version'],
            'config_version': summary['config_version'],
            'next_actions': list(summary['next_actions']),
            'engine': str(decision.get('engine') or 'builtin'),
            'evaluated_at': now_iso,
        }
        if not persist:
            self._emit(result, started)
            return result
        row: Dict[str, Any] = {
            'decision_code': decision_code,
            'change_request_id': change_request_id,
            'action': action_name[:MAX_ACTION_LENGTH],
            'subject_type': subject_fields['type'][:16] or 'user',
            'subject_id': subject_fields['id'][:64],
            'resource_type': resource_fields['type'][:48],
            'resource_id': resource_fields['id'][:128],
            'effect': effect,
            'reason_codes_json': json.dumps(
                list(summary['reason_codes']), ensure_ascii=False),
            'input_hash': hash_value,
            'policy_set_version': result['policy_set_version'][:32],
            'engine': result['engine'][:24],
            'evaluated_at': now_iso,
        }
        if tenant_id is not None:
            row['tenant_id'] = int(tenant_id)
        if env is not None:
            row['env'] = str(env)[:16]
        try:
            with self.ds.transaction():
                decision_id = self.ds.insert(TABLE, row)
        except Exception as exc:  # noqa: BLE001 - 落库失败按引擎不可用 fail-closed
            raise PolicyDecisionError(
                policy.POLICY_ENGINE_UNAVAILABLE,
                '策略决策落库失败: %s' % exc) from exc
        result['id'] = decision_id
        self._audit(result)
        self._emit(result, started)
        return result

    def _audit(self, result: Mapping[str, Any]) -> None:
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type=OBJECT_TYPE,
                object_id=result.get('decision_code'),
                action='GOV_POLICY_EVALUATE',
                user_id=result.get('subject_id'),
                user_name=result.get('subject_id'),
                extra_data={
                    'decision_code': result.get('decision_code'),
                    'change_request_id': result.get('change_request_id'),
                    'effect': result.get('effect'),
                    'reason_codes': list(result.get('reason_codes') or ()),
                    'action': result.get('action'),
                    'tenant_id': result.get('tenant_id'),
                    'env': result.get('env'),
                    'policy_version': result.get('policy_version'),
                    'config_version': result.get('config_version'),
                    'next_actions': list(
                        result.get('next_actions') or ()),
                })
        except Exception:  # noqa: BLE001 - 审计失败不阻断业务
            pass

    def _row_to_dict(self, row: Mapping[str, Any]) -> Dict[str, Any]:
        item = dict(row)
        try:
            reasons = json.loads(item.pop('reason_codes_json', '[]') or '[]')
        except (ValueError, TypeError):
            reasons = []
        item['reason_codes'] = reasons if isinstance(reasons, list) else []
        return item

    def get(self, decision_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TABLE), (decision_id,))
        if not rows:
            return None
        return self._row_to_dict(rows[0])

    def list_for_change(self, change_request_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_request_id = ? ORDER BY id ASC'
            .format(TABLE), (change_request_id,))
        return [self._row_to_dict(row) for row in rows]


def get_policy_decision_service() -> PolicyDecisionService:
    return PolicyDecisionService()


__all__ = [
    'PolicyDecisionService',
    'PolicyDecisionError',
    'get_policy_decision_service',
    'OBJECT_TYPE',
    'TABLE',
]
