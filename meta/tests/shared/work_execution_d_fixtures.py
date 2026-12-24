# -*- coding: utf-8 -*-
"""D 系列（P2 扩展域）测试夹具（共享）。

测试正文禁止 INSERT/UPDATE/DELETE 原始 SQL（conftest raw-SQL 守卫），
所有种子 DML 集中在本模块；测试文件只调用函数并做 SELECT 断言。

覆盖对象: asset_tasks / production_tasks / production_task_outputs /
          task_dependencies / measurement_records / serial_transactions
"""
from __future__ import annotations

import json

from meta.core.feature_flags import set_flag
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, MemDS, ORG_ID, UOM_ID, build_db,
    mark_batch_tracked, seed)
from meta.tests.shared.schema_subset import create_tables
from meta.tests.shared.work_execution_fixtures import seed_non_move_txn_types

TO_LOCATION_ID = 9
STORAGE_LOCATION_ID = 10
LINE_SIDE_CLASS_ID = 9801
STORAGE_CLASS_ID = 9802
EQUIPMENT_ID = 9501
WORK_ORDER_ID = 9601
DEFINITION_ID = 9701
DEF_OPERATION_ID = 9702
OUTPUT_PRIMARY_ID = 9710
OUTPUT_COPRODUCT_ID = 9711
OUTPUT_BYPRODUCT_ID = 9712
WORK_OPERATION_ID = 9720
SERVICE_WORK_ORDER_ID = 9602
SERVICE_OPERATION_1_ID = 9721
SERVICE_OPERATION_2_ID = 9722
REQUIREMENT_PULL_ID = 9730
REQUIREMENT_PUSH_ID = 9731
COMPONENT_ITEM_ID = 901
COPRODUCT_ITEM_ID = 902

ASSET_TASK_ID = 't-asset-0001'
PROD_TASK_ID = 't-prod-0001'
SERVICE_TASK_ID = 't-svc-0001'
COLLECT_TASK_ID = 't-coll-0001'
DEP_PRED_ID = 't-dep-0001'
DEP_SUCC_ID = 't-dep-0002'

TABLES = (
    'tasks', 'task_events', 'task_kind_profiles', 'warehouse_tasks',
    'equipment', 'asset_tasks', 'production_tasks', 'production_task_outputs',
    'task_dependencies', 'work_orders', 'work_order_operations',
    'work_definitions', 'work_definition_operations',
    'work_definition_operation_outputs', 'work_definition_item_requirements',
    'measurement_records', 'serial_numbers', 'serial_transactions',
    'task_exceptions', 'location_classes', 'process_instructions',
    'change_events', 'rule_traces', 'work_order_components',
    'work_definition_sequences', 'service_events', 'sla_milestones',
)

#: (kind, label, category, is_wt, transaction_profile, stock_mode,
#:  allowed_doc_ref_types, allowed_group_types, result_profile, phase)
PROFILES = (
    ('production_operation', '生产工序', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'production_dispatch', 'operation_qty', 'P2'),
    ('service_visit', '上门服务', 'process', 0, 'wo_pair', 'any',
     'work_order_operation', 'service_dispatch', 'service_result', 'P2'),
    ('data_collection', '数据采集', 'collect', 0, 'none', 'any',
     'inspection_line', None, 'measurement', 'P1'),
    ('wms_inspection', '检验', 'verify', 0, 'status_pair', 'any',
     'inspection', 'count_batch', 'measurement', 'P1'),
)


def build_d_series_db(batch_policy='own_each'):
    """建库：作业层基座 + D 系列表 + 作业定义/工序/产出行 + 主数据。"""
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_db()
    create_tables(conn, list(TABLES))
    _ensure_change_event_columns(conn)
    seed(conn)
    mark_batch_tracked(conn, ITEM_ID)
    _add_locations(conn)
    _add_items(conn)
    _add_balances(conn)
    seed_non_move_txn_types(conn)
    _seed_profiles(conn)
    _add_definition(conn, batch_policy)
    _add_work_order(conn)
    conn.commit()
    return conn


