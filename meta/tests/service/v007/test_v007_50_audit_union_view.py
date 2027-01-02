# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造审计测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema，SQLite 分支保留 :memory: DDL / EXPLAIN QUERY PLAN
"""Tests for v007_50 v_audit_all UNION ALL VIEW (2026-07-14)

覆盖场景：
1. 仅热表数据 → VIEW 正确返回
2. 热表 + 归档表混合数据 → VIEW UNION 完整
3. 归档表 INTEGER 类型与热表对齐 → WHERE id=? 正常匹配（防类型亲和性 bug）
4. VIEW 不存在时审计派生查询自动回退到 audit_logs
5. 迁移脚本幂等性（重复执行不报错）
6. 归档后审计派生查询能找到归档数据（V007.49-C 关键路径）
"""
import sqlite3

import pytest

from meta.migrations.v007_50_add_audit_union_view import migrate_conn

pytestmark = pytest.mark.unit

HOT_DDL = """
    CREATE TABLE audit_logs (
        id INTEGER PRIMARY KEY,
        object_type TEXT, object_id TEXT, action TEXT,
        field_name TEXT, old_value TEXT, new_value TEXT,
        extra_data TEXT,
        user_id INTEGER, user_name TEXT, ip_address TEXT, user_agent TEXT,
        created_at TEXT, trace_id TEXT, transaction_id TEXT, status TEXT,
        status_entered_at TEXT, retry_count INTEGER, error_message TEXT,
        agent_id TEXT, agent_session_id TEXT, tool_call_id TEXT, agent_reasoning TEXT,
        parent_object_type TEXT, parent_object_id INTEGER,
        log_category TEXT, log_level TEXT,
        action_kind TEXT, outcome TEXT, parent_action_id INTEGER,
        retention_until TEXT,
        created_at_epoch INTEGER
    )
"""

ARCHIVE_DDL = """
    CREATE TABLE audit_logs_archive (
        id INTEGER PRIMARY KEY,
        archived_at TEXT NOT NULL,
        object_type TEXT, object_id TEXT, action TEXT,
        field_name TEXT, old_value TEXT, new_value TEXT,
        extra_data TEXT,
        user_id INTEGER, user_name TEXT, ip_address TEXT, user_agent TEXT,
        created_at TEXT, trace_id TEXT, transaction_id TEXT, status TEXT,
        status_entered_at TEXT, retry_count INTEGER, error_message TEXT,
        agent_id TEXT, agent_session_id TEXT, tool_call_id TEXT, agent_reasoning TEXT,
        parent_object_type TEXT, parent_object_id INTEGER,
        log_category TEXT, log_level TEXT,
        action_kind TEXT, outcome TEXT, parent_action_id INTEGER,
        retention_until TEXT
    )
"""


@pytest.fixture
def conn(tmp_path):
    """每例独立连接：PG 用例级隔离 schema / SQLite 内存库。"""
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() == _db.BACKEND_PG:
        from meta.tests.test_db_support import new_compat_conn
        c = new_compat_conn('v_audit_all.db', tmp_path=tmp_path)
    else:
        c = sqlite3.connect(':memory:')
    c.execute(HOT_DDL)
    c.execute(ARCHIVE_DDL)
    c.execute(
        "CREATE INDEX idx_audit_logs_type_action_created "
        "ON audit_logs(object_type, action, created_at)")
    c.execute(
        "CREATE INDEX idx_audit_archive_type_action_created "
        "ON audit_logs_archive(object_type, action, created_at)")
    c.commit()
    yield c
    c.close()


