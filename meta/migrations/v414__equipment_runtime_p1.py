# -*- coding: utf-8 -*-
"""[设备运行时 P1 2026-11-30] 停机台账 + 运行状态枚举

依据:
  docs/specs/spec-device-runtime-p1-2026-11-30.md §3 / §4 / §5

内容:
  · 新建 `equipment_downtimes`（表结构真源 = meta/schemas/equipment_downtime.yaml，
    本迁移不写 DDL，按声明用 SchemaGenerator 建表 + 索引）；
  · `reason_codes.scope` 增 `equipment`：旧库 CHECK 约束不含该值时重建表（保数据）；
  · 枚举字典播种：`equipment_downtime_type` / `equipment_downtime_source` /
    `reason_code_scope` 增 `equipment`；
  · 停机原因种子 9 行（scope='equipment', category='downtime'）；
  · 编号序列 `EQUIPMENT_DOWNTIME_NO`。

不变量:
  - 幂等：表/索引/枚举/原因码/编号已存在只打印 [SKIP]；
  - 字典值必须与 yaml 的 enum_values 完全一致（LINT-2 口径）；
  - 回滚：表内有数据则保留表；种子按 (scope, code) 精确删除。
"""

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v414__equipment_runtime_p1'

DOWNTIME_TABLE = 'equipment_downtimes'

DOWNTIME_TYPE_ENUM = 'equipment_downtime_type'
DOWNTIME_TYPE_VALUES = (
    ('unplanned', '非计划停机'),
    ('changeover', '换型调试'),
    ('planned', '计划停机'),
)

DOWNTIME_SOURCE_ENUM = 'equipment_downtime_source'
DOWNTIME_SOURCE_VALUES = (
    ('MANUAL', '人工登记'),
    ('WORK_ORDER', '维保工单'),
    ('IOT', 'IoT 自动'),
)

SCOPE_ENUM = 'reason_code_scope'
SCOPE_VALUE = ('equipment', '设备')

#: (code, name) —— 顺序即 sort_order；UNATTRIBUTED 为系统原因码（P1 仅播种）
REASON_SEEDS = (
    ('EQUIP_FAILURE', '设备故障'),
    ('TOOL_FAILURE', '工装/模具故障'),
    ('MATERIAL_SHORTAGE', '缺料'),
    ('CHANGEOVER', '换型/调试'),
    ('NO_OPERATOR', '无操作员'),
    ('PLANNED_MAINT', '计划保养'),
    ('UTILITY_OUTAGE', '水电气异常'),
    ('OTHER', '其他'),
    ('UNATTRIBUTED', '未归因'),
)

NUMBERING_CODE = 'EQUIPMENT_DOWNTIME_NO'
NUMBERING_NAME = '设备停机编号'
NUMBERING_PATTERN = 'ED-{DATE:yyyymmdd}-{SEQ:4}'
NUMBERING_DATE_FIELD = 'start_at'

#: 运行看板只读权限（API `@require_permission('equipment_runtime:read')` 依赖）
RUNTIME_PERMISSIONS = (
    ('equipment_runtime:read', '设备运行看板查看', 'equipment_runtime', 'read'),
)

#: 菜单编码 / 路径 / 父菜单（父菜单优先挂设备列表，缺失时挂顶层）
RUNTIME_MENU = {
    'menu_code': 'equipment-runtime-board',
    'menu_name': '设备运行时',
    'menu_path': '/equipment/equipment-runtime-board',
    'parent_menu': 'equipment',
    'icon': 'Odometer',
    'color': '#0ea5e9',
    'sort_order': 95,
    'description': '设备状态 / 进行中停机 / MTTR / MTBF / 可用率只读看板',
}

DATA_PERMISSION_HINT = {
    'resource_types': [],
    'message': '只读看板，数据权限随设备档案继承',
}

_SCOPE_STEP = 10


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _generator():
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    return SchemaGenerator('sqlite')


def _object_by_table(table: str):
    _bootstrap()
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'table_name', None) == table:
            return obj
    raise RuntimeError('声明缺对象: %s' % table)


def _declaration() -> dict:
    _bootstrap()
    import yaml
    path = Path(__file__).resolve().parents[1] / 'schemas' / 'equipment_downtime.yaml'
    with open(path, 'r', encoding='utf-8') as handle:
        return yaml.safe_load(handle) or {}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _existing_columns(conn: sqlite3.Connection, table: str):
    return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]


