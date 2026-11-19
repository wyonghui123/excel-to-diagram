# -*- coding: utf-8 -*-
"""销售报价 P2 行为开关验收

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §4.7 控制参数 · §6.1 成本 / 毛利 · OQ-9 接受凭证

覆盖:
  · quote_min_margin_percent：提交 / 接受前按行校验；无成本 / 未配置跳过；
    维度按组织 + 行类型命中
  · quote_accept_requires_proof：接受前必须存在 customer_acceptance 类别附件
  · 成本读 calc_result(result_semantic=cost)，按 document_type=sales_quotation 隔离
  · v300 迁移：customer_acceptance 码值种子 / 幂等 / 回滚
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.migrations import v300__sales_quotation_acceptance_category as v300
from meta.services.sales_quotation_guard_service import (
    SalesQuotationGuardError,
    SalesQuotationGuardService,
)
from meta.services.sales_quotation_pricing_service import (
    SalesQuotationPricingService,
)
from meta.services.sales_order_pricing_service import SalesOrderPricingService
from meta.tests.inventory_test_doubles import MemDS

TODAY = '2026-11-17'

SCHEMA = """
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


class _DS(MemDS):
    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _build(margin=None, proof=None):
    conn = sqlite3.connect(':memory:', isolation_level=None)
    conn.executescript(SCHEMA)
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


def _quote(conn, quote_id=1, status='draft', valid_to='2026-12-17',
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


def _line(conn, line_id=11, quote_id=1, line_type_id=200, item_id=1,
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


def _guard(ds):
    return SalesQuotationGuardService(ds, today=TODAY)


# ---------------------------------------------------------------------------
# 最低毛利
# ---------------------------------------------------------------------------

def test_margin_blocks_submit_when_below_minimum():
    conn, ds = _build(margin=20)
    _quote(conn, status='draft')
    _line(conn, unit_price=100, qty=2)   # 收入 200
    _cost(conn, amount=170)              # 毛利 15%
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'submitted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_MARGIN_BELOW_MIN'


def test_margin_allows_submit_when_above_minimum():
    conn, ds = _build(margin=20)
    _quote(conn, status='draft')
    _line(conn, unit_price=100, qty=2)
    _cost(conn, amount=150)              # 毛利 25%
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


def test_margin_skips_lines_without_cost():
    conn, ds = _build(margin=20)
    _quote(conn, status='draft')
    _line(conn, unit_price=100, qty=2)
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


def test_margin_skips_when_parameter_absent():
    conn, ds = _build()
    _quote(conn, status='draft')
    _line(conn, unit_price=100, qty=2)
    _cost(conn, amount=190)
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'submitted'}, old=guard.load_quote(1))


def test_margin_dimension_by_line_type():
    conn, ds = _build(margin='')         # 默认空 = 不校验
    # 服务行类型专属 30%
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, org_id, '
        'document_type_id, line_type_id, specificity_rank, value, status) '
        "VALUES (1, NULL, NULL, 201, 10, '30', 'active')")
    _quote(conn, status='draft')
    _line(conn, line_id=11, line_type_id=200, unit_price=100)   # 物料行不受限
    _line(conn, line_id=12, line_type_id=201, unit_price=100, qty=1,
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
    conn, ds = _build(margin=20)
    _quote(conn, status='draft')
    _line(conn, unit_price=100, qty=2)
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
    conn, ds = _build(proof=True)
    _quote(conn, status='submitted', approval_status='approved')
    _line(conn, unit_price=100)
    guard = _guard(ds)
    old = guard.load_quote(1)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write({'status': 'accepted'}, old=old)
    assert exc.value.rule == 'SQ_ERR_ACCEPTANCE_PROOF_REQUIRED'


def test_accept_passes_with_customer_acceptance_attachment():
    conn, ds = _build(proof=True)
    _quote(conn, status='submitted', approval_status='approved')
    _line(conn, unit_price=100)
    conn.execute("INSERT INTO attachments (id, category, status) "
                 "VALUES (1, 'customer_acceptance', 'active')")
    conn.execute(
        "INSERT INTO attachment_links (attachment_id, target_type, target_id, "
        "status) VALUES (1, 'sales_quotation', 1, 'active')")
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'accepted'}, old=guard.load_quote(1))


