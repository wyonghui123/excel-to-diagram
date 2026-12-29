# -*- coding: utf-8 -*-
"""作业执行服务测试夹具（共享）。

测试正文禁止出现 INSERT/UPDATE/DELETE 原始 SQL（conftest raw-SQL 守卫会
整文件 skip）；因此把种子 DML 集中在本模块，测试文件只调用函数。

覆盖对象: tasks / warehouse_tasks / task_exceptions / task_kind_profiles
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

from meta.core.feature_flags import set_flag
from meta.tests.inventory_test_doubles import (
    BATCH_ID, ITEM_ID, LOCATION_ID, MemDS, ORG_ID, OTHER_ORG_ID, UOM_ID,
    build_db, mark_batch_tracked, seed)
from meta.tests.shared.schema_subset import create_tables

TO_LOCATION_ID = 9
RESERVATION_ID = 7001
TASK_ID = 't-wms-0001'
TABLES = ('tasks', 'warehouse_tasks', 'task_exceptions', 'task_kind_profiles')
EVIDENCE_TABLES = ('attachments', 'attachment_links')
_EVIDENCE_SEQ = {'value': 9000}


def add_task_evidence(conn, task_id, kind='photo', mime_type='image/jpeg',
                      sha256=None, target_id=None, attachment_id=None):
    """给任务挂一条证据附件（attachments + active link），返回附件 id。

    [P2-6] 证据附件必须 target_type='task' 且 target_id 等于任务 id。
    """
    create_tables(conn, EVIDENCE_TABLES)
    _EVIDENCE_SEQ['value'] += 1
    aid = attachment_id or _EVIDENCE_SEQ['value']
    digest = sha256 or ('sha-%s-%s' % (kind, aid))
    conn.execute(
        'INSERT INTO attachments (id, original_file_name, mime_type, '
        'size_bytes, sha256, storage_backend, storage_key, category, status, '
        'uploaded_by, uploaded_at, created_at) '
        "VALUES (?, ?, ?, 1024, ?, 'fs', ?, 'other', 'active', 'tester', "
        "datetime('now'), datetime('now'))",
        [aid, '%s-%s.jpg' % (kind, aid), mime_type, digest,
         'evidence/%s.jpg' % aid])
    conn.execute(
        'INSERT INTO attachment_links (attachment_id, target_type, target_id, '
        'link_role, status, created_at) '
        "VALUES (?, 'task', ?, 'supporting', 'active', datetime('now'))",
        [aid, task_id if target_id is None else target_id])
    conn.commit()
    return aid


def add_task_evidence_item(conn, task_id, kind='photo', **kwargs):
    """返回可直接放入 confirm payload 的 evidence 项。"""
    return {'attachment_id': add_task_evidence(conn, task_id, kind, **kwargs),
            'kind': kind}


def build_work_execution_db(planned=10.0, with_reservation=False):
    """建库 + 表 + 主数据 + 一条 wms_pick 任务。"""
    # 作业层默认关闭（M6）；测试夹具显式启用，门禁另有专项测试。
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_db()
    create_tables(conn, list(TABLES))
    seed(conn)
    mark_batch_tracked(conn, ITEM_ID)
    conn.execute(
        "INSERT OR IGNORE INTO locations (id, code, name, status, org_id) "
        "VALUES (?, 'LOC9', '库位9', 'active', ?)", [TO_LOCATION_ID, ORG_ID])
    conn.execute('UPDATE locations SET org_id = ? WHERE org_id IS NULL',
                 [ORG_ID])
    # stock_status / 段维度必须显式给值：on_hand 按 stock_status 与段列等值过滤
    # （默认 owned + 0 哨兵），NULL 会命中 0 库存 → 出账被
    # 负库存守卫（INV_NEGATIVE_STOCK）拒绝。
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand, stock_status, stock_segment_type, '
        'project_id, project_task_id, sales_order_line_id, owner_party_id, '
        "custodian_party_id) VALUES (?, ?, ?, ?, 1000, 'unrestricted', "
        "'owned', 0, 0, 0, 0, 0)",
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
ORG_FEATURE_PARAM_ID = 9101
ORG_FEATURE_PARAM = 'wms_work_execution_enabled'


def add_org_feature_parameter(conn, enabled_org_ids=(), default_value='false'):
    """注册 M6「按仓启用」参数：默认 false，`enabled_org_ids` 内的仓置 true。"""
    conn.execute(
        'INSERT INTO control_parameter_defs (id, code, name, domain, '
        "value_type, default_value, status, created_at) "
        "VALUES (?, ?, '作业层按仓启用', 'platform', 'bool', ?, 'active', "
        "datetime('now'))",
        [ORG_FEATURE_PARAM_ID, ORG_FEATURE_PARAM, default_value])
    _replace_org_feature_rows(conn, enabled_org_ids)
    conn.commit()


def set_org_feature_orgs(conn, enabled_org_ids=()):
    """重置已启用的仓（参数定义须已由 add_org_feature_parameter 注册）。"""
    _replace_org_feature_rows(conn, enabled_org_ids)
    conn.commit()


def _replace_org_feature_rows(conn, enabled_org_ids):
    conn.execute(
        'DELETE FROM control_parameter_values WHERE control_parameter_id = ?',
        [ORG_FEATURE_PARAM_ID])
    for org_id in enabled_org_ids:
        conn.execute(
            'INSERT INTO control_parameter_values (control_parameter_id, org_id, '
            "specificity_rank, value, status) "
            "VALUES (?, ?, 10, 'true', 'active')",
            [ORG_FEATURE_PARAM_ID, org_id])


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
HU_ID = 9001


def add_hu_with_contents(conn, contents, hu_id=HU_ID, task_id=TASK_ID):
    """给任务挂一个 HU 并写入内容行 + 对应余额。

    contents: [(item_id, batch_id, qty, uom_id)]，模拟 AC-05 的多物料多批次。
    """
    create_tables(conn, ['handling_units', 'handling_unit_items',
                         'hu_transactions'])
    conn.execute(
        'INSERT INTO handling_units (id, hu_no, hu_type, org_id, location_id, '
        "status, created_at) VALUES (?, 'HU-TEST', 'pallet', ?, ?, 'open', "
        "datetime('now'))", [hu_id, ORG_ID, LOCATION_ID])
    for item_id, batch_id, qty, uom_id in contents:
        conn.execute(
            'INSERT OR IGNORE INTO items (id, code, name, status, base_uom, '
            'batch_tracked) '
            "VALUES (?, ?, ?, 'active', ?, 1)",
            [item_id, 'ITEM%s' % item_id, '物料%s' % item_id, uom_id])
        conn.execute(
            'INSERT OR IGNORE INTO batches (id, batch_no, item_id, org_id, '
            "quality_status) VALUES (?, ?, ?, ?, 'unrestricted')",
            [batch_id, 'B%s' % batch_id, item_id, ORG_ID])
        conn.execute(
            'INSERT INTO handling_unit_items (hu_id, content_type, item_id, '
            'batch_id, qty, uom_id, created_at) '
            "VALUES (?, 'material', ?, ?, ?, ?, datetime('now'))",
            [hu_id, item_id, batch_id, qty, uom_id])
        conn.execute(
            'INSERT OR IGNORE INTO inventory_balances (org_id, location_id, '
            'item_id, batch_id, qty_on_hand) VALUES (?, ?, ?, ?, 1000)',
            [ORG_ID, LOCATION_ID, item_id, batch_id])
    conn.execute('UPDATE warehouse_tasks SET hu_id = ? WHERE task_id = ?',
                 [hu_id, task_id])
    conn.commit()


def set_balance_reserved(conn, qty, location_id=LOCATION_ID, item_id=ITEM_ID,
                         batch_id=BATCH_ID):
    """把余额占用列预置成分配时点的值，用于验证投影重算（SOT-E24）。"""
    conn.execute(
        'UPDATE inventory_balances SET qty_reserved = ? WHERE org_id = ? '
        'AND location_id = ? AND item_id = ? AND batch_id = ?',
        [qty, ORG_ID, location_id, item_id, batch_id])
    conn.commit()


def add_progress_views(conn):
    """按 v372 迁移原文建两个读时视图（AC-08 测试用）。"""
    from meta.migrations.v372__work_execution_progress_views import (
        GROUP_DDL, WAVE_DDL)
    # WAVE_DDL 依赖 waves / wave_lines 及预留表 wave_line_id 列（PG 建视图时校验）
    create_tables(conn, ['task_groups', 'waves', 'wave_lines'])
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(inventory_reservations)')]
    if 'wave_line_id' not in columns:
        conn.execute('ALTER TABLE inventory_reservations '
                     'ADD COLUMN wave_line_id INTEGER')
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


def set_task_policy(conn, task_id=TASK_ID, assign_policy='claim',
                    candidates=None, status=None):
    """设置派工策略 / 候选池（task-board scope=pool 口径测试用）。"""
    payload = json.dumps(candidates, ensure_ascii=False) if candidates else None
    conn.execute(
        'UPDATE tasks SET assign_policy = ?, executor_candidates = ?, '
        'status = COALESCE(?, status) WHERE id = ?',
        [assign_policy, payload, status, task_id])
    conn.commit()
    return task_id


def add_manual_review_exception(conn, task_id=TASK_ID, exception_id=8311):
    """插入一条待审核异常行（RF 异常 Tab 口径测试用，v387 起为 pending_review）。"""
    conn.execute(
        'INSERT INTO task_exceptions (id, task_id, seq, exception_type, '
        'status, resolution, created_at) VALUES (?, ?, 91, \'damage\', '
        "'pending_review', 'manual_review', datetime('now'))",
        [exception_id, task_id])
    conn.commit()
    return exception_id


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


# ----------------------------------------------------------------------
# B1 波次分配夹具
# ----------------------------------------------------------------------
PICK_CLASS_ID = 61
STAGING_CLASS_ID = 62
NON_PICK_CLASS_ID = 63
STAGING_LOCATION_ID = 9
SECOND_PICK_LOCATION_ID = 10
NON_PICK_LOCATION_ID = 11
BATCH_EARLY_ID = 12
BATCH_NON_PICK_ID = 13


def _add_wave_columns(conn):
    """补 B1 依赖但旧夹具缺失的列（locations 分类 / 预留波次行）。"""
    location_columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(locations)')]
    if 'location_class_id' not in location_columns:
        conn.execute('ALTER TABLE locations ADD COLUMN location_class_id INTEGER')
    if 'pick_sequence' not in location_columns:
        conn.execute('ALTER TABLE locations ADD COLUMN pick_sequence INTEGER')
    reservation_columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(inventory_reservations)')]
    if 'wave_line_id' not in reservation_columns:
        conn.execute('ALTER TABLE inventory_reservations '
                     'ADD COLUMN wave_line_id INTEGER')


def _seed_location_classes(conn):
    conn.execute(
        'INSERT INTO location_classes (id, code, name, is_pickable, '
        "is_staging, pick_sequence, status, created_at) VALUES "
        "(?, 'PICK', '拣货区', TRUE, FALSE, 10, 'active', datetime('now'))",
        [PICK_CLASS_ID])
    conn.execute(
        'INSERT INTO location_classes (id, code, name, is_pickable, '
        "is_staging, pick_sequence, status, created_at) VALUES "
        "(?, 'STAGE', '暂存区', FALSE, TRUE, 99, 'active', datetime('now'))",
        [STAGING_CLASS_ID])
    conn.execute(
        'INSERT INTO location_classes (id, code, name, is_pickable, '
        "is_staging, pick_sequence, status, created_at) VALUES "
        "(?, 'NOPICK', '不可拣区', FALSE, FALSE, 88, 'active', datetime('now'))",
        [NON_PICK_CLASS_ID])


def build_wave_allocation_db(requested=12.0, status='released'):
    """建库：波次 + 需求行 + 可拣/暂存/不可拣库位 + FEFO 批次库存。

    库存布局（物料 ITEM_ID / 组织 ORG_ID）：
      · 库位10（拣货区）批次12 有效期 today+10，5 件（最早到期）
      · 库位7 （拣货区）批次11 有效期 today+30，20 件
      · 库位11（不可拣）批次13 有效期 today+400，100 件（应被排除）
      · 库位9 （暂存区）无库存，作默认拣货目标位
    有效期一律相对当天：过期批默认不可选（spec M5=Y），写死日期会随
    运行时间推移整体过期，导致候选为空。
    """
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_db()
    create_tables(conn, list(TABLES) + [
        'waves', 'wave_lines', 'location_classes'])
    seed(conn)
    _add_wave_columns(conn)
    _seed_location_classes(conn)
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id) '
        "VALUES (?, 'STAGE', '暂存位', 'active', ?)",
        [STAGING_LOCATION_ID, ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id) '
        "VALUES (?, 'LOC10', '库位10', 'active', ?)",
        [SECOND_PICK_LOCATION_ID, ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id) '
        "VALUES (?, 'LOC11', '库位11', 'active', ?)",
        [NON_PICK_LOCATION_ID, ORG_ID])
    conn.execute(
        'UPDATE locations SET location_class_id = ?, pick_sequence = 30 '
        'WHERE id = ?', [PICK_CLASS_ID, LOCATION_ID])
    conn.execute(
        'UPDATE locations SET location_class_id = ?, pick_sequence = 10 '
        'WHERE id = ?', [PICK_CLASS_ID, SECOND_PICK_LOCATION_ID])
    conn.execute(
        'UPDATE locations SET location_class_id = ? WHERE id = ?',
        [STAGING_CLASS_ID, STAGING_LOCATION_ID])
    conn.execute(
        'UPDATE locations SET location_class_id = ? WHERE id = ?',
        [NON_PICK_CLASS_ID, NON_PICK_LOCATION_ID])

    conn.execute(
        'INSERT OR IGNORE INTO batches (id, batch_no, item_id, org_id, '
        "quality_status, expiry_date) VALUES (?, 'B012', ?, ?, "
        "'unrestricted', NULL)", [BATCH_EARLY_ID, ITEM_ID, ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO batches (id, batch_no, item_id, org_id, '
        "quality_status, expiry_date) VALUES (?, 'B013', ?, ?, "
        "'unrestricted', NULL)", [BATCH_NON_PICK_ID, ITEM_ID, ORG_ID])
    set_batch_expiry_days(conn, BATCH_ID, 30)
    set_batch_expiry_days(conn, BATCH_EARLY_ID, 10)
    set_batch_expiry_days(conn, BATCH_NON_PICK_ID, 400)

    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand, qty_reserved, first_received_date) '
        "VALUES (?, ?, ?, ?, 20, 0, '2026-02-01')",
        [ORG_ID, LOCATION_ID, ITEM_ID, BATCH_ID])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand, qty_reserved, first_received_date) '
        "VALUES (?, ?, ?, ?, 5, 0, '2026-03-01')",
        [ORG_ID, SECOND_PICK_LOCATION_ID, ITEM_ID, BATCH_EARLY_ID])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand, qty_reserved, first_received_date) '
        "VALUES (?, ?, ?, ?, 100, 0, '2026-04-01')",
        [ORG_ID, NON_PICK_LOCATION_ID, ITEM_ID, BATCH_NON_PICK_ID])

    conn.execute(
        'INSERT INTO waves (id, wave_no, status, org_id, created_at) '
        "VALUES (?, 'W-ALLOC', ?, ?, datetime('now'))",
        [WAVE_ID, status, ORG_ID])
    conn.execute(
        'INSERT INTO wave_lines (id, wave_id, line_no, demand_object_type, '
        'demand_object_id, demand_line_id, item_id, qty_requested, created_at) '
        "VALUES (?, ?, 1, 'delivery_line', 1, 1, ?, ?, datetime('now'))",
        [WAVE_LINE_ID, WAVE_ID, ITEM_ID, requested])
    conn.commit()
    return conn


def add_wave_line(conn, line_id, qty, line_no=2, item_id=ITEM_ID):
    """追加一条波次需求行（多行共享库存时不重复占用）。"""
    conn.execute(
        'INSERT INTO wave_lines (id, wave_id, line_no, demand_object_type, '
        'demand_object_id, demand_line_id, item_id, qty_requested, created_at) '
        "VALUES (?, ?, ?, 'delivery_line', 1, 1, ?, ?, datetime('now'))",
        [line_id, WAVE_ID, line_no, item_id, qty])
    conn.commit()
    return line_id


def set_wave_allocation_mode(conn, mode, wave_id=WAVE_ID):
    """设置波次排序快照（allocation_mode；P2 单一事实：唯一权威）。"""
    conn.execute('UPDATE waves SET allocation_mode = ? WHERE id = ?',
                 [mode, wave_id])
    conn.commit()
    return mode


def set_wave_shelf_life_days(conn, days, wave_id=WAVE_ID):
    """设置波次剩余保质期下限（min_remaining_shelf_life_days，0=不过滤）。"""
    conn.execute(
        'UPDATE waves SET min_remaining_shelf_life_days = ? WHERE id = ?',
        [days, wave_id])
    conn.commit()
    return days


def set_batch_expiry_days(conn, batch_id, days_from_today):
    """把批次到期日改为 today+N（保质期窗口用例需相对当天，避免写死日期）。"""
    expiry = (date.today() + timedelta(days=days_from_today)).strftime(
        '%Y-%m-%d')
    conn.execute('UPDATE batches SET expiry_date = ? WHERE id = ?',
                 [expiry, batch_id])
    conn.commit()
    return expiry


def set_location_pick_sequence(conn, location_id, sequence):
    """设置库位拣货顺序（location_seq 策略用例）。"""
    conn.execute('UPDATE locations SET pick_sequence = ? WHERE id = ?',
                 [sequence, location_id])
    conn.commit()
    return sequence


WAVE_TEMPLATE_ID = 8501


def add_wave_template(conn, template_id=WAVE_TEMPLATE_ID, status='active',
                      code='WT-STD', allocation_mode='fefo',
                      prefer_full_hu=False, clear_location=False,
                      min_shelf=None, selection_rule=None):
    """插入一条波次模板（P2 快照建波次测试用）。"""
    import json as _json
    conn.execute(
        'INSERT INTO wave_templates (id, code, name, org_id, status, '
        'allocation_mode, is_prefer_full_hu, is_clear_location, '
        'min_remaining_shelf_life_days, task_split_rule_json, '
        'selection_rule_json, created_at) '
        "VALUES (?, ?, '标准波次模板', ?, ?, ?, ?, ?, ?, NULL, ?, "
        "datetime('now'))",
        [template_id, code, ORG_ID, status, allocation_mode,
         bool(prefer_full_hu), bool(clear_location), min_shelf,
         _json.dumps(selection_rule) if selection_rule is not None else None])
    conn.commit()
    return template_id


def set_wave_template_allocation_mode(conn, mode, template_id=WAVE_TEMPLATE_ID):
    """改模板排序（快照隔离测试：验证编辑模板不回溯已建波次）。"""
    conn.execute('UPDATE wave_templates SET allocation_mode = ? WHERE id = ?',
                 [mode, template_id])
    conn.commit()
    return mode


# ----------------------------------------------------------------------
# B2 派工包夹具
# ----------------------------------------------------------------------
WAREHOUSE_LOCATION_ID = 20
OTHER_ORG_WAREHOUSE_LOCATION_ID = 21
WORK_AREA_ID = 31
OTHER_ORG_WORK_AREA_ID = 32


def build_task_group_db(status='draft', group_type='pick_batch'):
    """建库：派工包 + 同/跨组织作业区 + 空任务表。"""
    conn = build_db()
    create_tables(conn, ['tasks', 'warehouse_tasks', 'task_groups',
                         'work_areas'])
    seed(conn)
    location_columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(locations)')]
    if 'location_type' not in location_columns:
        conn.execute('ALTER TABLE locations ADD COLUMN location_type TEXT')
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id, '
        "location_type) VALUES (?, 'WH1', '一号仓', 'active', ?, 'warehouse')",
        [WAREHOUSE_LOCATION_ID, ORG_ID])
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id, '
        "location_type) VALUES (?, 'WH2', '二号仓', 'active', ?, 'warehouse')",
        [OTHER_ORG_WAREHOUSE_LOCATION_ID, OTHER_ORG_ID])
    conn.execute(
        'INSERT INTO work_areas (id, code, name, warehouse_id, area_type, '
        "priority, status) VALUES (?, 'WA1', '拣货一区', ?, 'pick', 10, "
        "'active')", [WORK_AREA_ID, WAREHOUSE_LOCATION_ID])
    conn.execute(
        'INSERT INTO work_areas (id, code, name, warehouse_id, area_type, '
        "priority, status) VALUES (?, 'WA2', '外仓拣货区', ?, 'pick', 10, "
        "'active')", [OTHER_ORG_WORK_AREA_ID, OTHER_ORG_WAREHOUSE_LOCATION_ID])
    conn.execute(
        'INSERT INTO task_groups (id, group_no, group_type, status, org_id, '
        "created_at) VALUES (?, 'G-DISPATCH', ?, ?, ?, datetime('now'))",
        [GROUP_ID, group_type, status, ORG_ID])
    conn.commit()
    return conn


def add_group_task(conn, task_id, status='ready', assignee=None,
                   group_id=GROUP_ID):
    """给派工包挂一条任务（验证进度读时聚合 / 执行人不复制）。"""
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, '
        'executor_assignee, group_id, created_at) VALUES (?, ?, '
        "'story', ?, 'human', ?, ?, datetime('now'))",
        [task_id, '任务 %s' % task_id, status, assignee, group_id])
    conn.commit()
    return task_id


# ----------------------------------------------------------------------
# B3 非移动类夹具
# ----------------------------------------------------------------------
PACK_TASK_ID = 't-wms-pack-0001'
COUNT_TASK_ID = 't-wms-count-0002'
INSPECTION_TASK_ID = 't-wms-insp-0001'
ACCEPTANCE_TASK_ID = 't-wms-accept-0001'
VAS_TASK_ID = 't-wms-vas-0001'
COUNT_ID = 8401
COUNT_LINE_ID = 8501
INSTALLATION_ID = 8601
VAS_OPERATION_ID = 8701
EQUIPMENT_ID = 8600

NON_MOVE_TABLES = (
    'task_kind_profiles', 'tasks', 'warehouse_tasks', 'task_events',
    'task_exceptions',
    'inventory_adjustments', 'inventory_counts', 'inventory_count_lines',
    'equipment', 'equipment_installations', 'work_order_operations', 'skills',
    'resource_groups', 'work_definitions', 'work_orders')

#: (kind, label, category, is_wt, transaction_profile, stock_mode,
#:  allowed_doc_ref_types, allowed_group_types, result_profile, phase, enabled)
NON_MOVE_PROFILES = (
    ('wms_pack', '包装', 'process', 0, 'none', 'any',
     'delivery_line', 'pick_batch', 'pack', 'P1', 1),
    ('wms_inspection', '检验', 'verify', 0, 'status_pair', 'any',
     'inspection', 'count_batch', 'measurement', 'P1', 1),
    ('wms_count', '盘点', 'verify', 0, 'adjust', 'any',
     'inventory_count_line', 'count_batch', 'count_variance', 'P1', 1),
    ('vas_operation', '增值作业', 'process', 0, 'effect_driven', 'any',
     'work_order_operation', 'vas_batch', 'operation_qty', 'P1', 1),
    ('acceptance', '验收', 'verify', 0, 'none', 'any',
     'equipment_installation,delivery', 'service_dispatch',
     'acceptance_result', 'P1', 1),
)

#: (code, name, category, direction, affects_on_hand, sort_order)
NON_MOVE_TXN_TYPES = (
    ('ADJ_INCREASE', '调整增加', 'adjustment', 'in', 1, 60),
    ('ADJ_DECREASE', '调整减少', 'adjustment', 'out', 1, 70),
    ('STS_OUT', '状态转出', 'status', 'out', 1, 930),
    ('STS_IN', '状态转入', 'status', 'in', 1, 931),
    ('ISSUE_TO_WO', '工单领料出库', 'issue', 'out', 1, 68),
    ('RCV_WO', '生产工单完工入库', 'receipt', 'in', 1, 69),
)


def seed_non_move_txn_types(conn):
    """扩 category CHECK 到 5 值并补齐非移动类事务码（幂等）。"""
    from meta.migrations.v373__work_execution_non_move import (
        ensure_status_category)
    ensure_status_category(conn)
    for code, name, category, direction, affects, order in NON_MOVE_TXN_TYPES:
        if conn.execute(
                'SELECT 1 FROM inventory_transaction_types WHERE code = ?',
                [code]).fetchone():
            continue
        conn.execute(
            'INSERT INTO inventory_transaction_types (code, name, category, '
            'direction, affects_on_hand, status, sort_order, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
            [code, name, category, direction, affects, order])
    conn.commit()


def seed_non_move_profiles(conn):
    """写入 B3 五个非移动类 profile（幂等，按 kind 判重）。"""
    for row in NON_MOVE_PROFILES:
        (kind, label, category, is_wt, profile, stock_mode, doc_refs,
         groups, result, phase, enabled) = row
        hit = conn.execute(
            'SELECT 1 FROM task_kind_profiles WHERE tenant_id = 1 AND kind = ?',
            [kind]).fetchone()
        if hit:
            continue
        conn.execute(
            'INSERT INTO task_kind_profiles (kind, label, category, '
            'is_warehouse_task_required, transaction_profile, stock_mode, '
            'allowed_doc_ref_types, allowed_group_types, result_profile, '
            'phase, is_enabled, created_at, tenant_id) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'), 1)",
            [kind, label, category, is_wt, profile, stock_mode, doc_refs,
             groups, result, phase, enabled])
    conn.commit()


def build_non_move_db():
    """建库：B3 非移动类所需表 + 主数据 + profile + 事务码。"""
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_db()
    create_tables(conn, list(NON_MOVE_TABLES))
    seed(conn)
    mark_batch_tracked(conn, ITEM_ID)
    conn.execute(
        "INSERT OR IGNORE INTO locations (id, code, name, status, org_id) "
        "VALUES (9, 'LOC9', '库位9', 'active', ?)", [ORG_ID])
    conn.execute('UPDATE locations SET org_id = ? WHERE org_id IS NULL',
                 [ORG_ID])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand) VALUES (?, ?, ?, ?, 1000)',
        [ORG_ID, LOCATION_ID, ITEM_ID, BATCH_ID])
    seed_non_move_txn_types(conn)
    seed_non_move_profiles(conn)
    conn.commit()
    return conn


def add_non_move_task(conn, kind, task_id, doc_ref_type=None,
                      doc_ref_id=None, title=None, status='ready',
                      inputs=None):
    """建一条非移动类任务（不建 warehouse_task，EX-13 正向）。"""
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'doc_ref_type, doc_ref_id, origin_key, inputs, created_at) '
        "VALUES (?, ?, 'story', ?, 'human', ?, ?, ?, ?, ?, datetime('now'))",
        [task_id, title or '%s 任务' % kind, status, kind, doc_ref_type,
         doc_ref_id, '%s:%s' % (kind, task_id),
         json.dumps(inputs, ensure_ascii=False) if inputs else None])
    conn.commit()
    return task_id


def add_count_line(conn, line_id=COUNT_LINE_ID, count_id=COUNT_ID,
                   snapshot_qty=10.0, counted_qty=None, item_id=ITEM_ID,
                   location_id=LOCATION_ID, batch_id=BATCH_ID, uom_id=UOM_ID,
                   stock_status='unrestricted'):
    """建盘点单头 + 一行盘点行；返回盘点行 ID。"""
    if not conn.execute('SELECT 1 FROM inventory_counts WHERE id = ?',
                        [count_id]).fetchone():
        conn.execute(
            'INSERT INTO inventory_counts (id, count_no, count_type, status, '
            'org_id, location_id, snapshot_at, posting_block, created_at) '
            "VALUES (?, 'CNT-B3', 'cycle', 'counting', ?, ?, "
            "datetime('now'), 0, datetime('now'))",
            [count_id, ORG_ID, location_id])
    conn.execute(
        'INSERT INTO inventory_count_lines (id, count_id, line_no, item_id, '
        'location_id, batch_id, uom_id, stock_status, snapshot_qty, '
        'counted_qty, variance_qty, created_at) '
        "VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, NULL, datetime('now'))",
        [line_id, count_id, item_id, location_id, batch_id, uom_id,
         stock_status, snapshot_qty, counted_qty])
    conn.commit()
    return line_id


def count_line_state(conn, line_id=COUNT_LINE_ID):
    """回读盘点行实盘量/差异（AC-06 断言用）。"""
    row = conn.execute(
        'SELECT counted_qty, variance_qty FROM inventory_count_lines '
        'WHERE id = ?', [line_id]).fetchone()
    if not row:
        return None
    return {'counted_qty': row[0], 'variance_qty': row[1]}


def add_equipment(conn, equipment_id=EQUIPMENT_ID, equipment_no='EQ-0007',
                  name='立体库堆垛机', asset_class='PRODUCTION'):
    """建一条设备主数据（验收扫码的 equipment_no 来源）。"""
    conn.execute(
        'INSERT INTO equipment (id, equipment_no, name, asset_class, org_id) '
        "VALUES (?, ?, ?, ?, ?)",
        [equipment_id, equipment_no, name, asset_class, ORG_ID])
    conn.commit()
    return equipment_id


def add_equipment_installation(conn, installation_id=INSTALLATION_ID,
                               equipment_id=EQUIPMENT_ID,
                               location_id=LOCATION_ID):
    """建一条设备安装记录（验收结论落点）。"""
    conn.execute(
        'INSERT INTO equipment_installations (id, equipment_id, location_id, '
        'installed_at) VALUES (?, ?, ?, datetime(\'now\'))',
        [installation_id, equipment_id, location_id])
    conn.commit()
    return installation_id


def installation_state(conn, installation_id=INSTALLATION_ID):
    row = conn.execute(
        'SELECT commission_result, commission_note FROM equipment_installations '
        'WHERE id = ?', [installation_id]).fetchone()
    if not row:
        return None
    return {'commission_result': row[0], 'commission_note': row[1]}


def commission_result_accepts(conn, value):
    """按 DB CHECK 实测 commission_result 是否接受某值（枚举 drift 守门）。

    只用于测试断言：插入后按 lastrowid 删除，不留下数据（连接可能是
    自动提交模式，不能用 rollback 清理）。
    """
    cursor = None
    try:
        cursor = conn.execute(
            'INSERT INTO equipment_installations (equipment_id, location_id, '
            "installed_at, commission_result) VALUES (?, ?, datetime('now'), ?)",
            [EQUIPMENT_ID, LOCATION_ID, value])
    except sqlite3.IntegrityError:
        return False
    finally:
        if cursor is not None:
            conn.execute('DELETE FROM equipment_installations WHERE id = ?',
                         [cursor.lastrowid])
    return True


def add_vas_operation(conn, operation_id=VAS_OPERATION_ID, work_order_id=1):
    """建一条工单工序（VAS 结果落点的 doc_ref 目标）。"""
    if not conn.execute('SELECT 1 FROM work_orders WHERE id = ?',
                        [work_order_id]).fetchone():
        conn.execute(
            "INSERT INTO work_orders (id, work_order_no) "
            "VALUES (?, 'WO-VAS')", [work_order_id])
    conn.execute(
        'INSERT INTO work_order_operations (id, work_order_id, seq, '
        "operation_name, status) VALUES (?, ?, 1, 'VAS 贴标', 'pending')",
        [operation_id, work_order_id])
    conn.commit()
    return operation_id


def task_event_count(conn, task_id):
    """任务确认结果行数（无事务类落点断言用）。"""
    return conn.execute(
        "SELECT COUNT(*) FROM task_events WHERE task_id = ? "
        "AND event_type = 'confirm'", [task_id]).fetchone()[0]


PLAIN_TASK_ID = 't-plain-0001'


def add_plain_task(conn, task_id=PLAIN_TASK_ID):
    """建一条无 task_kind 的普通任务（AC-11：审批/自动化无 WMS 字段）。"""
    conn.execute(
        "INSERT INTO tasks (id, title, type, status, executor_type, "
        "created_at) VALUES (?, '普通任务', 'story', 'ready', 'human', "
        "datetime('now'))", [task_id])
    conn.commit()
    return task_id


def add_item(conn, item_id, base_uom=UOM_ID):
    """补一个物料（VAS consume_produce 的产出物料）。"""
    conn.execute(
        'INSERT OR IGNORE INTO items (id, code, name, status, base_uom) '
        "VALUES (?, ?, ?, 'active', ?)",
        [item_id, 'ITEM%s' % item_id, '物料%s' % item_id, base_uom])
    conn.commit()
    return item_id


def add_item_barcode(conn, barcode, item_id=ITEM_ID):
    """给物料补主条码（真源 item_barcodes；RF 扫码校验用）。

    同步写派生列 items.barcode 仅为本文件内既有断言服务，
    业务代码只允许读 item_barcodes（I-35）。
    """
    create_tables(conn, ['item_barcodes'])
    columns = [row[1] for row in conn.execute('PRAGMA table_info(items)')]
    if 'barcode' not in columns:
        conn.execute('ALTER TABLE items ADD COLUMN barcode VARCHAR(30)')
    conn.execute('UPDATE items SET barcode = ? WHERE id = ?', [barcode, item_id])
    tenant = (conn.execute(
        'SELECT COALESCE(tenant_id, 1) FROM items WHERE id = ?',
        [item_id]).fetchone() if 'tenant_id' in columns else None)
    conn.execute(
        'INSERT INTO item_barcodes '
        '(item_id, barcode, barcode_type, is_primary, status, tenant_id) '
        "VALUES (?, ?, 'gtin', 1, 'active', ?)",
        [item_id, barcode, tenant[0] if tenant else 1])
    conn.commit()
    return barcode


def set_task_assignee(conn, task_id=TASK_ID, assignee='tester', status=None):
    """指定任务领取人（行级可见性测试用）；可选同时改状态。"""
    if status:
        conn.execute(
            'UPDATE tasks SET executor_assignee = ?, status = ?, '
            "updated_at = datetime('now') WHERE id = ?",
            [assignee, status, task_id])
    else:
        conn.execute(
            'UPDATE tasks SET executor_assignee = ? WHERE id = ?',
            [assignee, task_id])
    conn.commit()
    return assignee


def set_task_stock_status(conn, stock_status='frozen', task_id=TASK_ID):
    """改作业物理事实的库存状态（冻结/质检等扫码阻断测试用）。"""
    conn.execute('UPDATE warehouse_tasks SET stock_status = ? WHERE task_id = ?',
                 [stock_status, task_id])
    conn.commit()
    return stock_status


# ----------------------------------------------------------------------
# pack_spec 装箱夹具（B5 主数据册 P2）
# ----------------------------------------------------------------------
PACK_TABLES = ('pack_specs', 'pack_spec_lines', 'container_types',
               'handling_units', 'handling_unit_items', 'hu_transactions')


def add_pack_tables(conn):
    """建 pack_spec / container_type / HU 相关表（装箱确认需要）。"""
    create_tables(conn, list(PACK_TABLES))
    conn.commit()


def add_container_type(conn, ct_id, category='carton', code=None):
    """补一个容器类型（category 与 hu_type 同值域，MD-22）。"""
    conn.execute(
        'INSERT OR IGNORE INTO container_types (id, code, name, category, '
        "status, created_at) VALUES (?, ?, ?, ?, 'active', datetime('now'))",
        [ct_id, code or 'CT%s' % ct_id, '容器%s' % ct_id, category])
    conn.commit()
    return ct_id


def add_pack_spec(conn, spec_id, lines, mixing_constraint=None, code=None,
                  status='active'):
    """建包装规格头 + 层级行。

    lines: [(level, parent_level, container_type_id, uom_id, qty_per_parent)]。
    """
    conn.execute(
        'INSERT INTO pack_specs (id, code, name, status, mixing_constraint, '
        "created_at) VALUES (?, ?, ?, ?, ?, datetime('now'))",
        [spec_id, code or 'PKG%s' % spec_id, '包装规格%s' % spec_id, status,
         json.dumps(mixing_constraint, ensure_ascii=False)
         if mixing_constraint else None])
    for level, parent_level, container_type_id, uom_id, qty_per_parent in lines:
        conn.execute(
            'INSERT INTO pack_spec_lines (pack_spec_id, level, parent_level, '
            'container_type_id, uom_id, qty_per_parent, created_at) '
            "VALUES (?, ?, ?, ?, ?, ?, datetime('now'))",
            [spec_id, level, parent_level, container_type_id, uom_id,
             qty_per_parent])
    conn.commit()
    return spec_id


def ensure_uom_group_column(conn):
    """给精简 uoms 表补 uom_group_id 列（v104 两层模型，冲突告警用）。"""
    if 'uom_group_id' not in [row[1] for row in conn.execute(
            'PRAGMA table_info(uoms)')]:
        conn.execute('ALTER TABLE uoms ADD COLUMN uom_group_id INTEGER')
    conn.commit()


def add_uom_conversion_mismatch(conn, base_uom_id=UOM_ID, pack_uom_id=31,
                                group_id=1, factor=10.0):
    """为「几件一箱」冲突告警铺底：uoms 补 uom_group_id + uom_conversions。"""
    ensure_uom_group_column(conn)
    conn.execute(
        'INSERT OR IGNORE INTO uoms (id, code, name, status) '
        "VALUES (?, 'CASE', '箱', 'active')", [pack_uom_id])
    conn.execute('UPDATE uoms SET uom_group_id = ? WHERE id IN (?, ?)',
                 [group_id, base_uom_id, pack_uom_id])
    create_tables(conn, ['uom_conversions'])
    conn.execute(
        'INSERT OR IGNORE INTO uom_conversions (uom_group_id, uom_id, factor) '
        'VALUES (?, ?, ?)', [group_id, pack_uom_id, factor])
    conn.commit()
    return pack_uom_id


# ----------------------------------------------------------------------
# B4 异常升级与案接缝夹具
# ----------------------------------------------------------------------
EXCEPTION_TASK_ID = 't-wms-exc-0001'
CASE_MISMATCH_ID = 9201
CASE_TABLES = ('cases', 'case_lines', 'case_actions', 'case_links',
               'case_types', 'number_sequences')


def _ensure_case_sequence(conn):
    """补 CASE_NO 编号序列（v374 与 CaseService 取号依赖）。"""
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info(number_sequences)')]
    if 'tenant_id' not in columns:
        # build_db 手搓的 number_sequences 早于租户列，补投影列（仅测试库）
        conn.execute('ALTER TABLE number_sequences '
                     'ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1')
    hit = conn.execute(
        "SELECT 1 FROM number_sequences WHERE code = 'CASE_NO'").fetchone()
    if hit:
        return
    conn.execute(
        'INSERT INTO number_sequences (tenant_id, code, name, pattern, '
        'date_field, start_value, on_exhaust, status) '
        "VALUES (1, 'CASE_NO', '案例编号', 'CASE-{DATE:yyyymmdd}-{SEQ:4}', "
        "'detected_date', 1, 'error', 'active')")


def add_pick_task(conn, task_id=EXCEPTION_TASK_ID, planned=10.0):
    """建一条移动类任务（wms_pick + warehouse_task），供异常升级过账定位。"""
    conn.execute(
        'INSERT OR IGNORE INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, created_at, tenant_id) '
        "VALUES ('wms_pick', '拣货', 'move', 1, 'move_pair', 'any', 'none', "
        "'P1', 1, datetime('now'), 1)")
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'origin_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(?))',
        [task_id, '拣货任务', 'story', 'ready', 'human', 'wms_pick',
         'pick:exc:1', 'now'])
    conn.execute(
        'INSERT INTO warehouse_tasks (task_id, from_location_id, '
        'to_location_id, item_id, uom_id, qty, base_qty, batch_id, '
        'stock_status, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unrestricted', datetime('now'))",
        [task_id, LOCATION_ID, TO_LOCATION_ID, ITEM_ID, UOM_ID, planned,
         planned, BATCH_ID])
    conn.commit()
    return task_id


def seed_move_txn_types(conn):
    """补 MOVE_OUT / MOVE_IN（确认移动对过账依赖，build_db 基座不含）。"""
    for code, name, direction, order in (
            ('MOVE_OUT', '移库出', 'out', 920),
            ('MOVE_IN', '移库入', 'in', 921)):
        if conn.execute(
                'SELECT 1 FROM inventory_transaction_types WHERE code = ?',
                [code]).fetchone():
            continue
        conn.execute(
            'INSERT INTO inventory_transaction_types (code, name, category, '
            'direction, affects_on_hand, status, sort_order, created_at) '
            "VALUES (?, ?, 'transfer', ?, 1, 'active', ?, datetime('now'))",
            [code, name, direction, order])
    conn.commit()


def build_task_exception_case_db(planned=10.0):
    """建库：B3 非移动类基座 + 案表 + CASE_NO + WMS_TASK_EXCEPTION + 拣货任务。"""
    conn = build_non_move_db()
    create_tables(conn, list(CASE_TABLES))
    from meta.core.event_outbox import ensure_outbox_table
    ensure_outbox_table(MemDS(conn))
    _ensure_case_sequence(conn)
    from meta.migrations.v374__wms_task_exception_case_type import seed_case_type
    seed_case_type(conn)
    seed_move_txn_types(conn)
    add_pick_task(conn, planned=planned)
    conn.commit()
    return conn


def add_case_row(conn, case_id=CASE_MISMATCH_ID,
                 case_type_code='WMS_TASK_EXCEPTION',
                 source_type='task_exception', source_id='1',
                 status='open'):
    """预置一条案（EX-19 / EX-21 负向 / 复用测试用）。"""
    row = conn.execute(
        'SELECT id FROM case_types WHERE tenant_id = 1 AND code = ?',
        [case_type_code]).fetchone()
    if not row:
        raise RuntimeError('缺案例类型 %s（需先 seed_case_type）' % case_type_code)
    conn.execute(
        'INSERT INTO cases (id, tenant_id, case_no, case_type_id, '
        'case_type_code, source_object_type, source_object_id, title, '
        'severity, status, stage, total_qty, total_amount, detected_at, '
        'opened_at, opened_by, reopen_count, doc_version, created_at) '
        "VALUES (?, 1, ?, ?, ?, ?, ?, '预置案', 'major', ?, 'triage', "
        "0, 0, datetime('now'), datetime('now'), 'tester', 0, 1, "
        "datetime('now'))",
        [case_id, 'CASE-PRE-%s' % case_id, row[0], case_type_code,
         source_type, str(source_id), status])
    conn.commit()
    return case_id


def set_case_type_sources(conn, sources, code='WMS_TASK_EXCEPTION'):
    """改案类型来源白名单（EX-20：不含 task_exception 时必须被拒）。"""
    conn.execute(
        'UPDATE case_types SET source_object_types = ? '
        'WHERE tenant_id = 1 AND code = ?',
        [json.dumps(sources, ensure_ascii=False), code])
    conn.commit()


def exception_state(conn, exception_id):
    """回读异常状态 / 处置 / 升级案（断言用）。"""
    row = conn.execute(
        'SELECT status, resolution, case_id, expected_qty, actual_qty '
        'FROM task_exceptions WHERE id = ?', [exception_id]).fetchone()
    if not row:
        return None
    return {'status': row[0], 'resolution': row[1], 'case_id': row[2],
            'expected_qty': row[3], 'actual_qty': row[4]}


def first_exception_id(conn, task_id=EXCEPTION_TASK_ID):
    row = conn.execute(
        'SELECT id FROM task_exceptions WHERE task_id = ? ORDER BY id LIMIT 1',
        [task_id]).fetchone()
    return row[0] if row else None


def set_serial_location(conn, serial_id, location_id):
    conn.execute(
        'UPDATE serial_numbers SET current_location_id = ? WHERE id = ?',
        [location_id, serial_id])
    conn.commit()


def enable_serial_tracking(conn, item_id=ITEM_ID,
                           serial_nos=('SN-EXC-1', 'SN-EXC-2'),
                           location_id=LOCATION_ID):
    """开启物料序列追踪并建序列主档（A8 序列台账测试）。"""
    create_tables(conn, ['serial_numbers', 'serial_transactions'])
    columns = [row[1] for row in conn.execute('PRAGMA table_info(items)')]
    if 'serial_tracked' not in columns:
        conn.execute('ALTER TABLE items ADD COLUMN serial_tracked INTEGER '
                     'DEFAULT 0')
    conn.execute('UPDATE items SET serial_tracked = 1 WHERE id = ?', [item_id])
    ids = []
    for serial_no in serial_nos:
        cursor = conn.execute(
            'INSERT INTO serial_numbers (serial_no, item_id, org_id, batch_id, '
            'current_location_id, usage_status, quality_status, source_type, '
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'in_stores', "
            "'unrestricted', 'opening', datetime('now'), datetime('now'))",
            [serial_no, item_id, ORG_ID, BATCH_ID, location_id])
        ids.append(cursor.lastrowid)
    conn.commit()
    return ids


def serial_txn_count(conn, doc_id=None):
    if doc_id is None:
        return conn.execute('SELECT COUNT(*) FROM serial_transactions').fetchone()[0]
    return conn.execute(
        "SELECT COUNT(*) FROM serial_transactions WHERE doc_type = "
        "'warehouse_task' AND doc_id = ?", [doc_id]).fetchone()[0]


WORK_AREA_EXC_ID = 9301
WAREHOUSE_EXC_ID = 9401


def add_work_area_for_task(conn, work_area_id=WORK_AREA_EXC_ID,
                           warehouse_id=WAREHOUSE_EXC_ID,
                           task_id=EXCEPTION_TASK_ID, chain_locations=()):
    """建派工区 + 仓库位，并把 WT 挂上派工区（EX-23 测试）。

    chain_locations 中的库位会被挂到仓库位下；为空表示跨仓（负向）。
    """
    create_tables(conn, ['work_areas'])
    columns = [row[1] for row in conn.execute('PRAGMA table_info(locations)')]
    if 'parent_id' not in columns:
        conn.execute('ALTER TABLE locations ADD COLUMN parent_id INTEGER')
    if 'location_type' not in columns:
        conn.execute('ALTER TABLE locations ADD COLUMN location_type TEXT')
    conn.execute(
        'INSERT OR IGNORE INTO work_areas (id, code, name, warehouse_id, '
        "area_type, priority, status) VALUES (?, 'WA-EXC', '异常作业区', ?, "
        "'pick', 10, 'active')", [work_area_id, warehouse_id])
    conn.execute(
        'INSERT OR IGNORE INTO locations (id, code, name, status, org_id, '
        "location_type) VALUES (?, 'WH-EXC', '异常仓', 'active', ?, "
        "'warehouse')", [warehouse_id, ORG_ID])
    for location_id in chain_locations:
        conn.execute('UPDATE locations SET parent_id = ? WHERE id = ?',
                     [warehouse_id, location_id])
    conn.execute('UPDATE warehouse_tasks SET work_area_id = ? WHERE task_id = ?',
                 [work_area_id, task_id])
    conn.commit()
    return work_area_id


# ----------------------------------------------------------------------
# W7/W8：库位级混装 / 容量守卫夹具
# ----------------------------------------------------------------------
PUTAWAY_TASK_ID = 't-wms-putaway-0001'
PUTAWAY_CLASS_ID = 9401


def _ensure_location_class_column(conn):
    columns = [row[1] for row in conn.execute('PRAGMA table_info(locations)')]
    if 'location_class_id' not in columns:
        conn.execute('ALTER TABLE locations ADD COLUMN location_class_id INTEGER')
    conn.commit()


def _ensure_item_volume_column(conn):
    columns = [row[1] for row in conn.execute('PRAGMA table_info(items)')]
    if 'volume' not in columns:
        # build_db 手搓的 items 早于 W8.1，补列（仅测试库）
        conn.execute('ALTER TABLE items ADD COLUMN volume REAL')
    conn.commit()


def build_putaway_db(planned=10.0):
    """建库：上架任务（LOC7 → LOC9）+ 库位分类 + rule_traces + HU 表。"""
    set_flag('ENABLE_WMS_WORK_EXECUTION', True)
    conn = build_db()
    create_tables(conn, list(TABLES) + [
        'location_classes', 'rule_traces', 'handling_units'])
    seed(conn)
    # 批次管理：过账按 material 的 batch_tracked 决定是否保留 batch_id，
    # 未标记时批次被归一为 0，与下面按 BATCH_ID 播种的余额对不上。
    mark_batch_tracked(conn, ITEM_ID)
    _ensure_location_class_column(conn)
    _ensure_item_volume_column(conn)
    conn.execute(
        "INSERT OR IGNORE INTO locations (id, code, name, status, org_id) "
        "VALUES (?, 'LOC9', '库位9', 'active', ?)", [TO_LOCATION_ID, ORG_ID])
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand, stock_status, stock_segment_type, '
        'project_id, project_task_id, sales_order_line_id, owner_party_id, '
        "custodian_party_id) VALUES (?, ?, ?, ?, 1000, 'unrestricted', "
        "'owned', 0, 0, 0, 0, 0)",
        [ORG_ID, LOCATION_ID, ITEM_ID, BATCH_ID])
    add_location_class(conn, PUTAWAY_CLASS_ID)
    conn.execute('UPDATE locations SET location_class_id = ? WHERE id = ?',
                 [PUTAWAY_CLASS_ID, TO_LOCATION_ID])
    conn.execute(
        'INSERT OR IGNORE INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, created_at, tenant_id) '
        "VALUES ('wms_putaway', '上架', 'move', 1, 'move_pair', 'any', 'none', "
        "'P1', 1, datetime('now'), 1)")
    conn.execute(
        'INSERT INTO tasks (id, title, type, status, executor_type, task_kind, '
        'origin_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, datetime(?))',
        [PUTAWAY_TASK_ID, '上架任务', 'story', 'ready', 'human', 'wms_putaway',
         'putaway:w7:1', 'now'])
    conn.execute(
        'INSERT INTO warehouse_tasks (task_id, from_location_id, '
        'to_location_id, item_id, uom_id, qty, base_qty, batch_id, '
        'stock_status, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unrestricted', datetime('now'))",
        [PUTAWAY_TASK_ID, LOCATION_ID, TO_LOCATION_ID, ITEM_ID, UOM_ID,
         planned, planned, BATCH_ID])
    conn.commit()
    seed_move_txn_types(conn)
    return conn


def add_location_class(conn, class_id=PUTAWAY_CLASS_ID, code=None,
                       allow_mixed_item=1, allow_mixed_batch=1,
                       allow_mixed_org=1, max_hu_count=None, max_qty=None,
                       max_qty_uom_id=None, max_weight=None):
    """建库位分类（默认允许混装、无容量上限，测试按需收紧）。"""
    conn.execute(
        'INSERT OR IGNORE INTO location_classes (id, code, name, '
        'allow_mixed_item, allow_mixed_batch, allow_mixed_org, max_hu_count, '
        'max_qty, max_qty_uom_id, max_weight, status, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', datetime('now'))",
        [class_id, code or 'LC%s' % class_id, '库位分类%s' % class_id,
         allow_mixed_item, allow_mixed_batch, allow_mixed_org, max_hu_count,
         max_qty, max_qty_uom_id, max_weight])
    conn.commit()
    return class_id


def set_location_class(conn, class_id=PUTAWAY_CLASS_ID, **values):
    """更新库位分类的混装标志 / 容量上限（键须是列名）。"""
    if not values:
        return
    assignments = ', '.join('%s = ?' % key for key in values)
    conn.execute('UPDATE location_classes SET %s WHERE id = ?' % assignments,
                 list(values.values()) + [class_id])
    conn.commit()


def add_balance(conn, location_id, batch_id, qty=100.0, item_id=ITEM_ID,
                org_id=ORG_ID, stock_status='unrestricted'):
    """在指定库位补一条库存余额（库位级混装比对的现有库存）。"""
    conn.execute(
        'INSERT INTO inventory_balances (org_id, location_id, item_id, '
        'batch_id, qty_on_hand, stock_status) VALUES (?, ?, ?, ?, ?, ?)',
        [org_id, location_id, item_id, batch_id, qty, stock_status])
    conn.commit()


def add_handling_unit(conn, hu_id, location_id, status='open',
                      gross_weight=None, org_id=ORG_ID, volume=None,
                      parent_hu_id=None):
    """补一条容器主档（容量占用按 SOT-27 从 handling_units 派生）。"""
    conn.execute(
        'INSERT INTO handling_units (id, hu_no, hu_type, org_id, location_id, '
        'status, gross_weight, volume, parent_hu_id, created_at) '
        "VALUES (?, ?, 'carton', ?, ?, ?, ?, ?, ?, datetime('now'))",
        [hu_id, 'HU%s' % hu_id, org_id, location_id, status, gross_weight,
         volume, parent_hu_id])
    conn.commit()
    return hu_id


def set_item_volume(conn, volume, item_id=ITEM_ID):
    """物料单件体积（W8.1 散货体积 = 单件体积 × 库存数量）。"""
    conn.execute('UPDATE items SET volume = ? WHERE id = ?',
                 [volume, item_id])
    conn.commit()


def set_task_kind(conn, kind, task_id=PUTAWAY_TASK_ID):
    """切换任务类型（如 wms_replenish），用于越容放行来源判定。"""
    conn.execute(
        'INSERT OR IGNORE INTO task_kind_profiles (kind, label, category, '
        'is_warehouse_task_required, transaction_profile, stock_mode, '
        'result_profile, phase, is_enabled, created_at, tenant_id) '
        "VALUES (?, '测试作业类型', 'move', 1, 'move_pair', 'any', 'none', "
        "'P1', 1, datetime('now'), 1)", [kind])
    conn.execute('UPDATE tasks SET task_kind = ? WHERE id = ?',
                 [kind, task_id])
    conn.commit()


def force_task_kind(conn, kind, task_id=TASK_ID):
    """只改任务 kind，不补 profile 行（用于验证 profile 缺失的安全默认）。"""
    conn.execute('UPDATE tasks SET task_kind = ? WHERE id = ?',
                 [kind, task_id])
    conn.commit()


def set_task_doc_ref(conn, doc_ref_type, doc_ref_id, task_id=TASK_ID):
    """改任务来源单据回链（验证投影按 doc_ref 分流）。"""
    conn.execute('UPDATE tasks SET doc_ref_type = ?, doc_ref_id = ? '
                 'WHERE id = ?', [doc_ref_type, doc_ref_id, task_id])
    conn.commit()


def set_profile_mobile(conn, kind, enabled, profile='wms_default',
                       offline=True):
    """更新作业类型的移动端配置（P0-1 字段）。"""
    conn.execute(
        'UPDATE task_kind_profiles SET is_mobile_enabled = ?, '
        'mobile_profile = ?, is_offline_allowed = ? '
        'WHERE tenant_id = 1 AND kind = ?',
        [1 if enabled else 0, profile, 1 if offline else 0, kind])
    conn.commit()


def drop_task_kind_profiles(conn):
    """模拟老库缺表，验证 mobile=1 fail-closed。"""
    conn.execute('DROP TABLE task_kind_profiles')
    conn.commit()


def set_rule_parameter(conn, code, value, def_id=None):
    """按 asset_rule_params 注册信息插入参数定义 + 全局取值。"""
    from meta.core.asset_rule_params import PARAMETERS
    entry = next(item for item in PARAMETERS if item[0] == code)
    name, domain, value_type, _default, desc = entry[1:]
    existing = conn.execute(
        'SELECT id FROM control_parameter_defs WHERE code = ?',
        [code]).fetchone()
    if existing:
        def_id = existing[0]
        conn.execute(
            'UPDATE control_parameter_defs SET default_value = ?, '
            'value_type = ? WHERE id = ?', [str(value), value_type, def_id])
    else:
        cols = ['code', 'name', 'domain', 'value_type', 'default_value',
                'status', 'created_at']
        vals = [code, name, domain, value_type, str(value), 'active', None]
        if def_id is not None:
            cols.insert(0, 'id')
            vals.insert(0, def_id)
        conn.execute(
            'INSERT INTO control_parameter_defs (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)), vals)
        def_id = conn.execute(
            'SELECT id FROM control_parameter_defs WHERE code = ?',
            [code]).fetchone()[0]
    conn.execute(
        'DELETE FROM control_parameter_values WHERE control_parameter_id = ?',
        [def_id])
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, value, '
        'specificity_rank, status) VALUES (?, ?, 100, ?)',
        [def_id, str(value), 'active'])
    conn.commit()
    return def_id


# ----------------------------------------------------------------------
# W10：危险品隔离组 / 温区一致性夹具
# ----------------------------------------------------------------------
def build_dg_storage_db(planned=10.0):
    """上架库 + `storage_conditions` / `dangerous_goods` 两表 + 物料温区列。"""
    conn = build_putaway_db(planned)
    create_tables(conn, ['storage_conditions', 'dangerous_goods'])
    columns = [row[1] for row in conn.execute('PRAGMA table_info(items)')]
    if 'storage_condition_id' not in columns:
        # build_db 手搓的 items 早于 W10，补列（仅测试库）
        conn.execute('ALTER TABLE items ADD COLUMN storage_condition_id INTEGER')
    conn.commit()
    return conn


def add_storage_condition(conn, sc_id, code=None, temp_min=None, temp_max=None,
                          humidity_max=None, is_temp_controlled=0):
    """建一条存储条件主档（温区 / 湿度上限，测试只用到 id）。"""
    conn.execute(
        'INSERT OR IGNORE INTO storage_conditions (id, code, name, temp_min, '
        'temp_max, humidity_max, is_temp_controlled, status, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'active', datetime('now'))",
        [sc_id, code or 'SC%s' % sc_id, '存储条件%s' % sc_id, temp_min,
         temp_max, humidity_max, is_temp_controlled])
    conn.commit()
    return sc_id


def set_item_storage_condition(conn, sc_id, item_id=ITEM_ID):
    """物料侧声明的存储条件（权威，SOT-36 读时不落任务）。"""
    conn.execute('UPDATE items SET storage_condition_id = ? WHERE id = ?',
                 [sc_id, item_id])
    conn.commit()


def set_location_class_storage_condition(conn, sc_id,
                                         class_id=PUTAWAY_CLASS_ID):
    """库位分类声明的温区（目标库位经 location_class 取）。"""
    conn.execute(
        'UPDATE location_classes SET storage_condition_id = ? WHERE id = ?',
        [sc_id, class_id])
    conn.commit()


def add_dangerous_goods(conn, item_id, segregation_group, hazard_class='3',
                        un_no=None):
    """物料危险品登记（1:1 扩展表，唯一种子入口）。"""
    conn.execute(
        'INSERT OR IGNORE INTO dangerous_goods (item_id, un_no, hazard_class, '
        'packing_group, segregation_group, created_at) '
        "VALUES (?, ?, ?, NULL, ?, datetime('now'))",
        [item_id, un_no, hazard_class, segregation_group])
    conn.commit()



