# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 暂存表 DDL / PRAGMA / sqlite_master 经 new_compat_conn 翻译，双后端已验证。
# ALLOW_RAW_SQL: 迁移 v345 验收查询索引需读取 sqlite_master（compat 层翻译）。
"""跨实例入站暂存（S8-P0 / AC-31～AC-35）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-w1-inbound-hold-2026-11-22.md §4

用例:
  1. action=hold：不写业务表、不发事件，暂存行 holding（同消息二次入站不新增）
  2. 同消息 ID 报文不同 → disputed/replay_conflict，不覆盖暂存
  3. replay：业务表落库 + replayed；重复 replay 幂等
  4. discard：终态且不写业务表；重复 discard 幂等
  5. expire：holding → expired，仅 1 条 collab.inbound_exception(hold_expired)
  6. 保存期策略：action=hold 通过校验
"""

import json

import pytest

from meta.core import collab_hold, collab_policy
from meta.core import tenant_sql_guard
from meta.core import uid as uid_module
from meta.core.collab_receiver import ServiceInboundReceiver
from meta.core.collaboration_port import InboundContext, OutboundDocument
from meta.core.models import (
    ActionType,
    FieldType,
    MetaAction,
    MetaField,
    MetaObject,
    registry,
)
from meta.core.table_name_validator import register_table_name
from meta.tests.shared.db_schema import create_audit_logs
from meta.tests.test_db_support import new_compat_conn

pytestmark = pytest.mark.integration

TABLE = 'collab_hold_orders'
OBJECT_TYPE = 'collab_hold_order'
TYPE_CODE = 'CH'
UID = 'SZ01-CH-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'
OTHER_INSTANCE = 'SZ01'

register_table_name(TABLE)

_ORDERS_DDL = """
    CREATE TABLE IF NOT EXISTS collab_hold_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT,
        tenant_id INTEGER DEFAULT 1,
        order_no TEXT,
        name TEXT,
        status TEXT,
        created_at TEXT,
        created_by TEXT,
        updated_at TEXT,
        updated_by TEXT
    )
"""

_HOLD_DDL = """
    CREATE TABLE IF NOT EXISTS collab_inbound_hold (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        connection_id INTEGER,
        peer_message_id VARCHAR(128),
        uid VARCHAR(40),
        object_type VARCHAR(64),
        doc_version INTEGER DEFAULT 0,
        payload TEXT,
        payload_hash VARCHAR(64),
        status VARCHAR(20) NOT NULL DEFAULT 'holding',
        reason VARCHAR(200),
        received_at DATETIME,
        expires_at DATETIME,
        replayed_at DATETIME,
        last_error TEXT,
        created_at DATETIME NOT NULL,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
"""

_CONNECTION_DDL = """
    CREATE TABLE IF NOT EXISTS integration_connection (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inbound_policy TEXT
    )
"""

_CHANGE_EVENTS_DDL = """
    CREATE TABLE IF NOT EXISTS change_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        object_type TEXT NOT NULL,
        object_id INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        changed_fields TEXT,
        old_values TEXT,
        new_values TEXT,
        payload TEXT,
        channels TEXT,
        status TEXT NOT NULL DEFAULT 'pending',
        retry_count INTEGER DEFAULT 0,
        created_at TEXT,
        delivered_at TEXT,
        audit_log_id INTEGER,
        origin_instance_code TEXT,
        retention_until TEXT
    )
"""


