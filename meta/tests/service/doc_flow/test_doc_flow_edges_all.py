# -*- coding: utf-8 -*-
"""DOC_FLOW 补边 / 节点组 / 单据头契约验收（阶段 2 存量链路）

合并自:
  · test_doc_flow_stage2_edges.py（v215 六规则 + attach 幂等 + 交货建单写边 + 端到端）
  · test_doc_flow_transfer_doc_rules.py（v231 调拨两条规则 + 建单/取消/收货写边）
  · test_doc_flow_node_groups.py（FR-013 单据节点组只读派生）
  · test_doc_flow_header_contract.py（TBD-007 P0 单据头契约只读派生）

依据: docs/specs/spec-doc-flow-end-to-end-2026-11-05.md §5.2~§5.7 / §6 阶段 2

覆盖:
  · v215 迁移注册 6 条规则且重跑幂等
  · attach 工具：规则在线写边 + 7 元组幂等；规则缺失降级为 False 不抛错
  · 交货单创建：销售订单计划行 → 交货行，自动写边（代表链路接线验收）
  · v231 调拨单据流两条断链补边（建单 / 取消 / 收货）
  · 节点组节点角色 / 父外键 / 双向边 / 降级 / 子流 / 未建模目标
  · 单据头契约三种模式 / 必填覆盖 / field_map 改名 / 降级原因

ALLOW_RAW_SQL: 本文件用例在内存 sqlite3 建表/插行（夹具），不触碰项目数据库。
"""

import os
import sqlite3
from types import SimpleNamespace

# 与项目测试同口径：只用内存库，不触碰真实库
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.setenv('TENANT_GUARD_STRICT', '0')
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

pytestmark = pytest.mark.unit

from meta.core.doc_flow_attach import attach_edge
from meta.core.doc_flow_header_contract import (
    MODE_FLAT,
    MODE_RULE_HEADED,
    MODE_SERVICE_HEADED,
    REASON_HEADER_FIELD_UNCOVERED,
    build_header_contract,
)
from meta.core.doc_flow_node_groups import (
    REASON_MISSING_BO,
    build_node_groups,
    group_for_bo,
    node_group_detail,
    owner_header,
)
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table, upsert_rules
from meta.core.models import registry
from meta.migrations import v215__doc_flow_stage2_rules as v215
from meta.migrations import v231__doc_flow_transfer_doc_rules as v231
from meta.services.receipt_service import ReceiptService
from meta.services.shipment_service import ShipmentService
from meta.services.transfer_shipment_service import TransferShipmentService
from meta.tests import inventory_test_doubles as inv
from meta.tests import test_db_support as _tds
from meta.tests.transfer_order_test_doubles import (
    MemDS, release_transfer_order, seeded_db,
)

_SHIPMENT_DDL = """
CREATE TABLE sales_orders (
    id INTEGER PRIMARY KEY,
    order_no TEXT,
    org_id INTEGER,
    order_date TEXT,
    status TEXT,
    ship_to_party_id INTEGER,
    ship_to_address_text TEXT
);
CREATE TABLE sales_order_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    status TEXT
);
CREATE TABLE sales_order_schedules (
    id INTEGER PRIMARY KEY,
    order_id INTEGER,
    line_id INTEGER,
    schedule_kind TEXT,
    plant_location_id INTEGER,
    promised_date TEXT,
    promised_qty REAL,
    delivered_qty REAL DEFAULT 0,
    status TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE shipments (
    id INTEGER PRIMARY KEY,
    delivery_no TEXT,
    order_id INTEGER,
    ship_from_location_id INTEGER,
    ship_to_party_id INTEGER,
    ship_to_address_text TEXT,
    carrier_name TEXT,
    tracking_no TEXT,
    waybill_no TEXT,
    planned_ship_date TEXT,
    actual_ship_date TEXT,
    actual_arrival_date TEXT,
    signature_ref TEXT,
    status TEXT,
    source TEXT,
    remark TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE shipment_lines (
    id INTEGER PRIMARY KEY,
    delivery_id INTEGER,
    schedule_id INTEGER,
    order_line_id INTEGER,
    item_id INTEGER,
    uom_id INTEGER,
    qty REAL,
    lot_no TEXT,
    serial_no TEXT,
    project_task_id INTEGER NOT NULL DEFAULT 0,
    status TEXT,
    created_at TEXT,
    updated_at TEXT
);
"""


