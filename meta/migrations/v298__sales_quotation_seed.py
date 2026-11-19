# -*- coding: utf-8 -*-
"""[v298 2026-11-17] 销售报价单种子（编号 / 类型 / 权限 / 菜单 / 定价兜底）

依据:
  docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
  §4.3 头类型 / §4.4 行类型 / §4.5 编号 / §6.4 定价过程确定 / §9 权限菜单

范围:
  1. number_sequences 增编号序列 SQ（SQ-{yyyymm}-5 位流水）。
  2. type_definitions 头类型：
       SQ_STD（标准报价，is_default=1）
       SQ_SVC（服务报价，is_default=0）
     两条均 document_category=standard + document_role=quotation
     （不扩全局 document_category 枚举）。
  3. type_definitions 行类型：
       SQL_STD（material, delivery_relevant=1）
       SQL_SVC（service, delivery_relevant=0）
       SQL_TXT（text, delivery_relevant=0）
       SQL_ALT（material, delivery_relevant=1，备选行：挂 parent_line_id，默认不转单）
  4. 绑定：SQ_STD/SQ_SVC → 编号序列 SQ；
     SQ_STD.default_type_id → SQL_STD；SQ_SVC.default_type_id → SQL_SVC。
  5. permissions：sales_quotation:{create,read,update,delete}。
  6. menus：销售 → 报价单（/sales-quotations）。
  7. pricing_determinations：PD_SQ_STD / PD_SQ_SVC 兜底规则，
     复制 PD_STD 的 calc_procedure / lookup_sequence，seq=900。

幂等:
  全部先查后用；重复执行打印 [SKIP]。表缺失（老库 / 单测内存库）一律 SKIP。
"""

import json
import sqlite3
import sys
from pathlib import Path

SCOPE_BO = 'sales_quotation'
TYPE_TABLE = 'type_definitions'

HEADER_TYPES = (
    # (code, name, is_default, default_line_code, description)
    ('SQ_STD', '标准报价', 1, 'SQL_STD',
     '标准销售报价：物料行 + 取价 / 有效期 / 审批 / 转订单'),
    ('SQ_SVC', '服务报价', 0, 'SQL_SVC',
     '服务销售报价：服务行不建交货计划'),
)

LINE_TYPES = (
    # (code, name, line_category, delivery_relevant, description)
    ('SQL_STD', '标准行', 'material', 1, '默认物料行：可取价、可转订单'),
    ('SQL_SVC', '服务行', 'service', 0, '服务行：不参与交付'),
    ('SQL_TXT', '文本行', 'text', 0, '文本行：不定价、不计量'),
    ('SQL_ALT', '备选行', 'material', 1, '备选行：挂 parent_line_id，默认不转订单'),
)

NUMBER_SEQUENCE = (
    'SQ', '销售报价单编号', 'SQ-{DATE:yyyymm}-{SEQ:5}', 'quote_date', 1,
    'error', '销售报价单取号：SQ-年月-5 位流水，按年度重置',
)

PERMISSION_ACTIONS = (
    ('create', '新建销售报价单'),
    ('read', '查看销售报价单'),
    ('update', '修改销售报价单'),
    ('delete', '删除销售报价单'),
)

SALES_ROOT_CODE = 'sales'
MENU_CODE = 'sales-quotation-management'
MENU = {
    'menu_code': MENU_CODE,
    'menu_name': '报价单',
    'menu_path': '/sales-quotations',
    'page_type': 'object_list',
    'primary_object_type': 'sales_quotation',
    'object_types': ['sales_quotation'],
    'bo_bindings': [
        {'bo_id': 'sales_quotation', 'role': 'primary',
         'include_actions': ['create', 'read', 'update', 'delete', 'list']},
    ],
    'required_permissions': [
        f'sales_quotation:{action}' for action, _label in PERMISSION_ACTIONS],
    'parent_menu': SALES_ROOT_CODE,
    'icon': 'Document',
    'color': '#f59e0b',
    'description': '销售报价单：有效期 / 取价 / 审批 / 转订单',
    'sort_order': 3,
    'is_active': 1,
    'show_in_sidebar': 0,
    'auto_generated': 0,
    'data_permission_hint': {
        'resource_types': ['sales_quotation'],
        'message': '建议分配销售报价单数据权限（按销售组织）',
    },
}

DETERMINATION_SEQ = 900
DETERMINATION_VALID_FROM = '2000-01-01'


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _type_id(conn: sqlite3.Connection, code: str, level: str):
    row = conn.execute(
        'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
        (SCOPE_BO, level, code)).fetchone()
    return row[0] if row else None


