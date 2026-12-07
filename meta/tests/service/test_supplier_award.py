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

from meta.core.tenant_context import tenant_scope
from meta.services.supplier_award_service import award
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    close,
    line_awarded_qty,
    publish,
    start_evaluation,
)
from meta.services.supplier_response_service import submit_response
from meta.tests.service.test_supplier_sourcing import (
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


def test_expired_response_cannot_be_awarded(tmp_path):
    """报价有效期已过 → RESPONSE_EXPIRED（参数 allow_expired_award 默认关闭）。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        ds.execute("UPDATE supplier_responses SET valid_to = '2020-01-01' "
                   ' WHERE id = ?', [response_a])

        with pytest.raises(SupplierSourcingError) as excinfo:
            award(ds, negotiation_id,
                  [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        assert excinfo.value.code == 'RESPONSE_EXPIRED'
        assert line_awarded_qty(ds, negotiation_id) == {}
    finally:
        conn.close()


def test_award_writes_tax_amounts_and_price_validity(tmp_path):
    """授标生成 PO 时按税码重算 net/tax/gross，价格事实带有效期。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        ds.execute(
            'CREATE TABLE tax_rates ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' tax_code_id INTEGER, rate_percent REAL,'
            ' effective_from TEXT, effective_to TEXT,'
            ' tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO tax_rates (tax_code_id, rate_percent, "
                   " effective_from) VALUES (1, 13, '2020-01-01')")
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        ds.execute(
            "UPDATE supplier_response_lines SET tax_code_id = 1, "
            " valid_from = '2026-01-01', valid_to = '2026-12-31' WHERE id = ?",
            [line_a])

        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        po_line = ds.query(
            'SELECT unit_price, net_amount, tax_rate_percent, tax_amount, '
            '       gross_amount FROM purchase_order_lines')[0]
        assert po_line['unit_price'] == 10.0
        assert po_line['net_amount'] == 600.0
        assert po_line['tax_rate_percent'] == 13.0
        assert po_line['tax_amount'] == 78.0
        assert po_line['gross_amount'] == 678.0

        record = ds.query(
            'SELECT rate, currency, valid_from, valid_to FROM rate_records')[0]
        assert record['rate'] == 10.0
        assert record['currency'] == 'CNY'
        assert record['valid_from'] == '2026-01-01'
        assert record['valid_to'] == '2026-12-31'
    finally:
        conn.close()


def test_award_normalizes_currency_and_uom(tmp_path):
    """响应币 → 谈判币、响应单位 → 谈判单位后，价格事实与 PO 同币同单位。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        ds.execute("INSERT INTO uoms (id, code, name) VALUES (4, 'KG', '千克')")
        ds.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER)')
        ds.execute(
            'CREATE TABLE item_uom_conversions ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' item_id INTEGER, uom_id INTEGER, factor REAL)')
        ds.execute('INSERT INTO items (id, base_uom) VALUES (901, 4)')
        # 1 PCS = 1000 KG
        ds.execute('INSERT INTO item_uom_conversions (item_id, uom_id, factor) '
                   'VALUES (901, 3, 1000)')
        ds.execute("INSERT INTO currencies (id, code, name) "
                   "VALUES (2, 'USD', '美元')")
        ds.execute(
            'CREATE TABLE currency_rates ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' currency_id INTEGER, to_currency_id INTEGER, rate_type TEXT,'
            ' rate REAL, valid_from TEXT, valid_to TEXT)')
        ds.execute("INSERT INTO currency_rates (currency_id, to_currency_id, "
                   " rate_type, rate, valid_from) "
                   "VALUES (2, 1, 'spot', 7, '2020-01-01')")

        line_id = line_ids[0]
        ds.execute('UPDATE supplier_negotiation_lines SET uom_id = 4 '
                   ' WHERE id = ?', [line_id])
        line_a = response_line_id_of(ds, response_a, line_id)
        ds.execute('UPDATE supplier_response_lines SET uom_id = 3, '
                   ' unit_price = 5000 WHERE id = ?', [line_a])
        ds.execute('UPDATE supplier_responses SET currency_id = 2 WHERE id = ?',
                   [response_a])

        # 5000 USD/PCS ÷ 1000 (PCS→KG) × 7 (USD→CNY) = 35 CNY/KG
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 4}], user_id=1)

        po = ds.query('SELECT currency_id FROM purchase_orders')[0]
        assert po['currency_id'] == 1
        po_line = ds.query(
            'SELECT qty, uom_id, unit_price, net_amount '
            '  FROM purchase_order_lines')[0]
        assert po_line['qty'] == 4.0
        assert po_line['uom_id'] == 4
        assert po_line['unit_price'] == 35.0
        assert po_line['net_amount'] == 140.0

        record = ds.query('SELECT rate, currency FROM rate_records')[0]
        assert record['rate'] == 35.0
        assert record['currency'] == 'CNY'
    finally:
        conn.close()


def test_award_skips_price_fact_without_item_id(tmp_path):
    """无物料行不写价格事实，只留 price_fact_skipped 审计告警。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        ds.execute('UPDATE supplier_negotiation_lines SET item_id = NULL '
                   ' WHERE id = ?', [line_ids[0]])
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_tables')[0]['cnt'] == 0
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 0
        audit = ds.query(
            "SELECT extra_data FROM audit_logs WHERE object_type = "
            "'supplier_response_line' AND action = 'price_fact_skipped' "
            ' AND object_id = ?', [line_a])[0]
        assert json.loads(audit['extra_data'])['reason'] == 'missing_item_id'
    finally:
        conn.close()


def test_cross_tenant_cannot_load_or_award(tmp_path):
    """租户 2 按 id 访问租户 1 的谈判 / 响应行 → 404，且不改动任何数据。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        with tenant_scope(2):
            with pytest.raises(SupplierSourcingError) as excinfo:
                award(ds, negotiation_id,
                      [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
            assert excinfo.value.code == 'NEGOTIATION_NOT_FOUND'
            with pytest.raises(SupplierSourcingError) as close_exc:
                close(ds, negotiation_id, user_id=1)
            assert close_exc.value.code == 'NEGOTIATION_NOT_FOUND'

        assert line_awarded_qty(ds, negotiation_id) == {}
        status = ds.query(
            'SELECT status FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]['status']
        assert status == 'evaluating'
    finally:
        conn.close()
