# ALLOW_RAW_SQL: 本文件含裸 SQL 构造迁移 runner / history 测试数据与 DDL，守卫豁免
# -*- coding: utf-8 -*-
"""迁移执行器 / Schema 轨适配器 / 端到端 run / superseded 归档 合并测试。

覆盖:
  · MigrationRunner：schema_migrations DDL / 查询 / 记录 / SQL 切分 / 通知迁移；
  · SchemaAdapter：plan 只读、verify 漂移、simulate 不支持、apply 幂等、rollback 最近一版；
  · run 集成：v293 seed job → create_run(tenant) → 内核 plan/verify → 账本落库；
  · superseded：名单加载（忽略注释/空白）与 v300 失败记录归档。
"""

import json
import os
import sqlite3
import tempfile
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from meta.core.job_executor_registry import JobContext
from meta.core.job_run_store import JobRunStore
from meta.core.migration import errors
from meta.core.migration.kernel import MigrationKernel
from meta.core.migration.protocol import MigrationPlan
from meta.core.migration.registry import AdapterRegistry
from meta.core.migration.schema_adapter import SchemaAdapter
from meta.core.migration_runner import MigrationRunner, _load_superseded
from meta.core.tenant_context import tenant_scope
from meta.migrations import v246__background_job_infrastructure as v246
from meta.migrations import v293__migration_profiles as v293
from meta.migrations import v300__mark_superseded_migrations as v300
from meta.tests import inventory_test_doubles as inv

pytestmark = pytest.mark.unit


# ── MigrationRunner（COV-007）──────────────────────────────────────────

def _make_cursor(rows):
    """模拟 DB cursor（execute 返回的对象）"""
    cursor = MagicMock()
    cursor.fetchall = MagicMock(return_value=rows)
    cursor.fetchone = MagicMock(return_value=rows[0] if rows else None)
    return cursor


def _make_data_source(executed_migrations=None, executed_one=None):
    """构造 data_source mock：execute() 返回 cursor"""
    ds = MagicMock()
    ds.in_transaction = False
    ds.commit = MagicMock()
    if executed_migrations is not None:
        # SELECT migration_name 返回多行
        cursor = _make_cursor([(name,) for name in executed_migrations])
        ds.execute = MagicMock(return_value=cursor)
    elif executed_one is not None:
        # SELECT 1 WHERE 返回单行
        cursor = _make_cursor([(1,)] if executed_one else [])
        ds.execute = MagicMock(return_value=cursor)
    else:
        # 默认：execute 总是返回一个空 cursor
        ds.execute = MagicMock(return_value=_make_cursor([]))
    return ds


