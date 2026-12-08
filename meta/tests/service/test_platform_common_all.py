# -*- coding: utf-8 -*-
"""平台通用能力单测合并版（无 pytestmark）。

覆盖:
- [M2 2026-11-16] 平台通用件契约：outbox 可靠性 / 通知模板 / 幂等键 /
  审计保留 / 迁移 v230 幂等（§6.5.7 ~ §6.5.10；D-PC-04/07/11/12/14/16）
- [平台模块启用开关 / roadmap v1.32.0 §6.2.4] 模块黑名单语义、解析缓存、
  登记表常量、无效禁用探测、/health 暴露、server blueprint 与菜单种子门控
- 平台调度器回归：platform_tick 从遗留调度器迁到进程内调度器
  （cron 等价 / 遗留调度器静默跳过 / 执行契约 / 启动接线锁定）

合并来源: test_platform_common_m2.py / test_platform_modules_20261013.py /
          test_platform_scheduler.py
"""
import json
import logging
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from meta.core import idempotency
from meta.core.decision_effect import build_effect_key
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
    ensure_outbox_table,
    fetch_pending,
    mark_delivered,
    mark_failed,
    outbox_stats,
    replay_dead,
    replay_dead_range,
)
from meta.core.models import AuditConfig, MetaObject
from meta.core.yaml_loader import parse_audit_config
from meta.services import notification_template_service as templates

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from meta.core import platform_modules  # noqa: E402
from meta.core.platform_modules import (  # noqa: E402
    CLOSABLE_PLATFORM_MODULES,
    ENV_DISABLED_PLATFORM_MODULES,
    KNOWN_PLATFORM_MODULES,
    clear_cache,
    disabled_modules,
    ineffective_disables,
    is_module_enabled,
)
from meta.core.platform_scheduler import (  # noqa: E402
    PLATFORM_JOB_CODES,
    PLATFORM_JOBS,
    PlatformScheduler,
)


# ── 来源 test_platform_common_m2.py：outbox / 通知模板 / 幂等 / 审计保留 ──

T0 = datetime(2026, 11, 16, 12, 0, 0, tzinfo=timezone.utc)


# ─────────────────────────────────────────────────────────────────────────────
# outbox 可靠性（M2-01 / D-PC-11 / D-PC-12）
# ─────────────────────────────────────────────────────────────────────────────

def _outbox_ds():
    conn = sqlite3.connect(':memory:')
    ensure_outbox_table(conn)
    return conn


def _contract(name='bo.status_changed'):
    return PublisherContract(app_id='demo', name=name, entity='order',
                             trigger='after_update')


def _enqueue(conn, entity_id=1, transaction_id='txn-1', dedupe_key=None):
    return enqueue_event(conn, _contract(), entity_id,
                         {'status': 'shipped'}, transaction_id,
                         dedupe_key=dedupe_key)


def test_outbox_backoff_dead_and_replay(monkeypatch):
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '1')
    conn = _outbox_ds()
    assert _enqueue(conn)
    assert len(fetch_pending(conn, now=T0)) == 1

    # 第 1 次失败 → 退避 2**1 = 2s
    assert mark_failed(conn, 1, 'boom', max_attempts=3, now=T0) == 'pending'
    assert fetch_pending(conn, now=T0) == []
    assert len(fetch_pending(conn, now=T0 + timedelta(seconds=3))) == 1
    assert outbox_stats(conn, now=T0 + timedelta(seconds=3))['pending'] == 1

    # 第 2 次失败 → 4s；第 3 次失败 → 死信
    mark_failed(conn, 1, 'boom', max_attempts=3, now=T0)
    assert mark_failed(conn, 1, 'boom', max_attempts=3, now=T0) == 'dead'
    assert fetch_pending(conn, now=T0 + timedelta(hours=1)) == []
    stats = outbox_stats(conn, now=T0)
    assert stats['dead'] == 1
    assert stats['pending'] == 0

    # 重放死信：回到 pending、attempts 归零；非 dead 行重放返回 False
    assert replay_dead(conn, 1) is True
    assert len(fetch_pending(conn, now=T0)) == 1
    assert replay_dead(conn, 1) is False


