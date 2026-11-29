# -*- coding: utf-8 -*-
"""工单命令单一注册表 —— api / 拦截器 / bo_api.transitionInfo 共用。

纯数据模块：只依赖 ``work_order_status``，不得 import services / api，
避免 core → services 反向依赖。

字段口径:
  · action: 状态机 ``apply_state`` 使用的动作名；
  · endpoint: 相对 ``/api/v1/work-orders/{id}`` 的专用命令路径；
  · from_states: 允许执行该命令的当前状态；
  · to_state: 迁移后的目标状态。
"""

from meta.core.work_order_status import (
    WORK_ORDER_STATUS_CANCELLED,
    WORK_ORDER_STATUS_CLOSED,
    WORK_ORDER_STATUS_IN_PROGRESS,
    WORK_ORDER_STATUS_NEW,
    WORK_ORDER_STATUS_RESOLVED,
    WORK_ORDER_STATUS_WAITING,
)

WORK_ORDER_COMMANDS = {
    'accept_work_order': {
        'action': 'accept',
        'endpoint': '/start',
        'from_states': (WORK_ORDER_STATUS_NEW,),
        'to_state': WORK_ORDER_STATUS_IN_PROGRESS,
    },
    'hold_work_order': {
        'action': 'hold',
        'endpoint': '/hold',
        'from_states': (WORK_ORDER_STATUS_IN_PROGRESS,),
        'to_state': WORK_ORDER_STATUS_WAITING,
    },
    'resume_work_order': {
        'action': 'resume',
        'endpoint': '/resume',
        'from_states': (WORK_ORDER_STATUS_WAITING,),
        'to_state': WORK_ORDER_STATUS_IN_PROGRESS,
    },
    'resolve_work_order': {
        'action': 'resolve',
        'endpoint': '/resolve',
        'from_states': (WORK_ORDER_STATUS_NEW, WORK_ORDER_STATUS_IN_PROGRESS,
                        WORK_ORDER_STATUS_WAITING),
        'to_state': WORK_ORDER_STATUS_RESOLVED,
    },
    'close_work_order': {
        'action': 'close',
        'endpoint': '/close',
        'from_states': (WORK_ORDER_STATUS_RESOLVED,),
        'to_state': WORK_ORDER_STATUS_CLOSED,
    },
    'cancel_work_order': {
        'action': 'cancel',
        'endpoint': '/cancel',
        'from_states': (WORK_ORDER_STATUS_NEW, WORK_ORDER_STATUS_IN_PROGRESS,
                        WORK_ORDER_STATUS_WAITING),
        'to_state': WORK_ORDER_STATUS_CANCELLED,
    },
}


def command_for_state(state):
    """按目标状态反查命令（拦截器错误提示用）；未知状态返回 None。"""
    for command in WORK_ORDER_COMMANDS.values():
        if command['to_state'] == state:
            return command
    return None
