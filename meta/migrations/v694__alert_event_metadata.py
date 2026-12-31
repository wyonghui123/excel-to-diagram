# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新增的表/索引（生产不执行 down migration）。
"""v694：平台统一告警元数据（PTOM S1）。

契约：docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md §14.3.2
（本文采纳版编号 v694）+ §15.2.1 / §15.2.2 / §15.3.1。

职责：
  1. 建 ``alert_events`` / ``alert_type_profiles`` 两表 + 索引（DDL 与
     generated_schema.sql 对齐；唯一差异：迁移 lint 禁 AUTOINCREMENT，
     id 用 INTEGER PRIMARY KEY；唯一约束按 T7.6 落 (tenant_id, key) 复合）。
  2. 播种 24 个 alert_type_profiles 行（ALERT_TYPE_SEEDS，§14.2.2 附录 R
     建议表；已存在则 [SKIP]，幂等）。

不迁移 tasks 数据：存量渠道告警回填属 v695（S2，spec §14.3.3）。
本迁移不建 enum_types/enum_values 行：24 值 inline enum 以
alert_event.yaml 为展示真源（§15.2.1 L1370，禁止两处手抄）。
"""

import sqlite3
from pathlib import Path
from typing import List

from meta.migrations._migration_schema import has_table, table_sql

MIGRATION_NAME = 'v694__alert_event_metadata'

# ---------------------------------------------------------------------------
# DDL：与 meta/schemas/generated_schema.sql 逐字一致（sync_schema --generate 重放）
# ---------------------------------------------------------------------------

_ALERT_EVENTS_DDL = """
CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY,
    alert_key VARCHAR(200) NOT NULL,
    alert_type VARCHAR(60) NOT NULL CHECK (alert_type IN ('atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick', 'promise_recalc', 'pickup_slot_release', 'channel_map_missing', 'channel_status_unmapped', 'channel_address_decrypt_failed', 'channel_order_exception', 'channel_stock_sync_failed', 'channel_waybill_failed', 'channel_ship_overdue', 'channel_collection_overdue', 'channel_false_shipment_risk', 'channel_invoice_upload', 'channel_privacy_number_expiry', 'channel_presale_due', 'channel_after_sale_deadline', 'channel_arbitration', 'channel_settlement_diff', 'channel_auth_expiry', 'after_sale_deadline', 'after_sale_arbitration')),
    severity VARCHAR(16) NOT NULL DEFAULT 'minor' CHECK (severity IN ('critical', 'major', 'minor', 'info')),
    status VARCHAR(16) NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'acknowledged', 'resolved', 'ignored', 'expired')),
    biz_type VARCHAR(60),
    biz_id VARCHAR(64),
    source VARCHAR(40) NOT NULL DEFAULT 'service',
    title VARCHAR(200) NOT NULL,
    summary TEXT,
    payload TEXT,
    occurrences INTEGER NOT NULL DEFAULT 1,
    reopen_count INTEGER NOT NULL DEFAULT 0,
    first_seen_at DATETIME,
    last_seen_at DATETIME,
    acknowledged_by VARCHAR(100),
    acknowledged_at DATETIME,
    resolved_by VARCHAR(100),
    resolved_at DATETIME,
    legacy_task_id VARCHAR(200),
    created_by VARCHAR(100),
    updated_by VARCHAR(100),
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, alert_key)
)
"""

_ALERT_TYPE_PROFILES_DDL = """
CREATE TABLE IF NOT EXISTS alert_type_profiles (
    id INTEGER PRIMARY KEY,
    alert_type VARCHAR(60) NOT NULL,
    severity VARCHAR(16) NOT NULL DEFAULT 'minor',
    is_action_required INTEGER NOT NULL DEFAULT 1,
    assignee_role VARCHAR(40),
    task_priority VARCHAR(8) NOT NULL DEFAULT 'P2',
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, alert_type)
)
"""

_ALERT_EVENTS_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_events_key ON alert_events(tenant_id, alert_key)",
    "CREATE INDEX IF NOT EXISTS idx_alert_events_type_status ON alert_events(alert_type, status)",
    "CREATE INDEX IF NOT EXISTS idx_alert_events_biz ON alert_events(biz_type, biz_id)",
    "CREATE INDEX IF NOT EXISTS idx_alert_events_severity ON alert_events(severity, status)",
    "CREATE INDEX IF NOT EXISTS idx_alert_events_tenant ON alert_events(tenant_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_alert_events_uid ON alert_events(uid)",
]

