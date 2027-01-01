# -*- coding: utf-8 -*-
"""[v441 2026-12-03] 战略合同域 W0：编号序列 / 类型绑号 / 权限 / 菜单

依据:
  docs/specs/spec-strategic-contract-2026-12-03.md v1.2 §3.1 / §6 / §11.3

范围:
  1. number_sequences：SC_CONTRACT（SC-年月-5 位流水），战略合同取号。
  2. contract_types.number_sequence_id：7 个种子类型绑定该序列（缺失列先补）。
  3. permissions：合同主档 / 类型 / 版本 / 修订 / 条款 / 模板 / 义务 / 挂接 共 52 个权限码。
  4. menus：父菜单 contract-center + 5 个 object_list 入口
     （菜单由 migration 维护 ⇒ 已登记 meta/scripts/init_menu_permissions.py
      的 MIGRATION_OWNED_MENUS，否则启动时会被当 stale 物理删除）。
  5. 授权：全部权限授予 admin 权限集（沿用 v413/v432 口径）。

非目标:
  - 表结构 DDL：v438 / v439；枚举与类型种子：v440。
  - 模板 / 条款主数据：§15.6 由业务配置，不写示例数据。
  - publish / renew 等服务层动作：后续阶段声明 action_runtime。

回滚:
  序列 / 类型绑号置空、菜单退役 + 清理 menu_permissions / 授权行；
  不物理删菜单、不删权限码（避免历史授权审计断链）。
"""

import json
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v441__strategic_contract_config'

SCOPE_ROOT = 'contract-center'
ROOT_MENU = {
    'menu_code': SCOPE_ROOT,
    'menu_name': '合同中心',
    'icon': 'Document',
    'color': '#0ea5e9',
    'description': '战略合同域：主档 / 模板 / 条款 / 修订 / 义务',
    'sort_order': 56,
}

# (code, name, pattern, date_field, start_value, on_exhaust, description)
SEQUENCE = ('SC_CONTRACT', '战略合同编号', 'SC-{DATE:yyyymm}-{SEQ:5}',
            'effective_from', 1, 'error', '战略合同取号：SC-年月-5 位流水')

TYPE_CODES = ('sales', 'purchase', 'service_frame', 'nda',
              'cooperation', 'lease', 'labor')

GRANT_TO_SETS = ('admin',)

