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
  9. 版本：旧版本 disputed/stale_version，同版本有差异 disputed/version_conflict，
     新版本采信且本地 version == doc_version（AC-15）
"""

import tempfile
from pathlib import Path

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
    MetaDocumentProfile,
    MetaField,
    MetaObject,
    UIViewConfig,
    registry,
)
from meta.core.models_annotations import SemanticAnnotation
from meta.core.table_name_validator import register_table_name
from meta.tests.shared.db_schema import create_audit_logs
from meta.tests.test_db_support import _AdapterCompatConnection, make_ds

pytestmark = pytest.mark.integration

TABLE = 'collab_orders'
OBJECT_TYPE = 'collab_order'
TYPE_CODE = 'CO'
UID = 'SZ01-CO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'
UID_WRONG_TYPE = 'SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'
OTHER_INSTANCE = 'SZ01'

VERSIONED_TABLE = 'collab_versioned_orders'
VERSIONED_OBJECT = 'collab_versioned_order'
VERSIONED_TYPE_CODE = 'CV'
VERSIONED_UID = 'SZ01-CV-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'

DOC_TABLE = 'collab_doc_orders'
DOC_LINE_TABLE = 'collab_doc_order_lines'
DOC_OBJECT = 'collab_doc_order'
DOC_LINE_OBJECT = 'collab_doc_order_line'
DOC_TYPE_CODE = 'CD'
DOC_UID = 'SZ01-CD-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'

register_table_name(TABLE)
register_table_name(VERSIONED_TABLE)
register_table_name(DOC_TABLE)
register_table_name(DOC_LINE_TABLE)

_ORDERS_DDL = """
    CREATE TABLE IF NOT EXISTS collab_orders (
        id INTEGER PRIMARY KEY,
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
        id INTEGER PRIMARY KEY,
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

_VERSIONED_DDL = """
    CREATE TABLE IF NOT EXISTS collab_versioned_orders (
        id INTEGER PRIMARY KEY,
        uid TEXT,
        tenant_id INTEGER DEFAULT 1,
        order_no TEXT,
        name TEXT,
        status TEXT,
        amount REAL,
        version INTEGER NOT NULL DEFAULT 0,
        created_at TEXT,
        created_by TEXT,
        updated_at TEXT,
        updated_by TEXT
    )
"""

_DOC_DDL = """
    CREATE TABLE IF NOT EXISTS collab_doc_orders (
        id INTEGER PRIMARY KEY,
        uid TEXT,
        tenant_id INTEGER DEFAULT 1,
        order_no TEXT,
        name TEXT,
        status TEXT,
        created_at TEXT,
        created_by TEXT,
        updated_at TEXT,
        updated_by TEXT
    );
    CREATE TABLE IF NOT EXISTS collab_doc_order_lines (
        id INTEGER PRIMARY KEY,
        tenant_id INTEGER DEFAULT 1,
        order_id INTEGER,
        line_no INTEGER,
        item_name TEXT,
        qty REAL,
        created_at TEXT,
        created_by TEXT,
        updated_at TEXT,
        updated_by TEXT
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


def _register_versioned_object():
    """带 document.version_field 的对象：用于 AC-15 版本语义。"""
    meta_object = MetaObject(
        id=VERSIONED_OBJECT,
        name='协作订单（带版本）',
        table_name=VERSIONED_TABLE,
        document_profile=MetaDocumentProfile(
            number_field='order_no', version_field='version'),
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER, db_column='id'),
            MetaField(id='uid', name='uid', field_type=FieldType.STRING, db_column='uid'),
            MetaField(id='tenant_id', name='租户', field_type=FieldType.INTEGER,
                      db_column='tenant_id'),
            MetaField(id='order_no', name='单号', field_type=FieldType.STRING,
                      db_column='order_no'),
            MetaField(id='name', name='名称', field_type=FieldType.STRING,
                      db_column='name'),
            MetaField(id='status', name='状态', field_type=FieldType.STRING,
                      db_column='status'),
            MetaField(id='amount', name='金额', field_type=FieldType.FLOAT,
                      db_column='amount'),
            MetaField(id='version', name='数据版本', field_type=FieldType.INTEGER,
                      db_column='version'),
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
                       method='POST', path='/api/collab_versioned_orders'),
            MetaAction(id='crud_update', name='更新', action_type=ActionType.CRUD,
                       method='PUT', path='/api/collab_versioned_orders/{id}'),
        ],
    )
    registry.register(meta_object)


def _register_doc_objects():
    """头 + 行子表对象：document.line_object 声明齐全。"""
    registry.register(MetaObject(
        id=DOC_OBJECT,
        name='协作单据头',
        table_name=DOC_TABLE,
        document_profile=MetaDocumentProfile(
            number_field='order_no',
            line_object=DOC_LINE_OBJECT,
            line_parent_field='order_id',
            line_sequence_field='line_no',
        ),
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id'),
            MetaField(id='uid', name='uid', field_type=FieldType.STRING,
                      db_column='uid'),
            MetaField(id='tenant_id', name='租户', field_type=FieldType.INTEGER,
                      db_column='tenant_id'),
            MetaField(id='order_no', name='单号', field_type=FieldType.STRING,
                      db_column='order_no'),
            MetaField(id='name', name='名称', field_type=FieldType.STRING,
                      db_column='name'),
            MetaField(id='status', name='状态', field_type=FieldType.STRING,
                      db_column='status'),
            MetaField(id='created_at', name='创建时间',
                      field_type=FieldType.DATETIME, db_column='created_at'),
            MetaField(id='created_by', name='创建人', field_type=FieldType.STRING,
                      db_column='created_by'),
            MetaField(id='updated_at', name='更新时间',
                      field_type=FieldType.DATETIME, db_column='updated_at'),
            MetaField(id='updated_by', name='更新人', field_type=FieldType.STRING,
                      db_column='updated_by'),
        ],
        actions=[
            MetaAction(id='crud_create', name='创建', action_type=ActionType.CRUD,
                       method='POST', path='/api/collab_doc_orders'),
            MetaAction(id='crud_update', name='更新', action_type=ActionType.CRUD,
                       method='PUT', path='/api/collab_doc_orders/{id}'),
        ],
    ))
    registry.register(MetaObject(
        id=DOC_LINE_OBJECT,
        name='协作单据行',
        table_name=DOC_LINE_TABLE,
        fields=[
            MetaField(id='id', name='ID', field_type=FieldType.INTEGER,
                      db_column='id'),
            MetaField(id='tenant_id', name='租户', field_type=FieldType.INTEGER,
                      db_column='tenant_id'),
            MetaField(id='order_id', name='父单ID',
                      field_type=FieldType.INTEGER, db_column='order_id',
                      semantics=SemanticAnnotation(parent_key=True)),
            MetaField(id='line_no', name='行号', field_type=FieldType.INTEGER,
                      db_column='line_no'),
            MetaField(id='item_name', name='物料', field_type=FieldType.STRING,
                      db_column='item_name'),
            MetaField(id='qty', name='数量', field_type=FieldType.FLOAT,
                      db_column='qty'),
            MetaField(id='created_at', name='创建时间',
                      field_type=FieldType.DATETIME, db_column='created_at'),
            MetaField(id='created_by', name='创建人', field_type=FieldType.STRING,
                      db_column='created_by'),
            MetaField(id='updated_at', name='更新时间',
                      field_type=FieldType.DATETIME, db_column='updated_at'),
            MetaField(id='updated_by', name='更新人', field_type=FieldType.STRING,
                      db_column='updated_by'),
        ],
        actions=[
            MetaAction(id='crud_create', name='创建', action_type=ActionType.CRUD,
                       method='POST', path='/api/collab_doc_order_lines'),
            MetaAction(id='crud_update', name='更新', action_type=ActionType.CRUD,
                       method='PUT', path='/api/collab_doc_order_lines/{id}'),
        ],
    ))


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', OTHER_INSTANCE)
    tenant_sql_guard.reset_tenant_column_cache()
    yield
    tenant_sql_guard.reset_tenant_column_cache()


@pytest.fixture
def collab_env(monkeypatch):
    """临时库 + 测试对象元数据 + 同步审计路径。"""
    yield from _build_env(
        monkeypatch, TABLE, TYPE_CODE, _register_object, _ORDERS_DDL)


@pytest.fixture
def versioned_env(monkeypatch):
    """带 version 列的临时库（AC-15 版本语义）。"""
    yield from _build_env(
        monkeypatch, VERSIONED_TABLE, VERSIONED_TYPE_CODE,
        _register_versioned_object, _VERSIONED_DDL)


@pytest.fixture
def lines_env(monkeypatch):
    """头 + 行子表的临时库（AC-14 行同步）。"""
    yield from _build_env(
        monkeypatch, DOC_TABLE, DOC_TYPE_CODE,
        _register_doc_objects, _DOC_DDL)


def _build_env(monkeypatch, table_name, type_code, register_fn, ddl):
    real_registry = dict(uid_module._load_registry())
    real_registry[table_name] = type_code
    monkeypatch.setattr(uid_module, '_registry_cache', real_registry)

    original_objects = dict(registry._objects)
    register_fn()

    from meta.services import async_audit_writer as aaw
    original_audit_ds = aaw.async_audit_writer._ds
    aaw.async_audit_writer.set_data_source(None)

    tmp_dir = Path(tempfile.mkdtemp(prefix='p2_collab_'))
    ds = make_ds(tmp_dir, 'collab_receiver.db')
    ddl_conn = _AdapterCompatConnection(ds)
    for statement in ddl.split(';'):
        if statement.strip():
            ddl_conn.execute(statement)
    ddl_conn.execute(_CHANGE_EVENTS_DDL)
    create_audit_logs(ddl_conn)
    ddl_conn.commit()

    try:
        yield ds, ServiceInboundReceiver(ds)
    finally:
        aaw.async_audit_writer.set_data_source(original_audit_ds)
        registry._objects = original_objects
        disconnect = getattr(ds, 'disconnect', None)
        if callable(disconnect):
            disconnect()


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


# ── AC-15 版本语义（document.version_field = version） ──────────────────

def _versioned_document(action='created', doc_version=3, payload=None,
                        message_id='v-1'):
    data = {
        'uid': VERSIONED_UID,
        'tenant_id': 9,
        'order_no': 'CV-001',
        'name': '初始名称',
        'status': 'draft',
        'amount': 10.0,
    }
    data.update(payload or {})
    return OutboundDocument(
        message_id=message_id,
        uid=VERSIONED_UID,
        object_type=VERSIONED_OBJECT,
        doc_version=doc_version,
        action=action,
        payload=data,
        sender_instance=OTHER_INSTANCE,
    )


def _versioned_rows(adapter):
    return adapter.find(VERSIONED_TABLE)


def test_inbound_create_writes_doc_version(versioned_env):
    adapter, receiver = versioned_env

    result = receiver.receive(_versioned_document(doc_version=3), _context())

    assert result.business_state == 'accepted'
    row = _versioned_rows(adapter)[0]
    assert row['version'] == 3, '新建按报文 doc_version 落 version'


def test_stale_version_is_disputed_and_not_written(versioned_env):
    adapter, receiver = versioned_env
    receiver.receive(_versioned_document(doc_version=3), _context())

    result = receiver.receive(
        _versioned_document(
            action='updated', doc_version=2, message_id='v-2',
            payload={'name': '旧版本改名', 'version': 99}),
        _context(),
    )

    assert result.business_state == 'disputed'
    assert result.detail.startswith('stale_version')
    row = _versioned_rows(adapter)[0]
    assert row['name'] == '初始名称'
    assert row['version'] == 3, '报文 version 字段不得直接落库'


def test_same_version_with_changes_is_conflict(versioned_env):
    adapter, receiver = versioned_env
    receiver.receive(_versioned_document(doc_version=3), _context())

    result = receiver.receive(
        _versioned_document(
            action='updated', doc_version=3, message_id='v-2',
            payload={'name': '同版本改名'}),
        _context(),
    )

    assert result.business_state == 'disputed'
    assert result.detail.startswith('version_conflict')
    row = _versioned_rows(adapter)[0]
    assert row['name'] == '初始名称'
    assert row['version'] == 3


def test_local_update_bumps_version_once(versioned_env):
    """§12.17 自增：本地更新 +1；显式给值按给定值写。"""
    adapter, receiver = versioned_env
    receiver.receive(_versioned_document(doc_version=3), _context())
    row = _versioned_rows(adapter)[0]

    adapter.update(VERSIONED_TABLE, row['id'], {'name': '本地改名'})
    assert _versioned_rows(adapter)[0]['version'] == 4

    adapter.update(VERSIONED_TABLE, row['id'], {'name': '显式版本', 'version': 9})
    assert _versioned_rows(adapter)[0]['version'] == 9


def test_newer_version_is_accepted_and_persisted(versioned_env):
    adapter, receiver = versioned_env
    receiver.receive(_versioned_document(doc_version=3), _context())

    result = receiver.receive(
        _versioned_document(
            action='updated', doc_version=4, message_id='v-2',
            payload={'name': '新版本改名'}),
        _context(),
    )

    assert result.business_state == 'accepted', result.detail
    row = _versioned_rows(adapter)[0]
    assert row['name'] == '新版本改名'
    assert row['version'] == 4, '采信写入后本地 version 应等于 doc_version（不二次 +1）'


# ── AC-14 行子表同步 ───────────────────────────────────────────────────

def _doc_document(lines=None, action='created', message_id='d-1'):
    data = {
        'uid': DOC_UID,
        'tenant_id': 9,
        'order_no': 'CD-001',
        'name': '协作头',
        'status': 'draft',
    }
    if lines is not None:
        data['lines'] = lines
    return OutboundDocument(
        message_id=message_id,
        uid=DOC_UID,
        object_type=DOC_OBJECT,
        doc_version=1,
        action=action,
        payload=data,
        sender_instance=OTHER_INSTANCE,
    )


def _line(no, name='物料', qty=1.0, parent_id=9999):
    return {'order_id': parent_id, 'line_no': no, 'item_name': name, 'qty': qty}


def _doc_lines(adapter):
    """按 line_no 排序返回行（PG 不保证物理顺序，断言需显式定序）。"""
    rows = adapter.find(DOC_LINE_TABLE)
    return sorted(rows, key=lambda row: row.get('line_no') or 0)


def test_create_syncs_lines_with_local_parent_id(lines_env):
    adapter, receiver = lines_env

    result = receiver.receive(
        _doc_document([_line(1, 'A', 1.0), _line(2, 'B', 2.0)]), _context())

    assert result.business_state == 'accepted', result.detail
    header = adapter.find(DOC_TABLE)[0]
    rows = _doc_lines(adapter)
    assert [row['line_no'] for row in rows] == [1, 2]
    assert {row['order_id'] for row in rows} == {header['id']}
    assert [row['item_name'] for row in rows] == ['A', 'B']


def test_replay_lines_is_idempotent(lines_env):
    adapter, receiver = lines_env
    document = _doc_document([_line(1, 'A', 1.0), _line(2, 'B', 2.0)])
    receiver.receive(document, _context())

    result = receiver.receive(document, _context())

    assert result.business_state == 'accepted', result.detail
    assert len(_doc_lines(adapter)) == 2


def test_updated_line_is_matched_by_line_no(lines_env):
    adapter, receiver = lines_env
    receiver.receive(
        _doc_document([_line(1, 'A', 1.0), _line(2, 'B', 2.0)]), _context())

    result = receiver.receive(
        _doc_document([_line(1, 'A', 5.0), _line(2, 'B', 2.0)],
                      action='updated', message_id='d-2'),
        _context(),
    )

    assert result.business_state == 'accepted', result.detail
    rows = _doc_lines(adapter)
    assert len(rows) == 2, '按 (父 uid, line_no) 命中，不新增行'
    assert [row['qty'] for row in rows] == [5.0, 2.0]


def test_line_without_key_is_rejected_before_header_write(lines_env):
    adapter, receiver = lines_env
    broken = _line(1)
    broken.pop('line_no')

    result = receiver.receive(_doc_document([broken]), _context())

    assert result.business_state == 'rejected'
    assert result.detail.startswith('line_key_missing')
    assert adapter.find(DOC_TABLE) == [], '校验失败不得写入头部'


def test_duplicate_line_key_is_disputed(lines_env):
    adapter, receiver = lines_env

    result = receiver.receive(
        _doc_document([_line(1, 'A'), _line(1, 'B')]), _context())

    assert result.business_state == 'disputed'
    assert result.detail.startswith('line_ambiguous')
    assert adapter.find(DOC_TABLE) == []
    assert _doc_lines(adapter) == []


def test_build_document_includes_ordered_lines(lines_env):
    """出站报文带全量行快照，按 line_sequence_field 排序。"""
    from meta.core.collaboration_port import SQLDeliveryStore

    adapter, receiver = lines_env
    receiver.receive(
        _doc_document([_line(2, 'B', 2.0), _line(1, 'A', 1.0)]), _context())
    header = adapter.find(DOC_TABLE)[0]
    adapter.insert('change_events', {
        'object_type': DOC_OBJECT,
        'object_id': header['id'],
        'event_type': 'updated',
    })
    event_id = adapter.find('change_events')[-1]['id']

    document = SQLDeliveryStore(adapter).build_document(
        {'id': 77, 'event_id': event_id})

    assert document is not None
    assert [line['line_no'] for line in document.payload['lines']] == [1, 2]
    assert document.payload['lines'][0]['item_name'] == 'A'


# ── S7.A 连接级入站协议参数（AC-17 / AC-18）─────────────────────────────

_CONNECTION_DDL = """
    CREATE TABLE IF NOT EXISTS integration_connection (
        id INTEGER PRIMARY KEY,
        inbound_policy TEXT
    )
"""


def _set_policy(adapter, policy):
    """给连接行（id=1）写入 inbound_policy；空表首次插入即 id=1。"""
    import json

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


def test_policy_reject_writes_nothing(collab_env):
    adapter, receiver = collab_env
    _set_policy(adapter, {'*': {'action': 'reject'}})

    result = receiver.receive(_document(), _context())

    assert result.business_state == 'rejected'
    assert result.detail.startswith('policy_reject')
    assert _rows(adapter) == []


def test_policy_overwrite_false_disputes_existing(collab_env):
    adapter, receiver = collab_env
    assert receiver.receive(_document(), _context()).business_state == 'accepted'
    _set_policy(adapter, {'*': {'action': 'accept', 'overwrite': False}})

    result = receiver.receive(
        _document(action='updated', payload=_snapshot(name='改后')), _context())

    assert result.business_state == 'disputed'
    assert result.detail.startswith('exists')
    assert _rows(adapter)[0]['name'] == '初始名称', 'overwrite=false 不得更新头部'


def test_policy_lines_require_rejects_missing(lines_env):
    adapter, receiver = lines_env
    _set_policy(adapter, {
        '*': {'action': 'accept'},
        DOC_OBJECT: {'action': 'accept', 'lines': 'require'},
    })

    result = receiver.receive(_doc_document(), _context())

    assert result.business_state == 'rejected'
    assert result.detail.startswith('children_missing')
    assert adapter.find(DOC_TABLE) == []


def test_policy_lines_forbid_rejects_present(lines_env):
    adapter, receiver = lines_env
    _set_policy(adapter, {
        '*': {'action': 'accept'},
        DOC_OBJECT: {'action': 'accept', 'lines': 'forbid'},
    })

    result = receiver.receive(_doc_document([_line(1)]), _context())

    assert result.business_state == 'rejected'
    assert result.detail.startswith('children_not_supported')
    assert adapter.find(DOC_TABLE) == []
    assert _doc_lines(adapter) == []


# ── S7.B 受理异常事件（AC-19）──────────────────────────────────────────

def test_exception_event_written_once_per_key(collab_env):
    import json

    adapter, receiver = collab_env
    _set_policy(adapter, {'*': {'action': 'reject'}})

    first = receiver.receive(_document(), _context())
    second = receiver.receive(_document(), _context())

    assert first.business_state == 'rejected'
    assert second.business_state == 'rejected'
    exceptions = [
        row for row in _events(adapter)
        if row['event_type'] == 'collab.inbound_exception'
    ]
    assert len(exceptions) == 1, '同 (uid, doc_version, reason) 7 天内只写 1 条'
    payload = json.loads(exceptions[0]['payload'])
    assert payload['uid'] == UID
    assert payload['reason'] == 'policy_reject'
    assert payload['business_state'] == 'rejected'
    assert payload['doc_version'] == 1
    assert payload['connection_id'] == 1
    assert exceptions[0]['origin_instance_code'] == OTHER_INSTANCE


def test_exception_event_name_is_registered():
    from meta.core import event_names
    from meta.core.change_event_types import (
        CANONICAL_EVENT_TYPES,
        EVENT_TYPE_LABELS,
    )

    assert event_names.COLLAB_INBOUND_EXCEPTION == 'collab.inbound_exception'
    assert event_names.is_known_event('collab.inbound_exception')
    assert 'collab.inbound_exception' in EVENT_TYPE_LABELS
    assert 'collab.inbound_exception' not in CANONICAL_EVENT_TYPES



# --- P2 PG 兼容（批 72）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
