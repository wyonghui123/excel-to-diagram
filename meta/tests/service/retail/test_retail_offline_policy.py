# ALLOW_RAW_SQL: 用例在内存库自建控制参数 / 审计最小表夹具
# -*- coding: utf-8 -*-
"""零售离线 POS 策略（G-03 / R-18 / T4）：矩阵 / 阈值 / 校验 / 下发视图。"""

import json
import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
pytestmark = pytest.mark.unit

from meta.services.retail_common import RetailError  # noqa: E402
from meta.services.retail_offline_policy import (  # noqa: E402
    ALLOW_RETURN_PARAM, MATRIX_PARAM, MAX_HOURS_PARAM, THRESHOLD_PARAM,
    assert_return, assert_transaction, load_matrix, max_hours, policy_view,
    price_diff_threshold,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402

STORE_ID = 10
OTHER_STORE_ID = 11

FIXTURE_DDL = (
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY '
    'AUTOINCREMENT, code TEXT, name TEXT, domain TEXT, value_type TEXT, '
    'default_value TEXT, description TEXT, status TEXT, tenant_id INTEGER, '
    'created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY '
    'AUTOINCREMENT, control_parameter_id INTEGER, org_id INTEGER, '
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

DEFAULT_MATRIX = {
    'actions': ['tx_submit', 'return_original'],
    'tx_tenders': ['cash', 'other', 'card'],
    'refund_tenders': ['cash'],
}


@pytest.fixture
def ds():
    conn = _p2_mem_conn()
    for ddl in FIXTURE_DDL:
        conn.execute(ddl)
    source = MemDataSource(conn)
    yield source
    conn.close()


def _seed_param(source, code, default_value, value_type='string'):
    source.insert('control_parameter_defs', {
        'code': code, 'name': code, 'domain': 'sales',
        'value_type': value_type, 'default_value': default_value,
        'description': code, 'status': 'active', 'tenant_id': 1,
        'created_at': '2026-12-17 09:00:00'})


def _seed_matrix(source, matrix=None, **overrides):
    raw = dict(DEFAULT_MATRIX if matrix is None else matrix)
    raw.update(overrides)
    _seed_param(source, MATRIX_PARAM, json.dumps(raw))


def _payload(**overrides):
    payload = {
        'store_id': STORE_ID,
        'device_id': 'POS-03',
        'register_id': 3,
        'local_seq': 1287,
        'receipt_no': 'S010-POS03-00001287',
        'occurred_at': '2026-12-17 09:00:00',
        'operated_by_employee_id': 771,
        'lines': [{'line_no': 1, 'item_id': 10021, 'quantity': '1',
                   'unit_price': '10.00', 'price_source': 'rate_table'}],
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


def _audit_rows(source, action='offline_action_forbidden'):
    return source.query(
        'SELECT * FROM audit_logs WHERE action = ?', [action])


# ------------------------------------------------------------ 矩阵读取
def test_default_matrix_loaded_from_parameter_seed(ds):
    _seed_matrix(ds)
    assert load_matrix(ds) == DEFAULT_MATRIX


def test_missing_or_invalid_matrix_fails_closed(ds):
    assert load_matrix(ds) == {'actions': [], 'tx_tenders': [],
                               'refund_tenders': []}
    _seed_param(ds, MATRIX_PARAM, '{bad json')
    assert load_matrix(ds) == {'actions': [], 'tx_tenders': [],
                               'refund_tenders': []}
    _seed_param(ds, MATRIX_PARAM, '["not-object"]')
    assert load_matrix(ds) == {'actions': [], 'tx_tenders': [],
                               'refund_tenders': []}


def test_missing_key_or_non_list_dimension_is_empty(ds):
    _seed_param(ds, MATRIX_PARAM, json.dumps(
        {'actions': 'tx_submit', 'tx_tenders': ['cash', 5]}))
    assert load_matrix(ds) == {'actions': [], 'tx_tenders': ['cash'],
                               'refund_tenders': []}


def test_threshold_and_hours_missing_or_invalid_are_zero(ds):
    assert max_hours(ds) == 0.0
    assert price_diff_threshold(ds) == 0
    _seed_param(ds, MAX_HOURS_PARAM, '-3', 'number')
    _seed_param(ds, THRESHOLD_PARAM, 'abc', 'decimal')
    assert max_hours(ds) == 0.0
    assert price_diff_threshold(ds) == 0
    _seed_param(ds, MAX_HOURS_PARAM, '24', 'number')
    _seed_param(ds, THRESHOLD_PARAM, '0.01', 'decimal')
    assert max_hours(ds) == 24.0
    assert float(price_diff_threshold(ds)) == pytest.approx(0.01)


def test_policy_view_keys_and_allow_flag(ds):
    _seed_matrix(ds)
    _seed_param(ds, MAX_HOURS_PARAM, '24', 'number')
    _seed_param(ds, THRESHOLD_PARAM, '0.01', 'decimal')
    _seed_param(ds, ALLOW_RETURN_PARAM, 'true', 'bool')
    view = policy_view(ds, STORE_ID)
    assert set(view) == {'allow_offline_return', 'action_matrix',
                         'price_diff_threshold', 'offline_max_hours'}
    assert view['allow_offline_return'] is True
    assert view['action_matrix'] == DEFAULT_MATRIX
    assert view['price_diff_threshold'] == pytest.approx(0.01)
    assert view['offline_max_hours'] == pytest.approx(24.0)


# ------------------------------------------------------------ 交易校验
def test_assert_transaction_requires_occurred_at(ds):
    _seed_matrix(ds)
    payload = _payload()
    payload.pop('occurred_at')
    _raises('RETAIL_TXN_REQUIRED_FIELD',
            lambda: assert_transaction(ds, payload, store_id=STORE_ID))


def test_assert_transaction_whitelist_tenders(ds):
    _seed_matrix(ds)
    assert_transaction(ds, _payload(), store_id=STORE_ID)
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_transaction(
            ds, _payload(payments=[{'line_no': 1, 'tender_type': 'wechat',
                                    'amount': '10.00'}]),
            store_id=STORE_ID))
    assert error.details['action'] == 'tender'
    assert error.details['tender_type'] == 'wechat'
    rows = _audit_rows(ds)
    assert len(rows) == 1
    extra = json.loads(rows[0]['extra_data'])
    assert extra['after']['action'] == 'tender'
    assert extra['after']['is_offline'] is True


def test_assert_transaction_price_override_and_manual_discount(ds):
    _seed_matrix(ds)
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_transaction(
            ds, _payload(lines=[{'line_no': 1, 'item_id': 10021,
                                 'quantity': '1', 'unit_price': '8.00',
                                 'price_source': 'manual'}]),
            store_id=STORE_ID))
    assert error.details['action'] == 'price_override'
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_transaction(
            ds, _payload(discounts=[{'line_no': 1, 'source': 'manual',
                                     'amount': '1.00'}]),
            store_id=STORE_ID))
    assert error.details['action'] == 'manual_discount'


