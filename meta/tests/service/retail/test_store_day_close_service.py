# ALLOW_RAW_SQL: 用例在内存库自建 R6 两表（v570 DDL）与最小门店 / 班次 / 交易夹具
# -*- coding: utf-8 -*-
"""零售 R6：门店日结服务（§12.7.11 C–G / §12.7.12）。

覆盖：幂等建单、期望 / 声明口径、差异分类、差异任务、关账前置（班次 /
钱箱 / 声明 / 在途）、关账幂等、closed 终态、下钻与 diff_total 派生。
"""

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.migrations import v570__retail_day_close as v570  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.store_day_close_service import StoreDayCloseService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
SHIFT_ID = 500
BUSINESS_DATE = '2026-12-14'
EMPLOYEE_ID = 771
TXN_ID = 1

BASE_DDL = (
    """
    CREATE TABLE locations (
        id INTEGER PRIMARY KEY, code TEXT, name TEXT, warehouse_role TEXT,
        status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER,
        day_cutoff_time TEXT DEFAULT '06:00', status TEXT DEFAULT 'active',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_shifts (
        id INTEGER PRIMARY KEY, store_id INTEGER, register_id INTEGER,
        business_date TEXT, shift_no TEXT, status TEXT DEFAULT 'closed',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE store_shift_declarations (
        id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER, type TEXT,
        tender_type TEXT, amount REAL, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE cash_drawer_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, shift_id INTEGER,
        opening_float REAL DEFAULT 0, closing_count REAL,
        expected_cash REAL, status TEXT DEFAULT 'closed',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE retail_transactions (
        id INTEGER PRIMARY KEY, store_id INTEGER, shift_id INTEGER,
        business_date TEXT, receipt_no TEXT, status TEXT DEFAULT 'posted',
        posting_state TEXT DEFAULT 'posted', submitted_at TEXT,
        occurred_at TEXT,
        net_amount REAL DEFAULT 0, discount_amount REAL DEFAULT 0,
        rounding_amount REAL DEFAULT 0, tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE retail_payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, transaction_id INTEGER,
        line_no INTEGER, direction TEXT DEFAULT 'in', tender_type TEXT,
        amount REAL, external_ref TEXT, status TEXT DEFAULT 'registered',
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
    CREATE TABLE control_parameter_defs (
        id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
        default_value TEXT, status TEXT DEFAULT 'active',
        tenant_id INTEGER DEFAULT 1
    )
    """,
    """
    CREATE TABLE control_parameter_values (
        id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER,
        org_id INTEGER, specificity_rank INTEGER DEFAULT 100, value TEXT,
        status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
    )
    """,
)


