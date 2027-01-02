# -*- coding: utf-8 -*-
"""[generated] supplier_negotiation 种子（来源: supplier_negotiation.yaml#seeds）

由 meta/core/seed_generator.py 生成，请勿手工编辑。
语义: create-only；每张表先查后插，整包可重复执行。
"""
import json
import sqlite3
from pathlib import Path

SCOPE_BO = "supplier_negotiation"
TYPES_LINE = [   {   'level': 'line',
        'code': 'SNL_GOODS',
        'name': '物料行',
        'line_category': 'material',
        'delivery_relevant': True,
        'description': '默认物料行：可报价、可授标'},
    {   'level': 'line',
        'code': 'SNL_SERVICE',
        'name': '服务行',
        'line_category': 'service',
        'delivery_relevant': False,
        'description': '服务行：item_id 可空'}]
TYPES_HEADER = [   {   'level': 'header',
        'code': 'SN_RFQ',
        'name': '询价',
        'document_category': 'standard',
        'document_role': 'negotiation',
        'direction': 1,
        'is_default': True,
        'default_type': 'SNL_GOODS',
        'numbering': 'RFQ',
        'description': '标准询价：需求行 + 邀请供应商 + 报价 + 比价授标'},
    {   'level': 'header',
        'code': 'SN_RFI',
        'name': '信息征询',
        'document_category': 'standard',
        'document_role': 'negotiation',
        'direction': 1,
        'is_default': False,
        'default_type': 'SNL_GOODS',
        'numbering': 'RFI',
        'description': '信息征询：只收集供应商信息，不产生价格事实'}]
NUMBERING = {   'code': 'RFQ',
    'name': '询价单编号',
    'pattern': 'RFQ-{DATE:yyyymm}-{SEQ:5}',
    'date_field': 'created_at',
    'start_value': 1,
    'on_exhaust': 'error'}
# [TP-32 2026-11-21] 多序列声明（NUMBERING 保留为首条，兼容既有断言）
NUMBERINGS = [   {   'code': 'RFQ',
        'name': '询价单编号',
        'pattern': 'RFQ-{DATE:yyyymm}-{SEQ:5}',
        'date_field': 'created_at',
        'start_value': 1,
        'on_exhaust': 'error'},
    {   'code': 'RFI',
        'name': '信息征询单编号',
        'pattern': 'RFI-{DATE:yyyymm}-{SEQ:5}',
        'date_field': 'created_at',
        'start_value': 1,
        'on_exhaust': 'error'}]
PERMISSIONS = [   'supplier_negotiation:create',
    'supplier_negotiation:read',
    'supplier_negotiation:update',
    'supplier_negotiation:delete',
    'supplier_negotiation:publish',
    'supplier_negotiation:award',
    'supplier_negotiation:approve',
    'supplier_negotiation:reject',
    'supplier_response:create',
    'supplier_response:read',
    'supplier_response:update']
CONTROL_PARAMETERS = [   {   'code': 'supplier_sourcing.award_outcome_default',
        'name': '授标默认产出模式',
        'domain': 'procurement'},
    {   'code': 'supplier_sourcing.allow_late_response_default',
        'name': '默认是否接受迟到报价',
        'domain': 'procurement'},
    {   'code': 'supplier_sourcing.sealed_visibility_default',
        'name': '默认报价可见性',
        'domain': 'procurement'}]
DOC_FLOW = []
MENUS = [   {   'menu_code': 'supplier-sourcing',
        'menu_name': '供应商寻源',
        'menu_path': '/supplier-negotiations',
        'page_type': 'object_list',
        'primary_object_type': 'supplier_negotiation',
        'object_types': ['supplier_negotiation'],
        'bo_bindings': [   {   'bo_id': 'supplier_negotiation',
                               'role': 'primary',
                               'include_actions': [   'create',
                                                      'read',
                                                      'update',
                                                      'delete',
                                                      'list']}],
        'required_permissions': [   'supplier_negotiation:read',
                                    'supplier_negotiation:create',
                                    'supplier_negotiation:update',
                                    'supplier_negotiation:delete'],
        'parent_menu': 'procurement',
        'icon': 'Files',
        'color': '#10b981',
        'description': '供应商寻源：询价 / 报价 / 比价 / 授标',
        'sort_order': 40,
        'show_in_sidebar': 1,
        'auto_generated': 0}]

