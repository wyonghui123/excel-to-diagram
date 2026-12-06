# -*- coding: utf-8 -*-
"""外部用工分类复核任务生成（HCM P1-1）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.4 `classification_review`、§5.4 用工条件复核、§6.3 ⑦、§15.1 命令契约。

口径:
  · **定性结论不改写**：本模块只生成复核待办（统一 ``tasks`` 表，
    ``type='review'``），分类结论仍由人工复核后写 ``classification_reviews``。
  · **触发**：① 工作条件变化（seam / SOW / 费率 / 工期等字段变更）→
    ``condition_change``；② 复核到期 → ``renewal``；③ 从未复核 → ``new_engagement``。
  · **幂等**：同一外部人员存在在途复核任务（未 done/cancelled/skipped/dead）
    时不重复生成，返回 ``pending_task_exists``。
  · **状态投影**：仅 ``condition_change`` 触发时把 ``classification_status``
    置 ``pending_review``（旧定性可能失效）；到期提醒不否定既有定性（C8）。
  · 生成任务即发 ``external_worker.classification_review_due``，下游可提醒。
  · 每个租户独立扫描，调用方负责枚举租户；本模块不做跨租户聚合。
"""
import json
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.event_names import (
    EXTERNAL_WORKER_CLASSIFICATION_REVIEW_DUE,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)

WORKER_TABLE = 'external_workers'
TASK_TABLE = 'tasks'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'external_worker'

#: 仍需复核的在岗状态（离场后不再生成复核任务）
ACTIVE_WORKER_STATUSES = ('onboarding', 'active', 'offboarding')

#: classification_review.trigger_type 码表值
REVIEW_TRIGGER_TYPES = frozenset({
    'new_engagement', 'renewal', 'condition_change', 'random_audit',
})

#: 任务终态：命中即视为「无在途任务」，允许重新生成
CLOSED_TASK_STATUSES = frozenset({'done', 'cancelled', 'skipped', 'dead'})

TASK_TYPE = 'review'
DOC_REF_TYPE = 'external_worker'
TASK_DUE_DAYS = 7


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def _load_worker(ds, external_worker_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM external_workers WHERE id = ?',
        [external_worker_id], WORKER_TABLE)
    return rows[0] if rows else None


def _workers_by_engagement(ds, engagement_id) -> List[Dict[str, Any]]:
    return _tenant_scoped_query(
        ds,
        'SELECT * FROM external_workers WHERE engagement_id = ? '
        'ORDER BY id ASC',
        [engagement_id], WORKER_TABLE)


def _pending_review_task(ds, worker: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """返回该外部人员最近一条在途复核任务；无则返回 None。"""
    placeholders = ','.join('?' for _ in CLOSED_TASK_STATUSES)
    rows = _tenant_scoped_query(
        ds,
        'SELECT id, status FROM tasks WHERE tenant_id = ? AND type = ? '
        'AND doc_ref_type = ? AND doc_ref_id = ? '
        'AND status NOT IN (%s) ORDER BY created_at DESC, id DESC'
        % placeholders,
        [worker.get('tenant_id') or 1, TASK_TYPE, DOC_REF_TYPE,
         str(worker.get('id'))] + list(CLOSED_TASK_STATUSES),
        TASK_TABLE)
    return rows[0] if rows else None


def _insert_review_task(ds, worker: Dict[str, Any], trigger_type: str,
                        changed_fields: List[str], requested_by: str,
                        due_days: int) -> str:
    task_id = uuid.uuid4().hex
    now = datetime.now().isoformat(timespec='seconds')
    due_at = (date.today() + timedelta(days=due_days)).isoformat()
    worker_label = worker.get('external_worker_no') or worker.get('id')
    title = '外部用工分类复核（%s）' % worker_label
    description = '触发原因：%s；变更项：%s' % (
        trigger_type, ', '.join(changed_fields) if changed_fields else '-')
    inputs = json.dumps({
        'external_worker_id': worker.get('id'),
        'person_id': worker.get('person_id'),
        'engagement_id': worker.get('engagement_id'),
        'worker_category': worker.get('worker_category'),
        'trigger_type': trigger_type,
        'changed_fields': list(changed_fields),
    }, ensure_ascii=False)

    _tenant_scoped_execute(
        ds,
        'INSERT INTO tasks (id, tenant_id, title, description, type, status, '
        'priority, executor_type, assign_policy, due_at, inputs, doc_ref, '
        'doc_ref_type, doc_ref_id, created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [task_id, worker.get('tenant_id') or 1, title, description,
         TASK_TYPE, 'pending', 'P1', 'human', 'claim', due_at, inputs,
         str(worker.get('id')), DOC_REF_TYPE, str(worker.get('id')),
         requested_by, now, now],
        TASK_TABLE)
    return task_id


def _emit_review_due(ds, worker: Dict[str, Any], task_id: str,
                     trigger_type: str, changed_fields: List[str]) -> None:
    event_name = EXTERNAL_WORKER_CLASSIFICATION_REVIEW_DUE
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=event_name,
            entity=EVENT_ENTITY,
            trigger='event',
        ),
        entity_id=str(worker.get('id')),
        payload={
            'external_worker_id': worker.get('id'),
            'person_id': worker.get('person_id'),
            'worker_category': worker.get('worker_category'),
            'trigger_type': trigger_type,
            'changed_fields': list(changed_fields),
            'task_id': task_id,
        },
        transaction_id='external_worker_classification:%s:%s'
                       % (task_id, trigger_type),
        dedupe_key=build_dedupe_key(
            event_name, EVENT_ENTITY, worker.get('id'), task_id),
    )