def _build_env(shift_status='closed', drawer=True, card_declared=True,
               cash_in=1000.0, cash_opening=100.0, cash_closing=1100.0,
               card_in=300.0, card_declared_amount=300.0,
               posting_state='posted', voucher_declared=0.0):
    conn = _p2_mem_conn()
    for ddl in BASE_DDL:
        conn.execute(ddl)
    for statement in v570.TABLE_SQLS:
        conn.execute(statement)
    for statement in v570.INDEX_SQLS:
        conn.execute(statement)
    ds = MemDataSource(conn)

    ds.insert('locations', {'id': STORE_ID, 'code': 'S10', 'name': '门店10',
                            'warehouse_role': 'store', 'status': 'active',
                            'tenant_id': 1})
    ds.insert('store_profiles', {'id': 100, 'location_id': STORE_ID,
                                 'day_cutoff_time': '06:00',
                                 'status': 'active', 'tenant_id': 1})
    ds.insert('store_shifts', {'id': SHIFT_ID, 'store_id': STORE_ID,
                               'register_id': 1, 'business_date': BUSINESS_DATE,
                               'shift_no': '001', 'status': shift_status,
                               'tenant_id': 1})
    if drawer:
        ds.insert('cash_drawer_sessions', {
            'shift_id': SHIFT_ID, 'opening_float': cash_opening,
            'closing_count': cash_closing, 'expected_cash': cash_in,
            'status': 'closed', 'tenant_id': 1})
    if card_declared:
        ds.insert('store_shift_declarations', {
            'shift_id': SHIFT_ID, 'type': 'tender_declaration',
            'tender_type': 'card', 'amount': card_declared_amount,
            'tenant_id': 1})
    if voucher_declared:
        ds.insert('store_shift_declarations', {
            'shift_id': SHIFT_ID, 'type': 'tender_declaration',
            'tender_type': 'voucher', 'amount': voucher_declared,
            'tenant_id': 1})
    ds.insert('retail_transactions', {
        'id': TXN_ID, 'store_id': STORE_ID, 'shift_id': SHIFT_ID,
        'business_date': BUSINESS_DATE, 'receipt_no': 'R-1',
        'status': 'posted', 'posting_state': posting_state,
        'submitted_at': '2026-12-14 21:00:00',
        'net_amount': cash_in + card_in, 'discount_amount': 0,
        'rounding_amount': 0, 'tenant_id': 1})
    line_no = 0
    if cash_in:
        line_no += 1
        ds.insert('retail_payments', {
            'transaction_id': TXN_ID, 'line_no': line_no, 'direction': 'in',
            'tender_type': 'cash', 'amount': cash_in, 'status': 'registered',
            'tenant_id': 1})
    if card_in:
        line_no += 1
        ds.insert('retail_payments', {
            'transaction_id': TXN_ID, 'line_no': line_no, 'direction': 'in',
            'tender_type': 'card', 'amount': card_in, 'status': 'registered',
            'tenant_id': 1})
    ds.insert('control_parameter_defs', {
        'code': 'retail.cash_variance_threshold', 'name': '日结现金差异阈值',
        'default_value': '20', 'status': 'active', 'tenant_id': 1})
    return {'conn': conn, 'ds': ds}


@pytest.fixture
def env():
    context = _build_env()
    yield context
    context['conn'].close()


def _service(env):
    return StoreDayCloseService(env['ds'])


def _open(env, **kwargs):
    service = _service(env)
    day = service.ensure_day_close(STORE_ID, BUSINESS_DATE, actor='tester')
    return service, day


def _line(service, day_close_id, tender):
    for line in service.list_lines(day_close_id):
        if line.get('tender_type') == tender:
            return line
    return None


# --------------------------------------------------------------------- 建单
def test_ensure_day_close_is_idempotent(env):
    service, first = _open(env)
    second = service.ensure_day_close(STORE_ID, BUSINESS_DATE, actor='tester')
    assert first['id'] == second['id']
    rows = env['ds'].query('SELECT COUNT(*) AS n FROM store_day_closes')
    assert rows[0]['n'] == 1
    assert second['status'] == 'open'


# ------------------------------------------------------------ 期望 / 声明
def test_expected_equals_payment_sum_by_tender(env):
    service, day = _open(env)
    expected = service.expected_totals(STORE_ID, BUSINESS_DATE)
    rows = env['ds'].query(
        "SELECT tender_type, SUM(CASE WHEN direction='in' THEN amount "
        "ELSE -amount END) AS net FROM retail_payments "
        'GROUP BY tender_type')
    direct = {row['tender_type']: round(row['net'], 4) for row in rows}
    assert expected['cash'] == direct['cash']
    assert expected['card'] == direct['card']
    assert day['status'] == 'open'


def test_declared_cash_equals_drawer_variance(env):
    service, day = _open(env)
    declared = service.declared_totals(STORE_ID, BUSINESS_DATE)
    assert declared['cash'] == 1000.0
    assert declared['card'] == 300.0


