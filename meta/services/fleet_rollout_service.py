# -*- coding: utf-8 -*-
"""多租户舰队渐进发布服务（PR-1.3 / TG-1.2，spec §4.3.5/§4.4.3/§7.2–§7.3/§17.4）。

边界：
  · 词表/状态机/环完整性校验全部委托 ``meta/core/fleet_rollout_contract.py``；
  · 不定义健康阈值：健康门控复用 ``tools/lib/package_delivery_ops.py``
    （``collect_package_delivery_health`` + ``evaluate_package_delivery_alerts``），
    异常/摘要缺失一律 fail-closed（视为不健康）；
  · 每 step 独立事务；续跑只处理 pending/failed；成功后写控制面目标引用；
  · 执行面通过可注入 ``executor``（默认委托 ChangeControlService._apply_target），
    健康探针通过可注入 ``health_checker``，便于单测 mock。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Mapping, Optional

from meta.core import change_control_contract as cc
from meta.core import fleet_rollout_contract as rc
from meta.core.fleet_rollout_contract import FleetRolloutError

logger = logging.getLogger(__name__)

PLANS_TABLE = 'rollout_plans'
STEPS_TABLE = 'rollout_steps'
CHANGES_TABLE = 'governance_change_requests'
TARGETS_TABLE = 'governance_change_request_targets'
AUDIT_OBJECT_TYPE = 'fleet_rollout'


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _meta_db():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _actor_id(actor: Any) -> str:
    if isinstance(actor, Mapping):
        return str(actor.get('id') or actor.get('username') or '')
    return str(actor or '')


class FleetRolloutService:
    """rollout_plans / rollout_steps 编排、执行、健康门控与回退。"""

    def __init__(self, data_source=None, *, executor=None,
                 health_checker=None, rollback_executor=None):
        self._ds = data_source
        self._executor = executor
        self._health_checker = health_checker
        self._rollback_executor = rollback_executor
        self._last_health: Dict[str, Any] = {}

    @property
    def ds(self):
        if self._ds is None:
            self._ds = _meta_db()
        return self._ds

    # ------------------------------------------------------------------ 基础
    def _audit(self, plan_id: Any, action: str, *, actor: Any = None,
               change_code: Any = None, extra: Optional[Mapping[str, Any]] = None
               ) -> None:
        try:
            from meta.core.audit_service import AuditService
            payload = {'rollout_plan_id': plan_id,
                       'change_code': change_code}
            payload.update(dict(extra or {}))
            AuditService(self.ds).log(
                object_type=AUDIT_OBJECT_TYPE, object_id=str(plan_id),
                action=action, user_id=_actor_id(actor),
                user_name=_actor_id(actor), extra_data=payload)
        except Exception:  # noqa: BLE001 - 审计失败不阻断状态推进
            pass

    def _load_plan(self, plan_id: Any) -> Dict[str, Any]:
        try:
            pid = int(plan_id)
        except (TypeError, ValueError):
            raise FleetRolloutError(rc.ROLLOUT_INVALID, 'plan_id 必须为整数')
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(PLANS_TABLE), (pid,))
        if not rows:
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID, 'rollout plan 不存在: %s' % plan_id)
        return dict(rows[0])

    def _load_steps(self, plan_id: Any) -> List[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE rollout_plan_id = ? ORDER BY sequence ASC'
            .format(STEPS_TABLE), (int(plan_id),))
        return [dict(row) for row in rows or ()]

    def _load_change(self, change_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(CHANGES_TABLE),
            (int(change_id),))
        return dict(rows[0]) if rows else None

    def _update_plan(self, plan_id: Any, **fields) -> None:
        if not fields:
            return
        assignments = ', '.join('%s = ?' % key for key in fields)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(
                    PLANS_TABLE, assignments),
                tuple(fields.values()) + (int(plan_id),))

    def _update_step(self, step_id: Any, **fields) -> None:
        if not fields:
            return
        assignments = ', '.join('%s = ?' % key for key in fields)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(
                    STEPS_TABLE, assignments),
                tuple(fields.values()) + (int(step_id),))

    def _update_target(self, target_id: Any, **fields) -> None:
        if target_id in (None, '') or not fields:
            return
        assignments = ', '.join('%s = ?' % key for key in fields)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(
                    TARGETS_TABLE, assignments),
                tuple(fields.values()) + (int(target_id),))

    def _set_change_status(self, change: Optional[Mapping[str, Any]],
                           next_status: str) -> None:
        if not change:
            return
        cur = str(change.get('status') or '')
        if cur == next_status:
            return
        try:
            cc.validate_transition(cur, next_status)
        except cc.ChangeControlError:
            return
        now = _now()
        fields = {'status': next_status, 'updated_at': now}
        if cc.is_terminal(next_status) or next_status in (
                'applied', 'partially_applied', 'failed', 'rolled_back',
                'cancelled'):
            fields['finished_at'] = now
        with self.ds.transaction():
            assignments = ', '.join('%s = ?' % key for key in fields)
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(
                    CHANGES_TABLE, assignments),
                tuple(fields.values()) + (int(change['id']),))
        change['status'] = next_status

    def get_plan(self, plan_id: Any) -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        plan['steps'] = self._load_steps(plan['id'])
        change = self._load_change(plan['change_request_id'])
        plan['change_code'] = (change or {}).get('change_code')
        return plan

    # ------------------------------------------------------------ create_plan
    def create_plan(
        self,
        change_code: Any,
        rings: Any,
        *,
        strategy: str = 'all_at_once',
        auto_rollback: bool = True,
        health_gate_ref: str = '',
        actor: Any = None,
    ) -> Dict[str, Any]:
        """为 approved 变更创建 1:1 rollout 计划（draft，变更转 scheduled）。"""
        code = str(change_code or '').strip()
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE change_code = ?'.format(CHANGES_TABLE),
            (code,))
        if not rows:
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID, '变更请求不存在: %s' % code)
        change = dict(rows[0])
        if str(change.get('status')) not in ('approved', 'scheduled'):
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID,
                '变更状态不可创建 rollout: %s' % change.get('status'))
        if strategy not in rc.ROLLOUT_STRATEGIES:
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID, 'strategy 非法: %s' % strategy)
        existing = self.ds.query(
            'SELECT id FROM {0} WHERE change_request_id = ?'.format(PLANS_TABLE),
            (change['id'],))
        if existing:
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID,
                '变更已存在 rollout plan: %s' % existing[0]['id'])
        target_rows = [dict(row) for row in self.ds.query(
            'SELECT * FROM {0} WHERE change_request_id = ? ORDER BY id ASC'
            .format(TARGETS_TABLE), (change['id'],)) or ()]
        if not target_rows:
            raise FleetRolloutError(
                rc.ROLLOUT_RING_INCOMPLETE, '变更请求无目标租户')
        validation_targets = [{
            'tenant_id': int(t.get('tenant_id') or 0),
            'env': str(t.get('env') or ''),
            'ring_code': t.get('ring_code'),
        } for t in target_rows]
        normalized = rc.validate_rings(rings, validation_targets)
        target_by_key = {
            (int(t.get('tenant_id') or 0), str(t.get('env') or '')): t
            for t in target_rows}
        now = _now()
        actor_text = _actor_id(actor) or str(change.get('requested_by') or '')
        with self.ds.transaction():
            plan_id = self.ds.insert(PLANS_TABLE, {
                'change_request_id': change['id'],
                'strategy': strategy,
                'status': 'draft',
                'auto_rollback': 1 if auto_rollback else 0,
                'health_gate_ref': str(health_gate_ref or '')[:128],
                'current_ring': None,
                'created_by': actor_text[:64],
                'paused_reason': '',
                'created_at': now,
                'updated_at': now,
            })
            sequence = 0
            for ring_code in normalized['rings']:
                for target in normalized['ring_targets'][ring_code]:
                    match = target_by_key.get(
                        (int(target['tenant_id']), str(target['env'])))
                    if match is None:
                        raise FleetRolloutError(
                            rc.ROLLOUT_INVALID,
                            'rollout 目标不在变更请求中: (%s,%s)'
                            % (target['tenant_id'], target['env']))
                    sequence += 1
                    self.ds.insert(STEPS_TABLE, {
                        'rollout_plan_id': plan_id,
                        'sequence': sequence,
                        'ring_code': ring_code,
                        'tenant_id': int(target['tenant_id']),
                        'env': str(target['env']),
                        'status': 'pending',
                        'change_target_id': match.get('id'),
                        'attempt_count': 0,
                        'health_json': '{}',
                    })
                    self.ds.execute(
                        'UPDATE {0} SET ring_code = ?, rollout_step_id = ('
                        'SELECT id FROM {1} WHERE rollout_plan_id = ? AND '
                        'tenant_id = ? AND env = ?) WHERE id = ?'.format(
                            TARGETS_TABLE, STEPS_TABLE),
                        (ring_code, plan_id, int(target['tenant_id']),
                         str(target['env']), match['id']))
            self.ds.execute(
                'UPDATE {0} SET rollout_plan_id = ?, updated_at = ? '
                'WHERE id = ?'.format(CHANGES_TABLE),
                (plan_id, now, change['id']))
        if str(change.get('status')) == 'approved':
            self._set_change_status(change, 'scheduled')
        self._audit(plan_id, 'ROLLOUT_PLAN_CREATED', actor=actor,
                    change_code=code, extra={
                        'strategy': strategy,
                        'rings': list(normalized['rings']),
                        'step_count': sequence})
        return self.get_plan(plan_id)

    # --------------------------------------------------------------- 控制入口
    def start(self, plan_id: Any, *, actor: Any = None,
              reason: str = '') -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        rc.validate_transition(plan.get('status'), 'running')
        now = _now()
        updates: Dict[str, Any] = {
            'status': 'running', 'updated_at': now,
        }
        if not plan.get('started_at'):
            updates['started_at'] = now
        self._update_plan(plan['id'], **updates)
        change = self._load_change(plan['change_request_id'])
        self._set_change_status(change, 'applying')
        self._audit(plan['id'], 'ROLLOUT_STARTED', actor=actor,
                    change_code=(change or {}).get('change_code'),
                    extra={'reason': str(reason or '')[:200]})
        return self._run_plan(plan['id'], actor=actor)

    def pause(self, plan_id: Any, *, actor: Any = None,
              reason: str = '') -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        if not str(reason or '').strip():
            raise FleetRolloutError(rc.ROLLOUT_INVALID, 'pause 必须提供 reason')
        rc.validate_transition(plan.get('status'), 'paused')
        now = _now()
        self._update_plan(plan['id'], status='paused',
                          paused_reason=str(reason)[:500], updated_at=now)
        for step in self._load_steps(plan['id']):
            if step.get('status') == 'running':
                rc.validate_step_transition('running', 'paused')
                self._update_step(step['id'], status='paused')
        self._audit(plan['id'], 'ROLLOUT_PAUSED', actor=actor,
                    extra={'reason': str(reason)[:200]})
        return self.get_plan(plan['id'])

    def resume(self, plan_id: Any, *, actor: Any = None,
               reason: str = '') -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        rc.validate_transition(plan.get('status'), 'running')
        now = _now()
        self._update_plan(plan['id'], status='running',
                          paused_reason='', updated_at=now)
        self._audit(plan['id'], 'ROLLOUT_RESUMED', actor=actor,
                    extra={'reason': str(reason or '')[:200]})
        return self._run_plan(plan['id'], actor=actor)

    def cancel(self, plan_id: Any, *, actor: Any = None,
               reason: str = '') -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        if not str(reason or '').strip():
            raise FleetRolloutError(rc.ROLLOUT_INVALID, 'cancel 必须提供 reason')
        rc.validate_transition(plan.get('status'), 'cancelled')
        now = _now()
        for step in self._load_steps(plan['id']):
            if step.get('status') in ('pending',):
                rc.validate_step_transition(step.get('status'), 'skipped')
                self._update_step(
                    step['id'], status='skipped', finished_at=now)
                self._update_target(
                    step.get('change_target_id'), status='cancelled',
                    finished_at=now)
        self._update_plan(plan['id'], status='cancelled',
                          paused_reason=str(reason)[:500], finished_at=now,
                          updated_at=now)
        change = self._load_change(plan['change_request_id'])
        self._set_change_status(change, 'cancelled')
        self._audit(plan['id'], 'ROLLOUT_CANCELLED', actor=actor,
                    extra={'reason': str(reason)[:200]})
        return self.get_plan(plan['id'])

    def rollback(self, plan_id: Any, *, actor: Any = None,
                 reason: str = '') -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        if not str(reason or '').strip():
            raise FleetRolloutError(rc.ROLLOUT_INVALID, 'rollback 必须提供 reason')
        rc.validate_transition(plan.get('status'), 'rolled_back')
        self._rollback_steps(plan, reason_code=rc.ROLLOUT_HEALTH_GATE_FAILED,
                             actor=actor, manual_reason=str(reason))
        return self.get_plan(plan['id'])

    # ----------------------------------------------------------------- 执行
    def _run_plan(self, plan_id: Any, *, actor: Any = None) -> Dict[str, Any]:
        plan = self._load_plan(plan_id)
        steps = self._load_steps(plan_id)
        ring_order: List[str] = []
        for step in steps:
            code = str(step.get('ring_code'))
            if code not in ring_order:
                ring_order.append(code)
        actor_obj = actor if isinstance(actor, Mapping) else {
            'id': _actor_id(actor), 'type': 'user'}
        for ring in ring_order:
            plan = self._load_plan(plan_id)
            if str(plan.get('status')) not in ('running', 'paused'):
                return self.get_plan(plan_id)
            if str(plan.get('status')) == 'paused':
                return self.get_plan(plan_id)
            self._update_plan(plan_id, current_ring=ring, updated_at=_now())
            ring_steps = [s for s in self._load_steps(plan_id)
                          if s.get('ring_code') == ring]
            for step in ring_steps:
                current = str(step.get('status') or '')
                if current in ('succeeded', 'skipped'):
                    continue
                if current == 'rolled_back':
                    return self.get_plan(plan_id)
                plan = self._load_plan(plan_id)
                if str(plan.get('status')) != 'running':
                    return self.get_plan(plan_id)
                self._run_step(plan, step, actor=actor_obj)
                step_after = self._load_step(step['id'])
                plan_after = self._load_plan(plan_id)
                if str(plan_after.get('status')) in (
                        'paused', 'rolled_back', 'failed', 'cancelled',
                        'completed'):
                    return self.get_plan(plan_id)
                if str(step_after.get('status')) not in ('succeeded', 'skipped'):
                    return self.get_plan(plan_id)
            # 环内全部成功/跳过才进入下一环
            statuses = [str(s.get('status') or '')
                        for s in self._load_steps(plan_id)
                        if s.get('ring_code') == ring]
            if not rc.ring_complete(statuses):
                return self.get_plan(plan_id)
        plan = self._load_plan(plan_id)
        if str(plan.get('status')) == 'running':
            steps = self._load_steps(plan_id)
            if steps and all(
                    str(s.get('status') or '') in ('succeeded', 'skipped')
                    for s in steps):
                now = _now()
                self._update_plan(plan_id, status='completed',
                                  finished_at=now, updated_at=now)
                change = self._load_change(plan['change_request_id'])
                self._set_change_status(change, 'applied')
                self._audit(plan_id, 'ROLLOUT_COMPLETED', actor=actor,
                            change_code=(change or {}).get('change_code'))
        return self.get_plan(plan_id)

    def _load_step(self, step_id: Any) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(STEPS_TABLE),
            (int(step_id),))
        return dict(rows[0]) if rows else {}

    def _run_step(self, plan: Mapping[str, Any], step: Mapping[str, Any],
                  *, actor: Mapping[str, Any]) -> None:
        current = str(step.get('status') or '')
        rc.validate_step_transition(current, 'running')
        now = _now()
        attempts = int(step.get('attempt_count') or 0) + 1
        self._update_step(
            step['id'], status='running', attempt_count=attempts,
            started_at=now, finished_at=None, last_error_code=None,
            health_json='{}')
        self._update_target(step.get('change_target_id'),
                            status='in_progress', started_at=now)
        change = self._load_change(plan['change_request_id'])
        outcome: Dict[str, Any] = {}
        error_code: Optional[str] = None
        try:
            outcome = self._execute_step(plan, step, actor=actor) or {}
            if str(outcome.get('status') or 'applied') == 'failed':
                error_code = str(outcome.get('error_code') or rc.ROLLOUT_INVALID)
        except Exception as exc:  # noqa: BLE001 - 单步失败不扩散到其他租户
            error_code = str(getattr(exc, 'code', None) or rc.ROLLOUT_INVALID)
            outcome = {'status': 'failed', 'error_code': error_code,
                       'error_summary': str(
                           getattr(exc, 'message', None) or exc)[:500]}
        if error_code:
            self._fail_step(plan, step, error_code, health_passed=False,
                            outcome=outcome)
            return
        step_meta = self._step_meta_fields(outcome)
        self._last_health = {}
        healthy = bool(self._health_ok(step['tenant_id'], step['env']))
        health = dict(self._last_health or {
            'passed': healthy, 'attempts': 1, 'checks': []})
        health['passed'] = healthy
        health_json = json.dumps({
            'passed': bool(health.get('passed')),
            'attempts': int(health.get('attempts') or 1),
            'checks': list(health.get('checks') or [])[:20],
        }, ensure_ascii=False)
        if healthy:
            finished = _now()
            self._update_step(
                step['id'], status='succeeded', health_json=health_json,
                finished_at=finished, last_error_code=None, **step_meta)
            target_update: Dict[str, Any] = {
                'status': 'applied', 'finished_at': finished,
                'rollout_step_id': step['id'],
            }
            for field in ('result_ref', 'package_deployment_id',
                          'seed_deployment_id', 'installation_id',
                          'release_id', 'receipt_json'):
                if outcome.get(field) is not None:
                    target_update[field] = outcome.get(field)
            if step_meta.get('receipt_json') and not target_update.get(
                    'receipt_json'):
                target_update['receipt_json'] = step_meta['receipt_json']
            self._update_target(step.get('change_target_id'), **target_update)
            self._audit(plan['id'], 'ROLLOUT_STEP_SUCCEEDED', actor=actor,
                        change_code=(change or {}).get('change_code'),
                        extra={'step_id': step['id'],
                               'ring_code': step.get('ring_code'),
                               'tenant_id': step.get('tenant_id'),
                               'env': step.get('env')})
        else:
            self._fail_step(plan, step, rc.ROLLOUT_HEALTH_GATE_FAILED,
                            health_passed=False, outcome=outcome,
                            health_json=health_json)

    def _fail_step(self, plan: Mapping[str, Any], step: Mapping[str, Any],
                   error_code: str, *, health_passed: bool,
                   outcome: Optional[Mapping[str, Any]] = None,
                   health_json: Optional[str] = None) -> None:
        now = _now()
        hjson = health_json or json.dumps({
            'passed': bool(health_passed), 'attempts': 1, 'checks': []})
        step_meta = self._step_meta_fields(outcome or {})
        self._update_step(
            step['id'], status='failed', last_error_code=str(error_code)[:48],
            health_json=hjson, finished_at=now, **step_meta)
        target_update: Dict[str, Any] = {
            'status': 'failed', 'finished_at': now,
            'error_code': str(error_code)[:48],
            'error_summary': str(
                (outcome or {}).get('error_summary') or error_code)[:500],
            'rollout_step_id': step['id'],
        }
        for field in ('result_ref', 'package_deployment_id',
                      'seed_deployment_id', 'installation_id',
                      'release_id'):
            if (outcome or {}).get(field) is not None:
                target_update[field] = outcome.get(field)
        if step_meta.get('receipt_json'):
            target_update['receipt_json'] = step_meta['receipt_json']
        self._update_target(step.get('change_target_id'), **target_update)
        change = self._load_change(plan['change_request_id'])
        self._audit(plan['id'], 'ROLLOUT_STEP_FAILED', actor=None,
                    change_code=(change or {}).get('change_code'),
                    extra={'step_id': step['id'],
                           'ring_code': step.get('ring_code'),
                           'tenant_id': step.get('tenant_id'),
                           'env': step.get('env'),
                           'error_code': error_code})
        auto = bool(int(plan.get('auto_rollback') or 0))
        if auto:
            self._audit(plan['id'], 'ROLLOUT_HEALTH_GATE_FAILED',
                        change_code=(change or {}).get('change_code'),
                        extra={'step_id': step['id'],
                               'error_code': error_code})
            self._rollback_steps(plan, reason_code=error_code)
        else:
            self._update_plan(
                plan['id'], status='paused', paused_reason=str(error_code)[:500],
                updated_at=now)
            self._audit(plan['id'], 'ROLLOUT_PAUSED', actor=None,
                        change_code=(change or {}).get('change_code'),
                        extra={'step_id': step['id'],
                               'reason': error_code})
        try:
            from meta.core.governance_otel import record_governance_event
            record_governance_event({
                'event': 'rollout_health_gate_failed',
                'change_id': (change or {}).get('change_code'),
                'step_ref': str(step.get('id')),
                'tenant_id': step.get('tenant_id'),
                'env': step.get('env'),
                'outcome': 'failed',
                'error_code': str(error_code)[:48],
            })
            if auto:
                record_governance_event({
                    'event': 'rollout_auto_rolled_back',
                    'change_id': (change or {}).get('change_code'),
                    'step_ref': str(step.get('id')),
                    'tenant_id': step.get('tenant_id'),
                    'env': step.get('env'),
                    'outcome': 'rolled_back',
                    'error_code': str(error_code)[:48],
                })
        except Exception:  # noqa: BLE001 - 观测失败不阻断发布控制面
            pass

    @staticmethod
    def _step_meta_fields(outcome: Mapping[str, Any]) -> Dict[str, Any]:
        meta: Dict[str, Any] = {}
        result_ref = str(outcome.get('result_ref') or '').strip()
        if result_ref:
            meta['result_ref'] = result_ref[:256]
        receipt = outcome.get('receipt')
        if receipt:
            try:
                from meta.core import effect_contract as ec
                normalized = ec.validate_receipt(receipt)
            except Exception:  # noqa: BLE001
                normalized = dict(receipt)
            meta['receipt_json'] = json.dumps(
                normalized, ensure_ascii=False, sort_keys=True, default=str)
        ref_json = outcome.get('execution_ref_json')
        if ref_json:
            meta['execution_ref_json'] = (
                ref_json if isinstance(ref_json, str)
                else json.dumps(ref_json, ensure_ascii=False, sort_keys=True,
                                default=str))
        return meta

    def _rollback_steps(self, plan: Mapping[str, Any], *, reason_code: str,
                        actor: Any = None, manual_reason: str = '') -> None:
        now = _now()
        steps = self._load_steps(plan['id'])
        compensation_counts = {'compensated': 0, 'compensation_failed': 0,
                               'restore_required': 0}
        self._rollback_actor = actor or {}
        for step in sorted(steps, key=lambda item: int(item.get('sequence') or 0),
                           reverse=True):
            status = str(step.get('status') or 'pending')
            if status in ('succeeded', 'failed', 'running', 'paused'):
                try:
                    rc.validate_step_transition(status, 'rolled_back')
                    outcome = self._rollback_step(
                        plan, step, reason=reason_code)
                    next_status = 'rolled_back'
                    if isinstance(outcome, Mapping) and outcome.get('status'):
                        candidate = str(outcome.get('status'))
                        if candidate in rc.COMPENSATION_STEP_STATUSES or \
                                candidate == 'rolled_back':
                            next_status = candidate
                    rc.validate_step_transition(status, next_status)
                    step_update: Dict[str, Any] = {
                        'status': next_status, 'finished_at': now}
                    if isinstance(outcome, Mapping):
                        if outcome.get('receipt'):
                            try:
                                from meta.core import effect_contract as ec
                                receipt_norm = ec.validate_receipt(
                                    outcome.get('receipt'))
                            except Exception:  # noqa: BLE001
                                receipt_norm = dict(outcome.get('receipt'))
                            step_update['receipt_json'] = json.dumps(
                                receipt_norm, ensure_ascii=False,
                                sort_keys=True, default=str)
                        if outcome.get('result_ref'):
                            step_update['result_ref'] = str(
                                outcome.get('result_ref'))[:256]
                    self._update_step(step['id'], **step_update)
                    target_update: Dict[str, Any] = {
                        'status': ('rolled_back'
                                   if next_status in ('rolled_back',
                                                      'compensated')
                                   else 'failed'),
                        'finished_at': now,
                        'error_code': (
                            str(reason_code)[:48]
                            if next_status in ('rolled_back', 'compensated')
                            else str(outcome.get('error_code')
                                     if isinstance(outcome, Mapping)
                                     and outcome.get('error_code')
                                     else next_status)[:48]),
                    }
                    if isinstance(outcome, Mapping) and outcome.get(
                            'result_ref'):
                        target_update['result_ref'] = str(
                            outcome.get('result_ref'))[:256]
                    if isinstance(outcome, Mapping) and outcome.get('receipt'):
                        step_update_receipt = step_update.get('receipt_json')
                        if step_update_receipt:
                            target_update['receipt_json'] = step_update_receipt
                    self._update_target(
                        step.get('change_target_id'), **target_update)
                    if next_status in compensation_counts:
                        compensation_counts[next_status] += 1
                except rc.FleetRolloutError:
                    continue
            elif status == 'pending':
                try:
                    rc.validate_step_transition(status, 'skipped')
                    self._update_step(
                        step['id'], status='skipped', finished_at=now)
                    self._update_target(
                        step.get('change_target_id'), status='cancelled',
                        finished_at=now)
                except rc.FleetRolloutError:
                    pass
        reason_text = manual_reason or reason_code
        failed_comp = (compensation_counts['compensation_failed']
                       + compensation_counts['restore_required'])
        change = self._load_change(plan['change_request_id'])
        if failed_comp:
            # 补偿失败/需恢复：fail-closed 暂停并保留现场，不冒充 rolled_back
            self._update_plan(
                plan['id'], status='paused',
                paused_reason=('compensation_failed: %s' % reason_text)[:500],
                updated_at=now)
            if change:
                self._set_change_status(change, 'failed')
            self._audit(plan['id'], 'ROLLOUT_ROLLBACK_INCOMPLETE', actor=actor,
                        change_code=(change or {}).get('change_code'),
                        extra={'reason_code': reason_code,
                               'reason': str(reason_text)[:200],
                               'compensation': compensation_counts})
            self._rollback_actor = {}
            return
        self._update_plan(
            plan['id'], status='rolled_back',
            paused_reason=str(reason_text)[:500], finished_at=now,
            updated_at=now)
        if change:
            self._set_change_status(change, 'rolled_back')
        self._audit(plan['id'], 'ROLLOUT_ROLLED_BACK', actor=actor,
                    change_code=(change or {}).get('change_code'),
                    extra={'reason_code': reason_code,
                           'reason': str(reason_text)[:200],
                           'compensation': compensation_counts})
        self._rollback_actor = {}

    # ------------------------------------------------------------------ 钩子
    def _execute_step(self, plan: Mapping[str, Any], step: Mapping[str, Any],
                      *, actor: Mapping[str, Any]) -> Dict[str, Any]:
        """默认执行面：变更 ExecutionRef → adapter 真实执行（23.5）。

        生产/测试可注入 ``executor(plan, step)`` 覆盖（保持 step 幂等与
        目标租户隔离由调用方保证）；未注入且无引用时 fail-closed。
        """
        if self._executor is not None:
            try:
                return self._executor(plan, step, actor=actor) or {}
            except TypeError:
                return self._executor(plan, step) or {}
        from meta.core import effect_contract as ec
        from meta.services.effect_execution_service import (
            EffectExecutionService, parse_ref_json)
        change = self._load_change(plan['change_request_id'])
        if not change:
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID, '关联变更不存在')
        target_rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TARGETS_TABLE),
            (int(step.get('change_target_id') or 0),))
        if not target_rows:
            raise FleetRolloutError(
                rc.ROLLOUT_INVALID, '关联变更目标不存在')
        target = dict(target_rows[0])
        effect_service = EffectExecutionService(self.ds)
        ref_row = effect_service.ref_for_target(change['id'], target['id'])
        ref = ((ref_row or {}).get('execution_ref')
               or parse_ref_json(target.get('execution_ref_json'))
               or parse_ref_json(change.get('execution_ref_json')))
        if not ref:
            raise ec.EffectContractError(
                ec.EFFECT_REF_REQUIRED,
                'rollout step 缺少已固化 ExecutionRef，拒绝占位执行')
        result = effect_service.execute(
            change, target, ref, actor=dict(actor or {}),
            extra={'step_id': step.get('id'),
                   'attempt': int(step.get('attempt_count') or 0) + 1})
        outcome = dict(result.get('outcome') or {})
        outcome['status'] = str(result.get('status') or 'failed')
        if result.get('receipt'):
            outcome['receipt'] = result['receipt']
        outcome['execution_ref_json'] = json.dumps(
            ref, ensure_ascii=False, sort_keys=True)
        return outcome

    def _rollback_step(self, plan: Mapping[str, Any],
                       step: Mapping[str, Any], *, reason: str = ''
                       ) -> Optional[Dict[str, Any]]:
        """单步回退：有真实账本回执走 adapter compensate/restore（23.6）。"""
        if self._rollback_executor is not None:
            try:
                result = self._rollback_executor(plan, step, reason=reason)
            except TypeError:
                result = self._rollback_executor(plan, step)
            return result if isinstance(result, Mapping) else None
        from meta.core import effect_contract as ec
        from meta.services import effect_execution_service as ees
        receipt_raw = step.get('receipt_json')
        receipt = None
        if receipt_raw:
            try:
                receipt = ec.validate_receipt(json.loads(receipt_raw))
            except Exception:  # noqa: BLE001 - 回执损坏按不可补偿
                receipt = None
        if not receipt and not step.get('result_ref'):
            return None
        if not receipt:
            # 注入假 executor 的兼容回退（无真实回执不伪装补偿成功）
            if self._executor is not None:
                return None
            return {
                'status': 'compensation_failed',
                'error_code': ec.EFFECT_COMPENSATION_UNAVAILABLE,
                'result_ref': step.get('result_ref'),
            }
        change = self._load_change(plan['change_request_id'])
        target_rows = self.ds.query(
            'SELECT * FROM {0} WHERE id = ?'.format(TARGETS_TABLE),
            (int(step.get('change_target_id') or 0),))
        if not change or not target_rows:
            return {
                'status': 'restore_required',
                'error_code': ec.EFFECT_STATUS_UNKNOWN,
                'result_ref': step.get('result_ref'),
            }
        target = dict(target_rows[0])
        effect_service = ees.EffectExecutionService(self.ds)
        ref_row = effect_service.ref_for_target(change['id'], target['id'])
        ref = ((ref_row or {}).get('execution_ref')
               or ees.parse_ref_json(target.get('execution_ref_json'))
               or ees.parse_ref_json(step.get('execution_ref_json'))
               or ees.parse_ref_json(change.get('execution_ref_json')))
        if not ref:
            return {
                'status': 'restore_required',
                'error_code': ec.EFFECT_REF_UNRESOLVED,
                'result_ref': step.get('result_ref'),
            }
        try:
            result = effect_service.compensate(
                change, target, ref, receipt,
                actor=getattr(self, '_rollback_actor', None) or {},
                extra={'compensation_change_code': change.get('change_code')})
            outcome = dict(result.get('outcome') or {})
            outcome['status'] = str(result.get('status') or 'compensation_failed')
            outcome['receipt'] = result.get('receipt')
            return outcome
        except Exception as exc:  # noqa: BLE001 - 补偿失败 fail-closed
            code = str(getattr(exc, 'code', None)
                       or ec.EFFECT_COMPENSATION_UNAVAILABLE)
            if code in (ec.EFFECT_IRREVERSIBLE_UNSUPPORTED,):
                status = 'restore_required'
            else:
                status = 'compensation_failed'
            return {
                'status': status,
                'error_code': code,
                'error_summary': str(getattr(exc, 'message', None) or exc)[:500],
                'result_ref': step.get('result_ref'),
            }

    def _health_ok(self, tenant_id: Any, env: Any) -> bool:
        """健康门控：复用 package_delivery_ops 摘要/告警，异常/缺失 fail-closed。"""
        if self._health_checker is not None:
            try:
                ok = bool(self._health_checker(tenant_id, env))
            except Exception:  # noqa: BLE001 - 探针异常按不健康
                ok = False
            self._last_health = {
                'passed': ok, 'attempts': 1,
                'checks': [{'name': 'injected_health_check',
                            'ok': ok, 'status': 'ok' if ok else 'error'}],
            }
            return ok
        try:
            from tools.lib.package_delivery_ops import (
                collect_package_delivery_health,
                evaluate_package_delivery_alerts,
            )
            summary = collect_package_delivery_health(
                self.ds, tenant_id=int(tenant_id), env=str(env))
            alerts = evaluate_package_delivery_alerts(summary)
            passed = isinstance(summary, Mapping) and bool(summary) and not alerts
            checks = [{
                'name': str(alert.get('id') or 'alert'),
                'ok': False,
                'status': str(alert.get('severity') or 'warning'),
            } for alert in alerts[:10]]
            self._last_health = {
                'passed': passed, 'attempts': 1, 'checks': checks}
            return passed
        except Exception:  # noqa: BLE001 - fail-closed
            self._last_health = {
                'passed': False, 'attempts': 1,
                'checks': [{'name': 'package_delivery_health',
                            'ok': False, 'status': 'error'}],
            }
            return False


def get_fleet_rollout_service() -> FleetRolloutService:
    return FleetRolloutService()


__all__ = ['FleetRolloutService', 'get_fleet_rollout_service',
           'PLANS_TABLE', 'STEPS_TABLE']
