# -*- coding: utf-8 -*-
"""[OD-P4 2026-12-18] 旧汇报线/负责人兼容投影字段直写守卫。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.6 / §3 OD-P4-2

覆盖旧投影字段（唯一写手 = PositionHierarchyService / OrgRoleService）：
  · position.reports_to_position_id
  · orgs.manager_id
  · org_unit.manager_employee_id
  · assignment.manager_employee_id

开关 ORG_PROJECTION_ENFORCED（默认 false）：
  · false：放行旧写路径并记录告警（兼容既有流程，偏差由 v628 verify / parity 报告暴露）；
  · true：拦截通用 CRUD 直写，抛 ORG_PROJECTION_WRITE_FORBIDDEN。
"""
from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Dict, List

from meta.core.interceptors.base import Interceptor
from meta.core.interceptors.permission_interceptor import PermissionDenied

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

ENFORCED_ENV = 'ORG_PROJECTION_ENFORCED'

#: meta_object.id -> 受保护的投影字段
_PROJECTED_FIELDS: Dict[str, List[str]] = {
    'position': ['reports_to_position_id'],
    'org': ['manager_id'],
    'org_unit': ['manager_employee_id'],
    'assignment': ['manager_employee_id'],
}
_MUTATING_ACTIONS = ('crud_create', 'crud_update')


def _is_enforced() -> bool:
    raw = os.environ.get(ENFORCED_ENV)
    if raw is None:
        return False
    return raw.strip().lower() in ('1', 'true', 'yes', 'on', 'enabled')


class OrgProjectionWriteForbidden(PermissionDenied):
    code = 'ORG_PROJECTION_WRITE_FORBIDDEN'
    status_code = 422


class OrgProjectionGuardInterceptor(Interceptor):
    """拦截通用 CRUD 对汇报线/负责人兼容投影列的直写。"""

    @property
    def priority(self) -> int:
        return 14

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_object = getattr(context, 'meta_object', None)
        object_id = getattr(meta_object, 'id', None)
        if object_id not in _PROJECTED_FIELDS:
            return False
        return getattr(context, 'action', None) in _MUTATING_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        object_id = getattr(getattr(context, 'meta_object', None), 'id', None)
        fields = _PROJECTED_FIELDS.get(object_id) or []
        params = dict(getattr(context, 'params', None) or {})
        provided = [f for f in fields if f in params]
        if not provided:
            return
        if context.action == 'crud_update':
            old = getattr(context, 'old_data', None) or {}
            provided = [f for f in provided
                        if f not in old or old.get(f) != params.get(f)]
            if not provided:
                return
        elif context.action == 'crud_create':
            provided = [f for f in provided if params.get(f) not in (None, '')]
            if not provided:
                return
        if not _is_enforced():
            logger.warning(
                '[org_projection] 旧投影字段直写（%s.%s: %s）；'
                '投影真源为 position_hierarchy_edges / org_role_assignments',
                object_id, context.action, ', '.join(provided))
            return
        raise OrgProjectionWriteForbidden(
            '旧投影字段 %s 只读，仅由 PositionHierarchyService / OrgRoleService 维护'
            '（%s=1）' % (', '.join(provided), ENFORCED_ENV))

    def after_action(self, context: 'ActionContext') -> None:
        pass
