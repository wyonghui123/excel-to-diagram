# -*- coding: utf-8 -*-
"""撤消退货行守卫：按库存流水溯源精确阻断 + 审计留痕（P0-3）。

覆盖 spec-reversal-exception-hardening-2026-12-11 §4 P0-3：
  · `_posted_by_disposition` 改按 `source_doc_type` + `source_line_id` 前缀取证，
    不再依赖 remark 文案；
  · 撤销成功写 `audit_logs(object_type='sales_order_line')`；
  · 审计写入失败入队 `AUDIT_WRITE_FAILED`（不吞掉业务结果）。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import sales_order_return_actions as sar
from meta.tests import inventory_test_doubles as inv
from meta.tests.service.sales.test_sales_return_lifecycle import (
    OPEN_LINE_ID, ORDER_ID, _row, _rows, _install_sales_schema,
)
from meta.tests.shared.db_schema import create_audit_logs
from meta.tests.shared.mocks import MemDataSource


@pytest.fixture
def conn(monkeypatch):
    db = inv.seed()
    _install_sales_schema(db)
    monkeypatch.setattr(sar, '_get_data_source', lambda: MemDataSource(db))
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)
    monkeypatch.setattr(sar, '_posting_service',
                        lambda ds: inv.posting_service(db))
    return db


def _cancel(line_ids):
    return sar.cancel_return_handler(
        {'order_id': ORDER_ID, 'line_ids': line_ids})


def test_cancel_rejects_posted_line_by_source_line_id(conn):
    """已过账处置的行按 source_line_id 阻断（remark 缺 so_line 后缀也不放行）。"""
    scrap = _row(conn, "SELECT id FROM inventory_transaction_types "
                       "WHERE code = 'SCRAP'")
    # 旧口径要求 remark 带 ';so_line=<id>' 后缀；这里只保留处置前缀，
    # 旧实现查不到该行会误放行，新口径按 source_line_id='202:1' 取证必须阻断。
    conn.execute(
        'INSERT INTO inventory_transactions (transaction_no, '
        'transaction_type_id, transaction_date, org_id, location_id, '
        'item_id, uom_id, qty, base_qty, direction, stock_status, '
        'source_doc_type, source_doc_id, source_line_id, source_event_key, '
        "remark) VALUES ('TX-SO-RET-1', ?, '2026-12-01', ?, ?, ?, ?, 1, 1, "
        "'out', 'unrestricted', 'sales_order_return', ?, ?, "
        "'evt:1', 'return_disposition=scrap')",
        [scrap['id'], inv.ORG_ID, inv.LOCATION_ID, inv.ITEM_ID, inv.UOM_ID,
         ORDER_ID, '%s:1' % OPEN_LINE_ID])
    conn.commit()

    result = _cancel([OPEN_LINE_ID])

    assert result['success'] is False
    assert result['code'] == 'RET_LINE_ALREADY_DISPOSED'
    line = _row(conn, 'SELECT status FROM sales_order_lines WHERE id = ?',
                [OPEN_LINE_ID])
    assert line['status'] == 'confirmed'


def test_cancel_ignores_remark_marker_from_other_source(conn):
    """非本来源（source_doc_type 不同）的 remark 命中不得误伤撤销。"""
    scrap = _row(conn, "SELECT id FROM inventory_transaction_types "
                       "WHERE code = 'SCRAP'")
    conn.execute(
        'INSERT INTO inventory_transactions (transaction_no, '
        'transaction_type_id, transaction_date, org_id, location_id, '
        'item_id, uom_id, qty, base_qty, direction, stock_status, '
        'source_doc_type, source_doc_id, source_line_id, source_event_key, '
        "remark) VALUES ('TX-MANUAL-1', ?, '2026-12-01', ?, ?, ?, ?, 1, 1, "
        "'out', 'unrestricted', 'manual_adjust', 1, '999:1', "
        "'manual:999:1', ?)",
        [scrap['id'], inv.ORG_ID, inv.LOCATION_ID, inv.ITEM_ID, inv.UOM_ID,
         'return_disposition=scrap;so_line=%s' % OPEN_LINE_ID])
    conn.commit()

    result = _cancel([OPEN_LINE_ID])

    assert result['success'] is True, result
    line = _row(conn, 'SELECT status FROM sales_order_lines WHERE id = ?',
                [OPEN_LINE_ID])
    assert line['status'] == 'closed'


def test_cancel_writes_line_audit_log(conn):
    """撤销成功必须落 audit_logs（object_type='sales_order_line'）。"""
    create_audit_logs(conn)

    result = _cancel([OPEN_LINE_ID])
    assert result['success'] is True

    rows = _rows(
        conn,
        "SELECT object_type, object_id, action FROM audit_logs "
        "WHERE object_type = 'sales_order_line' AND object_id = ?",
        [str(OPEN_LINE_ID)])
    assert rows, '撤销退货行未写审计日志'
    assert rows[-1]['action'] == 'cancel_return_line'


def test_cancel_audit_failure_enqueues_exception(conn, monkeypatch):
    """审计写入失败：业务仍成功，异常入队 AUDIT_WRITE_FAILED。"""
    from meta.core.action_executor import AuditLogger
    from meta.core.exception_queue import HuExceptionService

    captured = {}
    monkeypatch.setattr(AuditLogger, 'log', lambda self, *a, **k: False)

    def _fake_enqueue(self, **kwargs):
        captured.update(kwargs)
        return 1

    monkeypatch.setattr(HuExceptionService, 'enqueue', _fake_enqueue)

    result = _cancel([OPEN_LINE_ID])

    assert result['success'] is True, result
    assert captured.get('stage') == 'audit'
    assert captured.get('error_code') == 'AUDIT_WRITE_FAILED'
    assert captured.get('doc_type') == 'sales_order'
    assert captured.get('doc_id') == ORDER_ID
    assert captured.get('line_id') == OPEN_LINE_ID


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield