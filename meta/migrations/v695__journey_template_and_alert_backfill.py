# -*- coding: utf-8 -*-
# [ALLOW_DESTRUCTIVE] rollback 仅用于测试/开发库回退本迁移新增的表（journey_template_items）与回填的 alert_events；生产不执行 down migration。
"""v695：旅程模板项建表/种子 + 存量渠道告警回填（PTOM S2 / MM-05 + MM-06）。

契约：docs/specs/spec-platform-task-case-workflow-model-2026-12-24.md §15.3.2。

职责：
  部分 A（MM-05 模板种子）
    1. 建 ``journey_template_items`` 表 + 3 索引（DDL 与 generated_schema.sql 对齐；
       唯一差异：迁移 lint 禁 AUTOINCREMENT，id 用 INTEGER PRIMARY KEY）。
    2. 播种 9 项模板（JOURNEY_TEMPLATE_SEEDS，来源 employee_lifecycle_support
       .JOURNEY_TEMPLATES 现值一次性搬迁；task_name 不入库，按码表 label 取）。
       mobility 无模板行（显式空模板，见 meta/core/journey_template.JOURNEY_EMPTY_TYPES）。
  部分 B（MM-06 存量回填，逐行幂等）
    1. 读 ``tasks WHERE task_kind IN (24 值)``（LEGACY_CHANNEL_ALERT_KINDS）。
    2. 逐行 ``INSERT INTO alert_events``（alert_key=tasks.id，source='backfill'，
       legacy_task_id=tasks.id）；``(tenant_id, alert_key)`` 已存在则 [SKIP]。
    3. 状态映射：pending/ready/claimed/in_progress/blocked/waiting_approval → open；
       done → resolved；failed/cancelled/skipped/dead → ignored；
       原状态写入 payload.legacy_status。
    4. ``UPDATE task_kind_profiles SET is_enabled=0 WHERE kind IN (24 值)``。
    5. 不改 tasks 任何行/列。

rollback：删 alert_events WHERE source='backfill'；恢复 task_kind_profiles 24 行
is_enabled=1；DROP journey_template_items；幂等 no-op 重放。
"""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List

from meta.migrations._migration_schema import has_table, table_sql

MIGRATION_NAME = 'v695__journey_template_and_alert_backfill'

# ---------------------------------------------------------------------------
# 常量：与 spec §14.2.1 / §15.2.3 对齐的冻结清单
# ---------------------------------------------------------------------------

#: 24 个渠道/门店/售后告警 task_kind（唯一真源 alert_event.yaml alert_type enum；
#: 本常量仅本迁移与迁移测试引用）
LEGACY_CHANNEL_ALERT_KINDS = (
    'atp_calibrate', 'offline_conflict', 'channel_off_shelf', 'store_short_pick',
    'promise_recalc', 'pickup_slot_release', 'channel_map_missing',
    'channel_status_unmapped', 'channel_address_decrypt_failed',
    'channel_order_exception', 'channel_stock_sync_failed',
    'channel_waybill_failed', 'channel_ship_overdue',
    'channel_collection_overdue', 'channel_false_shipment_risk',
    'channel_invoice_upload', 'channel_privacy_number_expiry',
    'channel_presale_due', 'channel_after_sale_deadline',
    'channel_arbitration', 'channel_settlement_diff', 'channel_auth_expiry',
    'after_sale_deadline', 'after_sale_arbitration',
)

#: 冻结模板种子（来源 employee_lifecycle_support.JOURNEY_TEMPLATES 现值；
#: 与 meta/core/journey_template.TEMPLATE_SEEDS 一致，迁移测试断言不漂移）
#: (journey_type, task_code, assignee_role, due_days, is_blocking, sort_order)
JOURNEY_TEMPLATE_SEEDS = (
    ('onboarding', 'qualification_archive', 'hr', 0, 0, 10),
    ('onboarding', 'account_provision', 'it', 1, 0, 20),
    ('onboarding', 'other', 'manager', 7, 0, 30),
    ('transfer', 'knowledge_transfer', 'manager', 0, 0, 10),
    ('transfer', 'account_provision', 'it', 0, 0, 20),
    ('transfer', 'settlement', 'hr', 0, 0, 30),
    ('offboarding', 'asset_return', 'it', 0, 1, 10),
    ('offboarding', 'access_revoke', 'it', 0, 1, 20),
    ('offboarding', 'settlement', 'hr', 0, 0, 30),
)

#: 状态映射（§15.3.2 部分 B 第 3 步）
_OPEN_LEGACY_STATUSES = frozenset({
    'pending', 'ready', 'claimed', 'in_progress', 'blocked', 'waiting_approval',
})
_RESOLVED_LEGACY_STATUSES = frozenset({'done'})
_IGNORED_LEGACY_STATUSES = frozenset({
    'failed', 'cancelled', 'skipped', 'dead',
})

