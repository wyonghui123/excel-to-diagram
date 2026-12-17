# -*- coding: utf-8 -*-
"""租户测试数据源支持：SQLite 临时库 / PostgreSQL 每用例隔离 schema。

多后端契约真源：``meta/core/db_backends.py``（本模块不重复声明 env 名/兼容对象/DSN 守卫）。

- 默认（TEST_DB_BACKEND 未设或 sqlite）：返回 SQLite 临时库数据源，行为与之前一致；
- PG（TEST_DB_BACKEND=pg + PG_TEST_DSN）：先经 ``validate_test_dsn`` 校验（库名须
  以 ``_test`` 结尾，逃生口由契约模块处理），再为每个用例创建独立 schema（前缀取
  profile.test_schema_prefix），适配器连接通过
  ``options='-c search_path=<schema> -c statement_timeout=<ms>'`` 隔离；
  application_name 带 worker/槽位标识；
- 用例结束由 conftest autouse fixture 调用 :func:`cleanup_all`：断连 → 断言
  ``pg_stat_activity`` 无残留连接 → DROP SCHEMA；
- 启动预检 :func:`preflight`：DSN/版本校验 + 清扫超过 TTL 的孤儿测试 schema；
- :func:`install_pg_runtime_guard`：PG profile 下禁止 SQLiteAdapter 并统计
  ``sqlite3.connect`` 调用（应为 0）。
"""

from __future__ import annotations

import atexit
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone

from meta.core import db_backends as _db

logger = logging.getLogger(__name__)

_TRACKED = []  # [(adapter, schema, app_name)]
_ADMIN = None
_ADMIN_KEY = None
_PG_DS_USED = False  # 当前用例是否通过 make_ds 拿到过 PG 数据源
_ACTIVE_PG_DS = None  # 当前用例最近创建的 PG 数据源（单库语义下的平台库同源）

_SCHEMA_CREATED_AT_RE = re.compile(r'created_at=([0-9T:\-+.]+)')


# ---------------------------------------------------------------------------
# 后端/环境解析（统一消费 db_backends）
# ---------------------------------------------------------------------------
def is_pg_backend() -> bool:
    """当前测试是否运行在 PG 后端（只读测试命名空间，不继承 DB_BACKEND）。"""
    try:
        return _db.resolve_test_backend() == _db.BACKEND_PG
    except _db.BackendConfigError:
        return False


def _profile():
    return _db.get_profile(_db.BACKEND_PG)


def _statements_timeout_ms() -> int:
    raw = os.environ.get(_db.ENV_TEST_PG_STATEMENT_TIMEOUT_MS)
    try:
        value = int(raw) if raw not in (None, '') else _db.DEFAULT_PG_STATEMENT_TIMEOUT_MS
    except (TypeError, ValueError):
        value = _db.DEFAULT_PG_STATEMENT_TIMEOUT_MS
    return max(0, value)


def _schema_ttl_hours() -> float:
    raw = os.environ.get(_db.ENV_TEST_PG_SCHEMA_TTL_HOURS)
    try:
        value = float(raw) if raw not in (None, '') else float(_db.DEFAULT_PG_SCHEMA_TTL_HOURS)
    except (TypeError, ValueError):
        value = float(_db.DEFAULT_PG_SCHEMA_TTL_HOURS)
    return max(0.0, value)


def _schema_prefix() -> str:
    """[P1-4] 当前槽位的测试 schema 前缀（slot0='t_'，slotN='t_slotN_'）。"""
    return _db.pg_slot_schema_prefix()


def _app_name_base() -> str:
    base = os.environ.get(_db.ENV_TEST_PG_APP_NAME) or _db.DEFAULT_PG_APP_NAME
    worker = os.environ.get('PYTEST_XDIST_WORKER') or ('pid%s' % os.getpid())
    slot = _db.resolve_slot_id()
    return ('%s-%s-slot%d' % (base, worker, slot))[:52]


def _dsn_parts() -> dict:
    """解析并守卫 PG 测试 DSN（库名必须 ``_test`` 结尾，契约模块负责逃生口）。"""
    dsn = os.environ.get(_db.ENV_TEST_PG_DSN)
    if not dsn:
        for alias in _db.ENV_TEST_PG_DSN_ALIASES:
            dsn = os.environ.get(alias)
            if dsn:
                break
    info = _db.validate_test_dsn(dsn)
    info['application_name'] = _app_name_base() + '-admin'
    return info


