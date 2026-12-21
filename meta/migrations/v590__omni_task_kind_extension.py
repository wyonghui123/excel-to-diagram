# -*- coding: utf-8 -*-
"""v590 — 全渠道 task_kind CHECK 扩展（修复 O2/P1 任务无法落库）。

背景:
  v588 只种了 task_kind_profiles，但 tasks.task_kind 既有 CHECK 仅含 14 个
  仓储/生产/服务值，导致 store_pick / store_short_pick / promise_recalc /
  channel_off_shelf 等新任务在生产库 INSERT 失败（服务层静默返回 None）。

内容:
  · 重建 tasks 表 CHECK，纳入 task.yaml 新增的 13 个全渠道 task_kind；
  · 幂等补种 task_kind_profiles 缺失的 6 个画像（13 个全量）；
  · enum_values(task_kind) 幂等登记 13 个新值；
  · migrate/migrate_conn/verify/rollback。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_names as _ms_index_names,
    index_sqls as _ms_index_sqls,
    object_names as _ms_object_names,
    sqlite_table_sql_file as _ms_table_sql_file,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
    trigger_exists as _ms_trigger_exists,
)

TENANT_ID = 1

NEW_TASK_KINDS = (
    ('store_pick', '门店拣货'),
    ('store_pack', '门店打包'),
    ('store_handover', '门店交接'),
    ('pickup_verify', '自提核销'),
    ('return_inspect', '退货验收'),
    ('replenish', '门店补货'),
    ('curbside_checkin', '路边自提签到'),
    ('atp_calibrate', 'ATP 校准'),
    ('offline_conflict', '离线冲突处理'),
    ('channel_off_shelf', '渠道下架'),
    ('store_short_pick', '门店短拣'),
    ('promise_recalc', '承诺重算'),
    ('pickup_slot_release', '自提时段释放'),
    ('channel_map_missing', '渠道映射缺失'),
    ('channel_status_unmapped', '渠道状态未映射'),
    ('channel_address_decrypt_failed', '地址解密失败'),
    ('channel_order_exception', '渠道订单异常'),
    ('channel_stock_sync_failed', '渠道库存同步失败'),
    ('channel_waybill_failed', '面单取号失败'),
    ('channel_ship_overdue', '发货超时预警'),
    ('channel_collection_overdue', '揽收超时'),
    ('channel_false_shipment_risk', '虚假发货风险'),
    ('channel_invoice_upload', '发票上传'),
    ('channel_privacy_number_expiry', '隐私号续期'),
    ('channel_presale_due', '预售到期'),
    ('channel_after_sale_deadline', '售后时限'),
    ('channel_arbitration', '平台仲裁'),
    ('channel_settlement_diff', '结算对账差异'),
    ('channel_auth_expiry', '渠道授权到期'),
)

#: B2C 渠道任务画像（category, allowed_doc_ref_types）
B2C_PROFILE_META = {
    'channel_map_missing': ('exception', 'channel_listing'),
    'channel_status_unmapped': ('exception', 'channel_order_raw'),
    'channel_address_decrypt_failed': ('exception', 'channel_order_raw'),
    'channel_order_exception': ('exception', 'sales_order,channel_order_raw'),
    'channel_stock_sync_failed': ('exception', 'channel_listing'),
    'channel_waybill_failed': ('exception', 'shipment'),
    'channel_ship_overdue': ('exception', 'shipment,sales_order'),
    'channel_collection_overdue': ('exception', 'shipment'),
    'channel_false_shipment_risk': ('exception', 'shipment'),
    'channel_invoice_upload': ('process', 'sales_order,shipment'),
    'channel_privacy_number_expiry': ('process', 'shipment'),
    'channel_presale_due': ('process', 'sales_order,channel_order_ext'),
    'channel_after_sale_deadline': ('exception', 'channel_after_sale'),
    'channel_arbitration': ('exception', 'channel_after_sale'),
    'channel_settlement_diff': ('exception', 'channel_settlement_bill'),
    'channel_auth_expiry': ('process', 'channel_shop'),
}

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

ALL_TASK_KINDS = (
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
    'wms_pack', 'production_operation', 'vas_operation', 'wms_inspection',
    'wms_count', 'acceptance', 'data_collection', 'service_visit',
    'asset_operation',
) + tuple(code for code, _ in NEW_TASK_KINDS)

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


def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> list:
    return _ms_table_columns(conn, table)


def _table_sql(conn, table: str) -> str:
    return _ms_table_sql(conn, table)


def _rebuild_tasks(conn) -> bool:
    if not _has_table(conn, 'tasks'):
        conn.execute(TASK_DDL)
        for sql in TASK_INDEX_SQLS:
            conn.execute(sql)
        return True
    sql = _table_sql(conn, 'tasks')
    if all(("'%s'" % code) in sql for code, _ in NEW_TASK_KINDS):
        return False
    indexes = _ms_index_sqls(conn, 'tasks')
    old = 'tasks_v590_old'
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
        conn.execute(index_sql)
    for index_sql in TASK_INDEX_SQLS:
        conn.execute(index_sql)
    return True


def _seed_enum_values(conn) -> int:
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
            'name_en': code, 'sort_order': 100 + sort_order,
            'is_active': 1, 'is_system': 0,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO enum_values (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def _seed_profiles(conn) -> int:
    if not _has_table(conn, 'task_kind_profiles'):
        return 0
    try:
        from meta.migrations.v588__omni_fulfillment_seed import (
            _seed_task_kinds,
        )
        inserted = _seed_task_kinds(conn)
    except Exception:  # noqa: BLE001
        inserted = 0
    cols = set(_columns(conn, 'task_kind_profiles'))
    for kind, label in NEW_TASK_KINDS:
        if kind not in B2C_PROFILE_META:
            continue
        if conn.execute(
                'SELECT 1 FROM task_kind_profiles WHERE tenant_id = ? '
                'AND kind = ?', (TENANT_ID, kind)).fetchone():
            continue
        category, doc_refs = B2C_PROFILE_META[kind]
        row = {
            'kind': kind, 'label': label, 'category': category,
            'is_warehouse_task_required': 0,
            'transaction_profile': 'none', 'stock_mode': 'any',
            'allowed_doc_ref_types': doc_refs,
            'allowed_group_types': 'location', 'result_profile': 'none',
            'is_mobile_enabled': 1, 'mobile_profile': 'none',
            'is_offline_allowed': 0, 'offline_ttl_minutes': 4320,
            'phase': 'P2', 'is_enabled': 1,
            'created_at': '2026-12-15 00:00:00', 'tenant_id': TENANT_ID,
        }
        keys = [key for key in row if key in cols]
        conn.execute(
            'INSERT INTO task_kind_profiles (%s) VALUES (%s)'
            % (', '.join(keys), ', '.join('?' for _ in keys)),
            [row[key] for key in keys])
        inserted += 1
    return inserted


def migrate_conn(conn):
    rebuilt = _rebuild_tasks(conn)
    enums = _seed_enum_values(conn)
    profiles = _seed_profiles(conn)
    return {'rebuilt': rebuilt, 'enum_values': enums,
            'task_kind_profiles': profiles}


def migrate(db_path, skip_backup=False):
    path = Path(db_path)
    if not path.exists():
        print('[v590] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn)
        conn.commit()
        print('[v590] 任务类型 CHECK 扩展完成: %s' % result)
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
        for code, _ in NEW_TASK_KINDS:
            if ("'%s'" % code) not in sql:
                problems.append('tasks.task_kind CHECK 缺值: %s' % code)
    if _has_table(conn, 'enum_values'):
        for code, _ in NEW_TASK_KINDS:
            if not conn.execute(
                    "SELECT 1 FROM enum_values WHERE enum_type_id='task_kind' "
                    "AND code=?", (code,)).fetchone():
                problems.append('enum_values(task_kind) 缺值: %s' % code)
    if _has_table(conn, 'task_kind_profiles'):
        for code, _ in NEW_TASK_KINDS:
            if not conn.execute(
                    'SELECT 1 FROM task_kind_profiles WHERE tenant_id=? '
                    'AND kind=?', (TENANT_ID, code)).fetchone():
                problems.append('缺 task_kind_profile: %s' % code)
    if problems:
        print('[v590 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v590 verify] OK: tasks.task_kind 43 值 / 29 全渠道+电商画像')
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
    """向前兼容回滚：仅撤销 enum_values 新值，已扩展的 CHECK 保留（防丢数据）。"""
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'enum_values'):
            for code, _ in NEW_TASK_KINDS:
                conn.execute(
                    "DELETE FROM enum_values WHERE enum_type_id='task_kind' "
                    "AND code=?", (code,))
        conn.commit()
        print('[v590 rollback] 已撤销 enum_values 新值（CHECK 扩展保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def migrate_pg(data_source):
    """PG 基线 tasks.task_kind 无 CHECK 约束，跳过 SQLite 表重建，仅补种子。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    _seed_enum_values(conn)
    _seed_profiles(conn)
    return True
