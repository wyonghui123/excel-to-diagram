# -*- coding: utf-8 -*-
"""跨实例协作运维作业处理器（S8）。

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-roadmap-2026-11-22.md §2
"""

from __future__ import annotations

import logging

from meta.core.task_handler import TaskHandler, TaskResult

logger = logging.getLogger(__name__)


class CollabHoldExpireHandler(TaskHandler):
    """入站暂存过期扫描：holding → expired，并写 hold_expired 异常事件。"""

    def execute(self, params, context):
        try:
            from meta.core import collab_hold

            data_source = context.get('data_source')
            result = collab_hold.expire(data_source)
            return TaskResult(success=True, data=result)
        except Exception as exc:  # noqa: BLE001 - 由调度器统一记账
            logger.exception('[collab_hold] 过期扫描失败')
            return TaskResult(success=False, error=str(exc))
