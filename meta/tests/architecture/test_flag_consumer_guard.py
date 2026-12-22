# -*- coding: utf-8 -*-
"""L23 D 23.14：flag 消费方静态守卫测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from meta.tools import flag_consumer_guard as guard

pytestmark = pytest.mark.unit


def test_repository_has_no_legacy_flag_consumers():
    root = Path(__file__).resolve().parents[3]
    result = guard.scan(str(root))
    assert result['ok'] is True, result['violations']


def test_guard_detects_legacy_calls(tmp_path):
    target = tmp_path / 'meta' / 'services'
    target.mkdir(parents=True)
    (target / 'demo.py').write_text(
        "x = ReleaseFlagService().effective('ENABLE_FLEET_ROLLOUT')\n"
        "y = feature_flags.resolve_release_flag('ENABLE_FLEET_ROLLOUT')\n"
        "z = is_enabled('ENABLE_FLEET_ROLLOUT')\n",
        encoding='utf-8')
    result = guard.scan(str(tmp_path))
    kinds = sorted(item['kind'] for item in result['violations'])
    assert result['ok'] is False
    assert kinds == [
        'LEGACY_EFFECTIVE', 'LEGACY_RESOLVE', 'RELEASE_FLAG_VIA_IS_ENABLED']


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
