# -*- coding: utf-8 -*-
"""[OD-P3 2026-12-18] 组织版本化字段直写守卫（开关 ORG_ADJUSTMENT_ENFORCED）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.5 / §3 P3-4

口径:
  · ORG_ADJUSTMENT_ENFORCED=false（默认）：旧写路径放行，仅记录偏差告警，
    偏差由 OrgAdjustmentService.reconciliation_report() 暴露；
  · ORG_ADJUSTMENT_ENFORCED=true：拦截 org/org_unit 通用 CRUD 对版本化字段
    （org_domain.get_versioned_fields）的写入，抛 ORG_VERSIONED_WRITE_FORBIDDEN；
  · 非版本化字段（description 等）仍可走普通 CRUD。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Dict, List

from meta.core import org_adjustment_scope, org_domain
from meta.core.interceptors.base import Interceptor
from meta.core.interceptors.permission_interceptor import PermissionDenied

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

_OBJECT_PARAM_ALIASES: Dict[str, Dict[str, str]] = {
    'org': {'manager_ref': 'manager_id'},
    'org_unit': {'org_subtype': 'org_type', 'manager_ref': 'manager_employee_id'},
}
_MUTATING_ACTIONS = ('crud_create', 'crud_update')


class OrgVersionedWriteForbidden(PermissionDenied):
    code = 'ORG_VERSIONED_WRITE_FORBIDDEN'
    status_code = 422


def _blocked_param_keys(object_id: str) -> List[str]:
    aliases = _OBJECT_PARAM_ALIASES.get(object_id) or {}
    keys: List[str] = []
    for canonical in org_domain.get_versioned_fields():
        alias = aliases.get(canonical)
        if alias:
            keys.append(alias)
        elif object_id == 'org' or canonical in ('code', 'name', 'parent_id', 'status', 'org_kind', 'org_subtype'):
            keys.append(canonical)
    # org_unit 无 org_kind 字段
    if object_id == 'org_unit' and 'org_kind' in keys:
        keys.remove('org_kind')
    return keys


class OrgAdjustmentWriteGuardInterceptor(Interceptor):
    """拦截通用 CRUD 对 org/org_unit 版本化字段的直接写入。"""

    @property
    def priority(self) -> int:
        # 晚于 OrgClassificationGuardInterceptor(12)，分类字段优先报分类错误
        return 13

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_object = getattr(context, 'meta_object', None)
        object_id = getattr(meta_object, 'id', None)
        if object_id not in _OBJECT_PARAM_ALIASES:
            return False
        return getattr(context, 'action', None) in _MUTATING_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        params = dict(getattr(context, 'params', None) or {})
        object_id = getattr(getattr(context, 'meta_object', None), 'id', None)
        keys = _blocked_param_keys(object_id)
        provided = [key for key in keys if key in params]
        if not provided:
            return
        if context.action == 'crud_update':
            old = getattr(context, 'old_data', None) or {}
            provided = [key for key in provided
                        if key not in old or old.get(key) != params.get(key)]
            if not provided:
                return
        if not org_adjustment_scope.is_enforced():
            logger.warning(
                '[org_adjustment] 未强制模式下直写版本化字段（%s.%s: %s），'
                '将通过 reconciliation_report 暴露偏差',
                object_id, context.action, ', '.join(provided))
            return
        raise OrgVersionedWriteForbidden(
            '组织版本化字段 %s 只能通过 OrgAdjustmentService 调整单变更，禁止直写'
            '（ORG_ADJUSTMENT_ENFORCED=1）' % ', '.join(provided))

    def after_action(self, context: 'ActionContext') -> None:
        pass
