# -*- coding: utf-8 -*-
"""CAP-22 变更事件发射器。

工单 / 履约单等各自手写同构的 `_append_change_event`
（构造 `ChangeEventRequest` → `ChangeNotificationService.publish_event` → 异常 fail-open）
统一由本发射器承担，避免两份实现漂移。

约束：事件底座不可用时只写 WARNING，绝不阻断业务写入（fail-open）。
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


class ChangeEventEmitter:
    """按 object_type 发射 change_events（委托 ChangeNotificationService）。"""

    def __init__(self, ds: Any, object_type: str,
                 *, logger_: Optional[logging.Logger] = None):
        self.ds = ds
        self.object_type = object_type
        self.logger = logger_ or logger

    def emit(self, object_id: Any, event_type: str,
             changes: Dict[str, Any]) -> bool:
        """changes: {字段: (旧值, 新值)}；返回是否发布成功（失败不抛出）。"""
        try:
            from meta.services.change_notification_service import (
                ChangeEventRequest, ChangeNotificationService,
            )
            ChangeNotificationService(self.ds).publish_event(ChangeEventRequest(
                object_type=self.object_type,
                object_id=int(object_id),
                event_type=event_type,
                old_data={k: v[0] for k, v in changes.items()},
                new_data={k: v[1] for k, v in changes.items()},
                changed_fields=list(changes.keys()),
                force=True,
            ))
            return True
        except Exception as error:  # noqa: BLE001 - fail-open：事件失败不阻断业务
            self.logger.warning('[%s] 写入 change_event 失败: %s',
                                self.object_type, error)
            return False