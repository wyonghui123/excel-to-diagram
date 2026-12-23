# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 结构与元数据迁移按平台既有口径直写 DDL + enum_types/enum_values +
# permissions + assignment_groups + 通用主体回填。
"""[SSC Phase 0] 通用共享服务中心内核对象迁移（v614）。

依据: docs/specs/spec-shared-service-center-object-model-2026-10-31.md §8.3 / §8.6 / §8.7
覆盖:
  1. 新增 assignment_groups 队列对象（技能/容量/派工策略/认领超时/可用性日历）；
  2. 扩展 service_catalog_items：request_mode / request_kind / source_object_type /
     default_queue_id / sla_policy / workflow_code / related_snapshot_fields；
  3. 扩展 service_requests：related_source_type / related_source_id；
  4. 扩展 expense_claims：provider_org_id / catalog_item_id（Phase 1 单据即请求 facet）；
  5. 扩展 tasks：queue_id + task_kind CHECK 增加 service_review；
  6. 泛化 sla_milestones / service_events：subject_type / subject_id 与
     agreement_level / outcome_reason_code / manual_intervention / touchless /
     idempotency_key，旧 work_order_id 回填为 subject_type='work_order'；
  7. 枚举 / 权限种子与默认目录项 EXPENSE_AUDIT。

幂等: 建表/索引 IF NOT EXISTS；扩列先探测；表重建按目标列/CHECK 判定；种子按业务键判重。
回滚: 保守回滚（清理新增表与种子；已扩展列/重建表向前兼容保留，避免丢历史数据）。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    index_sqls as _ms_index_sqls,
    sqlite_ddl_with_autoincrement as _ms_ddl,
    table_columns as _ms_table_columns,
    table_sql as _ms_table_sql,
)

TENANT_ID = 1
ENUM_TYPE_TABLE = 'enum_types'
ENUM_VALUE_TABLE = 'enum_values'
PERMISSION_TABLE = 'permissions'

NEW_TABLES: Tuple[str, ...] = ('assignment_groups',)

TABLE_DDL: Dict[str, str] = {
    'assignment_groups': """
