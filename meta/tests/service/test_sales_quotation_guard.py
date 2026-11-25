# -*- coding: utf-8 -*-
"""销售报价单守卫 / 拦截器验收（P0）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §3.1 / §3.2 字段 · §5 状态机与有效期 · §8 R-SQ 不变量

覆盖:
  · 默认有效期：valid_to = quote_date + 30（控制参数可覆盖），valid_from 留空
  · R-SQ-1 头类型 scope / R-SQ-2 单号不可改 / R-SQ-3 离开 draft 关键字段锁
  · R-SQ-4 有效期区间
  · R-SQ-6 数量 > 0、无物料描述必填、文本行豁免
  · R-SQ-7 提交 / 接受有效期；惰性过期只作用于 submitted，accepted 永不过期
  · R-SQ-8 审批未通过 / 未定价不能接受
  · R-SQ-12 accepted 起行禁止增删改
  · R-SQ-13 仅 draft 可删
  · R-SQ-17 审批已通过不能撤回
  · items.item_type → 行类型映射 + 头类型 default_type_id 兜底
  · aggregate_pricing_status / next_line_no
  · 拦截器把 SalesQuotationGuardError 映射成 ValidationFailedError
"""

import os
import sqlite3
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.sales_quotation_guard_interceptor import (
    SalesQuotationGuardInterceptor,
)
from meta.services.sales_quotation_guard_service import (
    SalesQuotationGuardError,
    SalesQuotationGuardService,
)
from meta.tests.inventory_test_doubles import MemDS

QUOTE_DDL = """
CREATE TABLE sales_quotations (
    id INTEGER PRIMARY KEY,
    quote_no TEXT,
    document_type_id INTEGER,
    quote_date TEXT,
    valid_from TEXT,
    valid_to TEXT,
    status TEXT,
    approval_status TEXT,
    customer_account_id INTEGER,
    currency_id INTEGER,
    org_id INTEGER,
    sales_org_id INTEGER,
    exchange_rate REAL,
    pricing_status TEXT,
    revision_no INTEGER,
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    updated_at TEXT
)
"""

LINE_DDL = """
CREATE TABLE sales_quotation_lines (
    id INTEGER PRIMARY KEY,
    quote_id INTEGER,
    line_no TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    description TEXT,
    qty REAL,
    uom_id INTEGER,
    unit_price REAL,
    price_source TEXT,
    tax_amount REAL,
    net_amount REAL,
    gross_amount REAL,
    status TEXT
)
"""

TYPE_DDL = """
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    line_category TEXT,
    default_type_id INTEGER,
    status TEXT
)
"""

ITEM_DDL = 'CREATE TABLE items (id INTEGER PRIMARY KEY, item_type TEXT)'

PARAM_DDL = (
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT, '
    'name TEXT, domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT, '
    'description TEXT, status TEXT, created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY, '
    'control_parameter_id INTEGER, org_id INTEGER, document_type_id INTEGER, '
    'line_type_id INTEGER, item_group_id INTEGER, specificity_rank INTEGER, '
    'value TEXT, status TEXT, description TEXT, created_at TEXT)',
)

TODAY = '2026-11-17'


class _DS(MemDS):
    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _build(validity_days=None, qty_required=True):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.execute(QUOTE_DDL)
    conn.execute(LINE_DDL)
    conn.execute(TYPE_DDL)
    conn.execute(ITEM_DDL)
    for ddl in PARAM_DDL:
        conn.execute(ddl)

    # 头类型 100/101，行类型 200/201/202，头 100 默认物料行 200
    conn.executemany(
        'INSERT INTO type_definitions (id, code, name, scope_bo, level, '
        'document_category, line_category, default_type_id, status) '
        "VALUES (?, ?, ?, 'sales_quotation', ?, 'standard', ?, ?, 'active')",
        [
            (100, 'SQ_STD', '标准报价', 'header', None, 200),
            (101, 'SQ_SVC', '服务报价', 'header', None, 201),
            (200, 'SQL_STD', '标准行', 'line', 'material', None),
            (201, 'SQL_SVC', '服务行', 'line', 'service', None),
            (202, 'SQL_TXT', '文本行', 'line', 'text', None),
        ])
    conn.executemany(
        'INSERT INTO items (id, item_type) VALUES (?, ?)',
        [(1, 'goods'), (2, 'service')])
    if validity_days is not None:
        conn.execute(
            'INSERT INTO control_parameter_defs (id, code, name, domain, '
            'value_type, target_bo, default_value, status) '
            "VALUES (1, 'quote_default_validity_days', '默认有效期', 'sales', "
            "'int', 'sales_quotation', ?, 'active')", [str(validity_days)])
    if not qty_required:
        conn.execute(
            'INSERT INTO control_parameter_defs (id, code, name, domain, '
            'value_type, target_bo, default_value, status) '
            "VALUES (2, 'qty_required', '数量必填', 'sales', 'bool', "
            "'sales_quotation', '0', 'active')")
    ds = _DS(conn)
    return conn, ds