def test_assert_transaction_matrix_outside_capability(ds):
    _seed_matrix(ds, actions=[])
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_transaction(ds, _payload(), store_id=STORE_ID))
    assert error.details['action'] == 'tx_submit'


# ------------------------------------------------------------ 退货校验
def test_assert_return_cross_store_no_receipt_price_adjust(ds):
    _seed_matrix(ds)
    assert_return(ds, _payload(original_transaction_id=1), store_id=STORE_ID,
                  original_transaction={'id': 1, 'store_id': STORE_ID})
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_return(
            ds, _payload(original_transaction_id=1), store_id=STORE_ID,
            original_transaction={'id': 1, 'store_id': OTHER_STORE_ID}))
    assert error.details['action'] == 'return_cross_store'
    # 无原单上下文在默认矩阵（无 return_no_receipt）下被白名单拒绝
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_return(ds, _payload(), store_id=STORE_ID))
    assert error.details['action'] == 'return_no_receipt'
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_return(
            ds, _payload(original_transaction_id=1,
                         return_type='price_adjust'), store_id=STORE_ID,
            original_transaction={'id': 1, 'store_id': STORE_ID}))
    assert error.details['action'] == 'return_price_adjust'
    # 白名单补齐后放行
    _seed_matrix(ds, actions=['return_original', 'return_no_receipt',
                              'return_cross_store', 'return_price_adjust'])
    assert_return(ds, _payload(), store_id=STORE_ID)
    assert_return(ds, _payload(original_transaction_id=1), store_id=STORE_ID,
                  original_transaction={'id': 1, 'store_id': OTHER_STORE_ID})
    assert_return(ds, _payload(original_transaction_id=1,
                               return_type='price_adjust'),
                  store_id=STORE_ID,
                  original_transaction={'id': 1, 'store_id': STORE_ID})


def test_assert_return_override_tender_whitelist(ds):
    _seed_matrix(ds, actions=['return_original', 'return_tender_override'])
    base = _payload(
        original_transaction_id=5, refund_tender_mode='override',
        payments=[{'tender_type': 'cash', 'amount': '10.00'}])
    assert_return(ds, base, store_id=STORE_ID,
                  original_transaction={'id': 5, 'store_id': STORE_ID})
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_return(
            ds, _payload(
                original_transaction_id=5, refund_tender_mode='override',
                payments=[{'tender_type': 'card', 'amount': '10.00'}]),
            store_id=STORE_ID,
            original_transaction={'id': 5, 'store_id': STORE_ID}))
    assert error.details['action'] == 'refund_tender'
    assert error.details['tender_type'] == 'card'
    # 未开 override 能力时先拒能力动作
    _seed_matrix(ds)
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_return(ds, base, store_id=STORE_ID,
                              original_transaction={'id': 5,
                                                    'store_id': STORE_ID}))
    assert error.details['action'] == 'return_tender_override'


def test_assert_return_capability_not_whitelisted(ds):
    _seed_matrix(ds, actions=['tx_submit'])
    error = _raises(
        'OFFLINE_ACTION_FORBIDDEN',
        lambda: assert_return(ds, _payload(), store_id=STORE_ID))
    assert error.details['action'] == 'return_original'


def test_forbidden_audit_has_unique_trace(ds):
    _seed_matrix(ds, actions=[])
    _raises('OFFLINE_ACTION_FORBIDDEN',
            lambda: assert_transaction(ds, _payload(), store_id=STORE_ID))
    _raises('OFFLINE_ACTION_FORBIDDEN',
            lambda: assert_return(ds, _payload(), store_id=STORE_ID))
    rows = _audit_rows(ds)
    assert len(rows) == 2
    assert {row['object_type'] for row in rows} == {
        'retail_transaction', 'retail_return'}

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