def test_outbox_replay_dead_range_by_dead_at(monkeypatch):
    """按 dead_at 时间区间重放：左闭右开，单边过滤与 limit 均生效。"""
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '0')
    conn = _outbox_ds()
    for entity_id in (1, 2, 3):
        _enqueue(conn, entity_id=entity_id, transaction_id='txn-%s' % entity_id)

    t1 = T0
    t2 = T0 + timedelta(hours=1)
    t3 = T0 + timedelta(hours=2)
    mark_failed(conn, 1, 'boom', max_attempts=1, now=t1)
    mark_failed(conn, 2, 'boom', max_attempts=1, now=t2)
    mark_failed(conn, 3, 'boom', max_attempts=1, now=t3)

    # [t1, t3) → 仅 1、2（右开区间不含 t3）
    assert replay_dead_range(conn, from_at=t1, to_at=t3) == [1, 2]
    # 已重放的不再命中；单边下界命中 3
    assert replay_dead_range(conn, from_at=t3) == [3]
    # 区间外 → 空列表
    assert replay_dead_range(conn, from_at=t3 + timedelta(hours=1)) == []


def test_outbox_replay_dead_range_limit_and_validation(monkeypatch):
    """limit 限制单批行数；缺少时间边界 / 非法时间 → ValueError。"""
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '0')
    conn = _outbox_ds()
    for entity_id in (1, 2):
        _enqueue(conn, entity_id=entity_id, transaction_id='txn-%s' % entity_id)
    mark_failed(conn, 1, 'boom', max_attempts=1, now=T0)
    mark_failed(conn, 2, 'boom', max_attempts=1,
                now=T0 + timedelta(minutes=1))

    assert replay_dead_range(conn, from_at=T0, to_at=T0 + timedelta(hours=1),
                             limit=1) == [1]
    assert replay_dead_range(conn, from_at=T0, to_at=T0 + timedelta(hours=1),
                             limit=1) == [2]

    with pytest.raises(ValueError):
        replay_dead_range(conn)
    with pytest.raises(ValueError):
        replay_dead_range(conn, from_at='not-a-date')


def test_outbox_backoff_disabled_retries_immediately(monkeypatch):
    monkeypatch.setenv('OUTBOX_RETRY_BACKOFF', '0')
    conn = _outbox_ds()
    _enqueue(conn)
    assert mark_failed(conn, 1, 'boom', max_attempts=3, now=T0) == 'pending'
    assert len(fetch_pending(conn, now=T0)) == 1


def test_outbox_dedupe_key_is_idempotent():
    conn = _outbox_ds()
    key = build_dedupe_key('bo.status_changed', 'order', 1, 'a->b')
    first = _enqueue(conn, dedupe_key=key)
    second = _enqueue(conn, transaction_id='txn-2', dedupe_key=key)
    assert first and second == first
    assert outbox_stats(conn)['pending'] == 1
    # 同一业务键在不同实体/状态指纹下不冲突
    assert build_dedupe_key('bo.status_changed', 'order', 2, 'a->b') != key


def test_outbox_stats_delivered_24h():
    conn = _outbox_ds()
    _enqueue(conn)
    mark_delivered(conn, 1, now=T0)
    stats = outbox_stats(conn, now=T0 + timedelta(hours=1))
    assert stats == {'pending': 0, 'oldest_age_seconds': 0, 'dead': 0,
                     'delivered_24h': 1}
    # 24h 窗口外的投递不计入
    later = outbox_stats(conn, now=T0 + timedelta(hours=30))
    assert later['delivered_24h'] == 0


# ─────────────────────────────────────────────────────────────────────────────
# 通知模板（M2-02 / D-PC-04）
# ─────────────────────────────────────────────────────────────────────────────

