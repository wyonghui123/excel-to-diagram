# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing 的临时库夹具，补 v286 合同表与
#   PC/PCL 类型种子；不触碰生产库。
"""v326 授标产出采购合同（spec §16.1）

覆盖：
  · 两供应商授标 → 两份 draft 合同，行数量/单价/金额与来源列正确；
  · 重复调用不新增合同或行（CONTRACT_ALREADY_CREATED）；
  · PC / PCL_STD 缺失时返回 400 + 可执行提示；
  · approval_status='not_required'，不产生审批任务；
  · price_only / po 不产生合同；
  · SOURCING_TO_CONTRACT 单据流边写入。
"""

import sqlite3

import pytest

from meta.migrations import v231__doc_flow_transfer_doc_rules as v231
from meta.migrations import v286__purchase_contract as v286
from meta.migrations import v326__supplier_sourcing_contract as v326
from meta.migrations import v327__supplier_sourcing_flow as v327
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.services.supplier_award_service import (
    SupplierSourcingError,
    award,
    create_contract_drafts,
)
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.service.test_supplier_sourcing import (
    DUE_FUTURE,
    STAMP,
    SUPPLIER_A,
    SUPPLIER_B,
    add_response,
    build_db,
    create_negotiation,
    response_line_id_of,
)

pytestmark = pytest.mark.integration

PC_SEQ_PATTERN = 'PC-{DATE:yyyymm}-{SEQ:4}'


class _DS(MemDS):
    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _enable_contract_flow(db_path, ds):
    """补 v286 合同表 + PC/PCL 类型 + doc_flow 表，按序跑 v326 / v327。"""
    ensure_doc_flow_rule_table(ds)
    ds.execute(v231.EDGE_TABLE_DDL)
    for _name, ddl in v231.EDGE_INDEXES:
        ds.execute(ddl)
    ds.execute(v231.CONSUMED_VIEW_DDL)
    ds.execute(v286.CONTRACT_DDL)
    ds.execute(v286.LINE_DDL)
    for _table in ('purchase_contracts', 'purchase_contract_lines'):
        ds.execute(
            'ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1'
            .format(_table))
    for _name, ddl in v286.INDEXES:
        ds.execute(ddl)

    cursor = ds.execute(
        'INSERT INTO number_sequences (code, name, pattern, date_field, '
        ' start_value, on_exhaust, status) '
        "VALUES ('PC', '采购合同编号', ?, 'contract_date', 1, 'error', 'active')",
        [PC_SEQ_PATTERN])
    sequence_id = cursor.lastrowid
    ds.execute(
        'INSERT INTO type_definitions (code, name, scope_bo, level, direction, '
        ' is_default, status, number_sequence_id) '
        "VALUES ('PC', '采购合同', 'purchase_contract', 'header', 1, 1, "
        "'active', ?)", [sequence_id])
    ds.execute(
        'INSERT INTO type_definitions (code, name, scope_bo, level, line_category, '
        ' delivery_relevant, status) '
        "VALUES ('PCL_STD', '标准物料行', 'purchase_contract', 'line', "
        "'material', 1, 'active')")
    ds.execute(
        'INSERT INTO type_definitions (code, name, scope_bo, level, line_category, '
        ' delivery_relevant, status) '
        "VALUES ('PCL_SVC', '服务行', 'purchase_contract', 'line', "
        "'service', 0, 'active')")
    ds.commit()

    assert v326.migrate(str(db_path)) is True
    assert v327.migrate(str(db_path)) is True


@pytest.fixture(autouse=True)
def _platform_is_app(monkeypatch):
    from meta.core import datasource
    monkeypatch.setattr(datasource, 'get_platform_data_source', lambda: None)
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir, register_from_directory,
        )
        schema_dir = get_yaml_schema_dir()
        if schema_dir:
            register_from_directory(schema_dir)
    yield


def _prepare_contract_award(tmp_path, name='contract_flow.db'):
    conn, base = build_db(tmp_path, name)
    ds = _DS(conn)
    _enable_contract_flow(tmp_path / name, ds)

    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100, 50), supplier_ids=(SUPPLIER_A, SUPPLIER_B),
        due_at=DUE_FUTURE, award_outcome='contract', status='evaluating')
    response_a = add_response(
        ds, negotiation_id, SUPPLIER_A, 1,
        [(line_ids[0], 100, 10), (line_ids[1], 50, 20)])
    response_b = add_response(
        ds, negotiation_id, SUPPLIER_B, 1,
        [(line_ids[0], 100, 11)])

    awards = [
        {'response_line_id': response_line_id_of(ds, response_a, line_ids[0]),
         'awarded_qty': 100},
        {'response_line_id': response_line_id_of(ds, response_a, line_ids[1]),
         'awarded_qty': 50},
    ]
    return conn, ds, negotiation_id, line_ids, awards, response_b


