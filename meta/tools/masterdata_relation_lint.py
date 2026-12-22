# -*- coding: utf-8 -*-
"""身份/角色主数据关系契约 lint（MD-IDR 2026-12-22）。

范围：
  - 身份/角色对象：party / party_relation / customer_account / vendor_account /
    carrier / person_profile / employee / user / resource；
  - 任意声明了关系契约扩展键（enforcement / role_constraint / target_constraint /
    merge_policy / merge_exempt_reason）的关系。

规则：
  IDR-REL-01 关系 target 必须存在；source/target 字段必须存在
  IDR-REL-02 cardinality 必须为合法字符串枚举（N:1 / 1:N / 1:1 / N:N）
  IDR-REL-03 enforcement 仅允许 database / application
  IDR-REL-04 role_constraint / target_constraint 结构合法且目标字段存在
  IDR-REL-05 merge_policy 合法（或显式 merge_exempt_reason）
  IDR-REL-06 身份对象必备关系声明 / 快照字段来源 / resource 主体 guard
  IDR-REL-07 身份对象 deprecated 字段必须登记通用 legacy_registry（退场闸门）
  IDR-REL-08 身份对象同名歧义引用字段必须声明合法 semantic_role

用法：
  python -m meta.tools.masterdata_relation_lint [--root .] [--json]
退出码：0 通过；1 存在违规。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from meta.core import yaml_compat
from meta.core import legacy_registry
from meta.core.declaration_schema import SEMANTIC_ROLES

load_yaml = yaml_compat.safe_load

RULES = (
    'IDR-REL-01', 'IDR-REL-02', 'IDR-REL-03',
    'IDR-REL-04', 'IDR-REL-05', 'IDR-REL-06',
    'IDR-REL-07', 'IDR-REL-08',
)

#: 规则元数据（MD-META-05：ssot_lint 统一输出 rules[]，新增规则必须同步登记）
RULE_META: Dict[str, Dict[str, str]] = {
    rule: {'severity': 'ERROR', 'owner': 'domain-identity',
           'source': 'meta/tools/masterdata_relation_lint.py'}
    for rule in RULES
}

IDENTITY_OBJECTS = (
    'party', 'party_relation', 'customer_account', 'vendor_account',
    'carrier', 'person_profile', 'employee', 'user', 'resource',
)
IDENTITY_SNAPSHOT_FIELDS = {
    'customer_account': ('name',),
    'vendor_account': ('name',),
    'carrier': ('code', 'name'),
    'employee': ('name',),
    'user': ('display_name',),
}
VALID_CARDINALITIES = frozenset({'N:1', '1:N', '1:1', 'N:N'})
VALID_ENFORCEMENTS = frozenset({'database', 'application'})
VALID_MERGE_POLICIES = frozenset({
    'redirect', 'account_relation', 'relation_dedupe', 'person_extension',
    'role_via_subject', 'preserve_history', 'exempt',
})
PARTY_TARGETS = frozenset({'party', 'party_relation', 'person_profile'})
# [SSOT-G2 2026-12-22] 身份域同名歧义引用字段 -> 必须声明 semantic_role
IDENTITY_SEMANTIC_ROLE_FIELDS = {
    'party': ('org_id', 'merged_into_party_id'),
    'party_relation': ('party1_id', 'party2_id', 'le_org_id'),
    'customer_account': ('relation_id',),
    'vendor_account': ('relation_id',),
    'carrier': ('party_id',),
    'person_profile': ('party_id',),
    'employee': ('org_id', 'manager_employee_id', 'supplier_party_id', 'position_id'),
    'user': ('party_id', 'primary_org_id', 'sso_user_id'),
    'resource': ('org_id', 'cost_center_id', 'party_id',
                 'external_worker_id', 'person_ref'),
}
EXTENDED_RELATION_KEYS = frozenset({
    'enforcement', 'role_constraint', 'target_constraint',
    'merge_policy', 'merge_exempt_reason',
})


def _schema_dir(root: Path) -> Path:
    candidate = Path(root) / 'meta' / 'schemas'
    if candidate.exists():
        return candidate
    return Path(root) / 'schemas'


def load_schemas(root: Path) -> Dict[str, Dict[str, Any]]:
    schemas: Dict[str, Dict[str, Any]] = {}
    for path in sorted(_schema_dir(Path(root)).glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        try:
            data = load_yaml(path.read_text(encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001 - 由 schema_lint/sync_schema 报告语法错误
            continue
        if isinstance(data, dict):
            schemas[str(data.get('id') or path.stem)] = data
    return schemas


def _fields(schema: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {
        str(item.get('id')): item
        for item in (schema.get('fields') or [])
        if isinstance(item, dict) and item.get('id')
    }


def _issue(rule: str, object_id: str, relation_id: str, message: str,
           field: str = '') -> Dict[str, str]:
    return {
        'rule': rule,
        'object': object_id,
        'relation': relation_id,
        'field': field,
        'message': message,
    }


def _check_constraint(
        rule: str, object_id: str, relation_id: str, name: str,
        constraint: Any, target_schema: Optional[Dict[str, Any]],
        issues: List[Dict[str, str]]) -> None:
    if constraint is None:
        return
    if not isinstance(constraint, dict):
        issues.append(_issue(rule, object_id, relation_id,
                             '%s 必须是映射' % name))
        return
    field = str(constraint.get('field') or '').strip()
    if not field:
        issues.append(_issue(rule, object_id, relation_id,
                             '%s.field 必填' % name))
        return
    if target_schema is not None and field not in _fields(target_schema):
        issues.append(_issue(rule, object_id, relation_id,
                             '%s.field=%s 不存在于目标对象' % (name, field), field))
    has_value = 'value' in constraint and constraint.get('value') is not None
    values = constraint.get('values')
    if not has_value and not (isinstance(values, list) and values):
        issues.append(_issue(rule, object_id, relation_id,
                             '%s 需要 value 或非空 values' % name, field))


def lint_relations(root: Optional[Path] = None,
                   schemas: Optional[Dict[str, Dict[str, Any]]] = None
                   ) -> List[Dict[str, str]]:
    root = Path(root or Path(__file__).resolve().parents[2])
    if schemas is None:
        schemas = load_schemas(root)
    issues: List[Dict[str, str]] = []
    for object_id, schema in sorted(schemas.items()):
        fields = _fields(schema)
        seen_ids: set = set()
        for index, relation in enumerate(schema.get('relations') or []):
            if not isinstance(relation, dict):
                continue
            relation_id = str(relation.get('id') or 'relations[%d]' % index)
            extended = bool(set(relation) & EXTENDED_RELATION_KEYS)
            if object_id not in IDENTITY_OBJECTS and not extended:
                continue
            if relation_id in seen_ids:
                issues.append(_issue('IDR-REL-01', object_id, relation_id,
                                     '关系 id 重复'))
            seen_ids.add(relation_id)

            target = str(relation.get('target') or relation.get('target_object') or '')
            target_schema = schemas.get(target)
            if not target:
                issues.append(_issue('IDR-REL-01', object_id, relation_id,
                                     '缺少 target'))
            elif target_schema is None:
                issues.append(_issue('IDR-REL-01', object_id, relation_id,
                                     'target 对象不存在: %s' % target))
            target_field = str(relation.get('target_field') or 'id')
            if target_schema is not None and target_field not in _fields(target_schema):
                issues.append(_issue(
                    'IDR-REL-01', object_id, relation_id,
                    'target_field=%s 不存在于目标对象 %s' % (target_field, target),
                    target_field))
            source_field = str(relation.get('source_field') or '')
            if source_field and source_field not in fields:
                issues.append(_issue(
                    'IDR-REL-01', object_id, relation_id,
                    'source_field=%s 不存在于源对象' % source_field, source_field))

            cardinality = relation.get('cardinality')
            if not isinstance(cardinality, str) \
                    or cardinality not in VALID_CARDINALITIES:
                issues.append(_issue(
                    'IDR-REL-02', object_id, relation_id,
                    'cardinality 必须为合法字符串枚举（实际 %r）' % (cardinality,)))

            enforcement = relation.get('enforcement', 'database')
            if enforcement not in VALID_ENFORCEMENTS:
                issues.append(_issue(
                    'IDR-REL-03', object_id, relation_id,
                    'enforcement 非法: %r' % (enforcement,)))

            _check_constraint('IDR-REL-04', object_id, relation_id,
                              'role_constraint', relation.get('role_constraint'),
                              target_schema, issues)
            _check_constraint('IDR-REL-04', object_id, relation_id,
                              'target_constraint', relation.get('target_constraint'),
                              target_schema, issues)

            policy = str(relation.get('merge_policy') or '')
            exempt = str(relation.get('merge_exempt_reason') or '')
            if policy and policy not in VALID_MERGE_POLICIES:
                issues.append(_issue(
                    'IDR-REL-05', object_id, relation_id,
                    'merge_policy 非法: %s' % policy))
            if target in PARTY_TARGETS and not policy and not exempt:
                issues.append(_issue(
                    'IDR-REL-05', object_id, relation_id,
                    '指向 %s 的关系必须声明 merge_policy 或 merge_exempt_reason'
                    % target))
    return issues


def lint_identity_contracts(root: Optional[Path] = None,
                            schemas: Optional[Dict[str, Dict[str, Any]]] = None
                            ) -> List[Dict[str, str]]:
    root = Path(root or Path(__file__).resolve().parents[2])
    if schemas is None:
        schemas = load_schemas(root)
    issues: List[Dict[str, str]] = []

    def rels(object_id: str) -> List[Dict[str, Any]]:
        return [r for r in (schemas.get(object_id, {}).get('relations') or [])
                if isinstance(r, dict)]

    def find_rel(object_id: str, source_field: Optional[str] = None,
                 target: Optional[str] = None) -> Optional[Dict[str, Any]]:
        for relation in rels(object_id):
            if source_field and relation.get('source_field') != source_field:
                continue
            if target and relation.get('target') != target:
                continue
            return relation
        return None

    for object_id, field_names in IDENTITY_SNAPSHOT_FIELDS.items():
        schema = schemas.get(object_id)
        if not schema:
            issues.append(_issue('IDR-REL-06', object_id, '',
                                 '身份对象 schema 缺失'))
            continue
        fields = _fields(schema)
        for field_name in field_names:
            field_def = fields.get(field_name)
            if field_def is None:
                continue
            snapshot = field_def.get('snapshot_source')
            if not isinstance(snapshot, dict) or not snapshot.get('object') \
                    or not snapshot.get('field'):
                issues.append(_issue(
                    'IDR-REL-06', object_id, '',
                    '角色身份字段 %s 必须声明 snapshot_source' % field_name,
                    field_name))

    expectations = {
        'customer_account': ('party_relation', 'customer', 'account_relation'),
        'vendor_account': ('party_relation', 'vendor', 'account_relation'),
    }
    for object_id, (target, role, policy) in expectations.items():
        relation = find_rel(object_id, 'relation_id', target)
        if relation is None:
            issues.append(_issue('IDR-REL-06', object_id, '',
                                 '缺少 relation_id -> %s 的关系声明' % target))
            continue
        if relation.get('enforcement') != 'application':
            issues.append(_issue('IDR-REL-06', object_id,
                                 str(relation.get('id')), '账户关系必须 application 强制'))
        constraint = relation.get('role_constraint') or {}
        if not isinstance(constraint, dict) or constraint.get('field') != 'role' \
                or constraint.get('value') != role:
            issues.append(_issue('IDR-REL-06', object_id,
                                 str(relation.get('id')),
                                 'role_constraint 必须为 role=%s' % role))
        if relation.get('merge_policy') != policy:
            issues.append(_issue('IDR-REL-06', object_id,
                                 str(relation.get('id')),
                                 'merge_policy 必须为 %s' % policy))
        guards = [g for g in (schemas.get(object_id, {}).get('guards') or [])
                  if isinstance(g, dict)
                  and g.get('name') == 'relation_target_exists'
                  and (g.get('params') or {}).get('relation_id')
                  == str(relation.get('id'))]
        if not guards:
            issues.append(_issue(
                'IDR-REL-06', object_id, str(relation.get('id')),
                '必须声明 relation_target_exists guard（声明式守卫）'))

    for object_id in ('customer_account', 'vendor_account'):
        if object_id not in schemas:
            continue
        if find_rel(object_id, 'default_payment_term_id', 'payment_term') is None:
            issues.append(_issue(
                'IDR-REL-06', object_id, '',
                '缺少 %s.default_payment_term_id -> payment_term 关系' % object_id))

    carrier = find_rel('carrier', 'party_id', 'party')
    if carrier is None:
        issues.append(_issue('IDR-REL-06', 'carrier', '',
                             '缺少 carrier.party_id -> party 关系'))
    elif carrier.get('merge_policy') != 'redirect':
        issues.append(_issue('IDR-REL-06', 'carrier',
                             str(carrier.get('id')),
                             'carrier_to_party merge_policy 必须为 redirect'))

    profile = find_rel('person_profile', 'party_id', 'party')
    if profile is None:
        issues.append(_issue('IDR-REL-06', 'person_profile', '',
                             '缺少 person_profile.party_id -> party 关系'))
    elif profile.get('merge_policy') != 'person_extension':
        issues.append(_issue('IDR-REL-06', 'person_profile',
                             str(profile.get('id')),
                             'person_profile_to_party merge_policy 必须为 person_extension'))

    if find_rel('user', 'party_id', 'party') is None:
        issues.append(_issue('IDR-REL-06', 'user', '',
                             '缺少 user.party_id -> party 关系'))
    if find_rel('user', 'primary_org_id', 'org') is None:
        issues.append(_issue('IDR-REL-06', 'user', '',
                             '缺少 user.primary_org_id -> org 关系'))

    employee = schemas.get('employee', {})
    if find_rel('employee', 'person_profile_id', 'person_profile') is None:
        issues.append(_issue('IDR-REL-06', 'employee', '',
                             '缺少 employee.person_profile_id -> person_profile 关系'))

    party_relation = schemas.get('party_relation', {})
    for field_name in ('party1_id', 'party2_id'):
        if find_rel('party_relation', field_name, 'party') is None:
            issues.append(_issue('IDR-REL-06', 'party_relation', '',
                                 '缺少 party_relation.%s -> party 关系' % field_name))

    resource = schemas.get('resource')
    if resource:
        guards = [g for g in (resource.get('guards') or [])
                  if isinstance(g, dict)
                  and g.get('name') == 'resource_subject_consistency']
        if not guards:
            issues.append(_issue('IDR-REL-06', 'resource', '',
                                 '缺少 resource_subject_consistency guard 声明'))
        else:
            params = guards[0].get('params') or {}
            allowed = params.get('allowed_fields')
            kind_field = _fields(resource).get('resource_kind') or {}
            enum_values = {
                str(item.get('value'))
                for item in (kind_field.get('enum_values') or [])
                if isinstance(item, dict) and item.get('value') is not None
            }
            if not isinstance(allowed, dict) or not allowed:
                issues.append(_issue('IDR-REL-06', 'resource', '',
                                     'resource_subject_consistency 缺少 allowed_fields'))
            else:
                missing_kinds = sorted(enum_values - set(allowed))
                if missing_kinds:
                    issues.append(_issue(
                        'IDR-REL-06', 'resource', '',
                        'resource guard allowed_fields 未覆盖类型: %s'
                        % ','.join(missing_kinds)))
                resource_fields = _fields(resource)
                for kind, names in allowed.items():
                    for name in (names or []):
                        if str(name) not in resource_fields:
                            issues.append(_issue(
                                'IDR-REL-06', 'resource', '',
                                'resource guard 引用不存在字段: %s(%s)' % (name, kind),
                                str(name)))

    # IDR-REL-07: deprecated 字段必须登记通用退场注册表（配置存在时强制）
    has_config = any((root / rel).exists() for rel in legacy_registry.CONFIG_RELS)
    if has_config:
        registry_fields = {
            (str(item.get('object')), str(item.get('field')))
            for item in (legacy_registry.build_registry(root).get('legacy_fields') or ())
            if isinstance(item, dict)
        }
        for object_id in IDENTITY_OBJECTS:
            schema = schemas.get(object_id)
            if not schema:
                continue
            for field_name, field_def in _fields(schema).items():
                if field_def.get('deprecated') is not True:
                    continue
                if (object_id, field_name) not in registry_fields:
                    issues.append(_issue(
                        'IDR-REL-07', object_id, '',
                        'deprecated 字段未登记 legacy_registry: %s.%s'
                        % (object_id, field_name), field_name))

    # IDR-REL-08: 同名歧义引用字段必须声明合法 semantic_role
    for object_id, field_names in IDENTITY_SEMANTIC_ROLE_FIELDS.items():
        schema = schemas.get(object_id)
        if not schema:
            continue
        fields = _fields(schema)
        for field_name in field_names:
            field_def = fields.get(field_name)
            if field_def is None:
                issues.append(_issue(
                    'IDR-REL-08', object_id, '',
                    '语义角色校验引用了不存在字段: %s.%s' % (object_id, field_name),
                    field_name))
                continue
            role = field_def.get('semantic_role')
            if role not in SEMANTIC_ROLES:
                issues.append(_issue(
                    'IDR-REL-08', object_id, '',
                    '字段 %s.%s 缺少合法 semantic_role（实际=%r）'
                    % (object_id, field_name, role), field_name))
    return issues


def collect_issues(root: Optional[Path] = None,
                   schemas: Optional[Dict[str, Dict[str, Any]]] = None
                   ) -> List[Dict[str, str]]:
    # 只解析一次全部 schema，供两条规则复用（避免全量 YAML 解析两遍）
    if schemas is None:
        schemas = load_schemas(Path(root or Path(__file__).resolve().parents[2]))
    return (lint_relations(root, schemas=schemas)
            + lint_identity_contracts(root, schemas=schemas))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='身份/角色主数据关系契约 lint')
    parser.add_argument('--root', default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    issues = collect_issues(Path(args.root))
    if args.json:
        print(json.dumps(issues, ensure_ascii=False, indent=2))
    elif issues:
        for item in issues:
            print('[%s] %s/%s: %s' % (
                item['rule'], item['object'], item['relation'] or '-', item['message']))
        print('FAILED: %d 项身份/角色关系契约问题' % len(issues))
    else:
        print('OK: 身份/角色关系契约通过')
    return 1 if issues else 0


if __name__ == '__main__':
    raise SystemExit(main())
