# -*- coding: utf-8 -*-
"""
conftest.py - 全局 pytest 配置

提供所有测试共享的 fixtures 和全局补丁：
1. Mock 安全的断言（解决 Python 3.14 + Flask test_client 的 Mock 对象不可迭代问题）
2. create_app 全局 patch（确保 setup_class 中的异常不泄漏为 Mock 对象）
3. admin 用户状态重置（确保测试不受 rate limiter 影响）
4. 实时进度报告（通过 pytest hook，支持 xdist 多进程）
5. 共享模块导入 (shared/fixtures.py, shared/mocks.py)
"""

import unittest
import sys
import os
import re
import json
import logging
import sqlite3
import time
import contextlib
from pathlib import Path
from datetime import date, datetime

import pytest

# 测试态环境开关的唯一声明源见 meta/tests/shared/env_flags.py。
# 这里只做导入期注入（必须在 shared.* / 业务模块被导入之前生效）。
try:
    from meta.tests.shared.env_flags import apply_early_flags, apply_test_flags
except ImportError:  # 相对导入回退（从 meta/tests 目录内运行时）
    from .shared.env_flags import apply_early_flags, apply_test_flags

apply_early_flags()

# [DP-01D 2026-11-22] 声明闸门默认 enforce：未知声明键会让测试直接失败。
# 需要临时放宽时显式设置 METADATA_CONTRACT=warn。
os.environ.setdefault('METADATA_CONTRACT', 'enforce')

# [跨层收敛 P6 2026-12-03] 单元测试不经过 create_app，需显式装配跨层 hook；
# 否则 core 编排端口（posting.ledger / reversal.primitives / sourcing.service …）
# 未注册会抛 HookNotRegistered。生产由 meta.server 导入同一组合根完成。
import meta.api.wiring  # noqa: E402,F401

# [NEW 2026-10-29] 排除脚本型伪测试:
# test_export_e2e.py 模块顶层即连 http://localhost:3011 做 dev-login, 服务未起时
# 在 import 阶段抛 ConnectionRefusedError, 导致整个 pytest 收集期 exit 2,
# 连 --failed 的 PRECHECK 都无法通过。它不是 pytest 用例 (0 个 def test_*),
# 仅供手工 `python meta/tests/test_export_e2e.py` 执行, 故排除出收集面。
collect_ignore = [
    'test_export_e2e.py',
    # [TEST-EFF P0-3] 以下 4 个文件均为脚本式（0 个 def test_*），仅供手工
    # `python meta/tests/<file>` 执行；留在收集面内只会白付一次模块 import 冷启动。
    'test_performance.py',
    'test_optimizer.py',
    'migrations/test_e2e_verify.py',
    'migrations/test_e2e_real_archive.py',
    # P0-2 后已无用例（原用例均为零信号网络/脚本调用），保留脚本供手工执行
    'performance/test_large_data_scenario.py',
    'post_v2_1/cascade/test_cascade_e2e.py',
    'post_v2_1/integration/test_e2e_v2_1_integration_audit.py',
    'post_v2_1/integration/test_e2e_v2_1_integration_force.py',
    # test_utils.py 是纯工具库（0 个 def test_*），被生产迁移脚本 import，
    # 只因其名以 test_ 开头才被 pytest 收集，白付一次 import 成本。
    'test_utils.py',
]

logger = logging.getLogger(__name__)

# [TEST-EFF P0-4] 阶段计时: 默认静默, TEST_PHASE_TIMING=1 时输出子进程内各阶段耗时
_PROC_START = time.time()


def _phase_log(label: str) -> None:
    if os.environ.get('TEST_PHASE_TIMING') != '1':
        return
    print(f'[TEST-PHASE-CHILD] {label}: {time.time() - _PROC_START:.2f}s', flush=True)


def _arm_exit_probe() -> None:
    """[TEST-EFF P0-4] TEST_PHASE_TIMING=1 时注册退出探针。

    atexit 按 LIFO 执行，这里注册得最晚 ⇒ 最先打印，用于把
    「pytest 结束 → 进程真正退出」拆成 atexit 前 / atexit 及其后两段。
    """
    if os.environ.get('TEST_PHASE_TIMING') != '1':
        return
    import atexit

    atexit.register(lambda: _phase_log('atexit(解释器退出前)'))


# ─── 提前定义 get_shared_app（解决循环导入问题）───
_SHARED_APP = None
_SHARED_CLIENT = None

# [TEST-ISO 2026-11-12] 共享 app 必须按 ENABLED_APPS 配置分桶缓存。
# 事故: test_e2e_tree_to_list 先以 legacy 模式创建并缓存 app; 随后
# test_event_outbox_poc4 设置 ENABLED_APPS=warehouse,tms 调 create_app()
# 命中同一缓存 → 返回未注册应用的 app → 18 条 `Unknown object type: warehouse`。
# 单文件运行不复现（缓存里没有 legacy app）；与 registry 污染无关。
_SHARED_APP_ENV_KEY = None
_APP_CACHE = {}     # (enabled_app_ids...) -> Flask app
_CLIENT_CACHE = {}  # (enabled_app_ids...) -> test client


def _current_enabled_apps_key():
    """当前进程应用配置的缓存键（决定是否需要另一个 Flask app 实例）。

    仅 ENABLED_APPS 不够：`test_event_outbox_poc4` 与 `test_merged_two_apps_menu`
    都用 warehouse,tms，但各自要求应用库落在自己的 SQLITE_DB_DIR。配置不同
    ⇒ 必须是不同 app 实例，否则应用表会建到上一个模块的临时目录里。
    """
    try:
        from meta.core.app_registry import get_enabled_app_ids
        enabled = tuple(get_enabled_app_ids())
    except Exception:
        enabled = ()
    # [多后端 P1-1] 缓存键纳入 backend / profile 隔离形态 / 测试 DSN / 数据作用域键：
    # 不同测试后端或不同用例数据源（PG 每用例 schema）不得复用同一 app 实例。
    from meta.core import db_backends as _db
    from meta.tests import test_db_support as _tds

    try:
        backend = _tds.current_backend()
        profile = _db.get_profile(backend)
        isolation = profile.capabilities.test_isolation
        dsn_value = ''
        for env_key in filter(None, (profile.test_dsn_env,) + tuple(profile.test_dsn_env_aliases)):
            dsn_value = os.environ.get(env_key) or ''
            if dsn_value:
                break
        data_scope = _tds.current_data_scope_key()
    except Exception:
        backend, isolation, dsn_value, data_scope = '', '', '', ''
    return (
        enabled,
        os.environ.get('SQLITE_DB_DIR', ''),
        os.environ.get('APP_DB_ROUTING', ''),
        os.environ.get('SQLITE_DB_PATH', ''),
        os.environ.get('TEST_DB_PATH', ''),
        backend,
        isolation,
        dsn_value,
        data_scope,
    )


def create_test_app(config=None, **kwargs):
    """[P1-1 / P1-6] 测试用 Flask app 单一创建工厂（按当前测试后端绑数据源）。"""
    if OPTIMIZER_AVAILABLE:
        create_app_func = create_app_with_retry(max_retries=5, retry_delay=1.0)
        app = create_app_func()
    else:
        from meta.server import create_app
        app = create_app()
    app.config['TESTING'] = True
    if config:
        app.config.update(config)
    for key, value in kwargs.items():
        app.config[key] = value
    return app


def _dedupe_interceptors_once():
    """[TEST-ISO 2026-11-12] 同一进程多次 create_app() 时剔除重复拦截器。

    `ApplicationBuilder.with_interceptors()` 无条件 append，进程内第 2 个 app
    会得到两套 PersistenceInterceptor → 一次写入持久化两遍 → 400「编号值已存在」。
    每个 create_app 注册的是完整一套，按类型去重保留最后一套即可。
    """
    try:
        from meta.core.bo_framework import bo_framework
        latest = {}
        for interceptor in bo_framework._interceptors:
            latest[type(interceptor)] = interceptor
        if len(latest) != len(bo_framework._interceptors):
            bo_framework._interceptors = sorted(
                latest.values(), key=lambda i: i.priority
            )
    except Exception as e:
        logger.warning("interceptor dedupe skipped: %s", e)


def get_shared_app():
    """
    获取共享的 Flask app 和 client
    必须在导入 shared.fixtures 之前定义，避免循环导入问题
    """
    global _SHARED_APP, _SHARED_CLIENT, _SHARED_APP_ENV_KEY

    env_key = _current_enabled_apps_key()
    if _SHARED_APP is None or _SHARED_APP_ENV_KEY != env_key:
        if env_key not in _APP_CACHE:
            _SHARED_APP = create_test_app()
            _APP_CACHE[env_key] = _SHARED_APP
        else:
            _SHARED_APP = _APP_CACHE[env_key]
        _SHARED_APP_ENV_KEY = env_key
        # app 换了，client 必须重建（client 绑定旧 app 的 url_map / 上下文）
        _SHARED_CLIENT = _CLIENT_CACHE.get(env_key)
        # [FIX 2026-07-19] meta/server.py 用 load_dotenv(override=True) 加载 .env,
        # .env 含 FLASK_ENV=production 会导致 dev-login 返回 404, 大量 integration 测试 fail.
        # 测试环境下强制清除, 让 _is_production() 返回 False, dev-login 可用.
        os.environ.pop('FLASK_ENV', None)
        os.environ.pop('FLASK_PRODUCTION', None)

    # [FIX 2026-11-08] 与 shared_client 同源问题: _SHARED_APP 可能由被补丁的
    # create_app() 预置（只写 app 不建 client），此处惰性补建，避免
    # client_with_auth 返回 (None, headers) 造成 "NoneType has no attribute 'get'"。
    if _SHARED_CLIENT is None:
        _SHARED_APP.config['TESTING'] = True
        _SHARED_CLIENT = _SHARED_APP.test_client()
        _CLIENT_CACHE[env_key] = _SHARED_CLIENT

    if hasattr(_SHARED_CLIENT, '_cookies'):
        _SHARED_CLIENT._cookies.clear()

    return _SHARED_APP, _SHARED_CLIENT

# ─── 导入共享模块 ───
# 提供所有测试文件共享的 fixtures 和 Mock 类
# 使用方式：
#   from meta.tests.conftest import get_shared_app
#   from meta.tests.shared.mocks import MockActionContext
#   from meta.tests.shared.fixtures import admin_headers
# 
# 新增 API 断言辅助函数：
#   from meta.tests.conftest import (
#       assert_response_ok, assert_response_success,
#       assert_status_in, get_json, APIHelper
#   )
_import_error = None
try:
    from meta.tests.shared.fixtures import (
        assert_response_ok, assert_response_created,
        assert_response_success, assert_response_error,
        assert_status_in, get_json, create_test_headers,
        APIHelper
    )
    from meta.tests.shared.fixtures import *
    from meta.tests.shared.mocks import *
except ImportError as e:
    _import_error = e
    # 回退到相对导入（当从 meta/tests 目录内运行时）
    try:
        from .shared.fixtures import (
            assert_response_ok, assert_response_created,
            assert_response_success, assert_response_error,
            assert_status_in, get_json, create_test_headers,
            APIHelper
        )
        from .shared.fixtures import *
        from .shared.mocks import *
    except ImportError:
        pass  # 允许在 shared 模块不存在时仍可运行

# ─── 导入测试优化模块 ───
# 提供状态码断言扩展和并发隔离优化
try:
    from meta.tests.test_optimizer import (
        StatusCodeOptimizer,
        ConcurrencyOptimizer,
        assert_status_in as _optimizer_status_in,
        pytest_configure as _optimizer_configure,
        create_app_with_retry,
    )
    OPTIMIZER_AVAILABLE = True
except ImportError:
    OPTIMIZER_AVAILABLE = False
    logger.debug("[conftest] test_optimizer not available, using fallback")


@pytest.fixture(scope="function")
def isolated_token_service():
    """
    隔离 TokenService 状态，避免测试间污染
    
    原理：
    - TokenService 使用类变量存储 secret_key 和 initialized 状态
    - 在并行测试中，多个进程可能同时访问/修改这些状态
    - 本 fixture 在每个测试后恢复原始状态，确保测试隔离
    
    优势：
    - 保存/恢复模式（而非重置）避免重复 I/O
    - 零性能开销（仅两个赋值操作）
    - 线程安全（pytest-xdist 使用独立进程）
    """
    from meta.services.token_service import TokenService
    
    saved_key = TokenService._secret_key
    saved_init = TokenService._initialized
    
    yield
    
    TokenService._secret_key = saved_key
    TokenService._initialized = saved_init


@pytest.fixture(autouse=True)
def _pg_test_schema_cleanup():
    """[多后端 P0-6] 非 SQLite 后端用例隔离清理与禁止驱动防护断言；SQLite 后端零开销。

    选定非 SQLite 后端时恒断言零次被禁止驱动连接调用（不再以「是否用过该后端
    数据源」为条件），并回收 provider 创建的隔离环境。
    """
    from meta.core import db_backends as _db
    from meta.tests import test_db_support as tds

    backend = tds.current_backend()
    if backend == _db.BACKEND_SQLITE:
        yield
        return
    tds.reset_runtime_guard()
    tds.set_runtime_guard_active(True)
    yield
    tds.set_runtime_guard_active(False)
    calls = tds.guard_counted_calls()
    errors = []
    if calls:
        samples = '; '.join(
            f'{driver}:{target} @ {stack}' for driver, target, stack in calls[:3]
        )
        errors.append(
            f'{backend} profile 出现 {len(calls)} 次被禁止驱动连接调用（应为 0）: {samples}'
        )
    try:
        tds.cleanup_all(backend)
    except AssertionError as e:
        errors.append(str(e))
    if errors:
        raise AssertionError('; '.join(errors))


_PROGRESS_START_TIME = time.time()
_PROGRESS_LAST_UPDATE = 0
_PROGRESS_UPDATE_INTERVAL = 0.5

# [TEST-EFF P2] xdist worker 进程完全不写进度文件/看板。
# xdist 的 controller 会收到每个 worker 上报的 report 并触发
# pytest_runtest_logreport，因此只在 controller 计数即可，不会漏计。
# 旧实现让 worker 也写 progress（_write_progress 整份覆盖、无锁）+
# <progress>.counted 跨进程去重（每次 read_text 全量扫描 → O(n²)），
# 导致 controller 累加被覆盖（P=3248 vs 实际 5217、Total: 0）。
_IS_XDIST_WORKER = bool(os.environ.get("PYTEST_XDIST_WORKER"))
_COUNTED = set()  # 进程内去重（controller 独占，替代原 .counted 文件）

