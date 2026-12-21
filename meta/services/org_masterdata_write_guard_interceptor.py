# -*- coding: utf-8 -*-
"""[OD-P2/P4 2026-12-18] 组织层级定义 / 组织角色分派通用 CRUD 写守卫。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.4 / §2.6 / §2.11.3

口径:
  · 元数据 generic_api_mode=read_only 已在 HTTP 层关闭通用写，本守卫兜底拦内部
    通用 CRUD 路径（rules / 通用动作 / 其他框架调用）；
  · 唯一写手：org_hierarchy_def → OrgHierarchyService；
    org_role_assignment → OrgRoleService；
  · 业务动作（org_hierarchy_def.* / org_role_assignment.*）不受本守卫影响。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from meta.core.interceptors.base import Interceptor
from meta.core.interceptors.permission_interceptor import PermissionDenied

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

GUARDED_OBJECTS = frozenset(('org_hierarchy_def', 'org_role_assignment'))
_MUTATING_ACTIONS = (
    'crud_create', 'crud_update', 'crud_delete',
    'crud_batch_create', 'crud_batch_update', 'crud_batch_delete',
    'crud_import', 'crud_upsert',
)


class OrgMasterDataWriteForbidden(PermissionDenied):
    code = 'ORG_MASTERDATA_WRITE_FORBIDDEN'
    status_code = 422


class OrgMasterDataWriteGuardInterceptor(Interceptor):
    """拦截通用 CRUD 对层级定义 / 角色分派的直写。"""

    @property
    def priority(self) -> int:
        return 13

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_object = getattr(context, 'meta_object', None)
        object_id = getattr(meta_object, 'id', None)
        if object_id not in GUARDED_OBJECTS:
            return False
        return getattr(context, 'action', None) in _MUTATING_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        object_id = getattr(getattr(context, 'meta_object', None), 'id', None)
        raise OrgMasterDataWriteForbidden(
            '对象 %s 禁止通用 CRUD 写入，请使用 service 动作'
            '（OrgHierarchyService / OrgRoleService）' % object_id)

    def after_action(self, context: 'ActionContext') -> None:
        pass