def _ensure_type(conn: sqlite3.Connection, code: str, name: str, level: str,
                 document_category, line_category, delivery_relevant,
                 description: str, is_default: bool = False) -> int:
    existing = _type_id(conn, code, level)
    if existing:
        print(f'  - [SKIP] 类型 {SCOPE_BO}/{level}/{code} 已存在 (id={existing})')
        return int(existing)

    now = conn.execute("SELECT datetime('now')").fetchone()[0]
    if level == 'header':
        cur = conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, document_category, document_role, '
            ' direction, is_default, status, description, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)',
            (code, name, SCOPE_BO, level, document_category, 'quotation',
             1 if is_default else 0, 'active', description, now))
    else:
        cur = conn.execute(
            'INSERT INTO type_definitions '
            '(code, name, scope_bo, level, line_category, delivery_relevant, '
            ' status, description, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (code, name, SCOPE_BO, level, line_category, delivery_relevant,
             'active', description, now))
    new_id = int(cur.lastrowid)
    print(f'  - [NEW] 类型 {SCOPE_BO}/{level}/{code} (id={new_id})')
    return new_id


def _do_number_sequence(conn: sqlite3.Connection):
    if not _table_exists(conn, 'number_sequences'):
        print('  - [SKIP] 表 number_sequences 不存在, 跳过编号序列种子')
        return None
    code = NUMBER_SEQUENCE[0]
    row = conn.execute(
        'SELECT id FROM number_sequences WHERE code=?', (code,)).fetchone()
    if row:
        print(f'  - [SKIP] 编号序列 {code} 已存在 (id={row[0]})')
        return int(row[0])
    cur = conn.execute(
        'INSERT INTO number_sequences '
        '(code, name, pattern, scope_fields, date_field, start_value, '
        ' on_exhaust, preview, status, description, created_at) '
        "VALUES (?, ?, ?, NULL, ?, ?, ?, NULL, 'active', ?, datetime('now'))",
        (code, NUMBER_SEQUENCE[1], NUMBER_SEQUENCE[2], NUMBER_SEQUENCE[3],
         NUMBER_SEQUENCE[4], NUMBER_SEQUENCE[5], NUMBER_SEQUENCE[6]))
    print(f'  - [NEW] 编号序列 {code} (id={cur.lastrowid})')
    return int(cur.lastrowid)


def _do_types(conn: sqlite3.Connection) -> dict:
    if not _table_exists(conn, TYPE_TABLE):
        print(f'  - [SKIP] 表 {TYPE_TABLE} 不存在, 跳过类型种子')
        return {}
    ids = {}
    for code, name, is_default, _line_code, desc in HEADER_TYPES:
        ids[code] = _ensure_type(
            conn, code, name, 'header', 'standard', None, 1, desc,
            is_default=bool(is_default))
    for code, name, line_category, delivery_relevant, desc in LINE_TYPES:
        ids[code] = _ensure_type(
            conn, code, name, 'line', None, line_category, delivery_relevant,
            desc)
    return ids


def _bind(conn: sqlite3.Connection, type_ids: dict, sequence_id) -> None:
    if not _table_exists(conn, TYPE_TABLE):
        return
    for code, _name, _is_default, line_code, _desc in HEADER_TYPES:
        header_id = type_ids.get(code)
        if not header_id:
            continue
        row = conn.execute(
            'SELECT number_sequence_id, default_type_id FROM type_definitions '
            'WHERE id=?', (header_id,)).fetchone()
        if sequence_id and row and not row[0]:
            conn.execute(
                'UPDATE type_definitions SET number_sequence_id=? WHERE id=?',
                (sequence_id, header_id))
            print(f'  - [BIND] {code} → 编号序列 id={sequence_id}')
        elif sequence_id:
            print(f'  - [SKIP] {code} number_sequence_id 已绑定')
        line_id = type_ids.get(line_code)
        if line_id and row and not row[1]:
            conn.execute(
                'UPDATE type_definitions SET default_type_id=? WHERE id=?',
                (line_id, header_id))
            print(f'  - [BIND] {code} → 默认行类型 {line_code}')
        elif line_id:
            print(f'  - [SKIP] {code} default_type_id 已绑定')


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] permissions 表不存在')
        return
    for action, label in PERMISSION_ACTIONS:
        code = f'{SCOPE_BO}:{action}'
        cur = conn.execute(
            'INSERT OR IGNORE INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)',
            (code, label, SCOPE_BO, action))
        if cur.rowcount:
            print(f'  - [NEW] 权限 {code}')
        else:
            print(f'  - [SKIP] 权限 {code} 已存在')


