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
  8. B2bTransport 全方法 NotImplementedError
"""

import pytest
import yaml
from pathlib import Path

pytestmark = pytest.mark.unit

from meta.core.collaboration_port import (
    BUSINESS_STATES,
    B2bTransport,
    InvalidPayload,
    LocalTransport,
    OutboundDocument,
    UnknownDelivery,
    payload_hash,
)

UID = 'SZ01-PO-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'

SCHEMA_DIR = Path(__file__).resolve().parents[1] / 'schemas'
SCHEMA_PATH = SCHEMA_DIR / 'notification_delivery.yaml'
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
