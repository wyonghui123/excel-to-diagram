# ALLOW_RAW_SQL: 售后镜像与执行桥单测需在内存库直插销售订单/渠道订单扩展并校验任务与审计副作用
# -*- coding: utf-8 -*-
"""B2C 电商 P2 平台售后镜像与全渠道售后执行桥（P2-T1 / P2-T2）测试。"""
from __future__ import annotations

import pytest

from meta.services.adapter_registry import (
    ChannelAdapterBase, register_adapter, unregister_adapter,
)
from meta.services.channel_after_sale_service import ChannelAfterSaleService
from meta.services.channel_common import OmniError
from meta.services.channel_shop_service import ChannelShopService
from meta.tests.ecommerce.ecommerce_fixtures import (
    CONNECTION_ID, ITEM_ID, LOCATION_ID, add_listing, build_ecom_ds,
)

MOMENT = '2026-12-15 10:00:00'


class FakeAfterSaleService:
    def __init__(self):
        self.create_calls = []
        self.refund_calls = []
        self.create_error = None
        self.refund_error = None
        self.idempotent = False
        self.pending_approval = False
        self.rejection = None
        self.execution = {'return_order_id': 8001, 'lines': []}
        self.refund_response = {
            'refund': {'provider_ref': 'RF-1', 'amount': 100,
                       'status': 'succeeded'},
        }
        self.extension_calls = []
        self.inspect_error = None
        self.inspect_response = {
            'inspection': {'disposition': 'quarantine'}}
        self.early_refund_error = None
        self.early_refund_response = {
            'refund': {'early_refund': True, 'status': 'pending_l1'}}
        self.disposition_error = None
        self.disposition_response = {'disposition': 'scrap'}

    def inspect_after_sale(self, case_id, payload, actor=None):
        self.extension_calls.append(('inspect', case_id, dict(payload)))
        if self.inspect_error:
            raise self.inspect_error
        return dict(self.inspect_response)

    def early_refund_on_first_scan(self, case_id, payload, actor=None):
        self.extension_calls.append(('early_refund', case_id, dict(payload)))
        if self.early_refund_error:
            raise self.early_refund_error
        return dict(self.early_refund_response)

    def assign_disposition(self, case_id, payload, actor=None):
        self.extension_calls.append(
            ('assign_disposition', case_id, dict(payload)))
        if self.disposition_error:
            raise self.disposition_error
        return dict(self.disposition_response)

    def create_after_sale(self, payload, actor=None):
        self.create_calls.append(dict(payload))
        if self.create_error:
            raise self.create_error
        return {
            'case': {
                'id': 501, 'case_no': 'AS-501', 'status': 'approved',
                'source_object_type': payload.get('source_object_type'),
                'source_object_id': payload.get('source_object_id'),
            },
            'prejudge': {'decision': 'allowed_static'},
            'execution': dict(self.execution),
            'rejection': self.rejection,
            'pending_approval': self.pending_approval,
            'idempotent': self.idempotent,
        }

    def request_refund(self, case_id, payload, actor=None):
        self.refund_calls.append((case_id, dict(payload)))
        if self.refund_error:
            raise self.refund_error
        return {'refund': dict(self.refund_response['refund'])}


class FakeJdAdapter(ChannelAdapterBase):
    channel_code = 'jd'

    def __init__(self, capabilities=None):
        self.evidence_calls = []
        self.label_calls = []
        self.invoice_calls = []
        self.evidence_response = {'accepted': True, 'evidence_ref': 'EV-JD-1'}
        self.label_response = {
            'accepted': True, 'label_ref': 'LB-JD-1',
            'return_tracking_no': 'RT-JD-1',
        }
        self.evidence_error = None
        self.label_error = None
        self._caps = capabilities if capabilities is not None else {
            'return_label': True, 'after_sale_evidence': True,
            'invoice_upload': True,
        }

    def capabilities(self):
        return dict(self._caps)

    def submit_after_sale_evidence(self, config, payload):
        self.evidence_calls.append(dict(payload))
        if self.evidence_error:
            raise self.evidence_error
        return dict(self.evidence_response)

    def get_return_label(self, config, payload):
        self.label_calls.append(dict(payload))
        if self.label_error:
            raise self.label_error
        return dict(self.label_response)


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


