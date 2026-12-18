# -*- coding: utf-8 -*-
"""从费控 BO YAML 生成前端元数据产物（PF-17 / EX-05）。

产物（全部为只读投影，文件头标注 AUTO-GENERATED, DO NOT EDIT）：
  · `src/generated/expenseViewMetadata.json`：ui_view_config/字段标签/枚举/动作权限
  · `src/generated/expenseRoutes.js`：由 `seeds.menus` + `ui_view_config.route` 生成路由
  · `meta/generated/expense_menus.json`：菜单声明投影（seeds.menus）

`--check`：只比对不写入，任何差异返回非 0（契约测试/CI 使用）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / 'meta' / 'schemas'
OUT_PATH = ROOT / 'src' / 'generated' / 'expenseViewMetadata.json'
ROUTES_PATH = ROOT / 'src' / 'generated' / 'expenseRoutes.js'
MENUS_PATH = ROOT / 'meta' / 'generated' / 'expense_menus.json'

HEADER = 'AUTO-GENERATED, DO NOT EDIT (source: meta/schemas/expense_*.yaml; tool: meta/tools/gen_expense_ui_config.py)'


def _docs() -> List[Dict[str, Any]]:
    result = []
    for path in sorted(SCHEMA_DIR.glob('expense_*.yaml')):
        doc = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        if isinstance(doc, dict) and doc.get('id'):
            result.append(doc)
    return result


def build_metadata() -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for doc in _docs():
        object_id = doc.get('id')
        field_labels: Dict[str, str] = {}
        enum_options: Dict[str, Dict[str, str]] = {}
        for field in doc.get('fields') or []:
            field_id = field.get('id')
            if not field_id:
                continue
            if field.get('name'):
                field_labels[field_id] = field['name']
            values = field.get('enum_values') or []
            if values:
                options: Dict[str, str] = {}
                for item in values:
                    value = item.get('value', item.get('code'))
                    if value is not None:
                        options[str(value)] = item.get('label') or str(value)
                enum_options[field_id] = options
        action_permissions = {
            item.get('action_ref'): item.get('permission')
            for item in (doc.get('action_runtime') or [])
            if item.get('action_ref')
        }
        result[object_id] = {
            'name': doc.get('name'),
            'ui_view_config': doc.get('ui_view_config') or {},
            'field_labels': field_labels,
            'enum_options': enum_options,
            'action_permissions': action_permissions,
        }
    return result


def build_menus() -> List[Dict[str, Any]]:
    menus: List[Dict[str, Any]] = []
    for doc in _docs():
        for item in (doc.get('seeds') or {}).get('menus') or []:
            if not isinstance(item, dict) or not item.get('menu_code'):
                continue
            entry = dict(item)
            entry['_object_type'] = doc.get('id')
            menus.append(entry)
    menus.sort(key=lambda item: (int(item.get('sort_order') or 0), item['menu_code']))
    return menus


def build_routes() -> List[Dict[str, Any]]:
    routes: List[Dict[str, Any]] = []
    for doc in _docs():
        route_cfg = ((doc.get('ui_view_config') or {}).get('route')
                     if isinstance(doc.get('ui_view_config'), dict) else None)
        if not isinstance(route_cfg, dict) or not route_cfg.get('component'):
            continue
        menu_components = route_cfg.get('menu_components') or {}
        menu_route_names = route_cfg.get('menu_route_names') or {}
        for menu in (doc.get('seeds') or {}).get('menus') or []:
            if not isinstance(menu, dict) or not menu.get('menu_path'):
                continue
            menu_code = menu.get('menu_code')
            component = (menu_components.get(menu_code)
                         if isinstance(menu_components, dict) else None) \
                or route_cfg.get('component')
            route_name = ((menu_route_names.get(menu_code)
                           if isinstance(menu_route_names, dict) else None)
                          or (route_cfg.get('route_name')
                              if len((doc.get('seeds') or {}).get('menus') or []) == 1
                              else menu_code))
            routes.append({
                'path': menu.get('menu_path'),
                'name': route_name or menu_code,
                'component': component,
                'title': menu.get('menu_name') or route_cfg.get('route_name') or menu_code,
                'sort_order': int(menu.get('sort_order') or 0),
                'menu_code': menu_code,
            })
    routes.sort(key=lambda item: item['sort_order'])
    return routes


def render_routes_js(routes: List[Dict[str, Any]]) -> str:
    lines = ['// %s' % HEADER, 'export default [']
    for route in routes:
        lines.append('  {')
        lines.append("    path: %s," % json.dumps(route['path'], ensure_ascii=False))
        lines.append("    name: %s," % json.dumps(route['name'], ensure_ascii=False))
        lines.append("    component: () => import(%s),"
                     % json.dumps(route['component'], ensure_ascii=False))
        lines.append("    meta: { title: %s, requiresAuth: true }"
                     % json.dumps(route['title'], ensure_ascii=False))
        lines.append('  }%s' % (',' if route is not routes[-1] else ''))
    lines.append(']')
    return '\n'.join(lines) + '\n'


def render_menus_json(menus: List[Dict[str, Any]]) -> str:
    payload = {'_meta': {'generated': HEADER}, 'menus': menus}
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n'


def render_metadata_json(metadata: Dict[str, Any]) -> str:
    return json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + '\n'


def _outputs() -> Dict[Path, str]:
    metadata = build_metadata()
    return {
        OUT_PATH: render_metadata_json(metadata),
        MENUS_PATH: render_menus_json(build_menus()),
        ROUTES_PATH: render_routes_js(build_routes()),
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true',
                        help='只比对不写入，存在差异返回 1')
    args = parser.parse_args(argv)
    outputs = _outputs()
    if args.check:
        changed = []
        for path, content in outputs.items():
            current = path.read_text(encoding='utf-8') if path.exists() else None
            if current != content:
                changed.append(str(path))
        if changed:
            print('[gen_expense_ui_config] --check 差异: %s' % ', '.join(changed))
            return 1
        print('[gen_expense_ui_config] --check OK')
        return 0
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        print('generated %s' % path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
