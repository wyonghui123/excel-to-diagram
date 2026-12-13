# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 复用 test_supplier_sourcing_all 的临时库夹具，在临时库补请购 /
#   单据流 / 汇率 / UOM 换算表；不触碰生产库。
"""供应商寻源端到端与负例（spec §17.6 / §19.2）

覆盖：
  E1 请购 → 转寻源（服务 + REST 薄适配）→ `REQ_TO_SOURCING` 边；
  E2 发布 + 双供应商报价（多币种 / 多 UOM）→ 比价折算；
  E3 拆分授标 → 价格事实 + PO 草稿 + `SOURCING_TO_PO` 边；
  E4 合同口径 → draft 合同 + `activation_required`；
  E5 追溯 → `doc-flow/trace` 可从寻源行追到 PO 行；
  E6 负例 → 过期报价 / 超量 / UOM 无换算 / 密封 / 逾时 / Reopen 有收货。
"""

import sqlite3

import pytest
from flask import Flask

import meta.api.decorators as api_decorators
import meta.services.auth_middleware as auth_mw
from meta.api.supplier_sourcing_api import (
    init_supplier_sourcing_services,
    requisition_sourcing_bp,
    supplier_sourcing_bp,
)
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.migrations import v231__doc_flow_transfer_doc_rules as v231
from meta.migrations import v327__supplier_sourcing_flow as v327
from meta.services.doc_flow_service import DocFlowService
from meta.services.supplier_award_service import (
    SupplierSourcingError,
    award,
    reopen_award,
)
from meta.services.supplier_compare_service import build_comparison
from meta.services.supplier_negotiation_service import (
    close,
    create_from_requisition,
    publish,
    start_evaluation,
)
from meta.services.supplier_response_service import submit_response
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.service.supplier.test_supplier_sourcing_all import (
    DUE_FUTURE,
    DUE_PAST,
    STAMP,
    SUPPLIER_A,
    SUPPLIER_B,
    add_response,
    build_db,
    create_negotiation,
    response_line_id_of,
)

pytestmark = [pytest.mark.integration, pytest.mark.api]

AUTH_HEADERS = {'Authorization': 'Bearer supplier-e2e-test'}
TO_SOURCING_URL = '/api/v2/requisitions/{0}/to-sourcing'