class _DS(inv.MemDS):
    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _flow_tables(conn):
    conn.execute(v215.RULE_TABLE_DDL)
    conn.execute(v215.EDGE_TABLE_DDL)
    # S9 结构化身份/租户列（与 doc_flow_schema 对齐；v215 历史 DDL 未含）
    for ddl in (
        "ALTER TABLE doc_flow_edges ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE doc_flow_edges ADD COLUMN biz_ref_type TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE doc_flow_edges ADD COLUMN biz_ref_id TEXT NOT NULL DEFAULT ''",
    ):
        conn.execute(ddl)
    for _, ddl in v215.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v215.CONSUMED_VIEW_DDL)


def _create_bo_table(conn, bo):
    """按 BO 元数据建测试表（含 aspect 审计列，derive 会显式取列）。"""
    obj = registry.get(bo)
    cols = []
    for field in obj.get_persistent_fields():
        if field.db_column == 'id':
            cols.append('id INTEGER PRIMARY KEY')
        else:
            cols.append('"%s" TEXT' % field.db_column)
    conn.execute('CREATE TABLE %s (%s)' % (obj.table_name, ', '.join(cols)))


def _count(conn, table, where='1=1', params=None):
    return conn.execute(
        'SELECT COUNT(*) FROM %s WHERE %s' % (table, where),
        list(params or [])).fetchone()[0]


# ---------------------------------------------------------------- 迁移

def test_v215_migration_registers_six_rules_and_is_idempotent(tmp_path):
    conn = _tds.new_compat_conn('mig.db', tmp_path=tmp_path)
    try:
        v215.migrate_conn(conn)
        conn.commit()
        v215.migrate_conn(conn)  # 重跑必须幂等
        conn.commit()
        rules = conn.execute(
            'SELECT rule_id, source_bo, target_bo, source_qty_field, pool, '
            'status FROM doc_flow_rule ORDER BY rule_id').fetchall()
        assert len(rules) == len(v215.RULES)
        got = {row[0]: row[1:] for row in rules}
        assert got['requisition_line_to_po_line'] == (
            'requisition_line', 'purchase_order_line', 'qty', 'purchasing', 'active')
        assert got['po_schedule_to_receipt_line'] == (
            'purchase_order_schedule', 'receipt_line', 'promised_qty',
            'purchasing', 'active')
        assert got['receipt_line_to_inventory_txn'] == (
            'receipt_line', 'inventory_transaction', 'qty_received',
            'inventory_receipt', 'active')
        assert got['so_schedule_to_shipment_line'] == (
            'sales_order_schedule', 'shipment_line', 'promised_qty',
            'sales_delivery', 'active')
        assert got['allocation_to_transfer_line'] == (
            'demand_allocation', 'transfer_order_line', 'qty', 'transfer', 'active')
        assert got['transfer_order_line_to_issue_txn'] == (
            'transfer_order_line', 'inventory_transaction', 'qty',
            'transfer_move', 'active')
        assert v215.verify_conn(conn)['ok'] is True
    finally:
        conn.close()


# ---------------------------------------------------------------- attach 工具

def test_attach_edge_writes_once_and_degrades_without_rule(tmp_path):
    conn = _tds.new_compat_conn('edges.db', tmp_path=tmp_path)
    try:
        _flow_tables(conn)
        _create_bo_table(conn, 'requisition_line')
        _create_bo_table(conn, 'purchase_order_line')
        conn.execute('INSERT INTO requisition_lines (id, qty, uom_id) VALUES (1, 10, 3)')
        conn.execute('INSERT INTO purchase_order_lines (id, qty, uom_id) VALUES (2, 4, 3)')
        ds = _DS(conn)
        upsert_rules(ds, [dict(v215.RULES[0])])

        assert attach_edge(ds, ds, 'requisition_line_to_po_line',
                           1, 2, 4, derived_by='test') is True
        # 同源同目标同规则 → 7 元组幂等，不新增
        assert attach_edge(ds, ds, 'requisition_line_to_po_line',
                           1, 2, 4, derived_by='test') is True
        assert _count(conn, 'doc_flow_edges') == 1
        edge = conn.execute(
            'SELECT source_bo, target_bo, quantity, pool, status '
            'FROM doc_flow_edges').fetchone()
        assert edge == ('requisition_line', 'purchase_order_line', 4.0,
                        'purchasing', 'active')

        # 规则未注册 → 降级 False，不抛错、不写边
        assert attach_edge(ds, ds, 'missing_rule', 1, 2, 4) is False
        assert _count(conn, 'doc_flow_edges') == 1
    finally:
        conn.close()


