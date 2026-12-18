# -*- coding: utf-8 -*-
"""[OD-P1 2026-12-18] 组织分类直写守卫（拦截通用 CRUD 直改 org_kind/org_subtype/org_type）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.2 / §2.3
写入口仅 OrgClassificationService（OrgService/OrgFunctionService 委托）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from meta.core.interceptors.base import Interceptor
from meta.core.interceptors.permission_interceptor import PermissionDenied

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

ORGANIZATION_OBJECT = 'org'
_CLASSIFICATION_FIELDS = ('org_kind', 'org_subtype', 'org_type')
_MUTATING_ACTIONS = ('crud_create', 'crud_update')


class OrgClassificationWriteForbidden(PermissionDenied):
    code = 'ORG_CLASSIFICATION_WRITE_FORBIDDEN'
    status_code = 422


class OrgClassificationGuardInterceptor(Interceptor):
    """拦截通用 CRUD 对组织分类字段的直接写入。"""

    @property
    def priority(self) -> int:
        # 早于 PersistenceInterceptor(95) / 字段只读剥离，保证在写前拒绝
        return 12

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_object = getattr(context, 'meta_object', None)
        if getattr(meta_object, 'id', None) != ORGANIZATION_OBJECT:
            return False
        return getattr(context, 'action', None) in _MUTATING_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        params = dict(getattr(context, 'params', None) or {})
        provided = [f for f in _CLASSIFICATION_FIELDS if f in params]
        if not provided:
            return
        if context.action == 'crud_update':
            old = getattr(context, 'old_data', None) or {}
            changed = [f for f in provided
                       if f not in old or old.get(f) != params.get(f)]
            if not changed:
                return
            provided = changed
        raise OrgClassificationWriteForbidden(
            '组织分类字段 %s 只能由 OrgClassificationService 写入，禁止直写' % (
                ', '.join(provided)))

    def after_action(self, context: 'ActionContext') -> None:
        pass
