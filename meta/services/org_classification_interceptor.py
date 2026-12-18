# -*- coding: utf-8 -*-
"""[OD-P1 2026-12-18] 组织分类字段守卫（唯一写手 OrgClassificationService）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.2 / §2.3
口径:
  · 通用 CRUD 不得直接持久化 org_kind / org_subtype / org_type；
  · 表单/旧 API 传入的 org_kind/org_subtype（以及创建时的 legacy org_type）
    从 params 剥离，持久化后委托 OrgClassificationService.classify 写入；
  · 更新时修改只读兼容投影 org_type 仍直接拒绝（ORG_CLASSIFICATION_WRITE_FORBIDDEN）。
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional

from meta.core import org_domain
from meta.core.domain_error import DomainError
from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.core.interceptors.permission_interceptor import PermissionDenied

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

ORGANIZATION_OBJECT = 'org'
_CLASSIFICATION_FIELDS = ('org_kind', 'org_subtype', 'org_type')
_MUTATING_ACTIONS = ('crud_create', 'crud_update')
_PENDING_KEY = 'org_classification_pending'


class OrgClassificationWriteForbidden(PermissionDenied):
    code = 'ORG_CLASSIFICATION_WRITE_FORBIDDEN'
    status_code = 422


def _clean(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _validation_error(err: DomainError) -> ValidationFailedError:
    return ValidationFailedError(
        message=str(err),
        details=[{
            'field_name': 'org_kind/org_subtype',
            'rule': err.code,
            'message': str(err),
            'i18n_key': '',
            'params': {},
        }],
    )


def _validate_pair(kind: Optional[str], subtype: Optional[str]) -> None:
    if not kind or not subtype:
        return
    try:
        org_domain.validate_org_classification(
            kind, subtype, entity_store='org')
    except DomainError as err:
        raise _validation_error(err)


def _resolve_update_desired(old: Dict[str, Any], params: Dict[str, Any],
                            kind_changed: bool, subtype_changed: bool) -> Dict[str, Any]:
    kind = _clean(params.get('org_kind')) if kind_changed else _clean(old.get('org_kind'))
    if subtype_changed:
        subtype = _clean(params.get('org_subtype'))
    elif kind_changed:
        cfg = org_domain.get_config().get('subtypes_by_kind') or {}
        allowed = list(cfg.get(kind) or [])
        current = _clean(old.get('org_subtype'))
        if current in allowed:
            subtype = current
        elif len(allowed) == 1:
            subtype = allowed[0]
        else:
            subtype = None
    else:
        subtype = _clean(old.get('org_subtype'))
    return {'kind': kind, 'subtype': subtype}


class OrgClassificationGuardInterceptor(Interceptor):
    """拦截通用 CRUD 对组织分类字段的直接写入并委托唯一写手。"""

    @property
    def priority(self) -> int:
        # 晚于 PersistenceInterceptor(95)：after 钩子降序执行时在落盘后委托分类服务
        return 12

    def should_execute(self, context: 'ActionContext') -> bool:
        meta_object = getattr(context, 'meta_object', None)
        if getattr(meta_object, 'id', None) != ORGANIZATION_OBJECT:
            return False
        return getattr(context, 'action', None) in _MUTATING_ACTIONS

    def before_action(self, context: 'ActionContext') -> None:
        raw_params = getattr(context, 'params', None)
        params = dict(raw_params or {})
        if not any(f in params for f in _CLASSIFICATION_FIELDS):
            return

        action = getattr(context, 'action', None)
        old = getattr(context, 'old_data', None) or {}
        desired: Dict[str, Any] = {}

        if action == 'crud_create':
            kind = _clean(params.get('org_kind'))
            subtype = _clean(params.get('org_subtype'))
            org_type = _clean(params.get('org_type'))
            if kind is None and subtype is None and org_type:
                inferred = org_domain.infer_classification_from_legacy(org_type)
                kind, subtype = inferred['kind'], inferred['subtype']
            if kind is not None or subtype is not None:
                _validate_pair(kind, subtype)
                desired = {'kind': kind, 'subtype': subtype}
        else:
            old_type = old.get('org_type')
            if 'org_type' in params and _clean(params.get('org_type')) != _clean(old_type):
                raise OrgClassificationWriteForbidden(
                    '组织分类字段 org_type 为只读兼容投影，只能由 '
                    'OrgClassificationService 派生，禁止直写')
            kind_changed = (
                'org_kind' in params
                and _clean(params.get('org_kind')) != _clean(old.get('org_kind')))
            subtype_changed = (
                'org_subtype' in params
                and _clean(params.get('org_subtype')) != _clean(old.get('org_subtype')))
            if kind_changed or subtype_changed:
                desired = _resolve_update_desired(
                    old, params, kind_changed, subtype_changed)
                _validate_pair(desired.get('kind'), desired.get('subtype'))

        # 通用 CRUD 绝不直接持久化分类列（唯一写手委托见 after_action）
        if isinstance(raw_params, dict):
            for field in _CLASSIFICATION_FIELDS:
                raw_params.pop(field, None)
        if desired:
            extra = getattr(context, 'extra', None)
            if not isinstance(extra, dict):
                extra = {}
                try:
                    context.extra = extra
                except Exception:  # noqa: BLE001 - 兼容只读上下文测试桩
                    return
            extra[_PENDING_KEY] = desired

    def after_action(self, context: 'ActionContext') -> None:
        extra = getattr(context, 'extra', None)
        if not isinstance(extra, dict):
            return
        pending = extra.pop(_PENDING_KEY, None)
        if not pending:
            return

        result = getattr(context, 'result', None)
        data = getattr(result, 'data', None) if result is not None else None
        org_id = data.get('id') if isinstance(data, dict) else None
        if org_id is None:
            org_id = getattr(context, 'object_id', None)
        ds = getattr(context, 'data_source', None)
        if org_id is None or ds is None:
            return

        from meta.services.org_classification_service import OrgClassificationService
        svc = OrgClassificationService(ds)
        try:
            current = svc.get_classification(org_id)
            kind = pending.get('kind') or current.get('org_kind')
            subtype = pending.get('subtype')
            if subtype is None:
                if pending.get('kind') is None:
                    subtype = current.get('org_subtype')
                else:
                    cfg = org_domain.get_config().get('subtypes_by_kind') or {}
                    allowed = list(cfg.get(kind) or [])
                    cur_sub = current.get('org_subtype')
                    if cur_sub in allowed:
                        subtype = cur_sub
                    elif len(allowed) == 1:
                        subtype = allowed[0]
            classified = svc.classify(
                org_id, kind, subtype, sync_party=True)
        except DomainError as err:
            raise _validation_error(err)
        if isinstance(data, dict):
            data['org_kind'] = classified['org_kind']
            data['org_subtype'] = classified['org_subtype']
            data['org_type'] = classified['org_type']