def _add_locations(conn):
    conn.execute(
        "INSERT OR IGNORE INTO locations (id, code, name, status, org_id) "
        "VALUES (?, 'LOC9', '库位9', 'active', ?)", [TO_LOCATION_ID, ORG_ID])
    conn.execute('UPDATE locations SET org_id = ? WHERE org_id IS NULL',
                 [ORG_ID])
    # Gap-10：倒冲需要线边库位；旧桩表无 location_class_id 时补列。
    if not _has_column(conn, 'locations', 'location_class_id'):
        conn.execute('ALTER TABLE locations ADD COLUMN location_class_id INTEGER')
    conn.execute(
        'INSERT OR IGNORE INTO location_classes (id, code, name, org_id, '
        "stocking_role, is_staging, status, created_at) "
        "VALUES (?, 'LC-LINE-SIDE', '线边库位', NULL, 'line_side', 1, "
        "'active', datetime('now'))", [LINE_SIDE_CLASS_ID])
    conn.execute(
        'UPDATE locations SET location_class_id = ? WHERE id IN (?, ?)',
        [LINE_SIDE_CLASS_ID, LOCATION_ID, TO_LOCATION_ID])


def add_storage_location(conn, location_id=STORAGE_LOCATION_ID):
    """新增一个 `storage` 分类库位（倒冲负向用例）。"""
    conn.execute(
        "INSERT OR IGNORE INTO locations (id, code, name, status, org_id) "
        "VALUES (?, 'LOC10', '存储库位10', 'active', ?)",
        [location_id, ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO location_classes (id, code, name, org_id, '
        "stocking_role, is_staging, status, created_at) "
        "VALUES (?, 'LC-STORAGE', '存储库位', NULL, 'storage', 0, 'active', "
        "datetime('now'))", [STORAGE_CLASS_ID])
    conn.execute(
        'UPDATE locations SET location_class_id = ? WHERE id = ?',
        [STORAGE_CLASS_ID, location_id])
    conn.commit()
    return location_id


def _has_column(conn, table, column):
    return any(row[1] == column for row in conn.execute(
        'PRAGMA table_info(%s)' % table))


def _ensure_change_event_columns(conn):
    """补 change_events 的 status_reason / idempotency_key。

    两列由迁移新增，yaml→生成的 schema 快照尚未收录；事件广播用例需要。
    """
    for column in ('status_reason', 'idempotency_key'):
        if not _has_column(conn, 'change_events', column):
            conn.execute(
                'ALTER TABLE change_events ADD COLUMN %s TEXT' % column)


def _add_items(conn):
    for item_id, code in ((COMPONENT_ITEM_ID, 'ITEM901'),
                          (COPRODUCT_ITEM_ID, 'ITEM902')):
        conn.execute(
            'INSERT OR IGNORE INTO items (id, code, name, status, base_uom, '
            'batch_tracked) '
            "VALUES (?, ?, ?, 'active', ?, 1)",
            [item_id, code, '物料%s' % item_id, UOM_ID])
        conn.execute(
            'INSERT OR IGNORE INTO batches (id, batch_no, item_id, org_id, '
            "quality_status) VALUES (?, ?, ?, ?, 'unrestricted')",
            [BATCH_ID + item_id, 'B%s' % item_id, item_id, ORG_ID])


def _add_balances(conn):
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand) VALUES (?, ?, ?, ?, 1000)',
        [ORG_ID, LOCATION_ID, ITEM_ID, BATCH_ID])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand) VALUES (?, ?, ?, ?, 1000)',
        [ORG_ID, LOCATION_ID, COMPONENT_ITEM_ID, BATCH_ID + COMPONENT_ITEM_ID])


def _seed_profiles(conn):
    for row in PROFILES:
        (kind, label, category, is_wt, profile, stock_mode, doc_refs,
         groups, result, phase) = row
        if conn.execute(
                'SELECT 1 FROM task_kind_profiles WHERE tenant_id = 1 '
                'AND kind = ?', [kind]).fetchone():
            continue
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'is_warehouse_task_required, transaction_profile, stock_mode, '
            'allowed_doc_ref_types, allowed_group_types, result_profile, '
            'phase, is_enabled, created_at, tenant_id) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, datetime('now'), 1)",
            [kind, label, category, is_wt, profile, stock_mode, doc_refs,
             groups, result, phase])


