# -*- coding: utf-8 -*-
"""P0-3：寄售结算生成 / 发布 / 红冲 + consignment_based 匹配。

覆盖:
  · generate 只收集 confirmed 且未被结算引用的消耗行；同期间幂等
  · issue 冻结合计；确认后再产生消耗不改变已发布单
  · reverse 释放消耗行但期间不可重建；有匹配边时拒绝
  · close / confirm_supplier 状态约束
  · 匹配侧：_open_qty 与锚点 / 来源策略 / 匹配模式
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.services.consignment_consumption_service import (
    ConsignmentConsumptionService,
)
from meta.services.consignment_settlement_service import (
    CONSIGN_INVOICED_LOCKED,
    CONSIGN_NO_CONSUMPTION,
    CONSIGN_PERIOD_CLOSED,
    CONSIGN_STATE_INVALID,
    ConsignmentSettlementError,
    ConsignmentSettlementService,
)
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.vendor_invoice_match_service import (
    MODE_CONSIGNMENT_BASED,
    VendorInvoiceMatchService,
)
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.service.consignment.test_consignment_consumption import (
    ORG_ID,
    PRICE,
    SUPPLIER_ID,
    _env,
    _payload,
)

PERIOD = {'org_id': ORG_ID, 'supplier_party_id': SUPPLIER_ID,
          'period_start': '2026-11-01', 'period_end': '2026-11-30'}


def _env_with_settlement_numbering():
    conn = _env()
    conn.execute(
        'CREATE TABLE IF NOT EXISTS type_definitions (id INTEGER PRIMARY KEY '
        'AUTOINCREMENT, code TEXT, scope_bo TEXT, level TEXT, '
        'number_sequence_id INTEGER)')
    conn.execute(
        "INSERT INTO type_definitions (code, scope_bo, level) VALUES "
        "('CSL_STD', 'consignment_settlement', 'header')")
    conn.execute(
        "INSERT INTO number_sequences (code, name, pattern, date_field, "
        "start_value, on_exhaust, status) VALUES ('CSL', '寄售结算单', "
        "'CSL-{DATE:yyyymm}-{SEQ:6}', 'period_end', 1, 'error', 'active')")
    conn.commit()
    return conn


def _consume(conn, qty, idem):
    service = ConsignmentConsumptionService(
        MemDS(conn), posting_service=InventoryPostingService(MemDS(conn)))
    created = service.create(_payload(qty=qty, idem=idem))
    service.confirm(consumption_id=created['id'])
    return created['id']


def _settlement_service(conn):
    return ConsignmentSettlementService(MemDS(conn))


# ----------------------------------------------------------------------
# generate / issue
# ----------------------------------------------------------------------
def test_generate_collects_confirmed_unsettled_lines():
    conn = _env_with_settlement_numbering()
    _consume(conn, 4, 'cns-s1')
    _consume(conn, 2, 'cns-s2')
    # 已红冲的消耗不计入
    reversed_id = _consume(conn, 1, 'cns-s3')
    ConsignmentConsumptionService(
        MemDS(conn), posting_service=InventoryPostingService(MemDS(conn))
    ).reverse(consumption_id=reversed_id)

    service = _settlement_service(conn)
    result = service.generate(dict(PERIOD))

    assert result['status'] == 'draft'
    assert result['settlement_no'].startswith('CSL-')
    assert result['line_count'] == 2
    assert result['total_qty'] == pytest.approx(6)
    assert result['total_amount'] == pytest.approx(6 * PRICE)


def test_generate_same_period_is_idempotent():
    conn = _env_with_settlement_numbering()
    _consume(conn, 2, 'cns-idem')
    service = _settlement_service(conn)

    first = service.generate(dict(PERIOD))
    second = service.generate(dict(PERIOD))

    assert second['idempotent'] is True
    assert second['id'] == first['id']
    assert second['line_count'] == 1


def test_generate_replays_claimed_key():
    """CAP-16 并发分支：同期间键已被领取 → 返回首次结果，不重复建单。"""
    from meta.core.idempotency import build_key
    from meta.core.task_idempotency import (
        claim_idempotent, complete_idempotent, ensure_idempotency_table)

    conn = _env_with_settlement_numbering()
    _consume(conn, 2, 'cns-claim')
    ds = MemDS(conn)

    key = build_key('consignment_settlement', '%s-%s-%s-%s' % (
        ORG_ID, SUPPLIER_ID, PERIOD['period_start'], PERIOD['period_end']))
    ensure_idempotency_table(ds)
    seed = {
        'id': 990001, 'settlement_no': 'CSL-SEED', 'status': 'draft',
        'total_qty': 2.0, 'total_amount': 2 * PRICE, 'idempotent': False,
    }
    with ds.transaction():
        assert claim_idempotent(ds, key) is True
        complete_idempotent(ds, key, seed)

    replay = _settlement_service(conn).generate(dict(PERIOD))
    assert replay['idempotent'] is True
    assert replay['id'] == 990001
    assert replay['settlement_no'] == 'CSL-SEED'
    assert conn.execute(
        'SELECT COUNT(*) FROM consignment_settlements').fetchone()[0] == 0


def test_generate_without_consumption_rejected():
    conn = _env_with_settlement_numbering()
    with pytest.raises(ConsignmentSettlementError) as error:
        _settlement_service(conn).generate(dict(PERIOD))
    assert error.value.rule == CONSIGN_NO_CONSUMPTION


def test_issue_freezes_totals():
    conn = _env_with_settlement_numbering()
    _consume(conn, 4, 'cns-freeze')
    service = _settlement_service(conn)
    created = service.generate(dict(PERIOD))

    issued = service.issue(settlement_id=created['id'])
    assert issued['status'] == 'issued'
    assert issued['total_qty'] == pytest.approx(4)

    # 发布后再消耗：已发布单不受影响，且同期间不重复建单
    _consume(conn, 1, 'cns-after-issue')
    again = service.issue(settlement_id=created['id'])
    regenerated = service.generate(dict(PERIOD))
    assert again['idempotent'] is True
    assert again['total_qty'] == pytest.approx(4)
    assert regenerated['id'] == created['id']
    assert regenerated['line_count'] == 1


# ----------------------------------------------------------------------
# reverse / close / confirm_supplier
# ----------------------------------------------------------------------
def test_reverse_releases_lines_and_blocks_period_regeneration():
    conn = _env_with_settlement_numbering()
    _consume(conn, 3, 'cns-rev-s')
    service = _settlement_service(conn)
    created = service.generate(dict(PERIOD))
    service.issue(settlement_id=created['id'])

    reversed_header = service.reverse(settlement_id=created['id'], reason='错结')
    assert reversed_header['status'] == 'reversed'
    assert reversed_header['line_count'] == 0

    with pytest.raises(ConsignmentSettlementError) as error:
        service.generate(dict(PERIOD))
    assert error.value.rule == CONSIGN_PERIOD_CLOSED


def test_reverse_blocked_when_invoice_matched():
    conn = _env_with_settlement_numbering()
    _consume(conn, 2, 'cns-locked')
    service = _settlement_service(conn)
    created = service.generate(dict(PERIOD))
    service.issue(settlement_id=created['id'])
    service._matched_qty = lambda line_ids: 2.0

    with pytest.raises(ConsignmentSettlementError) as error:
        service.reverse(settlement_id=created['id'])
    assert error.value.rule == CONSIGN_INVOICED_LOCKED


def test_close_and_confirm_supplier_state_rules():
    conn = _env_with_settlement_numbering()
    _consume(conn, 2, 'cns-close')
    service = _settlement_service(conn)
    created = service.generate(dict(PERIOD))

    with pytest.raises(ConsignmentSettlementError) as error:
        service.confirm_supplier(settlement_id=created['id'])
    assert error.value.rule == CONSIGN_STATE_INVALID

    with pytest.raises(ConsignmentSettlementError) as error:
        service.close(settlement_id=created['id'])
    assert error.value.rule == CONSIGN_STATE_INVALID

    service.issue(settlement_id=created['id'])
    confirmed = service.confirm_supplier(settlement_id=created['id'])
    assert confirmed['id'] == created['id']
    closed = service.close(settlement_id=created['id'])
    assert closed['status'] == 'closed'


# ----------------------------------------------------------------------
# 匹配侧
# ----------------------------------------------------------------------
def test_open_qty_routes_consignment_anchor_to_ledger_view():
    conn = _env_with_settlement_numbering()
    _consume(conn, 4, 'cns-open')
    settlement = _settlement_service(conn).generate(dict(PERIOD))
    line_id = MemDS(conn).query(
        'SELECT id FROM consignment_settlement_lines WHERE settlement_id = ?',
        [settlement['id']])[0]['id']

    matcher = VendorInvoiceMatchService(MemDS(conn))
    captured = {}

    def _fake_view(mode, anchor_id):
        captured['mode'] = mode
        captured['anchor_id'] = anchor_id
        return 2.5

    matcher._open_qty_from_view = _fake_view

    assert matcher._open_qty(
        None, MODE_CONSIGNMENT_BASED, settlement_line_id=line_id) == \
        pytest.approx(2.5)
    assert captured == {'mode': MODE_CONSIGNMENT_BASED, 'anchor_id': line_id}


def test_anchor_and_source_kind_for_consignment():
    conn = _env_with_settlement_numbering()
    matcher = VendorInvoiceMatchService(MemDS(conn))

    assert matcher._source_kind(
        {'consignment_settlement_line_id': 9}) == 'consignment_settlement_line'

    with pytest.raises(Exception) as error:
        matcher._validate_anchors([{
            'line_no': 1, 'receipt_line_id': 1,
            'consignment_settlement_line_id': 2}])
    assert getattr(error.value, 'rule', '') == 'VI_ANCHOR_CONFLICT'

    # 单独结算锚点合法
    matcher._validate_anchors([{
        'line_no': 1, 'consignment_settlement_line_id': 2}])


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