CREATE TABLE IF NOT EXISTS assignment_groups (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    provider_org_id INTEGER NOT NULL,
    assign_policy VARCHAR(24) NOT NULL DEFAULT 'claim' CHECK (assign_policy IN ('direct', 'claim', 'round_robin', 'skill_based', 'capacity_skill', 'ai_routed')),
    required_skills TEXT,
    capacity INTEGER,
    max_open_per_assignee INTEGER,
    work_calendar_code VARCHAR(50),
    claim_timeout_seconds INTEGER NOT NULL DEFAULT 300,
    active INTEGER NOT NULL DEFAULT 1,
    description TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code),
    FOREIGN KEY (provider_org_id) REFERENCES orgs(id)
)""",
}
TABLE_DDL = _ms_ddl(TABLE_DDL)

NEW_TABLE_INDEX_SQLS: Tuple[str, ...] = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_assignment_group_code '
    'ON assignment_groups(tenant_id, code)',
    'CREATE INDEX IF NOT EXISTS idx_assignment_group_provider '
    'ON assignment_groups(provider_org_id)',
    'CREATE INDEX IF NOT EXISTS idx_assignment_group_active '
    'ON assignment_groups(active)',
    'CREATE INDEX IF NOT EXISTS idx_assignment_groups_name '
    'ON assignment_groups(name)',
    'CREATE INDEX IF NOT EXISTS idx_assignment_groups_tenant '
    'ON assignment_groups(tenant_id)',
    'CREATE UNIQUE INDEX IF NOT EXISTS ux_assignment_groups_uid '
    'ON assignment_groups(uid)',
)

#: (table, column, column_ddl) 幂等扩列
EXTEND_COLUMNS: Tuple[Tuple[str, str, str], ...] = (
    ('service_catalog_items', 'request_mode',
     "VARCHAR(24) NOT NULL DEFAULT 'service_request' "
     "CHECK (request_mode IN ('service_request', 'business_document'))"),
    ('service_catalog_items', 'request_kind',
     "VARCHAR(16) NOT NULL DEFAULT 'service' "
     "CHECK (request_kind IN ('service', 'inquiry', 'exception'))"),
    ('service_catalog_items', 'source_object_type', 'VARCHAR(80)'),
    ('service_catalog_items', 'default_queue_id', 'INTEGER'),
    ('service_catalog_items', 'sla_policy', 'TEXT'),
    ('service_catalog_items', 'workflow_code', 'VARCHAR(80)'),
    ('service_catalog_items', 'related_snapshot_fields', 'TEXT'),
    ('service_requests', 'related_source_type', 'VARCHAR(80)'),
    ('service_requests', 'related_source_id', 'INTEGER'),
    ('expense_claims', 'provider_org_id', 'INTEGER'),
    ('expense_claims', 'catalog_item_id', 'INTEGER'),
)

#: 依赖扩列/重建后的索引
ALTERED_INDEX_SQLS: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_provider_org '
    'ON expense_claims(provider_org_id)',
    'CREATE INDEX IF NOT EXISTS idx_expense_claim_catalog_item '
    'ON expense_claims(catalog_item_id)',
    'CREATE INDEX IF NOT EXISTS idx_service_catalog_item_queue '
    'ON service_catalog_items(default_queue_id)',
    'CREATE INDEX IF NOT EXISTS idx_service_catalog_item_mode_kind '
    'ON service_catalog_items(request_mode, request_kind)',
    'CREATE INDEX IF NOT EXISTS idx_service_request_related_source '
    'ON service_requests(related_source_type, related_source_id)',
    'CREATE INDEX IF NOT EXISTS idx_tasks_queue_status '
    'ON tasks(queue_id, status)',
)

NEW_TASK_INDEX_SQLS: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_tasks_queue_status '
    'ON tasks(queue_id, status)',
)

NEW_SLA_INDEX_SQLS: Tuple[str, ...] = (
    'CREATE UNIQUE INDEX IF NOT EXISTS uq_sla_milestone_subject '
    'ON sla_milestones(tenant_id, subject_type, subject_id, milestone_type, '
    'agreement_level)',
    'CREATE INDEX IF NOT EXISTS idx_sla_milestone_subject '
    'ON sla_milestones(subject_type, subject_id)',
)

NEW_EVENT_INDEX_SQLS: Tuple[str, ...] = (
    'CREATE INDEX IF NOT EXISTS idx_service_event_subject '
    'ON service_events(subject_type, subject_id, occurred_at)',
    'CREATE UNIQUE INDEX IF NOT EXISTS uidx_service_event_idempotency '
    'ON service_events(tenant_id, idempotency_key)',
)

TASK_KINDS: Tuple[str, ...] = (
    'wms_pick', 'wms_putaway', 'wms_replenish', 'wms_move', 'wms_stage',
    'wms_pack', 'production_operation', 'vas_operation', 'wms_inspection',
    'wms_count', 'acceptance', 'data_collection', 'service_visit',
    'asset_operation', 'store_pick', 'store_pack', 'store_handover',
    'pickup_verify', 'return_inspect', 'replenish', 'curbside_checkin',
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf',
    'store_short_pick', 'promise_recalc', 'pickup_slot_release',
    'channel_map_missing', 'channel_status_unmapped',
    'channel_address_decrypt_failed', 'channel_order_exception',
    'channel_stock_sync_failed', 'channel_waybill_failed',
    'channel_ship_overdue', 'channel_collection_overdue',
    'channel_false_shipment_risk', 'channel_invoice_upload',
    'channel_privacy_number_expiry', 'channel_presale_due',
    'channel_after_sale_deadline', 'channel_arbitration',
    'channel_settlement_diff', 'channel_auth_expiry', 'SELF_EVAL',
    'MANAGER_EVAL', 'PARTICIPANT_FEEDBACK', 'EMPLOYEE_ACK', 'APPROVAL',
    'service_review',
)

TASK_KIND_CHECK = ', '.join("'%s'" % code for code in TASK_KINDS)

TASK_DDL = """
CREATE TABLE IF NOT EXISTS tasks (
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
    queue_id INTEGER,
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
)""".format(kinds=TASK_KIND_CHECK)

SLA_DDL = """
CREATE TABLE IF NOT EXISTS sla_milestones (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER,
    subject_type VARCHAR(40),
    subject_id VARCHAR(200),
    agreement_level VARCHAR(8) NOT NULL DEFAULT 'SLA' CHECK (agreement_level IN ('SLA', 'OLA', 'UC')),
    project_id INTEGER,
    milestone_type VARCHAR(20) NOT NULL CHECK (milestone_type IN ('first_response', 'resolution')),
    state VARCHAR(200) NOT NULL DEFAULT 'Pending' CHECK (state IN ('Pending', 'Running', 'Paused', 'Warned', 'Met', 'Breached')),
    due_at DATETIME,
    warn_at DATETIME,
    started_at DATETIME,
    paused_total_minutes INTEGER NOT NULL DEFAULT 0,
    completed_at DATETIME,
    warned_at DATETIME,
    breached_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id)
)"""

SERVICE_EVENT_DDL = """
CREATE TABLE IF NOT EXISTS service_events (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER,
    subject_type VARCHAR(40),
    subject_id VARCHAR(200),
    outcome_reason_code VARCHAR(64),
    manual_intervention INTEGER,
    touchless INTEGER,
    idempotency_key VARCHAR(160),
    event_type VARCHAR(32) NOT NULL CHECK (event_type IN ('create', 'accept', 'start', 'hold', 'resume', 'resolve', 'close', 'cancel', 'sla_trace', 'open', 'escalate', 'qa_result', 'rectified', 'auto_resolve', 'wo.material_shortage', 'permit_bypassed', 'wo.budget_warn')),
    occurred_at DATETIME NOT NULL,
    actor VARCHAR(100),
    payload TEXT,
    note VARCHAR(500),
    dedupe_key VARCHAR(128),
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY (work_order_id) REFERENCES work_orders(id)
)"""

SLA_DDL = _ms_ddl(SLA_DDL)
SERVICE_EVENT_DDL = _ms_ddl(SERVICE_EVENT_DDL)

NEW_ENUMS: Tuple[Tuple[str, str, Tuple[Tuple[str, str, str], ...]], ...] = (
    ('service_catalog_request_mode', '服务目录请求模式', (
        ('service_request', '服务请求单', 'Service Request'),
        ('business_document', '业务单据即请求', 'Business Document'),
    )),
    ('service_catalog_request_kind', '服务目录请求类别', (
        ('service', '服务', 'Service'),
        ('inquiry', '问询', 'Inquiry'),
        ('exception', '异常处理', 'Exception'),
    )),
    ('sla_agreement_level', 'SLA 契约层级', (
        ('SLA', '服务级别协议', 'SLA'),
        ('OLA', '运营级别协议', 'OLA'),
        ('UC', '供应商合同', 'UC'),
    )),
    ('assignment_assign_policy', '队列派工策略', (
        ('direct', '直接指派', 'Direct'),
        ('claim', '认领', 'Claim'),
        ('round_robin', '轮询', 'Round Robin'),
        ('skill_based', '技能匹配', 'Skill Based'),
        ('capacity_skill', '容量+技能推送', 'Capacity Skill'),
        ('ai_routed', 'AI 辅助路由', 'AI Routed'),
    )),
)

TASK_KIND_ENUMS: Tuple[Tuple[str, str, Tuple[Tuple[str, str, str], ...]], ...] = (
    ('task_kind', '任务类型', (
        ('service_review', '共享服务审核', 'Service Review'),
    )),
)

PERMISSION_SEED: Tuple[Tuple[str, str], ...] = (
    ('shared_service_catalog:read', '服务目录查看'),
    ('shared_service_catalog:manage', '服务目录管理'),
    ('shared_service_queue:read', '派工队列查看'),
    ('shared_service_queue:manage', '派工队列管理'),
    ('shared_service_task:read', '共享服务任务查看'),
    ('shared_service_task:claim', '共享服务任务认领'),
    ('shared_service_task:dispatch', '共享服务任务派工'),
    ('shared_service_task:close', '共享服务任务关闭'),
)
PERMISSION_CODES: Tuple[str, ...] = tuple(code for code, _name in PERMISSION_SEED)

EXPENSE_AUDIT_CATALOG: Dict[str, Any] = {
    'code': 'EXPENSE_AUDIT',
    'name': '费用报销审核',
    'status': 'active',
    'default_priority': 'medium',
    'requires_approval': 0,
    'request_mode': 'business_document',
    'request_kind': 'service',
    'source_object_type': 'expense_claim',
    'sla_policy': '{"SLA": {"first_response_minutes": 60, '
                  '"first_response_warn_minutes": 10, '
                  '"resolution_minutes": 480, '
                  '"resolution_warn_minutes": 60}}',
    'description': '费控报销单审计目录项（单据即请求；SSC 通用内核路由/开单）',
}


# ── helpers ────────────────────────────────────────────────────────────────
def _has_table(conn, name: str) -> bool:
    return _ms_has_table(conn, name)


def _columns(conn, table: str) -> set:
    try:
        return set(_ms_table_columns(conn, table))
    except Exception:  # noqa: BLE001
        return set()


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _create_tables(conn) -> None:
    if not _has_table(conn, 'assignment_groups'):
        conn.execute(TABLE_DDL['assignment_groups'])
    for statement in NEW_TABLE_INDEX_SQLS:
        if _has_table(conn, 'assignment_groups'):
            conn.execute(statement)


def _extend_columns(conn) -> None:
    for table, column, col_type in EXTEND_COLUMNS:
        if not _has_table(conn, table):
            continue
        if column in _columns(conn, table):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, col_type))


def _create_altered_indexes(conn) -> None:
    for statement in ALTERED_INDEX_SQLS:
        table = statement.split(' ON ', 1)[1].split('(', 1)[0].strip()
        if not _has_table(conn, table):
            continue
        if table == 'tasks' and 'queue_id' not in _columns(conn, 'tasks'):
            continue
        conn.execute(statement)


def _rebuild_table(conn, table: str, new_ddl: str,
                   backfill_sqls: Tuple[str, ...] = ()) -> bool:
    indexes = _ms_index_sqls(conn, table)
    old = '%s_v614_old' % table
    prev_legacy = conn.execute('PRAGMA legacy_alter_table').fetchone()[0]
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        conn.execute('DROP TABLE IF EXISTS %s' % old)
        conn.execute('ALTER TABLE %s RENAME TO %s' % (table, old))
        conn.execute(new_ddl)
        new_cols = _columns(conn, table)
        old_cols = [col for col in _ms_table_columns(conn, old) if col in new_cols]
        if old_cols:
            cols_sql = ', '.join('"%s"' % col for col in old_cols)
            conn.execute('INSERT INTO %s (%s) SELECT %s FROM %s'
                         % (table, cols_sql, cols_sql, old))
        for sql_text in backfill_sqls:
            conn.execute(sql_text)
        conn.execute('DROP TABLE %s' % old)
    finally:
        conn.execute('PRAGMA legacy_alter_table = %d' % int(prev_legacy))
    for index_sql in indexes:
        conn.execute(index_sql)
    return True


def _rebuild_tasks(conn) -> bool:
    if not _has_table(conn, 'tasks'):
        return False
    sql = _ms_table_sql(conn, 'tasks')
    cols = _columns(conn, 'tasks')
    if 'queue_id' in cols and "'service_review'" in sql:
        return False
    _rebuild_table(conn, 'tasks', TASK_DDL)
    for statement in NEW_TASK_INDEX_SQLS:
        conn.execute(statement)
    return True


def _rebuild_sla_milestones(conn) -> bool:
    if not _has_table(conn, 'sla_milestones'):
        return False
    sql = _ms_table_sql(conn, 'sla_milestones')
    cols = _columns(conn, 'sla_milestones')
    if ('subject_type' in cols and 'agreement_level' in cols
            and 'work_order_id INTEGER NOT NULL' not in sql):
        return False
    _rebuild_table(
        conn, 'sla_milestones', SLA_DDL,
        backfill_sqls=(
            "UPDATE sla_milestones SET subject_type='work_order', "
            "subject_id=work_order_id "
            "WHERE work_order_id IS NOT NULL AND subject_id IS NULL",
        ))
    for statement in NEW_SLA_INDEX_SQLS:
        conn.execute(statement)
    return True


def _rebuild_service_events(conn) -> bool:
    if not _has_table(conn, 'service_events'):
        return False
    sql = _ms_table_sql(conn, 'service_events')
    cols = _columns(conn, 'service_events')
    if ('subject_type' in cols and 'idempotency_key' in cols
            and "'open'" in sql and 'work_order_id INTEGER NOT NULL' not in sql):
        return False
    _rebuild_table(
        conn, 'service_events', SERVICE_EVENT_DDL,
        backfill_sqls=(
            "UPDATE service_events SET subject_type='work_order', "
            "subject_id=work_order_id "
            "WHERE work_order_id IS NOT NULL AND subject_id IS NULL",
        ))
    for statement in NEW_EVENT_INDEX_SQLS:
        conn.execute(statement)
    return True


def _backfill_subjects(conn) -> None:
    """幂等回填旧 work_order 主体（PG 基线路径同样复用）。"""
    if _has_table(conn, 'sla_milestones'):
        cols = _columns(conn, 'sla_milestones')
        if 'subject_type' in cols and 'subject_id' in cols:
            conn.execute(
                "UPDATE sla_milestones SET subject_type='work_order', "
                "subject_id=work_order_id "
                "WHERE work_order_id IS NOT NULL AND subject_id IS NULL")
    if _has_table(conn, 'service_events'):
        cols = _columns(conn, 'service_events')
        if 'subject_type' in cols and 'subject_id' in cols:
            conn.execute(
                "UPDATE service_events SET subject_type='work_order', "
                "subject_id=work_order_id "
                "WHERE work_order_id IS NOT NULL AND subject_id IS NULL")


def _do_seeds(conn) -> None:
    from meta.migrations import _seed_helper as seed
    seed.ensure_enum_types(conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    seed.ensure_enum_types(conn, TASK_KIND_ENUMS,
                           enum_type_table=ENUM_TYPE_TABLE,
                           enum_value_table=ENUM_VALUE_TABLE)
    seed.ensure_permissions(conn, PERMISSION_SEED, table=PERMISSION_TABLE)


def _seed_expense_audit_catalog(conn) -> None:
    if not _has_table(conn, 'service_catalog_items'):
        return
    exists = conn.execute(
        'SELECT 1 FROM service_catalog_items WHERE tenant_id=? AND code=?',
        (TENANT_ID, EXPENSE_AUDIT_CATALOG['code'])).fetchone()
    if exists:
        return
    available = _columns(conn, 'service_catalog_items')
    row = dict(EXPENSE_AUDIT_CATALOG)
    row.update({
        'tenant_id': TENANT_ID,
        'created_at': _now(),
        'updated_at': _now(),
    })
    keys = [key for key in row if key in available]
    conn.execute(
        'INSERT INTO service_catalog_items (%s) VALUES (%s)'
        % (', '.join(keys), ', '.join('?' for _ in keys)),
        [row[key] for key in keys])


def migrate_conn(conn) -> bool:
    """在已打开连接上建表/扩列/重建/回填/种子（事务由调用方控制）。"""
    _create_tables(conn)
    _extend_columns(conn)
    _rebuild_tasks(conn)
    _rebuild_sla_milestones(conn)
    _rebuild_service_events(conn)
    _backfill_subjects(conn)
    _create_altered_indexes(conn)
    _do_seeds(conn)
    _seed_expense_audit_catalog(conn)
    return True


def migrate(db_path, skip_backup=False) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v614] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v614] 开始: 通用共享服务中心 Phase 0 对象/迁移')
        conn.execute('BEGIN IMMEDIATE')
        migrate_conn(conn)
        conn.commit()
        print('[v614] 迁移提交完成')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return True


def migrate_pg(data_source) -> bool:
    """PG 基线已含目标表结构；只执行回填与种子（不重建表）。"""
    from meta.migrations._pg_migration_shim import PgMigrationConn
    conn = PgMigrationConn(data_source)
    _backfill_subjects(conn)
    _do_seeds(conn)
    _seed_expense_audit_catalog(conn)
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        problems: List[str] = []
        if not _has_table(conn, 'assignment_groups'):
            problems.append('缺表: assignment_groups')
        if _has_table(conn, 'service_catalog_items'):
            cols = _columns(conn, 'service_catalog_items')
            for col in ('request_mode', 'request_kind', 'source_object_type',
                        'default_queue_id', 'sla_policy', 'workflow_code',
                        'related_snapshot_fields'):
                if col not in cols:
                    problems.append('service_catalog_items 缺列: %s' % col)
        if _has_table(conn, 'service_requests'):
            cols = _columns(conn, 'service_requests')
            for col in ('related_source_type', 'related_source_id'):
                if col not in cols:
                    problems.append('service_requests 缺列: %s' % col)
        if _has_table(conn, 'expense_claims'):
            cols = _columns(conn, 'expense_claims')
            for col in ('provider_org_id', 'catalog_item_id'):
                if col not in cols:
                    problems.append('expense_claims 缺列: %s' % col)
        if _has_table(conn, 'tasks'):
            cols = _columns(conn, 'tasks')
            if 'queue_id' not in cols:
                problems.append('tasks 缺列: queue_id')
            if "'service_review'" not in _ms_table_sql(conn, 'tasks'):
                problems.append('tasks.task_kind CHECK 缺值: service_review')
        if _has_table(conn, 'sla_milestones'):
            cols = _columns(conn, 'sla_milestones')
            for col in ('subject_type', 'subject_id', 'agreement_level'):
                if col not in cols:
                    problems.append('sla_milestones 缺列: %s' % col)
            if cols and 'subject_type' in cols:
                row = conn.execute(
                    "SELECT COUNT(*) FROM sla_milestones WHERE work_order_id "
                    "IS NOT NULL AND subject_id IS NULL").fetchone()
                if row and int(row[0]) > 0:
                    problems.append('sla_milestones 旧工单主体未回填: %d' % int(row[0]))
        if _has_table(conn, 'service_events'):
            cols = _columns(conn, 'service_events')
            for col in ('subject_type', 'subject_id', 'outcome_reason_code',
                        'manual_intervention', 'touchless', 'idempotency_key'):
                if col not in cols:
                    problems.append('service_events 缺列: %s' % col)
            if cols and 'subject_type' in cols:
                row = conn.execute(
                    "SELECT COUNT(*) FROM service_events WHERE work_order_id "
                    "IS NOT NULL AND subject_id IS NULL").fetchone()
                if row and int(row[0]) > 0:
                    problems.append('service_events 旧工单主体未回填: %d' % int(row[0]))
        from meta.migrations import _seed_helper as seed
        problems.extend(seed.verify_enum_types(
            conn, NEW_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
            enum_value_table=ENUM_VALUE_TABLE))
        problems.extend(seed.verify_enum_types(
            conn, TASK_KIND_ENUMS, enum_type_table=ENUM_TYPE_TABLE,
            enum_value_table=ENUM_VALUE_TABLE))
        problems.extend(seed.verify_permissions(
            conn, PERMISSION_CODES, table=PERMISSION_TABLE))
        if problems:
            print('[v614 verify] 失败:')
            for item in problems:
                print('  ! %s' % item)
            return False
        print('[v614 verify] 通过')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v614 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        if _has_table(conn, 'assignment_groups'):
            count = conn.execute(
                'SELECT COUNT(*) FROM assignment_groups').fetchone()[0]
            if int(count) > 0:
                print('[v614 rollback] 拒绝: assignment_groups 非空')
                return False
        conn.execute('BEGIN IMMEDIATE')
        if _has_table(conn, 'assignment_groups'):
            for statement in reversed(NEW_TABLE_INDEX_SQLS):
                try:
                    name = statement.split('INDEX IF NOT EXISTS ', 1)[1].split(' ON ', 1)[0].strip()
                    conn.execute('DROP INDEX IF EXISTS %s' % name)
                except Exception:  # noqa: BLE001
                    pass
            conn.execute('DROP TABLE IF EXISTS assignment_groups')
        from meta.migrations import _seed_helper as seed
        seed.delete_permissions(conn, PERMISSION_CODES, table=PERMISSION_TABLE)
        if _has_table(conn, ENUM_VALUE_TABLE):
            conn.execute(
                "DELETE FROM enum_values WHERE enum_type_id='task_kind' "
                "AND code='service_review'")
        seed.delete_enum_types(conn, NEW_ENUMS,
                               enum_type_table=ENUM_TYPE_TABLE,
                               enum_value_table=ENUM_VALUE_TABLE)
        if _has_table(conn, 'service_catalog_items'):
            conn.execute(
                'DELETE FROM service_catalog_items WHERE tenant_id=? AND code=?',
                (TENANT_ID, EXPENSE_AUDIT_CATALOG['code']))
        conn.commit()
        print('[v614 rollback] 完成（扩展列/重建表向前兼容保留）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