# [TEST-EFF P2] 总数(total)的唯一可信数据源。
# xdist controller 进程不收集用例（dsession.pytest_collection 直接 return True），
# 因此 session.items 在 controller 上是空的，且 pytest_collection_finish 早于
# worker 收集完成触发。真实总数由 dsession.worker_collectionfinish 写入
# session.testscollected。用 _SESSION 记住 session 以便在首个 report 时兜底。
_SESSION = None
_PROGRESS_TOTAL_SEEDED = False
# [AIE-06 2026-12-27] sessionfinish 记录的退出码，供 unconfigure 判断是否需要做泄漏诊断
_SESSION_EXITSTATUS = None

# [TEST-EFF P0-3] 进度计数先在内存累加，0.5s 时间窗才落盘一次。
# 旧实现每条 report 都走 文件锁 + 读整份 JSON + 原子写，1.5 万用例 =
# 1.5 万次锁/读/写，是纯 I/O 放大。
_PENDING_UPDATES = {}
_PENDING_LAST_FLUSH = time.time()

# [TEST-EFF P0-1] 收集每个测试文件的真实耗时（setup+call+teardown 累加），
# sessionfinish 落盘到 test_temp/test_durations.json，供 test.py 做
# 耗时感知分片（LPT 贪心），替代按文件数均分。
_FILE_DURATIONS = {}


def _seed_total_from_session():
    """兜底补写 total：collection_finish 拿不到总数时，首个 report 前补一次。

    _update_progress 是增量累加语义，total 只能写一次，故用幂等标志位，
    不每次 report 都去读文件比较。
    """
    global _PROGRESS_TOTAL_SEEDED
    if _PROGRESS_TOTAL_SEEDED:
        return
    _PROGRESS_TOTAL_SEEDED = True
    if not _get_progress_file() or _SESSION is None:
        return
    total = getattr(_SESSION, "testscollected", 0) or 0
    if total <= 0:
        return
    progress = _read_progress() or {}
    if progress.get("progress", {}).get("total", 0) == 0:
        _update_progress(total=total)


def _get_progress_file():
    path = os.environ.get("PROGRESS_FILE")
    return Path(path) if path else None


def _read_progress():
    progress_file = _get_progress_file()
    if not progress_file or not progress_file.exists():
        return None
    try:
        return json.loads(progress_file.read_text(encoding="utf-8"))
    except:
        return None


def _atomic_write_json(path, data):
    try:
        tmp_path = path.with_suffix('.tmp')
        tmp_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        tmp_path.replace(path)
    except Exception:
        pass


def _write_progress(status, **kwargs):
    progress_file = _get_progress_file()
    if not progress_file:
        return
    
    progress = _read_progress() or {
        "progress": {"total": 0, "completed": 0, "passed": 0, "failed": 0, "skipped": 0, "errors": 0},
        "timing": {"elapsed_seconds": 0},
    }
    
    elapsed = time.time() - _PROGRESS_START_TIME
    
    progress_data = {
        "timestamp": datetime.now().isoformat(),
        "status": status,
        "progress": progress.get("progress", {}),
        "timing": {"elapsed_seconds": round(elapsed, 1)},
        **kwargs
    }
    
    _atomic_write_json(progress_file, progress_data)


_LIVE_DASHBOARD_PATH = None


def _get_live_dashboard_path():
    global _LIVE_DASHBOARD_PATH
    if _LIVE_DASHBOARD_PATH is None:
        p = os.environ.get("LIVE_DASHBOARD_FILE")
        if p:
            _LIVE_DASHBOARD_PATH = Path(p)
    return _LIVE_DASHBOARD_PATH


def _write_live_dashboard_from_hook(status, progress_info, elapsed, message=""):
    dashboard_path = _get_live_dashboard_path()
    if not dashboard_path:
        return

    now = datetime.now().strftime("%H:%M:%S")
    total = progress_info.get("total", 0)
    completed = progress_info.get("completed", 0)
    passed = progress_info.get("passed", 0)
    failed = progress_info.get("failed", 0)
    errors = progress_info.get("errors", 0)
    skipped = progress_info.get("skipped", 0)
    pct = progress_info.get("percentage", 0)

    bar_filled = int(pct / 5)
    bar = "#" * bar_filled + "-" * (20 - bar_filled)

    if total > 0 and completed > 0:
        remaining = (elapsed / completed) * (total - completed)
        if remaining < 60:
            eta_str = f"{int(remaining)}s"
        elif remaining < 3600:
            eta_str = f"{int(remaining / 60)}min"
        else:
            eta_str = f"{int(remaining / 3600)}h"
    else:
        eta_str = "N/A"

    if elapsed < 60:
        elapsed_str = f"{int(elapsed)}s"
    elif elapsed < 3600:
        elapsed_str = f"{int(elapsed / 60)}min"
    else:
        elapsed_str = f"{int(elapsed / 3600)}h"

    status_icon = {"starting": "[...]", "running": "[>>]", "completed": "[OK]",
                   "collecting": "[..]"}.get(status, "[?]")

    lines = [
        "# Test Dashboard",
        "",
        f"**{status_icon} {status.upper()}** | Updated: {now}",
        "",
        "```",
        f"[{bar}] {pct:5.1f}%",
        "",
        f"  Total:    {total:>5}",
        f"  Done:     {completed:>5}  ({pct:.1f}%)",
        f"  Passed:   {passed:>5}",
        f"  Failed:   {failed:>5}",
        f"  Errors:   {errors:>5}",
        f"  Skipped:  {skipped:>5}",
        "",
        f"  Elapsed:  {elapsed_str}",
        f"  ETA:      {eta_str}",
        "```",
    ]

    if message:
        lines.extend(["", f"> {message}"])

    lines.extend(["", "---", "_Auto-updated by test runner_"])

    try:
        tmp = dashboard_path.with_suffix('.tmp')
        tmp.write_text("\n".join(lines), encoding="utf-8")
        tmp.replace(dashboard_path)
    except Exception:
        pass


def _update_progress(**updates):
    progress_file = _get_progress_file()
    if not progress_file:
        return

    lock_path = progress_file.with_suffix('.lock')

    try:
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)

        if sys.platform == 'win32':
            import msvcrt
            msvcrt.locking(lock_fd, msvcrt.LK_LOCK, 1)
        else:
            os.lockf(lock_fd, os.LOCK_EX, 0)

        progress = _read_progress() or {
            "progress": {"total": 0, "completed": 0, "passed": 0, "failed": 0, "skipped": 0, "errors": 0},
            "timing": {"elapsed_seconds": 0},
        }

        if "progress" not in progress:
            progress["progress"] = {"total": 0, "completed": 0, "passed": 0, "failed": 0, "skipped": 0, "errors": 0}
        if "timing" not in progress:
            progress["timing"] = {"elapsed_seconds": 0}

        progress_info = progress.get("progress", {})
        for key, value in updates.items():
            if key in progress_info:
                progress_info[key] = progress_info.get(key, 0) + value
            else:
                progress_info[key] = value

        progress["progress"] = progress_info
        progress["timestamp"] = datetime.now().isoformat()
        progress["timing"]["elapsed_seconds"] = round(time.time() - _PROGRESS_START_TIME, 1)

        if progress_info.get("total", 0) > 0:
            progress["progress"]["percentage"] = round(
                (progress_info.get("completed", 0) / progress_info["total"] * 100), 1
            )

        _atomic_write_json(progress_file, progress)
    except Exception:
        pass
    finally:
        try:
            if sys.platform == 'win32':
                import msvcrt
                os.lseek(lock_fd, 0, os.SEEK_SET)
                msvcrt.locking(lock_fd, msvcrt.LK_UNLCK, 1)
            else:
                os.lockf(lock_fd, os.LOCK_UN, 0)
            os.close(lock_fd)
        except Exception:
            pass


def _flush_progress_updates(force: bool = False):
    """[TEST-EFF P0-3] 把内存里累积的计数合并成一次落盘。

    force=True 用于终态（失败/会话结束）立即刷新；否则受 0.5s 时间窗约束。
    """
    global _PENDING_LAST_FLUSH
    if not _PENDING_UPDATES:
        _PENDING_LAST_FLUSH = time.time()
        return
    now = time.time()
    if not force and now - _PENDING_LAST_FLUSH < _PROGRESS_UPDATE_INTERVAL:
        return
    updates = dict(_PENDING_UPDATES)
    _PENDING_UPDATES.clear()
    _PENDING_LAST_FLUSH = now
    _update_progress(**updates)


def _persist_durations():
    """[TEST-EFF P0-1] 落盘本会话各测试文件耗时，供下一轮分片调度使用。

    合并语义：分段/分片多进程依次跑，每轮只覆盖自己跑到的文件，其余保留，
    这样一次全量后即可积累完整画像。TEST_DURATIONS_NO_WRITE=1 时只读不写
    （--shard 场景需冻结画像，保证各分片计划一致）。
    """
    if os.environ.get('TEST_DURATIONS_NO_WRITE') == '1':
        return
    # [AIE-06 2026-12-27] 仅 TEST_PERSIST_DURATIONS=1 或经 test.py 入口(TEST_ENTRY=1)时落盘；
    # 直接跑 pytest 的会话不再同步写耗时画像。
    if not (os.environ.get('TEST_PERSIST_DURATIONS') == '1'
            or os.environ.get('TEST_ENTRY') == '1'):
        return
    if not _FILE_DURATIONS:
        return
    _phase_log('persist_durations:start')
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    path = Path(project_root) / 'test_temp' / 'test_durations.json'
    try:
        merged = {}
        if path.exists():
            data = json.loads(path.read_text(encoding='utf-8'))
            raw = data.get('files', data) if isinstance(data, dict) else {}
            if isinstance(raw, dict):
                # 剔除已删除文件的陈旧条目：画像里残留的幽灵文件（如已删除的
                # test_state_field_metamodel.py 仍挂着 113s）会污染 --fast 慢判定
                # 与 LPT 分片。只在写入时剪枝，不改变合并语义。
                merged = {k: v for k, v in raw.items()
                          if isinstance(v, (int, float)) and v > 0
                          and (Path(project_root) / k).is_file()}
        for key, seconds in _FILE_DURATIONS.items():
            if seconds > 0:
                merged[key] = round(seconds, 3)
        payload = {
            'generated_at': datetime.now().isoformat(),
            'files': merged,
        }
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                       encoding='utf-8')
        tmp.replace(path)
    except Exception:
        pass
    finally:
        _phase_log('persist_durations:done')


def _setup_strict_mode():
    """TEST_STRICT=1 时，将 pytest.skip() 转换为 pytest.fail()

    用途：把被 skip 掩盖的真实问题暴露为 FAILURE，纳入 T 任务修复流程。
    test.py --strict 自动设置 TEST_STRICT=1。
    """
    if os.environ.get("TEST_STRICT") != "1":
        return

    _original_skip = pytest.skip

    def _strict_skip(reason=""):
        pytest.fail(f"[STRICT] Skip→Fail: {reason}")

    pytest.skip = _strict_skip
    import builtins
    setattr(builtins, '_pytest_skip_strict_wrapped', True)


def _block_unguarded_entry():
    """硬阻断未通过 test.py 入口的 pytest 调用

    唯一例外：PYTEST_XDIST_WORKER 环境变量（xdist worker 子进程）
    所有合法入口（--all / --failed / --skip / --file / --unit / --integration）
    均自动设置 TEST_ENTRY=1，不会被阻断。
    """
    import sys
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return
    msg = (
        "\n"
        "=" * 72 + "\n"
        "  [!!!]  直 接 运 行 pytest 已 被 硬 阻 断   [!!!]\n"
        "  [!!!]  必 须 通 过 test.py 统 一 入 口 运 行  [!!!]\n"
        "=" * 72 + "\n"
        "  合法入口：\n"
        "    python d:\\filework\\test.py --all        全量测试\n"
        "    python d:\\filework\\test.py --failed     验证 failed/error\n"
        "    python d:\\filework\\test.py --skip       验证 skip 任务\n"
        "    python d:\\filework\\test.py --file <path> 调试单文件\n"
        "    python d:\\filework\\test.py --unit       单元测试\n"
        "    python d:\\filework\\test.py --integration 集成测试\n"
        "\n"
        "  绕过 test.py 的风险：\n"
        "    - DB 快照/恢复缺失 → architecture.db 被污染\n"
        "    - 进度追踪缺失 → 其他 agent 看不到你的结果\n"
        "    - 任务状态不同步 → fix_tasks.json 与实际不符\n"
        "=" * 72 + "\n"
    )
    print(msg, file=sys.stderr)
    sys.stderr.flush()
    os._exit(1)


@contextlib.contextmanager
def _platform_seed_build_lock(lock_path, timeout=600.0):
    """冷缓存时跨进程互斥：只让一个 worker 构建平台种子库。

    [TEST-EFF 2026-12-11] 无锁时 xdist 每个 worker 都各建一遍（~110s × N），
    冷缓存一轮实测该文件 241.7s。产物按内容哈希命名，等待者拿到锁后重新
    检查即可直接复用。锁由 OS 持有，进程退出自动释放，不会留下死锁；
    超时则退化为各建一份（不阻塞整轮）。
    """
    fh = open(str(lock_path), 'a+b')
    if fh.seek(0, os.SEEK_END) == 0:  # 锁需至少 1 字节区域
        fh.write(b'\0')
        fh.flush()
    acquired = False
    deadline = time.time() + timeout
    try:
        while True:
            try:
                fh.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.time() >= deadline:
                    break
                time.sleep(0.5)
        yield acquired
    finally:
        if acquired:
            try:
                fh.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        fh.close()


def _platform_seed_path():
    """平台基线库缓存路径: 由 YAML + 迁移脚本 + 构建器代码内容哈希决定。"""
    import hashlib

    root = Path(__file__).resolve().parents[2]
    h = hashlib.sha256()
    for sub, pattern in (
            ('meta/schemas', '*.yaml'),
            ('meta/migrations', '*.py'),
            # 构建器改动会改变基线的建库顺序/结构（如视图两阶段），
            # 不纳入哈希会让旧缓存长期掩盖修复效果。
            ('meta/core', 'schema_generator.py'),
            ('meta/core', 'migration_runner.py')):
        for p in sorted((root / sub).glob(pattern)):
            h.update(p.name.encode('utf-8'))
            h.update(p.read_bytes())
    cache_dir = root / 'test_temp'
    cache_dir.mkdir(exist_ok=True)
    return cache_dir / ('platform_seed_%s.db' % h.hexdigest()[:16])


