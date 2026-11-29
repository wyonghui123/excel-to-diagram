# -*- coding: utf-8 -*-
"""CAP-23 结算 / 耗用单摘要装配测试。

锁定三类既有投影的键与顺序：
  寄售结算（settlement_no + total_qty/total_amount）
  寄售耗用 / 客户寄售（consumption_no）
"""

import pytest

pytestmark = pytest.mark.unit

from meta.core.settlement_summary import build_summary


def test_settlement_summary_keeps_field_order():
    header = {'id': '3', 'settlement_no': 'ST-1', 'status': 'draft',
              'total_qty': '12.5', 'total_amount': 100}
    data = build_summary(header, idempotent=True,
                         doc_no_field='settlement_no',
                         number_fields=('total_qty', 'total_amount'))
    assert list(data) == ['id', 'settlement_no', 'status',
                          'total_qty', 'total_amount', 'idempotent']
    assert data == {'id': 3, 'settlement_no': 'ST-1', 'status': 'draft',
                    'total_qty': 12.5, 'total_amount': 100.0,
                    'idempotent': True}


def test_consumption_summary_without_number_fields():
    header = {'id': None, 'consumption_no': 'CC-1', 'status': 'confirmed'}
    data = build_summary(header, idempotent=False,
                         doc_no_field='consumption_no')
    assert data == {'id': 0, 'consumption_no': 'CC-1',
                    'status': 'confirmed', 'idempotent': False}


def test_lines_append_line_count():
    header = {'id': 1, 'consumption_no': 'CC-2'}
    data = build_summary(header, idempotent=False,
                         doc_no_field='consumption_no',
                         lines=[{'id': 1}, {'id': 2}])
    assert data['line_count'] == 2
    assert data['lines'] == [{'id': 1}, {'id': 2}]


def test_custom_number_converter_preserves_service_semantics():
    header = {'id': 1, 'settlement_no': 'ST-2', 'total_qty': None}
    data = build_summary(header, idempotent=False,
                         doc_no_field='settlement_no',
                         number_fields=('total_qty',),
                         number=lambda value: 0.0 if value in (None, '') else float(value))
    assert data['total_qty'] == 0.0