# ---------------------------------------------------------------------------
# DDL：与 meta/schemas/generated_schema.sql 对齐（sync_schema --generate 重放）
# ---------------------------------------------------------------------------

_JOURNEY_TEMPLATE_ITEMS_DDL = """
CREATE TABLE IF NOT EXISTS journey_template_items (
    id INTEGER PRIMARY KEY,
    journey_type VARCHAR(20) NOT NULL CHECK (journey_type IN ('onboarding', 'offboarding', 'transfer', 'mobility')),
    task_code VARCHAR(64) NOT NULL CHECK (task_code IN ('account_provision', 'asset_issue', 'asset_return', 'access_revoke', 'training', 'knowledge_transfer', 'settlement', 'qualification_archive', 'other')),
    assignee_role VARCHAR(40),
    due_days INTEGER,
    is_blocking INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 10,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL,
    tenant_id INTEGER NOT NULL DEFAULT 1
)
"""

_JOURNEY_TEMPLATE_ITEMS_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_journey_template_item "
    "ON journey_template_items(tenant_id, journey_type, task_code)",
    "CREATE INDEX IF NOT EXISTS idx_journey_template_type "
    "ON journey_template_items(journey_type, is_enabled, sort_order)",
    "CREATE INDEX IF NOT EXISTS idx_journey_template_items_tenant "
    "ON journey_template_items(tenant_id)",
]


def requires_tables() -> List[str]:
    """前置表：本迁移建 journey_template_items；回填读 tasks/alert_events/
    task_kind_profiles/alert_type_profiles（缺表时对应部分静默跳过）。"""
    return ['tasks', 'alert_events', 'task_kind_profiles']


def prerequisites() -> List[str]:
    """前置迁移：v694（建 alert_events / alert_type_profiles）。"""
    return ['v694__alert_event_metadata']


def _now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(
        sep=' ', timespec='seconds')


def _in_clause(values) -> str:
    return ', '.join('?' for _ in values)


# ---------------------------------------------------------------------------
# 部分 A：journey_template_items 建表 + 模板种子
# ---------------------------------------------------------------------------

def _seed_templates(conn, now: str) -> int:
    existing = {
        (row[0], row[1]) for row in conn.execute(
            'SELECT journey_type, task_code FROM journey_template_items '
            'WHERE tenant_id = 1')
    }
    inserted = 0
    for jtype, code, role, due_days, blocking, sort_order in JOURNEY_TEMPLATE_SEEDS:
        if (jtype, code) in existing:
            print('  - [SKIP] journey_template_items: %s/%s 已存在' % (jtype, code))
            continue
        conn.execute(
            'INSERT INTO journey_template_items (journey_type, task_code, '
            'assignee_role, due_days, is_blocking, sort_order, is_enabled, '
            'created_at, tenant_id) VALUES (?, ?, ?, ?, ?, ?, 1, ?, 1)',
            (jtype, code, role, due_days, blocking, sort_order, now))
        print('  + [SEED] journey_template_items: %s/%s' % (jtype, code))
        inserted += 1
    return inserted


# ---------------------------------------------------------------------------
# 部分 B：存量渠道告警回填 + profile 停用
# ---------------------------------------------------------------------------

def _map_legacy_status(status: str) -> str:
    text = str(status or '').strip().lower()
    if text in _RESOLVED_LEGACY_STATUSES:
        return 'resolved'
    if text in _IGNORED_LEGACY_STATUSES:
        return 'ignored'
    if text in _OPEN_LEGACY_STATUSES:
        return 'open'
    return 'open'


def _parse_inputs(raw) -> object:
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return parsed if isinstance(parsed, (dict, list)) else {}


def _profile_severity_map(conn) -> Dict[tuple, str]:
    """(tenant_id, alert_type) -> severity 默认值（alert_type_profiles 24 行）。"""
    if not has_table(conn, 'alert_type_profiles'):
        return {}
    try:
        rows = conn.execute(
            'SELECT tenant_id, alert_type, severity FROM alert_type_profiles'
        ).fetchall()
    except Exception:  # noqa: BLE001 - 精简夹具缺列时回退 minor
        return {}
    return {(row[0], row[1]): row[2] for row in rows}


