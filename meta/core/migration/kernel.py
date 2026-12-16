# -*- coding: utf-8 -*-
"""迁移内核：薄编排层（spec §9.3.2 / FR-001 / FR-006 / FR-007 / FR-016）。

职责（严格限定）:
  1. 按 `kind` 从适配器注册表取适配器；
  2. 计算 / 校验 `plan_hash`（过期 → `PLAN_STALE`）；
  3. 在 `tenant_scope(run.tenant_id)` 内调用适配器；
  4. 归一化 `result`（`partial` + `by_object`，< 8KB）；
  5. 写审计（失败只告警，不影响 run 结果）。

不做: 调度、重试、lease、状态机（全部复用 `job_dispatcher` /
`job_run_store`）；不写任何业务规则。
"""

import json
import logging
from dataclasses import dataclass
from typing import Optional

from meta.core.job_executor_registry import JobResult
from meta.core.tenant_context import current_tenant_id, tenant_scope
from meta.core.tenancy import PLATFORM_TENANT_ID

from . import errors
from .errors import MigrationError
from .protocol import MigrationPlan, normalize_by_object
from .registry import build_default_registry

logger = logging.getLogger(__name__)

SUPPORTED_MODES = ('plan', 'compare', 'simulate', 'apply', 'verify', 'rollback')

#: 写入模式：平台租户执行时必须显式指定目标租户（TBD-7）。
WRITE_MODES = ('apply', 'rollback')

#: 对账 mismatch 策略：`fail`（默认，run 失败）/ `warn`（run 成功 + warning）。
MISMATCH_POLICY_FAIL = 'fail'
MISMATCH_POLICY_WARN = 'warn'
WARNING_MISMATCHES = 'MISMATCHES_FOUND'

#: `task_runs.result` 单条序列化上限（FR-009 / FR-016）。
RESULT_MAX_BYTES = 8192


class _Cancelled(Exception):
    """协作式取消，不对应错误码。"""


@dataclass
class _Run:
    id: int
    tenant_id: Optional[int] = None


def _canonical_steps(plan: MigrationPlan) -> list:
    steps = []
    for step in plan.steps or []:
        data = step.to_dict() if hasattr(step, 'to_dict') else dict(step)
        # 去时间戳等易变字段，保证同一计划哈希稳定。
        data.pop('created_at', None)
        steps.append(data)
    return steps


