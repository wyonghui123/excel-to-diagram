# -*- coding: utf-8 -*-
"""[ORG-ALIGN-P0/P1/P2 2026-12-23] 组织关系对齐规则（ORG-REL-01..05）+ parity 执行器。

单一实现：所有规则从 schema 元数据（semantic_role / relations / discriminator /
projection_source / snapshot_source / legacy_registry / parity_registry / write_owners）
与 ``meta/config/org_domain.yaml`` 的 ``relation_alignment`` 策略扫描派生，
不维护对象/字段/parity 查询硬编码清单（D-ORA-12）。
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from meta.core import relation_contract as rc

RULES: Tuple[str, ...] = (
    'ORG-REL-01', 'ORG-REL-02', 'ORG-REL-03', 'ORG-REL-04', 'ORG-REL-05',
)
RULE_META: Dict[str, Dict[str, str]] = {
    rule: {'severity': 'ERROR', 'owner': 'platform-org',
           'source': 'meta/core/org_relation_contract.py'}
    for rule in RULES
}
RULE_TITLES: Dict[str, str] = {
    'ORG-REL-01': '法人实体引用对齐（target=org + org_kind=legal_entity；禁止视图目标）',
    'ORG-REL-02': 'org_unit / org_scope 语义角色与目标一致',
    'ORG-REL-03': '负责人/汇报线投影与快照声明一致',
    'ORG-REL-04': '多态组织引用 discriminator 契约与结构白名单',
    'ORG-REL-05': '豁免/投影/legacy 单一事实治理',
}
ERROR_CODES: Dict[str, str] = {
    'ORG-REL-01': 'ORG_REL_LEGAL_ENTITY',
    'ORG-REL-02': 'ORG_REL_SCOPE',
    'ORG-REL-03': 'ORG_REL_MANAGER',
    'ORG-REL-04': 'ORG_REL_POLYMORPHIC',
    'ORG-REL-05': 'ORG_REL_GOVERNANCE',
}

_GENERIC_EXEMPT_MARKERS = ('存量主数据引用字段未建模关系', 'MD-REL-05 基线')
_LEGAL_NAME_RE = re.compile(r'(^|_)(legal_entity|le_org_id)(_|$)')
_POLY_REASON_MARKERS = ('多态', '判别')
_ORG_PROFILE_KEYS = (
    'legal_entity_scope', 'employer_legal_entity', 'org_scope',
    'home_org_unit', 'security_org',
)
_PROJECTION_PROFILE_KEYS = ('manager_projection', 'position_reporting_projection')
_PERSISTED_CARDINALITIES = ('N:1', '1:1')


def issue(rule: str, *, object: str = '', field: str = '',
          relation: Optional[str] = None, path: str = '',
          message: str = '', hint: str = '', severity: str = 'error',
          ) -> Dict[str, Any]:
    return {
        'rule': rule,
        'code': ERROR_CODES.get(rule, 'ORG_REL_UNKNOWN'),
        'severity': severity,
        'object': object or '',
        'field': field or '',
        'relation': relation,
        'path': path or (('fields.%s' % field) if field else ''),
        'message': message,
        'hint': hint,
    }


def _is_view(schema: Mapping) -> bool:
    return str(schema.get('object_type') or '').strip().lower() in ('view', 'virtual') \
        or bool(schema.get('is_view'))


def _fields(schema: Mapping) -> Dict[str, Mapping]:
    result: Dict[str, Mapping] = {}
    for field in schema.get('fields') or ():
        if isinstance(field, Mapping) and field.get('id'):
            result[str(field.get('id'))] = field
    return result


def _relations(schema: Mapping) -> List[Mapping]:
    return [item for item in (schema.get('relations') or ())
            if isinstance(item, Mapping)]


def _field_relations(schema: Mapping, field_id: str) -> List[Mapping]:
    return [rel for rel in _relations(schema)
            if str(rel.get('source_field') or '') == field_id
            and rc.resolve_enforcement(rel) != 'virtual']


def _constraint_matches(relation: Mapping, constraint: Optional[Mapping]) -> bool:
    if not isinstance(constraint, Mapping) or not constraint.get('field'):
        return True
    target_constraint = relation.get('target_constraint')
    if not isinstance(target_constraint, Mapping):
        return False
    if str(target_constraint.get('field') or '') != str(constraint.get('field')):
        return False
    wanted = constraint.get('values')
    if wanted is None:
        wanted = [constraint.get('value')]
    actual = rc._constraint_values(target_constraint)
    return set(rc._jsonable(v) for v in wanted) <= set(rc._jsonable(v) for v in actual)


def _is_valid_exemption(field: Mapping) -> bool:
    if not rc.field_exemption_valid(field):
        return False
    reason = str(field.get('relation_exempt_reason') or '')
    return not any(marker in reason for marker in _GENERIC_EXEMPT_MARKERS)


def _policy_config(root: Optional[Path] = None) -> Dict[str, Any]:
    from meta.core import org_domain
    if root is not None:
        config_path = Path(root) / 'meta' / 'config' / 'org_domain.yaml'
        if config_path.is_file():
            try:
                # 兼容测试对 load_config 的 monkeypatch（无参调用）
                return org_domain.load_config()
            except Exception:  # noqa: BLE001
                pass
    return org_domain.load_config()


def _alignment(config: Mapping[str, Any]) -> Mapping[str, Any]:
    block = config.get('relation_alignment')
    return block if isinstance(block, Mapping) else {}


def _profile(alignment: Mapping[str, Any], role: str) -> Mapping[str, Any]:
    profiles = alignment.get('reference_profiles')
    if isinstance(profiles, Mapping):
        item = profiles.get(role)
        if isinstance(item, Mapping):
            return item
    return {}


def _org_related_object(oid: str, schema: Mapping, alignment: Mapping[str, Any]) -> bool:
    """判断对象是否属于组织关系治理范围（由元数据/配置派生，不写对象清单）。"""
    if oid.startswith('org'):
        return True
    mdp = schema.get('master_data_profile') if isinstance(schema.get('master_data_profile'), Mapping) else {}
    domain = str(mdp.get('domain') or '')
    if domain in ('organization', 'hcm', 'human_resources'):
        return True
    policy = alignment.get('supervisor_resolution_policy') or {}
    if oid in (policy.get('objects') or {}):
        return True
    for item in alignment.get('polymorphic_structural_objects') or ():
        if isinstance(item, Mapping) and item.get('object') == oid:
            return True
    for item in alignment.get('legacy_semantic_mappings') or ():
        if isinstance(item, Mapping) and item.get('object') == oid:
            return True
    return False


def _write_owners_entrypoints(canonical: Mapping) -> List[str]:
    owners = canonical.get('write_owners')
    result: List[str] = []
    if isinstance(owners, list):
        for item in owners:
            if not isinstance(item, Mapping):
                continue
            for key in ('entrypoints', 'allowed_entrypoints'):
                values = item.get(key)
                if isinstance(values, list):
                    result.extend(str(value) for value in values)
            if item.get('owner'):
                result.append(str(item.get('owner')))
    return result


def _resolve_policy_path(config: Mapping[str, Any], dotted: str) -> bool:
    node: Any = config
    for part in str(dotted).strip('.').split('.'):
        if not part:
            return False
        if isinstance(node, Mapping) and part in node:
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return False
        else:
            return False
    return True


def _validate_canonical_filter(source_schema: Mapping, source_field: str,
                               canonical_schema: Mapping,
                               canonical_object: str, flt: Any,
                               config: Mapping[str, Any],
                               oid: str,
                               issues: List[Dict[str, Any]]) -> None:
    if flt is None:
        return
    if not isinstance(flt, Mapping):
        issues.append(issue(
            'ORG-REL-03', object=oid, field=source_field, path='fields.%s.projection_source.canonical_filter' % source_field,
            message='canonical_filter 必须是映射'))
        return
    source_fields = _fields(source_schema)
    canonical_fields = _fields(canonical_schema)
    for key, value in flt.items():
        key = str(key)
        if key not in canonical_fields:
            issues.append(issue(
                'ORG-REL-03', object=oid, field=source_field,
                path='fields.%s.projection_source.canonical_filter.%s' % (source_field, key),
                message='canonical_filter 字段 %s 不存在于 canonical 对象 %s' % (key, canonical_object)))
            continue
        if not isinstance(value, str) or not value.strip():
            issues.append(issue(
                'ORG-REL-03', object=oid, field=source_field,
                path='fields.%s.projection_source.canonical_filter.%s' % (source_field, key),
                message='canonical_filter 值必须是非空字符串'))
            continue
        if value.startswith('$self.'):
            ref = value[len('$self.'):]
            if ref not in source_fields:
                issues.append(issue(
                    'ORG-REL-03', object=oid, field=source_field,
                    path='fields.%s.projection_source.canonical_filter.%s' % (source_field, key),
                    message='canonical_filter $self 引用不存在源字段: %s' % ref))
        elif value.startswith('$policy.'):
            path = value[len('$policy.'):]
            if not _resolve_policy_path(config, path):
                issues.append(issue(
                    'ORG-REL-03', object=oid, field=source_field,
                    path='fields.%s.projection_source.canonical_filter.%s' % (source_field, key),
                    message='canonical_filter $policy 路径不存在: %s' % path))
        else:
            allowed = rc.field_allowed_values(canonical_fields[key])
            if allowed and value not in [rc._jsonable(v) for v in allowed]:
                issues.append(issue(
                    'ORG-REL-03', object=oid, field=source_field,
                    path='fields.%s.projection_source.canonical_filter.%s' % (source_field, key),
                    message='canonical_filter 值 %r 不在 %s.%s 枚举内' % (
                        value, canonical_object, key)))


def validate_org_relations(schemas: Mapping[str, Mapping],
                           config: Optional[Mapping[str, Any]] = None,
                           *,
                           root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """执行 ORG-REL-01..05（纯元数据扫描），返回结构化 issues。"""
    if config is None:
        config = _policy_config(root)
    alignment = _alignment(config)
    issues: List[Dict[str, Any]] = []
    if not alignment:
        return [issue('ORG-REL-05', object='<config>', path='relation_alignment',
                      message='org_domain.yaml 缺少 relation_alignment 配置段')]

    profiles = alignment.get('reference_profiles') or {}
    # [ORG-ALIGN-P0-3] SEMANTIC_ROLES ↔ reference_profiles 双向校验
    try:
        from meta.core import declaration_schema as _ds
        declared_roles = set(getattr(_ds, 'SEMANTIC_ROLES', ()) or ())
        for role in sorted(profiles):
            if role not in declared_roles:
                issues.append(issue(
                    'ORG-REL-05', object='<config>',
                    path='relation_alignment.reference_profiles.%s' % role,
                    message='reference_profiles 语义角色 %s 未在 declaration_schema.SEMANTIC_ROLES 注册' % role))
    except Exception:  # noqa: BLE001
        pass
    structural = {}
    for item in alignment.get('polymorphic_structural_objects') or ():
        if isinstance(item, Mapping):
            structural[str(item.get('object'))] = item
    legacy_maps = {}
    for item in alignment.get('legacy_semantic_mappings') or ():
        if isinstance(item, Mapping):
            legacy_maps[(str(item.get('object')), str(item.get('field')))] = item
    supervisor = alignment.get('supervisor_resolution_policy') or {}
    supervisor_objects = supervisor.get('objects') or {}

    # 许可的 canonical 对象：org* 或 supervisor canonical 引用对象（元数据派生）
    canonical_governed: set = set()
    for oid, schema in schemas.items():
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        if oid.startswith('org'):
            canonical_governed.add(oid)
    for entry in supervisor_objects.values():
        if isinstance(entry, Mapping) and entry.get('canonical'):
            target = str(entry['canonical']).split('.', 1)[0]
            if target in schemas:
                canonical_governed.add(target)

    # ------------------------------------------------------------ ORG-REL-01
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping):
            continue
        # 视图禁止作为任何持久化关系 target（通用，不写死对象名）
        for relation in _relations(schema):
            target = rc.relation_target(relation)
            target_schema = schemas.get(target) if target else None
            if target_schema is not None and rc.resolve_enforcement(relation) != 'virtual' \
                    and _is_view(target_schema):
                allowed_legacy = any(
                    isinstance(item, Mapping)
                    and item.get('object') == oid
                    and item.get('relation') == str(relation.get('id') or '')
                    and item.get('target') == target
                    and item.get('owner') and item.get('expiry')
                    for item in (alignment.get('legacy_view_targets') or ())
                )
                if allowed_legacy:
                    continue
                issues.append(issue(
                    'ORG-REL-01', object=oid,
                    field=str(relation.get('source_field') or ''),
                    relation=str(relation.get('id') or '') or None,
                    path='relations.%s' % (relation.get('id') or ''),
                    message='持久化关系禁止以视图对象 %s 为 target（关系 %s）' % (
                        target, relation.get('id') or '')))
        if _is_view(schema):
            continue
        fields = _fields(schema)
        for fid, field in sorted(fields.items()):
            role = str(field.get('semantic_role') or '')
            legal_profile = profiles.get('legal_entity_scope') or profiles.get('employer_legal_entity') or {}
            is_legal = role in ('legal_entity_scope', 'employer_legal_entity') \
                or bool(_LEGAL_NAME_RE.search(fid))
            if not is_legal:
                continue
            relations = _field_relations(schema, fid)
            if relations:
                for relation in relations:
                    target = rc.relation_target(relation)
                    target_schema = schemas.get(target) or {}
                    if _is_view(target_schema):
                        issues.append(issue(
                            'ORG-REL-01', object=oid, field=fid,
                            relation=str(relation.get('id') or '') or None,
                            message='法人字段 %s 的关系目标禁止为视图: %s' % (fid, target)))
                        continue
                    if target != str(legal_profile.get('target') or 'org'):
                        issues.append(issue(
                            'ORG-REL-01', object=oid, field=fid,
                            relation=str(relation.get('id') or '') or None,
                            message='法人字段 %s 关系目标必须为 org（当前 %s）' % (fid, target)))
                    if not _constraint_matches(relation, legal_profile.get('constraint')):
                        issues.append(issue(
                            'ORG-REL-01', object=oid, field=fid,
                            relation=str(relation.get('id') or '') or None,
                            message='法人字段 %s 关系缺少 target_constraint {field: org_kind, value: legal_entity}' % fid))
            else:
                if not (field.get('snapshot_source') and _is_valid_exemption(field)):
                    issues.append(issue(
                        'ORG-REL-01', object=oid, field=fid,
                        message='法人字段 %s 既无 org 目标关系，也非带 snapshot_source+精确豁免的快照' % fid,
                        hint='建 application 关系 target=org + org_kind=legal_entity，或声明快照'))
            # value_help 视图候选面谓词一致性（只读候选面与 profile 谓词一致）
            value_help = field.get('value_help') if isinstance(field.get('value_help'), Mapping) else {}
            source = value_help.get('source') if isinstance(value_help.get('source'), Mapping) else {}
            target_bo = str(source.get('target_bo') or '')
            if target_bo:
                target_schema = schemas.get(target_bo)
                if target_schema is not None and _is_view(target_schema):
                    constraint = legal_profile.get('constraint') or {}
                    view_def = str(target_schema.get('view_definition') or '')
                    if constraint.get('field') and (
                            str(constraint.get('field')) not in view_def
                            or str(constraint.get('value')) not in view_def):
                        issues.append(issue(
                            'ORG-REL-01', object=oid, field=fid,
                            path='fields.%s.value_help' % fid,
                            message='value_help 视图 %s 谓词与 profile 约束不一致（需含 %s=%s）' % (
                                target_bo, constraint.get('field'), constraint.get('value'))))

    # ------------------------------------------------------------ ORG-REL-02
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        for fid, field in sorted(_fields(schema).items()):
            role = str(field.get('semantic_role') or '')
            if role in _ORG_PROFILE_KEYS and role not in ('legal_entity_scope', 'employer_legal_entity'):
                prof = _profile(alignment, role)
                expected_target = str(prof.get('target') or '')
                relations = _field_relations(schema, fid)
                matched = [rel for rel in relations
                           if rc.relation_target(rel) == expected_target
                           and rc.normalize_cardinality(rel.get('cardinality')) in _PERSISTED_CARDINALITIES]
                if not matched:
                    actual = sorted({rc.relation_target(rel) for rel in relations})
                    issues.append(issue(
                        'ORG-REL-02', object=oid, field=fid,
                        message='语义角色 %s 字段 %s 必须存在 target=%s 的 N:1/1:1 关系（当前 %s）' % (
                            role, fid, expected_target, actual or '无')))
                if role == 'org_scope':
                    if any(rc.relation_target(rel) == 'org_unit' for rel in relations):
                        issues.append(issue(
                            'ORG-REL-02', object=oid, field=fid,
                            message='org_scope 字段 %s 禁止指向 org_unit' % fid))
                    description = str(field.get('description') or '')
                    if any(marker in description for marker in ('组织单元', '人事组织', 'org_units.id')):
                        issues.append(issue(
                            'ORG-REL-02', object=oid, field=fid,
                            message='org_scope 字段 %s 描述不得写组织单元/人事组织（实际对应 orgs.id）' % fid))
                if role == 'home_org_unit' and any(rc.relation_target(rel) == 'org' for rel in relations):
                    issues.append(issue(
                        'ORG-REL-02', object=oid, field=fid,
                        message='home_org_unit 字段 %s 不得指向 org（必须 org_unit）' % fid))
            # 历史名实不符字段登记校验（org_scope + org_unit_id 命名组合唯一白名单）
            if role == 'org_scope' and fid.endswith('org_unit_id'):
                registered = legacy_maps.get((oid, fid))
                if not registered:
                    issues.append(issue(
                        'ORG-REL-02', object=oid, field=fid,
                        message='字段名 %s 与 org_scope 组合属于历史名实不符，但未在 legacy_semantic_mappings 登记' % fid))
                elif str(registered.get('semantic_role')) != role \
                        or str(registered.get('target')) != str(_profile(alignment, role).get('target') or 'org'):
                    issues.append(issue(
                        'ORG-REL-02', object=oid, field=fid,
                        message='legacy_semantic_mappings 登记与字段声明不一致: %s.%s' % (oid, fid)))
        # 登记的 legacy 映射必须仍保持 org_scope 声明
        for (map_oid, map_field), entry in legacy_maps.items():
            if map_oid != oid:
                continue
            field = _fields(schema).get(map_field)
            if field is None:
                continue
            declared_role = str(field.get('semantic_role') or '')
            if declared_role != str(entry.get('semantic_role')):
                issues.append(issue(
                    'ORG-REL-02', object=oid, field=map_field,
                    message='历史名实不符字段 %s 必须声明 semantic_role=%s' % (
                        map_field, entry.get('semantic_role'))))

    # ------------------------------------------------------------ ORG-REL-03
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        fields = _fields(schema)
        guard_names = {
            str(item.get('name') or '') for item in (schema.get('guards') or ())
            if isinstance(item, Mapping)
        }
        for fid, field in sorted(fields.items()):
            role = str(field.get('semantic_role') or '')
            projection = field.get('projection_source')
            if isinstance(projection, Mapping):
                canonical_object = str(projection.get('canonical_object') or '')
                canonical_field = str(projection.get('canonical_field') or '')
                writer = str(projection.get('writer') or '')
                canonical_schema = schemas.get(canonical_object)
                if canonical_schema is None:
                    issues.append(issue(
                        'ORG-REL-03', object=oid, field=fid,
                        path='fields.%s.projection_source' % fid,
                        message='projection_source.canonical_object 不存在: %s' % canonical_object))
                else:
                    if canonical_field and canonical_field not in _fields(canonical_schema):
                        issues.append(issue(
                            'ORG-REL-03', object=oid, field=fid,
                            path='fields.%s.projection_source' % fid,
                            message='projection_source.canonical_field=%s 不存在于 %s' % (
                                canonical_field, canonical_object)))
                    _validate_canonical_filter(
                        schema, fid, canonical_schema, canonical_object,
                        projection.get('canonical_filter'), config, oid, issues)
                    # 组织相关 canonical 必须声明 write_owners 且包含 writer
                    if canonical_object in canonical_governed:
                        entrypoints = _write_owners_entrypoints(canonical_schema)
                        if not entrypoints:
                            issues.append(issue(
                                'ORG-REL-05', object=oid, field=fid,
                                path='fields.%s.projection_source.writer' % fid,
                                message='canonical 对象 %s 未声明 write_owners.entrypoints' % canonical_object))
                        elif writer and writer not in entrypoints:
                            issues.append(issue(
                                'ORG-REL-05', object=oid, field=fid,
                                path='fields.%s.projection_source.writer' % fid,
                                message='projection_source.writer=%s 不在 canonical 对象 %s 的 write_owners 中' % (
                                    writer, canonical_object)))
                if role in _PROJECTION_PROFILE_KEYS and not fid.startswith('is_'):
                    prof = _profile(alignment, role)
                    if prof.get('require_canonical_filter') and not projection.get('canonical_filter'):
                        issues.append(issue(
                            'ORG-REL-03', object=oid, field=fid,
                            path='fields.%s.projection_source.canonical_filter' % fid,
                            message='投影字段 %s 必须声明 canonical_filter（限定 canonical 口径）' % fid))
                    if not field.get('deprecated') and not (
                            guard_names & {'org_projection_readonly', 'org_manager_projection'}):
                        issues.append(issue(
                            'ORG-REL-03', object=oid, field=fid,
                            message='投影字段 %s 必须标记 deprecated 或声明只读守卫' % fid))
            elif role in _PROJECTION_PROFILE_KEYS and not fid.startswith('is_'):
                issues.append(issue(
                    'ORG-REL-03', object=oid, field=fid,
                    message='语义角色 %s 字段 %s 必须声明 projection_source' % (role, fid)))
            # 快照来源校验
            snapshot = field.get('snapshot_source')
            if isinstance(snapshot, Mapping):
                for key in ('object', 'field', 'via', 'sync'):
                    if not str(snapshot.get(key) or '').strip():
                        issues.append(issue(
                            'ORG-REL-03', object=oid, field=fid,
                            path='fields.%s.snapshot_source' % fid,
                            message='snapshot_source 缺少必填键 %s' % key))
                snap_obj = str(snapshot.get('object') or '')
                snap_field = str(snapshot.get('field') or '')
                snap_schema = schemas.get(snap_obj)
                if snap_obj and snap_schema is None:
                    issues.append(issue(
                        'ORG-REL-03', object=oid, field=fid,
                        path='fields.%s.snapshot_source' % fid,
                        message='snapshot_source.object 不存在: %s' % snap_obj))
                elif snap_schema is not None and snap_field and snap_field not in _fields(snap_schema):
                    issues.append(issue(
                        'ORG-REL-03', object=oid, field=fid,
                        path='fields.%s.snapshot_source' % fid,
                        message='snapshot_source.field=%s 不存在于 %s' % (snap_field, snap_obj)))
                via = str(snapshot.get('via') or '')
                if via:
                    via_fields = [token for token in re.split(r'[+,]', via) if token.strip()]
                    for via_field in via_fields:
                        if via_field.strip() not in fields:
                            issues.append(issue(
                                'ORG-REL-03', object=oid, field=fid,
                                path='fields.%s.snapshot_source.via' % fid,
                                message='snapshot_source.via 字段不存在于源对象: %s' % via_field.strip()))
                if (fid.endswith('_id') or 'manager' in fid or 'legal' in fid) \
                        and not _is_valid_exemption(field) \
                        and not _field_relations(schema, fid):
                    issues.append(issue(
                        'ORG-REL-03', object=oid, field=fid,
                        message='快照字段 %s 必须声明精确 relation_exempt_*（owner/expiry/具体理由）' % fid))
        # 主管解析模式显式声明（D-ORA-10）：存在 manager_projection 字段的对象必须在策略中登记
        for fid, field in sorted(fields.items()):
            if str(field.get('semantic_role') or '') != 'manager_projection':
                continue
            if not fid.endswith('_id'):
                continue
            entry = supervisor_objects.get(oid)
            if not isinstance(entry, Mapping) or str(entry.get('field') or '') != fid:
                issues.append(issue(
                    'ORG-REL-03', object=oid, field=fid,
                    message='对象 %s 主管投影字段 %s 未在 supervisor_resolution_policy.objects 显式声明解析模式' % (
                        oid, fid)))

    # 主管解析模式策略本身一致性（配置引用对象/字段/canonical 必须存在）
    allowed_modes = set(supervisor.get('allowed_modes') or ())
    for oid, entry in sorted(supervisor_objects.items()):
        if not isinstance(entry, Mapping):
            continue
        schema = schemas.get(oid)
        if schema is None:
            issues.append(issue(
                'ORG-REL-03', object=oid, path='relation_alignment.supervisor_resolution_policy',
                message='supervisor_resolution_policy 引用不存在对象: %s' % oid))
            continue
        if str(entry.get('mode') or '') not in allowed_modes:
            issues.append(issue(
                'ORG-REL-03', object=oid, field=str(entry.get('field') or ''),
                message='主管解析模式非法: %r' % entry.get('mode')))
        field_id = str(entry.get('field') or '')
        if field_id and field_id not in _fields(schema):
            issues.append(issue(
                'ORG-REL-03', object=oid, field=field_id,
                message='supervisor_resolution_policy.field 不存在于对象字段'))
        canonical = str(entry.get('canonical') or '')
        if canonical:
            parts = canonical.split('.', 1)
            if len(parts) != 2 or parts[0] not in schemas \
                    or parts[1] not in _fields(schemas.get(parts[0], {})):
                issues.append(issue(
                    'ORG-REL-03', object=oid, field=field_id,
                    message='supervisor_resolution_policy.canonical 不存在: %s' % canonical))

    # ------------------------------------------------------------ ORG-REL-04
    for oid, entry in sorted(structural.items()):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping):
            issues.append(issue(
                'ORG-REL-04', object=oid,
                message='polymorphic_structural_objects 引用不存在对象: %s' % oid))
            continue
        fields = _fields(schema)
        discriminators = entry.get('discriminators') or {}
        for fid in entry.get('fields') or ():
            fid = str(fid)
            if fid not in fields:
                issues.append(issue(
                    'ORG-REL-04', object=oid, field=fid,
                    message='结构多态字段不存在: %s.%s' % (oid, fid)))
                continue
            relations = _field_relations(schema, fid)
            discriminated = [rel for rel in relations if isinstance(rel.get('discriminator'), Mapping)]
            if len(discriminated) < 2:
                issues.append(issue(
                    'ORG-REL-04', object=oid, field=fid,
                    message='结构多态字段 %s 必须声明 >=2 条带 discriminator 的关系' % fid))
                continue
            disc_field = str(discriminators.get(fid) or '')
            bad = [rel for rel in discriminated
                   if str((rel.get('discriminator') or {}).get('field') or '') != disc_field]
            if bad:
                issues.append(issue(
                    'ORG-REL-04', object=oid, field=fid,
                    message='多态字段 %s 的 discriminator.field 必须统一为 %s' % (fid, disc_field)))
            values = []
            for rel in discriminated:
                if rc.resolve_enforcement(rel) == 'database':
                    issues.append(issue(
                        'ORG-REL-04', object=oid, field=fid,
                        relation=str(rel.get('id') or '') or None,
                        message='多态关系 %s 禁止 database FK' % (rel.get('id') or '')))
                target = rc.relation_target(rel)
                if _is_view(schemas.get(target) or {}):
                    issues.append(issue(
                        'ORG-REL-04', object=oid, field=fid,
                        relation=str(rel.get('id') or '') or None,
                        message='多态关系目标禁止为视图: %s' % target))
                values.append(rc._jsonable((rel.get('discriminator') or {}).get('value')))
            if len(set(values)) != len(values):
                issues.append(issue(
                    'ORG-REL-04', object=oid, field=fid,
                    message='多态关系 discriminator.value 存在重复: %r' % values))
            source_disc = fields.get(disc_field)
            allowed = rc.field_allowed_values(source_disc) if source_disc else []
            if allowed and not set(values) >= set(rc._jsonable(v) for v in allowed):
                issues.append(issue(
                    'ORG-REL-04', object=oid, field=fid,
                    message='多态关系 discriminator 值未覆盖 %s 全部枚举: %r/%r' % (
                        disc_field, values, allowed)))
    # 非结构对象禁止通用 (entity,id) 多态 / 多态豁免（D-ORA-09）
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        if oid in structural:
            continue
        for fid, field in sorted(_fields(schema).items()):
            reason = str(field.get('relation_exempt_reason') or '')
            is_generic_poly = (
                (fid in ('org_id', 'assignee_id', 'target_id', 'parent_org_id')
                 and any(marker in reason for marker in _POLY_REASON_MARKERS))
                or any(isinstance(rel.get('discriminator'), Mapping)
                       for rel in _relations(schema) if str(rel.get('source_field') or '') == fid)
            )
            if is_generic_poly:
                issues.append(issue(
                    'ORG-REL-04', object=oid, field=fid,
                    message='业务对象 %s.%s 禁止通用多态引用（仅 infrastructure/角色表白名单允许，D-ORA-09）' % (
                        oid, fid)))

    # ------------------------------------------------------------ ORG-REL-05
    config_legacy = {}
    for item in config.get('legacy_fields') or ():
        if isinstance(item, Mapping):
            config_legacy[(str(item.get('object') or ''), str(item.get('field') or ''))] = item
    for item in config.get('legacy_tables') or ():
        if isinstance(item, Mapping):
            canonical = str(item.get('canonical') or '')
            if 'org_legal_entity' in canonical:
                issues.append(issue(
                    'ORG-REL-05', object=str(item.get('table') or ''), path='legacy_tables',
                    message='legacy_tables canonical 不得指向视图 org_legal_entity: %s' % canonical))
    for (oid, fid), entry in config_legacy.items():
        canonical = str(entry.get('canonical') or '')
        if 'org_legal_entity' in canonical:
            issues.append(issue(
                'ORG-REL-05', object=oid, field=fid, path='legacy_fields',
                message='legacy_fields canonical 不得指向只读视图 org_legal_entity: %s' % canonical))

    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping) or _is_view(schema):
            continue
        # schema legacy_registry 块必须与 org_domain.yaml legacy_fields 逐条一致
        for index, item in enumerate(schema.get('legacy_registry') or ()):
            if not isinstance(item, Mapping):
                continue
            key = (str(item.get('object') or oid), str(item.get('field') or ''))
            expected = config_legacy.get(key)
            path = 'legacy_registry[%d]' % index
            if expected is None:
                issues.append(issue(
                    'ORG-REL-05', object=oid, path=path,
                    message='schema legacy_registry 条目未在 org_domain.yaml legacy_fields 注册: %s.%s' % key))
                continue
            for field_key in ('canonical', 'mode', 'removal_gate', 'owner'):
                left = str(item.get(field_key) or '')
                right = str(expected.get(field_key) or '')
                if left != right:
                    issues.append(issue(
                        'ORG-REL-05', object=oid, field=key[1], path=path + '.' + field_key,
                        message='legacy_registry 与 org_domain.yaml legacy_fields 不一致（%s.%s.%s）' % (
                            key[0], key[1], field_key)))
        for fid, field in sorted(_fields(schema).items()):
            reason = str(field.get('relation_exempt_reason') or '')
            if reason:
                role = str(field.get('semantic_role') or '')
                org_related = (
                    role in _ORG_PROFILE_KEYS
                    or role in _PROJECTION_PROFILE_KEYS
                    or bool(re.search(r'(^|_)(org_id|org_unit_id|legal_entity|le_org_id|manager_employee_id|manager_id|security_org_id|owner_org_id)(_|$)', fid))
                    or any(rc.relation_target(rel) in ('org', 'org_unit')
                           for rel in _field_relations(schema, fid))
                )
                if org_related and any(marker in reason for marker in _GENERIC_EXEMPT_MARKERS):
                    issues.append(issue(
                        'ORG-REL-05', object=oid, field=fid,
                        message='组织相关引用字段 %s 禁止使用通用基线豁免理由' % fid,
                        hint='建关系或补充具体语义分类 + owner + expiry'))
                if org_related and not rc.field_exemption_valid(field):
                    issues.append(issue(
                        'ORG-REL-05', object=oid, field=fid,
                        message='组织相关豁免 %s.%s 缺少 owner/expiry 或理由不合法' % (oid, fid)))
    # 重复 issue 去重/稳定排序
    seen = set()
    unique: List[Dict[str, Any]] = []
    for item in issues:
        key = (item.get('rule'), item.get('object'), item.get('field'),
               item.get('relation'), item.get('path'), item.get('message'))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    unique.sort(key=lambda item: (
        item.get('rule') or '', item.get('object') or '',
        item.get('field') or '', item.get('relation') or '',
        item.get('path') or '', item.get('message') or ''))
    return unique


def summarize(issues: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    items = list(issues)
    by_rule: Dict[str, int] = {rule: 0 for rule in RULES}
    for item in items:
        rule = str(item.get('rule') or '')
        if rule in by_rule:
            by_rule[rule] += 1
    errors = [item for item in items
              if str(item.get('severity') or 'error').lower() == 'error']
    warnings = [item for item in items if item not in errors]
    return {
        'issues': len(items),
        'errors': len(errors),
        'warnings': len(warnings),
        'by_rule': by_rule,
    }


# ------------------------------------------------------------------ parity 执行器
PARITY_REQUIRED_KEYS = ('name', 'kind', 'owner')


def collect_parity_entries(schemas: Mapping[str, Mapping]) -> List[Dict[str, Any]]:
    """从各 schema 对象 ``parity_registry`` 元数据通用收集 parity 声明。"""
    entries: List[Dict[str, Any]] = []
    for oid in sorted(schemas):
        schema = schemas.get(oid)
        if not isinstance(schema, Mapping):
            continue
        for index, item in enumerate(schema.get('parity_registry') or ()):
            if not isinstance(item, Mapping):
                continue
            entry = dict(item)
            entry['object'] = oid
            entry['index'] = index
            entries.append(entry)
    return entries


def validate_parity_entries(schemas: Mapping[str, Mapping]) -> List[str]:
    errors: List[str] = []
    for entry in collect_parity_entries(schemas):
        oid = entry.get('object')
        name = str(entry.get('name') or '')
        label = '%s.%s' % (oid, name or 'parity[%d]' % entry.get('index', 0))
        for key in PARITY_REQUIRED_KEYS:
            if not str(entry.get(key) or '').strip():
                errors.append('parity %s 缺少 %s' % (label, key))
        kind = str(entry.get('kind') or '')
        if kind != 'sql':
            errors.append('parity %s kind 不支持: %r（仅 sql）' % (label, kind))
        query = str(entry.get('query') or entry.get('sql') or '').strip()
        if not query:
            errors.append('parity %s 缺少 query/sql' % label)
        elif not re.match(r'\s*(select|with)\b', query, re.I | re.S):
            errors.append('parity %s 查询必须是只读 SELECT/WITH' % label)
        severity = entry.get('severity')
        if severity is not None and str(severity) not in ('error', 'warn'):
            errors.append('parity %s severity 非法: %r' % (label, severity))
        threshold = entry.get('threshold')
        if threshold is not None:
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
                errors.append('parity %s threshold 必须是数值' % label)
    return errors


def execute_parity(schemas: Mapping[str, Mapping], *,
                   db_path: Optional[str] = None,
                   root: Optional[Path] = None) -> Dict[str, Any]:
    """按 schema 元数据执行 parity SQL，阈值越界按 severity 报错/告警。"""
    results: List[Dict[str, Any]] = []
    errors: List[str] = validate_parity_entries(schemas)
    warnings: List[str] = []
    entries = collect_parity_entries(schemas)
    from meta.core.backend_contracts import BACKEND_SQLITE, get_profile
    env_constants = get_profile(BACKEND_SQLITE).env_constants
    path_candidates = [
        db_path,
        os.environ.get(env_constants['sqlite_path']),
        os.environ.get(env_constants['sqlite_path_alias']),
    ]
    if root is not None:
        path_candidates.append(str(Path(root) / 'meta' / 'architecture.db'))
    resolved = next((str(item) for item in path_candidates
                     if item and Path(str(item)).is_file()), None)
    for entry in entries:
        result = {
            'object': entry.get('object'),
            'name': entry.get('name'),
            'kind': entry.get('kind'),
            'severity': str(entry.get('severity') or 'error'),
            'threshold': entry.get('threshold'),
            'value': None,
            'status': 'pending',
            'owner': entry.get('owner'),
        }
        query = str(entry.get('query') or entry.get('sql') or '').strip()
        if resolved is None:
            result['status'] = 'skipped'
            result['reason'] = 'database_unavailable'
            results.append(result)
            continue
        if not query or not re.match(r'\s*(select|with)\b', query, re.I | re.S):
            result['status'] = 'error'
            result['reason'] = 'invalid_query'
            results.append(result)
            continue
        try:
            conn = sqlite3.connect(resolved)
            try:
                row = conn.execute(query).fetchone()
            finally:
                conn.close()
            value = row[0] if row else 0
            result['value'] = value
            threshold = entry.get('threshold')
            exceeded = False
            if threshold is not None and isinstance(value, (int, float)):
                exceeded = value > threshold
            result['status'] = 'failed' if exceeded else 'passed'
            if exceeded:
                message = 'parity %s.%s 值 %s 超过阈值 %s' % (
                    entry.get('object'), entry.get('name'), value, threshold)
                if result['severity'] == 'warn':
                    warnings.append(message)
                else:
                    errors.append(message)
        except sqlite3.OperationalError as exc:
            if 'no such table' in str(exc):
                result['status'] = 'skipped'
                result['reason'] = 'table_missing'
            else:
                result['status'] = 'error'
                result['reason'] = '%s: %s' % (type(exc).__name__, exc)
        except Exception as exc:  # noqa: BLE001
            result['status'] = 'error'
            result['reason'] = '%s: %s' % (type(exc).__name__, exc)
        results.append(result)
    skipped = [item for item in results if item.get('status') == 'skipped']
    return {
        'executed': resolved is not None,
        'database': resolved,
        'results': results,
        'skipped': len(skipped),
        'errors': errors,
        'warnings': warnings,
    }


def check_org_relations(schemas: Mapping[str, Mapping], *, config: Optional[Mapping[str, Any]] = None,
                        root: Optional[Path] = None) -> Dict[str, Any]:
    issues = validate_org_relations(schemas, config, root=root)
    return {'issues': issues, 'summary': summarize(issues)}
