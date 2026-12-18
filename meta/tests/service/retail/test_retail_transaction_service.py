# ALLOW_RAW_SQL: 用例在内存库自建 R4 四表与最小门店 / 商品 / 促销夹具
# -*- coding: utf-8 -*-
"""零售 R4：POS 交易服务（§12.7.9 B / D / F）。

覆盖 V1–V12、D-R46 幂等、D-R48 迟到、D-R50 作废窗口、D-R51 分摊尾差、
D-R43 过账失败隔离与 D-R52 在途可见。
"""

from datetime import datetime

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.migrations.v568__retail_transactions import (  # noqa: E402
    INDEX_SQLS, TABLE_SQLS,
)
from meta.services import retail_posting  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.retail_transaction_service import (  # noqa: E402
    RetailTransactionService, allocate,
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
RULE_ID = 77

FIXTURE_DDL = (
    """
    CREATE TABLE store_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        location_id INTEGER, status TEXT DEFAULT 'active',
        day_cutoff_time TEXT DEFAULT '00:00', tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_calendars (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        store_id INTEGER, business_date TEXT, status TEXT DEFAULT 'open',
        open_time TEXT, close_time TEXT, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_cash_registers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        store_id INTEGER, device_id TEXT, status TEXT DEFAULT 'active',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_shifts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        store_id INTEGER, register_id INTEGER, status TEXT DEFAULT 'open',
        business_date TEXT, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT, name TEXT, base_uom INTEGER,
        is_weighted INTEGER DEFAULT 0, barcode TEXT, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE item_listings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER, location_id INTEGER, status TEXT DEFAULT 'listed',
        valid_from TEXT, valid_to TEXT, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE item_barcodes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER, barcode TEXT, status TEXT DEFAULT 'active',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE promotion_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        promotion_id INTEGER, version INTEGER DEFAULT 1,
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE tasks (
        id TEXT PRIMARY KEY, title TEXT, description TEXT, type TEXT,
        status TEXT, priority TEXT, executor_type TEXT, assign_policy TEXT,
        inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, doc_ref_id TEXT,
        origin_key TEXT, created_by TEXT, created_at TEXT, tenant_id INTEGER
    )
    """,
    """
    CREATE TABLE store_day_closes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        store_id INTEGER, business_date TEXT, status TEXT DEFAULT 'closed',
        closed_at TEXT, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE inventory_issues (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        issue_no TEXT, issue_date TEXT, org_id INTEGER, location_id INTEGER,
        issue_type TEXT, source_doc_type TEXT, source_doc_id INTEGER,
        requested_by TEXT, approved_by TEXT, status TEXT DEFAULT 'draft',
        version INTEGER DEFAULT 0, remark TEXT, created_by TEXT,
        created_at TEXT, updated_at TEXT, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE inventory_issue_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        inventory_issue_id INTEGER, line_no INTEGER, item_id INTEGER,
        uom_id INTEGER, qty REAL, from_location_id INTEGER,
        charge_basis TEXT DEFAULT 'inventory', line_status TEXT DEFAULT 'draft',
        issued_qty REAL DEFAULT 0, created_at TEXT, updated_at TEXT,
        tenant_id INTEGER DEFAULT 1
    )
    """,
)


class FakeIssueService:
    """库存出库服务替身：只模拟状态推进，不触碰库存余额。"""

    def __init__(self, data_source, fail_on=None):
        self.ds = data_source
        self.fail_on = fail_on
        self.calls = []

    def _guard(self, stage):
        self.calls.append(stage)
        if self.fail_on == stage:
            raise RuntimeError('模拟出库失败：%s' % stage)

    def submit(self, issue_id, actor=None):
        self._guard('submit')
        self.ds.update('inventory_issues', issue_id, {
            'status': 'submitted', 'issue_no': 'ISS-%s' % issue_id})

    def approve(self, issue_id, actor=None):
        self._guard('approve')
        self.ds.update('inventory_issues', issue_id, {'status': 'approved'})

    def issue(self, issue_id, actor=None):
        self._guard('issue')
        self.ds.update('inventory_issues', issue_id, {'status': 'issued'})

    def reverse(self, issue_id, remark=None, actor=None):
        self._guard('reverse')
        self.ds.update('inventory_issues', issue_id, {'status': 'reversed'})

    def cancel(self, issue_id, remark=None, actor=None):
        self._guard('cancel')
        self.ds.update('inventory_issues', issue_id, {'status': 'cancelled'})
        return {'inventory_issue_id': issue_id, 'status': 'cancelled'}


@pytest.fixture
def env():
    conn = _p2_mem_conn()
    conn.execute(
        'CREATE TABLE locations (id INTEGER PRIMARY KEY, code TEXT, name TEXT, '
        'org_id INTEGER, warehouse_role TEXT, status TEXT, tenant_id INTEGER)')
    for ddl in FIXTURE_DDL:
        conn.execute(ddl)
    for sql in TABLE_SQLS:
        conn.execute(sql)
    # v598 增量列（离线补传标记 / 派生折扣是否计入应付合计）
    conn.execute('ALTER TABLE retail_transactions ADD COLUMN '
                 'is_offline INTEGER NOT NULL DEFAULT 0')
    conn.execute('ALTER TABLE retail_transaction_discounts ADD COLUMN '
                 'affects_total INTEGER NOT NULL DEFAULT 1')
    for sql in INDEX_SQLS:
        conn.execute(sql)
    ds = MemDataSource(conn)
    ds.insert('locations', {'id': STORE_ID, 'code': 'S010', 'name': '门店10',
                            'org_id': 1, 'warehouse_role': 'store',
                            'status': 'active', 'tenant_id': 1})
    ds.insert('store_profiles', {'id': 100, 'location_id': STORE_ID,
                                 'status': 'active', 'day_cutoff_time': '00:00',
                                 'tenant_id': 1})
    ds.insert('store_cash_registers', {'id': REGISTER_ID, 'store_id': STORE_ID,
                                       'device_id': 'POS-03', 'status': 'active',
                                       'tenant_id': 1})
    ds.insert('store_shifts', {'id': SHIFT_ID, 'store_id': STORE_ID,
                               'register_id': REGISTER_ID, 'status': 'open',
                               'business_date': _today(), 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_A, 'code': 'I-A', 'name': '商品A',
                        'base_uom': UOM_ID, 'is_weighted': 0, 'tenant_id': 1})
    ds.insert('items', {'id': ITEM_B, 'code': 'I-B', 'name': '称重商品B',
                        'base_uom': UOM_ID, 'is_weighted': 1,
                        'barcode': '6901234567890', 'tenant_id': 1})
    for item_id in (ITEM_A, ITEM_B):
        ds.insert('item_listings', {'item_id': item_id, 'location_id': STORE_ID,
                                    'status': 'listed', 'tenant_id': 1})
    ds.insert('item_barcodes', {'item_id': ITEM_B, 'barcode': '6901234567890',
                                'status': 'active', 'tenant_id': 1})
    ds.insert('promotion_rules', {'id': RULE_ID, 'promotion_id': 9,
                                  'version': 3, 'tenant_id': 1})
    yield ds
    conn.close()


def _today():
    return datetime.now().strftime('%Y-%m-%d')


def _now_text():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _payload(**overrides):
    payload = {
        'store_id': STORE_ID,
        'register_id': REGISTER_ID,
        'shift_id': SHIFT_ID,
        'device_id': 'POS-03',
        'local_seq': 1287,
        'receipt_no': 'S010-POS03-00001287',
        'occurred_at': _now_text(),
        'business_date': _today(),
        'operated_by_employee_id': EMPLOYEE_ID,
        'lines': [{
            'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
            'quantity': '1', 'unit_price': '10.00', 'price_source': 'rate_table',
        }],
        'payments': [{'line_no': 1, 'tender_type': 'cash', 'amount': '10.00'}],
    }
    payload.update(overrides)
    return payload


def _service(ds):
    return RetailTransactionService(ds)


def _raises(code, func):
    with pytest.raises(RetailError) as caught:
        func()
    assert caught.value.code == code
    return caught.value


# ------------------------------------------------------------------ V1 幂等
def test_submit_posts_and_writes_children(env):
    receipt = _service(env).submit(_payload())
    assert receipt['duplicate'] is False
    assert receipt['status'] == 'posted'
    assert receipt['posting_state'] == 'pending'
    assert receipt['amounts']['paid'] == pytest.approx(10.0)
    txn_id = receipt['transaction_id']
    assert len(_service(env).list_lines(txn_id)) == 1
    assert len(_service(env).list_payments(txn_id)) == 1
    assert env.query('SELECT COUNT(*) AS n FROM retail_transactions')[0]['n'] == 1


def test_replay_returns_original_transaction(env):
    service = _service(env)
    first = service.submit(_payload())
    second = service.submit(_payload())
    assert second['duplicate'] is True
    assert second['transaction_id'] == first['transaction_id']
    assert env.query('SELECT COUNT(*) AS n FROM retail_transactions')[0]['n'] == 1


def test_local_seq_conflict_returns_original_not_new(env):
    service = _service(env)
    first = service.submit(_payload())
    # 同幂等键、不同小票号：仍返回原单，不新建
    second = service.submit(_payload(receipt_no='S010-POS03-99999999'))
    assert second['transaction_id'] == first['transaction_id']
    assert second['transaction']['receipt_no'] == 'S010-POS03-00001287'
    assert env.query('SELECT COUNT(*) AS n FROM retail_transactions')[0]['n'] == 1


def test_submit_does_not_double_issue(env, monkeypatch):
    fake = FakeIssueService(env)
    monkeypatch.setattr(retail_posting, '_issue_service', lambda _ds: fake)
    service = _service(env)
    receipt = service.submit(_payload())
    # 提交只落交易事实，不自动过账
    assert fake.calls == []
    service.post(receipt['transaction_id'])
    service.post(receipt['transaction_id'])
    assert fake.calls == ['submit', 'approve', 'issue']
    assert env.query(
        'SELECT COUNT(*) AS n FROM inventory_issues')[0]['n'] == 1


# ------------------------------------------------------------------ V2 / V3
def test_store_closed_rejected(env):
    env.update('store_profiles', 100, {'status': 'suspended'})
    _raises('RETAIL_TXN_STORE_CLOSED', lambda: _service(env).submit(_payload()))


def test_shift_mismatch_rejected(env):
    env.insert('store_shifts', {'id': 9999, 'store_id': OTHER_STORE_ID,
                                'register_id': REGISTER_ID, 'status': 'open',
                                'business_date': _today(), 'tenant_id': 1})
    _raises('RETAIL_TXN_SHIFT_MISMATCH',
            lambda: _service(env).submit(_payload(shift_id=9999)))


def test_late_transaction_after_shift_close(env):
    env.update('store_shifts', SHIFT_ID, {'status': 'closed'})
    receipt = _service(env).submit(_payload())
    assert receipt['status'] == 'posted'
    assert receipt['settlement_posted'] is False
    assert env.query('SELECT COUNT(*) AS n FROM tasks '
                     "WHERE origin_key LIKE '%late_settlement'")[0]['n'] == 1


def test_business_date_warning_only(env):
    receipt = _service(env).submit(_payload(business_date='2026-01-01'))
    assert receipt['transaction']['business_date'] == _today()
    assert receipt['warnings'][0]['code'] == 'RETAIL_TXN_BUSINESS_DATE_OVERRIDDEN'


# ------------------------------------------------------------------ V5 / V6
def test_listing_invalid_rejected(env):
    env.update('item_listings', 1, {'status': 'delisted'})
    env.update('item_listings', 2, {'status': 'delisted'})
    _raises('RETAIL_TXN_LISTING_INVALID',
            lambda: _service(env).submit(_payload()))


def test_weighted_item_requires_barcode(env):
    payload = _payload(lines=[{
        'line_no': 1, 'item_id': ITEM_B, 'uom_id': UOM_ID,
        'quantity': '0.486', 'unit_price': '19.90',
        'price_source': 'rate_table'}])
    _raises('RETAIL_TXN_WEIGHTED_PLU_REQUIRED',
            lambda: _service(env).submit(payload))


def test_weighted_item_with_barcode_ok(env):
    payload = _payload(lines=[{
        'line_no': 1, 'item_id': ITEM_B, 'uom_id': UOM_ID,
        'quantity': '0.486', 'unit_price': '19.90',
        'barcode_used': '6901234567890', 'price_source': 'rate_table'}],
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '9.67'}])
    receipt = _service(env).submit(payload)
    assert receipt['amounts']['gross'] == pytest.approx(9.67)


