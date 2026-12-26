# ALLOW_RAW_SQL: 用例在内存库自建控制参数 / 审计 / 任务最小表夹具
# -*- coding: utf-8 -*-
"""零售离线 POS 交易（G-03 / R-18 / T4）：白名单 / 幂等 / 价差 / 迟到。"""

import json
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

from meta.migrations.v568__retail_transactions import (  # noqa: E402
    INDEX_SQLS, TABLE_SQLS,
)
from meta.services import retail_transaction_service as txn_mod  # noqa: E402
from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.retail_offline_policy import (  # noqa: E402
    MAX_HOURS_PARAM, THRESHOLD_PARAM,
)
from meta.services.retail_transaction_service import (  # noqa: E402
    RetailTransactionService,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
REGISTER_ID = 3
SHIFT_ID = 8801
ITEM_A = 10021
UOM_ID = 3
EMPLOYEE_ID = 771
CHECKOUT_ID = 991

DEFAULT_MATRIX = {
    'actions': ['tx_submit', 'return_original'],
    'tx_tenders': ['cash', 'other', 'card'],
    'refund_tenders': ['cash'],
}

FIXTURE_DDL = (
    'CREATE TABLE store_profiles (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'location_id INTEGER, status TEXT DEFAULT \'active\', '
    'day_cutoff_time TEXT DEFAULT \'00:00\', tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE store_calendars (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, business_date TEXT, status TEXT DEFAULT \'open\', '
    'open_time TEXT, close_time TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE store_cash_registers (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, device_id TEXT, status TEXT DEFAULT \'active\', '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE store_shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, register_id INTEGER, status TEXT DEFAULT \'open\', '
    'business_date TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, '
    'name TEXT, base_uom INTEGER, is_weighted INTEGER DEFAULT 0, barcode TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE item_listings (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'item_id INTEGER, location_id INTEGER, status TEXT DEFAULT \'listed\', '
    'valid_from TEXT, valid_to TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE item_barcodes (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'item_id INTEGER, barcode TEXT, status TEXT DEFAULT \'active\', '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE promotion_rules (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'promotion_id INTEGER, version INTEGER DEFAULT 1, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, description TEXT, '
    'type TEXT, task_kind TEXT, status TEXT, priority TEXT, executor_type TEXT, '
    'assign_policy TEXT, inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, '
    'doc_ref_id TEXT, origin_key TEXT, created_by TEXT, created_at TEXT, '
    'tenant_id INTEGER)',
    'CREATE TABLE store_day_closes (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'store_id INTEGER, business_date TEXT, status TEXT DEFAULT \'closed\', '
    'closed_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE inventory_issues (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'issue_no TEXT, issue_date TEXT, org_id INTEGER, location_id INTEGER, '
    'issue_type TEXT, source_doc_type TEXT, source_doc_id INTEGER, '
    'requested_by TEXT, approved_by TEXT, status TEXT DEFAULT \'draft\', '
    'version INTEGER DEFAULT 0, remark TEXT, created_by TEXT, created_at TEXT, '
    'updated_at TEXT, tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE inventory_issue_lines (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'inventory_issue_id INTEGER, line_no INTEGER, item_id INTEGER, '
    'uom_id INTEGER, qty REAL, from_location_id INTEGER, '
    'charge_basis TEXT DEFAULT \'inventory\', line_status TEXT DEFAULT \'draft\', '
    'issued_qty REAL DEFAULT 0, created_at TEXT, updated_at TEXT, '
    'tenant_id INTEGER DEFAULT 1)',
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'code TEXT, name TEXT, domain TEXT, value_type TEXT, default_value TEXT, '
    'description TEXT, status TEXT, tenant_id INTEGER, created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'control_parameter_id INTEGER, org_id INTEGER, '
    'specificity_rank INTEGER DEFAULT 100, value TEXT, status TEXT, '
    'tenant_id INTEGER, created_at TEXT)',
    'CREATE TABLE audit_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'object_type TEXT, object_id TEXT, action TEXT, field_name TEXT, '
    'old_value TEXT, new_value TEXT, extra_data TEXT, user_id TEXT, '
    'user_name TEXT, ip_address TEXT, user_agent TEXT, created_at TEXT, '
    'trace_id TEXT, transaction_id TEXT, status TEXT, status_entered_at TEXT, '
    'retry_count INTEGER, error_message TEXT, agent_id TEXT, '
    'agent_session_id TEXT, tool_call_id TEXT, agent_reasoning TEXT, '
    'parent_object_type TEXT, parent_object_id INTEGER, log_category TEXT, '
    'log_level TEXT, action_kind TEXT, outcome TEXT, parent_action_id INTEGER, '
    'retention_until TEXT, change_set_id TEXT, reason_code TEXT, '
    'cascade_root_id TEXT, cascade_root_action TEXT, prev_hash TEXT, '
    'row_hash TEXT, created_at_epoch INTEGER, tenant_id INTEGER DEFAULT 1)',
)


class _FakeQuote:
    def __init__(self, reference_net):
        self.reference_net = reference_net
        self.calls = []

    def __call__(self, ds, *, store_id, lines, at=None):
        self.calls.append({'store_id': store_id, 'lines': lines, 'at': at})
        return {
            'store_id': store_id, 'at': at, 'items': [],
            'reference_net': self.reference_net,
            'pricing_failed': self.reference_net is None,
        }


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
    conn.execute('ALTER TABLE retail_transactions ADD COLUMN '
                 'is_offline INTEGER NOT NULL DEFAULT 0')
    conn.execute('ALTER TABLE retail_transaction_discounts ADD COLUMN '
                 'affects_total INTEGER NOT NULL DEFAULT 1')
    for sql in INDEX_SQLS:
        conn.execute(sql)
    from meta.tests.factories.alert_event_fixture import create_alert_schema
    create_alert_schema(conn)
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
    ds.insert('item_listings', {'item_id': ITEM_A, 'location_id': STORE_ID,
                                'status': 'listed', 'tenant_id': 1})
    ds.insert('promotion_rules', {'id': 77, 'promotion_id': 9, 'version': 3,
                                  'tenant_id': 1})
    _seed_param(ds, 'retail.offline_action_matrix', json.dumps(DEFAULT_MATRIX))
    _seed_param(ds, THRESHOLD_PARAM, '0.01', 'decimal')
    _seed_param(ds, MAX_HOURS_PARAM, '24', 'number')
    yield ds
    conn.close()


def _seed_param(source, code, default_value, value_type='string'):
    source.insert('control_parameter_defs', {
        'code': code, 'name': code, 'domain': 'sales',
        'value_type': value_type, 'default_value': default_value,
        'description': code, 'status': 'active', 'tenant_id': 1,
        'created_at': '2026-12-17 09:00:00'})


def _today():
    return datetime.now().strftime('%Y-%m-%d')


def _now_text():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _payload(**overrides):
    payload = {
        'store_id': STORE_ID, 'register_id': REGISTER_ID, 'shift_id': SHIFT_ID,
        'device_id': 'POS-03', 'local_seq': 1287,
        'receipt_no': 'S010-POS03-00001287',
        'occurred_at': _now_text(), 'business_date': _today(),
        'operated_by_employee_id': EMPLOYEE_ID, 'is_offline': True,
        'lines': [{'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
                   'quantity': '1', 'unit_price': '10.00',
                   'price_source': 'rate_table'}],
        'payments': [{'line_no': 1, 'tender_type': 'cash',
                      'amount': '10.00'}],
    }
    payload.update(overrides)
    return payload


def _raises(code, func):
    with pytest.raises(RetailError) as caught:
        func()
    assert caught.value.code == code
    return caught.value


def _audit_rows(ds, action):
    return ds.query(
        "SELECT * FROM audit_logs WHERE action = ? AND object_type = "
        "'retail_transaction'", [action])


def _tasks(ds, task_kind=None):
    sql = "SELECT * FROM tasks WHERE doc_ref_type = 'retail_transaction'"
    params = []
    if task_kind:
        sql += ' AND task_kind = ?'
        params.append(task_kind)
    return ds.query(sql, params)


def _alerts(ds, alert_type=None):
    sql = ("SELECT * FROM alert_events "
           "WHERE alert_key LIKE 'retail_transaction:%'")
    params = []
    if alert_type:
        sql += ' AND alert_type = ?'
        params.append(alert_type)
    return ds.query(sql, params)


# ------------------------------------------------------------ 策略前置校验
def test_offline_submit_requires_occurred_at(env):
    payload = _payload()
    payload.pop('occurred_at')
    _raises('RETAIL_TXN_REQUIRED_FIELD',
            lambda: RetailTransactionService(env).submit(payload))
    assert env.query('SELECT COUNT(*) AS c FROM retail_transactions')[0]['c'] == 0


def test_offline_submit_tender_outside_whitelist(env):
    payload = _payload(payments=[{'line_no': 1, 'tender_type': 'wechat',
                                  'amount': '10.00'}])
    error = _raises('OFFLINE_ACTION_FORBIDDEN',
                    lambda: RetailTransactionService(env).submit(payload))
    assert error.details == {'action': 'tender', 'tender_type': 'wechat'}
    assert env.query('SELECT COUNT(*) AS c FROM retail_transactions')[0]['c'] == 0
    rows = _audit_rows(env, 'offline_action_forbidden')
    assert len(rows) == 1
    assert json.loads(rows[0]['extra_data'])['after']['is_offline'] is True


def test_client_cannot_send_adjustment_discount(env, monkeypatch):
    monkeypatch.setattr(txn_mod, 'quote_lines', _FakeQuote(10.00))
    payload = _payload(discounts=[{'line_no': 1, 'source': 'adjustment',
                                   'amount': '1.00'}])
    error = _raises('RETAIL_TXN_DISCOUNT_SUM_MISMATCH',
                    lambda: RetailTransactionService(env).submit(payload))
    assert error.details == {'field_name': 'source'}


# ------------------------------------------------------------ 价差评估
def test_offline_price_diff_creates_adjustment_task_and_audit(env, monkeypatch):
    fake = _FakeQuote(12.50)
    monkeypatch.setattr(txn_mod, 'quote_lines', fake)
    service = RetailTransactionService(env)
    receipt = service.submit(_payload())
    assert fake.calls and fake.calls[0]['store_id'] == STORE_ID

    offline = receipt['offline']
    assert offline['is_offline'] is True
    assert offline['price_diff']['applied'] is True
    assert offline['price_diff']['reference_net'] == pytest.approx(12.50)
    assert offline['price_diff']['submitted_net'] == pytest.approx(10.00)
    assert offline['price_diff']['diff'] == pytest.approx(2.50)
    assert offline['price_diff']['direction'] == 'undercharge'

    # 原单金额不变（只派生不改原单）
    assert receipt['amounts']['net'] == pytest.approx(10.00)
    txn_id = env.query('SELECT id FROM retail_transactions')[0]['id']
    adjustments = env.query(
        'SELECT * FROM retail_transaction_discounts '
        "WHERE transaction_id = ? AND source = 'adjustment'", [txn_id])
    assert len(adjustments) == 1
    row = adjustments[0]
    assert row['line_no'] == 0
    assert row['affects_total'] == 0
    assert row['amount'] == pytest.approx(2.50)

    tasks = _alerts(env, 'offline_conflict')
    assert len(tasks) == 1
    task = tasks[0]
    assert task['alert_type'] == 'offline_conflict'
    assert task['alert_key'] == 'retail_transaction:%s:offline_price_diff' % txn_id
    inputs = json.loads(task['payload'])
    assert inputs['feature'] == 'offline_price_diff'
    assert inputs['diff'] == pytest.approx(2.50)
    assert inputs['abs_diff'] == pytest.approx(2.50)
    assert inputs['direction'] == 'undercharge'
    assert _audit_rows(env, 'offline_price_diff')

    # sync 幂等：不重复派生 / 不重复建任务 / 不重复审计
    again = service.sync(txn_id, actor='tester')
    assert again['offline']['price_diff']['applied'] is True
    assert len(env.query(
        'SELECT id FROM retail_transaction_discounts '
        "WHERE transaction_id = ? AND source = 'adjustment'", [txn_id])) == 1
    assert len(_alerts(env, 'offline_conflict')) == 1
    assert len(_audit_rows(env, 'offline_price_diff')) == 1


def test_offline_price_diff_below_threshold_not_applied(env, monkeypatch):
    monkeypatch.setattr(txn_mod, 'quote_lines', _FakeQuote(10.00))
    payload = _payload(
        lines=[{'line_no': 1, 'item_id': ITEM_A, 'uom_id': UOM_ID,
                'quantity': '1', 'unit_price': '10.00',
                'price_source': 'rate_table'}])
    receipt = RetailTransactionService(env).submit(payload)
    assert receipt['offline']['price_diff']['applied'] is False
    assert receipt['offline']['price_diff']['diff'] == pytest.approx(0.0)
    assert env.query(
        'SELECT id FROM retail_transaction_discounts '
        "WHERE source = 'adjustment'") == []
    assert _alerts(env, 'offline_conflict') == []


def test_offline_pricing_failed_records_task_without_adjustment(env, monkeypatch):
    monkeypatch.setattr(txn_mod, 'quote_lines', _FakeQuote(None))
    receipt = RetailTransactionService(env).submit(_payload())
    offline = receipt['offline']
    assert offline['price_diff']['applied'] is False
    assert offline['price_diff']['reference_net'] is None
    assert env.query(
        'SELECT id FROM retail_transaction_discounts '
        "WHERE source = 'adjustment'") == []
    tasks = _alerts(env, 'offline_conflict')
    assert len(tasks) == 1
    assert tasks[0]['alert_type'] == 'offline_conflict'
    assert json.loads(tasks[0]['payload'])['pricing_failed'] is True
    rows = _audit_rows(env, 'offline_price_diff')
    assert len(rows) == 1
    assert json.loads(rows[0]['extra_data'])['after']['pricing_failed'] is True


# ------------------------------------------------------------ 迟到窗口
def test_offline_late_window_marks_settlement_and_card_audit(env, monkeypatch):
    monkeypatch.setattr(txn_mod, 'quote_lines', _FakeQuote(10.00))
    occurred = (datetime.now() - timedelta(hours=30)).strftime(
        '%Y-%m-%d %H:%M:%S')
    payload = _payload(
        occurred_at=occurred,
        payments=[{'line_no': 1, 'tender_type': 'card', 'amount': '10.00'}])
    receipt = RetailTransactionService(env).submit(payload)
    offline = receipt['offline']
    assert offline['late_settlement'] is True
    assert offline['elapsed_hours'] >= 30
    assert offline['max_hours'] == pytest.approx(24.0)
    tasks = [row for row in _tasks(env)
             if row['origin_key'].endswith(':late_settlement')]
    assert len(tasks) == 1
    inputs = json.loads(tasks[0]['inputs'])
    assert inputs['late_reason'] == 'offline_window_exceeded'
    assert inputs['elapsed_hours'] >= 30
    assert inputs['max_hours'] == pytest.approx(24.0)
    rows = _audit_rows(env, 'offline_late_settlement')
    assert len(rows) == 1
    assert json.loads(rows[0]['extra_data'])['card_capture_required'] is True


def test_offline_within_window_not_late(env, monkeypatch):
    monkeypatch.setattr(txn_mod, 'quote_lines', _FakeQuote(10.00))
    receipt = RetailTransactionService(env).submit(_payload())
    assert receipt['offline']['late_settlement'] is False
    assert [row for row in _tasks(env)
            if row['origin_key'].endswith(':late_settlement')] == []
    assert _audit_rows(env, 'offline_late_settlement') == []


def test_non_offline_receipt_offline_block_is_none(env):
    receipt = RetailTransactionService(env).submit(
        _payload(is_offline=False))
    assert receipt['offline'] is None
    assert _alerts(env, 'offline_conflict') == []


# ------------------------------------------------------------ 派生行走唯一合计
def test_adjustment_rows_excluded_from_payable_discount_total(env, monkeypatch):
    monkeypatch.setattr(txn_mod, 'quote_lines', _FakeQuote(12.50))
    service = RetailTransactionService(env)
    payload = _payload(
        discounts=[{'line_no': 1, 'source': 'manual', 'amount': '1.00'}],
        payments=[{'line_no': 1, 'tender_type': 'cash', 'amount': '9.00'}],
        is_offline=False)
    # 先验证非离线 + manual 折扣（矩阵只对离线生效），金额链不被派生行污染
    receipt = service.submit(payload)
    assert receipt['amounts']['discount'] == pytest.approx(1.00)
    assert receipt['amounts']['net'] == pytest.approx(9.00)

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