def _register_object():
    registry.register(MetaObject(
        id=OBJECT_TYPE,
        name='暂存测试订单',
        table_name=TABLE,
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id'),
            MetaField(id='uid', name='uid', field_type=FieldType.STRING,
                      db_column='uid'),
            MetaField(id='tenant_id', name='租户', field_type=FieldType.INTEGER,
                      db_column='tenant_id'),
            MetaField(id='order_no', name='单号',
                      field_type=FieldType.STRING, db_column='order_no'),
            MetaField(id='name', name='名称',
                      field_type=FieldType.STRING, db_column='name'),
            MetaField(id='status', name='状态',
                      field_type=FieldType.STRING, db_column='status'),
            MetaField(id='created_at', name='创建时间',
                      field_type=FieldType.DATETIME, db_column='created_at'),
            MetaField(id='created_by', name='创建人',
                      field_type=FieldType.STRING, db_column='created_by'),
            MetaField(id='updated_at', name='更新时间',
                      field_type=FieldType.DATETIME, db_column='updated_at'),
            MetaField(id='updated_by', name='更新人',
                      field_type=FieldType.STRING, db_column='updated_by'),
        ],
        actions=[
            MetaAction(id='crud_create', name='创建', action_type=ActionType.CRUD,
                       method='POST', path='/api/collab_hold_orders'),
            MetaAction(id='crud_update', name='更新', action_type=ActionType.CRUD,
                       method='PUT', path='/api/collab_hold_orders/{id}'),
        ],
    ))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', OTHER_INSTANCE)
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


@pytest.fixture
def hold_env(monkeypatch, tmp_path):
    real_registry = dict(uid_module._load_registry())
    real_registry[TABLE] = TYPE_CODE
    monkeypatch.setattr(uid_module, '_registry_cache', real_registry)

    original_objects = dict(registry._objects)
    _register_object()

    from meta.services import async_audit_writer as aaw
    original_audit_ds = aaw.async_audit_writer._ds
    aaw.async_audit_writer.set_data_source(None)

    adapter = new_compat_conn('collab_hold.db', tmp_path=tmp_path)
    for statement in (_ORDERS_DDL, _HOLD_DDL, _CONNECTION_DDL,
                      _CHANGE_EVENTS_DDL):
        adapter.execute(statement)
    create_audit_logs(adapter)
    adapter.commit()

    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield adapter, ServiceInboundReceiver(adapter)
    finally:
        aaw.async_audit_writer.set_data_source(original_audit_ds)
        registry._objects = original_objects
        adapter.close()


def _context(message_id='MSG-1'):
    return InboundContext(
        connection_id=1, tenant_id=1, message_id=message_id)


def _document(action='created', payload=None, message_id='MSG-1'):
    return OutboundDocument(
        message_id=message_id,
        uid=UID,
        object_type=OBJECT_TYPE,
        doc_version=1,
        action=action,
        payload=payload or {
            'order_no': 'SO-1', 'name': '原名称', 'status': 'draft'},
    )


def _set_policy(adapter, policy):
    adapter.execute(_CONNECTION_DDL)
    value = policy if isinstance(policy, str) else json.dumps(
        policy, ensure_ascii=False)
    existing = adapter.find(
        'integration_connection', filters={'id': 1}, limit=1)
    if existing:
        adapter.update('integration_connection', 1, {'inbound_policy': value})
    else:
        adapter.insert('integration_connection', {'inbound_policy': value})
    adapter.commit()


def _holds(adapter):
    return adapter.find(collab_hold.TABLE, order_by='id ASC') or []


def test_hold_stores_without_business_write(hold_env):
    adapter, receiver = hold_env
    _set_policy(adapter, {'*': {'action': 'hold'}})

    result = receiver.receive(_document(), _context())

    assert result.business_state == 'in_progress'
    assert result.detail.startswith('held')
    assert adapter.find(TABLE) == []
    assert adapter.find('change_events') == []

    rows = _holds(adapter)
    assert len(rows) == 1
    assert rows[0]['status'] == 'holding'
    assert rows[0]['uid'] == UID
    assert rows[0]['reason'] == 'policy_hold'
    assert rows[0]['payload_hash'] == collab_hold.payload_hash(
        json.loads(rows[0]['payload']))

    # 同报文二次入站：不新增暂存行
    again = receiver.receive(_document(), _context())
    assert again.business_state == 'in_progress'
    assert len(_holds(adapter)) == 1