def test_quantity_scale_rejected(env):
    payload = _payload(lines=[{
        'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': '1.2345', 'unit_price': '10.00',
        'price_source': 'rate_table'}])
    _raises('RETAIL_TXN_PRECISION_INVALID',
            lambda: _service(env).submit(payload))


# ------------------------------------------------------------------ V7 / V8
def test_line_amount_identity(env):
    payload = _payload(lines=[{
        'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': '1', 'unit_price': '10.00', 'line_gross': '9.00',
        'price_source': 'rate_table'}])
    _raises('RETAIL_TXN_AMOUNT_MISMATCH',
            lambda: _service(env).submit(payload))


def test_header_amount_identity(env):
    service = _service(env)
    header = {'gross_amount': '10', 'discount_amount': '0', 'net_amount': '9',
              'tax_amount': '0', 'rounding_amount': '0', 'paid_amount': '9',
              'change_amount': '0'}
    with pytest.raises(RetailError) as caught:
        service._assert_amounts(header, [], [], [])
    assert caught.value.code == 'RETAIL_TXN_AMOUNT_MISMATCH'


# ------------------------------------------------------------------ V9 / V10
def test_payment_sum_equals_paid_amount(env):
    payload = _payload(
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '9.00'}])
    _raises('RETAIL_TXN_PAYMENT_MISMATCH',
            lambda: _service(env).submit(payload))


