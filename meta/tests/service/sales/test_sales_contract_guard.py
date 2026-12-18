# -*- coding: utf-8 -*-
"""销售合同守卫（Wave A）验收

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md
      §3.1 C-R2/R3/R5/R6 · §3.2 C-R7 · §7 G-1~G-8 · §14.11 写边/反冲范式

覆盖:
  · 合同头不变量 C-R2/R3/R5/R6 与 G-8（非 draft 拒删）
  · 订单侧引用 G-1（超量，且排除自身已占用）/ G-5（最小起订量）/
    G-6（仅 active 合同可引用）/ G-7（closed 行不可引用）
  · 合同行 C-R7（行有效期落在合同有效期 + 非 draft 头禁改行）
  · 引用取值：line_defaults / order_defaults（手工已填不覆盖）
  · 释放边：create attach → 改量先反冲再 attach（连续改量净额正确）→ delete 归零
  · 拦截器把 SalesContractGuardError 映射成 ValidationFailedError

Wave B 追加:
  · G-10 期次计划（区间倒置 / 量比二选一 / Σ 超合同量与 100%）
  · C-R8 服务字段（结束日 >= 开始日；billing_method 枚举）
  · C-R9 续签链（自指 / 成环）
"""

import os
import sqlite3
from types import SimpleNamespace

# 与项目测试同口径：只用内存库，不触碰真实库
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.doc_flow_rule_store import upsert_rules
from meta.core.exceptions import ValidationFailedError
from meta.services.sales_contract_guard_interceptor import (
    SalesContractGuardInterceptor,
)
from meta.services.sales_order_guard_interceptor import (
    SalesOrderGuardInterceptor,
)
from meta.core.models import registry
from meta.migrations import v178__approval_rule_model as v178
from meta.migrations import v215__doc_flow_stage2_rules as v215
from meta.migrations import v254__vendor_invoice_doc_flow as v254
from meta.services.sales_contract_guard_service import (
    SalesContractGuardError,
    SalesContractGuardService,
)
from meta.tests import inventory_test_doubles as inv
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

RULE_ID = 'contract_line_release'
_RULE = {
    'rule_id': RULE_ID,
    'source_bo': 'sales_contract_line',
    'target_bo': 'sales_order_line',
    'source_qty_field': 'contract_qty',
    'target_qty_field': 'qty',
    'pool': 'sales_contract',
    'check_hook': None,
    'map_hook': None,
    'create_hook': None,
    'field_map': {},
    'copied_fields': [],
    'split_key': [],
    'target_line_bo': '',
    'head_fk_field': 'order_id',
    'display_fields': ['line_no'],
}


class _DS(inv.MemDS):
    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


_COLUMN_TYPES = {'integer': 'INTEGER', 'float': 'REAL', 'boolean': 'INTEGER'}


def _create_bo_table(conn, bo):
    """按 BO 元数据建测试表（derive 会显式取列；数值列按真实类型建）。"""
    obj = registry.get(bo)
    cols = []
    for field in obj.get_persistent_fields():
        if field.db_column == 'id':
            cols.append('id INTEGER PRIMARY KEY')
        else:
            sql_type = _COLUMN_TYPES.get(field.field_type.value, 'TEXT')
            cols.append('"%s" %s' % (field.db_column, sql_type))
    # audit_aspect 的落列不一定出现在 get_persistent_fields() 里，但 derive 会回写
    existing = {field.db_column for field in obj.get_persistent_fields()}
    for audit_col in ('created_at', 'updated_at'):
        if audit_col not in existing:
            cols.append('%s TEXT' % audit_col)
    conn.execute('CREATE TABLE %s (%s)' % (obj.table_name, ', '.join(cols)))


def _guard(ds):
    """单测里平台库 = 应用库（规则与边表都建在同一内存库）。"""
    return SalesContractGuardService(ds, platform_ds=ds)


def _flow_tables(conn):
    conn.execute(v215.RULE_TABLE_DDL)
    conn.execute(v215.EDGE_TABLE_DDL)
    for _, ddl in v215.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v215.CONSUMED_VIEW_DDL)
    conn.execute(v254.AMOUNT_VIEW_SQL)


_PARAM_DDL = (
    'CREATE TABLE control_parameter_defs (id INTEGER PRIMARY KEY, code TEXT, '
    'name TEXT, domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT, '
    'description TEXT, status TEXT, created_at TEXT)',
    'CREATE TABLE control_parameter_values (id INTEGER PRIMARY KEY, '
    'control_parameter_id INTEGER, org_id INTEGER, document_type_id INTEGER, '
    'line_type_id INTEGER, item_group_id INTEGER, specificity_rank INTEGER, '
    'value TEXT, status TEXT, description TEXT, created_at TEXT)',
)


def _control_params(conn, over_release_mode='block', approval_threshold='0'):
    """控制参数表 + 种子（v280 同口径：超量默认 block 便于回归，阈值默认 0）。"""
    for ddl in _PARAM_DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, target_bo, default_value, status) '
        "VALUES (1, 'sc_over_release_mode', '超量释放处置', 'sales', 'enum', "
        "'sales_contract', 'warn', 'active')")
    conn.execute(
        'INSERT INTO control_parameter_values '
        '(id, control_parameter_id, specificity_rank, value, status) '
        "VALUES (1, 1, 100, ?, 'active')", [over_release_mode])
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, target_bo, default_value, status) '
        "VALUES (2, 'sc_approval_threshold', '激活免审金额阈值', 'sales', "
        "'decimal', 'sales_contract', ?, 'active')", [approval_threshold])


def _set_over_release_mode(conn, mode):
    conn.execute('UPDATE control_parameter_values SET value = ? '
                 'WHERE control_parameter_id = 1', [mode])


_TYPES_DDL = (
    'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, code TEXT, '
    'name TEXT, scope_bo TEXT, level TEXT, document_category TEXT, '
    'line_category TEXT, delivery_relevant INTEGER)',
)


def _types(conn, rows):
    for ddl in _TYPES_DDL:
        conn.execute(ddl)
    for type_id, code, scope_bo, level, line_category in rows:
        conn.execute(
            'INSERT INTO type_definitions '
            '(id, code, name, scope_bo, level, document_category, line_category) '
            "VALUES (?, ?, ?, ?, ?, 'standard', ?)",
            [type_id, code, code, scope_bo, level, line_category])


