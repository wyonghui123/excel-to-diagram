# -*- coding: utf-8 -*-
"""v511 —— HCM 灰名单菜单修复与上架。

背景：
  v501 为 5 个 HCM BO 建了显式菜单（menu_code='<object_id>-list'），但因当时
  BO 缺 ui_view_config 而把 menus / menu_permissions 置 is_active=0；v509 只做
  「is_active 置 1」。实际上每次启动 meta/scripts/init_menu_permissions.py 的
  步骤 7.5 会把白名单外的 menu_permissions 行物理删除，5 个菜单的权限行因此
  反复丢失（v509 的 UPDATE 命中 0 行，schema_migrations 显示已执行但无效果）。

逻辑：
  · 重新 upsert menus 行（口径与 v501 一致：object_list、bo_bindings 主角色、
    required_permissions=['<bo>:read']、parent_menu=menu_layering.group_for）；
  · 重新 upsert menu_permissions 行（9 列顺序同 v501），保证上架后对角色可见；
  · is_active=1、show_in_sidebar=0（子菜单由分组容器承载，与分层归位一致）；
  · 表不存在时跳过（空库/裁剪库不报错）。

幂等: 按 menu_code 先查后更/插，重复执行为 no-op。
"""
import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v511__hcm_gray_menu_repair'

MENUS_TABLE = 'menus'
MENU_PERMISSIONS_TABLE = 'menu_permissions'

#: (menu_code, BO, 名称, 路径, 图标, 排序, 说明)
GREY_MENUS = (
    ('external_worker-list', 'external_worker', '外部人员',
     '/hr-core/external-workers', 'User', 90,
     '外部劳动力人员（供应商派驻 / 独立承包商）'),
    ('external_worker_invoice-list', 'external_worker_invoice', '外部用工结算单',
     '/hr-core/external-worker-invoices', 'Document', 100,
     '外部用工结算单（供应商账单对账：期间、金额、匹配与付款状态）'),
    ('qualification_def-list', 'qualification_def', '资质定义',
     '/hr-core/qualification-defs', 'List', 110,
     '资质目录（教育 / 执业许可 / 认证 / 安全 / 语言）'),
    ('qualification_holding-list', 'qualification_holding', '资质持有',
     '/hr-core/qualification-holdings', 'Document', 120,
     '资质持有记录（含验证与复核口径）'),
    ('person_skill-list', 'person_skill', '人员技能持有',
     '/hr-core/person-skills', 'List', 130,
     '人员技能持有记录（等级、有效期与验证）'),
)

MENU_CODES = tuple(entry[0] for entry in GREY_MENUS)


def _has_table(conn, name):
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", [name]).fetchone())


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _group_for(menu_code, bo):
    from meta.core.menu_layering import group_for
    return group_for(menu_code, bo, [bo])


def _menu_payload(entry):
    code, bo, name, path, icon, sort, desc = entry
    return {
        'menu_code': code,
        'menu_name': name,
        'menu_path': path,
        'icon': icon,
        'color': '',
        'sort_order': sort,
        'parent_menu': _group_for(code, bo),
        'page_type': 'object_list',
        'primary_object_type': bo,
        'object_types': json.dumps([bo]),
        'bo_bindings': json.dumps([
            {'bo_id': bo, 'role': 'primary',
             'include_actions': ['create', 'read', 'update', 'delete', 'list']},
        ]),
        # 可见性为 OR 语义（menu_permission_api）：只需 read
        'required_permissions': json.dumps(['%s:read' % bo]),
        'description': desc,
        'show_in_sidebar': 0,
        'is_active': 1,
        'auto_generated': 0,
    }


def _upsert_menu(conn, payload):
    cols = _columns(conn, MENUS_TABLE)
    data = {key: value for key, value in payload.items() if key in cols}
    exists = conn.execute(
        'SELECT 1 FROM menus WHERE menu_code=?', (data['menu_code'],)).fetchone()
    values = [value for key, value in data.items() if key != 'menu_code']
    if exists:
        assignments = ', '.join('%s=?' % key for key in data if key != 'menu_code')
        conn.execute('UPDATE menus SET %s WHERE menu_code=?' % assignments,
                     values + [data['menu_code']])
        return 'updated'
    conn.execute(
        'INSERT INTO menus (%s) VALUES (%s)' % (
            ', '.join(data), ', '.join('?' for _ in data)),
        list(data.values()))
    return 'inserted'


def _upsert_menu_permission(conn, payload):
    code = payload['menu_code']
    hint = json.dumps({'resource_types': [payload['primary_object_type']],
                       'message': '建议分配对应业务对象数据权限'})
    values = (payload['menu_name'], payload['menu_path'],
              payload['required_permissions'], payload['parent_menu'],
              payload['icon'], payload['sort_order'], 1, hint)
    exists = conn.execute(
        'SELECT 1 FROM menu_permissions WHERE menu_code=?', (code,)).fetchone()
    if exists:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
            'is_active=?, data_permission_hint=? WHERE menu_code=?',
            values + (code,))
        return 'updated'
    conn.execute(
        'INSERT INTO menu_permissions (menu_name, menu_path, required_permissions, '
        'parent_menu, icon, sort_order, is_active, data_permission_hint, menu_code) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', values + (code,))
    return 'inserted'


def migrate(db_path, skip_backup=False):
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复备份
    path = Path(db_path)
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        print('[v511] 开始: HCM 灰名单菜单修复')
        conn.execute('BEGIN')
        counts = {'inserted': 0, 'updated': 0, 'perms': 0, 'skipped': 0}
        payloads = [_menu_payload(entry) for entry in GREY_MENUS]
        for payload in payloads:
            if _has_table(conn, MENUS_TABLE):
                counts[_upsert_menu(conn, payload)] += 1
            else:
                counts['skipped'] += 1
            if _has_table(conn, MENU_PERMISSIONS_TABLE):
                _upsert_menu_permission(conn, payload)
        conn.commit()
        print('[v511] 完成: 菜单 新增 %d / 更新 %d；跳过 %d'
              % (counts['inserted'], counts['updated'], counts['skipped']))
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v511 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        if not _has_table(conn, MENUS_TABLE):
            print('[v511 verify] [SKIP] menus 表不存在')
            return True
        rows = {row[0]: row[1:] for row in conn.execute(
            'SELECT menu_code, parent_menu, is_active, show_in_sidebar '
            'FROM menus WHERE menu_code IN (%s)'
            % ', '.join('?' for _ in MENU_CODES), MENU_CODES)}
        problems = []
        for entry in GREY_MENUS:
            code, bo = entry[0], entry[1]
            if code not in rows:
                problems.append('%s(缺失)' % code)
                continue
            parent, active, in_sidebar = rows[code]
            expected = _group_for(code, bo)
            if active != 1:
                problems.append('%s(未上架)' % code)
            if parent != expected:
                problems.append('%s(归位 %s != %s)' % (code, parent, expected))
            if in_sidebar != 0:
                problems.append('%s(应为子菜单)' % code)

        if _has_table(conn, MENU_PERMISSIONS_TABLE):
            perm_rows = {row[0] for row in conn.execute(
                'SELECT menu_code FROM menu_permissions WHERE is_active=1 '
                'AND menu_code IN (%s)' % ', '.join('?' for _ in MENU_CODES),
                MENU_CODES)}
            missing = [code for code in MENU_CODES if code not in perm_rows]
            if missing:
                problems.append('menu_permissions 缺失 %s' % ', '.join(missing))

        if problems:
            print('[v511 verify] FAIL: %s' % ', '.join(problems))
            return False
        return True
    finally:
        conn.close()