def _add_definition(conn, batch_policy):
    conn.execute(
        'INSERT INTO work_definitions (id, code, name, definition_kind, '
        'item_id, revision, status, org_id, base_qty, base_uom_id, '
        'batch_policy, created_at) '
        "VALUES (?, 'WD-D', 'D 系列作业定义', 'routing', ?, 'A', 'active', ?, "
        "1, ?, ?, datetime('now'))",
        [DEFINITION_ID, ITEM_ID, ORG_ID, UOM_ID, batch_policy])
    conn.execute(
        'INSERT INTO work_definition_operations (id, definition_id, seq, '
        "operation_name, status, created_at) VALUES (?, ?, 1, '组装', 'active', "
        "datetime('now'))", [DEF_OPERATION_ID, DEFINITION_ID])
    conn.execute(
        'INSERT INTO work_definition_operation_outputs (id, operation_id, '
        'output_type, item_id, qty, qty_uom_id, is_primary, created_at) '
        "VALUES (?, ?, 'product', ?, 1, ?, 1, datetime('now'))",
        [OUTPUT_PRIMARY_ID, DEF_OPERATION_ID, ITEM_ID, UOM_ID])
    conn.execute(
        'INSERT INTO work_definition_operation_outputs (id, operation_id, '
        'output_type, item_id, qty, qty_uom_id, is_primary, created_at) '
        "VALUES (?, ?, 'co_product', ?, 1, ?, 0, datetime('now'))",
        [OUTPUT_COPRODUCT_ID, DEF_OPERATION_ID, COPRODUCT_ITEM_ID, UOM_ID])
    conn.execute(
        'INSERT INTO work_definition_operation_outputs (id, operation_id, '
        'output_type, item_id, qty, qty_uom_id, is_primary, created_at) '
        "VALUES (?, ?, 'by_product', ?, 1, ?, 0, datetime('now'))",
        [OUTPUT_BYPRODUCT_ID, DEF_OPERATION_ID, ITEM_ID, UOM_ID])
    conn.execute(
        'INSERT INTO work_definition_item_requirements (id, definition_id, '
        'operation_seq, item_id, qty_per, uom_id, supply_type, created_at) '
        "VALUES (?, ?, 1, ?, 2, ?, 'pull', datetime('now'))",
        [REQUIREMENT_PULL_ID, DEFINITION_ID, COMPONENT_ITEM_ID, UOM_ID])
    conn.execute(
        'INSERT INTO work_definition_item_requirements (id, definition_id, '
        'operation_seq, item_id, qty_per, uom_id, supply_type, created_at) '
        "VALUES (?, ?, 1, ?, 1, ?, 'push', datetime('now'))",
        [REQUIREMENT_PUSH_ID, DEFINITION_ID, COMPONENT_ITEM_ID, UOM_ID])


def _add_work_order(conn):
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, item_id, "
        "planned_qty) VALUES (?, 'WO-D', 'production', ?, 100)",
        [WORK_ORDER_ID, ITEM_ID])
    conn.execute(
        'INSERT INTO work_order_operations (id, work_order_id, seq, '
        'operation_name, work_definition_id, work_definition_operation_id, '
        "status, created_at) VALUES (?, ?, 1, '组装', ?, ?, 'pending', "
        "datetime('now'))",
        [WORK_OPERATION_ID, WORK_ORDER_ID, DEFINITION_ID, DEF_OPERATION_ID])


# ----------------------------------------------------------------------
# 工艺参数（§9 / SOT-E29）
# ----------------------------------------------------------------------
def add_process_instruction(conn, code='TEMP', data_type='numeric',
                            min_value='20', max_value='30',
                            is_required=0, direction='collect',
                            operation_id=DEF_OPERATION_ID, seq=None):
    """种一条工艺参数（kind=parameter）；返回 id。"""
    if seq is None:
        row = conn.execute(
            'SELECT COALESCE(MAX(seq), 0) FROM process_instructions '
            'WHERE operation_id = ? AND instruction_kind = '
            "'parameter'", [operation_id]).fetchone()
        seq = int(row[0]) + 1
    cursor = conn.execute(
        'INSERT INTO process_instructions (operation_id, seq, '
        'instruction_kind, parameter_code, parameter_name, data_type, '
        'min_value, max_value, direction, is_required, created_at) '
        "VALUES (?, ?, 'parameter', ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
        [operation_id, seq, code, '参数 ' + code, data_type, min_value,
         max_value, direction, is_required])
    conn.commit()
    return cursor.lastrowid