def request_classification_review(
        data_source, external_worker_id, *,
        trigger_type: str = 'condition_change',
        changed_fields: Optional[List[str]] = None,
        requested_by: str = 'system',
        due_days: int = TASK_DUE_DAYS) -> Dict[str, Any]:
    """为单个外部人员生成分类复核待办（幂等）。

    Args:
        data_source: 具备 ``query``/``execute`` 的数据源。
        external_worker_id: ``external_workers.id``。
        trigger_type: ``new_engagement / renewal / condition_change / random_audit``。
        changed_fields: 触发变更的字段名列表（写入任务输入）。
        requested_by: 请求人（任务 created_by）。
        due_days: 复核截止天数。

    Returns:
        ``{'external_worker_id', 'trigger_type', 'task_id', 'created',
        'reason', 'status_changed'}``；``reason`` 仅在未创建时有值。
    """
    if trigger_type not in REVIEW_TRIGGER_TYPES:
        raise ValueError('未知的复核触发类型: %s' % trigger_type)
    fields = [str(f) for f in (changed_fields or [])]

    worker = _load_worker(data_source, external_worker_id)
    if worker is None:
        raise ValueError('外部人员不存在: %s' % external_worker_id)

    result = {
        'external_worker_id': worker.get('id'),
        'trigger_type': trigger_type,
        'task_id': None,
        'created': False,
        'reason': None,
        'status_changed': False,
    }
    if worker.get('status') not in ACTIVE_WORKER_STATUSES:
        result['reason'] = 'worker_not_active'
        return result

    pending = _pending_review_task(data_source, worker)
    if pending is not None:
        result['task_id'] = pending.get('id')
        result['reason'] = 'pending_task_exists'
        return result

    task_id = _insert_review_task(
        data_source, worker, trigger_type, fields, requested_by, due_days)

    status_changed = False
    if (trigger_type == 'condition_change'
            and worker.get('classification_status') != 'pending_review'):
        _tenant_scoped_execute(
            data_source,
            'UPDATE external_workers SET classification_status = ?, '
            'updated_at = ? WHERE id = ? AND tenant_id = ?',
            ['pending_review',
             datetime.now().isoformat(timespec='seconds'),
             worker.get('id'), worker.get('tenant_id') or 1],
            WORKER_TABLE)
        status_changed = True

    _emit_review_due(data_source, worker, task_id, trigger_type, fields)

    result.update({
        'task_id': task_id,
        'created': True,
        'status_changed': status_changed,
    })
    return result


def handle_work_condition_change(
        data_source, *,
        external_worker_id=None, engagement_id=None,
        changed_fields: Optional[List[str]] = None,
        requested_by: str = 'system') -> Dict[str, Any]:
    """工作条件变化入口：按人员或用工单批量生成复核待办。

    调用方（用工单 / engagement 变更路径）在字段实际发生变化后调用；
    本函数负责定位受影响的外部人员并逐人生成任务（幂等）。
    """
    if external_worker_id in (None, '') and engagement_id in (None, ''):
        raise ValueError('external_worker_id 与 engagement_id 至少提供一个')

    if external_worker_id not in (None, ''):
        worker = _load_worker(data_source, external_worker_id)
        workers = [worker] if worker else []
    else:
        workers = _workers_by_engagement(data_source, engagement_id)

    created, skipped, task_ids, details = 0, 0, [], []
    for worker in workers:
        outcome = request_classification_review(
            data_source, worker.get('id'),
            trigger_type='condition_change',
            changed_fields=changed_fields,
            requested_by=requested_by)
        details.append(outcome)
        if outcome['created']:
            created += 1
            task_ids.append(outcome['task_id'])
        else:
            skipped += 1

    return {
        'requested': created,
        'skipped': skipped,
        'task_ids': task_ids,
        'results': details,
    }


def scan_due_reviews(
        data_source, *, tenant_id: int,
        as_of: Optional[str] = None,
        requested_by: str = 'system') -> Dict[str, Any]:
    """扫描单租户到期 / 从未复核的外部人员并生成复核待办。

    ``classification_review_date`` 为空 → ``new_engagement``；
    已过期 → ``renewal``；未到期不生成。单人员异常不阻断其余。
    """
    as_of_date = _parse_date(as_of) or date.today()
    placeholders = ','.join('?' for _ in ACTIVE_WORKER_STATUSES)
    rows = _tenant_scoped_query(
        data_source,
        'SELECT * FROM external_workers WHERE tenant_id = ? '
        'AND status IN (%s) ORDER BY id ASC' % placeholders,
        [tenant_id] + list(ACTIVE_WORKER_STATUSES),
        WORKER_TABLE)

    created, skipped, task_ids, failed = 0, 0, [], []
    for worker in rows:
        review_date = _parse_date(worker.get('classification_review_date'))
        if review_date is None:
            trigger_type = 'new_engagement'
        elif review_date <= as_of_date:
            trigger_type = 'renewal'
        else:
            continue
        try:
            outcome = request_classification_review(
                data_source, worker.get('id'),
                trigger_type=trigger_type, requested_by=requested_by)
        except Exception as exc:  # 单人员失败不阻断其余人员
            failed.append('%s:%s' % (worker.get('id'), exc.__class__.__name__))
            continue
        if outcome['created']:
            created += 1
            task_ids.append(outcome['task_id'])
        else:
            skipped += 1

    return {
        'tenant_id': tenant_id,
        'as_of': as_of_date.isoformat(),
        'scanned': len(rows),
        'created': created,
        'skipped': skipped,
        'task_ids': task_ids,
        'failed_workers': failed,
    }
