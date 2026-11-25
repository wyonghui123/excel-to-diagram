# -*- coding: utf-8 -*-
"""跨实例投递端口契约（S4 / AC-10）

覆盖 spec §13 S4.5 的 8 个用例：
  1. deliver 待发送行 → delivered + accepted
  2. 重复 deliver 同一行 → 不重复投递
  3. receive 同 message_id 两次 → 幂等
  4. 同幂等键不同 payload → disputed
  5. receive 旧 doc_version → accepted 且不采信
  6. payload 不可序列化 → failed，无半状态
  7. uid 格式非法 → failed
  8. B2bTransport 未配置 gate/store 时拒绝；配置后按连接行发 HTTP + HMAC
"""

import pytest
import re
import time
import yaml
from pathlib import Path

pytestmark = pytest.mark.unit

from meta.core.collaboration_port import (
    BUSINESS_ACCEPTED,
    BUSINESS_STATES,
    B2bTransport,
    ConnectionDenied,
    ConnectionGate,
    DeliveryOutcome,
    INSTANCE_HEADER,
    InMemoryReceiver,
    InvalidPayload,
    LocalTransport,
    MESSAGE_ID_HEADER,
    OutboundDocument,
    SIGNATURE_HEADER,
    SendResult,
    SignatureInvalid,
    TIMESTAMP_HEADER,
    TRANSPORT_RECEIVED,
    UnknownDelivery,
    document_to_bytes,
    payload_hash,
    sign_body,
    verify_body,
)

UID = 'SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'
SCHEMA_PATH = SCHEMA_DIR / 'notification_delivery.yaml'
CONNECTION_SCHEMA = SCHEMA_DIR / 'integration_connection.yaml'
GENERATED_SCHEMA = SCHEMA_DIR / 'generated_schema.sql'


def _enum_values(field_id):
    data = yaml.safe_load(SCHEMA_PATH.read_text(encoding='utf-8'))
    field = next(item for item in data['fields'] if item['id'] == field_id)
    return [item['value'] for item in field['enum_values']]


def _document(**overrides):
    data = {
        'message_id': '101',
        'uid': UID,
        'object_type': 'purchase_order',
        'doc_version': 3,
        'action': 'confirm',
        'payload': {'po_no': 'PO-001', 'status': 'confirmed'},
        'sender_instance': 'SZ01',
    }
    data.update(overrides)
    return OutboundDocument(**data)


class FakeStore:
    """以字典模拟投递事实行，避免契约测试依赖 DB。"""

    def __init__(self, delivery, document=None, error=None):
        self.delivery = dict(delivery)
        self.document = document
        self.error = error
        self.updates = []

    def get_delivery(self, delivery_id):
        if self.delivery.get('id') != delivery_id:
            return None
        return dict(self.delivery)

    def update_delivery(self, delivery_id, **fields):
        self.updates.append(fields)
        self.delivery.update(fields)

    def build_document(self, delivery):
        if self.error is not None:
            raise self.error
        return self.document or _document(message_id=str(delivery.get('id')))


def _store(**overrides):
    delivery = {
        'id': 101,
        'status': 'pending',
        'attempts': 0,
        'event_id': 7,
        'message_id': None,
        'business_state': None,
    }
    delivery.update(overrides)
    return FakeStore(delivery)


# ── 1. 正常投递 ──────────────────────────────────────────────────────

def test_deliver_marks_delivered_and_accepted():
    store = _store()
    transport = LocalTransport(store)

    outcome = transport.deliver(101)

    assert outcome.status == 'delivered'
    assert outcome.business_state == 'accepted'
    assert outcome.message_id == '101'
    assert store.delivery['status'] == 'delivered'
    assert store.delivery['payload_hash']
    assert store.delivery['delivered_at']


# ── 2. 重复投递 ──────────────────────────────────────────────────────

def test_second_deliver_is_idempotent():
    store = _store()
    transport = LocalTransport(store)

    transport.deliver(101)
    transport.deliver(101)

    assert len(transport.receiver.received) == 1
    assert len(store.updates) == 1


def test_unknown_delivery_is_rejected():
    transport = LocalTransport(_store())
    with pytest.raises(UnknownDelivery):
        transport.deliver(999)


# ── 3. 传输级幂等（message_id）───────────────────────────────────────

def test_receive_same_message_id_is_idempotent():
    transport = LocalTransport(_store())
    document = _document()

    first = transport.receive(document)
    second = transport.receive(document)

    assert first.business_state == 'accepted'
    assert second.business_state == 'accepted'
    assert len(transport.receiver.received) == 1