def measurement_row(conn, record_id):
    """按 id 读取一条读数（dict）；不存在返回 None。"""
    cursor = conn.execute('SELECT * FROM measurement_records WHERE id = ?',
                          [record_id])
    row = cursor.fetchone()
    if not row:
        return None
    return dict(zip([d[0] for d in cursor.description], row))


def latest_measurement(conn, source_ref=None):
    """取最新一条读数（可限定 source_ref）。"""
    sql = 'SELECT * FROM measurement_records'
    params = []
    if source_ref:
        sql += ' WHERE source_ref = ?'
        params.append(source_ref)
    sql += ' ORDER BY id DESC LIMIT 1'
    cursor = conn.execute(sql, params)
    row = cursor.fetchone()
    if not row:
        return None
    return dict(zip([d[0] for d in cursor.description], row))


def detach_definition_operation(conn, operation_id=WORK_OPERATION_ID):
    """解除工单工序与工序定义的关联（模拟历史库 work_definition_operation_id 为空）。"""
    conn.execute(
        'UPDATE work_order_operations SET work_definition_operation_id = NULL '
        'WHERE id = ?', [operation_id])
    conn.commit()


def reverse_measurement(conn, record_id, via='flag'):
    """冲销一条读数：via='flag' 置原行 is_reversed=1；via='link' 追加指向行。"""
    if via == 'flag':
        conn.execute(
            'UPDATE measurement_records SET is_reversed = TRUE WHERE id = ?',
            [record_id])
    else:
        conn.execute(
            'INSERT INTO measurement_records (subject_type, subject_id, '
            'measuring_point_id, characteristic_id, process_instruction_id, '
            'spec_min_value, spec_max_value, value_num, value_text, uom_id, '
            'observed_at, source, source_ref, is_reversed, reversal_of_id, '
            'created_at) SELECT subject_type, subject_id, measuring_point_id, '
            'characteristic_id, process_instruction_id, spec_min_value, '
            'spec_max_value, value_num, value_text, uom_id, observed_at, '
            "source, source_ref, FALSE, id, datetime('now') "
            'FROM measurement_records WHERE id = ?', [record_id])
    conn.commit()


# ----------------------------------------------------------------------
# D5 资产
# ----------------------------------------------------------------------
def add_asset_task(conn, task_id=ASSET_TASK_ID, action='move',
                   equipment_id=EQUIPMENT_ID,
                   to_location_id=TO_LOCATION_ID,
                   from_location_id=LOCATION_ID):
    conn.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, "
        "created_at) VALUES (?, '资产移位', 'story', 'ready', 'human', "
        "datetime('now'))", [task_id])
    conn.execute(
        'INSERT INTO equipment (id, equipment_no, name, asset_class, org_id, '
        'location_id, lifecycle_status, source_type) '
        "VALUES (?, 'EQ-D1', '测试设备', 'PRODUCTION', ?, ?, 'IN_SERVICE', "
        "'MANUAL')", [equipment_id, ORG_ID, from_location_id])
    conn.execute(
        'INSERT INTO asset_tasks (task_id, equipment_id, asset_action, '
        'from_location_id, to_location_id, from_custodian, to_custodian, '
        'created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(\'now\'))',
        [task_id, equipment_id, action, from_location_id, to_location_id,
         '张三', '李四'])
    conn.commit()
    return task_id


def equipment_state(conn, equipment_id=EQUIPMENT_ID):
    row = conn.execute(
        'SELECT location_id, lifecycle_status FROM equipment WHERE id = ?',
        [equipment_id]).fetchone()
    if not row:
        return None
    return {'location_id': row[0], 'lifecycle_status': row[1]}


