# -*- coding: utf-8 -*-
"""销售报价 P2 Action：行拒绝 / 批量过期 / 毛利预览

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §12 P2。
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import sales_quotation_actions as actions
from meta.tests.inventory_test_doubles import MemDS

SCHEMA = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY,
    quote_no TEXT,
    status TEXT,
    approval_status TEXT,
    org_id INTEGER,
    document_type_id INTEGER,
    valid_to TEXT,
    updated_at TEXT,
    reject_reason TEXT
);
CREATE TABLE sales_quotation_lines (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER,
    line_no TEXT,
    status TEXT,
    reject_reason TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    qty REAL,
    unit_price REAL
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    scope_bo TEXT,
    level TEXT,
    code TEXT,
    name TEXT,
    line_category TEXT,
    delivery_relevant INTEGER,
    status TEXT
);
CREATE TABLE calc_results (
    id INTEGER PRIMARY KEY,
    document_type TEXT,
    document_id INTEGER,
    document_line_id INTEGER,
    result_semantic TEXT,
    status TEXT,
    sign TEXT,
    amount REAL
);
"""


class _Result:
    def __init__(self, success=True, message=None):
        self.success = success
        self.message = message


class _Framework:
    def __init__(self, ds):
        self.ds = ds

    def execute(self, bo, action, payload):
        fields = [key for key in payload if key != 'id']
        if fields:
            self.ds.execute(
                'UPDATE sales_quotation_lines SET %s WHERE id = ?'
                % ', '.join('%s = ?' % f for f in fields),
                [payload[f] for f in fields] + [payload['id']])
        return _Result()


@pytest.fixture
def env(monkeypatch):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(SCHEMA)
    ds = MemDS(conn)
    framework = _Framework(ds)
    monkeypatch.setattr(actions, '_get_ds', lambda: ds)
    monkeypatch.setattr(actions, '_set_user_context', lambda: None)
    import meta.core.bo_framework as bo_framework_module
    monkeypatch.setattr(bo_framework_module.bo_framework, 'execute',
                        framework.execute)
    return conn, ds


def _quote(conn, quote_id=1, status='draft', valid_to='2026-12-31'):
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, status, approval_status, '
        'org_id, document_type_id, valid_to) VALUES (?, ?, ?, ?, 1, 1, ?)',
        [quote_id, 'SQ-202611-%05d' % quote_id, status, 'not_required',
         valid_to])


def _line(conn, line_id=11, quote_id=1, status='open', line_type_id=1,
          item_id=1, qty=2, unit_price=100, reject_reason=None):
    conn.execute(
        'INSERT INTO sales_quotation_lines (id, quote_id, line_no, status, '
        'reject_reason, line_type_id, item_id, qty, unit_price) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [line_id, quote_id, str(line_id * 10), status, reject_reason,
         line_type_id, item_id, qty, unit_price])


def _types(conn):
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, "
                 "name, line_category, delivery_relevant, status) VALUES "
                 "(1, 'sales_quotation', 'line', 'SQL_STD', '标准行', "
                 "'material', 1, 'active')")
    conn.execute("INSERT INTO type_definitions (id, scope_bo, level, code, "
                 "name, line_category, delivery_relevant, status) VALUES "
                 "(2, 'sales_quotation', 'line', 'SQL_TXT', '文本行', "
                 "'text', 0, 'active')")


# ---------------------------------------------------------------- 行拒绝
def test_reject_line_sets_cancelled_and_reason(env):
    conn, _ds = env
    _quote(conn)
    _line(conn)

    result = actions.reject_line_handler(
        {'sales_quotation_line_id': 11, 'reason': '客户不要这一项'})

    assert result['success'] is True
    row = conn.execute(
        'SELECT status, reject_reason FROM sales_quotation_lines WHERE id = 11'
    ).fetchone()
    assert row == ('cancelled', '客户不要这一项')


def test_reject_line_requires_reason(env):
    conn, _ds = env
    _quote(conn)
    _line(conn)

    result = actions.reject_line_handler({'sales_quotation_line_id': 11})

    assert result['success'] is False
    assert result.get('code') == 'SQ_ERR_REJECT_REASON_REQUIRED'


