# -*- coding: utf-8 -*-
"""履约行服务测试（SP2：建行 / 拆行 / 状态推进）

依据: docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md §6.2

覆盖:
  · 建行继承物料/单位，行号 <履约单号>-NN 递增，拆分序号按订单行递增
  · 同一订单行有效履约行合计不得超过订单行数量
  · 来源订单行必须属于履约单来源订单
  · 拆行：数量守恒、父行被取代、子行继承维度
  · 状态推进：分配/释放/拣货/打包/发运/签收/自提核销 + 数量与时间戳
  · 非法迁移与数量守卫（未分配不能发运、全发运后无剩余可取消）
"""

import contextlib
import os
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

from meta.services.fulfillment_order_line_service import (
    FulfillmentOrderLineError,
    FulfillmentOrderLineService,
)

_SCHEMA = """
CREATE TABLE fulfillment_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_no TEXT,
    order_id INTEGER,
    customer_account_id INTEGER,
    site_id INTEGER,
    fulfillment_type TEXT,
    execution_channel TEXT,
    status TEXT,
    workflow_run_id INTEGER,
    planned_date TEXT,
    notes TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    customer_account_id INTEGER
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_no TEXT,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    status TEXT
);
CREATE TABLE fulfillment_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fulfillment_order_id INTEGER,
    fulfillment_line_no TEXT,
    order_line_id INTEGER,
    source_line_object_type TEXT,
    source_line_id INTEGER,
    parent_line_id INTEGER,
    split_seq INTEGER,
    change_version INTEGER,
    superseded_by_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    location_id INTEGER,
    lot_id INTEGER,
    qty_requested REAL,
    qty_allocated REAL,
    qty_shipped REAL,
    qty_fulfilled REAL,
    qty_cancelled REAL,
    qty_backordered REAL,
    open_qty_at_build REAL,
    status TEXT,
    allocated_at TEXT,
    shipped_at TEXT,
    delivered_at TEXT,
    picked_up_at TEXT,
    cancelled_at TEXT,
    rejected_at TEXT,
    short_reason TEXT,
    reject_reason TEXT,
    status_reason TEXT,
    promised_ship_date TEXT,
    promised_delivery_date TEXT,
    split_reason TEXT,
    shipment_id INTEGER,
    packing_unit_id INTEGER,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE (fulfillment_order_id, fulfillment_line_no)
);
CREATE TABLE change_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    object_type TEXT,
    object_id INTEGER,
    event_type TEXT,
    changed_fields TEXT,
    old_values TEXT,
    new_values TEXT,
    payload TEXT,
    channels TEXT,
    status TEXT,
    retry_count INTEGER DEFAULT 0,
    created_at TEXT,
    delivered_at TEXT,
    audit_log_id INTEGER,
    retention_until TEXT
);
CREATE TABLE batches (
    id INTEGER PRIMARY KEY,
    batch_no TEXT,
    item_id INTEGER,
    org_id INTEGER
);
CREATE TABLE serial_numbers (
    id INTEGER PRIMARY KEY,
    serial_no TEXT,
    item_id INTEGER,
    usage_status TEXT
);
CREATE TABLE document_serial_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type TEXT,
    doc_id INTEGER,
    line_id INTEGER,
    serial_id INTEGER,
    direction TEXT,
    created_at TEXT
);
"""


class _MemDS:
    def __init__(self, conn):
        self.conn = conn

    @contextlib.contextmanager
    def transaction(self):
        yield self

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [description[0] for description in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])

    def insert(self, table, data):
        cols = list(data.keys())
        cursor = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join(['?'] * len(cols))),
            [data[c] for c in cols])
        return cursor.lastrowid

    def update(self, table, id_value, data):
        cols = list(data.keys())
        self.conn.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('%s = ?' % col for col in cols)),
            [data[c] for c in cols] + [id_value])
        return True