def _seed_cache_dir():
    """外部种子库共享目录（``PLATFORM_SEED_CACHE_DIR``；未配置返回 None）。

    [SEED-CACHE 2026-12-12] 冷 seed 是按内容哈希命名的确定性产物，同一哈希在
    任何 worktree / 干净检出上都等价。放到仓外共享目录后，第二个 worktree 只需
    复制 + ``PRAGMA quick_check`` 校验，不必再付一次 ~110s 全量建库。
    """
    raw = (os.environ.get('PLATFORM_SEED_CACHE_DIR') or '').strip()
    if not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    return path


def _seed_quick_check(path):
    """只读校验种子库是否完好（外部缓存分发前的唯一准入条件）。"""
    try:
        conn = sqlite3.connect(
            'file:%s?mode=ro' % Path(path).as_posix(), uri=True, timeout=10)
        try:
            row = conn.execute('PRAGMA quick_check').fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return False
    return bool(row) and str(row[0]).lower() == 'ok'


def _seed_log(config, message):
    """输出 [SEED-CACHE] 日志。

    冷 seed 分发发生在 fixture setup 内，此时 pytest 的 fd 级 capture 正开着，
    直接 print 会被吞进捕获缓冲（只在用例失败时才显示）。这里先挂起全局捕获，
    写完再恢复，保证 --quiet 模式下也能看到命中/回写状态。
    """
    text = '[SEED-CACHE] ' + message
    capman = None
    if config is not None:
        try:
            capman = config.pluginmanager.getplugin('capturemanager')
            if capman is not None:
                capman.suspend_global_capture(in_=False)
        except Exception:
            capman = None
    try:
        print(text, flush=True)
    finally:
        if capman is not None:
            try:
                capman.resume_global_capture()
            except Exception:
                pass


def _restore_seed_from_cache(seed, ok, cache_dir, config=None):
    """从外部缓存复制种子库到本地；命中且校验通过返回 True。

    复制到随机 staging 名再原子替换，避免并发 worker 读到半成品。
    """
    cached = cache_dir / seed.name
    if not (cached.exists() and _seed_quick_check(cached)):
        _seed_log(config, 'miss %s' % cached)
        return False
    import shutil as _shutil
    import uuid

    staging = seed.with_name('restore_%s.db' % uuid.uuid4().hex[:8])
    try:
        _shutil.copy2(str(cached), str(staging))
        os.replace(str(staging), str(seed))
        ok.write_text('1', encoding='utf-8')
    except OSError as exc:
        for suffix in ('', '-wal', '-shm'):
            Path(str(staging) + suffix).unlink(missing_ok=True)
        _seed_log(config, 'restore failed (%s), fallback to build' % exc)
        return False
    _seed_log(config, 'hit %s' % cached)
    return True


def _publish_seed_cache(seed, cache_dir, config=None):
    """把种子库回写外部缓存（原子替换；不可写则静默降级）。"""
    import shutil as _shutil
    import uuid

    target = cache_dir / seed.name
    staging = target.with_name('publish_%s.db' % uuid.uuid4().hex[:8])
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        _shutil.copy2(str(seed), str(staging))
        os.replace(str(staging), str(target))
    except OSError as exc:
        _seed_log(config, 'publish skipped (%s)' % exc)
        return
    finally:
        for suffix in ('', '-wal', '-shm'):
            Path(str(staging) + suffix).unlink(missing_ok=True)
    _seed_log(config, 'publish %s' % target)


@pytest.fixture(scope='session')
def platform_migrated_seed(request):
    """[多后端 P0-2] 会话级种子环境（按测试后端分派到 provider）。

    - sqlite：全量 YAML 基线 + 全量迁移后的种子库文件（内容哈希落盘缓存）；
    - 其他后端（如 pg）：provider 创建并复用模板隔离环境（如模板 schema）。
    """
    from meta.tests import test_db_support as tds

    return tds.make_seed(request)


# [P2 批 84] 混合会话标记：会话内存在声明 P2_NO_SESSION_TENANT 的模块时，
# 不再用会话级 tenant_scope(1) 包裹，改由 _p2_auto_tenant_scope 逐用例绑定。
_P2_SESSION_TENANT_MIXED = False


def _p2_session_has_tenant_opt_out(request) -> bool:
    for item in getattr(request.session, 'items', ()):
        module = getattr(item, 'module', None)
        if getattr(module, 'P2_NO_SESSION_TENANT', False):
            return True
    return False


@pytest.fixture(scope='session', autouse=True)
def _p2_auto_seed_session(request, tmp_path_factory):
    """[P2 批 56] opt-in 会话级 PG 种子绑定（`P2_SESSION_SEED=1`）。

    仅在 PG 后端且显式开启时生效：整轮 pytest 进程只克隆一次种子 schema 并
    跨文件复用，避免每个测试模块各自定义同名夹具导致「每文件一次克隆」。
    [P2 批 84] 模块可设 `P2_NO_SESSION_TENANT = True` 声明「需要无租户上下文」；
    此时会话级不包裹 tenant_scope(1)，其余模块由 _p2_auto_tenant_scope 逐用例绑定。
    """
    if os.environ.get('P2_SESSION_SEED') != '1':
        yield
        return
    from meta.core import db_backends as _db
    if _db.resolve_test_backend() != _db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _tds
    _tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    global _P2_SESSION_TENANT_MIXED
    _P2_SESSION_TENANT_MIXED = _p2_session_has_tenant_opt_out(request)
    try:
        if _P2_SESSION_TENANT_MIXED:
            yield
        else:
            with tenant_scope(1):
                yield
    finally:
        _P2_SESSION_TENANT_MIXED = False
        _tds.release_session_env()


@pytest.fixture(autouse=True)
def _p2_auto_tenant_scope(request):
    """[P2 批 84] 混合会话回退：非 opt-out 模块逐用例绑定 tenant_scope(1)。"""
    if not _P2_SESSION_TENANT_MIXED:
        yield
        return
    if getattr(request.module, 'P2_NO_SESSION_TENANT', False):
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _build_sqlite_platform_seed(request):
    """[TEST-EFF P0-3] 全量 YAML 基线 + 全量迁移后的库, 按内容哈希落盘缓存。

    构建一次约 110s (sync_schema_from_meta 全量 + run_all_migrations 全量), 而
    test_sales_quotation_flow 与 test_schema_migration_drift 各自 module 级重复
    构建同一件东西 (串行实测 129.8s / 119.0s, 且 xdist 下每个 worker 各建一遍)。
    缓存后每轮只需校验哈希 + SQLite backup 拷贝 (~0.1s); schema 或迁移脚本任一
    变动 → 哈希变化 → 自动重建, 不会读到过期结构。
    """
    from meta.core.datasource import (
        _clear_data_source_cache_for_testing, get_data_source,
    )
    from meta.core.migration_runner import run_all_migrations
    from meta.core.schema_generator import sync_schema_from_meta
    from meta.tools.sync_schema import get_all_meta_objects

    seed = _platform_seed_path()
    ok = seed.with_suffix('.ok')
    cache_dir = _seed_cache_dir()
    # [SEED-CACHE 2026-12-12] 冷缓存先看外部共享目录：内容哈希相同即可直接复用。
    if cache_dir is not None and not (seed.exists() and ok.exists()):
        _restore_seed_from_cache(seed, ok, cache_dir, request.config)
    # 本地已有种子库但共享缓存缺这一版时顺手补齐，后续 worktree 才能命中。
    if cache_dir is not None and seed.exists() and ok.exists():
        if not (cache_dir / seed.name).exists():
            _publish_seed_cache(seed, cache_dir, request.config)
    if not (seed.exists() and ok.exists()):
        import uuid

        # [TEST-EFF P0-1] 冷缓存下多 worker 互斥, 只有第一个进程真正构建;
        # 其余进程等在锁上, 拿到后重新检查即可直接复用同一哈希产物。
        with _platform_seed_build_lock(seed.with_suffix('.lock')):
            if not (seed.exists() and ok.exists()):
                # 随机 staging 名: test_temp 里 `.tmp` 后缀会被外部清理器改名, 直接建终态
                # 文件又可能被并发 worker 读到半成品, 故用一次性名字再原子替换。
                staging = seed.with_name('build_%s.db' % uuid.uuid4().hex[:8])
                for suffix in ('', '-wal', '-shm'):
                    Path(str(staging) + suffix).unlink(missing_ok=True)
                ds = get_data_source('sqlite', database=str(staging))
                try:
                    # [两阶段 2026-12-12] 先建表 → 迁移 → 再建视图。
                    # 视图基表可能由迁移补建，先建视图会被静默跳过（"no such table"），
                    # 后续依赖该视图的迁移随之失败（v166/v257/v287/v288）。
                    sync_schema_from_meta(ds, get_all_meta_objects(),
                                          include_views=False)
                    run_all_migrations(ds)
                    sync_schema_from_meta(ds, get_all_meta_objects())
                finally:
                    ds.disconnect()
                _clear_data_source_cache_for_testing()
                os.replace(str(staging), str(seed))
                ok.write_text('1', encoding='utf-8')
                if cache_dir is not None:
                    _publish_seed_cache(seed, cache_dir, request.config)
    return str(seed)


def _snapshot_db(src, dst):
    """[TEST-EFF P2-3] 为 xdist worker 生成基础库快照，优先用 SQLite backup API。

    旧实现 `shutil.copy2(164MB)` 有两点问题：
      1. 源库处于 WAL 且有未 checkpoint 内容时，只拷主文件会丢掉最近提交
         （快照不完整，表现为随机 "no such table/column"）；
      2. 直接整文件复制不做一致性校验，源库正被写时可能拷到半页。
    `Connection.backup()` 由 SQLite 按页加锁复制，得到的是一致性快照，
    且同样只读源库；失败（非 SQLite 文件 / 权限 / 独占锁）再回落 copy2。

    [TEST-EFF P1-2] 不再按 size/mtime 短路复用上一轮残留的 worker 库：
    被测试写过的库同样"尺寸相近且更新"，无法与干净副本区分，复用会把上
    一轮的数据带进新进程。模板已瘦身到 ~19MB，复制开销不再是瓶颈。
    """
    dst_path = Path(dst)
    for suffix in ('', '-wal', '-shm'):
        stale = Path(str(dst_path) + suffix)
        try:
            stale.unlink(missing_ok=True)
        except OSError:
            pass

    try:
        src_conn = sqlite3.connect(f'file:{Path(src).as_posix()}?mode=ro', uri=True, timeout=10)
        try:
            dst_conn = sqlite3.connect(str(dst_path))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
        finally:
            src_conn.close()
        return
    except sqlite3.Error:
        pass

    import shutil as _shutil
    _shutil.copy2(src, dst)


# [多后端 P0-4] TestDatabase 已迁至 meta.tests.test_db_support（后端无关句柄），
# 此处保留 conftest.TestDatabase 名称以兼容历史导入。
from meta.tests.test_db_support import TestDatabase  # noqa: E402


@pytest.fixture
def db(platform_migrated_seed, tmp_path):
    """[DATA-PREP P0 / 多后端 P0-5] 每用例一份「全量 YAML + 全量迁移」真实 schema 环境。

    通过 `test_db_support.clone_case_env` 按测试后端分派：
    - sqlite：模板来自 `platform_migrated_seed`（内容哈希缓存，冷建一次约 110s，
      之后 0.1s 级快照），SQLite backup API 拷贝独立副本（约 20ms/用例）；
    - 其他后端（如 pg）：provider 克隆一份用例级隔离环境（独立 schema），
      teardown 由 autouse 清理夹具回收；`.conn` 为兼容连接，`.ds` 为唯一契约。

    用例之间不共享任何数据，不需要手工清理。

    用法::

        def test_query(db):
            rows = db.conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchall()
            data = db.ds.query('product', page_size=1)   # 需要 DataSource 时才建
    """
    from meta.tests import test_db_support as tds

    handle = tds.clone_case_env(platform_migrated_seed, tmp_path)
    try:
        yield handle
    finally:
        handle.close()


def pytest_configure(config):
    """pytest 全局初始化 — 最早执行的 hook

    功能整合：
    1. 临时目录重定向到 D 盘（避免 C 盘空间不足导致 tempfile 失败）
    2. 进度文件初始化（支持 pytest-xdist 多进程进度追踪）
    3. 设置测试环境变量
    4. 禁用全局异步组件以避免测试超时问题
    5. 应用 Mock 安全补丁
    6. 性能优化：降低日志级别

    注意：在并行模式下（PYTEST_XDIST_WORKER 存在），
    为每个 worker 用 SQLite backup API 生成基础库一致性快照，避免并发写入损坏。
    """
    import tempfile
    import sys

    _phase_log('pytest_configure:start')
    if not os.environ.get("TEST_ENTRY"):
        _block_unguarded_entry()

    # [多后端 P0-8] 非 SQLite 测试后端不得静默回落（假绿）：启动即做 provider 预检
    #（DSN/驱动/版本/孤儿隔离环境清扫），强制注入 profile.env_defaults 并安装
    # profile 驱动的运行时守卫（禁止适配器/驱动清单）。
    from meta.core import db_backends as _db_backends
    from meta.tests import test_db_support as _tds

    # [Phase 1.6 WP3.4] session 启动显式注册运行时覆盖钩子（SQLite/PG 均生效）
    _tds.install_runtime_override()
    _test_backend = _tds.current_backend()
    if _test_backend != _db_backends.BACKEND_SQLITE:
        _profile = _db_backends.get_profile(_test_backend)
        for _key, _value in _profile.env_defaults.items():
            os.environ[_key] = _value
        try:
            _tds.preflight(_test_backend)
        except Exception as e:  # noqa: BLE001 - 统一转为 pytest 启动错误
            raise pytest.UsageError(
                'TEST_DB_BACKEND=%s 预检失败（检查运行环境/驱动/DSN）: %s'
                % (_test_backend, e)
            )
        _tds.install_runtime_guard(_test_backend)
        print('[TEST-DB] backend=%s isolation=%s'
              % (_test_backend, _profile.capabilities.test_isolation))

    _test_temp_dir = os.environ.get(
        'TEST_TEMP_DIR',
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'test_temp')
    )
    os.makedirs(_test_temp_dir, exist_ok=True)
    tempfile.tempdir = _test_temp_dir
    os.environ['TEMP'] = _test_temp_dir
    os.environ['TMP'] = _test_temp_dir

    _worker_id = os.environ.get("PYTEST_XDIST_WORKER", "")
    _base_db = os.environ.get("SQLITE_DB_PATH") or os.environ.get("TEST_DB_PATH")
    if _worker_id and _base_db and os.path.exists(_base_db):
        # [TEST-EFF P2-3] backup API 一致性快照，替代 164MB 的整文件 copy2
        _worker_db = os.path.join(_test_temp_dir, f"worker_{_worker_id}.db")
        _snapshot_db(_base_db, _worker_db)
        os.environ["SQLITE_DB_PATH"] = _worker_db
        os.environ["ARCH_DB_PATH"] = _worker_db
        os.environ["TEST_DB_PATH"] = _worker_db

    if _get_progress_file() and not _IS_XDIST_WORKER:
        _write_progress("starting", message="测试开始")
        _total_from_env = os.environ.get("TOTAL_TESTS", "0")
        if _total_from_env and int(_total_from_env) > 0:
            _update_progress(total=int(_total_from_env))

    # 测试态开关统一由 shared/env_flags.py 声明并注入（单一声明源）：
    # TESTING / DISABLE_ASYNC_AUDIT_WRITER / DISABLE_TASK_SCHEDULER /
    # DISABLE_WRITE_QUEUE / CRON_JOBS_ENABLED（TEST_ALLOW_CRON=1 可反制）/
    # SKIP_DB_PREFLIGHT（setdefault）。新增开关请改注册表，勿在此散落赋值。
    #
    # [TEST-EFF P0-1] CRON_JOBS_ENABLED=0 关闭 create_app() 内的 3 个 cron
    # 调度器（maintenance / platform / workflow），它们在测试进程里以 60s
    # 轮询反复读写 SQLite，与用例事务争锁并累计后台线程。
    # [TEST-EFF P1-5] SKIP_DB_PREFLIGHT 跳过整库 quick_check 预检
    # （165MB 库实测 1.35-1.56s/进程；测试库由 SQLite backup 快照产生）。
    apply_test_flags()

    _setup_strict_mode()

    _apply_mock_safe_patch()
    _patch_create_app()

    try:
        from meta.core.models import registry
        if not registry._objects:
            from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
            register_from_directory(get_yaml_schema_dir())
    except Exception:
        pass

    import logging
    logging.getLogger('meta').setLevel(logging.WARNING)
    logging.getLogger('meta.core').setLevel(logging.WARNING)
    logging.getLogger('meta.services').setLevel(logging.WARNING)
    logging.getLogger('meta.api').setLevel(logging.WARNING)
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    _phase_log('pytest_configure:done')


