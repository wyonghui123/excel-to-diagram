# ALLOW_RAW_SQL: 结算/发票服务单测需直插销售订单与渠道订单扩展，并验证 confirmed 账单数据库触发器只读
# -*- coding: utf-8 -*-
"""B2C 电商 P2 结算对账（P2-T3）与发票上传（P2-T4）服务测试。"""
from __future__ import annotations

import pytest

from meta.services.adapter_registry import (
    ChannelAdapterBase, register_adapter, unregister_adapter,
)
from meta.services.channel_after_sale_service import ChannelAfterSaleService
from meta.services.channel_common import OmniError, loads_json
from meta.services.channel_invoice_service import ChannelInvoiceService
from meta.services.channel_settlement_service import ChannelSettlementService
from meta.services.channel_shop_service import ChannelShopService
from meta.tests.ecommerce.ecommerce_fixtures import (
    CONNECTION_ID, ITEM_ID, LOCATION_ID, add_listing, build_ecom_ds,
)

MOMENT = '2026-12-15 10:00:00'


class FakeJdInvoiceAdapter(ChannelAdapterBase):
    channel_code = 'jd'

    def __init__(self):
        self.invoice_calls = []
        self.invoice_response = {'accepted': False, 'message': 'tax no invalid'}

    def capabilities(self):
        return {'invoice_upload': True}

    def upload_invoice(self, config, payload):
        self.invoice_calls.append(dict(payload))
        return dict(self.invoice_response)


def _create_order(conn, shop_id, order_id=100, net_amount=200.0,
                  external_order_no=None):
    ext_no = external_order_no or 'EXT-%s' % order_id
    conn.execute(
        'INSERT INTO sales_orders (id, order_no, document_type_id, order_date, '
        'customer_account_id, org_id, sales_org_id, currency_id, exchange_rate, '
        "net_amount, gross_amount, channel, order_source, source_order_no, "
        "status, created_at, updated_at, tenant_id) VALUES (?, ?, 1, "
        "'2026-12-15', 1, 1, 1, 1, 1, ?, ?, 'ecommerce', 'taobao', ?, 'draft', "
        '?, ?, 1)',
        [order_id, 'EC%s' % order_id, net_amount, net_amount, ext_no,
         MOMENT, MOMENT])
    cursor = conn.execute(
        'INSERT INTO sales_order_lines (order_id, line_no, line_type_id, '
        'item_id, qty, uom_id, unit_price, net_amount, gross_amount, status, '
        "created_at, updated_at) VALUES (?, '000001', 1, ?, 2, 3, 100, ?, ?, "
        "'open', ?, ?)",
        [order_id, ITEM_ID, net_amount, net_amount, MOMENT, MOMENT])
    line_id = int(cursor.lastrowid)
    conn.execute(
        'INSERT INTO channel_order_exts (sales_order_id, shop_id, '
        'external_order_no, external_status, is_pre_sale, created_at, '
        'updated_at, tenant_id) VALUES (?, ?, ?, ?, 0, ?, ?, 1)',
        [order_id, shop_id, ext_no, 'WAIT_SELLER_SEND_GOODS', MOMENT, MOMENT])
    conn.commit()
    return line_id


def _create_shop(ds, channel_code='jd', external_shop_id='JD-001'):
    service = ChannelShopService(ds)
    shop = service.create_shop({
        'channel_code': channel_code, 'shop_name': '%s 店铺' % channel_code,
        'external_shop_id': external_shop_id,
        'connection_id': CONNECTION_ID,
        'default_location_id': LOCATION_ID,
    }, actor='tester')
    service.transition(int(shop['id']), 'activate', actor='tester')
    return int(shop['id'])


def _setup_refund_case():
    conn, ds, shop_id = build_ecom_ds()
    add_listing(ds, shop_id, 'TB-SKU-1')
    line_id = _create_order(conn, shop_id, order_id=100)
    after_sale = ChannelAfterSaleService(ds)
    synced = after_sale.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-REF',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'external_status': 'approved', 'actual_refund_amount': 100,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    assert synced['after_sale']['actual_refund_amount'] == 100.0
    return conn, ds, shop_id, line_id


def _base_bill(shop_id, bill_no='B-1', **overrides):
    data = {
        'shop_id': shop_id, 'bill_no': bill_no, 'bill_type': 'settlement',
        'total_amount': 190, 'fee_amount': 10,
        'lines': [
            {'line_no': 1, 'line_type': 'order_income',
             'external_order_no': 'EXT-100',
             'external_sku_id': 'TB-SKU-1', 'qty': 2, 'amount': 200},
            {'line_no': 2, 'line_type': 'commission', 'amount': -10},
        ],
    }
    data.update(overrides)
    return data