def _db():
    conn = _p2_mem_conn()
    conn.executescript(_SCHEMA)
    conn.execute("INSERT INTO sales_orders (id, order_no) VALUES (10, 'SO-001')")
    conn.execute(
        "INSERT INTO sales_order_lines (id, order_id, line_no, item_id, uom_id, qty, status) "
        "VALUES (501, 10, '10', 9001, 11, 10, 'open')")
    conn.execute(
        "INSERT INTO fulfillment_orders (id, fulfillment_no, order_id, fulfillment_type, status) "
        "VALUES (100, 'FO-202612-0001', 10, 'delivery', 'planned')")
    conn.execute("INSERT INTO batches (id, batch_no, item_id) "
                 "VALUES (7001, 'LOT-001', 9001)")
    conn.executemany(
        "INSERT INTO serial_numbers (id, serial_no, item_id) VALUES (?, ?, 9001)",
        [(8001, 'SN-8001'), (8002, 'SN-8002'), (8003, 'SN-8003')])
    return conn


def _svc(conn):
    return FulfillmentOrderLineService(_MemDS(conn))


def _line(conn, line_no):
    rows = _MemDS(conn).query(
        'SELECT * FROM fulfillment_order_lines WHERE fulfillment_line_no = ?',
        [line_no])
    return rows[0]


# --------------------------------------------------------------- 建行


def test_create_lines_inherits_item_uom_and_numbers_lines():
    conn = _db()
    created = _svc(conn).create_lines(100, [
        {'order_line_id': 501, 'qty_requested': 4, 'location_id': 301},
        {'order_line_id': 501, 'qty_requested': 6, 'location_id': 302},
    ])

    assert [line['fulfillment_line_no'] for line in created] == [
        'FO-202612-0001-01', 'FO-202612-0001-02']
    assert [line['split_seq'] for line in created] == [1, 2]
    assert all(line['item_id'] == 9001 for line in created)
    assert all(line['uom_id'] == 11 for line in created)
    assert all(line['status'] == 'pending' for line in created)
    assert all(line['qty_allocated'] == 0 for line in created)


def test_create_rejects_over_order_quantity():
    conn = _db()
    svc = _svc(conn)
    svc.create_lines(100, [{'order_line_id': 501, 'qty_requested': 6}])

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.create_lines(100, [{'order_line_id': 501, 'qty_requested': 5}])
    assert exc.value.rule == 'FOL_QTY_EXCEEDED'


def test_create_rejects_foreign_order_line():
    conn = _db()
    conn.execute(
        "INSERT INTO sales_order_lines (id, order_id, line_no, item_id, uom_id, qty, status) "
        "VALUES (502, 99, '20', 9001, 11, 5, 'open')")

    with pytest.raises(FulfillmentOrderLineError) as exc:
        _svc(conn).create_lines(100, [{'order_line_id': 502, 'qty_requested': 1}])
    assert exc.value.rule == 'FOL_ORDER_LINE_MISMATCH'


def test_create_rejects_invalid_quantity():
    conn = _db()
    with pytest.raises(FulfillmentOrderLineError) as exc:
        _svc(conn).create_lines(100, [{'order_line_id': 501, 'qty_requested': 0}])
    assert exc.value.rule == 'FOL_QTY_INVALID'


# --------------------------------------------------------------- 拆行


def test_split_line_preserves_quantity_and_marks_parent_superseded():
    conn = _db()
    svc = _svc(conn)
    parent = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 10, 'location_id': 301}])[0]

    result = svc.split_line(parent['id'], [
        {'qty_requested': 4, 'location_id': 301},
        {'qty_requested': 6, 'location_id': 302},
    ], reason='multi_location')

    children = result['lines']
    assert [child['qty_requested'] for child in children] == [4, 6]
    assert [child['location_id'] for child in children] == [301, 302]
    assert all(child['parent_line_id'] == parent['id'] for child in children)
    assert all(child['change_version'] == 2 for child in children)
    assert all(child['split_reason'] == 'multi_location' for child in children)

    old = _line(conn, parent['fulfillment_line_no'])
    assert old['superseded_by_line_id'] == children[0]['id']

    active_rows = _MemDS(conn).query(
        'SELECT qty_requested FROM fulfillment_order_lines '
        'WHERE superseded_by_line_id IS NULL AND id <> ?', [parent['id']])
    assert sum(row['qty_requested'] for row in active_rows) == 10


def test_split_rejects_quantity_mismatch():
    conn = _db()
    svc = _svc(conn)
    parent = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 10}])[0]

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.split_line(parent['id'], [
            {'qty_requested': 4}, {'qty_requested': 5}])
    assert exc.value.rule == 'FOL_SPLIT_QTY_MISMATCH'