# ── 4. 业务幂等冲突 ──────────────────────────────────────────────────

def test_same_key_different_payload_is_disputed():
    transport = LocalTransport(_store())

    transport.receive(_document())
    result = transport.receive(
        _document(message_id='102', payload={'po_no': 'PO-002'})
    )

    assert result.business_state == 'disputed'
    assert len(transport.receiver.received) == 1


# ── 5. 旧版本 ────────────────────────────────────────────────────────

def test_stale_version_accepted_without_side_effect():
    transport = LocalTransport(_store())

    transport.receive(_document(message_id='201', doc_version=5))
    result = transport.receive(_document(message_id='202', doc_version=4))

    assert result.business_state == 'accepted'
    assert 'stale version' in result.detail
    assert len(transport.receiver.received) == 1


# ── 6 / 7. 失败路径 ──────────────────────────────────────────────────

def test_invalid_payload_marks_failed_without_side_effect():
    store = _store()
    store.error = InvalidPayload('payload 不可 JSON 序列化')
    transport = LocalTransport(store)

    outcome = transport.deliver(101)

    assert outcome.status == 'failed'
    assert store.delivery['status'] == 'failed'
    assert store.delivery['last_error']
    assert transport.receiver.received == []


def test_invalid_uid_marks_failed():
    store = _store()
    store.document = _document(uid='bad-uid')
    transport = LocalTransport(store)

    outcome = transport.deliver(101)

    assert outcome.status == 'failed'
    assert 'uid' in outcome.detail
    assert transport.receiver.received == []


# ── 8. B2B 占位 ──────────────────────────────────────────────────────

def test_b2b_transport_is_declared_but_not_implemented():
    transport = B2bTransport()
    with pytest.raises(NotImplementedError):
        transport.deliver(101)
    with pytest.raises(NotImplementedError):
        transport.receive(_document())


# ── 报文哈希 ─────────────────────────────────────────────────────────

def test_payload_hash_is_canonical():
    assert payload_hash({'b': 1, 'a': 2}) == payload_hash({'a': 2, 'b': 1})
    assert len(payload_hash({'a': 1})) == 64
    with pytest.raises(InvalidPayload):
        payload_hash({'bad': object()})


# ── 元数据单一事实门禁 ───────────────────────────────────────────────

def test_business_state_enum_matches_port_constants():
    assert tuple(_enum_values('business_state')) == BUSINESS_STATES


def test_delivery_status_and_business_state_are_disjoint():
    """投递状态机与业务受理结论不得共用词条，否则两套语义互相污染。"""
    assert not (set(_enum_values('status')) & set(_enum_values('business_state')))


def test_generated_snapshot_contains_collaboration_columns():
    sql = GENERATED_SCHEMA.read_text(encoding='utf-8')
    for column in ('message_id', 'payload_hash', 'business_state',
                   'receipt_type', 'receipt_payload', 'signed', 'received_at'):
        assert column in sql
    assert 'uq_delivery_message' in sql
    assert 'idx_delivery_business_state' in sql


# ── 连接级门禁（spec §12.10）────────────────────────────────────────

class FakeConnectionStore:
    def __init__(self, rows):
        self.rows = {row['id']: row for row in rows}

    def get_connection(self, connection_id):
        row = self.rows.get(connection_id)
        return dict(row) if row else None

    def find_connection_by_peer(self, peer_instance_code):
        for row in self.rows.values():
            if (row.get('peer_instance_code') == peer_instance_code
                    and int(row.get('enabled') or 0)):
                return dict(row)
        return None


def _connection(**overrides):
    row = {
        'id': 1,
        'code': 'peer-hq',
        'channel_type': 'rest',
        'direction': 'both',
        'enabled': 1,
        'peer_instance_code': 'HQ01',
        'exchange_scope': None,
        'endpoint': 'https://peer.example/api/collab/inbound',
        'auth_type': 'hmac',
        'secret_ref': 'PEER_HQ_SECRET',
        'timeout_ms': 2000,
        'header_template': None,
    }
    row.update(overrides)
    return row


def _gate(**overrides):
    return ConnectionGate(FakeConnectionStore([_connection(**overrides)]))


def test_gate_allows_configured_peer():
    policy = _gate().authorize_outbound(1, 'purchase_order')
    assert policy.peer_instance_code == 'HQ01'
    assert policy.exchange_scope == ()

    inbound = _gate().authorize_inbound('HQ01', 'purchase_order')
    assert inbound.connection_id == 1


