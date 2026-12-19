# -*- coding: utf-8 -*-
"""CD-1 转单共用助手测试：取号 / 写边委托 / 余量扣减。"""
import pytest

from meta.core.doc_flow_conversion import (
    ConversionQtyError, OpenQuantity, allocate_conversion_number,
    open_quantity, resolve_quantity, write_conversion_edge,
)
from meta.services.document_number_service import DocumentNumberError

pytestmark = pytest.mark.unit


class _FakeDS:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))
        return self

    def fetchall(self):
        return self.rows


def test_open_quantity_uses_shared_pool_scalar():
    ds = _FakeDS([(4.0,)])
    state = open_quantity(
        ds, source_bo='sales_order_line', source_id=7,
        source_item='10', source_qty=10, pool='qty')
    assert state == OpenQuantity(source_qty=10.0, consumed_qty=4.0,
                                 open_qty=6.0)
    _sql, params = ds.calls[0]
    assert params == ('sales_order_line', '7', '10', 'qty')


def test_resolve_quantity_defaults_and_rejects_overflow():
    state = OpenQuantity(source_qty=10.0, consumed_qty=4.0, open_qty=6.0)
    assert resolve_quantity(state, None, source_id=7) == 6.0
    assert resolve_quantity(state, 5.5, source_id=7) == 5.5
    with pytest.raises(ConversionQtyError) as overflow:
        resolve_quantity(state, 6.5, source_id=7, source_item='10')
    assert overflow.value.code == 'DOC_FLOW_QTY_EXCEEDED'
    assert overflow.value.status == 409
    assert overflow.value.details['open_qty'] == 6.0
    assert overflow.value.details['requested'] == 6.5

    closed = OpenQuantity(source_qty=10.0, consumed_qty=10.0, open_qty=0.0)
    with pytest.raises(ConversionQtyError) as exhausted:
        resolve_quantity(closed, None, source_id=7)
    assert exhausted.value.code == 'DOC_FLOW_QTY_INVALID'
    assert exhausted.value.status == 400

    with pytest.raises(ConversionQtyError) as invalid:
        resolve_quantity(state, -1, source_id=7)
    assert invalid.value.code == 'DOC_FLOW_QTY_INVALID'


def test_allocate_conversion_number_skips_existing_and_composes_payload(
        monkeypatch):
    import meta.services.document_number_service as dns

    calls = []

    class _FakeService:
        def __init__(self, ds):
            self.ds = ds

        def allocate_for(self, object_type, payload, *, required=False):
            calls.append((object_type, dict(payload), required))
            return 'PO-202612-0001'

    monkeypatch.setattr(dns, 'DocumentNumberService', _FakeService)
    assert allocate_conversion_number(
        object(), 'purchase_order', document_type_id=1,
        business_date='2026-12-19', date_field='order_date',
        existing='PO-MANUAL') == 'PO-MANUAL'
    assert calls == []

    assert allocate_conversion_number(
        object(), 'purchase_order', document_type_id=31,
        business_date='2026-12-19', date_field='order_date') == 'PO-202612-0001'
    assert calls[-1] == (
        'purchase_order',
        {'document_type_id': 31, 'order_date': '2026-12-19'},
        False,
    )

    assert allocate_conversion_number(
        object(), 'purchase_order', document_type_id=None,
        business_date='2026-12-19', date_field='order_date') is None
    with pytest.raises(DocumentNumberError):
        allocate_conversion_number(
            object(), 'purchase_order', document_type_id=None,
            business_date='2026-12-19', date_field='order_date',
            required=True)


def test_write_conversion_edge_delegates_to_attach(monkeypatch):
    import meta.core.doc_flow_attach as attach

    captured = {}

    def _fake_attach(app_ds, platform_ds, rule_id, source_id, target_id,
                     quantity, **kwargs):
        captured.update({
            'rule_id': rule_id, 'source_id': source_id,
            'target_id': target_id, 'quantity': quantity, 'kwargs': kwargs,
        })
        return True

    monkeypatch.setattr(attach, 'attach_edge', _fake_attach)
    ok = write_conversion_edge(
        object(), object(), 'rule_a', 1, 2, 3.5,
        target_item='t', unit='PCS', derived_by='test')
    assert ok is True
    assert captured['rule_id'] == 'rule_a'
    assert captured['kwargs']['target_item'] == 't'
    assert captured['kwargs']['derived_by'] == 'test'
