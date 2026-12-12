# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 假数据源按 SQL 特征模拟 task_idempotency 的领取/回读/回写。
"""退货建单幂等（spec-reversal-exception-hardening §4 P0-2 / §6 测试 #2）。

覆盖：
  · 同 Idempotency-Key 两次 → 同一 order_id + already_applied=True，只建 1 张单；
  · 同键不同行 → IDEMPOTENCY_KEY_REUSED；
  · 无客户端键的重复点击 → 内容指纹派生键命中，仍只有 1 张退货单；
  · 写入失败（_ActionAbort）→ 幂等键随事务回滚，不落库，同键可安全重试。
"""

import sqlite3
from contextlib import contextmanager

import pytest

pytestmark = pytest.mark.unit

import meta.services.sales_order_return_actions as sar
from meta.core.bo_framework import bo_framework


class _Cursor:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return list(self._rows)


class _FakeDS:
    """业务只读查询返回固定行；task_idempotency 用内存字典模拟。

    `transaction()` 在深度 1 做快照，异常时整体回滚（等价 SQLite 事务），
    用于验证「写入失败 → 幂等键一并撤销」。
    """

    def __init__(self, order, lines):
        self.order = order
        self.lines = lines
        self.idem = {}
        self._depth = 0
        self._snapshot = None

    @contextmanager
    def transaction(self):
        self._depth += 1
        if self._depth == 1:
            self._snapshot = dict(self.idem)
        try:
            yield self
        except Exception:
            if self._depth == 1:
                self.idem = self._snapshot
            raise
        finally:
            self._depth -= 1

    def query(self, sql, params=None):
        params = params or []
        if 'FROM sales_orders o' in sql:
            return [self.order] if self.order else []
        if 'WHERE l.order_id = ?' in sql:
            return [{'line_id': row['id'], 'item_type': row.get('item_type', '')}
                    for row in self.lines.values()
                    if row.get('order_id') == params[0]]
        if 'FROM sales_order_lines' in sql:
            row = self.lines.get(params[0]) if params else None
            return [row] if row else []
        if 'FROM type_definitions' in sql:
            mapping = {('header', 'RE'): 701, ('line', 'RET'): 702}
            type_id = mapping.get((params[0], params[1]))
            return [{'id': type_id}] if type_id else []
        return []

    def execute(self, sql, params=None):
        text = ' '.join(str(sql).split())
        params = params or ()
        if text.startswith('INSERT INTO task_idempotency'):
            key = params[1]
            if key in self.idem:
                raise sqlite3.IntegrityError(
                    'UNIQUE constraint failed: task_idempotency.idem_key')
            self.idem[key] = [params[1], params[2], params[3], params[4],
                              params[5], 'claimed', 'null', params[6], None]
            return _Cursor([])
        if text.startswith('SELECT idem_key'):
            row = self.idem.get(params[0])
            return _Cursor([tuple(row)] if row else [])
        if text.startswith('UPDATE task_idempotency'):
            row = self.idem.get(params[3])
            if row:
                row[6], row[5], row[8] = params[0], params[1], params[2]
            return _Cursor([])
        return _Cursor([])


class _Result:
    def __init__(self, data, success=True, message=''):
        self.success = success
        self.data = data
        self.message = message


def _order():
    return {
        'id': 1, 'order_no': 'SO-0001', 'status': 'confirmed',
        'document_category': 'standard', 'customer_account_id': 300,
        'ship_to_party_id': 500, 'ship_to_address_text': '上海市浦东新区世纪大道 100 号',
        'org_id': 1, 'sales_org_id': 2, 'currency_id': 3,
        'exchange_rate': 1.0, 'exchange_rate_type': 'spot',
    }


def _source_line(**overrides):
    row = {
        'id': 11, 'order_id': 1, 'item_id': 900, 'customer_item_code': 'C-01',
        'description': '标准件', 'uom_id': 7, 'tax_code_id': 13,
        'tax_rate_percent': 13.0, 'qty': 10.0, 'unit_price': 20.0,
        'header_discount_amount': -2.0, 'header_surcharge_amount': 1.0,
        'plant_location_id': 77,
    }
    row.update(overrides)
    return row


