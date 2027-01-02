# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批229 双后端化：真实 create_app 构建类测试依赖 SQLite 本地库，PG 下模块级 skip
# ALLOW_RAW_SQL: 批229 双后端化：既有 SQLite 专项测试保留裸 SQL/PRAGMA 断言
"""平台模块门控 —— 真实 create_app 构建类用例（慢）。

从 test_platform_common_all.py 拆出：真实 ``create_app()`` 单例约 40s
（完整迁移 + 种子 + 拦截器注册）。此处按 DISABLED_PLATFORM_MODULES 配置
分 2 桶共享一次构建（默认 / tasks 禁用），整体从约 8 次构建降到 2 次。
rules 仅探活断言（/health 每次请求实时读 env），复用默认桶换 env 即可，
无需再付一次 create_app 构建成本。加 ``slow`` 标记后 ``--fast`` / ``--profile pr|smoke``
（``-m 'not slow'``）跳过，``--all`` / nightly 仍全量覆盖。

注意：同一桶内共享同一个临时库，桶内用例只能做只读断言。

覆盖:
- /health 暴露模块开关状态
- server blueprint 门控（禁用后路由真 404）
- 菜单种子门控（禁用后不写 task 菜单）
"""
import sqlite3
import sys
import warnings
from pathlib import Path

import pytest
from meta.tests import test_db_support as _b229_tds

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from meta.core.platform_modules import (  # noqa: E402
    ENV_DISABLED_PLATFORM_MODULES,
    clear_cache,
)

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(
        _b229_tds.current_backend() != 'sqlite',
        reason='批229: 真实 create_app 构建类测试依赖 SQLite 本地库，PG 下模块级 skip'),
]
def _copy_migrated_seed(seed_db, target):
    """把已迁移基线库复制成桶库（SQLite backup API，避免只拷主文件丢 WAL 尾部）。"""
    src_conn = sqlite3.connect(
        'file:%s?mode=ro' % Path(seed_db).as_posix(), uri=True, timeout=10
    )
    try:
        dst_conn = sqlite3.connect(str(target))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
    finally:
        src_conn.close()


def _isolate_db(mp, tmp_path_factory, tag, seed_db=None):
    """隔离平台库：create_app 只认 SQLITE_DB_PATH / ARCH_DB_PATH。

    **不认 SQLITE_DB_DIR** —— 必须设 SQLITE_DB_PATH，否则 create_app 会
    对仓库内 meta/architecture.db 跑迁移与种子（污染开发库）。

    [TEST-EFF 2026-12-11] 桶库不再从空库起建：直接复制 conftest 的
    ``platform_migrated_seed``（全量 YAML + 全量迁移后的基线，按内容哈希缓存），
    create_app 启动时 schema 已一致 ⇒ 迁移/建表整段跳过，3 个桶各从约 60s
    降到只付种子写入的成本。种子数据（如 task-management 菜单）仍由 create_app
    本次写入，故"禁用后不写菜单"的断言语义不变。
    """
    d = tmp_path_factory.mktemp(tag)
    target = Path(d) / "architecture.db"
    if seed_db and Path(seed_db).is_file():
        _copy_migrated_seed(seed_db, target)
    mp.setenv("SQLITE_DB_PATH", str(target))
    mp.setenv("SQLITE_DB_DIR", str(d))
    return d


def _build_app():
    """按当前 env 真实构建 app。

    [FIX 2026-11-07] conftest 把 meta.server.create_app 打补丁为 shared-app
    单例, 直接调用会拿到"已按默认 env 构建好"的共享 app ⇒ 禁用 tasks 后
    路由依旧存在、且新 tmp DB 从未建表(no such table: menus)。
    这里改调 _original_create_app 并恢复拦截器快照, 保证 env 生效且不污染。
    """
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


@pytest.fixture(scope="module")
def app_default(platform_migrated_seed, tmp_path_factory):
    """默认全开桶：health / 路由 / 菜单种子共用一次构建。"""
    mp = pytest.MonkeyPatch()
    d = _isolate_db(mp, tmp_path_factory, 'pmod_on', platform_migrated_seed)
    clear_cache()
    try:
        yield _build_app(), d
    finally:
        clear_cache()
        mp.undo()


