# -*- coding: utf-8 -*-
"""费控路由权限绑定检查（EX-05）。

校验:
  1. `expense_bp` / `self_expense_bp` 全部 rule 的视图函数带 `_permission_binding`
     （或登记在 `meta/config/expense_route_waivers.yaml` 且仅含分类字段）；
  2. `kind=action` 的 action_ref 必须存在于费控 YAML `action_runtime`；
  3. `kind=permission` / action 权限码必须存在于 `authorization.permissions`；
  4. 全部费控 YAML `seeds.permissions` 是 `authorization.permissions` 子集。
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict, List

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / 'meta' / 'schemas'
WAIVER_PATH = ROOT / 'meta' / 'config' / 'expense_route_waivers.yaml'
ALLOWED_WAIVER_KEYS = {'method', 'rule', 'kind', 'reason', 'owner'}


def load_schema_index() -> Dict[str, Any]:
    permissions = set()
    actions: Dict[str, str] = {}
    seed_permissions = set()
    for path in sorted(SCHEMA_DIR.glob('expense_*.yaml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        if not isinstance(doc, dict):
            continue
        for code in ((doc.get('authorization') or {}).get('permissions') or {}).values():
            if code:
                permissions.add(str(code))
        for seed in (doc.get('seeds') or {}).get('permissions') or []:
            seed_permissions.add(str(seed))
        for item in doc.get('action_runtime') or []:
            if isinstance(item, dict) and item.get('action_ref'):
                actions[str(item['action_ref'])] = str(item.get('permission') or '')
    return {'permissions': permissions, 'actions': actions,
            'seed_permissions': seed_permissions}


def load_waivers() -> List[Dict[str, Any]]:
    if not WAIVER_PATH.exists():
        return []
    data = yaml.safe_load(WAIVER_PATH.read_text(encoding='utf-8')) or {}
    items = data.get('waivers') if isinstance(data, dict) else data
    return [dict(item) for item in (items or []) if isinstance(item, dict)]


def _binding_of(view) -> Any:
    seen = set()
    current = view
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        binding = getattr(current, '_permission_binding', None)
        if binding:
            return binding
        current = getattr(current, '__wrapped__', None)
    return None


def collect_bindings() -> List[Dict[str, Any]]:
    from flask import Flask
    from meta.api.expense_api import expense_bp, self_expense_bp
    app = Flask(__name__)
    app.register_blueprint(expense_bp)
    app.register_blueprint(self_expense_bp)
    endpoints = []
    for rule in app.url_map.iter_rules():
        if rule.endpoint in ('static', 'static_files'):
            continue
        view = app.view_functions.get(rule.endpoint)
        methods = sorted(method for method in (rule.methods or set())
                         if method not in ('HEAD', 'OPTIONS'))
        for method in methods or ['GET']:
            endpoints.append({
                'method': method,
                'rule': str(rule),
                'endpoint': rule.endpoint,
                'binding': _binding_of(view),
            })
    endpoints.sort(key=lambda item: (item['rule'], item['method']))
    return endpoints


def check_bindings() -> Dict[str, Any]:
    index = load_schema_index()
    issues: List[str] = []
    # 权限声明覆盖：seeds.permissions 必须是 authorization.permissions 子集
    for code in sorted(index['seed_permissions'] - index['permissions']):
        issues.append('seeds.permissions 未在 authorization.permissions 声明: %s' % code)
    waivers = load_waivers()
    for waiver in waivers:
        extra = set(waiver) - ALLOWED_WAIVER_KEYS
        if extra:
            issues.append('豁免项含禁止字段 %s（禁止存权限值）: %s'
                          % (sorted(extra), waiver.get('rule')))
        if waiver.get('kind') not in ('standard_crud', 'read_only',
                                      'assistant', 'integration'):
            issues.append('豁免 kind 非法: %s' % waiver)
    waiver_keys = {(w.get('method'), w.get('rule')) for w in waivers}
    endpoints = []
    try:
        endpoints = collect_bindings()
    except Exception as exc:  # noqa: BLE001
        issues.append('无法导入费控蓝图: %s' % exc)
    for endpoint in endpoints:
        binding = endpoint['binding']
        key = (endpoint['method'], endpoint['rule'])
        if not binding:
            if key not in waiver_keys:
                issues.append('路由未绑定权限且无豁免: %s %s'
                              % (endpoint['method'], endpoint['rule']))
            continue
        kind, value = binding.get('kind'), str(binding.get('value') or '')
        if kind == 'action':
            if value not in index['actions']:
                issues.append('action_ref 未在 action_runtime 声明: %s (%s %s)'
                              % (value, endpoint['method'], endpoint['rule']))
            elif not index['actions'][value]:
                issues.append('action_runtime 缺 permission: %s' % value)
            elif index['actions'][value] not in index['permissions']:
                issues.append('action 权限码未在 authorization.permissions 声明: %s'
                              % index['actions'][value])
        elif kind == 'permission':
            if value not in index['permissions']:
                issues.append('权限码未在 authorization.permissions 声明: %s (%s %s)'
                              % (value, endpoint['method'], endpoint['rule']))
        else:
            issues.append('未知绑定类型 %s (%s %s)'
                          % (kind, endpoint['method'], endpoint['rule']))
    return {'endpoints': len(endpoints), 'waivers': len(waivers),
            'issues': issues}


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    result = check_bindings()
    if args.json:
        import json
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print('[check_expense_route_bindings] endpoints=%d waivers=%d issues=%d'
              % (result['endpoints'], result['waivers'], len(result['issues'])))
        for issue in result['issues']:
            print('  - %s' % issue)
    return 1 if result['issues'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