def _template_ds():
    conn = sqlite3.connect(':memory:')
    assert templates.ensure_notification_templates(conn) == 5
    assert templates.ensure_notification_templates(conn) == 0
    return conn


def test_notification_templates_seed_and_render():
    conn = _template_ds()
    template = templates.get_template(conn, 'approval.pending')
    assert template is not None
    assert template['channels'] == ('in_app', 'email')

    rendered = templates.render_template(template, {'title': '采购单 A'})
    assert '采购单 A' in rendered['subject']
    # 缺变量保留占位符，并收集到 missing
    assert '{doc_no}' in rendered['body']
    assert 'doc_no' in rendered['missing']
    assert 'applicant' in rendered['missing']
    assert templates.channel_supported(template, 'email') is True
    assert templates.channel_supported(template, 'webhook') is False


def test_notification_template_channel_skip():
    conn = _template_ds()
    result = templates.render_for_event(
        conn, 'export.generated',
        {'title': '导出任务 1', 'file_name': 'a.xlsx'}, channel='email')
    assert result is not None
    assert result['channel_supported'] is False
    assert '导出' in result['subject']

    disabled = templates.get_template(conn, 'not.exists')
    assert disabled is None


def test_notification_event_name_from_payload():
    event = {'payload': json.dumps({'notification_event': 'approval.pending'})}
    assert templates.notification_event_name(event) == 'approval.pending'
    assert templates.notification_event_name({'payload': {'title': 'x'}}) is None
    assert templates.notification_event_name({}) is None


# ─────────────────────────────────────────────────────────────────────────────
# 幂等键（M2-03 / D-PC-07 / D-PC-14）
# ─────────────────────────────────────────────────────────────────────────────

def test_build_key_formats():
    assert idempotency.build_key('import', 'JOB-1') == 'import:JOB-1:1'
    assert idempotency.build_key('export', 'JOB-2', 3) == 'export:JOB-2:3'
    # scope=None 保持 decision_effect 旧格式
    assert idempotency.build_key(None, 'T-1', 1, 1) == 'T-1:1'
    assert idempotency.build_key(None, 'T-1', 1, 2) == 'T-1:1:s2'
    assert idempotency.build_key('decision', 'T-1', 2, 3) == 'decision:T-1:2:s3'

    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.build_key('a:b', 'x')
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.build_key('import', '')
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.build_key('import', 'x', 0)


def test_decision_effect_key_delegates_without_format_change():
    assert build_effect_key('T-1', 1, 1) == 'T-1:1'
    assert build_effect_key('T-1', 1, 2) == 'T-1:1:s2'
    assert build_effect_key('T-1', 2, 1) == 'T-1:2'


def test_read_client_key_and_pii_guard():
    assert idempotency.read_client_key({'Idempotency-Key': ' abc-123 '}) == 'abc-123'
    assert idempotency.read_client_key({'idempotency-key': 'k-1'}) == 'k-1'
    assert idempotency.read_client_key({}) is None

    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.read_client_key({'Idempotency-Key': 'user@example.com'})
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.read_client_key({'Idempotency-Key': '13800138000'})
    with pytest.raises(idempotency.IdempotencyKeyError):
        idempotency.assert_key_sane('x' * (idempotency.MAX_KEY_LENGTH + 1))


def test_fingerprint_payload_is_order_insensitive():
    fp = idempotency.fingerprint_payload
    assert fp({'a': 1, 'b': 2}) == fp({'b': 2, 'a': 1})
    assert fp({'a': 1}) != fp({'a': 2})


# ─────────────────────────────────────────────────────────────────────────────
# 审计保留（M2-04 / D-PC-16）
# ─────────────────────────────────────────────────────────────────────────────

