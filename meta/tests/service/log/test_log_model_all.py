import pytest

pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
"""
测试日志数据模型（LogEntry / 枚举）（合并文件）

本文件由以下来源合并（测试体原样保留）：
- meta/tests/service/test_log_entry.py（LogEntry 创建/验证/序列化/业务键/字符串表示）
- meta/tests/service/test_log_enums.py（LogCategory / LogLevel 枚举及组合）

两个来源的模块级路径与模块加载逻辑已合并为一份（project_root 只保留一处）。
"""

import logging
from datetime import datetime
import sys
from pathlib import Path

# 添加项目根目录到 Python 路径
project_root = Path(__file__).parent.parent.parent.parent
sys.path.insert(0, str(project_root))

from enums import LogCategory, LogLevel

# 直接导入模块文件，避免循环导入
import importlib.util
spec = importlib.util.spec_from_file_location(
    "structured_logger",
    project_root / "services" / "structured_logger.py"
)
structured_logger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(structured_logger)
LogEntry = structured_logger.LogEntry


# =============================================================================
# 来源: meta/tests/service/test_log_entry.py
# =============================================================================
# 测试 LogEntry 数据类
# 类: TestLogEntryCreation / TestLogEntryValidation / TestLogEntrySerialization
#     / TestLogEntryBusinessKey / TestLogEntryStringRepresentation


class TestLogEntryCreation:
    """测试 LogEntry 创建"""

    def test_create_minimal_entry(self):
        """测试创建最小日志条目"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="CREATE"
        )

        assert entry.category == LogCategory.BUSINESS
        assert entry.level == LogLevel.INFO
        assert entry.action == "CREATE"
        assert entry.created_at is not None

    def test_create_full_entry(self):
        """测试创建完整日志条目"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="UPDATE",
            object_type="user",
            object_id=123,
            user_id=1,
            user_name="admin",
            ip_address="192.168.1.100",
            old_data={"email": "old@example.com"},
            new_data={"email": "new@example.com"},
            field_name="email",
            trace_id="trace-123",
            transaction_id="txn-456"
        )

        assert entry.category == LogCategory.BUSINESS
        assert entry.object_type == "user"
        assert entry.object_id == 123
        assert entry.old_data["email"] == "old@example.com"
        assert entry.new_data["email"] == "new@example.com"

    def test_create_with_string_category(self):
        """测试使用字符串创建 category"""
        entry = LogEntry(
            category="business",
            level=LogLevel.INFO,
            action="CREATE"
        )

        assert entry.category == LogCategory.BUSINESS

    def test_create_with_string_level(self):
        """测试使用字符串创建 level"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level="INFO",
            action="CREATE"
        )

        assert entry.level == LogLevel.INFO

    def test_create_without_action_raises_error(self):
        """测试缺少 action 抛出错误"""
        with pytest.raises(ValueError):
            LogEntry(
                category=LogCategory.BUSINESS,
                level=LogLevel.INFO,
                action=""
            )


class TestLogEntryValidation:
    """测试 LogEntry 验证"""

    def test_validate_valid_entry(self):
        """测试验证有效条目"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="CREATE",
            object_type="user",
            object_id=123
        )

        assert entry.is_valid()
        assert len(entry.validate()) == 0

    def test_validate_business_log_without_object(self):
        """测试业务日志缺少对象信息"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="CREATE"
        )

        errors = entry.validate()
        assert len(errors) == 2
        assert "object_type is required for business logs" in errors
        assert "object_id is required for business logs" in errors

    def test_validate_update_without_data(self):
        """测试 UPDATE 操作缺少变更数据"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="UPDATE",
            object_type="user",
            object_id=123
        )

        errors = entry.validate()
        assert "old_data or new_data is required for UPDATE action" in errors

    def test_validate_security_log(self):
        """测试安全日志验证"""
        entry = LogEntry(
            category=LogCategory.SECURITY,
            level=LogLevel.WARNING,
            action="LOGIN_FAILED"
        )

        # 安全日志不需要 object_type 和 object_id
        assert entry.is_valid()