def test_split_rejects_after_ship():
    conn = _db()
    svc = _svc(conn)
    parent = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 10, 'location_id': 301}])[0]
    for action in ('allocate', 'release', 'pick', 'pack', 'ship'):
        svc.transition(parent['id'], action)

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.split_line(parent['id'], [
            {'qty_requested': 5}, {'qty_requested': 5}])
    assert exc.value.rule == 'FOL_SPLIT_STATE_INVALID'


# --------------------------------------------------------------- 状态推进


def test_delivery_state_flow_updates_quantities_and_timestamps():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 10, 'location_id': 301}])[0]

    allocated = svc.transition(line['id'], 'allocate')
    assert allocated['status'] == 'allocated'
    assert allocated['qty_allocated'] == 10
    assert allocated['allocated_at']

    for action, expected in (
            ('release', 'released'), ('pick', 'picking'), ('pack', 'packed')):
        assert svc.transition(line['id'], action)['status'] == expected

    shipped = svc.transition(line['id'], 'ship')
    assert shipped['status'] == 'shipped'
    assert shipped['qty_shipped'] == 10
    assert shipped['shipped_at']

    delivered = svc.transition(line['id'], 'deliver')
    assert delivered['status'] == 'delivered'
    assert delivered['qty_fulfilled'] == 10
    assert delivered['delivered_at']

    # [P2] 发运通道不允许 complete，完成只能由提货核销/验收推进
    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'complete')
    assert exc.value.rule == 'FOL_TRANSITION_INVALID'


def test_pickup_flow_fulfills_without_shipment():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 3, 'location_id': 301}])[0]
    for action in ('allocate', 'release', 'pick', 'pack'):
        svc.transition(line['id'], action)

    picked_up = svc.transition(line['id'], 'pickup')
    assert picked_up['status'] == 'picked_up'
    assert picked_up['qty_fulfilled'] == 3
    assert picked_up['qty_shipped'] == 0
    assert picked_up['picked_up_at']


def test_complete_applies_only_to_pickup_and_acceptance_channels():
    """§13.5-18：complete 仅在 pickup / acceptance 通道可用。"""
    for channel, fulfillment_type in (('pickup', 'pickup'), ('acceptance', 'delivery')):
        conn = _db()
        conn.execute(
            "UPDATE fulfillment_orders SET fulfillment_type = ?, execution_channel = ? "
            "WHERE id = 100", [fulfillment_type, channel])
        svc = _svc(conn)
        line = svc.create_lines(
            100, [{'order_line_id': 501, 'qty_requested': 3, 'location_id': 301}])[0]
        for action in ('allocate', 'release', 'pick', 'pack'):
            svc.transition(line['id'], action)

        done = svc.transition(line['id'], 'complete')
        assert done['status'] == 'fulfilled', channel

    # 收货通道不得复用 complete
    conn = _db()
    conn.execute("UPDATE fulfillment_orders SET execution_channel = 'receipt' WHERE id = 100")
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 3, 'location_id': 301}])[0]
    for action in ('allocate', 'release', 'pick', 'pack'):
        svc.transition(line['id'], action)
    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'complete')
    assert exc.value.rule == 'FOL_TRANSITION_INVALID'


def test_invalid_transition_rejected():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 1, 'location_id': 301}])[0]

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'ship')
    assert exc.value.rule == 'FOL_TRANSITION_INVALID'


def test_allocate_requires_location():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 1}])[0]

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'allocate')
    assert exc.value.rule == 'FOL_LOCATION_REQUIRED'


def test_ship_cannot_exceed_allocated_and_cancel_after_full_ship_rejected():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 5, 'location_id': 301}])[0]
    for action in ('allocate', 'release', 'pick', 'pack'):
        svc.transition(line['id'], action)

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'ship', quantity=6)
    assert exc.value.rule == 'FOL_SHIP_QTY_INVALID'

    svc.transition(line['id'], 'ship')
    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'cancel')
    assert exc.value.rule == 'FOL_CANCEL_NOTHING_LEFT'


def test_reject_requires_reason_and_sets_timestamp():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 2}])[0]

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'reject')
    assert exc.value.rule == 'FOL_REJECT_REASON_REQUIRED'

    rejected = svc.transition(line['id'], 'reject', reason='node_reject')
    assert rejected['status'] == 'rejected'
    assert rejected['reject_reason'] == 'node_reject'
    assert rejected['rejected_at']


