# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing 的临时库夹具；本文件仅用 UPDATE / INSERT
#   复位谈判状态、构造下游状态（授标 / 重开 / 合同），不触碰生产库。
"""供应商授标验收（spec §6.4 / §11 / §16.1 / §17.5）

合并自:
  · test_supplier_award.py（行级拆分授标 / 超量 / 价格事实 / PO / 审计 / 币种单位归一）
  · test_supplier_award_contract.py（v326 授标产出采购合同 + 单据流边）
  · test_supplier_award_reopen.py（reopen award / 无中标关闭 / 并发授标 409）

覆盖：
  · 行级拆分授标（同一谈判行拆给两个响应行）+ 响应头 awarded / partially_awarded；
  · `allow_over_award=0` 超量 → `AWARD_OVER_QTY`；重复授标同一响应行幂等不误报；
  · 价格事实：`rate_tables(type='quotation', source_negotiation_id,
    supplier_party_id)` + `rate_records(source_response_line_id)`，重复不重复写；
  · PO：`award_outcome='po'` 生成草稿 + 行 `source_quotation_line_id`，重复不重开 PO；
  · `award_outcome='price_only'` 不建 PO；
  · 审计：`supplier_response_line` 的 award 记录 extra_data 含
    awarded_qty / reason / negotiation_id；
  · 合同：两供应商授标 → draft 合同 + 行 + `SOURCING_TO_CONTRACT` 边，重复不新增；
  · 重开：复位授标并取消草稿 PO，下游活跃 PO / 已收货阻断，并发授标 409。
"""

import json
import sqlite3

import pytest

import meta.services.supplier_award_service as award_module
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.core.tenant_context import tenant_scope
from meta.migrations import v231__doc_flow_transfer_doc_rules as v231
from meta.migrations import v286__purchase_contract as v286
from meta.migrations import v326__supplier_sourcing_contract as v326
from meta.migrations import v327__supplier_sourcing_flow as v327
from meta.services.supplier_award_service import (
    award,
    create_contract_drafts,
    reopen_award,
)
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    cancel,
    close,
    line_awarded_qty,
    publish,
    start_evaluation,
)
from meta.services.supplier_response_service import submit_response
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.service.supplier.test_supplier_sourcing_all import (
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


def _prepare_evaluating(tmp_path, **overrides):
    """真实流转到 evaluating，并提交两家供应商报价。

    返回 (conn, ds, 谈判 id, 谈判行 id 列表, A 的响应 id, B 的响应 id)。
    """
    conn, ds = build_db(tmp_path)
    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100, 50), supplier_ids=(SUPPLIER_A, SUPPLIER_B),
        due_at=DUE_FUTURE, **overrides)
    publish(ds, negotiation_id, user_id=1)
    close(ds, negotiation_id, user_id=1)
    start_evaluation(ds, negotiation_id, user_id=1)

    response_a = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_A,
         'lines': [
             {'negotiation_line_id': line_ids[0], 'qty': 60, 'unit_price': 10},
             {'negotiation_line_id': line_ids[1], 'qty': 50, 'unit_price': 20},
         ]},
        user_id=1)['response_id']
    response_b = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_B,
         'lines': [
             {'negotiation_line_id': line_ids[0], 'qty': 40, 'unit_price': 11},
         ]},
        user_id=1)['response_id']
    return conn, ds, negotiation_id, line_ids, response_a, response_b


def _reset_to_evaluating(ds, negotiation_id):
    """模拟重复授标：把谈判状态复位到 evaluating（真实 UI 不允许重复提交）。"""
    ds.execute("UPDATE supplier_negotiations SET status = 'evaluating' WHERE id = ?",
               [negotiation_id])


