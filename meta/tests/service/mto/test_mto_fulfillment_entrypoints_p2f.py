# -*- coding: utf-8 -*-
"""P2-f 验收：MTO 履约遗漏入口补全（服务开票动作 / 完工收货动作 / 权限种子）。

缺口来源：docs/specs/research-mto-fulfillment-fusion-2026-12-11.md §10
  · P2-c `ServiceInvoiceService.create_from_work_order` 无生产调用方；
  · P2-d 完工入库只有关单门禁、没有建单入口；
  · 两条动作的权限码需随迁移落库（单段口径 `{bo}:{action}`）。

口径：
  · 动作只做入口转发，重复开票 / 非生产工单等守卫仍由服务层返回既有规则码；
  · 完工收货只建草稿，不自动过账（B2 冻结不变）。
"""
import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v532__mto_fulfillment_entrypoints as v532
from meta.services import service_invoice_actions
from meta.services import work_order_fulfillment_actions as fulfillment_actions
from meta.services.service_invoice_service import ServiceInvoiceService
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
    env = doubles.new_compat_env(tmp_path, 'mto_entrypoints.db')
    try:
        yield env
    finally:
        env.conn.close()


@pytest.fixture()
def ds(db):
    yield db.ds


@pytest.fixture()
def refs(ds):
    return doubles.seed_reference(ds, suffix='p2f')


@pytest.fixture()
def invoice_service(ds, monkeypatch):
    """把动作模块里的服务工厂换成本测试库实例（动作本身不改）。"""
    service = ServiceInvoiceService(ds)
    monkeypatch.setattr(service_invoice_actions, 'ServiceInvoiceService',
                        lambda *args, **kwargs: service)
    return service


class _SpyReceiptService:
    """只记录转发参数，收货单实体由 receipt 域既有测试覆盖。"""

    def __init__(self, ds):
        self.ds = ds
        self.calls = []

    def create_from_work_order(self, *args, **kwargs):
        self.calls.append({'args': args, 'kwargs': kwargs})
        return {'id': 4242, 'receipt_no': 'RC-P2F-0001', 'status': 'draft'}


@pytest.fixture()
def receipt_spy(ds, monkeypatch):
    spy = _SpyReceiptService(ds)
    monkeypatch.setattr(fulfillment_actions, 'ReceiptService',
                        lambda *args, **kwargs: spy)
    return spy


def _invoice_payload(refs, work_order_id, **extra):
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


def _work_order(ds, refs, no, *, order_type='service'):
    return doubles.work_order(
        ds, work_order_no=no, order_type=order_type,
        customer_account_id=refs['customer_account_id'])


# ---------------------------------------------------------------- 服务开票动作


def test_invoice_service_action_creates_invoice_and_blocks_duplicate(
        ds, refs, invoice_service):
    work_order_id = _work_order(ds, refs, 'WO-P2F-01')
    doubles.cost_snapshot(ds, work_order_id, material=0, labor=300,
                          source_hash='p2f-invoice')

    first = service_invoice_actions.invoice_service_handler(
        _invoice_payload(refs, work_order_id))
    assert first['success'] is True, first
    assert first['data']['invoice_no'].startswith('SINV')
    assert first['data']['invoice_id']

    second = service_invoice_actions.invoice_service_handler(
        _invoice_payload(refs, work_order_id))
    assert second['success'] is False
    assert second['code'] == 'SVC_INVOICE_ALREADY_BILLED'


def test_invoice_service_action_requires_work_order():
    result = service_invoice_actions.invoice_service_handler({})
    assert result['success'] is False
    assert result['code'] == 'INVALID_ARGUMENT'


# ---------------------------------------------------------------- 完工收货动作


def test_completion_receipt_rejects_service_order(receipt_spy, ds, refs):
    work_order_id = _work_order(ds, refs, 'WO-P2F-02')
    result = fulfillment_actions.create_completion_receipt_handler({
        'work_order_id': work_order_id,
        'location_id': 8,
        'lines': [{'item_id': 11, 'qty_received': 2}],
    })
    assert result['success'] is False
    assert result['code'] == 'COMPLETION_NOT_PRODUCTION'
    assert receipt_spy.calls == []


def test_completion_receipt_requires_location_and_lines(receipt_spy, ds, refs):
    work_order_id = _work_order(ds, refs, 'WO-P2F-03', order_type='production')

    missing_location = fulfillment_actions.create_completion_receipt_handler({
        'work_order_id': work_order_id,
        'lines': [{'item_id': 11, 'qty_received': 2}],
    })
    assert missing_location['code'] == 'COMPLETION_LOCATION_REQUIRED'

    missing_lines = fulfillment_actions.create_completion_receipt_handler({
        'work_order_id': work_order_id,
        'location_id': 8,
        'lines': [],
    })
    assert missing_lines['code'] == 'COMPLETION_LINES_REQUIRED'
    assert receipt_spy.calls == []


def test_completion_receipt_forwards_production_payload(receipt_spy, ds, refs):
    work_order_id = _work_order(ds, refs, 'WO-P2F-04', order_type='production')
    lines = [{'item_id': 11, 'qty_received': 2}]

    result = fulfillment_actions.create_completion_receipt_handler({
        'work_order_id': work_order_id,
        'location_id': 8,
        'lines': lines,
        'inventory_org_id': refs['org_id'],
        'receipt_date': '2026-12-12',
        'remark': '完工入库',
    })
    assert result['success'] is True
    assert result['data']['receipt_no'] == 'RC-P2F-0001'

    call = receipt_spy.calls[0]
    assert call['args'] == (work_order_id, 8, lines)
    assert call['kwargs']['inventory_org_id'] == refs['org_id']
    assert call['kwargs']['receipt_date'] == '2026-12-12'
    assert call['kwargs']['remark'] == '完工入库'


# ---------------------------------------------------------------- 权限种子


def test_migration_v532_permissions_verify_and_idempotent(db):
    assert v532.verify_conn(db.conn) is True
    assert v532.migrate_conn(db.conn) is True
    assert v532.verify_conn(db.conn) is True