# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件复用 test_supplier_sourcing 的临时库夹具，并按 v231 的 DDL
#   在临时库里补 doc_flow 表；不触碰生产库。
"""v327 供应商寻源单据流规则与边回填（spec §17.3.3 / §18.3.1）

覆盖：
  · 迁移幂等：三条规则 active、两个控制参数写入、连跑两次零新增；
  · 请购转寻源写 `REQ_TO_SOURCING` 边（pool=sourcing），list_edges 可追溯；
  · 迁移重复回填不重复计边（7 元组幂等）；
  · 授标生成 PO 后写 `SOURCING_TO_PO` 边（pool=po，数量=授标量）。
"""

import sqlite3

import pytest

from meta.migrations import v231__doc_flow_transfer_doc_rules as v231
from meta.migrations import v327__supplier_sourcing_flow as v327
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.services.doc_flow_service import DocFlowService
from meta.services.supplier_award_service import award
from meta.services.supplier_negotiation_service import (
    close,
    create_from_requisition as create_from_requisition_record,
    publish,
    start_evaluation,
)
from meta.services.supplier_response_service import submit_response
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.service.test_supplier_sourcing import (
    DUE_FUTURE,
    SUPPLIER_A,
    STAMP,
    build_db,
    create_negotiation,
    response_line_id_of,
)

pytestmark = pytest.mark.integration