def _build(contract_status='active', line_status='open', line_no='10',
           over_release_mode='block', approval_threshold='0',
           measure='quantity', contract_amount=0):
    conn = _tds.new_compat_conn()
    for bo in ('sales_contract', 'sales_contract_line', 'sales_contract_schedule',
               'sales_order', 'sales_order_line'):
        _create_bo_table(conn, bo)
    _flow_tables(conn)
    _control_params(conn, over_release_mode, approval_threshold)
    ds = _DS(conn)
    upsert_rules(ds, [dict(_RULE)])
    conn.execute(
        'INSERT INTO sales_contracts (id, contract_no, contract_title, status, '
        'customer_account_id, sales_org_id, org_id, currency_id, effective_from, '
        'effective_to, payment_term_id, approved_by, approved_at) '
        'VALUES (1, ?, ?, ?, 100, 1, 1, 1, ?, ?, 9, 77, ?)',
        ['SC-001', '年度框架', contract_status,
         '2026-01-01', '2026-12-31', '2026-01-01 08:00:00'])
    conn.execute(
        'INSERT INTO sales_contract_lines (id, contract_id, line_no, line_type_id, '
        'status, contract_qty, min_release_qty, uom_id, unit_price, tax_code_id, '
        'tax_rate_percent, line_from, line_to, measure, contract_amount) '
        'VALUES (11, 1, ?, 1, ?, 10, 5, 3, 12.5, 7, 13, ?, ?, ?, ?)',
        [line_no, line_status, '2026-01-01', '2026-12-31',
         measure, contract_amount])
    return conn, ds


def _add_order_line(conn, line_id=21, qty=6, contract_line_id=11,
                    status='open', net_amount=0.0, unit_price=None):
    conn.execute(
        'INSERT INTO sales_order_lines (id, order_id, line_no, item_id, uom_id, '
        'contract_line_id, qty, unit_price, status, net_amount) '
        'VALUES (?, 1, ?, 1, 3, ?, ?, ?, ?, ?)',
        [line_id, str(line_id), contract_line_id, qty, unit_price, status,
         net_amount])
    return {'id': line_id, 'order_id': 1, 'contract_line_id': contract_line_id,
            'qty': qty, 'unit_price': unit_price, 'uom_id': 3, 'status': status,
            'net_amount': net_amount}


def _consumed(ds, contract_line_id=11):
    rows = ds.query(
        'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
        'WHERE source_bo = ? AND source_id = ? AND pool = ?',
        ['sales_contract_line', str(contract_line_id), 'sales_contract'])
    return sum(float(r['consumed_qty'] or 0) for r in rows)


def _consumed_amount(ds, contract_line_id=11):
    rows = ds.query(
        'SELECT consumed_amount FROM v_doc_flow_consumed_amount '
        'WHERE source_bo = ? AND source_id = ? AND pool = ?',
        ['sales_contract_line', str(contract_line_id), 'sales_contract'])
    return sum(float(r['consumed_amount'] or 0) for r in rows)


# ---------------- 合同头不变量（C-R* / G-8） ----------------

def test_contract_header_invariants():
    _conn, ds = _build()
    guard = _guard(ds)

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write(
            {'effective_from': '2026-02-01', 'effective_to': '2026-01-01'},
            is_create=True)
    assert ei.value.rule == 'C-R2'

    # active 前必须已审批（C-R5）
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write({'status': 'active'}, is_create=True)
    assert ei.value.rule == 'C-R5'
    guard.validate_contract_write(
        {'status': 'active', 'approved_by': 77, 'approved_at': '2026-01-01'},
        is_create=True)

    # terminated 必须写原因（C-R6）
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write({'status': 'terminated'}, is_create=True)
    assert ei.value.rule == 'C-R6'

    # 非 draft 禁改 contract_no / 客户 / 币种（C-R3）
    old = {'contract_no': 'SC-001', 'customer_account_id': 100,
           'currency_id': 1, 'status': 'active',
           'approved_by': 77, 'approved_at': '2026-01-01'}
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write(
            dict(old, contract_no='SC-999'), old_data=old)
    assert ei.value.rule == 'C-R3'
    guard.validate_contract_write(dict(old, contract_title='改名'), old_data=old)


def test_contract_delete_only_draft():
    conn, ds = _build(contract_status='draft')
    _guard(ds).validate_contract_delete(1)

    conn.execute("UPDATE sales_contracts SET status = 'active' WHERE id = 1")
    with pytest.raises(SalesContractGuardError) as ei:
        _guard(ds).validate_contract_delete(1)
    assert ei.value.rule == 'G-8'


# ---------------- 合同行（C-R7） ----------------

def test_contract_line_blocked_when_header_not_draft():
    _conn, ds = _build(contract_status='active')
    guard = _guard(ds)
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            {'contract_id': 1, 'line_no': '20', 'uom_id': 3,
             'contract_qty': 2, 'line_type_id': 1}, is_create=True)
    assert ei.value.rule == 'C-R7'


def test_contract_line_dates_must_fall_in_header_range():
    _conn, ds = _build(contract_status='draft')
    guard = _guard(ds)
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            {'contract_id': 1, 'line_no': '20', 'uom_id': 3, 'contract_qty': 2,
             'line_type_id': 1, 'line_from': '2025-12-01'},
            is_create=True)
    assert ei.value.rule == 'C-R7'
    guard.validate_contract_line_write(
        {'contract_id': 1, 'line_no': '20', 'uom_id': 3, 'contract_qty': 2,
         'line_type_id': 1, 'line_from': '2026-03-01',
         'line_to': '2026-06-30'}, is_create=True)


# ---------------- 订单侧 G-1 / G-5 / G-6 / G-7 ----------------

