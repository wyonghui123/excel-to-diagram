# -*- coding: utf-8 -*-
"""page_type 跨端契约（F5 / spec-platform-layering-domain-axis-refinement §12.3 M3）。

唯一可写源：``meta/schemas/menu.yaml`` 的 ``page_type.enum_values``；
派生消费端：``src/router/pageRegistry.js`` 的 ``PAGE_TYPE`` /
``PAGE_TYPE_COMPONENTS`` / ``PAGE_TYPE_ROUTE_TEMPLATES``（只读，不生成代码）。

规则：
  1. ``PAGE_TYPE`` 取值集合 == 菜单枚举值（排除分组容器空串）；
  2. 每个枚举值必须有动态渲染器，或登记在 ``RENDERLESS_WHITELIST``（内部页）；
  3. 渲染器、路由模板、白名单的键都必须存在于枚举中。
"""
import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
MENU_SCHEMA = ROOT / 'meta' / 'schemas' / 'menu.yaml'
REGISTRY = ROOT / 'src' / 'router' / 'pageRegistry.js'

#: 无动态渲染器的内部页类型及原因（只减不增；新增必须评审）。
RENDERLESS_WHITELIST = {
    'custom_page': '必须在 router/index.js 注册静态路由，不走 dynamicRoutes',
    'dashboard': '未实现专用组件，dynamicRoutes 回退 object_list',
}


def _menu_page_types():
    """菜单 page_type 枚举值（含空串分组容器）。"""
    raw = yaml.safe_load(MENU_SCHEMA.read_text(encoding='utf-8')) or {}
    for field in raw.get('fields') or ():
        if field.get('id') == 'page_type':
            return [str((item or {}).get('value') or '')
                    for item in field.get('enum_values') or ()]
    raise AssertionError('menu.yaml 未声明 page_type 字段')


def _export_block(source, name):
    match = re.search(r'export const %s = \{(.*?)\n\}' % name, source,
                      re.DOTALL)
    assert match, 'pageRegistry.js 缺少导出块 %s' % name
    return match.group(1)


def _registry_types(source):
    """PAGE_TYPE 名称 -> 值。"""
    return dict(re.findall(r"(\w+): '([^']*)'",
                           _export_block(source, 'PAGE_TYPE')))


def _referenced_types(source, block_name):
    """导出块中以 [PAGE_TYPE.X] 形式引用的类型名集合。"""
    return set(re.findall(r'\[PAGE_TYPE\.(\w+)\]',
                          _export_block(source, block_name)))


def _missing_renderers(enum_values, registry, components, whitelist):
    """枚举值中既无渲染器、也不在白名单内的项。"""
    rendered = {registry[name] for name in components if name in registry}
    return [value for value in enum_values
            if value and value not in rendered and value not in whitelist]


def _whitelist_errors(enum_values, whitelist):
    """白名单必须 ⊆ 枚举且注明原因。"""
    return [key for key, reason in whitelist.items()
            if key not in enum_values or not str(reason or '').strip()]


def test_page_registry_matches_menu_enum():
    source = REGISTRY.read_text(encoding='utf-8')
    enum_values = [value for value in _menu_page_types() if value]
    registry_values = list(_registry_types(source).values())
    assert sorted(registry_values) == sorted(enum_values), (
        'pageRegistry.js 的 PAGE_TYPE 与 menu.yaml 枚举不一致')


def test_every_page_type_has_renderer():
    source = REGISTRY.read_text(encoding='utf-8')
    enum_values = _menu_page_types()
    missing = _missing_renderers(
        enum_values, _registry_types(source),
        _referenced_types(source, 'PAGE_TYPE_COMPONENTS'),
        RENDERLESS_WHITELIST)
    assert not missing, (
        '以下 page_type 既无动态渲染器也未登记白名单：%s' % missing)


def test_renderer_and_template_keys_are_declared():
    source = REGISTRY.read_text(encoding='utf-8')
    registry = _registry_types(source)
    for block in ('PAGE_TYPE_COMPONENTS', 'PAGE_TYPE_ROUTE_TEMPLATES'):
        unknown = _referenced_types(source, block) - set(registry)
        assert not unknown, '%s 引用了未声明的 page_type：%s' % (block, unknown)


def test_whitelist_entries_are_valid():
    enum_values = _menu_page_types()
    assert not _whitelist_errors(enum_values, RENDERLESS_WHITELIST)
    source = REGISTRY.read_text(encoding='utf-8')
    rendered = {_registry_types(source)[name]
                for name in _referenced_types(source, 'PAGE_TYPE_COMPONENTS')
                if name in _registry_types(source)}
    stale = set(RENDERLESS_WHITELIST) & rendered
    assert not stale, '以下类型已有渲染器，应从白名单移除：%s' % sorted(stale)


def test_new_page_type_without_renderer_is_flagged():
    """负向：菜单新增未实现类型必须判红。"""
    enum_values = ['object_list', 'zz_new_page']
    registry = {'OBJECT_LIST': 'object_list'}
    missing = _missing_renderers(
        enum_values, registry, {'OBJECT_LIST'}, {})
    assert missing == ['zz_new_page']
    assert _whitelist_errors(enum_values, {'zz_unknown': 'x'}) == ['zz_unknown']
    assert _whitelist_errors(enum_values, {'zz_new_page': ''}) == ['zz_new_page']