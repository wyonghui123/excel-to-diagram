# -*- coding: utf-8 -*-
"""履约编排启动 —— 一履约单一个 run，且是 `workflow_run_id` 的唯一写入口。

依据: docs/specs/spec-fulfillment-orchestration-wiring-2026-12-12.md
      §3-D1/D2（一单一 run / 同事务回滚）/ §6.4（属性聚合）/ §6.5（列 ↔ run 派生）
      §7（API 只透传）/ §8-V5（唯一写入口）/ §13-M1

口径:
  · 本模块是**唯一**写 `fulfillment_orders.workflow_run_id` 的地方（§10.3 lint 断言）。
  · 属性只有两个来源：行表 + `items.item_type`（一次 JOIN 只读）；
    `procurement_type` 全库无业务来源（E19）⇒ 取 YAML `channel_defaults`（F7，常态路径），
    禁止在编排层另造物料 / BOM 推导。
  · 多行 key 不一致 → `merge_policy: most_restrictive` + `severity` 取最大，
    被提升的行进回执 `promoted_lines`（D1）。
  · 不写任何业务对象状态（D6）；失败抛 `OrchestrationStartError`，
    由调用方外层事务回滚整单（D2）。
"""

import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from meta.core.coercion import now_iso
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query)
from meta.services.fulfillment_routing_service import (
    FulfillmentRoutingError,
    FulfillmentRoutingService,
)
from meta.services.fulfillment_templates import (
    ERROR_CODE as TEMPLATE_ERROR_CODE,
    WORKFLOW_SERVICE,
    WORKFLOW_STOCK,
    OrchestrationTemplateError,
    ensure_templates,
    planning_config,
    registry,
)

logger = logging.getLogger(__name__)

ORDERS_TABLE = 'fulfillment_orders'
LINES_TABLE = 'fulfillment_order_lines'
ITEMS_TABLE = 'items'

#: D2 失败回执（§0 契约）
START_FAILED = 'FULFILLMENT_ORCHESTRATION_START_FAILED'
ORDER_NOT_FOUND = 'FULFILLMENT_ORDER_NOT_FOUND'
RUN_NOT_FOUND = 'ORCHESTRATION_RUN_NOT_FOUND'
#: §7 retry 前置：run 已存在时拒绝重试（409）
ALREADY_STARTED = 'ORCHESTRATION_ALREADY_STARTED'

#: P1-A 步骤级 hold 回执码
HOLD_NAME_UNKNOWN = 'HOLD_NAME_UNKNOWN'
HOLD_STATE_CHANGED = 'HOLD_STATE_CHANGED'

#: §6.4 `matched` 取值
MATCHED_RULE = 'rule'
MATCHED_DEFAULT = 'default'
MATCHED_FALLBACK = 'fallback'
MATCHED_MERGED = 'merged'
MATCHED_HEADER_ONLY = 'header_only'

MERGE_POLICY = 'most_restrictive'

#: §6.6 进度派生用的任务状态分组（与 workflow_engine 的派生口径同源）
DONE_TASK_STATUSES = ('done', 'skipped', 'cancelled')
RUNNING_TASK_STATUSES = ('ready', 'claimed', 'in_progress', 'waiting_approval', 'blocked')

#: P1-C 承运商回执事件（`meta/services/shipment_advice_actions.py` 是唯一写入方）
ADVICE_EVENT_TYPE = 'shipment.carrier_advice_received'

#: §12-3 `jeopardy` 档位
JEOPARDY_HIGH = 'high'
JEOPARDY_MEDIUM = 'medium'
JEOPARDY_LOW = 'low'
JEOPARDY_NONE = 'none'

# ── P1-4 变更三分支（spec §7.1 / §7.2）─────────────────────────────────────
#: 变更回执码
CHANGE_INVALID = 'CHANGE_INVALID'
CHANGE_NOT_ALLOWED = 'CHANGE_NOT_ALLOWED'
CHANGE_REJECTED_BY_FULFILLMENT = 'CHANGE_REJECTED_BY_FULFILLMENT'
CHANGE_NO_STEP_MATCHED = 'NO_STEP_MATCHED'
#: 变更窗口保留码（P1-A 已声明 system: true）
CHANGE_IN_PROGRESS_HOLD = 'change_in_progress'
#: 变更模式
CHANGE_MODE_UPDATE = 'update'
CHANGE_MODE_CANCEL = 'cancel'
#: 任务取消原因（旧 run 收尾的唯一口径，不伪造 run 状态）
CHANGE_REPLAN_REASON = 'CHANGE_REPLAN'
CHANGE_CANCEL_REASON = 'CHANGE_CANCEL'
#: 单头已终结 → 整单拒绝变更（不区分大小写）
CHANGE_BLOCKED_ORDER_STATUSES = ('closed', 'cancelled')
#: delta 里的控制键（不参与 `delta_keys` 交集）
CONTROL_DELTA_KEYS = ('cancel', 'replan', 'workflow_key')
#: 重规划 run 的触发类型
TRIGGER_CHANGE_REPLAN = 'change_replan'
#: D22：旧 run 在进度视图中的状态
RUN_STATUS_REPLACED = 'replaced'
#: task.yaml 允许迁到 cancelled 的源状态
CANCELLABLE_TASK_STATUSES = ('pending', 'ready', 'claimed', 'in_progress',
                             'waiting_approval', 'failed')