def test_split_award_across_two_response_lines(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        line_b = response_line_id_of(ds, response_b, line_ids[0])

        result = award(ds, negotiation_id, [
            {'response_line_id': line_a, 'awarded_qty': 60},
            {'response_line_id': line_b, 'awarded_qty': 40},
        ], user_id=1, reason='综合最优')

        assert result['awarded_line_count'] == 2
        assert line_awarded_qty(ds, negotiation_id) == {line_ids[0]: 100.0}

        awarded = {row['id']: row['awarded_qty'] for row in ds.query(
            'SELECT id, awarded_qty FROM supplier_response_lines '
            'WHERE id IN (?, ?)', [line_a, line_b])}
        assert awarded[line_a] == 60.0
        assert awarded[line_b] == 40.0

        statuses = {row['supplier_party_id']: row['status'] for row in ds.query(
            'SELECT supplier_party_id, status FROM supplier_responses '
            'WHERE id IN (?, ?)', [response_a, response_b])}
        # A 报了两行只中一行 → partially_awarded；B 只报一行且全中 → awarded
        assert statuses[SUPPLIER_A] == 'partially_awarded'
        assert statuses[SUPPLIER_B] == 'awarded'

        negotiation = ds.query(
            'SELECT status FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]
        assert negotiation['status'] == 'awarded'
    finally:
        conn.close()


def test_over_award_blocked_when_not_allowed(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path, allow_over_award=0)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        line_b = response_line_id_of(ds, response_b, line_ids[0])

        with pytest.raises(SupplierSourcingError) as excinfo:
            award(ds, negotiation_id, [
                {'response_line_id': line_a, 'awarded_qty': 60},
                {'response_line_id': line_b, 'awarded_qty': 50},
            ], user_id=1)

        assert excinfo.value.code == 'AWARD_OVER_QTY'
        # 失败不落任何授标痕迹
        assert line_awarded_qty(ds, negotiation_id) == {}
    finally:
        conn.close()


def test_repeat_award_is_idempotent_for_price_facts_and_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        line_b = response_line_id_of(ds, response_b, line_ids[0])
        awards = [
            {'response_line_id': line_a, 'awarded_qty': 60},
            {'response_line_id': line_b, 'awarded_qty': 40},
        ]

        first = award(ds, negotiation_id, awards, user_id=1, reason='首轮')
        assert first['award_outcome'] == 'po'
        assert len(first['purchase_order_ids']) == 2

        tables = ds.query(
            'SELECT id, type, supplier_party_id, source_negotiation_id '
            'FROM rate_tables WHERE source_negotiation_id = ? ORDER BY id',
            [negotiation_id])
        assert len(tables) == 2
        assert {row['type'] for row in tables} == {'quotation'}
        assert {row['supplier_party_id'] for row in tables} == {SUPPLIER_A, SUPPLIER_B}

        records = ds.query(
            'SELECT rate, source_response_line_id FROM rate_records '
            'WHERE rate_table_id IN ({0}) ORDER BY id'.format(
                ', '.join(str(row['id']) for row in tables)))
        assert len(records) == 2
        assert {row['source_response_line_id'] for row in records} == {line_a, line_b}
        assert {row['rate'] for row in records} == {10.0, 11.0}

        po_lines = ds.query(
            'SELECT source_quotation_line_id, price_source, qty '
            'FROM purchase_order_lines ORDER BY id')
        assert len(po_lines) == 2
        assert {row['source_quotation_line_id'] for row in po_lines} == {line_a, line_b}
        assert {row['price_source'] for row in po_lines} == {'quotation'}

        # 重复授标同一响应行：不误报超量、不重复写价格事实、不重复开 PO
        _reset_to_evaluating(ds, negotiation_id)
        award(ds, negotiation_id, awards, user_id=1, reason='首轮')

        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_tables WHERE source_negotiation_id = ?',
            [negotiation_id])[0]['cnt'] == 2
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 2
        assert ds.query('SELECT COUNT(1) AS cnt FROM purchase_orders')[0]['cnt'] == 2
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM purchase_order_lines')[0]['cnt'] == 2
    finally:
        conn.close()


def test_price_only_award_skips_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path, award_outcome='price_only')
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        result = award(ds, negotiation_id,
                       [{'response_line_id': line_a, 'awarded_qty': 100}],
                       user_id=1)

        assert result['award_outcome'] == 'price_only'
        assert result['purchase_order_ids'] == []
        assert ds.query('SELECT COUNT(1) AS cnt FROM purchase_orders')[0]['cnt'] == 0
        # 价格事实仍然落库
        assert ds.query(
            "SELECT COUNT(1) AS cnt FROM rate_tables WHERE type = 'quotation'"
        )[0]['cnt'] == 1
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 1
    finally:
        conn.close()


def test_award_writes_audit_with_qty_reason_and_negotiation(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}],
              user_id=1, reason='质量优先')

        audits = ds.query(
            "SELECT extra_data FROM audit_logs WHERE object_type = "
            "'supplier_response_line' AND action = 'award' AND object_id = ?",
            [line_a])
        assert len(audits) == 1
        extra = json.loads(audits[0]['extra_data'])
        assert extra['awarded_qty'] == 60.0
        assert extra['reason'] == '质量优先'
        assert extra['negotiation_id'] == negotiation_id
    finally:
        conn.close()