def test_import_bill_idempotent_and_matching_happy_path():
    _, ds, shop_id, line_id = _setup_refund_case()
    svc = ChannelSettlementService(ds)
    first = svc.import_bill(_base_bill(shop_id, 'B-1'), actor='tester',
                            moment=MOMENT)
    assert first['success'] is True
    assert first['idempotent'] is False
    assert first['issues'] == []
    assert first['task_ids'] == []
    assert first['matched_count'] == 2
    assert first['difference_count'] == 0
    bill = first['bill']
    assert bill['status'] == 'matched'
    assert bill['line_count'] == 2
    lines = first['lines']
    assert len(lines) == 2
    income, fee = lines
    assert income['match_status'] == 'matched'
    assert income['sales_order_id'] == 100
    assert income['sales_order_line_id'] == line_id
    assert income['item_id'] == ITEM_ID
    assert fee['match_status'] == 'matched'
    assert fee['sales_order_id'] in (None, 0)

    again = svc.import_bill(_base_bill(shop_id, 'B-1'), actor='tester',
                            moment=MOMENT)
    assert again['idempotent'] is True
    assert again['bill']['id'] == bill['id']
    assert again['matched_count'] == 0
    assert len(again['lines']) == 2

    listed = svc.list_bills({'shop_id': shop_id, 'status': 'matched'})
    assert len(listed) == 1 and listed[0]['id'] == bill['id']
    detail = svc.get_bill(bill['id'])
    assert len(detail['lines']) == 2


