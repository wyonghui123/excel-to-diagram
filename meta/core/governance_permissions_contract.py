# -*- coding: utf-8 -*-
"""治理控制面权限码/角色单源契约（TG-0.4 / PR-0.3）。

边界（spec-saas-transport-agent-governance §5.6/§17.10 D-04）：
  · 唯一登记治理新增最小权限码与专用角色映射；权限种子迁移与路由装饰器
    在 Phase 1 只读引用本 owner，不在服务/API 散落硬编码字面量；
  · 读/写复用既有 rule_center:read / rule_center:write，不建第二权限体系；
  · 不读写 DB、不写种子；审批职责分离/Agent 不可审批仍由服务层硬校验。
"""
from __future__ import annotations

from typing import Any, Dict, Mapping, Tuple

GOVERNANCE_PERMISSIONS_OWNER = (
    'meta/core/governance_permissions_contract.py')

#: 治理新增最小权限码（建议采纳口径，Phase 1 migrations 种子单源登记）
GOVERNANCE_PERMISSION_CODES: Tuple[str, ...] = (
    'governance:approve',
    'governance:admin',
    'registry:publish',
)
#: 复用的既有权限码（不新增平行体系）
REUSED_PERMISSION_CODES: Tuple[str, ...] = (
    'rule_center:read',
    'rule_center:write',
)
#: 具名常量（路由装饰器/服务只读引用 owner，不散落硬编码字面量）
PERMISSION_RULE_CENTER_READ = 'rule_center:read'
PERMISSION_RULE_CENTER_WRITE = 'rule_center:write'
PERMISSION_GOVERNANCE_APPROVE = 'governance:approve'
PERMISSION_GOVERNANCE_ADMIN = 'governance:admin'
PERMISSION_REGISTRY_PUBLISH = 'registry:publish'
#: 专用角色 → 权限码映射（不默认授予默认开发者/rule_center:write 持有者）
GOVERNANCE_ROLE_PERMISSIONS: Dict[str, Tuple[str, ...]] = {
    'release_approver': ('governance:approve',),
}
#: 角色说明（种子/文档复用）
GOVERNANCE_ROLE_DESCRIPTIONS: Dict[str, str] = {
    'release_approver': '发布审批人（独立于变更申请/执行人）',
}


class GovernancePermissionError(ValueError):
    """权限契约错误。"""

    def __init__(self, code: str, message: str):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message


def all_governance_permission_codes() -> Tuple[str, ...]:
    """返回治理相关权限码全集（新增 + 复用）。"""
    return GOVERNANCE_PERMISSION_CODES + REUSED_PERMISSION_CODES


def is_governance_permission(code: Any) -> bool:
    return str(code or '').strip() in all_governance_permission_codes()


def validate_permission_code(code: Any) -> str:
    """校验权限码属于登记集合（未知 fail-closed）。"""
    text = str(code or '').strip()
    if text not in all_governance_permission_codes():
        raise GovernancePermissionError(
            'GOVERNANCE_PERMISSION_UNKNOWN',
            '未登记的治理权限码: %r' % (code,))
    return text


def validate_role_permissions(role: str, codes: Any) -> Tuple[str, ...]:
    """校验角色仅能授予其登记权限码（不默认扩权）。"""
    role_key = str(role or '').strip()
    allowed = GOVERNANCE_ROLE_PERMISSIONS.get(role_key)
    if allowed is None:
        raise GovernancePermissionError(
            'GOVERNANCE_ROLE_UNKNOWN', '未登记的治理角色: %r' % (role,))
    if isinstance(codes, str):
        codes = (codes,)
    if not isinstance(codes, (list, tuple)):
        raise GovernancePermissionError(
            'GOVERNANCE_ROLE_INVALID', '权限码必须为列表')
    normalized = tuple(str(item or '').strip() for item in codes)
    for code in normalized:
        validate_permission_code(code)
    extra = [code for code in normalized if code not in allowed]
    if extra:
        raise GovernancePermissionError(
            'GOVERNANCE_ROLE_ESCALATION',
            '角色 %s 不得授予未登记权限: %s' % (role_key, ','.join(extra)))
    return normalized


__all__ = [
    'GOVERNANCE_PERMISSIONS_OWNER',
    'GOVERNANCE_PERMISSION_CODES',
    'REUSED_PERMISSION_CODES',
    'GOVERNANCE_ROLE_PERMISSIONS',
    'GOVERNANCE_ROLE_DESCRIPTIONS',
    'GovernancePermissionError',
    'all_governance_permission_codes',
    'is_governance_permission',
    'validate_permission_code',
    'validate_role_permissions',
]
