# -*- coding: utf-8 -*-
"""[RF 手持 M2/T10 2026-12-04] ``POST /api/v1/rf/telemetry`` 接口测试。

覆盖:
  - 重复 event_id 幂等（第二次 duplicates=1，表内仍 1 行）
  - 非白名单事件类型 422
  - 请求体超过 64KB 413
  - 未登录 401

说明: 使用独立 Flask app + 临时 SQLite，避免依赖共享库与真实登录链路；
      仅把 token 校验打桩为固定用户，路由/校验/入库逻辑走真实代码。
"""

from __future__ import annotations

import json

import pytest
from flask import Flask

from meta.api.rf_telemetry_api import (
    init_rf_telemetry_ds,
    reset_rf_telemetry_ds,
    rf_telemetry_bp,
)
from meta.services.auth_middleware import token_blacklist_service
from meta.services.token_service import TokenService
from meta.tests.test_db_support import new_compat_conn

AUTH = {'Authorization': 'Bearer test-token'}


def _event(event_id='evt-00000001', event_type='rf_step_scan', **props):
    body = {'event_id': event_id, 'type': event_type, 'ts': 1730000000}
    body.update(props)
    return body


@pytest.fixture()
def rf_client(tmp_path, monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.setattr(
        TokenService,
        'verify_token',
        staticmethod(lambda token: {
            'user_id': 7, 'username': 'rf_tester', 'token_version': 0,
        }),
    )
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    ds = new_compat_conn('rf_telemetry.db')
    init_rf_telemetry_ds(ds)
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(rf_telemetry_bp)
    with app.test_client() as client:
        yield client, ds
    reset_rf_telemetry_ds()
    ds.close()


def test_duplicate_event_id_is_idempotent(rf_client):
    client, ds = rf_client
    payload = {'events': [_event()]}

    first = client.post('/api/v1/rf/telemetry', json=payload, headers=AUTH)
    second = client.post('/api/v1/rf/telemetry', json=payload, headers=AUTH)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.get_json()['data'] == {
        'received': 1, 'inserted': 1, 'duplicates': 0,
    }
    assert second.get_json()['data'] == {
        'received': 1, 'inserted': 0, 'duplicates': 1,
    }
    assert ds.execute(
        'SELECT COUNT(*) FROM rf_telemetry_events').fetchone()[0] == 1


def test_unknown_event_type_rejected(rf_client):
    client, _ = rf_client
    resp = client.post(
        '/api/v1/rf/telemetry',
        json={'events': [_event(event_type='rf_drop_table')]},
        headers=AUTH,
    )
    assert resp.status_code == 422
    body = resp.get_json()
    assert body['success'] is False
    assert body['code'] == 'data_invalid'
    assert body['details'] == {'field': 'type', 'index': 0}


def test_oversized_body_rejected(rf_client):
    client, _ = rf_client
    body = json.dumps({'events': [_event(pad='x' * (64 * 1024 + 16))]})
    resp = client.post(
        '/api/v1/rf/telemetry',
        data=body,
        content_type='application/json',
        headers=AUTH,
    )
    assert resp.status_code == 413
    assert resp.get_json()['code'] == 'file_too_large'


def test_requires_login(rf_client):
    client, _ = rf_client
    resp = client.post(
        '/api/v1/rf/telemetry', json={'events': [_event()]})
    assert resp.status_code == 401


def test_sensitive_props_are_stripped(rf_client):
    client, ds = rf_client
    resp = client.post(
        '/api/v1/rf/telemetry',
        json={'events': [_event(
            event_id='evt-00000002', barcode='6901234567890', task_id='T-1')]},
        headers=AUTH,
    )
    assert resp.status_code == 200
    props_json = ds.execute(
        'SELECT props_json FROM rf_telemetry_events WHERE event_id = ?',
        ('evt-00000002',)).fetchone()[0]
    assert json.loads(props_json) == {'task_id': 'T-1'}


# --- P2 PG 兼容（批 66）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
