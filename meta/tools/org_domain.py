# -*- coding: utf-8 -*-
"""[OD-P0 2026-12-18] 组织域策略/枚举/schema 引用门禁。

用法:
  python -m meta.tools.org_domain --check
  python -m meta.tools.org_domain --json

检查项:
  1) org_domain.yaml 结构/策略闭包/枚举引用通过 org_domain.validate_config；
  2) org_function.ALL 与 org_function_type 枚举双向 parity；
  3) 组织域 schema 字段/枚举引用与策略一致（org_kind/org_subtype/org_type/org_unit）；
  4) 镜像策略与 party_internal 视图谓词一致（若已切换 kind 谓词）；
  5) 代码层无第二份词表副本（OrgPartyMirrorService / 服务层常量扫描）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from meta.core import org_domain, org_function  # noqa: E402
from meta.core import yaml_compat as yaml  # noqa: E402
from meta.core.domain_error import DomainError  # noqa: E402

SCHEMAS_DIR = ROOT / 'meta' / 'schemas'


def _load_schema(name: str) -> Dict[str, Any]:
    path = SCHEMAS_DIR / ('%s.yaml' % name)
    if not path.exists():
        return {}
    with open(path, 'r', encoding='utf-8') as handle:
        return yaml.safe_load(handle) or {}


def _field(schema: Dict[str, Any], field_id: str) -> Dict[str, Any]:
    for item in schema.get('fields') or ():
        if isinstance(item, dict) and item.get('id') == field_id:
            return item
    return {}


def _enum_values(field: Dict[str, Any]) -> List[str]:
    values = []
    for item in field.get('enum_values') or ():
        values.append(str(item.get('value') if isinstance(item, dict) else item))
    return values


def _enum_ref_ok(field: Dict[str, Any], enum_type_id: str) -> bool:
    if field.get('enum_type') == enum_type_id:
        return True
    if (field.get('ui') or {}).get('enum_type') == enum_type_id:
        return True
    if (field.get('semantics') or {}).get('enum_type_ref') == enum_type_id:
        return True
    source = (field.get('value_help') or {}).get('source') or {}
    return source.get('type') == 'enum' and source.get('enum_type_id') == enum_type_id


def check_schemas(config: Dict[str, Any]) -> List[str]:
    problems: List[str] = []
    enum_codes = org_domain.enum_codes()

    org = _load_schema('org')
    if org:
        org_type_codes = _enum_values(_field(org, 'org_type'))
        for field_id, enum_type_id in (('org_kind', 'org_kind'), ('org_subtype', 'org_subtype')):
            field = _field(org, field_id)
            if not field:
                # P0 阶段 schema 字段尚未落地时不判失败（P1 落地后必检）
                continue
            if not _enum_ref_ok(field, enum_type_id):
                problems.append('org.%s 未引用元数据枚举 %s' % (field_id, enum_type_id))
            values = _enum_values(field)
            if values and set(values) != set(enum_codes.get(enum_type_id) or ()):
                problems.append('org.%s enum_values 与元数据枚举 %s 不一致' % (
                    field_id, enum_type_id))
        if _field(org, 'org_type') and not org_type_codes:
            problems.append('org.org_type 缺少兼容投影枚举声明')
        if _field(org, 'org_type'):
            semantics = _field(org, 'org_type').get('semantics') or {}
            if not semantics.get('readonly_always'):
                problems.append('org.org_type 必须声明只读兼容投影 (semantics.readonly_always)')

    unit = _load_schema('org_unit')
    if unit:
        unit_types = set(_enum_values(_field(unit, 'org_type')))
        allowed = set((config.get('subtypes_by_kind') or {}).get('hcm_org') or ())
        if unit_types and unit_types != allowed:
            problems.append('org_unit.org_type 枚举与 subtypes_by_kind.hcm_org 不一致: %s' % (
                sorted(unit_types ^ allowed)))

    functions_schema = _load_schema('org_functions')
    if functions_schema:
        field = _field(functions_schema, 'function_type')
        if field:
            if not _enum_ref_ok(field, 'org_function_type'):
                problems.append('org_functions.function_type 未引用元数据枚举 org_function_type')
            behavior = (field.get('value_help') or {}).get('behavior') or {}
            if behavior.get('validation') is not True or behavior.get('binding_strength') != 'strict':
                problems.append('org_functions.function_type 缺少 strict value_help 校验声明')

    # 视图谓词与策略一致（P1 落地后必检）
    le_view = _load_schema('org_legal_entity')
    vd = ' '.join(str(le_view.get('view_definition') or '').split())
    if vd and 'org_kind' in vd:
        kind_code = 'legal_entity'
        if "'%s'" % kind_code not in vd:
            problems.append('org_legal_entity 视图未按 kind=%r 谓词生成' % kind_code)
    party_view = _load_schema('party_internal')
    pvd = ' '.join(str(party_view.get('view_definition') or '').split())
    if pvd and 'org_kind' in pvd:
        policy = config.get('party_mirror_policy') or {}
        for code in policy.get('mirror_kinds') or ():
            if "'%s'" % code not in pvd:
                problems.append('party_internal 视图缺 mirror_kinds 值 %r' % code)
        for code in policy.get('mirror_subtypes') or ():
            if "'%s'" % code not in pvd:
                problems.append('party_internal 视图缺 mirror_subtypes 值 %r' % code)
        for code in policy.get('mirror_functions') or ():
            if "'%s'" % code not in pvd:
                problems.append('party_internal 视图缺 mirror_functions 值 %r' % code)

    return problems


def _scan_second_vocab() -> List[str]:
    """扫描服务/核心代码中的第二份词表副本。"""
    problems: List[str] = []
    mirror_path = ROOT / 'meta' / 'services' / 'org_party_mirror_service.py'
    if mirror_path.exists():
        text = mirror_path.read_text(encoding='utf-8')
        if re.search(r'^SUBJECT_FUNCTIONS\s*=', text, re.MULTILINE):
            problems.append('org_party_mirror_service.py 存在本地 SUBJECT_FUNCTIONS 清单副本')

    kind_codes = set(org_domain.enum_codes().get('org_kind') or ())
    subtype_codes = set(org_domain.enum_codes().get('org_subtype') or ())
    func_codes = set(org_function.ALL)
    literal_re = re.compile(r"['\"]([a-z_]+)['\"]")
    scan_roots = [ROOT / 'meta' / 'core', ROOT / 'meta' / 'services']
    allowed_files = {
        'org_domain.py', 'org_domain_enums.py', 'org_domain_config.py',
        'org_function.py', 'org_adjustment_service.py', 'org_hierarchy_service.py',
        'position_hierarchy_service.py', 'org_role_service.py',
        'org_classification_service.py', 'org_security_mapping.py',
    }
    for root in scan_roots:
        if not root.exists():
            continue
        for path in root.glob('*.py'):
            if path.name in allowed_files:
                continue
            text = path.read_text(encoding='utf-8')
            literals = set(literal_re.findall(text))
            for label, codes in (('org_kind', kind_codes),
                                 ('org_subtype', subtype_codes),
                                 ('org_function', func_codes)):
                # 命中 3 个以上同词表字面量视为疑似第二份清单
                hit = literals & codes
                if len(hit) >= 3:
                    problems.append('%s 疑似硬编码 %s 词表副本: %s' % (
                        path.relative_to(ROOT).as_posix(), label, sorted(hit)))
    return problems


def run_check() -> List[str]:
    problems: List[str] = []
    try:
        config = org_domain.load_config(force_reload=True)
    except DomainError as exc:
        return ['%s: %s' % (exc.code, exc.message)]
    try:
        org_domain.assert_org_function_enum_parity()
    except DomainError as exc:
        problems.append('%s: %s' % (exc.code, exc.message))
    problems.extend(check_schemas(config))
    problems.extend(_scan_second_vocab())
    return problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='组织域策略/枚举/元数据引用门禁')
    parser.add_argument('--check', action='store_true', help='执行检查')
    parser.add_argument('--json', action='store_true', help='JSON 输出')
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 0
    problems = run_check()
    if args.json:
        print(json.dumps({'ok': not problems, 'problems': problems},
                         ensure_ascii=False, indent=2))
    elif problems:
        print('FAIL: org_domain 门禁 %d 处问题' % len(problems))
        for item in problems:
            print('  - %s' % item)
    else:
        print('OK: org_domain 策略/枚举/schema 引用全绿')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