def test_gate_rejects_unknown_connection_and_peer():
    with pytest.raises(ConnectionDenied) as exc:
        _gate().authorize_outbound(999, 'purchase_order')
    assert exc.value.reason == 'unknown_connection'

    with pytest.raises(ConnectionDenied) as exc:
        _gate().authorize_inbound('SH01', 'purchase_order')
    assert exc.value.reason == 'unknown_peer'


def test_gate_rejects_disabled_connection():
    with pytest.raises(ConnectionDenied) as exc:
        _gate(enabled=0).authorize_outbound(1, 'purchase_order')
    assert exc.value.reason == 'disabled'


def test_gate_rejects_wrong_direction():
    with pytest.raises(ConnectionDenied) as exc:
        _gate(direction='inbound').authorize_outbound(1, 'purchase_order')
    assert exc.value.reason == 'direction_denied'

    with pytest.raises(ConnectionDenied) as exc:
        _gate(direction='outbound').authorize_inbound('HQ01', 'purchase_order')
    assert exc.value.reason == 'direction_denied'


def test_gate_rejects_non_cross_instance_connection():
    with pytest.raises(ConnectionDenied) as exc:
        _gate(peer_instance_code=None).authorize_outbound(1, 'purchase_order')
    assert exc.value.reason == 'not_cross_instance'


def test_gate_rejects_object_not_declared_exchangeable():
    with pytest.raises(ConnectionDenied) as exc:
        _gate().authorize_outbound(1, 'purchase_order_line')
    assert exc.value.reason == 'not_exchangeable'


def test_gate_scope_only_narrows():
    with pytest.raises(ConnectionDenied) as exc:
        _gate(exchange_scope='["delivery"]').authorize_outbound(1, 'purchase_order')
    assert exc.value.reason == 'out_of_scope'

    policy = _gate(exchange_scope='["purchase_order"]').authorize_outbound(
        1, 'purchase_order'
    )
    assert policy.exchange_scope == ('purchase_order',)


def test_gate_rejects_invalid_scope_json():
    with pytest.raises(ConnectionDenied) as exc:
        _gate(exchange_scope='{bad').authorize_outbound(1, 'purchase_order')
    assert exc.value.reason == 'invalid_scope'


def test_b2b_transport_delegates_authorization_to_gate():
    transport = B2bTransport(_gate())
    assert transport.authorize_outbound(1, 'purchase_order').peer_instance_code == 'HQ01'
    with pytest.raises(NotImplementedError):
        B2bTransport().authorize_outbound(1, 'purchase_order')


# ── 单一事实门禁：连接方向不新增开关 ─────────────────────────────────

def test_connection_schema_has_no_duplicate_direction_switches():
    data = yaml.safe_load(CONNECTION_SCHEMA.read_text(encoding='utf-8'))
    field_ids = {item['id'] for item in data['fields']}
    assert 'direction' in field_ids
    assert not ({'allow_inbound', 'allow_outbound'} & field_ids)


def test_generated_schema_contains_peer_gate_columns():
    sql = GENERATED_SCHEMA.read_text(encoding='utf-8')
    assert 'peer_instance_code' in sql
    assert 'exchange_scope' in sql
    assert 'uq_integration_connection_peer' in sql


def test_no_hardcoded_instance_code_in_core_modules():
    pattern = re.compile(r"['\"][A-Z]{2,8}[0-9]{2}['\"]")
    core = Path(__file__).resolve().parents[2] / 'core'
    for name in ('collaboration_port.py', 'collab_ref.py'):
        source = (core / name).read_text(encoding='utf-8')
        assert not pattern.search(source), name


# ── B2B HTTP + HMAC（S4.6）──────────────────────────────────────────

def _b2b(store, http_post=None, **connection_overrides):
    return B2bTransport(
        gate=ConnectionGate(FakeConnectionStore([_connection(**connection_overrides)])),
        store=store,
        secret_resolver=lambda ref: 'topsecret' if ref else '',
        http_post=http_post,
    )


def test_sign_and_verify_roundtrip():
    body = b'{"a":1}'
    signature = sign_body('s', '1700000000', body)
    verify_body('s', '1700000000', body, signature, now=1700000000)
    with pytest.raises(SignatureInvalid):
        verify_body('s', '1700000000', b'{"a":2}', signature, now=1700000000)


def test_verify_rejects_stale_timestamp():
    body = b'{}'
    signature = sign_body('s', '1700000000', body)
    with pytest.raises(SignatureInvalid):
        verify_body('s', '1700000000', body, signature, now=1700000000 + 301)


