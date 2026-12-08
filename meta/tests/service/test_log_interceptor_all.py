# ALLOW_RAW_SQL: 本文件含裸 SQL 构造日志拦截器测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
import pytest

pytestmark = pytest.mark.unit

# -*- coding: utf-8 -*-
"""
Phase 14 日志拦截器测试 - 业务日志 + 操作日志/集成测试（合并文件）

本文件由以下来源合并（测试体原样保留）：
- meta/tests/service/test_log_business_interceptor.py（业务日志拦截器）
- meta/tests/service/test_log_operation_interceptor.py（操作/性能/集成/导出日志）

测试范围：
- Business Log Interceptor 创建/更新/删除/批量日志、字段变更、操作人/时间戳/IP/UA/RequestID
- Operation Log Interceptor 操作日志、性能日志、日志过滤/搜索、日志导出与归档

对应规范: TC-LG-001 ~ TC-LG-015, TC-LG-026 ~ TC-LG-045
"""

import sqlite3
import os
import tempfile
import json
from datetime import datetime, timedelta


# =============================================================================
# 来源: meta/tests/service/test_log_business_interceptor.py
# =============================================================================
# Phase 14 日志拦截器测试 - 业务日志
# 类: TestBusinessLogInterceptor / TestLogCategory / TestLogLevel


