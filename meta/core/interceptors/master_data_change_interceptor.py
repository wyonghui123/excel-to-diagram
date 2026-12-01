# -*- coding: utf-8 -*-
"""主数据关键字段变更拦截器 —— 发布 ``masterdata.changed.v1``。

FR-006：仅对 ``MASTER_DATA_KEY_FIELDS`` 中声明的对象、且关键字段真的变化时
发布事件；其余对象 / 动作零开销短路。发布失败 fail-open（不阻断业务写入），
与 ``ChangeEventInterceptor`` 同口径。
"""

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from meta.core.interceptors.base import Interceptor
from meta.services.master_data_change_service import (
    MASTER_DATA_KEY_FIELDS,
    changed_key_fields,
    publish_masterdata_changed,
)

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

_GUARDED_ACTIONS = ('crud_create', 'crud_update')


class MasterDataChangeInterceptor(Interceptor):
    """主数据关键字段变更 → masterdata.changed.v1（P91）。"""

    @property
    def priority(self) -> int:
        return 91

    def should_execute(self, context: 'ActionContext') -> bool:
        if getattr(context.meta_object, 'id', None) not in MASTER_DATA_KEY_FIELDS:
            return False
        return context.action in _GUARDED_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        pass

    def after_action(self, context: 'ActionContext') -> None:
        from meta.core.interceptors.outbox_interceptor import OutboxInterceptor

        entity = context.meta_object.id
        old_data = dict(context.old_data or {})
        new_data = dict(context.new_data or {}) or OutboxInterceptor._load_row(context)
        changed = changed_key_fields(entity, old_data, new_data)
        if not changed:
            return

        version = str(new_data.get('version') or new_data.get('updated_at')
                      or new_data.get('created_at') or '')
        if not version:
            version = datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')

        try:
            publish_masterdata_changed(
                context.data_source, entity, context.object_id, version,
                changed,
                org_id=new_data.get('org_id'),
                old_values={f: old_data.get(f) for f in changed},
                new_values={f: new_data.get(f) for f in changed},
            )
        except Exception:  # noqa: BLE001 - 事件发布 fail-open
            logger.exception('[masterdata.changed] 发布失败 entity=%s id=%s',
                             entity, context.object_id)