_ALERT_TYPE_PROFILES_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_alert_type_profiles_type ON alert_type_profiles(tenant_id, alert_type)",
    "CREATE INDEX IF NOT EXISTS idx_alert_type_profiles_severity ON alert_type_profiles(severity, is_enabled)",
    "CREATE INDEX IF NOT EXISTS idx_alert_type_profiles_tenant ON alert_type_profiles(tenant_id)",
]

# ---------------------------------------------------------------------------
# ALERT_TYPE_SEEDS：24 值冻结常量（§14.2.2 建议表；severity/is_action_required/
# assignee_role/task_priority 按 S1 初值，附录 R 待 S4 回填登记）
# (alert_type, severity, is_action_required, assignee_role, task_priority)
# ---------------------------------------------------------------------------

ALERT_TYPE_SEEDS = [
    ('atp_calibrate', 'minor', 1, 'channel_ops', 'P2'),
    ('offline_conflict', 'major', 1, 'warehouse_ops', 'P1'),
    ('channel_off_shelf', 'minor', 1, 'channel_ops', 'P2'),
    ('store_short_pick', 'major', 1, 'warehouse_ops', 'P1'),
    ('promise_recalc', 'info', 0, None, 'P3'),
    ('pickup_slot_release', 'info', 0, None, 'P3'),
    ('channel_map_missing', 'major', 1, 'channel_ops', 'P1'),
    ('channel_status_unmapped', 'major', 1, 'channel_ops', 'P1'),
    ('channel_address_decrypt_failed', 'critical', 1, 'channel_ops', 'P0'),
    ('channel_order_exception', 'major', 1, 'channel_ops', 'P1'),
    ('channel_stock_sync_failed', 'major', 1, 'channel_ops', 'P1'),
    ('channel_waybill_failed', 'major', 1, 'channel_ops', 'P1'),
    ('channel_ship_overdue', 'minor', 0, None, 'P3'),
    ('channel_collection_overdue', 'minor', 0, None, 'P3'),
    ('channel_false_shipment_risk', 'major', 1, 'channel_ops', 'P1'),
    ('channel_invoice_upload', 'major', 1, 'channel_ops', 'P1'),
    ('channel_privacy_number_expiry', 'minor', 0, None, 'P3'),
    ('channel_presale_due', 'minor', 0, None, 'P3'),
    ('channel_after_sale_deadline', 'major', 1, 'after_sale', 'P1'),
    ('channel_arbitration', 'major', 1, 'after_sale', 'P1'),
    ('channel_settlement_diff', 'major', 1, 'channel_ops', 'P1'),
    ('channel_auth_expiry', 'major', 1, 'channel_ops', 'P1'),
    ('after_sale_deadline', 'major', 1, 'after_sale', 'P1'),
    ('after_sale_arbitration', 'major', 1, 'after_sale', 'P1'),
]

_SEED_COLUMNS = ('alert_type', 'severity', 'is_action_required', 'assignee_role',
                 'task_priority', 'is_enabled')


def requires_tables() -> List[str]:
    """前置表：无（独立元数据表，不依赖 tasks/enum）。"""
    return []


def prerequisites() -> List[str]:
    """前置迁移：无。"""
    return []


def _pg_ddl(ddl: str) -> str:
    return ddl.replace(
        'id INTEGER PRIMARY KEY,', 'id BIGSERIAL PRIMARY KEY,')


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    is_pg = getattr(conn, 'is_pg_shim', False)
    conn.execute(_pg_ddl(_ALERT_EVENTS_DDL) if is_pg else _ALERT_EVENTS_DDL)
    conn.execute(_pg_ddl(_ALERT_TYPE_PROFILES_DDL) if is_pg else _ALERT_TYPE_PROFILES_DDL)
    for ddl in _ALERT_EVENTS_INDEXES + _ALERT_TYPE_PROFILES_INDEXES:
        conn.execute(ddl)
    seeded = _seed_profiles(conn)
    return {'tables': ['alert_events', 'alert_type_profiles'],
            'profiles_seeded': seeded}