PERMISSIONS = (
    # 合同主档
    ('contract:read', '战略合同查看', 'contract', 'read'),
    ('contract:create', '战略合同新建', 'contract', 'create'),
    ('contract:update', '战略合同修改', 'contract', 'update'),
    ('contract:delete', '战略合同删除', 'contract', 'delete'),
    ('contract:submit', '战略合同提交审批', 'contract', 'submit'),
    ('contract:publish', '战略合同发布', 'contract', 'publish'),
    ('contract:approve', '战略合同审批', 'contract', 'approve'),
    ('contract:hold', '战略合同暂停', 'contract', 'hold'),
    ('contract:amend', '战略合同发起修订', 'contract', 'amend'),
    ('contract:terminate', '战略合同终止', 'contract', 'terminate'),
    ('contract:close', '战略合同关闭', 'contract', 'close'),
    ('contract:renew', '战略合同续约', 'contract', 'renew'),
    ('contract:cancel', '战略合同取消', 'contract', 'cancel'),
    ('contract:system', '战略合同系统动作', 'contract', 'system'),
    # 合同类型
    ('contract_type:activate', '合同类型启用', 'contract_type', 'activate'),
    ('contract_type:deactivate', '合同类型停用', 'contract_type', 'deactivate'),
    # 合同版本
    ('contract_version:read', '合同版本查看', 'contract_version', 'read'),
    ('contract_version:submit', '合同版本提交', 'contract_version', 'submit'),
    ('contract_version:publish', '合同版本发布', 'contract_version', 'publish'),
    ('contract_version:supersede', '合同版本替代', 'contract_version', 'supersede'),
    ('contract_version:terminate', '合同版本终止', 'contract_version', 'terminate'),
    # 修订单
    ('contract_revision:read', '合同修订查看', 'contract_revision', 'read'),
    ('contract_revision:create', '合同修订新建', 'contract_revision', 'create'),
    ('contract_revision:update', '合同修订修改', 'contract_revision', 'update'),
    ('contract_revision:delete', '合同修订删除', 'contract_revision', 'delete'),
    ('contract_revision:submit', '合同修订提交', 'contract_revision', 'submit'),
    ('contract_revision:approve', '合同修订批准', 'contract_revision', 'approve'),
    ('contract_revision:apply', '合同修订生效', 'contract_revision', 'apply'),
    ('contract_revision:cancel', '合同修订取消', 'contract_revision', 'cancel'),
    # 条款库
    ('contract_clause:read', '合同条款查看', 'contract_clause', 'read'),
    ('contract_clause:create', '合同条款新建', 'contract_clause', 'create'),
    ('contract_clause:update', '合同条款修改', 'contract_clause', 'update'),
    ('contract_clause:delete', '合同条款删除', 'contract_clause', 'delete'),
    ('contract_clause:activate', '合同条款启用', 'contract_clause', 'activate'),
    ('contract_clause:retire', '合同条款停用', 'contract_clause', 'retire'),
    # 模板
    ('contract_template:read', '合同模板查看', 'contract_template', 'read'),
    ('contract_template:create', '合同模板新建', 'contract_template', 'create'),
    ('contract_template:update', '合同模板修改', 'contract_template', 'update'),
    ('contract_template:delete', '合同模板删除', 'contract_template', 'delete'),
    ('contract_template:activate', '合同模板启用', 'contract_template', 'activate'),
    ('contract_template:retire', '合同模板停用', 'contract_template', 'retire'),
    ('contract_template:version_publish', '模板版本发布', 'contract_template',
     'version_publish'),
    ('contract_template:version_retire', '模板版本停用', 'contract_template',
     'version_retire'),
    # 义务
    ('contract_obligation:read', '合同义务查看', 'contract_obligation', 'read'),
    ('contract_obligation:create', '合同义务新建', 'contract_obligation', 'create'),
    ('contract_obligation:update', '合同义务修改', 'contract_obligation', 'update'),
    ('contract_obligation:delete', '合同义务删除', 'contract_obligation', 'delete'),
    ('contract_obligation:complete', '合同义务完成', 'contract_obligation', 'complete'),
    ('contract_obligation:waive', '合同义务豁免', 'contract_obligation', 'waive'),
    ('contract_obligation:system', '合同义务系统动作', 'contract_obligation', 'system'),
    # 挂接
    ('contract_link:read', '合同挂接查看', 'contract_link', 'read'),
    ('contract_link:retry', '合同挂接重试', 'contract_link', 'retry'),
)

MENUS = (
    {
        'menu_code': 'strategic-contracts',
        'menu_name': '战略合同',
        'menu_path': '/strategic-contracts',
        'bo_id': 'contract',
        'required_permissions': ['contract:read'],
        'icon': 'Document',
        'color': '#0ea5e9',
        'sort_order': 1,
        'description': '战略合同主档：版本 / 快照 / 挂接 / 义务',
    },
    {
        'menu_code': 'contract-templates',
        'menu_name': '合同模板',
        'menu_path': '/contract-templates',
        'bo_id': 'contract_template',
        'required_permissions': ['contract_template:read'],
        'icon': 'Files',
        'color': '#0ea5e9',
        'sort_order': 2,
        'description': '合同模板与模板版本',
    },
    {
        'menu_code': 'contract-clauses',
        'menu_name': '条款库',
        'menu_path': '/contract-clauses',
        'bo_id': 'contract_clause',
        'required_permissions': ['contract_clause:read'],
        'icon': 'Memo',
        'color': '#0ea5e9',
        'sort_order': 3,
        'description': '标准条款库（按版本维护）',
    },
    {
        'menu_code': 'contract-revisions',
        'menu_name': '合同修订',
        'menu_path': '/contract-revisions',
        'bo_id': 'contract_revision',
        'required_permissions': ['contract_revision:read'],
        'icon': 'Edit',
        'color': '#0ea5e9',
        'sort_order': 4,
        'description': '行政修订 / 合同变更 / 终止 / 价格更新',
    },
    {
        'menu_code': 'contract-obligations',
        'menu_name': '合同义务',
        'menu_path': '/contract-obligations',
        'bo_id': 'contract_obligation',
        'required_permissions': ['contract_obligation:read'],
        'icon': 'AlarmClock',
        'color': '#0ea5e9',
        'sort_order': 5,
        'description': '合同义务 / 里程碑与到期提醒',
    },
)