@pytest.fixture(scope="module")
def app_tasks_off(platform_migrated_seed, tmp_path_factory):
    """tasks 禁用桶：health / 路由 / 无关路由 / 菜单共用一次构建。"""
    mp = pytest.MonkeyPatch()
    d = _isolate_db(mp, tmp_path_factory, 'pmod_off', platform_migrated_seed)
    mp.setenv(ENV_DISABLED_PLATFORM_MODULES, 'tasks')
    clear_cache()
    try:
        yield _build_app(), d
    finally:
        clear_cache()
        mp.undo()


class TestHealthExposesSwitch:
    """/health 须暴露开关状态（部署后能确认是否真生效）。"""

    def test_health_reports_default_empty(self, app_default):
        app, _ = app_default
        body = app.test_client().get('/health').get_json()
        assert body['disabled_platform_modules'] == []
        assert body['ineffective_platform_modules'] == []

    def test_health_reports_disabled_tasks(self, app_tasks_off):
        app, _ = app_tasks_off
        body = app.test_client().get('/health').get_json()
        assert body['disabled_platform_modules'] == ['tasks']
        assert body['ineffective_platform_modules'] == []
        # 既有字段不受影响
        assert body['status'] == 'ok'
        assert body['service'] == 'arch-data-manage-api'

    def test_health_flags_ineffective_rules(self, app_default, monkeypatch):
        """[TEST-EFF 2026-12-11] /health 逐请求实时读 env，复用默认桶即可 ——
        不必为「rules 写了也关不掉」这一条断言再付一次 create_app（约 8s）。"""
        app, _ = app_default
        monkeypatch.setenv(ENV_DISABLED_PLATFORM_MODULES, 'rules')
        clear_cache()
        try:
            body = app.test_client().get('/health').get_json()
        finally:
            monkeypatch.undo()
            clear_cache()
        assert body['disabled_platform_modules'] == ['rules']
        assert body['ineffective_platform_modules'] == ['rules'], \
            "写了 rules 但关不掉 —— 探活点须如实报出"


class TestServerBlueprintGate:
    """作用点①：禁用后 task blueprint 不注册 ⇒ 路由真 404。

    用真实 create_app() 验证（不是只测 is_module_enabled）。
    """

    def test_task_routes_registered_when_enabled(self, app_default):
        """默认全开 ⇒ task 路由存在（存量零风险的第一道保证）。"""
        app, _ = app_default
        rules = {r.rule for r in app.url_map.iter_rules()}
        assert any('/api/v1/tasks' in r for r in rules), \
            "默认应注册 task blueprint（存量零风险）"

    def test_task_routes_absent_when_disabled(self, app_tasks_off):
        """禁用 ⇒ 路由不存在（不是"前端看不见"，是真 404）。"""
        app, _ = app_tasks_off
        rules = {r.rule for r in app.url_map.iter_rules()}
        assert not any(r.startswith('/api/v1/tasks') for r in rules), \
            "禁用后不应存在 /api/v1/tasks* 路由"
        assert not any('task-inbox' in r for r in rules), \
            "禁用后不应存在 task_inbox 路由"

    def test_unrelated_routes_survive_when_disabled(self, app_tasks_off):
        """只关任务体系 —— 其他平台路由不受影响。"""
        app, _ = app_tasks_off
        rules = {r.rule for r in app.url_map.iter_rules()}
        # 平台基础能力必须在（证明是"按模块关闭"而非"整体失败"）
        assert any('/api/v2/meta' in r for r in rules)


class TestMenuSeedGate:
    """作用点②：禁用时不写 task 菜单 ⇒ 前端侧栏无数据。

    用真实 create_app() + 查 menus 表验证（不是打桩）。
    """

    def test_task_menus_written_when_enabled(self, app_default):
        """默认全开 ⇒ 任务菜单种子写入（存量行为不变）。"""
        _, d = app_default
        con = sqlite3.connect(str(Path(d) / "architecture.db"))
        codes = {r[0] for r in con.execute(
            "SELECT menu_code FROM menus WHERE menu_code LIKE '%task%'")}
        con.close()
        assert 'task-management' in codes, "默认应写入任务菜单种子"

    def test_task_menus_absent_when_disabled(self, app_tasks_off):
        """禁用 ⇒ 种子菜单不写入（前端侧栏无数据）。

        残留的 *-list 菜单（scheduled_task-list 等）由 menu_auto_generator 生成，
        恒为 show_in_sidebar=0 ⇒ 侧栏本就不可见（已实测）。
        """
        _, d = app_tasks_off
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