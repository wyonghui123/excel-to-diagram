# -*- coding: utf-8 -*-
"""P2-c：服务工单终算 → 客户发票（保修减免 + 运费行）契约测试。

口径见 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §4.5 / §6。
"""
import pytest

from meta.core.datasource import get_data_source
from meta.services.freight_order_service import FreightOrderService
from meta.services.service_invoice_service import (
    ServiceInvoiceError,
    ServiceInvoiceService,
)
from meta.tests import service_invoice_doubles as doubles


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def db(tmp_path):
    env = doubles.new_compat_env(tmp_path, 'svc_invoice.db')
    try:
        yield env
    finally:
        env.conn.close()


@pytest.fixture()
def ds(db):
    yield db.ds


@pytest.fixture()
def refs(ds):
    return doubles.seed_reference(ds)


@pytest.fixture
def service(ds):
    return ServiceInvoiceService(ds)


def _payload(refs, work_order_id, **extra):
    payload = {
        'work_order_id': work_order_id,
        'org_id': refs['org_id'],
        'currency_id': refs['currency_id'],
        'invoice_date': '2026-12-12',
        'uom_id': refs['uom_id'],
        'tax_code_id': refs['tax_code_id'],
        'tax_rate_percent': 13,
    }
    payload.update(extra)
    return payload


def _work_order_with_costs(ds, refs, no, **costs):
    work_order_id = doubles.work_order(
        ds, work_order_no=no, customer_account_id=refs['customer_account_id'])
    doubles.cost_snapshot(ds, work_order_id, source_hash='hash-' + no, **costs)
    return work_order_id


def _lines(ds, invoice_id):
    return ds.query(
        'SELECT line_no, line_type_id, description, qty, unit_price, '
        'net_amount, source_doc_type, source_doc_id, uom_id, tax_code_id '
        'FROM customer_invoice_lines WHERE invoice_id = ? ORDER BY line_no',
        [invoice_id])


def test_warranty_offset_only_hits_labor_and_parts(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-01', material=1000, labor=400, outsourced=250,
        overhead=50, covered_labor=400, covered_parts=500)
    result = service.create_from_work_order(_payload(refs, work_order_id))

    assert result['invoice_no'].startswith('SINV')
    assert result['covered_amount'] == pytest.approx(900.0)
    assert result['billable_amount'] == pytest.approx(800.0)
    # labor 全额被保修覆盖 → 不生成行；parts 500 + 外协/其他 300
    kinds = [line['kind'] for line in result['lines']]
    assert kinds == ['parts', 'expense']
    lines = _lines(ds, result['invoice_id'])
    assert len(lines) == 2
    assert [float(line['net_amount']) for line in lines] == [500.0, 300.0]
    assert all(line['source_doc_type'] == 'service_confirmation'
               for line in lines)
    assert all(int(line['source_doc_id']) == work_order_id for line in lines)
    assert result['amounts']['net_amount'] == pytest.approx(800.0)


def test_not_finalized_work_order_is_rejected(ds, refs, service):
    work_order_id = doubles.work_order(
        ds, work_order_no='WO-P2C-02',
        customer_account_id=refs['customer_account_id'],
        cost_finalized_at=None)
    doubles.cost_snapshot(ds, work_order_id, material=100, labor=100,
                          source_hash='hash-WO-P2C-02')
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(_payload(refs, work_order_id))
    assert exc.value.rule == 'SVC_INVOICE_NOT_FINALIZED'


def test_missing_snapshot_is_rejected(ds, refs, service):
    work_order_id = doubles.work_order(
        ds, work_order_no='WO-P2C-03',
        customer_account_id=refs['customer_account_id'])
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(_payload(refs, work_order_id))
    assert exc.value.rule == 'SVC_INVOICE_NOT_FINALIZED'


def test_duplicate_billing_is_rejected(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-04', material=200, labor=100)
    service.create_from_work_order(_payload(refs, work_order_id))
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(_payload(refs, work_order_id))
    assert exc.value.rule == 'SVC_INVOICE_ALREADY_BILLED'


def test_fully_covered_work_order_has_nothing_to_bill(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-05', material=100, labor=100,
        covered_labor=100, covered_parts=100)
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(_payload(refs, work_order_id))
    assert exc.value.rule == 'SVC_INVOICE_NOTHING_BILLABLE'


def test_split_mismatch_against_snapshot_is_detected(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-06', material=100, labor=100, billable=500)
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(_payload(refs, work_order_id))
    assert exc.value.rule == 'SVC_INVOICE_AMOUNT_MISMATCH'


def test_tax_defaults_are_fail_closed(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-07', material=100, labor=100)
    payload = _payload(refs, work_order_id)
    payload.pop('uom_id')
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(payload)
    assert exc.value.rule == 'SVC_INVOICE_TAX_REQUIRED'


def test_rated_freight_order_is_recharged_as_freight_line(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-08', material=0, labor=100)
    freight = FreightOrderService(ds).create(
        {'carrier_name': '顺丰'},
        lines=[{'description': '干线', 'qty': 1, 'unit_price': 146}])
    FreightOrderService(ds).rate(freight['id'])

    result = service.create_from_work_order(
        _payload(refs, work_order_id, freight_order_id=freight['id']))
    kinds = [line['kind'] for line in result['lines']]
    assert kinds == ['labor', 'freight']
    lines = _lines(ds, result['invoice_id'])
    assert float(lines[1]['net_amount']) == pytest.approx(146.0)
    assert result['amounts']['net_amount'] == pytest.approx(246.0)


def test_unrated_freight_order_cannot_be_recharged(ds, refs, service):
    work_order_id = _work_order_with_costs(
        ds, refs, 'WO-P2C-09', material=0, labor=100)
    freight = FreightOrderService(ds).create(
        {'carrier_name': '德邦'},
        lines=[{'description': '零担', 'qty': 2, 'unit_price': 50}])
    with pytest.raises(ServiceInvoiceError) as exc:
        service.create_from_work_order(
            _payload(refs, work_order_id, freight_order_id=freight['id']))
    assert exc.value.rule == 'SVC_INVOICE_FREIGHT_STATE'