def test_audit_retention_defaults_and_yaml_override():
    meta = MetaObject(id='bo_demo', name='演示', table_name='bo_demo')
    assert isinstance(meta.audit, AuditConfig)
    # [P4-5b] 未声明 = None（继承 category 保留期），不再内置 18 个月默认
    assert meta.audit_retention_months is None

    meta.audit.retention_months = 24
    assert meta.audit_retention_months == 24

    meta.audit.retention_months = 0
    assert meta.audit_retention_months is None

    assert parse_audit_config({'retention_months': 6}).retention_months == 6
    assert parse_audit_config({}).retention_months is None
    assert parse_audit_config({'retention_months': 'bad'}).retention_months is None


# ─────────────────────────────────────────────────────────────────────────────
# 迁移 v230 幂等（outbox 列 / 模板表 / 投递回链）
# ─────────────────────────────────────────────────────────────────────────────

def test_migration_v230_is_idempotent(tmp_path):
    from meta.migrations.v230__platform_common_capabilities import migrate, verify

    db = tmp_path / 'demo.db'
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE event_outbox (id INTEGER PRIMARY KEY, '
                 'event_name TEXT NOT NULL, status TEXT NOT NULL DEFAULT '
                 "'pending', created_at TEXT NOT NULL DEFAULT '')")
    conn.execute('CREATE TABLE notification_deliveries (id INTEGER PRIMARY KEY)')
    conn.commit()
    conn.close()

    assert migrate(db) is True
    assert migrate(db) is True  # 第二次全部走 SKIP 分支
    assert verify(db)['ok'] is True

    conn = sqlite3.connect(db)
    outbox_columns = {r[1] for r in conn.execute(
        'PRAGMA table_info(event_outbox)').fetchall()}
    delivery_columns = {r[1] for r in conn.execute(
        'PRAGMA table_info(notification_deliveries)').fetchall()}
    conn.close()
    assert {'dedupe_key', 'next_retry_at', 'dead_at'} <= outbox_columns
    assert 'template_id' in delivery_columns


# ── 来源 test_platform_modules_20261013.py：平台模块启用开关 ──

@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """每个用例都从"未设置 + 空缓存"起步。"""
    monkeypatch.delenv(ENV_DISABLED_PLATFORM_MODULES, raising=False)
    clear_cache()
    yield
    clear_cache()


class TestIsModuleEnabled:
    """黑名单语义：不在黑名单中即启用（默认全开）。"""

    def test_default_all_enabled(self):
        assert is_module_enabled('tasks') is True
        assert is_module_enabled('rules') is True

    def test_blacklist_hit_disables(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        assert is_module_enabled('tasks') is False
        assert is_module_enabled('rules') is True   # 只关命中的

    def test_blank_value_treated_as_unset(self, monkeypatch):
        """.env 里写了空值（`DISABLED_PLATFORM_MODULES=`）必须视为未设置。"""
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, '')
        clear_cache()
        assert is_module_enabled('tasks') is True

    def test_whitespace_only_treated_as_unset(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, '  ,  , ')
        clear_cache()
        assert is_module_enabled('tasks') is True

    def test_multi_value_parsed(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks,rules')
        clear_cache()
        assert is_module_enabled('tasks') is False
        assert is_module_enabled('rules') is False

    def test_spaces_around_comma_tolerated(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, ' tasks , rules ')
        clear_cache()
        assert is_module_enabled('tasks') is False
        assert is_module_enabled('rules') is False

    def test_unknown_module_id_defaults_enabled(self):
        """未登记的 id 也默认启用 —— 不因没登记就意外关闭。"""
        assert is_module_enabled('not_a_real_module') is True

    def test_id_matching_is_case_sensitive(self, monkeypatch):
        """大小写不匹配 ⇒ 不命中黑名单（避免 'Tasks' 静默失效）。"""
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'TASKS')
        clear_cache()
        assert is_module_enabled('tasks') is True