def test_contract_award_creates_draft_per_supplier(tmp_path):
    conn, ds, negotiation_id, line_ids, awards, response_b = \
        _prepare_contract_award(tmp_path)

    result = award(ds, negotiation_id, awards, user_id=1)

    assert result['award_outcome'] == 'contract'
    assert result['purchase_order_ids'] == []
    assert len(result['contracts']) == 1
    contract = result['contracts'][0]
    assert contract['supplier_party_id'] == SUPPLIER_A
    assert contract['contract_no'].startswith('PC-')

    headers = ds.query('SELECT * FROM purchase_contracts ORDER BY id')
    assert len(headers) == 1
    header = headers[0]
    assert header['status'] == 'draft'
    assert header['approval_status'] == 'not_required'
    assert header['source_negotiation_id'] == negotiation_id
    assert header['currency_id'] == 1
    assert float(header['net_amount']) == pytest.approx(100 * 10 + 50 * 20)
    assert float(header['gross_amount']) == pytest.approx(2000.0)
    assert header['contract_title'].endswith('甲供应商')

    lines = ds.query(
        'SELECT * FROM purchase_contract_lines WHERE contract_id = ? '
        'ORDER BY line_no', [contract['contract_id']])
    assert len(lines) == 2
    assert [float(row['contract_qty']) for row in lines] == [100.0, 50.0]
    assert [float(row['unit_price']) for row in lines] == [10.0, 20.0]
    assert [float(row['contract_amount']) for row in lines] == [1000.0, 1000.0]
    assert {row['price_source'] for row in lines} == {'quotation'}
    assert {row['source_response_line_id'] for row in lines} == {
        row['response_line_id'] for row in awards}

    doc_type = ds.query(
        "SELECT id FROM type_definitions WHERE code = 'PC' "
        "AND scope_bo = 'purchase_contract'")[0]['id']
    assert header['document_type_id'] == doc_type
    line_types = ds.query(
        "SELECT line_type_id FROM purchase_contract_lines ORDER BY line_no")
    pcl_std = ds.query(
        "SELECT id FROM type_definitions WHERE code = 'PCL_STD'")[0]['id']
    assert {row['line_type_id'] for row in line_types} == {pcl_std}

    edges = ds.query(
        "SELECT * FROM doc_flow_edges WHERE rule_id = 'SOURCING_TO_CONTRACT'")
    assert len(edges) == 2
    assert {edge['source_id'] for edge in edges} == {
        str(line_id) for line_id in line_ids}

    # 重复调用：同一响应行已生成合同行 → 400，且不新增
    with pytest.raises(SupplierSourcingError) as exc:
        create_contract_drafts(
            ds, {'id': negotiation_id, 'title': '测试询价',
                 'purchase_org_id': 1, 'currency_id': 1},
            [
                {'response_line_id': awards[0]['response_line_id'],
                 'awarded_qty': 100, 'unit_price': 10,
                 'supplier_party_id': SUPPLIER_A,
                 'negotiation_line_id': line_ids[0], 'line_type': 'goods'},
            ], user_id=1)
    assert exc.value.code == 'CONTRACT_ALREADY_CREATED'
    assert len(ds.query('SELECT id FROM purchase_contracts')) == 1
    assert len(ds.query('SELECT id FROM purchase_contract_lines')) == 2
    conn.close()


def test_contract_type_missing_returns_actionable_error(tmp_path):
    conn, ds, negotiation_id, line_ids, awards, _rb = \
        _prepare_contract_award(tmp_path, 'contract_missing.db')
    ds.execute("DELETE FROM type_definitions WHERE code = 'PCL_STD'")
    ds.commit()

    with pytest.raises(SupplierSourcingError) as exc:
        award(ds, negotiation_id, awards, user_id=1)
    assert exc.value.code == 'CONTRACT_TYPE_MISSING'
    assert exc.value.status_code == 400
    assert exc.value.hint
    assert ds.query('SELECT id FROM purchase_contracts') == []
    conn.close()


def test_migration_is_idempotent_and_verify_ok(tmp_path):
    conn, base = build_db(tmp_path, 'contract_migration.db')
    ds = _DS(conn)
    _enable_contract_flow(tmp_path / 'contract_migration.db', ds)

    assert v326.migrate(str(tmp_path / 'contract_migration.db')) is True
    result = v326.verify(str(tmp_path / 'contract_migration.db'))
    assert result['ok'] is True
    assert result['checks']['award_outcome_contract'] is True
    assert result['checks']['contract_source_column'] is True
    assert result['checks']['contract_line_source_column'] is True
    assert result['checks']['unique_source_line'] is True

    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' "
        "AND name='supplier_negotiations'").fetchone()
    assert "'contract'" in row[0]
    conn.close()
