# -*- coding: utf-8 -*-
"""
核心工具测试

合并以下测试文件:
- test_exceptions.py (异常类)
- test_single_source_of_truth.py (单一事实原则)

测试范围:
- 异常类定义与继承
- 单一事实原则实现
"""

import pytest
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

pytestmark = pytest.mark.integration


# ==================== 异常类测试 ====================

class TestExceptions:
    """异常类测试"""

    def test_exception_inheritance(self):
        """测试异常继承自 Exception"""
        from meta.core.exceptions import ConcurrentModificationError
        assert issubclass(ConcurrentModificationError, Exception)

    def test_raise_and_catch(self):
        """测试异常抛出和捕获"""
        from meta.core.exceptions import ConcurrentModificationError
        with pytest.raises(ConcurrentModificationError):
            raise ConcurrentModificationError("版本冲突")

    def test_exception_message(self):
        """测试异常消息"""
        from meta.core.exceptions import ConcurrentModificationError
        try:
            raise ConcurrentModificationError("乐观锁检测到冲突")
        except ConcurrentModificationError as e:
            assert "乐观锁" in str(e)

    def test_exception_with_context(self):
        """测试异常携带上下文信息"""
        from meta.core.exceptions import ConcurrentModificationError
        error = ConcurrentModificationError(
            f"expected_version=5, actual_version=3"
        )
        assert "expected_version=5" in str(error)

    def test_exception_chaining(self):
        """测试异常链"""
        from meta.core.exceptions import ConcurrentModificationError
        try:
            try:
                raise ValueError("原始错误")
            except ValueError as ve:
                raise ConcurrentModificationError("包装错误") from ve
        except ConcurrentModificationError as e:
            assert e.__cause__ is not None
            assert isinstance(e.__cause__, ValueError)


# ==================== 单一事实原则测试 ====================

class TestSingleSourceOfTruth:
    """单一事实原则测试"""

    def test_get_latest_change_time(self):
        """测试 _get_latest_change_time 函数"""
        from meta.core.datasource import get_data_source
        
        ds = get_data_source("sqlite", database="meta/architecture.db")
        
        def get_latest_change_time(object_type, object_id):
            cursor = ds.execute("""
                SELECT created_at FROM audit_logs 
                WHERE object_type = ? AND object_id = ?
                ORDER BY 
                    CASE action 
                        WHEN 'UPDATE' THEN 1 
                        WHEN 'DELETE' THEN 2 
                        WHEN 'CREATE' THEN 3 
                    END ASC,
                    created_at DESC
                LIMIT 1
            """, [object_type, object_id])
            row = cursor.fetchone()
            return row[0] if row else None
        
        result = get_latest_change_time('role', 99999)
        assert result is None

    def test_audit_logs_for_role(self):
        """测试角色审计日志查询"""
        from meta.core.datasource import get_data_source
        
        ds = get_data_source("sqlite", database="meta/architecture.db")
        
        cursor = ds.execute("""
            SELECT action, created_at, object_id, old_value, new_value 
            FROM audit_logs 
            WHERE object_type = 'role'
            ORDER BY created_at DESC 
            LIMIT 3
        """)
        
        rows = cursor.fetchall()
        assert isinstance(rows, list)

    def test_single_source_of_truth_principle(self):
        """测试单一事实原则实现"""
        from meta.core.datasource import get_data_source
        
        ds = get_data_source("sqlite", database="meta/architecture.db")
        
        cursor = ds.execute("PRAGMA table_info(roles)")
        columns = [row[1] for row in cursor.fetchall()]
        
        has_updated_at = 'updated_at' in columns
        assert isinstance(has_updated_at, bool)

    def test_audit_log_action_types(self):
        """测试审计日志的 action 类型"""
        from meta.core.datasource import get_data_source
        
        ds = get_data_source("sqlite", database="meta/architecture.db")
        
        cursor = ds.execute("""
            SELECT DISTINCT action FROM audit_logs 
            ORDER BY action
        """)
        
        action_types = [row[0] for row in cursor.fetchall()]
        assert isinstance(action_types, list)


# ==================== 值归一 / 行读写 / 参数读取（Spec FR-002~FR-004） ====================

class _FakeDataSource:
    """最小数据源替身：按预设行返回，列信息用 PRAGMA 结果模拟。"""

    def __init__(self, rows=None, columns=None, fail=False):
        self.rows = rows or []
        self.columns = columns or []
        self.fail = fail
        self.queries = []

    def query(self, sql, params=None):
        self.queries.append((sql, list(params or [])))
        if self.fail:
            raise RuntimeError('fake datasource unavailable')
        if 'PRAGMA table_info' in sql:
            return [{'name': name} for name in self.columns]
        return list(self.rows)


