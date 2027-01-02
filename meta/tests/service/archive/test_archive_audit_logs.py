# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留 :memory: DDL
# ALLOW_RAW_SQL: 归档用例直接建审计表并插入/查询测试数据（桥接被本文件 DDL 取代）
"""Test archive_audit_logs.py - FR-LOG-008

DML 统一经后端无关夹具 conn 执行（SQLite / PG compat 双后端）。
"""
# ALLOW_DATA_VOLUME: 归档单批上限 500 行，必须 600 行才能验证 keyset 分页跨批次不跳行
import os
import sys
import sqlite3
from datetime import datetime, timedelta

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))


AUDIT_DDL = """
    CREATE TABLE audit_logs (
        id INTEGER PRIMARY KEY,
        object_type TEXT, object_id TEXT, action TEXT,
        field_name TEXT, old_value TEXT, new_value TEXT,
        user_id INTEGER, user_name TEXT, ip_address TEXT, user_agent TEXT,
        created_at TEXT, trace_id TEXT, transaction_id TEXT, status TEXT,
        agent_id TEXT, agent_session_id TEXT, tool_call_id TEXT, agent_reasoning TEXT,
        log_category TEXT, log_level TEXT,
        action_kind TEXT, outcome TEXT, parent_action_id INTEGER,
        error_message TEXT, retention_until TEXT
    )
"""

ARCHIVE_DDL = """
    CREATE TABLE audit_logs_archive (
        id INTEGER PRIMARY KEY,
        archived_at TEXT NOT NULL,
        object_type TEXT, object_id TEXT, action TEXT,
        field_name TEXT, old_value TEXT, new_value TEXT,
        user_id INTEGER, user_name TEXT, ip_address TEXT, user_agent TEXT,
        created_at TEXT, trace_id TEXT, transaction_id TEXT, status TEXT,
        agent_id TEXT, agent_session_id TEXT, tool_call_id TEXT, agent_reasoning TEXT,
        log_category TEXT, log_level TEXT,
        action_kind TEXT, outcome TEXT, parent_action_id INTEGER,
        error_message TEXT, retention_until TEXT
    )
"""


@pytest.fixture
def conn(tmp_path):
    """每例独立连接：PG 隔离 schema / SQLite 内存库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        c = new_compat_conn('test_archive.db', tmp_path=tmp_path)
    else:
        c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.execute(AUDIT_DDL)
    c.execute(ARCHIVE_DDL)
    c.commit()
    yield c
    c.close()


def _insert_log(conn, retention_until, object_id='1'):
    conn.execute(
        "INSERT INTO audit_logs(object_type, object_id, action, user_id, user_name, "
        "retention_until, action_kind, outcome) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ('user', object_id, 'created', 1, 'alice', retention_until,
         'instance', 'success'))
    conn.commit()


class TestArchiveAuditLogs:

    def test_archive_old_records(self, conn):
        """6 月前的记录被归档"""
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        old_iso = (datetime.utcnow() - timedelta(days=200)).isoformat()
        new_iso = (datetime.utcnow() + timedelta(days=10)).isoformat()
        _insert_log(conn, old_iso)
        _insert_log(conn, old_iso)
        _insert_log(conn, new_iso)  # 不应被归档

        result = archive_old_audit_logs(None, retention_days=180, dry_run=False, conn=conn)
        assert result['archived_count'] == 2
        assert result['error_count'] == 0

        # 剩 2 条：1 原新的 + 1 归档操作自身 audit（FR-LOG-008 自审计）
        assert conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM audit_logs_archive").fetchone()[0] == 2

    def test_dry_run_does_not_modify(self, conn):
        """dry_run 不修改数据"""
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        old_iso = (datetime.utcnow() - timedelta(days=200)).isoformat()
        _insert_log(conn, old_iso)
        _insert_log(conn, old_iso)

        result = archive_old_audit_logs(None, retention_days=180, dry_run=True, conn=conn)
        assert result['dry_run'] is True
        assert result['would_archive'] == 2

        # 原表未变
        assert conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM audit_logs_archive").fetchone()[0] == 0

    def test_no_old_records(self, conn):
        """无过期记录时 0 归档"""
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        new_iso = (datetime.utcnow() + timedelta(days=30)).isoformat()
        _insert_log(conn, new_iso)

        result = archive_old_audit_logs(None, retention_days=180, dry_run=False, conn=conn)
        assert result['archived_count'] == 0

    def test_db_not_exists(self, tmp_path):
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        result = archive_old_audit_logs(str(tmp_path / "nonexistent.db"), 180, dry_run=False)
        assert result['error_count'] == 1

    def test_records_without_retention_until_not_archived(self, conn):
        """retention_until 为 NULL 的记录不被归档（v1 兼容）"""
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        _insert_log(conn, None)

        result = archive_old_audit_logs(None, retention_days=180, dry_run=False, conn=conn)
        assert result['archived_count'] == 0

    def test_copy_failure_keeps_source_rows(self, conn):
        """archive 写入失败时，源表记录不得被删除（防丢数据）"""
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        conn.execute("DROP TABLE audit_logs_archive")
        # 缺列 → INSERT 必然失败
        conn.execute("CREATE TABLE audit_logs_archive "
                     "(id INTEGER PRIMARY KEY, archived_at TEXT NOT NULL)")
        conn.commit()

        old_iso = (datetime.utcnow() - timedelta(days=200)).isoformat()
        _insert_log(conn, old_iso)
        _insert_log(conn, old_iso)

        result = archive_old_audit_logs(None, retention_days=180, dry_run=False, conn=conn)
        assert result['archived_count'] == 0
        assert result['error_count'] == 2

        assert conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE action = 'created'").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM audit_logs_archive").fetchone()[0] == 0

    def test_batch_over_500_archives_all(self, conn):
        """超过一个批次（500）时不得跳行（keyset 分页）"""
        from meta.scripts.archive_audit_logs import archive_old_audit_logs
        old_iso = (datetime.utcnow() - timedelta(days=200)).isoformat()
        conn.executemany(
            "INSERT INTO audit_logs(object_type, object_id, action, user_id, user_name, "
            "retention_until, action_kind, outcome) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [('user', str(i), 'created', 1, 'alice', old_iso, 'instance', 'success')
             for i in range(600)])
        conn.commit()

        result = archive_old_audit_logs(None, retention_days=180, dry_run=False, conn=conn)
        assert result['archived_count'] == 600
        assert result['error_count'] == 0
        assert conn.execute("SELECT COUNT(*) FROM audit_logs_archive").fetchone()[0] == 600
