# -*- coding: utf-8 -*-
"""[OMC-M1 2026-12-22] 组织域声明式守卫（spec §12.3 / §8.3.5）。

六个首批守卫由 YAML ``guards`` 声明，与既有命令式拦截器（env 开关）并存：
  · org_projection_readonly     旧投影字段直写拦截（默认 ORG_PROJECTION_ENFORCED）
  · org_manager_projection      负责人投影直写拦截（默认 ORG_PROJECTION_ENFORCED）
  · org_hierarchy_projection    层级投影 parent_id 直写拦截（默认 ORG_PROJECTION_ENFORCED）
  · org_versioned_field         版本化字段直写拦截（默认 ORG_ADJUSTMENT_ENFORCED）
  · org_party_mirror            永不镜像 subtype（department/team）请求 Party 镜像拦截
  · org_legacy_object_readonly  对象 lifecycle=legacy_readonly/frozen/retired 禁写

所有守卫默认关闭（env 未开启时只告警放行），保证存量行为与既有拦截器语义一致；
开启后返回 GuardResult.fail，由 DeclarativeGuardInterceptor 转 ValidationFailedError。
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Mapping

from meta.core.guard_registry import GuardContext, GuardResult, register

logger = logging.getLogger(__name__)

_TRUTHY = frozenset({'1', 'true', 'yes', 'on', 'enabled'})

#: 旧投影直写错误码（spec §8.3.5）
LEGACY_FIELD_DIRECT_WRITE = 'ORG_LEGACY_FIELD_DIRECT_WRITE'
#: 版本化字段直写错误码（与 OrgAdjustmentWriteGuardInterceptor 一致）
VERSIONED_WRITE_FORBIDDEN = 'ORG_VERSIONED_WRITE_FORBIDDEN'
#: Party 镜像策略违例
PARTY_MIRROR_FORBIDDEN = 'ORG_PARTY_MIRROR_FORBIDDEN'
#: 旧对象只读 / 冻结
LEGACY_OBJECT_READONLY = 'ORG_LEGACY_OBJECT_READONLY'

_LEGACY_STATUSES = frozenset({'legacy_readonly', 'frozen', 'retired'})

#: org_unit 参数别名（与 org_adjustment_interceptor 口径一致）
_OBJECT_PARAM_ALIASES: Dict[str, Dict[str, str]] = {
    'org': {'manager_ref': 'manager_id'},
    'org_unit': {'org_subtype': 'org_type', 'manager_ref': 'manager_employee_id'},
}


def _env_enabled(env_name: str) -> bool:
    if not env_name:
        return False
    return os.environ.get(env_name, '').strip().lower() in _TRUTHY


def _declared_fields(ctx: GuardContext) -> List[str]:
    """守卫声明 params.fields；缺省从 MetaObject 的 projection_source 字段派生。"""
    params = (ctx.declaration or {}).get('params') or {}
    fields = params.get('fields')
    if fields is None:
        meta_object = ctx.meta_object
        fields = [
            getattr(item, 'id', None)
            for item in (getattr(meta_object, 'fields', None) or [])
            if getattr(item, 'projection_source', None)
        ]
    return [str(name) for name in (fields or ()) if name]


def _changed_fields(ctx: GuardContext, fields: List[str]) -> List[str]:
    """本次写入请求中实际发生变化的声明字段。"""
    provided = dict(ctx.params or {})
    changed = [name for name in fields if name in provided]
    if ctx.action == 'crud_update':
        old = ctx.old_data or {}
        changed = [name for name in changed
                   if name not in old or old.get(name) != provided.get(name)]
    elif ctx.action == 'crud_create':
        changed = [name for name in changed
                   if provided.get(name) not in (None, '')]
    return changed


def _gate(ctx: GuardContext, env_default: str, rule: str, label: str,
          fields: List[str], writer_hint: str = '') -> GuardResult:
    """通用只读字段闸门：受保护字段有变更时，开关关=告警放行，开=拒绝。"""
    changed = _changed_fields(ctx, fields)
    if not changed:
        return GuardResult.pass_()
    env_name = str(ctx.param('enforced_env', env_default) or env_default)
    object_id = ctx.object_id
    if not _env_enabled(env_name):
        logger.warning(
            '[%s] 直写受保护字段（%s.%s: %s）；%s 未开启，告警放行',
            label, object_id, ctx.action, ', '.join(changed), env_name)
        return GuardResult.pass_()
    hint = ('；唯一写手：%s' % writer_hint) if writer_hint else ''
    return GuardResult.fail(
        '%s %s 只读，禁止直写%s（%s=1）'
        % (label, ', '.join(changed), hint, env_name),
        changed[0], rule)


@register('org_projection_readonly')
def org_projection_readonly(ctx: GuardContext) -> GuardResult:
    """旧投影字段（projection_source）直写拦截。"""
    return _gate(ctx, 'ORG_PROJECTION_ENFORCED', LEGACY_FIELD_DIRECT_WRITE,
                 '旧投影字段', _declared_fields(ctx),
                 str(ctx.param('writer', 'OrgRoleService / OrgHierarchyService')))


def _manager_projection_fields(ctx: GuardContext) -> List[str]:
    """[ORG-ALIGN-P1-3] 从语义角色 profile 元数据派生负责人投影字段，不写死对象清单。"""
    meta_object = ctx.meta_object
    fields: List[str] = []
    for item in (getattr(meta_object, 'fields', None) or []):
        role = str(getattr(item, 'semantic_role', '') or '')
        if role == 'manager_projection' and getattr(item, 'id', None):
            fields.append(str(item.id))
    if fields:
        return fields
    try:
        from meta.core import org_domain
        policy = org_domain.get_relation_alignment().get('supervisor_resolution_policy') or {}
        entry = (policy.get('objects') or {}).get(ctx.object_id) or {}
        if entry.get('mode') == 'department_manager' and entry.get('field'):
            return [str(entry['field'])]
    except Exception:  # noqa: BLE001
        pass
    return []


@register('org_manager_projection')
def org_manager_projection(ctx: GuardContext) -> GuardResult:
    """负责人投影字段（manager_id / manager_employee_id）直写拦截。"""
    fields = _declared_fields(ctx) or _manager_projection_fields(ctx) or ['manager_id']
    return _gate(ctx, 'ORG_PROJECTION_ENFORCED', LEGACY_FIELD_DIRECT_WRITE,
                 '负责人投影字段', fields, 'OrgRoleService')


@register('org_role_assignee_consistency')
def org_role_assignee_consistency(ctx: GuardContext) -> GuardResult:
    """[ORG-ALIGN-P1-3] manager 角色 (org_entity, assignee_type) 映射一致性守卫。

    映射来自 org_domain.yaml org_role_policy.manager_assignee_type_by_org_entity；
    与 OrgRoleService 同源，禁止隐式混用。
    """
    data = ctx.effective_data or {}
    old = ctx.old_data or {}
    role_code = data.get('role_code')
    if role_code is None:
        role_code = old.get('role_code')
    org_entity = data.get('org_entity', old.get('org_entity'))
    assignee_type = data.get('assignee_type', old.get('assignee_type'))
    try:
        from meta.core import org_domain
        policy = org_domain.get_org_role_policy()
        manager_code = str(policy.get('manager_code') or 'manager')
        mapping = policy.get('manager_assignee_type_by_org_entity') or {}
    except Exception:  # noqa: BLE001
        manager_code = 'manager'
        mapping = {}
    if str(role_code or '') != manager_code:
        return GuardResult.pass_()
    expected = mapping.get(str(org_entity or ''))
    if expected and str(assignee_type or '') != expected:
        return GuardResult.fail(
            'manager 角色在 %s 上的承担者类型必须为 %s（收到 %s）' % (
                org_entity, expected, assignee_type or '空'),
            'assignee_type', 'ORG_ROLE_ASSIGNEE_MISMATCH')
    return GuardResult.pass_()


@register('org_hierarchy_projection')
def org_hierarchy_projection(ctx: GuardContext) -> GuardResult:
    """层级投影字段（parent_id）直写拦截。"""
    fields = _declared_fields(ctx) or ['parent_id']
    return _gate(ctx, 'ORG_PROJECTION_ENFORCED', LEGACY_FIELD_DIRECT_WRITE,
                 '层级投影字段', fields, 'OrgHierarchyService')


@register('org_versioned_field')
def org_versioned_field(ctx: GuardContext) -> GuardResult:
    """版本化字段直写拦截（字段集来自 org_domain.yaml versioned_fields）。"""
    fields = _declared_fields(ctx)
    if not fields:
        try:
            from meta.core import org_domain
            versioned = list(org_domain.get_versioned_fields())
        except Exception:  # noqa: BLE001 - 配置不可用：跳过
            return GuardResult.pass_()
        aliases = _OBJECT_PARAM_ALIASES.get(ctx.object_id) or {}
        fields = []
        for canonical in versioned:
            alias = aliases.get(canonical)
            if alias:
                fields.append(alias)
            elif ctx.object_id == 'org' or canonical in (
                    'code', 'name', 'parent_id', 'status',
                    'org_kind', 'org_subtype'):
                fields.append(canonical)
        if ctx.object_id == 'org_unit' and 'org_kind' in fields:
            fields.remove('org_kind')
    return _gate(ctx, 'ORG_ADJUSTMENT_ENFORCED', VERSIONED_WRITE_FORBIDDEN,
                 '组织版本化字段', fields, 'OrgAdjustmentService')


@register('org_party_mirror')
def org_party_mirror(ctx: GuardContext) -> GuardResult:
    """never_mirror_subtypes（department/team）不得请求 Party 镜像。"""
    data = ctx.effective_data
    provided = dict(ctx.params or {})
    subtype = str(data.get('org_subtype') or data.get('subtype') or '')
    if ctx.action == 'crud_update':
        old = ctx.old_data or {}
        if subtype and old.get('org_subtype') == subtype:
            subtype = ''
    if not subtype:
        return GuardResult.pass_()
    policy: Mapping[str, Any] = {}
    try:
        from meta.core import org_domain
        policy = org_domain.get_party_mirror_policy()
    except Exception:  # noqa: BLE001
        policy = {}
    never = set(policy.get('never_mirror_subtypes') or ())
    if not never:
        return GuardResult.pass_()
    if subtype not in never:
        return GuardResult.pass_()
    mirror_fields = [name for name in ('party_id', 'party_ref', 'mirror_party')
                     if provided.get(name) not in (None, '', False)]
    if not mirror_fields:
        return GuardResult.pass_()
    env_name = str(ctx.param('enforced_env', 'ORG_PARTY_MIRROR_ENFORCED') or
                   'ORG_PARTY_MIRROR_ENFORCED')
    if not _env_enabled(env_name):
        logger.warning(
            '[org_party_mirror] subtype=%s 属于 never_mirror_subtypes，'
            '但请求写入 %s（%s=0，告警放行）',
            subtype, ', '.join(mirror_fields), env_name)
        return GuardResult.pass_()
    return GuardResult.fail(
        '组织子类 %s 不建立 Party 镜像，禁止写入 %s（%s=1）'
        % (subtype, ', '.join(mirror_fields), env_name),
        mirror_fields[0], PARTY_MIRROR_FORBIDDEN)


@register('org_legacy_object_readonly')
def org_legacy_object_readonly(ctx: GuardContext) -> GuardResult:
    """对象级 lifecycle 为 legacy_readonly / frozen / retired 时拒绝写入。"""
    meta_object = ctx.meta_object
    lifecycle = getattr(meta_object, 'lifecycle', None) or {}
    status = ''
    if isinstance(lifecycle, Mapping):
        status = str(lifecycle.get('status') or '')
    if not status and getattr(meta_object, 'deprecated', False):
        status = 'retired'
    if status not in _LEGACY_STATUSES:
        return GuardResult.pass_()
    env_name = str(ctx.param('enforced_env', 'ORG_LEGACY_OBJECT_ENFORCED') or
                   'ORG_LEGACY_OBJECT_ENFORCED')
    replacement = ''
    removal_gate = ''
    if isinstance(lifecycle, Mapping):
        replacement = str(lifecycle.get('replacement') or '')
        removal_gate = str(lifecycle.get('removal_gate') or '')
    if not _env_enabled(env_name):
        logger.warning(
            '[org_legacy_object_readonly] 旧对象 %s（lifecycle=%s）收到 %s 写请求；'
            '%s=0，告警放行',
            ctx.object_id, status, ctx.action, env_name)
        return GuardResult.pass_()
    detail = '；替代对象 %s' % replacement if replacement else ''
    if removal_gate:
        detail += '；退场条件：%s' % removal_gate
    return GuardResult.fail(
        '旧对象 %s 生命周期为 %s，禁止写入%s（%s=1）'
        % (ctx.object_id, status, detail, env_name),
        '', LEGACY_OBJECT_READONLY)
