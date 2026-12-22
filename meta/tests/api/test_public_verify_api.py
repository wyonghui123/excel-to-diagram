# -*- coding: utf-8 -*-
"""T4: 公开核验 API 契约（零 PII / 503 / 429 / 审计）。

对应规格：spec-hcm-self-service-portal-p1-2026-12-10.md §6（T4）。
# ALLOW_RAW_SQL: 隔离临时库直接建审计表。
"""

import sqlite3
from types import SimpleNamespace

import pytest
from flask import Flask

from meta.api.public_verify_api import public_verify_bp, init_public_verify_api
from meta.core import document_verify_code as codes
from meta.core.sql_adapters import SQLiteAdapter
from meta.services import document_verification_service as verification
from meta.services import rate_limiter as rate_limiter_module
from meta.services.rate_limiter import rate_limiter

pytestmark = pytest.mark.unit

URL = '/api/v1/public/documents/verify/{0}'

# 与迁移 v464 对齐的访问审计表（测试夹具）
_ACCESS_AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS access_audit_logs (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id             INTEGER NOT NULL,
    user_id               INTEGER,
    user_name             TEXT    NOT NULL DEFAULT '',
    action                TEXT    NOT NULL,
    object_type           TEXT    NOT NULL,
    object_id             INTEGER,
    field_name            TEXT    NOT NULL DEFAULT '',
    purpose_code          TEXT    NOT NULL,
    reason                TEXT    NOT NULL DEFAULT '',
    result                TEXT    NOT NULL,
    deny_reason           TEXT    NOT NULL DEFAULT '',
    ip_address            TEXT    NOT NULL DEFAULT '',
    user_agent            TEXT    NOT NULL DEFAULT '',
    trace_id              TEXT    NOT NULL DEFAULT '',
    request_id            TEXT    NOT NULL DEFAULT '',
    approval_instance_id  INTEGER,
    created_at            TEXT    NOT NULL
)
"""


class _StubRegistry:
    def __init__(self, records):
        self.records = records

    def find_by_verify_code(self, data_source, code):
        return self.records.get(code)


def _record(**overrides):
    values = {
        'document_type': '在职证明',
        'issue_date': '2026-12-01',
        'issuer': '示例科技有限公司',
        'status': 'active',
        'valid_until': '2099-12-31',
    }
    values.update(overrides)
    return verification.IssuedDocumentRecord(**values)


@pytest.fixture()
def world(tmp_path, monkeypatch):
    db_path = tmp_path / 'public_verify.db'
    conn = sqlite3.connect(str(db_path))
    conn.executescript(_ACCESS_AUDIT_DDL)
    conn.commit()
    conn.close()

    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))

    app = Flask(__name__)
    app.config['TESTING'] = True
    init_public_verify_api(adapter)
    app.register_blueprint(public_verify_bp)

    verification.reset_registry()
    rate_limiter.clear()
    # conftest 全局关闭了限流；本文件需要真实限流语义
    monkeypatch.setenv('DISABLE_RATE_LIMIT', '0')
    monkeypatch.setattr(rate_limiter_module, 'MAX_LOGIN_ATTEMPTS_PER_IP', 3)
    monkeypatch.setattr(rate_limiter_module, 'LOGIN_LOCKOUT_DURATION_MINUTES', 5)

    yield SimpleNamespace(client=app.test_client(), ds=adapter, db_path=str(db_path))

    verification.reset_registry()
    rate_limiter.clear()
    adapter.disconnect()


def _audits(db_path):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(
            'SELECT result, reason, user_name FROM access_audit_logs '
            'ORDER BY id').fetchall()
    finally:
        conn.close()


def test_unassembled_registry_returns_503(world):
    response = world.client.get(URL.format(codes.new_code()))
    assert response.status_code == 503
    assert response.get_json()['code'] == 'VERIFY_UNAVAILABLE'


def test_valid_code_returns_whitelist_only(world):
    code = codes.new_code()
    verification.configure_registry(_StubRegistry({code: _record()}))

    response = world.client.get(URL.format(code.lower()))
    assert response.status_code == 200
    body = response.get_json()
    assert body == {
        'result': 'valid',
        'document_type': '在职证明',
        'issue_date': '2026-12-01',
        'issuer': '示例科技有限公司',
    }, '响应必须只含白名单字段（零 PII）'

    audits = _audits(world.db_path)
    assert len(audits) == 1
    result, reason, user_name = audits[0]
    assert result == 'valid' and user_name == 'anonymous'
    assert reason.startswith('sha256:')
    assert code not in reason, '审计不得落核验码明文'


def test_expired_record_returns_expired(world):
    code = codes.new_code()
    verification.configure_registry(_StubRegistry({
        code: _record(valid_until='2000-01-01')}))
    response = world.client.get(URL.format(code))
    assert response.status_code == 200
    assert response.get_json()['result'] == 'expired'


def test_voided_status_returns_expired(world):
    code = codes.new_code()
    verification.configure_registry(_StubRegistry({
        code: _record(status='voided', valid_until=None)}))
    assert world.client.get(URL.format(code)).get_json()['result'] == 'expired'


def test_revoked_or_draft_status_returns_invalid(world):
    revoked = codes.new_code()
    draft = codes.new_code()
    verification.configure_registry(_StubRegistry({
        revoked: _record(status='revoked'),
        draft: _record(status='draft'),
    }))
    for code in (revoked, draft):
        response = world.client.get(URL.format(code))
        assert response.status_code == 200
        body = response.get_json()
        assert body['result'] == 'invalid'
        assert body['document_type'] == '在职证明', 'invalid 仍返回白名单字段'


def test_unknown_code_returns_404_not_found(world):
    verification.configure_registry(_StubRegistry({}))
    response = world.client.get(URL.format(codes.new_code()))
    assert response.status_code == 404
    assert response.get_json() == {'result': 'not_found'}
    assert _audits(world.db_path)[-1][0] == 'not_found'


def test_malformed_code_returns_invalid_without_lookup(world):
    verification.configure_registry(_StubRegistry({}))
    response = world.client.get(URL.format('U' * 16))
    assert response.status_code == 200
    assert response.get_json()['result'] == 'invalid'
    # 畸形码不查库，但仍写审计
    assert _audits(world.db_path)[-1][0] == 'invalid'


def test_repeated_misses_trigger_429_with_retry_after(world):
    verification.configure_registry(_StubRegistry({}))
    for _ in range(3):
        assert world.client.get(URL.format(codes.new_code())).status_code == 404

    response = world.client.get(URL.format(codes.new_code()))
    assert response.status_code == 429
    assert int(response.headers['Retry-After']) >= 60


def test_success_clears_failure_counter(world):
    code = codes.new_code()
    verification.configure_registry(_StubRegistry({code: _record()}))
    for _ in range(2):
        assert world.client.get(URL.format(codes.new_code())).status_code == 404

    assert world.client.get(URL.format(code)).status_code == 200
    # 命中后计数清零：再连续 2 次未命中仍不触发封锁，且再次命中为 200
    for _ in range(2):
        assert world.client.get(URL.format(codes.new_code())).status_code == 404
    assert world.client.get(URL.format(code)).status_code == 200

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