def test_verify_uses_connection_tolerance():
    """[集成运行时] 连接级容差覆盖平台默认 300 秒。"""
    body = b'{}'
    signature = sign_body('s', '1700000000', body)
    verify_body('s', '1700000000', body, signature,
                now=1700000000 + 60, tolerance=120)
    with pytest.raises(SignatureInvalid):
        verify_body('s', '1700000000', body, signature,
                    now=1700000000 + 121, tolerance=120)


def test_verify_tolerance_zero_skips_timestamp_check():
    """容差 0 = 不校验时间戳，但签名仍必须正确。"""
    body = b'{}'
    signature = sign_body('s', '1700000000', body)
    verify_body('s', '1700000000', body, signature,
                now=1700000000 + 99999, tolerance=0)
    with pytest.raises(SignatureInvalid):
        verify_body('s', '1700000000', b'{"x":1}', signature,
                    now=1700000000, tolerance=0)


def test_b2b_deliver_success_signs_body_and_writes_receipt():
    captured = {}

    def http_post(url, body, headers, timeout_s):
        captured.update(url=url, body=body, headers=headers, timeout=timeout_s)
        return 200, b'{"business_state":"accepted","receipt_id":"r-1"}'

    store = _store(connection_id=1)
    outcome = _b2b(store, http_post=http_post).deliver(101)

    assert outcome.status == 'delivered'
    assert outcome.business_state == 'accepted'
    assert captured['url'] == 'https://peer.example/api/collab/inbound'
    assert captured['headers'][MESSAGE_ID_HEADER] == '101'
    assert captured['headers'][SIGNATURE_HEADER].startswith('sha256=')
    verify_body(
        'topsecret',
        captured['headers'][TIMESTAMP_HEADER],
        captured['body'],
        captured['headers'][SIGNATURE_HEADER][len('sha256='):],
    )
    assert store.updates[-1]['status'] == 'delivered'
    assert store.updates[-1]['payload_hash'] == payload_hash(_document().payload)


def test_b2b_deliver_maps_409_to_disputed():
    store = _store(connection_id=1)
    outcome = _b2b(store, http_post=lambda *a: (409, b'{"detail":"dup"}')).deliver(101)
    assert outcome.status == 'delivered'
    assert outcome.business_state == 'disputed'
    assert store.updates[-1]['business_state'] == 'disputed'


def test_b2b_deliver_maps_5xx_to_retryable_failure():
    store = _store(connection_id=1)
    outcome = _b2b(store, http_post=lambda *a: (503, b'')).deliver(101)
    assert outcome.status == 'failed'
    assert store.updates[-1]['status'] == 'failed'


def test_b2b_deliver_maps_4xx_to_dead():
    store = _store(connection_id=1)
    outcome = _b2b(store, http_post=lambda *a: (404, b'')).deliver(101)
    assert outcome.status == 'dead'
    assert outcome.business_state == 'rejected'


def test_b2b_deliver_rejects_object_outside_scope():
    store = _store(connection_id=1)
    outcome = _b2b(
        store, http_post=lambda *a: (200, b''), exchange_scope='["delivery"]'
    ).deliver(101)
    assert outcome.status == 'failed'
    assert 'out_of_scope' in outcome.detail


def test_b2b_deliver_requires_connection_id():
    store = _store()
    outcome = _b2b(store, http_post=lambda *a: (200, b'')).deliver(101)
    assert outcome.status == 'failed'
    assert 'connection_id' in outcome.detail


def test_receive_http_verifies_signature_then_accepts():
    document = _document()
    body = document_to_bytes(document)
    timestamp = str(int(time.time()))
    headers = {
        INSTANCE_HEADER: 'HQ01',
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: 'sha256=' + sign_body('topsecret', timestamp, body),
    }
    transport = B2bTransport(
        gate=ConnectionGate(FakeConnectionStore([_connection()])),
        receiver=InMemoryReceiver(),
        secret_resolver=lambda ref: 'topsecret',
    )
    result = transport.receive_http(body, headers)
    assert result.business_state == 'accepted'

    with pytest.raises(SignatureInvalid):
        transport.receive_http(body + b' ', headers)


