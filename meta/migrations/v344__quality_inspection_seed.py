# -*- coding: utf-8 -*-
"""[Quality P0 2026-11-22] 质量检验模块种子（可重复执行）

依据: docs/specs/spec-quality-inspection-p0-2026-11-21.md
      §17.15.9-4（控制参数 + 枚举）、§17.15.9-5（头类型/编号）、
      §9.1（权限）、§17.13.7（菜单）、§17.15.16（case_type=quality）

内容:
  1. 头类型 QPL_STD / QIN_STD + 编号序列 QPL / QIN；
  2. 枚举类型 quality_inspection_mode（inherit/force_on/force_off）、
     quality_no_plan_policy（block/warn/skip）；
  3. 控制参数 def + 全局默认值（inherit / block）；
  4. case_types 增加 QUALITY（议题载体，P0 只用于拒收追溯）；
  5. 权限 9 条（§9.1 + override_release）；
  6. 菜单 3 条（检验项 / 检验计划 / 检验单）。

语义: create-only；每张表先查后插，整包可重复执行。
"""
import json
import sqlite3
from pathlib import Path

SCOPE_BO = 'quality_inspection'

ENUM_TYPES = (
    {
        'id': 'quality_inspection_mode',
        'name': '检验触发模式',
        'description': '物料默认需检验与否的组织/业务级覆盖；inherit = 沿用 items.inspection_required',
        'values': (
            ('inherit', '沿用物料默认', 'inherit'),
            ('force_on', '强制检验', 'force_on'),
            ('force_off', '强制免检', 'force_off'),
        ),
    },
    {
        'id': 'quality_no_plan_policy',
        'name': '无计划检验策略',
        'description': '收货建检时未命中已批准检验计划的处理方式',
        'values': (
            ('block', '阻断收货', 'block'),
            ('warn', '建无计划单待补', 'warn'),
            ('skip', '跳过检验', 'skip'),
        ),
    },
)

#: (code, name, pattern, date_field)
NUMBER_SEQUENCES = (
    ('QPL', '检验计划编号', 'QPL-{DATE:yyyymm}-{SEQ:6}', 'created_at'),
    ('QIN', '检验单编号', 'QIN-{DATE:yyyymm}-{SEQ:6}', 'inspection_date'),
)

#: 头类型 (code, name, document_category, sequence_code)
HEADER_TYPES = (
    ('QPL_STD', '标准检验计划', 'standard', 'QPL'),
    ('QIN_STD', '标准检验单', 'standard', 'QIN'),
)

#: (code, name, value_type, enum_type_id, default_value, description)
CONTROL_PARAMS = (
    ('quality.inspection.mode', '检验触发模式', 'enum', 'quality_inspection_mode',
     'inherit', 'inherit = 沿用 items.inspection_required；force_on/force_off 按组织覆盖'),
    ('quality.inspection.no_plan_policy', '无计划检验策略', 'enum',
     'quality_no_plan_policy', 'block',
     '未命中已批准计划时：block 回滚收货 / warn 建无计划检验单 / skip 跳过'),
)

#: (parameter_code, value, description)
CONTROL_VALUES = (
    ('quality.inspection.mode', 'inherit', '全局默认：沿用物料 inspection_required'),
    ('quality.inspection.no_plan_policy', 'block', '全局默认：无计划阻断收货'),
)

#: (code, name, action) —— §9.1 八条 + override_release
PERMISSIONS = (
    ('quality_characteristic:manage', '检验项维护'),
    ('quality_plan:manage', '检验计划维护'),
    ('quality_plan:approve', '检验计划审批'),
    ('quality_inspection:read', '检验单查看'),
    ('quality_inspection:create', '检验单创建'),
    ('quality_inspection:record', '检验结果录入'),
    ('quality_inspection:complete', '检验判定'),
    ('quality_inspection:cancel', '检验单取消'),
    ('quality_inspection:override_release', '质量放行授权'),
)