def _do_menus(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'menus'):
        print('  - [SKIP] menus 表不存在')
        return
    # 销售顶层分组（v121 已建；此处兜底，避免独立库缺父菜单）
    if not conn.execute(
            "SELECT 1 FROM menus WHERE menu_code = ?", (SALES_ROOT_CODE,)).fetchone():
        conn.execute(
            'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
            'object_types, primary_object_type, bo_bindings, required_permissions, '
            'parent_menu, icon, color, description, sort_order, is_active, '
            'show_in_sidebar, auto_generated) '
            "VALUES (?, '销售', '', '', '[]', '', '[]', '[]', '', 'Tickets', "
            "'#f59e0b', '销售域：销售订单及其后续履约单据', 30, 1, 1, 0)",
            (SALES_ROOT_CODE,))
        print('  - [NEW] 父菜单 sales')

    if conn.execute(
            "SELECT 1 FROM menus WHERE menu_code = ?", (MENU['menu_code'],)).fetchone():
        print(f"  - [SKIP] 菜单 {MENU['menu_code']} 已存在")
        return

    conn.execute(
        'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
        'object_types, primary_object_type, bo_bindings, required_permissions, '
        'parent_menu, icon, color, description, sort_order, is_active, '
        'show_in_sidebar, auto_generated) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (
            MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
            MENU['page_type'], json.dumps(MENU['object_types'], ensure_ascii=False),
            MENU['primary_object_type'],
            json.dumps(MENU['bo_bindings'], ensure_ascii=False),
            json.dumps(MENU['required_permissions'], ensure_ascii=False),
            MENU['parent_menu'], MENU['icon'], MENU['color'], MENU['description'],
            MENU['sort_order'], MENU['is_active'], MENU['show_in_sidebar'],
            MENU['auto_generated'],
        ))
    print(f"  - [NEW] 菜单 {MENU['menu_code']} @ {MENU['menu_path']}")

    if _table_exists(conn, 'menu_permissions'):
        cur = conn.execute(
            'INSERT OR IGNORE INTO menu_permissions (menu_code, menu_name, '
            'menu_path, required_permissions, required_any_permission, '
            'parent_menu, icon, sort_order, is_active, data_permission_hint) '
            'VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?)',
            (
                MENU['menu_code'], MENU['menu_name'], MENU['menu_path'],
                json.dumps(MENU['required_permissions'], ensure_ascii=False),
                MENU['parent_menu'], MENU['icon'], MENU['sort_order'],
                MENU['is_active'],
                json.dumps(MENU['data_permission_hint'], ensure_ascii=False),
            ))
        print(f"  - [{'NEW' if cur.rowcount else 'SKIP'}] menu_permissions "
              f"{MENU['menu_code']}")


