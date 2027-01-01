# -*- coding: utf-8 -*-
"""P2-e 发票反查：供应商发票过账按 freight_match_key 回写运费计费行引用。

spec §7 D3 后半条（发票反查）：发票行 freight_match_key 的唯一来源是运费单
rate 冻结的 match_key；过账只在 freight_order_lines 上写引用，不改计费金额。

覆盖：
  ① 键命中且计费行空闲 → 回写 matched_invoice_line_id，全部行匹配后自动 invoiced；
  ② 键非空但未命中 → fail-closed 阻断过账（FRT_LINE_NOT_FOUND）；
  ③ 键已被其他发票行占用 → 阻断（FRT_LINE_MATCH_CONFLICT），发票仍为 submitted；
  ④ 无键（存量 / 未挂计费来源）→ 过账照常，计费行保持未匹配；
  ⑤ v529 迁移可重复执行（幂等 + verify）。
"""
from pathlib import Path

import pytest

from meta.migrations import v524__freight_order as v524
from meta.migrations import v529__vendor_invoice_freight_match_key as v529
from meta.services.freight_order_service import FreightOrderService
from meta.services.vendor_invoice_match_service import (
    VendorInvoiceError,
    VendorInvoiceMatchService,
)
from meta.tests.factories import _vendor_invoice_helpers as H

SURCHARGE = 30.0
GOODS_QTY = 10.0
GOODS_PRICE = 10.0


@pytest.fixture()
def db_file(tmp_path):
    return Path(tmp_path) / 'vendor_invoice_match.db'


@pytest.fixture()
def ds(tmp_path):
    env = H.make_env(tmp_path)  # 内含 seed_params（零容差基线）
    H.seed_type_definitions(env)
    H.seed_charge_params(env)
    return env


@pytest.fixture()
def service(ds):
    return VendorInvoiceMatchService(ds, ds)


def _header_status(ds, invoice_id):
    rows = ds.query('SELECT status FROM vendor_invoices WHERE id = ?',
                    [invoice_id])
    return rows[0]['status']


def _seed_freight(ds, db_file, *, unit_price=SURCHARGE):
    """建运费两表 + FRT 序列（复用 v524 迁移，不手抄 DDL），返回到 rated。"""
    assert v524.migrate_conn(ds)
    freight = FreightOrderService(data_source=ds)
    created = freight.create(
        {'carrier_name': '顺丰', 'freight_date': '2026-12-12 09:00:00',
         'chargeable_weight': 1, 'trip_count': 1},
        lines=[{'qty': 1, 'unit_price': unit_price, 'description': '运费'}])
    freight.rate(created['id'])
    order = freight.get(created['id'])
    assert order['status'] == 'rated'
    return freight, order, order['lines'][0]['match_key']


def _submit_invoice(ds, service, *, freight_match_key, invoice_no='VI-FRT-1'):
    """物料行 + 运费行（费用净额 = 采购订单头附加费，过费用对账）。"""
    H.seed_purchase_order(ds, promised_qty=GOODS_QTY, unit_price=GOODS_PRICE,
                          header_surcharge_amount=SURCHARGE)
    H.seed_receipt_line(ds, qty_received=GOODS_QTY)
    goods_net = GOODS_QTY * GOODS_PRICE
    net = goods_net + SURCHARGE
    invoice_id = H.insert_invoice(
        ds, invoice_no=invoice_no, net_amount=net, tax_amount=0.0,
        gross_amount=net)
    H.insert_line(ds, invoice_id, line_no=1, qty=GOODS_QTY,
                  unit_price=GOODS_PRICE, net_amount=goods_net,
                  tax_amount=0.0, gross_amount=goods_net,
                  receipt_line_id=H.RECEIPT_LINE_ID,
                  po_unit_price=GOODS_PRICE)
    charge_line_id = H.insert_line(
        ds, invoice_id, line_no=2, qty=1.0, unit_price=SURCHARGE,
        net_amount=SURCHARGE, tax_amount=0.0, gross_amount=SURCHARGE,
        line_type_id=H.LINE_TYPE_FREIGHT_ID,
        freight_match_key=freight_match_key)
    service.submit(invoice_id)
    return invoice_id, charge_line_id


def test_post_writes_freight_line_reference(ds, service, db_file):
    freight, order, key = _seed_freight(ds, db_file)
    invoice_id, charge_line_id = _submit_invoice(
        ds, service, freight_match_key=key)

    out = service.post(invoice_id, user_name='tester')

    assert out['status'] == 'posted'
    refreshed = freight.get(order['id'])
    assert refreshed['lines'][0]['matched_invoice_line_id'] == charge_line_id
    # 唯一计费行已匹配 → 自动 invoiced（金额不动）
    assert refreshed['status'] == 'invoiced'
    assert refreshed['total_amount'] == pytest.approx(SURCHARGE)


def test_post_blocks_unknown_key(ds, service, db_file):
    _seed_freight(ds, db_file)
    invoice_id, _ = _submit_invoice(
        ds, service, freight_match_key='FRT-UNKNOWN-1')

    with pytest.raises(VendorInvoiceError) as exc:
        service.post(invoice_id)

    assert exc.value.rule == 'FRT_LINE_NOT_FOUND'
    assert _header_status(ds, invoice_id) == 'submitted'


def test_post_blocks_occupied_key(ds, service, db_file):
    freight, order, key = _seed_freight(ds, db_file)
    # 计费行已挂到别的发票行 → 反查冲突
    freight.match_invoice_line(key, invoice_line_id=999001)
    invoice_id, _ = _submit_invoice(ds, service, freight_match_key=key)

    with pytest.raises(VendorInvoiceError) as exc:
        service.post(invoice_id)

    assert exc.value.rule == 'FRT_LINE_MATCH_CONFLICT'
    assert _header_status(ds, invoice_id) == 'submitted'
    assert freight.get(order['id'])['lines'][0]['matched_invoice_line_id'] == 999001


def test_post_without_key_keeps_freight_unmatched(ds, service, db_file):
    freight, order, _ = _seed_freight(ds, db_file)
    invoice_id, _ = _submit_invoice(ds, service, freight_match_key=None)

    assert service.post(invoice_id)['status'] == 'posted'
    assert freight.get(order['id'])['lines'][0]['matched_invoice_line_id'] is None
    assert freight.get(order['id'])['status'] == 'rated'


def test_v529_migration_is_idempotent(ds, db_file):
    assert v529.migrate_conn(ds)
    assert v529.migrate_conn(ds)
    assert v529.verify_conn(ds)


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    # 夹具表 DDL 不含 tenant_id（与生产 v252 迁移同口径），PG 模式放开严格租户守卫
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)