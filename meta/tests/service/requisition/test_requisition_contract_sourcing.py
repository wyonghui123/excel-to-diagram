# -*- coding: utf-8 -*-
"""请购 → 采购合同自动寻源（Wave B / 阶段 10）验收。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §2

覆盖:
  · 模式解析：显式开关优先、参数回落 off
  · 单合同全行命中 ⇒ 头带合同默认值；多合同 ⇒ 仅行级引用
  · 余量不足 / 有效期外 / 物料单位不符 / 供应商币种组织过滤 → skipped
  · 价值型行按剩余金额判断
  · 转单服务接线：auto 写 contract_id / contract_line_id / 合同价；off 保持现状
"""

from contextlib import contextmanager

import pytest

from meta.services.requisition_contract_sourcing import (
    MODE_AUTO,
    MODE_OFF,
    RequisitionContractSourcing,
)
from meta.services.requisition_po_conversion import (
    ConversionError,
    RequisitionToPoService,
)

pytestmark = pytest.mark.unit


REQUISITION = {
    'id': 11, 'requisition_no': 'PR-202611-000001', 'status': 'approved',
    'requester_org_id': 7, 'deliver_to_org_id': 8,
    'deliver_to_location_id': 3, 'need_date': '2026-11-10',
    'description': '测试需求',
}

REQ_LINES = [
    {'id': 21, 'line_no': '0001', 'line_type': 'goods', 'item_id': 101,
     'description': '物料 A', 'qty': 10, 'uom_id': 1, 'need_date': '2026-11-10',
     'deliver_to_location_id': 3, 'status': 'open'},
    {'id': 22, 'line_no': '0002', 'line_type': 'goods', 'item_id': 102,
     'description': '物料 B', 'qty': 5, 'uom_id': 1, 'need_date': '2026-11-10',
     'deliver_to_location_id': 3, 'status': 'open'},
]


def _candidate(**overrides):
    data = {
        'contract_line_id': 71, 'contract_id': 900, 'item_id': 101, 'uom_id': 1,
        'unit_price': 12.5, 'contract_qty': 1000, 'contract_amount': 0,
        'measure': 'quantity', 'line_from': '2026-01-01', 'line_to': '2026-12-31',
        'rate_table_id': None, 'supplier_party_id': 501, 'currency_id': 1,
        'payment_term_id': 7, 'purchase_org_id': 7,
        'effective_from': '2026-01-01', 'effective_to': '2026-12-31',
    }
    data.update(overrides)
    return data


class _DS:
    def __init__(self, candidates=None, consumed_qty=None, consumed_amount=None,
                 param=None):
        self.candidates = candidates or []
        self.consumed_qty = consumed_qty or {}
        self.consumed_amount = consumed_amount or {}
        self.param = param

    def query(self, sql, params=None):
        params = params or []
        if 'FROM purchase_contract_lines l' in sql:
            return [dict(c) for c in self.candidates]
        if 'v_doc_flow_consumed_qty' in sql:
            return [{'source_id': k, 'consumed_qty': v}
                    for k, v in self.consumed_qty.items()]
        if 'v_doc_flow_consumed_amount' in sql:
            return [{'source_id': k, 'consumed_amount': v}
                    for k, v in self.consumed_amount.items()]
        if 'FROM rate_tables' in sql:
            return []
        if 'FROM control_parameter_defs' in sql:
            if self.param is None:
                return []
            return [{'code': 'pc_req_autosource_mode', 'target_bo': 'purchase_contract',
                     'default_value': self.param, 'domain': 'procurement'}]
        if 'FROM control_parameter_values' in sql:
            return []
        if 'FROM requisitions WHERE id' in sql:
            return [REQUISITION] if params[0] == REQUISITION['id'] else []
        if 'FROM requisition_lines' in sql:
            return [dict(r) for r in REQ_LINES]
        if 'SUM(qty)' in sql:
            return [{'allocated': 0}]
        if "scope_bo = 'purchase_order'" in sql and "level = 'line'" in sql:
            return [{'code': c, 'id': 41} for c in params
                    if c in ('PO_GOODS', 'PO_SERVICE')]
        if "level = 'header'" in sql:
            return [{'id': 31}]
        if 'number_sequence_id' in sql or 'FROM number_sequences' in sql:
            return []
        raise AssertionError('未覆盖的查询: %s' % sql)


class _Framework:
    def __init__(self):
        self.calls = []

    @contextmanager
    def transaction(self):
        yield self

    def execute(self, object_type, action, data):
        record = dict(data)
        record['id'] = len(self.calls) + 1
        self.calls.append({'object_type': object_type, 'data': record})
        return type('_R', (), {'success': True, 'message': '',
                               'data': record})()

    def payloads(self, object_type):
        return [c['data'] for c in self.calls
                if c['object_type'] == object_type]


# ---------------- 模式 ----------------

def test_mode_prefers_explicit_then_parameter():
    service = RequisitionContractSourcing(_DS(param='off'))
    assert service.resolve_mode(True) == MODE_AUTO
    assert service.resolve_mode('auto') == MODE_AUTO
    assert service.resolve_mode(False) == MODE_OFF
    assert service.resolve_mode('off') == MODE_OFF

    assert RequisitionContractSourcing(_DS(param='auto')).resolve_mode() == MODE_AUTO
    assert RequisitionContractSourcing(_DS(param='off')).resolve_mode() == MODE_OFF
    assert RequisitionContractSourcing(_DS(param=None)).resolve_mode() == MODE_OFF


# ---------------- 匹配 ----------------

