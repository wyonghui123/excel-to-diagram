# -*- coding: utf-8 -*-
"""作业执行服务测试夹具（共享）。

测试正文禁止出现 INSERT/UPDATE/DELETE 原始 SQL（conftest raw-SQL 守卫会
整文件 skip）；因此把种子 DML 集中在本模块，测试文件只调用函数。

覆盖对象: tasks / warehouse_tasks / task_exceptions / task_kind_profiles
"""
from __future__ import annotations

import json

from meta.core.feature_flags import set_flag
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, ORG_ID, UOM_ID, build_db, seed)
from meta.tests.shared.schema_subset import create_tables

TO_LOCATION_ID = 9
RESERVATION_ID = 7001
TASK_ID = 't-wms-0001'
TABLES = ('tasks', 'warehouse_tasks', 'task_exceptions', 'task_kind_profiles')


def build_work_execution_db(planned=10.0, with_reservation=False):
    """建库 + 表 + 主数据 + 一条 wms_pick 任务。"""
    # 作业层默认关闭（M6）；测试夹具显式启用，门禁另有专项测试。
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_db()
    create_tables(conn, list(TABLES))
    seed(conn)
    conn.execute(
        "INSERT OR IGNORE INTO locations (id, code, name, status, org_id) "
        "VALUES (?, 'LOC9', '库位9', 'active', ?)", [TO_LOCATION_ID, ORG_ID])
    conn.execute('UPDATE locations SET org_id = ? WHERE org_id IS NULL',
                 [ORG_ID])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand) VALUES (?, ?, ?, ?, 1000)',
        [ORG_ID, LOCATION_ID, ITEM_ID, BATCH_ID])
    conn.execute(
        'INSERT INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, created_at, tenant_id) '
        "VALUES ('wms_pick', '拣货', 'move', 1, 'move_pair', 'any', 'none', "
        "'P1', 1, datetime('now'), 1)")
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'origin_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(?))',
        [TASK_ID, '拣货任务', 'story', 'ready', 'human', 'wms_pick',
         'pick:SO-1:1', 'now'])
    conn.execute(
        'INSERT INTO warehouse_tasks (task_id, from_location_id, '
        'to_location_id, item_id, uom_id, qty, base_qty, batch_id, '
        'stock_status, reservation_id, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unrestricted', ?, datetime('now'))",
        [TASK_ID, LOCATION_ID, TO_LOCATION_ID, ITEM_ID, UOM_ID, planned,
         planned, BATCH_ID, RESERVATION_ID if with_reservation else None])
    if with_reservation:
        conn.execute(
            'INSERT INTO inventory_reservations (id, reservation_no, org_id, '
            'item_id, uom_id, demand_object_type, demand_object_id, '
            'demand_line_id, qty_reserved, status, reservation_key, created_at) '
            "VALUES (?, 'RSV-1', ?, ?, ?, 'sales_order_line', 1, 1, ?, 'open', "
            "'so:1:1', datetime('now'))",
            [RESERVATION_ID, ORG_ID, ITEM_ID, UOM_ID, planned])
    conn.commit()
    conn.execute(
        "INSERT OR IGNORE INTO inventory_transaction_types (code, name, "
        "category, direction, affects_on_hand, status, sort_order, created_at) "
        "VALUES ('MOVE_OUT', '移库出', 'transfer', 'out', 1, 'active', 920, "
        "datetime('now'))")
    conn.execute(
        "INSERT OR IGNORE INTO inventory_transaction_types (code, name, "
        "category, direction, affects_on_hand, status, sort_order, created_at) "
        "VALUES ('MOVE_IN', '移库入', 'transfer', 'in', 1, 'active', 921, "
        "datetime('now'))")
    conn.commit()
    return conn


OPERATION_ID = 9001
NEW_KIND_TASK_ID = 't-wms-new-kind'


def add_operation_projection(conn, operation_id=OPERATION_ID):
    """建工序表并让任务通过 line_refs 指向该工序（XD-6 投影测试用）。"""
    create_tables(conn, ['work_order_operations'])
    conn.execute(
        'INSERT INTO work_order_operations (id, work_order_id, seq, '
        "operation_name, status) VALUES (?, 1, 1, '投影测试工序', 'pending')",
        [operation_id])
    conn.execute('UPDATE tasks SET line_refs = ? WHERE id = ?',
                 [json.dumps([operation_id]), TASK_ID])
    conn.commit()
    return operation_id


def operation_status(conn, operation_id=OPERATION_ID):
    row = conn.execute('SELECT status FROM work_order_operations WHERE id = ?',
                       [operation_id]).fetchone()
    return row[0] if row else None