# ────────────────────────────────────────────
# 子步骤
# ────────────────────────────────────────────

def _do_table(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, DOWNTIME_TABLE):
        print('  - [SKIP] 表 %s 已存在' % DOWNTIME_TABLE)
        return
    generator = _generator()
    obj = _object_by_table(DOWNTIME_TABLE)
    create_sql = generator.generate_create_table(obj)
    if not create_sql:
        raise RuntimeError('生成 DDL 为空: %s' % DOWNTIME_TABLE)
    conn.execute(create_sql)
    for index_sql in generator.generate_create_index(obj):
        if index_sql and index_sql.strip():
            conn.execute(index_sql)
    print('  - [NEW] 表 %s（含索引）' % DOWNTIME_TABLE)


def _ensure_type(conn: sqlite3.Connection, type_id: str, name: str) -> None:
    if conn.execute('SELECT 1 FROM enum_types WHERE id = ?',
                    (type_id,)).fetchone():
        print('  - [SKIP] 枚举类型 %s 已存在' % type_id)
        return
    conn.execute(
        'INSERT INTO enum_types (id, name, category, mutability, created_at) '
        "VALUES (?, ?, 'business', 'extensible', ?)",
        (type_id, name, _now()))
    print('  - [NEW] 枚举类型 %s' % type_id)


def _ensure_values(conn: sqlite3.Connection, type_id: str, values) -> None:
    for order, (code, name) in enumerate(values):
        if conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (type_id, code)).fetchone():
            print('  - [SKIP] %s.%s 已存在' % (type_id, code))
            continue
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            'is_active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
            (type_id, code, name, order, _now()))
        print('  - [NEW] %s.%s' % (type_id, code))


def _ensure_scope_value(conn: sqlite3.Connection) -> None:
    code, name = SCOPE_VALUE
    if conn.execute(
            'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
            (SCOPE_ENUM, code)).fetchone():
        print('  - [SKIP] %s.%s 已存在' % (SCOPE_ENUM, code))
        return
    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values '
        'WHERE enum_type_id = ?', (SCOPE_ENUM,)).fetchone()
    try:
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            'is_active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
            (SCOPE_ENUM, code, name, int(row[0] or 0) + 1, _now()))
    except sqlite3.IntegrityError:
        # enum_values 可能带 (enum_type_id, code) 唯一索引；并发重复播种视为已存在
        print('  - [SKIP] %s.%s 并发已存在' % (SCOPE_ENUM, code))
        return
    print('  - [NEW] %s.%s' % (SCOPE_ENUM, code))


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] 缺平台字典表（新库由快照建表）')
        return
    _ensure_type(conn, DOWNTIME_TYPE_ENUM, '设备停机类型')
    _ensure_values(conn, DOWNTIME_TYPE_ENUM, DOWNTIME_TYPE_VALUES)
    _ensure_type(conn, DOWNTIME_SOURCE_ENUM, '设备停机来源')
    _ensure_values(conn, DOWNTIME_SOURCE_ENUM, DOWNTIME_SOURCE_VALUES)
    _ensure_scope_value(conn)