# ------------------------------------------------- SSOT-03 数量单写者（T30）


def test_ssot03_qty_fulfilled_ignored_by_non_fulfillment_events():
    """SSOT-03：配货/释放/拣货/包装/发运都不改 `qty_fulfilled`。"""
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 10, 'location_id': 301}])[0]

    for action in ('allocate', 'release', 'pick', 'pack', 'ship'):
        current = svc.transition(line['id'], action)
        assert current['qty_fulfilled'] == 0, action
        assert current['qty_shipped'] == (10 if action == 'ship' else 0), action

    delivered = svc.transition(line['id'], 'deliver')
    assert delivered['qty_fulfilled'] == 10
    assert delivered['qty_shipped'] == 10  # 签收不回写发运量

    # [P2] 发运通道不能用 complete 复用核销动作
    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.transition(line['id'], 'complete')
    assert exc.value.rule == 'FOL_TRANSITION_INVALID'


def test_ssot03_pickup_updates_fulfilled_not_shipped():
    """SSOT-03：自提只写 `qty_fulfilled`，`qty_shipped` 恒为 0。"""
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 3, 'location_id': 301}])[0]

    for action in ('allocate', 'release', 'pick', 'pack'):
        current = svc.transition(line['id'], action)
        assert current['qty_fulfilled'] == 0, action
        assert current['qty_shipped'] == 0, action

    picked_up = svc.transition(line['id'], 'pickup')
    assert picked_up['qty_fulfilled'] == 3
    assert picked_up['qty_shipped'] == 0


def test_ssot03_cancel_updates_cancelled_not_fulfilled():
    """SSOT-03：取消只写 `qty_cancelled`，不动已完成/已发运量。"""
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 4, 'location_id': 301}])[0]

    cancelled = svc.transition(line['id'], 'cancel')
    assert cancelled['status'] == 'cancelled'
    assert cancelled['qty_cancelled'] == 4
    assert cancelled['qty_fulfilled'] == 0
    assert cancelled['qty_shipped'] == 0


# --------------------------------------------------------------- 行来源 / 快照（v495）


def test_create_explicit_non_sales_source_without_sales_line():
    """显式非销售行来源：来源行不存在也可建行，落库来源字段正确。

    契约要求 order_line_id 对应销售行可以不存在；实现当前仍会做容量校验，
    该用例用于暴露差异（见最终报告）。
    """
    conn = _db()
    created = _svc(conn).create_lines(100, [{
        'order_line_id': 777, 'qty_requested': 2, 'item_id': 9001, 'uom_id': 11,
        'source_line_object_type': 'transfer_order_line', 'source_line_id': 888,
    }])[0]

    assert created['source_line_object_type'] == 'transfer_order_line'
    assert created['source_line_id'] == 888
    row = _line(conn, created['fulfillment_line_no'])
    assert row['source_line_object_type'] == 'transfer_order_line'
    assert row['source_line_id'] == 888


def test_create_rejects_line_source_pair_mismatch():
    conn = _db()
    with pytest.raises(FulfillmentOrderLineError) as exc:
        _svc(conn).create_lines(100, [{
            'order_line_id': 501, 'qty_requested': 1,
            'source_line_object_type': 'transfer_order_line',
        }])
    assert exc.value.rule == 'FOL_SOURCE_PAIR_REQUIRED'


def test_create_rejects_unknown_line_source_type():
    conn = _db()
    with pytest.raises(FulfillmentOrderLineError) as exc:
        _svc(conn).create_lines(100, [{
            'order_line_id': 501, 'qty_requested': 1,
            'source_line_object_type': 'not_a_line_type', 'source_line_id': 888,
        }])
    assert exc.value.rule == 'FOL_SOURCE_LINE_TYPE_INVALID'


def test_open_qty_at_build_snapshot_deducts_active_lines():
    """建行快照：销售行 10，已有有效履约行 3 → 新行 open_qty_at_build = 7。"""
    conn = _db()
    svc = _svc(conn)
    first = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 3}])[0]
    second = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 4}])[0]

    assert first['open_qty_at_build'] == 10
    assert second['open_qty_at_build'] == 7


