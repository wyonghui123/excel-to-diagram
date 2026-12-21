# -*- coding: utf-8 -*-
"""AI-L8 feature flag 运行时测试：默认关闭 / 覆盖表 / fail-closed / 非法值拒绝。"""
from __future__ import annotations

import pytest

from meta.core import feature_flags
from meta.core import release_train_contract as rt
from meta.services.release_flag_service import (
    ReleaseFlagError,
    ReleaseFlagService,
)

pytestmark = pytest.mark.unit


def test_defaults_are_all_off_and_unknown_flag_fail_closed(db):
    svc = ReleaseFlagService(db.ds)
    items = svc.list_flags()
    assert {item['flag_name'] for item in items} == set(
        rt.RELEASE_FEATURE_FLAGS)
    assert all(item['default'] is False for item in items)
    assert all(item['effective'] is False for item in items)
    assert all(item['override'] is None for item in items)
    assert svc.effective('ENABLE_RELEASE_TRAIN_GATES') is False
    assert feature_flags.resolve_release_flag('NOT_REGISTERED') is False
    assert feature_flags.is_release_flag('NOT_REGISTERED') is False
    assert feature_flags.is_release_flag(
        'ENABLE_RELEASE_TRAIN_GATES') is True


def test_set_and_clear_override_toggles_effective(db):
    svc = ReleaseFlagService(db.ds)
    result = svc.set_override(
        'ENABLE_RELEASE_TRAIN_GATES', 'on', updated_by='ops', reason='灰度')
    assert result['created'] is True
    assert result['record']['state'] == 'on'
    assert svc.effective('ENABLE_RELEASE_TRAIN_GATES') is True
    listed = {item['flag_name']: item for item in svc.list_flags()}
    assert listed['ENABLE_RELEASE_TRAIN_GATES']['effective'] is True
    assert listed['ENABLE_RELEASE_TRAIN_GATES']['override'] == 'on'
    assert listed['ENABLE_SEED_RUNTIME_TRACK']['effective'] is False

    again = svc.set_override(
        'ENABLE_RELEASE_TRAIN_GATES', 'off', updated_by='ops', reason='回滚')
    assert again['created'] is False
    assert svc.effective('ENABLE_RELEASE_TRAIN_GATES') is False
    assert db.conn.execute(
        'SELECT COUNT(*) FROM feature_flag_overrides').fetchone()[0] == 1

    cleared = svc.clear_override('ENABLE_RELEASE_TRAIN_GATES')
    assert cleared['cleared'] is True
    assert cleared['effective'] is False
    assert svc.get_override('ENABLE_RELEASE_TRAIN_GATES') is None


def test_invalid_flag_or_state_rejected_with_zero_write(db):
    svc = ReleaseFlagService(db.ds)
    with pytest.raises(ReleaseFlagError) as exc_info:
        svc.set_override('UNKNOWN_FLAG', 'on')
    assert exc_info.value.code == rt.RELEASE_FEATURE_FLAG_UNKNOWN
    with pytest.raises(ReleaseFlagError) as exc_info:
        svc.set_override('ENABLE_SEED_RUNTIME_TRACK', 'maybe')
    assert exc_info.value.code == rt.RELEASE_FEATURE_FLAG_STATE_INVALID
    assert db.conn.execute(
        'SELECT COUNT(*) FROM feature_flag_overrides').fetchone()[0] == 0


def test_env_precedence_and_invalid_token_fail_closed(db):
    svc = ReleaseFlagService(db.ds)
    svc.set_override('ENABLE_SEED_RUNTIME_TRACK', 'on')
    # 环境变量 off 覆盖表 on
    assert svc.effective(
        'ENABLE_SEED_RUNTIME_TRACK',
        env={'ENABLE_SEED_RUNTIME_TRACK': 'false'}) is False
    # 非法 token fail-closed（即使覆盖表 on）
    assert svc.effective(
        'ENABLE_SEED_RUNTIME_TRACK',
        env={'ENABLE_SEED_RUNTIME_TRACK': 'maybe'}) is False
    # 未知 flag 即使环境变量为 true 仍 fail-closed
    assert feature_flags.resolve_release_flag(
        'UNKNOWN_FLAG', env={'UNKNOWN_FLAG': 'true'}) is False
    # 覆盖表非法 state 值 fail-closed
    assert feature_flags.resolve_release_flag(
        'ENABLE_SEED_RUNTIME_TRACK',
        overrides={'ENABLE_SEED_RUNTIME_TRACK': 'garbage'}) is False


def test_load_overrides_missing_table_or_error_fail_closed():
    class _BrokenDs:
        def query(self, *args, **kwargs):
            raise RuntimeError('no such table: feature_flag_overrides')

    assert feature_flags.load_feature_flag_overrides(_BrokenDs()) == {}
    assert feature_flags.resolve_release_flags(
        overrides={}, env={}) == {
            name: False for name in rt.RELEASE_FEATURE_FLAGS}

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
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
