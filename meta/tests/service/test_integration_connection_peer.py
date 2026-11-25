# -*- coding: utf-8 -*-
"""集成连接：跨实例对端 / 对象范围的写入白名单（S4/S5 补充）

背景：`peer_instance_code` / `exchange_scope` 在 YAML 与 UI 中已声明，
但服务层 `_clean` 曾是白名单式过滤，未放行这两列 → 保存被静默丢弃。
本测试锁定：可写入、规范化、唯一约束映射为 409 语义。
"""

import os
import tempfile

import pytest

from meta.core.sql_adapters import SQLiteAdapter
from meta.services.integration_connection_service import (
    IntegrationConnectionConflict,
    IntegrationConnectionError,
    IntegrationConnectionService,
)

pytestmark = pytest.mark.integration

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
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    path = db_file.name
    db_file.close()
    adapter = SQLiteAdapter()
    adapter.connect(path=path)
    for statement in _DDL.strip().split(';'):
        if statement.strip():
            adapter.execute(statement)
    adapter.commit()
    yield IntegrationConnectionService(adapter), adapter
    adapter.disconnect()
    try:
        os.unlink(path)
    except OSError:
        pass


def test_create_persists_peer_and_scope(service):
    svc, _adapter = service

    created = svc.create(_payload(
        peer_instance_code='hq01',
        exchange_scope=['purchase_order', 'delivery'],
    ))

    assert created['peer_instance_code'] == 'HQ01', '实例码应规范化为大写'
    raw = svc.get_by_code('sz01-to-hq')
    assert '"purchase_order"' in raw['exchange_scope']
    assert [row['code'] for row in svc.list_connections(keyword='hq01')] == [
        'sz01-to-hq'
    ]


def test_peer_instance_code_format_is_validated(service):
    svc, _adapter = service

    with pytest.raises(IntegrationConnectionError):
        svc.create(_payload(peer_instance_code='hq-01'))

    with pytest.raises(IntegrationConnectionError):
        svc.create(_payload(code='conn-2', peer_instance_code='TOOLONG123'))


def test_scope_must_be_json_array(service):
    svc, _adapter = service

    with pytest.raises(IntegrationConnectionError):
        svc.create(_payload(exchange_scope={'not': 'array'}))

    with pytest.raises(IntegrationConnectionError):
        svc.create(_payload(code='conn-2', exchange_scope='[1, 2]'))


def test_duplicate_enabled_peer_conflicts(service):
    svc, _adapter = service
    svc.create(_payload(peer_instance_code='HQ01'))

    with pytest.raises(IntegrationConnectionConflict):
        svc.create(_payload(code='conn-2', peer_instance_code='HQ01'))


def test_partial_update_and_clear_peer(service):
    svc, _adapter = service
    svc.create(_payload(peer_instance_code='HQ01',
                        exchange_scope=['purchase_order']))

    updated = svc.update('sz01-to-hq', {'peer_instance_code': 'HQ02'})
    assert updated['peer_instance_code'] == 'HQ02'

    cleared = svc.update('sz01-to-hq', {'peer_instance_code': '', 'exchange_scope': ''})
    assert cleared['peer_instance_code'] is None
    assert svc.get_by_code('sz01-to-hq')['exchange_scope'] is None