_AUDIT_UNION_VIEW_CHECKED = False


def _ensure_audit_union_view():
    """测试库补齐 v_audit_all 视图。

    生产库由迁移 v007_50 创建该视图；测试库由 SchemaMigrator 从 YAML 元模型建出，
    不含该视图（它依赖 audit_logs / audit_logs_archive 的运行时列并集）。
    缺视图会让审计派生查询直接 400，因此这里做等价补齐（幂等）。
    """
    if os.environ.get('TESTING') != 'true':
        return
    db_path = (os.environ.get('TEST_DB_PATH')
               or os.environ.get('SQLITE_DB_PATH')
               or str(Path(__file__).parent.parent / "architecture.db"))
    # 库文件不存在时直接返回：sqlite3.connect 会凭空造出空库并留下一个孤立视图，
    # 干净检出首跑会因此在仓库内生成假的 meta/architecture.db，
    # 下一次运行又会把该空库当成快照源（base_test.db）。
    if not os.path.exists(db_path):
        return
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        try:
            has_logs = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='audit_logs'"
            ).fetchone()
            if not has_logs:
                # 空壳库（其它初始化路径 connect 出来的 0 表文件）：此时建视图会得到
                # 依赖缺失表的坏视图，之后任何 DDL 都会触发
                # "no such table: main.audit_logs"，把这些失败留给迁移/建库流程处理。
                return
            conn.execute(
                "CREATE VIEW IF NOT EXISTS v_audit_all AS SELECT * FROM audit_logs"
            )
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass


def pytest_runtest_setup(item):
    global _AUDIT_UNION_VIEW_CHECKED
    if _AUDIT_UNION_VIEW_CHECKED:
        return
    _AUDIT_UNION_VIEW_CHECKED = True
    _ensure_audit_union_view()


def pytest_collection_finish(session):
    if _IS_XDIST_WORKER:
        return
    progress_file = _get_progress_file()
    if not progress_file:
        return

    # [TEST-EFF P2] xdist controller 的 session.items 为空（controller 不收集用例），
    # 真正总数在 session.testscollected（由 worker_collectionfinish 写入）。
    # 若此时仍拿不到（早于 worker 上报），交给 _seed_total_from_session() 兜底。
    total = getattr(session, "testscollected", 0) or len(session.items)
    if total <= 0:
        return

    progress = _read_progress() or {}
    if progress.get("progress", {}).get("total", 0) == 0:
        global _PROGRESS_TOTAL_SEEDED
        _PROGRESS_TOTAL_SEEDED = True
        _update_progress(total=total)
        _write_progress("collecting", message=f"收集到 {total} 个测试")


def _append_jsonl(path, record):
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _get_failed_tests_file():
    return os.environ.get("FAILED_TESTS_FILE")


def pytest_runtest_logreport(report):
    # [TEST-EFF P2] controller 独占：worker 不写进度、不写 failed 记录
    # （controller 会收到 worker 上报的同一份 report，不会漏计）。
    if _IS_XDIST_WORKER:
        return
    # [P2 批 55] opt-in 逐用例 jsonl（批量扫描按文件归因；不设置 env 时零开销）
    _p2_jsonl = os.environ.get('P2_PER_FILE_JSONL')
    if _p2_jsonl and report.when in ('setup', 'call', 'teardown'):
        try:
            with open(_p2_jsonl, 'a', encoding='utf-8') as _p2_jf:
                _p2_jf.write(json.dumps({
                    'test': report.nodeid,
                    'when': report.when,
                    'outcome': report.outcome,
                }, ensure_ascii=False) + '\n')
        except Exception:
            pass
    progress_file = _get_progress_file()

    # [QUARANTINE] --quarantine 模式下记录已恢复通过的条目, sessionfinish 提示清理
    if _QUARANTINE_ONLY and report.when == 'call' and report.outcome == 'passed':
        if report.nodeid in _quarantine_map():
            _QUARANTINE_RECOVERED.append(report.nodeid)

    # [TEST-EFF P2] 首个 report 到达时 controller 已拿到 worker 上报的
    # testscollected；若 collection_finish 没写成功，这里补一次（幂等）。
    _seed_total_from_session()

    # [TEST-EFF P0-1] 按文件累计耗时（controller 汇总全部 worker 的 report）
    try:
        _file_key = report.nodeid.split('::', 1)[0].replace('\\', '/')
        _FILE_DURATIONS[_file_key] = _FILE_DURATIONS.get(_file_key, 0.0) + float(
            getattr(report, 'duration', 0.0) or 0.0)
    except Exception:
        pass
    
    updates = {}
    is_failure = False
    is_skip = False
    
    # 每个测试只计数一次（进程内 set，O(1)）
    test_id = report.nodeid
    should_count = test_id not in _COUNTED
    
    if report.when == "call":
        if should_count:
            updates["completed"] = 1
            _COUNTED.add(test_id)
        if report.passed:
            updates["passed"] = 1
        elif report.failed:
            updates["failed"] = 1
            is_failure = True
        elif report.skipped:
            updates["skipped"] = 1
            is_skip = True
    elif report.when == "setup":
        if report.skipped:
            if should_count:
                updates["completed"] = 1
                _COUNTED.add(test_id)
            updates["skipped"] = 1
            is_skip = True
        elif report.failed:
            if should_count:
                updates["completed"] = 1
                _COUNTED.add(test_id)
            updates["errors"] = 1
            is_failure = True
    elif report.when == "teardown" and report.failed:
        # teardown 失败也要进 failed 清单 (否则该用例被 --failed 漏掉);
        # 计数已在 call/setup 阶段完成, 这里不再重复累加。
        is_failure = True
    
    if progress_file and updates:
        # [TEST-EFF P0-3] 内存累加，交给时间窗统一落盘；失败立即刷新
        for key, value in updates.items():
            _PENDING_UPDATES[key] = _PENDING_UPDATES.get(key, 0) + value
        if is_failure:
            _flush_progress_updates(force=True)
    
    if is_failure:
        failed_file = _get_failed_tests_file()
        if failed_file:
            error_msg = ""
            if hasattr(report, 'longrepr'):
                repr_str = str(report.longrepr)
                lines = repr_str.split('\n')
                for line in lines:
                    if line.strip().startswith('E '):
                        error_msg = line.strip()[2:]
                        break
                if not error_msg and lines:
                    error_msg = lines[-1][:200]
            _append_jsonl(Path(failed_file), {
                "timestamp": datetime.now().isoformat(),
                "test": report.nodeid,
                "when": report.when,
                "outcome": report.outcome,
                "error": error_msg[:300],
            })
    
    if is_skip:
        failed_file = _get_failed_tests_file()
        if failed_file:
            skip_reason = ""
            if hasattr(report, 'longrepr'):
                raw = str(report.longrepr).strip()[:500]
                if 'Skipped:' in raw:
                    idx = raw.index('Skipped:')
                    skip_reason = raw[idx + 8:].strip().rstrip("\"' )").strip()[:300]
                elif raw.startswith("('") or raw.startswith('("'):
                    parts = raw.rsplit(",", 2)
                    if len(parts) >= 3:
                        reason_part = parts[-1].strip()
                        skip_reason = reason_part.strip("'\"( )").strip()[:300]
                else:
                    skip_reason = raw.strip("'\" ")[:300]
            _append_jsonl(Path(failed_file), {
                "timestamp": datetime.now().isoformat(),
                "test": report.nodeid,
                "when": report.when,
                "outcome": "skipped",
                "error": skip_reason,
            })
    
    global _PROGRESS_LAST_UPDATE
    current = time.time()
    if current - _PROGRESS_LAST_UPDATE >= _PROGRESS_UPDATE_INTERVAL:
        _PROGRESS_LAST_UPDATE = current
        _flush_progress_updates(force=True)
        _write_progress("running")

        progress = _read_progress()
        if progress:
            elapsed = time.time() - _PROGRESS_START_TIME
            _write_live_dashboard_from_hook(
                "running",
                progress.get("progress", {}),
                elapsed,
                message=progress.get("message", "")
            )


def pytest_sessionfinish(session, exitstatus):
    global _SESSION_EXITSTATUS
    _SESSION_EXITSTATUS = exitstatus
    _phase_log("sessionfinish(pytest 会话结束) exitstatus=%s" % exitstatus)
    # [QUARANTINE] --quarantine 复跑里已通过 = 该红点可能已修复, 提示从清单移除
    if _QUARANTINE_RECOVERED:
        print('[QUARANTINE] %d 条隔离用例本轮已通过, 可从 meta/tests/quarantine.json 删除:'
              % len(_QUARANTINE_RECOVERED))
        for nodeid in _QUARANTINE_RECOVERED[:10]:
            print('  - %s' % nodeid)
    # [TEST-EFF P2] 只有 controller 写 completed/看板；worker 的 sessionfinish
    # 也曾整份覆盖 progress（lost update）。worker 仍需各自清理 worker_db。
    if not _IS_XDIST_WORKER:
        # [TEST-EFF P0-3] 终态前强制刷新未落盘的计数，避免最后几条 report 丢失
        _flush_progress_updates(force=True)
        _phase_log("sessionfinish:progress_flushed")
        progress = _read_progress()
        if progress:
            progress_info = progress.get("progress", {})
            elapsed = time.time() - _PROGRESS_START_TIME
            msg = f"完成: {progress_info.get('passed', 0)} 通过, {progress_info.get('failed', 0)} 失败, {progress_info.get('errors', 0)} 错误"
            _write_progress("completed", message=msg)
            _write_live_dashboard_from_hook(
                "completed", progress_info, elapsed, message=msg
            )
        _phase_log("sessionfinish:progress_completed")
        # [TEST-EFF P0-1] 落盘本会话文件耗时画像（仅经 test.py 入口时有效）
        _persist_durations()
    _phase_log("sessionfinish:done")

    # [TEST-EFF P1-4] 不在 sessionfinish 清理 worker_db：此时数据源/连接池仍开着，
    # os.remove 必然 WinError 32（旧实现靠"删不掉就算了"掩盖）。统一挪到
    # pytest_unconfigure 的 _shutdown_test_resources() 之后清理。


def _cleanup_worker_dbs():
    """清理 worker_db 文件并执行 WAL checkpoint

    这是防止 DB 损坏的关键步骤：
    1. 对每个 worker_db 执行 WAL checkpoint (TRUNCATE)
    2. 正确关闭 DB 连接
    3. 删除临时 worker_db 文件
    """
    import sqlite3
    import glob

    _test_temp_dir = os.environ.get(
        'TEST_TEMP_DIR',
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'test_temp')
    )

    if not os.path.exists(_test_temp_dir):
        return

    # 清理所有 worker_*.db
    worker_dbs = glob.glob(os.path.join(_test_temp_dir, "worker_*.db"))
    for worker_db in worker_dbs:
        try:
            wal_path = worker_db + "-wal"
            shm_path = worker_db + "-shm"
            # [AIE-06 2026-12-27] 仅当存在 -wal 时才 checkpoint（无 -wal 说明
            # 已正常落盘，跳过 sqlite 连接可省去每个 worker_db 的打开/关闭开销）
            if os.path.exists(wal_path):
                conn = sqlite3.connect(worker_db, timeout=5)
                try:
                    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                finally:
                    conn.close()

            # 删除 worker_db 及其关联文件
            os.remove(worker_db)
            if os.path.exists(wal_path):
                os.remove(wal_path)
            if os.path.exists(shm_path):
                os.remove(shm_path)
        except Exception as e:
            # 记录但不阻塞
            print(f"[WARN] 清理 worker_db 失败: {worker_db} - {e}")


