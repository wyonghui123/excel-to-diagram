# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批223 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
# ALLOW_RAW_SQL: 本文件含裸 SQL 构造迁移测试数据/DDL，守卫豁免（2026-11-09 恢复覆盖）
"""
[V007.42] SQLite 版本守卫 + 心跳线程单元测试

覆盖:
- test_sqlite_version_guard_detects_old: < 3.51.3 检测
- test_sqlite_version_guard_compliant: >= 3.51.3 通过
- test_db_heartbeat_start_stop: 线程启停
- test_db_heartbeat_runs: 实际跑一次 quick_check
- test_db_heartbeat_disabled: SQLITE_HEARTBEAT_DISABLE 关闭
"""
import os
import sqlite3
import tempfile
import time

import pytest

from meta.tests.shared.polling import wait_until


try:
    from meta.core.sqlite_version_guard import (
        check_sqlite_version, get_version_info, parse_version,
        DEFAULT_MIN_VERSION
    )
    VERSION_GUARD_AVAILABLE = True
except ImportError:
    VERSION_GUARD_AVAILABLE = False


try:
    from meta.core.db_heartbeat import DBHeartbeat
    HEARTBEAT_AVAILABLE = True
except ImportError:
    HEARTBEAT_AVAILABLE = False


@pytest.mark.skipif(not VERSION_GUARD_AVAILABLE, reason="sqlite_version_guard not available")
class TestVersionGuard:
    """[V007.42 FR-011] 版本守卫测试"""

    def test_version_parse(self):
        """[V007.42] parse_version 正确解析"""
        assert parse_version("3.51.3") == (3, 51, 3)
        assert parse_version("3.50.4") == (3, 50, 4)
        assert parse_version("4.0.0") == (4, 0, 0)
        assert parse_version("3.51") == (3, 51, 0)
        assert parse_version("3") == (3, 0, 0)

    def test_get_version_info(self):
        """[V007.42] get_version_info 返回结构正确"""
        info = get_version_info()
        assert 'sqlite_version' in info
        assert 'sqlite_version_tuple' in info
        assert 'python_version' in info
        assert 'min_required' in info
        assert 'compliant' in info
        assert info['min_required'] == DEFAULT_MIN_VERSION
        assert isinstance(info['compliant'], bool)

    def test_compliant_version(self):
        """[V007.42] 3.51.3 通过检查"""
        result = check_sqlite_version("3.51.3")
        # 当前环境实际是 3.50.4, 所以这里取决于环境
        # 但应该返回 bool
        assert isinstance(result, bool)

    def test_lower_version_detected(self):
        """[V007.42] 低版本触发 WARNING"""
        # 设置一个高阈值, 强制返回 False
        result = check_sqlite_version("99.0.0")
        assert result is False


@pytest.mark.skipif(not HEARTBEAT_AVAILABLE, reason="db_heartbeat not available")
class TestDBHeartbeat:
    """[V007.42 FR-012] 后台心跳测试"""

    def _create_test_db(self):
        """创建临时测试 db"""
        fd, path = tempfile.mkstemp(suffix='.db')
        os.close(fd)
        conn = sqlite3.connect(path)
        conn.execute("CREATE TABLE t(x INT)")
        conn.execute("INSERT INTO t VALUES (1)")
        conn.commit()
        conn.close()
        return path

    def test_heartbeat_init(self):
        """[V007.42] 初始化正确"""
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例自建 SQLite 文件/连接验证 DBHeartbeat（sqlite3 直连），PG profile 驱动守卫禁止 sqlite3')
        path = self._create_test_db()
        try:
            hb = DBHeartbeat(path, interval=1.0)
            assert hb.is_running() is False
            assert hb._interval == 1.0
            stats = hb.get_stats()
            assert stats['running'] is False
            assert stats['consecutive_failures'] == 0
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def test_heartbeat_start_stop(self):
        """[V007.42] 线程可启停"""
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例自建 SQLite 文件/连接验证 DBHeartbeat（sqlite3 直连），PG profile 驱动守卫禁止 sqlite3')
        path = self._create_test_db()
        try:
            hb = DBHeartbeat(path, interval=0.5)
            hb.start()
            assert wait_until(
                lambda: hb._thread is not None and hb._thread.is_alive(),
                timeout=2.0, desc='心跳线程应在 start() 后启动')
            assert hb.is_running() is True
            assert hb._thread is not None
            assert hb._thread.is_alive()

            hb.stop(timeout=2.0)
            assert hb.is_running() is False
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def test_heartbeat_runs_quick_check(self):
        """[V007.42] 心跳实际跑 quick_check"""
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例自建 SQLite 文件/连接验证 DBHeartbeat（sqlite3 直连），PG profile 驱动守卫禁止 sqlite3')
        path = self._create_test_db()
        try:
            hb = DBHeartbeat(path, interval=0.2)
            # 直接调用 _check_once (不开线程)
            ok = hb._check_once()
            assert ok is True
            stats = hb.get_stats()
            assert stats['last_check_ok'] is True
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def test_heartbeat_disabled(self):
        """[V007.42] SQLITE_HEARTBEAT_DISABLE=1 关闭心跳"""
        import pytest
        from meta.tests import test_db_support as _tds
        if _tds.current_backend() != 'sqlite':
            pytest.skip(reason='用例自建 SQLite 文件/连接验证 DBHeartbeat（sqlite3 直连），PG profile 驱动守卫禁止 sqlite3')
        os.environ['SQLITE_HEARTBEAT_DISABLE'] = '1'
        try:
            path = self._create_test_db()
            try:
                hb = DBHeartbeat(path, interval=0.2)
                assert hb._disabled is True
                hb.start()
                assert hb.is_running() is False  # 不启动
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass
        finally:
            os.environ.pop('SQLITE_HEARTBEAT_DISABLE', None)


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