# ----------------------------------------------------------------------
# D3 上门服务 / D4 采集
# ----------------------------------------------------------------------
def add_service_task(conn, task_id=SERVICE_TASK_ID,
                     doc_ref_type='work_order_operation',
                     doc_ref_id=WORK_OPERATION_ID):
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'doc_ref_type, doc_ref_id, origin_key, created_at) '
        "VALUES (?, '上门服务', 'story', 'ready', 'human', 'service_visit', "
        "?, ?, 'svc:1', datetime('now'))",
        [task_id, doc_ref_type, doc_ref_id])
    conn.commit()
    return task_id


def add_service_equipment(conn, equipment_id=EQUIPMENT_ID,
                          work_order_id=WORK_ORDER_ID,
                          operation_id=WORK_OPERATION_ID,
                          location_id=LOCATION_ID, org_id=ORG_ID,
                          planned_duration_minutes=90):
    """P2-2：补服务投影所需的设备/工单位置/计划工时物理事实。"""
    conn.execute(
        'INSERT INTO equipment (id, equipment_no, name, asset_class, org_id, '
        "location_id, lifecycle_status) VALUES (?, 'EQ-SVC', '服务设备', "
        "'PRODUCTION', ?, ?, 'IN_SERVICE')",
        [equipment_id, org_id, location_id])
    conn.execute('UPDATE work_orders SET equipment_id = ? WHERE id = ?',
                 [equipment_id, work_order_id])
    conn.execute(
        'UPDATE work_order_operations SET planned_duration_minutes = ? '
        'WHERE id = ?', [planned_duration_minutes, operation_id])
    conn.commit()


def add_service_work_order(conn, work_order_id=SERVICE_WORK_ORDER_ID,
                           order_type='service', status='In Progress',
                           operation_statuses=('pending', 'completed')):
    """P2-4：建服务族工单 + 两道工序（默认仅剩第一道未完成）。"""
    conn.execute(
        "INSERT INTO work_orders (id, work_order_no, order_type, item_id, "
        "planned_qty, status) VALUES (?, 'WO-SVC', ?, ?, 1, ?)",
        [work_order_id, order_type, ITEM_ID, status])
    for seq, (operation_id, operation_status) in enumerate(zip(
            (SERVICE_OPERATION_1_ID, SERVICE_OPERATION_2_ID),
            operation_statuses), start=1):
        conn.execute(
            'INSERT INTO work_order_operations (id, work_order_id, seq, '
            'operation_name, status, created_at) '
            "VALUES (?, ?, ?, ?, ?, datetime('now'))",
            [operation_id, work_order_id, seq, '服务工序%d' % seq,
             operation_status])
    conn.commit()
    return work_order_id


def add_collection_task(conn, task_id=COLLECT_TASK_ID,
                        doc_ref_type='inspection_line', doc_ref_id=9801):
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'doc_ref_type, doc_ref_id, origin_key, created_at) '
        "VALUES (?, '数据采集', 'story', 'ready', 'human', 'data_collection', "
        "?, ?, 'collect:1', datetime('now'))",
        [task_id, doc_ref_type, doc_ref_id])
    conn.commit()
    return task_id


def add_inspection_task(conn, task_id='t-insp-0001', doc_ref_id=9901):
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'doc_ref_type, doc_ref_id, origin_key, created_at) '
        "VALUES (?, '检验', 'story', 'ready', 'human', 'wms_inspection', "
        "'inspection', ?, 'insp:1', datetime('now'))", [task_id, doc_ref_id])
    conn.commit()
    return task_id


def rule_trace_rows(conn):
    """读规则判定轨迹（P1-1 断言用）。"""
    rows = conn.execute(
        'SELECT trace_id, rule_key, violation_code, object_type, object_id, '
        'decision, inputs_json FROM rule_traces ORDER BY id').fetchall()
    return [{'trace_id': r[0], 'rule_key': r[1], 'violation_code': r[2],
             'object_type': r[3], 'object_id': r[4], 'decision': r[5],
             'inputs_json': r[6]} for r in rows]


def measurement_rows(conn):
    rows = conn.execute(
        'SELECT subject_type, subject_id, source, source_ref, value_num, '
        'value_text FROM measurement_records ORDER BY id').fetchall()
    return [{'subject_type': r[0], 'subject_id': r[1], 'source': r[2],
             'source_ref': r[3], 'value_num': r[4], 'value_text': r[5]}
            for r in rows]


