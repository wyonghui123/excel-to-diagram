# -*- coding: utf-8 -*-
"""工单状态常量（core 层，供拦截器 / 服务 / API 共用）。

[DTBO-04 2026-12-24] 状态全集 / 终态不再自持：唯一真源 = ``work_order.yaml``
顶层 ``states`` 目录，经 ``meta.generated.state_codes`` 生成后在此转出。
标量 ``WORK_ORDER_STATUS_*`` 保留为单值别名（非全集）。

``meta.services.work_order_service`` 从这里导入并保留既有 ``STATUS_*`` 名字，
避免 core 层反向依赖 services 层。
"""
from meta.generated.state_codes import TERMINAL_STATES, states_of

WORK_ORDER_STATUS_NEW = 'New'
WORK_ORDER_STATUS_IN_PROGRESS = 'In Progress'
WORK_ORDER_STATUS_WAITING = 'Waiting'
WORK_ORDER_STATUS_RESOLVED = 'Resolved'
WORK_ORDER_STATUS_CLOSED = 'Closed'
WORK_ORDER_STATUS_CANCELLED = 'Cancelled'

#: 全部合法状态（按 work_order.yaml states 目录声明顺序）
WORK_ORDER_STATUSES = states_of('work_order')

#: 终态：不再允许任何状态迁移（由 states 的 category=terminal 派生）
TERMINAL_STATUSES = TERMINAL_STATES.get('work_order', ())

#: 工序（work_order_operations.status）四态 —— 状态投影归约的唯一目标值
OPERATION_STATUS_PENDING = 'pending'
OPERATION_STATUS_RUNNING = 'running'
OPERATION_STATUS_COMPLETED = 'completed'
OPERATION_STATUS_CANCELLED = 'cancelled'

OPERATION_STATUSES = (
    OPERATION_STATUS_PENDING,
    OPERATION_STATUS_RUNNING,
    OPERATION_STATUS_COMPLETED,
    OPERATION_STATUS_CANCELLED,
)

#: 工序终态：关闭 / 技术完成前置校验视为已收口
OPERATION_TERMINAL_STATUSES = (
    OPERATION_STATUS_COMPLETED,
    OPERATION_STATUS_CANCELLED,
)