def test_manual_price_requires_reason_and_approver(env):
    payload = _payload(lines=[{
        'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': '1', 'unit_price': '10.00', 'price_source': 'manual'}])
    _raises('RETAIL_TXN_MANUAL_PRICE_UNAPPROVED',
            lambda: _service(env).submit(payload))


def test_manual_price_with_reason_and_approver_ok(env):
    payload = _payload(lines=[{
        'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': '1', 'unit_price': '10.00', 'price_source': 'manual',
        'manual_price_reason': '临期折让',
        'approved_by_employee_id': EMPLOYEE_ID}])
    receipt = _service(env).submit(payload)
    assert receipt['transaction_id']


# -------------------------------------------------------------- V11 / D-R51
def test_discount_allocation_remainder_on_last_line(env):
    lines = [{
        'line_no': index, 'item_id': ITEM_A, 'uom_id': UOM_ID,
        'quantity': '1', 'unit_price': '0.01', 'price_source': 'rate_table',
    } for index in (1, 2, 3)]
    payload = _payload(
        lines=lines,
        discounts=[{'source': 'manual', 'amount': '0.01'}],
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '0.02'}])
    receipt = _service(env).submit(payload)
    txn_id = receipt['transaction_id']
    discounts = _service(env).list_discounts(txn_id)
    assert [row['source'] for row in discounts] == ['rounding']
    assert discounts[0]['line_no'] == 3
    assert discounts[0]['amount'] == pytest.approx(0.01)
    assert receipt['amounts']['discount'] == pytest.approx(0.01)
    assert sum(row['amount'] for row in discounts) == pytest.approx(0.01)