def test_reject_line_blocked_for_accepted_quote(env):
    conn, _ds = env
    _quote(conn, status='accepted')
    _line(conn)

    result = actions.reject_line_handler(
        {'sales_quotation_line_id': 11, 'reason': '迟到'})

    assert result['success'] is False
    assert result.get('code') == 'SQ_ERR_LINE_LOCKED'


def test_reject_line_is_idempotent(env):
    conn, _ds = env
    _quote(conn)
    _line(conn, status='cancelled', reject_reason='已拒')

    result = actions.reject_line_handler(
        {'sales_quotation_line_id': 11, 'reason': '重复'})

    assert result['success'] is True
    assert result['data']['new_status'] == 'cancelled'


# ---------------------------------------------------------------- 批量过期
def test_expire_stale_dry_run_then_execute(env):
    conn, _ds = env
    _quote(conn, quote_id=1, status='submitted', valid_to='2026-01-01')
    _quote(conn, quote_id=2, status='accepted', valid_to='2026-01-01')

    preview = actions.expire_stale_handler({'dry_run': True})
    assert preview['success'] is True
    assert preview['data']['count'] == 1
    assert conn.execute(
        'SELECT status FROM sales_quotations WHERE id = 1').fetchone()[0] \
        == 'submitted'

    executed = actions.expire_stale_handler({'dry_run': False})
    assert executed['success'] is True
    assert [row['quote_no'] for row in executed['data']['quotes']] \
        == ['SQ-202611-00001']
    statuses = dict(conn.execute(
        'SELECT id, status FROM sales_quotations').fetchall())
    assert statuses == {1: 'expired', 2: 'accepted'}


# ---------------------------------------------------------------- 毛利预览
def test_margin_preview_reads_cost_and_skips_text_lines(env):
    conn, _ds = env
    _quote(conn)
    _types(conn)
    _line(conn, line_id=11, line_type_id=1, qty=2, unit_price=100)
    _line(conn, line_id=12, line_type_id=2, item_id=None)
    conn.execute(
        "INSERT INTO calc_results (document_type, document_id, "
        "document_line_id, result_semantic, status, sign, amount) VALUES "
        "('sales_quotation', 1, 11, 'cost', 'active', '+', 150)")

    result = actions.margin_preview_handler({'sales_quotation_id': 1})

    assert result['success'] is True
    lines = result['data']['lines']
    assert len(lines) == 1
    assert lines[0]['line_id'] == 11
    assert lines[0]['revenue'] == 200.0
    assert lines[0]['cost'] == 150.0
    assert lines[0]['margin_percent'] == 25.0
    assert result['data']['total_margin_percent'] == 25.0


# ---------------------------------------------------------------- 动作预检
def test_accept_validate_does_not_change_status(env):
    conn, _ds = env
    _quote(conn, status='submitted')
    _line(conn)

    result = actions.accept_quotation_handler(
        {'sales_quotation_id': 1, 'mode': 'validate'})

    assert result['success'] is True
    assert result['data']['dry_run'] is True
    assert result['data']['new_status'] == 'accepted'
    assert conn.execute(
        'SELECT status FROM sales_quotations WHERE id = 1').fetchone()[0] \
        == 'submitted'


def test_accept_validate_rejects_illegal_state(env):
    conn, _ds = env
    _quote(conn, status='draft')
    _line(conn)

    result = actions.accept_quotation_handler(
        {'sales_quotation_id': 1, 'mode': 'validate'})

    assert result['success'] is False
    assert result['code'] == 'SQ_ERR_STATE_TRANSITION'


def test_convert_handler_passes_dry_run(monkeypatch):
    from meta.services import sales_quotation_conversion_service as conv

    captured = {}

    class _Service:
        def convert(self, quote_id, header, lines, price_mode=None,
                    dry_run=False):
            captured['dry_run'] = dry_run
            return {'dry_run': dry_run, 'line_count': 2, 'order_no': None}

    monkeypatch.setattr(conv, 'SalesQuotationConversionService', _Service)
    monkeypatch.setattr(conv, '_set_user_context', lambda: None)

    result = conv.convert_quotation_handler(
        {'quote_id': 1, 'mode': 'validate'})

    assert captured['dry_run'] is True
    assert result['success'] is True
    assert '预检' in result['message']

