# -*- coding: utf-8 -*-
"""AI Agent 治理服务（PR-1.5 / TG-1.4，spec §4.3.7/§4.4.4/§9.2–§9.3/§17.4）。

约束：
  · 词表/状态机/scope/预算/证据白名单全部委托
    ``meta/core/agent_governance_contract.py`` 与 policy_decision_contract；
  · Agent 默认 read_only、永不可审批；主体不存 token/凭证明文；
  · agent_tool_invocations 只追加（只 INSERT，禁止 UPDATE/DELETE），
    仅存 args_hash/摘要/度量，拒绝参数原文/prompt/密钥；
  · 负向优先：scope 越界/自治不足/预算超限/写动作无有效变更均 fail-closed，
    并写 policy_decision（可用时）与工具调用证据。
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional

from meta.core import agent_governance_contract as ac
from meta.core import policy_decision_contract as policy
from meta.core.agent_governance_contract import AgentGovernanceError, _fail

logger = logging.getLogger(__name__)

PRINCIPALS_TABLE = 'agent_principals'
RUNS_TABLE = 'agent_runs'
TOOL_CALLS_TABLE = 'agent_tool_invocations'
CHANGES_TABLE = 'governance_change_requests'
POLICY_TABLE = 'governance_policy_decisions'
_WRITE_TOOL_TOKENS = (
    'write', 'execute', 'apply', 'install', 'upgrade', 'delete', 'remove',
    'update', 'create', 'set', 'rollback', 'submit', 'publish', 'push')


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _emit_governance_event(event: Mapping[str, Any], **kwargs: Any) -> None:
    try:
        from meta.core.governance_otel import record_governance_event
        record_governance_event(event, **kwargs)
    except Exception:  # noqa: BLE001 - 观测失败不阻断 Agent 治理业务
        pass


def _classify_agent_error(error_code: Any) -> str:
    code = str(error_code or '').upper()
    if not code:
        return 'none'
    if 'BUDGET' in code:
        return 'budget'
    if 'SCOPE' in code:
        return 'scope'
    if 'AUTONOMY' in code:
        return 'autonomy'
    if code.startswith('AGENT_'):
        return 'policy'
    return 'execution'


def _scope_json_obj(raw: Any) -> Dict[str, Any]:
    """PG jsonb 列直接返回 dict，SQLite 返回 JSON 文本，统一归一为 dict。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode('utf-8')
    if not raw:
        return {}
    return json.loads(raw)


class AgentGovernanceService:
    """Agent 主体/运行/工具调用证据与策略联动。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------ 基础
    def _audit(self, action: str, object_id: Any, *, actor: Any = None,
               extra: Optional[Mapping[str, Any]] = None) -> None:
        try:
            from meta.core.audit_service import AuditService
            AuditService(self.ds).log(
                object_type='agent_governance', object_id=str(object_id),
                action=action, user_id=str(actor or ''),
                user_name=str(actor or ''), extra_data=dict(extra or {}))
        except Exception:  # noqa: BLE001 - 审计失败不阻断主流程
            pass

    @staticmethod
    def _encode_scope(scope: Mapping[str, Any]) -> str:
        return json.dumps({
            'tenants': list(scope.get('tenants') or ()),
            'envs': list(scope.get('envs') or ()),
            'tools': list(scope.get('tools') or ()),
            'repos': list(scope.get('repos') or ()),
            'max_budget_usd': scope.get('max_budget_usd'),
        }, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _decode_principal(row: Mapping[str, Any]) -> Dict[str, Any]:
        item = dict(row)
        try:
            raw = item.get('scope_json')
            item['scope'] = json.loads(raw) if isinstance(raw, str) else (
                raw or {})
        except Exception:  # noqa: BLE001
            item['scope'] = {}
        item.pop('scope_json', None)
        return item

    def _load_principal_row(self, code: Any) -> Dict[str, Any]:
        text = str(code or '').strip()
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE principal_code = ?'.format(
                PRINCIPALS_TABLE), (text,))
        if not rows:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'Agent 主体不存在: %s' % text)
        return dict(rows[0])

    def _load_run_row(self, run_id: Any) -> Dict[str, Any]:
        try:
            rid = int(run_id)
        except (TypeError, ValueError):
            raise AgentGovernanceError(ac.AGENT_INVALID, 'run_id 必须为整数')
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(RUNS_TABLE), (rid,))
        if not rows:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'Agent run 不存在: %s' % run_id)
        return dict(rows[0])

    def _deny_decision(self, principal: Mapping[str, Any], action_name: str,
                       resource: Mapping[str, Any], run: Mapping[str, Any],
                       reason_code: str, effect: str = 'deny') -> Optional[int]:
        """落一条 deny 策略决策（直接写 append-only 表，不绕过白名单校验）。"""
        try:
            now = _now()
            decision_code = 'PD-%s-%s' % (
                now[:10].replace('-', ''), secrets.token_hex(4))
            raw = json.dumps({
                'action': action_name, 'subject': principal.get('principal_code'),
                'resource': dict(resource), 'reason': reason_code,
            }, sort_keys=True, ensure_ascii=False)
            input_hash = hashlib.sha256(raw.encode('utf-8')).hexdigest()
            row: Dict[str, Any] = {
                'decision_code': decision_code,
                'change_request_id': run.get('change_request_id'),
                'action': str(action_name)[:128],
                'subject_type': 'agent',
                'subject_id': str(principal.get('principal_code') or '')[:64],
                'resource_type': str(resource.get('type') or '')[:48],
                'resource_id': str(resource.get('id') or '')[:128],
                'effect': effect,
                'reason_codes_json': json.dumps([reason_code]),
                'input_hash': input_hash,
                'policy_set_version': str(
                    policy.BUILTIN_POLICY_SET_VERSION)[:32],
                'engine': 'builtin',
                'evaluated_at': now,
            }
            if run.get('tenant_id') is not None:
                row['tenant_id'] = int(run['tenant_id'])
            if run.get('env') is not None:
                row['env'] = str(run['env'])[:16]
            with self.ds.transaction():
                decision_id = self.ds.insert(POLICY_TABLE, row)
            _emit_governance_event({
                'event': 'agent_run_denied',
                'agent_id': principal.get('principal_code'),
                'execution_ref': run.get('run_code'),
                'tenant_id': run.get('tenant_id'),
                'env': run.get('env'),
                'outcome': 'denied',
                'error_code': reason_code,
                'policy_version': policy.BUILTIN_POLICY_SET_VERSION,
            })
            return decision_id
        except Exception:  # noqa: BLE001 - 决策日志失败不掩盖主错误
            return None

    def _valid_change_reference(self, change_id: Any) -> bool:
        if change_id in (None, ''):
            return False
        try:
            rows = self.ds.query(
                'SELECT status FROM {0} WHERE id = ?'.format(CHANGES_TABLE),
                (int(change_id),))
        except Exception:  # noqa: BLE001
            return False
        if not rows:
            return False
        return str(dict(rows[0]).get('status') or '') in (
            'approved', 'scheduled', 'applying', 'applied')

    # ------------------------------------------------------------ principals
    def create_principal(
        self, principal_code: Any, *, display_name: str = '',
        owner_user_id: str = '', autonomy_level: str = 'read_only',
        scope: Any = None, principal_type: str = 'agent',
        credential_mode: str = 'short_lived', actor: Any = None,
    ) -> Dict[str, Any]:
        code = str(principal_code or '').strip()
        if not code or len(code) > 64:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'principal_code 必须非空且不超过 64 字符')
        ptype = str(principal_type or 'agent').strip().lower()
        if ptype not in ac.PRINCIPAL_TYPES:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'principal_type 非法: %s' % principal_type)
        level = str(autonomy_level or ac.DEFAULT_AUTONOMY_LEVEL).strip().lower()
        if level not in ac.AUTONOMY_LEVELS:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'autonomy_level 非法: %s' % autonomy_level)
        cred = str(credential_mode or 'short_lived').strip().lower()
        if cred not in ac.CREDENTIAL_MODES:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'credential_mode 固定 short_lived')
        normalized_scope = ac.validate_scope(scope)
        existing = self.ds.query(
            'SELECT id FROM {0} WHERE principal_code = ?'.format(
                PRINCIPALS_TABLE), (code,))
        if existing:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'principal_code 已存在: %s' % code)
        now = _now()
        with self.ds.transaction():
            pid = self.ds.insert(PRINCIPALS_TABLE, {
                'principal_code': code,
                'principal_type': ptype,
                'display_name': str(display_name or '')[:120],
                'owner_user_id': str(owner_user_id or '')[:64],
                'autonomy_level': level,
                'scope_json': self._encode_scope(normalized_scope),
                'credential_mode': cred,
                'status': 'active',
                'created_at': now,
                'updated_at': now,
            })
        self._audit('AGENT_PRINCIPAL_CREATED', code, actor=actor,
                    extra={'principal_type': ptype, 'autonomy_level': level})
        return self.get_principal(code)

    def update_principal(
        self, principal_code: Any, *, display_name: Optional[str] = None,
        owner_user_id: Optional[str] = None,
        autonomy_level: Optional[str] = None, scope: Any = None,
        status: Optional[str] = None, actor: Any = None,
    ) -> Dict[str, Any]:
        row = self._load_principal_row(principal_code)
        current_status = str(row.get('status') or '')
        if current_status == 'revoked' and status != 'revoked':
            raise AgentGovernanceError(
                ac.AGENT_INVALID, '已撤销主体不可恢复或修改')
        fields: Dict[str, Any] = {}
        if display_name is not None:
            fields['display_name'] = str(display_name)[:120]
        if owner_user_id is not None:
            fields['owner_user_id'] = str(owner_user_id)[:64]
        if autonomy_level is not None:
            level = str(autonomy_level).strip().lower()
            if level not in ac.AUTONOMY_LEVELS:
                raise AgentGovernanceError(
                    ac.AGENT_INVALID, 'autonomy_level 非法: %s' % autonomy_level)
            if ac.AUTONOMY_LEVEL_RANK[level] > ac.AUTONOMY_LEVEL_RANK.get(
                    str(row.get('autonomy_level') or 'read_only'), 0):
                raise AgentGovernanceError(
                    ac.AGENT_AUTONOMY_EXCEEDED,
                    '不得把主体自治级别上调超过当前上限')
            fields['autonomy_level'] = level
        if scope is not None:
            fields['scope_json'] = self._encode_scope(ac.validate_scope(scope))
        if status is not None:
            target = str(status).strip().lower()
            if target not in ac.PRINCIPAL_STATUSES:
                raise AgentGovernanceError(
                    ac.AGENT_INVALID, 'status 非法: %s' % status)
            if target == 'revoked':
                fields['revoked_at'] = _now()
            fields['status'] = target
        if not fields:
            return self._decode_principal(row)
        fields['updated_at'] = _now()
        assignments = ', '.join('%s = ?' % key for key in fields)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(
                    PRINCIPALS_TABLE, assignments),
                tuple(fields.values()) + (int(row['id']),))
        self._audit('AGENT_PRINCIPAL_UPDATED',
                    row.get('principal_code'), actor=actor,
                    extra={'fields': sorted(fields)})
        return self.get_principal(row['principal_code'])

    def get_principal(self, principal_code: Any) -> Dict[str, Any]:
        return self._decode_principal(self._load_principal_row(principal_code))

    def list_principals(self, *, status: Optional[str] = None
                        ) -> List[Dict[str, Any]]:
        sql = 'SELECT * FROM {0}'.format(PRINCIPALS_TABLE)
        params: List[Any] = []
        if status not in (None, ''):
            sql += ' WHERE status = ?'
            params.append(str(status))
        sql += ' ORDER BY id DESC'
        rows = self.ds.query(sql, tuple(params))
        return [self._decode_principal(row) for row in rows or ()]

    # ------------------------------------------------------------------ runs
    def start_run(
        self, principal_code: Any, *, task_ref: str,
        tenant_id: Any = None, env: Optional[str] = None,
        worktree: Optional[str] = None, branch: Optional[str] = None,
        commit_sha: Optional[str] = None,
        requested_autonomy: Optional[str] = None,
        parent_run_id: Any = None, change_request_id: Any = None,
        evidence_uri: str = '', actor: Any = None,
    ) -> Dict[str, Any]:
        principal = self._load_principal_row(principal_code)
        code = str(principal.get('principal_code'))
        if str(principal.get('status') or '') != 'active':
            raise AgentGovernanceError(
                ac.AGENT_INVALID,
                '主体状态不可启动 run: %s' % principal.get('status'))
        scope = _scope_json_obj(principal.get('scope_json'))
        if (tenant_id is not None or env not in (None, '')) and not ac.scope_allows(
                scope, tenant_id=tenant_id, env=env):
            _pid = self._deny_decision(
                principal, 'plan', {'type': 'run', 'id': str(code)},
                {'tenant_id': tenant_id, 'env': env,
                 'change_request_id': change_request_id},
                ac.AGENT_SCOPE_DENIED)
            raise AgentGovernanceError(
                ac.AGENT_SCOPE_DENIED,
                '目标 tenant/env 超出主体 scope（policy_decision=%s）' % _pid)
        effective = ac.effective_autonomy(
            principal.get('autonomy_level'), requested_autonomy)
        subject = {
            'type': 'agent', 'id': code,
            'status': str(principal.get('status') or 'active'),
            'autonomy_level': effective,
        }
        from meta.services.policy_decision_service import PolicyDecisionService
        decision = PolicyDecisionService(self.ds).evaluate(
            subject, {'name': 'plan'},
            {'type': 'agent_run', 'id': str(principal.get('principal_code'))},
            tenant_id=int(tenant_id) if tenant_id is not None else None,
            env=env,
            change_request_id=(
                int(change_request_id)
                if change_request_id not in (None, '') else None))
        now = _now()
        run_code = 'RUN-%s-%s' % (
            now[:10].replace('-', ''), secrets.token_hex(4))
        effect = str(decision.get('effect') or 'deny')
        status = 'rejected' if effect == 'deny' else 'running'
        error_code = (
            str((decision.get('reason_codes') or [ac.AGENT_INVALID])[0])
            if effect == 'deny' else None)
        with self.ds.transaction():
            run_id = self.ds.insert(RUNS_TABLE, {
                'run_code': run_code,
                'agent_principal_id': int(principal['id']),
                'parent_run_id': (
                    int(parent_run_id)
                    if parent_run_id not in (None, '') else None),
                'task_ref': str(task_ref or '')[:200],
                'worktree': str(worktree)[:512] if worktree else None,
                'branch': str(branch)[:256] if branch else None,
                'commit_sha': str(commit_sha)[:64] if commit_sha else None,
                'tenant_id': (
                    int(tenant_id) if tenant_id is not None else None),
                'env': str(env)[:16] if env else None,
                'autonomy_level': effective,
                'status': status,
                'policy_decision_id': decision.get('id'),
                'change_request_id': (
                    int(change_request_id)
                    if change_request_id not in (None, '') else None),
                'token_usage': 0,
                'cost_usd': 0.0,
                'tool_call_count': 0,
                'evidence_uri': str(evidence_uri or '')[:512] or None,
                'error_code': error_code,
                'started_at': now if status == 'running' else None,
                'finished_at': now if status == 'rejected' else None,
                'created_at': now,
            })
        self._audit('AGENT_RUN_STARTED', run_code, actor=actor,
                    extra={'principal_code': code,
                           'status': status,
                           'effect': effect,
                           'autonomy_level': effective})
        _emit_governance_event({
            'event': 'agent_run_started',
            'agent_id': code,
            'execution_ref': run_code,
            'tenant_id': tenant_id,
            'env': env,
            'outcome': status,
            'error_code': error_code,
            'policy_version': decision.get('policy_version'),
        })
        return self._load_run_row(run_id)

    def finish_run(
        self, run_id: Any, *, status: Optional[str] = None,
        token_usage: Any = None, cost_usd: Any = None,
        evidence_uri: Optional[str] = None, error_code: Optional[str] = None,
        actor: Any = None,
    ) -> Dict[str, Any]:
        run = self._load_run_row(run_id)
        target = str(status or 'succeeded').strip().lower()
        ac.validate_transition(run.get('status'), target)
        principal = self._load_principal_row_by_id(run['agent_principal_id'])
        scope = _scope_json_obj(principal.get('scope_json'))
        new_cost = (
            float(cost_usd) if cost_usd is not None
            else float(run.get('cost_usd') or 0))
        if new_cost < 0 or (isinstance(cost_usd, bool)):
            raise AgentGovernanceError(ac.AGENT_INVALID, 'cost_usd 非法')
        now = _now()
        fields: Dict[str, Any] = {
            'status': target,
            'finished_at': now,
        }
        if token_usage is not None:
            if isinstance(token_usage, bool) or not isinstance(
                    token_usage, int) or token_usage < 0:
                raise AgentGovernanceError(
                    ac.AGENT_INVALID, 'token_usage 必须为非负整数')
            fields['token_usage'] = token_usage
        fields['cost_usd'] = new_cost
        if evidence_uri is not None:
            fields['evidence_uri'] = str(evidence_uri)[:512] or None
        if error_code is not None:
            fields['error_code'] = str(error_code)[:48]
        if ac.budget_exceeded(scope, new_cost):
            fields['status'] = 'failed' if target == 'succeeded' else target
            fields['error_code'] = ac.AGENT_BUDGET_EXCEEDED
            assignments = ', '.join('%s = ?' % key for key in fields)
            with self.ds.transaction():
                self.ds.execute(
                    'UPDATE {0} SET {1} WHERE id = ?'.format(
                        RUNS_TABLE, assignments),
                    tuple(fields.values()) + (int(run['id']),))
            self._audit('AGENT_BUDGET_EXCEEDED', run['run_code'], actor=actor,
                        extra={'cost_usd': new_cost})
            _emit_governance_event({
                'event': 'agent_budget_exceeded',
                'agent_id': principal.get('principal_code'),
                'execution_ref': run.get('run_code'),
                'tenant_id': run.get('tenant_id'),
                'env': run.get('env'),
                'outcome': 'budget_exceeded',
                'error_code': ac.AGENT_BUDGET_EXCEEDED,
            })
            raise AgentGovernanceError(
                ac.AGENT_BUDGET_EXCEEDED,
                '成本 %.4f 超过主体预算上限 %.4f'
                % (new_cost, scope.get('max_budget_usd')))
        assignments = ', '.join('%s = ?' % key for key in fields)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(
                    RUNS_TABLE, assignments),
                tuple(fields.values()) + (int(run['id']),))
        self._audit('AGENT_RUN_FINISHED', run['run_code'], actor=actor,
                    extra={'status': target, 'cost_usd': new_cost})
        _emit_governance_event({
            'event': 'agent_run_finished',
            'agent_id': principal.get('principal_code'),
            'execution_ref': run.get('run_code'),
            'tenant_id': run.get('tenant_id'),
            'env': run.get('env'),
            'outcome': fields.get('status') or target,
            'error_code': fields.get('error_code') or error_code,
        })
        return self._load_run_row(run['id'])

    def get_run_summary(
        self, run_id: Any, *, viewer: Optional[Mapping[str, Any]] = None,
        tenant_id: Any = None,
    ) -> Dict[str, Any]:
        """Agent/人类只读查询单个 run 的 trace/错误分类/预算摘要（租户隔离）。"""
        run = self._load_run_row(run_id)
        principal = self._load_principal_row_by_id(run['agent_principal_id'])
        code = str(principal.get('principal_code') or '')
        viewer = dict(viewer or {})
        viewer_type = str(viewer.get('type') or 'user').lower()
        viewer_id = str(viewer.get('id') or '').strip()
        if viewer_type == 'agent':
            allowed_ids = {code, 'agent:%s' % code, str(principal.get('id'))}
            if viewer_id not in allowed_ids:
                _emit_governance_event({
                    'event': 'agent_run_denied',
                    'agent_id': viewer_id,
                    'execution_ref': run.get('run_code'),
                    'tenant_id': run.get('tenant_id'),
                    'env': run.get('env'),
                    'outcome': 'denied',
                    'error_code': ac.AGENT_SCOPE_DENIED,
                })
                raise AgentGovernanceError(
                    ac.AGENT_SCOPE_DENIED,
                    'Agent 不可查询其他主体的 run: %s' % viewer_id)
        if tenant_id not in (None, '') and run.get('tenant_id') is not None:
            if int(tenant_id) != int(run['tenant_id']):
                _emit_governance_event({
                    'event': 'agent_run_denied',
                    'agent_id': viewer_id or None,
                    'execution_ref': run.get('run_code'),
                    'tenant_id': tenant_id,
                    'env': run.get('env'),
                    'outcome': 'denied',
                    'error_code': ac.AGENT_SCOPE_DENIED,
                })
                raise AgentGovernanceError(
                    ac.AGENT_SCOPE_DENIED,
                    '跨租户 run 查询被拒绝（tenant mismatch）')
        scope = _scope_json_obj(principal.get('scope_json'))
        cost = float(run.get('cost_usd') or 0)
        max_budget = scope.get('max_budget_usd')
        max_budget_f = (
            float(max_budget) if isinstance(
                max_budget, (int, float)) and not isinstance(max_budget, bool)
            else None)
        remaining = (
            max(0.0, max_budget_f - cost) if max_budget_f is not None
            else None)
        error_code = run.get('error_code')
        from meta.core import governance_otel
        trace = governance_otel.find_traces(
            execution_ref=run.get('run_code'), agent_id=code)
        return {
            'run': {
                'id': run.get('id'),
                'run_code': run.get('run_code'),
                'principal_code': code,
                'task_ref': run.get('task_ref'),
                'tenant_id': run.get('tenant_id'),
                'env': run.get('env'),
                'autonomy_level': run.get('autonomy_level'),
                'status': run.get('status'),
                'policy_decision_id': run.get('policy_decision_id'),
                'change_request_id': run.get('change_request_id'),
                'tool_call_count': int(run.get('tool_call_count') or 0),
                'started_at': run.get('started_at'),
                'finished_at': run.get('finished_at'),
                'created_at': run.get('created_at'),
            },
            'error': {
                'has_error': bool(error_code),
                'error_code': error_code,
                'category': _classify_agent_error(error_code),
            },
            'budget': {
                'token_usage': int(run.get('token_usage') or 0),
                'cost_usd': cost,
                'tool_call_count': int(run.get('tool_call_count') or 0),
                'max_budget_usd': max_budget_f,
                'remaining_budget_usd': remaining,
                'budget_exceeded': bool(
                    max_budget_f is not None and cost > max_budget_f),
                'within_budget': bool(
                    max_budget_f is None or cost <= max_budget_f),
            },
            'trace': trace,
        }

    def _load_principal_row_by_id(self, principal_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(PRINCIPALS_TABLE),
            (int(principal_id),))
        if not rows:
            raise AgentGovernanceError(
                ac.AGENT_INVALID, 'Agent 主体不存在: id=%s' % principal_id)
        return dict(rows[0])

    # ------------------------------------------------------------ tool calls
    def record_tool_call(
        self, run_id: Any, evidence: Mapping[str, Any], *,
        action_name: Optional[str] = None, actor: Any = None,
    ) -> Dict[str, Any]:
        run = self._load_run_row(run_id)
        if str(run.get('status') or '') != 'running':
            raise AgentGovernanceError(
                ac.AGENT_INVALID,
                'run 非 running 状态不可记录工具调用: %s' % run.get('status'))
        principal = self._load_principal_row_by_id(run['agent_principal_id'])
        normalized = ac.validate_tool_call_evidence(evidence)
        scope = _scope_json_obj(principal.get('scope_json'))
        tool_name = normalized['tool_name']
        attempt_action = str(action_name or '').strip().lower()
        if not attempt_action:
            lowered = tool_name.lower()
            attempt_action = (
                'execute' if any(tok in lowered for tok in _WRITE_TOOL_TOKENS)
                else 'read')
        now = _now()
        if not ac.scope_allows(
                scope, tenant_id=run.get('tenant_id'), env=run.get('env'),
                tool=tool_name):
            pid = self._deny_decision(
                principal, attempt_action,
                {'type': 'tool', 'id': tool_name}, run,
                ac.AGENT_SCOPE_DENIED)
            self._insert_invocation(
                run, normalized, effect='deny', status='denied',
                policy_decision_id=pid, now=now)
            raise AgentGovernanceError(
                ac.AGENT_SCOPE_DENIED,
                '工具超出主体 scope: %s' % tool_name)
        if not ac.autonomy_allows(run.get('autonomy_level'), attempt_action):
            pid = self._deny_decision(
                principal, attempt_action,
                {'type': 'tool', 'id': tool_name}, run,
                ac.AGENT_AUTONOMY_EXCEEDED)
            self._insert_invocation(
                run, normalized, effect='deny', status='denied',
                policy_decision_id=pid, now=now)
            raise AgentGovernanceError(
                ac.AGENT_AUTONOMY_EXCEEDED,
                '自治级别 %s 不允许动作 %s'
                % (run.get('autonomy_level'), attempt_action))
        from meta.services.policy_decision_service import PolicyDecisionService
        subject = {
            'type': 'agent', 'id': str(principal.get('principal_code')),
            'status': str(principal.get('status') or 'active'),
            'autonomy_level': str(run.get('autonomy_level') or 'read_only'),
        }
        decision = PolicyDecisionService(self.ds).evaluate(
            subject, {'name': attempt_action},
            {'type': 'tool', 'id': tool_name},
            tenant_id=run.get('tenant_id'), env=run.get('env'),
            change_request_id=run.get('change_request_id'))
        effect = str(decision.get('effect') or 'deny')
        decision_id = decision.get('id')
        if effect == 'deny':
            self._insert_invocation(
                run, normalized, effect='deny', status='denied',
                policy_decision_id=decision_id, now=now)
            raise AgentGovernanceError(
                ac.AGENT_AUTONOMY_EXCEEDED,
                '策略拒绝工具调用: %s (%s)'
                % (tool_name, ','.join(decision.get('reason_codes') or ())))
        if effect == 'require_approval' and not self._valid_change_reference(
                run.get('change_request_id')):
            self._insert_invocation(
                run, normalized, effect=effect, status='denied',
                policy_decision_id=decision_id, now=now)
            raise AgentGovernanceError(
                ac.AGENT_AUTONOMY_EXCEEDED,
                '写操作需要绑定有效变更/审批: %s' % tool_name)
        cost = normalized.get('cost_usd')
        if cost is not None and not ac.budget_exceeded(
                scope, float(run.get('cost_usd') or 0) + float(cost)):
            pass
        elif cost is not None and ac.budget_exceeded(
                scope, float(run.get('cost_usd') or 0) + float(cost)):
            pid = self._deny_decision(
                principal, attempt_action,
                {'type': 'tool', 'id': tool_name}, run,
                ac.AGENT_BUDGET_EXCEEDED)
            self._insert_invocation(
                run, normalized, effect='deny', status='denied',
                policy_decision_id=pid, now=now)
            raise AgentGovernanceError(
                ac.AGENT_BUDGET_EXCEEDED,
                '工具成本将超过主体预算上限: %s' % tool_name)
        invocation = self._insert_invocation(
            run, normalized, effect=effect,
            status=normalized['status'], policy_decision_id=decision_id,
            now=now)
        # 更新 run 观测字段（只更新 run，证据表保持 append-only）
        new_cost = float(run.get('cost_usd') or 0) + float(cost or 0)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET tool_call_count = tool_call_count + 1, '
                'cost_usd = ? WHERE id = ?'.format(RUNS_TABLE),
                (new_cost, int(run['id'])))
        self._audit('AGENT_TOOL_CALL_RECORDED', run['run_code'], actor=actor,
                    extra={'tool_name': tool_name, 'status': normalized['status'],
                           'effect': effect})
        _emit_governance_event({
            'event': 'agent_tool_call',
            'agent_id': principal.get('principal_code'),
            'execution_ref': run.get('run_code'),
            'tenant_id': run.get('tenant_id'),
            'env': run.get('env'),
            'outcome': normalized['status'],
            'error_code': None,
        })
        return invocation

    def _insert_invocation(
        self, run: Mapping[str, Any], normalized: Mapping[str, Any], *,
        effect: str, status: str, policy_decision_id: Any, now: str,
    ) -> Dict[str, Any]:
        record: Dict[str, Any] = {
            'agent_run_id': int(run['id']),
            'tool_name': normalized['tool_name'],
            'args_hash': normalized['args_hash'],
            'redacted_args_digest': normalized.get('redacted_args_digest'),
            'decision_effect': str(effect),
            'policy_decision_id': (
                int(policy_decision_id)
                if policy_decision_id not in (None, '') else None),
            'status': str(status),
            'duration_ms': int(normalized.get('duration_ms') or 0),
            'cost_usd': normalized.get('cost_usd'),
            'created_at': normalized.get('created_at') or now,
        }
        with self.ds.transaction():
            invocation_id = self.ds.insert(TOOL_CALLS_TABLE, record)
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TOOL_CALLS_TABLE),
            (invocation_id,))
        return dict(rows[0]) if rows else record

    def list_runs(self, *, principal_code: Optional[str] = None,
                  tenant_id: Any = None) -> List[Dict[str, Any]]:
        sql = 'SELECT r.* FROM {0} r'.format(RUNS_TABLE)
        clauses: List[str] = []
        params: List[Any] = []
        if principal_code:
            sql += ' JOIN {0} p ON p.id = r.agent_principal_id'.format(
                PRINCIPALS_TABLE)
            clauses.append('p.principal_code = ?')
            params.append(str(principal_code))
        if tenant_id not in (None, ''):
            clauses.append('r.tenant_id = ?')
            params.append(int(tenant_id))
        if clauses:
            sql += ' WHERE ' + ' AND '.join(clauses)
        sql += ' ORDER BY r.id DESC LIMIT 200'
        return [dict(row) for row in self.ds.query(sql, tuple(params)) or ()]

    def list_tool_calls(self, run_id: Any) -> List[Dict[str, Any]]:
        run = self._load_run_row(run_id)
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE agent_run_id = ? ORDER BY id ASC'.format(
                TOOL_CALLS_TABLE), (int(run['id']),))
        return [dict(row) for row in rows or ()]


def get_agent_governance_service() -> AgentGovernanceService:
    return AgentGovernanceService()


__all__ = ['AgentGovernanceService', 'get_agent_governance_service']
