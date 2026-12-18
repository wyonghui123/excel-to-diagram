# -*- coding: utf-8 -*-
"""兼容门面（历史导入路径）：PG 测试支持。

实现已按 P0-1 下沉：
- PG 专有隔离实现 → ``meta.tests.pg_test_provider``（登记进 BACKEND_SPECIFIC_MODULE_ALLOWLIST）；
- 后端无关门面/守卫/TestDatabase → ``meta.tests.test_db_support``。

新增代码请直接使用 ``meta.tests.test_db_support``（``current_backend()`` / ``make_ds`` /
``make_seed`` / ``clone_case_env`` / ``install_runtime_guard``）；本模块仅保留旧符号以兼容。
"""

from __future__ import annotations

from meta.core import db_backends as _db
from meta.tests import pg_test_provider as _provider
from meta.tests import test_db_support as _tds

_BACKEND = _db.BACKEND_PG


def is_pg_backend() -> bool:
    """当前测试是否运行在 PG 后端（只读测试命名空间，不继承 DB_BACKEND）。"""
    try:
        return _tds.current_backend() == _BACKEND
    except _db.BackendConfigError:
        return False


def make_ds(tmp_path, filename: str):
    """按当前后端返回一个隔离的测试数据源（PG 下为独立 schema 适配器）。"""
    return _tds.make_ds(tmp_path, filename)


def preflight() -> None:
    """PG 后端启动预检（DSN/驱动/版本/孤儿 schema 清扫）。"""
    _provider.preflight()


def sweep_orphan_schemas() -> int:
    """清扫超过 TTL 的孤儿测试 schema。"""
    return _provider.sweep_orphan_schemas()


def install_pg_runtime_guard() -> None:
    """兼容别名：按 profile 驱动安装 PG 运行时守卫。"""
    _tds.install_runtime_guard(_BACKEND)


def set_runtime_guard_active(active: bool) -> None:
    """开启/关闭用例期守卫。"""
    _tds.set_runtime_guard_active(active)


def reset_sqlite_connect_guard() -> None:
    """兼容别名：重置当前用例的驱动调用计数与「用过 PG 数据源」标记。"""
    _tds.reset_runtime_guard()


def sqlite_connect_calls() -> list:
    """兼容别名：返回自上次 reset 以来的被禁止驱动连接调用记录。"""
    return _tds.guard_counted_calls()


def pg_ds_used() -> bool:
    """当前用例是否通过 make_ds/clone_seed 创建过 PG 数据源。"""
    return _provider.case_ds_used()


def cleanup_all() -> None:
    """用例结束清理（PG schema 回收）。"""
    _tds.cleanup_all(_BACKEND)