DATA_PERMISSION_HINT = {}


# --------------------------------------------------------------------- helpers

def _connect(db_path):
    return sqlite3.connect(str(db_path), timeout=10)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [table]).fetchone() is not None


def _column_exists(conn, table, column):
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


# ------------------------------------------------------------------- sequences

def _do_sequences(conn):
    if not _table_exists(conn, 'number_sequences'):
        print('[v441] SKIP: number_sequences 不存在')
        return {}
    ids = {}
    code, name, pattern, date_field, start_value, on_exhaust, desc = SEQUENCE
    row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                       (code,)).fetchone()
    if row:
        conn.execute("UPDATE number_sequences SET status='active' WHERE id=?",
                     (row[0],))
        ids[code] = row[0]
        print('[v441] SKIP: 编号序列 %s 已存在 (id=%s)' % (code, row[0]))
        return ids
    cur = conn.execute(
        'INSERT INTO number_sequences '
        '(code, name, pattern, scope_fields, date_field, start_value, '
        ' on_exhaust, preview, status, description, created_at) '
        "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
        (code, name, pattern, date_field, start_value, on_exhaust, desc))
    row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                       (code,)).fetchone()
    seq_id = int(row[0]) if row else cur.lastrowid
    ids[code] = int(seq_id)
    print('[v441] NEW: 编号序列 %s (id=%s)' % (code, seq_id))
    return ids


def _do_bind(conn, sequence_id):
    if not _table_exists(conn, 'contract_types'):
        print('[v441] SKIP: contract_types 不存在')
        return
    if not _column_exists(conn, 'contract_types', 'number_sequence_id'):
        conn.execute('ALTER TABLE contract_types ADD COLUMN number_sequence_id INTEGER')
        print('[v441] ALTER: contract_types ADD number_sequence_id')
    for code in TYPE_CODES:
        cur = conn.execute(
            'UPDATE contract_types SET number_sequence_id=? '
            'WHERE tenant_id=1 AND code=? AND number_sequence_id IS NULL',
            (sequence_id, code))
        print('[v441] BIND: %s -> %s (%s)' % (code, SEQUENCE[0], cur.rowcount))


# ------------------------------------------------------------------ permissions

def _do_permissions(conn):
    if not _table_exists(conn, 'permissions'):
        print('[v441] SKIP: permissions 不存在')
        return
    created = 0
    for code, name, resource_type, action in PERMISSIONS:
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        created += cur.rowcount
    print('[v441] permissions: +%s' % created)


def _do_grants(conn):
    if not (_table_exists(conn, 'permissions')
            and _table_exists(conn, 'permission_sets')
            and _table_exists(conn, 'permission_set_permissions')):
        print('[v441] SKIP: 权限集相关表缺失')
        return
    cols = {row[1] for row in
            conn.execute('PRAGMA table_info(permission_set_permissions)')}
    id_col = ('permission_set_id' if 'permission_set_id' in cols
              else 'role_id' if 'role_id' in cols else '')
    if not id_col:
        return
    has_code_col = 'permission_code' in cols
    granted = 0
    for set_code in GRANT_TO_SETS:
        row = conn.execute(
            'SELECT id FROM permission_sets WHERE code=? AND is_active=1',
            (set_code,)).fetchone()
        if not row:
            print('[v441] WARN: 权限集 %s 不存在' % set_code)
            continue
        set_id = row[0]
        for code, _name, _rtype, _action in PERMISSIONS:
            prow = conn.execute('SELECT id FROM permissions WHERE code=?',
                                (code,)).fetchone()
            if not prow:
                continue
            if conn.execute(
                    'SELECT 1 FROM permission_set_permissions WHERE %s=? '
                    'AND permission_id=?' % id_col,
                    (set_id, prow[0])).fetchone():
                continue
            if has_code_col:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_code, permission_id, granted, created_at) '
                    "VALUES (?, ?, ?, 1, datetime('now'))" % id_col,
                    (set_id, code, prow[0]))
            else:
                conn.execute(
                    'INSERT INTO permission_set_permissions '
                    '(%s, permission_id, granted, created_at) '
                    "VALUES (?, ?, 1, datetime('now'))" % id_col,
                    (set_id, prow[0]))
            granted += 1
    print('[v441] permission_set_permissions: +%s' % granted)