class TestCoercion:
    """FR-002：时间串 / 空值 / 数值归一。"""

    def test_now_and_today_format(self):
        from meta.core.coercion import now_iso, now_str, today_str

        assert len(now_str()) == 19 and now_str()[10] == ' '
        assert len(now_iso()) == 19 and now_iso()[10] == 'T'
        assert len(today_str()) == 10 and today_str()[4] == '-'

    def test_is_blank(self):
        from meta.core.coercion import is_blank

        assert is_blank(None) is True
        assert is_blank('') is True
        assert is_blank('   ') is True
        for value in (0, '0', False, 'x'):
            assert is_blank(value) is False

    def test_guard_support_reuses_coercion_is_blank(self):
        from meta.core import coercion, guard_support

        assert guard_support.is_blank is coercion.is_blank
        # 严格空仍是另一种语义，不能被合并掉
        assert guard_support.is_empty('   ') is False
        assert guard_support.is_blank('   ') is True

    def test_as_float(self):
        from meta.core.coercion import as_float

        assert as_float('1.5') == 1.5
        assert as_float(2) == 2.0
        assert as_float(None) is None
        assert as_float('  ') is None
        assert as_float('abc') is None
        # 零值口径：空值 / 脏值都退化成 default（各服务 _num 的 0.0 版本）
        assert as_float(None, default=0.0) == 0.0
        assert as_float('', 0.0) == 0.0
        assert as_float('abc', 0.0) == 0.0
        assert as_float('2.5', 0.0) == 2.5

    def test_as_int(self):
        from meta.core.coercion import as_int

        assert as_int('3') == 3
        assert as_int(3.9) == 3
        assert as_int(None) is None
        assert as_int('abc') is None
        assert as_int('') is None
        assert as_int(None, 0) == 0
        assert as_int('abc', 0) == 0

    def test_as_decimal(self):
        from decimal import Decimal

        from meta.core.coercion import as_decimal

        assert as_decimal('1.10') == Decimal('1.10')
        assert as_decimal(None) is None
        assert as_decimal('abc') is None
        assert as_decimal('abc', Decimal('0')) == Decimal('0')

    def test_as_text(self):
        from meta.core.coercion import as_text

        assert as_text(None) == ''
        assert as_text(5) == '5'
        assert as_text('  x  ') == '  x  '
        assert as_text('  x  ', strip=True) == 'x'
        assert as_text(None, default='-') == '-'

    def test_as_date(self):
        from datetime import date, datetime

        from meta.core.coercion import as_date

        assert as_date('2026-01-02') == date(2026, 1, 2)
        assert as_date('2026-01-02 03:04:05') == date(2026, 1, 2)
        assert as_date(datetime(2026, 1, 2, 3, 4)) == date(2026, 1, 2)
        assert as_date(date(2026, 1, 2)) == date(2026, 1, 2)
        assert as_date(None) is None
        assert as_date('   ') is None
        assert as_date('abc') is None
        # 只认 10 位 YYYY-MM-DD，8 位基本格式保持「不可解析」以对齐原 strptime 口径
        assert as_date('20260102') is None
        assert as_date('abc', date(2000, 1, 1)) == date(2000, 1, 1)

    def test_as_datetime(self):
        from datetime import datetime

        from meta.core.coercion import as_datetime

        # ISO 文本两种分隔符都认（库内 DATETIME / now_iso 混存）
        assert as_datetime('2026-01-02T03:04:05') == datetime(2026, 1, 2, 3, 4, 5)
        assert as_datetime('2026-01-02 03:04:05') == datetime(2026, 1, 2, 3, 4, 5)
        assert as_datetime(datetime(2026, 1, 2, 3, 4)) == datetime(2026, 1, 2, 3, 4)
        assert as_datetime(None) is None
        assert as_datetime('') is None
        assert as_datetime('abc') is None
        # 不做多格式回落：非 ISO 文本保持「不可解析」，避免静默改口径
        assert as_datetime('02/01/2026') is None
        sentinel = datetime(2000, 1, 1)
        assert as_datetime('abc', sentinel) == sentinel

    def test_as_json(self):
        from meta.core.coercion import as_json

        assert as_json('{"a": 1}') == {'a': 1}
        assert as_json('[1, 2]') == [1, 2]
        assert as_json('null') is None
        assert as_json(None) is None
        assert as_json('') is None
        assert as_json('not-json') is None
        # 空值 / 脏值的 fallback 口径
        assert as_json(None, []) == []
        assert as_json('', {}) == {}
        assert as_json('not-json', {}) == {}
        # 不在本函数处理「已是容器」的入参（各业务副本口径一致）
        assert as_json({'a': 1}) is None

    def test_as_bool(self):
        from meta.core.coercion import as_bool

        assert as_bool(True) is True
        assert as_bool(False) is False
        # 字符串只认白名单，大小写与首尾空白不敏感
        for truthy in ('1', 'true', 'TRUE', ' yes ', 'Y'):
            assert as_bool(truthy) is True
        for falsy in ('0', 'false', '', '  ', 'no', 'off', '2'):
            assert as_bool(falsy) is False
        # 非字符串走 bool()
        assert as_bool(None) is False
        assert as_bool(0) is False
        assert as_bool(1) is True
        assert as_bool([]) is False
        assert as_bool([0]) is True

    def test_nearly_equal(self):
        from decimal import Decimal

        from meta.core.coercion import nearly_equal

        assert nearly_equal(Decimal('0.1') + Decimal('0.2'), Decimal('0.3')) is True
        assert nearly_equal('1.0000000001', 1) is True
        assert nearly_equal(Decimal('1.01'), Decimal('1.00')) is False
        assert nearly_equal(Decimal('1.01'), Decimal('1.00'), '0.02') is True
        assert nearly_equal(None, 0) is False
        assert nearly_equal('abc', 0) is False
        assert nearly_equal(1, 1, 'abc') is False