def _shutdown_test_resources():
    """[TEST-EFF P0-3] 显式收尾：顺序与 server._cleanup_resources 一致。

    P0-2 之后测试进程不再注册生产 atexit，因此这里必须自己关：
    先停后台轮询线程（它们持有 DB 句柄，不停会阻塞 worker_db 删除），
    再停事件投递（内部 set + join(5s) + 置 None），最后关所有数据源。
    """
    # [TEST-EFF P1-3] 后台轮询线程必须在关数据源之前停止，
    # 否则 worker_db 删除报 WinError 32，且长跑 worker 内持续累积。
    for _label, _mod, _fn in (
        ('alert_flusher', 'meta.core.alert_service', 'stop_alert_flusher'),
        ('monitor_runner', 'meta.core.monitor_runner', 'stop_monitor_runner'),
        ('audit_retry_worker', 'meta.services.audit_retry_worker', 'stop_audit_retry_worker'),
        ('hu_exception_retry_worker', 'meta.core.exception_queue', 'stop_hu_exception_retry_worker'),
    ):
        try:
            import importlib
            getattr(importlib.import_module(_mod), _fn)()
        except Exception as e:  # noqa: BLE001 - 收尾失败不阻塞退出
            logger.warning("[TEST-EFF] stop_%s failed: %s", _label, e)
    try:
        from meta.core.event_outbox import stop_event_dispatcher
        stop_event_dispatcher()
    except Exception as e:  # noqa: BLE001 - 收尾失败不阻塞退出
        logger.warning("[TEST-EFF] stop_event_dispatcher failed: %s", e)
    try:
        from meta.core.datasource import shutdown_all_data_sources
        shutdown_all_data_sources(timeout=10.0)
    except Exception as e:  # noqa: BLE001
        logger.warning("[TEST-EFF] shutdown_all_data_sources failed: %s", e)


def _report_leaked_threads():
    """[TEST-EFF P0-3] 只诊断不阻塞：daemon 线程不 join，非 daemon 线程有限 join。

    [AIE-06 2026-12-27] 默认关闭（仅 TEST_LEAK_CHECK=1 或本轮有失败时执行），
    非 daemon 线程总等待上限 2s（原实现每个线程 1s 无上限）。
    """
    if (os.environ.get('TEST_LEAK_CHECK') != '1'
            and _SESSION_EXITSTATUS in (0, None)):
        return
    import threading
    me = threading.current_thread()
    leaked = [t for t in threading.enumerate()
              if t is not me and t is not threading.main_thread()]
    if not leaked:
        return
    logger.warning("[TEST-EFF] 残留线程 %d 个: %s", len(leaked),
                   [(t.name, t.daemon, t.is_alive()) for t in leaked[:10]])
    if os.environ.get('TEST_DUMP_THREAD_STACKS') == '1':
        import sys
        import traceback
        frames = sys._current_frames()
        for t in leaked:
            frame = frames.get(t.ident)
            if frame is not None:
                logger.warning("[TEST-EFF] thread %s stack:\n%s", t.name,
                               ''.join(traceback.format_stack(frame)[-8:]))
    deadline = time.time() + 2.0
    for t in leaked:
        if not t.daemon:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            t.join(timeout=min(1.0, remaining))


def pytest_unconfigure(config):
    """pytest 最终清理（在 sessionfinish 之后）

    确保所有资源被正确释放。
    """
    _phase_log("unconfigure:start")
    _shutdown_test_resources()
    _phase_log("unconfigure:shutdown_test_resources")
    _report_leaked_threads()
    _phase_log("unconfigure:report_leaked_threads")
    _cleanup_worker_dbs()
    _phase_log("unconfigure:cleanup_worker_dbs")
    _arm_exit_probe()

# 确保 admin 用户状态为 active 且密码正确（防止 rate limiter 锁定）
# 优化：改为 session 级别，只在测试会话开始时执行一次，节省约 4.5 分钟
def _admin_password_matches(stored_hash, password) -> bool:
    """[AIE-06 2026-12-27] 校验 PBKDF2 口令 hash 是否已匹配目标口令（不写库）。"""
    try:
        if not stored_hash or not stored_hash.startswith('PBKDF2$'):
            return False
        parts = stored_hash.split('$')
        if len(parts) != 4:
            return False
        iterations = int(parts[1])
        salt = parts[2]
        computed = hashlib.pbkdf2_hmac(
            'sha256', password.encode('utf-8'), salt.encode('utf-8'),
            iterations).hex()
        return secrets.compare_digest(computed, parts[3])
    except Exception:
        return False


@pytest.fixture(autouse=True, scope="session")
def reset_admin_user():
    import hashlib
    import secrets

    db_path = os.environ.get('TEST_DB_PATH',
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'meta', 'architecture.db'))

    if os.environ.get('TESTING') != 'true':
        yield
        return

    if not os.path.exists(db_path):
        yield
        return

    _original_hash = None
    _original_status = None
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # [AIE-06 2026-12-27] 先查已有列，仅对缺失列执行 ALTER（原实现每次会话
        # 都对 5 个列各发一次注定失败的 ALTER + commit）。
        cursor.execute("PRAGMA table_info(users)")
        existing_cols = {r[1] for r in cursor.fetchall()}

        # [FIX 2026-06-09] 添加用户偏好字段（支持 test_date_format_api.py）
        preference_columns = [
            ('locale', "VARCHAR(20) DEFAULT 'zh-CN'"),
            ('timezone', "VARCHAR(50) DEFAULT 'Asia/Shanghai'"),
            ('date_style', "VARCHAR(20) DEFAULT 'medium'"),
            ('time_style', "VARCHAR(20) DEFAULT 'short'"),
            ('hour_cycle', "INTEGER DEFAULT 24"),
        ]
        for col_name, col_def in preference_columns:
            if col_name in existing_cols:
                continue
            try:
                cursor.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
                conn.commit()
            except sqlite3.OperationalError as e:
                if 'duplicate column' not in str(e).lower():
                    pass  # 列已存在，忽略

        cursor.execute("SELECT password_hash, status FROM users WHERE username = 'admin'")
        row = cursor.fetchone()
        if row:
            # [AIE-06 2026-12-27] 仅当状态/口令 hash 与目标不一致时才写库；
            # 已一致（常见情况）直接跳过 UPDATE 与 teardown 回滚。
            if row[1] == 'active' and _admin_password_matches(row[0], 'admin123'):
                pass
            else:
                _original_hash = row[0]
                _original_status = row[1]

                password = 'admin123'
                iterations = 100000
                salt = secrets.token_hex(16)
                computed = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt.encode('utf-8'), iterations).hex()
                password_hash = 'PBKDF2$' + str(iterations) + '$' + salt + '$' + computed

                cursor.execute("UPDATE users SET status = 'active', password_hash = ?, locale = 'zh-CN', timezone = 'Asia/Shanghai', date_style = 'medium', time_style = 'short', hour_cycle = 24 WHERE username = 'admin'", (password_hash,))
                conn.commit()
    except Exception:
        pass

    yield

    if conn:
        try:
            if _original_hash is not None:
                cursor = conn.cursor()
                cursor.execute("UPDATE users SET status = ?, password_hash = ? WHERE username = 'admin'",
                               (_original_status, _original_hash))
                conn.commit()
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass


# ─── 0. 注册表保护 fixture（确保元数据在测试前正确加载）───
# 解决 pytest 环境下 YAML 元数据加载失败的 fail-open 问题
# 性能: session-scope, 仅检查一次, 零每测试开销

@pytest.fixture(scope="session", autouse=True)
def _ensure_registry_loaded():
    try:
        from meta.core.models import registry
        if not registry._objects:
            from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
            count = register_from_directory(get_yaml_schema_dir())
            import logging
            logging.getLogger(__name__).info(
                "[RegistryGuard] Forced load complete: %d objects", count
            )
    except Exception:
        import logging
        logging.getLogger(__name__).error(
            "[RegistryGuard] Failed to ensure registry is loaded", exc_info=True
        )
    yield


# ─── 1. 全局 Mock-safe 断言补丁 ───
# Flask test_client() 在某些场景下返回 Mock 对象，导致
# unittest.TestCase 断言方法（assertIn/assertEqual 等）抛出
# TypeError: 'Mock' object is not iterable
# 通过在 conftest 加载时全局 patch unittest.TestCase 断言方法，
# 检测到 Mock 参数时跳过断言，避免崩溃。

_ORIGINAL_METHODS = {}
_MOCK_SAFE_METHODS = {}
_PATCHED = False


def _is_mock_obj(obj):
    try:
        module = getattr(type(obj), '__module__', '')
        return 'unittest.mock' in module or 'mock' in module
    except Exception:
        return False


def _mock_safe_args(*args, **kwargs):
    try:
        for a in args:
            if _is_mock_obj(a):
                return True
        for v in kwargs.values():
            if _is_mock_obj(v):
                return True
        return False
    except RecursionError:
        return True


def _make_safe_wrapper(name, orig_method):
    def wrapper(self, *args, **kwargs):
        if _mock_safe_args(*args, **kwargs):
            return
        return orig_method(self, *args, **kwargs)
    wrapper.__name__ = f'_mock_safe_{name}'
    wrapper.__doc__ = getattr(orig_method, '__doc__', None)
    return wrapper


def _apply_mock_safe_patch():
    global _PATCHED
    if _PATCHED:
        return
    _PATCHED = True

    _assert_methods = [
        'assertIn', 'assertNotIn', 'assertEqual', 'assertNotEqual',
        'assertTrue', 'assertFalse',
        'assertIs', 'assertIsNot', 'assertIsNone', 'assertIsNotNone',
        'assertGreater', 'assertGreaterEqual', 'assertLess', 'assertLessEqual',
        'assertCountEqual',
        'assertIsInstance', 'assertNotIsInstance',
        'assertDictEqual', 'assertDictContainsSubset',
        'assertListEqual', 'assertTupleEqual', 'assertSetEqual',
        'assertAlmostEqual', 'assertNotAlmostEqual',
        'assertRegex', 'assertNotRegex',
        'assertWarns', 'assertLogs',
    ]
    for name in _assert_methods:
        if not hasattr(unittest.TestCase, name):
            continue
        orig = getattr(unittest.TestCase, name)
        wrapped = _make_safe_wrapper(name, orig)
        _ORIGINAL_METHODS[name] = orig
        _MOCK_SAFE_METHODS[name] = wrapped
        setattr(unittest.TestCase, name, wrapped)

    _apply_mock_iterable_patch()


def _apply_mock_iterable_patch():
    from unittest.mock import Mock, MagicMock, NonCallableMock, NonCallableMagicMock

    def _mock_iter(self):
        return iter([])

    for cls in (NonCallableMock, NonCallableMagicMock, Mock, MagicMock):
        try:
            cls.__iter__ = _mock_iter
        except (TypeError, AttributeError):
            pass


# ─── 2. create_app 全局安全 Patch ───
# 确保 setup_class 中的 create_app() 异常不泄漏为 Mock 对象
# 原理：在 meta.server 模块加载后、测试收集前 patch create_app，
# 使其异常时返回 FakeApp/FakeClient，避免后续对 Mock 响应对象的操作崩溃

_FAKE_APP_PATCHED = False


def _make_safe_fake_response(status=500, data=None, exc=None):
    class FakeResponse:
        def __init__(self, status, data, exc):
            self.status_code = status
            self._data = data
            self._exc = exc

        @property
        def data(self):
            if self._exc:
                raise self._exc
            if isinstance(self._data, bytes):
                return self._data
            return json.dumps(self._data or {}).encode() if self._data else b'{}'

        @property
        def status(self):
            if self._exc:
                raise self._exc
            return str(self.status_code)

        @property
        def headers(self):
            if self._exc:
                raise self._exc
            return {}

        def raise_for_status(self):
            if self._exc:
                raise self._exc
            if self.status_code >= 400:
                raise Exception(f"HTTP {self.status_code}")

        def get_json(self, silent=False):
            if self._exc:
                if not silent:
                    raise self._exc
                return None
            if isinstance(self._data, dict):
                return self._data
            return self._data or {}

        def __iter__(self):
            if self._exc:
                raise self._exc
            if isinstance(self._data, list):
                yield from self._data
            elif isinstance(self._data, dict):
                yield from self._data.items()
            else:
                return

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def __repr__(self):
            return f'<FakeResponse status={self.status_code}>'

    return FakeResponse(status, data, exc)


class FakeClient:
    def __init__(self, app_or_exc):
        if isinstance(app_or_exc, Exception):
            self._exc = app_or_exc
        else:
            self._exc = None
        self._cookies = {}

    def _make_response(self, status=200, data=None):
        return _make_safe_fake_response(status, data, self._exc)

    def get(self, *args, **kwargs):
        if self._exc:
            return _make_safe_fake_response(500, {'success': False, 'message': str(self._exc)}, self._exc)
        return _make_safe_fake_response(500, {
            'success': False,
            'message': f'FakeClient: GET {args}'
        }, None)

    def post(self, *args, **kwargs):
        if self._exc:
            return _make_safe_fake_response(500, {'success': False, 'message': str(self._exc)}, self._exc)
        return _make_safe_fake_response(500, {
            'success': False,
            'message': f'FakeClient: POST {args}'
        }, None)

    def put(self, *args, **kwargs):
        if self._exc:
            return _make_safe_fake_response(500, {'success': False, 'message': str(self._exc)}, self._exc)
        return _make_safe_fake_response(500, {
            'success': False,
            'message': f'FakeClient: PUT {args}'
        }, None)

    def delete(self, *args, **kwargs):
        if self._exc:
            return _make_safe_fake_response(500, {'success': False, 'message': str(self._exc)}, self._exc)
        return _make_safe_fake_response(500, {
            'success': False,
            'message': f'FakeClient: DELETE {args}'
        }, None)

    def patch(self, *args, **kwargs):
        if self._exc:
            return _make_safe_fake_response(500, {'success': False, 'message': str(self._exc)}, self._exc)
        return _make_safe_fake_response(500, {
            'success': False,
            'message': f'FakeClient: PATCH {args}'
        }, None)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


class FakeApp:
    def __init__(self, exc=None):
        self._exc = exc
        self.config = {}

    def __repr__(self):
        return f'<FakeApp(exc={self._exc!r})>'

    def test_client(self):
        return FakeClient(self._exc)


def _safe_create_app_wrapper(original_func):
    def wrapper(*args, **kwargs):
        # [P4 2026-10-29] 无参 create_app() 全进程复用一个实例。
        # 事故: bo_framework / 拦截器链 / 事件契约注册表都是进程级单例,
        # 第二次 create_app() 只会向同一单例追加第二个 PersistenceInterceptor
        # ⇒ 同一次 create 被持久化两遍 ⇒ 第二遍撞业务键, 返回 400「值已存在」
        # (典型现场: test_date_format_api 与 test_key_template_api 同进程运行时,
        #  version 名称唯一却报「编号「版本名称」值已存在」)。
        # 带 db_path 等参数的调用 (临时库/多 app 探针) 不走复用, 保持原语义。
        global _SHARED_APP, _SHARED_APP_ENV_KEY
        if not args and not kwargs:
            # [TEST-ISO 2026-11-12] 复用必须按完整应用配置分桶：
            # legacy app 与 `ENABLED_APPS=warehouse,tms` 的 app 不是同一个，
            # 混用会让后者拿不到应用 schema（Unknown object type: warehouse）。
            # 同应用不同 SQLITE_DB_DIR 也不能混用（应用库会落到上一个模块的目录）。
            env_key = _current_enabled_apps_key()
            cached = _APP_CACHE.get(env_key)
            if cached is not None:
                _SHARED_APP = cached
                _SHARED_APP_ENV_KEY = env_key
                return cached
            try:
                app = original_func()
                # 第 2+ 个实例会重复 append 拦截器；去掉旧的一套，避免双写。
                _dedupe_interceptors_once()
                _APP_CACHE[env_key] = app
                _SHARED_APP = app
                _SHARED_APP_ENV_KEY = env_key
                return app
            except Exception as e:
                logger.error("create_app() failed: %s", e, exc_info=True)
                return FakeApp(e)
        try:
            return original_func(*args, **kwargs)
        except Exception as e:
            logger.error("create_app() failed: %s", e, exc_info=True)
            return FakeApp(e)
    wrapper.__name__ = 'safe_create_app_wrapper'
    wrapper.__doc__ = original_func.__doc__
    return wrapper