def test_receive_http_rejects_unknown_peer():
    document = _document()
    body = document_to_bytes(document)
    timestamp = str(int(time.time()))
    headers = {
        INSTANCE_HEADER: 'XX99',
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: 'sha256=' + sign_body('topsecret', timestamp, body),
    }
    transport = B2bTransport(
        gate=ConnectionGate(FakeConnectionStore([_connection()])),
        receiver=InMemoryReceiver(),
        secret_resolver=lambda ref: 'topsecret',
    )
    with pytest.raises(ConnectionDenied) as exc:
        transport.receive_http(body, headers)
    assert exc.value.reason == 'unknown_peer'


def test_policy_tenant_id_comes_from_connection_row():
    policy = _gate(tenant_id=7).authorize_outbound(1, 'purchase_order')
    assert policy.tenant_id == 7
    assert _gate().authorize_outbound(1, 'purchase_order').tenant_id == 0


def test_receive_http_passes_inbound_context_to_receiver():
    class CapturingReceiver:
        def __init__(self):
            self.context = None

        def receive(self, document, context=None):
            self.context = context
            return SendResult(TRANSPORT_RECEIVED, BUSINESS_ACCEPTED, document.uid)

    receiver = CapturingReceiver()
    document = _document()
    body = document_to_bytes(document)
    timestamp = str(int(time.time()))
    headers = {
        INSTANCE_HEADER: 'HQ01',
        TIMESTAMP_HEADER: timestamp,
        SIGNATURE_HEADER: 'sha256=' + sign_body('topsecret', timestamp, body),
    }
    transport = B2bTransport(
        gate=ConnectionGate(FakeConnectionStore([_connection(tenant_id=5)])),
        receiver=receiver,
        secret_resolver=lambda ref: 'topsecret',
    )
    transport.receive_http(body, headers)

    assert receiver.context.tenant_id == 5
    assert receiver.context.peer_instance_code == 'HQ01'
    assert receiver.context.message_id == document.message_id


def test_webhook_echo_from_peer_is_suppressed():
    dispatcher = _bare_dispatcher(_connection())
    result = dispatcher._route_webhook(
        {'channel': 'webhook'}, {'origin_instance_code': 'HQ01'}, 1
    )
    assert result == 'skipped'
    assert dispatcher._last_error == 'echo_suppressed'


def test_webhook_derived_event_is_not_forwarded_to_other_peer():
    """S6 单跳转发：入站派生事件对任意对端连接都不再转发。"""
    dispatcher = _bare_dispatcher(_connection())
    result = dispatcher._route_webhook(
        {'channel': 'webhook'}, {'origin_instance_code': 'SZ01'}, 1
    )
    assert result == 'skipped'
    assert dispatcher._last_error == 'derived_event_suppressed'


# ── 调度器路由：跨实例连接走 B2B，不走事件 webhook ─────────────────────

def _bare_dispatcher(connection):
    from meta.services.change_event_dispatcher import ChangeEventDispatcher

    dispatcher = ChangeEventDispatcher.__new__(ChangeEventDispatcher)
    dispatcher.ds = object()
    dispatcher._last_error = ''
    dispatcher._permanent = False
    dispatcher._resolve_connection = lambda sub: connection
    return dispatcher


def test_webhook_with_peer_connection_routes_to_b2b(monkeypatch):
    from meta.core import collaboration_port

    captured = {}

    class FakeTransport:
        def deliver(self, delivery_id):
            captured['delivery_id'] = delivery_id
            return DeliveryOutcome('delivered', 'accepted', '101', '')

    monkeypatch.setattr(
        collaboration_port, 'build_b2b_transport',
        lambda ds, receiver=None: FakeTransport(),
    )
    dispatcher = _bare_dispatcher({'peer_instance_code': 'HQ01'})
    assert dispatcher._route_webhook({'connection_id': 1}, {'id': 1}, 101) == 'delivered'
    assert captured['delivery_id'] == 101


def test_webhook_b2b_dead_marks_permanent(monkeypatch):
    from meta.core import collaboration_port

    class FakeTransport:
        def deliver(self, delivery_id):
            return DeliveryOutcome('dead', 'rejected', '101', 'HTTP 404')

    monkeypatch.setattr(
        collaboration_port, 'build_b2b_transport',
        lambda ds, receiver=None: FakeTransport(),
    )
    dispatcher = _bare_dispatcher({'peer_instance_code': 'HQ01'})
    assert dispatcher._route_webhook({}, {}, 101) == 'failed'
    assert dispatcher._permanent is True
    assert 'HTTP 404' in dispatcher._last_error


def test_webhook_b2b_without_delivery_is_skipped():
    dispatcher = _bare_dispatcher({'peer_instance_code': 'HQ01'})
    assert dispatcher._route_webhook({}, {}, None) == 'skipped'
