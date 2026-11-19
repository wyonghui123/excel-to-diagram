# -*- coding: utf-8 -*-
"""平台级（跨租户）权限码单一真源。

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §13.2 / 决策 17

命名: ``platform.<域>.<动作>``。平台级动作只授予平台运维（``'*'`` 或显式
授权），普通租户管理员默认不持有；租户内动作仍走 ``{bo}:{action}``。

本期只有 ``platform.tenant.switch`` 有执行点（切换会话租户）。
``platform.tenant.read`` / ``platform.tenant.manage`` 待平台控制台
（T4.15）落地时在本模块追加，并同步 ``PLATFORM_PERMISSIONS`` 与播种迁移。
"""

from __future__ import annotations

PLATFORM_PERMISSION_PREFIX = 'platform.'

#: 切换当前会话租户（POST /api/v1/session/tenant）
TENANT_SWITCH = 'platform.tenant.switch'

#: 需播种到 permissions 表的平台级权限码（迁移与测试共用）
PLATFORM_PERMISSIONS = (
    (TENANT_SWITCH, '平台运维切换当前会话租户'),
)


def is_platform_permission(code: str) -> bool:
    """是否为平台级权限码（命名空间判断，不查库）。"""
    return isinstance(code, str) and code.startswith(PLATFORM_PERMISSION_PREFIX)


def has_platform_permission(permissions, code: str) -> bool:
    """判断权限集合是否持有指定平台级权限（``'*'`` 通配或显式授权）。

    刻意不委托 ``permission_gate.evaluate_code``：后者受
    ``PLATFORM_PERMISSION_GATE=shadow/off`` 影响，而租户切换属于安全边界
    动作，必须严格判定，不能被影子/关闭模式放行。
    """
    if not permissions or not code:
        return False
    return '*' in permissions or code in permissions