def test_accept_ignores_other_categories_and_orders():
    conn, ds = _build(proof=True)
    _quote(conn, status='submitted', approval_status='approved')
    _line(conn, unit_price=100)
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
    conn, ds = _build(proof=False)
    _quote(conn, status='submitted', approval_status='approved')
    _line(conn, unit_price=100)
    guard = _guard(ds)
    assert guard.validate_header_write(
        {'status': 'accepted'}, old=guard.load_quote(1))


def test_accept_uses_stored_approval_not_client_payload():
    """同一次 update 自带 approval_status=approved 不能绕过审批。"""
    conn, ds = _build()
    _quote(conn, status='submitted', approval_status='pending')
    _line(conn, unit_price=100)
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write(
            {'status': 'accepted', 'approval_status': 'approved'},
            old=guard.load_quote(1))
    assert exc.value.rule == 'SQ_ERR_APPROVAL_REQUIRED'


def test_withdraw_uses_stored_approval_not_client_payload():
    conn, ds = _build()
    _quote(conn, status='submitted', approval_status='approved')
    guard = _guard(ds)
    with pytest.raises(SalesQuotationGuardError) as exc:
        guard.validate_header_write(
            {'status': 'draft', 'approval_status': 'not_required'},
            old=guard.load_quote(1))
    assert exc.value.rule == 'SQ_ERR_WITHDRAW_APPROVED'


def test_price_required_false_exempts_line_from_accept():
    conn, ds = _build()
    conn.execute(
        'INSERT INTO control_parameter_defs (id, code, name, domain, '
        'value_type, target_bo, default_value, status) '
        "VALUES (9, 'price_required', '需定价', 'sales', 'bool', "
        "'sales_quotation', '1', 'active')")
    conn.execute(
        'INSERT INTO control_parameter_values (control_parameter_id, line_type_id, '
        'specificity_rank, value, status) '
        "VALUES (9, 201, 10, '0', 'active')")
    _quote(conn, status='submitted', approval_status='not_required')
    _line(conn, line_id=12, line_type_id=201, unit_price=None, qty=1,
          line_no='20')
    guard = _guard(ds)
    assert guard.unpriced_lines(1) == []
    assert guard.validate_header_write(
        {'status': 'accepted'}, old=guard.load_quote(1))


def test_submit_blocks_unpriced_lines_but_exempts_text():
    conn, ds = _build()
    _quote(conn, status='draft')
    _line(conn, line_id=11, unit_price=None)
    _line(conn, line_id=12, line_type_id=202, unit_price=None, item_id=None,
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
    path = tmp_path / 'app.db'
    conn = sqlite3.connect(str(path))
    conn.executescript(_ENUM_SCHEMA)
    conn.execute("INSERT INTO enum_types (id, name) "
                 "VALUES ('attachment_category', '附件分类')")
    conn.execute(
        "INSERT INTO enum_values (enum_type_id, code, name, sort_order, "
        "is_system, is_active) VALUES "
        "('attachment_category', 'other', '其他', 70, 0, 1)")
    conn.commit()
    conn.close()
    return path


def _rows(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(sql, list(params)).fetchall()
    finally:
        conn.close()


def test_v300_seeds_category_and_is_idempotent(tmp_path):
    path = _enum_db(tmp_path)

    assert v300.migrate(path) is True
    assert v300.verify(path) is True
    assert v300.migrate(path) is True
    assert v300.verify(path) is True

    rows = _rows(
        path, 'SELECT code, name, sort_order, is_active FROM enum_values '
        'WHERE enum_type_id = ? ORDER BY sort_order', ['attachment_category'])
    assert ('customer_acceptance', '客户接受凭证', 70, 1) in rows
    assert ('other', '其他', 80, 1) in rows
    assert len(rows) == 2

    assert v300.rollback(path) is True
    rows = _rows(
        path, 'SELECT code, sort_order FROM enum_values '
        'WHERE enum_type_id = ?', ['attachment_category'])
    assert rows == [('other', 70)]