class TestMigrationRunner:
    """MigrationRunner 单元测试 (COV-007)"""

    def test_ensure_migrations_table_executes_ddl(self):
        """ensure_migrations_table 执行 CREATE TABLE"""
        from meta.core.migration_runner import MigrationRunner
        ds = _make_data_source()
        runner = MigrationRunner(ds, migrations_dir=tempfile.mkdtemp())
        runner.ensure_migrations_table()
        ds.execute.assert_called()
        calls = [c[0][0] for c in ds.execute.call_args_list]
        assert any('CREATE TABLE' in sql and 'schema_migrations' in sql for sql in calls)

    def test_get_executed_migrations_returns_list(self):
        """get_executed_migrations 返回 list[str]"""
        from meta.core.migration_runner import MigrationRunner
        ds = _make_data_source(executed_migrations=['001_init.sql', '002_add_user.sql'])
        runner = MigrationRunner(ds, migrations_dir=tempfile.mkdtemp())
        result = runner.get_executed_migrations()
        assert isinstance(result, list)
        assert '001_init.sql' in result
        assert '002_add_user.sql' in result

    def test_is_migration_executed_returns_bool(self):
        """is_migration_executed 返回 bool"""
        from meta.core.migration_runner import MigrationRunner
        # 第一次查询返回行（有），第二次返回空（无）
        ds1 = _make_data_source(executed_one=True)
        runner1 = MigrationRunner(ds1, migrations_dir=tempfile.mkdtemp())
        assert runner1.is_migration_executed('001_init.sql') is True

        ds2 = _make_data_source(executed_one=False)
        runner2 = MigrationRunner(ds2, migrations_dir=tempfile.mkdtemp())
        assert runner2.is_migration_executed('999_not.sql') is False

    def test_record_migration_inserts_row(self):
        """record_migration 调用 execute 插入记录"""
        from meta.core.migration_runner import MigrationRunner
        ds = _make_data_source()
        runner = MigrationRunner(ds, migrations_dir=tempfile.mkdtemp())
        runner.record_migration('001_test.sql', checksum='abc123')
        ds.execute.assert_called()
        sql = ds.execute.call_args[0][0]
        assert 'INSERT' in sql
        assert 'schema_migrations' in sql
        # P1 增强后为 8 元组 (name, checksum, executed_by, execution_time_ms,
        # backup_path, status, error_message, environment)
        assert ds.execute.call_args[0][1] == (
            '001_test.sql', 'abc123', None, None, None, 'SUCCESS', None, None
        )

    def test_parse_sql_statements_splits_correctly(self):
        """_parse_sql_statements 正确切分多条 SQL"""
        from meta.core.migration_runner import MigrationRunner
        ds = _make_data_source()
        runner = MigrationRunner(ds, migrations_dir=tempfile.mkdtemp())
        content = """
        CREATE TABLE a (id INT);
        CREATE TABLE b (id INT);
        INSERT INTO c VALUES (1);
        """
        stmts = runner._parse_sql_statements(content)
        assert len(stmts) == 3
        assert 'CREATE TABLE a' in stmts[0]
        assert 'CREATE TABLE b' in stmts[1]
        assert 'INSERT INTO c' in stmts[2]

    def test_parse_sql_statements_skips_comments(self):
        """_parse_sql_statements 跳过 -- 注释行"""
        from meta.core.migration_runner import MigrationRunner
        ds = _make_data_source()
        runner = MigrationRunner(ds, migrations_dir=tempfile.mkdtemp())
        content = """
        -- This is a comment
        CREATE TABLE a (id INT);
        -- Another comment
        CREATE TABLE b (id INT);
        """
        stmts = runner._parse_sql_statements(content)
        # _parse_sql_statements 跳过整行以 -- 开头的行（保留非注释行）
        # 预期：注释行被跳过，但 CREATE TABLE 语句保留
        assert len(stmts) >= 2
        for s in stmts:
            assert '-- This is a comment' not in s
            assert '-- Another comment' not in s

    def test_default_migrations_dir_returns_existing_path(self):
        """_get_default_migrations_dir 返回存在的路径"""
        from meta.core.migration_runner import MigrationRunner
        ds = MagicMock()
        runner = MigrationRunner(ds)
        path = runner._get_default_migrations_dir()
        assert isinstance(path, str)
        assert os.path.isdir(path)

    def test_run_change_notification_migration_runs_known_migration(self):
        """run_change_notification_migration 触发指定 SQL 迁移并返回状态"""
        from meta.core.migration_runner import MigrationRunner
        ds = MagicMock()
        ds.in_transaction = False
        runner = MigrationRunner(ds)
        # 隔离外部副作用：直接 patch 内部方法
        with patch.object(runner, 'ensure_migrations_table') as mock_ensure, \
             patch.object(runner, 'run_migration', return_value=True) as mock_run:
            result = runner.run_change_notification_migration()
        # 调用顺序：先 ensure_migrations_table, 再按序执行已知迁移
        assert mock_ensure.called
        assert [c.args[0] for c in mock_run.call_args_list] == [
            'add_change_notification_tables.sql',
            'add_notification_inbox_tables.sql',
            'add_change_event_retry_columns.sql',
            'v283__notification_rule_delivery.py',
            'v287__message_center_messages.py',
            'v288__subscription_channel_vocabulary.py',
        ]
        assert result is True

    def test_run_change_notification_migration_module_function(self):
        """模块级 init_change_notification_tables 创建一个 runner 并委派"""
        from meta.core import migration_runner as mod
        ds = MagicMock()
        ds.in_transaction = False
        # 直接调用模块级便捷函数
        with patch.object(mod.MigrationRunner, 'run_change_notification_migration',
                          return_value=True) as mock_method:
            result = mod.init_change_notification_tables(ds)
        mock_method.assert_called_once_with()
        assert result is True


# ── Schema 轨适配器（FR-003）───────────────────────────────────────────

SCHEMA_EXPECTED = {
    'items': {
        'columns': {
            'id': {'type': 'INTEGER', 'check': None},
            'name': {'type': 'TEXT', 'check': None},
            'qty': {'type': 'INTEGER', 'check': None},
        }
    }
}