class TestParsing:
    """解析结果与缓存行为。"""

    def test_disabled_modules_returns_frozenset(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        assert disabled_modules() == frozenset({'tasks'})

    def test_disabled_modules_empty_by_default(self):
        assert disabled_modules() == frozenset()

    def test_parsed_once_then_cached(self, monkeypatch):
        """进程内只解析一次 —— 改环境变量需 clear_cache（与 feature_flags 同约定）。"""
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        assert is_module_enabled('tasks') is False
        # 不 clear_cache 直接改 env —— 缓存仍在，值不变
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, '')
        assert is_module_enabled('tasks') is False
        clear_cache()
        assert is_module_enabled('tasks') is True

    def test_clear_cache_resets(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        assert disabled_modules() == frozenset({'tasks'})
        monkeypatch.delenv(ENV_DISABLED_PLATFORM_MODULES)
        clear_cache()
        assert disabled_modules() == frozenset()


class TestKnownModules:
    """登记表与常量。"""

    def test_known_modules_contains_registered(self):
        # [FIX 2026-11-07] 2026-10 新增 party(往来关系身份轴) 模块, 登记表三项
        assert set(KNOWN_PLATFORM_MODULES) == {'tasks', 'rules', 'party'}

    def test_only_tasks_and_party_are_closable(self):
        """规则体系暂不可关闭（无独立入口）—— 见 platform_modules.py 注释。

        [FIX 2026-11-07] party 亦为可关闭模块（无 BU/LE 的部署须关掉）。
        """
        assert set(CLOSABLE_PLATFORM_MODULES) == {'tasks', 'party'}

    def test_env_key_name(self):
        assert ENV_DISABLED_PLATFORM_MODULES == 'DISABLED_PLATFORM_MODULES'


class TestIneffectiveDisables:
    """写了但无效果的 id 须可被发现（避免误以为已关闭）。"""

    def test_empty_by_default(self):
        assert ineffective_disables() == frozenset()

    def test_effective_disable_not_reported(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        assert ineffective_disables() == frozenset(), "tasks 是真关闭，不该报为无效"

    def test_inclosable_id_reported(self, monkeypatch):
        """rules 写了不报错但无效果 —— 必须能被探出来。"""
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'rules')
        clear_cache()
        assert ineffective_disables() == frozenset({'rules'})

    def test_mixed_reports_only_inclosable(self, monkeypatch):
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks,rules')
        clear_cache()
        assert ineffective_disables() == frozenset({'rules'})


class TestHealthExposesSwitch:
    """/health 须暴露开关状态（部署后能确认是否真生效）。"""

    def test_health_reports_default_empty(self, tmp_path_factory, monkeypatch):
        TestServerBlueprintGate._isolate_db(tmp_path_factory, monkeypatch, 'pmod_health_on')
        app = TestServerBlueprintGate._build_app()
        body = app.test_client().get('/health').get_json()
        assert body['disabled_platform_modules'] == []
        assert body['ineffective_platform_modules'] == []

    def test_health_reports_disabled_tasks(self, tmp_path_factory, monkeypatch):
        TestServerBlueprintGate._isolate_db(tmp_path_factory, monkeypatch, 'pmod_health_off')
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        try:
            app = TestServerBlueprintGate._build_app()
            body = app.test_client().get('/health').get_json()
            assert body['disabled_platform_modules'] == ['tasks']
            assert body['ineffective_platform_modules'] == []
            # 既有字段不受影响
            assert body['status'] == 'ok'
            assert body['service'] == 'arch-data-manage-api'
        finally:
            clear_cache()

    def test_health_flags_ineffective_rules(self, tmp_path_factory, monkeypatch):
        TestServerBlueprintGate._isolate_db(tmp_path_factory, monkeypatch, 'pmod_health_rules')
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'rules')
        clear_cache()
        try:
            app = TestServerBlueprintGate._build_app()
            body = app.test_client().get('/health').get_json()
            assert body['disabled_platform_modules'] == ['rules']
            assert body['ineffective_platform_modules'] == ['rules'], \
                "写了 rules 但关不掉 —— 探活点须如实报出"
        finally:
            clear_cache()