# [C2 / TP-27 2026-11-21] 审批策略声明（policy / condition / step）
APPROVALS = [   {   'code': 'SN_AWARD',
        'name': '询价授标审批（默认）',
        'trigger_action': 'award',
        'priority': 100,
        'conditions': [   {   'group_no': 1,
                              'logic': 'and',
                              'field_id': 'revision_no',
                              'operator': '>=',
                              'value_number': 0.0}],
        'steps': [   {   'step_no': 1,
                         'approver_type': 'role',
                         'approver_ref': 'purchase_manager',
                         'approve_mode': 'any'}]}]


def _exists(conn, sql, params):
    return conn.execute(sql, params).fetchone() is not None


def _table_exists(conn, table):
    return _exists(conn, "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                   (table,))


def _insert_type(conn, item, default_type_id=None, seq_id=None):
    level = item.get('level') or 'header'
    code = item['code']
    if _exists(conn, 'SELECT 1 FROM type_definitions WHERE scope_bo=? AND level=? '
                     'AND code=?', (SCOPE_BO, level, code)):
        print('  SKIP type %s/%s' % (level, code))
        return conn.execute('SELECT id FROM type_definitions WHERE scope_bo=? '
                            'AND level=? AND code=?',
                            (SCOPE_BO, level, code)).fetchone()[0]
    cols = ['scope_bo', 'level', 'code', 'name', 'status',
            'document_category', 'line_category', 'is_default',
            'default_type_id', 'number_sequence_id']
    vals = [SCOPE_BO, level, code, item.get('name') or code,
            item.get('status') or 'active', item.get('document_category'),
            item.get('line_category'), int(item.get('is_default') or 0),
            default_type_id, seq_id]
    # [TP-24 2026-11-21] 行类型的 delivery_relevant 与说明是业务语义，
    # 仅在声明显式给出时写入，避免影响未使用这两个键的对象。
    # [C3b / TP-28 2026-11-21] 头类型的 document_role / direction 同样按需透传。
    for key in ('delivery_relevant', 'description', 'document_role', 'direction'):
        if key in item:
            cols.append(key)
            vals.append(item[key])
    cur = conn.execute(
        'INSERT INTO type_definitions (%s) VALUES (%s)'
        % (', '.join(cols), ', '.join('?' * len(cols))), vals)
    print('  + INSERT type %s/%s' % (level, code))
    return cur.lastrowid


def _seed_approvals(conn):
    """[C2 / TP-27 2026-11-21] 审批策略：policy/condition/step 三段幂等补种。"""
    if not APPROVALS:
        return
    for table in ('approval_policies', 'approval_policy_conditions',
                  'approval_policy_steps'):
        if not _table_exists(conn, table):
            print('  SKIP approvals: %s 不存在' % table)
            return
    for item in APPROVALS:
        code = item.get('code') or ''
        if not code:
            continue
        row = conn.execute('SELECT id FROM approval_policies WHERE code=?',
                           (code,)).fetchone()
        if row:
            policy_id = int(row[0])
            print('  SKIP approval policy %s' % code)
        else:
            cur = conn.execute(
                'INSERT INTO approval_policies (code, name, scope_bo, '
                'trigger_action, priority, status, description, created_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                (code, item.get('name') or code, SCOPE_BO,
                 item.get('trigger_action') or 'submit',
                 int(item.get('priority') or 100),
                 item.get('status') or 'active',
                 item.get('description') or ''))
            policy_id = int(cur.lastrowid)
            print('  + INSERT approval policy %s' % code)

        for index, cond in enumerate(item.get('conditions') or (), 1):
            group_no = int(cond.get('group_no') or 1)
            field_id = cond.get('field_id') or cond.get('field') or ''
            operator = cond.get('operator') or '='
            if cond.get('value_text') is not None:
                value_text = cond['value_text']
                value_number = value_json = None
            elif cond.get('value_number') is not None:
                value_number = cond['value_number']
                value_text = value_json = None
            else:
                value_json = cond.get('value_json')
                if isinstance(value_json, (dict, list)):
                    value_json = json.dumps(value_json, ensure_ascii=False)
                value_text = value_number = None
            exists = conn.execute(
                'SELECT 1 FROM approval_policy_conditions WHERE policy_id=? '
                'AND group_no=? AND field_id=? AND operator=? '
                "AND IFNULL(value_text,'')=IFNULL(?,'') "
                'AND IFNULL(value_number,-1)=IFNULL(?,-1) '
                "AND IFNULL(value_json,'')=IFNULL(?,'')",
                (policy_id, group_no, field_id, operator,
                 value_text, value_number, value_json)).fetchone()
            if exists:
                print('  SKIP approval condition %s#%s' % (code, index))
                continue
            conn.execute(
                'INSERT INTO approval_policy_conditions (policy_id, group_no, '
                'logic, field_id, operator, value_text, value_number, '
                "value_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
                (policy_id, group_no, cond.get('logic') or 'and', field_id,
                 operator, value_text, value_number, value_json))
            print('  + INSERT approval condition %s#%s' % (code, index))

        for index, step in enumerate(item.get('steps') or (), 1):
            step_no = int(step.get('step_no') or index)
            exists = conn.execute(
                'SELECT 1 FROM approval_policy_steps '
                'WHERE policy_id=? AND step_no=?',
                (policy_id, step_no)).fetchone()
            if exists:
                print('  SKIP approval step %s#%s' % (code, step_no))
                continue
            conn.execute(
                'INSERT INTO approval_policy_steps (policy_id, step_no, '
                'approver_type, approver_ref, approve_mode, created_at) '
                "VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (policy_id, step_no, step.get('approver_type') or 'role',
                 step.get('approver_ref') or '',
                 step.get('approve_mode') or 'any'))
            print('  + INSERT approval step %s#%s' % (code, step_no))


