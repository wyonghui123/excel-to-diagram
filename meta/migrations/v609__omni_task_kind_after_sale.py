# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 重建 tasks 表 CHECK 约束并播种枚举 / 任务画像，按 v590 既有口径直写。
"""v609 —— 售后时限 / 仲裁任务类型：after_sale_deadline / after_sale_arbitration。

依据:
  docs/specs/spec-commerce-after-sales-customer-service-2026-12-17.md §4.6 / §8 T4

内容:
  · 重建 tasks 表 CHECK，纳入 after_sale_deadline / after_sale_arbitration；
  · enum_values(task_kind) 幂等登记 2 个新值；
  · task_kind_profiles 幂等补 2 个画像（category=exception）。

幂等: CHECK 已含新值则跳过重建；枚举 / 画像按业务键判重。
回滚: 撤销 enum_values / task_kind_profiles 新值；CHECK 扩展保留（防丢数据）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_sqls as _ms_index_sqls,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
)

MIGRATION_NAME = 'v609__omni_task_kind_after_sale'

TENANT_ID = 1

NEW_TASK_KINDS = (
    ('after_sale_deadline', '售后时限'),
    ('after_sale_arbitration', '售后仲裁'),
)

PROFILE_META = {
    'after_sale_deadline': ('exception', 'channel_after_sale,case'),
    'after_sale_arbitration': ('exception', 'channel_after_sale,case'),
}

#: 平台消息转 case 的承载类型（source_object_type=platform_message）
PLATFORM_MESSAGE_CASE_TYPE = {
    'code': 'omni_platform_message',
    'name': '平台消息咨询',
    'domain': 'service',
    'source_object_types': ['platform_message', 'sales_order'],
    'default_severity': 'minor',
    'stages': ['open', 'handling', 'resolved'],
    'allowed_action_codes': ['resolve'],
    'liability_mode': 'none',
    'due_days': 3,
    'sort_order': 90,
    'description': '平台咨询消息一键转 case（T4）',
    'config': {},
}

#: 既有全部 task_kind（含 v590 扩展与 v596 评审投影值）
ALL_TASK_KINDS = (
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
    'wms_pack', 'production_operation', 'vas_operation', 'wms_inspection',
    'wms_count', 'acceptance', 'data_collection', 'service_visit',
    'asset_operation',
    'store_pick', 'store_pack', 'store_handover', 'pickup_verify',
    'return_inspect', 'replenish', 'curbside_checkin', 'atp_calibrate',
    'offline_conflict', 'channel_off_shelf', 'store_short_pick',
    'promise_recalc', 'pickup_slot_release', 'channel_map_missing',
    'channel_status_unmapped', 'channel_address_decrypt_failed',
    'channel_order_exception', 'channel_stock_sync_failed',
    'channel_waybill_failed', 'channel_ship_overdue',
    'channel_collection_overdue', 'channel_false_shipment_risk',
    'channel_invoice_upload', 'channel_privacy_number_expiry',
    'channel_presale_due', 'channel_after_sale_deadline',
    'channel_arbitration', 'after_sale_deadline', 'after_sale_arbitration',
    'channel_settlement_diff', 'channel_auth_expiry',
    'SELF_EVAL', 'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK', 'EMPLOYEE_ACK',
    'APPROVAL',
)

TASK_COLUMNS_SQL = """(
    id VARCHAR(200) PRIMARY KEY,
    code VARCHAR(200),
    title VARCHAR(200) NOT NULL,
    description TEXT,
    type VARCHAR(200) NOT NULL DEFAULT 'story',
    status VARCHAR(200) NOT NULL DEFAULT 'pending',
    priority VARCHAR(200) DEFAULT 'P2',
    app_id VARCHAR(200),
    executor_type VARCHAR(200) NOT NULL,
    executor_assignee VARCHAR(200),
    executor_resource_id INTEGER,
    executor_candidates TEXT,
    assign_policy VARCHAR(200) DEFAULT 'direct',
    executor_config TEXT,
    executor_fallback TEXT,
    claim_timeout_seconds INTEGER DEFAULT 300,
    timeout_seconds INTEGER,
    retry_policy TEXT,
    due_at DATETIME,
    sla TEXT,
    parent_task_id VARCHAR(200),
    workflow_run_id VARCHAR(200),
    workflow_node_id VARCHAR(200),
    deps TEXT,
    inputs TEXT,
    inputs_schema TEXT,
    outputs TEXT,
    outputs_schema TEXT,
    acceptance TEXT,
    attempt INTEGER DEFAULT 1,
    trace_id VARCHAR(200),
    agent_session_id VARCHAR(200),
    doc_ref VARCHAR(200),
    doc_ref_type VARCHAR(200),
    doc_ref_id VARCHAR(200),
    line_refs TEXT,
    stage_no INTEGER DEFAULT 1,
    task_kind VARCHAR(40) CHECK (task_kind IN ({kinds})),
    group_id INTEGER,
    group_seq INTEGER,
    origin_key VARCHAR(120),
    created_by VARCHAR(200),
    created_at DATETIME,
    started_at DATETIME,
    finished_at DATETIME,
    fail_reason VARCHAR(200),
    meta TEXT,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40)
)"""

TASK_DDL = (
    'CREATE TABLE IF NOT EXISTS tasks '
    + TASK_COLUMNS_SQL.format(
        kinds=', '.join("'%s'" % code for code in ALL_TASK_KINDS))
)

TASK_INDEX_SQLS = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_code ON tasks(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, priority)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_inbox ON tasks(app_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_assignee '
    'ON tasks(executor_type, executor_assignee, status)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_run ON tasks(workflow_run_id)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_parent ON tasks(parent_task_id)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_doc ON tasks(doc_ref)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_approval_ref '
    'ON tasks(doc_ref_type, doc_ref_id, status)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_kind_status '
    'ON tasks(task_kind, status)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_group_seq ON tasks(group_id, group_seq)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_origin_key '
    'ON tasks(tenant_id, origin_key)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_tenant ON tasks(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_uid ON tasks(uid)',
)


def _has_table(conn, name):
    return _ms_has_table(conn, name)


def _columns(conn, table):
    return list(_ms_table_columns(conn, table))


def _table_sql(conn, table):
    return _ms_table_sql(conn, table)


def _rebuild_tasks(conn):
    if not _has_table(conn, 'tasks'):
        conn.execute(TASK_DDL)
        for sql in TASK_INDEX_SQLS:
            conn.execute(sql)
        return True
    # PG 基线已包含目标任务表结构，不执行表重建，仅重放数据播种。
    if getattr(conn, 'is_pg_shim', False):
        return False
    sql = _table_sql(conn, 'tasks')
    if all(("'%s'" % code) in sql for code, _ in NEW_TASK_KINDS):
        return False
    indexes = _ms_index_sqls(conn, 'tasks')
    old = 'tasks_v602_old'
    prev_legacy = conn.execute('PRAGMA legacy_alter_table').fetchone()[0]
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % old)
        conn.execute('ALTER TABLE tasks RENAME TO %s' % old)
        conn.execute(TASK_DDL)
        new_cols = set(_columns(conn, 'tasks'))
        old_cols = _columns(conn, old)
        common = [col for col in old_cols if col in new_cols]
        if common:
            cols_sql = ', '.join('"%s"' % col for col in common)
            conn.execute(
                'INSERT INTO tasks (%s) SELECT %s FROM %s'
                % (cols_sql, cols_sql, old))
        conn.execute('DROP TABLE %s' % old)
    finally:
        conn.execute('PRAGMA legacy_alter_table = %d' % int(prev_legacy))
    for index_sql in indexes:
        try:
            conn.execute(index_sql)
        except sqlite3.OperationalError:
            continue
    for index_sql in TASK_INDEX_SQLS:
        conn.execute(index_sql)
    return True


def _seed_enum_values(conn):
    if not (_has_table(conn, 'enum_types') and _has_table(conn, 'enum_values')):
        return 0
    if not conn.execute(
            "SELECT 1 FROM enum_types WHERE id='task_kind'").fetchone():
        return 0
    cols = set(_columns(conn, 'enum_values'))
    inserted = 0
    for sort_order, (code, label) in enumerate(NEW_TASK_KINDS, start=1):
        if conn.execute(
                "SELECT 1 FROM enum_values WHERE enum_type_id='task_kind' "
                "AND code=?", (code,)).fetchone():
            continue
        row = {
            'enum_type_id': 'task_kind', 'code': code, 'name': label,
            'name_en': code, 'sort_order': 200 + sort_order,
            'is_active': 1, 'is_system': 0,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO enum_values (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _seed_profiles(conn):
    if not _has_table(conn, 'task_kind_profiles'):
        return 0
    cols = set(_columns(conn, 'task_kind_profiles'))
    inserted = 0
    for kind, label in NEW_TASK_KINDS:
        if conn.execute(
                'SELECT 1 FROM task_kind_profiles WHERE tenant_id = ? '
                'AND kind = ?', (TENANT_ID, kind)).fetchone():
            continue
        category, doc_refs = PROFILE_META[kind]
        row = {
            'kind': kind, 'label': label, 'category': category,
            'is_warehouse_task_required': 0,
            'transaction_profile': 'none', 'stock_mode': 'any',
            'allowed_doc_ref_types': doc_refs,
            'allowed_group_types': 'location', 'result_profile': 'none',
            'is_mobile_enabled': 1, 'mobile_profile': 'none',
            'is_offline_allowed': 0, 'offline_ttl_minutes': 4320,
            'phase': 'P2', 'is_enabled': 1,
            'created_at': '2026-12-17 00:00:00', 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO task_kind_profiles (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _seed_case_types(conn):
    """平台消息转 case 的 case_type 种子（幂等）。"""
    if not _has_table(conn, 'case_types'):
        return 0
    cols = set(_columns(conn, 'case_types'))
    seed = PLATFORM_MESSAGE_CASE_TYPE
    if conn.execute(
            'SELECT 1 FROM case_types WHERE tenant_id = ? AND code = ?',
            (TENANT_ID, seed['code'])).fetchone():
        return 0
    row = {
        'code': seed['code'], 'name': seed['name'], 'domain': seed['domain'],
        'source_object_types': json.dumps(seed['source_object_types'],
                                          ensure_ascii=False),
        'default_severity': seed['default_severity'],
        'stages': json.dumps(seed['stages'], ensure_ascii=False),
        'allowed_action_codes': json.dumps(seed['allowed_action_codes'],
                                           ensure_ascii=False),
        'liability_mode': seed['liability_mode'],
        'due_days': seed['due_days'],
        'config': json.dumps(seed['config'], ensure_ascii=False),
        'status': 'active', 'sort_order': seed['sort_order'],
        'description': seed['description'],
        'created_at': '2026-12-17 00:00:00',
        'created_by': 'system:migration',
        'updated_by': 'system:migration',
        'tenant_id': TENANT_ID,
    }
    keys = [key for key in row if key in cols]
    conn.execute(
        'INSERT INTO case_types (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])
    return 1


def migrate_conn(conn):
    rebuilt = _rebuild_tasks(conn)
    enums = _seed_enum_values(conn)
    profiles = _seed_profiles(conn)
    case_types = _seed_case_types(conn)
    return {'rebuilt': rebuilt, 'enum_values': enums,
            'task_kind_profiles': profiles, 'case_types': case_types}


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v609] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v609] 开始: 售后时限/仲裁 task_kind 扩展')
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn)
        conn.commit()
        print('[v609] 迁移提交完成: %s' % result)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn):
    problems = []
    if not _has_table(conn, 'tasks'):
        problems.append('缺表 tasks')
    else:
        sql = _table_sql(conn, 'tasks')
        for code, _label in NEW_TASK_KINDS:
            if ("'%s'" % code) not in sql:
                problems.append('tasks.task_kind CHECK 缺值: %s' % code)
    if _has_table(conn, 'enum_values'):
        for code, _label in NEW_TASK_KINDS:
            if not conn.execute(
                    "SELECT 1 FROM enum_values WHERE enum_type_id='task_kind' "
                    "AND code=?", (code,)).fetchone():
                problems.append('enum_values(task_kind) 缺值: %s' % code)
    if _has_table(conn, 'task_kind_profiles'):
        for code, _label in NEW_TASK_KINDS:
            if not conn.execute(
                    'SELECT 1 FROM task_kind_profiles WHERE tenant_id=? '
                    'AND kind=?', (TENANT_ID, code)).fetchone():
                problems.append('缺 task_kind_profile: %s' % code)
    if _has_table(conn, 'case_types'):
        if not conn.execute(
                'SELECT 1 FROM case_types WHERE tenant_id=? AND code=?',
                (TENANT_ID, PLATFORM_MESSAGE_CASE_TYPE['code'])).fetchone():
            problems.append('缺 case_type: %s' % PLATFORM_MESSAGE_CASE_TYPE['code'])
    if problems:
        print('[v609 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v609 verify] OK: tasks.task_kind + after_sale_deadline / after_sale_arbitration')
    return True


def verify(db_path):
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback(db_path):
    path = Path(db_path)
    if not path.exists():
        print('[v609 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'enum_values'):
            for code, _label in NEW_TASK_KINDS:
                conn.execute(
                    "DELETE FROM enum_values WHERE enum_type_id='task_kind' "
                    "AND code=?", (code,))
        if _has_table(conn, 'task_kind_profiles'):
            for code, _label in NEW_TASK_KINDS:
                conn.execute(
                    'DELETE FROM task_kind_profiles WHERE tenant_id=? AND kind=?',
                    (TENANT_ID, code))
        if _has_table(conn, 'case_types'):
            conn.execute(
                'DELETE FROM case_types WHERE tenant_id=? AND code=?',
                (TENANT_ID, PLATFORM_MESSAGE_CASE_TYPE['code']))
        conn.commit()
        print('[v609 rollback] 已撤销枚举/画像新值（CHECK 扩展保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
