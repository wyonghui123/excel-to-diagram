# -*- coding: utf-8 -*-
"""阶段 B（B1）工单领/退料强制落库存事务 —— spec §10.5 验收。

依据:
  docs/specs/spec-warehouse-delivery-factory-service-collaboration-2026-12-11.md
    §10.1 I-1/I-2/I-3/I-4  §10.3 写入口  §10.4 投影口径  §10.5 测试清单

口径:
  · 手工领料事实 = inventory_transactions(ISSUE_TO_WO, source_doc_type=
    'work_order_component', source_line_id=component.id)；
  · 退料 = RETURN_FROM_WO(in)，冲减净领料与成本；
  · qty_issued 唯一写入口 = 投影 work_order_component_issue_qty
    （期初 + 手工领/退料 + 委外发料）。
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.aggregate_projection import apply as apply_projection
from meta.core.asset_rule_codes import (
    WO_ISSUE_NOT_RELEASED,
    WO_ISSUE_QTY_INVALID,
)
from meta.core.inventory_errors import InventoryError
from meta.services.inventory_guard_service import (
    INV_ORG_REQUIRED,
    INV_POSTING_DISABLED,
)
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.work_order_service import (
    ISSUE_PROJECTION,
    WorkOrderError,
    WorkOrderService,
)
from meta.tests.inventory_test_doubles import (
    LOCATION_ID,
    ORG_ID,
    UOM_ID,
    build_db,
    enable_posting,
    seed,
    seed_wo_issue_types,
    set_allow_negative,
)
from meta.tests.shared.mocks import MemDataSource
from meta.tests.shared.schema_subset import create_tables


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

_ITEM_ID = 501
_WO_ID = 1
_COMPONENT_ID = 1

_SCHEMA = """
CREATE TABLE work_orders (
    id INTEGER PRIMARY KEY,
    work_order_no TEXT,
    order_type TEXT,
    status TEXT,
    released_at TEXT,
    cost_finalized_at TEXT,
    project_id INTEGER,
    order_id INTEGER,
    order_line_id INTEGER
);
CREATE TABLE work_order_components (
    id INTEGER PRIMARY KEY,
    work_order_id INTEGER,
    component_item_id INTEGER,
    qty_required REAL,
    qty_issued REAL NOT NULL DEFAULT 0,
    qty_returned REAL NOT NULL DEFAULT 0,
    qty_issued_opening REAL NOT NULL DEFAULT 0,
    optional_flag INTEGER NOT NULL DEFAULT 0,
    deviation_reason TEXT,
    issue_unit_cost REAL,
    issue_cost_amount REAL NOT NULL DEFAULT 0,
    updated_at TEXT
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
"""


def _db(posting=True, multi_org=False) -> sqlite3.Connection:
    conn = build_db()
    conn.executescript(_SCHEMA)
    # 委外发料段 JOIN 需要该表存在（本文件不写该表数据）
    create_tables(conn, ('inventory_issue_lines',))
    seed_wo_issue_types(conn)
    seed(conn)
    conn.execute(
        'INSERT OR IGNORE INTO items (id, code, name, status, base_uom) '
        "VALUES (?, 'ITEM501', '组件501', 'active', ?)", [_ITEM_ID, UOM_ID])
    if not multi_org:
        # 单活跃组织 ⇒ 工单组织可兜底解析
        conn.execute('DELETE FROM orgs WHERE id <> ?', [ORG_ID])
    conn.commit()
    set_allow_negative(conn, True)
    enable_posting(conn, enabled=posting)
    return conn


def _seed_wo(conn, released=True, status='in_progress'):
    conn.execute(
        'INSERT INTO work_orders (id, work_order_no, order_type, status, '
        'released_at, cost_finalized_at) '
        "VALUES (?, 'WO-1', 'service', ?, ?, NULL)",
        [_WO_ID, status, '2026-12-01 08:00:00' if released else None])


def _seed_component(conn, required=10.0, issued=0.0, returned=0.0,
                    opening=0.0, unit_cost=2.0, cost_amount=0.0):
    conn.execute(
        'INSERT INTO work_order_components (id, work_order_id, '
        'component_item_id, qty_required, qty_issued, qty_returned, '
        'qty_issued_opening, optional_flag, issue_unit_cost, '
        'issue_cost_amount) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)',
        [_COMPONENT_ID, _WO_ID, _ITEM_ID, required, issued, returned,
         opening, unit_cost, cost_amount])


def _component(conn):
    cur = conn.execute(
        'SELECT * FROM work_order_components WHERE id = ?',
        [_COMPONENT_ID])
    row = cur.fetchone()
    assert row, '组件不存在'
    return dict(zip([d[0] for d in cur.description], row))


def _txns(conn):
    cur = conn.execute(
        'SELECT t.id, t.qty, t.base_qty, t.direction, t.org_id, '
        't.location_id, t.item_id, t.uom_id, t.source_doc_type, '
        't.source_line_id, ty.code AS type_code '
        'FROM inventory_transactions t '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = t.transaction_type_id ORDER BY t.id')
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _svc(conn) -> WorkOrderService:
    return WorkOrderService(MemDataSource(conn))


# ---------------------------------------------------------------------------
# 1. 手工领料：落 ISSUE_TO_WO 事实 + 投影写 qty_issued
# ---------------------------------------------------------------------------
def test_issue_posts_transaction_and_projection():
    conn = _db()
    _seed_wo(conn)
    _seed_component(conn, required=10.0)
    result = _svc(conn).record_component_issue(
        _WO_ID, _COMPONENT_ID, 3, unit_cost=2.0, actor='tester')

    assert result['qty_issued'] == 3
    assert _component(conn)['qty_issued'] == 3
    assert _component(conn)['issue_cost_amount'] == pytest.approx(6.0)

    rows = _txns(conn)
    assert len(rows) == 1
    row = rows[0]
    assert row['type_code'] == 'ISSUE_TO_WO'
    assert row['direction'] == 'out'
    assert row['qty'] == pytest.approx(3)
    assert row['base_qty'] == pytest.approx(3)
    assert row['org_id'] == ORG_ID
    assert row['location_id'] == LOCATION_ID
    assert row['item_id'] == _ITEM_ID
    assert row['uom_id'] == UOM_ID
    assert row['source_doc_type'] == 'work_order_component'
    assert row['source_line_id'] == _COMPONENT_ID


# ---------------------------------------------------------------------------
# 2. 过账开关关闭 ⇒ 抛错（不得静默跳过）且零写入
# ---------------------------------------------------------------------------
def test_issue_raises_when_posting_disabled():
    conn = _db(posting=False)
    _seed_wo(conn)
    _seed_component(conn, required=10.0)

    with pytest.raises(WorkOrderError) as exc:
        _svc(conn).record_component_issue(_WO_ID, _COMPONENT_ID, 3)
    assert exc.value.rule == INV_POSTING_DISABLED

    assert _txns(conn) == []
    assert _component(conn)['qty_issued'] == 0
    assert _component(conn)['issue_cost_amount'] == 0


# ---------------------------------------------------------------------------
# 3. 组织无法解析 ⇒ 抛错且零写入（多组织不猜）
# ---------------------------------------------------------------------------
def test_issue_raises_when_org_unresolvable():
    conn = _db(multi_org=True)
    _seed_wo(conn)
    _seed_component(conn, required=10.0)

    with pytest.raises(InventoryError) as exc:
        _svc(conn).record_component_issue(_WO_ID, _COMPONENT_ID, 3)
    assert exc.value.code == INV_ORG_REQUIRED

    assert _txns(conn) == []
    assert _component(conn)['qty_issued'] == 0


# ---------------------------------------------------------------------------
# 4. 退料：净额冲减 + 成本回冲
# ---------------------------------------------------------------------------
def test_return_reduces_net_issued_and_cost():
    conn = _db()
    _seed_wo(conn)
    _seed_component(conn, required=10.0)
    svc = _svc(conn)
    svc.record_component_issue(_WO_ID, _COMPONENT_ID, 5, unit_cost=2.0)

    result = svc.record_component_return(_WO_ID, _COMPONENT_ID, 2)

    assert result['qty_issued'] == 3
    comp = _component(conn)
    assert comp['qty_issued'] == 3
    assert comp['issue_cost_amount'] == pytest.approx(6.0)

    codes = [(row['type_code'], row['direction'], row['qty'])
             for row in _txns(conn)]
    assert codes == [
        ('ISSUE_TO_WO', 'out', pytest.approx(5)),
        ('RETURN_FROM_WO', 'in', pytest.approx(2)),
    ]


# ---------------------------------------------------------------------------
# 5. 退料超过净领料 ⇒ 拒绝，事实与投影不变
# ---------------------------------------------------------------------------
def test_return_over_net_issued_rejected():
    conn = _db()
    _seed_wo(conn)
    _seed_component(conn, required=10.0)
    svc = _svc(conn)
    svc.record_component_issue(_WO_ID, _COMPONENT_ID, 3, unit_cost=2.0)

    with pytest.raises(WorkOrderError) as exc:
        svc.record_component_return(_WO_ID, _COMPONENT_ID, 4)
    assert exc.value.rule == WO_ISSUE_QTY_INVALID

    assert _component(conn)['qty_issued'] == 3
    assert _component(conn)['issue_cost_amount'] == pytest.approx(6.0)
    assert len(_txns(conn)) == 1


# ---------------------------------------------------------------------------
# 6. 未释放工单禁止退料
# ---------------------------------------------------------------------------
def test_return_requires_released_work_order():
    conn = _db()
    _seed_wo(conn, released=False)
    _seed_component(conn, required=10.0, issued=5.0)

    with pytest.raises(WorkOrderError) as exc:
        _svc(conn).record_component_return(_WO_ID, _COMPONENT_ID, 1)
    assert exc.value.rule == WO_ISSUE_NOT_RELEASED

    assert _txns(conn) == []
    assert _component(conn)['qty_issued'] == 5


# ---------------------------------------------------------------------------
# 7. 期初 + 事实合计（迁移回填的历史量参与投影）
# ---------------------------------------------------------------------------
def test_projection_sums_opening_and_issue_history():
    conn = _db()
    _seed_wo(conn)
    _seed_component(conn, required=20.0, opening=4.0)
    svc = _svc(conn)

    result = svc.record_component_issue(_WO_ID, _COMPONENT_ID, 3)

    assert result['qty_issued'] == 7
    assert _component(conn)['qty_issued'] == 7
    values = apply_projection(MemDataSource(conn), ISSUE_PROJECTION,
                              [_COMPONENT_ID])
    assert values[_COMPONENT_ID]['qty_issued'] == 7


# ---------------------------------------------------------------------------
# 8. 红冲原分录后投影自动回退（COALESCE 归到原类型/来源）
# ---------------------------------------------------------------------------
def test_reversal_restores_projection():
    conn = _db()
    _seed_wo(conn)
    _seed_component(conn, required=10.0)
    svc = _svc(conn)
    svc.record_component_issue(_WO_ID, _COMPONENT_ID, 4, unit_cost=2.0)
    assert _component(conn)['qty_issued'] == 4

    tx_id = _txns(conn)[0]['id']
    ds = MemDataSource(conn)
    with ds.transaction():
        InventoryPostingService(ds).reverse(
            [tx_id],
            {'source_doc_type': 'work_order_component',
             'source_doc_id': _WO_ID,
             'source_event_key': 'wo-issue-rev:1'})
        apply_projection(ds, ISSUE_PROJECTION, [_COMPONENT_ID])

    assert _component(conn)['qty_issued'] == 0