def measurement_count(conn):
    return conn.execute('SELECT COUNT(*) FROM measurement_records').fetchone()[0]


# ----------------------------------------------------------------------
# D1/D2 生产
# ----------------------------------------------------------------------
def add_production_task(conn, task_id=PROD_TASK_ID,
                        operation_id=WORK_OPERATION_ID):
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'origin_key, created_at) '
        "VALUES (?, '生产工序', 'story', 'ready', 'human', 'production_operation', "
        "'prod:1', datetime('now'))", [task_id])
    conn.commit()
    return task_id


def seed_output_row(conn, task_id=PROD_TASK_ID,
                    output_line_id=OUTPUT_PRIMARY_ID):
    """预置一条产出事实行（重复报工判定用，不触发过账）。"""
    conn.execute(
        'INSERT INTO production_task_outputs (task_id, output_line_id, '
        'item_id, uom_id, qty_good, qty_rejected, qty_scrapped, created_at) '
        "VALUES (?, ?, ?, ?, 1, 0, 0, datetime('now'))",
        [task_id, output_line_id, ITEM_ID, UOM_ID])
    conn.commit()


def set_flushing_principle(conn, principle,
                           requirement_id=REQUIREMENT_PULL_ID):
    """设置 pull 需求行的倒冲原则（§11.1）。"""
    conn.execute(
        'UPDATE work_definition_item_requirements SET flushing_principle = ? '
        'WHERE id = ?', [principle, requirement_id])
    conn.commit()


def add_confirmed_move_task(conn, qty, task_id='t-move-0001',
                            item_id=COMPONENT_ITEM_ID,
                            to_location_id=LOCATION_ID,
                            from_location_id=TO_LOCATION_ID,
                            status='done'):
    """种一条已确认移入线边的 warehouse_task（available_at_location 用）。"""
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, '
        "created_at) VALUES (?, '移库任务', 'story', ?, 'human', "
        "datetime('now'))", [task_id, status])
    conn.execute(
        'INSERT INTO warehouse_tasks (task_id, from_location_id, '
        'to_location_id, item_id, uom_id, qty, base_qty, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))",
        [task_id, from_location_id, to_location_id, item_id, UOM_ID, qty, qty])
    conn.commit()
    return task_id



def track_serials(conn, item_id=ITEM_ID):
    """给 items 补 serial_tracked 并置 1（G3 序列号测试）。"""
    columns = [row[1] for row in conn.execute('PRAGMA table_info(items)')]
    if 'serial_tracked' not in columns:
        conn.execute('ALTER TABLE items ADD COLUMN serial_tracked INTEGER '
                     'DEFAULT 0')
    conn.execute('UPDATE items SET serial_tracked = 1 WHERE id = ?', [item_id])
    conn.commit()


def production_header(conn, task_id=PROD_TASK_ID):
    row = conn.execute(
        'SELECT batch_policy, qty_good, qty_rejected, qty_scrapped, '
        'scrap_reason_code, disposition, operation_id, source_task_id '
        'FROM production_tasks WHERE task_id = ?', [task_id]).fetchone()
    if not row:
        return None
    return {'batch_policy': row[0], 'qty_good': row[1], 'qty_rejected': row[2],
            'qty_scrapped': row[3], 'scrap_reason_code': row[4],
            'disposition': row[5], 'operation_id': row[6],
            'source_task_id': row[7]}


def output_rows(conn, task_id=PROD_TASK_ID):
    rows = conn.execute(
        'SELECT output_line_id, qty_good, qty_rejected, qty_scrapped, batch_id '
        'FROM production_task_outputs WHERE task_id = ? ORDER BY id',
        [task_id]).fetchall()
    return [{'output_line_id': r[0], 'qty_good': r[1],
             'qty_rejected': r[2], 'qty_scrapped': r[3], 'batch_id': r[4]}
            for r in rows]


def operation_qty_confirmed(conn, operation_id=WORK_OPERATION_ID):
    row = conn.execute(
        'SELECT qty_confirmed FROM work_order_operations WHERE id = ?',
        [operation_id]).fetchone()
    return row[0] if row else None


