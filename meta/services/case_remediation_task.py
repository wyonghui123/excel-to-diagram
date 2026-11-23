# -*- coding: utf-8 -*-
"""[K10e 2026-11-20] 整改任务 1:1（决策 D3-A）。

审批通过后按 YAML 声明生成一条 work task（``doc_ref=case_action``）；
任务完成后回调 ``CaseService.execute_action``（动作执行天然幂等）。

配置真源：``case_action.yaml`` 的 ``approval.remediation_task``，
不在代码中硬编码对象类型或动作码。
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Dict, Mapping, Optional

from meta.core.approval_meta_loader import get_approval_meta
from meta.core.task_event_schema import record_task_event
from meta.core.tenant_context import current_tenant_id
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.approval_task_service import _has_task_column, _scoped_task_row

logger = logging.getLogger(__name__)

#: 任务终态（不重复生成整改任务的口径）
TASK_TERMINAL_STATUSES = ('done', 'failed', 'cancelled', 'skipped', 'dead')

#: 可完成整改任务的起始状态
COMPLETABLE_STATUSES = ('ready', 'claimed', 'in_progress')

#: 整改任务的 doc_ref 对象类型（配置外唯一常量；与 case_action.yaml 一致）
CASE_ACTION_OBJECT = 'case_action'


class RemediationTaskError(Exception):
    """整改任务业务拒绝（沿用 CASE_* 错误码）。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__('{0}: {1}'.format(code, message))


def _now() -> str:
    return datetime.now().isoformat(sep=' ', timespec='seconds')


def remediation_config() -> Optional[Dict[str, Any]]:
    """读取审批对象声明的整改任务配置；未启用返回 None。"""
    meta = get_approval_meta(CASE_ACTION_OBJECT)
    raw = meta.get('remediation_task') or {}
    if not raw.get('enabled'):
        return None
    return {
        'task_type': str(raw.get('task_type') or 'remediation'),
        'executor_type': str(raw.get('executor_type') or 'human'),
        'title_prefix': str(raw.get('title_prefix') or '整改任务'),
        'app_id': str(meta.get('app_id') or ''),
    }


def _tasks_table_ready(ds: Any) -> bool:
    """任务中心未启用（无 tasks 表）时降级：审批仍可通过，不生成整改任务。"""
    try:
        ds.query('SELECT 1 FROM tasks LIMIT 1')
        return True
    except Exception:  # noqa: BLE001 - 最小测试库 / 未接入任务中心
        return False


def _find_open_task(ds: Any, cfg: Mapping[str, Any],
                    action_id: str) -> Optional[str]:
    placeholders = ', '.join('?' * len(TASK_TERMINAL_STATUSES))
    rows = ds.query(
        'SELECT id FROM tasks WHERE type = ? AND doc_ref_type = ? '
        'AND doc_ref_id = ? AND status NOT IN ({0}) '
        'ORDER BY created_at DESC LIMIT 1'.format(placeholders),
        [cfg['task_type'], CASE_ACTION_OBJECT, action_id,
         *TASK_TERMINAL_STATUSES])
    return str(rows[0]['id']) if rows else None


def create_for_action(ds: Any, action: Mapping[str, Any],
                      case: Mapping[str, Any],
                      actor: str = 'system') -> Optional[str]:
    """为已批准动作生成整改任务（幂等）；未启用配置返回 None。"""
    cfg = remediation_config()
    if not cfg:
        return None
    if not _tasks_table_ready(ds):
        return None
    action_id = str(action.get('id') or '')
    if not action_id:
        return None
    existing = _find_open_task(ds, cfg, action_id)
    if existing:
        return existing

    case_id = str(action.get('case_id') or case.get('id') or '')
    action_code = str(action.get('action_code') or '')
    detail = {
        'case_action_id': action_id,
        'case_id': case_id,
        'action_code': action_code,
        'executor_key': str(action.get('executor_key') or ''),
    }
    title = '{0} {1}/{2}'.format(
        cfg['title_prefix'], case.get('case_no') or case_id,
        action_code or action_id)
    task_id = uuid.uuid4().hex
    now = _now()
    row: Dict[str, Any] = {
        'id': task_id,
        'code': None,
        'title': title[:200],
        'description': '审批通过后自动生成的整改任务，完成后回写案例动作。',
        'type': cfg['task_type'],
        'status': 'ready',
        'priority': 'P1',
        'app_id': cfg['app_id'],
        'executor_type': cfg['executor_type'],
        'assign_policy': 'claim',
        'executor_config': json.dumps(detail, ensure_ascii=False),
        'inputs': json.dumps(dict(detail, id=action_id),
                             ensure_ascii=False),
        'attempt': 1,
        'doc_ref': action_id,
        'doc_ref_type': CASE_ACTION_OBJECT,
        'doc_ref_id': action_id,
        'created_by': actor or 'system',
        'created_at': now,
    }
    if action.get('due_at'):
        row['due_at'] = action.get('due_at')
    if _has_task_column(ds, 'updated_at'):
        row['updated_at'] = now
    row = _scoped_task_row(ds, row)
    columns = ', '.join(row.keys())
    values = ', '.join('?' * len(row))
    ds.execute(
        'INSERT INTO tasks ({0}) VALUES ({1})'.format(columns, values),
        list(row.values()))
    logger.info('[K10e] 动作 %s 生成整改任务 %s', action_id, task_id)
    return task_id


