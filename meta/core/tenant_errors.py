# -*- coding: utf-8 -*-
"""租户隔离安全异常（SSOT）。

全部继承 ``BaseException``：业务代码大量使用 ``except Exception``，安全边界错误
不允许被静默吞掉（spec-tenant-defense-hardening-2026-12-23 §0 / WP1）。
"""

from __future__ import annotations


class TenantEnforcementError(BaseException):
    """租户强制隔离错误基类。"""


class TenantRewriteError(TenantEnforcementError):
    """SQL 无法安全改写（解析失败 / 多语句 / 未登记表 / INSERT 无列名等）。"""


class TenantContextMissingError(TenantEnforcementError):
    """缺少显式租户上下文。"""


class TenantScopeProbeError(TenantEnforcementError):
    """租户列探测失败（不能静默按「无列」处理）。"""


class TenantScopeMisuseError(TenantEnforcementError):
    """误用租户作用域 helper（非租户表 / 关闭强制 / 旧库缺列等）。"""