def test_single_contract_all_lines_fills_header_and_lines():
    candidates = [_candidate(), _candidate(contract_line_id=72, item_id=102)]
    result = RequisitionContractSourcing(_DS(candidates=candidates)).match(
        REQUISITION, REQ_LINES, {})

    assert result['mode'] == MODE_AUTO
    assert result['skipped'] == []
    assert result['header'] == {
        'contract_id': 900, 'supplier_party_id': 501,
        'currency_id': 1, 'payment_term_id': 7,
    }
    assert result['lines'][21] == {
        'contract_id': 900, 'contract_line_id': 71, 'unit_price': 12.5}
    assert result['lines'][22]['contract_line_id'] == 72


def test_multi_contract_keeps_line_refs_without_header_contract():
    candidates = [_candidate(), _candidate(contract_line_id=82, contract_id=901,
                                           item_id=102, supplier_party_id=502)]
    result = RequisitionContractSourcing(_DS(candidates=candidates)).match(
        REQUISITION, REQ_LINES, {})

    assert result['skipped'] == []
    assert result['header'] == {}
    assert result['lines'][21]['contract_id'] == 900
    assert result['lines'][22]['contract_id'] == 901


def test_insufficient_remaining_skips_line():
    candidates = [_candidate(contract_qty=15)]
    ds = _DS(candidates=candidates, consumed_qty={'71': 10})  # 余量 5 < 需求 10
    result = RequisitionContractSourcing(ds).match(
        REQUISITION, [REQ_LINES[0]], {})

    assert result['lines'] == {}
    assert result['header'] == {}
    assert result['skipped'] == [{'line_id': 21, 'reason': 'INSUFFICIENT_REMAINING'}]


def test_out_of_validity_skips_line():
    candidates = [_candidate(effective_to='2026-10-31', line_to=None)]
    result = RequisitionContractSourcing(_DS(candidates=candidates)).match(
        REQUISITION, [REQ_LINES[0]], {})
    assert result['skipped'][0]['reason'] == 'OUT_OF_VALIDITY'


def test_item_and_uom_must_match():
    by_item = RequisitionContractSourcing(
        _DS(candidates=[_candidate(item_id=999)])).match(
        REQUISITION, [REQ_LINES[0]], {})
    assert by_item['skipped'][0]['reason'] == 'ITEM_MISMATCH'

    by_uom = RequisitionContractSourcing(
        _DS(candidates=[_candidate(uom_id=2)])).match(
        REQUISITION, [REQ_LINES[0]], {})
    assert by_uom['skipped'][0]['reason'] == 'UOM_MISMATCH'


def test_supplier_org_currency_filters():
    mismatch = RequisitionContractSourcing(
        _DS(candidates=[_candidate(supplier_party_id=999)])).match(
        REQUISITION, [REQ_LINES[0]], {'supplier_party_id': 501})
    assert mismatch['skipped'][0]['reason'] == 'SUPPLIER_MISMATCH'

    org = RequisitionContractSourcing(
        _DS(candidates=[_candidate(purchase_org_id=8)])).match(
        REQUISITION, [REQ_LINES[0]], {})
    assert org['skipped'][0]['reason'] == 'ORG_MISMATCH'

    currency = RequisitionContractSourcing(
        _DS(candidates=[_candidate(currency_id=2)])).match(
        REQUISITION, [REQ_LINES[0]], {'currency_id': 1})
    assert currency['skipped'][0]['reason'] == 'CURRENCY_MISMATCH'


def test_value_measure_uses_remaining_amount():
    candidate = _candidate(measure='value', unit_price=10, contract_amount=1000,
                           contract_qty=0)
    short = RequisitionContractSourcing(
        _DS(candidates=[candidate],
            consumed_amount={'71': 950})).match(REQUISITION, [REQ_LINES[0]], {})
    assert short['skipped'][0]['reason'] == 'INSUFFICIENT_REMAINING'

    ok = RequisitionContractSourcing(
        _DS(candidates=[candidate],
            consumed_amount={'71': 0})).match(REQUISITION, [REQ_LINES[0]], {})
    assert ok['lines'][21]['contract_line_id'] == 71


# ---------------- 转单接线 ----------------

def test_conversion_autosource_wires_contract_refs():
    candidates = [_candidate(), _candidate(contract_line_id=72, item_id=102)]
    ds = _DS(candidates=candidates)
    framework = _Framework()
    service = RequisitionToPoService(data_source=ds, framework=framework)

    result = service.convert(11, {}, autosource=True)

    header = framework.payloads('purchase_order')[0]
    assert header['contract_id'] == 900
    assert header['supplier_party_id'] == 501
    assert header['currency_id'] == 1
    assert header['payment_term_id'] == 7
    lines = framework.payloads('purchase_order_line')
    assert lines[0]['contract_line_id'] == 71
    assert lines[0]['unit_price'] == pytest.approx(12.5)
    assert result['sourcing'] == {'mode': MODE_AUTO, 'skipped': []}


def test_conversion_off_keeps_current_behavior():
    ds = _DS(candidates=[_candidate()])
    framework = _Framework()
    service = RequisitionToPoService(data_source=ds, framework=framework)

    with pytest.raises(ConversionError) as ei:
        service.convert(11, {}, autosource=False)
    assert ei.value.code == 'INVALID_ARGUMENT'

    result = service.convert(11, {'supplier_party_id': 501, 'currency_id': 1},
                             autosource=False)
    assert result['sourcing']['mode'] == MODE_OFF
    header = framework.payloads('purchase_order')[0]
    assert 'contract_id' not in header
    assert framework.payloads('purchase_order_line')[0]['unit_price'] == 0
    assert 'contract_line_id' not in framework.payloads('purchase_order_line')[0]


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(autouse=True)
def _p2_bind_platform_ds(tmp_path):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        _tds.make_ds(tmp_path, 'bind.db')
    yield