def test_g1_over_release_and_self_exclusion():
    conn, ds = _build()
    _add_order_line(conn, line_id=21, qty=6)
    guard = _guard(ds)
    # 订单行创建写边：占用 6 / 10
    guard.sync_release_edge('crud_create', 21)
    assert _consumed(ds) == 6

    # 新行要 9 → 余量只剩 4
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write({'contract_line_id': 11, 'qty': 9},
                                  is_create=True)
    assert ei.value.rule == 'G-1'
    assert '4' in str(ei.value)

    # 自身那条 6 不计入：改成 10 放行，11 超量
    guard.validate_line_write(
        {'id': 21, 'contract_line_id': 11, 'qty': 10},
        old_data={'id': 21, 'contract_line_id': 11, 'qty': 6})
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 21, 'contract_line_id': 11, 'qty': 11},
            old_data={'id': 21, 'contract_line_id': 11, 'qty': 6})
    assert ei.value.rule == 'G-1'


def test_g5_min_release_qty():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write({'contract_line_id': 11, 'qty': 4},
                                  is_create=True)
    assert ei.value.rule == 'G-5'
    guard.validate_line_write({'contract_line_id': 11, 'qty': 5},
                              is_create=True)


def test_g6_contract_must_be_active():
    _conn, ds = _build(contract_status='draft')
    with pytest.raises(SalesContractGuardError) as ei:
        _guard(ds).validate_line_write(
            {'contract_line_id': 11, 'qty': 5}, is_create=True)
    assert ei.value.rule == 'G-6'


def test_g7_closed_contract_line_not_referencable():
    _conn, ds = _build(line_status='closed')
    with pytest.raises(SalesContractGuardError) as ei:
        _guard(ds).validate_line_write(
            {'contract_line_id': 11, 'qty': 5}, is_create=True)
    assert ei.value.rule == 'G-7'


def test_order_side_g2_g3_g4():
    _conn, ds = _build()
    guard = _guard(ds)
    base = {'contract_id': 1, 'customer_account_id': 100, 'sales_org_id': 1,
            'requested_date': '2026-06-01'}
    guard.validate_order_write(base, is_create=True)

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_order_write(dict(base, requested_date='2027-01-01'),
                                   is_create=True)
    assert ei.value.rule == 'G-2'
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_order_write(dict(base, customer_account_id=999),
                                   is_create=True)
    assert ei.value.rule == 'G-3'
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_order_write(dict(base, sales_org_id=2), is_create=True)
    assert ei.value.rule == 'G-4'
    # 无合同订单零开销（不回读、不校验）
    guard.validate_order_write({'customer_account_id': 999,
                                'requested_date': '2027-01-01'},
                               is_create=True)


def test_g13_cross_currency_blocked():
    """G-13：金额边不按币种分组 → 订单币种必须等于合同币种（缺币种 fail-open）。"""
    conn, ds = _build()
    guard = _guard(ds)
    base = {'contract_id': 1, 'customer_account_id': 100, 'sales_org_id': 1,
            'requested_date': '2026-06-01', 'currency_id': 1}
    guard.validate_order_write(base, is_create=True)

    # 建单即跨币种
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_order_write(dict(base, currency_id=2), is_create=True)
    assert ei.value.rule == 'G-13'
    assert ei.value.field_name == 'currency_id'

    # 已挂合同后改币种同样拦截
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_order_write(dict(base, currency_id=2), old_data=base)
    assert ei.value.rule == 'G-13'

    # 仅改日期（币种未变）不触发 G-13
    guard.validate_order_write(dict(base, requested_date='2026-07-01'),
                               old_data=base)

    # 任一侧币种为空 → fail-open（存量订单 / 服务端默认币种尚未回填）
    guard.validate_order_write(
        {'contract_id': 1, 'customer_account_id': 100, 'sales_org_id': 1,
         'requested_date': '2026-06-01'}, is_create=True)
    conn.execute('UPDATE sales_contracts SET currency_id = NULL WHERE id = 1')
    guard.validate_order_write(dict(base, currency_id=2), is_create=True)


# ---------------- 引用取值（默认值，手工已填不覆盖） ----------------
def test_reference_defaults():
    _conn, ds = _build()
    guard = _guard(ds)

    assert guard.line_defaults({'contract_line_id': 11, 'uom_id': None}) == {
        'unit_price': 12.5, 'tax_code_id': 7,
        'tax_rate_percent': 13.0, 'uom_id': 3}
    # 手工改价 → 价格不覆盖，其余仍补
    assert guard.line_defaults({'contract_line_id': 11, 'unit_price': 99}) == {
        'tax_code_id': 7, 'tax_rate_percent': 13.0, 'uom_id': 3}
    # 无合同行零开销
    assert guard.line_defaults({'qty': 1}) == {}

    assert guard.order_defaults({'contract_id': 1}) == {'payment_term_id': 9}
    assert guard.order_defaults(
        {'contract_id': 1, 'payment_term_id': 3}) == {}


# ---------------- 释放边（attach / 反冲 / 连续改量） ----------------

def test_release_edge_requantify_and_delete():
    conn, ds = _build()
    line = _add_order_line(conn, line_id=21, qty=6)
    guard = _guard(ds)

    guard.sync_release_edge('crud_create', 21)
    assert _consumed(ds) == 6

    # 改量 6 → 8：先反冲 6 再 attach 8
    conn.execute('UPDATE sales_order_lines SET qty = 8 WHERE id = 21')
    guard.sync_release_edge('crud_update', 21, dict(line))
    assert _consumed(ds) == 8

    # 连续改量 8 → 9：每次都必须是新边（target_item 版本号防重放）
    conn.execute('UPDATE sales_order_lines SET qty = 9 WHERE id = 21')
    guard.sync_release_edge('crud_update', 21, dict(line, qty=8))
    assert _consumed(ds) == 9

    # 取消 → 只反冲不 attach
    conn.execute("UPDATE sales_order_lines SET status = 'cancelled' WHERE id = 21")
    guard.sync_release_edge('crud_update', 21, dict(line, qty=9))
    assert _consumed(ds) == 0

    # 恢复正常并删除 → 归零
    conn.execute("UPDATE sales_order_lines SET status = 'open', qty = 7 WHERE id = 21")
    guard.sync_release_edge('crud_update', 21,
                            dict(line, qty=9, status='cancelled'))
    assert _consumed(ds) == 7
    guard.sync_release_edge('crud_delete', 21)
    assert _consumed(ds) == 0