def test_hold_same_message_different_payload_conflicts(hold_env):
    adapter, receiver = hold_env
    _set_policy(adapter, {'*': {'action': 'hold'}})
    receiver.receive(_document(), _context())

    result = receiver.receive(
        _document(payload={'order_no': 'SO-1', 'name': '改后', 'status': 'draft'}),
        _context())

    assert result.business_state == 'disputed'
    assert result.detail.startswith('replay_conflict')
    assert len(_holds(adapter)) == 1


def test_replay_persists_and_is_idempotent(hold_env):
    adapter, receiver = hold_env
    _set_policy(adapter, {'*': {'action': 'hold'}})
    receiver.receive(_document(), _context())
    hold_id = _holds(adapter)[0]['id']

    first = collab_hold.replay(adapter, hold_id, receiver)
    assert first['ok'] is True
    assert first['status'] == 'replayed'
    assert [row['order_no'] for row in adapter.find(TABLE)] == ['SO-1']
    assert _holds(adapter)[0]['status'] == 'replayed'
    assert _holds(adapter)[0]['replayed_at']

    second = collab_hold.replay(adapter, hold_id, receiver)
    assert second['idempotent'] is True
    assert second['status'] == 'replayed'
    assert len(adapter.find(TABLE)) == 1


def test_discard_is_terminal_and_idempotent(hold_env):
    adapter, receiver = hold_env
    _set_policy(adapter, {'*': {'action': 'hold'}})
    receiver.receive(_document(), _context())
    hold_id = _holds(adapter)[0]['id']

    first = collab_hold.discard(adapter, hold_id)
    assert first['ok'] is True
    assert first['status'] == 'discarded'
    assert adapter.find(TABLE) == []
    assert _holds(adapter)[0]['status'] == 'discarded'

    second = collab_hold.discard(adapter, hold_id)
    assert second['idempotent'] is True


def test_expire_writes_one_exception_event(hold_env):
    adapter, receiver = hold_env
    _set_policy(adapter, {'*': {'action': 'hold'}})
    receiver.receive(_document(), _context())
    hold_id = _holds(adapter)[0]['id']
    adapter.update(collab_hold.TABLE, hold_id,
                   {'expires_at': '2000-01-01 00:00:00'})
    adapter.commit()

    first = collab_hold.expire(adapter)
    assert first['expired'] == 1
    assert _holds(adapter)[0]['status'] == 'expired'

    events = adapter.find(
        'change_events', filters={'event_type': 'collab.inbound_exception'})
    assert len(events) == 1
    assert json.loads(events[0]['payload'])['reason'] == 'hold_expired'

    # 再次扫描：不重复过期、不重复写事件
    second = collab_hold.expire(adapter)
    assert second['expired'] == 0
    assert len(adapter.find(
        'change_events', filters={'event_type': 'collab.inbound_exception'})) == 1


def test_policy_validate_accepts_hold():
    parsed = collab_policy.validate({'*': {'action': 'hold'}})
    assert parsed == {'*': {'action': 'hold'}}

    with pytest.raises(collab_policy.InboundPolicyError):
        collab_policy.validate({'*': {'action': 'defer'}})


def test_migration_v345_is_idempotent_and_verified(tmp_path):
    import importlib

    migration = importlib.import_module('meta.migrations.v345__inbound_hold')
    conn = new_compat_conn('hold.db', tmp_path=tmp_path)
    try:
        assert migration.migrate_conn(conn) is True
        conn.commit()
        assert migration.migrate_conn(conn) is True
        conn.commit()
        assert migration.verify_conn(conn) is True

        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(collab_inbound_hold)')}
        assert {'connection_id', 'peer_message_id', 'uid', 'object_type',
                'doc_version', 'payload', 'payload_hash', 'status', 'reason',
                'received_at', 'expires_at', 'replayed_at', 'last_error',
                'tenant_id'} <= columns
        indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        assert {'uq_inbound_hold_message', 'idx_inbound_hold_expiry',
                'idx_inbound_hold_uid_version'} <= indexes
    finally:
        conn.close()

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
