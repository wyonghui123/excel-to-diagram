# -*- coding: utf-8 -*-
"""[B1-0 2026-12-23] 声明层 lint 规则（temporal_semantics / master_data_profile.merge）。

MDL-03 ERROR 声明式：temporal_semantics 取值闭集 + 与有效期字段形态一致 + 解析器目标对象必须声明。
MDL-04 ERROR 声明式：master_data_profile.merge 形态与跨表引用校验（与加载期同源）。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from meta.masterdata.lint_rules.registry import Rule, issue, register
from meta.tools import masterdata_common as common

_SPEC = 'docs/specs/spec-masterdata-ssot-b1-correctness-2026-12-23.md §2.3 / §2.4'

#: 无 schema 的历史表白名单（当前 merge 引用表均已有 schema；后续若有历史表按需显式登记）
LEGACY_MERGE_TABLES = frozenset()

_RULES: List[Rule] = []
_RULE_MAP: Dict[str, Rule] = {}


def _schemas(root: Path):
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return
    for path in sorted(schema_dir.glob('*.yaml')):
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict) or not data.get('id'):
            continue
        yield path.relative_to(root).as_posix(), data


def _field_names(data: Dict[str, Any]):
    names = set()
    for field in data.get('fields') or []:
        if isinstance(field, dict) and field.get('id'):
            names.add(str(field.get('id')))
        elif isinstance(field, str):
            names.add(field)
    return names


def _check_mdl03(root: Path) -> List[Dict[str, Any]]:
    from meta.core.declaration_schema import TEMPORAL_SEMANTICS_VALUES
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    required = {'tax_rate': 'half_open', 'currency_rate': 'as_of_latest'}
    for rel, data in _schemas(root):
        oid = str(data.get('id'))
        declared = data.get('temporal_semantics')
        fields = _field_names(data)
        declared_err = False
        if declared not in (None, ''):
            if not isinstance(declared, str) or declared not in TEMPORAL_SEMANTICS_VALUES:
                declared_err = True
                issues.append(issue(
                    _RULE_MAP['MDL-03'],
                    'temporal_semantics 取值非法: %r' % (declared,),
                    file=rel, object=oid, field='temporal_semantics',
                    fix_hint='取值必须是 half_open 或 as_of_latest',
                    baseline_key='MDL-03|%s|invalid' % rel))
            elif declared == 'half_open' and 'effective_from' not in fields:
                declared_err = True
                issues.append(issue(
                    _RULE_MAP['MDL-03'],
                    'temporal_semantics=half_open 但对象无 effective_from 字段',
                    file=rel, object=oid, field='temporal_semantics',
                    baseline_key='MDL-03|%s|field' % rel))
            elif declared == 'as_of_latest' and 'valid_from' not in fields:
                declared_err = True
                issues.append(issue(
                    _RULE_MAP['MDL-03'],
                    'temporal_semantics=as_of_latest 但对象无 valid_from 字段',
                    file=rel, object=oid, field='temporal_semantics',
                    baseline_key='MDL-03|%s|field' % rel))
        # [B3 2026-12-23] 强制覆盖面：含 effective_from 的对象必须声明 half_open（不再只覆盖白名单）
        expected = 'half_open' if 'effective_from' in fields else required.get(oid)
        if expected and not declared_err and declared != expected:
            if expected == 'half_open' and 'effective_from' in fields:
                message = '含 effective_from 的对象必须声明 temporal_semantics: half_open（实际 %r）' % (declared,)
            else:
                message = '%s 必须声明 temporal_semantics: %s（实际 %r）' % (oid, expected, declared)
            issues.append(issue(
                _RULE_MAP['MDL-03'], message,
                file=rel, object=oid, field='temporal_semantics',
                fix_hint='在 schema 顶层补 temporal_semantics: %s' % expected,
                baseline_key='MDL-03|%s|required' % rel))
    return issues


def _party_relation_roles(root: Path):
    """party_relation.role 的枚举取值集合（无法解析返回 None）。"""
    path = root / 'meta' / 'schemas' / 'party_relation.yaml'
    if not path.is_file():
        return None
    try:
        data = common.load_yaml_file(path)
    except Exception:  # noqa: BLE001
        return None
    for field in (data or {}).get('fields') or []:
        if isinstance(field, dict) and field.get('id') == 'role':
            values = []
            for item in field.get('enum_values') or []:
                if isinstance(item, dict) and item.get('value') is not None:
                    values.append(str(item.get('value')))
            return frozenset(values) if values else None
    return None


def _check_mdl04(root: Path) -> List[Dict[str, Any]]:
    from meta.core.declaration_schema import ERROR, validate_master_data_profile_merge
    root = Path(root)
    issues: List[Dict[str, Any]] = []
    schema_tables = set()
    for rel, data in _schemas(root):
        table = str(data.get('table_name') or data.get('id') or '')
        if table:
            schema_tables.add(table)
    known_tables = schema_tables | LEGACY_MERGE_TABLES
    role_enum = _party_relation_roles(root)
    for rel, data in _schemas(root):
        profile = data.get('master_data_profile')
        if not isinstance(profile, dict) or 'merge' not in profile:
            continue
        oid = str(data.get('id'))
        for decl_issue in validate_master_data_profile_merge(profile, rel):
            if decl_issue.level != ERROR:
                continue
            issues.append(issue(
                _RULE_MAP['MDL-04'], decl_issue.message,
                file=rel, object=oid, field='master_data_profile.merge',
                baseline_key='MDL-04|%s|%s' % (rel, decl_issue.path)))
        merge = profile.get('merge')
        if not isinstance(merge, dict):
            continue
        for key in ('references', 'person_references', 'person_conflict_keys'):
            for entry in merge.get(key) or []:
                if not isinstance(entry, dict):
                    continue
                table = str(entry.get('table') or '')
                if table and table not in known_tables:
                    issues.append(issue(
                        _RULE_MAP['MDL-04'],
                        'merge.%s[].table=%r 不在 schema 表集合内' % (key, table),
                        file=rel, object=oid, field='master_data_profile.merge.' + key,
                        fix_hint='登记 schema 或加入 LEGACY_MERGE_TABLES 白名单',
                        baseline_key='MDL-04|%s|table|%s' % (rel, table)))
                # 规则 4：references[].role 必须在 party_relation.role 枚举内
                role = str(entry.get('role') or '').strip()
                if key == 'references' and role and role_enum is not None \
                        and role not in role_enum:
                    issues.append(issue(
                        _RULE_MAP['MDL-04'],
                        'merge.references[].role=%r 不在 party_relation.role 枚举内' % role,
                        file=rel, object=oid,
                        field='master_data_profile.merge.references',
                        fix_hint='取值须属于 %s' % ', '.join(sorted(role_enum)),
                        baseline_key='MDL-04|%s|role|%s' % (rel, role)))
    return issues


def register_rules() -> None:
    if _RULES:
        return
    for rule in (
        Rule(rule_id='MDL-03', domain='common',
             name='temporal_semantics 声明与有效期字段一致', severity='ERROR',
             spec_ref=_SPEC, owner='masterdata-governance', check=_check_mdl03),
        Rule(rule_id='MDL-04', domain='common',
             name='master_data_profile.merge 声明与引用表一致', severity='ERROR',
             spec_ref=_SPEC, owner='masterdata-governance', check=_check_mdl04),
    ):
        _RULES.append(rule)
        _RULE_MAP[rule.rule_id] = rule
        register(rule)


register_rules()
