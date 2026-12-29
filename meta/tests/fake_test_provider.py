# -*- coding: utf-8 -*-
"""WP10 实验性 fake 后端测试 provider（BackendTestProvider 协议实现）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md WP10.1/WP10.2

职责:
- 为 ``TEST_DB_BACKEND=fake`` 提供 preflight/make_ds/make_seed/clone_seed/
  cleanup/prepare_test_backend/app_data_source 等测试钩子；
- 仅返回内存 ``FakeDataSource``（dialect=fake），不进行任何真实数据库操作。

边界:
- 模块导入不注册 profile；由测试 fixture 或测试入口 sitecustomize 显式注册；
- 不 import 任何 PG/SQLite 专有模块。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, List, Optional

from meta.tests.fake_backend_plugin import FakeDataSource

__all__ = [
    'active_data_source',
    'app_data_source',
    'app_scope_key',
    'bind_session_seed',
    'case_ds_used',
    'cleanup_all',
    'cleanup_case_state',
    'clone_seed',
    'create_provider',
    'make_ds',
    'make_seed',
    'platform_sqlite_redirect_enabled',
    'preflight',
    'prepare_test_backend',
    'release_session_seed',
    'wrap_platform_data_source',
]

_ACTIVE_DATA_SOURCE: Optional[FakeDataSource] = None
_CASE_DS_USED = False
_SESSION_SEED: Optional[dict] = None


def _reset_state() -> None:
    global _ACTIVE_DATA_SOURCE, _CASE_DS_USED
    _ACTIVE_DATA_SOURCE = None
    _CASE_DS_USED = False


def preflight() -> None:
    return None


def make_ds(tmp_path, filename: str) -> FakeDataSource:
    global _CASE_DS_USED
    _CASE_DS_USED = True
    return FakeDataSource(str(Path(tmp_path) / filename))


def make_seed(request=None) -> dict:
    global _SESSION_SEED
    _SESSION_SEED = {'backend': 'fake', 'seed': 'in-memory'}
    return _SESSION_SEED


def clone_seed(source, tmp_path):
    return make_ds(tmp_path, 'test.db')


def bind_session_seed(source, tmp_path):
    return clone_seed(source, tmp_path)


def release_session_seed() -> None:
    global _SESSION_SEED
    _SESSION_SEED = None
    return None


def cleanup_all() -> None:
    _reset_state()


def cleanup_case_state() -> None:
    _reset_state()


def prepare_test_backend(profile, args) -> int:
    return 0


def app_data_source(db_path=None) -> FakeDataSource:
    global _ACTIVE_DATA_SOURCE, _CASE_DS_USED
    _CASE_DS_USED = True
    _ACTIVE_DATA_SOURCE = FakeDataSource(
        str(db_path) if db_path is not None else None)
    return _ACTIVE_DATA_SOURCE


def app_scope_key() -> str:
    return 'fake'


def active_data_source() -> Optional[FakeDataSource]:
    return _ACTIVE_DATA_SOURCE


def case_ds_used() -> bool:
    return _CASE_DS_USED


def platform_sqlite_redirect_enabled() -> bool:
    return False


def wrap_platform_data_source(orig_fn, is_active):
    return None


def create_provider():
    return sys.modules[__name__]
