# -*- coding: utf-8 -*-
"""v434 - 菜单结构归位（L0–L5 架构分层）

背景:
  历史 init_menu_permissions.py / MenuAutoGenerator 会生成
  `show_in_sidebar=0 AND parent_menu=''` 的自动菜单（孤岛），
  `/menu-permission/visible` 只下发「sb1 顶层 + 其直接 sb0 子级」，
  导致 168 个菜单对应的 BO 永久不可达；另有示例应用与指向已删除 BO
  的僵尸菜单挂在顶层。

动作:
  1. 建立 14 个架构层分组菜单（dashboard / 项目与任务 / 销售履约 /
     采购履约 / 库存与调拨 / 生产与作业执行 / 客商主数据 / 物料与BOM /
     位置与仓储单元 / 财务与资源主数据 / 定价中心 / 质量管理 /
     组织与权限 / 平台与集成）。
  2. 所有非分组菜单 show_in_sidebar=0 并挂到所属层分组（parent_menu）。
     归属规则见 meta/core/menu_layering.py（按 BO 前缀判定层级）。
  3. 历史聚合 hub（master-data / pricing-* / user-permission / system /
     warehouse-execution）在子级上提后置 is_active=0，避免三层菜单
     （/visible 仅支持两层）。
  4. 示例应用（app_hello_world / app_warehouse / app_tms）与指向不存在
     BO 的僵尸菜单置 is_active=0。

回滚:
  仅调整 menus 的 parent_menu / show_in_sidebar / is_active，不删除菜单与
  业务数据；回滚脚本可把 is_active 恢复为 1 并清空本次新增分组的 parent。

[ALLOW_DESTRUCTIVE] 仅更新 menus 导航属性，不物理删除任何行。
"""
from __future__ import annotations

import os
import sqlite3

MIGRATION_NAME = 'v434__menu_structure_normalize'


def _table_exists(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def migrate(db_path, skip_backup=False):
    print('[v434] 菜单结构归位（L0–L5）')
    if not os.path.exists(db_path):
        print('  - [SKIP] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        if not _table_exists(conn, 'menus'):
            print('  - [SKIP] menus 表不存在（首次安装由 init 脚本建表并归位）')
            return False
        from meta.core.menu_layering import apply_layering, GROUPS
        stats = apply_layering(conn)
        conn.commit()
        print('  - [OK] 分组 +%s / 归位 %s / 下架 %s（顶层目标 %s）'
              % (stats.get('created_groups'), stats.get('reparented'),
                 stats.get('deactivated'), len(GROUPS)))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path):
    if not os.path.exists(db_path):
        print('  - [FAIL] 库不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(db_path)
    try:
        from meta.core.menu_layering import GROUPS, DEMO_APP_MENUS, BAD_BO_MENUS
        rows = conn.execute(
            'SELECT menu_code, parent_menu, show_in_sidebar FROM menus '
            'WHERE is_active=1').fetchall()
    finally:
        conn.close()

    roots = {code for code, parent, sb in rows if sb == 1}
    problems = []
    for code, parent, sb in rows:
        if sb == 1:
            continue
        if parent not in roots:
            problems.append('%s -> parent=%s 不在顶层' % (code, parent))
    if len(roots) != len(GROUPS):
        problems.append('顶层数 %s != %s' % (len(roots), len(GROUPS)))
    for code in DEMO_APP_MENUS | BAD_BO_MENUS:
        if code in {c for c, _p, _s in rows}:
            problems.append('僵尸/示例菜单仍激活: %s' % code)

    if problems:
        for item in problems[:15]:
            print('  - [FAIL] %s' % item)
        print('  - [FAIL] 共 %s 项' % len(problems))
        return False
    print('  - [OK] 顶层 %s 个分组，%s 个菜单全部可达'
          % (len(roots), len(rows)))
    return True