#: 质量不合格议题类型（P0 仅拒收追溯，不做 CAPA）
CASE_TYPE = {
    'code': 'QUALITY',
    'name': '质量不合格',
    'domain': 'quality',
    'source_object_types': ['inspection', 'receipt', 'delivery'],
    'default_severity': 'major',
    'stages': ['triage', 'containment', 'investigation', 'disposition', 'verification'],
    'allowed_action_codes': ['use_as_is', 'rework', 'scrap', 'return', 'pending_mrb'],
    'liability_mode': 'optional',
    'due_days': 15,
    'action_due_days': 7,
    'verification_days': 7,
    'description': '质量检验拒收产生的议题；处置后果由检验单承载，议题只做追溯',
}

MENUS = (
    {
        'menu_code': 'quality-characteristics',
        'menu_name': '检验项',
        'menu_path': '/quality/characteristics',
        'primary_object_type': 'inspection_characteristic',
        'object_types': ['inspection_characteristic'],
        'required_permissions': ['quality_characteristic:manage'],
        'icon': 'ListChecks',
        'sort_order': 80,
        'description': '检验项主数据（数据类型 / 规格上下限 / 单位）',
    },
    {
        'menu_code': 'quality-inspection-plans',
        'menu_name': '检验计划',
        'menu_path': '/quality/inspection-plans',
        'primary_object_type': 'inspection_plan',
        'object_types': ['inspection_plan', 'inspection_plan_line'],
        'required_permissions': ['quality_plan:manage', 'quality_plan:approve'],
        'icon': 'ClipboardCheck',
        'sort_order': 81,
        'description': '按物料 / 供应商 / 组织定义检验规则',
    },
    {
        'menu_code': 'quality-inspections',
        'menu_name': '检验单',
        'menu_path': '/quality/inspections',
        'primary_object_type': 'inspection',
        'object_types': ['inspection', 'inspection_line'],
        'required_permissions': [
            'quality_inspection:read', 'quality_inspection:create',
            'quality_inspection:record', 'quality_inspection:complete',
            'quality_inspection:cancel',
        ],
        'icon': 'BadgeCheck',
        'sort_order': 82,
        'description': '收货在线检验与库存临时检验',
    },
)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _exists(conn, sql, params=()):
    return conn.execute(sql, params).fetchone() is not None