def _ds(with_qty=False):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    qty = ', qty INTEGER' if with_qty else ''
    conn.execute('CREATE TABLE items (id INTEGER, name TEXT%s)' % qty)
    return conn, inv.MemDS(conn)


def _schema_ctx(cancel=False):
    event = threading.Event()
    if cancel:
        event.set()
    return JobContext(run_id=1, job_code='migration.run', params={},
                      attempt=1, deadline_monotonic=time.monotonic() + 60,
                      cancel_event=event, store=None)


def _schema_plan():
    return MigrationPlan(kind='schema', target='schema')


def test_plan_is_read_only_and_lists_missing_column():
    conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: SCHEMA_EXPECTED)
    before = conn.total_changes

    plan = adapter.plan(_schema_ctx(), {'target': 'schema'})

    assert [s.action for s in plan.steps] == ['add_column']
    assert plan.steps[0].object == 'items'
    assert 'items.qty' in plan.steps[0].reason
    assert conn.total_changes == before


def test_verify_fails_on_drift_then_passes():
    conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: SCHEMA_EXPECTED)

    first = adapter.verify(_schema_ctx(), _schema_plan())
    assert first.ok is False
    assert any('items.qty' in str(item['detail'])
               for item in first.mismatches)

    conn.execute('ALTER TABLE items ADD COLUMN qty INTEGER')
    second = adapter.verify(_schema_ctx(), _schema_plan())
    assert second.ok is True
    assert second.mismatches == []


def test_simulate_not_allowed():
    _conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: SCHEMA_EXPECTED)
    with pytest.raises(Exception) as exc:
        adapter.simulate(_schema_ctx(), _schema_plan())
    assert getattr(exc.value, 'code', '') == errors.MODE_NOT_ALLOWED


def _adapter_with_runner(executed, pending=0, rollback_ok=True):
    conn, ds = _ds()
    adapter = SchemaAdapter(ds, schema_provider=lambda: SCHEMA_EXPECTED)

    class _Runner:
        def __init__(self):
            self.executed = list(executed)
            self.rolled = []

        def get_executed_migrations(self):
            return list(self.executed)

        def run_pending_migrations(self):
            self.executed.append('v999__new.py')
            return pending

        def rollback_migration(self, name):
            self.rolled.append(name)
            return rollback_ok

    runner = _Runner()
    adapter._runner = lambda: runner
    return adapter, runner


def test_apply_reports_executed_migrations():
    adapter, runner = _adapter_with_runner([], pending=0)
    steps = adapter.apply(_schema_ctx(), _schema_plan())

    # run_pending_migrations 追加了 v999，故应报告一条执行结果
    assert len(steps) == 1 and steps[0].step == 'v999__new.py'


def test_apply_cancel_short_circuits():
    adapter, runner = _adapter_with_runner([], pending=0)
    with pytest.raises(Exception) as exc:
        adapter.apply(_schema_ctx(cancel=True), _schema_plan())
    assert getattr(exc.value, 'code', '') == errors.APPLY_FAILED
    assert runner.rolled == []


def test_rollback_only_latest():
    adapter, runner = _adapter_with_runner(['v001__a.py', 'v002__b.py'])
    steps = adapter.rollback(_schema_ctx(), _schema_plan())

    assert [s.step for s in steps] == ['v002__b.py']
    assert runner.rolled == ['v002__b.py']


def test_rollback_without_history():
    adapter, _runner = _adapter_with_runner([])
    with pytest.raises(Exception) as exc:
        adapter.rollback(_schema_ctx(), _schema_plan())
    assert getattr(exc.value, 'code', '') == errors.ROLLBACK_UNAVAILABLE


# ── 迁移作业集成（M1-12）───────────────────────────────────────────────

RUN_EXPECTED = {
    'items': {'columns': {'id': {'type': 'INTEGER', 'check': None},
                          'name': {'type': 'TEXT', 'check': None}}},
}


@pytest.fixture()
def env():
    conn = sqlite3.connect(':memory:', isolation_level=None)
    v246._do_tables(conn)
    v246._do_indexes(conn)
    v246._do_job_definitions(conn)
    v246._do_triggers(conn)
    # v286 给 task_runs 加过 tenant_id；此处按生产列形状补齐。
    conn.execute('ALTER TABLE task_runs ADD COLUMN tenant_id INTEGER '
                 'NOT NULL DEFAULT 1')
    v293._do_job_definition(conn)
    conn.execute('CREATE TABLE items (id INTEGER, name TEXT)')

    ds = inv.MemDS(conn)
    store = JobRunStore(ds)
    registry = AdapterRegistry()
    registry.register(SchemaAdapter(ds, schema_provider=lambda: RUN_EXPECTED))
    kernel = MigrationKernel(ds, store=store, registry=registry)
    kernel._audit = lambda *a, **k: None
    try:
        yield conn, ds, store, kernel
    finally:
        conn.close()