def add_kind_task(conn, kind='wms_stage', quantity=5.0):
    """插入一行 profile + 任务，验证行为由 profile 驱动（SOT-E14）。

    kind 必须已在 `task_kind` 枚举内（枚举注册是独立迁移）；服务层无需为
    新 kind 增加任何分支。
    """
    conn.execute(
        'INSERT INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, created_at, tenant_id) '
        "VALUES (?, '新作业类型', 'move', 1, 'move_pair', 'any', 'none', "
        "'P1', 1, datetime('now'), 1)", [kind])
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'origin_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(?))',
        [NEW_KIND_TASK_ID, '新类型任务', 'story', 'ready', 'human', kind,
         'newkind:1', 'now'])
    conn.execute(
        'INSERT INTO warehouse_tasks (task_id, from_location_id, '
        'to_location_id, item_id, uom_id, qty, base_qty, batch_id, '
        'stock_status, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unrestricted', datetime('now'))",
        [NEW_KIND_TASK_ID, LOCATION_ID, TO_LOCATION_ID, ITEM_ID, UOM_ID,
         quantity, quantity, BATCH_ID])
    conn.commit()
    return NEW_KIND_TASK_ID


GROUP_ID = 8001
WAVE_ID = 8101
WAVE_LINE_ID = 8201
OPEN_EXCEPTION_ID = 8301
NON_MOVE_TASK_ID = 't-wms-count-0001'


def add_progress_views(conn):
    """按 v372 迁移原文建两个读时视图（AC-08 测试用）。"""
    from meta.migrations.v372__work_execution_progress_views import (
        GROUP_DDL, WAVE_DDL)
    conn.execute(GROUP_DDL)
    conn.execute(WAVE_DDL)
    conn.commit()


def add_group_wave_links(conn, qty_requested=10.0):
    """建一个派工包 + 一个波次行，并把任务/WT 挂上去。"""
    create_tables(conn, ['task_groups', 'waves', 'wave_lines'])
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(inventory_reservations)')]
    if 'wave_line_id' not in columns:
        # build_db 手搓的预留表早于 A5，补投影列（仅测试库）
        conn.execute('ALTER TABLE inventory_reservations '
                     'ADD COLUMN wave_line_id INTEGER')
    conn.execute(
        'INSERT INTO task_groups (id, group_no, group_type, status, org_id, '
        "created_at) VALUES (?, 'G-PROG', 'pick_batch', 'released', ?, "
        "datetime('now'))", [GROUP_ID, ORG_ID])
    conn.execute(
        'INSERT INTO waves (id, wave_no, status, org_id, created_at) '
        "VALUES (?, 'W-PROG', 'released', ?, datetime('now'))",
        [WAVE_ID, ORG_ID])
    conn.execute(
        'INSERT INTO wave_lines (id, wave_id, line_no, demand_object_type, '
        'demand_object_id, demand_line_id, item_id, qty_requested, created_at) '
        "VALUES (?, ?, 1, 'delivery_line', 1, 1, ?, ?, datetime('now'))",
        [WAVE_LINE_ID, WAVE_ID, ITEM_ID, qty_requested])
    conn.execute('UPDATE tasks SET group_id = ? WHERE id = ?',
                 [GROUP_ID, TASK_ID])
    conn.execute('UPDATE warehouse_tasks SET wave_line_id = ? WHERE task_id = ?',
                 [WAVE_LINE_ID, TASK_ID])
    conn.commit()


def add_open_exception(conn, status='open'):
    """插入一条异常（EX-12 关闭阻塞测试用）。"""
    conn.execute(
        'INSERT INTO task_exceptions (id, task_id, seq, exception_type, '
        "status, created_at) VALUES (?, ?, 90, 'short_pick', ?, "
        "datetime('now'))", [OPEN_EXCEPTION_ID, TASK_ID, status])
    conn.commit()


def add_non_move_task_with_wt(conn):
    """非移动类（wms_count）误建 warehouse_task（EX-13 负向）。"""
    conn.execute(
        'INSERT INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, created_at, tenant_id) '
        "VALUES ('wms_count', '盘点', 'verify', 0, 'none', 'any', 'none', "
        "'P1', 1, datetime('now'), 1)")
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'origin_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(?))',
        [NON_MOVE_TASK_ID, '盘点任务', 'story', 'ready', 'human', 'wms_count',
         'count:1', 'now'])
    conn.execute(
        'INSERT INTO warehouse_tasks (task_id, from_location_id, '
        'to_location_id, item_id, uom_id, qty, base_qty, batch_id, '
        'stock_status, created_at) '
        "VALUES (?, ?, ?, ?, ?, 5.0, 5.0, ?, 'unrestricted', datetime('now'))",
        [NON_MOVE_TASK_ID, LOCATION_ID, TO_LOCATION_ID, ITEM_ID, UOM_ID,
         BATCH_ID])
    conn.commit()
    return NON_MOVE_TASK_ID


def unknown_kind_rejected(conn):
    """EX-01 负向：枚举外的 task_kind 被 DB CHECK 拒绝。"""
    try:
        conn.execute(
            'INSERT INTO tasks (id, title, type, status, executor_type, '
            "task_kind, created_at) VALUES ('t-bad-kind', 'x', 'story', "
            "'ready', 'human', 'not_a_kind', datetime('now'))")
        conn.commit()
        return False
    except Exception:  # noqa: BLE001 - IntegrityError
        conn.rollback()
        return True