class TestServerBlueprintGate:
    """作用点①：禁用后 task blueprint 不注册 ⇒ 路由真 404。

    用真实 create_app() 验证（不是只测 is_module_enabled）。

    注意：平台库路径只认 SQLITE_DB_PATH / ARCH_DB_PATH（见 core/db_path.py），
    **不认 SQLITE_DB_DIR** —— 必须设 SQLITE_DB_PATH，否则 create_app 会
    对仓库内 meta/architecture.db 跑迁移与种子（污染开发库）。
    """

    @staticmethod
    def _isolate_db(tmp_path_factory, monkeypatch, tag):
        d = tmp_path_factory.mktemp(tag)
        monkeypatch.setenv("SQLITE_DB_PATH", str(Path(d) / "architecture.db"))
        monkeypatch.setenv("SQLITE_DB_DIR", str(d))
        return d

    @staticmethod
    def _build_app():
        """按当前 env 真实构建 app。

        [FIX 2026-11-07] conftest 把 meta.server.create_app 打补丁为 shared-app
        单例, 直接调用会拿到"已按默认 env 构建好"的共享 app ⇒ 禁用 tasks 后
        路由依旧存在、且新 tmp DB 从未建表(no such table: menus)。
        这里改调 _original_create_app 并恢复拦截器快照, 保证 env 生效且不污染。
        """
        import warnings
        from meta.core.bo_framework import bo_framework
        before = list(bo_framework._interceptors)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            import meta.server as _server
            _create = getattr(_server, '_original_create_app', _server.create_app)
            try:
                app = _create()
            finally:
                # [FIX 2026-11-07] 仅当先前已有拦截器链时才回退；否则会清空本次
                # create_app 注册的整条链 ⇒ 读写成 no-op（返回 200 / data=None）。
                if before:
                    bo_framework._interceptors[:] = before
        app.config["TESTING"] = True
        return app

    def test_task_routes_registered_when_enabled(self, tmp_path_factory, monkeypatch):
        """默认全开 ⇒ task 路由存在（存量零风险的第一道保证）。"""
        self._isolate_db(tmp_path_factory, monkeypatch, 'pmod_on')
        app = self._build_app()
        rules = {r.rule for r in app.url_map.iter_rules()}
        assert any('/api/v1/tasks' in r for r in rules), \
            "默认应注册 task blueprint（存量零风险）"

    def test_task_routes_absent_when_disabled(self, tmp_path_factory, monkeypatch):
        """禁用 ⇒ 路由不存在（不是"前端看不见"，是真 404）。"""
        self._isolate_db(tmp_path_factory, monkeypatch, 'pmod_off')
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        try:
            app = self._build_app()
            rules = {r.rule for r in app.url_map.iter_rules()}
            assert not any(r.startswith('/api/v1/tasks') for r in rules), \
                "禁用后不应存在 /api/v1/tasks* 路由"
            assert not any('task-inbox' in r for r in rules), \
                "禁用后不应存在 task_inbox 路由"
        finally:
            clear_cache()

    def test_unrelated_routes_survive_when_disabled(self, tmp_path_factory, monkeypatch):
        """只关任务体系 —— 其他平台路由不受影响。"""
        self._isolate_db(tmp_path_factory, monkeypatch, 'pmod_off2')
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        try:
            app = self._build_app()
            rules = {r.rule for r in app.url_map.iter_rules()}
            # 平台基础能力必须在（证明是"按模块关闭"而非"整体失败"）
            assert any('/api/v2/meta' in r for r in rules)
        finally:
            clear_cache()


