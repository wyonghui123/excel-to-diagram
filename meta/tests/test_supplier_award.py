# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing 的临时库夹具；本文件仅用 UPDATE
#   把谈判状态复位到 evaluating 以模拟重复授标，不触碰生产库。
"""供应商授标（spec §6.4 / §11）

覆盖：
  · 行级拆分授标（同一谈判行拆给两个响应行）+ 响应头 awarded / partially_awarded；
  · `allow_over_award=0` 超量 → `AWARD_OVER_QTY`；重复授标同一响应行幂等不误报；
  · 价格事实：`rate_tables(type='quotation', source_negotiation_id,
    supplier_party_id)` + `rate_records(source_response_line_id)`，重复不重复写；
  · PO：`award_outcome='po'` 生成草稿 + 行 `source_quotation_line_id`，重复不重开 PO；
  · `award_outcome='price_only'` 不建 PO；
  · 审计：`supplier_response_line` 的 award 记录 extra_data 含
    awarded_qty / reason / negotiation_id。
"""

import json

import pytest

from meta.services.supplier_award_service import award
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    close,
    line_awarded_qty,
    publish,
    start_evaluation,
)
from meta.services.supplier_response_service import submit_response
from meta.tests.test_supplier_sourcing import (
    DUE_FUTURE,
    SUPPLIER_A,
    SUPPLIER_B,
    build_db,
    create_negotiation,
    response_line_id_of,
)

pytestmark = pytest.mark.integration


def _prepare_evaluating(tmp_path, **overrides):
    """真实流转到 evaluating，并提交两家供应商报价。

    返回 (conn, ds, 谈判 id, 谈判行 id 列表, A 的响应 id, B 的响应 id)。
    """
    conn, ds = build_db(tmp_path)
    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100, 50), supplier_ids=(SUPPLIER_A, SUPPLIER_B),
        due_at=DUE_FUTURE, **overrides)
    publish(ds, negotiation_id, user_id=1)
    close(ds, negotiation_id, user_id=1)
    start_evaluation(ds, negotiation_id, user_id=1)

    response_a = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_A,
         'lines': [
             {'negotiation_line_id': line_ids[0], 'qty': 60, 'unit_price': 10},
             {'negotiation_line_id': line_ids[1], 'qty': 50, 'unit_price': 20},
         ]},
        user_id=1)['response_id']
    response_b = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_B,
         'lines': [
             {'negotiation_line_id': line_ids[0], 'qty': 40, 'unit_price': 11},
         ]},
        user_id=1)['response_id']
    return conn, ds, negotiation_id, line_ids, response_a, response_b


def _reset_to_evaluating(ds, negotiation_id):
    """模拟重复授标：把谈判状态复位到 evaluating（真实 UI 不允许重复提交）。"""
    ds.execute("UPDATE supplier_negotiations SET status = 'evaluating' WHERE id = ?",
               [negotiation_id])