def _insert_quote(conn, quote_id=1, status='draft', valid_to='2026-12-17',
                  approval_status='not_required', pricing_status='pending',
                  quote_date='2026-11-17', valid_from=None):
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, document_type_id, '
        'quote_date, valid_from, valid_to, status, approval_status, '
        'customer_account_id, currency_id, org_id, sales_org_id, exchange_rate, '
        'pricing_status, revision_no, net_amount, tax_amount, gross_amount) '
        'VALUES (?, ?, 100, ?, ?, ?, ?, ?, 500, 1, 1, 1, 1, ?, 1, 0, 0, 0)',
        [quote_id, 'SQ-202611-%05d' % quote_id, quote_date, valid_from,
         valid_to, status, approval_status, pricing_status])


def _insert_line(conn, line_id=11, quote_id=1, line_type_id=200, item_id=1,
                 qty=2, unit_price=None, price_source=None, line_no='10',
                 description=None, status='open'):
    conn.execute(
        'INSERT INTO sales_quotation_lines (id, quote_id, line_no, line_type_id, '
        'item_id, description, qty, uom_id, unit_price, price_source, '
        'net_amount, tax_amount, gross_amount, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 3, ?, ?, 0, 0, 0, ?)',
        [line_id, quote_id, line_no, line_type_id, item_id, description, qty,
         unit_price, price_source, status])


def _guard(ds):
    return SalesQuotationGuardService(ds, today=TODAY)


# ---------------------------------------------------------------------------
# 默认值
# ---------------------------------------------------------------------------

def test_header_defaults_uses_30_days_and_keeps_valid_from_blank():
    _conn, ds = _build()
    guard = _guard(ds)
    data = guard.header_defaults({
        'quote_date': '2026-11-17', 'document_type_id': 100, 'org_id': 1,
        'customer_account_id': 500, 'currency_id': 1, 'sales_org_id': 1,
    })
    assert data['valid_to'] == '2026-12-17'
    assert 'valid_from' not in data or data.get('valid_from') in (None, '')
    assert data['status'] == 'draft'
    assert data['pricing_status'] == 'pending'
    assert data['revision_no'] == 1


def test_header_defaults_respects_control_parameter():
    _conn, ds = _build(validity_days=15)
    guard = _guard(ds)
    data = guard.header_defaults({
        'quote_date': '2026-11-17', 'document_type_id': 100, 'org_id': 1,
        'customer_account_id': 500, 'currency_id': 1, 'sales_org_id': 1,
    })
    assert data['valid_to'] == '2026-12-02'


def test_header_defaults_keeps_explicit_valid_to():
    _conn, ds = _build()
    guard = _guard(ds)
    data = guard.header_defaults({
        'quote_date': '2026-11-17', 'valid_to': '2026-11-30',
        'document_type_id': 100, 'org_id': 1, 'customer_account_id': 500,
        'currency_id': 1, 'sales_org_id': 1,
    })
    assert data['valid_to'] == '2026-11-30'


# ---------------------------------------------------------------------------
# 抬头校验
# ---------------------------------------------------------------------------

def test_header_type_scope_is_checked():
    conn, ds = _build()
    conn.execute(
        'INSERT INTO type_definitions (id, code, name, scope_bo, level, '
        "status) VALUES (900, 'SO_STD', '订单类型', 'sales_order', 'header', 'active')")
    _insert_quote(conn)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'document_type_id': 900})
    assert exc.value.rule == 'SQ_ERR_DOCUMENT_TYPE_SCOPE'


def test_quote_no_is_immutable_after_create():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'quote_no': 'SQ-HACKED'}, old=old)
    assert exc.value.rule == 'SQ_ERR_QUOTE_NO_IMMUTABLE'


def test_valid_range_must_be_ordered():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({
            'valid_from': '2026-12-01', 'valid_to': '2026-11-30'})
    assert exc.value.rule == 'SQ_ERR_VALID_RANGE'