def _admin():
    """复用一个 autocommit 管理连接：建/删测试 schema、清扫孤儿、检查残留连接。"""
    global _ADMIN, _ADMIN_KEY
    parts = _dsn_parts()
    key = (parts['dsn'], parts['application_name'], _statements_timeout_ms())
    if _ADMIN is not None and (getattr(_ADMIN, 'closed', 0) or _ADMIN_KEY != key):
        try:
            _ADMIN.close()
        except Exception:  # noqa: BLE001 - 重建连接失败不阻断
            pass
        _ADMIN = None
    if _ADMIN is None:
        import psycopg2

        kwargs = {
            'host': parts['host'],
            'port': parts['port'],
            'user': parts['user'],
            'database': parts['database'],
            'application_name': parts['application_name'],
        }
        if parts['password']:
            kwargs['password'] = parts['password']
        timeout_ms = _statements_timeout_ms()
        if timeout_ms > 0:
            kwargs['options'] = '-c statement_timeout=%d' % timeout_ms
        conn = psycopg2.connect(**kwargs)
        conn.autocommit = True
        _ADMIN = conn
        _ADMIN_KEY = key
    return _ADMIN


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _created_at_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S+00:00')


# ---------------------------------------------------------------------------
# 预检：连通性/版本/孤儿 schema 清扫
# ---------------------------------------------------------------------------
def sweep_orphan_schemas() -> int:
    """清扫前缀匹配且创建时间超过 TTL 的孤儿测试 schema（返回清理数量）。

    仅清理带 ``meta_test_created_at`` 注释（本工具创建）的 schema；无注释的历史
    遗留不自动删除，避免误删其他并发会话正在使用的 schema。
    """
    profile = _profile()
    base_prefix = profile.test_schema_prefix or 't_'
    prefix = _schema_prefix()
    ttl_hours = _schema_ttl_hours()
    if ttl_hours <= 0:
        return 0
    # slot0 的 't_' 前缀会匹配到其他槽位的 't_slotN_'，清扫时显式排除
    other_slot_re = re.compile(r'^%s%s\d+_' % (re.escape(base_prefix), 'slot'))
    like = prefix.replace('_', r'\_') + '%'
    now = datetime.now(timezone.utc)
    dropped = 0
    cur = _admin().cursor()
    try:
        cur.execute(
            "SELECT n.nspname, obj_description(n.oid, 'pg_namespace') "
            "FROM pg_namespace n WHERE n.nspname LIKE %s ESCAPE '\\'",
            (like,),
        )
        rows = cur.fetchall()
        for name, comment in rows:
            if prefix == base_prefix and other_slot_re.match(name):
                continue
            m = _SCHEMA_CREATED_AT_RE.search(comment or '')
            if not m:
                continue
            try:
                created = datetime.fromisoformat(m.group(1).replace('Z', '+00:00'))
            except ValueError:
                continue
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if (now - created).total_seconds() < ttl_hours * 3600:
                continue
            try:
                cur.execute('DROP SCHEMA IF EXISTS %s CASCADE' % _quote_ident(name))
                dropped += 1
            except Exception as e:  # noqa: BLE001 - 单个孤儿清理失败不影响预检
                logger.warning('清扫孤儿测试 schema 失败 %s: %s', name, e)
    finally:
        cur.close()
    if dropped:
        logger.info('已清扫 %d 个过期 PG 测试 schema', dropped)
    return dropped


def preflight() -> None:
    """PG 后端启动预检：DSN 守卫、驱动可用、版本 ≥ min_version、清扫孤儿 schema。"""
    parts = _dsn_parts()
    profile = _profile()
    cur = _admin().cursor()
    try:
        cur.execute('SHOW server_version_num')
        row = cur.fetchone()
        version_num = int(row[0]) if row else 0
    finally:
        cur.close()
    min_version = profile.min_version or 0
    if version_num < min_version * 10000:
        raise RuntimeError(
            'PostgreSQL >= %s required, got server_version_num=%s'
            % (min_version, version_num)
        )
    if parts.get('non_test_acknowledged'):
        logger.warning(
            'PG_TEST_DSN_ALLOW_NON_TEST=1: 正在非 %s 库 %r 上运行 PG 测试（结果不可用于门禁）',
            profile.test_dsn_suffix, parts['database'],
        )
    sweep_orphan_schemas()


