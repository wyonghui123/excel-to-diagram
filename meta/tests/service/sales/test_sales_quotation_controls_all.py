# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走临时库
"""销售报价单守卫 / 拦截器 / P2 行为开关验收

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §3.1 / §3.2 字段 · §4.7 控制参数 · §5 状态机与有效期 · §6.1 成本 / 毛利
      §8 R-SQ 不变量 · OQ-9 接受凭证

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
  · quote_min_margin_percent：提交 / 接受前按行校验；无成本 / 未配置跳过；
    维度按组织 + 行类型命中
  · quote_accept_requires_proof：接受前必须存在 customer_acceptance 类别附件
  · 成本读 calc_result(result_semantic=cost)，按 document_type=sales_quotation 隔离
  · v300 迁移：customer_acceptance 码值种子 / 幂等 / 回滚
"""

import os
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.migrations import v300__sales_quotation_acceptance_category as v300
from meta.services.sales_order_pricing_service import SalesOrderPricingService
from meta.services.sales_quotation_guard_interceptor import (
    SalesQuotationGuardInterceptor,
)
from meta.services.sales_quotation_guard_service import (
    SalesQuotationGuardError,
    SalesQuotationGuardService,
)
from meta.services.sales_quotation_pricing_service import (
    SalesQuotationPricingService,
)
from meta.tests import test_db_support as _tds
from meta.tests.inventory_test_doubles import MemDS


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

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
    conn = _tds.new_compat_conn('sales_quote_controls.db')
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


# ===========================================================================
# P2 行为开关（原 test_sales_quotation_p2_controls.py）
# ===========================================================================

P2_SCHEMA = """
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
);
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
    net_amount REAL,
    tax_amount REAL,
    gross_amount REAL,
    status TEXT
);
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
);
CREATE TABLE items (id INTEGER PRIMARY KEY, item_type TEXT);
CREATE TABLE calc_results (
    id INTEGER PRIMARY KEY,
    document_type TEXT,
    document_id INTEGER,
    document_line_id INTEGER,
    result_semantic TEXT,
    amount REAL,
    sign TEXT DEFAULT '+',
    status TEXT DEFAULT 'active'
);
CREATE TABLE attachments (
    id INTEGER PRIMARY KEY,
    category TEXT,
    status TEXT DEFAULT 'active'
);
CREATE TABLE attachment_links (
    id INTEGER PRIMARY KEY,
    attachment_id INTEGER,
    target_type TEXT,
    target_id INTEGER,
    status TEXT DEFAULT 'active'
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY,
    code TEXT,
    name TEXT,
    domain TEXT,
    value_type TEXT,
    target_bo TEXT,
    default_value TEXT,
    description TEXT,
    status TEXT,
    created_at TEXT
);
CREATE TABLE control_parameter_values (
    id INTEGER PRIMARY KEY,
    control_parameter_id INTEGER,
    org_id INTEGER,
    document_type_id INTEGER,
    line_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER,
    value TEXT,
    status TEXT,
    description TEXT,
    created_at TEXT
);
"""


def _build_p2(margin=None, proof=None):
    conn = _tds.new_compat_conn('sales_quote_controls_p2.db')
    conn.executescript(P2_SCHEMA)
    conn.executemany(
        'INSERT INTO type_definitions (id, code, name, scope_bo, level, '
        'document_category, line_category, default_type_id, status) '
        "VALUES (?, ?, ?, 'sales_quotation', ?, 'standard', ?, ?, 'active')",
        [
            (100, 'SQ_STD', '标准报价', 'header', None, 200),
            (200, 'SQL_STD', '标准行', 'line', 'material', None),
            (201, 'SQL_SVC', '服务行', 'line', 'service', None),
            (202, 'SQL_TXT', '文本行', 'line', 'text', None),
        ])
    conn.execute("INSERT INTO items (id, item_type) VALUES (1, 'goods')")
    if margin is not None:
        conn.execute(
            'INSERT INTO control_parameter_defs (id, code, name, domain, '
            'value_type, target_bo, default_value, status) '
            "VALUES (1, 'quote_min_margin_percent', '最低毛利', 'sales', "
            "'decimal', 'sales_quotation', ?, 'active')", [str(margin)])
    if proof is not None:
        conn.execute(
            'INSERT INTO control_parameter_defs (id, code, name, domain, '
            'value_type, target_bo, default_value, status) '
            "VALUES (2, 'quote_accept_requires_proof', '接受凭证', 'sales', "
            "'bool', 'sales_quotation', ?, 'active')",
            ['1' if proof else '0'])
    return conn, _DS(conn)