class TestMenuSeedGate:
    """作用点②：禁用时不写 task 菜单 ⇒ 前端侧栏无数据。

    用真实 create_app() + 查 menus 表验证（不是打桩）。
    """

    def test_task_menus_written_when_enabled(self, tmp_path_factory, monkeypatch):
        """默认全开 ⇒ 任务菜单种子写入（存量行为不变）。"""
        import sqlite3
        d = TestServerBlueprintGate._isolate_db(tmp_path_factory, monkeypatch, 'pmod_menu_on')
        TestServerBlueprintGate._build_app()
        con = sqlite3.connect(str(Path(d) / "architecture.db"))
        codes = {r[0] for r in con.execute(
            "SELECT menu_code FROM menus WHERE menu_code LIKE '%task%'")}
        con.close()
        assert 'task-management' in codes, "默认应写入任务菜单种子"

    def test_task_menus_absent_when_disabled(self, tmp_path_factory, monkeypatch):
        """禁用 ⇒ 种子菜单不写入（前端侧栏无数据）。

        残留的 *-list 菜单（scheduled_task-list 等）由 menu_auto_generator 生成，
        恒为 show_in_sidebar=0 ⇒ 侧栏本就不可见（已实测）。
        """
        import sqlite3
        d = TestServerBlueprintGate._isolate_db(tmp_path_factory, monkeypatch, 'pmod_menu_off')
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
        clear_cache()
        try:
            TestServerBlueprintGate._build_app()
            con = sqlite3.connect(str(Path(d) / "architecture.db"))
            rows = con.execute(
                "SELECT menu_code, show_in_sidebar FROM menus WHERE menu_code LIKE '%task%'"
            ).fetchall()
            con.close()
            codes = {r[0] for r in rows}
            assert 'task-management' not in codes, "禁用后不应写入 task-management 菜单"
            assert 'task-definitions' not in codes
            # 任何残留项都不得在侧栏可见
            for code, sidebar in rows:
                # [FIX 2026-11-07] project-task 由迁移 v179__project_task_p15 写入
                # (项目管理域菜单, 不受 tasks 平台模块门控), 不属本断言范围
                if not code.startswith('task'):
                    continue
                assert not sidebar, f"禁用后残留菜单 {code} 不应 show_in_sidebar=1"
        finally:
            clear_cache()


# ── 来源 test_platform_scheduler.py：平台调度器回归 ──

#: 第7 项已迁到 MaintenanceScheduler 的运维作业（不得进入平台调度器）
OPS_CODES = ('db_analyze', 'db_vacuum', 'db_integrity_check', 'db_checkpoint',
             'audit_failure_retry', 'audit_log_cleanup', 'audit_log_archive',
             'import_queue_processor')

#: 迁移后遗留调度器不再注册 handler 的作业全集
MIGRATED_CODES = OPS_CODES + ('platform_tick',)


@pytest.mark.unit
class Test平台作业配置:
    def test_覆盖平台心跳作业(self):
        assert 'platform_tick' in PLATFORM_JOB_CODES

    def test_cron_与原表行等价(self):
        """原 scheduled_tasks 的 platform_tick 行是 '* * * * *'（每分钟）"""
        job = next(j for j in PLATFORM_JOBS if j['code'] == 'platform_tick')
        assert job['schedule'] == '* * * * *'
        assert job['trigger_mode'] == 'cron'

    def test_不收录运维作业(self):
        """运维作业归 MaintenanceScheduler，不得混入平台调度器"""
        for code in OPS_CODES:
            assert code not in PLATFORM_JOB_CODES, f"{code} 应归运维调度器"

    def test_handler_名与_code_同名(self):
        """与遗留表 handler 字段同名，server.py 注册名对齐"""
        for job in PLATFORM_JOBS:
            assert job['handler'] == job['code']