def test_fields_locked_after_leaving_draft():
    conn, ds = _build()
    _insert_quote(conn, status='submitted')
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'currency_id': 2}, old=old)
    assert exc.value.rule == 'SQ_ERR_FIELD_LOCKED'


def test_submit_rejects_expired_quote():
    conn, ds = _build()
    _insert_quote(conn, status='draft', valid_to='2026-11-16')
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'submitted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_QUOTE_EXPIRED'


def test_lazy_expiry_only_applies_to_submitted():
    conn, ds = _build()
    _insert_quote(conn, quote_id=1, status='submitted', valid_to='2026-11-16')
    _insert_quote(conn, quote_id=2, status='accepted', valid_to='2026-11-16')
    _insert_quote(conn, quote_id=3, status='submitted', valid_to='2026-12-01')
    guard = _guard(ds)

    assert guard.expire_if_stale(1) is True
    assert guard.load_quote(1)['status'] == 'expired'

    assert guard.expire_if_stale(2) is False
    assert guard.load_quote(2)['status'] == 'accepted'

    assert guard.expire_if_stale(3) is False
    assert guard.load_quote(3)['status'] == 'submitted'

    assert guard.expire_stale() == 0  # 1 已处理


def test_accept_requires_approval_and_prices():
    conn, ds = _build()
    _insert_quote(conn, status='submitted', approval_status='pending',
                  valid_to='2026-12-01')
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'accepted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_APPROVAL_REQUIRED'

    conn.execute("UPDATE sales_quotations SET approval_status='approved' WHERE id=1")
    _insert_line(conn, unit_price=None, price_source=None)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'accepted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_PRICE_MISSING'

    conn.execute("UPDATE sales_quotation_lines SET unit_price=9.9, "
                 "price_source='manual' WHERE id=11")
    assert guard.validate_header_write({'status': 'accepted'}, old=old)
    assert guard.aggregate_pricing_status(1) == 'manual'


def test_accept_rejects_expired_quote():
    conn, ds = _build()
    _insert_quote(conn, status='submitted', approval_status='approved',
                  valid_to='2026-11-16')
    _insert_line(conn, unit_price=9.9, price_source='rate_table')
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'accepted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_QUOTE_EXPIRED'


def test_withdraw_blocked_when_approval_approved():
    conn, ds = _build()
    _insert_quote(conn, status='submitted', approval_status='approved',
                  valid_to='2026-12-01')
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'draft'}, old=old)
    assert exc.value.rule == 'SQ_ERR_WITHDRAW_APPROVED'


def test_withdraw_allowed_when_pending():
    conn, ds = _build()
    _insert_quote(conn, status='submitted', approval_status='pending',
                  valid_to='2026-12-01')
    guard = _guard(ds)
    old = guard.load_quote(1)
    assert guard.validate_header_write({'status': 'draft'}, old=old)


def test_delete_requires_draft():
    conn, ds = _build()
    _insert_quote(conn, status='submitted', valid_to='2026-12-01')
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_delete(1)
    assert exc.value.rule == 'SQ_ERR_DELETE_NON_DRAFT'


# ---------------------------------------------------------------------------
# 行校验 / 类型推导
# ---------------------------------------------------------------------------

def test_line_type_from_item_type_goods_and_service():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    assert guard.resolve_line_type({'quote_id': 1, 'item_id': 1}) == 200
    assert guard.resolve_line_type({'quote_id': 1, 'item_id': 2}) == 201
    assert guard.resolve_line_type({'quote_id': 1, 'item_id': None}) == 200


def test_line_type_explicit_is_kept():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    assert guard.resolve_line_type(
        {'quote_id': 1, 'item_id': 1, 'line_type_id': 232}) == 232


def test_line_qty_must_be_positive():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_line_write({'quote_id': 1, 'line_type_id': 200,
                                   'item_id': 1, 'qty': 0})
    assert exc.value.rule == 'SQ_ERR_QTY_LE_ZERO'


def test_line_without_item_requires_description():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_line_write({'quote_id': 1, 'line_type_id': 202,
                                   'item_id': None, 'qty': 1})
    assert exc.value.rule == 'SQ_ERR_DESCRIPTION_REQUIRED'


def test_text_line_qty_exempt():
    conn, ds = _build(qty_required=True)
    _insert_quote(conn)
    guard = _guard(ds)
    result = guard.validate_line_write({
        'quote_id': 1, 'line_type_id': 202, 'item_id': None,
        'description': '本报价含安装服务', 'qty': 0})
    assert result['qty'] == 0


