# -*- coding: utf-8 -*-
"""[OD-P3 2026-12-18] 组织调整环境开关与日期/字段辅助（单一入口）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.5 / §3 P3-4

开关:
  · ORG_ADJUSTMENT_ENFORCED（默认 false）：false=旧写路径允许写 versioned 字段
    （记审计偏差，reconciliation 报告可查）；true=禁止直写 versioned 字段，
    变更唯一入口 OrgAdjustmentService。
  · ORG_ADJUSTMENT_READ_ONLY（默认 false）：true 时 OrgAdjustmentService 写方法拒绝
    （供切换窗口/只读巡检使用），抛 ORG_ADJUSTMENT_STATE_INVALID。
"""
from __future__ import annotations

import os
from datetime import date, datetime
from typing import Optional

from meta.core import org_domain
from meta.core.domain_error import DomainError

ENFORCED_ENV = 'ORG_ADJUSTMENT_ENFORCED'
READ_ONLY_ENV = 'ORG_ADJUSTMENT_READ_ONLY'

_TRUTHY = frozenset({'1', 'true', 'yes', 'on', 'enabled'})
_FALSY = frozenset({'0', 'false', 'no', 'off', 'disabled', ''})

WRITE_FORBIDDEN_CODE = 'ORG_VERSIONED_WRITE_FORBIDDEN'


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    return default


def is_enforced() -> bool:
    """versioned 字段直写是否已被封锁（默认关闭）。"""
    return _env_flag(ENFORCED_ENV, False)


def is_read_only() -> bool:
    """调整单服务是否处于只读模式（默认关闭）。"""
    return _env_flag(READ_ONLY_ENV, False)


def versioned_fields() -> tuple:
    """组织版本化字段闭集（来自 org_domain.yaml 策略，不复制词表）。"""
    return org_domain.get_versioned_fields()


def to_date(value, field_name: str = 'effective_date') -> date:
    """将 date/datetime/ISO 字符串归一为 date；非法值抛 ORG_ADJUSTMENT_ITEM_INVALID。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if len(text) >= 10:
            text = text[:10]
        try:
            return datetime.strptime(text, '%Y-%m-%d').date()
        except ValueError:
            pass
    raise DomainError(
        'ORG_ADJUSTMENT_ITEM_INVALID',
        '%s 非法日期: %r（期望 YYYY-MM-DD）' % (field_name, value), 422)


def iso_date(value, field_name: str = 'effective_date') -> str:
    return to_date(value, field_name).isoformat()


def today(as_of: Optional[object] = None) -> date:
    """生效判定基准日；as_of 缺省取系统当天。"""
    if as_of is None:
        return date.today()
    return to_date(as_of, 'as_of')


def is_effective(effective_date, as_of: Optional[object] = None) -> bool:
    """effective_date <= as_of（半开区间起点已到）。"""
    return to_date(effective_date) <= today(as_of)