def test_reconcile_balanced_writes_lines_and_header(env):
    service, day = _open(env)
    snapshot = service.reconcile(day['id'], actor='tester')
    assert snapshot['status'] == 'balanced'
    cash = _line(service, day['id'], 'cash')
    assert cash['expected_amount'] == 1000.0
    assert cash['declared_amount'] == 1000.0
    assert cash['diff_amount'] == 0.0
    assert cash['diff_type'] == 'none'
    header = service.require_day_close(day['id'])
    assert header['transaction_count'] == 1
    assert header['sales_net_amount'] == 1300.0
    assert header['refund_amount'] == 0.0


# --------------------------------------------------------------------- 差异
def test_variance_creates_tasks_without_touching_payments(env):
    env = _build_env(cash_closing=1060.0)
    try:
        service, day = _open(env)
        before = env['ds'].query(
            'SELECT id, amount FROM retail_payments ORDER BY id')
        snapshot = service.reconcile(day['id'], actor='tester')
        assert snapshot['status'] == 'diff_pending'
        cash = _line(service, day['id'], 'cash')
        assert cash['diff_amount'] == -40.0
        assert cash['diff_type'] == 'shortage'
        tasks = env['ds'].query(
            "SELECT origin_key FROM tasks WHERE doc_ref_type='store_day_close'")
        assert {row['origin_key'] for row in tasks} == {
            'store_day_close:%s:variance:cash' % day['id']}
        after = env['ds'].query(
            'SELECT id, amount FROM retail_payments ORDER BY id')
        assert before == after
    finally:
        env['conn'].close()


def test_classifies_tender_mismatch(env):
    env = _build_env(cash_closing=1110.0, card_declared_amount=290.0)
    try:
        service, day = _open(env)
        service.reconcile(day['id'], actor='tester')
        assert _line(service, day['id'], 'cash')['diff_type'] == \
            'tender_mismatch'
        assert _line(service, day['id'], 'card')['diff_type'] == \
            'tender_mismatch'
    finally:
        env['conn'].close()


def test_declared_only_tender_is_overage(env):
    env = _build_env(voucher_declared=50.0)
    try:
        service, day = _open(env)
        service.reconcile(day['id'], actor='tester')
        voucher = _line(service, day['id'], 'voucher')
        assert voucher is not None
        assert voucher['expected_amount'] == 0.0
        assert voucher['declared_amount'] == 50.0
        assert voucher['diff_type'] == 'overage'
    finally:
        env['conn'].close()


def test_tender_type_extensible(env):
    """D-R70：新增 DB 枚举 tender（如 stored_value）后日结行仍可落库。"""
    env['ds'].insert('retail_payments', {
        'transaction_id': TXN_ID, 'line_no': 3, 'direction': 'in',
        'tender_type': 'stored_value', 'amount': 25.0,
        'status': 'registered', 'tenant_id': 1})
    env['ds'].insert('store_shift_declarations', {
        'shift_id': SHIFT_ID, 'type': 'tender_declaration',
        'tender_type': 'stored_value', 'amount': 25.0, 'tenant_id': 1})
    service, day = _open(env)
    snapshot = service.reconcile(day['id'], actor='tester')
    line = _line(service, day['id'], 'stored_value')
    assert line is not None
    assert line['expected_amount'] == 25.0
    assert line['declared_amount'] == 25.0
    assert line['diff_type'] == 'none'
    assert snapshot['status'] == 'balanced'


def test_diff_total_is_computed_not_stored(env):
    service, day = _open(env)
    assert 'diff_total' not in env['ds'].get_table_columns('store_day_closes')
    snapshot = service.reconcile(day['id'], actor='tester')
    assert snapshot['diff_total'] == 0.0


# --------------------------------------------------------------------- 关账
def test_requires_all_shifts_closed(env):
    env = _build_env(shift_status='blind_closed')
    try:
        service, day = _open(env)
        with pytest.raises(RetailError) as excinfo:
            service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
        assert excinfo.value.code == 'RETAIL_DAY_CLOSE_SHIFT_OPEN'
    finally:
        env['conn'].close()