def test_expired_response_cannot_be_awarded(tmp_path):
    """报价有效期已过 → RESPONSE_EXPIRED（参数 allow_expired_award 默认关闭）。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        ds.execute("UPDATE supplier_responses SET valid_to = '2020-01-01' "
                   ' WHERE id = ?', [response_a])

        with pytest.raises(SupplierSourcingError) as excinfo:
            award(ds, negotiation_id,
                  [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        assert excinfo.value.code == 'RESPONSE_EXPIRED'
        assert line_awarded_qty(ds, negotiation_id) == {}
    finally:
        conn.close()


def test_award_writes_tax_amounts_and_price_validity(tmp_path):
    """授标生成 PO 时按税码重算 net/tax/gross，价格事实带有效期。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        ds.execute(
            'CREATE TABLE tax_rates ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' tax_code_id INTEGER, rate_percent REAL,'
            ' effective_from TEXT, effective_to TEXT,'
            ' tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute("INSERT INTO tax_rates (tax_code_id, rate_percent, "
                   " effective_from) VALUES (1, 13, '2020-01-01')")
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        ds.execute(
            "UPDATE supplier_response_lines SET tax_code_id = 1, "
            " valid_from = '2026-01-01', valid_to = '2026-12-31' WHERE id = ?",
            [line_a])

        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        po_line = ds.query(
            'SELECT unit_price, net_amount, tax_rate_percent, tax_amount, '
            '       gross_amount FROM purchase_order_lines')[0]
        assert po_line['unit_price'] == 10.0
        assert po_line['net_amount'] == 600.0
        assert po_line['tax_rate_percent'] == 13.0
        assert po_line['tax_amount'] == 78.0
        assert po_line['gross_amount'] == 678.0

        record = ds.query(
            'SELECT rate, currency, valid_from, valid_to FROM rate_records')[0]
        assert record['rate'] == 10.0
        assert record['currency'] == 'CNY'
        assert record['valid_from'] == '2026-01-01'
        assert record['valid_to'] == '2026-12-31'
    finally:
        conn.close()


def test_award_normalizes_currency_and_uom(tmp_path):
    """响应币 → 谈判币、响应单位 → 谈判单位后，价格事实与 PO 同币同单位。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        ds.execute("INSERT INTO uoms (id, code, name) VALUES (4, 'KG', '千克')")
        ds.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER)')
        ds.execute(
            'CREATE TABLE item_uom_conversions ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' item_id INTEGER, uom_id INTEGER, factor REAL)')
        ds.execute('INSERT INTO items (id, base_uom) VALUES (901, 4)')
        # 1 PCS = 1000 KG
        ds.execute('INSERT INTO item_uom_conversions (item_id, uom_id, factor) '
                   'VALUES (901, 3, 1000)')
        ds.execute("INSERT INTO currencies (id, code, name) "
                   "VALUES (2, 'USD', '美元')")
        ds.execute(
            'CREATE TABLE currency_rates ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
            ' currency_id INTEGER, to_currency_id INTEGER, rate_type TEXT,'
            ' rate REAL, valid_from TEXT, valid_to TEXT)')
        ds.execute("INSERT INTO currency_rates (currency_id, to_currency_id, "
                   " rate_type, rate, valid_from) "
                   "VALUES (2, 1, 'spot', 7, '2020-01-01')")

        line_id = line_ids[0]
        ds.execute('UPDATE supplier_negotiation_lines SET uom_id = 4 '
                   ' WHERE id = ?', [line_id])
        line_a = response_line_id_of(ds, response_a, line_id)
        ds.execute('UPDATE supplier_response_lines SET uom_id = 3, '
                   ' unit_price = 5000 WHERE id = ?', [line_a])
        ds.execute('UPDATE supplier_responses SET currency_id = 2 WHERE id = ?',
                   [response_a])

        # 5000 USD/PCS ÷ 1000 (PCS→KG) × 7 (USD→CNY) = 35 CNY/KG
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 4}], user_id=1)

        po = ds.query('SELECT currency_id FROM purchase_orders')[0]
        assert po['currency_id'] == 1
        po_line = ds.query(
            'SELECT qty, uom_id, unit_price, net_amount '
            '  FROM purchase_order_lines')[0]
        assert po_line['qty'] == 4.0
        assert po_line['uom_id'] == 4
        assert po_line['unit_price'] == 35.0
        assert po_line['net_amount'] == 140.0

        record = ds.query('SELECT rate, currency FROM rate_records')[0]
        assert record['rate'] == 35.0
        assert record['currency'] == 'CNY'
    finally:
        conn.close()


def test_award_skips_price_fact_without_item_id(tmp_path):
    """无物料行不写价格事实，只留 price_fact_skipped 审计告警。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        ds.execute('UPDATE supplier_negotiation_lines SET item_id = NULL '
                   ' WHERE id = ?', [line_ids[0]])
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_tables')[0]['cnt'] == 0
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 0
        audit = ds.query(
            "SELECT extra_data FROM audit_logs WHERE object_type = "
            "'supplier_response_line' AND action = 'price_fact_skipped' "
            ' AND object_id = ?', [line_a])[0]
        assert json.loads(audit['extra_data'])['reason'] == 'missing_item_id'
    finally:
        conn.close()


