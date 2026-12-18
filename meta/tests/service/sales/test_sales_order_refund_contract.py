# -*- coding: utf-8 -*-
"""T18 退款 L1 契约：请求 API / 结果事件 / 读时投影 / 三方对账。

依据 spec v39 §6.6.9。OMS 侧不落退款账本，refund_status 全部读时派生；
L1 事实由 `get_refund_port()` 注入的假端口提供。
"""

import os
from datetime import date
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services import sales_order_refund_service as sorf
from meta.tests.shared.mocks import MemDataSource

RETURN_TYPE_ID = 501
STANDARD_TYPE_ID = 502
EXCHANGE_TYPE_ID = 503
AS_OF = date(2026, 2, 1)

_DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    level TEXT,
    scope_bo TEXT,
    document_category TEXT
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    document_type_id INTEGER,
    status TEXT DEFAULT 'confirmed',
    refund_mode TEXT,
    currency_code TEXT,
    tenant_id INTEGER DEFAULT 1
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_no TEXT,
    qty REAL,
    qty_authorized REAL,
    unit_price REAL,
    gross_amount REAL,
    status TEXT DEFAULT 'open',
    credit_action TEXT DEFAULT 'credit',
    replacement_action TEXT DEFAULT 'none',
    tenant_id INTEGER DEFAULT 1,
    created_at TEXT
);
"""


class _FakeClock:
    def __init__(self):
        self.now = 1_000_000.0

    def time(self):
        return self.now


class FakePort:
    def __init__(self, facts=None):
        self.facts = facts or {'credit_notes': [],
                               'credit_lines': [],
                               'refund_executions': []}
        self.requests = []
        self.sync_calls = []
        self.reject = None

    def get_facts(self, tenant_id, return_line_ids=None):
        return self.facts

    def request_refund(self, payload):
        self.requests.append(payload)
        if self.reject is not None:
            return self.reject
        return {'success': True, 'data': {'credit_note_id': 900,
                                          'status': 'draft'}}

    def sync_pending(self, tenant_id):
        self.sync_calls.append(tenant_id)


def _make_facts(items):
    """items: {line, credited, exec_status?, exec_amount?, retryable?, draft?}"""
    notes, credit_lines, executions = [], [], []
    for idx, item in enumerate(items, start=1):
        note_id = 9000 + idx
        credit_line_id = 8000 + idx
        notes.append({'id': note_id, 'currency': 'CNY',
                      'status': 'draft' if item.get('draft') else 'posted'})
        credit_lines.append({
            'id': credit_line_id,
            'credit_note_id': note_id,
            'source_document_type': 'sales_order_line',
            'source_document_id': item['line'],
            'amount': str(item['credited']),
            'currency': 'CNY',
        })
        status = item.get('exec_status')
        if status:
            executions.append({
                'id': 7000 + idx,
                'credit_line_id': credit_line_id,
                'amount': str(item.get('exec_amount', item['credited'])),
                'status': status,
                'external_ref': 'EXT-%d' % idx,
                'retryable': item.get('retryable', True),
                'updated_at': '2026-01-02T00:00:00+00:00',
            })
    return {'credit_notes': notes, 'credit_lines': credit_lines,
            'refund_executions': executions}


def _install_schema(conn):
    conn.executescript(_DDL)
    conn.executemany(
        'INSERT INTO type_definitions (id, code, name, level, scope_bo, '
        'document_category) VALUES (?, ?, ?, ?, ?, ?)',
        [(RETURN_TYPE_ID, 'RE', '退货订单', 'header', 'sales_order', 'return'),
         (STANDARD_TYPE_ID, 'SO', '标准订单', 'header', 'sales_order',
          'standard')])
    conn.executemany(
        'INSERT INTO sales_orders (id, order_no, document_type_id, status, '
        'refund_mode, currency_code, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [(101, 'SO-RET-101', RETURN_TYPE_ID, 'confirmed', 'physical', 'CNY', 1),
         (103, 'SO-RET-103', RETURN_TYPE_ID, 'confirmed', 'credit_only', 'CNY', 1),
         (104, 'SO-104', STANDARD_TYPE_ID, 'confirmed', 'physical', 'CNY', 1),
         (105, 'SO-RET-105', RETURN_TYPE_ID, 'confirmed', 'physical', 'CNY', 1)])
    rows = [
        # id, order, line_no, qty, qty_authorized, unit_price, gross, status,
        # credit_action, replacement_action, tenant, created_at
        (201, 101, '0010', 5, 5, 100, -500, 'open', 'credit', 'none', 1,
         '2026-01-01'),
        (202, 101, '0020', 3, 1, 100, -300, 'open', 'credit', 'none', 1,
         '2026-01-01'),
        (203, 101, '0030', 2, 2, 50, -100, 'open', 'credit', 'none', 1,
         '2026-01-01'),
        (204, 101, '0040', 1, 0, 100, -100, 'open', 'credit', 'none', 1,
         '2026-01-01'),
        (205, 101, '0050', 1, 1, 100, -100, 'open', 'credit', 'replace', 1,
         '2026-01-01'),
        (206, 101, '0060', 1, 1, 100, -100, 'open', 'no_credit', 'none', 1,
         '2026-01-01'),
        (207, 101, '0070', 1, 1, 100, -100, 'cancelled', 'credit', 'none', 1,
         '2026-01-01'),
        (208, 103, '0010', 2, None, 50, -100, 'open', 'credit', 'none', 1,
         '2026-01-01'),
        (209, 104, '0010', 1, 1, 100, -100, 'open', 'credit', 'none', 1,
         '2026-01-01'),
        (210, 105, '0010', 1, 1, 80, -80, 'open', 'credit', 'replace', 1,
         '2026-01-01'),
        # T+3 宽限期内，不参与对账
        (211, 101, '0080', 1, 1, 100, -100, 'open', 'credit', 'none', 1,
         '2026-01-31'),
    ]
    conn.executemany(
        'INSERT INTO sales_order_lines (id, order_id, line_no, qty, '
        'qty_authorized, unit_price, gross_amount, status, credit_action, '
        'replacement_action, tenant_id, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', rows)


@pytest.fixture
def conn():
    db = _p2_mem_conn()
    _install_schema(db)
    sorf.reset_cache()
    yield db
    db.close()


@pytest.fixture
def port(monkeypatch, conn):
    fake = FakePort()
    monkeypatch.setattr(sorf, '_get_data_source', lambda: MemDataSource(conn))
    monkeypatch.setattr(sorf, 'get_refund_port', lambda: fake)
    monkeypatch.setattr(sorf, 'current_tenant_id', lambda: 1)
    return fake


def _status(order_id=101, line_ids=None):
    params = {'order_id': order_id, 'tenant_id': 1}
    if line_ids:
        params['line_ids'] = line_ids
    return sorf.refund_status_handler(params)


# ── 行级映射 ────────────────────────────────────────────────────────────────

def test_full_refund_refunded(port):
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'succeeded'}])
    result = _status(line_ids=[201])
    assert result['success'] is True
    line = result['data']['lines'][0]
    assert line['refund_status'] == 'refunded'
    assert line['expected_amount'] == '500.00'
    assert line['credited_amount'] == '500.00'
    assert line['refunded_amount'] == '500.00'
    assert result['data']['refund_status'] == 'refunded'


def test_partial_refund(port):
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'succeeded',
                               'exec_amount': 200}])
    line = _status(line_ids=[201])['data']['lines'][0]
    assert line['refund_status'] == 'partial'
    assert line['refunded_amount'] == '200.00'


def test_authorized_qty_scales_expected(port):
    # 行 202：行金额 -300，授权 1/3 ⇒ 应退 100
    port.facts = _make_facts([{'line': 202, 'credited': 100,
                               'exec_status': 'succeeded'}])
    line = _status(line_ids=[202])['data']['lines'][0]
    assert line['expected_amount'] == '100.00'
    assert line['refund_status'] == 'refunded'


def test_draft_credit_is_pending(port):
    port.facts = _make_facts([{'line': 201, 'credited': 500, 'draft': True}])
    line = _status(line_ids=[201])['data']['lines'][0]
    assert line['refund_status'] == 'pending'


def test_failed_retryable_stays_pending(port):
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'failed', 'exec_amount': 0}])
    line = _status(line_ids=[201])['data']['lines'][0]
    assert line['refund_status'] == 'pending'


def test_failed_non_retryable_rejected(port):
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'failed', 'exec_amount': 0,
                               'retryable': False}])
    line = _status(line_ids=[201])['data']['lines'][0]
    assert line['refund_status'] == 'rejected'


def test_retry_success_after_failure(port):
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'failed', 'exec_amount': 0}])
    assert _status(line_ids=[201])['data']['lines'][0]['refund_status'] == 'pending'
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'succeeded'}])
    assert _status(line_ids=[201])['data']['lines'][0]['refund_status'] == 'refunded'


def test_credit_only_has_no_cash_leg(port):
    # 订单 103：credit_only，贷项过账即完成
    port.facts = _make_facts([{'line': 208, 'credited': 100}])
    line = _status(order_id=103, line_ids=[208])['data']['lines'][0]
    assert line['refund_status'] == 'refunded'


def test_no_facts_is_none(port):
    line = _status(line_ids=[203])['data']['lines'][0]
    assert line['refund_status'] == 'none'


def test_waived_lines_are_none(port):
    # 205 replace / 206 no_credit：不发退款，也不参与投影金额
    lines = _status(line_ids=[205, 206])['data']['lines']
    assert [l['refund_status'] for l in lines] == ['none', 'none']
    assert [l['expected_amount'] for l in lines] == ['0.00', '0.00']


def test_header_aggregation():
    assert sorf.derive_refund_status([]) == 'none'
    assert sorf.derive_refund_status(['none', 'none']) == 'none'
    assert sorf.derive_refund_status(['refunded', 'refunded']) == 'refunded'
    assert sorf.derive_refund_status(['rejected', 'rejected']) == 'rejected'
    assert sorf.derive_refund_status(['refunded', 'partial']) == 'partial'
    assert sorf.derive_refund_status(['refunded', 'pending']) == 'pending'
    assert sorf.derive_refund_status(['refunded', 'rejected']) == 'pending'


def test_status_rejects_non_return_order(port):
    result = _status(order_id=104)
    assert result['success'] is False
    assert result['code'] == 'RETURN_ORDER_NOT_FOUND'


def test_exchange_order_follows_return_refund_contract(conn, port):
    """R18：换货单（document_category=exchange）复用退货退款契约。

    换货行 replacement_action=replace 不产生退款腿，其余行按退货口径派生。
    建单与 source_order_id 关联流程未实现（gap），此处只锁契约边界。
    """
    conn.execute(
        'INSERT INTO type_definitions (id, code, name, level, scope_bo, '
        'document_category) VALUES (?, ?, ?, ?, ?, ?)',
        [EXCHANGE_TYPE_ID, 'EX', '换货订单', 'header', 'sales_order', 'exchange'])
    conn.execute(
        'INSERT INTO sales_orders (id, order_no, document_type_id, status, '
        'refund_mode, currency_code, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [106, 'SO-EX-106', EXCHANGE_TYPE_ID, 'confirmed', 'physical', 'CNY', 1])
    conn.executemany(
        'INSERT INTO sales_order_lines (id, order_id, line_no, qty, '
        'qty_authorized, unit_price, gross_amount, status, credit_action, '
        'replacement_action, tenant_id, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [(212, 106, '0010', 1, 1, 80, -80, 'open', 'credit', 'replace', 1,
          '2026-01-01'),
         (213, 106, '0020', 1, 1, 80, -80, 'open', 'credit', 'none', 1,
          '2026-01-01')])
    port.facts = _make_facts([{'line': 213, 'credited': 80,
                               'exec_status': 'succeeded'}])

    result = _status(order_id=106)

    assert result['success'] is True, result
    assert result['data']['order_id'] == 106
    lines = {row['line_id']: row for row in result['data']['lines']}
    # 换货行（replace）不退款
    assert lines[212]['refund_status'] == 'none'
    # 普通行按退货口径派生
    assert lines[213]['refund_status'] == 'refunded'


# ── 60s 缓存 ────────────────────────────────────────────────────────────────

def test_status_cache_ttl(monkeypatch, port):
    clock = _FakeClock()
    monkeypatch.setattr(sorf, 'time', clock)
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'succeeded'}])

    first = _status()
    assert '缓存' not in first['message']

    second = _status()
    assert '缓存' in second['message']

    clock.now += sorf.CACHE_TTL_SECONDS + 1
    third = _status()
    assert '缓存' not in third['message']
    line_201 = next(l for l in third['data']['lines'] if l['line_id'] == 201)
    assert line_201['refund_status'] == 'refunded'


# ── 请求 API ────────────────────────────────────────────────────────────────

def _request(line_id=201, amount=500, **extra):
    params = {'return_order_id': 101, 'return_line_id': line_id,
              'amount': amount, 'tenant_id': 1}
    params.update(extra)
    return sorf.request_refund_handler(params)


def test_request_success_forwards_idempotency(port):
    result = _request()
    assert result['success'] is True
    payload = port.requests[0]
    assert payload['idempotency_key'] == '1:101:201:1'
    assert payload['amount'] == '500.00'
    assert payload['authorized_amount'] == '500.00'
    assert result['data']['idempotency_key'] == '1:101:201:1'


def test_request_seq_changes_idempotency(port):
    _request(refund_seq=2)
    assert port.requests[0]['idempotency_key'] == '1:101:201:2'


def test_request_exceeds_cap_rejected(port):
    result = _request(amount=600)
    assert result['success'] is False
    assert result['code'] == 'REFUND_EXCEEDS_AUTHORIZED'
    assert port.requests == []


def test_request_respects_partial_authorized_qty(port):
    # 行 202 授权 1/3 ⇒ 上限 100
    ok = _request(line_id=202, amount=100)
    assert ok['success'] is True
    over = _request(line_id=202, amount=100.5)
    assert over['code'] == 'REFUND_EXCEEDS_AUTHORIZED'


def test_request_cancelled_line_rejected(port):
    result = _request(line_id=207)
    assert result['code'] == 'RETURN_LINE_CANCELLED'


def test_request_waived_line_rejected(port):
    assert _request(line_id=205)['code'] == 'REFUND_NOT_REQUIRED'
    assert _request(line_id=206)['code'] == 'REFUND_NOT_REQUIRED'


def test_request_credit_only_rejected(port):
    params = {'return_order_id': 103, 'return_line_id': 208,
              'amount': 100, 'tenant_id': 1}
    assert sorf.request_refund_handler(params)['code'] == 'REFUND_CREDIT_ONLY'


def test_request_non_return_order(port):
    params = {'return_order_id': 104, 'return_line_id': 209,
              'amount': 100, 'tenant_id': 1}
    assert sorf.request_refund_handler(params)['code'] == 'RETURN_ORDER_NOT_FOUND'


def test_request_zero_authorized_rejected(port):
    assert _request(line_id=204, amount=10)['code'] == 'NO_AUTHORIZED_QTY'


def test_request_port_rejection(port):
    port.reject = {'success': False, 'message': 'L1 拒绝', 'code': 'L1_DENIED'}
    result = _request()
    assert result['success'] is False
    assert result['code'] == 'L1_DENIED'


def test_request_without_port(monkeypatch, port):
    monkeypatch.setattr(sorf, 'get_refund_port', lambda: None)
    assert _request()['code'] == 'REFUND_PORT_UNAVAILABLE'


# ── 结果事件 ────────────────────────────────────────────────────────────────

def test_event_idempotent(conn, port):
    payload = {'external_ref': 'EXT-EVT-1', 'return_order_id': 101,
               'credit_id': 900}
    first = sorf.handle_refund_event('refund.succeeded', payload,
                                     ds=MemDataSource(conn))
    second = sorf.handle_refund_event('refund.succeeded', payload,
                                      ds=MemDataSource(conn))
    assert first['data']['consume_status'] == 'consumed'
    assert second['data']['consume_status'] == 'duplicate'


def test_event_invalidates_cache(conn, port):
    port.facts = _make_facts([{'line': 201, 'credited': 500,
                               'exec_status': 'succeeded'}])
    assert '缓存' not in _status()['message']
    assert '缓存' in _status()['message']

    sorf.handle_refund_event('refund.failed',
                             {'external_ref': 'EXT-EVT-2',
                              'return_order_id': 101},
                             ds=MemDataSource(conn))
    assert '缓存' not in _status()['message']


def test_event_unknown_type(conn, port):
    result = sorf.handle_refund_event('refund.unknown', {'external_ref': 'X'},
                                      ds=MemDataSource(conn))
    assert result['code'] == 'UNKNOWN_EVENT'


def test_event_requires_reference(conn, port):
    result = sorf.handle_refund_event('credit.posted', {},
                                      ds=MemDataSource(conn))
    assert result['code'] == 'INVALID_EVENT'


# ── 三方对账 ────────────────────────────────────────────────────────────────

def test_reconcile_zero_diff(conn, port):
    port.facts = _make_facts([
        {'line': 201, 'credited': 500, 'exec_status': 'succeeded'},
        {'line': 202, 'credited': 100, 'exec_status': 'succeeded'},
        {'line': 203, 'credited': 100, 'exec_status': 'succeeded'},
        {'line': 208, 'credited': 100},
    ])
    diffs = []
    result = sorf.reconcile_refunds(ds=MemDataSource(conn), as_of=AS_OF,
                                    report_sink=diffs.append)
    assert result['success'] is True
    assert result['data']['diff_count'] == 0
    assert diffs == []
    # T+1 同步查询能力被调用（T+3 收敛前置）
    assert port.sync_calls == [1]


def test_reconcile_credit_missing(conn, port):
    port.facts = _make_facts([
        {'line': 201, 'credited': 500, 'exec_status': 'succeeded'},
        {'line': 202, 'credited': 100, 'exec_status': 'succeeded'},
        # 203 缺贷项
        {'line': 208, 'credited': 100},
    ])
    diffs = []
    result = sorf.reconcile_refunds(ds=MemDataSource(conn), as_of=AS_OF,
                                    report_sink=diffs.append)
    assert result['data']['diff_count'] == 1
    assert diffs[0]['kind'] == 'credit_missing'
    assert diffs[0]['return_line_id'] == 203
    assert diffs[0]['expected'] == '100.00'


def test_reconcile_credit_and_refund_mismatch(conn, port):
    port.facts = _make_facts([
        {'line': 201, 'credited': 500, 'exec_status': 'succeeded',
         'exec_amount': 300},
        {'line': 202, 'credited': 80, 'exec_status': 'succeeded',
         'exec_amount': 80},
        {'line': 203, 'credited': 100, 'exec_status': 'succeeded'},
        {'line': 208, 'credited': 100},
    ])
    diffs = []
    result = sorf.reconcile_refunds(ds=MemDataSource(conn), as_of=AS_OF,
                                    report_sink=diffs.append)
    kinds = {d['kind'] for d in diffs}
    assert kinds == {'credit_mismatch', 'refund_mismatch'}
    assert result['data']['diff_count'] == len(diffs)


def test_reconcile_uses_default_alert_sink(conn, port, monkeypatch):
    port.facts = _make_facts([])
    captured = []
    monkeypatch.setattr(sorf, '_report_alert', captured.append)
    result = sorf.reconcile_refunds(ds=MemDataSource(conn), as_of=AS_OF)
    assert result['data']['diff_count'] == len(captured) > 0


def test_reconcile_skips_grace_window(conn, port):
    port.facts = _make_facts([
        {'line': 201, 'credited': 500, 'exec_status': 'succeeded'},
        {'line': 202, 'credited': 100, 'exec_status': 'succeeded'},
        {'line': 203, 'credited': 100, 'exec_status': 'succeeded'},
        {'line': 208, 'credited': 100},
    ])
    recent = sorf.reconcile_refunds(ds=MemDataSource(conn),
                                    as_of=date(2026, 2, 1),
                                    report_sink=lambda d: None)
    # 行 211（2026-01-31）在 T+3 宽限期内，任何 facts 下都不出差异
    assert all(d['return_line_id'] != 211 for d in recent['data']['diffs'])