def _run_ctx(run_id, params, store):
    return JobContext(run_id=run_id, job_code='migration.run', params=params,
                      attempt=1, deadline_monotonic=time.monotonic() + 60,
                      cancel_event=threading.Event(), store=store)


def _create(store, mode, options=None, tenant_id=5):
    params = {'kind': 'schema', 'mode': mode, 'target': 'schema',
              'options': options or {}}
    run_id = store.create_run('migration.run', params=params,
                              tenant_id=tenant_id)
    return run_id, params


def _execute(store, kernel, run_id, params):
    assert store.claim(run_id, 'w-%s' % run_id) is True
    assert store.start(run_id, 'w-%s' % run_id) is True
    result = kernel.run(_run_ctx(run_id, params, store))
    store.finish(run_id, 'w-%s' % run_id, result.success,
                 result=result.data, error=result.error)
    return result


def test_seeded_job_definition(env):
    conn, _ds, _store, _kernel = env
    row = conn.execute(
        'SELECT status, concurrency_group, handler FROM job_definitions '
        'WHERE code=?', ['migration.run']).fetchone()

    assert row == ('inactive', 'migration', 'migration.run')


def test_plan_then_verify_persisted_to_task_runs(env):
    conn, _ds, store, kernel = env

    run_id, params = _create(store, 'plan')
    planned = _execute(store, kernel, run_id, params)
    assert planned.success is True

    with tenant_scope(5):
        run = store.get_run(run_id)
    assert run['status'] == 'succeeded'
    assert run['tenant_id'] == 5
    stored = json.loads(run['result'])
    assert stored['plan_hash'] == planned.data['plan_hash']
    assert stored['partial'] is False

    run2, params2 = _create(store, 'verify',
                            {'plan_hash': planned.data['plan_hash']})
    verified = _execute(store, kernel, run2, params2)
    assert verified.success is True
    assert verified.data['ok'] is True

    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'schema_migrations' not in tables  # plan/verify 不触碰结构账本


# ── superseded 名单 + v300 失败记录归档 ────────────────────────────────

def test_load_superseded_ignores_comments_and_blanks(tmp_path):
    path = tmp_path / 'superseded.txt'
    path.write_text('# 说明\n\nfoo.py  # 理由\nbar.sql\n', encoding='utf-8')

    assert _load_superseded(str(tmp_path)) == {'foo.py', 'bar.sql'}


def test_load_superseded_missing_file_is_empty(tmp_path):
    assert _load_superseded(str(tmp_path)) == set()


def test_runner_loads_superseded_from_migrations_dir(tmp_path):
    (tmp_path / 'superseded.txt').write_text('legacy.py\n', encoding='utf-8')
    runner = MigrationRunner(object(), migrations_dir=str(tmp_path))

    assert 'legacy.py' in runner.superseded_migrations


def _history_db(tmp_path):
    path = tmp_path / 'history.db'
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE schema_migrations (id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "migration_name TEXT UNIQUE, status TEXT, error_message TEXT)")
    for name in v300.SUPERSEDED:
        conn.execute(
            "INSERT INTO schema_migrations (migration_name, status, error_message) "
            "VALUES (?, 'FAILED', 'legacy failure')", [name])
    conn.execute(
        "INSERT INTO schema_migrations (migration_name, status) "
        "VALUES ('v301__future.py', 'SUCCESS')")
    conn.commit()
    conn.close()
    return path


def test_v300_marks_failed_as_superseded_idempotently(tmp_path):
    db = _history_db(tmp_path)

    assert v300.migrate(str(db)) is True
    assert v300.migrate(str(db)) is True
    assert v300.verify(str(db)) is True

    conn = sqlite3.connect(str(db))
    statuses = conn.execute(
        "SELECT status FROM schema_migrations WHERE migration_name IN (%s)"
        % ','.join('?' * len(v300.SUPERSEDED)), list(v300.SUPERSEDED)).fetchall()
    conn.close()
    assert {s[0] for s in statuses} == {'SUPERSEDED'}

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