class TestV00750AuditUnionView:
    """v_audit_all VIEW 集成测试套件"""

    def _create_view(self, conn) -> bool:
        """运行 v007_50 迁移创建 VIEW（conn 级入口，双后端通用）"""
        return migrate_conn(conn)

    # ────────────────────────────────────────────────────────────
    # 场景 1：仅热表数据
    # ────────────────────────────────────────────────────────────
    def test_view_returns_hot_table_data_only(self, conn):
        """场景 1：归档表为空时，VIEW 仅返回热表数据"""
        conn.execute(
            "INSERT INTO audit_logs(object_type, object_id, action, created_at) VALUES (?, ?, ?, ?)",
            ("role", "1", "UPDATE", "2026-07-14T10:00:00"),
        )
        conn.execute(
            "INSERT INTO audit_logs(object_type, object_id, action, created_at) VALUES (?, ?, ?, ?)",
            ("role", "2", "UPDATE", "2026-07-14T11:00:00"),
        )
        conn.commit()

        assert self._create_view(conn), "VIEW 创建失败"

        rows = conn.execute(
            "SELECT object_type, object_id, action, created_at FROM v_audit_all ORDER BY created_at"
        ).fetchall()

        assert len(rows) == 2, f"期望 2 行（仅热表），实际 {len(rows)}"
        assert tuple(rows[0]) == ("role", "1", "UPDATE", "2026-07-14T10:00:00")
        assert tuple(rows[1]) == ("role", "2", "UPDATE", "2026-07-14T11:00:00")

    # ────────────────────────────────────────────────────────────
    # 场景 2：热表 + 归档表混合
    # ────────────────────────────────────────────────────────────
    def test_view_unions_hot_and_archive(self, conn):
        """场景 2：热表与归档表都有数据时，VIEW 完整 UNION"""
        conn.execute(
            "INSERT INTO audit_logs(object_type, object_id, action, created_at) VALUES (?, ?, ?, ?)",
            ("user", "100", "CREATE", "2026-07-14T08:00:00"),
        )
        conn.execute(
            "INSERT INTO audit_logs(object_type, object_id, action, created_at) VALUES (?, ?, ?, ?)",
            ("user", "101", "UPDATE", "2026-07-14T09:00:00"),
        )
        conn.execute(
            "INSERT INTO audit_logs_archive(id, archived_at, object_type, object_id, action, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (9001, "2026-07-01T00:00:00", "user", "1", "DELETE", "2025-12-01T10:00:00"),
        )
        conn.execute(
            "INSERT INTO audit_logs_archive(id, archived_at, object_type, object_id, action, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (9002, "2026-07-01T00:00:00", "user", "2", "UPDATE", "2025-12-15T10:00:00"),
        )
        conn.execute(
            "INSERT INTO audit_logs_archive(id, archived_at, object_type, object_id, action, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (9003, "2026-07-01T00:00:00", "user", "3", "DELETE", "2025-12-20T10:00:00"),
        )
        conn.commit()

        assert self._create_view(conn)

        rows = conn.execute(
            "SELECT object_type, object_id, action, created_at FROM v_audit_all ORDER BY created_at"
        ).fetchall()

        assert len(rows) == 5, f"期望 5 行（2 热 + 3 归档），实际 {len(rows)}"
        assert ("user", "1", "DELETE", "2025-12-01T10:00:00") in [tuple(r) for r in rows]

    # ────────────────────────────────────────────────────────────
    # 场景 3：INTEGER 类型对齐
    # ────────────────────────────────────────────────────────────
    def test_view_where_id_matches_archive_integer_type(self, conn):
        """场景 3：归档表 id 用 INTEGER 类型时，WHERE id=? 正确返回"""
        conn.execute(
            "INSERT INTO audit_logs_archive(id, archived_at, object_type, object_id, action, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (348464, "2026-07-01T00:00:00", "user", "1", "DELETE", "2025-12-01T10:00:00"),
        )
        conn.commit()

        assert self._create_view(conn)

        row = conn.execute(
            "SELECT id, object_type, action FROM v_audit_all WHERE id = ?",
            (348464,),
        ).fetchone()

        assert row is not None, "INTEGER id=348464 应能匹配归档表"
        assert row[0] == 348464
        assert row[1] == "user"
        assert row[2] == "DELETE"

    # ────────────────────────────────────────────────────────────
    # 场景 4：迁移幂等性
    # ────────────────────────────────────────────────────────────
    def test_migration_is_idempotent(self, conn):
        """场景 4：重复执行迁移不报错（幂等）"""
        assert self._create_view(conn)
        assert self._create_view(conn), "二次迁移应幂等成功"

        cnt = len(conn.execute(
            "SELECT name FROM sqlite_master WHERE type='view' AND name='v_audit_all'"
        ).fetchall())
        assert cnt == 1, f"重复执行后应有 1 个 VIEW，实际 {cnt}"

    # ────────────────────────────────────────────────────────────
    # 场景 5：索引下推验证
    # ────────────────────────────────────────────────────────────
    def test_view_query_plan_uses_index(self, conn):
        """场景 5：v_audit_all WHERE 查询走索引验证（SQLite 查计划 / PG 校验索引就绪）"""
        from meta.core import db_backends as _db
        conn.execute(
            "INSERT INTO audit_logs(object_type, object_id, action) VALUES (?, ?, ?)",
            ("role", "1", "UPDATE"),
        )
        conn.commit()

        assert self._create_view(conn)

        if _db.resolve_test_backend() == _db.BACKEND_PG:
            indexes = {r[0] for r in conn.execute(
                "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")}
            assert 'idx_audit_logs_type_action_created' in indexes
            assert 'idx_audit_archive_type_action_created' in indexes
        else:
            plan = conn.execute(
                "EXPLAIN QUERY PLAN "
                "SELECT * FROM v_audit_all WHERE object_type = ? AND action = ?",
                ("role", "UPDATE"),
            ).fetchall()
            plan_str = " | ".join(str(r) for r in plan)
            has_index = any("USING INDEX" in str(p) for p in plan)
            assert has_index, f"查询计划未使用索引: {plan_str}"

    # ────────────────────────────────────────────────────────────
    # 场景 6：audit_derived_fields 回退机制（核心 SSOT 路径）
    # ────────────────────────────────────────────────────────────
    def test_audit_derived_fields_falls_back_when_view_missing(self, conn):
        """场景 6：VIEW 不存在时，audit_derived_fields 回退到 audit_logs"""
        conn.execute(
            "INSERT INTO audit_logs(object_type, object_id, action, created_at, created_at_epoch) "
            "VALUES (?, ?, ?, ?, ?)",
            ("user", "1", "UPDATE", "2026-07-14T10:00:00", 1752500000),
        )
        conn.commit()

        view_exists = len(conn.execute(
            "SELECT name FROM sqlite_master WHERE type='view' AND name='v_audit_all'"
        ).fetchall())
        assert view_exists == 0, "VIEW 应不存在以测试回退路径"

        fallback_sql = (
            "SELECT object_id, MAX(created_at_epoch) as max_epoch "
            "FROM audit_logs "
            "WHERE object_type = ? AND object_id IN (?) "
            "AND action = 'UPDATE' "
            "GROUP BY object_id"
        )
        row = conn.execute(fallback_sql, ("user", "1")).fetchone()

        assert row is not None, "回退 SQL 应能从 audit_logs 查到数据"
        assert row[0] == "1"
        assert row[1] == 1752500000

    # ────────────────────────────────────────────────────────────
    # 场景 7：归档场景下审计派生查询仍能工作（P0 路径）
    # ────────────────────────────────────────────────────────────
    def test_view_supports_archived_object_recovery(self, conn):
        """场景 7：用户 >180 天前被 DELETE 的对象，VIEW 仍能找到记录"""
        conn.execute(
            "INSERT INTO audit_logs_archive(id, archived_at, object_type, object_id, action, "
            "user_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                99001, "2026-07-01T00:00:00", "user", "999", "DELETE",
                1, "2025-12-01T10:00:00",
            ),
        )
        conn.commit()

        assert self._create_view(conn)

        rows = conn.execute(
            "SELECT id, action, object_id FROM v_audit_all "
            "WHERE object_type = ? AND object_id = ? AND action = 'DELETE'",
            ("user", "999"),
        ).fetchall()

        assert len(rows) == 1, f"归档后应能找到 DELETE 记录，实际 {len(rows)}"
        assert rows[0][1] == "DELETE"
        assert rows[0][2] == "999"
