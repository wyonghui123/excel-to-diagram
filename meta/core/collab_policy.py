# -*- coding: utf-8 -*-
"""连接级入站协议参数（S7.A）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §12.18 连接级入站协议参数

单一事实:
- 闭集与默认值只在本模块定义一次（``DEFAULTS`` / ``ACTIONS`` / ``LINES``）；
- 保存期校验与运行期解析共用同一份闭集，YAML 描述与规范只引用、不另写实现；
- 纯函数、无 DB 依赖；对象是否 ``exchangeable`` / 是否有行子表一律查元数据。

S8 增量: ``hold`` 已纳入闭集（暂存原始报文，人工重放/丢弃/过期，见
``meta/core/collab_hold.py``）；``ack`` / ``on_stale`` / ``on_conflict`` 仍不在
闭集内，出现即视为非法值（与其提前留空开关，不如明确拒绝）。
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Mapping, Optional

logger = logging.getLogger(__name__)

#: 兜底键：未精确匹配的对象回落到该条策略
WILDCARD = '*'

#: 协议参数闭集
ACTIONS = ('accept', 'reject', 'hold')
LINES = ('require', 'optional', 'forbid')
POLICY_KEYS = frozenset({'action', 'overwrite', 'lines'})

#: 默认值唯一真源（保存时不回填，读取时合并）
DEFAULTS: Dict[str, Any] = {'overwrite': True}


class InboundPolicyError(ValueError):
    """入站策略非法（保存期由连接服务映射 400 inbound_policy_invalid）。"""


def load(policy: Any) -> Optional[Dict[str, Any]]:
    """把 DB / 入参中的策略统一为 dict；空值返回 ``None``。

    非 JSON 对象 → 抛 :class:`InboundPolicyError`（保存期用）。
    """
    if policy is None:
        return None
    if isinstance(policy, str):
        raw = policy.strip()
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise InboundPolicyError('inbound_policy 必须是合法 JSON')
    else:
        parsed = policy
    if not isinstance(parsed, Mapping):
        raise InboundPolicyError('inbound_policy 必须是 JSON 对象')
    parsed = dict(parsed)
    return parsed or None


def _scope_list(exchange_scope: Any) -> list:
    """连接对象范围（list 或 JSON 字符串）；空 = 不限定。"""
    if not exchange_scope:
        return []
    if isinstance(exchange_scope, str):
        try:
            parsed = json.loads(exchange_scope)
        except ValueError:
            return []
    else:
        parsed = exchange_scope
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if str(item).strip()]


def _meta_object(object_type: str):
    from meta import get_meta_object

    return get_meta_object(object_type)


def _has_line_object(meta_object) -> bool:
    profile = getattr(meta_object, 'document_profile', None)
    return bool(str(getattr(profile, 'line_object', '') or ''))


def validate(policy: Any, exchange_scope: Any = None) -> Optional[Dict[str, Any]]:
    """保存期校验：返回原策略 dict（不回填默认值）；非法抛 InboundPolicyError。"""
    parsed = load(policy)
    if parsed is None:
        return None

    # 非空策略必须含 "*" 兜底：禁止隐式默认
    if WILDCARD not in parsed:
        raise InboundPolicyError(
            'inbound_policy 非空时必须包含 "*" 兜底策略')

    scope = _scope_list(exchange_scope)
    for key, entry in parsed.items():
        if key != WILDCARD:
            meta_object = _meta_object(key)
            if meta_object is None:
                raise InboundPolicyError(
                    'inbound_policy 未知对象: %s' % key)
            if not getattr(meta_object, 'exchangeable', False):
                raise InboundPolicyError(
                    'inbound_policy 对象未声明 exchangeable: %s' % key)
            if scope and key not in scope:
                raise InboundPolicyError(
                    'inbound_policy 对象超出 exchange_scope 范围: %s' % key)

        if not isinstance(entry, Mapping):
            raise InboundPolicyError(
                'inbound_policy[%s] 必须是 JSON 对象' % key)
        unknown = set(entry) - POLICY_KEYS
        if unknown:
            raise InboundPolicyError(
                'inbound_policy[%s] 含未知键: %s'
                % (key, ', '.join(sorted(unknown))))

        action = entry.get('action')
        if action not in ACTIONS:
            raise InboundPolicyError(
                'inbound_policy[%s].action 取值必须是 %s，当前 %r'
                % (key, '/'.join(ACTIONS), action))

        if 'overwrite' in entry and not isinstance(entry['overwrite'], bool):
            raise InboundPolicyError(
                'inbound_policy[%s].overwrite 必须是布尔值' % key)

        if 'lines' in entry:
            lines = entry['lines']
            if lines not in LINES:
                raise InboundPolicyError(
                    'inbound_policy[%s].lines 取值必须是 %s，当前 %r'
                    % (key, '/'.join(LINES), lines))
            if key == WILDCARD:
                raise InboundPolicyError(
                    'inbound_policy["*"] 不允许声明 lines（行子表要求必须按对象声明）')
            if lines == 'require':
                meta_object = _meta_object(key)
                if meta_object is None or not _has_line_object(meta_object):
                    raise InboundPolicyError(
                        'inbound_policy[%s].lines=require 但对象未声明 '
                        'document.line_object' % key)

    return parsed


def resolve(policy: Any, object_type: str) -> Optional[Dict[str, Any]]:
    """运行期解析：先精确对象、再回落 ``"*"``；未配置返回 ``None``。

    与保存期不同，这里**不抛错**：DB 中若存在异常配置，按「未配置」处理，
    回溯到 S6 判定，避免一条脏配置让整条入站链路不可用。
    """
    try:
        parsed = load(policy)
    except InboundPolicyError as exc:
        logger.warning('[collab_policy] 忽略非法入站策略: %s', exc)
        return None
    if not parsed:
        return None

    entry = parsed.get(str(object_type or ''))
    if entry is None:
        entry = parsed.get(WILDCARD)
    if not isinstance(entry, Mapping):
        return None

    merged = dict(DEFAULTS)
    merged.update(entry)
    return merged