def test_allocate_is_exact():
    shares = allocate('1.00', ['1', '1', '1'])
    assert sum(shares) == pytest.approx(1.0)
    assert [float(value) for value in shares] == [0.33, 0.33, 0.34]


# ------------------------------------------------------------------ V12 / D-R45
def test_promotion_snapshot_not_reevaluated(env):
    payload = _payload(
        lines=[{
            'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
            'quantity': '1', 'unit_price': '10.00',
            'price_source': 'promotion',
            'promotion_hits': [{'rule_id': RULE_ID, 'rule_version': 3,
                                'tier_index': 1, 'amount': '1.00'}],
        }],
        discounts=[{'line_no': 1, 'source': 'promotion', 'amount': '1.00',
                    'rule_id': str(RULE_ID), 'rule_version': 3,
                    'promotion_id': 9}],
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '9.00'}])
    receipt = _service(env).submit(payload)
    line = _service(env).list_lines(receipt['transaction_id'])[0]
    assert line['unit_price'] == pytest.approx(10.0)
    assert line['discount_allocated'] == pytest.approx(1.0)


def test_promotion_snapshot_stale_rejected(env):
    payload = _payload(
        discounts=[{'line_no': 1, 'source': 'promotion', 'amount': '1.00',
                    'rule_id': str(RULE_ID), 'rule_version': 4}],
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '9.00'}])
    _raises('RETAIL_TXN_PROMOTION_SNAPSHOT_STALE',
            lambda: _service(env).submit(payload))


