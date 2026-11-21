# -*- coding: utf-8 -*-
"""[generated] sales_order 种子（来源: sales_order.yaml#seeds）

由 meta/core/seed_generator.py 生成，请勿手工编辑。
语义: create-only；每张表先查后插，整包可重复执行。
"""
import json
import sqlite3
from pathlib import Path

SCOPE_BO = "sales_order"
TYPES_LINE = [   {   'level': 'line',
        'code': 'STD',
        'name': '标准物料行',
        'status': 'active',
        'line_category': 'material'},
    {   'level': 'line',
        'code': 'SVC',
        'name': '服务行',
        'status': 'active',
        'line_category': 'service'},
    {   'level': 'line',
        'code': 'RET',
        'name': '退货行',
        'status': 'active',
        'line_category': 'return'},
    {   'level': 'line',
        'code': 'FOC',
        'name': '免费行',
        'status': 'active',
        'line_category': 'free_of_charge'},
    {   'level': 'line',
        'code': 'TXT',
        'name': '文本行',
        'status': 'active',
        'line_category': 'text'}]
TYPES_HEADER = [   {   'level': 'header',
        'code': 'TA',
        'name': '标准销售订单',
        'status': 'active',
        'document_category': 'standard',
        'default_type': 'STD'},
    {   'level': 'header',
        'code': 'RE',
        'name': '退货订单',
        'status': 'active',
        'document_category': 'return',
        'default_type': 'RET'}]
NUMBERING = {   'code': 'SO_STD',
    'name': '标准销售订单编号',
    'pattern': 'SO-{DATE:yyyymm}-{SEQ:6}',
    'date_field': 'order_date',
    'start_value': 1,
    'on_exhaust': 'error'}
PERMISSIONS = [   'sales_order:create',
    'sales_order:read',
    'sales_order:update',
    'sales_order:delete']
CONTROL_PARAMETERS = [   {'code': 'allow_partial_delivery', 'name': '允许部分交货'},
    {'code': 'allow_over_delivery', 'name': '允许超量交货'},
    {'code': 'allow_under_delivery', 'name': '允许欠量交货'},
    {'code': 'pricing_relevant', 'name': '行参与定价'},
    {'code': 'billing_relevant', 'name': '行参与开票'},
    {'code': 'inventory_effect', 'name': '行影响库存'},
    {'code': 'cost_relevant', 'name': '行参与成本'},
    {'code': 'require_customer_po', 'name': '客户订单号必填'},
    {'code': 'default_payment_term', 'name': '默认付款条件'},
    {'code': 'qty_required', 'name': '行数量必录'},
    {'code': 'price_required', 'name': '行单价必录'},
    {'code': 'default_incoterm', 'name': '默认贸易条款'},
    {'code': 'default_tax_code', 'name': '默认税码'},
    {'code': 'tax_included_pricing', 'name': '价格含税'},
    {'code': 'tax_date_basis', 'name': '税率取用基准日'}]
DOC_FLOW = []
MENUS = []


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
    for key in ('delivery_relevant', 'description'):
        if key in item:
            cols.append(key)
            vals.append(item[key])
    cur = conn.execute(
        'INSERT INTO type_definitions (%s) VALUES (%s)'
        % (', '.join(cols), ', '.join('?' * len(cols))), vals)
    print('  + INSERT type %s/%s' % (level, code))
    return cur.lastrowid


def migrate(db_path, skip_backup=False):
    db_path = Path(db_path)
    if not db_path.exists():
        print('[seed] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        seq_id = None
        if NUMBERING:
            code = NUMBERING['code']
            row = conn.execute('SELECT id FROM number_sequences WHERE code=?',
                               (code,)).fetchone()
            if row:
                seq_id = row[0]
                print('  SKIP number_sequence %s' % code)
            else:
                cur = conn.execute(
                    'INSERT INTO number_sequences (code, name, pattern, date_field, '
                    'start_value, on_exhaust, status) VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (code, NUMBERING.get('name') or code,
                     NUMBERING.get('pattern') or '{SEQ:6}',
                     NUMBERING.get('date_field') or 'order_date',
                     int(NUMBERING.get('start_value') or 1),
                     NUMBERING.get('on_exhaust') or 'error',
                     NUMBERING.get('status') or 'active'))
                seq_id = cur.lastrowid
                print('  + INSERT number_sequence %s' % code)

        line_ids = {}
        for item in TYPES_LINE:
            line_ids[item['code']] = _insert_type(conn, item)
        for item in TYPES_HEADER:
            default_id = line_ids.get(item.get('default_type'))
            if item.get('default_type') and default_id is None:
                raise ValueError('默认行类型 %s 未在声明中' % item['default_type'])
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
        if MENUS and _table_exists(conn, 'menus'):
            for menu in MENUS:
                menu_code = menu.get('menu_code') or ''
                if not menu_code:
                    continue
                if _exists(conn, 'SELECT 1 FROM menus WHERE menu_code=?', (menu_code,)):
                    print('  SKIP menu %s' % menu_code)
                    continue
                conn.execute(
                    'INSERT OR IGNORE INTO menus (menu_code, menu_name, menu_path, '
                    'page_type, object_types, primary_object_type, bo_bindings, '
                    'required_permissions, required_any_permission, '
                    'data_permission_hint, page_config, parent_menu, is_active, '
                    'auto_generated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 1, 1)',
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
                     json.dumps({}, ensure_ascii=False),
                     json.dumps(menu.get('page_config') or {}, ensure_ascii=False),
                     menu.get('parent_menu') or ''))
                print('  + INSERT menu %s' % menu_code)


        conn.commit()
        print('[seed] sales_order 完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[seed] sales_order 失败: %s' % error)
        return False
    finally:
        conn.close()