# ---------------------------------------------------------------------------
# 测试数据源工厂
# ---------------------------------------------------------------------------
def make_ds(tmp_path, filename: str):
    """按当前后端返回一个隔离的测试数据源。"""
    global _PG_DS_USED, _ACTIVE_PG_DS
    if not is_pg_backend():
        from meta.core.datasource import get_data_source

        return get_data_source(_db.BACKEND_SQLITE, database=str(tmp_path / filename))

    from meta.core.sql_adapters import PostgreSQLAdapter

    _PG_DS_USED = True

    prefix = _schema_prefix()
    schema = prefix + uuid.uuid4().hex[:12]
    cur = _admin().cursor()
    try:
        cur.execute('CREATE SCHEMA %s' % _quote_ident(schema))
        cur.execute(
            "COMMENT ON SCHEMA %s IS 'meta_test_created_at=%s'"
            % (_quote_ident(schema), _created_at_iso())
        )
    finally:
        cur.close()

    parts = _dsn_parts()
    app_name = '%s-%s' % (_app_name_base(), schema[-12:])
    adapter = PostgreSQLAdapter()
    timeout_ms = _statements_timeout_ms()
    options = '-c search_path=%s' % schema
    if timeout_ms > 0:
        options += ' -c statement_timeout=%d' % timeout_ms
    ok = adapter.connect(
        host=parts['host'],
        port=parts['port'],
        user=parts['user'],
        password=parts['password'],
        database=parts['database'],
        options=options,
        application_name=app_name,
    )
    if not ok:
        cur = _admin().cursor()
        try:
            cur.execute('DROP SCHEMA IF EXISTS %s CASCADE' % _quote_ident(schema))
        finally:
            cur.close()
        raise RuntimeError('PG 测试适配器连接失败')
    _TRACKED.append((adapter, schema, app_name))
    _ACTIVE_PG_DS = adapter
    if _db.test_compat_enabled():
        _install_pg_compat(adapter)
    return adapter


def _install_pg_compat(adapter) -> None:
    """安装测试 schema 兼容对象（清单真源 db_backends.TEST_COMPAT_OBJECTS）。"""
    for obj in _db.TEST_COMPAT_OBJECTS:
        try:
            adapter.execute(obj['statement'])
        except Exception as e:  # noqa: BLE001 - 兼容对象失败不阻断基础用例
            logger.warning('PG 测试兼容对象 %s 创建失败: %s', obj.get('name'), e)


def _wait_backends_gone(cur, app_name: str, timeout: float = 2.0) -> list:
    """轮询等待指定 application_name 的连接全部退出；返回残留 pid 列表。"""
    deadline = time.time() + timeout
    while True:
        cur.execute(
            'SELECT pid FROM pg_stat_activity WHERE application_name = %s '
            'AND pid <> pg_backend_pid()',
            (app_name,),
        )
        pids = [row[0] for row in cur.fetchall()]
        if not pids or time.time() >= deadline:
            return pids
        time.sleep(0.05)


def cleanup_all() -> None:
    """用例结束清理：断连 → 断言连接回收 → 删除隔离 schema。"""
    global _TRACKED, _ACTIVE_PG_DS
    items, _TRACKED = _TRACKED, []
    _ACTIVE_PG_DS = None
    if not items:
        return
    errors = []
    for adapter, _schema, _app_name in items:
        try:
            adapter.disconnect()
        except Exception as e:  # noqa: BLE001 - 记录后继续清理其余 schema
            errors.append('disconnect failed: %s' % e)
    # 列探针缓存按表名缓存，跨 schema 用例之间清空，避免命中上一用例残留
    try:
        import meta.core.sql_adapters as sa

        with sa._table_columns_lock:
            sa._table_columns_cache.clear()
    except Exception:  # noqa: BLE001
        pass
    try:
        from meta.core.tenant_sql_guard import reset_tenant_column_cache

        reset_tenant_column_cache()
    except Exception:  # noqa: BLE001
        pass
    try:
        cur = _admin().cursor()
        try:
            for _adapter, schema, app_name in items:
                leaked = _wait_backends_gone(cur, app_name)
                if leaked:
                    errors.append(
                        '连接未回收 (application_name=%s, pids=%s)' % (app_name, leaked)
                    )
                    try:
                        cur.execute(
                            'SELECT pg_terminate_backend(pid) FROM pg_stat_activity '
                            'WHERE application_name = %s AND pid <> pg_backend_pid()',
                            (app_name,),
                        )
                    except Exception:  # noqa: BLE001 - 终止失败由断言暴露
                        pass
                try:
                    cur.execute('DROP SCHEMA IF EXISTS %s CASCADE' % _quote_ident(schema))
                except Exception as e:  # noqa: BLE001
                    errors.append('DROP SCHEMA %s failed: %s' % (schema, e))
        finally:
            cur.close()
    except Exception as e:  # noqa: BLE001 - 清理连接失败转为断言错误
        errors.append('cleanup admin failed: %s' % e)
    if errors:
        raise AssertionError('PG 测试清理失败: ' + '; '.join(errors))