def _base_payload(shop_id, external_no='AS-1', order_no='EXT-100'):
    return {
        'shop_id': shop_id,
        'external_after_sale_no': external_no,
        'external_order_no': order_no,
        'after_sale_type': 'return_refund',
        'external_status': 'applied',
        'applied_amount': 100,
        'reason_code': 'no_reason',
        'reason_text': '不想要了',
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
        'platform_deadline_at': '2026-12-20 10:00:00',
    }


def _setup(order_id=100):
    conn, ds, shop_id = build_ecom_ds()
    add_listing(ds, shop_id, 'TB-SKU-1')
    line_id = _create_order(conn, shop_id, order_id=order_id)
    return conn, ds, shop_id, line_id


def _task_rows(ds, code):
    return ds.query('SELECT * FROM alert_events WHERE alert_key = ?', [code])


def test_sync_creates_mirror_idempotent_and_audit():
    _, ds, shop_id, line_id = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    payload = _base_payload(shop_id)

    first = svc.sync_from_platform(payload, actor='tester', moment=MOMENT)
    assert first['success'] is True
    assert first['idempotent'] is False
    assert first['issues'] == []
    assert first['mapping_missing'] is False
    assert first['task_ids'] == []
    record = first['after_sale']
    assert record['status'] == 'received'
    assert record['sales_order_id'] == 100
    item = record['items_mapping'][0]
    assert item['item_id'] == ITEM_ID
    assert item['sales_order_line_id'] == line_id
    assert record['applied_amount'] == 100.0

    audits = ds.query(
        "SELECT * FROM audit_logs WHERE object_type = 'channel_after_sale' "
        "AND action = 'channel.after_sale.synced'")
    assert len(audits) == 1

    second = svc.sync_from_platform(dict(payload), actor='tester',
                                    moment=MOMENT)
    assert second['idempotent'] is True
    assert second['after_sale_id'] == first['after_sale_id']
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE object_type = 'channel_after_sale' "
        "AND action = 'channel.after_sale.synced'")
    assert len(audits) == 1


def test_sync_forward_monotonic_and_terminal_protection():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    first = svc.sync_from_platform(
        _base_payload(shop_id, 'AS-MONO'), actor='tester', moment=MOMENT)
    aid = first['after_sale_id']
    assert first['after_sale']['status'] == 'received'

    approved = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-MONO',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'approved',
    }, actor='tester', moment=MOMENT)
    assert approved['after_sale']['status'] == 'approved'

    backward = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-MONO',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'external_status': 'applied',
    }, actor='tester', moment=MOMENT)
    assert backward['after_sale']['status'] == 'approved'

    blocked = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-MONO',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'completed',
    }, actor='tester', moment=MOMENT)
    assert 'COMPLETION_BLOCKED' in blocked['issues']
    assert blocked['after_sale']['status'] == 'approved'
    assert 'CH-AS-CMP-%s' % aid in blocked['task_ids']
    assert len(_task_rows(ds, 'CH-AS-CMP-%s' % aid)) == 1

    rejected = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-MONO',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'rejected',
    }, actor='tester', moment=MOMENT)
    assert rejected['after_sale']['status'] == 'rejected'

    reopen = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-MONO',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'received',
    }, actor='tester', moment=MOMENT)
    assert reopen['after_sale']['status'] == 'rejected'


def test_sync_ignores_readonly_execution_fields():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    payload = _base_payload(shop_id, 'AS-RO')
    payload.update({
        'internal_return_order_id': 999,
        'internal_exchange_order_id': 888,
        'refund_request_ref': 'RF-ROM-1',
    })
    result = svc.sync_from_platform(payload, actor='tester', moment=MOMENT)
    record = result['after_sale']
    assert record['internal_return_order_id'] in (None, 0)
    assert record['internal_exchange_order_id'] in (None, 0)
    assert record['refund_request_ref'] in (None, '')