def test_line_defaults_text_line_qty_filled():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    data = guard.line_defaults({
        'quote_id': 1, 'line_type_id': 202, 'item_id': None,
        'description': '备注'})
    assert data['qty'] == 1
    assert data['status'] == 'open'
    assert data['price_transfer_mode'] == 'carry'


def test_service_period_must_be_ordered():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_line_write({
            'quote_id': 1, 'line_type_id': 201, 'item_id': 2, 'qty': 1,
            'service_start_date': '2026-12-01',
            'service_end_date': '2026-11-01'})
    assert exc.value.rule == 'SQ_ERR_SERVICE_PERIOD'


def test_lines_locked_after_accept():
    conn, ds = _build()
    _insert_quote(conn, status='accepted', approval_status='approved',
                  valid_to='2026-12-01')
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_line_write({'quote_id': 1, 'line_type_id': 200,
                                   'item_id': 1, 'qty': 1})
    assert exc.value.rule == 'SQ_ERR_LINE_LOCKED'


def test_line_type_scope_is_checked():
    conn, ds = _build()
    conn.execute(
        'INSERT INTO type_definitions (id, code, name, scope_bo, level, '
        "line_category, status) VALUES (900, 'SOL_STD', '订单行', "
        "'sales_order', 'line', 'material', 'active')")
    _insert_quote(conn)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_line_write({'quote_id': 1, 'line_type_id': 900,
                                   'item_id': 1, 'qty': 1})
    assert exc.value.rule == 'SQ_ERR_LINE_TYPE_SCOPE'


def test_next_line_no_increments_by_ten():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    assert guard.next_line_no(1) == '10'
    _insert_line(conn, line_id=11, line_no='10')
    _insert_line(conn, line_id=12, line_no='20')
    assert guard.next_line_no(1) == '30'


def test_aggregate_pricing_status_matrix():
    conn, ds = _build()
    _insert_quote(conn)
    guard = _guard(ds)
    assert guard.aggregate_pricing_status(1) == 'determined'  # 无必定价行

    _insert_line(conn, line_id=11, unit_price=None, price_source=None)
    assert guard.aggregate_pricing_status(1) == 'pending'

    conn.execute("UPDATE sales_quotation_lines SET unit_price=1, "
                 "price_source='rate_table' WHERE id=11")
    assert guard.aggregate_pricing_status(1) == 'determined'

    conn.execute("UPDATE sales_quotation_lines SET price_source='manual' WHERE id=11")
    assert guard.aggregate_pricing_status(1) == 'manual'

    _insert_line(conn, line_id=12, line_no='20', item_id=None,
                 line_type_id=202, qty=1, description='文本行')
    assert guard.aggregate_pricing_status(1) == 'manual'  # 文本行不计入


# ---------------------------------------------------------------------------
# 拦截器映射
# ---------------------------------------------------------------------------

class _Ctx:
    def __init__(self, ds, action='crud_create', params=None, old_data=None,
                 object_id=None):
        self.meta_object = SimpleNamespace(id='sales_quotation')
        self.action = action
        self.data_source = ds
        self.params = dict(params or {})
        self.old_data = old_data
        self.object_id = object_id
        self.extra = {}
        self.result = SimpleNamespace(data={}, success=True)


def test_interceptor_maps_guard_error_to_validation_error():
    _conn, ds = _build()
    interceptor = SalesQuotationGuardInterceptor()
    ctx = _Ctx(ds, params={
        'document_type_id': 100, 'quote_date': '2026-11-17',
        'valid_to': '2026-11-01', 'customer_account_id': 500,
        'currency_id': 1, 'org_id': 1, 'sales_org_id': 1})
    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(ctx)
    details = exc.value.details if hasattr(exc.value, 'details') else []
    assert details and details[0]['rule'] == 'SQ_ERR_VALID_RANGE'


def test_interceptor_fills_valid_to_on_create():
    _conn, ds = _build()
    interceptor = SalesQuotationGuardInterceptor()
    ctx = _Ctx(ds, params={
        'document_type_id': 100, 'quote_date': '2026-11-17',
        'customer_account_id': 500, 'currency_id': 1, 'org_id': 1,
        'sales_org_id': 1})
    interceptor.before_action(ctx)
    assert ctx.params['valid_to'] == '2026-12-17'
    assert ctx.params['status'] == 'draft'