class TestLogEntrySerialization:
    """测试 LogEntry 序列化"""

    def test_to_dict(self):
        """测试转换为字典"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="UPDATE",
            object_type="user",
            object_id=123,
            user_name="admin"
        )

        data = entry.to_dict()

        assert data['category'] == "business"
        assert data['level'] == "INFO"
        assert data['action'] == "UPDATE"
        assert data['object_type'] == "user"
        assert data['object_id'] == 123
        assert data['user_name'] == "admin"
        assert 'created_at' in data

    def test_to_dict_removes_none(self):
        """测试字典移除 None 值"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="CREATE"
        )

        data = entry.to_dict()

        assert 'object_type' not in data
        assert 'object_id' not in data
        assert 'user_id' not in data

    def test_to_json(self):
        """测试转换为 JSON"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="CREATE",
            object_type="user",
            object_id=123
        )

        json_str = entry.to_json()

        assert '"category": "business"' in json_str
        assert '"action": "CREATE"' in json_str

    def test_from_dict(self):
        """测试从字典创建"""
        data = {
            'category': 'business',
            'level': 'INFO',
            'action': 'UPDATE',
            'object_type': 'user',
            'object_id': 123,
            'user_name': 'admin'
        }

        entry = LogEntry.from_dict(data)

        assert entry.category == LogCategory.BUSINESS
        assert entry.level == LogLevel.INFO
        assert entry.action == "UPDATE"
        assert entry.object_type == "user"
        assert entry.object_id == 123

    def test_round_trip(self):
        """测试序列化和反序列化往返"""
        original = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="UPDATE",
            object_type="user",
            object_id=123,
            user_name="admin",
            old_data={"email": "old@example.com"},
            new_data={"email": "new@example.com"}
        )

        # 转换为字典再转回来
        data = original.to_dict()
        restored = LogEntry.from_dict(data)

        assert restored.category == original.category
        assert restored.level == original.level
        assert restored.action == original.action
        assert restored.object_type == original.object_type
        assert restored.object_id == original.object_id


class TestLogEntryBusinessKey:
    """测试 LogEntry 业务键"""

    def test_get_business_key_with_object(self):
        """测试获取对象业务键"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="UPDATE",
            object_type="user",
            object_id=123
        )

        assert entry.get_business_key() == "user:123"

    def test_get_business_key_with_user(self):
        """测试获取用户业务键"""
        entry = LogEntry(
            category=LogCategory.SECURITY,
            level=LogLevel.INFO,
            action="LOGIN",
            user_id=1,
            user_name="admin"
        )

        assert entry.get_business_key() == "admin(1)"

    def test_get_business_key_none(self):
        """测试无业务键"""
        entry = LogEntry(
            category=LogCategory.SYSTEM,
            level=LogLevel.INFO,
            action="STARTUP"
        )

        assert entry.get_business_key() is None


class TestLogEntryStringRepresentation:
    """测试 LogEntry 字符串表示"""

    def test_str(self):
        """测试字符串表示"""
        entry = LogEntry(
            category=LogCategory.BUSINESS,
            level=LogLevel.INFO,
            action="UPDATE",
            object_type="user",
            object_id=123
        )

        str_repr = str(entry)

        assert "LogEntry" in str_repr
        assert "category=business" in str_repr
        assert "action=UPDATE" in str_repr
        assert "object_type=user" in str_repr


# =============================================================================
# 来源: meta/tests/service/test_log_enums.py
# =============================================================================
# 测试日志枚举模块
# 类: TestLogCategory / TestLogLevel / TestLogCategoryAndLevelIntegration


class TestLogCategory:
    """测试 LogCategory 枚举"""

    def test_enum_values(self):
        """测试枚举值"""
        assert LogCategory.BUSINESS.value == "business"
        assert LogCategory.SECURITY.value == "security"
        assert LogCategory.OPERATION.value == "operation"
        assert LogCategory.PERFORMANCE.value == "performance"
        assert LogCategory.SYSTEM.value == "system"

    def test_get_description(self):
        """测试获取描述"""
        assert LogCategory.BUSINESS.get_description() == "业务审计日志"
        assert LogCategory.SECURITY.get_description() == "安全日志"
        assert LogCategory.OPERATION.get_description() == "运营日志"
        assert LogCategory.PERFORMANCE.get_description() == "性能日志"
        assert LogCategory.SYSTEM.get_description() == "系统日志"

    def test_get_color(self):
        """测试获取颜色"""
        assert LogCategory.BUSINESS.get_color() == "primary"
        assert LogCategory.SECURITY.get_color() == "danger"
        assert LogCategory.OPERATION.get_color() == "info"
        assert LogCategory.PERFORMANCE.get_color() == "warning"
        assert LogCategory.SYSTEM.get_color() == "default"

    def test_get_icon(self):
        """测试获取图标"""
        assert LogCategory.BUSINESS.get_icon() == "audit"
        assert LogCategory.SECURITY.get_icon() == "shield"
        assert LogCategory.OPERATION.get_icon() == "operation"
        assert LogCategory.PERFORMANCE.get_icon() == "performance"
        assert LogCategory.SYSTEM.get_icon() == "system"

    def test_from_string(self):
        """测试从字符串创建"""
        assert LogCategory.from_string("business") == LogCategory.BUSINESS
        assert LogCategory.from_string("SECURITY") == LogCategory.SECURITY
        assert LogCategory.from_string("Operation") == LogCategory.OPERATION

        with pytest.raises(ValueError):
            LogCategory.from_string("invalid")

    def test_get_all_values(self):
        """测试获取所有值"""
        values = LogCategory.get_all_values()
        assert "business" in values
        assert "security" in values
        assert "operation" in values
        assert "performance" in values
        assert "system" in values
        assert len(values) == 5

    def test_get_all_descriptions(self):
        """测试获取所有描述"""
        descriptions = LogCategory.get_all_descriptions()
        assert descriptions["business"] == "业务审计日志"
        assert descriptions["security"] == "安全日志"
        assert len(descriptions) == 5


