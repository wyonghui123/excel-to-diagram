# -*- coding: utf-8 -*-
"""电子签署 S1：allowed_actions 派生（单一事实）。

覆盖：
  - 动作出现与否只由 REQUEST_TRANSITIONS / origin / 服务商能力 / 证据包派生
  - 外部托管请求只同步结果，平台不得发起平台侧动作
  - 管理员专属动作与证据包下载
"""

import json
import sqlite3

import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v437__e_signature as v437
from meta.services.signature import service
from meta.services.signature import ui


@pytest.fixture
def ds(tmp_path):
    path = tmp_path / 'signature.db'
    sqlite3.connect(str(path)).close()
    assert v437.migrate(path) is True
    return get_data_source('sqlite', database=str(path))


def _provider(ds, capabilities=('remind',)):
    return ds.insert(service.TABLE_PROVIDER, {
        'created_at': '2026-12-03 00:00:00',
        'code': 'esign_cn',
        'name': 'e签宝',
        'adapter': 'esign_cn',
        'capabilities_json': json.dumps(list(capabilities)),
        'compliance_json': json.dumps(['cn_ca']),
        'region': 'CN',
        'deployment': 'cloud',
        'is_active': 1,
        'tenant_id': 1,
    })


def _request(ds, *, status='draft', origin='platform', provider_id=None,
             tenant_id=1, request_no='ES20261203001'):
    request_id = ds.insert(service.TABLE_REQUEST, {
        'created_at': '2026-12-03 00:00:00',
        'request_no': request_no,
        'scene': 'purchase_contract',
        'origin': origin,
        'business_object_type': 'purchase_contract',
        'business_object_id': 1001,
        'provider_id': provider_id,
        'subject': '测试签署',
        'status': status,
        'auth_level_required': 'face',
        'tenant_id': tenant_id,
    })
    return ds.find_by_id(service.TABLE_REQUEST, request_id)


def _ready_bundle(ds, request_id, tenant_id=1, status='ready'):
    return ds.insert(ui.TABLE_EVIDENCE, {
        'created_at': '2026-12-03 00:00:00',
        'request_id': request_id,
        'status': status,
        'tenant_id': tenant_id,
    })


def _ids(actions):
    return [action['id'] for action in actions]


def test_draft_offers_submit_and_cancel(ds):
    request = _request(ds, status='draft')
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['submit', 'cancel']


def test_pending_offers_cancel_only(ds):
    request = _request(ds, status='pending')
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['cancel']


def test_active_with_remind_capability(ds):
    provider_id = _provider(ds, capabilities=['remind'])
    request = _request(ds, status='in_progress', provider_id=provider_id)
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['cancel', 'remind']


def test_active_without_remind_capability(ds):
    provider_id = _provider(ds, capabilities=['evidence'])
    request = _request(ds, status='in_progress', provider_id=provider_id)
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['cancel']


@pytest.mark.parametrize('status', ['completed', 'declined', 'expired', 'failed'])
def test_terminal_offers_evidence(ds, status):
    request = _request(ds, status=status)
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['evidence']


def test_admin_gets_rebuild(ds):
    request = _request(ds, status='draft')
    actions = ui.allowed_actions(ds, request, tenant_id=1, is_admin=True)
    assert _ids(actions) == ['submit', 'cancel', 'rebuild']
    rebuild = actions[-1]
    assert rebuild['admin_only'] is True
    assert rebuild['confirm'] is True


def test_external_has_no_platform_actions(ds):
    provider_id = _provider(ds, capabilities=['remind'])
    request = _request(ds, status='in_progress', origin='external',
                       provider_id=provider_id)
    assert ui.allowed_actions(ds, request, tenant_id=1, is_admin=True) == []


def test_external_can_download_ready_evidence(ds):
    request = _request(ds, status='completed', origin='external')
    bundle_id = _ready_bundle(ds, request['id'])
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['download_evidence']
    assert actions[0]['bundle_id'] == bundle_id


def test_ready_bundle_appended_after_evidence(ds):
    request = _request(ds, status='completed')
    bundle_id = _ready_bundle(ds, request['id'])
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['evidence', 'download_evidence']
    assert actions[-1]['bundle_id'] == bundle_id


def test_pending_bundle_is_ignored(ds):
    request = _request(ds, status='completed')
    _ready_bundle(ds, request['id'], status='pending')
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    assert _ids(actions) == ['evidence']


def test_action_meta_has_display_fields(ds):
    request = _request(ds, status='draft')
    actions = ui.allowed_actions(ds, request, tenant_id=1)
    for action in actions:
        assert action['label']
        assert 'confirm' in action
        assert action['style']


def test_inject_actions_batch(ds):
    first = _request(ds, status='draft', request_no='ES-A')
    _request(ds, status='completed', request_no='ES-B')
    rows = ds.find(service.TABLE_REQUEST, {'tenant_id': 1}, order_by='id ASC')
    ui.inject_actions(ds, rows, tenant_id=1)
    by_id = {row['id']: row for row in rows}
    assert _ids(by_id[first['id']]['allowed_actions']) == ['submit', 'cancel']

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