def test_split_award_across_two_response_lines(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        line_b = response_line_id_of(ds, response_b, line_ids[0])

        result = award(ds, negotiation_id, [
            {'response_line_id': line_a, 'awarded_qty': 60},
            {'response_line_id': line_b, 'awarded_qty': 40},
        ], user_id=1, reason='综合最优')

        assert result['awarded_line_count'] == 2
        assert line_awarded_qty(ds, negotiation_id) == {line_ids[0]: 100.0}

        awarded = {row['id']: row['awarded_qty'] for row in ds.query(
            'SELECT id, awarded_qty FROM supplier_response_lines '
            'WHERE id IN (?, ?)', [line_a, line_b])}
        assert awarded[line_a] == 60.0
        assert awarded[line_b] == 40.0

        statuses = {row['supplier_party_id']: row['status'] for row in ds.query(
            'SELECT supplier_party_id, status FROM supplier_responses '
            'WHERE id IN (?, ?)', [response_a, response_b])}
        # A 报了两行只中一行 → partially_awarded；B 只报一行且全中 → awarded
        assert statuses[SUPPLIER_A] == 'partially_awarded'
        assert statuses[SUPPLIER_B] == 'awarded'

        negotiation = ds.query(
            'SELECT status FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]
        assert negotiation['status'] == 'awarded'
    finally:
        conn.close()


def test_over_award_blocked_when_not_allowed(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path, allow_over_award=0)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        line_b = response_line_id_of(ds, response_b, line_ids[0])

        with pytest.raises(SupplierSourcingError) as excinfo:
            award(ds, negotiation_id, [
                {'response_line_id': line_a, 'awarded_qty': 60},
                {'response_line_id': line_b, 'awarded_qty': 50},
            ], user_id=1)

        assert excinfo.value.code == 'AWARD_OVER_QTY'
        # 失败不落任何授标痕迹
        assert line_awarded_qty(ds, negotiation_id) == {}
    finally:
        conn.close()


def test_repeat_award_is_idempotent_for_price_facts_and_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        line_b = response_line_id_of(ds, response_b, line_ids[0])
        awards = [
            {'response_line_id': line_a, 'awarded_qty': 60},
            {'response_line_id': line_b, 'awarded_qty': 40},
        ]

        first = award(ds, negotiation_id, awards, user_id=1, reason='首轮')
        assert first['award_outcome'] == 'po'
        assert len(first['purchase_order_ids']) == 2

        tables = ds.query(
            'SELECT id, type, supplier_party_id, source_negotiation_id '
            'FROM rate_tables WHERE source_negotiation_id = ? ORDER BY id',
            [negotiation_id])
        assert len(tables) == 2
        assert {row['type'] for row in tables} == {'quotation'}
        assert {row['supplier_party_id'] for row in tables} == {SUPPLIER_A, SUPPLIER_B}

        records = ds.query(
            'SELECT rate, source_response_line_id FROM rate_records '
            'WHERE rate_table_id IN ({0}) ORDER BY id'.format(
                ', '.join(str(row['id']) for row in tables)))
        assert len(records) == 2
        assert {row['source_response_line_id'] for row in records} == {line_a, line_b}
        assert {row['rate'] for row in records} == {10.0, 11.0}

        po_lines = ds.query(
            'SELECT source_quotation_line_id, price_source, qty '
            'FROM purchase_order_lines ORDER BY id')
        assert len(po_lines) == 2
        assert {row['source_quotation_line_id'] for row in po_lines} == {line_a, line_b}
        assert {row['price_source'] for row in po_lines} == {'quotation'}

        # 重复授标同一响应行：不误报超量、不重复写价格事实、不重复开 PO
        _reset_to_evaluating(ds, negotiation_id)
        award(ds, negotiation_id, awards, user_id=1, reason='首轮')

        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_tables WHERE source_negotiation_id = ?',
            [negotiation_id])[0]['cnt'] == 2
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 2
        assert ds.query('SELECT COUNT(1) AS cnt FROM purchase_orders')[0]['cnt'] == 2
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM purchase_order_lines')[0]['cnt'] == 2
    finally:
        conn.close()


def test_price_only_award_skips_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path, award_outcome='price_only')
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        result = award(ds, negotiation_id,
                       [{'response_line_id': line_a, 'awarded_qty': 100}],
                       user_id=1)

        assert result['award_outcome'] == 'price_only'
        assert result['purchase_order_ids'] == []
        assert ds.query('SELECT COUNT(1) AS cnt FROM purchase_orders')[0]['cnt'] == 0
        # 价格事实仍然落库
        assert ds.query(
            "SELECT COUNT(1) AS cnt FROM rate_tables WHERE type = 'quotation'"
        )[0]['cnt'] == 1
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 1
    finally:
        conn.close()


def test_award_writes_audit_with_qty_reason_and_negotiation(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}],
              user_id=1, reason='质量优先')

        audits = ds.query(
            "SELECT extra_data FROM audit_logs WHERE object_type = "
            "'supplier_response_line' AND action = 'award' AND object_id = ?",
            [line_a])
        assert len(audits) == 1
        extra = json.loads(audits[0]['extra_data'])
        assert extra['awarded_qty'] == 60.0
        assert extra['reason'] == '质量优先'
        assert extra['negotiation_id'] == negotiation_id
    finally:
        conn.close()