class TestLogLevel:
    """测试 LogLevel 枚举"""

    def test_enum_values(self):
        """测试枚举值"""
        assert LogLevel.DEBUG.value == "DEBUG"
        assert LogLevel.INFO.value == "INFO"
        assert LogLevel.WARNING.value == "WARNING"
        assert LogLevel.ERROR.value == "ERROR"
        assert LogLevel.CRITICAL.value == "CRITICAL"

    def test_get_description(self):
        """测试获取描述"""
        assert LogLevel.DEBUG.get_description() == "调试"
        assert LogLevel.INFO.get_description() == "信息"
        assert LogLevel.WARNING.get_description() == "警告"
        assert LogLevel.ERROR.get_description() == "错误"
        assert LogLevel.CRITICAL.get_description() == "严重"

    def test_get_color(self):
        """测试获取颜色"""
        assert LogLevel.DEBUG.get_color() == "default"
        assert LogLevel.INFO.get_color() == "info"
        assert LogLevel.WARNING.get_color() == "warning"
        assert LogLevel.ERROR.get_color() == "danger"
        assert LogLevel.CRITICAL.get_color() == "danger"

    def test_get_severity(self):
        """测试获取严重程度"""
        assert LogLevel.DEBUG.get_severity() == 0
        assert LogLevel.INFO.get_severity() == 1
        assert LogLevel.WARNING.get_severity() == 2
        assert LogLevel.ERROR.get_severity() == 3
        assert LogLevel.CRITICAL.get_severity() == 4

    def test_to_logging_level(self):
        """测试转换为 logging 模块级别"""
        assert LogLevel.DEBUG.to_logging_level() == logging.DEBUG
        assert LogLevel.INFO.to_logging_level() == logging.INFO
        assert LogLevel.WARNING.to_logging_level() == logging.WARNING
        assert LogLevel.ERROR.to_logging_level() == logging.ERROR
        assert LogLevel.CRITICAL.to_logging_level() == logging.CRITICAL

    def test_from_string(self):
        """测试从字符串创建"""
        assert LogLevel.from_string("DEBUG") == LogLevel.DEBUG
        assert LogLevel.from_string("info") == LogLevel.INFO
        assert LogLevel.from_string("Warning") == LogLevel.WARNING

        with pytest.raises(ValueError):
            LogLevel.from_string("invalid")

    def test_from_severity(self):
        """测试从严重程度创建"""
        assert LogLevel.from_severity(0) == LogLevel.DEBUG
        assert LogLevel.from_severity(1) == LogLevel.INFO
        assert LogLevel.from_severity(2) == LogLevel.WARNING
        assert LogLevel.from_severity(3) == LogLevel.ERROR
        assert LogLevel.from_severity(4) == LogLevel.CRITICAL

        with pytest.raises(ValueError):
            LogLevel.from_severity(5)

        with pytest.raises(ValueError):
            LogLevel.from_severity(-1)

    def test_get_all_values(self):
        """测试获取所有值"""
        values = LogLevel.get_all_values()
        assert "DEBUG" in values
        assert "INFO" in values
        assert "WARNING" in values
        assert "ERROR" in values
        assert "CRITICAL" in values
        assert len(values) == 5

    def test_get_all_descriptions(self):
        """测试获取所有描述"""
        descriptions = LogLevel.get_all_descriptions()
        assert descriptions["DEBUG"] == "调试"
        assert descriptions["INFO"] == "信息"
        assert descriptions["WARNING"] == "警告"
        assert descriptions["ERROR"] == "错误"
        assert descriptions["CRITICAL"] == "严重"
        assert len(descriptions) == 5


class TestLogCategoryAndLevelIntegration:
    """测试 LogCategory 和 LogLevel 集成"""

    def test_category_level_combination(self):
        """测试类型和级别的组合"""
        # 业务日志通常是 INFO 级别
        assert LogCategory.BUSINESS.value == "business"
        assert LogLevel.INFO.value == "INFO"

        # 安全日志可能是 WARNING 或 ERROR
        assert LogCategory.SECURITY.value == "security"
        assert LogLevel.WARNING.get_severity() >= 2

        # 性能日志可能是 WARNING
        assert LogCategory.PERFORMANCE.value == "performance"
        assert LogLevel.WARNING.get_severity() == 2

    def test_severity_ordering(self):
        """测试严重程度排序"""
        assert LogLevel.DEBUG.get_severity() < LogLevel.INFO.get_severity()
        assert LogLevel.INFO.get_severity() < LogLevel.WARNING.get_severity()
        assert LogLevel.WARNING.get_severity() < LogLevel.ERROR.get_severity()
        assert LogLevel.ERROR.get_severity() < LogLevel.CRITICAL.get_severity()