class _DS(MemDS):
    """MemDS + insert（单据流派生引擎写边走 ds.insert）。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


class _StubTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester', 'token_version': 0}


class _StubBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _platform_is_app(monkeypatch):
    """attach_edge 的平台库回退到应用库；单文件运行时补 schema 注册。"""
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


def _enable_flow(db_path, ds):
    """临时库补 doc_flow 表 / 视图 + 跑 v327 迁移。"""
    ensure_doc_flow_rule_table(ds)
    ds.execute(v231.EDGE_TABLE_DDL)
    for _name, ddl in v231.EDGE_INDEXES:
        ds.execute(ddl)
    ds.execute(v231.CONSUMED_VIEW_DDL)
    ds.commit()
    assert v327.migrate(str(db_path)) is True


def _insert_requisition(ds, status='approved', line_count=3):
    """临时库建 requisitions / requisition_lines 并插入已批准单。"""
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisitions ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_no TEXT,'
        ' status TEXT DEFAULT \'draft\', requester_org_id INTEGER,'
        ' deliver_to_org_id INTEGER, need_date TEXT, created_at TEXT,'
        ' updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisition_lines ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_id INTEGER,'
        ' line_no TEXT, line_type TEXT, item_id INTEGER, description TEXT,'
        ' qty REAL, uom_id INTEGER, need_date TEXT,'
        ' status TEXT DEFAULT \'open\', created_at TEXT, updated_at TEXT,'
        ' tenant_id INTEGER NOT NULL DEFAULT 1)')
    cursor = ds.execute(
        'INSERT INTO requisitions (requisition_no, status, requester_org_id, '
        ' deliver_to_org_id, need_date, created_at, updated_at) '
        "VALUES ('REQ-E2E', ?, 1, 1, ?, ?, ?)",
        [status, DUE_FUTURE, STAMP, STAMP])
    requisition_id = cursor.lastrowid
    line_ids = []
    for index in range(line_count):
        line_no = str((index + 1) * 10)
        line_cursor = ds.execute(
            'INSERT INTO requisition_lines (requisition_id, line_no, line_type, '
            ' item_id, description, qty, uom_id, status, created_at, updated_at) '
            "VALUES (?, ?, 'goods', ?, ?, ?, 3, 'open', ?, ?)",
            [requisition_id, line_no, 9100 + index, '需求 ' + line_no,
             10 + index, STAMP, STAMP])
        line_ids.append(line_cursor.lastrowid)
    ds.commit()
    return requisition_id, line_ids


def _seed_compare_master(ds):
    """补 USD 币种 / 汇率 / 物料 / BOX→PCS 换算，供多币种多 UOM 比价。"""
    ds.execute("INSERT INTO currencies (id, code, name) VALUES (2, 'USD', '美元')")
    ds.execute("INSERT INTO uoms (id, code, name) VALUES (4, 'BOX', '箱')")
    ds.execute(
        'CREATE TABLE currency_rates ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' currency_id INTEGER, to_currency_id INTEGER, rate_type TEXT,'
        ' rate REAL, valid_from TEXT, valid_to TEXT)')
    ds.execute(
        'INSERT INTO currency_rates (currency_id, to_currency_id, rate_type, '
        " rate, valid_from) VALUES (2, 1, 'spot', 7.0, '2020-01-01')")
    ds.execute('CREATE TABLE items (id INTEGER PRIMARY KEY, base_uom INTEGER)')
    ds.execute('INSERT INTO items (id, base_uom) VALUES (901, 3)')
    ds.execute(
        'CREATE TABLE item_uom_conversions ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' item_id INTEGER, uom_id INTEGER, factor REAL)')
    ds.execute(
        'INSERT INTO item_uom_conversions (item_id, uom_id, factor) '
        'VALUES (901, 4, 10)')
    ds.commit()


def _prepare_evaluating(ds):
    """建谈判 + 两家报价 + 流转到 evaluating；返回 (id, line_ids, resp_a, resp_b)。"""
    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100, 50), supplier_ids=(SUPPLIER_A, SUPPLIER_B),
        due_at=DUE_FUTURE, visibility_mode='open')
    publish(ds, negotiation_id, user_id=1)
    response_a = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_A, 'currency_id': 2,
         'lines': [{'negotiation_line_id': line_ids[0], 'qty': 100,
                    'unit_price': 10, 'uom_id': 4}]},
        user_id=1)['response_id']
    response_b = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_B,
         'lines': [{'negotiation_line_id': line_ids[0], 'qty': 40,
                    'unit_price': 11}]},
        user_id=1)['response_id']
    close(ds, negotiation_id, user_id=1)
    start_evaluation(ds, negotiation_id, user_id=1)
    return negotiation_id, line_ids, response_a, response_b


# ---------------------------------------------------------------------------
# E1 请购转寻源（服务 + REST）
# ---------------------------------------------------------------------------
def test_requisition_to_sourcing_writes_edges_and_rest_contract(tmp_path, monkeypatch):
    conn, base = build_db(tmp_path, 'e2e_req.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_req.db', ds)
    requisition_id, requisition_line_ids = _insert_requisition(ds)

    # 服务层：3 行 → 1 张 draft 询价 + 3 条溯源边
    result = create_from_requisition(ds, {
        'requisition_id': requisition_id,
        'line_ids': requisition_line_ids,
        'buyer_user_id': 1,
        'due_at': DUE_FUTURE,
        'supplier_ids': [SUPPLIER_A],
    }, user_id='tester', now=STAMP)
    assert result['status'] == 'draft'
    assert len(result['line_ids']) == 3
    edges = ds.query(
        "SELECT * FROM doc_flow_edges WHERE rule_id = 'REQ_TO_SOURCING'")
    assert len(edges) == 3
    assert {edge['pool'] for edge in edges} == {'sourcing'}

    # 重复转换同一行 → 422 VALIDATION_FAILED
    with pytest.raises(SupplierSourcingError) as exc:
        create_from_requisition(ds, {
            'requisition_id': requisition_id,
            'line_ids': requisition_line_ids,
            'buyer_user_id': 1,
            'due_at': DUE_FUTURE,
            'supplier_ids': [SUPPLIER_A],
        }, user_id='tester', now=STAMP)
    assert exc.value.status_code == 422
    assert exc.value.code == 'VALIDATION_FAILED'

    # REST 薄适配：新建第二张请购，走 Flask test client
    requisition2, line_ids2 = _insert_requisition(ds, line_count=1)
    monkeypatch.setattr(auth_mw, 'TokenService', _StubTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _StubBlacklist)
    monkeypatch.setattr(api_decorators, 'evaluate_code',
                        lambda user_info, permission_code: True)

    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(supplier_sourcing_bp)
    app.register_blueprint(requisition_sourcing_bp)
    init_supplier_sourcing_services(ds)

    with app.test_client() as client:
        response = client.post(
            TO_SOURCING_URL.format(requisition2), headers=AUTH_HEADERS,
            json={'line_ids': line_ids2, 'buyer_user_id': 1,
                  'due_at': DUE_FUTURE, 'supplier_ids': [SUPPLIER_B]})
        assert response.status_code == 200
        payload = response.get_json()['data']
        assert len(payload['negotiation_ids']) == 1
        assert payload['requisition_id'] == requisition2
        assert payload['status'] == 'draft'

        # line_ids 为空 → 400 INVALID_PARAM
        bad = client.post(
            TO_SOURCING_URL.format(requisition2), headers=AUTH_HEADERS,
            json={'line_ids': [], 'buyer_user_id': 1, 'due_at': DUE_FUTURE})
        assert bad.status_code == 400
        assert bad.get_json()['code'] == 'INVALID_PARAM'

        # 已批准请购的 draft 状态请求 → 422 VALIDATION_FAILED
        draft_requisition, draft_lines = _insert_requisition(
            ds, status='draft', line_count=1)
        draft_resp = client.post(
            TO_SOURCING_URL.format(draft_requisition), headers=AUTH_HEADERS,
            json={'line_ids': draft_lines, 'buyer_user_id': 1,
                  'due_at': DUE_FUTURE})
        assert draft_resp.status_code == 422
        assert draft_resp.get_json()['code'] == 'VALIDATION_FAILED'

    conn.close()


def test_to_sourcing_requires_permission(tmp_path, monkeypatch):
    conn, base = build_db(tmp_path, 'e2e_perm.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_perm.db', ds)
    requisition_id, line_ids = _insert_requisition(ds, line_count=1)

    monkeypatch.setattr(auth_mw, 'TokenService', _StubTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _StubBlacklist)
    monkeypatch.setattr(api_decorators, 'evaluate_code',
                        lambda user_info, permission_code: False)

    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(requisition_sourcing_bp)
    init_supplier_sourcing_services(ds)
    with app.test_client() as client:
        response = client.post(
            TO_SOURCING_URL.format(requisition_id), headers=AUTH_HEADERS,
            json={'line_ids': line_ids, 'buyer_user_id': 1,
                  'due_at': DUE_FUTURE})
        assert response.status_code == 403
    conn.close()


# ---------------------------------------------------------------------------
# E2 + E3 + E5 发布 / 报价 / 比价 / 拆分授标 / 追溯
# ---------------------------------------------------------------------------
def test_publish_quote_compare_split_award_and_trace(tmp_path):
    conn, base = build_db(tmp_path, 'e2e_flow.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_flow.db', ds)
    _seed_compare_master(ds)

    negotiation_id, line_ids, response_a, response_b = _prepare_evaluating(ds)

    # E2：比价按谈判币折算 + UOM 统一
    comparison = build_comparison(ds, negotiation_id, user_id=1)
    line = comparison['lines'][0]
    offers = {offer['supplier_party_id']: offer for offer in line['offers']}
    assert line['uom'] == 'PCS'
    assert offers[SUPPLIER_A]['fx_rate'] == pytest.approx(7.0)
    assert offers[SUPPLIER_A]['uom_factor'] == pytest.approx(10.0)
    assert offers[SUPPLIER_A]['price_original'] == pytest.approx(10.0)
    assert offers[SUPPLIER_A]['price_base'] == pytest.approx(7.0)
    assert offers[SUPPLIER_B]['price_base'] == pytest.approx(11.0)
    assert offers[SUPPLIER_A]['is_best'] is True

    # E3：一行拆两家授标
    line_a = response_line_id_of(ds, response_a, line_ids[0])
    line_b = response_line_id_of(ds, response_b, line_ids[0])
    result = award(ds, negotiation_id, [
        {'response_line_id': line_a, 'awarded_qty': 60},
        {'response_line_id': line_b, 'awarded_qty': 40},
    ], user_id=1, reason='综合最优')

    assert result['awarded_line_count'] == 2
    assert len(result['purchase_order_ids']) == 2
    assert result['activation_required'] is False
    awarded = {
        row['id']: row['awarded_qty'] for row in ds.query(
            'SELECT id, awarded_qty FROM supplier_response_lines '
            'WHERE id IN (?, ?)', [line_a, line_b])}
    assert awarded == {line_a: 60.0, line_b: 40.0}

    tables = ds.query(
        'SELECT id, source_negotiation_id FROM rate_tables '
        'WHERE source_negotiation_id = ?', [negotiation_id])
    assert len(tables) == 2
    records = ds.query(
        'SELECT source_response_line_id FROM rate_records '
        'WHERE source_response_line_id IN (?, ?)', [line_a, line_b])
    assert {row['source_response_line_id'] for row in records} == {line_a, line_b}
    po_lines = ds.query(
        'SELECT id, source_quotation_line_id FROM purchase_order_lines')
    assert {row['source_quotation_line_id'] for row in po_lines} == {line_a, line_b}

    # E5：追溯 寻源行 → PO 行
    trace = DocFlowService(ds, ds).list_edges(
        source_bo='supplier_negotiation_line', source_id=line_ids[0])
    assert trace['total'] == 2
    assert {item['target_bo'] for item in trace['items']} == {'purchase_order_line'}
    conn.close()


# ---------------------------------------------------------------------------
# E4 合同口径
# ---------------------------------------------------------------------------
def test_contract_outcome_returns_draft_and_activation_flag(tmp_path):
    from meta.migrations import v286__purchase_contract as v286
    from meta.migrations import v326__supplier_sourcing_contract as v326

    conn, base = build_db(tmp_path, 'e2e_contract.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_contract.db', ds)
    ds.execute(v286.CONTRACT_DDL)
    ds.execute(v286.LINE_DDL)
    # v286 是历史 DDL，当前 generated_schema 已给两张合同表补租户列；
    # 服务按 tenant_id 隔离查询，夹具需与现网 schema 对齐。
    ds.execute('ALTER TABLE purchase_contracts ADD COLUMN tenant_id '
               'INTEGER NOT NULL DEFAULT 1')
    ds.execute('ALTER TABLE purchase_contract_lines ADD COLUMN tenant_id '
               'INTEGER NOT NULL DEFAULT 1')
    for _name, ddl in v286.INDEXES:
        ds.execute(ddl)
    sequence = ds.execute(
        'INSERT INTO number_sequences (code, name, pattern, date_field, '
        " start_value, on_exhaust, status) "
        "VALUES ('PC', '采购合同编号', 'PC-{DATE:yyyymm}-{SEQ:4}', "
        "'contract_date', 1, 'error', 'active')").lastrowid
    ds.execute(
        'INSERT INTO type_definitions (code, name, scope_bo, level, direction, '
        ' is_default, status, number_sequence_id) '
        "VALUES ('PC', '采购合同', 'purchase_contract', 'header', 1, 1, "
        "'active', ?)", [sequence])
    ds.execute(
        'INSERT INTO type_definitions (code, name, scope_bo, level, '
        ' line_category, delivery_relevant, status) '
        "VALUES ('PCL_STD', '标准物料行', 'purchase_contract', 'line', "
        "'material', 1, 'active')")
    ds.commit()
    assert v326.migrate(str(tmp_path / 'e2e_contract.db')) is True
    assert v327.migrate(str(tmp_path / 'e2e_contract.db')) is True

    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100,), supplier_ids=(SUPPLIER_A,),
        due_at=DUE_FUTURE, award_outcome='contract', status='evaluating')
    response_a = add_response(
        ds, negotiation_id, SUPPLIER_A, 1, [(line_ids[0], 100, 10)])

    result = award(ds, negotiation_id, [
        {'response_line_id': response_line_id_of(
            ds, response_a, line_ids[0]), 'awarded_qty': 100},
    ], user_id=1)

    assert result['award_outcome'] == 'contract'
    assert result['activation_required'] is True
    assert result['purchase_order_ids'] == []
    assert len(result['contracts']) == 1
    header = ds.query('SELECT * FROM purchase_contracts')[0]
    assert header['status'] == 'draft'
    assert header['source_negotiation_id'] == negotiation_id
    conn.close()


# ---------------------------------------------------------------------------
# E6 负例
# ---------------------------------------------------------------------------
def test_expired_response_blocks_award(tmp_path):
    conn, base = build_db(tmp_path, 'e2e_expired.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_expired.db', ds)
    negotiation_id, line_ids = create_negotiation(
        ds, supplier_ids=(SUPPLIER_A,), due_at=DUE_FUTURE, status='evaluating')
    response_a = add_response(
        ds, negotiation_id, SUPPLIER_A, 1, [(line_ids[0], 100, 10)])
    ds.execute("UPDATE supplier_responses SET valid_to = '2000-01-01' WHERE id = ?",
               [response_a])
    ds.commit()

    with pytest.raises(SupplierSourcingError) as exc:
        award(ds, negotiation_id, [
            {'response_line_id': response_line_id_of(
                ds, response_a, line_ids[0]), 'awarded_qty': 10},
        ], user_id=1)
    assert exc.value.code == 'RESPONSE_EXPIRED'
    assert exc.value.status_code == 422
    conn.close()


def test_over_award_blocked(tmp_path):
    conn, base = build_db(tmp_path, 'e2e_over.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_over.db', ds)
    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100,), supplier_ids=(SUPPLIER_A, SUPPLIER_B),
        due_at=DUE_FUTURE, status='evaluating', allow_over_award=0)
    response_a = add_response(
        ds, negotiation_id, SUPPLIER_A, 1, [(line_ids[0], 100, 10)])
    response_b = add_response(
        ds, negotiation_id, SUPPLIER_B, 1, [(line_ids[0], 100, 11)])

    with pytest.raises(SupplierSourcingError) as exc:
        award(ds, negotiation_id, [
            {'response_line_id': response_line_id_of(
                ds, response_a, line_ids[0]), 'awarded_qty': 60},
            {'response_line_id': response_line_id_of(
                ds, response_b, line_ids[0]), 'awarded_qty': 50},
        ], user_id=1)
    assert exc.value.code == 'AWARD_OVER_QTY'
    assert exc.value.status_code == 422
    conn.close()


def test_uom_conversion_missing_blocks_comparison(tmp_path):
    conn, base = build_db(tmp_path, 'e2e_uom.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_uom.db', ds)
    negotiation_id, line_ids = create_negotiation(
        ds, supplier_ids=(SUPPLIER_A,), due_at=DUE_FUTURE,
        visibility_mode='open', status='published')
    response_a = add_response(
        ds, negotiation_id, SUPPLIER_A, 1, [(line_ids[0], 100, 10)])
    ds.execute('UPDATE supplier_response_lines SET uom_id = 4 '
               'WHERE response_id = ?', [response_a])
    ds.commit()

    with pytest.raises(SupplierSourcingError) as exc:
        build_comparison(ds, negotiation_id, user_id=1)
    assert exc.value.code == 'UOM_CONVERSION_MISSING'
    assert exc.value.status_code == 422
    conn.close()


def test_sealed_before_due_and_late_response_blocked(tmp_path):
    conn, base = build_db(tmp_path, 'e2e_sealed.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_sealed.db', ds)

    sealed_id, _ = create_negotiation(
        ds, visibility_mode='sealed', due_at=DUE_FUTURE, status='published',
        supplier_ids=(SUPPLIER_A,))
    with pytest.raises(SupplierSourcingError) as exc:
        build_comparison(ds, sealed_id, user_id=1)
    assert exc.value.code == 'SEALED_BEFORE_DUE'
    assert exc.value.status_code == 403

    late_id, late_lines = create_negotiation(
        ds, due_at=DUE_PAST, status='published', allow_late_response=0,
        supplier_ids=(SUPPLIER_A,))
    with pytest.raises(SupplierSourcingError) as exc:
        submit_response(ds, late_id, {
            'supplier_party_id': SUPPLIER_A,
            'lines': [{'negotiation_line_id': late_lines[0], 'qty': 1,
                       'unit_price': 1}],
        }, user_id=1, now=DUE_FUTURE)
    assert exc.value.code == 'LATE_RESPONSE_NOT_ALLOWED'
    assert exc.value.status_code == 409
    conn.close()


def test_reopen_blocked_by_receipts(tmp_path):
    conn, base = build_db(tmp_path, 'e2e_reopen.db')
    ds = _DS(conn)
    _enable_flow(tmp_path / 'e2e_reopen.db', ds)
    negotiation_id, line_ids = create_negotiation(
        ds, supplier_ids=(SUPPLIER_A,), due_at=DUE_FUTURE, status='evaluating')
    response_a = add_response(
        ds, negotiation_id, SUPPLIER_A, 1, [(line_ids[0], 100, 10)])
    line_a = response_line_id_of(ds, response_a, line_ids[0])
    award(ds, negotiation_id,
          [{'response_line_id': line_a, 'awarded_qty': 10}], user_id=1)

    po_line = ds.query(
        'SELECT id FROM purchase_order_lines WHERE source_quotation_line_id = ?',
        [line_a])[0]
    ds.execute(
        'CREATE TABLE purchase_order_schedules ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' line_id INTEGER, received_qty REAL DEFAULT 0,'
        ' tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'INSERT INTO purchase_order_schedules (line_id, received_qty) '
        'VALUES (?, 1)', [po_line['id']])
    ds.commit()

    with pytest.raises(SupplierSourcingError) as exc:
        reopen_award(ds, negotiation_id, user_id=1)
    assert exc.value.code == 'REOPEN_RECEIPT_EXISTS'
    assert exc.value.status_code == 409
    conn.close()
