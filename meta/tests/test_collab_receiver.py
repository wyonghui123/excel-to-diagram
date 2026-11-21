# -*- coding: utf-8 -*-
"""跨实例入站接收端（S5 / AC-11 / AC-12）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md
      §12.12 入站落库 / §12.13 防回环 / §12.14 白名单

用例（spec §13 S5 第 10 行）：
  1. 按 uid 新建落库（租户取自连接上下文）
  2. 同报文重放：值等价不写库、不新增事件
  3. 更新时 immutable 字段跳过
  4. 未知字段 rejected/unknown_field
  5. 行子表 rejected/children_not_supported
  6. state_changed rejected/unsupported_action
  7. uid type_code 与对象不匹配 rejected/uid_type_mismatch
  8. 连接行无 tenant_id rejected/no_tenant_context
"""

import os
import tempfile

import pytest

from meta.core import tenant_sql_guard
from meta.core import uid as uid_module
from meta.core.collab_receiver import ServiceInboundReceiver
from meta.core.collaboration_port import InboundContext, OutboundDocument
from meta.core.models import (
    ActionType,
    ChangeEventConfig,
    ChangeNotificationConfig,
    FieldType,
    MetaAction,
    MetaField,
    MetaObject,
    UIViewConfig,
    registry,
)
from meta.core.models_annotations import SemanticAnnotation
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.table_name_validator import register_table_name
from meta.tests.shared.db_schema import create_audit_logs

pytestmark = pytest.mark.integration

TABLE = 'collab_orders'
OBJECT_TYPE = 'collab_order'
TYPE_CODE = 'CO'
UID = 'SZ01-CO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'
UID_WRONG_TYPE = 'SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'
OTHER_INSTANCE = 'SZ01'

register_table_name(TABLE)