def test_requires_drawer_session(env):
    env = _build_env(drawer=False)
    try:
        service, day = _open(env)
        with pytest.raises(RetailError) as excinfo:
            service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
        assert excinfo.value.code == 'RETAIL_DAY_CLOSE_DRAWER_MISSING'
    finally:
        env['conn'].close()


def test_requires_declaration(env):
    env = _build_env(card_declared=False)
    try:
        service, day = _open(env)
        with pytest.raises(RetailError) as excinfo:
            service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
        assert excinfo.value.code == 'RETAIL_DAY_CLOSE_DECLARATION_MISSING'
    finally:
        env['conn'].close()


def test_blocks_pending_posting_and_creates_task(env):
    env = _build_env(posting_state='pending')
    try:
        service, day = _open(env)
        with pytest.raises(RetailError) as excinfo:
            service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
        assert excinfo.value.code == 'RETAIL_DAY_CLOSE_TXN_IN_TRANSIT'
        rows = env['ds'].query(
            "SELECT origin_key FROM tasks WHERE doc_ref_type='store_day_close'")
        assert {row['origin_key'] for row in rows} == {
            'store_day_close:%s:in_transit' % day['id']}
    finally:
        env['conn'].close()


def test_close_is_idempotent(env):
    service, day = _open(env)
    service.reconcile(day['id'], actor='tester')
    first = service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
    assert first['status'] == 'closed'
    assert first['duplicate'] is False
    second = service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                           actor='tester')
    assert second['duplicate'] is True
    assert second['status'] == 'closed'
    tasks = env['ds'].query('SELECT COUNT(*) AS n FROM tasks')
    assert tasks[0]['n'] == 0


def test_reconcile_after_close_is_rejected(env):
    service, day = _open(env)
    service.reconcile(day['id'], actor='tester')
    service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                  actor='tester')
    with pytest.raises(RetailError) as excinfo:
        service.reconcile(day['id'], actor='tester')
    assert excinfo.value.code == 'RETAIL_DAY_CLOSE_LOCKED'


def test_variance_must_be_approved_before_close(env):
    env = _build_env(cash_closing=960.0)
    try:
        service, day = _open(env)
        service.reconcile(day['id'], actor='tester')
        with pytest.raises(RetailError) as excinfo:
            service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
        assert excinfo.value.code == 'RETAIL_DAY_CLOSE_VARIANCE_UNAPPROVED'
        line = _line(service, day['id'], 'cash')
        env['ds'].update('store_day_close_lines', line['id'],
                         {'diff_reason': '现金短款'})
        with pytest.raises(RetailError):
            service.close(day['id'], {'closed_by_employee_id': EMPLOYEE_ID},
                          actor='tester')
        task = env['ds'].query(
            "SELECT id FROM tasks WHERE origin_key=?",
            ['store_day_close:%s:variance:cash' % day['id']])[0]
        env['ds'].update('tasks', task['id'], {'status': 'done'})
        receipt = service.close(day['id'],
                                {'closed_by_employee_id': EMPLOYEE_ID},
                                actor='tester')
        assert receipt['status'] == 'closed'
        assert receipt['variance_task_ids']
    finally:
        env['conn'].close()


# --------------------------------------------------------------------- 下钻
def test_drilldown_by_tender_returns_payment_ids(env):
    service, day = _open(env)
    detail = service.payment_detail(day['id'], 'cash')
    assert detail['payment_ids'] == [1]
    assert all(row['tender_type'] == 'cash' for row in detail['payments'])
    assert detail['refund_payment_ids'] == []


def test_snapshot_reports_blockers_and_late_count(env):
    service, day = _open(env)
    snapshot = service.reconcile(day['id'], actor='tester')
    assert snapshot['blockers']['open_shift_count'] == 0
    assert snapshot['blockers']['in_transit_transaction_count'] == 0
    assert snapshot['late_transaction_count'] == 0

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