def migrate_conn(conn):
    try:
        seq_ids = {}
        for item in NUMBERINGS:
            code = item['code']
            row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                               (code,)).fetchone()
            if row:
                seq_ids[code] = row[0]
                print('  SKIP number_sequence %s' % code)
                continue
            cur = conn.execute(
                'INSERT INTO number_sequences (code, name, pattern, date_field, '
                'start_value, on_exhaust, status) VALUES (?, ?, ?, ?, ?, ?, ?)',
                (code, item.get('name') or code,
                 item.get('pattern') or '{SEQ:6}',
                 item.get('date_field') or 'order_date',
                 int(item.get('start_value') or 1),
                 item.get('on_exhaust') or 'error',
                 item.get('status') or 'active'))
            seq_ids[code] = cur.lastrowid
            print('  + INSERT number_sequence %s' % code)

        line_ids = {}
        for item in TYPES_LINE:
            line_ids[item['code']] = _insert_type(conn, item)
        # [TP-32 2026-11-21] 多条序列时不再默认绑第一条：
        # 类型显式声明 numbering 才绑定；仅一条序列时保持旧行为。
        only_seq_id = next(iter(seq_ids.values())) if len(seq_ids) == 1 else None
        for item in TYPES_HEADER:
            default_id = line_ids.get(item.get('default_type'))
            if item.get('default_type') and default_id is None:
                raise ValueError('默认行类型 %s 未在声明中' % item['default_type'])
            expected = item.get('numbering')
            if expected:
                if expected not in seq_ids:
                    raise ValueError('类型 %s 声明的序列 %s 未在 seeds.numbering 中'
                                     % (item['code'], expected))
                seq_id = seq_ids[expected]
            else:
                seq_id = only_seq_id
            _insert_type(conn, item, default_type_id=default_id, seq_id=seq_id)

        for code in PERMISSIONS:
            if _exists(conn, 'SELECT 1 FROM permissions WHERE code=?', (code,)):
                print('  SKIP permission %s' % code)
                continue
            conn.execute('INSERT INTO permissions (code, name) VALUES (?, ?)',
                         (code, code))
            print('  + INSERT permission %s' % code)

        for item in CONTROL_PARAMETERS:
            code = item['code']
            if _exists(conn, 'SELECT 1 FROM control_parameter_defs WHERE code=?',
                       (code,)):
                print('  SKIP control_parameter %s' % code)
                continue
            conn.execute(
                'INSERT INTO control_parameter_defs (code, name, domain, target_bo) '
                'VALUES (?, ?, ?, ?)',
                (code, item.get('name') or code, item.get('domain') or 'sales',
                 SCOPE_BO))
            print('  + INSERT control_parameter %s' % code)

        for rule in DOC_FLOW:
            rule_id = rule['rule_id']
            if _exists(conn, 'SELECT 1 FROM doc_flow_rule WHERE rule_id=?',
                       (rule_id,)):
                print('  SKIP doc_flow %s' % rule_id)
                continue
            conn.execute(
                'INSERT INTO doc_flow_rule (rule_id, source_bo, target_bo, pool) '
                'VALUES (?, ?, ?, ?)',
                (rule_id, rule.get('source_bo') or SCOPE_BO,
                 rule.get('target_bo') or '', rule.get('pool') or 'default'))
            print('  + INSERT doc_flow %s' % rule_id)

        # [C8 加固 2026-11-21] 菜单种子：缺表跳过；menu_code 与 MenuAutoGenerator 同口径。
        # [C3 / TP-28 2026-11-21] 展示字段与权限字段改为声明值，缺省保持既有行为。
        if MENUS and _table_exists(conn, 'menus'):
            for menu in MENUS:
                menu_code = menu.get('menu_code') or ''
                if not menu_code:
                    continue
                if _exists(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (menu_code,)):
                    print('  SKIP menu %s' % menu_code)
                    continue
                any_permission = menu.get('required_any_permission')
                if isinstance(any_permission, (list, tuple, dict)):
                    any_permission = json.dumps(any_permission, ensure_ascii=False)
                else:
                    any_permission = int(any_permission or 0)
                hint = menu.get('data_permission_hint')
                if isinstance(hint, (dict, list)):
                    hint = json.dumps(hint, ensure_ascii=False)
                elif hint is None:
                    hint = json.dumps({}, ensure_ascii=False)
                is_active = menu.get('is_active')
                is_active = 1 if is_active is None else int(is_active)
                show_in_sidebar = menu.get('show_in_sidebar')
                show_in_sidebar = 1 if show_in_sidebar is None else int(show_in_sidebar)
                auto_generated = menu.get('auto_generated')
                auto_generated = 1 if auto_generated is None else int(auto_generated)
                conn.execute(
                    'INSERT OR IGNORE INTO menus (menu_code, menu_name, menu_path, '
                    'page_type, object_types, primary_object_type, bo_bindings, '
                    'required_permissions, required_any_permission, '
                    'data_permission_hint, page_config, parent_menu, icon, color, '
                    'description, sort_order, is_active, show_in_sidebar, '
                    'auto_generated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
                    '?, ?, ?, ?, ?)',
                    (menu_code,
                     menu.get('menu_name') or menu_code,
                     menu.get('menu_path') or '',
                     menu.get('page_type') or 'object_list',
                     json.dumps(menu.get('object_types') or [SCOPE_BO],
                                ensure_ascii=False),
                     menu.get('primary_object_type') or SCOPE_BO,
                     json.dumps(menu.get('bo_bindings') or [], ensure_ascii=False),
                     json.dumps(menu.get('required_permissions') or [],
                                ensure_ascii=False),
                     any_permission,
                     hint,
                     json.dumps(menu.get('page_config') or {}, ensure_ascii=False),
                     menu.get('parent_menu') or '',
                     menu.get('icon') or '',
                     menu.get('color') or '',
                     menu.get('description') or '',
                     int(menu.get('sort_order') or 0),
                     is_active,
                     show_in_sidebar,
                     auto_generated))
                print('  + INSERT menu %s' % menu_code)

        _seed_approvals(conn)


        conn.commit()
        print('[seed] supplier_negotiation 完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[seed] supplier_negotiation 失败: %s' % error)
        return False


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[seed] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        return migrate_conn(conn)
    finally:
        conn.close()