def txn_rows(conn):
    rows = conn.execute(
        'SELECT tx.id, ty.code, tx.direction, tx.qty, tx.source_doc_type, '
        'tx.source_doc_id, tx.source_line_id, tx.batch_id '
        'FROM inventory_transactions tx JOIN inventory_transaction_types ty '
        'ON ty.id = tx.transaction_type_id ORDER BY tx.id').fetchall()
    return [{'id': r[0], 'code': r[1], 'direction': r[2], 'qty': r[3],
             'source_doc_type': r[4], 'source_doc_id': r[5],
             'source_line_id': r[6], 'batch_id': r[7]} for r in rows]


def txn_count(conn):
    return conn.execute('SELECT COUNT(*) FROM inventory_transactions').fetchone()[0]


def balance_rows(conn, item_id=ITEM_ID, location_id=LOCATION_ID):
    """按 stock_status 读余额投影（AC-07：状态转移后按状态维度记账）。"""
    rows = conn.execute(
        'SELECT stock_status, qty_on_hand, qty_reserved, batch_id '
        'FROM inventory_balances WHERE item_id = ? AND location_id = ? '
        'ORDER BY stock_status', [item_id, location_id]).fetchall()
    return [{'stock_status': r[0], 'qty_on_hand': r[1],
             'qty_reserved': r[2], 'batch_id': r[3]} for r in rows]


def serial_txn_rows(conn):
    rows = conn.execute(
        'SELECT txn_type, inventory_transaction_id, doc_type, doc_id, line_id '
        'FROM serial_transactions ORDER BY id').fetchall()
    return [{'txn_type': r[0], 'inventory_transaction_id': r[1],
             'doc_type': r[2], 'doc_id': r[3], 'line_id': r[4]}
            for r in rows]


def batch_policy_of_definition(conn, definition_id=DEFINITION_ID):
    row = conn.execute(
        'SELECT batch_policy FROM work_definitions WHERE id = ?',
        [definition_id]).fetchone()
    return row[0] if row else None


# ----------------------------------------------------------------------
# D6 依赖
# ----------------------------------------------------------------------
def add_dependency_tasks(conn, predecessor_id=DEP_PRED_ID,
                         successor_id=DEP_SUCC_ID, predecessor_status='ready'):
    for task_id, status in ((predecessor_id, predecessor_status),
                            (successor_id, 'pending')):
        conn.execute(
            'INSERT INTO tasks (id, title, type, status, executor_type, '
            "created_at) VALUES (?, '依赖任务', 'story', ?, 'human', "
            "datetime('now'))", [task_id, status])
    conn.commit()
    return predecessor_id, successor_id


def task_deps(conn, task_id=DEP_SUCC_ID):
    row = conn.execute('SELECT deps FROM tasks WHERE id = ?', [task_id]).fetchone()
    if not row or not row[0]:
        return []
    return json.loads(row[0])


def task_status(conn, task_id):
    row = conn.execute('SELECT status FROM tasks WHERE id = ?',
                       [task_id]).fetchone()
    return row[0] if row else None


def set_task_status(conn, task_id, status):
    conn.execute('UPDATE tasks SET status = ? WHERE id = ?', [status, task_id])
    conn.commit()


def open_task_exception(conn, task_id, seq=1):
    conn.execute(
        'INSERT INTO task_exceptions (task_id, seq, exception_type, status, '
        "created_at) VALUES (?, ?, 'qty_mismatch', 'open', datetime('now'))",
        [task_id, seq])
    conn.commit()


def new_ds(conn):
    return MemDS(conn)


# ----------------------------------------------------------------------
# P1-2 / P1-3 / P1-4 规则门禁
# ----------------------------------------------------------------------
SEQ_OPERATION_ID = 9721
DEF_OPERATION_TWO_ID = 9703
DEF_SEQUENCE_ID = 9801
REWORK_SOURCE_TASK_ID = 't-prod-9001'


def seed_parameter(conn, code, value, value_type='string'):
    """按参数码播种全局控制参数（无维度覆盖行），value 走 def.default_value。"""
    conn.execute(
        'DELETE FROM control_parameter_values WHERE control_parameter_id IN '
        '(SELECT id FROM control_parameter_defs WHERE code = ?)', [code])
    conn.execute('DELETE FROM control_parameter_defs WHERE code = ?', [code])
    conn.execute(
        'INSERT INTO control_parameter_defs (code, name, domain, value_type, '
        'default_value, status, created_at) '
        "VALUES (?, ?, 'tolerance', ?, ?, 'active', datetime('now'))",
        [code, code, value_type, str(value)])
    conn.commit()