# ------------------------------------------------------------------------ menus

def _upsert_root_menu(conn):
    if conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                    (ROOT_MENU['menu_code'],)).fetchone():
        return
    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
        'object_types, primary_object_type, bo_bindings, required_permissions, '
        'parent_menu, icon, color, description, sort_order, is_active, '
        'show_in_sidebar, auto_generated) '
        "VALUES (?, ?, '', '', '[]', '', '[]', '[]', '', ?, ?, ?, ?, 1, 1, 0)",
        (ROOT_MENU['menu_code'], ROOT_MENU['menu_name'], ROOT_MENU['icon'],
         ROOT_MENU['color'], ROOT_MENU['description'], ROOT_MENU['sort_order']))
    print('[v441] NEW: 父菜单 %s' % ROOT_MENU['menu_code'])


def _upsert_menu(conn, menu):
    required = json.dumps(menu['required_permissions'], ensure_ascii=False)
    object_types = json.dumps([menu['bo_id']], ensure_ascii=False)
    bindings = json.dumps([{
        'bo_id': menu['bo_id'],
        'role': 'primary',
        'include_actions': ['create', 'read', 'update', 'delete', 'list'],
    }], ensure_ascii=False)
    existing = conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                            (menu['menu_code'],)).fetchone()
    if existing:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, '
            'object_types=?, primary_object_type=?, bo_bindings=?, '
            'required_permissions=?, parent_menu=?, icon=?, color=?, '
            'description=?, sort_order=?, is_active=1, show_in_sidebar=1 '
            'WHERE menu_code=?',
            (menu['menu_name'], menu['menu_path'], 'object_list', object_types,
             menu['bo_id'], bindings, required, SCOPE_ROOT, menu['icon'],
             menu['color'], menu['description'], menu['sort_order'],
             menu['menu_code']))
        print('[v441] UPDATE: 菜单 %s' % menu['menu_code'])
    else:
        conn.execute(
            "INSERT INTO menus (menu_code, menu_name, menu_path, page_type, "
            "object_types, primary_object_type, bo_bindings, "
            "required_permissions, parent_menu, icon, color, description, "
            "sort_order, is_active, show_in_sidebar, auto_generated) "
            "VALUES (?, ?, ?, 'object_list', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
            (menu['menu_code'], menu['menu_name'], menu['menu_path'],
             object_types, menu['bo_id'], bindings, required, SCOPE_ROOT,
             menu['icon'], menu['color'], menu['description'],
             menu['sort_order']))
        print('[v441] NEW: 菜单 %s (%s)' % (menu['menu_code'], menu['menu_name']))

    if not _table_exists(conn, 'menu_permissions'):
        return
    hint = json.dumps(DATA_PERMISSION_HINT, ensure_ascii=False)
    row = conn.execute('SELECT 1 FROM menu_permissions WHERE menu_code=?',
                       (menu['menu_code'],)).fetchone()
    if row:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
            'is_active=1, data_permission_hint=? WHERE menu_code=?',
            (menu['menu_name'], menu['menu_path'], required, SCOPE_ROOT,
             menu['icon'], menu['sort_order'], hint, menu['menu_code']))
    else:
        conn.execute(
            'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
            'required_permissions, required_any_permission, parent_menu, '
            'icon, sort_order, is_active, data_permission_hint) '
            'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
            (menu['menu_code'], menu['menu_name'], menu['menu_path'], required,
             SCOPE_ROOT, menu['icon'], menu['sort_order'], hint))


def _do_menus(conn):
    if not _table_exists(conn, 'menus'):
        print('[v441] SKIP: menus 不存在')
        return
    _upsert_root_menu(conn)
    for menu in MENUS:
        _upsert_menu(conn, menu)


# ------------------------------------------------------------------- migrate

def migrate_conn(conn) -> bool:
    """在已打开连接上种入编号序列/绑号/权限/菜单（双后端 / 测试复用，本函数负责提交）。"""
    print('[v441] 开始: 编号 / 类型绑号 / 权限 / 菜单')
    sequences = _do_sequences(conn)
    if sequences.get(SEQUENCE[0]):
        _do_bind(conn, sequences[SEQUENCE[0]])
    _do_permissions(conn)
    _do_grants(conn)
    _do_menus(conn)
    conn.commit()
    return True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# -------------------------------------------------------------------- verify

