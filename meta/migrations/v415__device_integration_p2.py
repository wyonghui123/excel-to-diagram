# -*- coding: utf-8 -*-
"""v415：设备集成层 P2（信号映射 / 入站事件 / 自动化任务 + 字段扩展）。

依据: docs/specs/spec-device-integration-p2-2026-11-30.md §8

步骤（全部幂等）：
  1. ALTER：equipment.equipment_kind、resource_groups.work_center_kind、
     reason_codes.is_system（PRAGMA table_info 逐列判断）
  2. 新表：device_signal_mappings / device_events / automation_tasks
     （DDL 由 YAML 经 schema_generator 推导，迁移不写 DDL）
  3. 枚举：equipment_kind（11）、resource_group_work_center_kind（4）、
     reason_code_scope.automation_task
  4. 原因码：automation_task 6 条失败原因；UNATTRIBUTED.is_system=1
  5. 权限：automation_task read/create/update/dispatch/cancel/retry、
     device_signal_mapping read/create/update
  6. 菜单：automation-task / device-signal-mapping（object_list，挂 system）
  7. 编号序列：AUTOMATION_TASK_NO

口径：
  · SQLite 无法 ALTER CHECK ⇒ reason_codes 保数据重建（BEGIN IMMEDIATE）；
  · 回滚不删新表/新列（SQLite 限制），返回 False 并提示需重建。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

SIGNAL_TABLE = 'device_signal_mappings'
EVENT_TABLE = 'device_events'
TASK_TABLE = 'automation_tasks'
NEW_TABLES = (SIGNAL_TABLE, EVENT_TABLE, TASK_TABLE)

EQUIPMENT_KIND_ENUM = 'equipment_kind'
EQUIPMENT_KIND_VALUES = (
    ('CONVEYOR', '输送线'),
    ('ASRS', '立体库'),
    ('SHUTTLE', '穿梭车'),
    ('SORTER', '分拣机'),
    ('LIFT', '提升机'),
    ('AGV_AMR', 'AGV/AMR'),
    ('AUTOSTORE', '自动货柜'),
    ('ROBOT', '机器人'),
    ('INSPECTION', '检测设备'),
    ('PACKAGING', '包装设备'),
    ('OTHER', '其他'),
)

WORK_CENTER_KIND_ENUM = 'resource_group_work_center_kind'
WORK_CENTER_KIND_VALUES = (
    ('process_cell', '工艺单元'),
    ('production_unit', '生产单元'),
    ('production_line', '生产线'),
    ('storage_zone', '存储区'),
)

TASK_TYPE_ENUM = 'automation_task_type'
TASK_TYPE_VALUES = (
    ('MOVE', '搬运'),
    ('RETRIEVE', '取货'),
    ('STORE', '存货'),
    ('SORT', '分拣'),
    ('CHARGE', '充电'),
    ('PROCESS', '加工'),
    ('OTHER', '其他'),
)
TASK_EXTERNAL_SYSTEM_ENUM = 'automation_task_external_system'
TASK_EXTERNAL_SYSTEM_VALUES = (
    ('WCS', 'WCS'),
    ('MES', 'MES'),
    ('PLC', 'PLC'),
    ('WMS', 'WMS'),
    ('OTHER', '其他'),
)
TASK_STATUS_ENUM = 'automation_task_status'
TASK_STATUS_VALUES = (
    ('CREATED', '已创建'),
    ('DISPATCHED', '已下发'),
    ('ACCEPTED', '已受理'),
    ('IN_PROGRESS', '执行中'),
    ('COMPLETED', '已完成'),
    ('FAILED', '已失败'),
    ('CANCELLED', '已取消'),
)
DEVICE_EVENT_TYPE_ENUM = 'device_event_type'
DEVICE_EVENT_TYPE_VALUES = (
    ('DOWNTIME_START', '停机开始'),
    ('DOWNTIME_END', '停机结束'),
    ('MEASUREMENT', '测量读数'),
    ('TASK_EVENT', '任务状态事件'),
)
DEVICE_EVENT_QUALITY_ENUM = 'device_event_quality_code'
DEVICE_EVENT_QUALITY_VALUES = (
    ('GOOD', '正常'),
    ('BAD', '异常'),
    ('UNCERTAIN', '不确定'),
)
DEVICE_EVENT_STATUS_ENUM = 'device_event_status'
DEVICE_EVENT_STATUS_VALUES = (
    ('APPLIED', '已应用'),
    ('REJECTED', '已拒收'),
)
DEVICE_EVENT_TARGET_ENUM = 'device_event_target_object'
DEVICE_EVENT_TARGET_VALUES = (
    ('equipment_downtime', '设备停机'),
    ('measurement_record', '测量记录'),
    ('automation_task', '自动化任务'),
)
DEVICE_SIGNAL_TAG_KIND_ENUM = 'device_signal_tag_kind'
DEVICE_SIGNAL_TAG_KIND_VALUES = (
    ('MEASUREMENT', '测量读数'),
    ('DOWNTIME', '停机信号'),
)

SCOPE_ENUM = 'reason_code_scope'
SCOPE_VALUE = ('automation_task', '自动化任务')

REASON_SEEDS = (
    ('EQUIPMENT_FAULT', '设备故障'),
    ('TASK_TIMEOUT', '任务超时'),
    ('TARGET_OCCUPIED', '目标位占用'),
    ('PATH_BLOCKED', '路径阻塞'),
    ('ITEM_MISSING', '物料缺失'),
    ('OTHER', '其他'),
)
# 早期草稿种子（本迁移自身创建、从未上线）：升级到定稿清单时清理，保证终态一致
LEGACY_REASON_CODES = (
    'TARGET_UNREACHABLE',
    'BATTERY_LOW',
    'LOAD_TIMEOUT',
    'DEVICE_FAULT',
    'OPERATOR_CANCELLED',
)
REASON_SCOPE = 'automation_task'
REASON_CATEGORY = 'exception'
UNATTRIBUTED_CODE = 'UNATTRIBUTED'

NUMBERING_CODE = 'AUTOMATION_TASK_NO'
NUMBERING_NAME = '自动化任务编号'
NUMBERING_PATTERN = 'AT-{DATE:yyyymmdd}-{SEQ:5}'
NUMBERING_DATE_FIELD = 'created_at'

TASK_PERMISSIONS = (
    ('automation_task:read', '查看自动化任务', 'automation_task', 'read'),
    ('automation_task:create', '创建自动化任务', 'automation_task', 'create'),
    ('automation_task:update', '编辑自动化任务', 'automation_task', 'update'),
    ('automation_task:dispatch', '下发自动化任务', 'automation_task', 'dispatch'),
    ('automation_task:cancel', '取消自动化任务', 'automation_task', 'cancel'),
    ('automation_task:retry', '重试自动化任务', 'automation_task', 'retry'),
    ('device_signal_mapping:read', '查看设备信号映射',
     'device_signal_mapping', 'read'),
    ('device_signal_mapping:create', '创建设备信号映射',
     'device_signal_mapping', 'create'),
    ('device_signal_mapping:update', '编辑设备信号映射',
     'device_signal_mapping', 'update'),
)

MENUS = (
    {
        'menu_code': 'automation-task',
        'menu_name': '自动化任务',
        'menu_path': '/system/automation-tasks',
        'page_type': 'object_list',
        'primary_object_type': 'automation_task',
        'object_types': ['automation_task'],
        'bo_bindings': [{'bo_id': 'automation_task', 'role': 'primary',
                         'include_actions': ['create', 'read', 'update']}],
        'required_permissions': ['automation_task:read'],
        'icon': 'Cpu',
        'color': '#0ea5e9',
        'description': '设备可执行指令（7 态，失败可重试）',
        'sort_order': 58,
    },
    {
        'menu_code': 'device-signal-mapping',
        'menu_name': '设备信号映射',
        'menu_path': '/system/device-signal-mappings',
        'page_type': 'object_list',
        'primary_object_type': 'device_signal_mapping',
        'object_types': ['device_signal_mapping'],
        'bo_bindings': [{'bo_id': 'device_signal_mapping', 'role': 'primary',
                         'include_actions': ['create', 'read', 'update']}],
        'required_permissions': ['device_signal_mapping:read'],
        'icon': 'Connection',
        'color': '#0ea5e9',
        'description': '外部点位(tag)到设备/测量点/工位的映射',
        'sort_order': 59,
    },
)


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


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        'SELECT type FROM sqlite_master WHERE name = ?', (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _existing_columns(conn: sqlite3.Connection, table: str):
    return [row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)]


def _check_sql(column: str, values) -> str:
    codes = ', '.join("'%s'" % v for v, _n in values)
    return "VARCHAR(24) CHECK (%s IN (%s))" % (column, codes)


# ────────────────────────────────────────────
# 子步骤
# ────────────────────────────────────────────

def _do_columns(conn: sqlite3.Connection) -> None:
    targets = (
        ('equipment', 'equipment_kind',
         _check_sql('equipment_kind', EQUIPMENT_KIND_VALUES)),
        ('resource_groups', 'work_center_kind',
         _check_sql('work_center_kind', WORK_CENTER_KIND_VALUES)),
        ('reason_codes', 'is_system', 'BOOLEAN NOT NULL DEFAULT 0'),
    )
    for table, column, ddl in targets:
        if not _table_exists(conn, table):
            print('  - [SKIP] 表 %s 不存在' % table)
            continue
        if column in _existing_columns(conn, table):
            print('  - [SKIP] 列 %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
        print('  - [NEW] 列 %s.%s' % (table, column))


def _do_tables(conn: sqlite3.Connection) -> None:
    generator = _generator()
    for table in NEW_TABLES:
        if _table_exists(conn, table):
            print('  - [SKIP] 表 %s 已存在' % table)
            continue
        obj = _object_by_table(table)
        create_sql = generator.generate_create_table(obj)
        if not create_sql:
            raise RuntimeError('生成 DDL 为空: %s' % table)
        conn.execute(create_sql)
        for index_sql in generator.generate_create_index(obj):
            if index_sql and index_sql.strip():
                conn.execute(index_sql)
        print('  - [NEW] 表 %s（含索引）' % table)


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
        print('  - [SKIP] %s.%s 并发已存在' % (SCOPE_ENUM, code))
        return
    print('  - [NEW] %s.%s' % (SCOPE_ENUM, code))


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] 缺平台字典表（新库由快照建表）')
        return
    _ensure_type(conn, EQUIPMENT_KIND_ENUM, '设备子类型')
    _ensure_values(conn, EQUIPMENT_KIND_ENUM, EQUIPMENT_KIND_VALUES)
    _ensure_type(conn, WORK_CENTER_KIND_ENUM, '工作中心类型')
    _ensure_values(conn, WORK_CENTER_KIND_ENUM, WORK_CENTER_KIND_VALUES)
    for type_id, name, values in (
            (TASK_TYPE_ENUM, '自动化任务类型', TASK_TYPE_VALUES),
            (TASK_EXTERNAL_SYSTEM_ENUM, '外部系统', TASK_EXTERNAL_SYSTEM_VALUES),
            (TASK_STATUS_ENUM, '自动化任务状态', TASK_STATUS_VALUES),
            (DEVICE_EVENT_TYPE_ENUM, '设备事件类型', DEVICE_EVENT_TYPE_VALUES),
            (DEVICE_EVENT_QUALITY_ENUM, '数据质量码', DEVICE_EVENT_QUALITY_VALUES),
            (DEVICE_EVENT_STATUS_ENUM, '入站处理状态', DEVICE_EVENT_STATUS_VALUES),
            (DEVICE_EVENT_TARGET_ENUM, '入站目标对象', DEVICE_EVENT_TARGET_VALUES),
            (DEVICE_SIGNAL_TAG_KIND_ENUM, '点位类型', DEVICE_SIGNAL_TAG_KIND_VALUES)):
        _ensure_type(conn, type_id, name)
        _ensure_values(conn, type_id, values)
    _ensure_scope_value(conn)


def _reason_codes_need_rebuild(conn: sqlite3.Connection) -> bool:
    """旧库 scope CHECK 缺 automation_task 或缺 is_system 列 → 需重建。"""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='reason_codes'"
    ).fetchone()
    if not row or not row[0]:
        return False
    sql = row[0]
    if 'is_system' not in _existing_columns(conn, 'reason_codes'):
        return True
    if 'CHECK' not in sql.upper():
        return False
    return "'automation_task'" not in sql


def _rebuild_reason_codes(conn: sqlite3.Connection) -> None:
    generator = _generator()
    obj = _object_by_table('reason_codes')
    old_columns = _existing_columns(conn, 'reason_codes')
    conn.execute('ALTER TABLE reason_codes RENAME TO reason_codes_v415_old')
    create_sql = generator.generate_create_table(obj)
    if not create_sql:
        raise RuntimeError('生成 reason_codes DDL 为空')
    conn.execute(create_sql)
    new_columns = _existing_columns(conn, 'reason_codes')
    shared = [c for c in new_columns if c in old_columns]
    cols = ', '.join(shared)
    conn.execute(
        'INSERT INTO reason_codes (%s) SELECT %s FROM reason_codes_v415_old'
        % (cols, cols))
    conn.execute('DROP TABLE reason_codes_v415_old')
    for index_sql in generator.generate_create_index(obj):
        if index_sql and index_sql.strip():
            conn.execute(index_sql)
    print('  - [REBUILD] reason_codes（CHECK 增 automation_task，保留 %d 列）'
          % len(shared))


def _do_reason_codes(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'reason_codes'):
        print('  - [SKIP] reason_codes 不存在')
        return
    if _reason_codes_need_rebuild(conn):
        _rebuild_reason_codes(conn)
    else:
        print('  - [SKIP] reason_codes CHECK 已含 automation_task')

    seeds = {code for code, _name in REASON_SEEDS}
    for code in LEGACY_REASON_CODES:
        if code in seeds:
            continue
        removed = conn.execute(
            'DELETE FROM reason_codes WHERE scope = ? AND code = ?',
            (REASON_SCOPE, code)).rowcount
        if removed:
            print('  - [CLEAN] 草稿原因码 %s.%s（%d 行）'
                  % (REASON_SCOPE, code, removed))

    row = conn.execute(
        'SELECT COALESCE(MAX(sort_order), 0) FROM reason_codes WHERE scope = ?',
        (REASON_SCOPE,)).fetchone()
    sort_order = int(row[0] or 0)
    for code, name in REASON_SEEDS:
        if conn.execute(
                'SELECT 1 FROM reason_codes WHERE scope = ? AND code = ?',
                (REASON_SCOPE, code)).fetchone():
            print('  - [SKIP] %s.%s 已存在' % (REASON_SCOPE, code))
            continue
        sort_order += 10
        conn.execute(
            'INSERT INTO reason_codes (scope, code, name, category, '
            'is_active, is_system, sort_order, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, 1, 0, ?, ?, ?)",
            (REASON_SCOPE, code, name, REASON_CATEGORY, sort_order,
             _now(), _now()))
        print('  - [NEW] %s.%s %s' % (REASON_SCOPE, code, name))

    updated = conn.execute(
        "UPDATE reason_codes SET is_system = 1, updated_at = ? "
        "WHERE scope = 'equipment' AND code = ?",
        (_now(), UNATTRIBUTED_CODE)).rowcount
    print('  - [%s] UNATTRIBUTED.is_system=1（%d 行）'
          % ('SYNC' if updated else 'SKIP', updated))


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
         '自动化任务编号（声明真源 meta/schemas/automation_task.yaml seeds.numbering）',
         _now()))
    print('  - [NEW] 编号序列 %s（%s）' % (NUMBERING_CODE, NUMBERING_PATTERN))


def _do_permissions(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'permissions'):
        print('  - [SKIP] 缺 permissions 表')
        return
    for code, name, resource_type, action in TASK_PERMISSIONS:
        if conn.execute('SELECT 1 FROM permissions WHERE code = ?',
                        (code,)).fetchone():
            print('  - [SKIP] 权限 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO permissions (code, name, resource_type, action) '
            'VALUES (?, ?, ?, ?)', (code, name, resource_type, action))
        print('  - [NEW] 权限 %s（%s）' % (code, name))


def _resolve_parent(conn: sqlite3.Connection) -> str:
    if conn.execute("SELECT 1 FROM menus WHERE menu_code = 'system'").fetchone():
        return 'system'
    print('  - [WARN] 未找到 system 父菜单，P2 菜单挂顶层')
    return ''


def _do_menus(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, 'menus'):
        print('  - [SKIP] 缺 menus 表')
        return
    parent = _resolve_parent(conn)
    for menu in MENUS:
        required = json.dumps(menu['required_permissions'],
                              ensure_ascii=False)
        object_types = json.dumps(menu['object_types'], ensure_ascii=False)
        bo_bindings = json.dumps(menu['bo_bindings'], ensure_ascii=False)
        exists = conn.execute('SELECT 1 FROM menus WHERE menu_code = ?',
                              (menu['menu_code'],)).fetchone()
        if exists:
            conn.execute(
                'UPDATE menus SET menu_name=?, menu_path=?, page_type=?, '
                'object_types=?, primary_object_type=?, bo_bindings=?, '
                'required_permissions=?, parent_menu=?, icon=?, color=?, '
                'description=?, sort_order=?, is_active=1, show_in_sidebar=1 '
                'WHERE menu_code=?',
                (menu['menu_name'], menu['menu_path'], menu['page_type'],
                 object_types, menu['primary_object_type'], bo_bindings,
                 required, parent, menu['icon'], menu['color'],
                 menu['description'], menu['sort_order'], menu['menu_code']))
            print('  - [SKIP] 菜单 %s 已存在（已刷新）' % menu['menu_code'])
        else:
            conn.execute(
                'INSERT INTO menus (menu_code, menu_name, menu_path, '
                'page_type, object_types, primary_object_type, bo_bindings, '
                'required_permissions, parent_menu, icon, color, description, '
                'sort_order, is_active, show_in_sidebar, auto_generated) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, 0)",
                (menu['menu_code'], menu['menu_name'], menu['menu_path'],
                 menu['page_type'], object_types, menu['primary_object_type'],
                 bo_bindings, required, parent, menu['icon'], menu['color'],
                 menu['description'], menu['sort_order']))
            print('  - [NEW] 菜单 %s（%s）'
                  % (menu['menu_code'], menu['menu_name']))

        if not _table_exists(conn, 'menu_permissions'):
            continue
        hint = json.dumps({'resource_types': menu['object_types'],
                           'message': '建议分配 %s 数据权限'
                                      % menu['menu_name']}, ensure_ascii=False)
        row = conn.execute(
            'SELECT 1 FROM menu_permissions WHERE menu_code = ?',
            (menu['menu_code'],)).fetchone()
        if row:
            conn.execute(
                'UPDATE menu_permissions SET menu_name=?, menu_path=?, '
                'required_permissions=?, parent_menu=?, icon=?, sort_order=?, '
                'is_active=1, data_permission_hint=? WHERE menu_code=?',
                (menu['menu_name'], menu['menu_path'], required, parent,
                 menu['icon'], menu['sort_order'], hint, menu['menu_code']))
        else:
            conn.execute(
                'INSERT INTO menu_permissions (menu_code, menu_name, menu_path, '
                'required_permissions, required_any_permission, parent_menu, '
                'icon, sort_order, is_active, data_permission_hint) '
                'VALUES (?, ?, ?, ?, 0, ?, ?, ?, 1, ?)',
                (menu['menu_code'], menu['menu_name'], menu['menu_path'],
                 required, parent, menu['icon'], menu['sort_order'], hint))


# ────────────────────────────────────────────
# migrate / verify / rollback
# ────────────────────────────────────────────

def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v415] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v415] 开始: 设备集成层 P2（映射 + 入站 + 自动化任务）')
        conn.execute('PRAGMA foreign_keys = OFF')
        conn.execute('BEGIN IMMEDIATE')
        _do_columns(conn)
        _do_tables(conn)
        _do_enums(conn)
        _do_reason_codes(conn)
        _do_numbering(conn)
        _do_permissions(conn)
        _do_menus(conn)
        conn.commit()
        conn.execute('PRAGMA foreign_keys = ON')
        print('[v415] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v415] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def _verify_rows(conn: sqlite3.Connection) -> bool:
    ok = True

    for table in NEW_TABLES:
        if not _table_exists(conn, table):
            print('[v415 verify] FAIL: 缺表 %s' % table)
            ok = False

    for table, column in (('equipment', 'equipment_kind'),
                          ('resource_groups', 'work_center_kind'),
                          ('reason_codes', 'is_system')):
        if _table_exists(conn, table) and column not in _existing_columns(conn, table):
            print('[v415 verify] FAIL: 缺列 %s.%s' % (table, column))
            ok = False

    if _table_exists(conn, 'enum_values'):
        for type_id, values in ((EQUIPMENT_KIND_ENUM, EQUIPMENT_KIND_VALUES),
                                (WORK_CENTER_KIND_ENUM, WORK_CENTER_KIND_VALUES)):
            for code, _name in values:
                if not conn.execute(
                        'SELECT 1 FROM enum_values WHERE enum_type_id = ? '
                        'AND code = ? AND is_active = 1',
                        (type_id, code)).fetchone():
                    print('[v415 verify] FAIL: 缺枚举 %s.%s' % (type_id, code))
                    ok = False
        if not conn.execute(
                'SELECT 1 FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (SCOPE_ENUM, SCOPE_VALUE[0])).fetchone():
            print('[v415 verify] FAIL: 缺 %s.%s' % (SCOPE_ENUM, SCOPE_VALUE[0]))
            ok = False

    if _table_exists(conn, 'reason_codes'):
        for code, _name in REASON_SEEDS:
            row = conn.execute(
                'SELECT category, is_active FROM reason_codes '
                'WHERE scope = ? AND code = ?',
                (REASON_SCOPE, code)).fetchone()
            if not row or row[0] != REASON_CATEGORY or int(row[1]) != 1:
                print('[v415 verify] FAIL: 原因码 %s.%s 不符'
                      % (REASON_SCOPE, code))
                ok = False
        row = conn.execute(
            "SELECT is_system FROM reason_codes WHERE scope = 'equipment' "
            'AND code = ?', (UNATTRIBUTED_CODE,)).fetchone()
        if not row or int(row[0]) != 1:
            print('[v415 verify] FAIL: %s.is_system 不为 1' % UNATTRIBUTED_CODE)
            ok = False

    if _table_exists(conn, 'number_sequences'):
        if not conn.execute('SELECT 1 FROM number_sequences WHERE code = ?',
                            (NUMBERING_CODE,)).fetchone():
            print('[v415 verify] FAIL: 缺编号序列 %s' % NUMBERING_CODE)
            ok = False

    if _table_exists(conn, 'permissions'):
        for code, _name, _rt, _action in TASK_PERMISSIONS:
            if not conn.execute('SELECT 1 FROM permissions WHERE code = ?',
                                (code,)).fetchone():
                print('[v415 verify] FAIL: 缺权限 %s' % code)
                ok = False

    if _table_exists(conn, 'menus'):
        for menu in MENUS:
            if not conn.execute(
                    'SELECT 1 FROM menus WHERE menu_code = ? AND is_active = 1',
                    (menu['menu_code'],)).fetchone():
                print('[v415 verify] FAIL: 缺菜单 %s' % menu['menu_code'])
                ok = False
    return ok


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v415 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        ok = _verify_rows(conn)
        print('[v415 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """回滚：删本次播种的枚举/原因码/权限/菜单/序列；表与列不回滚（SQLite 限制）。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v415 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')

        if _table_exists(conn, 'reason_codes'):
            conn.execute(
                'DELETE FROM reason_codes WHERE scope = ?', (REASON_SCOPE,))
            conn.execute(
                "UPDATE reason_codes SET is_system = 0 WHERE scope = 'equipment' "
                'AND code = ?', (UNATTRIBUTED_CODE,))
            print('  - [DELETE] 原因码 %s.* / %s.is_system=0'
                  % (REASON_SCOPE, UNATTRIBUTED_CODE))

        if _table_exists(conn, 'enum_values'):
            for type_id in (EQUIPMENT_KIND_ENUM, WORK_CENTER_KIND_ENUM):
                conn.execute('DELETE FROM enum_values WHERE enum_type_id = ?',
                             (type_id,))
            conn.execute(
                'DELETE FROM enum_values WHERE enum_type_id = ? AND code = ?',
                (SCOPE_ENUM, SCOPE_VALUE[0]))
            if _table_exists(conn, 'enum_types'):
                for type_id in (EQUIPMENT_KIND_ENUM, WORK_CENTER_KIND_ENUM):
                    conn.execute('DELETE FROM enum_types WHERE id = ?',
                                 (type_id,))
            print('  - [DELETE] 枚举 %s / %s / %s.%s'
                  % (EQUIPMENT_KIND_ENUM, WORK_CENTER_KIND_ENUM,
                     SCOPE_ENUM, SCOPE_VALUE[0]))

        if _table_exists(conn, 'number_sequences'):
            conn.execute('DELETE FROM number_sequences WHERE code = ?',
                         (NUMBERING_CODE,))

        if _table_exists(conn, 'permissions'):
            for code, _name, _rt, _action in TASK_PERMISSIONS:
                conn.execute('DELETE FROM permissions WHERE code = ?', (code,))

        if _table_exists(conn, 'menu_permissions'):
            for menu in MENUS:
                conn.execute('DELETE FROM menu_permissions WHERE menu_code = ?',
                             (menu['menu_code'],))
        if _table_exists(conn, 'menus'):
            for menu in MENUS:
                conn.execute('DELETE FROM menus WHERE menu_code = ?',
                             (menu['menu_code'],))
            print('  - [DELETE] 菜单 %s'
                  % ', '.join(m['menu_code'] for m in MENUS))

        conn.commit()
        print('[v415 rollback] 已删除播种数据；新表/新列需重建库才能移除')
        return False
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v415 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()