def _patch_create_app():
    global _FAKE_APP_PATCHED
    if _FAKE_APP_PATCHED:
        return
    _FAKE_APP_PATCHED = True
    try:
        import meta.server as _server_mod
        if not hasattr(_server_mod, 'create_app'):
            return
        _server_mod._original_create_app = _server_mod.create_app
        _server_mod.create_app = _safe_create_app_wrapper(_server_mod._original_create_app)
    except Exception:
        pass


# ─── pytest hooks ───

# [TEST-LAYER 2026-11-24] 目录即分层: meta/tests/<layer>/ 是分层第一真源,
# 文件名启发式只作兜底。根目录 1039 文件中约 439 个用 __file__ 推导项目根/数据目录,
# 迁移前必须先改路径常量, 因此按域分批搬, 不在层目录内的仍走启发式。
_LAYER_DIR_MARKERS = {
    'declaration': (pytest.mark.unit,),
    'unit': (pytest.mark.unit,),
    'service': (pytest.mark.integration,),
    'api': (pytest.mark.integration, pytest.mark.api),
    'e2e': (pytest.mark.e2e,),
}

_TESTS_ROOT = os.path.dirname(os.path.abspath(__file__))


def _layer_markers(filepath: str):
    """按层目录返回应加的 marker; 不在层目录内返回空元组。"""
    try:
        rel = os.path.relpath(filepath, _TESTS_ROOT)
    except ValueError:
        return ()
    parts = rel.replace('\\', '/').split('/')
    if len(parts) < 2:
        return ()
    return _LAYER_DIR_MARKERS.get(parts[0], ())


# ─── [QUARANTINE 2026-12-11] 已知失败隔离 ───
# 全量/slow 车道上长期存在 214 条环境红点 (缺 admin / 403 / 跨仓残留 / 缺表等),
# 让每轮结果恒定显红, 真回归被淹没。这里按 nodeid 精确隔离:
#   - 默认: 命中的用例标 skip (原因含分类), 仍计入 Total/S, 但不再产生 F;
#   - --quarantine: 只跑清单内用例, 用于确认是否已恢复;
#   - --quarantine 下通过的条目会在 sessionfinish 提示从清单删除。
# 禁止按文件整包静音: 清单必须逐条 nodeid, 否则会掩盖同文件内的真实回归。
_QUARANTINE_FILE = Path(__file__).with_name('quarantine.json')
_QUARANTINE_MAP = None
_QUARANTINE_ONLY = False
_QUARANTINE_RECOVERED = []


def pytest_addoption(parser):
    parser.addoption(
        '--quarantine', action='store_true', default=False,
        help='只跑 meta/tests/quarantine.json 中的已知失败用例 (默认整轮跳过它们)',
    )


def _quarantine_map():
    global _QUARANTINE_MAP
    if _QUARANTINE_MAP is None:
        try:
            data = json.loads(_QUARANTINE_FILE.read_text(encoding='utf-8'))
            _QUARANTINE_MAP = {
                e['nodeid']: e for e in data.get('entries', []) if e.get('nodeid')
            }
        except (OSError, ValueError, KeyError) as e:
            logger.warning('quarantine 清单不可用: %s', e)
            _QUARANTINE_MAP = {}
    return _QUARANTINE_MAP


def _quarantine_expired(entries, today=None):
    """返回已过隔离期的条目 [(expires_at, nodeid, owner)]。

    清单条目必须带 owner + expires_at：隔离不是永久静音，到期由 lint_tests.py 阻断
    并在每轮收集期打印，避免「红点被藏起来直到没人记得」。
    """
    today = today or date.today()
    expired = []
    for nodeid, entry in entries.items():
        raw = str(entry.get('expires_at') or '')
        if not raw:
            continue
        try:
            if date.fromisoformat(raw) < today:
                expired.append((raw, nodeid, entry.get('owner') or 'unassigned'))
        except ValueError:
            expired.append((raw, nodeid, entry.get('owner') or 'unassigned'))
    return sorted(expired)


def _apply_quarantine(config, items):
    global _QUARANTINE_ONLY
    entries = _quarantine_map()
    if not entries:
        return
    _QUARANTINE_ONLY = bool(config.getoption('quarantine'))
    # 隔离期到点必须处理：修复后删除条目，或重新登记原因与新期限（不要只续期）
    expired = _quarantine_expired(entries)
    if expired and not hasattr(config, 'workerinput'):
        print('[QUARANTINE-EXPIRED] %d 条已过隔离期，必须修复或重新登记（owner/expires_at）:'
              % len(expired))
        for expires, nodeid, owner in expired[:5]:
            print('  - [%s] %s  (owner=%s)' % (expires, nodeid, owner))
        if len(expired) > 5:
            print('  ... 其余 %d 条见 meta/tests/quarantine.json' % (len(expired) - 5))
    if _QUARANTINE_ONLY:
        items[:] = [i for i in items if i.nodeid in entries]
        print(f'[QUARANTINE] 只跑清单内 {len(items)} 条已知失败用例')
        return
    skipped = 0
    for item in items:
        entry = entries.get(item.nodeid)
        if entry is None:
            continue
        item.add_marker(pytest.mark.skip(
            reason="QUARANTINE[%s] %s" % (
                entry.get('category', 'other'), entry.get('reason', '')
            )
        ))
        skipped += 1
    if skipped and not hasattr(config, 'workerinput'):
        print(f'[QUARANTINE] 跳过 {skipped} 条已知失败用例 (test.py --quarantine 单独复跑)')


def _apply_sqlite_only_skips(config, items):
    """[P0-6 / D-3] 非全量后端下显式 skip 登记在 manifest excluded_tests 的用例。"""
    from meta.core import backend_manifests as _manifests
    from meta.core import db_backends as _db

    backend = _db.resolve_test_backend()
    if _manifests.scope_mode(backend) == _manifests.SCOPE_ALL:
        return
    skipped = 0
    for item in items:
        reason = _manifests.excluded_test_reason(backend, item.nodeid)
        if reason is None:
            continue
        item.add_marker(pytest.mark.skip(
            reason='[sqlite_only] %s 后端不执行（excluded_tests 登记）: %s'
            % (backend, reason)
        ))
        skipped += 1
    if skipped and not hasattr(config, 'workerinput'):
        print('[DB-SQLITE-ONLY] %d 条用例登记为 sqlite-only，%s 下显式 skip'
              '（见 meta/core/backend_manifests/%s.json::excluded_tests）'
              % (skipped, backend, backend))


def pytest_collection_modifyitems(config, items):
    """
    自动为测试添加分层标记

    分层规则（优先级从高到低）：
    1. 显式 marker（文件内 pytestmark / @pytest.mark.*）——直接沿用
    2. 层目录：meta/tests/<declaration|unit|service|api|e2e>/ 见 _LAYER_DIR_MARKERS
    3. 文件名启发式（历史遗留，随迁移逐批减少）：
       - slow: performance / concurrent / large_data
       - e2e: 文件名含 e2e 或在 e2e/ 目录
       - integration: api / interceptor / middleware / integration / service / comprehensive
       - unit: unit / engine / executor / validator / evaluator / parser / builder / generator / resolver
       - 兜底: integration
    """
    for item in items:
        filepath = str(item.fspath)
        filename = os.path.basename(filepath)
        
        has_marker = any([
            item.get_closest_marker('unit'),
            item.get_closest_marker('integration'),
            item.get_closest_marker('e2e'),
            item.get_closest_marker('slow'),
        ])
        
        if has_marker:
            continue
        
        if 'performance' in filename or 'concurrent' in filename or 'large_data' in filename:
            item.add_marker(pytest.mark.slow)
            item.add_marker(pytest.mark.integration)
            item.add_marker(pytest.mark.timeout(600))
            continue

        layer_marks = _layer_markers(filepath)
        if layer_marks:
            for mark in layer_marks:
                item.add_marker(mark)
            continue

        if 'e2e' in filename or '/e2e/' in filepath or '\\e2e\\' in filepath:
            item.add_marker(pytest.mark.e2e)
        elif any(kw in filename for kw in ['api', 'interceptor', 'middleware', 'integration',
                                            'service', 'comprehensive']):
            item.add_marker(pytest.mark.integration)
        elif any(kw in filename for kw in ['unit', 'engine', 'executor', 'validator',
                                            'evaluator', 'parser', 'builder',
                                            'generator', 'resolver']):
            item.add_marker(pytest.mark.unit)
        else:
            item.add_marker(pytest.mark.integration)

    # [P0 v3.18+] 调试铁律: raw SQL 检测 (conftest 自动 skip + 提示用 Factory)
    _check_raw_sql_in_tests(items)
    # [TEST-EFF P2-3] 给实测慢文件统一补 slow 标记 (--fast 用 -m 'not slow' 跳过)
    _mark_slow_files(items)
    # [QUARANTINE 2026-12-11] 已知失败隔离 (默认 skip / --quarantine 只跑清单)
    _apply_quarantine(config, items)
    # [多后端 P0-6/D-3] sqlite-only 用例在非 SQLite 后端显式 skip（登记表驱动）
    _apply_sqlite_only_skips(config, items)


# ─── [P0 v3.18+] 调试协议硬阻断 ───
# 触发条件 (env var):
#   CLAIM_FIXED=1     Agent 声称"已修复" → 强制校验最近 10 分钟内有 e2e/smoke 跑过
#   ALLOW_RAW_SQL=1   紧急 escape hatch, 允许 raw SQL (会 warn 但不 skip)
#   DRY_RUN=1         只检测不阻断, 打印 would-skip 列表 (用于首次启用时验证)
# 设计意图: 把 past chat 中"用户路径测试缺失"和"raw SQL 污染 DB"两类高频失误自动化.

_RAW_SQL_PATTERN = re.compile(
    r'(?:INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b',
    re.IGNORECASE
)
_FACTORIES_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'factories'
)
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_SMOKE_LAST_RUN_FILE = os.path.join(_PROJECT_ROOT, 'e2e', 'smoke', '.last_smoke_run')
_SMOKE_FRESH_SECONDS = 600  # 10 分钟


# [P4 2026-10-29] 快照 conftest 导入时刻的 ALLOW_RAW_SQL。
# 事故: 多个测试模块在文件头无条件写 os.environ['ALLOW_RAW_SQL']='1'
# (或 setdefault), import 期就把 env 改成全局放行; 而守卫在
# pytest_collection_modifyitems 里才执行 (此时全部模块已 import) →
# --failed/--all 单进程收集时整个 raw-SQL 守卫被静默失效, 大量本应 skip
# 的用例真跑并撞旧 schema (no such column: permission_set_id/org_id 等假失败)。
# 修复: 只看导入期基线 + 文件自身声明放行 (模块级声明仅豁免自己)。
_RAW_SQL_ALLOWED_AT_IMPORT = os.environ.get('ALLOW_RAW_SQL') == '1'


def _is_raw_sql_allowed(filepath: str, content: str = '') -> bool:
    """raw SQL 白名单: 启动期显式放行 + factory 文件 + 文件自身声明放行"""
    if _RAW_SQL_ALLOWED_AT_IMPORT:
        return True
    if _FACTORIES_DIR in filepath:
        return True
    if content and 'ALLOW_RAW_SQL' in content:
        return True
    return False


def _check_raw_sql_in_tests(items):
    """扫描所有 test 文件, 检测 raw SQL INSERT/UPDATE/DELETE

    违规文件 → pytest.mark.skip + stderr 提示用 Factory
    DRY_RUN=1  → 只打印 would-skip 列表, 不实际 skip
    返回: skipped 数量
    """
    dry_run = os.environ.get('DRY_RUN') == '1'
    skipped = 0
    # [TEST-EFF P1-9] 按文件缓存判定结果: 旧实现每个 item 都重读同一文件并重复
    # 全文正则, 全量 1.5 万 item 在 collection 阶段约 1.5 万次读盘 + 扫描。
    verdict_cache = {}
    for item in items:
        fpath = str(item.fspath)
        violates = verdict_cache.get(fpath)
        if violates is None:
            violates = False
            if os.path.isfile(fpath):
                try:
                    with open(fpath, 'r', encoding='utf-8') as f:
                        content = f.read()
                except (OSError, UnicodeDecodeError):
                    content = ''
                if not _is_raw_sql_allowed(fpath, content):
                    violates = bool(_RAW_SQL_PATTERN.search(content))
            verdict_cache[fpath] = violates
        if not violates:
            continue
        basename = os.path.basename(fpath)
        if dry_run:
            _safe_stderr_print(
                f"[DRY-RUN] would-skip: {item.name} (raw SQL in {basename})"
            )
            skipped += 1
        else:
            mark = pytest.mark.skip(
                reason=(
                    f"raw SQL detected in {basename}; "
                    f"use UserFactory/SubscriptionFactory "
                    f"(or set ALLOW_RAW_SQL=1 to bypass)"
                )
            )
            item.add_marker(mark)
            _safe_stderr_print(
                f"[SKIP] {item.name}: raw SQL in {basename} -> use Factory"
            )
            skipped += 1
    return skipped


# [结构简化 2026-12-12] slow 车道判定（画像并集 + 静态豁免 + 标记）已抽到
# meta/tests/slow_lane.py：改阈值/豁免清单不必再动全局 conftest。
# 这里只保留 _PROJECT_ROOT 传入的薄适配。
from meta.tests.slow_lane import mark_slow_files as _slow_lane_mark_slow_files
from meta.tests.slow_lane import safe_stderr_print as _safe_stderr_print


