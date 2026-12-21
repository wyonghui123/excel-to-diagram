# -*- coding: utf-8 -*-
"""MG-04 权限/菜单单源门禁（MGI spec §4.2，通用化 quality 权限菜单测试）。

检查：
  1. schema authorization.permissions 中的权限码必须在迁移/初始化脚本中存在定义；
  2. 迁移 MENUS 的 required_permissions 引用权限码必须存在；
  3. 迁移 *_GRANTS 默认授权集的权限码必须存在；
  4. 迁移 MENUS 的 menu_code 必须在 init_menu_permissions.py 保留/声明集合中。

用法：
  python -m meta.tools.masterdata_permission_menu_gate [--root .] [--json out.json] [--strict]
退出码：0 通过；1 ERROR；2 运行异常。
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from meta.tools import masterdata_common as common

_RULE = 'MG-04'
_SPEC = 'docs/specs/spec-masterdata-governance-infra-2026-12-21.md §4.2 MG-04'
_PERM_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*:[a-z][a-z0-9_]*$")
_QUOTED_RE = re.compile(r"['\"]([A-Za-z][A-Za-z0-9_]*:[a-z][a-z0-9_]*)['\"]")


def _literal(node: ast.AST) -> Any:
    try:
        return ast.literal_eval(node)
    except Exception:  # noqa: BLE001
        return None


def _iter_assignments(path: Path, names_predicate):
    try:
        tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
    except SyntaxError:
        return
    for node in tree.body:
        value_node = None
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(names_predicate(n) for n in targets):
                value_node = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) \
                and names_predicate(node.target.id):
            value_node = node.value
        if value_node is None:
            continue
        data = _literal(value_node)
        if data is not None:
            yield data


def _perm_codes_from_assignments(root: Path) -> Set[str]:
    codes: Set[str] = set()
    mig_dir = root / 'meta' / 'migrations'
    if mig_dir.exists():
        for path in sorted(mig_dir.glob('v*.py')):
            text = path.read_text(encoding='utf-8', errors='replace')
            codes.update(_QUOTED_RE.findall(text))
    init = root / 'meta' / 'scripts' / 'init_menu_permissions.py'
    if init.exists():
        codes.update(_QUOTED_RE.findall(init.read_text(encoding='utf-8', errors='replace')))
    return codes


def _masterdata_schema_ids(root: Path) -> Set[str]:
    """主数据类对象：有 master_data_profile 或在 masterdata_scope.required_first_batch。"""
    ids: Set[str] = set()
    schema_dir = root / 'meta' / 'schemas'
    if schema_dir.exists():
        for path in sorted(schema_dir.glob('*.yaml')):
            try:
                data = common.load_yaml_file(path)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(data, dict) and data.get('master_data_profile'):
                ids.add(str(data.get('id') or path.stem))
    scope_path = root / 'meta' / 'config' / 'masterdata_scope.yaml'
    if scope_path.exists():
        try:
            scope = common.load_yaml_file(scope_path)
        except Exception:  # noqa: BLE001
            scope = {}
        for item in (scope or {}).get('required_first_batch') or ():
            ids.add(str(item))
    return ids


def _schema_permissions(root: Path) -> List[tuple]:
    result = []
    schema_dir = root / 'meta' / 'schemas'
    if not schema_dir.exists():
        return result
    md_ids = _masterdata_schema_ids(root)
    for path in sorted(schema_dir.glob('*.yaml')):
        try:
            data = common.load_yaml_file(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(data, dict):
            continue
        object_id = str(data.get('id') or path.stem)
        if object_id not in md_ids:
            continue  # §1.4：主数据专属治理不强制普通 BO
        perms = ((data.get('authorization') or {}).get('permissions') or {})
        if isinstance(perms, dict):
            for key, value in perms.items():
                values = value if isinstance(value, (list, tuple)) else [value]
                for code in values:
                    if isinstance(code, str) and code:
                        result.append(('meta/schemas/%s' % path.name,
                                       object_id, str(key), code))
    return result


def run_permission_menu_gate(
        root: Optional[Path] = None,
        *,
        strict: bool = False,
) -> Dict[str, Any]:
    root = Path(root or common.default_root())
    issues: List[Dict[str, Any]] = []
    known_perms = _perm_codes_from_assignments(root)
    mig_dir = root / 'meta' / 'migrations'

    # 1. schema authorization 权限码必须有定义
    for file_rel, object_id, key, code in _schema_permissions(root):
        if code not in known_perms:
            issues.append(common.make_issue(
                _RULE, 'schema 权限码 %s 未在任何迁移/初始化权限种子中定义' % code,
                check_id=_RULE, file=file_rel, object=object_id, field=key,
                fix_hint='在权限迁移中补 %s 权限行，或修正 schema authorization.permissions' % code,
                spec_ref=_SPEC))

    # 2/3/4. 迁移 MENUS 与 *_GRANTS
    init_path = root / 'meta' / 'scripts' / 'init_menu_permissions.py'
    retained_menus: Set[str] = set()
    if init_path.exists():
        init_text = init_path.read_text(encoding='utf-8', errors='replace')
        retained_menus.update(re.findall(r"'menu_code'\s*:\s*'([a-zA-Z0-9_-]+)'", init_text))
        for data in _iter_assignments(init_path, lambda n: n in (
                'MIGRATION_OWNED_MENUS', 'LEGACY_MENUS', 'RETAINED_MENUS')):
            if isinstance(data, (list, tuple, set)):
                retained_menus.update(str(item) for item in data)

    if mig_dir.exists():
        for path in sorted(mig_dir.glob('v*.py')):
            file_rel = 'meta/migrations/%s' % path.name
            rel_file = file_rel
            # MENUS 声明
            for data in _iter_assignments(path, lambda n: n == 'MENUS'):
                if not isinstance(data, (list, tuple)):
                    continue
                for menu in data:
                    if not isinstance(menu, dict):
                        continue
                    menu_code = str(menu.get('menu_code') or '')
                    if not menu_code:
                        continue
                    req = menu.get('required_permissions') or ()
                    if isinstance(req, str):
                        try:
                            parsed = json.loads(req)
                            req = parsed if isinstance(parsed, list) else [parsed]
                        except Exception:  # noqa: BLE001
                            req = [req]
                    for code in req if isinstance(req, (list, tuple)) else ():
                        if not isinstance(code, str) or not _PERM_RE.match(code):
                            continue
                        if code not in known_perms:
                            issues.append(common.make_issue(
                                _RULE, '菜单 %s 的 required_permissions 引用未定义权限 %s'
                                % (menu_code, code), check_id=_RULE, file=file_rel,
                                object=menu_code, field='required_permissions',
                                fix_hint='先创建权限行 %s，或修正菜单 required_permissions' % code,
                                spec_ref=_SPEC))
                    if init_path.exists() and menu_code not in retained_menus:
                        issues.append(common.make_issue(
                            _RULE, '迁移菜单 %s 未登记 init_menu_permissions.py 保留名单（会被 stale 清理）'
                            % menu_code, check_id=_RULE, file=file_rel,
                            object=menu_code, field='menu_code',
                            fix_hint='在 init_menu_permissions.py MIGRATION_OWNED_MENUS 登记 %s' % menu_code,
                            spec_ref=_SPEC))
            # *_GRANTS 授权集
            try:
                tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
            except SyntaxError:
                tree = None
            if tree is not None:
                for node in tree.body:
                    name = None
                    value_node = None
                    if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                            and isinstance(node.targets[0], ast.Name):
                        name, value_node = node.targets[0].id, node.value
                    elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                        name, value_node = node.target.id, node.value
                    if not name or not name.endswith('_GRANTS'):
                        continue
                    data = _literal(value_node)
                    if not isinstance(data, (list, tuple, set)):
                        continue
                    for item in data:
                        codes = item if isinstance(item, (list, tuple)) else [item]
                        for code in codes:
                            if isinstance(code, str) and _PERM_RE.match(code) \
                                    and code not in known_perms:
                                issues.append(common.make_issue(
                                    _RULE, '默认授权集 %s 引用未定义权限 %s' % (name, code),
                                    check_id=_RULE, file=file_rel, object=name,
                                    field='grant', fix_hint='补权限行 %s 或修正授权集' % code,
                                    spec_ref=_SPEC))

    baselines = common.load_baselines(root)
    entries = baselines.get('gate') or []
    flagged, matched = common.apply_baseline(issues, entries)
    extra = common.baseline_meta_issues(baselines)
    extra.extend(common.stale_baseline_issues(entries, matched, segment='gate'))
    has_error = any(i.get('severity') == 'ERROR' and not i.get('baseline_hit')
                    for i in flagged)
    checks = [common.fail_check(_RULE, flagged) if has_error
              else common.pass_check(_RULE, flagged)]
    return common.build_report(
        'masterdata_permission_menu_gate', root, checks,
        extra_issues=extra, strict=strict)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='MG-04 权限/菜单单源门禁')
    parser.add_argument('--root', default='')
    parser.add_argument('--json', nargs='?', const='-', default='')
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args(argv)
    try:
        root = Path(args.root).resolve() if args.root else common.default_root()
        report = run_permission_menu_gate(root, strict=args.strict)
    except Exception as exc:  # noqa: BLE001
        print('ERROR: masterdata_permission_menu_gate 运行异常: %s' % exc, file=sys.stderr)
        return 2
    common.emit_report(report, args.json)
    if args.json != '-':
        common.print_report_lines(report)
    return common.report_exit_code(report)


if __name__ == '__main__':
    sys.exit(main())