def verify_conn(conn) -> bool:
    problems = []
    if _table_exists(conn, 'number_sequences'):
        row = conn.execute(
            "SELECT id FROM number_sequences WHERE code=? AND status='active'",
            (SEQUENCE[0],)).fetchone()
        if not row:
            problems.append('缺编号序列 %s' % SEQUENCE[0])
    if _table_exists(conn, 'contract_types'):
        if not _column_exists(conn, 'contract_types', 'number_sequence_id'):
            problems.append('缺列 contract_types.number_sequence_id')
        else:
            unbound = [code for code in TYPE_CODES
                       if not conn.execute(
                           'SELECT 1 FROM contract_types WHERE tenant_id=1 '
                           'AND code=? AND number_sequence_id IS NOT NULL',
                           (code,)).fetchone()]
            if unbound:
                problems.append('未绑定编号序列: %s' % ','.join(unbound))
    if _table_exists(conn, 'permissions'):
        missing = [code for code, *_ in PERMISSIONS
                   if not conn.execute('SELECT 1 FROM permissions WHERE code=?',
                                       (code,)).fetchone()]
        if missing:
            problems.append('缺权限: %s' % ','.join(missing[:5]))
    if _table_exists(conn, 'menus'):
        if not conn.execute('SELECT 1 FROM menus WHERE menu_code=?',
                            (SCOPE_ROOT,)).fetchone():
            problems.append('缺父菜单 %s' % SCOPE_ROOT)
        for menu in MENUS:
            row = conn.execute(
                'SELECT page_type, is_active, show_in_sidebar, '
                'primary_object_type, required_permissions, parent_menu '
                'FROM menus WHERE menu_code=?',
                (menu['menu_code'],)).fetchone()
            if not row:
                problems.append('缺菜单 %s' % menu['menu_code'])
            elif (row[0] != 'object_list' or not row[1] or not row[2]
                  or row[3] != menu['bo_id'] or row[5] != SCOPE_ROOT):
                problems.append('菜单属性不符 %s' % menu['menu_code'])
            elif menu['required_permissions'][0] not in (row[4] or ''):
                problems.append('菜单权限门槛缺失 %s' % menu['menu_code'])

    if problems:
        for problem in problems:
            print('[v441] FAIL: %s' % problem)
        return False
    print('[v441] PASS: 编号 / 绑号 / 权限 / 菜单就绪')
    return True


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v441] FAIL: DB 不存在: %s' % db_path)
        return False
    conn = _connect(db_path)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


# ------------------------------------------------------------------- downgrade

def downgrade_conn(conn) -> bool:
    print('[v441] 开始回滚: 序列 / 绑号 / 菜单 / 授权')
    if _table_exists(conn, 'number_sequences'):
        conn.execute("UPDATE number_sequences SET status='inactive' WHERE code=?",
                     (SEQUENCE[0],))
    if (_table_exists(conn, 'contract_types')
            and _column_exists(conn, 'contract_types', 'number_sequence_id')):
        conn.execute(
            'UPDATE contract_types SET number_sequence_id=NULL '
            'WHERE tenant_id=1 AND code IN (%s)'
            % ','.join('?' * len(TYPE_CODES)), TYPE_CODES)
    if _table_exists(conn, 'menus'):
        for menu in MENUS:
            conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                         (menu['menu_code'],))
        conn.execute('UPDATE menus SET is_active=0 WHERE menu_code=?',
                     (SCOPE_ROOT,))
    if _table_exists(conn, 'menu_permissions'):
        for menu in MENUS:
            conn.execute('DELETE FROM menu_permissions WHERE menu_code=?',
                         (menu['menu_code'],))
    if _table_exists(conn, 'permission_set_permissions'):
        for code, _name, _rtype, _action in PERMISSIONS:
            prow = conn.execute('SELECT id FROM permissions WHERE code=?',
                                (code,)).fetchone()
            if prow:
                conn.execute(
                    'DELETE FROM permission_set_permissions WHERE permission_id=?',
                    (prow[0],))
    conn.commit()
    print('[v441] 回滚完成')
    return True


def downgrade(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        return downgrade_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    import sys
    target = sys.argv[1] if len(sys.argv) > 1 else 'meta/architecture.db'
    migrate(Path(target))
    verify(Path(target))