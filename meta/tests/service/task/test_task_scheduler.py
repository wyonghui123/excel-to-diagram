import pytest

pytestmark = pytest.mark.integration

# -*- coding: utf-8 -*-
import pytest
import sqlite3
import tempfile
import os
import time
from datetime import datetime
from unittest.mock import MagicMock, patch

from meta.core.task_scheduler import TaskScheduler
from meta.core.task_queue_manager import TaskQueueManager, QueueConfig
from meta.core.task_handler import TaskHandler, TaskResult, TaskExecutionContext


def _wait_db_count(db_path, sql, expected=1, timeout=3.0, interval=0.05):
    """有界等待: 轮询直到查询结果 >= expected 或超时, 返回最后一次 count。"""
    from meta.tests.test_db_support import connect_compat
    deadline = time.monotonic() + timeout
    count = 0
    while True:
        try:
            conn = connect_compat(db_path)
            count = conn.execute(sql).fetchone()[0]
        except Exception:
            count = 0
        if count >= expected or time.monotonic() >= deadline:
            return count
        time.sleep(interval)


_SCHED_TABLES = """
CREATE TABLE IF NOT EXISTS task_queues (
    id INTEGER PRIMARY KEY,
    name VARCHAR(200) UNIQUE NOT NULL,
    description TEXT,
    priority INTEGER NOT NULL DEFAULT 50,
    max_workers INTEGER NOT NULL DEFAULT 3,
    timeout INTEGER NOT NULL DEFAULT 300,
    enabled INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS task_executions (
    id INTEGER PRIMARY KEY,
    name VARCHAR(500),
    task_id INTEGER,
    task_type VARCHAR(100),
    handler VARCHAR(200),
    status VARCHAR(50) DEFAULT 'pending',
    trigger_type VARCHAR(50) DEFAULT 'cron',
    queue VARCHAR(100) DEFAULT 'business',
    priority INTEGER DEFAULT 50,
    timeout INTEGER DEFAULT 300,
    max_retries INTEGER DEFAULT 3,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    duration_ms INTEGER,
    error_message TEXT,
    retry_count INTEGER DEFAULT 0,
    result TEXT,
    queued_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

_COMPAT_DS = {}


def _make_scheduler_db(tmp_path, monkeypatch, filename='task_scheduler.db'):
    from meta.tests.test_db_support import new_compat_conn
    path = str(tmp_path / filename)
    monkeypatch.setenv('SQLITE_DB_PATH', path)
    conn = new_compat_conn(filename, tmp_path=tmp_path)
    conn.executescript(_SCHED_TABLES)
    conn.commit()
    _COMPAT_DS[path] = conn._adapter
    return path


def _scheduler_ds(path):
    return _COMPAT_DS[path]


class MockTaskHandler(TaskHandler):
    def __init__(self, should_succeed=True, result_data=None):
        self.should_succeed = should_succeed
        self.result_data = result_data or {}
        self.call_count = 0
        self.last_params = None
        self.last_context = None
    
    def execute(self, params, context):
        self.call_count += 1
        self.last_params = params
        self.last_context = context
        if self.should_succeed:
            return TaskResult(success=True, data=self.result_data)
        return TaskResult(success=False, error="Mock failure")


class TestTaskQueueManager:
    
    @pytest.fixture
    def queue_manager(self):
        return TaskQueueManager()
    
    def test_register_queue(self, queue_manager):
        config = QueueConfig(name='test', priority=50, max_workers=2)
        queue_manager.register_queue(config)
        
        stats = queue_manager.get_queue_stats()
        assert any(s['name'] == 'test' for s in stats)
    
    def test_register_multiple_queues(self, queue_manager):
        queue_manager.register_queue(QueueConfig(name='high', priority=10, max_workers=2))
        queue_manager.register_queue(QueueConfig(name='low', priority=100, max_workers=1))
        
        stats = queue_manager.get_queue_stats()
        assert len(stats) == 2
    
    def test_register_handler(self, queue_manager):
        handler = MockTaskHandler()
        queue_manager.register_handler('test_handler', handler.execute)
        
        assert 'test_handler' in queue_manager._handlers
    
    def test_submit_to_queue(self, queue_manager):
        queue_manager.register_queue(QueueConfig(name='test', priority=50, max_workers=2))
        
        handler = MockTaskHandler()
        queue_manager.register_handler('test_handler', handler.execute)
        
        result = queue_manager.submit(
            queue_name='test',
            handler_name='test_handler',
            params={},
            context={}
        )
        
        assert result is True
    
    def test_submit_to_nonexistent_queue_fallback(self, queue_manager):
        queue_manager.register_queue(QueueConfig(name='business', priority=50, max_workers=2))
        
        handler = MockTaskHandler()
        queue_manager.register_handler('test_handler', handler.execute)
        
        result = queue_manager.submit(
            queue_name='nonexistent',
            handler_name='test_handler',
            params={},
            context={}
        )
        
        assert result is True
    
    def test_get_queue_stats(self, queue_manager):
        queue_manager.register_queue(QueueConfig(name='test', priority=50, max_workers=3))
        
        stats = queue_manager.get_queue_stats()
        assert len(stats) == 1
        assert stats[0]['name'] == 'test'
        assert stats[0]['priority'] == 50
        assert stats[0]['max_workers'] == 3
    
    def test_shutdown(self, queue_manager):
        queue_manager.register_queue(QueueConfig(name='test', priority=50, max_workers=2))
        
        queue_manager.shutdown()
        
        assert True


class TestTaskSchedulerInit:
    
    @pytest.fixture
    def temp_db(self, tmp_path, monkeypatch):
        path = _make_scheduler_db(tmp_path, monkeypatch, 'task_init.db')
        yield path
        _COMPAT_DS.pop(path, None)

    @pytest.fixture
    def mock_data_source(self, temp_db):
        return _scheduler_ds(temp_db)
    
    def test_init_scheduler(self, mock_data_source):
        scheduler = TaskScheduler(data_source=mock_data_source)
        
        assert scheduler.data_source is not None
        assert scheduler._running is False
        assert len(scheduler._tasks) == 0
    
    def test_register_handler(self, mock_data_source):
        scheduler = TaskScheduler(data_source=mock_data_source)
        handler = MockTaskHandler()
        
        scheduler.register_handler('test_handler', handler)
        
        assert 'test_handler' in scheduler._handlers
    
    def test_register_queue(self, mock_data_source):
        scheduler = TaskScheduler(data_source=mock_data_source)
        
        scheduler.register_queue(QueueConfig(name='test', priority=50, max_workers=2))
        
        stats = scheduler.queue_manager.get_queue_stats()
        assert any(s['name'] == 'test' for s in stats)


class TestTaskSchedulerLifecycle:
    
    @pytest.fixture
    def scheduler_with_db(self, tmp_path, monkeypatch):
        path = _make_scheduler_db(tmp_path, monkeypatch, 'task_lifecycle.db')
        try:
            ds = _scheduler_ds(path)

            scheduler = TaskScheduler(data_source=ds)
            scheduler.register_queue(QueueConfig(name='business', priority=50, max_workers=2))

            yield scheduler, path

            if scheduler.is_running():
                scheduler.stop()
        finally:
            _COMPAT_DS.pop(path, None)
    
    def test_start_scheduler(self, scheduler_with_db):
        from meta.core.task_scheduler import DISABLE_TASK_SCHEDULER
        if DISABLE_TASK_SCHEDULER:
            pytest.skip("TaskScheduler disabled in test environment")
        
        try:
            scheduler, _ = scheduler_with_db
            
            scheduler.start()
            
            assert scheduler.is_running() is True
            
            scheduler.stop()
            assert scheduler.is_running() is False
        except Exception as e:
            pytest.fail(f"TaskScheduler disabled: {e}")
    
    def test_stop_scheduler(self, scheduler_with_db):
        from meta.core.task_scheduler import DISABLE_TASK_SCHEDULER
        if DISABLE_TASK_SCHEDULER:
            pytest.skip("TaskScheduler disabled in test environment")
        
        try:
            scheduler, _ = scheduler_with_db
            
            scheduler.start()
            assert scheduler.is_running() is True
            
            scheduler.stop()
            
            assert scheduler.is_running() is False
        except Exception as e:
            pytest.fail(f"TaskScheduler disabled: {e}")
    
    def test_get_status(self, scheduler_with_db):
        try:
            scheduler, _ = scheduler_with_db
            scheduler.register_queue(QueueConfig(name='test', priority=50, max_workers=2))
            
            status = scheduler.get_status()
            
            assert 'running' in status
            assert 'task_count' in status
            assert 'queue_stats' in status
        except Exception as e:
            pytest.fail(f"TaskScheduler disabled: {e}")
    
    def test_reload(self, scheduler_with_db):
        try:
            scheduler, _ = scheduler_with_db
            
            scheduler.reload()
            
            assert True
        except Exception as e:
            pytest.fail(f"TaskScheduler disabled: {e}")


class TestTaskSchedulerFailureRetry:
    
    @pytest.fixture
    def retry_scheduler(self, tmp_path, monkeypatch):
        path = _make_scheduler_db(tmp_path, monkeypatch, 'task_retry.db')
        ds = _scheduler_ds(path)

        scheduler = TaskScheduler(data_source=ds)
        scheduler.register_queue(QueueConfig(name='business', priority=50, max_workers=2))

        yield scheduler, path

        if scheduler.is_running():
            scheduler.stop()
        _COMPAT_DS.pop(path, None)
    
    def test_execution_record_created(self, retry_scheduler):
        scheduler, db_path = retry_scheduler

        handler = MockTaskHandler(should_succeed=False)
        scheduler.register_handler('failing_handler', handler)

        scheduler.start()

        task = {
            'id': 1, 'name': 'Retry Task', 'handler': 'failing_handler',
            'queue': 'business', 'max_retries': 3, 'handler_config': '',
        }
        scheduler._execute_task(1, task)
        
        _wait_db_count(db_path, "SELECT COUNT(*) FROM task_executions", expected=1)
        
        from meta.tests.test_db_support import connect_compat
        conn = connect_compat(db_path)
        cursor = conn.execute("SELECT COUNT(*) FROM task_executions")
        count = cursor.fetchone()[0]
        
        assert count >= 1
        
        scheduler.stop()


# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
