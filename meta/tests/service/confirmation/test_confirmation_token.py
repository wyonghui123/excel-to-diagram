# -*- coding: utf-8 -*-
"""[P3-1b 2026-11-23] 确认令牌服务端记录制：签发 / 一次性消费 / 绑定校验。"""
import sqlite3

import pytest

from meta.migrations.v360__action_confirmations import migrate
from meta.services.confirmation_token_service import (
    ConfirmationError, canonical_digest, consume, issue, purge_expired,
)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / 'meta.db'
    sqlite3.connect(str(path)).close()
    migrate(str(path))
    return str(path)


def _code(exc_info):
    return exc_info.value.code


def test_issue_then_consume(db):
    token = issue('customer_invoice.reverse', 42, 'u1',
                  target_type='customer_invoice', db_path=db)
    row = consume(token['token'], 'customer_invoice.reverse', 'u1',
                  target_type='customer_invoice', target_id=42, db_path=db)
    assert row['target_id'] == '42'


def test_consumed_token_rejected(db):
    token = issue('a.b', 1, 'u1', db_path=db)['token']
    consume(token, 'a.b', 'u1', target_id=1, db_path=db)
    with pytest.raises(ConfirmationError) as exc_info:
        consume(token, 'a.b', 'u1', target_id=1, db_path=db)
    assert _code(exc_info) == 'confirmation_consumed'


def test_missing_token_requires_confirmation(db):
    with pytest.raises(ConfirmationError) as exc_info:
        consume('', 'a.b', 'u1', target_id=1, db_path=db)
    assert _code(exc_info) == 'confirmation_required'


def test_wrong_user_rejected(db):
    token = issue('a.b', 1, 'u1', db_path=db)['token']
    with pytest.raises(ConfirmationError) as exc_info:
        consume(token, 'a.b', 'u2', target_id=1, db_path=db)
    assert _code(exc_info) == 'confirmation_invalid'


def test_wrong_target_rejected(db):
    token = issue('a.b', 1, 'u1', db_path=db)['token']
    with pytest.raises(ConfirmationError) as exc_info:
        consume(token, 'a.b', 'u1', target_id=2, db_path=db)
    assert _code(exc_info) == 'confirmation_mismatch'


def test_params_digest_binding(db):
    token = issue('a.b', 1, 'u1', params={'amount': 100}, db_path=db)['token']
    with pytest.raises(ConfirmationError) as exc_info:
        consume(token, 'a.b', 'u1', target_id=1, params={'amount': 999}, db_path=db)
    assert _code(exc_info) == 'confirmation_mismatch'


def test_expired_token_rejected(db):
    token = issue('a.b', 1, 'u1', ttl_seconds=-1, db_path=db)['token']
    with pytest.raises(ConfirmationError) as exc_info:
        consume(token, 'a.b', 'u1', target_id=1, db_path=db)
    assert _code(exc_info) == 'confirmation_expired'


def test_unused_quota(db):
    for _ in range(3):
        issue('a.b', 1, 'u1', db_path=db)
    with pytest.raises(ConfirmationError) as exc_info:
        issue('a.b', 1, 'u1', db_path=db)
    assert _code(exc_info) == 'confirmation_rate_limited'


def test_digest_is_stable_and_order_insensitive():
    a = canonical_digest('t', 1, {'x': 1, 'y': 2})
    b = canonical_digest('t', 1, {'y': 2, 'x': 1})
    assert a == b
    assert a != canonical_digest('t', 1, {'x': 2, 'y': 1})


def test_purge_expired_rows(db):
    issue('a.b', 1, 'u1', ttl_seconds=-1, db_path=db)
    issue('a.b', 2, 'u1', db_path=db)
    assert purge_expired(keep_days=0, db_path=db) >= 1


def test_release_restores_token(db):
    from meta.services.confirmation_token_service import release
    token = issue('a.b', 1, 'u1', db_path=db)['token']
    consume(token, 'a.b', 'u1', target_id=1, db_path=db)
    assert release(token, 'u1', db_path=db) is True
    # 释放后可再次消费
    consume(token, 'a.b', 'u1', target_id=1, db_path=db)


def test_kernel_blocks_action_without_token():
    """Kernel 确认门禁：缺令牌时不执行业务函数，fail-closed。"""
    from meta.core.action_kernel import ActionSpec, run

    called = []
    spec = ActionSpec(action_ref='x.y', object_type='x', confirmation='required')
    result = run(spec, {}, lambda _target: called.append(1))

    assert result['success'] is False
    assert result['code'] == 'confirmation_required'
    assert called == []


def test_kernel_enforces_declared_confirmation():
    """声明为 required 的动作，即使 ActionSpec 没写也必须被门禁拦住（单一真源）。"""
    from meta.core.action_kernel import ActionSpec, run
    from meta.core.bo_action_registry import bo_action_registry

    ref = 'test.declared_confirm'
    bo_action_registry.register(ref, lambda params: {}, object_type='t',
                                confirmation='required')
    called = []
    try:
        result = run(ActionSpec(action_ref=ref, object_type='t'), {},
                     lambda _target: called.append(1))
    finally:
        bo_action_registry._actions.pop(ref, None)

    assert result['code'] == 'confirmation_required'
    assert called == []


def test_confirm_token_route_takes_precedence():
    """签发路由必须优先于 <path:action_id>，否则请求会被当成动作执行。"""
    from flask import Flask

    from meta.api.bo_action_api import bo_action_bp

    app = Flask(__name__)
    app.register_blueprint(bo_action_bp)
    adapter = app.url_map.bind('localhost')

    endpoint, _args = adapter.match(
        '/api/v2/action/_confirm_token/customer_invoice.reverse', method='POST')
    assert endpoint.endswith('issue_confirm_token')


def test_consume_confirmation_trusted_internal_skips_without_context():
    """无请求上下文 + skip_without_context：受信内部调用放行。"""
    from meta.core.action_kernel import consume_confirmation
    from meta.core.bo_action_registry import bo_action_registry

    ref = 'test.skip_confirm'
    bo_action_registry.register(ref, lambda params: {}, object_type='t',
                                confirmation='required')
    try:
        assert consume_confirmation({}, ref, 't', 1, skip_without_context=True) is None
    finally:
        bo_action_registry._actions.pop(ref, None)


def test_consume_confirmation_strict_without_context_blocks():
    from meta.core.action_kernel import consume_confirmation
    from meta.core.bo_action_registry import bo_action_registry

    ref = 'test.strict_confirm'
    bo_action_registry.register(ref, lambda params: {}, object_type='t',
                                confirmation='required')
    try:
        result = consume_confirmation({}, ref, 't', 1)
    finally:
        bo_action_registry._actions.pop(ref, None)
    assert result['code'] == 'confirmation_required'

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