def _quote_p2(conn, quote_id=1, status='draft', valid_to='2026-12-17',
              approval_status='not_required'):
    conn.execute(
        'INSERT INTO sales_quotations (id, quote_no, document_type_id, '
        'quote_date, valid_from, valid_to, status, approval_status, '
        'customer_account_id, currency_id, org_id, sales_org_id, exchange_rate, '
        'pricing_status, revision_no, net_amount, tax_amount, gross_amount) '
        'VALUES (?, ?, 100, ?, NULL, ?, ?, ?, 500, 1, 1, 1, 1, '
        "'determined', 1, 0, 0, 0)",
        [quote_id, 'SQ-202611-%05d' % quote_id, TODAY, valid_to, status,
         approval_status])


def _line_p2(conn, line_id=11, quote_id=1, line_type_id=200, item_id=1,
             qty=2, unit_price=100, line_no='10'):
    conn.execute(
        'INSERT INTO sales_quotation_lines (id, quote_id, line_no, '
        'line_type_id, item_id, description, qty, uom_id, unit_price, '
        'price_source, net_amount, tax_amount, gross_amount, status) '
        "VALUES (?, ?, ?, ?, ?, 'test', ?, 3, ?, 'manual', 0, 0, 0, 'open')",
        [line_id, quote_id, line_no, line_type_id, item_id, qty, unit_price])


def _cost(conn, line_id=11, amount=150, sign='+', document_type='sales_quotation',
          semantic='cost', quote_id=1):
    conn.execute(
        'INSERT INTO calc_results (document_type, document_id, document_line_id, '
        'result_semantic, amount, sign, status) VALUES (?, ?, ?, ?, ?, ?, '
        "'active')",
        [document_type, quote_id, line_id, semantic, amount, sign])


# ---------------------------------------------------------------------------
# 最低毛利
# ---------------------------------------------------------------------------

def test_margin_blocks_submit_when_below_minimum():
    conn, ds = _build_p2(margin=20)
    _quote_p2(conn, status='draft')
    _line_p2(conn, unit_price=100, qty=2)   # 收入 200
    _cost(conn, amount=170)              # 毛利 15%
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'submitted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_MARGIN_BELOW_MIN'


def test_margin_allows_submit_when_above_minimum():
    conn, ds = _build_p2(margin=20)
    _quote_p2(conn, status='draft')
    _line_p2(conn, unit_price=100, qty=2)
    _cost(conn, amount=150)              # 毛利 25%
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


def test_margin_skips_lines_without_cost():
    conn, ds = _build_p2(margin=20)
    _quote_p2(conn, status='draft')
    _line_p2(conn, unit_price=100, qty=2)
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


def test_margin_skips_when_parameter_absent():
    conn, ds = _build_p2()
    _quote_p2(conn, status='draft')
    _line_p2(conn, unit_price=100, qty=2)
    _cost(conn, amount=190)
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