def _backfill_alert_events(conn, now: str) -> int:
    if not has_table(conn, 'tasks') or not has_table(conn, 'alert_events'):
        print('[v695] tasks 或 alert_events 不存在，跳过存量告警回填')
        return 0
    placeholders = _in_clause(LEGACY_CHANNEL_ALERT_KINDS)
    rows = conn.execute(
        'SELECT id, code, title, description, status, priority, inputs, '
        'task_kind, origin_key, created_at, tenant_id FROM tasks '
        'WHERE task_kind IN (%s) ORDER BY id' % placeholders,
        LEGACY_CHANNEL_ALERT_KINDS).fetchall()
    severity_map = _profile_severity_map(conn)
    inserted = 0
    for (task_id, code, title, description, status, priority, inputs_raw,
         task_kind, origin_key, created_at, tenant_id) in rows:
        tenant = int(tenant_id or 1)
        exists = conn.execute(
            'SELECT 1 FROM alert_events WHERE tenant_id = ? AND alert_key = ?',
            (tenant, task_id)).fetchone()
        if exists:
            print('  - [SKIP] alert_events backfill: %s 已存在' % task_id)
            continue
        inputs = _parse_inputs(inputs_raw)
        biz_type = biz_id = None
        if isinstance(inputs, dict):
            biz_type = inputs.get('biz_type')
            biz_id = inputs.get('biz_id')
        payload = {
            'legacy_inputs': inputs,
            'legacy_status': status,
            'legacy_priority': priority,
            'legacy_code': code,
            'legacy_origin_key': origin_key,
        }
        severity = severity_map.get((tenant, task_kind)) or 'minor'
        conn.execute(
            'INSERT INTO alert_events (alert_key, alert_type, severity, status, '
            'biz_type, biz_id, source, title, summary, payload, occurrences, '
            'reopen_count, first_seen_at, last_seen_at, legacy_task_id, '
            'created_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, ?)',
            (task_id, task_kind, severity, _map_legacy_status(status),
             str(biz_type) if biz_type is not None else None,
             str(biz_id) if biz_id is not None else None,
             'backfill', str(title or task_id), description,
             json.dumps(payload, ensure_ascii=False),
             created_at or now, now, task_id, now, tenant))
        inserted += 1
    print('[v695] 存量告警回填: 扫描 tasks=%d 行，新增 alert_events=%d 行'
          % (len(rows), inserted))
    return inserted


def _disable_legacy_profiles(conn) -> int:
    if not has_table(conn, 'task_kind_profiles'):
        print('[v695] task_kind_profiles 不存在，跳过 profile 停用')
        return 0
    placeholders = _in_clause(LEGACY_CHANNEL_ALERT_KINDS)
    cur = conn.execute(
        'UPDATE task_kind_profiles SET is_enabled = 0 '
        'WHERE kind IN (%s) AND is_enabled <> 0' % placeholders,
        LEGACY_CHANNEL_ALERT_KINDS)
    count = cur.rowcount or 0
    print('[v695] task_kind_profiles 停用 24 渠道告警 kind: %d 行' % count)
    return count


def _ddl_for(conn, ddl: str) -> str:
    if getattr(conn, 'is_pg_shim', False):
        return ddl.replace(
            'id INTEGER PRIMARY KEY,', 'id BIGSERIAL PRIMARY KEY,')
    return ddl


def migrate_conn(conn):
    """在已打开连接上执行（内存库 / PG shim / 测试用；事务由调用方控制）。"""
    now = _now()
    conn.execute(_ddl_for(conn, _JOURNEY_TEMPLATE_ITEMS_DDL))
    for ddl in _JOURNEY_TEMPLATE_ITEMS_INDEXES:
        conn.execute(ddl)
    seeded = _seed_templates(conn, now)
    backfilled = _backfill_alert_events(conn, now)
    disabled = _disable_legacy_profiles(conn)
    return {'tables': ['journey_template_items'],
            'templates_seeded': seeded,
            'alert_events_backfilled': backfilled,
            'profiles_disabled': disabled}


def migrate(db_path: str, skip_backup: bool = False) -> bool:
    """部分 A（建表 + 模板种子）+ 部分 B（回填 + profile 停用），单事务幂等。"""
    path = Path(db_path)
    if not path.exists():
        print('[v695] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v695] 开始: journey_template_items 种子 + 存量渠道告警回填')
        conn.execute('BEGIN IMMEDIATE')
        result = migrate_conn(conn)
        conn.commit()
        print('[v695] 迁移提交完成: %s' % result)
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def rollback_conn(conn) -> bool:
    if has_table(conn, 'alert_events'):
        conn.execute(
            "DELETE FROM alert_events WHERE source = 'backfill'")
    if has_table(conn, 'task_kind_profiles'):
        placeholders = _in_clause(LEGACY_CHANNEL_ALERT_KINDS)
        conn.execute(
            'UPDATE task_kind_profiles SET is_enabled = 1 '
            'WHERE kind IN (%s)' % placeholders,
            LEGACY_CHANNEL_ALERT_KINDS)
    for ddl in (
            'DROP INDEX IF EXISTS idx_journey_template_items_tenant',
            'DROP INDEX IF EXISTS idx_journey_template_type',
            'DROP INDEX IF EXISTS uq_journey_template_item',
            'DROP TABLE IF EXISTS journey_template_items'):
        conn.execute(ddl)
    return True