def _seed_enums(conn):
    for item in ENUM_TYPES:
        type_id = item['id']
        if _exists(conn, 'SELECT 1 FROM enum_types WHERE id=?', (type_id,)):
            print('  SKIP enum_type %s' % type_id)
        else:
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, "
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (type_id, item['name'], item['description']))
            print('  + INSERT enum_type %s' % type_id)
        for sort_order, (code, label, name_en) in enumerate(item['values'], start=1):
            if _exists(conn, 'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                       (type_id, code)):
                print('  SKIP enum_value %s.%s' % (type_id, code))
                continue
            conn.execute(
                "INSERT INTO enum_values (enum_type_id, code, name, name_en, "
                "sort_order, is_active, is_system, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, label, name_en, sort_order))
            print('  + INSERT enum_value %s.%s' % (type_id, code))


def _seed_numbering(conn):
    """返回 {sequence_code: sequence_id}"""
    ids = {}
    for code, name, pattern, date_field in NUMBER_SEQUENCES:
        row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                           (code,)).fetchone()
        if row:
            ids[code] = row[0]
            print('  SKIP number_sequence %s' % code)
            continue
        cur = conn.execute(
            'INSERT INTO number_sequences (code, name, pattern, date_field, '
            'start_value, on_exhaust, status) VALUES (?, ?, ?, ?, 1, ?, ?)',
            (code, name, pattern, date_field, 'error', 'active'))
        ids[code] = cur.lastrowid
        print('  + INSERT number_sequence %s' % code)
    return ids


def _seed_header_types(conn, sequence_ids):
    for code, name, document_category, sequence_code in HEADER_TYPES:
        if _exists(conn, 'SELECT 1 FROM type_definitions '
                         'WHERE scope_bo=? AND level=? AND code=?',
                   (SCOPE_BO, 'header', code)):
            print('  SKIP type header/%s' % code)
            continue
        conn.execute(
            'INSERT INTO type_definitions (scope_bo, level, code, name, status, '
            'document_category, line_category, is_default, default_type_id, '
            'number_sequence_id) VALUES (?, ?, ?, ?, ?, ?, NULL, 0, NULL, ?)',
            (SCOPE_BO, 'header', code, name, 'active', document_category,
             sequence_ids.get(sequence_code)))
        print('  + INSERT type header/%s' % code)


def _seed_permissions(conn):
    for code, name in PERMISSIONS:
        if _exists(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
            print('  SKIP permission %s' % code)
            continue
        conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)', (code, name))
        print('  + INSERT permission %s' % code)


def _param_id(conn, code):
    row = conn.execute('SELECT id FROM control_parameter_defs WHERE code=?',
                       (code,)).fetchone()
    return row[0] if row else None


def _seed_control_parameters(conn):
    for code, name, value_type, enum_type_id, default_value, desc in CONTROL_PARAMS:
        param_id = _param_id(conn, code)
        if param_id:
            print('  SKIP control_parameter %s' % code)
        else:
            cur = conn.execute(
                'INSERT INTO control_parameter_defs (code, name, domain, value_type, '
                'enum_type_id, target_bo, default_value, description, status, '
                "created_at) VALUES (?, ?, 'inventory', ?, ?, NULL, ?, ?, 'active', "
                "datetime('now'))",
                (code, name, value_type, enum_type_id, default_value, desc))
            param_id = cur.lastrowid
            print('  + INSERT control_parameter %s' % code)

    for code, value, desc in CONTROL_VALUES:
        param_id = _param_id(conn, code)
        if not param_id:
            print('  ! 跳过取值 %s：参数缺失' % code)
            continue
        if _exists(conn,
                   'SELECT 1 FROM control_parameter_values '
                   'WHERE control_parameter_id=? AND org_id IS NULL '
                   'AND document_type_id IS NULL AND line_type_id IS NULL '
                   'AND item_group_id IS NULL AND specificity_rank=100',
                   (param_id,)):
            print('  SKIP control_value %s' % code)
            continue
        conn.execute(
            'INSERT INTO control_parameter_values (control_parameter_id, org_id, '
            'document_type_id, line_type_id, item_group_id, specificity_rank, value, '
            "status, description, created_at) VALUES (?, NULL, NULL, NULL, NULL, 100, "
            "?, 'active', ?, datetime('now'))",
            (param_id, value, desc))
        print('  + INSERT control_value %s=%s' % (code, value))


def _seed_case_type(conn):
    if _exists(conn, 'SELECT 1 FROM case_types WHERE code=?', (CASE_TYPE['code'],)):
        print('  SKIP case_type %s' % CASE_TYPE['code'])
        return
    conn.execute(
        'INSERT INTO case_types (code, name, domain, source_object_types, '
        ' default_severity, stages, reason_enum_type_id, defect_enum_type_id, '
        ' allowed_action_codes, default_action_by_reason, liability_mode, '
        ' liability_party_types, approval_action_codes, approval_rules, '
        ' due_days, action_due_days, verification_days, '
        ' close_requires_verification, close_evidence_required, '
        ' workflow_key, workflow_version, number_sequence_id, config, '
        ' status, sort_order, description, tenant_id, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, ?, NULL, ?, NULL, NULL, NULL, "
        ' ?, ?, ?, 0, 0, NULL, NULL, NULL, NULL, ?, 100, ?, 1, datetime(\'now\'))',
        (CASE_TYPE['code'], CASE_TYPE['name'], CASE_TYPE['domain'],
         json.dumps(CASE_TYPE['source_object_types'], ensure_ascii=False),
         CASE_TYPE['default_severity'],
         json.dumps(CASE_TYPE['stages'], ensure_ascii=False),
         json.dumps(CASE_TYPE['allowed_action_codes'], ensure_ascii=False),
         CASE_TYPE['liability_mode'], CASE_TYPE['due_days'],
         CASE_TYPE['action_due_days'], CASE_TYPE['verification_days'],
         'active', CASE_TYPE['description']))
    print('  + INSERT case_type %s' % CASE_TYPE['code'])


def _seed_menus(conn):
    if not MENUS:
        return
    if not _table_exists(conn, 'menus'):
        print('  ! 缺少 menus 表，跳过菜单')
        return
    for menu in MENUS:
        code = menu['menu_code']
        if _exists(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (code,)):
            print('  SKIP menu %s' % code)
            continue
        conn.execute(
            'INSERT INTO menus (menu_code, menu_name, menu_path, page_type, '
            'object_types, primary_object_type, bo_bindings, required_permissions, '
            'required_any_permission, data_permission_hint, page_config, '
            'parent_menu, icon, description, sort_order, is_active, '
            'show_in_sidebar, auto_generated) '
            "VALUES (?, ?, ?, 'object_list', ?, ?, ?, ?, 0, ?, '{}', '', ?, ?, ?, 1, 1, 0)",
            (code, menu['menu_name'], menu['menu_path'],
             json.dumps(menu['object_types'], ensure_ascii=False),
             menu['primary_object_type'],
             json.dumps([{'bo_id': menu['primary_object_type'], 'role': 'primary',
                          'include_actions': ['create', 'read', 'update', 'delete',
                                              'list']}], ensure_ascii=False),
             json.dumps(menu['required_permissions'], ensure_ascii=False),
             json.dumps({'resource_types': menu['object_types'],
                         'message': '建议分配%s数据权限' % menu['menu_name']},
                        ensure_ascii=False),
             menu.get('icon'), menu['description'], menu['sort_order']))
        print('  + INSERT menu %s' % code)


def _apply(conn) -> bool:
    print('[v344] 开始: 质量检验种子')
    required = ('enum_types', 'type_definitions', 'number_sequences',
                'permissions', 'control_parameter_defs')
    missing = [t for t in required if not _table_exists(conn, t)]
    if missing:
        print('[v344] 缺少基础表 %s，跳过' % ','.join(missing))
        return False
    _seed_enums(conn)
    sequence_ids = _seed_numbering(conn)
    _seed_header_types(conn, sequence_ids)
    _seed_permissions(conn)
    _seed_control_parameters(conn)
    if _table_exists(conn, 'case_types'):
        _seed_case_type(conn)
    _seed_menus(conn)
    return True


def migrate_conn(conn) -> bool:
    """在已打开连接上执行种子写入（双后端 / 测试复用，本函数负责提交）。"""
    try:
        if not _apply(conn):
            return False
        conn.commit()
        print('[v344] 完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[v344] 失败: %s' % error)
        return False


def verify_conn(conn) -> bool:
    required = ('enum_types', 'enum_values', 'type_definitions',
                'number_sequences', 'permissions', 'control_parameter_defs',
                'case_types')
    if any(not _table_exists(conn, t) for t in required):
        return False
    checks = (
        ('SELECT 1 FROM enum_types WHERE id=?', ('quality_inspection_mode',)),
        ('SELECT 1 FROM enum_types WHERE id=?', ('quality_no_plan_policy',)),
        ('SELECT 1 FROM number_sequences WHERE code=?', ('QPL',)),
        ('SELECT 1 FROM number_sequences WHERE code=?', ('QIN',)),
        ('SELECT 1 FROM type_definitions WHERE scope_bo=? AND code=?',
         (SCOPE_BO, 'QPL_STD')),
        ('SELECT 1 FROM type_definitions WHERE scope_bo=? AND code=?',
         (SCOPE_BO, 'QIN_STD')),
        ('SELECT 1 FROM control_parameter_defs WHERE code=?',
         ('quality.inspection.mode',)),
        ('SELECT 1 FROM control_parameter_defs WHERE code=?',
         ('quality.inspection.no_plan_policy',)),
        ('SELECT 1 FROM case_types WHERE code=?', ('QUALITY',)),
        ('SELECT 1 FROM permissions WHERE code=?',
         ('quality_inspection:override_release',)),
    )
    for sql, params in checks:
        if not _exists(conn, sql, params):
            return False
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v344] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        return migrate_conn(conn)
    finally:
        conn.close()


def verify(db_path) -> bool:
    conn = sqlite3.connect(str(db_path))
    try:
        return verify_conn(conn)
    finally:
        conn.close()
