# -*- coding: utf-8 -*-
"""变更事件词表（canonical vocabulary）——消息平台唯一词表入口。

事件是"已发生的事实"，统一使用过去式：

    created / updated / deleted / state_changed

历史遗留三套词表：
    - 发布端 `ManageService` 写 `create/update/delete`
    - `WebSocketManager` 订阅默认 `created/updated/deleted`
    - `AggregateRefreshHandler` 只认 `created/updated/deleted`
    - 旁路服务（work_order 等）直插 `state_change`
    - 文档写大写 `CREATE/UPDATE/DELETE`

本模块负责把任意别名归一为 canonical，落库 / 广播 / 聚合刷新 / 订阅匹配
全部使用归一后的值，避免继续扩散。
"""
from __future__ import annotations

import json
from typing import Any, Optional, Tuple

CREATED = 'created'
UPDATED = 'updated'
DELETED = 'deleted'
STATE_CHANGED = 'state_changed'

CANONICAL_EVENT_TYPES = (CREATED, UPDATED, DELETED, STATE_CHANGED)

#: 变更事件 / 收件箱的在线保留天数（归档任务按 retention_until 清理）。
#: 全平台唯一来源：发布写入、收件箱复用、归档审计均引用此处。
DEFAULT_RETENTION_DAYS = 365

#: 事件类型的中文展示名（webhook / 飞书 / 站内收件箱统一复用）。
#: action_required 是通知语义扩展（非 canonical 事件类型），仅用于文案。
EVENT_TYPE_LABELS = {
    CREATED: '新建',
    UPDATED: '更新',
    DELETED: '删除',
    STATE_CHANGED: '状态变更',
    'action_required': '待处理',
    # [S7 2026-11-21] 跨实例受理异常（仅展示名，不进 CANONICAL_EVENT_TYPES）
    'collab.inbound_exception': '跨实例受理异常',
    # [MDM-P1 2026-11-22] 出站校验不通过（仅展示名）
    'mdm.outbound_validation_failed': '出站校验未通过',
}

# 别名 → canonical。键统一小写后比较。
_ALIASES = {
    'create': CREATED,
    'created': CREATED,
    'update': UPDATED,
    'updated': UPDATED,
    'delete': DELETED,
    'deleted': DELETED,
    'state_change': STATE_CHANGED,
    'state_changed': STATE_CHANGED,
    'status_change': STATE_CHANGED,
    'status_changed': STATE_CHANGED,
}


def parse_subscription_types(raw: Any) -> Tuple[str, ...]:
    """解析订阅的 event_types 字段并归一（全平台唯一解析入口）。

    支持 JSON 数组、逗号分隔字符串、列表/元组；空值返回 ()。
    """
    if raw is None or raw == '':
        return ()
    if isinstance(raw, (list, tuple)):
        items: Any = raw
    elif isinstance(raw, str):
        text = raw.strip()
        try:
            parsed = json.loads(text)
            items = parsed if isinstance(parsed, list) else [parsed]
        except Exception:
            items = text.split(',')
    else:
        items = [raw]
    return tuple(t for t in (normalize(i) for i in items) if t)


def normalize(event_type: Any) -> Optional[str]:
    """把任意写法的事件类型归一为 canonical。

    未知值原样小写返回（保留可扩展性），空值返回 None。
    """
    if event_type is None:
        return None
    key = str(event_type).strip().lower()
    if not key:
        return None
    return _ALIASES.get(key, key)


def normalize_strict(event_type: Any) -> Optional[str]:
    """严格归一：未知值返回 None（用于用户输入边界，如订阅配置）。

    与 `normalize` 的区别：`normalize` 保留未知值以兼容内部发布方的可扩展性；
    用户可写的订阅词表必须收敛到 canonical，否则按未知词拒收。
    """
    value = normalize(event_type)
    return value if value in CANONICAL_EVENT_TYPES else None


def is_canonical(event_type: Any) -> bool:
    return normalize(event_type) in CANONICAL_EVENT_TYPES