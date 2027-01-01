# -*- coding: utf-8 -*-
"""P2-b 验收：最小运费结算单（计费冻结 + 发票行级反查 + 状态机）。

验收锚点（spec §4.5.5 / §6:288-292）：
  · 建单取号走 FRT 序列，不手拼单号；
  · rate 一次冻结行金额与费率快照，合计 = 行金额之和，之后不可追加/改金额；
  · 发票匹配按 match_key 行级反查，只写引用与时间，不回写 qty/unit_price/amount；
  · 全部行匹配后自动 invoiced，close 要求无未匹配行；
  · 迁移 v523 / v524 幂等 + verify OK。

P2-e 补充（§7 D3 计费来源）：
  · 发运估算三字段 → draft 计费行（数量 = 计费重量 × 趟次，单价 = 估算 ÷ 数量，金额仍 0）；
  · 未发运交付单拒绝生成；invoice 动作同样要求全部行已匹配（不能被通用迁移绕过）。
"""
import pytest

from meta.core.datasource import get_data_source
from meta.migrations import v523__delivery_freight_estimate as v523
from meta.migrations import v524__freight_order as v524
from meta.migrations import v525__freight_order_permissions as v525
from meta.services.freight_order_service import (
    FreightOrderError,
    FreightOrderService,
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
    env = doubles.new_compat_env(tmp_path, 'freight_order.db')
    try:
        yield env
    finally:
        env.conn.close()


@pytest.fixture()
def ds(db):
    yield db.ds


@pytest.fixture()
def service(ds):
    return FreightOrderService(ds)


def _create(service, **overrides):
    payload = {
        'carrier_name': '顺丰',
        'freight_date': '2026-12-11 09:00:00',
        'chargeable_weight': 120,
        'trip_count': 1,
    }
    payload.update(overrides)
    return service.create(payload, lines=[
        {'qty': 120, 'unit_price': 0.8, 'description': '重量计费'},
        {'qty': 1, 'unit_price': 50, 'description': '起步价'},
    ])


def test_create_allocates_frt_number(service):
    created = _create(service)
    assert created['freight_no'].startswith('FRT-20261211-')
    assert created['status'] == 'draft'
    assert len(created['lines']) == 2


def test_rate_freezes_amounts_and_total(service):
    created = _create(service)
    result = service.rate(created['id'])
    assert result['status'] == 'rated'
    assert result['total_amount'] == pytest.approx(146.0)

    order = service.get(created['id'])
    amounts = [line['amount'] for line in order['lines']]
    assert amounts == pytest.approx([96.0, 50.0])
    assert order['lines'][0]['match_key'] == '%s-1' % created['freight_no']
    assert '"unit_price": 0.8' in order['lines'][0]['rate_snapshot']

    # 计费后禁止追加行（金额已冻结）
    with pytest.raises(FreightOrderError) as exc:
        service.add_line(created['id'], {'qty': 1, 'unit_price': 1})
    assert exc.value.rule == 'FRT_LINE_LOCKED'


def test_match_only_writes_reference(service, ds):
    created = _create(service)
    service.rate(created['id'])
    before = service.get(created['id'])
    match_key = before['lines'][0]['match_key']

    result = service.match_invoice_line(match_key, invoice_line_id=9001)
    assert result['status'] == 'rated'
    after = service.get(created['id'])
    assert after['lines'][0]['matched_invoice_line_id'] == 9001
    assert after['lines'][0]['amount'] == before['lines'][0]['amount']
    assert after['lines'][0]['qty'] == before['lines'][0]['qty']
    assert after['total_amount'] == before['total_amount']

    # 重复匹配同一发票行 → 幂等；换发票行 → 拒绝
    again = service.match_invoice_line(match_key, invoice_line_id=9001)
    assert again['already_matched'] is True
    with pytest.raises(FreightOrderError) as exc:
        service.match_invoice_line(match_key, invoice_line_id=9002)
    assert exc.value.rule == 'FRT_LINE_MATCH_CONFLICT'


def test_all_lines_matched_auto_invoices_then_close(service):
    created = _create(service)
    service.rate(created['id'])
    lines = service.get(created['id'])['lines']
    for index, line in enumerate(lines, start=1):
        service.match_invoice_line(line['match_key'], invoice_line_id=9100 + index)
    assert service.get(created['id'])['status'] == 'invoiced'

    closed = service.close(created['id'])
    assert closed['status'] == 'closed'
    assert closed['already_closed'] is False


def test_close_rejected_when_unmatched(service):
    created = _create(service)
    service.rate(created['id'])
    lines = service.get(created['id'])['lines']
    service.match_invoice_line(lines[0]['match_key'], invoice_line_id=9201)
    with pytest.raises(FreightOrderError) as exc:
        service.close(created['id'])
    assert exc.value.rule == 'FRT_STATE_INVALID'


def test_migrations_v523_v524_verify_and_idempotent(db):
    assert v523.verify_conn(db.conn) is True
    assert v524.verify_conn(db.conn) is True
    assert v523.migrate_conn(db.conn) is True
    assert v524.migrate_conn(db.conn) is True
    assert v523.verify_conn(db.conn) is True
    assert v524.verify_conn(db.conn) is True


# ---------------------------------------------------------------- P2-e：计费来源 + 开票守卫


def _insert_delivery(ds, *, status='shipped', weight=120, trips=2,
                     estimate=200, delivery_no='DLV-T-0001'):
    from meta.core.meta_repository import MetaRepository

    return MetaRepository(ds, 'delivery').insert({
        'delivery_no': delivery_no,
        'doc_type': 'sales_delivery',
        'direction': 'outbound',
        'title_transfer_point': 'shipment',
        'status': status,
        'chargeable_weight': weight,
        'trip_count': trips,
        'estimated_freight_amount': estimate,
        'created_at': '2026-12-11 09:00:00',
        'updated_at': '2026-12-11 09:00:00',
    })


def test_create_from_delivery_bridges_estimate(service, ds):
    delivery_id = _insert_delivery(ds)
    created = service.create_from_delivery(delivery_id)

    assert created['freight_no'].startswith('FRT-')
    assert created['delivery_no'] == 'DLV-T-0001'
    assert created['estimate'] == {'chargeable_weight': 120,
                                   'trip_count': 2,
                                   'estimated_freight_amount': 200}
    order = service.get(created['id'])
    assert order['delivery_id'] == delivery_id
    assert order['status'] == 'draft'
    assert order['total_amount'] == 0
    line = order['lines'][0]
    assert line['qty'] == pytest.approx(240.0)
    assert line['unit_price'] == pytest.approx(round(200 / 240, 4))
    # 金额仍不预置：估算只给数量与费率，rate 才冻结
    assert line['amount'] == 0

    rated = service.rate(created['id'])
    # 单价 4 位小数归一 ⇒ 合计 = 数量 × 单价，与估算额相差不超过 0.01
    assert rated['total_amount'] == pytest.approx(
        line['qty'] * line['unit_price'], abs=0.01)


def test_create_from_delivery_rejects_unshipped(service, ds):
    delivery_id = _insert_delivery(ds, status='released', delivery_no='DLV-T-0002')
    with pytest.raises(FreightOrderError) as exc:
        service.create_from_delivery(delivery_id)
    assert exc.value.rule == 'FRT_DELIVERY_STATE'


def test_invoice_requires_all_lines_matched(service):
    created = _create(service)
    service.rate(created['id'])
    with pytest.raises(FreightOrderError) as exc:
        service.invoice(created['id'])
    assert exc.value.rule == 'FRT_UNMATCHED'

    lines = service.get(created['id'])['lines']
    for index, line in enumerate(lines, start=1):
        service.match_invoice_line(line['match_key'], invoice_line_id=9300 + index)
    # 全部匹配后自动开票，invoice 幂等
    assert service.get(created['id'])['status'] == 'invoiced'
    assert service.invoice(created['id'])['already_invoiced'] is True


def test_migration_v525_permissions_verify_and_idempotent(db):
    assert v525.verify_conn(db.conn) is True
    assert v525.migrate_conn(db.conn) is True
    assert v525.verify_conn(db.conn) is True


# ---------------------------------------------------------------- P2-f：发票红冲释放


def test_release_invoice_lines_reopens_invoiced(service):
    created = _create(service, carrier_name='红冲承运商')
    service.rate(created['id'])
    lines = service.get(created['id'])['lines']
    invoice_line_ids = [9400 + index for index, _ in enumerate(lines, start=1)]
    for line, invoice_line_id in zip(lines, invoice_line_ids):
        service.match_invoice_line(line['match_key'],
                                   invoice_line_id=invoice_line_id)
    assert service.get(created['id'])['status'] == 'invoiced'

    result = service.release_invoice_lines(invoice_line_ids)
    assert result['released'] == len(lines)
    assert result['reopened'] == [created['id']]

    after = service.get(created['id'])
    assert after['status'] == 'rated'
    assert after['invoiced_at'] is None
    assert all(line['matched_invoice_line_id'] is None for line in after['lines'])
    assert all(line['matched_at'] is None for line in after['lines'])
    # 只解除引用，不回写金额：费率快照与合计保持
    assert after['total_amount'] == pytest.approx(
        sum(float(line['amount']) for line in after['lines']))


def test_release_invoice_lines_keeps_closed_and_other_references(service):
    created = _create(service, carrier_name='双票承运商')
    service.rate(created['id'])
    lines = service.get(created['id'])['lines']
    service.match_invoice_line(lines[0]['match_key'], invoice_line_id=9501)
    service.match_invoice_line(lines[1]['match_key'], invoice_line_id=9502)
    service.close(created['id'])

    # closed 不回退：只清引用，状态保持关闭
    result = service.release_invoice_lines([9501])
    assert result == {'released': 1, 'reopened': []}
    after = service.get(created['id'])
    assert after['status'] == 'closed'
    assert after['lines'][0]['matched_invoice_line_id'] is None
    assert after['lines'][1]['matched_invoice_line_id'] == 9502


def test_release_invoice_lines_noop_for_unknown_references(service):
    assert service.release_invoice_lines([]) == {'released': 0, 'reopened': []}
    assert service.release_invoice_lines([999999]) == {'released': 0,
                                                       'reopened': []}