_ORDERS_DDL = """
    CREATE TABLE IF NOT EXISTS collab_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid TEXT,
        tenant_id INTEGER DEFAULT 1,
        order_no TEXT,
        name TEXT,
        status TEXT,
        amount REAL,
        created_at TEXT,
        created_by TEXT,
        updated_at TEXT,
        updated_by TEXT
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


def _snapshot(**overrides):
    data = {
        'id': 99,
        'uid': UID,
        'tenant_id': 9,
        'order_no': 'CO-001',
        'name': '初始名称',
        'status': 'draft',
        'amount': 10.0,
        'created_at': '2026-01-01T00:00:00',
        'created_by': 'remote',
        'updated_at': '2026-01-01T00:00:00',
        'updated_by': 'remote',
    }
    data.update(overrides)
    return data


def _document(action='created', payload=None, uid=UID, message_id='m-1'):
    return OutboundDocument(
        message_id=message_id,
        uid=uid,
        object_type=OBJECT_TYPE,
        doc_version=1,
        action=action,
        payload=payload if payload is not None else _snapshot(uid=uid),
        sender_instance=OTHER_INSTANCE,
    )


def _context(tenant_id=1):
    return InboundContext(
        connection_id=1,
        peer_instance_code=OTHER_INSTANCE,
        tenant_id=tenant_id,
        message_id='m-1',
        sender_instance=OTHER_INSTANCE,
    )


def _register_object():
    meta_object = MetaObject(
        id=OBJECT_TYPE,
        name='协作订单',
        table_name=TABLE,
        ui_view_config=UIViewConfig(
            change_notification=ChangeNotificationConfig(
                enabled=True,
                events=[
                    ChangeEventConfig(
                        type='create', channels=['in_app'],
                        track_fields=['name', 'status', 'amount'],
                        payload=['name', 'status', 'amount'],
                    ),
                    ChangeEventConfig(
                        type='update', channels=['in_app'],
                        track_fields=['name', 'status', 'amount'],
                        payload=['name', 'status', 'amount'],
                    ),
                ],
            )
        ),
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER, db_column='id'),
            MetaField(id='uid', name='uid', field_type=FieldType.STRING, db_column='uid'),
            MetaField(id='tenant_id', name='租户', field_type=FieldType.INTEGER,
                      db_column='tenant_id'),
            MetaField(id='order_no', name='单号', field_type=FieldType.STRING,
                      db_column='order_no',
                      semantics=SemanticAnnotation(immutable=True)),
            MetaField(id='name', name='名称', field_type=FieldType.STRING,
                      db_column='name'),
            MetaField(id='status', name='状态', field_type=FieldType.STRING,
                      db_column='status'),
            MetaField(id='amount', name='金额', field_type=FieldType.FLOAT,
                      db_column='amount'),
            MetaField(id='created_at', name='创建时间', field_type=FieldType.DATETIME,
                      db_column='created_at'),
            MetaField(id='created_by', name='创建人', field_type=FieldType.STRING,
                      db_column='created_by'),
            MetaField(id='updated_at', name='更新时间', field_type=FieldType.DATETIME,
                      db_column='updated_at'),
            MetaField(id='updated_by', name='更新人', field_type=FieldType.STRING,
                      db_column='updated_by'),
        ],
        actions=[
            MetaAction(id='crud_create', name='创建', action_type=ActionType.CRUD,
                       method='POST', path='/api/collab_orders'),
            MetaAction(id='crud_update', name='更新', action_type=ActionType.CRUD,
                       method='PUT', path='/api/collab_orders/{id}'),
        ],
    )
    registry.register(meta_object)


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', OTHER_INSTANCE)
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


@pytest.fixture
def collab_env(monkeypatch):
    """临时库 + 测试对象元数据 + 同步审计路径。"""
    real_registry = dict(uid_module._load_registry())
    real_registry[TABLE] = TYPE_CODE
    monkeypatch.setattr(uid_module, '_registry_cache', real_registry)

    original_objects = dict(registry._objects)
    _register_object()

    from meta.services import async_audit_writer as aaw
    original_audit_ds = aaw.async_audit_writer._ds
    aaw.async_audit_writer.set_data_source(None)

    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_path = db_file.name
    db_file.close()

    adapter = SQLiteAdapter()
    adapter.connect(path=db_path)
    adapter.execute(_ORDERS_DDL)
    adapter.execute(_CHANGE_EVENTS_DDL)
    create_audit_logs(adapter)
    adapter.commit()

    yield adapter, ServiceInboundReceiver(adapter)

    aaw.async_audit_writer.set_data_source(original_audit_ds)
    registry._objects = original_objects
    adapter.disconnect()
    try:
        os.unlink(db_path)
    except OSError:
        pass


def _rows(adapter):
    return adapter.find(TABLE)


def _events(adapter):
    return adapter.find('change_events')


def test_created_upserts_by_uid_with_connection_tenant(collab_env):
    adapter, receiver = collab_env

    result = receiver.receive(_document(), _context(tenant_id=1))

    assert result.business_state == 'accepted'
    rows = _rows(adapter)
    assert len(rows) == 1
    assert rows[0]['uid'] == UID
    assert rows[0]['order_no'] == 'CO-001'
    assert rows[0]['tenant_id'] == 1, '租户必须取自连接行，不接受报文里的 tenant_id'

    events = _events(adapter)
    assert events, '入站写库应产生业务变更事件'
    assert events[0]['origin_instance_code'] == OTHER_INSTANCE


def test_replay_is_idempotent_and_writes_nothing(collab_env):
    adapter, receiver = collab_env
    receiver.receive(_document(), _context())
    events_after_first = len(_events(adapter))

    result = receiver.receive(_document(), _context(tenant_id=1))

    assert result.business_state == 'accepted'
    assert 'idempotent' in result.detail
    assert len(_rows(adapter)) == 1
    assert len(_events(adapter)) == events_after_first


def test_update_skips_immutable_fields(collab_env):
    adapter, receiver = collab_env
    receiver.receive(_document(), _context())

    updated = _snapshot(uid=UID, order_no='CO-HACK', name='改名后')
    result = receiver.receive(
        _document(action='updated', payload=updated, message_id='m-2'), _context()
    )

    assert result.business_state == 'accepted'
    row = _rows(adapter)[0]
    assert row['order_no'] == 'CO-001', 'immutable 字段不得被入站覆盖'
    assert row['name'] == '改名后'


def test_unknown_field_is_rejected(collab_env):
    adapter, receiver = collab_env

    result = receiver.receive(
        _document(payload=_snapshot(uid=UID, mystery=1)), _context()
    )

    assert result.business_state == 'rejected'
    assert result.detail.startswith('unknown_field')
    assert _rows(adapter) == []


def test_child_collection_is_rejected(collab_env):
    adapter, receiver = collab_env

    result = receiver.receive(
        _document(payload=_snapshot(uid=UID, lines=[{'item': 'A'}])), _context()
    )

    assert result.business_state == 'rejected'
    assert result.detail.startswith('children_not_supported')
    assert _rows(adapter) == []


def test_state_changed_action_is_rejected(collab_env):
    adapter, receiver = collab_env

    result = receiver.receive(_document(action='state_changed'), _context())

    assert result.business_state == 'rejected'
    assert result.detail.startswith('unsupported_action')
    assert _rows(adapter) == []


def test_uid_type_code_must_match_object(collab_env):
    adapter, receiver = collab_env

    result = receiver.receive(_document(uid=UID_WRONG_TYPE), _context())

    assert result.business_state == 'rejected'
    assert result.detail.startswith('uid_type_mismatch')
    assert _rows(adapter) == []


def test_missing_tenant_is_rejected(collab_env):
    adapter, receiver = collab_env

    result = receiver.receive(_document(), _context(tenant_id=0))

    assert result.business_state == 'rejected'
    assert result.detail.startswith('no_tenant_context')
    assert _rows(adapter) == []