def _reason_codes_need_check_rebuild(conn: sqlite3.Connection) -> bool:
    """旧库 reason_codes.scope 的 CHECK 是否缺少 equipment。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='reason_codes'"
    ).fetchone()
    if not row or not row[0]:
        return False
    sql = row[0]
    if 'CHECK' not in sql.upper():
        return False
    return "'equipment'" not in sql


def _rebuild_reason_codes_check(conn: sqlite3.Connection) -> None:
    """SQLite 无法 ALTER CHECK：保数据重建 reason_codes 表。"""
    generator = _generator()
    obj = _object_by_table('reason_codes')
    old_columns = _existing_columns(conn, 'reason_codes')
    conn.execute('ALTER TABLE reason_codes RENAME TO reason_codes_v414_old')
    create_sql = generator.generate_create_table(obj)
    if not create_sql:
        raise RuntimeError('生成 reason_codes DDL 为空')
    conn.execute(create_sql)
    new_columns = _existing_columns(conn, 'reason_codes')
    shared = [c for c in new_columns if c in old_columns]
    cols = ', '.join(shared)
    conn.execute(
        'INSERT INTO reason_codes (%s) SELECT %s FROM reason_codes_v414_old'
        % (cols, cols))
    conn.execute('DROP TABLE reason_codes_v414_old')
    for index_sql in generator.generate_create_index(obj):
        if index_sql and index_sql.strip():
            conn.execute(index_sql)
    print('  - [REBUILD] reason_codes（CHECK 增 equipment，保留 %d 列）'
          % len(shared))


def _do_reason_codes(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'reason_codes'):
        print('  - [SKIP] reason_codes 不存在，请先执行 schema 生成')
        return
    if _reason_codes_need_check_rebuild(conn):
        _rebuild_reason_codes_check(conn)
    else:
        print('  - [SKIP] reason_codes CHECK 已含 equipment')

    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM reason_codes WHERE scope = ?',
        ('equipment',)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name in REASON_SEEDS:
        if conn.execute(
                'SELECT 1 FROM reason_codes WHERE scope = ? AND code = ?',
                ('equipment', code)).fetchone():
            print('  - [SKIP] equipment.%s 已存在' % code)
            continue
        sort_order += _SCOPE_STEP
        conn.execute(
            'INSERT INTO reason_codes (scope, code, name, category, '
            'is_active, sort_order, created_at, updated_at) '
            "VALUES (?, ?, ?, 'downtime', 1, ?, ?, ?)",
            ('equipment', code, name, sort_order, _now(), _now()))
        print('  - [NEW] equipment.%s %s' % (code, name))


def _do_numbering(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'number_sequences'):
        print('  - [SKIP] number_sequences 不存在')
        return
    if conn.execute('SELECT 1 FROM number_sequences WHERE code = ?',
                    (NUMBERING_CODE,)).fetchone():
        print('  - [SKIP] 编号序列 %s 已存在' % NUMBERING_CODE)
        return
    conn.execute(
        'INSERT INTO number_sequences (code, name, pattern, date_field, '
        'start_value, on_exhaust, status, description, created_at) '
        "VALUES (?, ?, ?, ?, 1, 'error', 'active', ?, ?)",
        (NUMBERING_CODE, NUMBERING_NAME, NUMBERING_PATTERN,
         NUMBERING_DATE_FIELD,
         '设备停机编号（声明真源 meta/schemas/equipment_downtime.yaml seeds.numbering）',
         _now()))
    print('  - [NEW] 编号序列 %s（%s）' % (NUMBERING_CODE, NUMBERING_PATTERN))


def _do_permissions(conn: sqlite3.Connection) -> None:
    """播种运行看板只读权限（幂等）。"""
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] 缺 permissions 表')
        return
    for code, name, resource_type, action in RUNTIME_PERMISSIONS:
        row = conn.execute(
            'SELECT 1 FROM permissions WHERE code = ?', (code,)).fetchone()
        if row:
            print('  - [SKIP] 权限 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        print('  - [NEW] 权限 %s（%s）' % (code, name))


def _resolve_runtime_parent(conn: sqlite3.Connection) -> str:
    """父菜单：优先设备列表菜单，其次按 primary_object_type 反查，最后挂顶层。"""
    preferred = RUNTIME_MENU['parent_menu']
    if conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                    (preferred,)).fetchone():
        return preferred
    row = conn.execute(
        "SELECT menu_code FROM menus WHERE primary_object_type = 'equipment' "
        'AND parent_menu IS NOT NULL AND parent_menu <> "" '
        'ORDER BY sort_order ASC LIMIT 1').fetchone()
    if row:
        return row[0]
    print('  - [WARN] 未找到设备父菜单，运行看板挂顶层')
    return ''


def _do_menu(conn: sqlite3.Connection) -> None:
    """播种「设备运行时」看板菜单 + menu_permissions（幂等）。"""
    if not _table_exists(conn, 'menus'):
        print('  - [SKIP] 缺 menus 表')
        return
    required = json.dumps([code for code, _n, _r, _a in RUNTIME_PERMISSIONS],
                          ensure_ascii=False)
    parent = _resolve_runtime_parent(conn)
    existing = conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                            (RUNTIME_MENU['menu_code'],)).fetchone()
    if existing:
        conn.execute(
            'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, '
            "object_types='[]', primary_object_type=NULL, bo_bindings='[]', "
            'required_permissions=?, parent_menu=?, icon=?, color=?, '
            'description=?, sort_order=?, is_active=1, show_in_sidebar=1 '
            'WHERE menu_code=?',
            (RUNTIME_MENU['menu_name'], RUNTIME_MENU['menu_path'],
             'custom_page', required, parent, RUNTIME_MENU['icon'],
             RUNTIME_MENU['color'], RUNTIME_MENU['description'],
             RUNTIME_MENU['sort_order'], RUNTIME_MENU['menu_code']))
        print('  - [SKIP] 菜单 %s 已存在（已刷新）' % RUNTIME_MENU['menu_code'])
    else:
        conn.execute(
            'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
            'object_types, primary_object_type, bo_bindings, '
            'required_permissions, parent_menu, icon, color, description, '
            'sort_order, is_active, show_in_sidebar, auto_generated) '
            "VALUES (?, ?, ?, 'custom_page', '[]', NULL, '[]', ?, ?, ?, ?, ?, "
            '?, 1, 1, 0)',
            (RUNTIME_MENU['menu_code'], RUNTIME_MENU['menu_name'],
             RUNTIME_MENU['menu_path'], required, parent, RUNTIME_MENU['icon'],
             RUNTIME_MENU['color'], RUNTIME_MENU['description'],
             RUNTIME_MENU['sort_order']))
        print('  - [NEW] 菜单 %s（%s）' % (RUNTIME_MENU['menu_code'],
                                          RUNTIME_MENU['menu_name']))

    if not _table_exists(conn, 'menu_permissions'):
        return
    hint = json.dumps(DATA_PERMISSION_HINT, ensure_ascii=False)
    row = conn.execute('SELECT 1 FROM menu_permissions WHERE menu_code = ?',
                       (RUNTIME_MENU['menu_code'],)).fetchone()
    if row:
        conn.execute(
            'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
            'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
            'is_active=1, data_permission_hint=? WHERE menu_code=?',
            (RUNTIME_MENU['menu_name'], RUNTIME_MENU['menu_path'], required,
             parent, RUNTIME_MENU['icon'], RUNTIME_MENU['sort_order'], hint,
             RUNTIME_MENU['menu_code']))
    else:
        conn.execute(
            'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
            'required_permissions, required_any_permission, parent_menu, '
            'icon, sort_order, is_active, data_permission_hint) '
            'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
            (RUNTIME_MENU['menu_code'], RUNTIME_MENU['menu_name'],
             RUNTIME_MENU['menu_path'], required, parent,
             RUNTIME_MENU['icon'], RUNTIME_MENU['sort_order'], hint))


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v414] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v414] 开始: 设备运行时 P1（停机台账 + 状态枚举）')
        conn.execute('PRAGMA foreign_keys = OFF')
        conn.execute('BEGIN IMMEDIATE')
        _do_table(conn)
        _do_enums(conn)
        _do_reason_codes(conn)
        _do_numbering(conn)
        _do_permissions(conn)
        _do_menu(conn)
        conn.commit()
        conn.execute('PRAGMA foreign_keys = ON')
        print('[v414] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v414] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True

    if not _table_exists(conn, DOWNTIME_TABLE):
        print('[v414 verify] FAIL: 缺表 %s' % DOWNTIME_TABLE)
        return False
    columns = set(_existing_columns(conn, DOWNTIME_TABLE))
    required = {'downtime_no', 'equipment_id', 'start_at', 'end_at',
                'downtime_type', 'source', 'reason_code_id', 'reason_code',
                'reason_name', 'work_order_id', 'comment'}
    missing = required - columns
    if missing:
        print('[v414 verify] FAIL: %s 缺列 %s'
              % (DOWNTIME_TABLE, sorted(missing)))
        ok = False

    index_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' "
        "AND name='uk_equipment_downtime_open'").fetchone()
    if not index_row:
        print('[v414 verify] FAIL: 缺部分唯一索引 uk_equipment_downtime_open')
        ok = False

    if _table_exists(conn, 'enum_values'):
        expected = {
            DOWNTIME_TYPE_ENUM: len(DOWNTIME_TYPE_VALUES),
            DOWNTIME_SOURCE_ENUM: len(DOWNTIME_SOURCE_VALUES),
        }
        for type_id, count in expected.items():
            actual = conn.execute(
                'SELECT COUNT(*) FROM enum_values WHERE enum_type_id = ? '
                'AND is_active = 1', (type_id,)).fetchone()[0]
            if actual < count:
                print('[v414 verify] FAIL: 枚举 %s 值不足（%d < %d）'
                      % (type_id, actual, count))
                ok = False
        if not conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (SCOPE_ENUM, SCOPE_VALUE[0])).fetchone():
            print('[v414 verify] FAIL: 缺 %s.%s' % (SCOPE_ENUM, SCOPE_VALUE[0]))
            ok = False

    if _table_exists(conn, 'reason_codes'):
        for code, _name in REASON_SEEDS:
            row = conn.execute(
                'SELECT category, is_active FROM reason_codes '
                'WHERE scope = ? AND code = ?', ('equipment', code)).fetchone()
            if not row or row[0] != 'downtime' or int(row[1]) != 1:
                print('[v414 verify] FAIL: 原因码 equipment.%s 不符' % code)
                ok = False

    if _table_exists(conn, 'number_sequences'):
        if not conn.execute('SELECT 1 FROM number_sequences WHERE code = ?',
                            (NUMBERING_CODE,)).fetchone():
            print('[v414 verify] FAIL: 缺编号序列 %s' % NUMBERING_CODE)
            ok = False

    if _table_exists(conn, 'permissions'):
        for code, _name, _rt, _action in RUNTIME_PERMISSIONS:
            if not conn.execute('SELECT 1 FROM permissions WHERE code = ?',
                                (code,)).fetchone():
                print('[v414 verify] FAIL: 缺权限 %s' % code)
                ok = False

    if _table_exists(conn, 'menus'):
        if not conn.execute(
                'SELECT 1 FROM menus WHERE menu_code = ? AND is_active = 1',
                (RUNTIME_MENU['menu_code'],)).fetchone():
            print('[v414 verify] FAIL: 缺菜单 %s' % RUNTIME_MENU['menu_code'])
            ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v414 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v414 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回滚：表内有数据则保留表；枚举/原因码/编号按种子精确删除。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v414 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')

        if _table_exists(conn, DOWNTIME_TABLE):
            used = conn.execute(
                'SELECT 1 FROM %s LIMIT 1' % DOWNTIME_TABLE).fetchone()
            if used:
                print('  - [KEEP] 表 %s 已有数据，跳过删除' % DOWNTIME_TABLE)
            else:
                conn.execute('DROP TABLE %s' % DOWNTIME_TABLE)
                print('  - [DROP] 表 %s' % DOWNTIME_TABLE)

        if _table_exists(conn, 'reason_codes'):
            for code, _name in REASON_SEEDS:
                conn.execute(
                    'DELETE FROM reason_codes WHERE scope = ? AND code = ?',
                    ('equipment', code))
            print('  - [DELETE] 原因码 equipment.*')

        if _table_exists(conn, 'enum_values'):
            for type_id in (DOWNTIME_TYPE_ENUM, DOWNTIME_SOURCE_ENUM):
                conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                             (type_id,))
            conn.execute(
                'DELETE FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (SCOPE_ENUM, SCOPE_VALUE[0]))
            if _table_exists(conn, 'enum_types'):
                for type_id in (DOWNTIME_TYPE_ENUM, DOWNTIME_SOURCE_ENUM):
                    conn.execute('DELETE FROM enum_types WHERE id = ?',
                                 (type_id,))
            print('  - [DELETE] 枚举 %s / %s / %s.%s'
                  % (DOWNTIME_TYPE_ENUM, DOWNTIME_SOURCE_ENUM,
                     SCOPE_ENUM, SCOPE_VALUE[0]))

        if _table_exists(conn, 'number_sequences'):
            conn.execute('DELETE FROM number_sequences WHERE code = ?',
                         (NUMBERING_CODE,))
            print('  - [DELETE] 编号序列 %s' % NUMBERING_CODE)

        if _table_exists(conn, 'permissions'):
            for code, _name, _rt, _action in RUNTIME_PERMISSIONS:
                conn.execute('DELETE FROM permissions WHERE code = ?', (code,))
            print('  - [DELETE] 权限 %s' % ', '.join(
                code for code, _n, _r, _a in RUNTIME_PERMISSIONS))

        if _table_exists(conn, 'menu_permissions'):
            conn.execute('DELETE FROM menu_permissions WHERE menu_code = ?',
                         (RUNTIME_MENU['menu_code'],))
        if _table_exists(conn, 'menus'):
            conn.execute('DELETE FROM menus WHERE menu_code = ?',
                         (RUNTIME_MENU['menu_code'],))
            print('  - [DELETE] 菜单 %s' % RUNTIME_MENU['menu_code'])

        conn.commit()
        print('[v414 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v414 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v414 设备运行时 P1')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    handler = {'migrate': migrate, 'verify': verify,
               'rollback': rollback}[args.command]
    sys.exit(0 if handler(target) else 1)