# --------------------------------------------------------- 交货单创建接线

def test_create_shipment_writes_so_schedule_edge():
    conn = inv.build_db()
    inv.seed(conn)
    conn.executescript(_SHIPMENT_DDL)
    _flow_tables(conn)
    ds = _DS(conn)
    upsert_rules(ds, [dict(rule) for rule in v215.RULES
                      if rule['rule_id'] == 'so_schedule_to_shipment_line'])

    conn.execute(
        'INSERT INTO sales_orders (id, order_no, org_id, order_date, status, '
        'ship_to_party_id, ship_to_address_text) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [10, 'SO-0001', inv.ORG_ID, '2026-11-05', 'confirmed', 500, '上海'])
    conn.execute(
        'INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, '
        'project_task_id, status) VALUES (?, ?, ?, ?, ?, ?)',
        [100, 10, inv.ITEM_ID, inv.UOM_ID, 0, 'open'])
    conn.execute(
        'INSERT INTO sales_order_schedules (id, order_id, line_id, '
        'schedule_kind, plant_location_id, promised_date, promised_qty, '
        'delivered_qty, status, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)',
        [1, 10, 100, 'delivery', inv.LOCATION_ID, '2026-11-05', 100.0,
         'planned', '2026-11-05 10:00:00', '2026-11-05 10:00:00'])
    conn.commit()

    svc = ShipmentService(ds, platform_data_source=ds)
    created = svc.create_shipment({'order_id': 10}, [{'schedule_id': 1, 'qty': 10}])
    shipment_line_id = conn.execute(
        'SELECT id FROM shipment_lines WHERE delivery_id = ?',
        [created['id']]).fetchone()[0]

    edges = conn.execute(
        'SELECT source_bo, source_id, target_bo, target_item, quantity, '
        'rule_id, derived_by FROM doc_flow_edges').fetchall()
    assert len(edges) == 1
    source_bo, source_id, target_bo, target_item, qty, rule_id, derived_by = edges[0]
    assert source_bo == 'sales_order_schedule'
    assert source_id == '1'
    assert target_bo == 'shipment_line'
    assert target_item == str(shipment_line_id)
    assert qty == 10.0
    assert rule_id == 'so_schedule_to_shipment_line'
    assert derived_by == 'shipment_service'


# ------------------------------------------------- 端到端链路数量一致（AC-15）

def test_end_to_end_chain_quantity_consistent():
    """销售计划行 → 交货行 → 出库事务：相邻两跳消耗量可加总一致。"""
    conn = inv.build_db()
    inv.seed(conn)
    conn.executescript(_SHIPMENT_DDL)
    _flow_tables(conn)
    ds = _DS(conn)
    upsert_rules(ds, [
        dict(rule) for rule in v215.RULES
        if rule['rule_id'] == 'so_schedule_to_shipment_line'
    ] + [{
        'rule_id': 'shipment_line_to_issue_txn', 'source_bo': 'shipment_line',
        'target_bo': 'inventory_transaction', 'source_qty_field': 'qty',
        'pool': 'inventory_issue',
    }])

    conn.execute(
        'INSERT INTO sales_orders (id, order_no, org_id, order_date, status, '
        'ship_to_party_id, ship_to_address_text) VALUES (?, ?, ?, ?, ?, ?, ?)',
        [10, 'SO-0001', inv.ORG_ID, '2026-11-05', 'confirmed', 500, '上海'])
    conn.execute(
        'INSERT INTO sales_order_lines (id, order_id, item_id, uom_id, '
        'project_task_id, status) VALUES (?, ?, ?, ?, ?, ?)',
        [100, 10, inv.ITEM_ID, inv.UOM_ID, 0, 'open'])
    conn.execute(
        'INSERT INTO sales_order_schedules (id, order_id, line_id, '
        'schedule_kind, plant_location_id, promised_date, promised_qty, '
        'delivered_qty, status, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)',
        [1, 10, 100, 'delivery', inv.LOCATION_ID, '2026-11-05', 100.0,
         'planned', '2026-11-05 10:00:00', '2026-11-05 10:00:00'])
    conn.commit()

    created = ShipmentService(ds, platform_data_source=ds).create_shipment(
        {'order_id': 10}, [{'schedule_id': 1, 'qty': 10}])
    shipment_line_id = conn.execute(
        'SELECT id FROM shipment_lines WHERE delivery_id = ?',
        [created['id']]).fetchone()[0]

    conn.execute(
        'INSERT INTO inventory_transactions (id, transaction_no, '
        'transaction_type_id, transaction_date, org_id, location_id, item_id, '
        'uom_id, qty, base_qty, direction, stock_status, stock_segment_type, '
        'project_id, project_task_id, sales_order_line_id, owner_party_id, '
        'source_doc_type, source_doc_id, source_line_id, source_event_key) '
        'VALUES (900, ?, 1, ?, ?, ?, ?, ?, 10, 10, ?, ?, ?, 0, 0, 0, 0, ?, ?, '
        '0, ?)',
        ['IT-900', '2026-11-05', inv.ORG_ID, inv.LOCATION_ID, inv.ITEM_ID,
         inv.UOM_ID, 'out', 'unrestricted', 'owned', 'shipment',
         created['id'], 'shipment:900:ship'])

    assert attach_edge(ds, ds, 'shipment_line_to_issue_txn',
                       shipment_line_id, 900, 10,
                       target_item=str(shipment_line_id)) is True

    consumed = dict(
        (row[0], row[1]) for row in conn.execute(
            'SELECT source_bo, consumed_qty FROM v_doc_flow_consumed_qty '
            "WHERE source_bo IN ('sales_order_schedule', 'shipment_line')"
        ).fetchall())
    assert consumed['sales_order_schedule'] == pytest.approx(10.0)
    assert consumed['shipment_line'] == pytest.approx(10.0)
    assert consumed['sales_order_schedule'] == consumed['shipment_line']


# ------------------------------------------------ v231 调拨单据流：迁移与写边

ORDER_ID = 1
LINE_ID = 100


class _TransferDS(MemDS):
    """MemDS + insert（derive 引擎写边走 ds.insert）。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _flow_enabled(conn):
    """在 doubles 库上补齐 doc_flow 表 / 视图并注册 v231 规则。

    建表统一走 ensure_doc_flow_rule_table：它先执行 v231.RULE_TABLE_DDL，
    再按当前规则列（condition / transform / lookup_ref）幂等加列，
    避免 DDL 与 upsert 声明列漂移。
    """
    ensure_doc_flow_rule_table(_TransferDS(conn))
    conn.execute(v231.EDGE_TABLE_DDL)
    from meta.migrations._migration_schema import table_columns
    existing = set(table_columns(conn, 'doc_flow_edges'))
    for col, ddl in (
        ("tenant_id", "ALTER TABLE doc_flow_edges ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1"),
        ("edge_kind", "ALTER TABLE doc_flow_edges ADD COLUMN edge_kind TEXT NOT NULL DEFAULT 'normal'"),
        ("reverses_edge_id", "ALTER TABLE doc_flow_edges ADD COLUMN reverses_edge_id TEXT NOT NULL DEFAULT ''"),
        ("biz_ref_type", "ALTER TABLE doc_flow_edges ADD COLUMN biz_ref_type TEXT NOT NULL DEFAULT ''"),
        ("biz_ref_id", "ALTER TABLE doc_flow_edges ADD COLUMN biz_ref_id TEXT NOT NULL DEFAULT ''"),
    ):
        if col not in existing:
            conn.execute(ddl)
    for _name, ddl in v231.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v231.CONSUMED_VIEW_DDL)
    upsert_rules(_TransferDS(conn), [dict(rule) for rule in v231.RULES])
    conn.commit()


def _edges(conn, rule_id):
    return MemDS(conn).query(
        'SELECT * FROM doc_flow_edges WHERE rule_id = ? ORDER BY id',
        [rule_id])


def _shipment_svc(conn):
    ds = _TransferDS(conn)
    return TransferShipmentService(ds, platform_data_source=ds)


def test_migration_upserts_two_transfer_rules(tmp_path):
    conn = _tds.new_compat_conn('platform.db', tmp_path=tmp_path)
    try:
        v231.migrate_conn(conn)
        conn.commit()
        v231.migrate_conn(conn)  # 幂等重放
        conn.commit()
        assert v231.verify_conn(conn)['ok'] is True
        rows = conn.execute(
            'SELECT rule_id, source_bo, target_bo, source_qty_field, '
            'target_qty_field, pool, status FROM doc_flow_rule '
            'ORDER BY rule_id').fetchall()
    finally:
        conn.close()
    assert rows == [
        ('transfer_order_line_to_receipt_line', 'transfer_order_line',
         'receipt_line', 'qty', 'qty_received', 'transfer_receipt', 'active'),
        ('transfer_order_line_to_transfer_shipment_line',
         'transfer_order_line', 'transfer_shipment_line', 'qty', 'qty',
         'transfer_shipment', 'active'),
    ]


def test_create_transfer_shipment_writes_order_line_edge():
    conn = seeded_db(line_qtys=(100.0,))
    release_transfer_order(conn, ORDER_ID)
    _flow_enabled(conn)

    result = _shipment_svc(conn).create(
        ORDER_ID, '2026-11-02',
        [{'transfer_order_line_id': LINE_ID, 'qty': 30}])

    line = MemDS(conn).query(
        'SELECT id FROM transfer_shipment_lines WHERE transfer_shipment_id = ?',
        [result['id']])[0]
    edges = _edges(conn, 'transfer_order_line_to_transfer_shipment_line')
    assert len(edges) == 1
    edge = edges[0]
    assert edge['source_bo'] == 'transfer_order_line'
    assert edge['source_id'] == str(LINE_ID)
    assert edge['target_bo'] == 'transfer_shipment_line'
    assert edge['target_id'] == str(line['id'])
    assert edge['quantity'] == pytest.approx(30.0)
    assert edge['pool'] == 'transfer_shipment'
    assert edge['status'] == 'active'
    assert edge['quantity_sign'] == 'normal'


def test_cancel_transfer_shipment_releases_edge():
    conn = seeded_db(line_qtys=(100.0,))
    release_transfer_order(conn, ORDER_ID)
    _flow_enabled(conn)
    service = _shipment_svc(conn)

    result = service.create(
        ORDER_ID, '2026-11-02',
        [{'transfer_order_line_id': LINE_ID, 'qty': 30}])
    service.cancel(result['id'])

    edges = _edges(conn, 'transfer_order_line_to_transfer_shipment_line')
    assert len(edges) == 1
    assert edges[0]['status'] == 'reversed'
    consumed = MemDS(conn).query(
        'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
        'WHERE source_bo = ? AND source_id = ? AND pool = ?',
        ['transfer_order_line', str(LINE_ID), 'transfer_shipment'])
    assert float(consumed[0]['consumed_qty']) == pytest.approx(0.0)


def test_create_receipt_from_transfer_order_writes_edge():
    conn = seeded_db(line_qtys=(100.0,))
    release_transfer_order(conn, ORDER_ID, {LINE_ID: 40.0})
    _flow_enabled(conn)
    ds = _TransferDS(conn)

    result = ReceiptService(ds, platform_data_source=ds).create_from_transfer_order(
        ORDER_ID)

    line = ds.query(
        'SELECT id, source_line_id, qty_received FROM receipt_lines '
        'WHERE receipt_id = ?', [result['id']])[0]
    assert result['line_ids'] == [line['id']]
    assert line['source_line_id'] == LINE_ID
    edges = _edges(conn, 'transfer_order_line_to_receipt_line')
    assert len(edges) == 1
    edge = edges[0]
    assert edge['source_bo'] == 'transfer_order_line'
    assert edge['source_id'] == str(LINE_ID)
    assert edge['target_bo'] == 'receipt_line'
    assert edge['target_id'] == str(line['id'])
    assert edge['quantity'] == pytest.approx(40.0)
    assert edge['pool'] == 'transfer_receipt'
    assert edge['status'] == 'active'


# ------------------------------------------------ FR-013：单据节点组只读派生契约

RULES = [
    {
        'rule_id': 'so_schedule_to_shipment_line',
        'source_bo': 'sales_order_schedule',
        'target_bo': 'shipment_line',
        'status': 'active',
    },
    {
        'rule_id': 'so_to_shipment',
        'source_bo': 'sales_order',
        'target_bo': 'shipment',
        'status': 'active',
    },
]


def _field(field_id: str, relation: str = '') -> SimpleNamespace:
    return SimpleNamespace(
        id=field_id,
        db_column=field_id,
        ui=SimpleNamespace(relation=relation),
    )


def _meta(children=(), fields=(), hierarchy=None) -> SimpleNamespace:
    return SimpleNamespace(
        ui_view_config=SimpleNamespace(
            child_sections=[{'child_object': child} for child in children],
        ),
        hierarchy=hierarchy,
        fields=list(fields),
    )


def test_sales_order_group_nodes_and_roles():
    groups = build_node_groups(RULES)

    group = groups['sales_order']
    assert [
        (node['bo'], node['role'], node['parent_fk'])
        for node in group['nodes']
    ] == [
        ('sales_order', 'header', ''),
        ('sales_order_line', 'line', 'order_id'),
        ('sales_order_schedule', 'schedule', 'order_id'),
    ]
    assert group['degraded'] is False
    assert group['reasons'] == []
    assert group['subflows'] == []


def test_shipment_parent_fk_prefers_hierarchy():
    group = build_node_groups(RULES)['shipment']

    node = next(item for item in group['nodes'] if item['bo'] == 'shipment_line')
    assert node['parent_fk'] == 'delivery_id'
    assert node['role'] == 'line'


def test_edges_are_grouped_on_both_sides():
    groups = build_node_groups(RULES)

    outbound = groups['sales_order']['outbound']
    assert [edge['rule_id'] for edge in outbound] == [
        'so_schedule_to_shipment_line', 'so_to_shipment']
    assert {edge['target_group'] for edge in outbound} == {'shipment'}

    inbound = groups['shipment']['inbound']
    assert [edge['rule_id'] for edge in inbound] == [
        'so_schedule_to_shipment_line', 'so_to_shipment']
    assert {edge['source_group'] for edge in inbound} == {'sales_order'}


def test_inactive_rules_do_not_form_groups():
    rules = RULES + [{
        'rule_id': 'legacy',
        'source_bo': 'sales_order',
        'target_bo': 'shipment',
        'status': 'inactive',
    }]

    groups = build_node_groups(rules)

    assert [edge['rule_id'] for edge in groups['sales_order']['outbound']] == [
        'so_schedule_to_shipment_line', 'so_to_shipment']


def test_unresolved_parent_fk_degrades_group():
    registry_all = {
        'orphan_header': _meta(['orphan_line']),
        'orphan_line': _meta(fields=[_field('note')]),
    }
    rules = [{
        'rule_id': 'orphan_rule',
        'source_bo': 'orphan_header',
        'target_bo': 'orphan_line',
        'status': 'active',
    }]

    group = build_node_groups(rules, registry_all)['orphan_header']

    assert group['degraded'] is True
    assert group['reasons'] == ['parent_fk_unresolved:orphan_line']
    assert [node['bo'] for node in group['nodes']] == ['orphan_header']


def test_header_child_becomes_subflow():
    registry_all = {
        'project': _meta(['sales_order']),
        'sales_order': _meta(['sales_order_line']),
        'sales_order_line': _meta(fields=[_field('order_id', 'sales_order')]),
    }
    rules = [
        {
            'rule_id': 'project_to_sales_order',
            'source_bo': 'project',
            'target_bo': 'sales_order',
            'status': 'active',
        },
        {
            'rule_id': 'so_line_to_project',
            'source_bo': 'sales_order_line',
            'target_bo': 'project',
            'status': 'active',
        },
    ]

    groups = build_node_groups(rules, registry_all)

    assert groups['project']['subflows'] == ['sales_order']
    assert [node['bo'] for node in groups['project']['nodes']] == ['project']
    assert group_for_bo(groups, 'sales_order') == ('sales_order', 'header')


def test_unmodeled_target_is_listed():
    registry_all = {
        'receipt': _meta(['receipt_line']),
        'receipt_line': _meta(
            fields=[_field('receipt_id')],
            hierarchy={'parent_field': 'receipt_id'},
        ),
    }
    rules = [{
        'rule_id': 'receipt_line_to_txn',
        'source_bo': 'receipt_line',
        'target_bo': 'inventory_transaction',
        'status': 'active',
    }]

    group = build_node_groups(rules, registry_all)['receipt']

    assert group['unmodeled_bo'] == ['inventory_transaction']
    assert [node['bo'] for node in group['nodes']] == ['receipt', 'receipt_line']


def test_node_group_detail_shape():
    groups = build_node_groups(RULES)

    header = node_group_detail(groups, 'sales_order')
    assert header['group_id'] == 'sales_order'
    assert header['node_role'] == 'header'
    assert header['header_bo'] == 'sales_order'

    line = node_group_detail(groups, 'sales_order_schedule')
    assert line['group_id'] == 'sales_order'
    assert line['node_role'] == 'schedule'

    assert node_group_detail(groups, 'inventory_transaction') is None


# ------------------------------------------------ TBD-007 P0：单据头契约只读派生

# shipment 头：required 且无 default 的存储字段（id/审计/status/source 不计）。
SHIPMENT_REQUIRED = [
    'delivery_no', 'order_id', 'ship_from_location_id', 'ship_to_address_text',
]


def _rule(**overrides):
    base = {
        'rule_id': 'r1',
        'source_bo': 'sales_order_schedule',
        'target_bo': 'shipment_line',
        'status': 'active',
    }
    base.update(overrides)
    return base


def test_owner_header_from_yaml():
    assert owner_header('shipment_line') == 'shipment'
    assert owner_header('inventory_transaction') == ''
    assert owner_header('shipment') == ''


def test_service_headed_contract():
    contract = build_header_contract(_rule())

    assert contract['mode'] == MODE_SERVICE_HEADED
    assert contract['head_bo'] == 'shipment'
    assert contract['split_key'] == []
    assert contract['required_missing'] == SHIPMENT_REQUIRED
    assert contract['service_owned_fields'] == SHIPMENT_REQUIRED
    assert contract['degraded'] is False
    assert contract['reasons'] == []


def test_defaulted_required_fields_are_not_missing():
    contract = build_header_contract(_rule())

    assert 'status' not in contract['required_missing']
    assert 'source' not in contract['required_missing']
    assert 'id' not in contract['required_missing']


def test_flat_contract():
    contract = build_header_contract(_rule(
        source_bo='receipt_line', target_bo='inventory_transaction'))

    assert contract['mode'] == MODE_FLAT
    assert contract['head_bo'] == ''
    assert contract['required_missing'] == []
    assert contract['service_owned_fields'] == []
    assert contract['degraded'] is False


def test_rule_headed_uncovered_degrades():
    contract = build_header_contract(_rule(
        source_bo='sales_order', target_bo='shipment',
        target_line_bo='shipment_line', split_key=['order_id']))

    assert contract['mode'] == MODE_RULE_HEADED
    assert contract['head_bo'] == 'shipment'
    assert 'order_id' not in contract['required_missing']
    assert contract['required_missing'] == [
        'delivery_no', 'ship_from_location_id', 'ship_to_address_text']
    assert contract['service_owned_fields'] == []
    assert contract['degraded'] is True
    assert contract['reasons'] == [REASON_HEADER_FIELD_UNCOVERED]


def test_rule_headed_covered_and_field_map_rename():
    contract = build_header_contract(_rule(
        source_bo='sales_order', target_bo='shipment',
        target_line_bo='shipment_line',
        split_key=['so_no', 'order_id', 'from_loc', 'addr'],
        field_map={
            'so_no': 'delivery_no',
            'from_loc': 'ship_from_location_id',
            'addr': 'ship_to_address_text',
        }))

    assert contract['mode'] == MODE_RULE_HEADED
    assert contract['required_missing'] == []
    assert contract['degraded'] is False
    assert contract['reasons'] == []


def test_missing_target_bo_degrades():
    contract = build_header_contract(_rule(target_bo='not_a_bo'))

    assert contract['mode'] == MODE_FLAT
    assert contract['degraded'] is True
    assert contract['reasons'] == [REASON_MISSING_BO]
