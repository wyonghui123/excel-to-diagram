# -*- coding: utf-8 -*-
"""告警事件（alert_events / alert_type_profiles）测试夹具（PTOM S1）。

raw SQL 字面量集中在 factories 目录（conftest raw SQL 守卫豁免），
测试文件只调用本模块函数。
"""
import sqlite3

from meta.migrations import v694__alert_event_metadata as v694

_OUTBOX_DDL = (
    "CREATE TABLE IF NOT EXISTS event_outbox ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " event_id TEXT NOT NULL, event_name TEXT NOT NULL,"
    " source_app TEXT NOT NULL, entity TEXT NOT NULL,"
    " entity_id INTEGER, payload TEXT NOT NULL DEFAULT '{}',"
    " status TEXT NOT NULL DEFAULT 'pending',"
    " attempts INTEGER NOT NULL DEFAULT 0,"
    " last_error TEXT NOT NULL DEFAULT '',"
    " transaction_id TEXT NOT NULL DEFAULT '',"
    " created_at TEXT NOT NULL, delivered_at TEXT,"
    " dedupe_key TEXT, next_retry_at TEXT, dead_at TEXT)")

_AUDIT_LOGS_DDL = (
    "CREATE TABLE IF NOT EXISTS audit_logs ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " audit_object_type TEXT, audit_object_id TEXT,"
    " audit_action TEXT, user_id TEXT, detail TEXT,"
    " created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)")


def create_alert_schema(conn: sqlite3.Connection) -> None:
    """建 alert 两表（v694 同源）+ 24 种子 + outbox/audit_logs 最小表。"""
    v694.migrate_conn(conn)
    conn.execute(_OUTBOX_DDL)
    conn.execute(_AUDIT_LOGS_DDL)
    conn.commit()


_LEGACY_TASKS_DDL = (
    "CREATE TABLE IF NOT EXISTS tasks ("
    " id TEXT PRIMARY KEY, code TEXT, title TEXT, description TEXT,"
    " status TEXT, priority TEXT, inputs TEXT, task_kind TEXT,"
    " origin_key TEXT, created_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)")


def create_legacy_tasks_table(conn: sqlite3.Connection) -> None:
    """旧 tasks 最小表（S2 只读投影兼容测试用）。"""
    conn.execute(_LEGACY_TASKS_DDL)
    conn.commit()


def seed_legacy_task(conn: sqlite3.Connection, task_id: str,
                     task_kind: str = 'channel_off_shelf',
                     title: str = None) -> None:
    """写入一条旧 tasks 行。"""
    conn.execute(
        'INSERT OR REPLACE INTO tasks (id, code, title, task_kind, tenant_id) '
        'VALUES (?, ?, ?, ?, 1)',
        [task_id, task_id, title or task_id, task_kind])
    conn.commit()


def seed_alert_profile(conn: sqlite3.Connection, alert_type: str,
                       severity: str = 'major', is_enabled: int = 1,
                       action_required: int = 1,
                       assignee_role: str = 'channel_ops',
                       task_priority: str = 'P1') -> None:
    """覆盖式写入一条 profile（先删后插，SQLite/PG 等价）。"""
    conn.execute(
        'DELETE FROM alert_type_profiles WHERE alert_type = ?',
        [alert_type])
    conn.execute(
        'INSERT INTO alert_type_profiles '
        '(alert_type, severity, is_action_required, assignee_role, '
        'task_priority, is_enabled) VALUES (?, ?, ?, ?, ?, ?)',
        [alert_type, severity, action_required, assignee_role,
         task_priority, is_enabled])
    conn.commit()


def set_profile_enabled(conn: sqlite3.Connection, alert_type: str,
                        enabled: int) -> None:
    """启停告警类型（停用后 report() 拒绝新告警）。"""
    conn.execute(
        'UPDATE alert_type_profiles SET is_enabled = ? '
        'WHERE alert_type = ?', [enabled, alert_type])
    conn.commit()
