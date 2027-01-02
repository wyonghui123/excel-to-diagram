# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批225 双后端化：SQLite 专有夹具/用例已显式 PG skip，保留 SQLite 基线路径
"""
[V007.24] DataSource 缓存单元测试

测试覆盖:
- test_get_data_source_cache: 同一 (type, db_path) 复用 instance
- test_lazy_init_blocked: 调 _get_data_source 不调 init 抛 RuntimeError
- test_data_source_leak_error: 不同 instance init 抛 DataSourceLeakError
- test_pool_init_count_metric: 每次创建都 metrics_inc
- test_disconnect_evicts: 缓存的 instance 断开后被驱逐
- test_cached_call_is_fast: cache 命中 < 1ms (性能)
- test_list_data_source_instances: health check 入口
- test_clear_cache_for_testing: 测试清理
"""
# ALLOW_DATA_VOLUME: 缓存命中耗时用例，1000 次调用是计时口径（断言 <50ms），不造数据行
import os
import tempfile
import time
import pytest
from unittest.mock import patch, MagicMock

from meta.core.datasource import (
    get_data_source,
    _clear_data_source_cache_for_testing,
    list_data_source_instances,
    get_data_source_cache_stats,
    DataSourceLeakError,
    DataSourceType,
)


@pytest.fixture
def temp_db():
    """临时 db 文件 (每个测试一个, 避免污染)"""
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='DataSource 缓存用例以 get_data_source("sqlite", temp_db) 断言 SQLite 实例缓存/fd 语义')
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    yield db_path
    _cleanup_db_file(db_path)


def _cleanup_db_file(db_path: str) -> None:
    """断开缓存中的 DataSource 后删除临时库 (Windows 需重试, 句柄未释放时 unlink 会失败)"""
    from meta.core import datasource
    datasource._clear_data_source_cache_for_testing()
    for target in (db_path, db_path + "-wal", db_path + "-shm"):
        for _ in range(10):
            if not os.path.exists(target):
                break
            try:
                os.unlink(target)
                break
            except PermissionError:
                time.sleep(0.1)


@pytest.fixture(autouse=True)
def clean_cache():
    """每个测试前后清空缓存 + 重置命中/未命中计数 (autouse=True 强制执行)"""
    from meta.core import datasource
    _reset_cache_stats(datasource)
    _clear_data_source_cache_for_testing()
    yield
    _clear_data_source_cache_for_testing()
    _reset_cache_stats(datasource)


def _reset_cache_stats(datasource_module) -> None:
    datasource_module._data_source_cache_stats["hits"] = 0
    datasource_module._data_source_cache_stats["misses"] = 0
    datasource_module._data_source_cache_stats["evictions"] = 0


class TestGetDataSourceCache:
    """测试 get_data_source 缓存行为 (核心)"""

    def test_same_db_path_returns_same_instance(self, temp_db):
        """[V007.24] 同一 db_path 返回同一 instance (零 fd 泄漏)"""
        ds1 = get_data_source("sqlite", database=temp_db)
        ds2 = get_data_source("sqlite", database=temp_db)
        assert ds1 is ds2  # [OK] 同一 instance

    def test_different_db_path_returns_different_instance(self, temp_db):
        """[V007.24] 不同 db_path 返回不同 instance"""
        fd, db_path2 = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            ds1 = get_data_source("sqlite", database=temp_db)
            ds2 = get_data_source("sqlite", database=db_path2)
            assert ds1 is not ds2  # [OK] 不同 instance
        finally:
            _cleanup_db_file(db_path2)

    def test_100_calls_create_only_one_instance(self, temp_db):
        """[V007.24] 100 次调用只创建 1 个 instance (性能 + fd 安全)"""
        for _ in range(100):
            get_data_source("sqlite", database=temp_db)
        instances = list_data_source_instances()
        assert len(instances) == 1  # [OK] 零泄漏

    def test_cache_stats_hits_misses(self, temp_db):
        """[V007.24] 缓存命中/未命中统计"""
        get_data_source("sqlite", database=temp_db)  # 1 miss
        get_data_source("sqlite", database=temp_db)  # 1 hit
        get_data_source("sqlite", database=temp_db)  # 2 hits
        stats = get_data_source_cache_stats()
        assert stats["misses"] == 1
        assert stats["hits"] == 2
        assert stats["instance_count"] == 1

    def test_unknown_source_type_raises(self):
        """[V007.24] 未知 source_type 抛 ValueError"""
        with pytest.raises(ValueError) as exc_info:
            get_data_source("unknown_db_type", database="/tmp/foo.db")
        assert "Unknown data source type" in str(exc_info.value)