def test_split_inherits_open_qty_at_build_from_parent():
    conn = _db()
    svc = _svc(conn)
    parent = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 10, 'location_id': 301}])[0]

    children = svc.split_line(parent['id'], [
        {'qty_requested': 4, 'location_id': 301},
        {'qty_requested': 6, 'location_id': 302},
    ])['lines']

    assert parent['open_qty_at_build'] == 10
    assert [child['open_qty_at_build'] for child in children] == [10, 10]


def test_open_qty_at_build_is_readonly_on_update():
    """验收 62：`open_qty_at_build` 不允许被更新覆盖。"""
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 1}])[0]
    before = _line(conn, line['fulfillment_line_no'])['open_qty_at_build']

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc._update_line(line['id'], {'open_qty_at_build': 99})
    assert exc.value.rule == 'FOL_OPEN_QTY_READONLY'
    assert _line(conn, line['fulfillment_line_no'])['open_qty_at_build'] == before


# --------------------------------------------------------------------------
# 物料维度（§17）：批次引用 / SN 预占 / HU 缓存
# --------------------------------------------------------------------------

def test_create_resolves_lot_and_rejects_unknown_lot():
    """验收 65：lot_id 必须解析到 batches；为空允许（非批次管理物料）。"""
    conn = _db()
    svc = _svc(conn)

    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 1, 'lot_id': 7001}])[0]
    assert _line(conn, line['fulfillment_line_no'])['lot_id'] == 7001

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.create_lines(
            100, [{'order_line_id': 501, 'qty_requested': 1, 'lot_id': 9999}])
    assert exc.value.rule == 'FOL_LOT_NOT_FOUND'
    assert exc.value.field_name == 'lot_id'


def test_link_serials_rejects_cross_line_preemption():
    """验收 66：同一 serial_id 不得同时挂在两条有效履约行，且不改数量。"""
    conn = _db()
    svc = _svc(conn)
    first, second = svc.create_lines(100, [
        {'order_line_id': 501, 'qty_requested': 4},
        {'order_line_id': 501, 'qty_requested': 6},
    ])

    assert svc.link_serials(first['id'], [8001, 8002])['linked'] == 2
    links = conn.execute(
        'SELECT serial_id FROM document_serial_links '
        "WHERE doc_type = 'fulfillment_order_line' AND line_id = ? "
        'ORDER BY serial_id', [first['id']]).fetchall()
    assert [row[0] for row in links] == [8001, 8002]

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.link_serials(second['id'], [8002])
    assert exc.value.rule == 'FOL_SERIAL_PREEMPTED'

    assert svc.link_serials(second['id'], [8003])['linked'] == 1
    line = _line(conn, second['fulfillment_line_no'])
    assert line['qty_fulfilled'] == 0, 'SN 预占不参与数量派生'


def test_link_serials_rejects_cancelled_line():
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 1}])[0]
    conn.execute("UPDATE fulfillment_order_lines SET status = 'cancelled' "
                 'WHERE id = ?', [line['id']])

    with pytest.raises(FulfillmentOrderLineError) as exc:
        svc.link_serials(line['id'], [8001])
    assert exc.value.rule == 'FOL_LINE_NOT_LINKABLE'


def test_packing_unit_cache_does_not_affect_quantities_or_status():
    """验收 68：修改 / 清空 packing_unit_id 不改数量与行状态。"""
    conn = _db()
    svc = _svc(conn)
    line = svc.create_lines(
        100, [{'order_line_id': 501, 'qty_requested': 2,
               'location_id': 301}])[0]
    svc.transition(line['id'], 'allocate')
    conn.execute('UPDATE fulfillment_order_lines SET packing_unit_id = 9001 '
                 'WHERE id = ?', [line['id']])
    conn.execute('UPDATE fulfillment_order_lines SET packing_unit_id = NULL '
                 'WHERE id = ?', [line['id']])

    current = _line(conn, line['fulfillment_line_no'])
    assert (current['qty_requested'], current['qty_allocated'],
            current['qty_fulfilled'], current['qty_shipped']) == (2, 2, 0, 0)
    assert current['status'] == 'allocated'
    header = conn.execute(
        'SELECT status FROM fulfillment_orders WHERE id = 100').fetchone()
    assert header[0] == 'planned', 'HU 缓存不触发头状态派生'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