def _load_task(ds: Any, task_id: str) -> Optional[Dict[str, Any]]:
    sql = 'SELECT * FROM tasks WHERE id = ?'
    params: list = [task_id]
    if _has_task_column(ds, 'tenant_id'):
        sql += ' AND tenant_id = ?'
        params.append(int(current_tenant_id() or 1))
    rows = ds.query(sql, params)
    return dict(rows[0]) if rows else None


def complete(ds: Any, task_id: str, actor: str = '') -> Dict[str, Any]:
    """完成任务并回调动作执行（幂等；同事务）。"""
    task = _load_task(ds, task_id)
    if task is None:
        raise RemediationTaskError('CASE_ACTION_NOT_FOUND',
                                   '整改任务不存在: {0}'.format(task_id))
    if str(task.get('doc_ref_type') or '') != CASE_ACTION_OBJECT:
        raise RemediationTaskError(
            'CASE_ACTION_STATE_INVALID',
            '任务 {0} 不是案例整改任务'.format(task_id))

    try:
        inputs = json.loads(task.get('inputs') or '{}')
    except (TypeError, ValueError):
        inputs = {}
    action_id = str(inputs.get('case_action_id') or '')
    if not action_id:
        try:
            executor_cfg = json.loads(task.get('executor_config') or '{}')
        except (TypeError, ValueError):
            executor_cfg = {}
        action_id = str(executor_cfg.get('case_action_id') or '')
    if not action_id:
        raise RemediationTaskError(
            'CASE_ACTION_STATE_INVALID',
            '整改任务 {0} 缺少 case_action_id'.format(task_id))

    status = str(task.get('status') or '')
    if status == 'done':
        # 幂等：任务已完成，动作已执行则直接返回既有结果
        from meta.services.case_service import CaseService
        return {'task_id': task_id, 'task_status': 'done',
                'action': CaseService(ds).execute_action(action_id, actor=actor)}
    if status not in COMPLETABLE_STATUSES:
        raise RemediationTaskError(
            'CASE_ACTION_STATE_INVALID',
            '整改任务状态 {0!r} 不允许完成'.format(status))

    started = not ds.in_transaction
    if started:
        ds.begin_transaction()
    try:
        # [P3-2b] 完成写入走 CAS；动作名按当前状态映射到 task.yaml 的声明
        done_action = {
            'ready': 'task_ready_to_done',
            'claimed': 'task_claimed_to_done',
            'in_progress': 'task_in_progress_to_done',
        }[status]
        try:
            TransitionService(ds, 'task', 'tasks', updated_at_column=None).apply(
                done_action, task_id, from_state=status, to_state='done',
                extra_sets={'finished_at': _now(), 'updated_at': _now()})
        except TransitionConflict as error:
            raise RemediationTaskError(
                'CASE_ACTION_STATE_INVALID',
                '整改任务状态已被并发修改，请刷新后重试') from error
        record_task_event(
            ds, task_id=task_id, event_type='status_changed',
            from_status=status, to_status='done', actor=actor or 'system',
            actor_kind='human', reason='remediation_completed',
            doc_ref=task.get('doc_ref'), occurred_at=_now())
        from meta.services.case_service import CaseService
        action = CaseService(ds).execute_action(
            action_id, actor=actor, commit=False)
        if started:
            ds.commit()
    except Exception:
        if started:
            ds.rollback()
        raise
    return {'task_id': task_id, 'task_status': 'done', 'action': action}