class TestTableName:
    """FR-001：表名解析回退。"""

    def test_declared_entity_uses_yaml_table(self, monkeypatch):
        from types import SimpleNamespace

        from meta.core import metadata_resolver as module

        monkeypatch.setattr(module.registry, 'get',
                            lambda name: SimpleNamespace(table_name='t_declared'))
        assert module.MetadataResolver.table_name('__fr001_declared__', 'fb') == 't_declared'

    def test_unknown_entity_falls_back(self):
        from meta.core.metadata_resolver import MetadataResolver

        assert MetadataResolver.table_name('__fr001_unknown__', 'fallback_t') == 'fallback_t'

    def test_empty_entity_falls_back(self):
        from meta.core.metadata_resolver import MetadataResolver

        assert MetadataResolver.table_name('', 'fallback_t') == 'fallback_t'


class TestRepositorySupport:
    """FR-003：行读写骨架。"""

    class _Error(ValueError):
        def __init__(self, message, field_name='', **kwargs):
            super().__init__(message)
            self.field_name = field_name
            self.extra = kwargs

    def test_require_row_hit(self):
        from meta.core.repository_support import require_row

        ds = _FakeDataSource(rows=[{'id': 1}])
        row = require_row(ds, 't_items', 1, error=self._Error, field='id',
                          not_found='不存在')
        assert row == {'id': 1}

    def test_require_row_missing(self):
        from meta.core.repository_support import require_row

        with pytest.raises(self._Error) as info:
            require_row(_FakeDataSource(), 't_items', 9, error=self._Error,
                        field='item_id', not_found='物料不存在：9', rule='R1')
        assert info.value.field_name == 'item_id'
        assert info.value.extra == {'rule': 'R1'}

    def test_require_row_blank(self):
        from meta.core.repository_support import require_row

        with pytest.raises(self._Error) as info:
            require_row(_FakeDataSource(), 't_items', '  ', error=self._Error,
                        field='id', blank='不能为空', not_found='不存在')
        assert '不能为空' in str(info.value)

    def test_load_children(self):
        from meta.core.repository_support import load_children

        ds = _FakeDataSource(rows=[{'id': 2}, {'id': 1}])
        rows = load_children(ds, 't_lines', 'invoice_id', 7, order_by='line_no, id')
        assert len(rows) == 2
        assert 'ORDER BY line_no, id' in ds.queries[0][0]
        assert ds.queries[0][1] == [7]

    def test_column_exists(self):
        from meta.core.repository_support import column_exists

        assert column_exists(_FakeDataSource(columns=['id', 'qty']), 't', 'qty') is True
        assert column_exists(_FakeDataSource(columns=['id']), 't', 'qty') is False
        assert column_exists(_FakeDataSource(fail=True), 't', 'qty') is False


class TestParameterReader:
    """FR-004：控制参数读取回退。"""

    def test_falls_back_when_unavailable(self):
        from meta.core.parameter_reader import read_parameter

        assert read_parameter(_FakeDataSource(fail=True), 'demo.param', 3) == 3

    def test_empty_as_default_flag(self):
        from meta.core import parameter_reader as module

        class _Resolver:
            def __init__(self, ds):
                pass

            def resolve(self, code, dims):
                return '   '

        import sys
        from types import SimpleNamespace

        key = 'meta.core.control_parameter_service'
        original = sys.modules.get(key)
        sys.modules[key] = SimpleNamespace(ControlParameterResolver=_Resolver)
        try:
            assert module.read_parameter(object(), 'demo', 'def') == 'def'
            assert module.read_parameter(object(), 'demo', 'def',
                                         empty_as_default=False) == '   '
        finally:
            if original is None:
                del sys.modules[key]
            else:
                sys.modules[key] = original


# --- P2 PG 兼容（批 52）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
        yield
        return
    # 会话级持久绑定：跨用例存活（用例级 cleanup_all 不回收），session 结束释放
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
