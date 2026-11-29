# -*- coding: utf-8 -*-
"""返工委外责任方与取价（R-OS-21 / §19.3 / GAP-10）。

取价三档:
  · supplier：原供应商免费返工，单价固定 0（忽略手工价）。
  · internal：返工价目表命中即用；缺档回落正常加工费。
  · customer：只允许返工价目表，缺档 OS_PRICE_MISSING。
责任方缺失 / 非法一律 OS_REWORK_RESPONSIBILITY_REQUIRED。
"""

import pytest

from meta.services.subcontract_service import SubcontractError, SubcontractService
from meta.tests.shared.subcontract_fixtures import (
    OPERATION_ID, PO_ID, SERVICE_ITEM_ID, SUPPLIER_ID, WORK_ORDER_ID,
    build, seed_pricing,
)

SOURCE_WO = 900


def _mark_rework(ds):
    ds.update('work_orders', WORK_ORDER_ID,
              {'source_demand_type': 'rework', 'source_demand_id': SOURCE_WO})


def _service(ds):
    return SubcontractService(ds)


def _line(ds, line_id):
    return ds.find_by_id('purchase_order_lines', line_id)


def _create(ds, **kwargs):
    return _service(ds).create_po_line(
        PO_ID, OPERATION_ID, SERVICE_ITEM_ID, qty=10, **kwargs)


# --------------------------------------------------------------- 责任方必填


@pytest.mark.parametrize('responsibility', [None, '', 'unknown'])
def test_rework_po_line_requires_responsibility(responsibility):
    conn, ds = build(seed_po_line=False)
    try:
        _mark_rework(ds)
        with pytest.raises(SubcontractError) as err:
            _create(ds, rework_responsibility=responsibility)
        assert err.value.rule == 'OS_REWORK_RESPONSIBILITY_REQUIRED'
    finally:
        conn.close()


# --------------------------------------------------------------- supplier


def test_supplier_responsibility_forces_zero_price():
    conn, ds = build(seed_po_line=False)
    try:
        _mark_rework(ds)
        result = _create(ds, unit_price=99, rework_responsibility='supplier')

        assert result['unit_price'] == pytest.approx(0)
        line = _line(ds, result['po_line_id'])
        assert line['rework_responsibility'] == 'supplier'
        assert line['unit_price'] == pytest.approx(0)
        assert line['price_source'] == 'manual'
        assert line['price_trace'] is None
    finally:
        conn.close()


# --------------------------------------------------------------- internal


def test_internal_responsibility_missing_rate_raises():
    conn, ds = build(seed_po_line=False)
    try:
        _mark_rework(ds)
        with pytest.raises(SubcontractError) as err:
            _create(ds, rework_responsibility='internal')
        assert err.value.rule == 'OS_PRICE_MISSING'
    finally:
        conn.close()


def test_internal_responsibility_falls_back_to_processing_fee():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)
        _mark_rework(ds)
        result = _create(ds, rework_responsibility='internal')

        assert result['unit_price'] == pytest.approx(8.5)
        assert result['price_source'] == 'rate_table'
    finally:
        conn.close()


# --------------------------------------------------------------- customer


def test_customer_responsibility_without_rework_rate_raises():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)  # 只有正常加工费，不回落
        _mark_rework(ds)
        with pytest.raises(SubcontractError) as err:
            _create(ds, rework_responsibility='customer')
        assert err.value.rule == 'OS_PRICE_MISSING'
    finally:
        conn.close()


def test_customer_responsibility_uses_rework_rate():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)
        rework_type = ds.query(
            "SELECT id FROM rate_types WHERE code = 'subcontract_rework_fee'"
        )[0]['id']
        table_id = ds.query(
            "SELECT id FROM rate_tables WHERE code = 'RT-SUP'")[0]['id']
        ds.insert('rate_records', {
            'code': 'RR-REWORK', 'rate_table_id': table_id,
            'key_schema_id': 1,
            'keys': '{"supplier_party_id": %d, "item_id": %d, '
                    '"defect_type": "good"}' % (SUPPLIER_ID, SERVICE_ITEM_ID),
            'rate_type_id': rework_type, 'rate': 3.2, 'priority': 10,
            'currency': 'CNY', 'valid_from': None, 'valid_to': None,
            'status': 'active', 'tenant_id': 1})
        _mark_rework(ds)

        result = _create(ds, rework_responsibility='customer')

        assert result['unit_price'] == pytest.approx(3.2)
        assert result['price_source'] == 'rate_table'
        line = _line(ds, result['po_line_id'])
        assert line['rework_responsibility'] == 'customer'
    finally:
        conn.close()


# --------------------------------------------------------------- 非返工回归


def test_non_rework_po_line_does_not_require_responsibility():
    conn, ds = build(seed_po_line=False)
    try:
        seed_pricing(ds)
        result = _create(ds)

        assert result['unit_price'] == pytest.approx(8.5)
        line = _line(ds, result['po_line_id'])
        assert line['rework_responsibility'] is None
    finally:
        conn.close()