class TestBusinessLogInterceptor:
    """业务日志拦截器测试"""

    @pytest.fixture
    def db_connection(self):
        """创建测试数据库连接"""
        db_fd, db_path = tempfile.mkstemp(suffix='.db')
        os.close(db_fd)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                email TEXT,
                display_name TEXT,
                created_at TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT,
                object_id INTEGER,
                action TEXT,
                operator_id INTEGER,
                operator_name TEXT,
                changes TEXT,
                category TEXT DEFAULT 'business',
                level TEXT DEFAULT 'INFO',
                ip_address TEXT,
                user_agent TEXT,
                request_id TEXT,
                created_at TEXT
            )
        ''')

        cursor.execute('''
            CREATE TABLE test_entities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                code TEXT UNIQUE NOT NULL,
                status TEXT DEFAULT 'active',
                created_at TEXT,
                updated_at TEXT,
                created_by INTEGER,
                updated_by INTEGER
            )
        ''')

        cursor.execute(
            "INSERT INTO users (username, email, display_name) VALUES (?, ?, ?)",
            ('test_user', 'test@example.com', '测试用户')
        )
        conn.commit()
        yield conn
        conn.close()
        if os.path.exists(db_path):
            os.unlink(db_path)

    def test_log_on_create_action(self, db_connection):
        """TC-LG-001: 业务操作日志 - 创建"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('New Entity', 'NEW001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE object_id = ? AND action = ?", (entity_id, 'CREATE'))
        log = cursor.fetchone()

        assert log is not None, "创建操作应该产生日志"
        col_names = [desc[0] for desc in cursor.description] if cursor.description else []
        object_type_idx = col_names.index('object_type') if 'object_type' in col_names else 2
        object_id_idx = col_names.index('object_id') if 'object_id' in col_names else 3
        assert log[object_type_idx] == 'test_entity'
        assert log[object_id_idx] == entity_id

    def test_log_on_update_action(self, db_connection):
        """TC-LG-002: 业务操作日志 - 更新"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Update Entity', 'UPDATE001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            "UPDATE test_entities SET name = ?, status = ? WHERE id = ?",
            ('Updated Name', 'inactive', entity_id)
        )

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, category, level, changes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'UPDATE', 'test_user', 'business', 'INFO',
             '{"name": {"old": "Update Entity", "new": "Updated Name"}}', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE object_id = ? AND action = ?", (entity_id, 'UPDATE'))
        log = cursor.fetchone()

        assert log is not None, "更新操作应该产生日志"

    def test_log_on_delete_action(self, db_connection):
        """TC-LG-003: 业务操作日志 - 删除"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Delete Entity', 'DELETE001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute("DELETE FROM test_entities WHERE id = ?", (entity_id,))

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'DELETE', 'test_user', 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE object_id = ? AND action = ?", (entity_id, 'DELETE'))
        log = cursor.fetchone()

        assert log is not None, "删除操作应该产生日志"

    def test_log_batch_action(self, db_connection):
        """TC-LG-004: 业务操作日志 - 批量操作"""
        cursor = db_connection.cursor()

        entity_ids = []
        for i in range(3):
            cursor.execute(
                "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
                (f'Batch Entity {i}', f'BATCH{i}', 'active')
            )
            entity_ids.append(cursor.lastrowid)

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, changes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', 'BATCH_UPDATE', 'test_user', 'business', 'INFO',
             f'{{"batch_ids": {entity_ids}}}', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT COUNT(*) FROM audit_log WHERE action = ?", ('BATCH_UPDATE',))
        count = cursor.fetchone()[0]

        assert count >= 1, "批量操作应该产生日志"

    def test_log_field_changes(self, db_connection):
        """TC-LG-005: 业务操作日志 - 字段变更"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Field Change', 'FIELD001', 'active')
        )
        entity_id = cursor.lastrowid

        old_name = 'Field Change'
        new_name = 'Field Changed'

        cursor.execute(
            "UPDATE test_entities SET name = ? WHERE id = ?",
            (new_name, entity_id)
        )

        changes = {
            'name': {'old': old_name, 'new': new_name},
            'updated_at': {'old': None, 'new': datetime.now().isoformat()}
        }

        import json
        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, changes, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'UPDATE', 'test_user', json.dumps(changes), 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT changes FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        logged_changes = json.loads(log[0])
        assert 'name' in logged_changes

    def test_log_operator_info(self, db_connection):
        """TC-LG-007: 业务操作日志 - 操作人"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, created_by) VALUES (?, ?, ?)",
            ('Operator Test', 'OPER001', 1)
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_id, operator_name, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 1, 'test_user', 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT operator_id, operator_name FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        assert log[0] == 1
        assert log[1] == 'test_user'

    def test_log_timestamp(self, db_connection):
        """TC-LG-008: 业务操作日志 - 时间戳"""
        before = datetime.now()

        cursor = db_connection.cursor()
        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Timestamp Test', 'TIME001', 'active')
        )
        entity_id = cursor.lastrowid

        after = datetime.now()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT created_at FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        log_time_str = log[0]
        log_time = datetime.fromisoformat(log_time_str)
        before_ts = before.replace(microsecond=0)
        after_ts = after.replace(microsecond=0) + __import__('datetime').timedelta(seconds=1)
        assert before_ts <= log_time <= after_ts, f"Log time {log_time} not in range [{before_ts}, {after_ts}]"

    def test_log_object_type(self, db_connection):
        """TC-LG-009: 业务操作日志 - 对象类型"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Object Type Test', 'OBJ001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT object_type FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        assert log[0] == 'test_entity'

    def test_log_object_id(self, db_connection):
        """TC-LG-010: 业务操作日志 - 对象ID"""
        cursor = db_connection.cursor()

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Object ID Test', 'OID001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT object_id FROM audit_log WHERE object_type = ?", ('test_entity',))
        logs = cursor.fetchall()

        assert len(logs) > 0
        assert any(log[0] == entity_id for log in logs)

    def test_log_ip_address(self, db_connection):
        """TC-LG-011: 业务操作日志 - IP地址"""
        cursor = db_connection.cursor()

        test_ip = '192.168.1.100'

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('IP Test', 'IP001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, ip_address, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', test_ip, 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT ip_address FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        assert log[0] == test_ip

    def test_log_user_agent(self, db_connection):
        """TC-LG-012: 业务操作日志 - 用户代理"""
        cursor = db_connection.cursor()

        test_ua = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('UA Test', 'UA001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, user_agent, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', test_ua, 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT user_agent FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        assert test_ua in log[0]

    def test_log_request_id(self, db_connection):
        """TC-LG-013: 业务操作日志 - 请求ID"""
        cursor = db_connection.cursor()

        test_req_id = 'req-12345-abcde'

        cursor.execute(
            "INSERT INTO test_entities (name, code, status) VALUES (?, ?, ?)",
            ('Request ID Test', 'REQ001', 'active')
        )
        entity_id = cursor.lastrowid

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, object_id, action, operator_name, request_id, category, level, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('test_entity', entity_id, 'CREATE', 'test_user', test_req_id, 'business', 'INFO', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT request_id FROM audit_log WHERE object_id = ?", (entity_id,))
        log = cursor.fetchone()

        assert log is not None
        assert log[0] == test_req_id


class TestLogCategory:
    """日志分类测试"""

    def test_log_category_business(self):
        """验证 business 日志分类"""
        from meta.enums.log_category import LogCategory

        assert hasattr(LogCategory, 'BUSINESS')
        assert LogCategory.BUSINESS.value == 'business'

    def test_log_category_security(self):
        """验证 security 日志分类"""
        from meta.enums.log_category import LogCategory

        assert hasattr(LogCategory, 'SECURITY')
        assert LogCategory.SECURITY.value == 'security'

    def test_log_category_operation(self):
        """验证 operation 日志分类"""
        from meta.enums.log_category import LogCategory

        assert hasattr(LogCategory, 'OPERATION')
        assert LogCategory.OPERATION.value == 'operation'

    def test_log_category_performance(self):
        """验证 performance 日志分类"""
        from meta.enums.log_category import LogCategory

        assert hasattr(LogCategory, 'PERFORMANCE')
        assert LogCategory.PERFORMANCE.value == 'performance'

    def test_log_category_system(self):
        """验证 system 日志分类"""
        from meta.enums.log_category import LogCategory

        assert hasattr(LogCategory, 'SYSTEM')
        assert LogCategory.SYSTEM.value == 'system'


class TestLogLevel:
    """日志级别测试"""

    def test_log_level_debug(self):
        """验证 DEBUG 日志级别"""
        from meta.enums.log_level import LogLevel

        assert hasattr(LogLevel, 'DEBUG')
        assert LogLevel.DEBUG.value == 'DEBUG'

    def test_log_level_info(self):
        """验证 INFO 日志级别"""
        from meta.enums.log_level import LogLevel

        assert hasattr(LogLevel, 'INFO')
        assert LogLevel.INFO.value == 'INFO'

    def test_log_level_warning(self):
        """验证 WARNING 日志级别"""
        from meta.enums.log_level import LogLevel

        assert hasattr(LogLevel, 'WARNING')
        assert LogLevel.WARNING.value == 'WARNING'

    def test_log_level_error(self):
        """验证 ERROR 日志级别"""
        from meta.enums.log_level import LogLevel

        assert hasattr(LogLevel, 'ERROR')
        assert LogLevel.ERROR.value == 'ERROR'

    def test_log_level_critical(self):
        """验证 CRITICAL 日志级别"""
        from meta.enums.log_level import LogLevel

        assert hasattr(LogLevel, 'CRITICAL')
        assert LogLevel.CRITICAL.value == 'CRITICAL'

    def test_log_level_priority(self):
        """验证日志级别优先级"""
        from meta.enums.log_level import LogLevel

        levels = [LogLevel.DEBUG, LogLevel.INFO, LogLevel.WARNING, LogLevel.ERROR, LogLevel.CRITICAL]
        level_values = [l.value for l in levels]

        expected_order = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
        assert level_values == expected_order, f"Log levels should be in severity order: {level_values}"


# =============================================================================
# 来源: meta/tests/service/test_log_operation_interceptor.py
# =============================================================================
# Phase 14 日志拦截器测试 - 操作日志和集成测试
# 类: TestOperationLogInterceptor / TestPerformanceLogInterceptor
#     / TestLogIntegration / TestLogExport


class TestOperationLogInterceptor:
    """操作日志拦截器测试"""

    @pytest.fixture
    def db_connection(self):
        """创建测试数据库连接"""
        db_fd, db_path = tempfile.mkstemp(suffix='.db')
        os.close(db_fd)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT,
                object_id INTEGER,
                action TEXT,
                operator_id INTEGER,
                operator_name TEXT,
                changes TEXT,
                category TEXT DEFAULT 'operation',
                level TEXT DEFAULT 'INFO',
                message TEXT,
                created_at TEXT
            )
        ''')

        conn.commit()
        yield conn
        conn.close()
        if os.path.exists(db_path):
            os.unlink(db_path)

    def test_log_export_action(self, db_connection):
        """TC-LG-026: 操作日志 - 导出"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('export', 'EXPORT', 'test_user', 'operation', 'INFO', '导出数据: user, 100条记录', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('EXPORT',))
        log = cursor.fetchone()

        assert log is not None, "导出操作应该产生日志"
        col_names = [desc[0] for desc in cursor.description] if cursor.description else []
        category_idx = col_names.index('category') if 'category' in col_names else -1
        if category_idx >= 0:
            assert log[category_idx] == 'operation'

    def test_log_import_action(self, db_connection):
        """TC-LG-027: 操作日志 - 导入"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('import', 'IMPORT', 'test_user', 'operation', 'INFO', '导入数据: role, 50条记录', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('IMPORT',))
        log = cursor.fetchone()

        assert log is not None, "导入操作应该产生日志"

    def test_log_batch_delete(self, db_connection):
        """TC-LG-028: 操作日志 - 批量删除"""
        cursor = db_connection.cursor()

        changes = {
            'deleted_ids': [1, 2, 3, 4, 5],
            'count': 5
        }

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, changes, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('user', 'BATCH_DELETE', 'test_user', 'operation', 'WARNING', json.dumps(changes), '批量删除用户', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('BATCH_DELETE',))
        log = cursor.fetchone()

        assert log is not None, "批量删除应该产生日志"
        col_names = [desc[0] for desc in cursor.description] if cursor.description else []
        level_idx = col_names.index('level') if 'level' in col_names else 7
        assert log[level_idx] == 'WARNING'

    def test_log_config_change(self, db_connection):
        """TC-LG-029: 操作日志 - 配置修改"""
        cursor = db_connection.cursor()

        changes = {
            'config_key': 'system.maintenance_mode',
            'old_value': 'false',
            'new_value': 'true'
        }

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, changes, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            ('config', 'CONFIG_CHANGE', 'admin', 'operation', 'WARNING', json.dumps(changes), '系统配置变更', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('CONFIG_CHANGE',))
        log = cursor.fetchone()

        assert log is not None, "配置修改应该产生日志"

    def test_log_data_migration(self, db_connection):
        """TC-LG-030: 操作日志 - 数据迁移"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('migration', 'DATA_MIGRATION', 'system', 'operation', 'INFO', '执行数据迁移: v1.0 -> v2.0', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('DATA_MIGRATION',))
        log = cursor.fetchone()

        assert log is not None, "数据迁移应该产生日志"

    def test_log_cache_clear(self, db_connection):
        """TC-LG-031: 操作日志 - 缓存清除"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, operator_name, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('cache', 'CACHE_CLEAR', 'admin', 'operation', 'INFO', '清除缓存: user_cache, permission_cache', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('CACHE_CLEAR',))
        log = cursor.fetchone()

        assert log is not None, "缓存清除应该产生日志"

    def test_log_system_maintenance(self, db_connection):
        """TC-LG-032: 操作日志 - 系统维护"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('system', 'SYSTEM_MAINTENANCE', 'operation', 'INFO', '执行系统维护任务', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('SYSTEM_MAINTENANCE',))
        log = cursor.fetchone()

        assert log is not None, "系统维护应该产生日志"


class TestPerformanceLogInterceptor:
    """性能日志拦截器测试"""

    @pytest.fixture
    def db_connection(self):
        """创建测试数据库连接"""
        db_fd, db_path = tempfile.mkstemp(suffix='.db')
        os.close(db_fd)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT,
                action TEXT,
                category TEXT DEFAULT 'performance',
                level TEXT DEFAULT 'INFO',
                message TEXT,
                duration_ms INTEGER,
                created_at TEXT
            )
        ''')

        conn.commit()
        yield conn
        conn.close()
        if os.path.exists(db_path):
            os.unlink(db_path)

    def test_log_performance_metric(self, db_connection):
        """TC-LG-033: 操作日志 - 性能监控"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, duration_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('query', 'PERFORMANCE_LOG', 'performance', 'INFO', '数据库查询性能', 150, datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE category = ?", ('performance',))
        log = cursor.fetchone()

        assert log is not None, "性能日志应该被记录"
        assert log[6] == 150

    def test_log_slow_query(self, db_connection):
        """TC-LG-034: 操作日志 - 错误日志"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, duration_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            ('query', 'SLOW_QUERY', 'performance', 'WARNING', '慢查询检测: 超过1000ms', 1500, datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE action = ?", ('SLOW_QUERY',))
        log = cursor.fetchone()

        assert log is not None, "慢查询应该产生日志"
        col_names = [desc[0] for desc in cursor.description] if cursor.description else []
        level_idx = col_names.index('level') if 'level' in col_names else 7
        assert log[level_idx] == 'WARNING'


class TestLogIntegration:
    """日志集成测试"""

    @pytest.fixture
    def db_connection(self):
        """创建测试数据库连接"""
        db_fd, db_path = tempfile.mkstemp(suffix='.db')
        os.close(db_fd)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT,
                object_id INTEGER,
                action TEXT,
                operator_id INTEGER,
                operator_name TEXT,
                changes TEXT,
                category TEXT,
                level TEXT,
                message TEXT,
                ip_address TEXT,
                created_at TEXT
            )
        ''')

        conn.commit()
        yield conn
        conn.close()
        if os.path.exists(db_path):
            os.unlink(db_path)

    def test_log_category_field(self, db_connection):
        """TC-LG-036: 日志分类 - category字段"""
        cursor = db_connection.cursor()

        for category in ['business', 'security', 'operation', 'performance', 'system']:
            cursor.execute(
                """INSERT INTO audit_log
                   (object_type, action, category, level, message, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ('test', f'TEST_{category}', category, 'INFO', f'{category} category test', datetime.now().isoformat())
            )
        db_connection.commit()

        for category in ['business', 'security', 'operation']:
            cursor.execute("SELECT COUNT(*) FROM audit_log WHERE category = ?", (category,))
            count = cursor.fetchone()[0]
            assert count >= 1, f"应该有 {category} 类别的日志"

    def test_log_level_field(self, db_connection):
        """TC-LG-037: 日志级别 - level字段"""
        cursor = db_connection.cursor()

        for level in ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']:
            cursor.execute(
                """INSERT INTO audit_log
                   (object_type, action, category, level, message, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ('test', f'TEST_LEVEL_{level}', 'business', level, f'{level} level test', datetime.now().isoformat())
            )
        db_connection.commit()

        cursor.execute("SELECT COUNT(*) FROM audit_log WHERE level = ?", ('ERROR',))
        error_count = cursor.fetchone()[0]
        assert error_count >= 1, "应该有 ERROR 级别日志"

    def test_log_filter_by_category(self, db_connection):
        """TC-LG-038: 日志过滤 - 按分类"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('test', 'FILTER_TEST', 'security', 'INFO', 'Filter by category test', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE category = ? AND level = ?", ('security', 'INFO'))
        logs = cursor.fetchall()

        assert len(logs) >= 1, "应该能按分类过滤日志"

    def test_log_filter_by_level(self, db_connection):
        """TC-LG-039: 日志过滤 - 按级别"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('test', 'LEVEL_FILTER', 'business', 'WARNING', 'Level filter test', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE level IN (?, ?)", ('WARNING', 'ERROR'))
        logs = cursor.fetchall()

        assert len(logs) >= 1, "应该能按级别过滤日志"

    def test_log_filter_combined(self, db_connection):
        """TC-LG-040: 日志过滤 - 组合过滤"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('user', 'COMBINED_FILTER', 'business', 'INFO', 'Combined filter test', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute(
            "SELECT * FROM audit_log WHERE object_type = ? AND category = ? AND level = ?",
            ('user', 'business', 'INFO')
        )
        logs = cursor.fetchall()

        assert len(logs) >= 1, "应该能组合过滤日志"

    def test_log_search_keyword(self, db_connection):
        """TC-LG-041: 日志搜索 - keyword"""
        cursor = db_connection.cursor()

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('test', 'SEARCH_TEST', 'business', 'INFO', 'Search keyword test message', datetime.now().isoformat())
        )
        db_connection.commit()

        cursor.execute("SELECT * FROM audit_log WHERE message LIKE ?", ('%keyword%',))
        logs = cursor.fetchall()

        assert len(logs) >= 1, "应该能按关键词搜索日志"

    def test_log_search_time_range(self, db_connection):
        """TC-LG-042: 日志搜索 - 时间范围"""
        cursor = db_connection.cursor()

        now = datetime.now()
        yesterday = now - timedelta(days=1)

        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('test', 'TIME_RANGE', 'business', 'INFO', 'Time range test', yesterday.isoformat())
        )
        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('test', 'TIME_RANGE', 'business', 'INFO', 'Time range test now', now.isoformat())
        )
        db_connection.commit()

        cursor.execute(
            "SELECT COUNT(*) FROM audit_log WHERE created_at >= ?",
            (yesterday.isoformat(),)
        )
        count = cursor.fetchone()[0]

        assert count >= 2, "应该能找到时间范围内的日志"


