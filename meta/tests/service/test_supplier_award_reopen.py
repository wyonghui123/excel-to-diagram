# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing 的临时库夹具；本文件仅用 UPDATE/INSERT 构造下游状态
"""Reopen Award / 无中标 / 并发授标测试（spec §17.5）。"""

import json

import pytest

import meta.services.supplier_award_service as award_module
from meta.services.supplier_award_service import award, reopen_award
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    cancel,
    close,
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
    """流转到 evaluating 并提交两家供应商报价。"""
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


def _audit_extra(ds, negotiation_id, action):
    row = ds.query(
        'SELECT extra_data FROM audit_logs '
        ' WHERE object_type = ? AND object_id = ? AND action = ? '
        ' ORDER BY id DESC LIMIT 1',
        ['supplier_negotiation', negotiation_id, action])
    assert row, '缺少审计记录 {0}'.format(action)
    return json.loads(row[0]['extra_data'])


def test_reopen_resets_award_and_cancels_draft_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        result = reopen_award(
            ds, negotiation_id, user_id=1, reason='重新评审')

        assert result['status'] == 'evaluating'
        assert result['reset_line_count'] == 3
        assert len(result['cancelled_po_ids']) == 1

        negotiation = ds.query(
            'SELECT status, awarded_at FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]
        assert negotiation['status'] == 'evaluating'
        assert negotiation['awarded_at'] is None

        response_line = ds.query(
            'SELECT award_status, awarded_qty, award_reason, awarded_at '
            '  FROM supplier_response_lines WHERE id = ?', [line_a])[0]
        assert response_line['award_status'] == 'none'
        assert response_line['awarded_qty'] == 0
        assert response_line['award_reason'] is None
        assert response_line['awarded_at'] is None

        statuses = {row['status'] for row in ds.query(
            'SELECT status FROM supplier_responses WHERE negotiation_id = ?',
            [negotiation_id])}
        assert statuses == {'submitted'}

        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_tables '
            ' WHERE source_negotiation_id = ?', [negotiation_id])[0]['cnt'] == 0
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 0

        po = ds.query('SELECT status FROM purchase_orders')[0]
        assert po['status'] == 'cancelled'

        extra = _audit_extra(ds, negotiation_id, 'reopen_award')
        assert extra['reason'] == '重新评审'

        # 重授标可重新建单（cancelled PO 不阻断）
        again = award(ds, negotiation_id,
                      [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        assert len(again['purchase_order_ids']) == 1
        po_statuses = sorted(row['status'] for row in ds.query(
            'SELECT status FROM purchase_orders'))
        assert po_statuses == ['cancelled', 'draft']
    finally:
        conn.close()


def test_reopen_blocked_by_active_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        ds.execute("UPDATE purchase_orders SET status = 'approved'")

        with pytest.raises(SupplierSourcingError) as exc:
            reopen_award(ds, negotiation_id, user_id=1)
        assert exc.value.code == 'REOPEN_DOWNSTREAM_PO_ACTIVE'
        assert exc.value.status_code == 409

        # 失败路径无副作用
        assert ds.query(
            'SELECT award_status FROM supplier_response_lines WHERE id = ?',
            [line_a])[0]['award_status'] == 'awarded'
        assert ds.query(
            'SELECT status FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]['status'] == 'awarded'
    finally:
        conn.close()


def test_reopen_blocked_by_receipts(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        po_line = ds.query(
            'SELECT id FROM purchase_order_lines '
            ' WHERE source_quotation_line_id = ?', [line_a])[0]
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT, '
            ' line_id INTEGER, received_qty REAL DEFAULT 0,'
            ' tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO purchase_order_schedules (line_id, received_qty) '
            'VALUES (?, ?)', [po_line['id'], 1])

        with pytest.raises(SupplierSourcingError) as exc:
            reopen_award(ds, negotiation_id, user_id=1)
        assert exc.value.code == 'REOPEN_RECEIPT_EXISTS'
    finally:
        conn.close()


def test_concurrent_award_returns_409(tmp_path, monkeypatch):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        original_load = award_module._load

        def _stale_load(ds_, negotiation_id_):
            data = dict(original_load(ds_, negotiation_id_))
            data['status'] = 'evaluating'
            return data

        monkeypatch.setattr(award_module, '_load', _stale_load)
        ds.execute(
            "UPDATE supplier_negotiations SET status = 'cancelled' WHERE id = ?",
            [negotiation_id])

        with pytest.raises(SupplierSourcingError) as exc:
            award(ds, negotiation_id,
                  [{'response_line_id': line_a, 'awarded_qty': 10}], user_id=1)
        assert exc.value.code == 'CONCURRENT_AWARD'
        assert exc.value.status_code == 409

        assert ds.query(
            'SELECT award_status FROM supplier_response_lines WHERE id = ?',
            [line_a])[0]['award_status'] == 'none'
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM purchase_orders')[0]['cnt'] == 0
    finally:
        conn.close()


def test_close_without_award_cancels_lines_and_audits(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _line_ids = create_negotiation(
            ds, line_qtys=(100,), supplier_ids=(SUPPLIER_A,),
            due_at=DUE_FUTURE)
        publish(ds, negotiation_id, user_id=1)
        close(ds, negotiation_id, user_id=1,
              conclusion='无供应商满足要求', reason='价格超预算')

        lines = ds.query(
            'SELECT status FROM supplier_negotiation_lines '
            ' WHERE negotiation_id = ?', [negotiation_id])
        assert [row['status'] for row in lines] == ['cancelled']

        extra = _audit_extra(ds, negotiation_id, 'close')
        assert extra['conclusion'] == '无供应商满足要求'
        assert extra['reason'] == '价格超预算'
        assert extra['cancelled_line_count'] == 1
    finally:
        conn.close()


def test_cancel_writes_conclusion_audit(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _line_ids = create_negotiation(
            ds, line_qtys=(100,), supplier_ids=(SUPPLIER_A,),
            due_at=DUE_FUTURE)
        cancel(ds, negotiation_id, user_id=1,
               conclusion='需求取消', reason='项目暂停')

        extra = _audit_extra(ds, negotiation_id, 'cancel')
        assert extra['conclusion'] == '需求取消'
        assert extra['reason'] == '项目暂停'
    finally:
        conn.close()