def test_sync_mapping_missing_refund_exceeds_and_status_unmapped():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    result = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-BAD',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'external_status': 'WEIRD_STATUS', 'actual_refund_amount': 9999,
        'items_mapping': [{'external_sku_id': 'NO-SUCH-SKU', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = result['after_sale_id']
    assert 'MAPPING_MISSING' in result['issues']
    assert 'REFUND_EXCEEDS_REFUNDABLE' in result['issues']
    assert 'STATUS_UNMAPPED' in result['issues']
    assert result['mapping_missing'] is True
    assert result['after_sale']['status'] == 'received'
    assert result['after_sale']['actual_refund_amount'] in (None, 0)
    assert 'item_id' not in result['after_sale']['items_mapping'][0]
    assert 'CH-AS-MAP-%s' % aid in result['task_ids']
    assert 'CH-AS-AMT-%s' % aid in result['task_ids']
    assert 'CH-AS-ST-%s' % aid in result['task_ids']
    for code in ('CH-AS-MAP-%s' % aid, 'CH-AS-AMT-%s' % aid,
                 'CH-AS-ST-%s' % aid):
        assert len(_task_rows(ds, code)) == 1


def test_sync_order_missing_and_validation_errors():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    result = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-GHOST',
        'external_order_no': 'GHOST-ORDER', 'after_sale_type': 'refund_only',
        'external_status': 'applied',
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = result['after_sale_id']
    assert result['after_sale']['sales_order_id'] in (None, 0)
    assert 'CH-AS-ORD-%s' % aid in result['task_ids']
    assert len(_task_rows(ds, 'CH-AS-ORD-%s' % aid)) == 1

    with pytest.raises(OmniError) as exc:
        svc.sync_from_platform({
            'shop_id': shop_id, 'external_after_sale_no': 'AS-X',
            'external_order_no': 'EXT-100', 'after_sale_type': 'bogus',
        }, actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_AFTER_SALE_TYPE_INVALID'

    with pytest.raises(OmniError) as exc:
        svc.sync_from_platform({'shop_id': shop_id}, actor='tester',
                               moment=MOMENT)
    assert exc.value.code == 'CHANNEL_AFTER_SALE_FIELDS_REQUIRED'

    with pytest.raises(OmniError) as exc:
        svc.sync_from_platform({
            'shop_id': shop_id, 'external_after_sale_no': 'AS-NEG',
            'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
            'applied_amount': -5,
        }, actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_AFTER_SALE_AMOUNT_NEGATIVE'

    with pytest.raises(OmniError) as exc:
        svc.sync_from_platform({
            'shop_id': 9999, 'external_after_sale_no': 'AS-NOSHOP',
            'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        }, actor='tester', moment=MOMENT)
    assert exc.value.code == 'CHANNEL_SHOP_NOT_FOUND'


def test_sync_arbitration_deadline_tasks_and_check_deadlines():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    overdue = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-OVERDUE',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'external_status': 'applied', 'arbitration_status': 'buyer_requested',
        'platform_deadline_at': '2026-12-14 10:00:00',
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = overdue['after_sale_id']
    assert 'CH-AS-ARB-%s' % aid in overdue['task_ids']
    assert 'CH-AS-DL-%s' % aid in overdue['task_ids']

    normal = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-NORMAL',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'external_status': 'applied',
        'platform_deadline_at': '2026-12-30 10:00:00',
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    assert normal['task_ids'] == []

    scan = svc.check_deadlines(now_value='2026-12-15 12:00:00', actor='tester')
    assert scan['success'] is True
    kinds = {(item['after_sale_id'], item['kind']) for item in scan['overdue']}
    assert (aid, 'deadline') in kinds
    assert (aid, 'arbitration') in kinds
    assert all(item['after_sale_id'] != normal['after_sale_id']
               for item in scan['overdue'])
    assert 'CH-AS-DL-%s' % aid in scan['task_ids']

    # 首次扫描时任务已在 sync 阶段生成 → 无新任务不写审计
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.after_sale.deadline_scan'")
    assert len(audits) == 0

    # 把 now 推进到 normal 的 deadline 之后 → 新生成任务并写一次审计
    later = svc.check_deadlines(now_value='2027-01-05 10:00:00',
                                actor='tester')
    assert 'CH-AS-DL-%s' % normal['after_sale_id'] in later['task_ids']
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.after_sale.deadline_scan'")
    assert len(audits) == 1
    again = svc.check_deadlines(now_value='2027-01-05 10:00:00',
                                actor='tester')
    assert 'CH-AS-DL-%s' % normal['after_sale_id'] in again['task_ids']
    audits = ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.after_sale.deadline_scan'")
    assert len(audits) == 1


def test_bridge_refund_only_success_and_idempotent_flag():
    _, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    svc = ChannelAfterSaleService(ds, fake)
    mirror = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-RF',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'status': 'approved', 'applied_amount': 100,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = mirror['after_sale_id']

    fake.idempotent = True
    result = svc.bridge_after_sale(
        aid, {'request_refund': True}, actor='tester', moment=MOMENT)
    assert result['success'] is True
    assert result['idempotent'] is True
    assert result['case_id'] == 501
    assert result['case']['source_object_type'] == 'channel_after_sale'
    assert result['case']['source_object_id'] == str(aid)
    assert result['refund']['provider_ref'] == 'RF-1'
    after_sale = result['after_sale']
    assert after_sale['status'] == 'completed'
    assert after_sale['refund_request_ref'] == 'RF-1'
    assert after_sale['actual_refund_amount'] == 100.0

    create_payload = fake.create_calls[0]
    assert create_payload['platform_after_sale_no'] == '%s:%s' % (
        shop_id, 'AS-RF')
    assert create_payload['after_sale_type'] == 'refund_only'
    assert create_payload['source_object_type'] == 'channel_after_sale'
    assert create_payload['source_object_id'] == str(aid)
    assert create_payload['channel_after_sale_id'] == aid
    assert create_payload['auto_create'] is True
    assert create_payload['amount'] == 100
    assert fake.refund_calls[0][0] == 501

    audits = ds.query(
        "SELECT * FROM audit_logs WHERE object_type = 'channel_after_sale' "
        "AND action = 'channel.after_sale.bridged'")
    assert len(audits) == 1


def test_bridge_return_refund_exchange_reship_mapping():
    _, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    svc = ChannelAfterSaleService(ds, fake)

    def _mirror(no, after_sale_type):
        res = svc.sync_from_platform({
            'shop_id': shop_id, 'external_after_sale_no': no,
            'external_order_no': 'EXT-100', 'after_sale_type': after_sale_type,
            'external_status': 'applied', 'applied_amount': 100,
            'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
        }, actor='tester', moment=MOMENT)
        return res['after_sale_id']

    rr = _mirror('AS-RR', 'return_refund')
    out = svc.bridge_after_sale(rr, {}, actor='tester', moment=MOMENT)
    assert out['success'] is True
    assert fake.create_calls[-1]['after_sale_type'] == 'return'
    assert out['after_sale']['internal_return_order_id'] == 8001
    assert out['after_sale']['status'] == 'approved'

    ex = _mirror('AS-EX', 'exchange')
    out = svc.bridge_after_sale(ex, {}, actor='tester', moment=MOMENT)
    assert fake.create_calls[-1]['after_sale_type'] == 'exchange'
    assert out['after_sale']['internal_exchange_order_id'] == 8001
    assert out['after_sale']['status'] == 'approved'

    rs = _mirror('AS-RS', 'reship')
    out = svc.bridge_after_sale(rs, {}, actor='tester', moment=MOMENT)
    assert fake.create_calls[-1]['after_sale_type'] == 'exchange'
    assert fake.create_calls[-1]['exchange_mode'] == 'reship'
    assert out['after_sale']['internal_exchange_order_id'] == 8001

    # pending_approval 时状态推进到 processing
    fake.pending_approval = True
    fake.execution = {'return_order_id': None, 'lines': []}
    pa = _mirror('AS-PA', 'return_refund')
    out = svc.bridge_after_sale(pa, {}, actor='tester', moment=MOMENT)
    assert out['pending_approval'] is True
    assert out['after_sale']['status'] == 'processing'

    # refunding 分支（非 refund_only 且退款提交成功）
    fake.pending_approval = False
    fake.execution = {'return_order_id': 8009, 'lines': []}
    fake.refund_response = {
        'refund': {'provider_ref': 'RF-2', 'amount': 100,
                   'status': 'submitted'},
    }
    pending = _mirror('AS-PEND', 'return_refund')
    out = svc.bridge_after_sale(
        pending, {'request_refund': True}, actor='tester', moment=MOMENT)
    assert out['success'] is True
    assert out['after_sale']['status'] == 'refunding'
    assert out['after_sale']['refund_request_ref'] == 'RF-2'


def test_bridge_blocks_mapping_missing_rejected_order_missing():
    _, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    svc = ChannelAfterSaleService(ds, fake)

    missing = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-NOMAP',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'external_status': 'applied',
        'items_mapping': [{'external_sku_id': 'NO-SUCH-SKU', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    with pytest.raises(OmniError) as exc:
        svc.bridge_after_sale(missing['after_sale_id'], {}, actor='tester',
                              moment=MOMENT)
    assert exc.value.code == 'CHANNEL_AFTER_SALE_MAPPING_MISSING'
    assert exc.value.http_status == 409
    assert len(_task_rows(ds, 'CH-AS-MAP-%s' % missing['after_sale_id'])) == 1
    assert fake.create_calls == []

    rejected = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-REJ',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'status': 'rejected',
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    with pytest.raises(OmniError) as exc:
        svc.bridge_after_sale(rejected['after_sale_id'], {}, actor='tester',
                              moment=MOMENT)
    assert exc.value.code == 'CHANNEL_AFTER_SALE_STATUS_INVALID'
    assert exc.value.http_status == 409

    ghost = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-NOORDER',
        'external_order_no': 'GHOST-ORDER', 'after_sale_type': 'refund_only',
        'external_status': 'applied',
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    with pytest.raises(OmniError) as exc:
        svc.bridge_after_sale(ghost['after_sale_id'], {}, actor='tester',
                              moment=MOMENT)
    assert exc.value.code == 'CHANNEL_AFTER_SALE_ORDER_MISSING'
    assert exc.value.http_status == 409


def test_bridge_refund_failure_task_and_not_blocking():
    _, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    fake.refund_error = RuntimeError('refund gateway down')
    svc = ChannelAfterSaleService(ds, fake)
    mirror = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-RF-FAIL',
        'external_order_no': 'EXT-100', 'after_sale_type': 'refund_only',
        'status': 'approved', 'applied_amount': 50,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = mirror['after_sale_id']
    result = svc.bridge_after_sale(
        aid, {'request_refund': True}, actor='tester', moment=MOMENT)
    assert result['success'] is False
    assert 'refund gateway down' in result['refund_error']
    assert result['issues'] == ['REFUND_REQUEST_FAILED']
    assert 'CH-AS-RFD-%s' % aid in result['task_ids']
    assert len(_task_rows(ds, 'CH-AS-RFD-%s' % aid)) == 1
    assert result['after_sale']['status'] in ('received', 'approved')
    assert result['after_sale']['refund_request_ref'] in (None, '')


def test_bridge_default_lazy_loads_omni_after_sale_service():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds)
    impl = svc._after_sale()
    assert impl.__class__.__name__ == 'OmniAfterSaleService'


def test_channel_after_sale_service_injects_refund_port():
    _, ds, _shop_id, _ = _setup()

    class _Port:
        def __init__(self):
            self.calls = []

        def request_refund(self, request):
            self.calls.append(dict(request))
            return {'refund_id': 'RF-INJECT-1', 'status': 'succeeded'}

    port = _Port()
    svc = ChannelAfterSaleService(ds, refund_port=port)
    impl = svc._after_sale()
    assert impl.refund_port is port


def test_bridge_passes_through_extension_results():
    _, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    fake.execution = {
        'return_order_id': 8001, 'lines': [],
        'return_fee': {'amount': 5, 'source': 'rule'},
        'chargeback_deduction': {'amount': 10, 'reason': 'missing_tag'},
    }
    svc = ChannelAfterSaleService(ds, fake)
    mirror = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-EXT-OK',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'received', 'applied_amount': 100,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = mirror['after_sale_id']
    result = svc.bridge_after_sale(
        aid, {
            'inspect': {'as_of': MOMENT, 'inspect_qty': 1},
            'early_refund': {'as_of': MOMENT, 'risk_pass': True},
            'assign_disposition': {'as_of': MOMENT,
                                   'disposition': 'scrap'},
        }, actor='tester', moment=MOMENT)
    assert result['success'] is True
    assert result['error_code'] is None
    assert result['issues'] == []
    assert result['extensions']['apply_return_fee'] == {
        'amount': 5, 'source': 'rule'}
    assert result['extensions']['chargeback_deduction'] == {
        'amount': 10, 'reason': 'missing_tag'}
    assert result['extensions']['early_refund_on_first_scan'] == (
        fake.early_refund_response)
    assert result['extensions']['assign_disposition'] == {
        'disposition': 'scrap'}
    assert result['extension_results']['inspect'] == fake.inspect_response
    assert [call[0] for call in fake.extension_calls] == [
        'inspect', 'early_refund', 'assign_disposition']


def test_bridge_passes_through_extension_error_codes():
    _, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    fake.inspect_error = OmniError(
        'AFTER_SALE_CHARGEBACK_NO_EVIDENCE', '扣款缺少举证',
        {'reason': 'EVIDENCE_MISSING'}, http_status=409)
    fake.early_refund_error = OmniError(
        'AFTER_SALE_EARLY_REFUND_BLOCKED', '首扫即退被拦截',
        {'reason': 'RISK_NOT_PASSED',
         'fallback': 'refund_after_receipt'}, http_status=409)
    svc = ChannelAfterSaleService(ds, fake)
    mirror = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-EXT-ERR',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'received', 'applied_amount': 100,
        'items_mapping': [{'external_sku_id': 'TB-SKU-1', 'qty': 1}],
    }, actor='tester', moment=MOMENT)
    aid = mirror['after_sale_id']
    result = svc.bridge_after_sale(
        aid, {'inspect': {}, 'early_refund': {}}, actor='tester',
        moment=MOMENT)
    assert result['success'] is False
    assert result['error_code'] == 'AFTER_SALE_EARLY_REFUND_BLOCKED'
    assert 'AFTER_SALE_CHARGEBACK_NO_EVIDENCE' in result['issues']
    assert 'AFTER_SALE_EARLY_REFUND_BLOCKED' in result['issues']
    assert result['error_details']['reason'] == 'RISK_NOT_PASSED'
    assert 'CH-AS-EXT-%s-inspect' % aid in result['task_ids']
    assert 'CH-AS-EXT-%s-early_refund' % aid in result['task_ids']
    task_rows = _task_rows(ds, 'CH-AS-EXT-%s-inspect' % aid)
    assert len(task_rows) == 1


def test_evidence_submit_success_and_failure():
    conn, ds, shop_id, _ = _setup()
    fake = FakeAfterSaleService()
    svc = ChannelAfterSaleService(ds, fake)
    mirror = svc.sync_from_platform(
        _base_payload(shop_id, 'AS-EVD'), actor='tester', moment=MOMENT)
    aid = mirror['after_sale_id']

    # 淘宝默认适配器未实现举证 SPI → 失败落 task
    failed = svc.submit_evidence(aid, {'images': ['a.jpg']}, actor='tester',
                                 moment=MOMENT)
    assert failed['success'] is False
    assert failed['issues'] == ['EVIDENCE_SUBMIT_FAILED']
    assert failed['task_id'] == 'CH-AS-EVD-%s' % aid
    assert len(_task_rows(ds, 'CH-AS-EVD-%s' % aid)) == 1
    assert ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.after_sale.evidence_failed'")

    # 注册 JD 假适配器验证成功路径
    adapter = FakeJdAdapter()
    register_adapter(adapter)
    try:
        jd_shop = _create_shop(ds, 'jd', 'JD-EVD')
        add_listing(ds, jd_shop, 'JD-SKU-1')
        _create_order(conn, jd_shop, order_id=200,
                      external_order_no='JD-EXT-200')
        jd_mirror = svc.sync_from_platform({
            'shop_id': jd_shop, 'external_after_sale_no': 'AS-JD-EVD',
            'external_order_no': 'JD-EXT-200',
            'after_sale_type': 'return_refund',
            'external_status': 'applied',
            'items_mapping': [{'external_sku_id': 'JD-SKU-1', 'qty': 1}],
        }, actor='tester', moment=MOMENT)
        jd_aid = jd_mirror['after_sale_id']
        ok = svc.submit_evidence(jd_aid, {'images': ['b.jpg']},
                                 actor='tester', moment=MOMENT)
        assert ok['success'] is True
        assert ok['evidence_ref'] == 'EV-JD-1'
        assert ok['platform_evidence_refs'][-1]['type'] == (
            'evidence_submission')
        assert adapter.evidence_calls[-1]['evidence'] == {'images': ['b.jpg']}

        adapter.evidence_response = {'accepted': False,
                                     'message': 'platform rejected'}
        rejected = svc.submit_evidence(jd_aid, {'images': ['c.jpg']},
                                       actor='tester', moment=MOMENT)
        assert rejected['success'] is False
        assert rejected['issues'] == ['EVIDENCE_SUBMIT_FAILED']
        assert rejected['task_id'] == 'CH-AS-EVD-%s' % jd_aid
    finally:
        unregister_adapter('jd')


def test_return_label_unsupported_supported_and_failure():
    conn, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())

    # 适配器能力不含面单 → 不支持面单，回退自发货
    register_adapter(FakeJdAdapter(capabilities={}))
    try:
        jd_shop = _create_shop(ds, 'jd', 'JD-LBL')
        add_listing(ds, jd_shop, 'JD-SKU-1')
        _create_order(conn, jd_shop, order_id=201,
                      external_order_no='JD-EXT-201')
        mirror = svc.sync_from_platform({
            'shop_id': jd_shop, 'external_after_sale_no': 'AS-JD-LBL',
            'external_order_no': 'JD-EXT-201',
            'after_sale_type': 'return_refund',
            'external_status': 'applied',
            'items_mapping': [{'external_sku_id': 'JD-SKU-1', 'qty': 1}],
        }, actor='tester', moment=MOMENT)
        aid = mirror['after_sale_id']
        unsupported = svc.request_return_label(aid, {}, actor='tester',
                                               moment=MOMENT)
        assert unsupported['success'] is False
        assert unsupported['supported'] is False
        assert unsupported['fallback'] == 'self_ship'
        assert unsupported['issues'] == ['RETURN_LABEL_UNSUPPORTED']
        assert unsupported['task_id'] == 'CH-AS-RLB-%s' % aid
        assert len(_task_rows(ds, 'CH-AS-RLB-%s' % aid)) == 1
    finally:
        unregister_adapter('jd')

    # 注册支持面单的 JD 适配器
    adapter = FakeJdAdapter()
    register_adapter(adapter)
    try:
        ok = svc.request_return_label(
            aid, {'return_address': {'city': '杭州'}}, actor='tester',
            moment=MOMENT)
        assert ok['success'] is True
        assert ok['supported'] is True
        assert ok['label_ref'] == 'LB-JD-1'
        assert ok['platform_evidence_refs'][-1]['type'] == 'return_label'
        assert ok['after_sale']['return_tracking_no'] == 'RT-JD-1'
        assert adapter.label_calls[-1]['return_address'] == {'city': '杭州'}

        adapter.label_response = {'accepted': False,
                                  'message': 'no available carrier'}
        failed = svc.request_return_label(aid, {}, actor='tester',
                                          moment=MOMENT)
        assert failed['success'] is False
        assert failed['supported'] is True
        assert failed['issues'] == ['RETURN_LABEL_FAILED']
        assert failed['task_id'] == 'CH-AS-RLB-%s' % aid
    finally:
        unregister_adapter('jd')


def test_register_return_logistics_validation_and_forward_status():
    _, ds, shop_id, _ = _setup()
    svc = ChannelAfterSaleService(ds, FakeAfterSaleService())
    mirror = svc.sync_from_platform(
        _base_payload(shop_id, 'AS-LOG'), actor='tester', moment=MOMENT)
    aid = mirror['after_sale_id']

    with pytest.raises(OmniError) as exc:
        svc.register_return_logistics(aid, {}, actor='tester', moment=MOMENT)
    assert exc.value.code == 'RETURN_TRACKING_REQUIRED'

    with pytest.raises(OmniError) as exc:
        svc.register_return_logistics(aid, {
            'return_tracking_no': 'SF123',
            'return_shipped_at': '2026-12-15 10:00:00',
            'return_received_at': '2026-12-14 10:00:00',
        }, actor='tester', moment=MOMENT)
    assert exc.value.code == 'RETURN_TIME_INVALID'

    result = svc.register_return_logistics(aid, {
        'return_tracking_no': 'SF123',
        'return_shipped_at': '2026-12-15 10:00:00',
        'return_received_at': '2026-12-16 10:00:00',
    }, actor='tester', moment=MOMENT)
    assert result['success'] is True
    record = result['after_sale']
    assert record['return_tracking_no'] == 'SF123'
    assert record['return_shipped_at'] == '2026-12-15 10:00:00'
    assert record['return_received_at'] == '2026-12-16 10:00:00'
    assert record['status'] == 'returning'
    assert ds.query(
        "SELECT * FROM audit_logs WHERE action = "
        "'channel.after_sale.return_logistics'")

    # 终态（rejected）不可被退货物流推进
    rejected = svc.sync_from_platform({
        'shop_id': shop_id, 'external_after_sale_no': 'AS-LOG-REJ',
        'external_order_no': 'EXT-100', 'after_sale_type': 'return_refund',
        'status': 'rejected',
    }, actor='tester', moment=MOMENT)
    out = svc.register_return_logistics(
        rejected['after_sale_id'], {'return_tracking_no': 'SF999'},
        actor='tester', moment=MOMENT)
    assert out['after_sale']['status'] == 'rejected'
    assert out['after_sale']['return_tracking_no'] == 'SF999'


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