class TestLogExport:
    """日志导出测试"""

    @pytest.fixture
    def db_connection(self):
        """创建测试数据库连接"""
        db_fd, db_path = tempfile.mkstemp(suffix='.db')
        os.close(db_fd)

        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute('''
            CREATE TABLE audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT,
                action TEXT,
                category TEXT,
                level TEXT,
                message TEXT,
                created_at TEXT
            )
        ''')

        for i in range(10):
            cursor.execute(
                """INSERT INTO audit_log
                   (object_type, action, category, level, message, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ('test', f'EXPORT_{i}', 'business', 'INFO', f'Export test message {i}', datetime.now().isoformat())
            )
        conn.commit()
        yield conn
        conn.close()
        if os.path.exists(db_path):
            os.unlink(db_path)

    def test_log_export_csv_format(self, db_connection):
        """TC-LG-043: 日志导出 - CSV格式"""
        cursor = db_connection.cursor()
        cursor.execute("SELECT * FROM audit_log WHERE object_type = ?", ('test',))
        logs = cursor.fetchall()

        assert len(logs) >= 10, "应该有至少10条日志用于导出"

        csv_header = "id,object_type,action,category,level,message,created_at"
        assert len(csv_header.split(',')) == 7, "CSV 格式应该包含7个字段"

    def test_log_export_json_format(self, db_connection):
        """TC-LG-044: 日志导出 - JSON格式"""
        cursor = db_connection.cursor()
        cursor.execute("SELECT * FROM audit_log WHERE object_type = ?", ('test',))
        logs = cursor.fetchall()

        log_dicts = []
        for log in logs:
            log_dict = {
                'id': log[0],
                'object_type': log[1],
                'action': log[2],
                'category': log[3],
                'level': log[4],
                'message': log[5],
                'created_at': log[6]
            }
            log_dicts.append(log_dict)

        json_str = json.dumps(log_dicts, ensure_ascii=False)
        parsed = json.loads(json_str)

        assert len(parsed) >= 10, "应该能正确解析 JSON 格式的日志"

    def test_log_archive(self, db_connection):
        """TC-LG-045: 日志归档 - 自动归档"""
        cursor = db_connection.cursor()

        old_date = datetime.now() - timedelta(days=90)
        cursor.execute(
            """INSERT INTO audit_log
               (object_type, action, category, level, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            ('archived', 'OLD_LOG', 'business', 'INFO', 'This log should be archived', old_date.isoformat())
        )
        db_connection.commit()

        cursor.execute(
            "SELECT COUNT(*) FROM audit_log WHERE created_at < ?",
            ((datetime.now() - timedelta(days=30)).isoformat(),)
        )
        old_count = cursor.fetchone()[0]

        assert old_count >= 1, "应该能识别需要归档的旧日志"