def test_cross_tenant_cannot_load_or_award(tmp_path):
    """租户 2 按 id 访问租户 1 的谈判 / 响应行 → 404，且不改动任何数据。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])

        with tenant_scope(2):
            with pytest.raises(SupplierSourcingError) as excinfo:
                award(ds, negotiation_id,
                      [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
            assert excinfo.value.code == 'NEGOTIATION_NOT_FOUND'
            with pytest.raises(SupplierSourcingError) as close_exc:
                close(ds, negotiation_id, user_id=1)
            assert close_exc.value.code == 'NEGOTIATION_NOT_FOUND'

        assert line_awarded_qty(ds, negotiation_id) == {}
        status = ds.query(
            'SELECT status FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]['status']
        assert status == 'evaluating'
    finally:
        conn.close()


# ------------------------------------------------ 来源: test_supplier_award_contract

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


# ------------------------------------------------ 来源: test_supplier_award_reopen

# 说明: 本段的 _prepare_evaluating 与文件头部同名 helper 完全一致，复用上方定义，
#   不再重复声明（避免 autouse/fixture 之外的重复定义覆盖）。


def _audit_extra(ds, negotiation_id, action):
    row = ds.query(
        'SELECT extra_data FROM audit_logs '
        ' WHERE object_type = ? AND object_id = ? AND action = ? '
        ' ORDER BY id DESC LIMIT 1',
        ['supplier_negotiation', negotiation_id, action])
    assert row, '缺少审计记录 {0}'.format(action)
    return json.loads(row[0]['extra_data'])


def test_reopen_resets_award_and_cancels_draft_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)

        result = reopen_award(
            ds, negotiation_id, user_id=1, reason='重新评审')

        assert result['status'] == 'evaluating'
        assert result['reset_line_count'] == 3
        assert len(result['cancelled_po_ids']) == 1

        negotiation = ds.query(
            'SELECT status, awarded_at FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]
        assert negotiation['status'] == 'evaluating'
        assert negotiation['awarded_at'] is None

        response_line = ds.query(
            'SELECT award_status, awarded_qty, award_reason, awarded_at '
            '  FROM supplier_response_lines WHERE id = ?', [line_a])[0]
        assert response_line['award_status'] == 'none'
        assert response_line['awarded_qty'] == 0
        assert response_line['award_reason'] is None
        assert response_line['awarded_at'] is None

        statuses = {row['status'] for row in ds.query(
            'SELECT status FROM supplier_responses WHERE negotiation_id = ?',
            [negotiation_id])}
        assert statuses == {'submitted'}

        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_tables '
            ' WHERE source_negotiation_id = ?', [negotiation_id])[0]['cnt'] == 0
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM rate_records')[0]['cnt'] == 0

        po = ds.query('SELECT status FROM purchase_orders')[0]
        assert po['status'] == 'cancelled'

        extra = _audit_extra(ds, negotiation_id, 'reopen_award')
        assert extra['reason'] == '重新评审'

        # 重授标可重新建单（cancelled PO 不阻断）
        again = award(ds, negotiation_id,
                      [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        assert len(again['purchase_order_ids']) == 1
        po_statuses = sorted(row['status'] for row in ds.query(
            'SELECT status FROM purchase_orders'))
        assert po_statuses == ['cancelled', 'draft']
    finally:
        conn.close()


def test_reopen_cancels_draft_po_through_apply_state(tmp_path, monkeypatch):
    """[B18] 重开授标撤销草稿 PO 必须走状态机统一执行点 apply_state。"""
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        po_id = ds.query('SELECT id FROM purchase_orders')[0]['id']

        calls = []
        original = award_module.apply_state

        def _spy(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)

        monkeypatch.setattr(award_module, 'apply_state', _spy)
        reopen_award(ds, negotiation_id, user_id=1, reason='走统一执行点')

        assert any(
            call[1:5] == ('purchase_order', 'purchase_orders', 'cancel', po_id)
            for call in calls), calls
        assert ds.query(
            'SELECT status FROM purchase_orders WHERE id = ?',
            [po_id])[0]['status'] == 'cancelled'
    finally:
        conn.close()


def test_reopen_blocked_by_active_po(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        ds.execute("UPDATE purchase_orders SET status = 'approved'")

        with pytest.raises(SupplierSourcingError) as exc:
            reopen_award(ds, negotiation_id, user_id=1)
        assert exc.value.code == 'REOPEN_DOWNSTREAM_PO_ACTIVE'
        assert exc.value.status_code == 409

        # 失败路径无副作用
        assert ds.query(
            'SELECT award_status FROM supplier_response_lines WHERE id = ?',
            [line_a])[0]['award_status'] == 'awarded'
        assert ds.query(
            'SELECT status FROM supplier_negotiations WHERE id = ?',
            [negotiation_id])[0]['status'] == 'awarded'
    finally:
        conn.close()


def test_reopen_blocked_by_receipts(tmp_path):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        award(ds, negotiation_id,
              [{'response_line_id': line_a, 'awarded_qty': 60}], user_id=1)
        po_line = ds.query(
            'SELECT id FROM purchase_order_lines '
            ' WHERE source_quotation_line_id = ?', [line_a])[0]
        ds.execute(
            'CREATE TABLE purchase_order_schedules ('
            ' id INTEGER PRIMARY KEY AUTOINCREMENT, '
            ' line_id INTEGER, received_qty REAL DEFAULT 0,'
            ' tenant_id INTEGER NOT NULL DEFAULT 1)')
        ds.execute(
            'INSERT INTO purchase_order_schedules (line_id, received_qty) '
            'VALUES (?, ?)', [po_line['id'], 1])

        with pytest.raises(SupplierSourcingError) as exc:
            reopen_award(ds, negotiation_id, user_id=1)
        assert exc.value.code == 'REOPEN_RECEIPT_EXISTS'
    finally:
        conn.close()


def test_concurrent_award_returns_409(tmp_path, monkeypatch):
    conn, ds, negotiation_id, line_ids, response_a, _response_b = \
        _prepare_evaluating(tmp_path)
    try:
        line_a = response_line_id_of(ds, response_a, line_ids[0])
        original_load = award_module._load

        def _stale_load(ds_, negotiation_id_):
            data = dict(original_load(ds_, negotiation_id_))
            data['status'] = 'evaluating'
            return data

        monkeypatch.setattr(award_module, '_load', _stale_load)
        ds.execute(
            "UPDATE supplier_negotiations SET status = 'cancelled' WHERE id = ?",
            [negotiation_id])

        with pytest.raises(SupplierSourcingError) as exc:
            award(ds, negotiation_id,
                  [{'response_line_id': line_a, 'awarded_qty': 10}], user_id=1)
        assert exc.value.code == 'CONCURRENT_AWARD'
        assert exc.value.status_code == 409

        assert ds.query(
            'SELECT award_status FROM supplier_response_lines WHERE id = ?',
            [line_a])[0]['award_status'] == 'none'
        assert ds.query(
            'SELECT COUNT(1) AS cnt FROM purchase_orders')[0]['cnt'] == 0
    finally:
        conn.close()


def test_close_without_award_cancels_lines_and_audits(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _line_ids = create_negotiation(
            ds, line_qtys=(100,), supplier_ids=(SUPPLIER_A,),
            due_at=DUE_FUTURE)
        publish(ds, negotiation_id, user_id=1)
        close(ds, negotiation_id, user_id=1,
              conclusion='无供应商满足要求', reason='价格超预算')

        lines = ds.query(
            'SELECT status FROM supplier_negotiation_lines '
            ' WHERE negotiation_id = ?', [negotiation_id])
        assert [row['status'] for row in lines] == ['cancelled']

        extra = _audit_extra(ds, negotiation_id, 'close')
        assert extra['conclusion'] == '无供应商满足要求'
        assert extra['reason'] == '价格超预算'
        assert extra['cancelled_line_count'] == 1
    finally:
        conn.close()


def test_cancel_writes_conclusion_audit(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _line_ids = create_negotiation(
            ds, line_qtys=(100,), supplier_ids=(SUPPLIER_A,),
            due_at=DUE_FUTURE)
        cancel(ds, negotiation_id, user_id=1,
               conclusion='需求取消', reason='项目暂停')

        extra = _audit_extra(ds, negotiation_id, 'cancel')
        assert extra['conclusion'] == '需求取消'
        assert extra['reason'] == '项目暂停'
    finally:
        conn.close()