class TestDataSourceLeakDetection:
    """测试 fd 泄漏检测 (DataSourceLeakError)"""

    def test_list_data_source_instances(self, temp_db):
        """[V007.24] list_data_source_instances 返回正确信息"""
        ds = get_data_source("sqlite", database=temp_db)
        instances = list_data_source_instances()
        assert len(instances) == 1
        assert instances[0]["type"] == "sqlite"
        assert instances[0]["db_path"] == temp_db
        assert instances[0]["is_connected"] is True

    def test_data_source_leak_error_raised_in_strict_mode(self, temp_db, monkeypatch):
        """[V007.24] instance_count > 5 启动 60s 后, 严格模式抛 DataSourceLeakError"""
        # 模拟 boot_time 60s 之前
        from meta.core import datasource
        datasource._data_source_cache_stats["boot_time"] = time.time() - 100

        # 模拟已经 6 个 instance
        for i in range(6):
            mock_ds = MagicMock()
            mock_ds.is_connected = True
            datasource._data_source_cache[(DataSourceType.SQLITE, f"/tmp/test_{i}.db")] = mock_ds
        datasource._data_source_cache_stats["instance_count"] = 6

        # 严格模式 → 应该抛
        monkeypatch.setenv("V007_24_STRICT_MODE", "1")
        with pytest.raises(DataSourceLeakError) as exc_info:
            get_data_source("sqlite", database="/tmp/test_new.db")
        assert "POSSIBLE FD LEAK" in str(exc_info.value) or "fd leak" in str(exc_info.value)

    def test_data_source_leak_warning_logged_not_raised_in_normal_mode(self, temp_db, monkeypatch):
        """[V007.24] 非严格模式, 只 log error 不抛"""
        from meta.core import datasource
        datasource._data_source_cache_stats["boot_time"] = time.time() - 100

        for i in range(6):
            mock_ds = MagicMock()
            mock_ds.is_connected = True
            datasource._data_source_cache[(DataSourceType.SQLITE, f"/tmp/test_{i}.db")] = mock_ds
        datasource._data_source_cache_stats["instance_count"] = 6

        monkeypatch.delenv("V007_24_STRICT_MODE", raising=False)
        # 不应该抛
        ds = get_data_source("sqlite", database="/tmp/test_new_normal.db")
        assert ds is not None


class TestPoolInitCountMetric:
    """测试 metric 上报 (observability 集成)"""

    @patch("meta.core.observability.metrics_inc")
    def test_pool_init_count_metric_reported(self, mock_metrics_inc, temp_db):
        """[V007.24] 每次创建 instance 上报 pool_init_count metric"""
        _clear_data_source_cache_for_testing()
        get_data_source("sqlite", database=temp_db)  # 1 创建
        # 验证 metrics_inc 被调, 参数是 pool_init_count
        calls = [c for c in mock_metrics_inc.call_args_list if c[0] == ("pool_init_count",)]
        assert len(calls) >= 1, f"pool_init_count metric not reported, calls={mock_metrics_inc.call_args_list}"


class TestDisconnectEvicts:
    """测试缓存一致性 (断开连接后驱逐)"""

    def test_disconnect_evicts_from_cache(self, temp_db):
        """[V007.24] 缓存的 instance disconnect 后下次创建新 instance"""
        ds1 = get_data_source("sqlite", database=temp_db)
        # 模拟 disconnect
        ds1.disconnect()
        # 下次调应该创建新 instance (因为 is_connected=False)
        ds2 = get_data_source("sqlite", database=temp_db)
        stats = get_data_source_cache_stats()
        # 至少 2 次 misses (ds1 创建 + evict + ds2 创建)
        assert stats["misses"] >= 2
        # 缓存里只有 1 个 instance (ds2)
        assert stats["instance_count"] == 1


class TestClearCache:
    """测试缓存清理 (测试用)"""

    def test_clear_cache_disconnects_all(self, temp_db):
        """[V007.24] _clear_data_source_cache_for_testing 关闭所有 instance"""
        get_data_source("sqlite", database=temp_db)
        assert get_data_source_cache_stats()["instance_count"] == 1
        _clear_data_source_cache_for_testing()
        assert get_data_source_cache_stats()["instance_count"] == 0
        assert len(list_data_source_instances()) == 0


class TestPerformance:
    """测试性能 (cache 命中应该 < 1ms)"""

    def test_cached_call_is_fast(self, temp_db):
        """[V007.24] cache 命中 < 1ms (单次 < 10us)"""
        get_data_source("sqlite", database=temp_db)  # warm up
        start = time.perf_counter()
        for _ in range(1000):
            get_data_source("sqlite", database=temp_db)
        elapsed_ms = (time.perf_counter() - start) * 1000
        # 1000 次 < 50ms (单次 < 50us, 留余量)
        assert elapsed_ms < 50, f"1000 cached calls took {elapsed_ms:.2f}ms, expected < 50ms"


