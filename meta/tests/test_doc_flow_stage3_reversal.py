# -*- coding: utf-8 -*-
"""DOC_FLOW 阶段 3 冲销统一验收

依据: docs/specs/spec-doc-flow-end-to-end-2026-11-05.md §3.4 / §5.4 / §6 阶段 3 / AC-13

覆盖:
  · 收货整单红冲：原「收货行 → 入库事务」边置 reversed，红字边落库（业务锚 = 红字单）
  · 边表缺失时红冲降级：不阻断收货红冲
  · reverse_edges_by_source：全部冲销后消耗视图归零；二次调用 0 新增（幂等）
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.doc_flow_attach import (reverse_edges_by_source,
                                       reverse_edges_by_target)
from meta.migrations import v215__doc_flow_stage2_rules as v215
from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.tests.receipt_test_doubles import MemDS, seeded_db

DOC_TYPE_STD = 1
RULE_ID = 'receipt_line_to_inventory_txn'


class _DS(MemDS):
    """补 insert：红字冲销引擎写边走 DataSource.insert。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _flow_tables(conn):
    conn.execute(v215.EDGE_TABLE_DDL)
    for _, ddl in v215.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v215.CONSUMED_VIEW_DDL)


def _post_receipt(conn, qty=100.0):
    svc = _DS(conn)
    receipt = ReceiptService(svc).create_receipt(
        {'document_type_id': DOC_TYPE_STD, 'receipt_date': '2026-11-01',
         'source_doc_id': 1}, [{'schedule_id': 1, 'qty_received': qty}])
    ReceiptService(svc).post(receipt['id'])
    return receipt


def _insert_edge(conn, edge_id, source_id, target_id, qty,
                 status='active', sign='normal', rule_id=RULE_ID):
    conn.execute(
        'INSERT INTO doc_flow_edges (id, source_bo, source_id, source_item, '
        'target_bo, target_id, target_item, quantity, amount, currency, unit, '
        'quantity_sign, rule_id, derived_at, derived_by, status, pool, '
        'source_instance_id, target_instance_id, derive_key) VALUES '
        '(?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [edge_id, 'receipt_line', str(source_id), '', 'inventory_transaction',
         str(target_id), str(source_id), qty, '', '3', sign, rule_id,
         '2026-11-01', 'tester', status, 'inventory_receipt', '', '', ''])


def _edge_rows(conn):
    return _DS(conn).query('SELECT * FROM doc_flow_edges ORDER BY id')


def _consumed(conn, source_id):
    rows = _DS(conn).query(
        'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
        "WHERE source_bo='receipt_line' AND source_id=? AND source_item='' "
        "AND pool='inventory_receipt'", [str(source_id)])
    return float(rows[0]['consumed_qty']) if rows else 0.0


def test_reverse_marks_edge_reversed_and_writes_red_edge():
    conn = seeded_db()
    _flow_tables(conn)
    original = _post_receipt(conn)
    line_id = _DS(conn).query(
        'SELECT id FROM receipt_lines WHERE receipt_id = ?',
        [original['id']])[0]['id']
    _insert_edge(conn, 'edge-1', line_id, 900, 100.0)

    result = ReceiptService(_DS(conn)).reverse(original['id'])
    red_id = result['reversal_receipt_id']

    rows = _edge_rows(conn)
    assert len(rows) == 2
    by_id = {row['id']: row for row in rows}
    # 单一事实模型：原边保持 active，冲销以补偿边追加
    assert by_id['edge-1']['status'] == 'active'

    comp = [row for row in rows if row['edge_kind'] == 'reversal']
    assert len(comp) == 1
    assert comp[0]['rule_id'] == '%s#rev:%s' % (RULE_ID, red_id)
    assert comp[0]['derive_key'] == 'rev:edge-1:%s' % red_id
    assert comp[0]['quantity'] == pytest.approx(100.0)
    assert comp[0]['quantity_sign'] == 'red'
    assert comp[0]['status'] == 'active'
    assert _consumed(conn, line_id) == 0.0

    # 原单已置 reversed：状态守卫先于红字单守卫拒绝重复冲销
    with pytest.raises(ReceiptError) as exc:
        ReceiptService(_DS(conn)).reverse(original['id'])
    assert exc.value.rule == 'RC_STATE_INVALID'


def test_reverse_degrades_without_edge_table():
    conn = seeded_db()
    original = _post_receipt(conn)

    result = ReceiptService(_DS(conn)).reverse(original['id'])

    assert result['status'] == 'reversed'


def test_reverse_edges_by_source_is_idempotent_and_resets_view():
    conn = seeded_db()
    _flow_tables(conn)
    _insert_edge(conn, 'edge-a', 7, 900, 10.0)
    _insert_edge(conn, 'edge-b', 7, 901, 20.0)
    assert _consumed(conn, 7) == pytest.approx(30.0)

    count = reverse_edges_by_source(
        _DS(conn), RULE_ID, 'receipt_line', 7, ref_id='RED-1',
        derived_by='receipt_service')

    assert count == 2
    assert _consumed(conn, 7) == 0.0
    assert len(_edge_rows(conn)) == 4
    assert all(row['status'] == 'active' for row in _edge_rows(conn))
    assert len([row for row in _edge_rows(conn)
                if row['edge_kind'] == 'reversal']) == 2

    # 同一 ref 重放 → 0 新增、0 变更（幂等）
    assert reverse_edges_by_source(
        _DS(conn), RULE_ID, 'receipt_line', 7, ref_id='RED-1') == 0
    assert len(_edge_rows(conn)) == 4


def test_reverse_edges_by_target_is_idempotent_and_resets_view():
    """反冲方向对称：按下游行归还上游额度（订单行改量 / 删行的基础能力）。"""
    conn = seeded_db()
    _flow_tables(conn)
    # 两条边来自不同源行（11 / 12），但都消耗同一个下游行（900）
    _insert_edge(conn, 'edge-t1', 11, 900, 10.0)
    _insert_edge(conn, 'edge-t2', 12, 900, 20.0)
    assert _consumed(conn, 11) == pytest.approx(10.0)
    assert _consumed(conn, 12) == pytest.approx(20.0)

    count = reverse_edges_by_target(
        _DS(conn), RULE_ID, 'inventory_transaction', 900, ref_id='SO-EDIT-1',
        derived_by='sales_order_service')

    assert count == 2
    assert _consumed(conn, 11) == 0.0
    assert _consumed(conn, 12) == 0.0
    assert len(_edge_rows(conn)) == 4
    assert all(row['status'] == 'active' for row in _edge_rows(conn))
    assert len([row for row in _edge_rows(conn)
                if row['edge_kind'] == 'reversal']) == 2

    # 同一 ref 重放 → 0 新增、0 变更（幂等）
    assert reverse_edges_by_target(
        _DS(conn), RULE_ID, 'inventory_transaction', 900,
        ref_id='SO-EDIT-1') == 0
    assert len(_edge_rows(conn)) == 4


def test_reverse_edges_by_target_degrades_without_edge_table():
    """边表缺失时与 attach 同口径：只告警，返回 0，不抛错。"""
    conn = seeded_db()

    assert reverse_edges_by_target(
        _DS(conn), RULE_ID, 'inventory_transaction', 900, ref_id='SO-EDIT-1') == 0
