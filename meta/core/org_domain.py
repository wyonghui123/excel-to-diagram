# -*- coding: utf-8 -*-
"""[OD-P0 2026-12-18] 组织域配置加载/校验与分类/策略查询唯一入口。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.1 / §2.2 / §2.11.2

分层:
  · 值/label/排序：平台 enum_type 元数据（seed 见 meta.core.org_domain_enums）；
  · 策略矩阵：meta/config/org_domain.yaml（policy-only，不复制 label/清单）；
  · 职能词表：meta/core/org_function.py::ALL（与 org_function_type 枚举双向 parity）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import org_function
from meta.core.domain_error import DomainError
from meta.core.org_domain_enums import (
    ENUMS,
    ENUM_TYPE_IDS,
    PRIMARY_VALUES,
    enum_codes,
)

META_DIR = Path(__file__).resolve().parents[1]
CONFIG_PATH = META_DIR / 'config' / 'org_domain.yaml'
ORG_SCHEMA_PATH = META_DIR / 'schemas' / 'org.yaml'

CONFIG_INVALID = 'ORG_DOMAIN_CONFIG_INVALID'

ALLOWED_TOP_LEVEL = frozenset({
    'version', 'org_kind_policy', 'subtypes_by_kind',
    'hierarchy_purpose_policy', 'position_hierarchy_policy',
    'org_role_policy', 'party_mirror_policy',
    'legacy_org_type_map', 'compat_org_type_by_subtype',
    'versioned_fields',
    # [SSOT-G1 2026-12-22] 退场字段/表注册表（生成 meta/generated/legacy_registry.json）
    'legacy_fields', 'legacy_tables',
    # [ORG-ALIGN-P0-3 2026-12-23] 组织关系对齐策略单一真源
    'relation_alignment',
})

#: 组织版本化字段闭集（spec §2.5；变更唯一入口 OrgAdjustmentService）
VERSIONED_FIELD_CODES = (
    'code', 'name', 'parent_id', 'status',
    'org_kind', 'org_subtype', 'manager_ref',
)

REQUIRED_TOP_LEVEL = frozenset(ALLOWED_TOP_LEVEL - {'version'})

_ENTITY_STORES = frozenset({'org', 'org_unit'})
_PARTY_MIRROR_MODES = frozenset({True, False, 'conditional'})
_ROOT_POLICIES = frozenset({
    'single_root_allowed', 'single_root_required', 'multiple_roots_allowed',
})
_GRANTABLE_HIERARCHY_PURPOSE = ('security',)

_CONFIG_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _invalid(message: str) -> None:
    raise DomainError(CONFIG_INVALID, message, 500)


def get_enum_codes_from_datasource(data_source: Any) -> Dict[str, Tuple[str, ...]]:
    """从平台 enum_types/enum_values 注册表读取组织域枚举 code 集合。"""
    result: Dict[str, Tuple[str, ...]] = {}
    for enum_type_id in ENUM_TYPE_IDS:
        rows = data_source.execute(
            "SELECT code FROM enum_values WHERE enum_type_id = ? "
            "AND is_active = 1 ORDER BY sort_order", [enum_type_id]
        ).fetchall()
        result[enum_type_id] = tuple(row[0] for row in rows)
    return result


def _default_enum_codes() -> Dict[str, Tuple[str, ...]]:
    return enum_codes()


def _legacy_org_types_from_schema() -> List[str]:
    """读取 orgs.org_type 元数据枚举闭集（兼容投影的合法值）。"""
    try:
        from meta.core import yaml_compat as yaml
        with open(ORG_SCHEMA_PATH, 'r', encoding='utf-8') as handle:
            data = yaml.safe_load(handle) or {}
        for field in data.get('fields') or ():
            if field.get('id') == 'org_type' and field.get('enum_values'):
                values = []
                for item in field.get('enum_values') or ():
                    if isinstance(item, dict):
                        values.append(str(item.get('value')))
                    else:
                        values.append(str(item))
                return sorted(set(values))
    except Exception:  # noqa: BLE001 - schema 不可读时由配置键自行校验
        pass
    return sorted({'company', 'division', 'department', 'team'})


def _check_enum_type(enum_map: Mapping[str, Sequence[str]], enum_type_id: str) -> set:
    if enum_type_id not in enum_map:
        _invalid('元数据枚举缺少类型: %s' % enum_type_id)
    return set(enum_map.get(enum_type_id) or ())


def _validate_org_kind_policy(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]]) -> None:
    kinds = _check_enum_type(enum_map, 'org_kind')
    policy = cfg.get('org_kind_policy')
    if not isinstance(policy, dict) or not policy:
        _invalid('org_kind_policy 必须是非空映射')
    if set(policy.keys()) != kinds:
        _invalid('org_kind_policy 键集合必须等于 org_kind 枚举启用值: missing=%s extra=%s' % (
            sorted(kinds - set(policy)), sorted(set(policy) - kinds)))
    for kind, item in policy.items():
        if not isinstance(item, dict):
            _invalid('org_kind_policy.%s 必须是映射' % kind)
        extra = set(item) - {'entity_store', 'party_mirror', 'in_hierarchy'}
        if extra:
            _invalid('org_kind_policy.%s 未知键: %s' % (kind, sorted(extra)))
        if item.get('entity_store') not in _ENTITY_STORES:
            _invalid('org_kind_policy.%s.entity_store 非法' % kind)
        if item.get('party_mirror') not in _PARTY_MIRROR_MODES:
            _invalid('org_kind_policy.%s.party_mirror 非法' % kind)
        if 'in_hierarchy' in item and not isinstance(item['in_hierarchy'], bool):
            _invalid('org_kind_policy.%s.in_hierarchy 必须是布尔' % kind)


def _validate_subtypes(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]]) -> None:
    kinds = _check_enum_type(enum_map, 'org_kind')
    subtypes = _check_enum_type(enum_map, 'org_subtype')
    by_kind = cfg.get('subtypes_by_kind')
    if not isinstance(by_kind, dict) or set(by_kind.keys()) != kinds:
        _invalid('subtypes_by_kind 必须覆盖全部 org_kind 且无多余键')
    seen: set = set()
    for kind, items in by_kind.items():
        if not isinstance(items, list) or not items:
            _invalid('subtypes_by_kind.%s 必须是非空列表' % kind)
        for code in items:
            if code in org_function.ALL:
                _invalid('subtypes_by_kind.%s 不得包含业务职能码: %r' % (kind, code))
            if code not in subtypes:
                _invalid('subtypes_by_kind.%s 含未注册 subtype: %r' % (kind, code))
            if (kind, code) in seen:
                _invalid('subtypes_by_kind.%s 含重复 subtype: %r' % (kind, code))
            seen.add((kind, code))


def _validate_purpose_policy(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]]) -> None:
    purposes = _check_enum_type(enum_map, 'org_hierarchy_purpose')
    kinds = _check_enum_type(enum_map, 'org_kind')
    subtypes = _check_enum_type(enum_map, 'org_subtype')
    policy = cfg.get('hierarchy_purpose_policy')
    if not isinstance(policy, dict) or not policy:
        _invalid('hierarchy_purpose_policy 必须是非空映射')
    if set(policy.keys()) != purposes:
        _invalid('hierarchy_purpose_policy 键集合必须等于 org_hierarchy_purpose 枚举启用值: missing=%s extra=%s' % (
            sorted(purposes - set(policy)), sorted(set(policy) - purposes)))
    kind_policy = cfg.get('org_kind_policy') or {}
    by_kind = cfg.get('subtypes_by_kind') or {}
    grantable_org = False
    for purpose, item in policy.items():
        if not isinstance(item, dict):
            _invalid('hierarchy_purpose_policy.%s 必须是映射' % purpose)
        scopes = item.get('scope_entities')
        if not isinstance(scopes, list) or not scopes or not set(scopes) <= _ENTITY_STORES:
            _invalid('hierarchy_purpose_policy.%s.scope_entities 非法' % purpose)
        allowed_kinds = item.get('allowed_kinds')
        if allowed_kinds is not None:
            if not isinstance(allowed_kinds, list) or not set(allowed_kinds) <= kinds:
                _invalid('hierarchy_purpose_policy.%s.allowed_kinds 引用未注册 kind: %r' % (
                    purpose, allowed_kinds))
            for kind in allowed_kinds:
                store = (kind_policy.get(kind) or {}).get('entity_store')
                if store not in scopes:
                    _invalid('hierarchy_purpose_policy.%s.allowed_kinds=%s 与 scope_entities=%s 冲突' % (
                        purpose, kind, scopes))
        allowed_subtypes = item.get('allowed_subtypes')
        if allowed_subtypes is not None:
            if not isinstance(allowed_subtypes, list) or not set(allowed_subtypes) <= subtypes:
                _invalid('hierarchy_purpose_policy.%s.allowed_subtypes 引用未注册 subtype: %r' % (
                    purpose, allowed_subtypes))
            if allowed_kinds is not None:
                pool = set()
                for kind in allowed_kinds:
                    pool.update(by_kind.get(kind) or ())
                unknown = set(allowed_subtypes) - pool
                if unknown:
                    _invalid('hierarchy_purpose_policy.%s.allowed_subtypes 超出 allowed_kinds 子类型: %s' % (
                        purpose, sorted(unknown)))
        if not isinstance(item.get('can_grant_permission'), bool):
            _invalid('hierarchy_purpose_policy.%s.can_grant_permission 必须是布尔' % purpose)
        if item.get('root_policy') not in _ROOT_POLICIES:
            _invalid('hierarchy_purpose_policy.%s.root_policy 非法' % purpose)
        if item.get('can_grant_permission') and 'org' in scopes:
            grantable_org = True
    if not grantable_org:
        _invalid('hierarchy_purpose_policy 至少需要一个 can_grant_permission=true 且 scope 含 org 的 purpose')


def _validate_position_policy(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]]) -> None:
    types = _check_enum_type(enum_map, 'position_hierarchy_type')
    policy = cfg.get('position_hierarchy_policy')
    if not isinstance(policy, dict):
        _invalid('position_hierarchy_policy 必须是映射')
    primary = policy.get('primary_code')
    if primary not in types:
        _invalid('position_hierarchy_policy.primary_code 未注册: %r' % (primary,))
    declared_primaries = set(PRIMARY_VALUES.get('position_hierarchy_type') or ())
    if declared_primaries and declared_primaries != {primary}:
        _invalid('position_hierarchy_policy.primary_code 与枚举主类型标记不一致: %r' % (
            sorted(declared_primaries),))
    if not isinstance(policy.get('require_single_parent_per_type'), bool):
        _invalid('position_hierarchy_policy.require_single_parent_per_type 必须是布尔')
    if not isinstance(policy.get('allow_self'), bool):
        _invalid('position_hierarchy_policy.allow_self 必须是布尔')


def _validate_role_policy(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]]) -> None:
    roles = _check_enum_type(enum_map, 'org_role_type')
    assignees = _check_enum_type(enum_map, 'org_assignee_type')
    policy = cfg.get('org_role_policy')
    if not isinstance(policy, dict):
        _invalid('org_role_policy 必须是映射')
    manager_code = policy.get('manager_code')
    if manager_code not in roles:
        _invalid('org_role_policy.manager_code 未注册: %r' % (manager_code,))
    primary_roles = policy.get('primary_role_codes')
    if not isinstance(primary_roles, list) or not primary_roles:
        _invalid('org_role_policy.primary_role_codes 必须是非空列表')
    if not set(primary_roles) <= roles:
        _invalid('org_role_policy.primary_role_codes 含未注册角色: %r' % (primary_roles,))
    if manager_code not in primary_roles:
        _invalid('org_role_policy.primary_role_codes 必须包含 manager_code')
    by_role = policy.get('assignee_types_by_role')
    if not isinstance(by_role, dict):
        _invalid('org_role_policy.assignee_types_by_role 必须是映射')
    if set(by_role.keys()) - set(primary_roles):
        _invalid('org_role_policy.assignee_types_by_role 含非主负责人角色: %r' % (
            sorted(set(by_role) - set(primary_roles)),))
    for role, types in by_role.items():
        if not isinstance(types, list) or not types or not set(types) <= assignees:
            _invalid('org_role_policy.assignee_types_by_role.%s 非法: %r' % (role, types))
    if not by_role.get(manager_code):
        _invalid('org_role_policy.assignee_types_by_role 必须声明 manager_code')
    # [ORG-ALIGN-P0-5] manager 承担者类型按组织实体唯一映射（与 assignee_types_by_role 一致）
    mapping = policy.get('manager_assignee_type_by_org_entity')
    entities = _check_enum_type(enum_map, 'org_domain_entity')
    if not isinstance(mapping, dict) or not mapping \
            or set(mapping.keys()) != entities:
        _invalid('org_role_policy.manager_assignee_type_by_org_entity 必须覆盖 org_domain_entity: %r' % (mapping,))
    for entity, assignee_type in mapping.items():
        if assignee_type not in assignees:
            _invalid('org_role_policy.manager_assignee_type_by_org_entity.%s 非法: %r' % (
                entity, assignee_type))
        if assignee_type not in (by_role.get(manager_code) or ()):
            _invalid('org_role_policy.manager_assignee_type_by_org_entity.%s 不在 assignee_types_by_role.%s' % (
                entity, manager_code))
    if set(mapping.values()) != set(by_role.get(manager_code) or ()) \
            or len(set(mapping.values())) != len(mapping):
        _invalid('org_role_policy.manager_assignee_type_by_org_entity 必须与 manager 承担者类型一一映射且不重复: %r' % (mapping,))


_PROFILE_ROLES = frozenset({
    'legal_entity_scope', 'employer_legal_entity', 'org_scope',
    'home_org_unit', 'security_org', 'manager_projection',
    'position_reporting_projection',
})
_POLYMORPHIC_KEYS = frozenset({'object', 'fields', 'discriminators', 'owner', 'expiry'})


def _validate_relation_alignment(cfg: Mapping[str, Any],
                                 enum_map: Mapping[str, Sequence[str]]) -> None:
    """[ORG-ALIGN-P0-3/4] relation_alignment 结构/治理字段校验。"""
    block = cfg.get('relation_alignment')
    if not isinstance(block, dict):
        _invalid('relation_alignment 必须是映射')
    profiles = block.get('reference_profiles')
    if not isinstance(profiles, dict) or not profiles:
        _invalid('relation_alignment.reference_profiles 必须是非空映射')
    if set(profiles.keys()) != set(_PROFILE_ROLES):
        _invalid('relation_alignment.reference_profiles 键集合必须等于语义角色 profile: missing=%s extra=%s' % (
            sorted(set(_PROFILE_ROLES) - set(profiles)), sorted(set(profiles) - set(_PROFILE_ROLES))))
    for role, spec in profiles.items():
        if not isinstance(spec, dict):
            _invalid('relation_alignment.reference_profiles.%s 必须是映射' % role)
        if spec.get('projection'):
            continue
        target = spec.get('target')
        if target not in _ENTITY_STORES:
            _invalid('relation_alignment.reference_profiles.%s.target 非法: %r' % (role, target))
        constraint = spec.get('constraint')
        if constraint is not None:
            if not isinstance(constraint, dict) or not constraint.get('field') \
                    or 'value' not in constraint:
                _invalid('relation_alignment.reference_profiles.%s.constraint 非法' % role)

    items = block.get('polymorphic_structural_objects')
    if not isinstance(items, list) or not items:
        _invalid('relation_alignment.polymorphic_structural_objects 必须是非空列表')
    entities = _check_enum_type(enum_map, 'org_domain_entity')
    for index, item in enumerate(items):
        where = 'relation_alignment.polymorphic_structural_objects[%d]' % index
        if not isinstance(item, dict) or set(item) - _POLYMORPHIC_KEYS:
            _invalid('%s 结构非法: %r' % (where, item))
        for key in ('object', 'owner', 'expiry'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                _invalid('%s 缺少非空 %s' % (where, key))
        fields = item.get('fields')
        discriminators = item.get('discriminators')
        if not isinstance(fields, list) or not fields or not isinstance(discriminators, dict):
            _invalid('%s 必须声明 fields 与 discriminators' % where)
        if set(fields) != set(discriminators.keys()):
            _invalid('%s.fields 与 discriminators 必须一一对应' % where)

    mappings = block.get('legacy_semantic_mappings')
    if not isinstance(mappings, list):
        _invalid('relation_alignment.legacy_semantic_mappings 必须是列表')
    for index, item in enumerate(mappings):
        where = 'relation_alignment.legacy_semantic_mappings[%d]' % index
        if not isinstance(item, dict):
            _invalid('%s 必须是映射' % where)
        for key in ('object', 'field', 'semantic_role', 'target', 'owner', 'expiry'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                _invalid('%s 缺少非空 %s' % (where, key))
        if item['semantic_role'] not in _PROFILE_ROLES:
            _invalid('%s.semantic_role 未在 reference_profiles 注册: %r' % (
                where, item['semantic_role']))
        if item['target'] not in _ENTITY_STORES:
            _invalid('%s.target 非法: %r' % (where, item['target']))

    supervisor = block.get('supervisor_resolution_policy')
    if not isinstance(supervisor, dict):
        _invalid('relation_alignment.supervisor_resolution_policy 必须是映射')
    modes = supervisor.get('allowed_modes')
    if not isinstance(modes, list) or not modes:
        _invalid('relation_alignment.supervisor_resolution_policy.allowed_modes 必须是非空列表')
    if supervisor.get('default_mode') not in modes:
        _invalid('relation_alignment.supervisor_resolution_policy.default_mode 必须在 allowed_modes 内')
    objects = supervisor.get('objects')
    if not isinstance(objects, dict) or not objects:
        _invalid('relation_alignment.supervisor_resolution_policy.objects 必须是非空映射')
    for oid, item in objects.items():
        if not isinstance(item, dict) or item.get('mode') not in modes:
            _invalid('relation_alignment.supervisor_resolution_policy.objects.%s.mode 非法: %r' % (
                oid, (item or {}).get('mode') if isinstance(item, dict) else item))
        for key in ('field', 'canonical'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                _invalid('relation_alignment.supervisor_resolution_policy.objects.%s 缺少 %s' % (oid, key))


def _validate_mirror_policy(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]]) -> None:
    kinds = _check_enum_type(enum_map, 'org_kind')
    subtypes = _check_enum_type(enum_map, 'org_subtype')
    functions = _check_enum_type(enum_map, 'org_function_type')
    policy = cfg.get('party_mirror_policy')
    if not isinstance(policy, dict):
        _invalid('party_mirror_policy 必须是映射')
    required = ('mirror_kinds', 'mirror_subtypes', 'mirror_functions',
                'never_mirror_subtypes')
    for key in required:
        if not isinstance(policy.get(key), list):
            _invalid('party_mirror_policy.%s 必须是列表' % key)
    if not set(policy['mirror_kinds']) <= kinds:
        _invalid('party_mirror_policy.mirror_kinds 含未注册 kind')
    if not set(policy['mirror_subtypes']) <= subtypes:
        _invalid('party_mirror_policy.mirror_subtypes 含未注册 subtype')
    if not set(policy['never_mirror_subtypes']) <= subtypes:
        _invalid('party_mirror_policy.never_mirror_subtypes 含未注册 subtype')
    if set(policy['mirror_subtypes']) & set(policy['never_mirror_subtypes']):
        _invalid('party_mirror_policy.mirror_subtypes 与 never_mirror_subtypes 冲突')
    if not set(policy['mirror_functions']) <= functions:
        _invalid('party_mirror_policy.mirror_functions 含未注册职能')
    if not set(policy['mirror_functions']) <= set(org_function.ALL):
        _invalid('party_mirror_policy.mirror_functions 含 org_function.ALL 之外的值')


def _validate_legacy_maps(cfg: Mapping[str, Any], enum_map: Mapping[str, Sequence[str]],
                          legacy_types: Optional[Sequence[str]] = None) -> None:
    kinds = _check_enum_type(enum_map, 'org_kind')
    subtypes = _check_enum_type(enum_map, 'org_subtype')
    expected_legacy = set(legacy_types or _legacy_org_types_from_schema())
    by_kind = cfg.get('subtypes_by_kind') or {}
    legacy = cfg.get('legacy_org_type_map')
    if not isinstance(legacy, dict):
        _invalid('legacy_org_type_map 必须是映射')
    if set(legacy.keys()) != expected_legacy:
        _invalid('legacy_org_type_map 必须覆盖 orgs.org_type 枚举闭集: missing=%s extra=%s' % (
            sorted(expected_legacy - set(legacy)), sorted(set(legacy) - expected_legacy)))
    for org_type, mapping in legacy.items():
        if not isinstance(mapping, dict) or set(mapping.keys()) != {'kind', 'subtype'}:
            _invalid('legacy_org_type_map.%s 必须含 kind/subtype' % org_type)
        kind, subtype = mapping.get('kind'), mapping.get('subtype')
        if kind not in kinds:
            _invalid('legacy_org_type_map.%s.kind 未注册: %r' % (org_type, kind))
        if subtype not in subtypes or subtype not in (by_kind.get(kind) or ()):
            _invalid('legacy_org_type_map.%s.subtype 不属于该 kind: %r' % (org_type, subtype))

    compat = cfg.get('compat_org_type_by_subtype')
    if not isinstance(compat, dict):
        _invalid('compat_org_type_by_subtype 必须是映射')
    expected_combos = {'%s/%s' % (kind, subtype)
                       for kind, items in by_kind.items() for subtype in items}
    if set(compat.keys()) != expected_combos:
        _invalid('compat_org_type_by_subtype 必须覆盖 subtypes_by_kind 全部组合: missing=%s extra=%s' % (
            sorted(expected_combos - set(compat)), sorted(set(compat) - expected_combos)))
    for combo, org_type in compat.items():
        if org_type not in expected_legacy:
            _invalid('compat_org_type_by_subtype.%s 值未注册于 orgs.org_type: %r' % (
                combo, org_type))


def _validate_versioned_fields(cfg: Mapping[str, Any]) -> None:
    fields = cfg.get('versioned_fields')
    if not isinstance(fields, list) or not fields:
        _invalid('versioned_fields 必须是非空列表')
    if any(not isinstance(item, str) or not item.strip() for item in fields):
        _invalid('versioned_fields 只能包含非空字符串')
    if len(set(fields)) != len(fields):
        _invalid('versioned_fields 存在重复项')
    if set(fields) != set(VERSIONED_FIELD_CODES):
        _invalid('versioned_fields 必须等于版本化字段闭集: missing=%s extra=%s' % (
            sorted(set(VERSIONED_FIELD_CODES) - set(fields)),
            sorted(set(fields) - set(VERSIONED_FIELD_CODES))))


def _validate_legacy_registry(cfg: Mapping[str, Any]) -> None:
    """[SSOT-G1] legacy_fields / legacy_tables 注册表结构与键闭集校验。"""
    from meta.core.declaration_schema import KNOWN_KEYS, LEGACY_MODES
    allowed = set(KNOWN_KEYS['legacy_registry'])
    fields = cfg.get('legacy_fields')
    if not isinstance(fields, list) or not fields:
        _invalid('legacy_fields 必须是非空列表')
    seen_fields = set()
    for index, item in enumerate(fields):
        where = 'legacy_fields[%d]' % index
        if not isinstance(item, dict):
            _invalid('%s 必须是映射' % where)
        extra = set(item) - allowed
        if extra:
            _invalid('%s 未知键: %s' % (where, sorted(extra)))
        for key in ('object', 'field', 'canonical', 'mode', 'removal_gate'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                _invalid('%s 缺少非空字符串 %s' % (where, key))
        if item['mode'] not in LEGACY_MODES:
            _invalid('%s.mode 非法: %r' % (where, item['mode']))
        pair = (item['object'], item['field'])
        if pair in seen_fields:
            _invalid('legacy_fields 重复条目: %s.%s' % pair)
        seen_fields.add(pair)

    tables = cfg.get('legacy_tables')
    if not isinstance(tables, list) or not tables:
        _invalid('legacy_tables 必须是非空列表')
    seen_tables = set()
    for index, item in enumerate(tables):
        where = 'legacy_tables[%d]' % index
        if not isinstance(item, dict):
            _invalid('%s 必须是映射' % where)
        extra = set(item) - allowed
        if extra:
            _invalid('%s 未知键: %s' % (where, sorted(extra)))
        for key in ('table', 'mode', 'removal_gate'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                _invalid('%s 缺少非空字符串 %s' % (where, key))
        if item['mode'] not in LEGACY_MODES:
            _invalid('%s.mode 非法: %r' % (where, item['mode']))
        fingerprint = (item['table'], str(item.get('fields') or item.get('column') or ''))
        if fingerprint in seen_tables:
            _invalid('legacy_tables 重复条目: %s(%s)' % fingerprint)
        seen_tables.add(fingerprint)


def validate_config(config: Mapping[str, Any],
                    enum_map: Optional[Mapping[str, Sequence[str]]] = None,
                    legacy_org_types: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """校验配置结构/策略闭包/枚举引用；失败抛 ORG_DOMAIN_CONFIG_INVALID。"""
    if not isinstance(config, dict):
        _invalid('org_domain 配置必须是映射')
    unknown = set(config.keys()) - ALLOWED_TOP_LEVEL
    if unknown:
        _invalid('org_domain 配置顶层含未知键: %s' % sorted(unknown))
    missing = REQUIRED_TOP_LEVEL - set(config.keys())
    if missing:
        _invalid('org_domain 配置缺少键: %s' % sorted(missing))
    if config.get('version') != 1:
        _invalid('org_domain.version 必须为 1')

    enum_map = enum_map if enum_map is not None else _default_enum_codes()
    _validate_org_kind_policy(config, enum_map)
    _validate_subtypes(config, enum_map)
    _validate_purpose_policy(config, enum_map)
    _validate_position_policy(config, enum_map)
    _validate_role_policy(config, enum_map)
    _validate_mirror_policy(config, enum_map)
    _validate_legacy_maps(config, enum_map, legacy_org_types)
    _validate_versioned_fields(config)
    _validate_legacy_registry(config)
    _validate_relation_alignment(config, enum_map)
    assert_org_function_enum_parity(enum_map)
    return dict(config)


def assert_org_function_enum_parity(enum_map: Optional[Mapping[str, Sequence[str]]] = None) -> None:
    """org_function.ALL 与 org_function_type 元数据枚举必须双向一致。"""
    enum_map = enum_map if enum_map is not None else _default_enum_codes()
    meta_codes = set(enum_map.get('org_function_type') or ())
    code_set = set(org_function.ALL)
    if meta_codes != code_set:
        _invalid('org_function.ALL 与 org_function_type 枚举不一致: missing_in_enum=%s extra_in_enum=%s' % (
            sorted(code_set - meta_codes), sorted(meta_codes - code_set)))


def load_config(path: Optional[Path] = None,
                enum_map: Optional[Mapping[str, Sequence[str]]] = None,
                legacy_org_types: Optional[Sequence[str]] = None,
                force_reload: bool = False) -> Dict[str, Any]:
    target = Path(path) if path is not None else CONFIG_PATH
    cache_key = str(target.resolve())
    if not force_reload and enum_map is None and legacy_org_types is None:
        cached = _CONFIG_CACHE.get(cache_key)
        if cached is not None:
            try:
                if cached[0] == target.stat().st_mtime:
                    return cached[1]
            except OSError:
                pass
    if not target.exists():
        _invalid('org_domain 配置文件不存在: %s' % target)
    from meta.core import yaml_compat as yaml
    try:
        with open(target, 'r', encoding='utf-8') as handle:
            raw = yaml.safe_load(handle) or {}
    except Exception as exc:  # noqa: BLE001
        _invalid('org_domain 配置解析失败: %s' % exc)
    validated = validate_config(raw, enum_map=enum_map, legacy_org_types=legacy_org_types)
    if enum_map is None and legacy_org_types is None:
        try:
            _CONFIG_CACHE[cache_key] = (target.stat().st_mtime, validated)
        except OSError:
            pass
    return validated


def get_config() -> Dict[str, Any]:
    return load_config()


# ---------------------------------------------------------------------------
# 查询/校验 API
# ---------------------------------------------------------------------------

def get_kind_policy(kind: str) -> Dict[str, Any]:
    policy = (get_config().get('org_kind_policy') or {}).get(kind)
    if not isinstance(policy, dict):
        raise DomainError('ORG_KIND_INVALID', '未知组织分类: %r' % (kind,), 422)
    return dict(policy)


def get_subtypes_for_kind(kind: str) -> List[str]:
    get_kind_policy(kind)
    return list((get_config().get('subtypes_by_kind') or {}).get(kind) or [])


def compat_org_type(kind: str, subtype: str) -> str:
    cfg = get_config()
    combo = '%s/%s' % (kind, subtype)
    value = (cfg.get('compat_org_type_by_subtype') or {}).get(combo)
    if not value:
        raise DomainError('ORG_SUBTYPE_INVALID',
                          'kind/subtype 无兼容 org_type 映射: %s' % combo, 422)
    return value


def infer_classification_from_legacy(org_type: Optional[str]) -> Dict[str, str]:
    cfg = get_config()
    mapping = (cfg.get('legacy_org_type_map') or {}).get(org_type or '')
    if not mapping:
        raise DomainError('ORG_SUBTYPE_MISMATCH',
                          '未知 legacy org_type: %r' % (org_type,), 422)
    kind, subtype = mapping['kind'], mapping['subtype']
    return {'kind': kind, 'subtype': subtype,
            'org_type': (cfg.get('compat_org_type_by_subtype') or {}).get(
                '%s/%s' % (kind, subtype), org_type)}


def resolve_initial_classification(org_type: Optional[str],
                                   has_legal_entity_function: bool = False,
                                   config: Optional[Mapping[str, Any]] = None
                                   ) -> Tuple[str, str, Optional[str]]:
    """迁移/回填用：返回 (kind, subtype, conflict_reason|None)。

    规则（来自 org_domain.yaml）:
      1) 存在 legal_entity 职能 → legal_entity/company；与 org_type 不一致时记冲突；
      2) 否则按 legacy_org_type_map；
      3) 未知 org_type → operating_unit/other（若允许）并记冲突，不静默默认。
    """
    cfg = dict(config or get_config())
    legacy = cfg.get('legacy_org_type_map') or {}
    fallback_subtype = 'other'
    if fallback_subtype not in (cfg.get('subtypes_by_kind') or {}).get('operating_unit', []):
        fallback_subtype = ((cfg.get('subtypes_by_kind') or {}).get('operating_unit') or ['company'])[0]
    if has_legal_entity_function:
        reason = None
        if org_type != 'company':
            reason = "legal_entity function conflicts with org_type=%r" % (org_type,)
        return 'legal_entity', 'company', reason
    mapping = legacy.get(org_type or '')
    if mapping:
        return mapping['kind'], mapping['subtype'], None
    return 'operating_unit', fallback_subtype, "unknown org_type=%r" % (org_type,)


def validate_org_classification(kind: Optional[str], subtype: Optional[str] = None,
                                org_type: Optional[str] = None,
                                entity_store: Optional[str] = None) -> Dict[str, str]:
    """校验并归一组织分类，返回 {kind, subtype, org_type(兼容投影)}。"""
    cfg = get_config()
    kind_policy = cfg.get('org_kind_policy') or {}
    enum_kinds = set(kind_policy.keys())
    if not kind or kind not in enum_kinds:
        raise DomainError('ORG_KIND_INVALID', '非法组织分类 org_kind: %r' % (kind,), 422)
    if entity_store and (kind_policy.get(kind) or {}).get('entity_store') != entity_store:
        raise DomainError(
            'ORG_KIND_INVALID',
            '组织分类 %r 不适用于实体存储 %r（实际为 %r）' % (
                kind, entity_store, (kind_policy.get(kind) or {}).get('entity_store')), 422)
    allowed = list((cfg.get('subtypes_by_kind') or {}).get(kind) or [])
    if subtype is None:
        if org_type:
            for candidate in allowed:
                if compat_org_type(kind, candidate) == org_type:
                    subtype = candidate
                    break
        elif len(allowed) == 1:
            subtype = allowed[0]
    if not subtype or subtype not in allowed:
        raise DomainError(
            'ORG_SUBTYPE_INVALID',
            '非法 org_subtype=%r (kind=%r, allowed=%s)' % (subtype, kind, allowed), 422)
    compat = compat_org_type(kind, subtype)
    if org_type is not None and org_type != compat:
        raise DomainError(
            'ORG_SUBTYPE_MISMATCH',
            'org_type=%r 与 kind/subtype=%s/%s 派生的 %r 冲突' % (
                org_type, kind, subtype, compat), 422)
    return {'kind': kind, 'subtype': subtype, 'org_type': compat}


def get_purpose_policy(purpose: str) -> Dict[str, Any]:
    policy = (get_config().get('hierarchy_purpose_policy') or {}).get(purpose)
    if not isinstance(policy, dict):
        raise DomainError('ORG_PURPOSE_GRANT_FORBIDDEN',
                          '未知组织层级用途: %r' % (purpose,), 403)
    return dict(policy)


def is_grantable_purpose(purpose: str) -> bool:
    item = (get_config().get('hierarchy_purpose_policy') or {}).get(purpose) or {}
    return bool(item.get('can_grant_permission')) and 'org' in (item.get('scope_entities') or [])


def assert_grantable_purpose(purpose: str) -> None:
    if not is_grantable_purpose(purpose):
        raise DomainError('ORG_PURPOSE_GRANT_FORBIDDEN',
                          '该层级用途不得用于权限授予: %r' % (purpose,), 403)


def get_default_grantable_purpose() -> str:
    cfg = get_config()
    for purpose in _GRANTABLE_HIERARCHY_PURPOSE:
        if is_grantable_purpose(purpose):
            return purpose
    for purpose, item in (cfg.get('hierarchy_purpose_policy') or {}).items():
        if item.get('can_grant_permission') and 'org' in (item.get('scope_entities') or []):
            return purpose
    _invalid('缺少可用于权限授予的 hierarchy purpose')


def get_position_hierarchy_policy() -> Dict[str, Any]:
    return dict(get_config().get('position_hierarchy_policy') or {})


def get_org_role_policy() -> Dict[str, Any]:
    return dict(get_config().get('org_role_policy') or {})


def get_manager_assignee_type(org_entity: str) -> Optional[str]:
    """[ORG-ALIGN-P0-5] manager 角色按组织实体的承担者类型（单一真源）。"""
    policy = get_org_role_policy()
    mapping = policy.get('manager_assignee_type_by_org_entity') or {}
    return mapping.get(org_entity)


def get_relation_alignment() -> Dict[str, Any]:
    """[ORG-ALIGN-P0-3] 组织关系对齐策略（单一真源）。"""
    return dict(get_config().get('relation_alignment') or {})


def get_party_mirror_policy() -> Dict[str, Any]:
    return dict(get_config().get('party_mirror_policy') or {})


def should_mirror_org(kind: Optional[str] = None, subtype: Optional[str] = None,
                      functions: Optional[Iterable[str]] = None) -> bool:
    """按 party_mirror_policy 判定是否镜像为内部 Party。

    任一命中即镜像；never_mirror_subtypes 仅阻止“纯 subtype 命中”，
    不覆盖显式 mirror_functions 命中（保持既有 management_unit 行为不变）。
    """
    policy = get_party_mirror_policy()
    fn_set = set(functions or ())
    if fn_set & set(policy.get('mirror_functions') or ()):
        return True
    if subtype in set(policy.get('never_mirror_subtypes') or ()):
        return False
    if kind in set(policy.get('mirror_kinds') or ()):
        return True
    # 过渡期：legal_entity 职能投影与 kind='legal_entity' 同码 parity
    if (org_function.LEGAL_ENTITY in fn_set
            and org_function.LEGAL_ENTITY in set(policy.get('mirror_kinds') or ())):
        return True
    if subtype in set(policy.get('mirror_subtypes') or ()):
        return True
    return False


def get_versioned_fields() -> Tuple[str, ...]:
    """组织版本化字段（需调整单驱动；唯一入口 OrgAdjustmentService）。"""
    return tuple(get_config().get('versioned_fields') or ())


def get_subject_function_codes() -> Tuple[str, ...]:
    """兼容我方主体职能集合（由镜像策略派生，不再本地维护清单）。"""
    policy = get_party_mirror_policy()
    codes: List[str] = []
    if org_function.LEGAL_ENTITY in (policy.get('mirror_kinds') or ()):
        codes.append(org_function.LEGAL_ENTITY)
    for code in policy.get('mirror_functions') or ():
        if code not in codes:
            codes.append(code)
    return tuple(codes)


def iter_test_enum_provider() -> Callable[[], Dict[str, Tuple[str, ...]]]:
    """返回默认枚举提供者（测试用同一 seed 真源）。"""
    return _default_enum_codes
