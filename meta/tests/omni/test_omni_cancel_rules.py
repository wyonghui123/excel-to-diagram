# ALLOW_RAW_SQL: 取消规则测试复用渠道订单测试库并直插参数定义 / 更新订单履约状态
# -*- coding: utf-8 -*-
"""Spec 1 T5：未发货取消规则（allow_cancel / apply_cancel_fee）+ 预估退款接入取消。"""
from __future__ import annotations

import pytest

from meta.services.channel_common import OmniError
from meta.services.channel_order_change_service import ChannelOrderChangeService
from meta.services.omni_after_sale_service import OmniAfterSaleService
from meta.tests.ecommerce import test_channel_order_change_service as chg
from meta.tests.omni.omni_fixtures import add_rule
from meta.tests.omni.test_omni_order_flow_service import MOMENT, _create_order


class _StubRefundPort:
    def __init__(self):
        self.calls = []

    def request_refund(self, request):
        self.calls.append(dict(request))
        return {'success': True, 'refund_id': 'RF-CANCEL-1'}


def _cancel_rule(ds, rule_key='AS_CANCEL_P0', allowed=True, fee=None,
                 condition_channel='ecommerce'):
    actions = [{'type': 'allow_cancel', 'params': {'allowed': allowed}}]
    if fee is not None:
        actions.append({'type': 'apply_cancel_fee', 'params': fee})
    add_rule(
        ds, rule_key, 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': condition_channel}]},
        {'type': 'batch', 'params': {'actions': actions}},
        priority=1, channel='all', is_stop_on_match=1)


def test_cancel_disallowed_by_rule_keeps_order_status():
    conn, ds, shop_id = chg._env()
    _create_order(conn, 100, shop_id)
    _cancel_rule(ds, allowed=False)
    svc = ChannelOrderChangeService(ds)
    with pytest.raises(OmniError) as err:
        svc.cancel_order(100, reason_code='BUYER_CANCEL', actor='tester',
                         moment=MOMENT)
    assert err.value.code == 'AFTER_SALE_CANCEL_NOT_ALLOWED'
    assert err.value.http_status == 409
    status = conn.execute(
        'SELECT status FROM sales_orders WHERE id = 100').fetchone()[0]
    assert status == 'draft'


def test_cancel_fee_from_rule_and_auto_refund_idempotent():
    conn, ds, shop_id = chg._env()
    _create_order(conn, 100, shop_id)
    _cancel_rule(ds, allowed=True, fee={'rate': 0.1})
    port = _StubRefundPort()
    svc = ChannelOrderChangeService(ds, refund_port=port)
    result = svc.cancel_order(100, reason_code='BUYER_CANCEL',
                              reason='买家取消', actor='tester',
                              moment=MOMENT, notify_platform=False)
    assert result['cancelled'] is True
    assert result['order_amount'] == 200.0
    assert result['cancel_fee'] == 20.0
    assert result['refundable'] == 180.0
    assert result['cancel_refund']['status'] == 'requested'
    assert result['cancel_refund']['ok'] is True
    assert len(port.calls) == 1
    assert port.calls[0]['amount'] == 180.0
    assert port.calls[0]['idempotency_key'] == 'cancel:100'
    audit = conn.execute(
        "SELECT COUNT(*) FROM audit_logs WHERE object_type = 'sales_order' "
        "AND object_id = 100 AND action = 'order_cancel_refund'").fetchone()[0]
    assert audit == 1
    # 幂等：重复取消不再重复退款
    again = svc.cancel_order(100, actor='tester', moment=MOMENT,
                             notify_platform=False)
    assert again['idempotent'] is True
    assert len(port.calls) == 1


def test_cancel_param_fallback_and_shipped_rejection():
    conn, ds, shop_id = chg._env()
    _create_order(conn, 100, shop_id)
    _create_order(conn, 101, shop_id)
    conn.execute(
        "UPDATE sales_orders SET fulfillment_status = 'fulfilled' "
        "WHERE id = 101")
    conn.execute(
        "INSERT INTO control_parameter_defs (code, name, domain, value_type, "
        "default_value, status, description, created_at) VALUES "
        "('after_sale.cancel_fee_rate', '取消手续费率', 'sales', 'decimal', "
        "'0.05', 'active', 'test', ?)", [MOMENT])
    conn.commit()
    svc = OmniAfterSaleService(ds)
    # 无规则命中：默认允许取消，手续费走参数注册表 5%
    est = svc.estimate_cancel_refund(order_id=100, at=MOMENT)
    assert est['allowed'] is True
    assert est['order_amount'] == 200.0
    assert est['cancel_fee'] == 10.0
    assert est['refundable'] == 190.0
    # 已履约订单不允许取消
    shipped = svc.estimate_cancel_refund(order_id=101, at=MOMENT)
    assert shipped['allowed'] is False
    assert shipped['code'] == 'AFTER_SALE_CANCEL_NOT_ALLOWED'
    with pytest.raises(OmniError) as err:
        ChannelOrderChangeService(ds).cancel_order(
            101, actor='tester', moment=MOMENT, notify_platform=False)
    assert err.value.code == 'AFTER_SALE_CANCEL_NOT_ALLOWED'