def test_release_edge_carries_amount_and_reprices():
    """Wave C 准入前置：边同时写金额；只改金额（qty 不变）也必须反冲重写。"""
    conn, ds = _build()
    line = _add_order_line(conn, line_id=21, qty=6, net_amount=120)
    guard = _guard(ds)

    guard.sync_release_edge('crud_create', 21)
    assert _consumed(ds) == 6
    assert _consumed_amount(ds) == 120

    # 只改金额 120 → 200：旧边反冲、新边写新金额（数量不受影响）
    conn.execute('UPDATE sales_order_lines SET net_amount = 200 WHERE id = 21')
    guard.sync_release_edge('crud_update', 21, dict(line, net_amount=120))
    assert _consumed(ds) == 6
    assert _consumed_amount(ds) == 200

    # 金额未变 → 不重写（幂等）
    guard.sync_release_edge('crud_update', 21, dict(line, net_amount=200))
    assert _consumed_amount(ds) == 200


def test_virtual_fields_from_doc_flow():
    """T-13：派生列虚拟字段（已释放 / 剩余，量+金额）按 doc_flow 批量聚合。"""
    from meta.services.computation_service import computation_service

    def _load(ds):
        rows = ds.query(
            'SELECT id, measure, contract_qty, contract_amount '
            'FROM sales_contract_lines', [])
        return computation_service.compute_by_semantics(
            'sales_contract_line', rows, ds)

    # 数量型合同行：只出 remaining_qty
    conn, ds = _build()
    _add_order_line(conn, line_id=21, qty=6, net_amount=60)
    _guard(ds).sync_release_edge('crud_create', 21)
    row = _load(ds)[0]
    assert row['released_qty'] == 6
    assert row['remaining_qty'] == 4
    assert row['released_amount'] == 60
    assert row['remaining_amount'] is None

    # 金额型合同行：只出 remaining_amount
    conn, ds = _build(measure='value', contract_amount=100)
    _add_order_line(conn, line_id=21, qty=6, net_amount=60)
    _guard(ds).sync_release_edge('crud_create', 21)
    row = _load(ds)[0]
    assert row['released_amount'] == 60
    assert row['remaining_amount'] == 40
    assert row['remaining_qty'] is None

    # 未释放行：释放量为 0、余量等于上限
    conn, ds = _build()
    row = _load(ds)[0]
    assert row['released_qty'] == 0
    assert row['remaining_qty'] == 10


def test_release_edge_skipped_when_rule_missing():
    conn = _tds.new_compat_conn()
    for bo in ('sales_contract', 'sales_contract_line',
               'sales_order', 'sales_order_line'):
        _create_bo_table(conn, bo)
    _flow_tables(conn)
    ds = _DS(conn)
    _build_contract(conn)
    _add_order_line(conn, line_id=21, qty=6)
    # 规则未注册：attach 降级为 False（仅告警），不抛错
    _guard(ds).sync_release_edge('crud_create', 21)
    assert _consumed(ds) == 0


def _build_contract(conn, contract_status='active', line_status='open'):
    conn.execute(
        'INSERT INTO sales_contracts (id, contract_no, status, '
        'customer_account_id, sales_org_id, currency_id, effective_from, '
        'effective_to) VALUES (1, ?, ?, 100, 1, 1, ?, ?)',
        ['SC-001', contract_status, '2026-01-01', '2026-12-31'])
    conn.execute(
        'INSERT INTO sales_contract_lines (id, contract_id, line_no, status, '
        'contract_qty, min_release_qty, uom_id) VALUES (11, 1, ?, ?, 10, 5, 3)',
        ['10', line_status])


# ---------------- Wave B：行类匹配（G-1 / G-9） ----------------

def test_g9_return_line_cannot_reference_contract_line():
    conn, ds = _build()
    _types(conn, [
        (1, 'SOL_STD', 'sales_order', 'line', 'material'),
        (2, 'SOL_RET', 'sales_order', 'line', 'return'),
        (3, 'SOL_SVC', 'sales_order', 'line', 'service'),
    ])
    guard = _guard(ds)
    # 退货行引用合同行 → G-9
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'contract_line_id': 11, 'qty': 5, 'line_type_id': 2}, is_create=True)
    assert ei.value.rule == 'G-9'
    # 物料行正常放行
    guard.validate_line_write(
        {'contract_line_id': 11, 'qty': 5, 'line_type_id': 1}, is_create=True)


def test_g1_line_category_must_match_contract_line():
    conn, ds = _build()
    _types(conn, [
        (1, 'SOL_STD', 'sales_order', 'line', 'material'),
        (2, 'SOL_SVC', 'sales_order', 'line', 'service'),
        (3, 'CTL_SVC', 'sales_contract', 'line', 'service'),
    ])
    # 合同行切到服务行类型
    conn.execute('UPDATE sales_contract_lines SET line_type_id = 3 WHERE id = 11')
    guard = _guard(ds)
    # 物料行释放服务合同行 → G-1（行类不匹配）
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'contract_line_id': 11, 'qty': 5, 'line_type_id': 1}, is_create=True)
    assert ei.value.rule == 'G-1'
    # 服务行释放服务合同行 → 放行
    guard.validate_line_write(
        {'contract_line_id': 11, 'qty': 5, 'line_type_id': 2}, is_create=True)


# ---------------- Wave B：OQ-2 激活免审阈值 ----------------

def test_oq2_approval_threshold():
    _conn, ds = _build(approval_threshold='1000')
    guard = _guard(ds)
    # 低于阈值免审
    guard.validate_contract_write(
        {'status': 'active', 'net_amount': 999}, is_create=True)
    # 达到 / 超过阈值仍须审批人 + 时间
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write(
            {'status': 'active', 'net_amount': 1500}, is_create=True)
    assert ei.value.rule == 'C-R5'
    guard.validate_contract_write(
        {'status': 'active', 'net_amount': 1500, 'approved_by': 77,
         'approved_at': '2026-01-01'}, is_create=True)


# ---------------- Wave B：OQ-4 超量释放 warn 脱钩 ----------------

def test_oq4_over_release_warn_detaches():
    conn, ds = _build(over_release_mode='warn')
    _add_order_line(conn, line_id=21, qty=6)
    guard = _guard(ds)
    guard.sync_release_edge('crud_create', 21)
    detach = guard.validate_line_write(
        {'contract_line_id': 11, 'qty': 9}, is_create=True)
    assert detach and detach.get('detach') is True
    assert '超合同余量' in detach.get('reason', '')