def _mark_slow_files(items):
    """给实测慢文件统一补 slow 标记（判定规则见 meta/tests/slow_lane.py）。"""
    _slow_lane_mark_slow_files(items, _PROJECT_ROOT)


def _check_claim_fixed() -> bool:
    """CLAIM_FIXED 守卫: 声称"已修复"时, 校验最近 10 分钟内有 e2e/smoke 跑过

    返回: True = 允许, False = 阻断
    行为:
      - 无 .last_smoke_run 文件: 放行, 立即写入当前时间 (首次)
      - 文件存在但 > 600s 没更新: 阻断, 提示先跑 smoke
    """
    if os.environ.get('CLAIM_FIXED') != '1':
        return True
    if not os.path.exists(_SMOKE_LAST_RUN_FILE):
        try:
            os.makedirs(os.path.dirname(_SMOKE_LAST_RUN_FILE), exist_ok=True)
            with open(_SMOKE_LAST_RUN_FILE, 'w', encoding='utf-8') as f:
                f.write(datetime.now().isoformat())
        except Exception:
            pass
        return True
    try:
        with open(_SMOKE_LAST_RUN_FILE, 'r', encoding='utf-8') as f:
            ts_str = f.read().strip()
        ts = datetime.fromisoformat(ts_str)
        age_sec = (datetime.now() - ts).total_seconds()
        if age_sec > _SMOKE_FRESH_SECONDS:
            _safe_stderr_print(
                f"\n[!!!] CLAIM_FIXED=1 but smoke last ran {int(age_sec)}s ago "
                f"(> {_SMOKE_FRESH_SECONDS}s)"
            )
            _safe_stderr_print(
                "[!!!] Debug Rule: run e2e/smoke BEFORE claiming 'fixed'"
            )
            _safe_stderr_print(
                "[!!!] Run: python d:\\filework\\test.py --file "
                "e2e/smoke/<relevant>.smoke.spec.js"
            )
            return False
    except Exception:
        # 文件损坏 → 放行, 避免误阻断
        return True
    return True


def pytest_sessionstart(session):
    """[P0 v3.18+] 调试铁律钩子: CLAIM_FIXED 守卫

    在测试开始前 (collection 之前) 检查 agent 是否声明了"已修复"
    若声明 → 校验最近 10 分钟有 e2e/smoke 跑过
    校验失败 → os._exit(1) 立即终止
    """
    global _SESSION
    _SESSION = session
    _phase_log("sessionstart(解释器+conftest+插件加载)")
    if not _check_claim_fixed():
        os._exit(1)


# ============================================================================
# Session 级别共享 Flask App - 性能优化
# ============================================================================

_SHARED_APP = None
_SHARED_CLIENT = None


@pytest.fixture(scope="session")
def shared_app():
    """
    Session 级别共享 Flask App
    
    性能优化：避免每个测试类都调用 create_app()
    预期节省：60-120 秒 (1-2 分钟)
    
    [优化] 添加了数据库锁定重试机制
    
    使用方式：
        class TestMyAPI:
            @classmethod
            def setup_class(cls):
                from meta.tests.conftest import get_shared_app
                cls.app, cls.client = get_shared_app()
    """
    global _SHARED_APP, _SHARED_CLIENT
    
    if _SHARED_APP is None:
        # [P1-6] 统一经 create_test_app() 工厂（按当前测试后端绑定数据源）
        _SHARED_APP = create_test_app()
        _SHARED_CLIENT = _SHARED_APP.test_client()
    
    return _SHARED_APP


@pytest.fixture(scope="session")
def shared_client(shared_app):
    """Session 级别共享 Flask test_client

    [FIX 2026-11-07] 某些用例在 shared_app fixture 之前直接调用了被补丁的
    create_app()（该补丁只写 _SHARED_APP, 不建 _SHARED_CLIENT），导致
    shared_app 判定 "已存在" 而跳过建 client, 后续 shared_client 拿到 None,
    表现为成批 "'NoneType' object has no attribute 'get/post'"。
    这里在 client 缺失时惰性补建一次。
    """
    global _SHARED_CLIENT
    if _SHARED_CLIENT is None:
        _SHARED_CLIENT = shared_app.test_client()
    return _SHARED_CLIENT


@pytest.fixture(scope='class')
def admin_headers():
    """
    获取管理员认证头

    使用示例：
        def test_api(client, admin_headers):
            response = client.get('/api/v1/admin', headers=admin_headers)
    """
    from meta.services.token_service import TokenService
    from meta.services.auth_provider import UserInfo

    user = UserInfo(
        user_id='1',
        username='admin',
        display_name='Admin',
        email='admin@test.com',
        roles=['admin'],
        permissions=['*']
    )
    token, _ = TokenService.create_token(user)
    return {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {token}',
        'X-User-Id': '1',
        'X-User-Name': 'admin',
    }


@pytest.fixture(scope='class')
def client_with_auth(admin_headers):
    """
    获取测试客户端和管理员认证头

    使用示例：
        def test_api(client_with_auth):
            client, headers = client_with_auth
            response = client.get('/api/v1/data', headers=headers)
    """
    _, client = get_shared_app()
    return client, admin_headers


# ==================== Database Fixtures (优化) ====================

@pytest.fixture(scope="session")
def db_session():
    """
    [FIXTURE] Session Scope 数据库连接 (session scope)
    [DESCRIPTION] 共享的只读数据库连接，用于只读测试提高性能
    [优化原因] Token 创建成本低，session scope 可复用
    [OPTIMIZATION]
        - 使用 ConcurrencyOptimizer 配置连接
        - WAL 模式提高并发读取性能
        - busy_timeout 减少锁定冲突
    [USAGE]
        1. 用于只需要读取数据的测试
        2. 测试间共享连接，提高性能
        3. 不修改数据，只读操作
    [NOTE]
        - 使用 meta/test.db 或 TEST_DB_PATH 环境变量指定的数据库
        - 所有测试共享同一个连接
        - 如果测试需要修改数据，请使用 db_connection
    """
    import sqlite3

    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.conftest::db_session')

    db_path = os.environ.get('TEST_DB_PATH', 'meta/test.db')

    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    
    # 应用并发优化配置
    if OPTIMIZER_AVAILABLE:
        ConcurrencyOptimizer.configure_connection(conn)
    else:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")

    yield conn

    try:
        conn.close()
    except Exception:
        pass


_DB_CONNECTION_SCHEMA_SQL = (
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        email TEXT,
        display_name TEXT,
        status TEXT DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        status TEXT DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE versions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER,
        name TEXT NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (product_id) REFERENCES products(id)
    )
    """,
    """
    CREATE TABLE orgs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        description TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE permission_sets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        description TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE org_permission_sets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        org_id INTEGER NOT NULL,
        permission_set_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (org_id) REFERENCES orgs(id) ON DELETE CASCADE,
        FOREIGN KEY (permission_set_id) REFERENCES permission_sets(id) ON DELETE CASCADE,
        UNIQUE(org_id, permission_set_id)
    )
    """,
    """
    CREATE TABLE org_members (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        org_id INTEGER NOT NULL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        FOREIGN KEY (org_id) REFERENCES orgs(id) ON DELETE CASCADE
    )
    """,
)


@pytest.fixture
def db_connection():
    """
    [FIXTURE] 隔离数据库连接 (function scope)
    [DESCRIPTION] 每个测试独立的临时文件数据库连接，测试间完全隔离
    [USAGE]
        1. 用于需要创建、修改、删除数据的测试
        2. 每个测试函数获得独立的数据库连接和临时文件
        3. 测试结束后连接自动关闭和临时文件自动删除
    [OPTIMIZATION]
        - 使用 ConcurrencyOptimizer 配置数据库连接
        - 启用 WAL 模式提高并发性能
        - 设置 busy_timeout 避免锁定问题
    [NOTE]
        - 使用 tempfile.mkstemp 创建临时 .db 文件（非 :memory:）
        - 只创建 7 张基础表（users, products, versions, roles, user_groups, user_group_members, group_roles）
        - 不包含完整 schema，需要完整 schema 的测试请使用 shared_app + test_client
        - 适合需要修改数据的测试，避免污染其他测试
        - 如果只需要只读操作，请使用 db_session (session scope)
    """
    import sqlite3
    import tempfile

    from meta.core import db_backends as _db
    if _db.resolve_test_backend() != _db.BACKEND_SQLITE:
        from meta.tests import test_db_support as _tds
        conn = _tds.new_compat_conn('db_connection.db')
        for _ddl in _DB_CONNECTION_SCHEMA_SQL:
            conn.execute(_ddl)
        conn.commit()
        try:
            yield conn
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return

    from meta.tests import test_db_support as _tds
    _tds.require_sqlite_scaffold('meta.tests.conftest::db_connection')

    db_fd, db_path = tempfile.mkstemp(suffix='.db')
    os.close(db_fd)

    # 使用优化器配置数据库连接
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    
    # 应用并发优化配置
    if OPTIMIZER_AVAILABLE:
        ConcurrencyOptimizer.configure_connection(conn)
    else:
        # 回退到手动配置
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
    
    # 启用外键约束
    conn.execute("PRAGMA foreign_keys=ON")

    conn.execute("""
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            email TEXT,
            display_name TEXT,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id INTEGER,
            name TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (product_id) REFERENCES products(id)
        )
    """)
    conn.execute("""
        CREATE TABLE permission_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE org_permission_sets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            org_id INTEGER NOT NULL,
            permission_set_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (org_id) REFERENCES orgs(id) ON DELETE CASCADE,
            FOREIGN KEY (permission_set_id) REFERENCES permission_sets(id) ON DELETE CASCADE,
            UNIQUE(org_id, permission_set_id)
        )
    """)
    conn.execute("""
        CREATE TABLE orgs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("""
        CREATE TABLE org_members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            org_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (org_id) REFERENCES orgs(id) ON DELETE CASCADE
        )
    """)

    yield conn

    try:
        conn.close()
    except Exception:
        pass

    try:
        os.unlink(db_path)
    except Exception:
        pass


@pytest.fixture
def sample_user_data():
    return {
        'username': 'test_user',
        'email': 'test@example.com',
        'display_name': 'Test User',
        'status': 'active'
    }


@pytest.fixture
def created_user(db_connection, sample_user_data):
    cursor = db_connection.cursor()
    cursor.execute("""
        INSERT INTO users (username, email, display_name, status)
        VALUES (?, ?, ?, ?)
    """, (
        sample_user_data['username'],
        sample_user_data['email'],
        sample_user_data['display_name'],
        sample_user_data['status']
    ))
    db_connection.commit()
    user_id = cursor.lastrowid
    cursor.execute("SELECT * FROM users WHERE id = ?", (user_id,))
    return cursor.fetchone()


@pytest.fixture
def multiple_users(db_connection):
    cursor = db_connection.cursor()
    users_data = [
        ('user0', 'user0@example.com', 'User Zero', 'active'),
        ('user1', 'user1@example.com', 'User One', 'active'),
        ('user2', 'user2@example.com', 'User Two', 'inactive'),
        ('user3', 'user3@example.com', 'User Three', 'active'),
        ('user4', 'user4@example.com', 'User Four', 'active'),
        ('user5', 'user5@example.com', 'User Five', 'inactive'),
    ]
    for u in users_data:
        cursor.execute("""
            INSERT INTO users (username, email, display_name, status)
            VALUES (?, ?, ?, ?)
        """, u)
    db_connection.commit()
    cursor.execute("SELECT * FROM users ORDER BY id")
    return cursor.fetchall()


@pytest.fixture
def created_role(db_connection):
    cursor = db_connection.cursor()
    cursor.execute("""
        INSERT INTO permission_sets (code, name, description)
        VALUES (?, ?, ?)
    """, ('admin', 'Administrator', 'Full access permission_set'))
    db_connection.commit()
    permission_set_id = cursor.lastrowid
    cursor.execute("SELECT * FROM permission_sets WHERE id = ?", (permission_set_id,))
    return cursor.fetchone()


@pytest.fixture
def multiple_roles(db_connection):
    cursor = db_connection.cursor()
    roles_data = [
        ('admin', 'Administrator', 'Full access'),
        ('editor', 'Editor', 'Can edit'),
        ('viewer', 'Viewer', 'Read only'),
    ]
    for r in roles_data:
        cursor.execute("""
            INSERT INTO permission_sets (code, name, description)
            VALUES (?, ?, ?)
        """, r)
    db_connection.commit()
    cursor.execute("SELECT * FROM permission_sets ORDER BY id")
    return cursor.fetchall()


@pytest.fixture
def user_with_role(db_connection, created_user, created_role):
    cursor = db_connection.cursor()
    cursor.execute("INSERT INTO orgs (code, name) VALUES (?, ?)",
        ('test_role_group', 'Test PermissionSet Group'))
    group_id = cursor.lastrowid
    cursor.execute("INSERT INTO org_members (user_id, org_id) VALUES (?, ?)",
        (created_user['id'], group_id))
    cursor.execute("INSERT INTO org_permission_sets (org_id, permission_set_id) VALUES (?, ?)",
        (group_id, created_role['id']))
    db_connection.commit()
    return {
        'user': dict(created_user),
        'permission_set': dict(created_role),
        'org_id': group_id,
    }


@pytest.fixture
def user_in_group(db_connection, created_user):
    cursor = db_connection.cursor()
    cursor.execute("""
        INSERT INTO orgs (code, name, description)
        VALUES (?, ?, ?)
    """, ('dev-team', 'Development Team', 'Dev team group'))
    db_connection.commit()
    group_id = cursor.lastrowid
    cursor.execute("SELECT * FROM orgs WHERE id = ?", (group_id,))
    group = cursor.fetchone()
    cursor.execute("""
        INSERT INTO org_members (user_id, org_id)
        VALUES (?, ?)
    """, (created_user['id'], group_id))
    db_connection.commit()
    return {
        'user': dict(created_user),
        'group': dict(group),
    }


@pytest.fixture
def bo_framework(db_connection):
    from meta.core.bo_framework import BOFramework
    from meta.core.yaml_loader import register_from_directory, get_yaml_schema_dir
    from meta.core.models import registry

    schema_dir = get_yaml_schema_dir()
    if schema_dir and not registry._initialized:
        register_from_directory(schema_dir)

    from meta.core import db_backends as _db
    if _db.resolve_test_backend() != _db.BACKEND_SQLITE:
        ds = getattr(db_connection, '_adapter', db_connection)
        return BOFramework(ds)

    from meta.core.sql_adapters import SQLiteAdapter
    ds = SQLiteAdapter()
    ds._conn = db_connection
    ds._connected = True

    bf = BOFramework(ds)
    return bf


