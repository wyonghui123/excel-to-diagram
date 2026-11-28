# -*- coding: utf-8 -*-
"""工单生命周期入口守卫 —— 状态只能由专用命令迁移。

拒绝面：``crud_update`` 写任何非当前状态；``crud_create`` 写非 New 初态。
放行面：同值回写（整单保存带原值）；``context.extra[INTERNAL_LIFECYCLE_KEY]``
内部放行标记（仅闭包服务等受信任内部调用写入）。

拓扑兜底仍由 ``state_machine_guard`` 负责（校验边是否合法），职责不重叠。
命令入口唯一真源 = ``meta.core.work_order_commands``，状态值唯一真源 =
``meta.core.work_order_status``，本模块不再手写端点映射。
"""

import logging
import uuid

from meta.core.asset_rule_codes import RULES, WO_STATUS_WRITE_FORBIDDEN
from meta.core.exceptions import StateMachineViolationError
from meta.core.interceptors.base import Interceptor
from meta.core.rule_trace import trace_rule
from meta.core.work_order_commands import command_for_state
from meta.core.work_order_status import WORK_ORDER_STATUS_NEW

logger = logging.getLogger(__name__)

OBJECT = 'work_order'
STATUS_FIELD = 'status'
#: 内部领域命令放行标记（仅闭包服务/受信任内部调用写入）
INTERNAL_LIFECYCLE_KEY = 'work_order.lifecycle.internal'


class WorkOrderLifecycleGuardInterceptor(Interceptor):
    """拦截通用创建/更新直接写状态字段。"""

    @property
    def priority(self) -> int:
        # 早于过程指令 / 批次 / 行守卫，拒绝非法入口后再做业务校验
        return 53

    def should_execute(self, context) -> bool:
        if getattr(context.meta_object, 'id', None) != OBJECT:
            return False
        if context.action not in ('crud_update', 'crud_create'):
            return False
        params = context.params if isinstance(context.params, dict) else {}
        return STATUS_FIELD in params

    def before_action(self, context) -> None:
        extra = getattr(context, 'extra', None) or {}
        if extra.get(INTERNAL_LIFECYCLE_KEY):
            return
        params = context.params if isinstance(context.params, dict) else {}
        target = str(params.get(STATUS_FIELD) or '').strip()

        if context.action == 'crud_create':
            if target in ('', WORK_ORDER_STATUS_NEW):
                return
            self._reject(context, target, None, action='create')
            return

        current = self._current_status(context)
        if current is not None and target == current:
            return
        self._reject(context, target, current, action='update')

    def _current_status(self, context):
        old = getattr(context, 'old_data', None)
        if isinstance(old, dict) and old.get(STATUS_FIELD):
            return str(old[STATUS_FIELD])
        object_id = getattr(context, 'object_id', None)
        if object_id is None:
            return None
        try:
            rows = context.data_source.query(
                'SELECT %s FROM work_orders WHERE id = ?' % STATUS_FIELD,
                [object_id])
            return str(rows[0][STATUS_FIELD]) if rows else None
        except Exception:  # noqa: BLE001 —— 读不到按「无法确认」保守拒绝
            logger.warning('读取工单当前状态失败: id=%s', object_id, exc_info=True)
            return None

    def _reject(self, context, target, current, action):
        rule = RULES[WO_STATUS_WRITE_FORBIDDEN]
        trace_id = getattr(context, 'trace_id', None) or uuid.uuid4().hex
        command = command_for_state(target)
        allowed_endpoint = (
            'POST /api/v1/work-orders/<id>%s' % command['endpoint']
            if command else None)
        detail = {
            'field_name': STATUS_FIELD,
            'rule': WO_STATUS_WRITE_FORBIDDEN,
            'message': rule['message'],
            'i18n_key': '',
            'params': {'status': target, 'current_status': current,
                       'action': action,
                       'allowed_endpoint': allowed_endpoint},
            'trace_id': trace_id,
        }
        try:  # fail-open：痕迹失败不影响拒绝
            trace_rule(
                context.data_source, trace_id=trace_id,
                rule_key=rule['rule_key'], object_type=OBJECT,
                object_id=getattr(context, 'object_id', None),
                decision='block', violation_code=WO_STATUS_WRITE_FORBIDDEN,
                inputs={'action': context.action, 'target_status': target,
                        'current_status': current},
                message=rule['message'], actor=getattr(context, 'user_name', None),
            )
        except Exception:  # noqa: BLE001
            logger.warning('写 WO_STATUS_WRITE_FORBIDDEN trace 失败', exc_info=True)
        raise StateMachineViolationError(message=rule['message'], details=[detail])

    def after_action(self, context) -> None:
        return None