def test_margin_dimension_by_line_type():
    conn, ds = _build_p2(margin='')         # 默认空 = 不校验
    # 服务行类型专属 30%
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, org_id, '
        'document_type_id, line_type_id, specificity_rank, value, status) '
        "VALUES (1, NULL, NULL, 201, 10, '30', 'active')")
    _quote_p2(conn, status='draft')
    _line_p2(conn, line_id=11, line_type_id=200, unit_price=100)   # 物料行不受限
    _line_p2(conn, line_id=12, line_type_id=201, unit_price=100, qty=1,
             line_no='20')                                          # 服务行受限
    _cost(conn, line_id=12, amount=80)                           # 毛利 20% < 30%
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'submitted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_MARGIN_BELOW_MIN'
    assert guard.min_margin_percent(old, 200) is None
    assert guard.min_margin_percent(old, 201) == 30.0


def test_margin_costs_are_isolated_by_document_type_and_sign():
    conn, ds = _build_p2(margin=20)
    _quote_p2(conn, status='draft')
    _line_p2(conn, unit_price=100, qty=2)
    _cost(conn, amount=170)
    _cost(conn, amount=100, document_type='sales_order')   # 订单成本不计入
    _cost(conn, amount=10, sign='-')                       # 冲减 10 → 160（20%）
    guard = _guard(ds)
    assert guard.line_costs(1) == {11: 160.0}
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


# ---------------------------------------------------------------------------
# 客户接受凭证
# ---------------------------------------------------------------------------

def test_accept_requires_proof_when_enabled():
    conn, ds = _build_p2(proof=True)
    _quote_p2(conn, status='submitted', approval_status='approved')
    _line_p2(conn, unit_price=100)
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'accepted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_ACCEPTANCE_PROOF_REQUIRED'


def test_accept_passes_with_customer_acceptance_attachment():
    conn, ds = _build_p2(proof=True)
    _quote_p2(conn, status='submitted', approval_status='approved')
    _line_p2(conn, unit_price=100)
    conn.execute("INSERT INTO attachments (id, category, status) "
                 "VALUES (1, 'customer_acceptance', 'active')")
    conn.execute(
        "INSERT INTO attachment_links (attachment_id, target_type, target_id, "
        "status) VALUES (1, 'sales_quotation', 1, 'active')")
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'accepted'}, old=guard.load_quote(1))


def test_accept_ignores_other_categories_and_orders():
    conn, ds = _build_p2(proof=True)
    _quote_p2(conn, status='submitted', approval_status='approved')
    _line_p2(conn, unit_price=100)
    conn.execute("INSERT INTO attachments (id, category, status) "
                 "VALUES (1, 'contract', 'active')")
    conn.execute("INSERT INTO attachments (id, category, status) "
                 "VALUES (2, 'customer_acceptance', 'active')")
    conn.execute(
        "INSERT INTO attachment_links (attachment_id, target_type, target_id, "
        "status) VALUES (1, 'sales_quotation', 1, 'active')")
    conn.execute(
        "INSERT INTO attachment_links (attachment_id, target_type, target_id, "
        "status) VALUES (2, 'sales_order', 1, 'active')")
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write(
            {'status': 'accepted'}, old=guard.load_quote(1))
    assert exc.value.rule == 'SQ_ERR_ACCEPTANCE_PROOF_REQUIRED'


def test_accept_skips_proof_when_disabled():
    conn, ds = _build_p2(proof=False)
    _quote_p2(conn, status='submitted', approval_status='approved')
    _line_p2(conn, unit_price=100)
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'accepted'}, old=guard.load_quote(1))


def test_accept_uses_stored_approval_not_client_payload():
    """同一次 update 自带 approval_status=approved 不能绕过审批。"""
    conn, ds = _build_p2()
    _quote_p2(conn, status='submitted', approval_status='pending')
    _line_p2(conn, unit_price=100)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write(
            {'status': 'accepted', 'approval_status': 'approved'},
            old=guard.load_quote(1))
    assert exc.value.rule == 'SQ_ERR_APPROVAL_REQUIRED'


def test_withdraw_uses_stored_approval_not_client_payload():
    conn, ds = _build_p2()
    _quote_p2(conn, status='submitted', approval_status='approved')
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write(
            {'status': 'draft', 'approval_status': 'not_required'},
            old=guard.load_quote(1))
    assert exc.value.rule == 'SQ_ERR_WITHDRAW_APPROVED'