def rollback(db_path: str) -> bool:
    """回滚：删回填告警 → 恢复 profile 启用 → 删 journey_template_items（幂等）。"""
    path = Path(db_path)
    if not path.exists():
        print('[v695 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        conn.execute('BEGIN IMMEDIATE')
        rollback_conn(conn)
        conn.commit()
        print('[v695 rollback] 已删除回填告警与 journey_template_items，恢复 profile 启用')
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


def verify(db_path: str) -> bool:
    """断言模板种子与存量回填结果（§15.3.2 verify 五条）。"""
    path = Path(db_path)
    if not path.exists():
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return verify_conn(conn)
    finally:
        conn.close()


def verify_conn(conn) -> bool:
    if True:
        problems: List[str] = []
        if not has_table(conn, 'journey_template_items'):
            problems.append('缺表 journey_template_items')
        else:
            by_type = dict(conn.execute(
                'SELECT journey_type, COUNT(1) FROM journey_template_items '
                'WHERE tenant_id = 1 GROUP BY journey_type').fetchall())
            for jtype, expected in (('onboarding', 3), ('transfer', 3),
                                    ('offboarding', 3)):
                if by_type.get(jtype, 0) != expected:
                    problems.append('模板 %s 应 %d 项，实际 %s'
                                    % (jtype, expected, by_type.get(jtype, 0)))
            if by_type.get('mobility', 0) != 0:
                problems.append('mobility 应为空模板')
            blocking = {
                row[0] for row in conn.execute(
                    'SELECT task_code FROM journey_template_items '
                    "WHERE journey_type = 'offboarding' AND is_blocking = 1"
                ).fetchall()}
            if blocking != {'asset_return', 'access_revoke'}:
                problems.append('offboarding 阻断项应为 asset_return/access_revoke，'
                                '实际 %r' % sorted(blocking))
        if has_table(conn, 'tasks') and has_table(conn, 'alert_events'):
            placeholders = _in_clause(LEGACY_CHANNEL_ALERT_KINDS)
            legacy_ids = {
                row[0] for row in conn.execute(
                    'SELECT id FROM tasks WHERE task_kind IN (%s)' % placeholders,
                    LEGACY_CHANNEL_ALERT_KINDS).fetchall()}
            backfill_rows = conn.execute(
                "SELECT alert_key, legacy_task_id FROM alert_events "
                "WHERE source = 'backfill'").fetchall()
            backfill_keys = {row[0] for row in backfill_rows}
            if len(backfill_rows) != len(backfill_keys):
                problems.append('alert_events backfill 存在重复 alert_key')
            missing = legacy_ids - backfill_keys
            if missing:
                problems.append('回填缺 %d 个历史告警: %r'
                                % (len(missing), sorted(missing)[:5]))
            bad_link = [row[0] for row in backfill_rows
                        if row[0] not in legacy_ids or row[1] != row[0]]
            if bad_link:
                problems.append('回填 legacy_task_id 与 tasks.id 不一致: %r'
                                % bad_link[:5])
        if has_table(conn, 'task_kind_profiles'):
            placeholders = _in_clause(LEGACY_CHANNEL_ALERT_KINDS)
            rows = conn.execute(
                'SELECT kind, is_enabled FROM task_kind_profiles WHERE kind IN (%s)'
                % placeholders, LEGACY_CHANNEL_ALERT_KINDS).fetchall()
            enabled = [row[0] for row in rows if int(row[1] or 0) != 0]
            if enabled:
                problems.append('task_kind_profiles 仍启用 24 渠道 kind: %r'
                                % enabled[:5])
            if rows and len({row[0] for row in rows}) != 24:
                problems.append('task_kind_profiles 24 渠道 kind 不齐: %d'
                                % len({row[0] for row in rows}))
        if not getattr(conn, 'is_pg_shim', False):
            ddl = table_sql(conn, 'journey_template_items') or ''
            if ddl:
                for fragment in ("journey_type VARCHAR(20) NOT NULL",
                                 "task_code VARCHAR(64) NOT NULL",
                                 "is_blocking INTEGER NOT NULL DEFAULT 0",
                                 "created_at DATETIME NOT NULL"):
                    if fragment not in ddl:
                        problems.append('journey_template_items 缺少 %r' % fragment)
        if problems:
            print('[v695 verify] FAIL: ' + '；'.join(problems))
            return False
        print('[v695 verify] OK: 模板 9 项 + 存量回填对齐 + profile 24 行停用')
        return True