class _OrderLineMeta:
    id = 'sales_order_line'


class _OrderLineCtx:
    """促销 / 订单行拦截器上下文（最小字段集）。"""

    meta_object = _OrderLineMeta()
    action = 'crud_create'
    old_data = None
    object_id = None

    def __init__(self, ds, params):
        self.data_source = ds
        self.params = params
        self.extra = {}


def test_oq4_interceptor_clears_contract_link_on_warn():
    conn, ds = _build(over_release_mode='warn')
    _add_order_line(conn, line_id=21, qty=6)
    _guard(ds).sync_release_edge('crud_create', 21)
    ctx = _OrderLineCtx(ds, {'contract_line_id': 11, 'qty': 9, 'uom_id': 3,
                             'description': '超量释放'})
    SalesOrderGuardInterceptor().before_action(ctx)
    assert ctx.params['contract_line_id'] is None
    # line_defaults 带入的合同快照字段同步清掉（不残留合同价 / 税）
    assert 'unit_price' not in ctx.params
    assert 'tax_code_id' not in ctx.params


# ---------------- 拦截器映射 ----------------

class _Meta:
    id = 'sales_contract_line'


class _Ctx:
    meta_object = _Meta()
    action = 'crud_create'
    old_data = None
    object_id = None
    params = None

    def __init__(self, ds, params):
        self.data_source = ds
        self.params = params


def test_interceptor_maps_guard_error_to_validation_failed():
    _conn, ds = _build(contract_status='active')
    interceptor = SalesContractGuardInterceptor()
    with pytest.raises(ValidationFailedError) as ei:
        interceptor.before_action(
            _Ctx(ds, {'contract_id': 1, 'line_no': '20', 'uom_id': 3,
                      'contract_qty': 2, 'line_type_id': 1}))
    assert ei.value.details[0]['rule'] == 'C-R7'


def test_interceptor_allows_draft_contract_write():
    _conn, ds = _build(contract_status='draft')
    assert SalesContractGuardInterceptor().before_action(
        _Ctx(ds, {'contract_id': 1, 'line_no': '20', 'uom_id': 3,
                  'contract_qty': 2, 'line_type_id': 1})) is None


# ---------------- G-10 期次计划 ----------------

def _add_schedule(conn, schedule_id=31, planned_qty=None, ratio_percent=None,
                  period_from='2026-01-01', period_to='2026-03-31'):
    conn.execute(
        'INSERT INTO sales_contract_schedules '
        '(id, contract_line_id, period_from, period_to, planned_qty, '
        'ratio_percent) VALUES (?, 11, ?, ?, ?, ?)',
        [schedule_id, period_from, period_to, planned_qty, ratio_percent])


def test_g10_period_range_and_exclusive_amounts():
    _conn, ds = _build()
    guard = _guard(ds)

    # 区间倒置
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2026-03-31',
             'period_to': '2026-01-01', 'planned_qty': 2}, is_create=True)
    assert ei.value.rule == 'G-10'

    # 量与比例都填 / 都不填
    for payload in ({'planned_qty': 2, 'ratio_percent': 50},
                    {'period_from': '2026-01-01', 'period_to': '2026-03-31'}):
        with pytest.raises(SalesContractGuardError) as ei:
            guard.validate_schedule_write(
                dict({'contract_line_id': 11, 'period_from': '2026-01-01',
                      'period_to': '2026-03-31'}, **payload), is_create=True)
        assert ei.value.rule == 'G-10'

    # 期次量 <= 0 / 比例越界
    with pytest.raises(SalesContractGuardError):
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2026-01-01',
             'period_to': '2026-03-31', 'planned_qty': 0}, is_create=True)
    with pytest.raises(SalesContractGuardError):
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2026-01-01',
             'period_to': '2026-03-31', 'ratio_percent': 120}, is_create=True)

    # 合法：量
    guard.validate_schedule_write(
        {'contract_line_id': 11, 'period_from': '2026-01-01',
         'period_to': '2026-03-31', 'planned_qty': 4}, is_create=True)


def test_g10_period_must_fall_in_contract_line_range():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2025-12-01',
             'period_to': '2026-03-31', 'planned_qty': 2}, is_create=True)
    assert '早于合同行生效日' in str(ei.value)
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2026-01-01',
             'period_to': '2027-01-31', 'planned_qty': 2}, is_create=True)
    assert '晚于合同行失效日' in str(ei.value)


def test_g10_schedule_sums_respect_contract_qty_and_ratio():
    conn, ds = _build()
    _add_schedule(conn, schedule_id=31, planned_qty=6)
    guard = _guard(ds)

    # 合同量 10，已有 6 → 再加 5 超量
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2026-04-01',
             'period_to': '2026-06-30', 'planned_qty': 5}, is_create=True)
    assert '超过合同行合同量' in str(ei.value)
    # 加 4 恰好 10
    guard.validate_schedule_write(
        {'contract_line_id': 11, 'period_from': '2026-04-01',
         'period_to': '2026-06-30', 'planned_qty': 4}, is_create=True)
    # 改自身（排除自身 6）→ 仍按 6 之外计算，改 10 放行
    guard.validate_schedule_write(
        {'id': 31, 'contract_line_id': 11, 'period_from': '2026-01-01',
         'period_to': '2026-03-31', 'planned_qty': 10},
        old_data={'id': 31, 'contract_line_id': 11}, is_create=False)

    # 比例口径：已有 60%，再加 50 拒 / 40 放行
    conn.execute('DELETE FROM sales_contract_schedules')
    _add_schedule(conn, schedule_id=32, ratio_percent=60)
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_schedule_write(
            {'contract_line_id': 11, 'period_from': '2026-04-01',
             'period_to': '2026-06-30', 'ratio_percent': 50}, is_create=True)
    assert '超过 100' in str(ei.value)
    guard.validate_schedule_write(
        {'contract_line_id': 11, 'period_from': '2026-04-01',
         'period_to': '2026-06-30', 'ratio_percent': 40}, is_create=True)


# ---------------- C-R8 服务字段 ----------------

