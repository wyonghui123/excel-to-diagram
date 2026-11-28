# -*- coding: utf-8 -*-
"""工单生命周期入口守卫 —— 拒绝通用 PUT 裸写 Closed / Cancelled（P0-1）。

状态字段只读 + 专用命令：企业级 EAM（SAP PM / Maximo / Oracle EAM / IFS）
均要求状态迁移由领域命令驱动，副作用（退料校验、预留释放、成本定稿）
随命令在同一事务内执行。通用 BO 更新路径没有这些副作用，故在此拦截。

拓扑仍由 ``state_machine_guard`` 在通用路径兜底（校验边是否合法）；
本拦截器只负责入口收敛，职责不重叠。

放行通道：闭包服务直接走 data_source 写库，不经过 bo_framework；
若未来出现内部 BO 调用，使用 ``INTERNAL_LIFECYCLE_KEY`` 写入 context.extra。
"""

from meta.core.asset_rule_codes import RULES, WO_STATUS_WRITE_FORBIDDEN
from meta.core.exceptions import StateMachineViolationError
from meta.core.interceptors.base import Interceptor

OBJECT = 'work_order'
_GUARDED_STATUSES = ('Closed', 'Cancelled')
#: 内部领域命令放行标记（仅闭包服务/受信任内部调用写入）
INTERNAL_LIFECYCLE_KEY = 'work_order.lifecycle.internal'


class WorkOrderLifecycleGuardInterceptor(Interceptor):
    """拦截通用更新直接写终态。"""

    @property
    def priority(self) -> int:
        # 早于过程指令 / 批次 / 行守卫，拒绝非法入口后再做业务校验
        return 53

    def should_execute(self, context) -> bool:
        if getattr(context.meta_object, 'id', None) != OBJECT:
            return False
        if context.action != 'crud_update':
            return False
        params = context.params if isinstance(context.params, dict) else {}
        return params.get('status') in _GUARDED_STATUSES

    def before_action(self, context) -> None:
        extra = getattr(context, 'extra', None) or {}
        if extra.get(INTERNAL_LIFECYCLE_KEY):
            return
        params = context.params if isinstance(context.params, dict) else {}
        status = params.get('status')
        work_order_id = params.get('id')
        rule = RULES[WO_STATUS_WRITE_FORBIDDEN]
        raise StateMachineViolationError(
            message=rule['message'],
            details=[{
                'field_name': 'status',
                'rule': WO_STATUS_WRITE_FORBIDDEN,
                'message': (
                    f'不允许直接写入 status={status}；'
                    f'请调用 POST /api/v1/work-orders/{work_order_id}/close '
                    f'或 /cancel'
                ),
                'i18n_key': '',
                'params': {'status': status, 'violation_code': WO_STATUS_WRITE_FORBIDDEN},
            }],
        )

    def after_action(self, context) -> None:
        return None