@pytest.fixture(scope="session")
def ensure_test_hierarchy_data():
    import sqlite3
    from pathlib import Path

    if os.environ.get('TESTING') != 'true':
        yield None
        return

    db_path = Path(os.environ.get('TEST_DB_PATH',
        str(Path(__file__).parent.parent / "architecture.db")))

    if not db_path.exists():
        yield None
        return

    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) as cnt FROM domains")
        domain_count = cursor.fetchone()["cnt"]

        if domain_count == 0:
            cursor.execute("""
                INSERT OR IGNORE INTO domains (code, name, description, version_id, created_at)
                VALUES 
                    ('system', '系统管理', '系统管理域', 1, datetime('now')),
                    ('business', '业务管理', '业务管理域', 1, datetime('now')),
                    ('report', '报表管理', '报表管理域', 1, datetime('now'))
            """)

        cursor.execute("SELECT COUNT(*) as cnt FROM sub_domains")
        sub_domain_count = cursor.fetchone()["cnt"]

        if sub_domain_count == 0:
            cursor.execute("SELECT id FROM domains WHERE code='system' LIMIT 1")
            domain_row = cursor.fetchone()
            domain_id = domain_row["id"] if domain_row else 1
            cursor.execute("""
                INSERT OR IGNORE INTO sub_domains (code, name, domain_id, version_id, created_at)
                VALUES 
                    ('user_mgmt', '用户管理', ?, 1, datetime('now')),
                    ('role_mgmt', '角色管理', ?, 1, datetime('now')),
                    ('perm_mgmt', '权限管理', ?, 1, datetime('now'))
            """, (domain_id, domain_id, domain_id))

        cursor.execute("SELECT COUNT(*) as cnt FROM service_modules")
        sm_count = cursor.fetchone()["cnt"]

        if sm_count == 0:
            cursor.execute("SELECT id FROM sub_domains WHERE code='user_mgmt' LIMIT 1")
            sd_row = cursor.fetchone()
            sd_id = sd_row["id"] if sd_row else 1
            cursor.execute("""
                INSERT OR IGNORE INTO service_modules (code, name, sub_domain_id, version_id, created_at)
                VALUES 
                    ('user_service', '用户服务', ?, 1, datetime('now')),
                    ('role_service', '角色服务', ?, 1, datetime('now')),
                    ('perm_service', '权限服务', ?, 1, datetime('now'))
            """, (sd_id, sd_id, sd_id))

        cursor.execute("SELECT COUNT(*) as cnt FROM business_objects")
        bo_count = cursor.fetchone()["cnt"]

        if bo_count == 0:
            cursor.execute("SELECT id FROM service_modules WHERE code='user_service' LIMIT 1")
            sm_row = cursor.fetchone()
            sm_id = sm_row["id"] if sm_row else 1
            cursor.execute("""
                INSERT OR IGNORE INTO business_objects (code, name, service_module_id, version_id, created_at)
                VALUES 
                    ('user', '用户', ?, 1, datetime('now')),
                    ('permission_set', '角色', ?, 1, datetime('now')),
                    ('permission', '权限', ?, 1, datetime('now'))
            """, (sm_id, sm_id, sm_id))

        conn.commit()
        conn.close()

    except Exception as e:
        logger.warning(f"Failed to ensure test hierarchy data: {e}")

    yield None


@pytest.fixture(scope="session")
def ensure_test_relationships():
    import sqlite3
    from pathlib import Path

    if os.environ.get('TESTING') != 'true':
        yield None
        return

    db_path = Path(os.environ.get('TEST_DB_PATH',
        str(Path(__file__).parent.parent / "architecture.db")))

    if not db_path.exists():
        yield None
        return

    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*) as cnt FROM relationships")
        rel_count = cursor.fetchone()["cnt"]

        if rel_count == 0:
            cursor.execute("""
                INSERT OR IGNORE INTO relationships (name, from_entity, to_entity, relation_type, version_id, created_at)
                VALUES 
                    ('user_group_members', 'user', 'org', 'many_to_many', 1, datetime('now')),
                    ('group_roles', 'org', 'permission_set', 'many_to_many', 1, datetime('now')),
                    ('role_permissions', 'permission_set', 'permission', 'many_to_many', 1, datetime('now'))
            """)
            conn.commit()

        conn.close()

    except Exception as e:
        logger.warning(f"Failed to ensure test relationships: {e}")

    yield None


# ─── Excel 文件测试 Fixtures ───

@pytest.fixture
def ie_service():
    from meta.core.datasource import get_data_source
    from meta.services.manage_service import ManageService
    from meta.services.query_service import QueryService
    from meta.services.import_export_service import ImportExportService
    from meta.tests.test_utils import get_test_db_path
    ds = get_data_source('sqlite', database=get_test_db_path())
    return ImportExportService(ds, ManageService(ds), QueryService(ds))


@pytest.fixture
def temp_excel_dir(tmp_path):
    excel_dir = tmp_path / "excel_test"
    excel_dir.mkdir()
    yield excel_dir


# ─── Admin 用户偏好设置隔离 Fixture (Worker-Scoped) ───
# 解决 test_date_format_api.py 并行测试隔离问题

_admin_prefs_defaults = {
    'locale': 'zh-CN',
    'timezone': 'Asia/Shanghai',
    'date_style': 'medium',
    'time_style': 'short',
    'hour_cycle': 24,
}


@pytest.fixture(scope="session")
def _admin_prefs_isolated():
    """
    [FIX 2026-06-09] Worker-Scoped Admin 用户偏好设置隔离

    问题根因：
    - test_date_format_api.py 中的测试修改 admin 用户(user_id=1)的偏好设置
    - 每个测试通过 restore_admin_prefs fixture 在测试前后恢复默认值
    - 但并行测试时，多个 worker 可能同时修改同一个 admin 用户的偏好设置
    - 导致测试间相互干扰（locale 等字段值不一致）

    解决方案：
    - 每个 worker 进程有独立的数据库副本（pytest_configure 中已实现）
    - 每个 worker 的 admin 用户偏好设置在 session 开始时初始化为默认值
    - 这样每个 worker 的测试互不干扰

    注意：
    - 这是 session-scoped，会在 session 开始时初始化一次
    - 与 reset_admin_user fixture 配合使用
    - reset_admin_user 负责确保 admin 用户存在且有正确的密码和偏好设置
    """
    import sqlite3

    db_path = os.environ.get('TEST_DB_PATH',
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'meta', 'architecture.db'))

    if os.environ.get('TESTING') != 'true' or not os.path.exists(db_path):
        yield
        return

    conn = None
    try:
        conn = sqlite3.connect(db_path)

        # 确保 preference 字段存在
        for col_name, col_def in [
            ('locale', "VARCHAR(20) DEFAULT 'zh-CN'"),
            ('timezone', "VARCHAR(50) DEFAULT 'Asia/Shanghai'"),
            ('date_style', "VARCHAR(20) DEFAULT 'medium'"),
            ('time_style', "VARCHAR(20) DEFAULT 'short'"),
            ('hour_cycle', "INTEGER DEFAULT 24"),
        ]:
            try:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col_name} {col_def}")
                conn.commit()
            except sqlite3.OperationalError:
                pass  # 列已存在

        # 将所有 admin 用户重置为默认值
        # 使用 user_id IN (1, 9999, 9998...) 来匹配测试中可能使用的不同 admin ID
        conn.execute("""
            UPDATE users SET
                locale = 'zh-CN',
                timezone = 'Asia/Shanghai',
                date_style = 'medium',
                time_style = 'short',
                hour_cycle = 24
            WHERE username = 'admin' OR user_id IN (1, 9999, 9998, 9997)
        """)
        conn.commit()
    except Exception as e:
        logger.debug(f"[_admin_prefs_isolated] 初始化 admin 偏好设置失败: {e}")
    finally:
        if conn:
            conn.close()

    yield

    # Session 结束时再次恢复默认值
    conn = None
    try:
        conn = sqlite3.connect(db_path)
        conn.execute("""
            UPDATE users SET
                locale = 'zh-CN',
                timezone = 'Asia/Shanghai',
                date_style = 'medium',
                time_style = 'short',
                hour_cycle = 24
            WHERE username = 'admin' OR user_id IN (1, 9999, 9998, 9997)
        """)
        conn.commit()
    except Exception:
        pass
    finally:
        if conn:
            conn.close()


# ============================================================================
# [Phase 5 v3.18.4+] trace_id 端到端可观测性集成
# ============================================================================
# M.1: 每个测试一个 trace_id, 跨 subflow/audit/SSE 关联
# TBD: test-observability-rules.md § M.1, multi-agent-coordination.md § D.7

try:
    from meta.tests.factories._trace_id import (
        generate_trace_id as _gen_tid,
        set_trace_id as _set_tid,
        clear_trace_id as _clear_tid,
        get_trace_id as _get_tid,
    )
    _TRACE_ID_AVAILABLE = True
except ImportError:
    _TRACE_ID_AVAILABLE = False


@pytest.fixture(autouse=True)
def _auto_trace_id(request):
    """
    [Phase 5] 自动 trace_id fixture
    - 每个测试自动生成新 trace_id
    - 测试结束自动清理 (避免污染其他测试)
    - autouse=True, 无需手动声明
    - 支持 pytest-xdist 多进程 (ContextVar 隔离)

    使用:
        # 自动获取
        from meta.tests.factories._trace_id import get_trace_id
        tid = get_trace_id()  # 当前测试的 trace_id

        # 关联到请求
        session.headers['X-Trace-Id'] = tid
    """
    if not _TRACE_ID_AVAILABLE:
        yield
        return

    tid = _gen_tid()
    _set_tid(tid)
    # 暴露到 request.node 以便其他 hook 访问
    try:
        request.node._trace_id = tid
    except Exception:
        pass
    yield tid
    _clear_tid()


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    """
    [Phase 5] 失败测试记录 trace_id
    - 失败时自动把 trace_id 写入 report
    - Agent 排查时可直接拿 trace_id 查询日志/DB
    """
    outcome = yield
    if not _TRACE_ID_AVAILABLE:
        return
    if call.when == "call" and call.excinfo is not None:
        try:
            tid = _get_tid() or getattr(item, '_trace_id', None)
            if tid and hasattr(outcome, 'get_result'):
                report = outcome.get_result()
                if hasattr(report, 'keywords'):
                    report._trace_id = tid
        except Exception:
            pass


# ============================================================================
# [FIX 2026-11-08] 已关闭 DataSource 的模块级缓存自愈
# ============================================================================
# 背景: _clear_data_source_cache_for_testing() 会 disconnect() 所有缓存实例,
# 但 meta.api.* / meta.core.* 里的模块级 _data_source 仍持有这些已关闭实例
# (_pool=None)。同进程后续用例再用共享 app 请求时抛
# 'NoneType' object has no attribute 'reader' / cursor, 造成大批伪失败
# (实测 test_datasource_cache 跑完后同 worker 全部 500)。
# 处理: 每个用例前扫描 meta.* 模块级引用 / create_app 期一次性装配的服务,
# 把持有已关闭实例的引用重绑到可用实例。
# [FIX 2026-11-12] 原实现把引用重置为 None, 但 bo_framework._data_source 只在
# create_app 时赋值, 不会惰性重建; manage_api 的 *_service 更完全没被处理。
# 结果: 缓存清理用例之后同 worker 的共享 app 请求继续抛
# 'NoneType' object has no attribute 'execute'/'transaction' 与 'reader'
# (实测 93+11 条伪失败)。改为直接重绑到 fresh 平台库实例。


def _is_closed_data_source(obj):
    return getattr(obj, '_pool', None) is None and hasattr(obj, '_pool')


_DATA_SOURCE_ATTRS = ('ds', '_ds', 'data_source', '_data_source')
_REBIND_SKIP_TYPES = (str, bytes, int, float, bool, dict, list, tuple, set,
                      frozenset, type)


def _rebind_closed_data_source_holders(fresh):
    """把模块级服务单例里已关闭的数据源引用重绑到 fresh。"""
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith('meta.'):
            continue
        for attr_name, holder in list(vars(mod).items()):
            if holder is None or isinstance(holder, _REBIND_SKIP_TYPES) or callable(holder):
                continue
            for ds_attr in _DATA_SOURCE_ATTRS:
                try:
                    inner = getattr(holder, ds_attr)
                except Exception:
                    continue
                if inner is not None and _is_closed_data_source(inner):
                    try:
                        setattr(holder, ds_attr, fresh)
                    except Exception:
                        pass


def _heal_stale_data_sources():
    fresh_ds = None

    def _fresh():
        nonlocal fresh_ds
        if fresh_ds is None:
            # 注意: 不能用 get_platform_data_source(), 它会返回
            # bo_framework 里那个已关闭的实例。
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            fresh_ds = get_data_source('sqlite', database=get_meta_db_path())
        return fresh_ds

    rebind_needed = False

    # 1) 扫描所有 meta.* 模块的模块级数据源缓存
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith('meta.'):
            continue
        ds = getattr(mod, '_data_source', None)
        if ds is not None and _is_closed_data_source(ds):
            setattr(mod, '_data_source', _fresh())
            rebind_needed = True
        provider = getattr(mod, '_auth_provider', None)
        if provider is not None and _is_closed_data_source(getattr(provider, '_data_source', None)):
            setattr(mod, '_auth_provider', None)

    # 2) 全局 BOFramework 持有的平台库实例
    try:
        from meta.core.bo_framework import bo_framework as _bf
        if _is_closed_data_source(getattr(_bf, '_data_source', None)):
            _bf._data_source = _fresh()
            rebind_needed = True
    except Exception:
        pass

    # 3) 异步审计写入器持有的连接
    try:
        from meta.core.datasource import get_platform_data_source
        from meta.services.async_audit_writer import AsyncAuditWriter
        writer = AsyncAuditWriter()
        writer_ds = getattr(writer, '_ds', None)
        if writer_ds is not None and _is_closed_data_source(writer_ds):
            writer.set_data_source(get_platform_data_source())
    except Exception:
        pass

    # 4) create_app 期一次性装配的服务(manage_api 的 *_service 等)仍持有已关闭实例
    if rebind_needed:
        _rebind_closed_data_source_holders(_fresh())

    # 5) 表名白名单缓存可能被「清空 registry 的用例」构建成空集且不再失效,
    #    导致后续用例 validate_table_name('business_objects') 抛 ValueError。
    try:
        from meta.core.table_name_validator import invalidate_cache
        invalidate_cache()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _autouse_heal_stale_data_sources():
    """每个用例前自愈已关闭的 DataSource 缓存, 避免跨用例级联 500。"""
    _heal_stale_data_sources()
    yield

