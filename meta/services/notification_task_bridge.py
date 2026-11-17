# -*- coding: utf-8 -*-
"""Task 桥接（P1-g / FR-13）。

两个方向的「消息中心 ↔ 任务中心」桥接，全部复用既有事实源：

正向（消息 → 任务）:
  站内消息声明 action_required 时，在 `notification_inbox` 落库后派生一条待办任务：
  - 任务 id 由 inbox id 确定性推导（uuid5），重复触发不会产生第二条任务；
  - 任务 `meta.inbox_id` / `inputs.inbox_id` 指向收件箱行，收件箱 `task_id` 回指任务；
  - 任何异常只记日志、返回 None（降级：消息照常展示，不阻塞投递）。

反向（任务 → 消息）:
  任务生命周期（SLA 越线 / 改派 / 完成）通过 `publish_task_event` 统一发布
  `change_events(object_type='task')`，与业务对象变更走同一条通知流水线；
  任务事件不写 task_inbox（任务中心自身视图不变），只产生消息中心收件。

单一事实:
  - 任务仍以 `tasks` 表为唯一真源，桥接只做「派生 + 互相引用」；
  - 收件箱未读数、消息列表仍由 notification_inbox 决定，任务数不参与未读计算。
"""

import json
import logging
import uuid
from datetime import datetime

logger = logging.getLogger(__name__)

TASK_TABLE = 'tasks'
INBOX_TABLE = 'notification_inbox'

#: 确定性任务 id 的命名空间（切勿修改，否则幂等失效）
TASK_ID_NAMESPACE = uuid.UUID('6c8f4e6a-2b1a-5c1e-9a3f-8f0f5b7a9d21')

DEFAULT_TASK_TYPE = 'approval'
DEFAULT_PRIORITY = 'P1'

TITLE_MAX = 200
DESCRIPTION_MAX = 2000


def inbox_task_id(inbox_id):
    """由 inbox id 推导确定性任务 id（重复触发幂等）。"""
    return uuid.uuid5(TASK_ID_NAMESPACE, 'notification_inbox:%s' % inbox_id).hex


def _loads(value, default):
    if isinstance(value, (dict, list)):
        return value
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _text(value, limit):
    text = '' if value is None else str(value)
    text = text.strip()
    return text[:limit] if len(text) > limit else text


class NotificationTaskBridge:
    """收件箱 ↔ 任务的双向桥接。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 正向：inbox → task
    # ------------------------------------------------------------------
    def create_task_for_inbox(self, inbox_id, task_type=DEFAULT_TASK_TYPE, actor='system'):
        """为收件箱行派生待办任务并回填 inbox.task_id。

        :returns: 任务 id；未派生（无 inbox / 降级失败）时返回 None
        """
        try:
            inbox_id = int(inbox_id)
        except (TypeError, ValueError):
            return None

        inbox = self.ds.find_by_id(INBOX_TABLE, inbox_id)
        if not inbox:
            logger.warning('[task-bridge] inbox 不存在: %s', inbox_id)
            return None
        if inbox.get('task_id'):
            return inbox['task_id']

        task_id = inbox_task_id(inbox_id)
        if self._task_exists(task_id):
            # 任务已派生但回填失败：补回填即可
            self._backfill(inbox_id, task_id)
            return task_id

        row = self._build_task(inbox, task_id, task_type, actor)
        try:
            self.ds.insert(TASK_TABLE, row)
        except Exception as exc:  # 唯一键冲突（并发）或任务表不可用
            logger.warning('[task-bridge] 任务写入失败 inbox=%s: %s', inbox_id, exc)
            if not self._task_exists(task_id):
                return None
        self._backfill(inbox_id, task_id)
        return task_id

    def _task_exists(self, task_id):
        try:
            return bool(self.ds.find_by_id(TASK_TABLE, task_id))
        except Exception:  # 任务表不可用（降级）
            return False

    def _build_task(self, inbox, task_id, task_type, actor):
        object_type = inbox.get('object_type') or ''
        object_id = inbox.get('object_id')
        user_id = inbox.get('user_id')
        payload = _loads(inbox.get('payload'), {})
        app_id = payload.get('app_id') if isinstance(payload, dict) else None
        meta = {
            'inbox_id': inbox.get('id'),
            'object_type': object_type,
            'object_id': object_id,
            'event_type': inbox.get('event_type'),
            'message_code': inbox.get('message_code'),
        }
        inputs = {
            'inbox_id': inbox.get('id'),
            'object_type': object_type,
            'object_id': object_id,
            'link': inbox.get('link'),
        }
        doc_ref = None
        if object_type and object_id not in (None, '', 0):
            doc_ref = '%s:%s' % (object_type, object_id)
        return {
            'id': task_id,
            'title': _text(inbox.get('title') or '待处理消息', TITLE_MAX),
            'description': _text(inbox.get('body'), DESCRIPTION_MAX),
            'type': task_type or DEFAULT_TASK_TYPE,
            'status': 'ready',
            'priority': DEFAULT_PRIORITY,
            'app_id': app_id,
            'executor_type': 'human',
            'executor_assignee': str(user_id) if user_id not in (None, '') else None,
            'assign_policy': 'direct',
            'inputs': json.dumps(inputs, ensure_ascii=False),
            'doc_ref': doc_ref,
            'doc_ref_type': object_type or None,
            'doc_ref_id': str(object_id) if object_id not in (None, '') else None,
            'meta': json.dumps(meta, ensure_ascii=False),
            'created_by': actor,
            'created_at': datetime.now().isoformat(timespec='seconds'),
            'attempt': 0,
        }

    def _backfill(self, inbox_id, task_id):
        try:
            self.ds.update(INBOX_TABLE, inbox_id, {'task_id': task_id})
        except Exception as exc:  # 回填失败不影响任务派生结果
            logger.warning('[task-bridge] inbox.task_id 回填失败 inbox=%s: %s', inbox_id, exc)

    # ------------------------------------------------------------------
    # 反向：task → change_event
    # ------------------------------------------------------------------
    def publish_task_event(self, task_id, event_type, payload=None,
                           changed_fields=None, idempotency_key=None):
        """发布 `change_events(object_type='task')`（force 跳过配置闸门）。

        object_id 用 0：tasks.id 是 uuid 字符串，数值列无法承载；任务 id 放在
        payload.task_id，收件箱链接也由 payload.link 提供（见 inbox 服务）。
        """
        if not task_id:
            return None
        body = dict(payload or {})
        body.setdefault('task_id', task_id)
        if 'link' not in body:
            body['link'] = '/system/task-management?task_id=%s' % task_id
        key = idempotency_key or 'task:%s:%s' % (task_id, event_type)
        try:
            from meta.services.change_notification_service import (
                ChangeEventRequest,
                ChangeNotificationService,
            )
            result = ChangeNotificationService(self.ds).publish_event(
                ChangeEventRequest(
                    object_type='task',
                    object_id=0,
                    event_type=event_type,
                    force=True,
                    payload=body,
                    changed_fields=changed_fields,
                    idempotency_key=key,
                )
            )
            return result.event_id if result and result.success else None
        except Exception as exc:  # 通知失败不影响任务状态流转
            logger.warning('[task-bridge] 任务事件发布失败 task=%s: %s', task_id, exc)
            return None