def _install(monkeypatch, ds, *, fail_times=None):
    calls = []
    seq = {'sales_order': 123, 'sales_order_line': 456,
           'sales_order_schedule': 789}
    remaining = dict(fail_times or {})
    ensured = []

    def fake_execute(object_type, action, payload):
        calls.append((object_type, action, dict(payload)))
        if remaining.get(object_type, 0) > 0:
            remaining[object_type] -= 1
            return _Result(None, success=False, message='guard rejected')
        return _Result({'id': seq[object_type]})

    monkeypatch.setattr(sar, '_get_data_source', lambda: ds)
    monkeypatch.setattr(sar, 'inject_user_context', lambda *a, **k: False)
    monkeypatch.setattr(bo_framework, 'execute', fake_execute)
    monkeypatch.setattr(sar, 'ensure_idempotency_table',
                        lambda _ds: ensured.append(_ds) or True)

    from meta.services.document_number_service import DocumentNumberService
    monkeypatch.setattr(DocumentNumberService, 'allocate_for',
                        lambda self, name, ctx=None: 'SR-202611-000001')
    return calls, ensured


def _params(**overrides):
    params = {
        'source_order_id': 1,
        'return_date': '2026-11-19',
        'lines': [{'source_line_id': 11, 'qty': 3,
                   'return_reason': 'defective'}],
    }
    params.update(overrides)
    return params


def test_same_client_key_replays_first_result(monkeypatch):
    ds = _FakeDS(_order(), {11: _source_line()})
    calls, ensured = _install(monkeypatch, ds)
    params = _params(_idempotency_key='K-RET-1')

    first = sar.create_sales_return_handler(params)
    second = sar.create_sales_return_handler(dict(params))

    assert first['success'] is True, first
    assert second['success'] is True, second
    assert second['data']['already_applied'] is True
    assert second['data']['order_id'] == first['data']['order_id'] == 123
    assert second['data']['order_no'] == first['data']['order_no']
    assert len([c for c in calls if c[0] == 'sales_order']) == 1
    assert ensured, '幂等表确保函数未被调用'


def test_same_key_different_lines_rejected(monkeypatch):
    ds = _FakeDS(_order(), {11: _source_line()})
    _install(monkeypatch, ds)

    assert sar.create_sales_return_handler(
        _params(_idempotency_key='K-RET-2'))['success'] is True
    second = sar.create_sales_return_handler(_params(
        _idempotency_key='K-RET-2',
        lines=[{'source_line_id': 11, 'qty': 4, 'return_reason': 'defective'}]))

    assert second['success'] is False
    assert second['code'] == 'IDEMPOTENCY_KEY_REUSED'


def test_derived_key_prevents_duplicate_without_client_key(monkeypatch):
    ds = _FakeDS(_order(), {11: _source_line()})
    calls, _ = _install(monkeypatch, ds)

    first = sar.create_sales_return_handler(_params())
    second = sar.create_sales_return_handler(_params())

    assert first['success'] is True, first
    assert second['data']['already_applied'] is True
    assert len([c for c in calls if c[0] == 'sales_order']) == 1


def test_write_failure_rolls_back_key_and_allows_retry(monkeypatch):
    ds = _FakeDS(_order(), {11: _source_line()})
    calls, _ = _install(monkeypatch, ds, fail_times={'sales_order_line': 1})
    params = _params(_idempotency_key='K-RET-4')

    failed = sar.create_sales_return_handler(params)
    assert failed['success'] is False
    assert '创建退货订单行失败' in failed['message']
    assert ds.idem == {}, '写入失败后幂等键必须随事务回滚'

    retried = sar.create_sales_return_handler(params)
    assert retried['success'] is True, retried
    assert retried['data'].get('already_applied') is not True
    assert len([c for c in calls if c[0] == 'sales_order_line']) == 2
    assert len(ds.idem) == 1