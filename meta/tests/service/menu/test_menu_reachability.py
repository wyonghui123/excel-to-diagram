# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 双后端化：菜单可达性守卫直读本地 SQLite architecture.db，PG 下模块级 skip
"""[v434 2026-12-03] 菜单可达性守卫（L0–L5 分层）

回归目标：
  1. 顶层只允许 GROUPS 声明的架构层分组（show_in_sidebar=1）。
  2. 其余激活菜单必须 show_in_sidebar=0 且 parent_menu 指向一个激活的顶层分组
     —— 与 /menu-permission/visible 的两层下发能力一致。
  3. 激活菜单的 BO 必须仍存在于 meta/schemas/*.yaml。
  4. 示例应用与僵尸菜单不得激活。
"""
import glob
import json
import os
import sqlite3

import pytest
from meta.tests import test_db_support as _b230_tds

from meta.core.db_path import get_meta_db_path
from meta.core.menu_layering import (
    GROUPS, GROUP_CODES, DEMO_APP_MENUS, BAD_BO_MENUS, HUB_CONTAINERS,
)

try:
    from meta.core import yaml_compat as yaml
except ImportError:  # pragma: no cover
    import yaml

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(
        _b230_tds.current_backend() != 'sqlite',
        reason='批230: 菜单可达性守卫直读本地 SQLite architecture.db，PG 下模块级 skip'),
]

_SCHEMAS_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.abspath(__file__)))))), 'meta', 'schemas')


def _load_menus():
    db_path = get_meta_db_path()
    if not os.path.exists(db_path):
        pytest.skip(reason='缺环境：architecture.db 不存在 %s（需先生成本地架构库）' % db_path)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = [dict(r) for r in conn.execute(
            'SELECT menu_code, menu_name, primary_object_type, object_types, '
            'parent_menu, show_in_sidebar, is_active, auto_generated, page_type '
            'FROM menus')]
    except sqlite3.OperationalError:
        pytest.skip('menus 表不存在')
    finally:
        conn.close()
    return rows


def _schema_ids():
    ids = set()
    for path in glob.glob(os.path.join(_SCHEMAS_DIR, '*.yaml')):
        with open(path, 'rb') as handle:
            data = yaml.safe_load(handle) or {}
        if data.get('id'):
            ids.add(data['id'])
    return ids


def test_top_level_is_layer_groups_only():
    rows = [r for r in _load_menus() if r['is_active']]
    roots = {r['menu_code'] for r in rows if r['show_in_sidebar'] == 1}
    assert roots == GROUP_CODES, (
        '顶层菜单必须恰好是 GROUPS 声明的架构层分组\n多出: %s\n缺失: %s'
        % (sorted(roots - GROUP_CODES), sorted(GROUP_CODES - roots)))


def test_every_active_menu_reachable():
    rows = [r for r in _load_menus() if r['is_active']]
    roots = {r['menu_code'] for r in rows if r['show_in_sidebar'] == 1}
    unreachable = sorted(
        r['menu_code'] for r in rows
        if not r['show_in_sidebar'] and r['parent_menu'] not in roots)
    assert not unreachable, '存在不可达菜单（parent 不是顶层分组）: %s' % unreachable[:20]


def test_active_menu_bo_exists():
    schema_ids = _schema_ids()
    missing = []
    for row in _load_menus():
        if not row['is_active']:
            continue
        ids = []
        if row['primary_object_type']:
            ids.append(row['primary_object_type'])
        try:
            ids += [x for x in json.loads(row['object_types'] or '[]')
                    if isinstance(x, str)]
        except ValueError:
            pass
        bad = sorted({x for x in ids if x and x not in schema_ids})
        if bad:
            missing.append((row['menu_code'], bad))
    assert not missing, '激活菜单引用了不存在的 BO: %s' % missing[:20]


def test_demo_and_zombie_menus_inactive():
    active = {r['menu_code'] for r in _load_menus() if r['is_active']}
    leaked = sorted(active & (set(DEMO_APP_MENUS) | set(BAD_BO_MENUS)))
    assert not leaked, '示例/僵尸菜单仍激活: %s' % leaked


def test_legacy_hubs_inactive():
    active = {r['menu_code'] for r in _load_menus() if r['is_active']}
    leaked = sorted(active & set(HUB_CONTAINERS))
    assert not leaked, '历史聚合 hub 应下架（子级已上提）: %s' % leaked


def test_no_duplicate_object_list_entry():
    """[v503] 同一 BO 不得同时存在自动菜单与手工 object_list 入口。

    MenuAutoGenerator 只插不改、步骤 7.5 只清 auto_generated=0，早期自动菜单
    会在 BO 补上手工菜单后残留，侧边栏出现两份入口（路径 /x 与 /xs）。
    """
    rows = [r for r in _load_menus()
            if r['is_active'] and r['page_type'] == 'object_list'
            and r['primary_object_type']]
    manual = {}
    for row in rows:
        if not row['auto_generated']:
            manual.setdefault(row['primary_object_type'], []).append(row['menu_code'])
    dup = sorted(
        (row['menu_code'], row['primary_object_type'], manual[row['primary_object_type']])
        for row in rows
        if row['auto_generated'] and row['primary_object_type'] in manual)
    assert not dup, (
        '同一 BO 存在自动菜单与手工入口双重入口（自动菜单需下线）: %s' % dup[:10])


def test_groups_have_children():
    rows = [r for r in _load_menus() if r['is_active']]
    parents = {r['parent_menu'] for r in rows if r['parent_menu']}
    empty = sorted(GROUP_CODES - parents)
    # dashboard 本身是叶子页面，允许没有子级
    empty = [c for c in empty if c != 'dashboard']
    assert not empty, '架构层分组为空: %s' % empty