# -*- coding: utf-8 -*-
"""[DP-02 2026-11-22] 声明式默认值推导。

YAML::

    defaults:
      - field: payment_term_id
        from: customer_sales_org          # 来源名，对应 RESOLVERS 注册表
        triggers: [customer_account_id, sales_org_id]
        only_if_empty: true               # 仅创建时生效

原则：
  1. Python 只保留“来源算法”（RESOLVERS），声明只描述“哪个字段 / 来自哪里 / 何时重算”；
  2. 未声明 `defaults` 的对象完全不受影响；
  3. 来源缺失或解析异常只记 WARNING，不阻断主流程。

更新语义（mode='update'）：
  - 无触发器字段变更 → 不动；
  - 用户显式传值 → 不动；
  - 现值仍等于旧默认值 → 用新默认值覆盖；
  - 现值已被改成其他值 → 不动。
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Mapping

logger = logging.getLogger(__name__)

#: 来源名 -> (payload, data_source) -> {field: value}
Resolver = Callable[[Mapping[str, Any], Any], Dict[str, Any]]
RESOLVERS: Dict[str, Resolver] = {}


def register_resolver(name: str) -> Callable[[Resolver], Resolver]:
    """注册一个默认值来源（领域算法保留在 Python）。"""
    def decorator(func: Resolver) -> Resolver:
        RESOLVERS[name] = func
        return func
    return decorator


def _declared(meta_obj: Any, group: str = '') -> List[Dict[str, Any]]:
    """取声明项；`group` 非空时只取同组声明（供守卫/服务分场景应用）。"""
    items: List[Dict[str, Any]] = []
    for item in (getattr(meta_obj, 'defaults', None) or ()):
        if not isinstance(item, Mapping) or not item.get('field'):
            continue
        if not item.get('from') and 'value' not in item:
            continue
        if str(item.get('group') or '') != (group or ''):
            continue
        items.append(item)
    return items


def _resolve_source(name: str, payload: Mapping[str, Any], data_source: Any,
                    cache: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    if name in cache:
        return cache[name]
    resolver = RESOLVERS.get(name)
    if resolver is None:
        logger.warning('[defaults] 未注册的来源: %s', name)
        cache[name] = {}
        return {}
    try:
        values = resolver(payload, data_source) or {}
    except Exception as exc:  # noqa: BLE001 - 默认值失败不应阻断单据
        logger.warning('[defaults] 来源 %s 解析失败: %s', name, exc)
        values = {}
    cache[name] = values
    return values


def apply_defaults(meta_obj: Any, payload: Mapping[str, Any], *,
                   current: Mapping[str, Any] = None, mode: str = 'create',
                   data_source: Any = None,
                   extra_context: Mapping[str, Any] = None,
                   group: str = '') -> Dict[str, Any]:
    """按声明补齐（create）或重算（update）默认值；返回新 dict，不修改入参。

    `extra_context` 只参与来源解析（如收发货的 `_source_order` /
    `_source_lines`），不会出现在返回值里，避免内部键被写库。
    `group` 只应用同组声明（默认空组 = 通用声明），供守卫按场景取默认值。
    """
    decls = _declared(meta_obj, group)
    if not decls:
        return dict(payload or {})

    out: Dict[str, Any] = dict(payload or {})
    current: Dict[str, Any] = dict(current or {})
    extra: Dict[str, Any] = dict(extra_context or {})
    cache: Dict[str, Dict[str, Any]] = {}

    for decl in decls:
        field = str(decl['field'])
        source = str(decl.get('from') or '')
        triggers = [str(item) for item in (decl.get('triggers') or ())]

        if mode == 'update':
            if decl.get('update', True) is False:
                continue  # 仅创建期推导（如汇率日期）
            if not source:
                continue  # 静态默认值只在创建期生效
            if triggers and not any(item in out for item in triggers):
                continue
            # 解析上下文 = 现值 + 本次改动（改动优先）：更新请求通常只带
            # 变更字段，若只用 out 解析会丢失 customer_account_id 等锚点。
            context = {**extra, **current, **out}
            new_values = _resolve_source(source, context, data_source, cache)
            old_values = _resolve_source(source, current, data_source, {})
            old_default = old_values.get(field)
            present = current.get(field)
            if field in out:
                continue  # 用户显式传值
            if present is not None and present != old_default:
                continue  # 已被改成非默认值
            # 解析为空时写 None（回退到账户级/控制参数/留空），与旧实现一致
            new_value = new_values.get(field)
            if present == new_value:
                continue
            out[field] = new_value
            continue

        # create
        if decl.get('only_if_empty', True) and out.get(field) not in (None, '', []):
            continue
        if not source:
            out[field] = decl.get('value')
            continue
        values = _resolve_source(source, {**extra, **out}, data_source, cache)
        if values.get(field) is not None:
            out[field] = values[field]

    return out