class _DS(MemDS):
    """MemDS + insert（派生引擎写边走 ds.insert）。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _ensure_registry():
    """单文件运行时不依赖 conftest 的 schema 加载。"""
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir, register_from_directory,
        )
        schema_dir = get_yaml_schema_dir()
        if schema_dir:
            register_from_directory(schema_dir)


def _enable_flow(db_path, ds):
    """临时库补 doc_flow 表 / 视图 + 跑 v327 迁移（规则 + 回填）。"""
    ensure_doc_flow_rule_table(ds)
    ds.execute(v231.EDGE_TABLE_DDL)
    for _name, ddl in v231.EDGE_INDEXES:
        ds.execute(ddl)
    ds.execute(v231.CONSUMED_VIEW_DDL)
    ds.commit()
    assert v327.migrate(str(db_path)) is True


@pytest.fixture(autouse=True)
def _platform_is_app(monkeypatch):
    """attach_edge 的平台库回退到应用库（单库测试口径）。"""
    from meta.core import datasource
    monkeypatch.setattr(datasource, 'get_platform_data_source', lambda: None)
    _ensure_registry()
    yield


def _edges(ds, rule_id):
    return ds.query(
        'SELECT * FROM doc_flow_edges WHERE rule_id = ? ORDER BY id', [rule_id])


def _insert_requisition(ds):
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisitions ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_no TEXT,'
        " status TEXT DEFAULT 'draft', requester_org_id INTEGER,"
        ' deliver_to_org_id INTEGER, need_date TEXT, created_at TEXT,'
        ' updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisition_lines ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_id INTEGER,'
        ' line_no TEXT, line_type TEXT, item_id INTEGER, description TEXT,'
        ' qty REAL, uom_id INTEGER, need_date TEXT,'
        " status TEXT DEFAULT 'open', created_at TEXT, updated_at TEXT,"
        ' tenant_id INTEGER NOT NULL DEFAULT 1)')
    cursor = ds.execute(
        'INSERT INTO requisitions (requisition_no, status, requester_org_id, '
        ' deliver_to_org_id, need_date, created_at, updated_at) '
        "VALUES ('REQ-V327', 'approved', 1, 1, ?, ?, ?)",
        [DUE_FUTURE, STAMP, STAMP])
    requisition_id = cursor.lastrowid
    line_ids = []
    for line_no, qty in (('10', 3), ('20', 4)):
        line_cursor = ds.execute(
            'INSERT INTO requisition_lines (requisition_id, line_no, line_type, '
            ' description, qty, uom_id, status, created_at, updated_at) '
            "VALUES (?, ?, 'goods', ?, ?, 3, 'open', ?, ?)",
            [requisition_id, line_no, '需求 {0}'.format(line_no), qty,
             STAMP, STAMP])
        line_ids.append(line_cursor.lastrowid)
    ds.commit()
    return requisition_id, line_ids


def test_migration_registers_rules_and_params_idempotently(tmp_path):
    db_path = tmp_path / 'platform.db'
    conn = sqlite3.connect(str(db_path))
    ensure_doc_flow_rule_table(MemDS(conn))
    conn.execute(v231.EDGE_TABLE_DDL)
    for _name, ddl in v231.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v231.CONSUMED_VIEW_DDL)
    conn.execute(
        'CREATE TABLE control_parameter_defs ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,'
        ' domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT,'
        ' description TEXT, status TEXT, created_at TEXT)')
    conn.commit()

    assert v327.migrate(str(db_path)) is True
    assert v327.migrate(str(db_path)) is True  # 幂等重放
    result = v327.verify(str(db_path))
    assert result['ok'] is True
    assert result['checks']['rules_active'] is True

    rows = conn.execute(
        'SELECT rule_id, source_bo, target_bo, source_qty_field, '
        'target_qty_field, pool, status FROM doc_flow_rule '
        'WHERE rule_id IN (?, ?, ?) ORDER BY rule_id',
        [rule['rule_id'] for rule in v327.RULES]).fetchall()
    assert rows == [
        ('REQ_TO_SOURCING', 'requisition_line', 'supplier_negotiation_line',
         'qty', 'qty', 'sourcing', 'active'),
        ('SOURCING_TO_CONTRACT', 'supplier_negotiation_line',
         'purchase_contract_line', 'qty', 'contract_qty', 'contract', 'active'),
        ('SOURCING_TO_PO', 'supplier_negotiation_line', 'purchase_order_line',
         'qty', 'qty', 'po', 'active'),
    ]
    params = dict(conn.execute(
        'SELECT code, default_value FROM control_parameter_defs').fetchall())
    assert params == {
        'supplier_sourcing.allow_expired_award': '0',
        'supplier_sourcing.fx_rate_type': 'spot',
    }
    conn.close()


def test_create_from_requisition_writes_sourcing_edge(tmp_path):
    conn, base = build_db(tmp_path, 'req_flow.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'req_flow.db', ds)
    requisition_id, requisition_line_ids = _insert_requisition(ds)

    result = create_from_requisition_record(ds, {
        'requisition_id': requisition_id,
        'line_ids': requisition_line_ids,
        'buyer_user_id': 1,
        'due_at': DUE_FUTURE,
        'supplier_ids': [SUPPLIER_A],
    }, user_id='tester', now=STAMP)

    edges = _edges(ds, 'REQ_TO_SOURCING')
    assert len(edges) == len(requisition_line_ids) == 2
    assert {edge['source_id'] for edge in edges} == {
        str(line_id) for line_id in requisition_line_ids}
    assert {edge['target_id'] for edge in edges} == {
        str(line_id) for line_id in result['line_ids']}
    assert {edge['pool'] for edge in edges} == {'sourcing'}
    assert {edge['status'] for edge in edges} == {'active'}

    trace = DocFlowService(ds, ds).list_edges(
        source_bo='requisition_line', source_id=requisition_line_ids[0])
    assert trace['total'] == 1
    assert trace['items'][0]['target_bo'] == 'supplier_negotiation_line'

    # 迁移重复回填：运行时边已存在 → 7 元组幂等，零新增
    assert v327.migrate(str(tmp_path / 'req_flow.db')) is True
    assert len(_edges(ds, 'REQ_TO_SOURCING')) == 2
    conn.close()


def test_award_po_writes_sourcing_to_po_edge(tmp_path):
    conn, base = build_db(tmp_path, 'award_flow.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'award_flow.db', ds)

    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100, 50), supplier_ids=(SUPPLIER_A,),
        due_at=DUE_FUTURE, award_outcome='po')
    publish(ds, negotiation_id, user_id=1)
    close(ds, negotiation_id, user_id=1)
    start_evaluation(ds, negotiation_id, user_id=1)
    response_id = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_A,
         'lines': [
             {'negotiation_line_id': line_ids[0], 'qty': 60, 'unit_price': 10},
             {'negotiation_line_id': line_ids[1], 'qty': 50, 'unit_price': 20},
         ]},
        user_id=1)['response_id']

    award(ds, negotiation_id, [
        {'response_line_id': response_line_id_of(ds, response_id, line_ids[0]),
         'awarded_qty': 60},
        {'response_line_id': response_line_id_of(ds, response_id, line_ids[1]),
         'awarded_qty': 50},
    ], user_id=1)

    po_lines = ds.query(
        'SELECT id, qty FROM purchase_order_lines ORDER BY id')
    assert len(po_lines) == 2
    edges = _edges(ds, 'SOURCING_TO_PO')
    assert len(edges) == 2
    assert {edge['source_id'] for edge in edges} == {
        str(line_id) for line_id in line_ids}
    assert {edge['target_id'] for edge in edges} == {
        str(row['id']) for row in po_lines}
    assert {edge['pool'] for edge in edges} == {'po'}
    assert sum(float(edge['quantity']) for edge in edges) == pytest.approx(110.0)
    conn.close()
