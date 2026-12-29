# -*- coding: utf-8 -*-
"""SQLite 运行时 provider（Phase 1.6 WP7.1）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP7.1

职责:
- 承载 SQLite 启动预检（quick_check/整合性/fail-fast）、``_bak_*`` 清理；
- 承载 WAL checkpoint、``-wal``/``-shm``/``sqlite3.connect`` 细节；
- 承载运行时隐式初始化（auth/menu/任务/区划种子与审计直连脚本）；
- 创建 ``DBHealthMonitor``。

边界:
- 本模块不得 import 任何 PG 专有模块。
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import sys
from typing import Any, Optional

from meta.core.backend_contracts import BACKEND_SQLITE
from meta.core.runtime_providers import RuntimeContext, RuntimeProvider

__all__ = [
    'SqliteRuntimeProvider',
    'create_provider',
    'preflight_db_check',
    'preflight_db_integrity_check',
    'wal_checkpoint_truncate',
]

logger = logging.getLogger(__name__)


def preflight_db_check(db_path: str) -> None:
    """SQLite 启动前整库快速检查；不可恢复时退出进程。"""
    if os.environ.get('SKIP_DB_PREFLIGHT', '') in ('1', 'true', 'True'):
        return
    file_size = os.path.getsize(db_path) if os.path.exists(db_path) else 0
    if file_size < 1024:
        return
    try:
        conn = sqlite3.connect(db_path, timeout=5)
        # [2026-11-09 P0] 用 quick_check 替代 integrity_check：
        # 实测 157MB 库 quick_check 1.05s vs integrity_check 4.6-14.0s。
        # quick_check 跳过 UNIQUE 与索引/表内容一致性校验，仍能发现页级损坏；
        # 仅在 quick_check 报错时才升级到 integrity_check 取详细原因。
        result = conn.execute("PRAGMA quick_check").fetchone()[0]
        if result != "ok":
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        conn.close()
        if result == "ok":
            return
        logger.error("[PREFLIGHT] DB integrity check FAILED: %s", result)
    except sqlite3.DatabaseError:
        logger.error("[PREFLIGHT] DB is corrupt")
    except Exception as e:
        logger.error("[PREFLIGHT] DB preflight error: %s", e)

    bak_path = db_path + '.bak'
    if os.path.exists(bak_path):
        shutil.copy2(bak_path, db_path)
        try:
            conn = sqlite3.connect(db_path, timeout=5)
            result = conn.execute("PRAGMA quick_check").fetchone()[0]
            conn.close()
            if result == "ok":
                logger.warning("[PREFLIGHT] Recovered DB from backup")
                return
        except Exception as e:
            logger.error("[PREFLIGHT] Backup recovery failed: %s", e)
    else:
        logger.error("[PREFLIGHT] No backup available")

    sys.exit(1)


def preflight_db_integrity_check(db_path: str) -> bool:
    """清理残留 ``_bak_<table>_*`` 表并返回检查结果。"""
    if not os.path.exists(db_path):
        logger.error('[DBIntegrity] DB not found: %s', db_path)
        return False

    try:
        conn = sqlite3.connect(db_path, timeout=5)
        cur = conn.cursor()

        # 1. 清理残留的 _bak_<table>_* 表
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE '_bak_%'"
        )
        residual_baks = cur.fetchall()
        for (bak_name,) in residual_baks:
            logger.warning('[DBIntegrity] Cleaning residual _bak table: %s', bak_name)
            cur.execute(f'DROP TABLE IF EXISTS {bak_name}')
        conn.commit()
        conn.close()

        if residual_baks:
            logger.info(
                '[DBIntegrity] Cleaned %d residual _bak tables', len(residual_baks)
            )
        else:
            logger.debug('[DBIntegrity] No residual _bak tables')
        return True
    except Exception as e:
        logger.error('[DBIntegrity] Check failed: %s', e)
        return False


def wal_checkpoint_truncate(db_path: str) -> None:
    """启动时强制 TRUNCATE checkpoint（清理残留 WAL，防止损坏）。"""
    try:
        conn = sqlite3.connect(db_path, timeout=10)
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
        logger.info("[PREFLIGHT] WAL checkpoint TRUNCATE completed")
    except Exception as e:
        logger.warning("[PREFLIGHT] WAL checkpoint TRUNCATE failed: %s", e)


class SqliteRuntimeProvider(RuntimeProvider):
    """SQLite 运行时：文件预检/WAL/直连脚本/DBHealthMonitor。"""

    backend = BACKEND_SQLITE
    label = 'sqlite'
    is_file_based = True
    supports_runtime_init = True
    passes_db_path_to_services = True

    def default_db_path(self) -> Optional[str]:
        from meta.core.db_path import get_meta_db_path

        return get_meta_db_path()

    def prepare_database(self, ctx: RuntimeContext) -> None:
        db_path = ctx.db_path
        if not db_path:
            return
        preflight_db_check(db_path)
        preflight_db_integrity_check(db_path)
        wal_checkpoint_truncate(db_path)

    def startup_preflight(self, ctx: RuntimeContext) -> None:
        db_path = ctx.db_path
        if not db_path or not os.path.exists(db_path):
            return
        try:
            file_size = os.path.getsize(db_path)
        except OSError as e:
            logger.warning(f"[AppBuilder] Preflight: cannot stat DB: {e}")
            return
        if file_size < 1024:
            return

        # [L0 视图依赖守卫] 依赖表缺失的视图从注册表摘除（正常部署零动作）。
        #   放在空库判断之后：临时空库不触发，避免误摘共享单例里的对象。
        if ctx.data_source is not None:
            try:
                from meta.core.view_dependency_guard import prune_unusable_views
                pruned = prune_unusable_views(ctx.data_source)
                if pruned:
                    logger.warning(f"[AppBuilder] Unusable views pruned: {pruned}")
            except Exception as e:
                logger.error(f"[AppBuilder] view dependency guard failed (non-fatal): {e}")

        try:
            conn = sqlite3.connect(db_path, timeout=5)
            result = conn.execute("PRAGMA integrity_check").fetchone()[0]
            conn.close()
            if result == "ok":
                logger.info(f"[AppBuilder] Preflight DB check: OK ({file_size} bytes)")
            else:
                # [2026-08-18] FAIL-FAST: DB 损坏时中止启动, 避免带伤运行几小时后才暴露
                #   (v20260817 事故: 03:00 已 malformed 仍运行到 12:40 写入才失败).
                #   中止前提示恢复方案 (用最近 quick_check=ok 的备份替换 + 重启).
                raise RuntimeError(
                    f"[AppBuilder] Preflight DB integrity_check FAILED: {result}. "
                    f"DB 已损坏, 中止启动. 请用最近可用备份恢复 {db_path} 后重启. "
                    f"(备份候选: *.bak.20260715_* / *.pre_v20260712_* / *.predeploy_*)"
                )
        except sqlite3.DatabaseError:
            raise RuntimeError(
                f"[AppBuilder] Preflight DB is corrupt: {db_path}. "
                f"中止启动, 请先恢复 DB."
            )
        except RuntimeError:
            raise
        except Exception as e:
            logger.error(f"[AppBuilder] Preflight DB error: {e}")

    def server_startup_checks(self, ctx: RuntimeContext) -> None:
        data_source = ctx.data_source
        db_path = ctx.db_path
        # [L0 视图依赖守卫] 依赖表缺失的视图从注册表摘除 ⇒ 请求得到确定的 4xx，
        #   而不是 SELECT 时 no such table 的 500。正常部署零动作。
        try:
            from meta.core.view_dependency_guard import prune_unusable_views
            _pruned_views = prune_unusable_views(data_source)
            if _pruned_views:
                logger.warning("[PREFLIGHT] Unusable views pruned: %s", _pruned_views)
        except Exception as e:
            logger.error(
                "[PREFLIGHT] view dependency guard failed (non-fatal): %s", e
            )

        # [P5 补充 2026-07-26] 启动时检测 SQLite 运行时配置 (WAL/busy_timeout/...)
        # 必须在任何 layer 调用 get_runtime_config() 之前完成
        try:
            from meta.core.db_config_detector import detect_runtime_config
            detect_runtime_config(db_path)
            logger.info(
                "[PREFLIGHT] detect_runtime_config() called for db_path=%s", db_path
            )
        except Exception as e:
            logger.warning(
                "[PREFLIGHT] detect_runtime_config failed (non-fatal): %s", e
            )

    def configure_audit_store(self, ctx: RuntimeContext,
                              include_indexes: bool = False) -> None:
        db_path = ctx.db_path or getattr(ctx.data_source, '_db_path', None)
        if not db_path:
            return
        from meta.migrations.enhance_audit_log_v2 import enhance_audit_log
        enhance_audit_log(db_path)
        if not include_indexes:
            return
        # [FR-008/009] 性能索引 v3: relationships + audit_logs 覆盖索引
        conn = sqlite3.connect(db_path)
        try:
            from meta.migrations.add_performance_indexes_v3 import (
                create_indexes as create_v3_indexes,
            )
            create_v3_indexes(conn)
        finally:
            conn.close()

    def post_startup(self, ctx: RuntimeContext) -> None:
        data_source = ctx.data_source
        db_path = ctx.db_path
        from meta.services.menu_auto_generator import menu_auto_generator
        from meta.core.platform_modules import is_module_enabled
        from meta.scripts.init_menu_permissions import init_menu_permissions
        from meta.scripts.init_task_menus import init_task_menus
        from meta.scripts.init_task_seed import init_task_seed_data
        from meta.scripts.init_region_seed import init_region_seed_data

        menu_auto_generator.persist_to_db(data_source)

        # 用 create_app 已解析出的 db_path（显式参数优先），不要再次从 env 独立解析：
        # 隔离实例/测试显式传 db_path 却没设 SQLITE_DB_PATH 时，会去初始化仓库主库。
        init_menu_permissions(db_path)

        # [roadmap v1.32.0 §6.2.4] 任务菜单与 task blueprint 同门：
        # 禁用时不写种子 ⇒ 前端侧栏无数据（menus 表无该 menu_code）。
        if is_module_enabled('tasks'):
            init_task_menus(data_source)
        else:
            logger.info("[PlatformModules] tasks 已禁用 → 跳过任务菜单种子初始化")

        init_task_seed_data(data_source)
        init_region_seed_data(data_source)

    def create_health_monitor(self, ctx: RuntimeContext) -> Any:
        from meta.core.db_health_monitor import DBHealthMonitor

        db_path = ctx.db_path or self.default_db_path()
        return DBHealthMonitor(db_path, thresholds=ctx.thresholds)

    def finalize_data_source(self, data_source: Any) -> None:
        if data_source and hasattr(data_source, '_db_path'):
            try:
                conn = sqlite3.connect(data_source._db_path, timeout=10)
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.close()
                logger.info("Final WAL checkpoint TRUNCATE completed")
            except Exception as e:
                logger.warning("Final WAL checkpoint TRUNCATE failed: %s", e)


_SINGLETON = SqliteRuntimeProvider()


def create_provider() -> SqliteRuntimeProvider:
    """profile provider 工厂（meta.core.runtime_providers.sqlite:create_provider）。"""
    return _SINGLETON
