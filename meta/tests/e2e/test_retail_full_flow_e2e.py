# ALLOW_RAW_SQL: 服务级端到端用例在内存库组装 R1/R4/R5/R6 真实迁移 DDL 夹具
# -*- coding: utf-8 -*-
"""零售主线服务级端到端（R-5 / spec §12.5）。

一条链走完：开班 → 备用金声明/开钱箱 → 交易提交/过账（现金支付）→
退货建单/过账（原路退现金、回库草稿单）→ 盲关 → 关箱 → 关门 →
日结 reconcile / close，校验资金、库存草稿与日结状态。
"""

import sqlite3
from datetime import datetime

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v560__retail_store_tables as v560  # noqa: E402
from meta.migrations import v568__retail_transactions as v568  # noqa: E402
from meta.migrations import v570__retail_day_close as v570  # noqa: E402
from meta.migrations import v575__retail_returns as v575  # noqa: E402
from meta.migrations import v576__retail_return_inventory_align as v576  # noqa: E402
from meta.services import retail_posting  # noqa: E402
from meta.services.cash_drawer_service import CashDrawerService  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.retail_return_service import RetailReturnService  # noqa: E402
from meta.services.retail_transaction_service import (  # noqa: E402
    RetailTransactionService,
)
from meta.services.store_day_close_service import StoreDayCloseService  # noqa: E402
from meta.services.store_profile_service import StoreProfileService  # noqa: E402
from meta.services.store_shift_service import StoreShiftService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

STORE_ID = 10
REGISTER_ID = 3
ITEM_A = 10021
UOM_ID = 3
EMPLOYEE_ID = 771