def test_cr8_service_fields():
    _conn, ds = _build(contract_status='draft')
    guard = _guard(ds)
    base = {'contract_id': 1, 'line_no': '20', 'uom_id': 3, 'contract_qty': 2,
            'line_type_id': 1}

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            dict(base, service_start_date='2026-06-01',
                 service_end_date='2026-05-01'), is_create=True)
    assert ei.value.rule == 'C-R8'

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            dict(base, billing_method='bogus'), is_create=True)
    assert ei.value.rule == 'C-R8'

    guard.validate_contract_line_write(
        dict(base, service_start_date='2026-05-01',
             service_end_date='2026-06-01', billing_method='milestone'),
        is_create=True)


# ---------------- C-R9 续签链 ----------------

def test_cr9_previous_contract_self_and_cycle():
    conn, ds = _build()
    conn.execute(
        'INSERT INTO sales_contracts (id, contract_no, contract_title, status, '
        'customer_account_id, sales_org_id, org_id, currency_id, effective_from, '
        'effective_to, payment_term_id, approved_by, approved_at, '
        'previous_contract_id) '
        "VALUES (2, 'SC-002', '续签', 'active', 100, 1, 1, 1, '2027-01-01', "
        "'2027-12-31', 9, 77, '2027-01-01 08:00:00', 1)")
    guard = _guard(ds)

    # 自指
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write({'id': 1, 'previous_contract_id': 1},
                                      old_data={'id': 1})
    assert ei.value.rule == 'C-R9'

    # 成环：合同 1 指向 2，而 2 已指向 1
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write({'id': 1, 'previous_contract_id': 2},
                                      old_data={'id': 1})
    assert ei.value.rule == 'C-R9'

    # 正链：合同 1 指向空则无环（2 → 1 已存在，1 不再指回）
    guard.validate_contract_write({'id': 1, 'previous_contract_id': None},
                                  old_data={'id': 1})


# ---------------- Wave C：额度口径 / 金额上限 / 价格固定 ----------------

def test_cr10_measure_is_exclusive():
    """C-R10：quantity / value 二选一，禁止同一行双上限。"""
    _conn, ds = _build(contract_status='draft')
    guard = _guard(ds)
    base = {'contract_id': 1, 'line_no': '20', 'uom_id': 3, 'contract_qty': 2,
            'line_type_id': 1, 'unit_price': 12.5}

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            dict(base, measure='bogus'), is_create=True)
    assert ei.value.rule == 'C-R10'
    assert ei.value.field_name == 'measure'

    # value 必须带正金额
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            dict(base, measure='value'), is_create=True)
    assert ei.value.rule == 'C-R10'
    assert ei.value.field_name == 'contract_amount'

    # quantity 不得带金额（禁止双上限）
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_line_write(
            dict(base, measure='quantity', contract_amount=100), is_create=True)
    assert ei.value.field_name == 'contract_amount'

    guard.validate_contract_line_write(
        dict(base, measure='value', contract_amount=100), is_create=True)
    guard.validate_contract_line_write(
        dict(base, measure='quantity', contract_amount=0), is_create=True)


def test_g11_value_contract_amount_cap_and_self_exclusion():
    """G-11：Σ 已释放金额（排除自身）+ 本次净额 ≤ contract_amount。"""
    conn, ds = _build(measure='value', contract_amount=100)
    line = _add_order_line(conn, line_id=21, qty=6, net_amount=75,
                           unit_price=12.5)
    guard = _guard(ds)
    guard.sync_release_edge('crud_create', 21)

    # 第 2 行 4 × 12.5 = 50 → 75 + 50 > 100
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 22, 'contract_line_id': 11, 'qty': 4, 'unit_price': 12.5,
             'uom_id': 3, 'status': 'open'}, is_create=True)
    assert ei.value.rule == 'G-11'
    assert ei.value.field_name == 'net_amount'

    # 排除自身：第 1 行改量 6 → 8（净额 100），已释放中属于自身的 75 先剔除
    guard.validate_line_write(
        {'id': 21, 'contract_line_id': 11, 'qty': 8, 'unit_price': 12.5,
         'uom_id': 3, 'status': 'open'},
        old_data=dict(line), is_create=False)

    # warn 模式 → 脱钩放行（与 G-1 同一处置口径）
    _set_over_release_mode(conn, 'warn')
    result = guard.validate_line_write(
        {'id': 22, 'contract_line_id': 11, 'qty': 4, 'unit_price': 12.5,
         'uom_id': 3, 'status': 'open'}, is_create=True)
    assert result and result.get('detach') is True


def test_g11_value_contract_does_not_enforce_qty_cap():
    """C-R10：value 口径只校验金额，不再叠加 contract_qty 数量上限。"""
    conn, ds = _build(measure='value', contract_amount=1000)
    _add_order_line(conn, line_id=21, qty=6, net_amount=75, unit_price=12.5)
    guard = _guard(ds)
    guard.sync_release_edge('crud_create', 21)

    # 数量累计 6 + 6 > contract_qty 10，但金额 75 + 75 ≤ 1000 → 放行
    assert guard.validate_line_write(
        {'id': 22, 'contract_line_id': 11, 'qty': 6, 'unit_price': 12.5,
         'uom_id': 3, 'status': 'open'}, is_create=True) is None


def test_g12_value_contract_price_is_fixed():
    """G-12：价值合同行要求订单行价格与合同价一致；quantity 口径不限价。"""
    _conn, ds = _build(measure='value', contract_amount=1000)
    guard = _guard(ds)

    guard.validate_line_write(
        {'id': 21, 'contract_line_id': 11, 'qty': 6, 'unit_price': 12.5,
         'uom_id': 3, 'status': 'open'}, is_create=True)

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 22, 'contract_line_id': 11, 'qty': 6, 'unit_price': 11,
             'uom_id': 3, 'status': 'open'}, is_create=True)
    assert ei.value.rule == 'G-12'
    assert ei.value.field_name == 'unit_price'

    # 数量口径合同不限制价格
    _conn2, ds2 = _build()
    _guard(ds2).validate_line_write(
        {'id': 21, 'contract_line_id': 11, 'qty': 6, 'unit_price': 11,
         'uom_id': 3, 'status': 'open'}, is_create=True)


