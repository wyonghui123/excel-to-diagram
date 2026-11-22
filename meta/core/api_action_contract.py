# -*- coding: utf-8 -*-
"""[DP-06 2026-11-22] API 动作声明契约检查。

YAML `actions:` 是对象的路由/动作声明（如 `inventory_adjustment_read`），
由 meta_api(798) 与路由生成器消费。这里只做声明层契约：

1. `id` 必填且全局（同一对象内）唯一；
2. `type: crud` 必须有合法 `method`，`path` 以 `/` 开头；
3. 其他类型（business / function）不强制 method/path。

不检查 handler 是否存在——业务动作由 `bo_action_registry` 注册，
与路由声明不是同一命名空间，强行关联会误报。
"""
from __future__ import annotations

from typing import Any, Iterable, List, Mapping, Tuple

HTTP_METHODS = frozenset({'GET', 'POST', 'PUT', 'PATCH', 'DELETE'})


def check_actions(actions: Iterable[Any]) -> List[Tuple[str, str]]:
    """返回 [(声明路径, 错误消息)]；无问题时返回空列表。"""
    problems: List[Tuple[str, str]] = []
    seen = set()
    for index, item in enumerate(actions or ()):
        path = 'actions[{0}]'.format(index)
        if not isinstance(item, Mapping):
            problems.append((path, '动作声明必须是对象'))
            continue
        action_id = str(item.get('id') or '').strip()
        if not action_id:
            problems.append((path, '动作声明缺少 id'))
            continue
        if action_id in seen:
            problems.append((path, '动作 id 重复: {0}'.format(action_id)))
        seen.add(action_id)

        action_type = str(item.get('type') or 'crud').strip().lower()
        if action_type != 'crud':
            continue
        method = str(item.get('method') or '').strip().upper()
        route = str(item.get('path') or '').strip()
        if method not in HTTP_METHODS:
            problems.append((path, '{0} 的 method 非法: {1}'.format(
                action_id, method or '(空)')))
        if not route.startswith('/'):
            problems.append((path, '{0} 的 path 必须以 / 开头'.format(action_id)))
    return problems
