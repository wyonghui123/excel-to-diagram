# -*- coding: utf-8 -*-
"""[generated] customer_consignment_consumption 种子（来源: customer_consignment_consumption.yaml#seeds）

由 meta/core/seed_generator.py 生成，请勿手工编辑。
语义: create-only；每张表先查后插，整包可重复执行。
"""
import sqlite3
from pathlib import Path

SCOPE_BO = "customer_consignment_consumption"
TYPES_LINE = []
TYPES_HEADER = [
    {
        "level": "header",
        "code": "CCC_STD",
        "name": "客户寄售消耗确认",
        "document_category": "standard"
    }
]
NUMBERING = {
    "code": "CCC",
    "name": "客户寄售消耗单编号",
    "pattern": "CCC-{DATE:yyyymm}-{SEQ:6}",
    "date_field": "consumption_date"
}
PERMISSIONS = [
    "customer_consignment_consumption:read",
    "customer_consignment_consumption:confirm",
    "customer_consignment_consumption:reverse"
]
CONTROL_PARAMETERS = [
    {
        "code": "inventory.customer_consignment_price_source",
        "name": "客户寄售取价来源顺序",
        "domain": "inventory"
    }
]
DOC_FLOW = []


def _exists(conn, sql, params):
    return conn.execute(sql, params).fetchone() is not None


def _insert_type(conn, item, default_type_id=None, seq_id=None):
    level = item.get('level') or 'header'
    code = item['code']
    if _exists(conn, 'SELECT 1 FROM type_definitions WHERE scope_bo=? AND level=? '
                     'AND code=?', (SCOPE_BO, level, code)):
        print('  SKIP type %s/%s' % (level, code))
        return conn.execute('SELECT id FROM type_definitions WHERE scope_bo=? '
                            'AND level=? AND code=?',
                            (SCOPE_BO, level, code)).fetchone()[0]
    cur = conn.execute(
        'INSERT INTO type_definitions (scope_bo, level, code, name, status, '
        'document_category, line_category, is_default, default_type_id, '
        'number_sequence_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (SCOPE_BO, level, code, item.get('name') or code,
         item.get('status') or 'active', item.get('document_category'),
         item.get('line_category'), int(item.get('is_default') or 0),
         default_type_id, seq_id))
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


        conn.commit()
        print('[seed] customer_consignment_consumption 完成')
        return True
    except Exception as error:
        conn.rollback()
        print('[seed] customer_consignment_consumption 失败: %s' % error)
        return False
    finally:
        conn.close()
