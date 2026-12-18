# ALLOW_RAW_SQL: 用例在内存库自建 R5 两表 + 可退投影视图与最小门店 / 商品 / 交易 / 支付夹具
# -*- coding: utf-8 -*-
"""零售 R5：POS 退货服务（§12.7.13 A–J / D-R80–D-R90）。

覆盖 V1–V12、幂等键、需审批 7 条、可退量投影、三账相等、处置 5 档映射、
退款 1:N 支付行、冲正与调整任务。
"""

from datetime import datetime, timedelta

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.migrations import v576__retail_return_inventory_align as v576  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services import retail_return_posting as posting  # noqa: E402
from meta.services.retail_return_service import (  # noqa: E402
    RetailReturnService, compute_lines, query_returnable_lines,
    resolve_refund_matrix,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
OTHER_STORE_ID = 11
REGISTER_ID = 3
SHIFT_ID = 8801
ITEM_A = 10021
ITEM_B = 10022
UOM_ID = 3
EMPLOYEE_ID = 771
TXN_ID = 500
LINE_A = 7001
LINE_B = 7002
PAY_CASH_ID = 9001

FIXTURE_DDL = (
    'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
    'org_id INTEGER, warehouse_role TEXT, status TEXT, tenant_id INTEGER)',
    'CREATE TABLE store_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'location_id INTEGER, status TEXT DEFAULT \'active\', '
    'day_cutoff_time TEXT DEFAULT \'00:00\', return_window_days INTEGER DEFAULT 0, '
    'price_adjust_window_days INTEGER DEFAULT 0, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE store_cash_registers (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, device_id TEXT, status TEXT DEFAULT \'active\', '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE store_shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, register_id INTEGER, status TEXT DEFAULT \'open\', '
    'business_date TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, '
    'name TEXT, base_uom INTEGER, is_weighted INTEGER DEFAULT 0, '
    'is_returnable INTEGER DEFAULT 1, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE retail_transactions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, register_id INTEGER, shift_id INTEGER, '
    'business_date TEXT, receipt_no TEXT, channel TEXT DEFAULT \'pos\', '
    'external_order_ref TEXT, status TEXT DEFAULT \'posted\', '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE retail_transaction_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'transaction_id INTEGER, line_no INTEGER, item_id INTEGER, uom_id INTEGER, '
    'quantity REAL, unit_price REAL, line_net REAL, tax_code_id INTEGER, '
    'tax_amount REAL DEFAULT 0, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, domain TEXT, value_type TEXT, default_value TEXT, '
    'description TEXT, status TEXT, tenant_id INTEGER, created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'control_parameter_id INTEGER, org_id INTEGER, specificity_rank INTEGER '
    'DEFAULT 100, value TEXT, status TEXT, tenant_id INTEGER, created_at TEXT)',
    # 真实写锚点：deliveries / delivery_lines（receipts / receipt_lines 为只读视图）
    'CREATE TABLE deliveries (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'delivery_no TEXT, doc_type TEXT DEFAULT \'purchase_delivery\', '
    'direction TEXT DEFAULT \'inbound\', document_category TEXT DEFAULT \'standard\', '
    'source_doc_type TEXT, source_doc_id INTEGER, source_doc_no TEXT, '
    'org_id INTEGER, to_location_id INTEGER, planned_date TEXT, received_by TEXT, '
    'status TEXT DEFAULT \'draft\', remark TEXT, reversal_of_id INTEGER, '
    'reversed_at TEXT, cancelled_at TEXT, created_by TEXT, created_at TEXT, '
    'updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE delivery_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'delivery_id INTEGER, line_no INTEGER, source_line_id INTEGER, '
    'item_id INTEGER, uom_id INTEGER, planned_qty REAL DEFAULT 0, '
    'arrived_qty REAL, rejected_qty REAL, status TEXT DEFAULT \'draft\', '
    'target_stock_status TEXT, remark TEXT, created_by TEXT, created_at TEXT, '
    'updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE VIEW receipts AS SELECT d.id, d.delivery_no AS receipt_no, '
    'NULL AS document_type_id, d.planned_date AS receipt_date, '
    'NULL AS actual_arrival_date, d.source_doc_type, d.source_doc_id, '
    'd.source_doc_no, NULL AS received_from_party_id, NULL AS reason_code, '
    'NULL AS supplier_party_id, NULL AS supplier_delivery_no, d.org_id, '
    'NULL AS purchase_org_id, NULL AS inventory_org_id, '
    'd.to_location_id AS deliver_to_location_id, NULL AS project_id, '
    'd.received_by, d.status, d.remark, d.reversal_of_id AS '
    'reversal_of_receipt_id, NULL AS return_to, NULL AS reversed_at, '
    'd.created_at, d.updated_at, d.tenant_id '
    'FROM deliveries d',
    'CREATE VIEW receipt_lines AS SELECT l.id, l.delivery_id AS receipt_id, '
    'CAST(l.line_no AS TEXT) AS line_no, l.source_line_id, l.item_id, '
    'l.uom_id, COALESCE(l.arrived_qty, 0) AS qty_received, '
    'COALESCE(l.rejected_qty, 0) AS qty_rejected, l.target_stock_status, '
    'l.status, l.created_at, l.updated_at, l.tenant_id '
    'FROM delivery_lines l',
    'CREATE TABLE inventory_issues (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'issue_no TEXT, issue_date TEXT, org_id INTEGER, location_id INTEGER, '
    'issue_type TEXT, source_doc_type TEXT, source_doc_id INTEGER, '
    'requested_by TEXT, status TEXT DEFAULT \'draft\', version INTEGER DEFAULT 0, '
    'remark TEXT, created_by TEXT, created_at TEXT, updated_at TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE inventory_issue_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'inventory_issue_id INTEGER, line_no INTEGER, source_line_id INTEGER, '
    'item_id INTEGER, uom_id INTEGER, qty REAL, from_location_id INTEGER, '
    'charge_basis TEXT, line_status TEXT, issued_qty REAL, '
    'target_stock_status TEXT, created_at TEXT, updated_at TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, description TEXT, '
    'type TEXT, status TEXT, priority TEXT, executor_type TEXT, '
    'assign_policy TEXT, inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, '
    'doc_ref_id TEXT, origin_key TEXT, created_by TEXT, created_at TEXT, '
    'tenant_id INTEGER, code TEXT, app_id TEXT, executor_assignee TEXT, '
    'executor_candidates TEXT, executor_config TEXT, stage_no INTEGER, '
    'attempt INTEGER DEFAULT 1, sla TEXT, due_at TEXT, updated_at TEXT, '
    'updated_by TEXT)',
    'CREATE TABLE demand_allocations (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'target_bo TEXT, target_id INTEGER, target_line_id INTEGER, '
    'updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE store_day_closes (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, business_date TEXT, status TEXT DEFAULT \'closed\', '
    'closed_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE approval_policies (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, scope_bo TEXT, trigger_action TEXT, '
    'priority INTEGER, effective_from TEXT, effective_to TEXT, '
    'status TEXT, description TEXT)',
    'CREATE TABLE approval_policy_conditions (id INTEGER PRIMARY KEY '
    'AUTOINCREMENT, policy_id INTEGER, group_no INTEGER, logic TEXT, '
    'field_id TEXT, operator TEXT, value_text TEXT, value_number REAL, '
    'value_json TEXT)',
    'CREATE TABLE approval_policy_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'policy_id INTEGER, step_no INTEGER, approver_type TEXT, approver_ref TEXT, '
    'min_amount REAL, max_amount REAL, approve_mode TEXT, sla_hours INTEGER)',
    v575.PAYMENTS_V575_SQL,
) + tuple(v575.TABLE_SQLS)

# 审批任务 id 为 UUID 字符串（ApprovalTaskService.create_task），测试库按业务值放宽列类型
FIXTURE_DDL = tuple(
    ddl.replace('approval_request_id INTEGER', 'approval_request_id TEXT')
    for ddl in FIXTURE_DDL)


def _today(delta=0):
    return (datetime.now() - timedelta(days=delta)).strftime('%Y-%m-%d')


@pytest.fixture
def env():
    conn = _p2_mem_conn()
    for ddl in FIXTURE_DDL:
        conn.execute(ddl)
    for sql in v575.INDEX_SQLS:
        conn.execute(sql)
    conn.execute('CREATE VIEW v_retail_returnable_lines AS\n%s'
                 % v576.VIEW_RETURNABLE_SQL)
    conn.execute('CREATE VIEW v_retail_return_payment_summary AS\n%s'
                 % v575.VIEW_PAYMENT_SUMMARY_SQL)
    ds = MemDataSource(conn)
    ds.insert('locations', {'id': STORE_ID, 'code': 'S010', 'name': '门店10',
                            'org_id': 1, 'warehouse_role': 'store',
                            'status': 'active', 'tenant_id': 1})
    ds.insert('locations', {'id': OTHER_STORE_ID, 'code': 'S011',
                            'name': '门店11', 'org_id': 1,
                            'warehouse_role': 'store', 'status': 'active',
                            'tenant_id': 1})
    ds.insert('store_profiles', {'id': 100, 'location_id': STORE_ID,
                                 'status': 'active', 'day_cutoff_time': '00:00',
                                 'return_window_days': 0,
                                 'price_adjust_window_days': 0, 'tenant_id': 1})
    ds.insert('store_profiles', {'id': 101, 'location_id': OTHER_STORE_ID,
                                 'status': 'active', 'day_cutoff_time': '00:00',
                                 'return_window_days': 0,
                                 'price_adjust_window_days': 0, 'tenant_id': 1})
    ds.insert('store_cash_registers', {'id': REGISTER_ID, 'store_id': STORE_ID,
                                       'device_id': 'POS-03', 'status': 'active',
                                       'tenant_id': 1})
    ds.insert('store_shifts', {'id': SHIFT_ID, 'store_id': STORE_ID,
                               'register_id': REGISTER_ID, 'status': 'open',
                               'business_date': _today(), 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_A, 'code': 'I-A', 'name': '商品A',
                        'base_uom': UOM_ID, 'is_weighted': 0,
                        'is_returnable': 1, 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_B, 'code': 'I-B', 'name': '不可退商品B',
                        'base_uom': UOM_ID, 'is_weighted': 0,
                        'is_returnable': 0, 'tenant_id': 1})
    _seed_transaction(ds)
    yield ds
    conn.close()


def _seed_transaction(ds, store_id=STORE_ID, business_date=None):
    ds.insert('retail_transactions', {
        'id': TXN_ID, 'store_id': store_id, 'register_id': REGISTER_ID,
        'shift_id': SHIFT_ID, 'business_date': business_date or _today(),
        'receipt_no': 'S010-500', 'status': 'posted', 'tenant_id': 1})
    ds.insert('retail_transaction_lines', {
        'id': LINE_A, 'transaction_id': TXN_ID, 'line_no': 1, 'item_id': ITEM_A,
        'uom_id': UOM_ID, 'quantity': 2, 'unit_price': 10, 'line_net': 20,
        'tax_code_id': 5, 'tax_amount': 2, 'tenant_id': 1})
    ds.insert('retail_transaction_lines', {
        'id': LINE_B, 'transaction_id': TXN_ID, 'line_no': 2, 'item_id': ITEM_B,
        'uom_id': UOM_ID, 'quantity': 1, 'unit_price': 30, 'line_net': 30,
        'tax_code_id': 5, 'tax_amount': 3, 'tenant_id': 1})
    ds.insert('retail_payments', {
        'id': PAY_CASH_ID, 'transaction_id': TXN_ID, 'line_no': 1,
        'direction': 'in', 'tender_type': 'cash', 'amount': 50,
        'status': 'registered', 'tenant_id': 1})


def _payload(**overrides):
    payload = {
        'store_id': STORE_ID,
        'register_id': REGISTER_ID,
        'shift_id': SHIFT_ID,
        'device_id': 'POS-03',
        'local_seq': 1287,
        'occurred_at': _today() + ' 10:00:00',
        'operated_by_employee_id': EMPLOYEE_ID,
        'original_transaction_id': TXN_ID,
        'return_type': 'customer',
        'refund_tender_mode': 'same_as_original',
        'lines': [{
            'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
            'quantity': 1, 'reason_code': 'quality',
            'inventory_disposition': 'restock',
        }],
    }
    payload.update(overrides)
    return payload


def _service(ds, permissions=None):
    return RetailReturnService(ds, permissions=permissions)


def _raises(code, func):
    with pytest.raises(RetailError) as caught:
        func()
    assert caught.value.code == code
    return caught.value


def _param(ds, code, default_value):
    ds.insert('control_parameter_defs', {
        'code': code, 'name': code, 'domain': 'sales', 'value_type': 'string',
        'default_value': default_value, 'description': code, 'status': 'active',
        'tenant_id': 1, 'created_at': _today()})


# ------------------------------------------------------------ 投影 / 纯函数
def test_returnable_projection_and_compute_lines(env):
    rows = query_returnable_lines(env, transaction_no='S010-500')
    assert len(rows) == 2
    by_id = {row['original_line_id']: row for row in rows}
    assert by_id[LINE_A]['returnable_qty'] == pytest.approx(2)
    assert by_id[LINE_A]['remaining_net'] == pytest.approx(20)

    lines = compute_lines('customer', [{
        'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': 1, 'reason_code': 'quality',
        'inventory_disposition': 'restock',
    }], {'returnable': by_id, 'require_original': True})
    assert lines[0]['line_refund_amount'] == pytest.approx(10)
    assert lines[0]['unit_price'] is None
    assert lines[0]['tax_code_id'] == 5
    assert lines[0]['tax_amount'] == pytest.approx(1)

    # 尾差随最后清空可退量的退货行结清
    tail = compute_lines('customer', [{
        'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': 2, 'reason_code': 'quality',
        'inventory_disposition': 'restock',
    }], {'returnable': by_id, 'require_original': True})
    assert tail[0]['line_refund_amount'] == pytest.approx(20)


def test_resolve_refund_matrix(env):
    assert resolve_refund_matrix(env, STORE_ID)['no_receipt'] == [
        'cash', 'stored_value']
    _param(env, 'retail.refund_tender_matrix',
           '{"no_receipt": ["cash"]}')
    assert resolve_refund_matrix(env, STORE_ID)['no_receipt'] == ['cash']


# ------------------------------------------------------------ 建单 / 审批集合
def test_create_return_auto_passes_and_derives_payments(env):
    result = _service(env).create_return(_payload())
    assert result['duplicate'] is False
    assert result['status'] == 'approved'
    assert result['approval_required'] is False
    assert result['refund_total'] == pytest.approx(10)
    assert result['payments'] == [{
        'original_payment_id': PAY_CASH_ID, 'tender_type': 'cash',
        'amount': 10.0}]
    lines = _service(env).list_lines(result['return_id'])
    assert lines[0]['line_refund_amount'] == pytest.approx(10)
    assert lines[0]['tax_amount'] == pytest.approx(1)


def test_over_return_is_rejected(env):
    exc = _raises('RETAIL_RETURN_OVER_RETURN', lambda: _service(env).create_return(
        _payload(lines=[{
            'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
            'quantity': 3, 'reason_code': 'quality',
            'inventory_disposition': 'restock'}])))
    assert exc.details['original_line_id'] == LINE_A


def test_idempotent_replay_and_conflict(env):
    service = _service(env)
    first = service.create_return(_payload())
    replay = service.create_return(_payload())
    assert replay['duplicate'] is True
    assert replay['return_id'] == first['return_id']
    assert env.query('SELECT COUNT(*) AS n FROM retail_returns')[0]['n'] == 1
    _raises('RETAIL_RETURN_IDEMPOTENCY_CONFLICT',
            lambda: service.create_return(_payload(lines=[{
                'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
                'quantity': 2, 'reason_code': 'quality',
                'inventory_disposition': 'restock'}])))


def test_original_transaction_must_be_posted(env):
    env.update('retail_transactions', TXN_ID, {'status': 'voided'})
    _raises('RETAIL_RETURN_ORIGINAL_NOT_POSTED',
            lambda: _service(env).create_return(_payload()))


def test_window_exceeded_requires_approval(env):
    env.update('retail_transactions', TXN_ID, {
        'business_date': _today(delta=5)})
    env.update('store_profiles', 100, {'return_window_days': 2})
    result = _service(env).create_return(_payload())
    assert result['status'] == 'pending_approval'
    codes = {item['code'] for item in result['reasons']}
    assert 'window' in codes


def test_nonreturnable_item_requires_approval_and_permission(env):
    service = _service(env, permissions=set())
    result = service.create_return(_payload(lines=[{
        'original_line_id': LINE_B, 'item_id': ITEM_B, 'uom_id': UOM_ID,
        'quantity': 1, 'reason_code': 'quality',
        'inventory_disposition': 'restock'}]))
    assert result['status'] == 'pending_approval'
    assert 'item_not_returnable' in {r['code'] for r in result['reasons']}
    _raises('RETAIL_RETURN_FORBIDDEN',
            lambda: service.approve(result['return_id']))
    ok = _service(env, permissions={'*'}).approve(result['return_id'])
    assert ok['return']['status'] == 'approved'


def test_no_receipt_limit_and_approval(env):
    payload = _payload(
        original_transaction_id=None,
        refund_tender_mode='override',
        lines=[{
            'item_id': ITEM_A, 'uom_id': UOM_ID, 'quantity': 1,
            'unit_price': 15, 'reason_code': 'no_receipt',
            'inventory_disposition': 'restock'}],
        payments=[{'tender_type': 'cash', 'amount': 15}])
    service = _service(env, permissions={'*'})
    _raises('RETAIL_RETURN_NO_RECEIPT_FORBIDDEN',
            lambda: service.create_return(payload))
    _param(env, 'retail.no_receipt_return_limit', '100')
    result = service.create_return(payload)
    assert result['status'] == 'pending_approval'
    codes = {r['code'] for r in result['reasons']}
    assert {'no_receipt', 'override'} <= codes
    # tender 越界 ⇒ 走审批集合而非拒绝
    payload_violate = dict(payload, local_seq=1288,
                           payments=[{'tender_type': 'card', 'amount': 15}])
    result2 = service.create_return(payload_violate)
    assert 'tender_matrix' in {r['code'] for r in result2['reasons']}


def test_cross_store_switch_and_permission(env):
    # 原交易属于其他门店：默认拒绝
    env.update('retail_transactions', TXN_ID, {'store_id': OTHER_STORE_ID})
    _raises('RETAIL_RETURN_CROSS_STORE_DISABLED',
            lambda: _service(env).create_return(_payload()))
    _param(env, 'retail.return.cross_store', 'true')
    _raises('RETAIL_RETURN_FORBIDDEN',
            lambda: _service(env, permissions=set()).create_return(_payload()))
    result = _service(env, permissions={'retail:return_cross_store'}) \
        .create_return(_payload())
    assert result['status'] == 'pending_approval'
    assert 'cross_store' in {r['code'] for r in result['reasons']}
    assert result['return']['original_store_id'] == OTHER_STORE_ID


def test_override_tender_requires_permission(env):
    payload = _payload(refund_tender_mode='override',
                       payments=[{'tender_type': 'cash', 'amount': 10}])
    _raises('RETAIL_RETURN_FORBIDDEN',
            lambda: _service(env, permissions=set()).create_return(payload))
    result = _service(env, permissions={'retail:override_return_tender'}) \
        .create_return(payload)
    assert result['status'] == 'pending_approval'
    assert 'override' in {r['code'] for r in result['reasons']}


def test_offline_switch_and_approval(env):
    # 矩阵内允许离线有原单退货，才进入离线总开关门禁（顺序：矩阵 → 门禁）
    _param(env, 'retail.offline_action_matrix',
           '{"actions": ["return_original"], "refund_tenders": ["cash"]}')
    payload = _payload(is_offline=True)
    _raises('RETAIL_RETURN_OFFLINE_FORBIDDEN',
            lambda: _service(env).create_return(payload))
    _param(env, 'retail.allow_offline_return', 'true')
    result = _service(env).create_return(payload)
    assert result['status'] == 'pending_approval'
    assert 'offline' in {r['code'] for r in result['reasons']}


def test_payment_amount_mismatch_rejected(env):
    payload = _payload(
        refund_tender_mode='override',
        payments=[{'tender_type': 'cash', 'amount': 9}])
    _raises('RETAIL_RETURN_AMOUNT_MISMATCH',
            lambda: _service(env, permissions={'*'}).create_return(payload))


# ------------------------------------------------------------ 过账
def test_post_writes_disposition_docs_and_payments(env):
    service = _service(env)
    created = service.create_return(_payload())
    posted = service.post_return(created['return_id'], {})
    assert posted['status'] == 'posted'
    assert posted['duplicate'] is False
    assert len(posted['refund_payment_ids']) == 1
    refs = posted['stock_doc_refs']
    assert len(refs) == 1
    assert refs[0]['doc_type'] == 'receipt'
    assert refs[0]['stock_status'] == 'unrestricted'
    assert env.query('SELECT COUNT(*) AS n FROM receipts')[0]['n'] == 1
    assert env.query('SELECT COUNT(*) AS n FROM receipt_lines')[0]['n'] == 1
    payments = env.query(
        "SELECT * FROM retail_payments WHERE direction = 'out'")
    assert len(payments) == 1
    assert payments[0]['retail_return_id'] == created['return_id']
    assert payments[0]['transaction_id'] is None
    assert payments[0]['original_payment_id'] == PAY_CASH_ID
    summary = service.payment_summary(created['return_id'])
    assert summary[0]['refund_amount'] == pytest.approx(10)

    # 幂等重放：不产生第二笔单据 / 支付
    replay = service.post_return(created['return_id'], {})
    assert replay['duplicate'] is True
    assert env.query('SELECT COUNT(*) AS n FROM receipts')[0]['n'] == 1
    assert env.query(
        "SELECT COUNT(*) AS n FROM retail_payments WHERE direction = 'out'"
    )[0]['n'] == 1
    # 过账后可退量扣减
    rows = query_returnable_lines(env, original_line_ids=[LINE_A])
    assert rows[0]['returnable_qty'] == pytest.approx(1)


@pytest.mark.parametrize('disposition, doc_type, stock_status', [
    ('repair', 'receipt', 'inspection'),
    ('scrap', 'inventory_issue', 'blocked'),
    ('return_to_vendor', 'inventory_issue', 'blocked'),
    ('return_to_customer', None, None),
    ('none', None, None),
])
def test_post_disposition_mapping_five_kinds(env, disposition, doc_type,
                                             stock_status):
    service = _service(env)
    created = service.create_return(_payload(lines=[{
        'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': 1, 'reason_code': 'quality',
        'inventory_disposition': disposition}]))
    posted = service.post_return(created['return_id'], {})
    if doc_type is None:
        assert posted['stock_doc_refs'] == []
    else:
        assert posted['stock_doc_refs'][0]['doc_type'] == doc_type
        assert posted['stock_doc_refs'][0]['stock_status'] == stock_status


def test_post_rechecks_returnable_quantity(env):
    service = _service(env)
    created = []
    for seq in (2001, 2002, 2003):
        created.append(service.create_return(_payload(
            local_seq=seq,
            lines=[{'original_line_id': LINE_A, 'item_id': ITEM_A,
                    'uom_id': UOM_ID, 'quantity': 1,
                    'reason_code': 'quality',
                    'inventory_disposition': 'restock'}])))
    service.post_return(created[0]['return_id'], {})
    service.post_return(created[1]['return_id'], {})
    _raises('RETAIL_RETURN_OVER_RETURN',
            lambda: service.post_return(created[2]['return_id'], {}))


def test_post_rejected_or_pending_is_state_invalid(env):
    service = _service(env)
    env.update('retail_transactions', TXN_ID, {'store_id': OTHER_STORE_ID})
    _param(env, 'retail.return.cross_store', 'true')
    created = _service(env, permissions={'retail:return_cross_store'}) \
        .create_return(_payload())
    assert created['status'] == 'pending_approval'
    _raises('RETAIL_RETURN_STATE_INVALID',
            lambda: service.post_return(created['return_id'], {}))
    _service(env, permissions={'retail:return_cross_store'}).reject(
        created['return_id'])
    _raises('RETAIL_RETURN_STATE_INVALID',
            lambda: service.post_return(created['return_id'], {}))


def test_post_creates_adjustment_task_when_original_day_closed(env):
    env.insert('store_day_closes', {
        'store_id': STORE_ID, 'business_date': _today(),
        'status': 'closed', 'closed_at': _today(), 'tenant_id': 1})
    service = _service(env)
    created = service.create_return(_payload())
    posted = service.post_return(created['return_id'], {})
    assert posted['adjustment_task_id']
    tasks = env.query('SELECT * FROM tasks')
    assert len(tasks) == 1
    assert tasks[0]['doc_ref_type'] == 'retail_return'


# ------------------------------------------------------------ 审批通道 / 冲正
def test_submit_approve_reject_state_machine(env):
    service = _service(env)
    env.update('retail_transactions', TXN_ID, {'store_id': OTHER_STORE_ID})
    _param(env, 'retail.return.cross_store', 'true')
    cross = _service(env, permissions={'retail:return_cross_store'})
    first = cross.create_return(_payload(local_seq=3001))
    rejected = cross.reject(first['return_id'])
    assert rejected['return']['status'] == 'rejected'
    _raises('RETAIL_RETURN_STATE_INVALID',
            lambda: cross.approve(first['return_id']))

    # 草稿 → 提交审批 → 通过
    draft_id = env.insert('retail_returns', {
        'store_id': STORE_ID, 'original_store_id': STORE_ID,
        'register_id': REGISTER_ID, 'shift_id': SHIFT_ID,
        'business_date': _today(), 'return_no': 'RT-DRAFT-1',
        'device_id': 'POS-03', 'local_seq': 3002,
        'original_transaction_id': TXN_ID, 'return_type': 'customer',
        'status': 'draft', 'refund_tender_mode': 'same_as_original',
        'refund_total': 0, 'is_offline': 0,
        'occurred_at': _today() + ' 10:00:00',
        'submitted_at': _today() + ' 10:00:00',
        'operated_by_employee_id': EMPLOYEE_ID, 'created_at': _today(),
        'tenant_id': 1})
    submitted = _service(env).submit_approval(draft_id, {})
    assert submitted['return']['status'] in ('pending_approval', 'approved')
    if submitted['return']['status'] == 'pending_approval':
        approved = _service(env).approve(draft_id, {})
        assert approved['return']['status'] == 'approved'


def test_reverse_creates_reversal_and_marks_original(env):
    service = _service(env)
    created = service.create_return(_payload())
    service.post_return(created['return_id'], {})
    _raises('RETAIL_RETURN_REQUIRED_FIELD',
            lambda: service.reverse_return(created['return_id'], {}))
    reversed_doc = service.reverse_return(created['return_id'],
                                          {'reason': '误操作'})
    assert reversed_doc['duplicate'] is False
    assert reversed_doc['original_status'] == 'reversed'
    original = service.require_return(created['return_id'])
    assert original['status'] == 'reversed'
    reversal = service.require_return(reversed_doc['return_id'])
    assert reversal['reversal_of_return_id'] == created['return_id']
    assert reversal['status'] == 'posted'
    lines = service.list_lines(reversed_doc['return_id'])
    assert lines[0]['quantity'] == pytest.approx(-1)
    assert lines[0]['line_refund_amount'] == pytest.approx(-10)
    # 冲正后原行可退量恢复（冲正单不计回退量）
    rows = query_returnable_lines(env, original_line_ids=[LINE_A])
    assert rows[0]['returnable_qty'] == pytest.approx(2)
    # 冲正幂等
    replay = service.reverse_return(created['return_id'], {'reason': '再次'})
    assert replay['duplicate'] is True
    assert replay['return_id'] == reversed_doc['return_id']


def test_reverse_requires_posted(env):
    service = _service(env)
    created = service.create_return(_payload())
    _raises('RETAIL_RETURN_STATE_INVALID',
            lambda: service.reverse_return(created['return_id'],
                                           {'reason': '未过账'}))


def test_snapshot_reads_header_lines_and_summary(env):
    service = _service(env)
    created = service.create_return(_payload())
    service.post_return(created['return_id'], {})
    snap = service.snapshot(created['return_id'])
    assert snap['return']['status'] == 'posted'
    assert len(snap['lines']) == 1
    assert snap['payments'][0]['tender_type'] == 'cash'
    _raises('RETAIL_RETURN_NOT_FOUND', lambda: service.snapshot(999999))


# ------------------------------------------- §12.7.14 P0 修复（D-R91~D-R94）
LINE_C = 7003


def _seed_line_c(ds):
    ds.insert('retail_transaction_lines', {
        'id': LINE_C, 'transaction_id': TXN_ID, 'line_no': 3,
        'item_id': ITEM_A, 'uom_id': UOM_ID, 'quantity': 1,
        'unit_price': 10, 'line_net': 10, 'tax_code_id': 5,
        'tax_amount': 1, 'tenant_id': 1})


def test_post_multiline_return_writes_deliveries_write_anchor(env):
    """D-R91 / D-R92 / D-R93：多行退货合并一张入库单，行级幂等且目标状态结构化。"""
    _seed_line_c(env)
    service = _service(env)
    created = service.create_return(_payload(local_seq=3101, lines=[
        {'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
         'quantity': 1, 'reason_code': 'quality',
         'inventory_disposition': 'restock'},
        {'original_line_id': LINE_C, 'item_id': ITEM_A, 'uom_id': UOM_ID,
         'quantity': 1, 'reason_code': 'quality',
         'inventory_disposition': 'repair'},
    ]))
    posted = service.post_return(created['return_id'], {})
    refs = posted['stock_doc_refs']
    assert len(refs) == 2
    assert refs[0]['doc_id'] == refs[1]['doc_id']  # 同表头、多行

    headers = env.query(
        "SELECT * FROM deliveries WHERE doc_type = 'retail_return'")
    assert len(headers) == 1
    assert headers[0]['source_doc_type'] == 'retail_return'
    assert headers[0]['source_doc_id'] == created['return_id']
    assert 'stock_status' not in (headers[0].get('remark') or '')

    lines = env.query(
        'SELECT * FROM delivery_lines WHERE delivery_id = ? ORDER BY line_no',
        [headers[0]['id']])
    return_line_ids = {line['id'] for line in service.list_lines(
        created['return_id'])}
    assert len(lines) == 2
    assert {row['source_line_id'] for row in lines} == return_line_ids
    assert {row['target_stock_status'] for row in lines} == {
        'unrestricted', 'inspection'}

    # 只读视图自动投影（receipts / receipt_lines 不再被直接写）
    assert env.query('SELECT COUNT(*) AS n FROM receipts')[0]['n'] == 1
    assert env.query('SELECT COUNT(*) AS n FROM receipt_lines')[0]['n'] == 2
    assert {row['target_stock_status'] for row in env.query(
        'SELECT target_stock_status FROM receipt_lines')} == {
        'unrestricted', 'inspection'}

    # 行级幂等：同退货行重复处置不新增明细
    return_row = service.require_return(created['return_id'])
    return_lines = service.list_lines(created['return_id'])
    replay = posting.post_disposition(env, return_row, return_lines[0],
                                      actor='tester')
    assert replay['duplicate'] is True
    assert env.query(
        'SELECT COUNT(*) AS n FROM delivery_lines')[0]['n'] == 2


def test_post_multiline_issue_merges_and_blocks(env):
    """D-R91 / D-R93：多行报损并同一出库单，行级幂等 + blocked 结构化。"""
    _seed_line_c(env)
    service = _service(env)
    created = service.create_return(_payload(local_seq=3102, lines=[
        {'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
         'quantity': 1, 'reason_code': 'quality',
         'inventory_disposition': 'scrap'},
        {'original_line_id': LINE_C, 'item_id': ITEM_A, 'uom_id': UOM_ID,
         'quantity': 1, 'reason_code': 'quality',
         'inventory_disposition': 'return_to_vendor'},
    ]))
    posted = service.post_return(created['return_id'], {})
    assert len(posted['stock_doc_refs']) == 2
    assert env.query('SELECT COUNT(*) AS n FROM inventory_issues')[0]['n'] == 1
    lines = env.query(
        'SELECT * FROM inventory_issue_lines ORDER BY line_no')
    return_line_ids = {line['id'] for line in service.list_lines(
        created['return_id'])}
    assert len(lines) == 2
    assert {row['source_line_id'] for row in lines} == return_line_ids
    assert {row['target_stock_status'] for row in lines} == {'blocked'}


def test_reverse_cancels_draft_docs_in_place(env):
    """D-R91：冲正取消草稿单据（原单保留），不新建第二笔库存单据。"""
    service = _service(env)
    created = service.create_return(_payload(lines=[{
        'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': 1, 'reason_code': 'quality',
        'inventory_disposition': 'scrap'}]))
    service.post_return(created['return_id'], {})
    issue = env.query(
        "SELECT * FROM inventory_issues WHERE source_doc_type = 'retail_return'")
    assert len(issue) == 1 and issue[0]['status'] == 'draft'
    service.reverse_return(created['return_id'], {'reason': '误操作'})
    assert env.query('SELECT status FROM inventory_issues')[0]['status'] == 'cancelled'
    assert env.query('SELECT COUNT(*) AS n FROM inventory_issues')[0]['n'] == 1

    # 回库单同理：草稿入库单置 cancelled
    _seed_line_c(env)
    created2 = service.create_return(_payload(local_seq=3103))
    service.post_return(created2['return_id'], {})
    service.reverse_return(created2['return_id'], {'reason': '误操作'})
    row = env.query("SELECT status FROM deliveries WHERE doc_type = 'retail_return'")
    assert [r['status'] for r in row] == ['cancelled']


def test_window_decision_reads_single_view_source(env):
    """D-R94：超窗 / 价保窗口由 v_retail_returnable_lines 单源计算。"""
    rows = query_returnable_lines(env, transaction_no='S010-500')
    assert all('window_ok' in row and 'price_adjust_window_ok' in row
               for row in rows)

    env.update('store_profiles', 100, {'return_window_days': 30})
    env.update('retail_transactions', TXN_ID,
               {'business_date': _today(31)})
    rows = query_returnable_lines(env, transaction_no='S010-500')
    assert all(row['window_ok'] == 0 for row in rows)

    result = _service(env).create_return(_payload(local_seq=4101))
    assert result['status'] == 'pending_approval'
    assert 'window' in {item['code'] for item in result['reasons']}


# ------------------------------------------- §12.7.16 T1 / T3
def test_reverse_atomic_rollback_when_receipt_already_posted(env):
    """D-R100：库存域不可否（已 posted 回库单）⇒ 稳定 409 + 整体回滚。"""
    service = _service(env)
    created = service.create_return(_payload(local_seq=6101))
    service.post_return(created['return_id'], {})
    delivery_id = env.query(
        "SELECT id FROM deliveries WHERE doc_type = 'retail_return'")[0]['id']
    env.update('deliveries', delivery_id, {'status': 'posted'})
    payment_count = env.query(
        'SELECT COUNT(*) AS n FROM retail_payments')[0]['n']

    exc = _raises('RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED',
                  lambda: service.reverse_return(
                      created['return_id'], {'reason': '冲正'}))
    assert exc.details['doc_type'] == 'receipt'
    assert exc.details['doc_id'] == delivery_id
    assert service.require_return(created['return_id'])['status'] == 'posted'
    assert env.query(
        'SELECT COUNT(*) AS n FROM retail_returns '
        'WHERE reversal_of_return_id = ?',
        [created['return_id']])[0]['n'] == 0
    assert env.query(
        'SELECT status FROM deliveries WHERE id = ?',
        [delivery_id])[0]['status'] == 'posted'
    assert env.query(
        'SELECT COUNT(*) AS n FROM retail_payments')[0]['n'] == payment_count


def test_reverse_issued_issue_delegates_inventory_domain_reverse(env, monkeypatch):
    """D-R100：issued 出库单走 InventoryIssueService.reverse，不直改状态。"""
    import meta.services.inventory_issue_service as issue_module

    service = _service(env)
    created = service.create_return(_payload(local_seq=6102, lines=[{
        'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': 1, 'reason_code': 'quality',
        'inventory_disposition': 'scrap'}]))
    service.post_return(created['return_id'], {})
    issue_id = env.query(
        "SELECT id FROM inventory_issues "
        "WHERE source_doc_type = 'retail_return'")[0]['id']
    env.update('inventory_issues', issue_id, {'status': 'issued'})
    calls = []

    class _FakeIssueService:
        def __init__(self, ds):
            self.ds = ds

        def reverse(self, doc_id, remark=None, actor=None):
            calls.append(('reverse', doc_id, remark, actor))
            self.ds.update('inventory_issues', doc_id, {'status': 'reversed'})

        def cancel(self, doc_id, remark=None, actor=None):  # pragma: no cover
            calls.append(('cancel', doc_id, remark, actor))

    monkeypatch.setattr(issue_module, 'InventoryIssueService',
                        _FakeIssueService)
    result = service.reverse_return(created['return_id'],
                                    {'reason': '误操作'}, actor='mgr')
    assert calls == [('reverse', issue_id,
                      'retail_return:%s reversed' % created['return_id'],
                      'mgr')]
    assert result['status'] == 'posted'
    assert result['original_status'] == 'reversed'
    assert env.query('SELECT status FROM inventory_issues WHERE id = ?',
                     [issue_id])[0]['status'] == 'reversed'


def test_reverse_resumes_approved_reversal(env):
    """D-R100：冲正单已存在且 approved ⇒ 续过账并回写原单 reversed。"""
    service = _service(env)
    created = service.create_return(_payload(local_seq=6103, lines=[{
        'original_line_id': LINE_A, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': 1, 'reason_code': 'quality',
        'inventory_disposition': 'scrap'}]))
    service.post_return(created['return_id'], {})
    first = service.reverse_return(created['return_id'], {'reason': '首次'})
    # 模拟中断：冲正单停在 approved、原单仍 posted、退款支付行未落
    env.update('retail_returns', first['return_id'], {'status': 'approved'})
    env.update('retail_returns', created['return_id'], {'status': 'posted'})
    env.execute('DELETE FROM retail_payments WHERE retail_return_id = ?',
                [first['return_id']])
    resumed = service.reverse_return(created['return_id'],
                                     {'reason': '续过账'}, actor='mgr')
    assert resumed['resumed'] is True
    assert resumed['duplicate'] is False
    assert resumed['return_id'] == first['return_id']
    assert resumed['status'] == 'posted'
    assert resumed['original_status'] == 'reversed'
    assert resumed['refund_payment_ids']
    assert service.require_return(created['return_id'])['status'] == 'reversed'
    assert service.require_return(first['return_id'])['status'] == 'posted'


def test_online_pickup_return_references_original_transaction_line(env):
    """R-7 / D-R98：门店已生成的线上 pickup 交易退货仍只引用原交易行。"""
    env.update('retail_transactions', TXN_ID, {
        'channel': 'online_pickup', 'external_order_ref': 'SO-2026-0001'})
    service = _service(env)
    created = service.create_return(_payload(local_seq=5101))
    posted = service.post_return(created['return_id'], {})
    assert posted['status'] == 'posted'
    line = env.query(
        'SELECT original_line_id FROM retail_return_lines '
        'WHERE retail_return_id = ?', [created['return_id']])[0]
    assert line['original_line_id'] == LINE_A
    # 不落 sales_order_line_id（D-R98 / D-R42）
    columns = {row['name'] for row in env.query(
        'PRAGMA table_info(retail_return_lines)')}
    assert 'sales_order_line_id' not in columns

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