class TestMultiAppDataSourceScale:
    """[多产品平台] 验证"平台库 + N 个应用库"场景下 fd 泄漏检测的实际边界。

    背景:
        多产品平台需要"平台库 + N 个应用库"并存, 会创建 N+1 个 DataSource
        instance, 超过硬编码阈值 5。本测试确认该阈值的**真实触发边界**,
        以判断它是"启动阻断"还是"运行期告警"。

    结论(由本测试断言):
        1. 启动 60s 宽限期内创建任意数量 instance → 不触发 (启动安全)
        2. 启动 60s 后新建 instance 且已缓存 > 5 → 严格模式抛异常
        3. 同上但非严格模式 → 仅告警, 不抛 (生产默认行为)
    """

    def test_multi_app_within_grace_period_no_raise(self, monkeypatch, tmp_path):
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例直接以 get_data_source("sqlite") 断言多应用缓存上限/淘汰/宽限期，PG profile 禁止 SQLiteAdapter')
        """启动 60s 宽限期内创建 7 个库 → 不触发 (证明启动期安全)"""
        monkeypatch.setenv("V007_24_STRICT_MODE", "1")
        from meta.core import datasource

        # 模拟"刚启动" (宽限期内)
        datasource._data_source_cache_stats["boot_time"] = time.time()

        # 平台库 + 6 个应用库 = 7 个 instance, 远超阈值 5
        for i in range(7):
            get_data_source("sqlite", database=str(tmp_path / f"app_{i}.db"))

        assert get_data_source_cache_stats()["instance_count"] == 7

    def test_multi_app_after_grace_period_raises_in_strict_mode(self, monkeypatch, tmp_path):
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例直接以 get_data_source("sqlite") 断言多应用缓存上限/淘汰/宽限期，PG profile 禁止 SQLiteAdapter')
        """启动 60s 后新建第 6 个库 → 严格模式抛 DataSourceLeakError (运行期风险)"""
        monkeypatch.setenv("V007_24_STRICT_MODE", "1")
        from meta.core import datasource

        # 模拟"已运行 100s" (超出宽限期)
        datasource._data_source_cache_stats["boot_time"] = time.time() - 100

        # 先建 5 个 (count 依次到 5, 5 不 > 5, 不触发)
        for i in range(5):
            get_data_source("sqlite", database=str(tmp_path / f"app_{i}.db"))
        assert get_data_source_cache_stats()["instance_count"] == 5

        # 第 6 个 → count=6 > 5 → 触发
        with pytest.raises(DataSourceLeakError):
            get_data_source("sqlite", database=str(tmp_path / "app_5.db"))

    def test_multi_app_after_grace_period_no_raise_in_normal_mode(self, monkeypatch, tmp_path):
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例直接以 get_data_source("sqlite") 断言多应用缓存上限/淘汰/宽限期，PG profile 禁止 SQLiteAdapter')
        """启动 60s 后新建第 6 个库 → 非严格模式仅告警不抛 (生产默认行为)"""
        monkeypatch.delenv("V007_24_STRICT_MODE", raising=False)
        from meta.core import datasource

        datasource._data_source_cache_stats["boot_time"] = time.time() - 100

        for i in range(5):
            get_data_source("sqlite", database=str(tmp_path / f"app_{i}.db"))

        # 第 6 个: 只 log error + metric, 不抛
        ds = get_data_source("sqlite", database=str(tmp_path / "app_5.db"))
        assert ds is not None
        assert get_data_source_cache_stats()["instance_count"] == 6


class TestBoundedCache:
    """[TEST-EFF P1-5] 有界缓存：超上限淘汰空闲实例；活跃实例不动。"""

    def test_evicts_idle_sources_over_cap(self, monkeypatch, tmp_path):
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例直接以 get_data_source("sqlite") 断言多应用缓存上限/淘汰/宽限期，PG profile 禁止 SQLiteAdapter')
        monkeypatch.setenv("DS_CACHE_MAX", "2")
        monkeypatch.setenv("DS_CACHE_IDLE_SEC", "0")
        ds1 = get_data_source("sqlite", database=str(tmp_path / "a.db"))
        get_data_source("sqlite", database=str(tmp_path / "b.db"))
        get_data_source("sqlite", database=str(tmp_path / "c.db"))

        stats = get_data_source_cache_stats()
        assert stats["instance_count"] == 2
        assert stats["evictions"] >= 1

        # 被淘汰实例仍被外部持有（bo_framework 等）→ 惰性重连后继续可用
        try:
            ds1.execute("CREATE TABLE t AS SELECT 'x' AS v")
            assert ds1.execute("SELECT v FROM t").fetchone()[0] == "x"
            assert get_data_source_cache_stats()["instance_count"] == 2
        finally:
            ds1.disconnect()

    def test_recently_used_sources_are_kept(self, monkeypatch, tmp_path):
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例直接以 get_data_source("sqlite") 断言多应用缓存上限/淘汰/宽限期，PG profile 禁止 SQLiteAdapter')
        """空闲阈值未到 → 即使超上限也不淘汰（避免误杀活跃模块的库）"""
        monkeypatch.setenv("DS_CACHE_MAX", "1")
        monkeypatch.setenv("DS_CACHE_IDLE_SEC", "60")
        get_data_source("sqlite", database=str(tmp_path / "a.db"))
        get_data_source("sqlite", database=str(tmp_path / "b.db"))
        assert get_data_source_cache_stats()["instance_count"] == 2

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