def test_price_required_false_exempts_line_from_accept():
    conn, ds = _build_p2()
    conn.execute(
        'INSERT INTO control_parameter_defs (id, code, name, domain, '
        'value_type, target_bo, default_value, status) '
        "VALUES (9, 'price_required', '需定价', 'sales', 'bool', "
        "'sales_quotation', '1', 'active')")
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, line_type_id, '
        'specificity_rank, value, status) '
        "VALUES (9, 201, 10, '0', 'active')")
    _quote_p2(conn, status='submitted', approval_status='not_required')
    _line_p2(conn, line_id=12, line_type_id=201, unit_price=None, qty=1,
             line_no='20')
    guard = _guard(ds)
    assert guard.unpriced_lines(1) == []
    assert guard.validate_header_write(
        {'status': 'accepted'}, old=guard.load_quote(1))


def test_submit_blocks_unpriced_lines_but_exempts_text():
    conn, ds = _build_p2()
    _quote_p2(conn, status='draft')
    _line_p2(conn, line_id=11, unit_price=None)
    _line_p2(conn, line_id=12, line_type_id=202, unit_price=None, item_id=None,
             line_no='20')
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write(
            {'status': 'submitted'}, old=guard.load_quote(1))
    assert exc.value.rule == 'SQ_ERR_PRICE_MISSING'
    # 文本行本身不计入未定价
    assert [row['id'] for row in guard.unpriced_lines(1)] == [11]


# ---------------------------------------------------------------------------
# 取价宿主类型（成本回放按 sales_quotation 隔离）
# ---------------------------------------------------------------------------

def test_pricing_persists_quote_document_type():
    assert SalesOrderPricingService.DOCUMENT_TYPE == 'sales_order'
    assert SalesQuotationPricingService.DOCUMENT_TYPE == 'sales_quotation'


# ---------------------------------------------------------------------------
# v300 迁移
# ---------------------------------------------------------------------------

_ENUM_SCHEMA = """
CREATE TABLE enum_types (
    id TEXT PRIMARY KEY,
    name TEXT,
    category TEXT,
    mutability TEXT,
    description TEXT,
    created_at TEXT
);
CREATE TABLE enum_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id TEXT,
    code TEXT,
    name TEXT,
    sort_order INTEGER,
    is_system INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    created_at TEXT
);
"""


def _enum_db(tmp_path):
    conn = _tds.new_compat_conn('app.db', tmp_path=tmp_path)
    conn.executescript(_ENUM_SCHEMA)
    conn.execute("INSERT INTO enum_types (id, name) "
                 "VALUES ('attachment_category', '附件分类')")
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name, sort_order, "
        "is_system, is_active) VALUES "
        "('attachment_category', 'other', '其他', 70, 0, 1)")
    conn.commit()
    return conn


def _rows(conn, sql, params=()):
    return conn.execute(sql, list(params)).fetchall()


def test_v300_seeds_category_and_is_idempotent(tmp_path):
    conn = _enum_db(tmp_path)
    try:
        assert v300.migrate_conn(conn) is True
        conn.commit()
        assert v300.verify_conn(conn) is True
        assert v300.migrate_conn(conn) is True
        conn.commit()
        assert v300.verify_conn(conn) is True

        rows = _rows(
            conn, 'SELECT code, name, sort_order, is_active FROM enum_values '
            'WHERE enum_type_id = ? ORDER BY sort_order', ['attachment_category'])
        assert ('customer_acceptance', '客户接受凭证', 70, 1) in rows
        assert ('other', '其他', 80, 1) in rows
        assert len(rows) == 2

        assert v300.rollback_conn(conn) is True
        conn.commit()
        rows = _rows(
            conn, 'SELECT code, sort_order FROM enum_values '
            'WHERE enum_type_id = ?', ['attachment_category'])
        assert rows == [('other', 70)]
    finally:
        conn.close()