def test_cr11_value_line_requires_price():
    """C-R11：价值合同行必须有有效单价，否则金额上限无判据。"""
    _conn, ds = _build(contract_status='draft')
    guard = _guard(ds)
    base = {'contract_id': 1, 'line_no': '20', 'uom_id': 3, 'contract_qty': 2,
            'line_type_id': 1, 'measure': 'value', 'contract_amount': 100}

    # 缺失 / 0 / 负价 → 拒绝
    for price in (None, 0, -1):
        data = dict(base)
        if price is not None:
            data['unit_price'] = price
        with pytest.raises(SalesContractGuardError) as ei:
            guard.validate_contract_line_write(data, is_create=True)
        assert ei.value.rule == 'C-R11'
        assert ei.value.field_name == 'unit_price'

    guard.validate_contract_line_write(dict(base, unit_price=12.5), is_create=True)

    # 数量合同行不要求单价（数量上限与价钱无关）
    guard.validate_contract_line_write(
        {'contract_id': 1, 'line_no': '21', 'uom_id': 3, 'contract_qty': 2,
         'line_type_id': 1, 'measure': 'quantity'}, is_create=True)


def test_g14_value_line_requires_priced_order():
    """G-14：价值合同行释放时订单行必须有有效单价（防金额边静默记 0）。"""
    _conn, ds = _build(measure='value', contract_amount=1000)
    guard = _guard(ds)

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 21, 'contract_line_id': 11, 'qty': 6, 'uom_id': 3,
             'status': 'open'}, is_create=True)
    assert ei.value.rule == 'G-14'
    assert ei.value.field_name == 'unit_price'

    # 单价 0 由更具体的 G-12（价格不符）先拦，G-14 只负责「完全缺失」
    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 21, 'contract_line_id': 11, 'qty': 6, 'unit_price': 0,
             'uom_id': 3, 'status': 'open'}, is_create=True)
    assert ei.value.rule == 'G-12'

    guard.validate_line_write(
        {'id': 21, 'contract_line_id': 11, 'qty': 6, 'unit_price': 12.5,
         'uom_id': 3, 'status': 'open'}, is_create=True)

    # 数量合同行不要求定价（0 元赠品行仍可释放）
    _conn2, ds2 = _build()
    _guard(ds2).validate_line_write(
        {'id': 21, 'contract_line_id': 11, 'qty': 6, 'uom_id': 3,
         'status': 'open'}, is_create=True)


def test_d1_contract_line_type_resolution():
    """D1：合同行类型未显式指定时，按「单据类型 × 物料组」兜底解析。"""
    conn, ds = _build()
    conn.execute('UPDATE sales_contracts SET document_type_id = 10 WHERE id = 1')
    conn.execute(
        'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, code TEXT, '
        'default_type_id INTEGER, scope_bo TEXT, level TEXT, status TEXT)')
    conn.execute(
        'CREATE TABLE line_type_assignments (id INTEGER PRIMARY KEY, '
        'document_type_id INTEGER, item_group_id INTEGER, '
        'specificity_rank INTEGER, line_type_id INTEGER, status TEXT)')
    conn.execute(
        "INSERT INTO type_definitions (id, code, default_type_id, scope_bo, level, status) "
        "VALUES (10, 'CT', 101, 'sales_contract', 'header', 'active')")
    conn.execute(
        'INSERT INTO line_type_assignments (id, document_type_id, item_group_id, '
        "specificity_rank, line_type_id, status) VALUES (1, 10, NULL, 1, 101, 'active')")

    guard = _guard(ds)
    assert guard.default_line_type_id(1) == 101          # 通配分配命中
    assert guard.default_line_type_id(1, item_group_id=5) == 101

    # 分配缺失 → 回落 CT 的 default_type_id
    conn.execute('DELETE FROM line_type_assignments')
    assert _guard(ds).default_line_type_id(1) == 101

    # 合同不存在 → None（交由 line_type_id 必填校验兜底）
    assert guard.default_line_type_id(999) is None


def test_d2_g11_uses_shared_amount_kernel():
    """D2：G-11 金额预演与落库同一内核（币种精度舍入生效，不再用估算公式）。"""
    from decimal import Decimal

    from meta.services.sales_order_amount_service import compute_line_amounts

    # JPY（0 位小数）：3 × 12.5 = 37.5 → 38
    values = compute_line_amounts(
        qty=Decimal('3'), unit_price=Decimal('12.5'), decimals=0)
    assert float(values['net_amount']) == 38.0

    # 合同上限 37.8：旧估算 37.5 会放行，按内核 38 必须拦截
    conn, ds = _build(measure='value', contract_amount=37.8)
    conn.execute(
        'CREATE TABLE currencies (id INTEGER PRIMARY KEY, code TEXT, '
        'decimal_places INTEGER)')
    conn.execute(
        "INSERT INTO currencies (id, code, decimal_places) VALUES (2, 'JPY', 0)")
    conn.execute(
        "INSERT INTO sales_orders (id, document_type_id, order_date, currency_id) "
        "VALUES (1, 20, '2026-06-01', 2)")
    with pytest.raises(SalesContractGuardError) as ei:
        _guard(ds).validate_line_write(
            {'id': 22, 'order_id': 1, 'contract_line_id': 11, 'qty': 3,
             'unit_price': 12.5, 'uom_id': 3, 'status': 'open'},
            is_create=True)
    assert ei.value.rule == 'G-11'


# ---------------- Wave D5：合同审批接线 ----------------