# ------------------------------------------------------- D-R50 / D-R43 / D-R52
def test_void_same_day_creates_reversal(env):
    service = _service(env)
    receipt = service.submit(_payload())
    result = service.void(receipt['transaction_id'])
    assert result['original']['status'] == 'voided'
    reversal = result['reversal']
    assert reversal['reversal_of_transaction_id'] == receipt['transaction_id']
    assert reversal['paid_amount'] == pytest.approx(-10.0)
    assert reversal['status'] == 'posted'
    payments = service.list_payments(reversal['id'])
    assert payments[0]['direction'] == 'out'


def test_concurrent_void_creates_single_reversal(env, monkeypatch):
    """D14-13：两个 void 同时通过前置检查 → 仅 1 条反向交易，后者返回 duplicate。"""
    service = _service(env)
    receipt = service.submit(_payload())
    transaction_id = receipt['transaction_id']
    original_assert = service._assert_void_window
    raced = []

    def _race_window(transaction):
        original_assert(transaction)
        if not raced:
            raced.append(True)
            # 模拟并发请求在本次前置检查通过后完成作废
            _service(env).void(transaction_id)

    monkeypatch.setattr(service, '_assert_void_window', _race_window)
    result = service.void(transaction_id)

    assert result['duplicate'] is True
    assert result['original']['status'] == 'voided'
    assert result['reversal']['reversal_of_transaction_id'] == transaction_id
    rows = env.query(
        'SELECT COUNT(*) AS n FROM retail_transactions '
        'WHERE reversal_of_transaction_id = ?', [transaction_id])
    assert rows[0]['n'] == 1, '并发作废不得生成第二条反向交易'


def test_void_after_day_close_rejected(env):
    service = _service(env)
    receipt = service.submit(_payload())
    env.insert('store_day_closes', {
        'store_id': STORE_ID, 'business_date': _today(), 'status': 'closed',
        'closed_at': _now_text(), 'tenant_id': 1})
    _raises('RETAIL_TXN_VOID_WINDOW_EXPIRED',
            lambda: service.void(receipt['transaction_id']))


def test_posted_transaction_is_immutable(env):
    service = _service(env)
    receipt = service.submit(_payload())
    before = service.require_transaction(receipt['transaction_id'])
    service.void(receipt['transaction_id'])
    after = service.require_transaction(receipt['transaction_id'])
    for field in ('gross_amount', 'discount_amount', 'net_amount',
                  'paid_amount', 'change_amount', 'receipt_no',
                  'occurred_at', 'submitted_at'):
        assert after[field] == before[field]
    assert after['status'] == 'voided'


