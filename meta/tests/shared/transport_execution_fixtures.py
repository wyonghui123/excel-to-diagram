# -*- coding: utf-8 -*-
"""运输执行（C1–C6）测试夹具。

测试正文禁止出现 INSERT/UPDATE/DELETE 原始 SQL（conftest raw-SQL 守卫会
整文件 skip）；因此把种子 DML 集中在本模块，测试文件只调用函数。
"""
from __future__ import annotations

from meta.tests.inventory_test_doubles import build_db, seed
from meta.tests.shared.schema_subset import create_tables

TABLES = ('transport_appointments', 'transport_handovers', 'task_groups',
          'tasks', 'warehouse_tasks', 'handling_units', 'reason_codes',
          'rule_traces')

DOC_TYPE = 'delivery'
DOC_ID = 1
RECEIPT_TYPE_CODE = 'RCV_PO'


def build_transport_db():
    """内存库 + 运输执行相关表 + 一条可用的收货事务类型。"""
    conn = build_db()
    create_tables(conn, list(TABLES))
    seed(conn)
    if not conn.execute(
            'SELECT 1 FROM inventory_transaction_types WHERE code = ?',
            [RECEIPT_TYPE_CODE]).fetchone():
        conn.execute(
            "INSERT INTO inventory_transaction_types (code, name, category, "
            "direction, affects_on_hand, status, sort_order, created_at) "
            "VALUES (?, '采购收货', 'receipt', 'in', 1, 'active', 101, "
            "datetime('now'))", [RECEIPT_TYPE_CODE])
    conn.commit()
    return conn


def add_reason_code(conn, code='DISCREPANCY_QTY', scope='transport'):
    conn.execute(
        'INSERT OR IGNORE INTO reason_codes (scope, code, name, category, '
        "is_active, sort_order, created_at) VALUES (?, ?, ?, 'exception', 1, 10, "
        "datetime('now'))", [scope, code, '差异-测试'])
    conn.commit()


def add_receipt_transaction(conn, doc_type=DOC_TYPE, doc_id=DOC_ID,
                            created_at='2026-11-25 09:00:00',
                            transaction_no='TX-RCV-1'):
    row = conn.execute(
        'SELECT id FROM inventory_transaction_types WHERE code = ?',
        [RECEIPT_TYPE_CODE]).fetchone()
    type_id = row[0]
    org_id = conn.execute('SELECT id FROM orgs ORDER BY id LIMIT 1').fetchone()[0]
    location_id = conn.execute(
        'SELECT id FROM locations ORDER BY id LIMIT 1').fetchone()[0]
    item_id = conn.execute('SELECT id FROM items ORDER BY id LIMIT 1').fetchone()[0]
    uom_id = conn.execute('SELECT id FROM uoms ORDER BY id LIMIT 1').fetchone()[0]
    conn.execute(
        'INSERT INTO inventory_transactions (transaction_no, '
        'transaction_type_id, transaction_date, org_id, location_id, item_id, '
        'uom_id, qty, base_qty, direction, source_doc_type, source_doc_id, '
        'source_line_id, source_event_key, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, 10, 10, 'in', ?, ?, 1, ?, ?)",
        [transaction_no, type_id, created_at, org_id, location_id, item_id,
         uom_id, doc_type, doc_id, 'seed:%s' % transaction_no, created_at])
    conn.commit()


def add_stage_task(conn, task_id='t-stage-1', status='done',
                   doc_type=DOC_TYPE, doc_id=DOC_ID):
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'doc_ref_type, doc_ref_id, origin_key, created_at) '
        "VALUES (?, '集货任务', 'story', ?, 'human', 'wms_stage', ?, ?, ?, "
        "datetime('now'))",
        [task_id, status, doc_type, str(doc_id), 'stage:%s' % task_id])
    conn.commit()


def add_task(conn, task_id, task_kind='wms_stage', doc_type=DOC_TYPE,
             doc_id=DOC_ID):
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'doc_ref_type, doc_ref_id, origin_key, created_at) '
        "VALUES (?, '停靠任务', 'story', 'ready', 'human', ?, ?, ?, ?, "
        "datetime('now'))",
        [task_id, task_kind, doc_type, str(doc_id), 'trip:%s' % task_id])
    conn.commit()


def add_handling_unit(conn, hu_id=1, status='shipped'):
    org_id = conn.execute('SELECT id FROM orgs ORDER BY id LIMIT 1').fetchone()[0]
    location_id = conn.execute(
        'SELECT id FROM locations ORDER BY id LIMIT 1').fetchone()[0]
    conn.execute(
        "INSERT INTO handling_units (id, hu_no, hu_type, org_id, location_id, "
        "status, created_at) VALUES (?, ?, 'pallet', ?, ?, ?, datetime('now'))",
        [hu_id, 'HU-%s' % hu_id, org_id, location_id, status])
    conn.commit()


def set_stage_status(conn, task_id='t-stage-1', status='done'):
    conn.execute('UPDATE tasks SET status = ? WHERE id = ?', [status, task_id])
    conn.commit()


def add_appointment(conn, appointment_no='APT-0001', doc_type=DOC_TYPE,
                    doc_id=DOC_ID, handover_type='unload',
                    scheduled_start_at='2026-11-25 08:00:00',
                    status='requested'):
    conn.execute(
        'INSERT INTO transport_appointments (appointment_no, doc_ref_type, '
        'doc_ref_id, handover_type, dock_resource_id, scheduled_start_at, '
        'status, org_id, created_at) '
        "VALUES (?, ?, ?, ?, 11, ?, ?, 1, datetime('now'))",
        [appointment_no, doc_type, doc_id, handover_type,
         scheduled_start_at, status])
    conn.commit()
    return conn.execute(
        'SELECT id FROM transport_appointments WHERE appointment_no = ?',
        [appointment_no]).fetchone()[0]


def count_rows(conn, table):
    return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