def _seed_profiles(conn: sqlite3.Connection) -> int:
    """播种 alert_type_profiles（按 (tenant_id, alert_type) 判重，幂等 [SKIP]）。"""
    existing = {
        row[0] for row in conn.execute(
            'SELECT alert_type FROM alert_type_profiles WHERE tenant_id = 1')
    }
    inserted = 0
    for seed in ALERT_TYPE_SEEDS:
        alert_type = seed[0]
        if alert_type in existing:
            print('  - [SKIP] alert_type_profiles: %s 已存在' % alert_type)
            continue
        values = list(seed) + [1]
        placeholders = ', '.join('?' for _ in _SEED_COLUMNS)
        conn.execute(
            'INSERT INTO alert_type_profiles (%s) VALUES (%s)' % (
                ', '.join(_SEED_COLUMNS), placeholders),
            values)
        print('  + [SEED] alert_type_profiles: %s' % alert_type)
        inserted += 1
    return inserted


def migrate(db_path: str, skip_backup: bool = False) -> bool:
    """建两表 + 索引 + 播种 24 行 profile（单事务，幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v694] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v694] 开始: 平台统一告警元数据（alert_events / alert_type_profiles）')
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn)
        conn.commit()
        print('[v694] 迁移提交完成: %s' % result)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    problems = []
    for table in ('alert_events', 'alert_type_profiles'):
        if not has_table(conn, table):
            problems.append('缺表 %s' % table)
    if problems:
        print('[v694 verify] FAIL: ' + '；'.join(problems))
        return False
    if not getattr(conn, 'is_pg_shim', False):
        events_sql = table_sql(conn, 'alert_events') or ''
        for fragment in ("alert_key VARCHAR(200) NOT NULL",
                         "UNIQUE (tenant_id, alert_key)",
                         "reopen_count INTEGER NOT NULL DEFAULT 0"):
            if fragment not in events_sql:
                problems.append('alert_events 缺少 %r' % fragment)
        profiles_sql = table_sql(conn, 'alert_type_profiles') or ''
        if 'UNIQUE (tenant_id, alert_type)' not in profiles_sql:
            problems.append('alert_type_profiles 缺少复合唯一约束')
    dup = conn.execute(
        'SELECT alert_type, COUNT(1) FROM alert_type_profiles '
        'WHERE tenant_id = 1 GROUP BY alert_type '
        'HAVING COUNT(1) > 1').fetchall()
    if dup:
        problems.append('alert_type_profiles 存在重复: %r' % dup)
    count = conn.execute(
        'SELECT COUNT(1) FROM alert_type_profiles '
        'WHERE tenant_id = 1').fetchone()[0]
    if count != 24:
        problems.append('alert_type_profiles 应 24 行，实际 %s' % count)
    if problems:
        print('[v694 verify] FAIL: ' + '；'.join(problems))
        return False
    print('[v694 verify] OK: 两表 + 索引 + 24 行 profile')
    return True


def verify(db_path: str) -> bool:
    """断言两表结构 + 索引 + 24 行 profile 无重复。"""
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    for ddl in (
            'DROP INDEX IF EXISTS ux_alert_events_uid',
            'DROP INDEX IF EXISTS idx_alert_events_tenant',
            'DROP INDEX IF EXISTS idx_alert_events_severity',
            'DROP INDEX IF EXISTS idx_alert_events_biz',
            'DROP INDEX IF EXISTS idx_alert_events_type_status',
            'DROP INDEX IF EXISTS uq_alert_events_key',
            'DROP INDEX IF EXISTS idx_alert_type_profiles_tenant',
            'DROP INDEX IF EXISTS idx_alert_type_profiles_severity',
            'DROP INDEX IF EXISTS uq_alert_type_profiles_type',
            'DROP TABLE IF EXISTS alert_events',
            'DROP TABLE IF EXISTS alert_type_profiles'):
        conn.execute(ddl)
    return True


def rollback(db_path: str) -> bool:
    """回滚：DROP 两表（幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v694 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v694 rollback] 已删除告警两表')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


downgrade = rollback  # 兼容别名（迁移框架统一入口）


def migrate_pg(data_source):
    from meta.migrations._pg_migration_shim import run_pg_migration_conn
    return run_pg_migration_conn(data_source, migrate_conn)
