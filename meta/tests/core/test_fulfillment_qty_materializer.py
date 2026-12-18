# -*- coding: utf-8 -*-
"""履约行数量物化器（影子阶段）单元测试

覆盖 spec §13.8.2 P1 / §13.8.3 第 2 条：
  · 多 pickup 不丢量（跨全部提货单 SUM，而非只算当前 pickup）
  · 影子模式只对比、不写库；write=True 在影子模式被拒绝
  · 通道无法确定 / 未注册时 fail-closed
  · ship / receipt 通道按流水 SUM；acceptance 缺列时跳过

ALLOW_RAW_SQL: 纯内存 sqlite 建表/插数，不触碰应用库；按 conftest raw-SQL
守卫的「文件自身声明放行」约定豁免。
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_REPO_ROOT))

from meta.core.fulfillment_qty_materializer import (
    ENV_MODE, ERR_CHANNEL_UNRESOLVED, ERR_LINK_MISSING, ERR_WRITE_NOT_ENABLED,
    FulfillmentQtyError, current_mode, recompute_line, shadow_compare,
)
from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection

DDL = """
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY,
    fulfillment_type TEXT NOT NULL DEFAULT 'delivery',
    execution_channel TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY,
    fulfillment_order_id INTEGER NOT NULL,
    order_line_id INTEGER,
    item_id INTEGER,
    qty_requested REAL NOT NULL DEFAULT 0,
    qty_allocated REAL NOT NULL DEFAULT 0,
    qty_shipped REAL NOT NULL DEFAULT 0,
    qty_fulfilled REAL NOT NULL DEFAULT 0,
    qty_cancelled REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    picked_up_at TEXT
);
CREATE TABLE fulfillment_pickup_lines (
    id INTEGER PRIMARY KEY,
    fulfillment_pickup_id INTEGER NOT NULL,
    fulfillment_line_id INTEGER NOT NULL,
    seq INTEGER NOT NULL DEFAULT 1,
    qty_picked REAL NOT NULL
);
CREATE TABLE delivery_lines (
    id INTEGER PRIMARY KEY,
    fulfillment_line_id INTEGER,
    shipped_qty REAL,
    arrived_qty REAL,
    rejected_qty REAL,
    status TEXT
);
CREATE TABLE receipt_lines (
    id INTEGER PRIMARY KEY,
    order_line_id INTEGER,
    qty_received REAL,
    qty_rejected REAL,
    status TEXT
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    line_id INTEGER,
    schedule_kind TEXT,
    status TEXT
);
"""


def _connect():
    tmpdir = tempfile.mkdtemp(prefix='fulfill_qty_')
    conn = _AdapterCompatConnection(
        _tds.make_ds(Path(tmpdir), 'fulfill_qty.db'))
    conn.executescript(DDL)
    return conn


def _add_order(conn, order_id, fulfillment_type='delivery', execution_channel=None):
    conn.execute(
        'INSERT INTO fulfillment_orders(id, fulfillment_type, execution_channel) '
        'VALUES (?, ?, ?)', (order_id, fulfillment_type, execution_channel))


def _add_line(conn, line_id, order_id, order_line_id=101,
              qty_shipped=0, qty_fulfilled=0, qty_requested=10):
    conn.execute(
        'INSERT INTO fulfillment_order_lines('
        'id, fulfillment_order_id, order_line_id, qty_requested, '
        'qty_shipped, qty_fulfilled) VALUES (?, ?, ?, ?, ?, ?)',
        (line_id, order_id, order_line_id, qty_requested,
         qty_shipped, qty_fulfilled))


class FulfillmentQtyMaterializerTest(unittest.TestCase):

    def setUp(self):
        self._tenant_ctx = tenant_scope(1)
        self._tenant_ctx.__enter__()
        self.conn = _connect()

    def tearDown(self):
        self.conn.close()
        self._tenant_ctx.__exit__(None, None, None)

    # ---------------------------------------------------------- pickup

    def test_multi_pickup_no_qty_loss(self):
        """同一履约行跨两张提货单核销：重算必须汇总全部流水。"""
        _add_order(self.conn, 1, 'pickup')
        # 存量双写缺陷：qty_fulfilled 只等于最后一张 pickup 的数量（3）
        _add_line(self.conn, 1, 1, qty_fulfilled=3)
        self.conn.execute(
            'INSERT INTO fulfillment_pickup_lines'
            '(fulfillment_pickup_id, fulfillment_line_id, qty_picked) '
            'VALUES (11, 1, 3), (12, 1, 4)')

        outcome = recompute_line(self.conn, 1, reason='test')

        self.assertEqual(outcome['channel'], 'pickup')
        self.assertEqual(outcome['status'], 'drift')
        self.assertFalse(outcome['written'])
        by_field = {item['field']: item for item in outcome['fields']}
        self.assertAlmostEqual(by_field['qty_fulfilled']['recomputed'], 7.0)
        self.assertAlmostEqual(by_field['qty_fulfilled']['current'], 3.0)
        self.assertFalse(by_field['qty_fulfilled']['match'])
        self.assertAlmostEqual(by_field['qty_shipped']['recomputed'], 0.0)
        self.assertTrue(by_field['qty_shipped']['match'])

    def test_shadow_never_writes(self):
        """影子模式只读：比对后行数量保持原值。"""
        _add_order(self.conn, 1, 'pickup')
        _add_line(self.conn, 1, 1, qty_fulfilled=0)
        self.conn.execute(
            'INSERT INTO fulfillment_pickup_lines'
            '(fulfillment_pickup_id, fulfillment_line_id, qty_picked) '
            'VALUES (11, 1, 5)')

        recompute_line(self.conn, 1, reason='test')

        value = self.conn.execute(
            'SELECT qty_fulfilled FROM fulfillment_order_lines WHERE id = 1'
        ).fetchone()[0]
        self.assertAlmostEqual(float(value), 0.0)

    def test_write_refused_in_shadow_mode(self):
        """P1 影子阶段写库必须被拒绝（fail-closed）。"""
        _add_order(self.conn, 1, 'pickup')
        _add_line(self.conn, 1, 1)
        with mock.patch.dict(os.environ, {ENV_MODE: 'shadow'}, clear=False):
            with self.assertRaises(FulfillmentQtyError) as ctx:
                recompute_line(self.conn, 1, write=True)
        self.assertEqual(ctx.exception.code, ERR_WRITE_NOT_ENABLED)

    # ---------------------------------------------------------- apply

    def test_apply_mode_writes_recomputed_qty(self):
        """apply：qty_fulfilled=0、流水 SUM=5 → 写库回 5，status=drift/written。"""
        _add_order(self.conn, 1, 'pickup')
        _add_line(self.conn, 1, 1, qty_fulfilled=0)
        self.conn.execute(
            'INSERT INTO fulfillment_pickup_lines'
            '(fulfillment_pickup_id, fulfillment_line_id, qty_picked) '
            'VALUES (11, 1, 5)')

        with mock.patch.dict(os.environ, {ENV_MODE: 'apply'}, clear=False):
            outcome = recompute_line(self.conn, 1, reason='test', write=True)

        self.assertEqual(outcome['channel'], 'pickup')
        self.assertEqual(outcome['status'], 'drift')
        self.assertTrue(outcome['written'])
        value = self.conn.execute(
            'SELECT qty_fulfilled FROM fulfillment_order_lines WHERE id = 1'
        ).fetchone()[0]
        self.assertAlmostEqual(float(value), 5.0)

    def test_apply_mode_skips_missing_shipped_column(self):
        """行表缺 qty_shipped 列时，只写 qty_fulfilled，不报错。"""
        tmpdir = tempfile.mkdtemp(prefix='fulfill_qty_skip_')
        conn = _AdapterCompatConnection(
            _tds.make_ds(Path(tmpdir), 'fulfill_qty_skip.db'))
        try:
            conn.executescript(
                DDL.replace('    qty_shipped REAL NOT NULL DEFAULT 0,\n', ''))
            _add_order(conn, 1, 'pickup')
            conn.execute(
                'INSERT INTO fulfillment_order_lines('
                'id, fulfillment_order_id, order_line_id, qty_requested, qty_fulfilled) '
                'VALUES (1, 1, 101, 10, 0)')
            conn.execute(
                'INSERT INTO fulfillment_pickup_lines'
                '(fulfillment_pickup_id, fulfillment_line_id, qty_picked) '
                'VALUES (11, 1, 5)')

            with mock.patch.dict(os.environ, {ENV_MODE: 'apply'}, clear=False):
                outcome = recompute_line(conn, 1, reason='test', write=True)

            self.assertEqual(outcome['status'], 'drift')
            self.assertTrue(outcome['written'])
            value = conn.execute(
                'SELECT qty_fulfilled FROM fulfillment_order_lines WHERE id = 1'
            ).fetchone()[0]
            self.assertAlmostEqual(float(value), 5.0)
        finally:
            conn.close()

    # ---------------------------------------------------------- ship

    def test_ship_channel_sums_delivery_lines(self):
        """ship：qty_shipped = Σ实发，qty_fulfilled = Σ(已到 − 拒收)，排除作废。"""
        _add_order(self.conn, 1, 'delivery')
        _add_line(self.conn, 1, 1, qty_shipped=5, qty_fulfilled=2)
        self.conn.execute(
            'INSERT INTO delivery_lines'
            '(fulfillment_line_id, shipped_qty, arrived_qty, rejected_qty, status) '
            "VALUES (1, 5, 3, 1, 'delivered'), (1, 10, 10, 0, 'cancelled')")

        outcome = recompute_line(self.conn, 1, reason='test')

        self.assertEqual(outcome['channel'], 'ship')
        self.assertEqual(outcome['status'], 'match')
        by_field = {item['field']: item for item in outcome['fields']}
        self.assertAlmostEqual(by_field['qty_shipped']['recomputed'], 5.0)
        self.assertAlmostEqual(by_field['qty_fulfilled']['recomputed'], 2.0)

    # ---------------------------------------------------------- receipt

    def test_receipt_channel_uses_posted_lines(self):
        """receipt：只累计已过账收货行，验收量 = 实收 − 拒收。"""
        _add_order(self.conn, 1, 'delivery', execution_channel='receipt')
        _add_line(self.conn, 1, 1, order_line_id=401, qty_fulfilled=3)
        self.conn.execute(
            'INSERT INTO receipt_lines(order_line_id, qty_received, qty_rejected, status) '
            "VALUES (401, 4, 1, 'posted'), (401, 3, 0, 'draft')")

        outcome = recompute_line(self.conn, 1, reason='test')

        self.assertEqual(outcome['channel'], 'receipt')
        self.assertEqual(outcome['status'], 'match')
        self.assertAlmostEqual(outcome['fields'][0]['recomputed'], 3.0)

    def test_receipt_without_source_link_fails_closed(self):
        _add_order(self.conn, 1, 'delivery', execution_channel='receipt')
        _add_line(self.conn, 1, 1, order_line_id=None)
        with self.assertRaises(FulfillmentQtyError) as ctx:
            recompute_line(self.conn, 1)
        self.assertEqual(ctx.exception.code, ERR_LINK_MISSING)

    # ---------------------------------------------------------- acceptance

    def test_acceptance_skipped_when_column_missing(self):
        """accepted_qty 尚未建列（P3）→ 跳过，不猜测数量。"""
        _add_order(self.conn, 1, 'delivery', execution_channel='acceptance')
        _add_line(self.conn, 1, 1, order_line_id=501)

        outcome = recompute_line(self.conn, 1, reason='test')

        self.assertEqual(outcome['status'], 'skipped')
        self.assertEqual(outcome['fields'], [])
        self.assertIn('COLUMN_MISSING', outcome['skip_reason'])

    def test_acceptance_sums_service_schedules(self):
        self.conn.execute(
            'ALTER TABLE sales_order_schedules ADD COLUMN accepted_qty REAL')
        _add_order(self.conn, 1, 'delivery', execution_channel='acceptance')
        _add_line(self.conn, 1, 1, order_line_id=501, qty_fulfilled=7)
        self.conn.execute(
            'INSERT INTO sales_order_schedules(line_id, schedule_kind, status, accepted_qty) '
            "VALUES (501, 'service', 'confirmed', 5), "
            "(501, 'service', 'confirmed', 2), "
            "(501, 'service', 'cancelled', 100), "
            "(501, 'billing', 'confirmed', 100)")

        outcome = recompute_line(self.conn, 1, reason='test')

        self.assertEqual(outcome['status'], 'match')
        self.assertAlmostEqual(outcome['fields'][0]['recomputed'], 7.0)

    # ---------------------------------------------------------- 通道守卫

    def test_unknown_fulfillment_type_fails_closed(self):
        _add_order(self.conn, 1, 'weird')
        _add_line(self.conn, 1, 1)
        with self.assertRaises(FulfillmentQtyError) as ctx:
            recompute_line(self.conn, 1)
        self.assertEqual(ctx.exception.code, ERR_CHANNEL_UNRESOLVED)

    def test_onsite_has_no_qty_fact(self):
        _add_order(self.conn, 1, 'onsite')
        _add_line(self.conn, 1, 1)
        outcome = recompute_line(self.conn, 1)
        self.assertEqual(outcome['status'], 'skipped')
        self.assertEqual(outcome['fields'], [])
        self.assertEqual(outcome['skip_reason'], 'NO_QTY_FACT')

    def test_invalid_mode_env_falls_back_to_shadow(self):
        with mock.patch.dict(os.environ, {ENV_MODE: 'bogus'}, clear=False):
            self.assertEqual(current_mode(), 'shadow')


class ShadowCompareTest(unittest.TestCase):
    """影子比对包装：批量、去重、异常吞掉（业务不被中断）。"""

    def setUp(self):
        self._tenant_ctx = tenant_scope(1)
        self._tenant_ctx.__enter__()
        self.conn = _connect()

    def tearDown(self):
        self.conn.close()
        self._tenant_ctx.__exit__(None, None, None)

    def test_dedupes_and_ignores_blank_ids(self):
        _add_order(self.conn, 1, 'pickup')
        _add_line(self.conn, 1, 1, qty_fulfilled=5)
        self.conn.execute(
            'INSERT INTO fulfillment_pickup_lines'
            '(fulfillment_pickup_id, fulfillment_line_id, qty_picked) '
            'VALUES (11, 1, 5)')

        results = shadow_compare(self.conn, [1, 1, None], reason='unit')

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['status'], 'match')
        self.assertFalse(results[0]['written'])

    def test_swallows_errors_and_keeps_going(self):
        """不存在的行只记为 error，不抛异常；同批其它行照常比对。"""
        _add_order(self.conn, 1, 'pickup')
        _add_line(self.conn, 1, 1, qty_fulfilled=5)
        self.conn.execute(
            'INSERT INTO fulfillment_pickup_lines'
            '(fulfillment_pickup_id, fulfillment_line_id, qty_picked) '
            'VALUES (11, 1, 5)')

        results = shadow_compare(self.conn, [999, 1], reason='unit')

        self.assertEqual([item['line_id'] for item in results], [999, 1])
        self.assertEqual(results[0]['status'], 'error')
        self.assertIn('999', results[0]['error'])
        self.assertEqual(results[1]['status'], 'match')


if __name__ == '__main__':
    unittest.main()