def test_import_bill_source_hash_idempotent_and_validation():
    _, ds, shop_id, _ = _setup_refund_case()
    svc = ChannelSettlementService(ds)
    first = svc.import_bill(_base_bill(
        shop_id, 'B-HASH-1', source_file_hash='FILEHASH-1'), actor='tester',
        moment=MOMENT)
    assert first['idempotent'] is False
    second = svc.import_bill(_base_bill(
        shop_id, 'B-HASH-2', source_file_hash='FILEHASH-1'), actor='tester',
        moment=MOMENT)
    assert second['idempotent'] is True
    assert second['bill']['bill_no'] == 'B-HASH-1'

    with pytest.raises(OmniError) as exc:
        svc.import_bill({'shop_id': shop_id, 'lines': []}, actor='tester',
                        moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_FIELDS_REQUIRED'

    noshop = _base_bill(shop_id, 'B-NOSHOP')
    noshop['shop_id'] = 9999
    with pytest.raises(OmniError) as exc:
        svc.import_bill(noshop, actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SHOP_NOT_FOUND'
    assert exc.value.http_status == 404

    with pytest.raises(OmniError) as exc:
        svc.import_bill(_base_bill(shop_id, 'B-TYPE', bill_type='bogus'),
                        actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_TYPE_INVALID'

    with pytest.raises(OmniError) as exc:
        svc.import_bill(_base_bill(shop_id, 'B-NEG', fee_amount=-1),
                        actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_AMOUNT_NEGATIVE'

    with pytest.raises(OmniError) as exc:
        svc.import_bill(_base_bill(shop_id, 'B-LTYPE', lines=[
            {'line_no': 1, 'line_type': 'bogus', 'amount': 1}]),
            actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_LINE_TYPE_INVALID'

    with pytest.raises(OmniError) as exc:
        svc.import_bill(_base_bill(shop_id, 'B-LNO', lines=[
            {'line_no': 1, 'line_type': 'commission'}]),
            actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_LINE_FIELDS_REQUIRED'

    with pytest.raises(OmniError) as exc:
        svc.import_bill(_base_bill(shop_id, 'B-DUPNO', lines=[
            {'line_no': 1, 'line_type': 'commission', 'amount': -1},
            {'line_no': 1, 'line_type': 'commission', 'amount': -2}]),
            actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_LINE_NO_INVALID'


def test_match_bill_differences_tasks_and_mark_ignored():
    _, ds, shop_id, _ = _setup_refund_case()
    svc = ChannelSettlementService(ds)
    lines = [
        {'line_no': 1, 'line_type': 'order_income',
         'external_order_no': 'EXT-100', 'external_sku_id': 'TB-SKU-1',
         'qty': 2, 'amount': 200},
        {'line_no': 2, 'line_type': 'order_income',
         'external_order_no': 'EXT-100', 'external_sku_id': 'TB-SKU-1',
         'qty': 2, 'amount': 150},
        {'line_no': 3, 'line_type': 'order_income',
         'external_order_no': 'EXT-100', 'external_sku_id': 'TB-SKU-1',
         'qty': 2, 'amount': 200},
        {'line_no': 4, 'line_type': 'order_income',
         'external_order_no': 'EXT-GHOST', 'amount': 50},
        {'line_no': 5, 'line_type': 'order_income',
         'external_order_no': 'EXT-100', 'external_sku_id': 'SKU-NOPE',
         'amount': 100},
        {'line_no': 6, 'line_type': 'commission', 'amount': -10},
        {'line_no': 7, 'line_type': 'refund',
         'external_after_sale_no': 'AS-REF', 'amount': -100},
        {'line_no': 8, 'line_type': 'refund',
         'external_after_sale_no': 'AS-REF', 'amount': -50},
        {'line_no': 9, 'line_type': 'refund',
         'external_after_sale_no': 'AS-MISSING', 'amount': -10},
        {'line_no': 10, 'line_type': 'refund', 'amount': -10},
    ]
    res = svc.import_bill(_base_bill(shop_id, 'B-DIFF', lines=lines),
                          actor='tester', moment=MOMENT)
    assert res['matched_count'] == 3
    assert res['difference_count'] == 7
    bill = res['bill']
    assert bill['status'] == 'difference'
    assert bill['difference_count'] == 7
    assert len(res['task_ids']) == 7

    by_no = {item['line_no']: item for item in res['lines']}
    expected = {
        2: 'AMOUNT_MISMATCH', 3: 'DUPLICATE_LINE', 4: 'NO_ORDER',
        5: 'SKU_UNMAPPED', 8: 'REFUND_MISMATCH',
        9: 'AFTER_SALE_NOT_FOUND', 10: 'AFTER_SALE_NO_MISSING',
    }
    matched_nos = (1, 6, 7)
    for line_no in matched_nos:
        assert by_no[line_no]['match_status'] == 'matched'
        assert by_no[line_no]['task_id'] in (None, '')
    assert by_no[1]['sales_order_id'] == 100
    assert by_no[7]['sales_order_id'] == 100
    assert by_no[7]['item_id'] == ITEM_ID
    for line_no, reason in expected.items():
        line = by_no[line_no]
        assert line['match_status'] == 'difference'
        assert line['diff_reason'].startswith(reason)
        assert line['task_id'] in res['task_ids']
        task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                        [line['task_id']])
        assert len(task) == 1
        assert task[0]['alert_type'] == 'channel_settlement_diff'
        inputs = loads_json(task[0]['payload'], {})
        assert inputs['diff_reason'] == reason
        assert inputs['owner_role'] == 'finance'

    # 重跑匹配：任务 code 幂等不新增
    again = svc.match_bill(bill['id'], actor='tester', moment=MOMENT)
    assert again['matched_count'] == 3
    assert again['difference_count'] == 7
    assert len(again['task_ids']) == 7
    diff_tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = "
        "'channel_settlement_diff'")
    assert len(diff_tasks) == 7

    # 忽略差异行
    no_order = by_no[4]
    with pytest.raises(OmniError) as exc:
        svc.mark_ignored(no_order['id'], {}, actor='tester', moment=MOMENT)
    assert exc.value.code == 'DIFF_REASON_REQUIRED'

    with pytest.raises(OmniError) as exc:
        svc.mark_ignored(99999, {'reason': 'x'}, actor='tester',
                         moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_LINE_NOT_FOUND'

    ignored = svc.mark_ignored(
        no_order['id'], {'reason': '财务确认无需对账'}, actor='tester',
        moment=MOMENT)
    assert ignored['success'] is True
    assert ignored['line']['match_status'] == 'ignored'
    assert ignored['line']['task_id'] in (None, '')
    assert ignored['line']['diff_reason'] == '财务确认无需对账'
    assert ignored['bill']['difference_count'] == 6
    old_task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                        [no_order['task_id']])
    assert old_task[0]['status'] == 'resolved'
    assert ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.settlement_line_ignored'")

    with pytest.raises(OmniError) as exc:
        svc.mark_ignored(by_no[1]['id'], {'reason': 'x'}, actor='tester',
                         moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_LINE_STATUS_INVALID'
    assert exc.value.http_status == 409


def test_confirm_bill_permission_idempotent_and_immutable():
    _, ds, shop_id, _ = _setup_refund_case()
    svc = ChannelSettlementService(ds)
    imported = svc.import_bill(_base_bill(shop_id, 'B-CONF'),
                               actor='tester', moment=MOMENT)
    bill_id = imported['bill']['id']

    with pytest.raises(OmniError) as exc:
        svc.confirm_bill(bill_id, {}, actor='tester',
                         permissions=['channel_settlement_bill:read'],
                         moment=MOMENT)
    assert exc.value.code == 'PERMISSION_DENIED'
    assert exc.value.http_status == 403

    confirmed = svc.confirm_bill(
        bill_id, {}, actor='tester',
        permissions=['channel_settlement_bill:confirm'], moment=MOMENT)
    assert confirmed['success'] is True
    assert confirmed['idempotent'] is False
    assert confirmed['bill']['status'] == 'confirmed'
    assert confirmed['bill']['confirmed_at'] == MOMENT
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.settlement_confirmed'")
    assert len(audits) == 1

    again = svc.confirm_bill(bill_id, {}, actor='tester', permissions=['*'],
                             moment=MOMENT)
    assert again['idempotent'] is True
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.settlement_confirmed'")
    assert len(audits) == 1

    with pytest.raises(OmniError) as exc:
        svc.match_bill(bill_id, actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_BILL_CONFIRMED'
    assert exc.value.http_status == 409

    line_id = imported['lines'][0]['id']
    with pytest.raises(OmniError) as exc:
        svc.mark_ignored(line_id, {'reason': 'x'}, actor='tester',
                         moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_BILL_CONFIRMED'

    with pytest.raises(Exception):
        ds.execute("UPDATE channel_settlement_bills SET remark = 'x' "
                   'WHERE id = ?', [bill_id])
    with pytest.raises(Exception):
        ds.execute('DELETE FROM channel_settlement_bills WHERE id = ?',
                   [bill_id])

    draft = svc.import_bill(_base_bill(shop_id, 'B-DRAFT', auto_match=False),
                            actor='tester', moment=MOMENT)
    assert draft['bill']['status'] == 'imported'
    with pytest.raises(OmniError) as exc:
        svc.confirm_bill(draft['bill']['id'], {}, actor='tester',
                         permissions=['*'], moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SETTLEMENT_STATUS_INVALID'
    assert exc.value.http_status == 409


def test_profit_inputs_readonly_no_side_effects():
    _, ds, shop_id, _ = _setup_refund_case()
    svc = ChannelSettlementService(ds)
    imported = svc.import_bill(_base_bill(shop_id, 'B-PROFIT'),
                               actor='tester', moment=MOMENT)
    svc.confirm_bill(imported['bill']['id'], {}, actor='tester',
                     permissions=['*'], moment=MOMENT)

    tables_before = set(ds.list_tables())
    audits_before = len(ds.query('SELECT id FROM audit_logs'))
    out = svc.profit_inputs({'shop_id': shop_id})
    tables_after = set(ds.list_tables())
    audits_after = len(ds.query('SELECT id FROM audit_logs'))

    assert out['readonly'] is True
    assert out['no_gl_posting'] is True
    for name in ('channel_settlement_bills', 'channel_settlement_lines',
                 'channel_after_sales'):
        assert name in out['source_tables']
    settlement = out['settlement']
    assert settlement['bill_count'] == 1
    assert settlement['confirmed_count'] == 1
    assert settlement['line_count'] == 2
    assert settlement['by_match_status'] == {'matched': 2}
    assert settlement['by_line_type']['order_income']['count'] == 1
    assert settlement['by_line_type']['order_income']['amount'] == 200.0
    assert settlement['by_line_type']['commission']['amount'] == -10.0
    assert out['fees']['commission']['count'] == 1
    assert out['order_income']['count'] == 1
    assert out['order_income']['amount'] == 200.0
    assert out['association']['linked_line_count'] == 1
    assert out['association']['unlinked_line_count'] == 1
    assert 100 in out['association']['linked_sales_order_ids']
    after_sale = out['after_sale']
    assert after_sale['case_count'] == 1
    assert after_sale['actual_refund_amount'] == 100.0
    assert after_sale['by_type']['refund_only']['count'] == 1

    assert tables_after == tables_before
    assert audits_after == audits_before


def test_invoice_unsupported_fallback_task_and_idempotent():
    _, ds, shop_id, _ = _setup_refund_case()
    svc = ChannelInvoiceService(ds)
    with pytest.raises(OmniError) as exc:
        svc.get_invoice_info(9999)
    assert exc.value.code == 'CHANNEL_ORDER_EXT_NOT_FOUND'
    assert exc.value.http_status == 404

    info = svc.get_invoice_info(100)
    assert info['uploaded'] is False
    assert info['invoice_info'] is None

    with pytest.raises(OmniError) as exc:
        svc.upload_invoice(100, {}, actor='tester', moment=MOMENT)
    assert exc.value.code == 'INVOICE_NO_REQUIRED'

    with pytest.raises(OmniError) as exc:
        svc.upload_invoice(8888, {'invoice_no': 'INV-X'}, actor='tester',
                           moment=MOMENT)
    assert exc.value.code == 'CHANNEL_ORDER_EXT_NOT_FOUND'

    payload = {'invoice_no': 'INV-TB-1', 'amount': 200,
               'buyer_name': '张三'}
    res = svc.upload_invoice(100, payload, actor='tester', moment=MOMENT)
    assert res['success'] is False
    assert res['supported'] is False
    assert res['fallback'] == 'manual'
    assert res['issues'] == ['INVOICE_UPLOAD_UNSUPPORTED']
    assert res['task_id'].startswith('CH-INV-')
    assert res['invoice_info']['upload_status'] == 'manual_pending'
    tasks = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                     [res['task_id']])
    assert len(tasks) == 1
    assert tasks[0]['alert_type'] == 'channel_invoice_upload'
    assert ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.invoice_upload_unsupported'")

    repeated = svc.upload_invoice(100, payload, actor='tester', moment=MOMENT)
    assert repeated['task_id'] == res['task_id']
    tasks = ds.query(
        "SELECT * FROM alert_events WHERE alert_type = 'channel_invoice_upload'")
    assert len(tasks) == 1
    current = svc.get_invoice_info(100)
    assert current['uploaded'] is False
    assert current['invoice_info']['upload_status'] == 'manual_pending'


def test_invoice_supported_failure_then_success_and_idempotent():
    conn, ds, _, _ = _setup_refund_case()
    adapter = FakeJdInvoiceAdapter()
    register_adapter(adapter)
    try:
        jd_shop = _create_shop(ds, 'jd', 'JD-INV')
        _create_order(conn, jd_shop, order_id=200, net_amount=300.0,
                      external_order_no='JD-EXT-200')
        svc = ChannelInvoiceService(ds)
        payload = {'invoice_no': 'INV-JD-1', 'amount': 300,
                   'buyer_tax_no': 'TAX-1'}
        failed = svc.upload_invoice(200, payload, actor='tester',
                                    moment=MOMENT)
        assert failed['success'] is False
        assert failed['supported'] is True
        assert failed['issues'] == ['INVOICE_UPLOAD_FAILED']
        assert failed['invoice_info']['upload_status'] == 'failed'
        assert failed['task_id'].startswith('CH-INV-')
        assert len(adapter.invoice_calls) == 1
        call_payload = adapter.invoice_calls[0]
        assert call_payload['sales_order_id'] == 200
        assert call_payload['external_order_no'] == 'JD-EXT-200'
        assert call_payload['invoice_no'] == 'INV-JD-1'
        assert call_payload['invoice']['buyer_tax_no'] == 'TAX-1'
        assert ds.query(
            "SELECT * FROM audit_logs WHERE action = "
            "'channel.invoice_upload_failed'")

        adapter.invoice_response = {'accepted': True,
                                    'external_ref': 'INV-REF-1',
                                    'invoice_url': 'https://example/inv.pdf'}
        ok = svc.upload_invoice(200, payload, actor='tester', moment=MOMENT)
        assert ok['success'] is True
        assert ok['supported'] is True
        assert ok['idempotent'] is False
        assert ok['external_ref'] == 'INV-REF-1'
        assert ok['invoice_info']['upload_status'] == 'uploaded'
        assert ok['issues'] == []
        assert ok['task_ids'] == []
        task = ds.query('SELECT * FROM alert_events WHERE alert_key = ?',
                        [failed['task_id']])
        assert task[0]['status'] == 'resolved'
        assert len(adapter.invoice_calls) == 2
        assert ds.query(
            "SELECT * FROM audit_logs WHERE action = "
            "'channel.invoice_uploaded'")

        repeat = svc.upload_invoice(200, payload, actor='tester',
                                    moment=MOMENT)
        assert repeat['success'] is True
        assert repeat['idempotent'] is True
        assert repeat['invoice_info']['upload_status'] == 'uploaded'
        assert len(adapter.invoice_calls) == 2

        info = svc.get_invoice_info(200)
        assert info['uploaded'] is True
        assert info['invoice_info']['external_ref'] == 'INV-REF-1'
    finally:
        unregister_adapter('jd')


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