def test_posting_failure_keeps_transaction_posted(env, monkeypatch):
    fake = FakeIssueService(env, fail_on='issue')
    monkeypatch.setattr(retail_posting, '_issue_service', lambda _ds: fake)
    service = _service(env)
    receipt = service.submit(_payload())
    after = service.post(receipt['transaction_id'])
    assert after['status'] == 'posted'
    assert after['posting_state'] == 'failed'
    assert after['transaction']['posting_error']
    assert env.query('SELECT COUNT(*) AS n FROM tasks '
                     "WHERE origin_key LIKE '%:post'")[0]['n'] == 1


@pytest.mark.parametrize('initial_status,expected_status,expected_stage', [
    ('draft', 'cancelled', 'cancel'),
    ('submitted', 'cancelled', 'cancel'),
    ('approved', 'cancelled', 'cancel'),
    ('issued', 'reversed', 'reverse'),
])
def test_void_cleans_stock_doc_by_status(
        env, monkeypatch, initial_status, expected_status, expected_stage):
    """D-R106：作废按出库单状态取消/红冲并回执 stock_docs。"""
    fake = FakeIssueService(env)
    monkeypatch.setattr(retail_posting, '_issue_service', lambda _ds: fake)
    service = _service(env)
    receipt = service.submit(_payload())
    issue_id = env.insert('inventory_issues', {
        'source_doc_type': 'retail_transaction',
        'source_doc_id': receipt['transaction_id'],
        'status': initial_status, 'tenant_id': 1})
    result = service.void(receipt['transaction_id'])
    assert fake.calls == [expected_stage]
    assert result['reversal']['posting_state'] == 'posted'
    expected_doc = {'doc_type': 'inventory_issue', 'doc_id': issue_id,
                    'status': expected_status}
    assert result['stock_docs'] == [expected_doc]
    rows = env.query('SELECT status FROM inventory_issues WHERE id = ?',
                     [issue_id])
    assert rows[0]['status'] == expected_status
    duplicate = service.void(receipt['transaction_id'])
    assert duplicate['duplicate'] is True
    assert duplicate['stock_docs'] == [expected_doc]


@pytest.mark.parametrize('initial_status,fail_stage', [
    ('draft', 'cancel'),
    ('submitted', 'cancel'),
    ('approved', 'cancel'),
    ('issued', 'reverse'),
])
def test_void_stock_doc_cleanup_failure_marks_reversal_failed(
        env, monkeypatch, initial_status, fail_stage):
    """D-R106：取消/红冲失败 → 冲正单 failed + posting_error + 任务。"""
    fake = FakeIssueService(env, fail_on=fail_stage)
    monkeypatch.setattr(retail_posting, '_issue_service', lambda _ds: fake)
    service = _service(env)
    receipt = service.submit(_payload())
    issue_id = env.insert('inventory_issues', {
        'source_doc_type': 'retail_transaction',
        'source_doc_id': receipt['transaction_id'],
        'status': initial_status, 'tenant_id': 1})
    result = service.void(receipt['transaction_id'])
    reversal = result['reversal']
    assert reversal['posting_state'] == 'failed'
    assert reversal['posting_error']
    assert result['stock_docs'] == [{
        'doc_type': 'inventory_issue', 'doc_id': issue_id,
        'status': initial_status}]
    rows = env.query('SELECT origin_key FROM tasks '
                     "WHERE origin_key LIKE '%:post'")
    assert rows[0]['origin_key'] == (
        'retail_transaction:%s:post' % reversal['id'])


def test_void_without_stock_doc_returns_empty_stock_docs(env):
    service = _service(env)
    receipt = service.submit(_payload())
    result = service.void(receipt['transaction_id'])
    assert result['stock_docs'] == []


def test_pending_posting_visible_for_shift_close(env):
    service = _service(env)
    receipt = service.submit(_payload())
    rows = env.query(
        "SELECT COUNT(*) AS n FROM retail_transactions "
        "WHERE shift_id = ? AND posting_state IN ('pending', 'failed')",
        [SHIFT_ID])
    assert rows[0]['n'] == 1
    assert receipt['posting_state'] == 'pending'

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