@pytest.mark.unit
class Test调度引擎复用:
    def test_是进程内调度器的子类(self):
        """复用既有 in-process cron 引擎，不重复实现 tick/cron 计算"""
        from meta.core.maintenance_scheduler import MaintenanceScheduler
        assert issubclass(PlatformScheduler, MaintenanceScheduler)

    def test_不引用任务域表(self):
        """调度器本身不读写任何任务域表（platform_tick 的内务由 handler 自理）"""
        import inspect
        import re
        src = inspect.getsource(inspect.getmodule(PlatformScheduler))
        code = '\n'.join(ln for ln in src.splitlines()
                         if not ln.strip().startswith('#'))
        code = re.sub(r'"""[\s\S]*?"""', '', code)
        for table in ('scheduled_tasks', 'task_queues', 'task_executions'):
            assert table not in code, f"platform_scheduler 不应引用 {table}"

    def test_run_now_触发并投递上下文(self):
        """执行契约与原调度器一致：context 是 dict 且带 data_source"""
        seen = {}

        class _Probe:
            def execute(self, params, context):
                from meta.core.task_handler import TaskResult
                seen.update(context)
                return TaskResult(success=True)

        sched = PlatformScheduler(data_source=object(), config={'check_interval': 60})
        sched.register_handler('platform_tick', _Probe())

        assert sched.run_now('platform_tick') is True
        assert 'data_source' in seen, "context 须带 data_source"
        assert 'handler_config' in seen, "context 须带 handler_config"
        assert sched._last_result.get('platform_tick') is not None

    def test_未注册handler_时_run_now_返回假(self):
        sched = PlatformScheduler(data_source=object())
        assert sched.run_now('platform_tick') is False


@pytest.mark.unit
class Test遗留调度器静默跳过:
    """迁移期：作业行仍在 scheduled_tasks 表，但 handler 已不在遗留调度器注册"""

    def test_未注册handler_不刷错误日志(self, caplog):
        from meta.core.task_scheduler import TaskScheduler
        sched = TaskScheduler(data_source=None)

        with caplog.at_level(logging.DEBUG):
            # handler 未注册 → 应在建执行记录**之前**返回（不留孤儿记录）
            assert sched._execute_task(1, {'handler': 'platform_tick'}) is None

        errors = [r for r in caplog.records if r.levelno >= logging.ERROR]
        assert not errors, f"迁移期不应刷 error 噪声: {[r.getMessage() for r in errors]}"

    def test_同作业只告警一次(self):
        """每分钟一次的平台心跳不应每轮刷日志"""
        from meta.core.task_scheduler import TaskScheduler
        sched = TaskScheduler(data_source=None)

        for _ in range(5):
            sched._execute_task(1, {'handler': 'platform_tick'})

        assert sched._unregistered_warned == {'platform_tick'}

    def test_静默跳过不影响已注册作业(self):
        """真正的 handler 缺失才告警；已注册作业照常执行路径不变"""
        from meta.core.task_scheduler import TaskScheduler
        sched = TaskScheduler(data_source=None)

        class _H:
            def execute(self, params, context):
                from meta.core.task_handler import TaskResult
                return TaskResult(success=True)

        sched.register_handler('platform_tick', _H())
        assert 'platform_tick' in sched._handlers
        assert sched._unregistered_warned == set()


@pytest.mark.unit
class Test启动接线:
    """[P1 替换路径 第 3 项] in-process 调度器是唯一 cron 路径

    server.py 的接线属启动期胶水代码，难以在不拉起完整 Flask 应用的前提下
    单测，故此处以源码级锁定（与 test_维护调度器::源码不查询任务域表 同一手法）：
      - 遗留回滚分支 MAINTENANCE_SCHEDULER_ENABLED 已移除（无「退回遗留调度器」之路）；
      - 新增不依赖任何数据表的暂停开关 CRON_JOBS_ENABLED（快速禁用安全网）。
    """

    @staticmethod
    def _server_code() -> str:
        from pathlib import Path
        root = Path(__file__).resolve().parents[2]
        src = (root / 'server.py').read_text(encoding='utf-8')
        # 去掉纯注释行，避免注释里的历史说明干扰断言
        return '\n'.join(ln for ln in src.splitlines()
                         if not ln.strip().startswith('#'))

    def test_不再有遗留回滚分支(self):
        assert 'MAINTENANCE_SCHEDULER_ENABLED' not in self._server_code(), (
            "回滚分支已移除：in-process 调度器为唯一 cron 路径")

    def test_有数据表无关的暂停开关(self):
        assert 'CRON_JOBS_ENABLED' in self._server_code(), (
            "须有不依赖 scheduled_tasks 的快速禁用开关")