class OrchestrationStartError(ValueError):
    """启动失败。`rule` 即回执码；`field_name` / `details` 供前端与日志定位。"""

    def __init__(self, message: str, field_name: str = '', rule: str = START_FAILED,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule or START_FAILED
        self.details = details or {}


def idempotency_key_for(order_id: Any, revision: int = 1) -> str:
    """一单一 run 的幂等键（§0 契约）。

    变更重规划（§7.2-⑥）不覆盖原键：第 n 次重规划用 `...:r<n>`，
    保证旧 run 可追溯、新 run 不触发 S4 幂等复用。
    """
    base = 'fulfillment_order:%s' % order_id
    if not revision or int(revision) <= 1:
        return base
    return '%s:r%d' % (base, int(revision))


def doc_ref_for(order_id: Any) -> str:
    """`run.meta.doc_ref` 的派生来源（§6.5：只由 start_run 入参生成）。"""
    return 'fulfillment_order:%s' % order_id


def _parse_ts(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace('Z', ''))
    except ValueError:
        return None


def _format_ts(value: datetime) -> str:
    return value.isoformat(timespec='seconds')


def _as_dict(row: Any) -> Optional[Dict[str, Any]]:
    if row is None:
        return None
    if isinstance(row, dict):
        return dict(row)
    try:
        return dict(row)
    except (TypeError, ValueError):
        return None


class FulfillmentOrchestrationService:
    """履约单创建后启动编排 run（§8 V5 调用点），并提供状态透传。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ─────────────────────────────────────────────────────────────────────
    # 写：启动（唯一入口）
    # ─────────────────────────────────────────────────────────────────────

    def start_for_order(self, order_id: Any, *, trigger_kind: str = 'fulfillment_create',
                        created_by: str = 'system', force: bool = False,
                        replan: bool = False
                        ) -> Dict[str, Any]:
        """按单启动编排 run；列已有值即 replay（一单一 run）。

        `force=True` 仅在「列有值但 run 行不存在」（§6.5 脏数据）时允许重绑定。
        `replan=True` 供变更三分支的「承载不了」出口使用（§7.2-⑥）：跳过 replay
        判定、使用新幂等键 `fulfillment_order:<id>:r<n>`，并覆盖列指向新 run。
        """
        order = self._load_order(order_id)
        existing_run_id = order.get('workflow_run_id')
        if existing_run_id and not force and not replan:
            return self._replayed_view(order, existing_run_id)

        revision = self._next_revision(order_id) if replan else 1
        if replan and trigger_kind == 'fulfillment_create':
            trigger_kind = TRIGGER_CHANGE_REPLAN

        config = planning_config()
        if config.get('merge_policy') != MERGE_POLICY:
            raise OrchestrationStartError(
                '不支持的 merge_policy: %r（P0 只实现 most_restrictive）'
                % config.get('merge_policy'),
                rule=TEMPLATE_ERROR_CODE,
                details={'merge_policy': config.get('merge_policy')})
        severity = dict(config.get('severity') or {})

        try:
            ensure_templates(self.ds, created_by=created_by)
        except OrchestrationTemplateError as exc:
            raise OrchestrationStartError(
                str(exc), rule=TEMPLATE_ERROR_CODE,
                details={'detail': exc.detail}) from exc

        lines, item_source = self._load_lines(order_id)
        defaults = self._channel_defaults(order)
        entries = [{'line_id': line.get('id'),
                    'inputs': self._match_inputs(order, line, defaults)}
                   for line in lines]

        if entries:
            resolved = [self._resolve_entry(entry, order, defaults) for entry in entries]
            decision = self._merge_keys(resolved, severity)
            representative = decision['hit']['inputs']
            derived_from = self._derived_from(entries, item_source)
        else:
            hit = self._resolve_header(order, defaults)
            decision = {'workflow_key': hit['workflow_key'],
                        'matched': MATCHED_HEADER_ONLY, 'hit': hit, 'promoted': []}
            representative = hit['inputs']
            derived_from = {'item_type': 'channel_defaults',
                            'procurement_type': 'channel_defaults',
                            'delivery_mode': 'channel_defaults'}

        workflow_key = decision['workflow_key']
        if workflow_key not in registry():
            raise OrchestrationStartError(
                '解析出的 workflow_key 不在声明清单内: %r' % workflow_key,
                rule=TEMPLATE_ERROR_CODE,
                details={'workflow_key': workflow_key, 'known': sorted(registry())})

        inputs = self._aggregate_inputs(order, entries, representative,
                                        decision, derived_from)
        try:
            from meta.core.workflow_engine import start_run

            run = start_run(
                self.ds,
                workflow_key=workflow_key,
                inputs=inputs,
                trigger_kind=trigger_kind,
                doc_ref=doc_ref_for(order_id),
                line_refs=[entry['line_id'] for entry in entries] or None,
                created_by=created_by,
                idempotency_key=idempotency_key_for(order_id, revision),
            )
        except OrchestrationStartError:
            raise
        except Exception as exc:  # noqa: BLE001 —— 统一转成契约回执，由外层回滚
            raise OrchestrationStartError(
                '启动编排 run 失败: %s' % exc,
                details={'order_id': order_id, 'workflow_key': workflow_key}) from exc

        bound = self._bind_run(order_id, run['run_id'], force=force or replan,
                               existing=existing_run_id)
        result = {
            'fulfillment_order_id': order_id,
            'fulfillment_no': order.get('fulfillment_no'),
            'workflow_run_id': run['run_id'] if bound else existing_run_id,
            'workflow_key': workflow_key,
            'workflow_version': run.get('workflow_version'),
            'trigger_kind': run.get('trigger_kind') or trigger_kind,
            'task_count': run.get('task_count') or 0,
            'matched': decision['matched'],
            'rule_id': decision['hit'].get('rule_id'),
            'priority': decision['hit'].get('priority'),
            'promoted_lines': decision['promoted'],
            'derived_from': derived_from,
            'revision': revision,
            'replanned': bool(replan),
            'replayed': not bound,
        }
        if not bound:
            result['workflow_run_id'] = existing_run_id
            return result

        self._emit_started(order_id, run['run_id'], workflow_key,
                           decision, derived_from)
        return result

    def rebuild_link(self, order_id: Any) -> Dict[str, Any]:
        """从幂等键反查 run 并回填列（§6.5 派生可重建）。"""
        from meta.core.workflow_engine import find_run_by_idempotency_key

        order = self._load_order(order_id)
        run = find_run_by_idempotency_key(self.ds, idempotency_key_for(order_id))
        if run is None:
            raise OrchestrationStartError(
                '未找到该履约单的编排 run（幂等键 %s）' % idempotency_key_for(order_id),
                rule=RUN_NOT_FOUND,
                details={'fulfillment_order_id': order_id,
                         'current': order.get('workflow_run_id')})
        self._bind_run(order_id, run['id'], force=True,
                       existing=order.get('workflow_run_id'))
        return {'fulfillment_order_id': order_id, 'workflow_run_id': run['id'],
                'workflow_key': run.get('workflow_key'), 'rebuilt': True}

    # ─────────────────────────────────────────────────────────────────────
    # 读：状态透传（API 只透传，不重算口径 —— F5）
    # ─────────────────────────────────────────────────────────────────────

    def describe_order(self, order_id: Any) -> Dict[str, Any]:
        from meta.core.workflow_engine import get_run, run_progress

        order = self._load_order(order_id)
        run_id = order.get('workflow_run_id')
        view = {
            'fulfillment_order_id': order_id,
            'fulfillment_no': order.get('fulfillment_no'),
            'fulfillment_type': order.get('fulfillment_type'),
            'workflow_run_id': run_id,
            'workflow_key': None,
            'workflow_version': None,
            'trigger_kind': None,
            'started': False,
            'run_missing': False,
            'task_count': 0,
            'completed': 0,
            'progress_status': None,
            'matched': None,
            'rule_id': None,
            'promoted_lines': [],
            'derived_from': {},
        }
        if not run_id:
            return view

        run = get_run(self.ds, str(run_id))
        if run is None:
            view['run_missing'] = True
            return view

        inputs = run.get('inputs') if isinstance(run.get('inputs'), dict) else {}
        routing = inputs.get('routing') if isinstance(inputs.get('routing'), dict) else {}
        progress = run_progress(self.ds, str(run_id))
        view.update({
            'started': True,
            'workflow_key': run.get('workflow_key'),
            'workflow_version': run.get('workflow_version'),
            'trigger_kind': run.get('trigger_kind'),
            'task_count': progress.get('total') or 0,
            'completed': progress.get('counts', {}).get('done', 0),
            'progress_status': progress.get('status'),
            'matched': routing.get('matched'),
            'rule_id': routing.get('rule_id'),
            'promoted_lines': routing.get('promoted_lines') or [],
            'derived_from': routing.get('derived_from') or {},
        })
        return view

    # ─────────────────────────────────────────────────────────────────────
    # 读：进度 / 风险档（§7 单一口径，API 只透传 —— F5）
    # ─────────────────────────────────────────────────────────────────────

    # ── 步骤级 hold（P1-A）：申请 / 释放 / 明细 ──────────────────────────────

    def apply_hold(self, order_id: Any, hold_code: Any, *, reason: str = '',
                   actor: str = '') -> Dict[str, Any]:
        """对当前 run 的声明节点挂 hold（效果由任务状态推导，spec §4.2）。

        - `pending` / `ready` → 不推进（`deferred`；pending 不提升、ready 拒绝认领派发）
        - `claimed` / `in_progress` 且 `stop_in_progress` → 置 `blocked`（`suspended`）
        - 终态 → 只记事件（`record_only`，"as if the hold doesn't exist"）
        - `meta.compensating=true` 的补偿任务拒绝挂 hold（`skipped`）

        `mode` 随 hold 事件落盘，执行侧只读事件（D20）。
        """
        from meta.core.task_hold import hold_task, is_hold_active

        code = str(hold_code or '').strip()
        if not code:
            raise OrchestrationStartError(
                'hold_code 不能为空', field_name='hold_code', rule=HOLD_NAME_UNKNOWN)

        order = self._load_order(order_id)
        run_id = order.get('workflow_run_id')
        if not run_id:
            raise OrchestrationStartError(
                '履约单尚未启动编排，无法挂起步骤', rule=RUN_NOT_FOUND,
                details={'fulfillment_order_id': order_id})

        tasks = self._run_tasks(run_id)
        declared = self._declared_hold_codes(tasks)
        if code not in declared:
            raise OrchestrationStartError(
                'hold_code=%r 不在该 run 的步骤声明中（声明 %s）'
                % (code, declared), field_name='hold_code',
                rule=HOLD_NAME_UNKNOWN,
                details={'declared_hold_codes': declared})

        declaration = (planning_config().get('holds') or {}).get(code) or {}
        stop_in_progress = bool(declaration.get('stop_in_progress', True))
        effects: Dict[str, List[Dict[str, Any]]] = {
            'deferred': [], 'suspended': [], 'record_only': [], 'skipped': [],
        }

        with self.ds.transaction():
            for task in tasks:
                meta = task.get('meta') or {}
                if code not in (meta.get('hold_codes') or []):
                    continue
                if is_hold_active(self.ds, task['id'], code):
                    continue      # 幂等：同 (task, hold_code) 已有活跃 hold
                entry = {
                    'task_id': task['id'],
                    'step': task.get('workflow_node_id'),
                    'status': task.get('status'),
                }
                if meta.get('compensating'):
                    effects['skipped'].append(dict(entry, reason='compensating'))
                    continue

                status = str(task.get('status') or '')
                suspend = status in ('claimed', 'in_progress') and stop_in_progress
                hold_task(self.ds, task['id'], hold_code=code, reason=reason,
                          actor=actor, actor_kind='human' if actor else 'system',
                          doc_ref=task.get('doc_ref') or '',
                          line_refs=task.get('line_refs'),
                          mode='stop' if (suspend or status in ('pending', 'ready'))
                          else 'record')
                if status in ('pending', 'ready'):
                    effects['deferred'].append(entry)
                elif suspend:
                    self._suspend_task(task, code=code, reason=reason, actor=actor)
                    effects['suspended'].append(entry)
                else:
                    effects['record_only'].append(entry)

        return {
            'order_id': order_id, 'fulfillment_order_id': order_id,
            'workflow_run_id': str(run_id), 'hold_code': code,
            'stop_in_progress': stop_in_progress, 'active': True,
            'effects': effects,
        }

    def release_hold(self, order_id: Any, hold_code: Any, *, reason: str = '',
                     actor: str = '') -> Dict[str, Any]:
        """释放 hold → 解除被本 hold 置 blocked 的任务 → 重推 pending 提升。"""
        from meta.core.task_hold import (
            active_hold_details, release_task, stop_hold_codes,
        )
        from meta.core.workflow_engine import advance_run

        code = str(hold_code or '').strip()
        if not code:
            raise OrchestrationStartError(
                'hold_code 不能为空', field_name='hold_code', rule=HOLD_NAME_UNKNOWN)

        order = self._load_order(order_id)
        run_id = order.get('workflow_run_id')
        if not run_id:
            raise OrchestrationStartError(
                '履约单尚未启动编排，无法释放 hold', rule=RUN_NOT_FOUND,
                details={'fulfillment_order_id': order_id})

        tasks = self._run_tasks(run_id)
        declared = self._declared_hold_codes(tasks)
        if code not in declared:
            raise OrchestrationStartError(
                'hold_code=%r 不在该 run 的步骤声明中（声明 %s）'
                % (code, declared), field_name='hold_code',
                rule=HOLD_NAME_UNKNOWN,
                details={'declared_hold_codes': declared})
        task_by_id = {task['id']: task for task in tasks}

        released = 0
        reactivated = 0
        with self.ds.transaction():
            for detail in active_hold_details(self.ds, run_id=str(run_id)):
                if detail['hold_code'] != code:
                    continue
                release_task(self.ds, detail['task_id'], hold_code=code,
                             reason=reason,
                             actor=actor, actor_kind='human' if actor else 'system')
                released += 1
                task = task_by_id.get(detail['task_id']) or {}
                # 只有「被 hold 停住」的任务才回 in_progress，且须无其他阻断性 hold
                if str(task.get('status')) == 'blocked' and not stop_hold_codes(
                        self.ds, detail['task_id']):
                    self._transition_task(task, 'blocked', 'in_progress', reason=reason,
                                          actor=actor or 'engine')
                    reactivated += 1

        promoted = advance_run(self.ds, str(run_id), actor=actor or 'engine',
                               actor_kind='human' if actor else 'system'
                               ).get('promoted') or []
        return {
            'order_id': order_id, 'fulfillment_order_id': order_id,
            'workflow_run_id': str(run_id), 'hold_code': code,
            'released': released, 'reactivated': reactivated,
            'promoted': promoted,
        }

    def apply_change(self, order_id: Any, delta: Any, *, reason: str = '',
                     actor: str = '') -> Dict[str, Any]:
        """变更三分支（spec §7.1 / §7.2）：hold → 补偿 → 释放推进 / 重规划。

        六步口径:
          ① 单头 `status ∈ {closed, cancelled}` → 整单拒绝（`CHANGE_NOT_ALLOWED`）；
          ② delta 键 ∩ 各步 `change.delta_keys` → `affected_steps`；
          ③ 受影响步的当前任务挂 `change_in_progress`（复用 P1-A 的 hold 通道）；
          ③.5 二次校验：hold 落库后**再读一次单头**，若已关闭/取消则撤销本次 hold
              并拒绝（对齐 Fusion「创建 revision 与提交时各校验一次」的 TOCTOU 防护）；
          ④ `on_update_action` FIFO / 整单取消 `on_cancel_action` LIFO，**只走 BO
             action 通道**（`bo_action_registry.call`，不直写对象）；
          ⑤ 补偿完成 → 释放 hold → `advance_run`；
          ⑥ 承载不了（`delta.replan` / 换 `workflow_key`）→ 旧 run 只标
             `meta.superseded_by`（不伪造 cancelled），任务 cancelled 原因
             `CHANGE_REPLAN`，`start_for_order(replan=True)` 起新 run。

        D21: 声明**只读** `run.definition_snapshot`；`tasks.meta.change` 不参与判定。
        留痕: 成功 / 拒绝各写一条 `change_events`（`orchestration_change_applied` /
        `orchestration_change_rejected`，fail-open），事后可审计改了哪些字段与步。
        失败出口: 对端拒绝 → `CHANGE_REJECTED_BY_FULFILLMENT`，hold 已落库（保持），
        不回滚、不静默放过。
        """
        from meta.core.task_hold import hold_task, is_hold_active
        from meta.core.workflow_engine import advance_run, get_run

        payload = self._normalize_delta(delta)
        order = self._load_order(order_id)
        status = str(order.get('status') or '').lower()
        if status in CHANGE_BLOCKED_ORDER_STATUSES:
            raise OrchestrationStartError(
                '履约单状态为 %s，整单拒绝变更' % status, field_name='status',
                rule=CHANGE_NOT_ALLOWED,
                details={'fulfillment_order_id': order_id, 'status': status})

        run_id = order.get('workflow_run_id')
        if not run_id:
            raise OrchestrationStartError(
                '履约单尚未启动编排，无法变更', rule=RUN_NOT_FOUND,
                details={'fulfillment_order_id': order_id})
        run = get_run(self.ds, str(run_id))
        if run is None:
            raise OrchestrationStartError(
                '编排 run 不存在: %s（可先调 retry）' % run_id, rule=RUN_NOT_FOUND,
                details={'fulfillment_order_id': order_id,
                         'workflow_run_id': run_id})

        mode = (CHANGE_MODE_CANCEL if payload.get('cancel')
                else CHANGE_MODE_UPDATE)
        declarations = self._change_declarations(run)
        affected = self._affected_steps(declarations, payload, mode)
        replan = mode == CHANGE_MODE_UPDATE and self._needs_replan(payload, run)
        result: Dict[str, Any] = {
            'order_id': order_id, 'fulfillment_order_id': order_id,
            'workflow_run_id': str(run_id), 'mode': mode, 'reason': reason,
            'delta': payload, 'affected_steps': affected,
            'held': [], 'compensation': [], 'reactivated': 0,
            'replanned': False, 'new_run_id': None, 'superseded_by': None,
            'cancelled_tasks': 0,
        }
        if not affected and not replan and mode == CHANGE_MODE_UPDATE:
            # 没有步骤声明能承载这组 delta：不挂 hold、不动任务（幂等空操作）
            result.update({'applied': False, 'rule': CHANGE_NO_STEP_MATCHED})
            return result

        tasks = self._run_tasks(run_id)
        by_node = {task.get('workflow_node_id'): task for task in tasks
                   if task.get('workflow_node_id')}
        current = [(key, by_node.get(key)) for key in affected]
        actor_kind = 'human' if actor else 'system'
        hold_reason = reason or '变更处理中'

        # ③ 变更窗口：只挂受影响步的当前任务（compensating 任务由 P1-1 护栏拒绝）
        placed: List[Any] = []  # 本次调用真正挂上的 (key, task)，二次校验失败时只撤销这些
        with self.ds.transaction():
            for key, task in current:
                if not task:
                    continue
                entry = {'step': key, 'task_id': task['id'],
                         'status': task.get('status')}
                if (task.get('meta') or {}).get('compensating'):
                    entry['skipped'] = 'compensating'
                    result['held'].append(entry)
                    continue
                if is_hold_active(self.ds, task['id'], CHANGE_IN_PROGRESS_HOLD):
                    entry['skipped'] = 'already_active'
                    result['held'].append(entry)
                    continue
                status_now = str(task.get('status') or '')
                suspend = status_now in ('claimed', 'in_progress')
                hold_task(self.ds, task['id'], hold_code=CHANGE_IN_PROGRESS_HOLD,
                          reason=hold_reason, actor=actor, actor_kind=actor_kind,
                          doc_ref=task.get('doc_ref') or '',
                          line_refs=task.get('line_refs'),
                          mode='stop' if (suspend or status_now in ('pending', 'ready'))
                          else 'record')
                if suspend:
                    self._suspend_task(task, code=CHANGE_IN_PROGRESS_HOLD,
                                       reason=hold_reason, actor=actor)
                    entry['suspended'] = True
                placed.append((key, task))
                result['held'].append(entry)

        # ③.5 二次校验（对齐 Fusion「创建 revision 时 / 提交时各校验一次」）：
        # 入口校验与挂 hold 之间是 TOCTOU 空窗，单头可能已被关闭/取消；
        # 此时撤销本次刚挂的 hold 再拒绝，绝不对已关单下发补偿动作。
        status_after = str(self._load_order(order_id).get('status') or '').lower()
        if status_after in CHANGE_BLOCKED_ORDER_STATUSES:
            with self.ds.transaction():
                self._release_change_holds(placed, reason='二次校验失败',
                                           actor=actor, actor_kind=actor_kind)
            self._emit_change_event(order_id, 'orchestration_change_rejected', {
                'mode': (None, mode),
                'reason': (None, reason),
                'delta': (None, payload),
                'affected_steps': (None, affected),
                'stage': (None, 'after_hold'),
                'status': (None, status_after),
            })
            raise OrchestrationStartError(
                '履约单在变更处理期间转为 %s，整单拒绝变更（hold 已撤销）'
                % status_after,
                field_name='status', rule=CHANGE_NOT_ALLOWED,
                details={'fulfillment_order_id': order_id, 'status': status_after,
                         'stage': 'after_hold'})

        # ④ 补偿：更新 FIFO / 取消 LIFO；只对已产生业务效果（done）的任务下发
        sequence = (list(affected) if mode == CHANGE_MODE_UPDATE
                    else list(reversed(affected)))
        rejected: Optional[Dict[str, Any]] = None
        for key in sequence:
            task = by_node.get(key)
            declaration = declarations.get(key) or {}
            action_id = declaration.get(
                'on_cancel_action' if mode == CHANGE_MODE_CANCEL
                else 'on_update_action')
            entry: Dict[str, Any] = {
                'step': key, 'task_id': (task or {}).get('id'),
                'action': action_id}
            if not action_id:
                entry['result'] = 'no_action_declared'
                result['compensation'].append(entry)
                continue
            if not task or str(task.get('status')) != 'done':
                entry['result'] = 'nothing_to_compensate'
                entry['task_status'] = (task or {}).get('status')
                result['compensation'].append(entry)
                continue
            outcome = self._dispatch_change_action(
                action_id, run, task, payload, reason=reason, actor=actor, mode=mode)
            entry['success'] = bool(outcome.get('success'))
            entry['message'] = outcome.get('message')
            result['compensation'].append(entry)
            if not entry['success']:
                rejected = entry
                break

        if rejected is not None:
            # hold 已在上面的事务里提交 ⇒ 这里抛出不回滚，变更窗口保持打开
            self._emit_change_event(order_id, 'orchestration_change_rejected', {
                'mode': (None, mode),
                'reason': (None, reason),
                'delta': (None, payload),
                'affected_steps': (None, affected),
                'stage': (None, 'compensation'),
                'failed_action': (None, rejected.get('action')),
                'compensation': (None, result['compensation']),
            })
            raise OrchestrationStartError(
                '变更补偿被履约侧拒绝（%s）：保持 change_in_progress hold，'
                '等待人工处置' % rejected.get('action'),
                field_name='delta', rule=CHANGE_REJECTED_BY_FULFILLMENT,
                details={'fulfillment_order_id': order_id,
                         'workflow_run_id': str(run_id),
                         'affected_steps': affected,
                         'compensation': result['compensation'],
                         'held': result['held']})

        # ⑤ 释放 hold（blocked 任务回到 in_progress，交给下面对账/取消）
        with self.ds.transaction():
            result['reactivated'] += self._release_change_holds(
                current, reason=reason or '变更处理完成', actor=actor,
                actor_kind=actor_kind)

        if replan or mode == CHANGE_MODE_CANCEL:
            cancel_reason = (CHANGE_CANCEL_REASON if mode == CHANGE_MODE_CANCEL
                             else CHANGE_REPLAN_REASON)
            result['cancelled_tasks'] = self._cancel_open_tasks(
                run_id, reason=cancel_reason, actor=actor)

        if replan:
            # ⑥ 承载不了：旧 run 收尾 → 新 run（新幂等键 / 新版本快照）→ 单写锚点
            started = self.start_for_order(
                order_id, trigger_kind=TRIGGER_CHANGE_REPLAN,
                created_by=actor or 'system', replan=True)
            new_run_id = started.get('workflow_run_id')
            self._mark_superseded(str(run_id), new_run_id)
            result.update({'replanned': True, 'new_run_id': new_run_id,
                           'superseded_by': new_run_id,
                           'workflow_run_id': new_run_id})
            result['workflow_key'] = started.get('workflow_key')
            result['revision'] = started.get('revision')
        else:
            result['promoted'] = advance_run(
                self.ds, str(run_id), actor=actor or 'engine',
                actor_kind=actor_kind).get('promoted') or []

        result['applied'] = True
        # 留痕：变更结果写入 `change_events`（fail-open），事后可审计本次改了什么
        self._emit_change_event(order_id, 'orchestration_change_applied', {
            'mode': (None, mode),
            'reason': (None, reason),
            'delta': (None, payload),
            'affected_steps': (None, affected),
            'compensation': (None, result['compensation']),
            'replanned': (None, bool(replan)),
            'workflow_run_id': (None, str(result['workflow_run_id'])),
            'cancelled_tasks': (None, result['cancelled_tasks']),
        })
        return result

    def _normalize_delta(self, delta: Any) -> Dict[str, Any]:
        """delta 必须是字段级变更对象（`{qty: 5}` / `{cancel: true}`）。"""
        if not isinstance(delta, dict) or not delta:
            raise OrchestrationStartError(
                'delta 必须是非空对象（如 {qty: 5} / {cancel: true}）',
                field_name='delta', rule=CHANGE_INVALID)
        return {str(key): value for key, value in delta.items()
                if value is not None}

    @staticmethod
    def _change_declarations(run: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """步骤变更声明（D21：只读 `run.definition_snapshot` 的节点 meta）。

        返回按 `step_number` 排序的有序映射 `{node_id: change}`；
        **不读** `tasks.meta.change`（该字段即便被写入也不得影响判定）。
        """
        snapshot = run.get('definition_snapshot') or {}
        nodes = [node for node in (snapshot.get('nodes') or [])
                 if isinstance(node, dict)]
        nodes.sort(key=lambda node: node.get('step_number') or 0)
        declarations: Dict[str, Dict[str, Any]] = {}
        for node in nodes:
            change = (node.get('meta') or {}).get('change')
            if isinstance(change, dict) and change:
                declarations[node.get('node_id')] = change
        return declarations

    @staticmethod
    def _affected_steps(declarations: Dict[str, Dict[str, Any]],
                        delta: Dict[str, Any], mode: str) -> List[str]:
        """delta 键 ∩ 步骤 `change.delta_keys`；取消模式取 `on_cancel_action`。"""
        if mode == CHANGE_MODE_CANCEL:
            return [key for key, decl in declarations.items()
                    if decl.get('on_cancel_action')]
        keys = set(delta) - set(CONTROL_DELTA_KEYS)
        if not keys:
            return []
        return [key for key, decl in declarations.items()
                if keys & set(decl.get('delta_keys') or [])]

    @staticmethod
    def _needs_replan(delta: Dict[str, Any], run: Dict[str, Any]) -> bool:
        """承载不了的判定：显式 `replan` 或 delta 要求换 workflow_key。"""
        if delta.get('replan'):
            return True
        workflow_key = delta.get('workflow_key')
        return bool(workflow_key) and str(workflow_key) != str(run.get('workflow_key'))

    def _dispatch_change_action(self, action_id: str, run: Dict[str, Any],
                                task: Dict[str, Any], delta: Dict[str, Any], *,
                                reason: str, actor: str,
                                mode: str) -> Dict[str, Any]:
        """变更动作走 BO action 通道（`bo_action_registry.call`，不直写业务对象）。"""
        from meta.core.bo_action_registry import bo_action_registry

        params: Dict[str, Any] = {}
        for source in (run.get('inputs'), task.get('inputs'), task.get('outputs')):
            if isinstance(source, dict):
                params.update(source)
        params.update({key: value for key, value in delta.items()
                       if key not in CONTROL_DELTA_KEYS})
        params.update({
            'doc_ref': task.get('doc_ref') or '',
            'line_refs': task.get('line_refs'),
            'reason': reason,
            'change_mode': mode,
            'change': dict(delta),
            'task_id': task.get('id'),
            'workflow_run_id': task.get('workflow_run_id'),
        })
        context = {
            'user_name': actor or 'system',
            'permissions': ['*'],       # 系统补偿：等价 admin（见 bo_action_registry 口径）
            'is_admin': True,
            'data_source': self.ds,
            'trace_id': task.get('trace_id') or '',
        }
        try:
            outcome = bo_action_registry.call(action_id, params, context)
        except Exception as exc:  # noqa: BLE001 —— 补偿失败统一转回执，交由上层判定
            logger.warning('[fulfillment_orchestration] 变更补偿 action 异常: %s (%s)',
                           action_id, exc)
            return {'success': False, 'message': str(exc)}
        if isinstance(outcome, dict):
            return outcome
        return {'success': False, 'message': '非字典回执: %s' % type(outcome).__name__}

    def _cancel_open_tasks(self, run_id: Any, *, reason: str, actor: str) -> int:
        """旧 run 收尾：把未终态任务迁到 cancelled（原因 CHANGE_REPLAN/CHANGE_CANCEL）。"""
        cancelled = 0
        with self.ds.transaction():
            for task in self._run_tasks(run_id):
                status = str(task.get('status') or '')
                if status not in CANCELLABLE_TASK_STATUSES:
                    continue
                self._transition_task(task, status, 'cancelled', reason=reason,
                                      actor=actor or 'engine')
                cancelled += 1
        return cancelled

    def _mark_superseded(self, old_run_id: str, new_run_id: Any) -> None:
        """旧 run 只写 `meta.superseded_by`（不伪造 run 状态列 / 不写 cancelled）。"""
        from meta.core.workflow_engine import WORKFLOW_RUN_TABLE, get_run

        run = get_run(self.ds, str(old_run_id)) or {}
        meta = dict(run.get('meta') or {})
        meta['superseded_by'] = new_run_id
        meta['superseded_at'] = now_iso()
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET meta = ? WHERE id = ?' % WORKFLOW_RUN_TABLE,
            (json.dumps(meta, ensure_ascii=False), str(old_run_id)))

    def _next_revision(self, order_id: Any) -> int:
        """重规划序号（`r2`, `r3`, ...）：取现有幂等键的最大序号 + 1。"""
        from meta.core.workflow_engine import find_run_by_idempotency_key

        revision = 1
        while find_run_by_idempotency_key(
                self.ds, idempotency_key_for(order_id, revision + 1)) is not None:
            revision += 1
        return revision + 1

    def _run_tasks(self, run_id: Any) -> List[Dict[str, Any]]:
        from meta.core.workflow_engine import list_run_tasks

        return list_run_tasks(self.ds, str(run_id))

    @staticmethod
    def _declared_hold_codes(tasks: List[Dict[str, Any]]) -> List[str]:
        """run 快照里声明的 hold 码（来自 `tasks.meta.hold_codes`，不读当前 YAML）。"""
        return sorted({str(code) for task in tasks
                       for code in ((task.get('meta') or {}).get('hold_codes') or [])})

    def _hold_views(self, tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """`holds[]` 明细（声明 + 活跃态 + 影响的任务状态）。"""
        from meta.core.task_hold import active_hold_details

        declarations = planning_config().get('holds') or {}
        active: Dict[str, List[Dict[str, Any]]] = {}
        run_ids = {str(t.get('workflow_run_id')) for t in tasks
                   if t.get('workflow_run_id')}
        if run_ids:
            for detail in active_hold_details(self.ds, run_id=sorted(run_ids)[0]):
                active.setdefault(detail['hold_code'], []).append(detail)

        codes = sorted(set(self._declared_hold_codes(tasks)) | set(active))
        views: List[Dict[str, Any]] = []
        for code in codes:
            declaration = declarations.get(code) or {}
            entries = active.get(code) or []
            views.append({
                'hold_code': code,
                'label': declaration.get('label') or code,
                'step': declaration.get('step'),
                'stop_in_progress': bool(declaration.get('stop_in_progress', True)),
                'system': bool(declaration.get('system', False)),
                'active': bool(entries),
                'since': min((e['since'] for e in entries if e.get('since')),
                             default=None),
                'actor': entries[0].get('actor') if entries else None,
                'reason': entries[0].get('reason') if entries else None,
                'task_states': {
                    task['id']: task.get('status') for task in tasks
                    if code in ((task.get('meta') or {}).get('hold_codes') or [])
                },
            })
        return views

    def _suspend_task(self, task: Dict[str, Any], *, code: str, reason: str,
                      actor: str) -> None:
        """把执行中的任务置 `blocked`（词表无 claimed→blocked，先经 in_progress）。"""
        status = str(task.get('status') or '')
        path = ([('claimed', 'in_progress'), ('in_progress', 'blocked')]
                if status == 'claimed' else [('in_progress', 'blocked')])
        for src, dst in path:
            self._transition_task(task, src, dst, reason=reason,
                                  actor=actor or 'engine')

    def _release_change_holds(self, pairs: List[Any], *, reason: str, actor: str,
                              actor_kind: str) -> int:
        """释放变更窗口挂上的 `change_in_progress` hold，返回被唤醒的任务数。

        任务状态**从库里重读**：调用方手里的 task 字典是挂 hold 之前的快照，
        用快照判 `blocked` 永远为假，任务会在 hold 释放后永久停在 blocked。
        """
        from meta.core.task_hold import is_hold_active, release_task, stop_hold_codes

        reactivated = 0
        for _key, task in pairs:
            if not task:
                continue
            task_id = task['id']
            if not is_hold_active(self.ds, task_id, CHANGE_IN_PROGRESS_HOLD):
                continue
            release_task(self.ds, task_id, hold_code=CHANGE_IN_PROGRESS_HOLD,
                         reason=reason, actor=actor, actor_kind=actor_kind)
            row = tenant_scoped_execute(
                self.ds, 'SELECT status FROM tasks WHERE id = ?',
                (task_id,)).fetchone()
            if row and str(row[0]) == 'blocked' and not stop_hold_codes(self.ds, task_id):
                self._transition_task(task, 'blocked', 'in_progress',
                                      reason=reason, actor=actor or 'engine')
                reactivated += 1
        return reactivated

    def _transition_task(self, task: Dict[str, Any], src: str, dst: str, *,
                         reason: str, actor: str) -> None:
        """受控迁移（状态机守卫 + 事件账同事务；并发下已变更则 fail-loud）。

        状态写回统一走 `state_action.apply_state`（边声明见 task.yaml
        `transitions`，动作名 `task_<from>_to_<to>`）；`updated_at` 仍按任务域
        现有 ISO 口径写入，与 `record_transition` 共用调用方事务。
        """
        from meta.core.state_action import apply_state
        from meta.core.task_event_schema import record_transition
        from meta.core.task_state_machine import TransitionContext, require_transition

        require_transition(src, dst, TransitionContext(
            actor=actor, actor_kind='human' if actor else 'system'))
        apply_state(
            self.ds, 'task', 'tasks',
            'task_{0}_to_{1}'.format(src, dst), task['id'],
            record={'status': src},
            extra_fields={'updated_at': now_iso()},
            updated_at_column=None,
            audit=False,
            error_factory=lambda exc: OrchestrationStartError(
                '任务 %s 状态已变化（期望 %s），挂起/释放未生效'
                % (task['id'], src),
                rule=HOLD_STATE_CHANGED))
        record_transition(
            self.ds, task_id=task['id'], from_status=src, to_status=dst,
            actor=actor or 'engine', actor_kind='human' if actor else 'system',
            reason=reason or '步骤级 hold',
            workflow_run_id=task.get('workflow_run_id') or '',
            trace_id=task.get('trace_id') or '',
            doc_ref=task.get('doc_ref') or '',
        )

    def orchestration_progress(self, order_id: Any, run_id: Any = None
                               ) -> Dict[str, Any]:
        """步骤进度 + `jeopardy` + `expected_finish_at`（`GET` 响应的唯一产出）。

        全部数值来自**已发布快照**（`run.definition_snapshot` + `tasks.meta`），
        不在编排层重建模板；因此重新发布只影响新 run，在途 run 口径稳定。

        `run_id` 可显式指定以查看历史 run（变更重规划后的旧 run，D22 报
        `run_status='replaced'`，不计 done/failed）。
        """
        from meta.core.workflow_engine import get_run, list_run_tasks, run_progress

        order = self._load_order(order_id)
        run_id = str(run_id) if run_id else order.get('workflow_run_id')
        view: Dict[str, Any] = {
            'order_id': order_id,
            'fulfillment_order_id': order_id,
            'fulfillment_no': order.get('fulfillment_no'),
            'workflow_run_id': run_id,
            'workflow_key': None,
            'matched': None,
            'run_status': 'not_started',
            'run_missing': False,
            'superseded_by': None,
            'orchestration_started': bool(run_id),
            'current_step': None,
            'completion_step': None,
            'is_complete': False,
            'expected_finish_at': None,
            'planned_minutes': 0,
            'elapsed_minutes': None,
            'jeopardy': JEOPARDY_NONE,
            'steps': [],
            'holds': [],
        }
        if not run_id:
            return view

        run = get_run(self.ds, str(run_id))
        if run is None:
            view.update({'run_status': 'missing', 'run_missing': True})
            return view

        run_meta = run.get('meta') if isinstance(run.get('meta'), dict) else {}
        if run_meta.get('superseded_by'):
            # D22：旧 run 只报 replaced —— 不把 cancelled/skipped 任务算成 done/failed
            view.update({
                'workflow_run_id': str(run_id),
                'workflow_key': run.get('workflow_key'),
                'run_status': RUN_STATUS_REPLACED,
                'superseded_by': run_meta['superseded_by'],
                'superseded_at': run_meta.get('superseded_at'),
            })
            return view

        tasks = list_run_tasks(self.ds, str(run_id))
        steps, main_keys = self._step_views(run, tasks)
        self._attach_advice(steps, run, order.get('order_id'))
        completion_step = self._completion_anchor(steps, main_keys)
        status_by_key = {step['key']: step['status'] for step in steps}
        is_complete = bool(
            completion_step
            and status_by_key.get(completion_step) in DONE_TASK_STATUSES)

        planned = sum(int(step['lead_time_minutes'])
                      for step in steps
                      if step['key'] in main_keys and step['lead_time_minutes'])
        started_at = _parse_ts(run.get('started_at') or run.get('created_at'))
        elapsed = None
        if started_at is not None:
            elapsed = max(0.0, (datetime.now() - started_at).total_seconds() / 60.0)

        config = planning_config()
        thresholds = config.get('jeopardy') or {}
        inputs = run.get('inputs') if isinstance(run.get('inputs'), dict) else {}
        routing = inputs.get('routing') if isinstance(inputs.get('routing'), dict) else {}

        view.update({
            'workflow_key': run.get('workflow_key'),
            'matched': routing.get('matched'),
            'run_status': run_progress(self.ds, str(run_id)).get('status'),
            'current_step': self._current_step(steps, main_keys),
            'completion_step': completion_step,
            'is_complete': is_complete,
            'planned_minutes': planned,
            'elapsed_minutes': round(elapsed, 1) if elapsed is not None else None,
            'expected_finish_at': (
                _format_ts(started_at + timedelta(minutes=planned))
                if started_at is not None and planned else None),
            'jeopardy': self._jeopardy(
                is_complete, elapsed, planned, thresholds),
            'steps': steps,
            'holds': self._hold_views(tasks),
        })
        return view

    def _step_views(self, run: Dict[str, Any], tasks: List[Dict[str, Any]]
                    ) -> Tuple[List[Dict[str, Any]], set]:
        """按定义顺序产出步骤视图；返回 `(steps, 主线 key 集合)`。

        主线 = 未被 `when=failed` 分支引用的节点（§6.1-3），分支节点排在末尾。
        """
        snapshot = run.get('definition_snapshot') or {}
        nodes = list(snapshot.get('nodes') or [])
        edges = list(snapshot.get('edges') or [])
        off_chain = {edge.get('to') for edge in edges
                     if isinstance(edge, dict) and edge.get('when') == 'failed'}
        nodes.sort(key=lambda node: node.get('step_number') or 0)
        by_node = {task.get('workflow_node_id'): task for task in tasks
                   if task.get('workflow_node_id')}
        if not nodes:
            nodes = [{'node_id': task.get('workflow_node_id'),
                      'title': task.get('title')} for task in tasks]
        steps = [self._step_view(node, by_node.get(node.get('node_id')))
                 for node in nodes]
        main_keys = {step['key'] for step in steps if step['key'] not in off_chain}
        if not main_keys:
            main_keys = {step['key'] for step in steps}
        return steps, main_keys

    @staticmethod
    def _step_view(node: Dict[str, Any], task: Optional[Dict[str, Any]]
                   ) -> Dict[str, Any]:
        """单步骤视图：`planning` 取快照（task.meta 优先，回落到节点 meta）。"""
        meta = {}
        if task and isinstance(task.get('meta'), dict):
            meta.update(task['meta'])
        if isinstance(node.get('meta'), dict):
            for key, value in node['meta'].items():
                meta.setdefault(key, value)
        planning = meta.get('planning') if isinstance(meta.get('planning'), dict) else {}
        outputs = task.get('outputs') if task and isinstance(
            task.get('outputs'), dict) else {}
        expected = planning.get('expected_status')
        observed = outputs.get('status')
        return {
            'key': node.get('node_id'),
            'title': node.get('title'),
            'status': (task or {}).get('status') or 'pending',
            'started_at': (task or {}).get('started_at'),
            'completed_at': (task or {}).get('finished_at'),
            'lead_time_minutes': planning.get('lead_time_minutes'),
            'expected_status': expected,
            'observed_status': observed,
            'status_matches': (None if expected is None or observed is None
                               else str(observed) == str(expected)),
            'completion_step': planning.get('completion_step'),
        }

    def _attach_advice(self, steps: List[Dict[str, Any]], run: Dict[str, Any],
                       order_id: Any) -> None:
        """发运回执追踪：`followup.expect_advice_within_hours`（D24）。

        · 时限只在 `fulfillment_orchestration.yaml` 的 ship 步声明，缺失则该步
          **不输出**任何 advice 字段（不臆造默认时限）。
        · `advice_expected_at` = 该步完成时间 + N 小时（未完成则无从起算）。
        · `advice_overdue` 只做展示，**不进** `jeopardy()`（§12-3 口径不变）。
        """
        snapshot = run.get('definition_snapshot') or {}
        nodes = {node.get('node_id'): node
                 for node in (snapshot.get('nodes') or []) if isinstance(node, dict)}
        declaring: Dict[str, float] = {}
        for step in steps:
            followup = ((nodes.get(step.get('key')) or {}).get('meta') or {}).get('followup')
            if not isinstance(followup, dict):
                continue
            hours = followup.get('expect_advice_within_hours')
            if isinstance(hours, bool) or not isinstance(hours, (int, float)):
                continue
            declaring[step['key']] = float(hours)
        if not declaring:
            return
        received = self._advice_received_at(order_id)
        now = datetime.now()
        for step in steps:
            hours = declaring.get(step.get('key'))
            if hours is None:
                continue
            completed = _parse_ts(step.get('completed_at'))
            expected = completed + timedelta(hours=hours) if completed else None
            step['advice_expected_at'] = _format_ts(expected) if expected else None
            step['advice_received_at'] = _format_ts(received) if received else None
            step['advice_overdue'] = bool(
                expected is not None and received is None and now > expected)

    def _advice_received_at(self, order_id: Any) -> Optional[datetime]:
        """该履约单下最近一次承运商回执时间（`change_events` 是唯一事实）。"""
        if order_id in (None, ''):
            return None
        try:
            row = tenant_scoped_execute(
                self.ds,
                'SELECT MAX(e.created_at) FROM change_events e '
                'JOIN deliveries d ON d.id = e.object_id '
                "WHERE e.object_type = 'shipment' AND e.event_type = ? "
                'AND d.order_id = ?',
                (ADVICE_EVENT_TYPE, order_id)).fetchone()
        except Exception as exc:  # noqa: BLE001 —— 表未就绪（测试替身 / 孤立迁移库）
            logger.warning('[fulfillment_orchestration] 回执时间读取失败: %s', exc)
            return None
        return _parse_ts(row[0]) if row and row[0] else None

    @staticmethod
    def _completion_anchor(steps: List[Dict[str, Any]], main_keys: set) -> Optional[str]:
        """`completion_step` 的读取方：主线末步声明的完成锚点（缺省退末步本身）。"""
        main_steps = [step for step in steps if step['key'] in main_keys]
        if not main_steps:
            return None
        last = main_steps[-1]
        return last.get('completion_step') or last['key']

    @staticmethod
    def _current_step(steps: List[Dict[str, Any]], main_keys: set) -> Optional[str]:
        for step in steps:
            if step['status'] in RUNNING_TASK_STATUSES:
                return step['key']
        for step in steps:
            if step['key'] in main_keys and step['status'] == 'pending':
                return step['key']
        return None

    @staticmethod
    def _jeopardy(is_complete: bool, elapsed: Optional[float], planned: int,
                  thresholds: Dict[str, Any]) -> str:
        """§12-3：`已耗时 / Σ前置时长`，阈值来自 YAML `jeopardy:` 段。"""
        if is_complete or elapsed is None or planned <= 0:
            return JEOPARDY_NONE
        ratio = elapsed / float(planned)
        high = float(thresholds.get('high_ratio') or 1.0)
        medium = float(thresholds.get('medium_ratio') or 0.8)
        if ratio > high:
            return JEOPARDY_HIGH
        if ratio > medium:
            return JEOPARDY_MEDIUM
        return JEOPARDY_LOW

    # ─────────────────────────────────────────────────────────────────────
    # 内部：读取
    # ─────────────────────────────────────────────────────────────────────

    def _load_order(self, order_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, fulfillment_no, order_id, site_id, fulfillment_type, '
            'status, workflow_run_id FROM %s WHERE id = ?' % ORDERS_TABLE,
            (order_id,))
        order = _as_dict(rows[0]) if rows else None
        if not order:
            raise OrchestrationStartError(
                '履约单不存在: %s' % order_id, rule=ORDER_NOT_FOUND,
                details={'fulfillment_order_id': order_id})
        return order

    def _load_lines(self, order_id: Any) -> Tuple[List[Dict[str, Any]], str]:
        """行 + `items.item_type`（一次 LEFT JOIN，只读，不落列）。"""
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT l.id, l.fulfillment_line_no, l.item_id, '
                'i.item_type AS item_type FROM %s l '
                'LEFT JOIN %s i ON i.id = l.item_id '
                'WHERE l.fulfillment_order_id = ? ORDER BY l.id'
                % (LINES_TABLE, ITEMS_TABLE), (order_id,))
            return [item for item in (_as_dict(row) for row in rows) if item], 'items.item_type'
        except Exception as exc:  # noqa: BLE001 —— items 未就绪时退回声明式降级
            logger.warning('[fulfillment_orchestration] 行 / item_type 联查失败，'
                           '按 channel_defaults 聚合: %s', exc)
            rows = tenant_scoped_query(
                self.ds,
                'SELECT id, fulfillment_line_no, item_id FROM %s '
                'WHERE fulfillment_order_id = ? ORDER BY id' % LINES_TABLE,
                (order_id,))
            return [item for item in (_as_dict(row) for row in rows) if item], 'channel_defaults'

    def _channel_defaults(self, order: Dict[str, Any]) -> Dict[str, str]:
        config = planning_config()
        fulfillment_type = str(order.get('fulfillment_type') or '')
        defaults = (config.get('channel_defaults') or {}).get(fulfillment_type) or {}
        return dict(defaults)

    def _match_inputs(self, order: Dict[str, Any], line: Dict[str, Any],
                      defaults: Dict[str, str]) -> Dict[str, Any]:
        """单行匹配键：`site_id` ← 单头；`item_type` ← 行联查；其余 ← channel_defaults。"""
        return {
            'site_id': order.get('site_id'),
            'item_type': line.get('item_type') or defaults.get('item_type'),
            'procurement_type': defaults.get('item_type'),
            'delivery_mode': defaults.get('delivery_mode'),
        }

    def _derived_from(self, entries: List[Dict[str, Any]], item_source: str
                      ) -> Dict[str, str]:
        derived = {'procurement_type': 'channel_defaults'}
        if item_source == 'items.item_type' and all(
                entry['inputs'].get('item_type') for entry in entries):
            derived['item_type'] = 'items.item_type'
        else:
            derived['item_type'] = 'channel_defaults'
        derived['delivery_mode'] = 'channel_defaults'
        return derived

    # ─────────────────────────────────────────────────────────────────────
    # 内部：判定（规则 → 回执；多行聚合）
    # ─────────────────────────────────────────────────────────────────────

    def _resolve_entry(self, entry: Dict[str, Any], order: Dict[str, Any],
                       defaults: Dict[str, str]) -> Dict[str, Any]:
        try:
            hit = FulfillmentRoutingService(self.ds).resolve_workflow_key(entry['inputs'])
        except FulfillmentRoutingError as exc:
            hit = self._fallback_hit(order, defaults, exc)
        merged = dict(hit)
        merged['line_id'] = entry['line_id']
        merged['inputs'] = dict(entry['inputs'])
        return merged

    def _resolve_header(self, order: Dict[str, Any],
                        defaults: Dict[str, str]) -> Dict[str, Any]:
        payload = {
            'site_id': order.get('site_id'),
            'item_type': defaults.get('item_type'),
            'procurement_type': defaults.get('item_type'),
            'delivery_mode': defaults.get('delivery_mode'),
        }
        try:
            hit = FulfillmentRoutingService(self.ds).resolve_workflow_key(payload)
        except FulfillmentRoutingError as exc:
            hit = self._fallback_hit(order, defaults, exc)
        hit = dict(hit)
        hit['inputs'] = payload
        return hit

    def _fallback_hit(self, order: Dict[str, Any], defaults: Dict[str, str],
                      exc: FulfillmentRoutingError) -> Dict[str, Any]:
        """路由缺失时的声明式兜底（channel_defaults → stock / service）。"""
        item_type = defaults.get('item_type')
        workflow_key = {
            'stock': WORKFLOW_STOCK,
            'service': WORKFLOW_SERVICE,
        }.get(item_type)
        if not workflow_key:
            raise OrchestrationStartError(
                '无可用路由规则，且 channel_defaults 无法给出模板: %s'
                % (exc,),
                rule=TEMPLATE_ERROR_CODE,
                details={'fulfillment_type': order.get('fulfillment_type'),
                         'channel_defaults': defaults,
                         'routing_error': getattr(exc, 'rule', '')}) from exc
        return {
            'workflow_key': workflow_key,
            'rule_id': None,
            'priority': None,
            'matched': MATCHED_FALLBACK,
            'inputs': {
                'site_id': order.get('site_id'),
                'item_type': item_type,
                'procurement_type': item_type,
                'delivery_mode': defaults.get('delivery_mode'),
            },
        }

    @staticmethod
    def _merge_keys(resolved: List[Dict[str, Any]], severity: Dict[str, Any]
                    ) -> Dict[str, Any]:
        keys: List[str] = []
        for hit in resolved:
            if hit['workflow_key'] not in keys:
                keys.append(hit['workflow_key'])
        if len(keys) == 1:
            return {'workflow_key': keys[0], 'hit': resolved[0], 'promoted': [],
                    'matched': resolved[0].get('matched') or MATCHED_RULE}

        chosen_key = max(keys, key=lambda key: int(severity.get(key) or 0))
        chosen = next(hit for hit in resolved if hit['workflow_key'] == chosen_key)
        promoted = [{'line_id': hit.get('line_id'),
                     'workflow_key': hit['workflow_key'],
                     'severity': severity.get(hit['workflow_key'])}
                    for hit in resolved if hit['workflow_key'] != chosen_key]
        return {'workflow_key': chosen_key, 'hit': chosen,
                'promoted': promoted, 'matched': MATCHED_MERGED}

    # ─────────────────────────────────────────────────────────────────────
    # 内部：聚合入参 / 回填列 / 事件
    # ─────────────────────────────────────────────────────────────────────

    def _aggregate_inputs(self, order: Dict[str, Any], entries: List[Dict[str, Any]],
                          representative: Dict[str, Any], decision: Dict[str, Any],
                          derived_from: Dict[str, str]) -> Dict[str, Any]:
        """§6.4 `_aggregate_inputs`：单一口径，API 只透传。"""
        return {
            'fulfillment_order_id': order.get('id'),
            'fulfillment_no': order.get('fulfillment_no'),
            'order_id': order.get('order_id'),
            'fulfillment_type': order.get('fulfillment_type'),
            'site_id': representative.get('site_id'),
            'item_type': representative.get('item_type'),
            'procurement_type': representative.get('procurement_type'),
            'delivery_mode': representative.get('delivery_mode'),
            'line_ids': [entry['line_id'] for entry in entries],
            'line_count': len(entries),
            'routing': {
                'workflow_key': decision['workflow_key'],
                'matched': decision['matched'],
                'rule_id': decision['hit'].get('rule_id'),
                'priority': decision['hit'].get('priority'),
                'promoted_lines': decision['promoted'],
                'derived_from': derived_from,
            },
        }

    def _bind_run(self, order_id: Any, run_id: str, *, force: bool,
                  existing: Any = None) -> bool:
        """唯一写入口：列 ← run 主键。已有值且非重建时不覆盖（一单一 run）。"""
        current = existing
        if current is None:
            current = self._load_order(order_id).get('workflow_run_id')
        if current and not force and str(current) != str(run_id):
            logger.warning('[fulfillment_orchestration] 单 %s 已有 run %s，'
                           '忽略本次 run %s（一单一 run）', order_id, current, run_id)
            return False
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET workflow_run_id = ?, updated_at = ? WHERE id = ?'
            % ORDERS_TABLE, (run_id, now_iso(), order_id))
        return True

    def _emit_change_event(self, order_id: Any, event_type: str,
                           changes: Dict[str, Any]) -> None:
        """变更留痕（fail-open）：写 `change_events`，事后可审计本次变更。"""
        try:
            from meta.core.change_event_emitter import ChangeEventEmitter

            ChangeEventEmitter(self.ds, 'fulfillment_order').emit(
                order_id, event_type, changes)
        except Exception as exc:  # noqa: BLE001 —— 事件失败不影响变更结果
            logger.warning('[fulfillment_orchestration] %s 事件失败: %s',
                           event_type, exc)

    def _emit_started(self, order_id: Any, run_id: str, workflow_key: str,
                      decision: Dict[str, Any], derived_from: Dict[str, str]) -> None:
        """发 `orchestration_started` 事件（fail-open，不阻断主流程）。"""
        try:
            from meta.core.change_event_emitter import ChangeEventEmitter

            ChangeEventEmitter(self.ds, 'fulfillment_order').emit(
                order_id, 'orchestration_started',
                {'workflow_run_id': (None, run_id),
                 'workflow_key': (None, workflow_key),
                 'matched': (None, decision['matched']),
                 'rule_id': (None, decision['hit'].get('rule_id')),
                 'promoted_lines': (None, decision['promoted']),
                 'derived_from': (None, derived_from)})
        except Exception as exc:  # noqa: BLE001 —— 事件失败不影响启动结果
            logger.warning('[fulfillment_orchestration] orchestration_started 事件失败: %s', exc)

    def _replayed_view(self, order: Dict[str, Any], run_id: Any) -> Dict[str, Any]:
        from meta.core.workflow_engine import get_run, run_progress

        run = get_run(self.ds, str(run_id))
        if run is None:
            logger.warning('[fulfillment_orchestration] 单 %s 的 workflow_run_id=%s '
                           '指向不存在的 run（可用 rebuild_link 重建）',
                           order.get('id'), run_id)
            return {
                'fulfillment_order_id': order.get('id'),
                'fulfillment_no': order.get('fulfillment_no'),
                'workflow_run_id': run_id,
                'workflow_key': None,
                'workflow_version': None,
                'trigger_kind': None,
                'task_count': 0,
                'matched': None,
                'rule_id': None,
                'priority': None,
                'promoted_lines': [],
                'derived_from': {},
                'replayed': True,
                'run_missing': True,
            }
        inputs = run.get('inputs') if isinstance(run.get('inputs'), dict) else {}
        routing = inputs.get('routing') if isinstance(inputs.get('routing'), dict) else {}
        progress = run_progress(self.ds, str(run_id))
        return {
            'fulfillment_order_id': order.get('id'),
            'fulfillment_no': order.get('fulfillment_no'),
            'workflow_run_id': run.get('id') or run_id,
            'workflow_key': run.get('workflow_key'),
            'workflow_version': run.get('workflow_version'),
            'trigger_kind': run.get('trigger_kind'),
            'task_count': progress.get('total') or 0,
            'matched': routing.get('matched'),
            'rule_id': routing.get('rule_id'),
            'priority': routing.get('priority'),
            'promoted_lines': routing.get('promoted_lines') or [],
            'derived_from': routing.get('derived_from') or {},
            'replayed': True,
        }