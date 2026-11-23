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