PLATFORM_DDL = (
    'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
    'location_type TEXT, org_id INTEGER, warehouse_role TEXT, status TEXT, '
    'tenant_id INTEGER)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, '
    'name TEXT, base_uom INTEGER, is_weighted INTEGER DEFAULT 0, '
    'barcode TEXT, is_returnable INTEGER DEFAULT 1, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE item_listings (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'item_id INTEGER, location_id INTEGER, status TEXT DEFAULT \'listed\', '
    'valid_from TEXT, valid_to TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE item_barcodes (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'item_id INTEGER, barcode TEXT, status TEXT DEFAULT \'active\', '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE promotion_rules (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'promotion_id INTEGER, version INTEGER DEFAULT 1, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, description TEXT, '
    'type TEXT, status TEXT, priority TEXT, executor_type TEXT, '
    'assign_policy TEXT, inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, '
    'doc_ref_id TEXT, origin_key TEXT, created_by TEXT, created_at TEXT, '
    'tenant_id INTEGER)',
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, domain TEXT, value_type TEXT, default_value TEXT, '
    'description TEXT, status TEXT DEFAULT \'active\', tenant_id INTEGER DEFAULT 1, '
    'created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'control_parameter_id INTEGER, org_id INTEGER, '
    'specificity_rank INTEGER DEFAULT 100, value TEXT, '
    'status TEXT DEFAULT \'active\', tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE approval_policies (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, scope_bo TEXT, trigger_action TEXT, '
    'priority INTEGER, effective_from TEXT, effective_to TEXT, '
    'status TEXT, description TEXT)',
    'CREATE TABLE approval_policy_conditions (id INTEGER PRIMARY KEY '
    'AUTOINCREMENT, policy_id INTEGER, group_no INTEGER, logic TEXT, '
    'field_id TEXT, operator TEXT, value_text TEXT, value_number REAL, '
    'value_json TEXT)',
    'CREATE TABLE approval_policy_steps (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'policy_id INTEGER, step_no INTEGER, approver_type TEXT, '
    'approver_ref TEXT, min_amount REAL, max_amount REAL, '
    'approve_mode TEXT, sla_hours INTEGER)',
    'CREATE TABLE inventory_issues (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'issue_no TEXT, issue_date TEXT, org_id INTEGER, location_id INTEGER, '
    'issue_type TEXT, source_doc_type TEXT, source_doc_id INTEGER, '
    'requested_by TEXT, approved_by TEXT, status TEXT DEFAULT \'draft\', '
    'version INTEGER DEFAULT 0, remark TEXT, created_by TEXT, '
    'created_at TEXT, updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE inventory_issue_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'inventory_issue_id INTEGER, line_no INTEGER, item_id INTEGER, '
    'uom_id INTEGER, qty REAL, from_location_id INTEGER, '
    'charge_basis TEXT DEFAULT \'inventory\', line_status TEXT DEFAULT \'draft\', '
    'issued_qty REAL DEFAULT 0, created_at TEXT, updated_at TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE deliveries (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'delivery_no TEXT, doc_type TEXT DEFAULT \'purchase_delivery\', '
    "direction TEXT DEFAULT 'inbound', "
    "document_category TEXT DEFAULT 'standard', "
    "title_transfer_point TEXT DEFAULT 'departure', "
    'document_type_id INTEGER, planned_date TEXT, arrived_at TEXT, '
    'source_doc_type TEXT, source_doc_id INTEGER, source_doc_no TEXT, '
    'from_party_id INTEGER, reason_code TEXT, asn_no TEXT, org_id INTEGER, '
    'purchase_org_id INTEGER, inventory_org_id INTEGER, to_location_id INTEGER, '
    'project_id INTEGER, received_by TEXT, status TEXT DEFAULT \'draft\', '
    'reversal_of_id INTEGER, return_to TEXT, reversed_at TEXT, remark TEXT, '
    'created_by TEXT, created_at TEXT, updated_by TEXT, updated_at TEXT, '
    'cancelled_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE delivery_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'delivery_id INTEGER, line_no INTEGER, schedule_id INTEGER, '
    'source_line_id INTEGER, order_id INTEGER, order_line_id INTEGER, '
    'charge_basis TEXT, asset_category_code TEXT, '
    'capitalization_flag INTEGER DEFAULT 0, asset_card_status TEXT, '
    'item_id INTEGER, project_task_id INTEGER, uom_id INTEGER, '
    'planned_qty REAL DEFAULT 0, arrived_qty REAL, rejected_qty REAL, '
    'accepted_amount REAL, rejection_reason_code TEXT, '
    'rejection_disposition TEXT, work_order_operation_id INTEGER, '
    'defect_type TEXT, lot_no TEXT, serial_no TEXT, hu_no TEXT, hu_type TEXT, '
    'putaway_location_id INTEGER, status TEXT DEFAULT \'draft\', '
    'reversal_of_line_id INTEGER, created_by TEXT, created_at TEXT, '
    'updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
)


class _NoopIssueService:
    """交易过账替身：只推进出库单状态，不触碰库存余额。"""

    def __init__(self, data_source):
        self.ds = data_source

    def submit(self, issue_id, actor=None):
        self.ds.update('inventory_issues', issue_id, {'status': 'submitted'})

    def approve(self, issue_id, actor=None):
        self.ds.update('inventory_issues', issue_id, {'status': 'approved'})

    def issue(self, issue_id, actor=None):
        self.ds.update('inventory_issues', issue_id, {'status': 'issued'})


@pytest.fixture
def env(monkeypatch):
    conn = _tds.new_compat_conn()
    for ddl in PLATFORM_DDL:
        conn.execute(ddl)
    for table in v560.TABLE_ORDER:
        conn.execute(v560.TABLE_SQLS[table])
    for sql in v560.INDEX_SQLS:
        conn.execute(sql)
    for sql in v568.TABLE_SQLS:
        conn.execute(sql)
    for sql in v568.INDEX_SQLS:
        conn.execute(sql)
    # v575 重建支付表（transaction_id 可空 + retail_return_id）
    conn.execute('DROP TABLE IF EXISTS retail_payments')
    conn.execute(v575.PAYMENTS_V575_SQL)
    for sql in v575.PAYMENT_INDEX_SQLS:
        conn.execute(sql)
    for sql in v575.TABLE_SQLS:
        conn.execute(sql)
    for sql in v575.INDEX_SQLS:
        conn.execute(sql)
    for sql in v570.TABLE_SQLS:
        conn.execute(sql)
    for sql in v570.INDEX_SQLS:
        conn.execute(sql)
    conn.execute('ALTER TABLE store_profiles ADD COLUMN '
                 'return_window_days INTEGER DEFAULT 30')
    conn.execute('ALTER TABLE store_profiles ADD COLUMN '
                 'price_adjust_window_days INTEGER DEFAULT 7')
    conn.execute('ALTER TABLE retail_transactions ADD COLUMN '
                 'is_offline INTEGER NOT NULL DEFAULT 0')
    conn.execute('ALTER TABLE retail_transaction_discounts ADD COLUMN '
                 'affects_total INTEGER NOT NULL DEFAULT 1')
    v576.migrate_conn(conn)
    conn.execute(v570.VIEW_LATE_SQL)
    conn.execute('CREATE VIEW v_retail_return_payment_summary AS\n%s'
                 % v575.VIEW_PAYMENT_SUMMARY_SQL)
    conn.execute('CREATE VIEW v_retail_day_close_payment_detail AS\n%s'
                 % v575.VIEW_DAY_CLOSE_DETAIL_SQL)

    ds = MemDataSource(conn)
    ds.insert('locations', {'id': STORE_ID, 'code': 'S010', 'name': '门店10',
                            'org_id': 1, 'warehouse_role': 'store',
                            'status': 'active', 'tenant_id': 1})
    StoreProfileService(ds).create_profile(
        {'location_id': STORE_ID, 'day_cutoff_time': '00:00'})
    ds.insert('store_cash_registers', {
        'id': REGISTER_ID, 'store_id': STORE_ID, 'code': 'R01',
        'device_id': 'POS-03', 'status': 'active', 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_A, 'code': 'I-A', 'name': '商品A',
                        'base_uom': UOM_ID, 'is_weighted': 0,
                        'is_returnable': 1, 'tenant_id': 1})
    ds.insert('item_listings', {'item_id': ITEM_A, 'location_id': STORE_ID,
                                'status': 'listed', 'tenant_id': 1})
    today = datetime.now().strftime('%Y-%m-%d')
    for code, default in (
            ('retail.cash_variance_threshold', '20'),
            ('retail.no_receipt_return_limit', '0'),
            ('retail.refund_tender_matrix',
             '{"no_receipt": ["cash", "stored_value"]}'),
            ('retail.allow_offline_return', 'false'),
            ('retail.return.cross_store', 'false')):
        ds.insert('control_parameter_defs', {
            'code': code, 'name': code, 'domain': 'sales',
            'value_type': 'string', 'default_value': default,
            'description': code, 'status': 'active', 'tenant_id': 1,
            'created_at': today})
    monkeypatch.setattr(retail_posting, '_issue_service',
                        lambda data_source: _NoopIssueService(data_source))
    yield {'ds': ds, 'conn': conn, 'business_date': today}
    conn.close()


def test_retail_full_flow_open_shift_to_day_close_with_return(env):
    ds = env['ds']
    business_date = env['business_date']
    shifts = StoreShiftService(ds)
    drawers = CashDrawerService(ds)
    txns = RetailTransactionService(ds)
    returns = RetailReturnService(ds)
    day_close = StoreDayCloseService(ds)

    # 1) 开班 + 备用金声明 + 开钱箱
    shift = shifts.open_shift({
        'store_id': STORE_ID, 'register_id': REGISTER_ID,
        'opened_by_employee_id': EMPLOYEE_ID, 'business_date': business_date})
    shift_id = shift['id']
    shifts.add_declaration(shift_id, {
        'type': 'start_amount', 'amount': 500,
        'declared_by_employee_id': EMPLOYEE_ID})
    drawer = drawers.open_session({'shift_id': shift_id})
    assert drawer['opening_float'] == 500.0

    # 2) 交易提交 + 库存过账（现金 10）
    now_text = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    receipt = txns.submit({
        'store_id': STORE_ID, 'register_id': REGISTER_ID, 'shift_id': shift_id,
        'device_id': 'POS-03', 'local_seq': 1001, 'receipt_no': 'E2E-0001',
        'occurred_at': now_text, 'business_date': business_date,
        'operated_by_employee_id': EMPLOYEE_ID,
        'lines': [{'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
                   'quantity': '1', 'unit_price': '10.00',
                   'price_source': 'rate_table'}],
        'payments': [{'line_no': 1, 'tender_type': 'cash',
                      'amount': '10.00'}],
    })
    txn_id = receipt['transaction_id']
    txns.post(txn_id)
    assert txns.require_transaction(txn_id)['posting_state'] == 'posted'

    # 3) 退货建单 + 过账（原路退现金 10、restock 落回库草稿单）
    original_line = txns.list_lines(txn_id)[0]
    created = returns.create_return({
        'store_id': STORE_ID, 'register_id': REGISTER_ID, 'shift_id': shift_id,
        'device_id': 'POS-03', 'local_seq': 1002, 'business_date': business_date,
        'occurred_at': now_text, 'operated_by_employee_id': EMPLOYEE_ID,
        'original_transaction_id': txn_id, 'return_type': 'customer',
        'refund_tender_mode': 'same_as_original',
        'lines': [{'original_line_id': original_line['id'],
                   'item_id': ITEM_A, 'uom_id': UOM_ID, 'quantity': 1,
                   'reason_code': 'quality',
                   'inventory_disposition': 'restock'}],
    })
    assert created['approval_required'] is False
    posted = returns.post_return(created['return_id'], {})
    assert posted['status'] == 'posted'
    receipt_doc = ds.query(
        "SELECT id, status FROM deliveries WHERE doc_type='retail_return' "
        "AND source_doc_id = ?", [created['return_id']])
    assert len(receipt_doc) == 1 and receipt_doc[0]['status'] == 'draft'
    assert ds.query('SELECT COUNT(*) AS n FROM delivery_lines')[0]['n'] == 1

    # 4) 盲关 + 关钱箱（现金净额 = +10 -10 = 0 → 实点 500）
    shifts.blind_close_shift(shift_id)
    closed_drawer = drawers.close_session(
        drawer['id'], {'closing_count': 500.0})
    assert closed_drawer['status'] == 'closed'
    assert closed_drawer['expected_cash'] == pytest.approx(500.0)

    # 5) 现金盘点声明 + 关门
    shifts.add_declaration(shift_id, {
        'type': 'tender_declaration', 'tender_type': 'cash', 'amount': 500,
        'declared_by_employee_id': EMPLOYEE_ID, 'note': '盲关后补录'})
    closed_shift = shifts.close_shift(shift_id)
    assert closed_shift['status'] == 'closed'

    # 6) 日结：取建 → 重算 → 关账
    day = day_close.ensure_day_close(
        STORE_ID, business_date, actor='tester')
    snapshot = day_close.reconcile(day['id'], actor='tester')
    assert snapshot['status'] in ('balanced', 'open')
    closed_day = day_close.close(
        day['id'], {'closed_by_employee_id': EMPLOYEE_ID}, actor='tester')
    assert closed_day['status'] == 'closed'
    payments = day_close.payment_detail(day['id'], 'cash')
    assert payments is not None


def test_retail_return_reverse_failure_rollback_and_success(env):
    """D-R100：冲正库存域冲突整体回滚（409 稳定码）+ 领域可取消时成功冲正。"""
    ds = env['ds']
    business_date = env['business_date']
    shifts = StoreShiftService(ds)
    txns = RetailTransactionService(ds)
    returns = RetailReturnService(ds)

    shift = shifts.open_shift({
        'store_id': STORE_ID, 'register_id': REGISTER_ID,
        'opened_by_employee_id': EMPLOYEE_ID, 'business_date': business_date})
    now_text = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    receipt = txns.submit({
        'store_id': STORE_ID, 'register_id': REGISTER_ID,
        'shift_id': shift['id'], 'device_id': 'POS-03', 'local_seq': 2001,
        'receipt_no': 'E2E-REV-0001', 'occurred_at': now_text,
        'business_date': business_date,
        'operated_by_employee_id': EMPLOYEE_ID,
        'lines': [{'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
                   'quantity': '1', 'unit_price': '10.00',
                   'price_source': 'rate_table'}],
        'payments': [{'line_no': 1, 'tender_type': 'cash',
                      'amount': '10.00'}],
    })
    txn_id = receipt['transaction_id']
    txns.post(txn_id)
    original_line = txns.list_lines(txn_id)[0]
    created = returns.create_return({
        'store_id': STORE_ID, 'register_id': REGISTER_ID,
        'shift_id': shift['id'], 'device_id': 'POS-03', 'local_seq': 2002,
        'business_date': business_date, 'occurred_at': now_text,
        'operated_by_employee_id': EMPLOYEE_ID,
        'original_transaction_id': txn_id, 'return_type': 'customer',
        'refund_tender_mode': 'same_as_original',
        'lines': [{'original_line_id': original_line['id'],
                   'item_id': ITEM_A, 'uom_id': UOM_ID, 'quantity': 1,
                   'reason_code': 'quality',
                   'inventory_disposition': 'restock'}],
    })
    returns.post_return(created['return_id'], {})
    return_id = created['return_id']
    delivery = ds.query(
        "SELECT id FROM deliveries WHERE doc_type = 'retail_return'")[0]

    # 回库单已 posted（库存域不可否）⇒ 冲正整体回滚
    ds.update('deliveries', delivery['id'], {'status': 'posted'})
    with pytest.raises(RetailError) as caught:
        returns.reverse_return(return_id, {'reason': '冲突验证'})
    assert caught.value.code == 'RETAIL_RETURN_STOCK_DOC_ALREADY_POSTED'
    assert returns.require_return(return_id)['status'] == 'posted'
    assert ds.query(
        'SELECT COUNT(*) AS n FROM retail_returns '
        'WHERE reversal_of_return_id = ?', [return_id])[0]['n'] == 0

    # 恢复草稿 ⇒ 领域取消回库单成功，原单 reversed、冲正单 posted
    ds.update('deliveries', delivery['id'], {'status': 'draft'})
    reversed_doc = returns.reverse_return(return_id, {'reason': '正常冲正'})
    assert reversed_doc.get('resumed', False) is False
    assert reversed_doc['status'] == 'posted'
    assert reversed_doc['original_status'] == 'reversed'
    assert returns.require_return(return_id)['status'] == 'reversed'
    doc_after = ds.query('SELECT status FROM deliveries WHERE id = ?',
                         [delivery['id']])[0]
    assert doc_after['status'] in ('cancelled', 'draft')