# ---------------------------------------------------------------------------
# PG profile 运行时防回落守卫（spec §3.12 #1）
# ---------------------------------------------------------------------------
_GUARD_INSTALLED = False
_GUARD_ACTIVE = False  # 仅在用例执行窗口内拒绝 SQLiteAdapter（收集期模块级单例不拦）
_SQLITE_CONNECT_CALLS = []
_ORIG_SQLITE_CONNECT = None
_ORIG_SQLITE_INIT = None


def set_runtime_guard_active(active: bool) -> None:
    """开启/关闭用例期 SQLiteAdapter 拒绝守卫。"""
    global _GUARD_ACTIVE
    _GUARD_ACTIVE = bool(active)


def _call_site(limit: int = 8) -> str:
    """返回调用点精简链（文件:行:函数，最近调用在前），用于守卫断言定位回退来源。"""
    import traceback

    frames = traceback.extract_stack(limit=limit + 2)[:-2]
    return ' <- '.join(
        '%s:%s:%s' % (os.path.basename(f.filename), f.lineno, f.name)
        for f in reversed(frames)
    )


def install_pg_runtime_guard() -> None:
    """PG 模式下：SQLiteAdapter 构造拒绝（用例期）；统计 sqlite3.connect 调用。"""
    global _GUARD_INSTALLED, _ORIG_SQLITE_CONNECT, _ORIG_SQLITE_INIT
    if _GUARD_INSTALLED:
        return
    import sqlite3

    import meta.core.datasource as datasource_mod
    import meta.core.sql_adapters as sql_adapters

    # PG 单库语义：平台库数据源与当前 PG 数据源同源（禁止回落到全局 SQLite 单例）
    orig_platform_ds = datasource_mod.get_platform_data_source

    def _pg_platform_data_source():
        if _GUARD_ACTIVE and _ACTIVE_PG_DS is not None:
            return _ACTIVE_PG_DS
        return orig_platform_ds()

    datasource_mod.get_platform_data_source = _pg_platform_data_source

    _ORIG_SQLITE_INIT = sql_adapters.SQLiteAdapter.__init__

    def _forbidden_sqlite_init(self, *args, **kwargs):
        # 收集期模块级单例（如 bo_framework）允许沿用默认 SQLite 构造；
        # 用例执行窗口内的 SQLiteAdapter 构造视为回退/误用。
        if _GUARD_ACTIVE:
            raise AssertionError(
                'PG profile 禁止 SQLiteAdapter（检测到 SQLite 回退/误用）: '
                + _call_site()
            )
        return _ORIG_SQLITE_INIT(self, *args, **kwargs)

    sql_adapters.SQLiteAdapter.__init__ = _forbidden_sqlite_init

    _ORIG_SQLITE_CONNECT = sqlite3.connect

    def _counting_connect(*args, **kwargs):
        target = args[0] if args else kwargs.get('database')
        _SQLITE_CONNECT_CALLS.append((str(target), _call_site()))
        return _ORIG_SQLITE_CONNECT(*args, **kwargs)

    sqlite3.connect = _counting_connect
    _GUARD_INSTALLED = True


def reset_sqlite_connect_guard() -> None:
    """清空当前用例的 sqlite3.connect 调用记录与「用过 PG 数据源」标记。"""
    global _PG_DS_USED
    _SQLITE_CONNECT_CALLS.clear()
    _PG_DS_USED = False


def sqlite_connect_calls() -> list:
    """返回自上次 reset 以来 sqlite3.connect 调用记录拷贝。"""
    return list(_SQLITE_CONNECT_CALLS)


def pg_ds_used() -> bool:
    """当前用例是否通过 make_ds 创建过 PG 数据源（guard 断言作用域）。"""
    return _PG_DS_USED


@atexit.register
def _close_admin() -> None:
    global _ADMIN, _ADMIN_KEY
    if _ADMIN is not None:
        try:
            _ADMIN.close()
        except Exception:  # noqa: BLE001
            pass
        _ADMIN = None
        _ADMIN_KEY = None