def set_work_operation(conn, status='pending', count_point=1,
                       is_outside_processing=0,
                       operation_id=WORK_OPERATION_ID):
    """改工作单工序状态 / 盘点点 / 外协标记（P1-3 前序定义）。"""
    conn.execute(
        'UPDATE work_order_operations SET status = ?, count_point = ?, '
        'is_outside_processing = ? WHERE id = ?',
        [status, count_point, is_outside_processing, operation_id])
    conn.commit()


def add_sequence_operation(conn, operation_id=SEQ_OPERATION_ID,
                           definition_operation_id=DEF_OPERATION_TWO_ID,
                           seq=2, status='pending', count_point=1,
                           is_outside_processing=0):
    """追加第 2 道工序（含定义工序），供 P1-3 前后顺序守卫使用。"""
    conn.execute(
        'INSERT INTO work_definition_operations (id, definition_id, seq, '
        "operation_name, status, created_at) VALUES (?, ?, ?, '后道', 'active', "
        "datetime('now'))", [definition_operation_id, DEFINITION_ID, seq])
    conn.execute(
        'INSERT INTO work_order_operations (id, work_order_id, seq, '
        'operation_name, work_definition_id, work_definition_operation_id, '
        'count_point, is_outside_processing, status, created_at) '
        "VALUES (?, ?, ?, '后道', ?, ?, ?, ?, ?, datetime('now'))",
        [operation_id, WORK_ORDER_ID, seq, DEFINITION_ID,
         definition_operation_id, count_point, is_outside_processing, status])
    conn.commit()
    return operation_id


def link_sequence(conn, definition_operation_ids, sequence_id=DEF_SEQUENCE_ID,
                  seq_type='parallel'):
    """给若干定义工序挂同一条序列（seq_type=parallel 用于并行豁免）。"""
    conn.execute(
        'INSERT INTO work_definition_sequences (id, definition_id, seq_no, '
        "seq_type, description, priority, created_at) VALUES (?, ?, 1, ?, "
        "'并行序列', 1, datetime('now'))",
        [sequence_id, DEFINITION_ID, seq_type])
    for operation_id in definition_operation_ids:
        conn.execute(
            'UPDATE work_definition_operations SET sequence_id = ? WHERE id = ?',
            [sequence_id, operation_id])
    conn.commit()


def add_component_row(conn, item_id=COMPONENT_ITEM_ID, qty_required=2.0,
                      qty_consumed=0.0):
    """种一条工单组件需求行（P1-4 倒冲超耗容差口径）。"""
    conn.execute(
        'INSERT INTO work_order_components (work_order_id, component_item_id, '
        'qty_required, qty_consumed, created_at) '
        "VALUES (?, ?, ?, ?, datetime('now'))",
        [WORK_ORDER_ID, item_id, qty_required, qty_consumed])
    conn.commit()


def clear_definition_base_qty(conn, definition_id=DEFINITION_ID):
    """置工艺基准量为 0，模拟「应产出基准量不可计算」场景（P1-2 跳过容差）。"""
    conn.execute(
        'UPDATE work_definitions SET base_qty = 0 WHERE id = ?',
        [definition_id])
    conn.commit()


def add_rework_source_task(conn, task_id=REWORK_SOURCE_TASK_ID,
                           operation_id=WORK_OPERATION_ID, qty_rejected=1):
    """种一条带拒收量的原任务，作为返工任务来源（P1-3 返工豁免）。"""
    add_production_task(conn, task_id=task_id, operation_id=operation_id)
    conn.execute(
        'INSERT INTO production_tasks (task_id, operation_id, batch_policy, '
        'qty_good, qty_rejected, qty_scrapped, disposition, created_at) '
        "VALUES (?, ?, 'own_each', 0, ?, 0, 'rework', datetime('now'))",
        [task_id, operation_id, qty_rejected])
    conn.commit()
    return task_id
