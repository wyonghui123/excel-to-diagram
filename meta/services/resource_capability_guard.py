# -*- coding: utf-8 -*-
"""资源能力写入守卫（方案 A）：人员/外部资源不得再写 resource_capabilities。

依据: docs/specs/spec-hcm-skills-capability-2026-12-17.md §3.3 R5 / §10.4
口径:
  · resource_kind ∈ {person, external} 且可解析到 person party → 409
    `resource_capability_person_moved`；
  · 非人员资源与删除操作放行；
  · 拦截器只覆盖 bo_api 写路径（与 sales_config_guard 同限制）。
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, Optional

from meta.core.exceptions import FieldPolicyViolationError
from meta.core.interceptors.base import Interceptor

if TYPE_CHECKING:
    from meta.core.action_context import ActionContext

logger = logging.getLogger(__name__)

CAPABILITY_OBJECT = 'resource_capability'
WRITE_ACTIONS = ('crud_create', 'crud_update')
PERSON_LIKE_KINDS = ('person', 'external')
CODE = 'resource_capability_person_moved'


class ResourceCapabilityGuardError(ValueError):
    def __init__(self, message: str, *, code: str = CODE, http_status: int = 409):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class ResourceCapabilityGuardViolation(FieldPolicyViolationError):
    """BO 写路径守卫异常：保留 409 + resource_capability_person_moved 错误码。"""

    code = CODE
    status_code = 409

    def __init__(self, message: str = ''):
        super().__init__(message, code=CODE)


def _rows(target, sql: str, params) -> list:
    if hasattr(target, 'query'):
        try:
            rows = target.query(sql, params)
            return [dict(r) for r in rows] if rows else []
        except Exception:  # noqa: BLE001
            return []
    try:
        cursor = target.execute(sql, tuple(params))
        columns = [c[0] for c in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    except Exception:  # noqa: BLE001
        return []


def resolve_resource_person_holder(target, resource_id: Any) -> Optional[int]:
    """资源是否属于人员类且可解析到 person party；是则返回 holder_party_id。"""
    try:
        resource_id = int(resource_id)
    except (TypeError, ValueError):
        return None
    columns: set = set()
    try:
        if hasattr(target, 'query'):
            probes = target.query('PRAGMA table_info(resources)')
        else:
            probes = target.execute(
                'PRAGMA table_info(resources)').fetchall()
        for r in probes:
            name = r.get('name') if isinstance(r, dict) else r[1]
            if name:
                columns.add(name)
    except Exception:  # noqa: BLE001
        columns = set()
    person_ref_expr = 'person_ref' if 'person_ref' in columns else 'NULL AS person_ref'
    party_id_expr = 'party_id' if 'party_id' in columns else 'NULL AS party_id'
    kind_expr = 'resource_kind' if 'resource_kind' in columns \
        else "NULL AS resource_kind"
    rows = _rows(
        target,
        'SELECT id, %s, %s, %s FROM resources WHERE id = ?'
        % (kind_expr, person_ref_expr, party_id_expr),
        [resource_id])
    if not rows:
        return None
    resource = rows[0]
    kind = str(resource.get('resource_kind') or 'person').strip().lower()
    if kind not in PERSON_LIKE_KINDS:
        return None
    party_id = None
    if kind == 'person':
        person_ref = resource.get('person_ref')
        if person_ref not in (None, ''):
            profiles = _rows(
                target,
                'SELECT party_id FROM person_profiles WHERE id = ?',
                [int(person_ref)])
            if profiles and profiles[0].get('party_id') is not None:
                party_id = int(profiles[0]['party_id'])
        if party_id is None and resource.get('party_id') not in (None, ''):
            party_id = int(resource['party_id'])
    else:
        if resource.get('party_id') not in (None, ''):
            party_id = int(resource['party_id'])
    if party_id is None:
        return None
    parties = _rows(
        target,
        'SELECT party_type FROM parties WHERE id = ?', [party_id])
    if parties and str(parties[0].get('party_type') or '').lower() != 'person':
        return None
    return party_id


def validate_resource_capability_write(target, data: Dict[str, Any]) -> None:
    """新增/修改 resource_capabilities 前校验；人员类资源抛 409 业务错误。"""
    if not data:
        return
    resource_id = data.get('resource_id')
    if resource_id in (None, ''):
        return
    holder = resolve_resource_person_holder(target, resource_id)
    if holder is not None:
        raise ResourceCapabilityGuardError(
            '人员类资源请改用人员技能持有（person_skills，持有人 party=%s）' % holder)


class ResourceCapabilityGuardInterceptor(Interceptor):
    """resource_capabilities 写前守卫（优先级 52）。"""

    @property
    def priority(self) -> int:
        return 52

    def should_execute(self, context: 'ActionContext') -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        return object_id == CAPABILITY_OBJECT and context.action in WRITE_ACTIONS

    def after_action(self, context: 'ActionContext') -> None:
        return None

    def before_action(self, context: 'ActionContext') -> None:
        params = dict(context.params or {})
        merged = dict(context.old_data or {})
        merged.update(params)
        try:
            validate_resource_capability_write(context.data_source, merged)
        except ResourceCapabilityGuardError as exc:
            raise ResourceCapabilityGuardViolation(str(exc))