def compute_plan_hash(plan: MigrationPlan) -> str:
    """对 kind + target + 规范化 steps 求 sha256（键排序、去易变字段）。"""
    import hashlib

    payload = {
        'kind': plan.kind,
        'target': plan.target,
        'steps': _canonical_steps(plan),
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'))
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def _step_object(step) -> str:
    if hasattr(step, 'object'):
        return str(step.object)
    if isinstance(step, dict):
        return str(step.get('object') or '')
    return str(step or '')


def _fit_result(payload: dict) -> dict:
    """保证 result 序列化 < 8KB；超限时按明细优先级裁剪。"""
    def size(value):
        return len(json.dumps(value, ensure_ascii=False).encode('utf-8'))

    if size(payload) <= RESULT_MAX_BYTES:
        return payload

    payload = dict(payload)
    trimmed = []
    if payload.pop('detail', None) is not None:
        trimmed.append('detail')
    mismatches = payload.get('mismatches')
    if mismatches:
        payload['mismatches'] = mismatches[:20]
        payload['mismatches_total'] = len(mismatches)
        trimmed.append('mismatches')
    steps = payload.get('steps')
    if steps:
        payload['steps'] = steps[:50]
        payload['steps_total'] = len(steps)
        trimmed.append('steps')
    if size(payload) > RESULT_MAX_BYTES:
        by_object = payload.get('by_object') or []
        payload['by_object'] = by_object[:20]
        payload['by_object_total'] = len(by_object)
        trimmed.append('by_object')
    payload['truncated'] = True
    payload['truncated_fields'] = trimmed
    return payload


class MigrationKernel:
    """迁移内核。`store` 缺省时按 `data_source` 构造 `JobRunStore`。"""

    def __init__(self, data_source, store=None, registry=None):
        self.data_source = data_source
        self._store = store
        self.registry = registry or build_default_registry(data_source)

    @property
    def store(self):
        if self._store is None:
            from meta.core.job_run_store import JobRunStore

            self._store = JobRunStore(self.data_source)
        return self._store

    # ── 入口 ──────────────────────────────────────────────────────────────
    def run(self, ctx) -> JobResult:
        params = dict(ctx.params or {})
        kind = str(params.get('kind') or '').strip()
        mode = str(params.get('mode') or '').strip()
        target = str(params.get('target') or '').strip()
        options = params.get('options') or {}

        if not isinstance(options, dict):
            return self._failed(kind, mode, target,
                                errors.MODE_NOT_ALLOWED,
                                'options 必须是对象')

        run = self._load_run(ctx.run_id)
        actor_tenant = (current_tenant_id() if run is None or run.tenant_id is None
                        else int(run.tenant_id))
        actor_tenant_id = int(actor_tenant)
        target_tenant_id = int(actor_tenant)

        try:
            # TBD-7：平台租户（0）可只读跨租户；写入必须显式目标租户。
            actor_tenant_id, target_tenant_id = self._resolve_tenant(
                actor_tenant, mode, options)
            # FR-008：起点事件，与终态事件构成可按 run_id 检索的完整时间线。
            self._audit(ctx, {'kind': kind, 'mode': mode, 'target': target,
                              'plan_hash': (options or {}).get('plan_hash'),
                              'event': 'started'},
                        target_tenant_id,
                        actor_tenant_id=actor_tenant_id,
                        target_tenant_id=target_tenant_id)
            with tenant_scope(target_tenant_id):
                payload = self._execute(ctx, kind, mode, target, options)
        except _Cancelled:
            payload = self._payload(kind, mode, target, ok=False, detail='cancelled')
            self._audit(ctx, payload, target_tenant_id,
                        actor_tenant_id=actor_tenant_id,
                        target_tenant_id=target_tenant_id)
            return JobResult(success=False, data=payload, error='cancelled')
        except MigrationError as exc:
            payload = self._failed(kind, mode, target, exc.code, str(exc))
            self._audit(ctx, payload, target_tenant_id,
                        actor_tenant_id=actor_tenant_id,
                        target_tenant_id=target_tenant_id)
            return JobResult(success=False, data=payload,
                             error='%s: %s' % (exc.code, exc))
        except Exception as exc:  # 未知异常统一收敛为 APPLY_FAILED
            logger.exception('[migration] run=%s kind=%s mode=%s 执行异常',
                             ctx.run_id, kind, mode)
            payload = self._failed(kind, mode, target,
                                   errors.APPLY_FAILED, str(exc))
            self._audit(ctx, payload, target_tenant_id,
                        actor_tenant_id=actor_tenant_id,
                        target_tenant_id=target_tenant_id)
            return JobResult(success=False, data=payload,
                             error='%s: %s' % (errors.APPLY_FAILED, exc))

        self._audit(ctx, payload, target_tenant_id,
                    actor_tenant_id=actor_tenant_id,
                    target_tenant_id=target_tenant_id)
        # `mismatch_policy='warn'` 时对账不通过仍视为 run 成功（仅告警）。
        success = bool(payload.get('ok')) or (
            payload.get('warning') == WARNING_MISMATCHES)
        return JobResult(success=success, data=payload,
                         error=None if success
                         else payload.get('detail') or payload.get('error_code'))

    def _resolve_tenant(self, actor_tenant, mode, options):
        """返回 (actor_tenant_id, target_tenant_id)；跨租户写在此拒绝（TBD-7）。"""
        raw = (options or {}).get('tenant_id')
        requested = None
        if raw is not None and str(raw).strip() != '':
            try:
                requested = int(raw)
            except (TypeError, ValueError):
                raise MigrationError(
                    errors.MODE_NOT_ALLOWED, 'options.tenant_id 必须是整数')

        actor = int(actor_tenant)
        if actor != PLATFORM_TENANT_ID:
            if requested is not None and requested != actor:
                raise MigrationError(
                    errors.MODE_NOT_ALLOWED,
                    '非平台租户不能跨租户执行（当前=%s，请求=%s）'
                    % (actor, requested))
            return actor, actor

        if mode in WRITE_MODES and requested is None:
            raise MigrationError(
                errors.MODE_NOT_ALLOWED,
                '平台租户执行 %s 必须显式指定 options.tenant_id' % mode)
        return actor, actor if requested is None else requested

    # ── 执行 ──────────────────────────────────────────────────────────────
    def _execute(self, ctx, kind, mode, target, options) -> dict:
        if mode not in SUPPORTED_MODES:
            raise MigrationError(errors.MODE_NOT_ALLOWED,
                                 'mode=%s 不在支持范围' % mode)
        adapter = self.registry.get(kind)  # 未注册 → MODE_NOT_ALLOWED
        self._check_cancel(ctx)

        plan = adapter.plan(ctx, {
            'kind': kind, 'mode': mode, 'target': target, 'options': options,
        })
        if not isinstance(plan, MigrationPlan):
            raise MigrationError(errors.APPLY_FAILED,
                                 'adapter.plan 必须返回 MigrationPlan')
        if not plan.kind:
            plan.kind = kind
        if not plan.target:
            plan.target = target
        plan.plan_hash = compute_plan_hash(plan)
        self._check_cancel(ctx)

        if mode == 'plan':
            return self._payload(kind, mode, target, ok=True,
                                 plan_hash=plan.plan_hash,
                                 steps=plan.step_dicts(),
                                 artifacts=plan.artifacts)

        if mode == 'compare':
            # FR-004：compare 是 plan 与 apply 之间的只读阶段，
            # 不要求 plan_hash；适配器不支持时明确报 MODE_NOT_ALLOWED。
            compare = getattr(adapter, 'compare', None)
            if not callable(compare):
                raise MigrationError(
                    errors.MODE_NOT_ALLOWED,
                    'kind=%s 不支持 compare' % kind)
            report = compare(ctx, plan)
            return self._verification_payload(
                kind, mode, target, plan.plan_hash, report, options)

        expected = str(options.get('plan_hash') or '').strip()
        if not expected:
            raise MigrationError(
                errors.PLAN_STALE,
                'mode=%s 必须携带 options.plan_hash（先执行 plan）' % mode)
        if expected != plan.plan_hash:
            raise MigrationError(
                errors.PLAN_STALE,
                '计划已变化：期望 %s…，当前 %s…'
                % (expected[:12], plan.plan_hash[:12]))

        if mode == 'simulate':
            report = adapter.simulate(ctx, plan)
            return self._verification_payload(
                kind, mode, target, plan.plan_hash, report, options)

        if mode == 'verify':
            report = adapter.verify(ctx, plan)
            return self._verification_payload(
                kind, mode, target, plan.plan_hash, report, options)

        if mode == 'apply':
            results = adapter.apply(ctx, plan)
            return self._from_steps(kind, mode, target, plan.plan_hash, results)

        results = adapter.rollback(ctx, plan)
        return self._from_steps(kind, mode, target, plan.plan_hash, results)

    # ── 结果归一化 ────────────────────────────────────────────────────────
    def _verification_payload(self, kind, mode, target, plan_hash,
                              report, options) -> dict:
        """FR-011：verify/simulate 统一输出 + mismatch 策略（fail/warn）。"""
        policy = str((options or {}).get('mismatch_policy')
                     or MISMATCH_POLICY_FAIL).strip().lower()
        extra = {}
        if not report.ok and policy == MISMATCH_POLICY_WARN:
            extra['warning'] = WARNING_MISMATCHES
        return self._payload(
            kind, mode, target, ok=report.ok,
            plan_hash=plan_hash,
            by_object=report.by_object,
            mismatches=report.mismatches,
            mismatches_count=len(report.mismatches or []),
            checked=report.checked,
            partial=report.partial,
            **extra)

    def _from_steps(self, kind, mode, target, plan_hash, results) -> dict:
        by_object = {}
        for item in results or []:
            obj = _step_object(getattr(item, 'step', item))
            row = by_object.setdefault(obj, {
                'object': obj, 'total': 0, 'ok': 0, 'failed': 0, 'skipped': 0})
            row['total'] += 1
            if getattr(item, 'error_code', '') == 'SKIPPED':
                row['skipped'] += 1
            elif getattr(item, 'ok', False):
                row['ok'] += 1
            else:
                row['failed'] += 1

        rows = [by_object[key] for key in sorted(by_object)]
        ok_count = sum(row['ok'] for row in rows)
        failed = sum(row['failed'] for row in rows)
        partial = ok_count > 0 and failed > 0
        return self._payload(kind, mode, target, ok=failed == 0,
                             plan_hash=plan_hash, by_object=rows,
                             partial=partial)

    def _payload(self, kind, mode, target, ok, **extra) -> dict:
        payload = {
            'ok': bool(ok),
            'partial': bool(extra.pop('partial', False)),
            'kind': kind,
            'mode': mode,
            'target': target,
            'by_object': normalize_by_object(extra.pop('by_object', [])),
        }
        if extra:
            payload.update(extra)
        return _fit_result(payload)

    def _failed(self, kind, mode, target, code, message) -> dict:
        payload = self._payload(kind, mode, target, ok=False,
                                error_code=code, detail=message)
        payload['remediation'] = errors.REMEDIATION.get(code, errors.MANUAL)
        return payload

    # ── 辅助 ──────────────────────────────────────────────────────────────
    def _load_run(self, run_id):
        try:
            row = self.store.get_run(int(run_id), platform=True)
        except Exception:
            logger.warning('[migration] 读取 run=%s 失败，回退当前租户', run_id)
            return None
        if not row:
            return None
        raw_tenant = row.get('tenant_id')
        return _Run(id=int(row.get('id') or run_id),
                    tenant_id=None if raw_tenant is None else int(raw_tenant))

    @staticmethod
    def _check_cancel(ctx) -> None:
        if getattr(ctx, 'should_cancel', False):
            raise _Cancelled()

    def _audit(self, ctx, payload, tenant_id, actor_tenant_id=None,
               target_tenant_id=None) -> None:
        try:
            from meta.core.action_executor import AuditLogger

            AuditLogger(self.data_source).log(
                'migration_run', str(ctx.run_id),
                str(payload.get('mode') or 'run'),
                new_value=json.dumps(payload, ensure_ascii=False,
                                     sort_keys=True)[:4000],
                user_name='migration.run',
                extra_data={
                    'tenant_id': tenant_id,
                    # TBD-7：平台租户跨租户执行时同时记录操作者与目标租户。
                    'actor_tenant_id': actor_tenant_id,
                    'target_tenant_id': target_tenant_id,
                })
        except Exception:
            logger.warning('[migration] 审计写入失败 run=%s（不影响结果）',
                           ctx.run_id, exc_info=True)


def make_migration_executor(data_source, registry=None, store=None):
    """构造 `migration.run` 执行体（注册进 `job_handlers`）。"""
    kernel = MigrationKernel(data_source, store=store, registry=registry)

    def _run(ctx) -> JobResult:
        return kernel.run(ctx)

    return _run
