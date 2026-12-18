# -*- coding: utf-8 -*-
"""寄售结算「消耗建议」导出（P2-1）。

覆盖：
    - 工作簿结构（标题 / 表头字段 / 明细列）
    - 状态门禁（draft 拒绝、closed 允许）
    - 单据不存在
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.api.consignment_settlement_api import (
    LINE_COLUMNS, build_advice_workbook)
from meta.services.consignment_settlement_service import (
    ConsignmentSettlementError, ConsignmentSettlementService)


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class _FakeDS:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.queries = []

    def query(self, sql, params=None):
        # 参数统一转 list，避免守卫内部 tuple 化影响断言口径
        self.queries.append((sql, list(params or [])))
        return self.rows


def _header(status='issued'):
    return {
        'id': 7,
        'settlement_no': 'CSL-202611-000001',
        'period_start': '2026-11-01',
        'period_end': '2026-11-30',
        'status': status,
        'total_qty': 12,
        'total_amount': 240,
    }


def _lines():
    return [{
        'line_no': 1,
        'consumption_no': 'CNS-202611-000003',
        'consumption_date': '2026-11-12',
        'item_id': 31,
        'item_name': '钢棒',
        'lot_no': 'B001',
        'qty': 12,
        'uom_id': 2,
        'unit_price': 20,
        'amount': 240,
        'price_source': 'rate_record',
    }]


def test_workbook_structure():
    workbook = build_advice_workbook(
        {'header': _header(), 'lines': _lines()})
    sheet = workbook.active

    assert sheet.title == '消耗建议'
    assert sheet['A1'].value.startswith('供应商寄售消耗建议')
    assert sheet['A2'].value == '结算单号'
    assert sheet['B2'].value == 'CSL-202611-000001'

    header_row = next(
        row for row in sheet.iter_rows(min_row=1, max_row=sheet.max_row)
        if row[0].value == '行号')
    values = [cell.value for cell in header_row]
    # 列顺序/标题以导出模板 LINE_COLUMNS 为真源，避免这里再抄一份
    assert values == [label for _, label, _ in LINE_COLUMNS]

    data_row = [cell.value for cell in sheet[header_row[0].row + 1]]
    assert data_row[0] == 1
    assert data_row[1] == 'CNS-202611-000003'
    assert data_row[4] == '钢棒'
    assert data_row[9] == 240


def test_draft_settlement_cannot_export(monkeypatch):
    service = ConsignmentSettlementService(data_source=_FakeDS())
    monkeypatch.setattr(service, '_load_header',
                        lambda **kwargs: _header(status='draft'))

    with pytest.raises(ConsignmentSettlementError) as exc:
        service.advice_data(7)
    assert exc.value.rule == 'CONSIGN_STATE_INVALID'


def test_missing_settlement_is_rejected(monkeypatch):
    service = ConsignmentSettlementService(data_source=_FakeDS())
    monkeypatch.setattr(service, '_load_header', lambda **kwargs: None)

    with pytest.raises(ConsignmentSettlementError) as exc:
        service.advice_data(999)
    assert exc.value.rule == 'CONSIGN_NOT_FOUND'


def test_closed_settlement_exports_lines(monkeypatch):
    ds = _FakeDS(rows=_lines())
    service = ConsignmentSettlementService(data_source=ds)
    monkeypatch.setattr(service, '_load_header',
                        lambda **kwargs: _header(status='closed'))

    data = service.advice_data(7)
    assert data['header']['settlement_no'] == 'CSL-202611-000001'
    assert data['lines'][0]['item_name'] == '钢棒'
    assert ds.queries and ds.queries[0][1] == [7]