_TASKS_DDL = (
    'CREATE TABLE tasks (id VARCHAR(200) PRIMARY KEY, code VARCHAR(200), '
    'title VARCHAR(200) NOT NULL, description TEXT, '
    "type VARCHAR(200) NOT NULL DEFAULT 'story', "
    "status VARCHAR(200) NOT NULL DEFAULT 'pending', "
    "priority VARCHAR(200) DEFAULT 'P2', app_id VARCHAR(200), "
    'executor_type VARCHAR(200) NOT NULL, executor_assignee VARCHAR(200), '
    'executor_candidates TEXT, assign_policy VARCHAR(200), executor_config TEXT, '
    'executor_fallback TEXT, claim_timeout_seconds INTEGER, timeout_seconds INTEGER, '
    'retry_policy TEXT, due_at DATETIME, sla TEXT, parent_task_id VARCHAR(200), '
    'workflow_run_id VARCHAR(200), workflow_node_id VARCHAR(200), deps TEXT, '
    'inputs TEXT, inputs_schema TEXT, outputs TEXT, outputs_schema TEXT, '
    'acceptance TEXT, attempt INTEGER DEFAULT 1, trace_id VARCHAR(200), '
    'agent_session_id VARCHAR(200), doc_ref VARCHAR(200), doc_ref_type VARCHAR(200), '
    'doc_ref_id VARCHAR(200), line_refs TEXT, stage_no INTEGER DEFAULT 1, '
    'created_by VARCHAR(200), created_at DATETIME, started_at DATETIME, '
    'finished_at DATETIME, fail_reason VARCHAR(200), meta TEXT, updated_at DATETIME, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
)

#: v278 / M5 对 approval_policy_steps 的增量列（历史 v178 DDL 不含）
_APPROVAL_STEP_EXTRA_COLUMNS = (
    'ALTER TABLE approval_policy_steps ADD COLUMN stage_no INTEGER NOT NULL DEFAULT 1',
    "ALTER TABLE approval_policy_steps ADD COLUMN action_type VARCHAR(20) DEFAULT 'approve'",
    'ALTER TABLE approval_policy_steps ADD COLUMN routing_json TEXT',
)


def _approval_tables(conn, threshold=0.0, seed=True):
    """v178 审批三表 + tasks；seed=False 时只有表没有策略（= 免审批）。"""
    for _name, ddl in v178.TABLES:
        conn.execute(ddl)
    # v178 是历史快照 DDL；v278 / M5 之后审批步骤新增阶段与动作列
    for ddl in _APPROVAL_STEP_EXTRA_COLUMNS:
        conn.execute(ddl)
    conn.execute(_TASKS_DDL[0])
    if not seed:
        return
    conn.execute(
        'INSERT INTO approval_policies '
        '(id, code, name, scope_bo, trigger_action, priority, status) '
        "VALUES (1, 'SC_APPROVAL_DEFAULT', '销售合同审批', 'sales_contract', "
        "'submit', 100, 'active')")
    conn.execute(
        'INSERT INTO approval_policy_conditions '
        '(id, policy_id, group_no, logic, field_id, operator, value_number) '
        "VALUES (1, 1, 1, 'and', 'net_amount', '>=', ?)", [threshold])
    conn.execute(
        'INSERT INTO approval_policy_steps '
        '(id, policy_id, step_no, approver_type, approver_ref, approve_mode) '
        "VALUES (1, 1, 1, 'role', 'sales_manager', 'any')")


class _ContractMeta:
    id = 'sales_contract'


class _ContractCtx:
    meta_object = _ContractMeta()
    action = 'crud_update'
    object_id = 1
    user_id = 'tester'
    result = None

    def __init__(self, ds, params, old_data):
        self.data_source = ds
        self.params = params
        self.old_data = old_data
        self.extra = {}


def test_d5_no_policy_activation_is_exempt():
    """免审批：无命中策略 → approval_status=not_required，状态照常推进。"""
    conn, ds = _build()
    _approval_tables(conn, seed=False)
    ctx = _ContractCtx(ds, {'id': 1, 'status': 'active'},
                       {'id': 1, 'status': 'draft'})
    SalesContractGuardInterceptor().before_action(ctx)
    assert ctx.params['approval_status'] == 'not_required'
    assert ctx.params['status'] == 'active'
    assert not ctx.extra

    ctx.result = SimpleNamespace(success=True, data=None)
    SalesContractGuardInterceptor().after_action(ctx)
    assert ds.query('SELECT id FROM tasks') == []


def test_d5_policy_hit_marks_pending_and_creates_task():
    """命中阈值：approval_status=pending、保持 draft，after 建审批待办。"""
    conn, ds = _build()
    _approval_tables(conn, threshold=0)
    conn.execute('UPDATE sales_contracts SET net_amount = 1000 WHERE id = 1')
    ctx = _ContractCtx(ds, {'id': 1, 'status': 'active'},
                       {'id': 1, 'status': 'draft'})
    SalesContractGuardInterceptor().before_action(ctx)
    assert ctx.params['approval_status'] == 'pending'
    assert ctx.params['status'] == 'draft'

    # pending 合同不得直接生效（C-R5）
    with pytest.raises(SalesContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            {'status': 'active', 'approval_status': 'pending'},
            old_data={'id': 1})
    assert ei.value.rule == 'C-R5'

    ctx.result = SimpleNamespace(success=True, data=None)
    SalesContractGuardInterceptor().after_action(ctx)
    rows = ds.query('SELECT type, status, doc_ref FROM tasks')
    assert len(rows) == 1
    assert rows[0]['type'] == 'approval'
    assert rows[0]['doc_ref'] == '1'


def test_d5_approved_allows_activation():
    """审批通过：approved + 审批人/时间 才可生效；回调不再重复解析策略。"""
    _conn, ds = _build(contract_status='draft')
    guard = _guard(ds)
    guard.validate_contract_write(
        {'status': 'active', 'approval_status': 'approved',
         'approved_by': 77, 'approved_at': '2026-01-01'}, old_data={'id': 1})

    with pytest.raises(SalesContractGuardError) as ei:
        guard.validate_contract_write(
            {'status': 'active', 'approval_status': 'approved'},
            old_data={'id': 1})
    assert ei.value.rule == 'C-R5'

    ctx = _ContractCtx(ds, {'id': 1, 'status': 'active',
                            'approval_status': 'approved',
                            'approved_by': 77, 'approved_at': '2026-01-01'},
                       {'id': 1, 'status': 'draft'})
    SalesContractGuardInterceptor().before_action(ctx)
    assert ctx.params['status'] == 'active'
    assert not ctx.extra


def test_d5_rejected_blocks_activation():
    """驳回：approval_status=rejected 拒绝直达 active。"""
    _conn, ds = _build(contract_status='draft')
    with pytest.raises(SalesContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            {'status': 'active', 'approval_status': 'rejected'},
            old_data={'id': 1})
    assert ei.value.rule == 'C-R5'

