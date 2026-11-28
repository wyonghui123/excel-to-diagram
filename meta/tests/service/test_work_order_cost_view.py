# -*- coding: utf-8 -*-
"""[工序委外 P2] work_order_cost 外协实际金额聚合。

对应 spec §9 / §17.8（T8）：
  外协实际 = vendor_invoice_line.net_amount
    → (order_line_id / receipt_line_id) → purchase_order_line
    → work_order_operation → work_order
  仅统计 line_category='subcontract' 的 PO 行；扣款行以负金额自然抵减。
"""

import pytest

from meta.tests.shared import work_order_cost_fixtures as fx


def _cost(conn):
    cursor = conn.execute(
        'SELECT * FROM work_order_cost WHERE work_order_id = 1')
    row = cursor.fetchone()
    return dict(zip([col[0] for col in cursor.description], row))


def test_outsourced_amount_sums_processing_fee_and_deduction():
    """加工费 + 扣款（负金额）净额 = 80，并计入直接成本合计。"""
    conn = fx.build()
    fx.add_invoice(conn, 1, 100, order_line_id=602)
    fx.add_invoice(conn, 2, -20, order_line_id=602)
    # 非委外 PO 行不计入
    fx.add_invoice(conn, 3, 999, order_line_id=604, line_type_id=702)

    cost = _cost(conn)
    assert cost['material_actual_amount'] == 1000.0
    assert cost['outsourced_actual_amount'] == pytest.approx(80.0)
    assert cost['total_actual_amount'] == pytest.approx(1080.0)
    conn.close()


def test_outsourced_amount_resolves_receipt_line():
    """发票行只挂收货行时，经 receipt_line.order_line_id 回溯委外 PO 行。"""
    conn = fx.build()
    fx.add_receipt_line(conn, 900, 602)
    fx.add_invoice(conn, 1, 50, receipt_line_id=900)

    cost = _cost(conn)
    assert cost['outsourced_actual_amount'] == pytest.approx(50.0)
    assert cost['total_actual_amount'] == pytest.approx(1050.0)
    conn.close()
