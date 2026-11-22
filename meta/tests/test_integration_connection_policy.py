# -*- coding: utf-8 -*-
"""集成连接：inbound_policy 保存期校验（S7.A / AC-16）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md §12.18

四类非法 → ``IntegrationConnectionError``（API 400 ``inbound_policy_invalid``）；
合法值保存后连接详情原样读回（不回填默认值）。
"""

import json
import os
import tempfile

import pytest

from meta.core.models import MetaDocumentProfile, MetaObject, registry
from meta.core.sql_adapters import SQLiteAdapter
from meta.services.integration_connection_service import (
    IntegrationConnectionError,
    IntegrationConnectionService,
)

pytestmark = pytest.mark.integration

EXCHANGEABLE = 'conn_policy_exchangeable'
EXCHANGEABLE_WITH_LINES = 'conn_policy_lines'

_DDL = """
CREATE TABLE integration_connection (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    channel_type TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'outbound',
    peer_instance_code TEXT,
    exchange_scope TEXT,
    inbound_policy TEXT,
    endpoint TEXT,
    auth_type TEXT DEFAULT 'none',
    secret_ref TEXT,
    timeout_ms INTEGER DEFAULT 15000,
    header_template TEXT,
    retry_max INTEGER DEFAULT 5,
    enabled INTEGER NOT NULL DEFAULT 1,
    owner_user_id INTEGER,
    created_at TEXT,
    updated_at TEXT
);
CREATE UNIQUE INDEX uq_integration_connection_peer
    ON integration_connection (tenant_id, peer_instance_code)
    WHERE peer_instance_code IS NOT NULL AND enabled = 1;
"""


def _payload(**overrides):
    data = {
        'code': 'sz01-to-hq',
        'name': '苏州到总部',
        'channel_type': 'b2b',
        'direction': 'both',
        'endpoint': 'https://hq.example.com/api/v2/collab/inbound',
        'auth_type': 'hmac',
        'secret_ref': 'env:COLLAB_SECRET_HQ',
        'enabled': True,
    }
    data.update(overrides)
    return data


@pytest.fixture
def service():
    original = dict(registry._objects)
    registry.register(MetaObject(
        id=EXCHANGEABLE, name='连接策略可交换（无行）',
        table_name='conn_policy_exchangeable_table', exchangeable=True))
    registry.register(MetaObject(
        id=EXCHANGEABLE_WITH_LINES, name='连接策略可交换（有行）',
        table_name='conn_policy_lines_table', exchangeable=True,
        document_profile=MetaDocumentProfile(line_object='conn_policy_line')))

    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    path = db_file.name
    db_file.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=path)
    for statement in _DDL.strip().split(';'):
        if statement.strip():
            adapter.execute(statement)
    adapter.commit()
    try:
        yield IntegrationConnectionService(adapter)
    finally:
        registry._objects = original
        adapter.disconnect()
        try:
            os.unlink(path)
        except OSError:
            pass


def _assert_invalid(svc, policy):
    with pytest.raises(IntegrationConnectionError) as exc:
        svc.create(_payload(inbound_policy=policy))
    assert 'inbound_policy_invalid' in str(exc.value)


def test_unknown_object_is_rejected(service):
    _assert_invalid(service, {'*': {'action': 'accept'},
                              'missing_object': {'action': 'accept'}})


def test_unknown_action_is_rejected(service):
    # S8 起 hold 已纳入闭集（ACTIONS = accept/reject/hold），改用仍未纳入的 ack
    _assert_invalid(service, {'*': {'action': 'ack'}})


def test_missing_wildcard_is_rejected(service):
    _assert_invalid(service, {EXCHANGEABLE: {'action': 'accept'}})


def test_lines_require_without_line_object_is_rejected(service):
    _assert_invalid(service, {
        '*': {'action': 'accept'},
        EXCHANGEABLE: {'action': 'accept', 'lines': 'require'},
    })


def test_valid_policy_is_saved_and_read_back_verbatim(service):
    policy = {
        '*': {'action': 'accept'},
        EXCHANGEABLE_WITH_LINES: {'action': 'accept', 'lines': 'require'},
    }

    created = service.create(_payload(
        inbound_policy=policy,
        exchange_scope=[EXCHANGEABLE_WITH_LINES],
    ))

    stored = json.loads(created['inbound_policy'])
    assert stored == policy, '保存时不得回填 overwrite 等默认值'
    assert json.loads(service.get_by_code('sz01-to-hq')['inbound_policy']) == policy
