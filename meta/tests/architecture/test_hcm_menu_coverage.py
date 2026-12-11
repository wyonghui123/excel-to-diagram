# -*- coding: utf-8 -*-
"""守卫：HCM 人事管理 / 考勤与假勤 菜单声明的元数据一致性。

断言三类漂移：
  1. 迁移菜单未登记到 init 脚本白名单 ⇒ 启动时被当 stale 物理删除
  2. 菜单指向的 BO 缺 yaml 或未声明 skip_auto_menu ⇒ 与自动菜单通道冲突/重复入口
  3. 归位结果与 meta.core.menu_layering 不一致 ⇒ 菜单落错顶层分组
"""
import json
import os
import re

from meta.core import menu_layering
from meta.migrations import v501__hcm_menu_structure as v501

_META_DIR = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
_SCHEMA_DIR = os.path.join(_META_DIR, 'schemas')
_SIDE_NAV = os.path.join(os.path.dirname(_META_DIR), 'src', 'layouts',
                         'AppSideNav', 'AppSideNav.vue')


def _load_yaml(bo_id):
    from meta.core import yaml_compat
    path = os.path.join(_SCHEMA_DIR, '%s.yaml' % bo_id)
    with open(path, 'rb') as handle:
        return yaml_compat.safe_load(handle) or {}


def _entries():
    return [(entry, 'hr-core') for entry in v501.HR_CORE_MENUS] + \
           [(entry, 'time-attendance') for entry in v501.TIME_ATTENDANCE_MENUS]


def test_all_owned_menus_registered_in_init_whitelist():
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS
    missing = [code for code in v501.OWNED_MENU_CODES
               if code not in MIGRATION_OWNED_MENUS]
    assert not missing, '未登记 MIGRATION_OWNED_MENUS: %s' % missing


def test_gray_menus_registered_in_init_whitelist():
    """v501 下线的灰菜单同样要登记：否则 init 步骤 7.5 会删掉其 menu_permissions。"""
    from meta.scripts.init_menu_permissions import MIGRATION_OWNED_MENUS
    missing = [code for code in v501.DEACTIVATED_MENUS
               if code not in MIGRATION_OWNED_MENUS]
    assert not missing, '未登记 MIGRATION_OWNED_MENUS: %s' % missing


def test_object_menus_have_schema_with_skip_auto_menu():
    for entry, _group in _entries():
        bo_id = entry[2]
        path = os.path.join(_SCHEMA_DIR, '%s.yaml' % bo_id)
        assert os.path.exists(path), '缺 schema: %s' % bo_id
        raw = _load_yaml(bo_id)
        ui = raw.get('ui_view_config') or {}
        skipped = ui.get('skip_auto_menu', raw.get('skip_auto_menu'))
        assert skipped is True, '%s 必须声明 ui_view_config.skip_auto_menu: true' % bo_id


def test_group_assignment_matches_layering():
    for entry, group in _entries():
        code, bo = entry[0], entry[2]
        assert menu_layering.group_for(code, bo, json.dumps([bo])) == group, code
        assert menu_layering.GROUPS
        assert group in menu_layering.GROUP_CODES, group


def test_self_service_menu_is_custom_page():
    assert v501.SELF_SERVICE_MENU['page_type'] == 'custom_page'
    assert v501.SELF_SERVICE_MENU['menu_path'].startswith('/self-service/')
    assert menu_layering.group_for('hr-self-service') == 'hr-core'


def test_menu_codes_and_paths_unique():
    codes = [code for code in v501.OWNED_MENU_CODES]
    assert len(codes) == len(set(codes)), 'menu_code 重复'
    paths = [entry[3] for entry, _group in _entries()] + \
            [v501.SELF_SERVICE_MENU['menu_path']]
    assert len(paths) == len(set(paths)), 'menu_path 重复'
    for path in paths:
        assert path.startswith('/'), path


def test_icons_declared_in_side_nav_icon_map():
    """图标只认 AppSideNav 的 iconMap，未登记时侧边栏是空白图标。"""
    with open(_SIDE_NAV, encoding='utf-8') as handle:
        source = handle.read()
    block = source.split('const iconMap = {', 1)[1].split('}', 1)[0]
    known = set()
    for line in block.splitlines():
        # 兼容两种写法：`User,`（简写键）与 `'timer': Timer,`（别名键）
        token = line.strip().split(':')[0].strip().strip(',').strip('\'"')
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9]*', token):
            known.add(token)
    assert known
    for entry, _group in _entries():
        assert entry[4] in known, '%s 图标 %s 未在 iconMap 登记' % (entry[0], entry[4])