def _do_determinations(conn: sqlite3.Connection, type_ids: dict) -> None:
    if not _table_exists(conn, 'pricing_determinations'):
        print('  - [SKIP] pricing_determinations 表不存在')
        return
    base = conn.execute(
        "SELECT calc_procedure_id, lookup_sequence_id FROM pricing_determinations "
        "WHERE code='PD_STD'").fetchone()
    if not base:
        base = conn.execute(
            'SELECT calc_procedure_id, lookup_sequence_id FROM pricing_determinations '
            "WHERE status='active' AND calc_procedure_id IS NOT NULL "
            'ORDER BY seq, id LIMIT 1').fetchone()
    if not base:
        print('  - [SKIP] 无可复制的定价过程（缺 PD_STD）')
        return
    procedure_id, sequence_id = base

    for header_code in ('SQ_STD', 'SQ_SVC'):
        order_type_id = type_ids.get(header_code)
        if not order_type_id:
            continue
        code = f'PD_{header_code}'
        if conn.execute(
                'SELECT 1 FROM pricing_determinations WHERE code=?',
                (code,)).fetchone():
            print(f'  - [SKIP] 定价确定 {code} 已存在')
            continue
        conn.execute(
            'INSERT INTO pricing_determinations '
            '(code, name, sales_org_id, order_type_id, rate_table_id, '
            ' calc_procedure_id, lookup_sequence_id, currency, seq, '
            ' valid_from, valid_to, status, description, created_at) '
            "VALUES (?, ?, NULL, ?, NULL, ?, ?, NULL, ?, ?, NULL, 'active', ?, "
            "datetime('now'))",
            (code, f'销售报价定价兜底（{header_code}）', order_type_id,
             procedure_id, sequence_id, DETERMINATION_SEQ,
             DETERMINATION_VALID_FROM, '报价行取价兜底规则，过程/序列复制自 PD_STD'))
        print(f'  - [NEW] 定价确定 {code} (order_type={header_code})')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print(f'[v298] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v298] 开始: 销售报价单类型 / 编号 / 权限 / 菜单 / 定价种子')
        sequence_id = _do_number_sequence(conn)
        type_ids = _do_types(conn)
        _bind(conn, type_ids, sequence_id)
        _do_permissions(conn)
        _do_menus(conn)
        _do_determinations(conn, type_ids)
        conn.commit()
        print('[v298] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v298] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v298 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if _table_exists(conn, 'number_sequences'):
            if not conn.execute(
                    'SELECT 1 FROM number_sequences WHERE code=?',
                    (NUMBER_SEQUENCE[0],)).fetchone():
                print(f'[v298 verify] FAIL: 缺编号序列 {NUMBER_SEQUENCE[0]}')
                ok = False

        if _table_exists(conn, TYPE_TABLE):
            for code, _name, is_default, line_code, _desc in HEADER_TYPES:
                header_id = _type_id(conn, code, 'header')
                if not header_id:
                    print(f'[v298 verify] FAIL: 缺头类型 {code}')
                    ok = False
                    continue
                row = conn.execute(
                    'SELECT document_category, document_role, is_default, '
                    'default_type_id, number_sequence_id, status '
                    'FROM type_definitions WHERE id=?', (header_id,)).fetchone()
                if row[0] != 'standard' or row[1] != 'quotation':
                    print(f'[v298 verify] FAIL: {code} 文档身份不符')
                    ok = False
                if int(row[2] or 0) != is_default:
                    print(f'[v298 verify] FAIL: {code} is_default 不符')
                    ok = False
                line_id = _type_id(conn, line_code, 'line')
                if not line_id or int(row[3] or 0) != int(line_id or 0):
                    print(f'[v298 verify] FAIL: {code}.default_type_id 未指向 '
                          f'{line_code}')
                    ok = False
                if not row[4]:
                    print(f'[v298 verify] FAIL: {code}.number_sequence_id 未绑定')
                    ok = False
                if row[5] != 'active':
                    print(f'[v298 verify] FAIL: {code} 未启用')
                    ok = False

            for code, _name, line_category, delivery_relevant, _desc in LINE_TYPES:
                type_id = _type_id(conn, code, 'line')
                if not type_id:
                    print(f'[v298 verify] FAIL: 缺行类型 {code}')
                    ok = False
                    continue
                row = conn.execute(
                    'SELECT line_category, delivery_relevant, status '
                    'FROM type_definitions WHERE id=?', (type_id,)).fetchone()
                if (row[0] or '') != line_category:
                    print(f'[v298 verify] FAIL: 行类型 {code} line_category 不符')
                    ok = False
                if int(row[1] or 0) != delivery_relevant:
                    print(f'[v298 verify] FAIL: 行类型 {code} delivery_relevant 不符')
                    ok = False
                if row[2] != 'active':
                    print(f'[v298 verify] FAIL: 行类型 {code} 未启用')
                    ok = False

        if _table_exists(conn, 'permissions'):
            for action, _label in PERMISSION_ACTIONS:
                code = f'{SCOPE_BO}:{action}'
                if not conn.execute(
                        'SELECT 1 FROM permissions WHERE code=?', (code,)).fetchone():
                    print(f'[v298 verify] FAIL: 缺权限 {code}')
                    ok = False

        if _table_exists(conn, 'menus'):
            if not conn.execute(
                    'SELECT 1 FROM menus WHERE menu_code=?', (MENU_CODE,)).fetchone():
                print(f'[v298 verify] FAIL: 缺菜单 {MENU_CODE}')
                ok = False

        if _table_exists(conn, 'pricing_determinations'):
            for header_code in ('SQ_STD', 'SQ_SVC'):
                code = f'PD_{header_code}'
                row = conn.execute(
                    'SELECT calc_procedure_id, status FROM pricing_determinations '
                    'WHERE code=?', (code,)).fetchone()
                if not row or not row[0] or row[1] != 'active':
                    print(f'[v298 verify] FAIL: 定价确定 {code} 缺失或未启用')
                    ok = False

        if ok:
            print('[v298 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删定价规则 / 菜单 / 权限 / 编号。类型行保留（可能已被单据引用）。"""
    if not db_path.exists():
        print(f'[v298] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, 'pricing_determinations'):
            conn.execute(
                "DELETE FROM pricing_determinations WHERE code IN "
                "('PD_SQ_STD', 'PD_SQ_SVC')")
        if _table_exists(conn, 'menus'):
            conn.execute('DELETE FROM menus WHERE menu_code=?', (MENU_CODE,))
        if _table_exists(conn, 'menu_permissions'):
            conn.execute(
                'DELETE FROM menu_permissions WHERE menu_code=?', (MENU_CODE,))
        if _table_exists(conn, 'permissions'):
            for action, _label in PERMISSION_ACTIONS:
                conn.execute(
                    'DELETE FROM permissions WHERE code=?',
                    (f'{SCOPE_BO}:{action}',))
        if _table_exists(conn, 'number_sequences'):
            conn.execute(
                'DELETE FROM number_sequences WHERE code=?',
                (NUMBER_SEQUENCE[0],))
        conn.commit()
        print('[v298] 回滚完成（类型行保留）')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v298] 回滚失败: {e}')
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v298__sales_quotation_seed.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
