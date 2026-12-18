# -*- coding: utf-8 -*-
"""采购合同守卫（Wave A）验收

依据: docs/specs/spec-purchase-contract-object-model-2026-11-16.md
      §7.1 C-PC-1~16（合同头 / 行不变量）· §7.2 G-PC-1~14（订单侧引用）
      §8 控制参数 · §5.2 审批接线 · §6 doc_flow 释放边

覆盖:
  · 合同头 C-PC-1/2/3/5/6/9/12/14/15/16
  · 合同行 C-PC-7/8/10/11/13
  · 订单侧 G-PC-1（含 warn 脱钩）/2/3/4/5/6/7/8/9/11/12/13/14
  · 引用取值 order_defaults / line_defaults（只填空不覆盖）
  · 释放边 create attach → 改量先反冲再 attach → delete 归零
  · 拦截器：守卫异常 → ValidationFailedError；行类型兜底；审批 pending 建待办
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
from meta.services.purchase_contract_guard_interceptor import (
    PurchaseContractGuardInterceptor,
)
from meta.core.models import registry
from meta.migrations import v178__approval_rule_model as v178
from meta.migrations import v215__doc_flow_stage2_rules as v215
from meta.migrations import v254__vendor_invoice_doc_flow as v254
from meta.services.purchase_contract_guard_service import (
    PurchaseContractGuardError,
    PurchaseContractGuardService,
)
from meta.tests import inventory_test_doubles as inv
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

RULE_ID = 'purchase_contract_line_release'
_RULE = {
    'rule_id': RULE_ID,
    'source_bo': 'purchase_contract_line',
    'target_bo': 'purchase_order_line',
    'source_qty_field': 'contract_qty',
    'target_qty_field': 'qty',
    'pool': 'purchase_contract',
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


def _ensure_registry():
    if not registry.get_all():
        from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
        register_from_directory(get_yaml_schema_dir())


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
    return PurchaseContractGuardService(ds, platform_ds=ds)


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
    """控制参数表 + 种子（v288 同口径：超量默认 warn，测试默认 block，阈值默认 0）。"""
    for ddl in _PARAM_DDL:
        conn.execute(ddl)
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, target_bo, default_value, status) '
        "VALUES (1, 'pc_over_release_mode', '采购合同超量释放处置', 'procurement', "
        "'enum', 'purchase_contract', 'warn', 'active')")
    conn.execute(
        'INSERT INTO control_parameter_values '
        '(id, control_parameter_id, specificity_rank, value, status) '
        "VALUES (1, 1, 100, ?, 'active')", [over_release_mode])
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(id, code, name, domain, value_type, target_bo, default_value, status) '
        "VALUES (2, 'pc_approval_threshold', '采购合同激活免审金额阈值', 'procurement', "
        "'decimal', 'purchase_contract', ?, 'active')", [approval_threshold])


_TYPES_DDL = (
    'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, code TEXT, '
    'name TEXT, scope_bo TEXT, level TEXT, document_category TEXT, '
    'line_category TEXT, delivery_relevant INTEGER, default_type_id INTEGER, '
    'number_sequence_id INTEGER, status TEXT)',
    'CREATE TABLE line_type_assignments (id INTEGER PRIMARY KEY, '
    'document_type_id INTEGER, item_group_id INTEGER, specificity_rank INTEGER, '
    'line_type_id INTEGER, status TEXT)',
)


def _types(conn, rows):
    for ddl in _TYPES_DDL:
        conn.execute(ddl)
    for type_id, code, scope_bo, level, line_category in rows:
        conn.execute(
            'INSERT INTO type_definitions '
            '(id, code, name, scope_bo, level, document_category, line_category, '
            "status) VALUES (?, ?, ?, ?, ?, 'standard', ?, 'active')",
            [type_id, code, code, scope_bo, level, line_category])


def _build(contract_status='active', line_status='open', line_no='10',
           over_release_mode='block', approval_threshold='0',
           measure='quantity', contract_amount=0, min_release_qty=5,
           min_release_amount=0, amount_limit=None):
    _ensure_registry()
    conn = _tds.new_compat_conn()
    for bo in ('purchase_contract', 'purchase_contract_line',
               'purchase_order', 'purchase_order_line'):
        _create_bo_table(conn, bo)
    _flow_tables(conn)
    _control_params(conn, over_release_mode, approval_threshold)
    ds = _DS(conn)
    upsert_rules(ds, [dict(_RULE)])
    _insert_contract(
        conn, contract_id=1, contract_no='PC-001', status=contract_status,
        over_release_mode=over_release_mode, min_release_amount=min_release_amount,
        amount_limit=amount_limit)
    _insert_contract(
        conn, contract_id=2, contract_no='PC-002', status='draft',
        over_release_mode=over_release_mode, document_type_id=10)
    conn.execute(
        'INSERT INTO purchase_contract_lines (id, contract_id, line_no, '
        'line_type_id, status, contract_qty, min_release_qty, uom_id, unit_price, '
        'tax_code_id, tax_rate_percent, line_from, line_to, measure, '
        'contract_amount, item_id, service_acceptance_required) '
        'VALUES (11, 1, ?, 1, ?, 10, ?, 3, 12.5, 7, 13, ?, ?, ?, ?, 1, 1)',
        [line_no, line_status, min_release_qty, '2026-01-01', '2026-12-31',
         measure, contract_amount])
    conn.execute(
        'INSERT INTO purchase_contract_lines (id, contract_id, line_no, '
        'line_type_id, status, contract_qty, min_release_qty, uom_id, unit_price, '
        'tax_code_id, tax_rate_percent, line_from, line_to, measure, '
        'contract_amount, item_id) '
        "VALUES (21, 2, '20', 1, 'open', 10, 5, 3, 12.5, 7, 13, ?, ?, "
        "'quantity', 0, 1)",
        ['2026-01-01', '2026-12-31'])
    conn.execute(
        'INSERT INTO purchase_orders (id, order_no, status, supplier_party_id, '
        'purchase_org_id, purchase_legal_entity_id, currency_id, order_date, '
        'requested_date) '
        "VALUES (1, 'PO-001', 'draft', 100, 1, 5, 1, '2026-06-01', '2026-06-01')")
    return conn, ds


def _insert_contract(conn, contract_id, contract_no, status, over_release_mode,
                     min_release_amount=0, amount_limit=None,
                     document_type_id=None, approval_status='not_required'):
    conn.execute(
        'INSERT INTO purchase_contracts (id, contract_no, contract_title, status, '
        'supplier_party_id, purchase_org_id, purchase_legal_entity_id, org_id, '
        'currency_id, document_type_id, effective_from, effective_to, '
        'payment_term_id, incoterm_code, approval_status, over_release_mode, '
        'min_release_amount, amount_limit, is_frozen) '
        'VALUES (?, ?, ?, ?, 100, 1, 5, 1, 1, ?, ?, ?, 9, ?, ?, ?, ?, ?, 0)',
        [contract_id, contract_no, contract_no, status, document_type_id,
         '2026-01-01', '2026-12-31', 'FOB', approval_status,
         over_release_mode, min_release_amount, amount_limit])


def _add_order_line(conn, line_id=31, qty=6, contract_line_id=11,
                    status='open', net_amount=0.0, unit_price=None,
                    order_id=1):
    conn.execute(
        'INSERT INTO purchase_order_lines (id, order_id, line_no, item_id, uom_id, '
        'contract_line_id, qty, unit_price, status, net_amount, requested_date) '
        'VALUES (?, ?, ?, 1, 3, ?, ?, ?, ?, ?, ?)',
        [line_id, order_id, str(line_id), contract_line_id, qty, unit_price,
         status, net_amount, '2026-06-01'])
    return {'id': line_id, 'order_id': order_id,
            'contract_line_id': contract_line_id, 'qty': qty,
            'unit_price': unit_price, 'uom_id': 3, 'status': status,
            'net_amount': net_amount}


def _seed_edge(conn, edge_id='e1', contract_line_id=11, target_id=31, qty=6,
               amount=0.0, sign='normal', status='active', rule_id=RULE_ID):
    """直接落一条释放边（等价于 sync_release_edge 成功后的库内形态）。"""
    conn.execute(
        'INSERT INTO doc_flow_edges (id, source_bo, source_id, source_item, '
        'target_bo, target_id, target_item, quantity, amount, currency, unit, '
        'quantity_sign, rule_id, derived_at, derived_by, status, pool) '
        "VALUES (?, 'purchase_contract_line', ?, '', 'purchase_order_line', ?, "
        "'', ?, ?, '1', '', ?, ?, '2026-06-01T00:00:00', 'test', ?, "
        "'purchase_contract')",
        [edge_id, str(contract_line_id), str(target_id), qty, amount, sign,
         rule_id, status])


def _consumed(ds, contract_line_id=11):
    rows = ds.query(
        'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
        'WHERE source_bo = ? AND source_id = ? AND pool = ?',
        ['purchase_contract_line', str(contract_line_id), 'purchase_contract'])
    return sum(float(r['consumed_qty'] or 0) for r in rows)


def _consumed_amount(ds, contract_line_id=11):
    rows = ds.query(
        'SELECT consumed_amount FROM v_doc_flow_consumed_amount '
        'WHERE source_bo = ? AND source_id = ? AND pool = ?',
        ['purchase_contract_line', str(contract_line_id), 'purchase_contract'])
    return sum(float(r['consumed_amount'] or 0) for r in rows)


# ---------------- 合同头不变量（C-PC-1/2/3/6/15） ----------------

def test_c_pc1_contract_no_immutable():
    _conn, ds = _build()
    old = {'id': 1, 'contract_no': 'PC-001', 'status': 'draft'}
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            dict(old, contract_no='PC-999'), old_data=old)
    assert ei.value.rule == 'C-PC-1'
    assert ei.value.field_name == 'contract_no'


def test_c_pc2_effective_to_not_before_from():
    _conn, ds = _build()
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            {'effective_from': '2026-02-01', 'effective_to': '2026-01-01'},
            is_create=True)
    assert ei.value.rule == 'C-PC-2'
    assert ei.value.field_name == 'effective_to'
    # 合法区间放行
    _guard(ds).validate_contract_write(
        {'effective_from': '2026-01-01', 'effective_to': '2026-01-01'},
        is_create=True)


def test_c_pc3_supplier_and_currency_locked_after_draft():
    _conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 1, 'contract_no': 'PC-001', 'status': 'active',
           'supplier_party_id': 100, 'currency_id': 1}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            dict(old, supplier_party_id=999), old_data=old)
    assert ei.value.rule == 'C-PC-3'
    assert ei.value.field_name == 'supplier_party_id'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(dict(old, currency_id=2), old_data=old)
    assert ei.value.rule == 'C-PC-3'
    assert ei.value.field_name == 'currency_id'
    # 草稿可改
    draft = dict(old, status='draft')
    guard.validate_contract_write(
        dict(draft, supplier_party_id=999, currency_id=2), old_data=draft)


def test_c_pc6_terminated_requires_reason():
    _conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 1, 'status': 'active'}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write({'status': 'terminated'}, old_data=old)
    assert ei.value.rule == 'C-PC-6'
    assert ei.value.field_name == 'terminated_reason'
    guard.validate_contract_write(
        {'status': 'terminated', 'terminated_reason': '供应商违约'},
        old_data=old)


def test_c_pc15_frozen_header_only_remark_editable():
    _conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 1, 'status': 'active', 'is_frozen': 1,
           'contract_title': '旧名', 'remark': '旧备注'}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            dict(old, contract_title='新名'), old_data=old)
    assert ei.value.rule == 'C-PC-15'
    assert ei.value.field_name == 'contract_title'
    # 只改备注放行
    guard.validate_contract_write(dict(old, remark='新备注'), old_data=old)


def test_c_pc15_frozen_blocks_line_write():
    conn, ds = _build()
    conn.execute('UPDATE purchase_contracts SET is_frozen = 1 WHERE id = 2')
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_line_write(
            {'contract_id': 2, 'line_no': '30', 'item_id': 1, 'uom_id': 3,
             'contract_qty': 2, 'line_type_id': 1}, is_create=True)
    assert ei.value.rule == 'C-PC-15'


# ---------------- C-PC-5 审批门禁 ----------------

def test_c_pc5_pending_and_rejected_block_activation():
    _conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 1, 'status': 'draft', 'approval_status': 'not_required'}
    for approval, hint in (('pending', '审批中'), ('rejected', '被驳回')):
        with pytest.raises(PurchaseContractGuardError) as ei:
            guard.validate_contract_write(
                {'id': 1, 'status': 'active', 'approval_status': approval},
                old_data=old)
        assert ei.value.rule == 'C-PC-5'
        assert ei.value.field_name == 'approval_status'
        assert hint in str(ei.value)


def test_c_pc5_approved_requires_approver_and_time():
    _conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 1, 'status': 'draft', 'approval_status': 'not_required'}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            {'id': 1, 'status': 'active', 'approval_status': 'approved'},
            old_data=old)
    assert ei.value.rule == 'C-PC-5'
    assert ei.value.field_name == 'approved_by'
    # approved + 审批人 / 时间 → 放行
    guard.validate_contract_write(
        {'id': 1, 'status': 'active', 'approval_status': 'approved',
         'approved_by': 77, 'approved_at': '2026-01-01 08:00:00'},
        old_data=old)


def test_c_pc5_threshold_zero_means_full_audit():
    """阈值 0（默认）= 全量必审：无 approval_status 的存量写路径直接拒绝。"""
    _conn, ds = _build(approval_threshold='0')
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            {'status': 'active', 'net_amount': 100}, is_create=True)
    assert ei.value.rule == 'C-PC-5'


def test_c_pc5_threshold_legacy_exempts_below():
    """spec §8：阈值 > 0 时低于阈值免审（直通），达到 / 超过才要求审批人。"""
    _conn, ds = _build(approval_threshold='1000')
    guard = _guard(ds)
    # 低于阈值 → 免审直通
    guard.validate_contract_write(
        {'status': 'active', 'net_amount': 999}, is_create=True)
    # 达到 / 超过阈值 → 必须审批人与时间
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            {'status': 'active', 'net_amount': 1500}, is_create=True)
    assert ei.value.rule == 'C-PC-5'
    guard.validate_contract_write(
        {'status': 'active', 'net_amount': 1500, 'approved_by': 77,
         'approved_at': '2026-01-01'}, is_create=True)


# ---------------- C-PC-9 续签链 ----------------

def test_c_pc9_previous_contract_self_and_cycle():
    conn, ds = _build()
    conn.execute(
        'INSERT INTO purchase_contracts (id, contract_no, status, '
        'supplier_party_id, purchase_org_id, org_id, currency_id, '
        'effective_from, effective_to, previous_contract_id) '
        "VALUES (3, 'PC-003', 'active', 100, 1, 1, 1, '2027-01-01', "
        "'2027-12-31', 1)")
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write({'id': 1, 'previous_contract_id': 1},
                                      old_data={'id': 1})
    assert ei.value.rule == 'C-PC-9'
    # 成环：1 → 3，而 3 已指向 1
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write({'id': 1, 'previous_contract_id': 3},
                                      old_data={'id': 1})
    assert ei.value.rule == 'C-PC-9'
    guard.validate_contract_write({'id': 1, 'previous_contract_id': None},
                                  old_data={'id': 1})


# ---------------- C-PC-12 重开 ----------------

def test_c_pc12_reopen_requires_reason_and_remaining():
    conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 1, 'status': 'closed', 'approval_status': 'not_required'}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write({'id': 1, 'status': 'active'},
                                      old_data=old)
    assert ei.value.rule == 'C-PC-12'
    assert ei.value.field_name == 'reopen_reason'

    # 有余量 + 原因 → 放行并清空旧审批缓存
    data = {'id': 1, 'status': 'active', 'reopen_reason': '客户追加需求'}
    guard.validate_contract_write(data, old_data=old)
    assert data['approval_status'] == 'not_required'

    # 余量为 0 → 拒绝重开
    _add_order_line(conn, line_id=31, qty=10)
    _seed_edge(conn, qty=10)
    assert _consumed(ds) == 10
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            {'id': 1, 'status': 'active', 'reopen_reason': '再开'},
            old_data=old)
    assert ei.value.rule == 'C-PC-12'
    assert ei.value.field_name == 'status'


# ---------------- C-PC-14 零行合同 ----------------

def test_c_pc14_empty_contract_cannot_activate():
    conn, ds = _build()
    _insert_contract(conn, contract_id=4, contract_no='PC-004', status='draft',
                     over_release_mode='block')
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            {'id': 4, 'status': 'active'},
            old_data={'id': 4, 'status': 'draft',
                      'approval_status': 'not_required'})
    assert ei.value.rule == 'C-PC-14'
    assert ei.value.field_name == 'status'


# ---------------- C-PC-16 金额上限 ----------------

def test_c_pc16_amount_limit_floors():
    conn, ds = _build()
    guard = _guard(ds)

    # 不得低于单次最小释放金额
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            {'amount_limit': 3, 'min_release_amount': 5}, is_create=True)
    assert ei.value.rule == 'C-PC-16'
    assert ei.value.field_name == 'amount_limit'

    # 不得低于已释放金额
    _add_order_line(conn, line_id=31, qty=6, net_amount=60, unit_price=12.5)
    _seed_edge(conn, qty=6, amount=60)
    assert _consumed_amount(ds) == 60
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            {'id': 1, 'amount_limit': 50}, old_data={'id': 1, 'status': 'active'})
    assert ei.value.rule == 'C-PC-16'
    assert '已释放金额' in str(ei.value)

    # 不得低于价值行合计
    conn.execute(
        'INSERT INTO purchase_contract_lines (id, contract_id, line_no, '
        'line_type_id, status, contract_qty, uom_id, unit_price, measure, '
        'contract_amount, item_id) '
        "VALUES (12, 1, '11', 1, 'open', 1, 3, 12.5, 'value', 100, 1)")
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_write(
            {'id': 1, 'amount_limit': 90}, old_data={'id': 1, 'status': 'active'})
    assert ei.value.rule == 'C-PC-16'
    assert '价值型行金额合计' in str(ei.value)

    # 恰好覆盖 → 放行
    guard.validate_contract_write(
        {'id': 1, 'amount_limit': 100}, old_data={'id': 1, 'status': 'active'})


# ---------------- 合同行（C-PC-7/8/10/11/13） ----------------

def _line_payload(**overrides):
    data = {'contract_id': 2, 'line_no': '30', 'item_id': 1, 'uom_id': 3,
            'contract_qty': 2, 'line_type_id': 1}
    data.update(overrides)
    return data


def test_c_pc7_line_write_requires_draft_header():
    _conn, ds = _build(contract_status='active')
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(contract_id=1), is_create=True)
    assert ei.value.rule == 'C-PC-7'
    assert ei.value.field_name == 'contract_id'
    # 删除行同样被拦（非 draft 头禁增删改行）
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            {'id': 11, 'contract_id': 1}, old_data={'id': 11, 'contract_id': 1},
            is_create=False)
    assert ei.value.rule == 'C-PC-7'


def test_c_pc7_line_dates_must_fall_in_header_range():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(line_from='2025-12-01'), is_create=True)
    assert ei.value.rule == 'C-PC-7'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(line_to='2027-01-01'), is_create=True)
    assert ei.value.rule == 'C-PC-7'
    guard.validate_contract_line_write(
        _line_payload(line_from='2026-03-01', line_to='2026-06-30'),
        is_create=True)


def test_c_pc8_service_fields():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(service_start_date='2026-06-01',
                          service_end_date='2026-05-01'), is_create=True)
    assert ei.value.rule == 'C-PC-8'
    assert ei.value.field_name == 'service_end_date'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(billing_method='bogus'), is_create=True)
    assert ei.value.rule == 'C-PC-8'
    assert ei.value.field_name == 'billing_method'
    guard.validate_contract_line_write(
        _line_payload(service_start_date='2026-05-01',
                      service_end_date='2026-06-01',
                      billing_method='fixed_price', unit_price=12.5),
        is_create=True)


def test_c_pc10_measure_and_contract_qty():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(measure='bogus'), is_create=True)
    assert ei.value.rule == 'C-PC-10'
    assert ei.value.field_name == 'measure'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(contract_qty=0), is_create=True)
    assert ei.value.rule == 'C-PC-10'
    assert ei.value.field_name == 'contract_qty'
    # value 行必须带正合同金额
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(measure='value', unit_price=12.5), is_create=True)
    assert ei.value.rule == 'C-PC-10'
    assert ei.value.field_name == 'contract_amount'
    guard.validate_contract_line_write(
        _line_payload(measure='value', contract_amount=100, unit_price=12.5),
        is_create=True)


def test_c_pc11_value_line_requires_unit_price():
    _conn, ds = _build()
    guard = _guard(ds)
    for price in (None, 0, -1):
        data = _line_payload(measure='value', contract_amount=100)
        if price is not None:
            data['unit_price'] = price
        with pytest.raises(PurchaseContractGuardError) as ei:
            guard.validate_contract_line_write(data, is_create=True)
        assert ei.value.rule == 'C-PC-11'
        assert ei.value.field_name == 'unit_price'


def test_c_pc13_billing_branches():
    _conn, ds = _build()
    guard = _guard(ds)
    # milestone 暂不支持
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(billing_method='milestone', unit_price=12.5),
            is_create=True)
    assert ei.value.rule == 'C-PC-13'
    # fixed_price 需单价
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(billing_method='fixed_price'), is_create=True)
    assert ei.value.rule == 'C-PC-13'
    assert ei.value.field_name == 'unit_price'
    # time_and_material 需合同金额
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_line_write(
            _line_payload(billing_method='time_and_material', unit_price=12.5),
            is_create=True)
    assert ei.value.rule == 'C-PC-13'
    assert ei.value.field_name == 'contract_amount'
    guard.validate_contract_line_write(
        _line_payload(billing_method='time_and_material', unit_price=12.5,
                      contract_amount=100), is_create=True)


# ---------------- 订单侧 G-PC-2/3/4/13（头） ----------------

def test_g_pc2_order_date_within_contract_range():
    _conn, ds = _build()
    guard = _guard(ds)
    base = {'contract_id': 1, 'supplier_party_id': 100, 'purchase_org_id': 1,
            'purchase_legal_entity_id': 5, 'currency_id': 1,
            'requested_date': '2026-06-01'}
    guard.validate_order_write(base, is_create=True)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(
            dict(base, requested_date='2027-01-01'), is_create=True)
    assert ei.value.rule == 'G-PC-2'
    assert ei.value.field_name == 'order_date'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(
            dict(base, requested_date='2025-12-01'), is_create=True)
    assert ei.value.rule == 'G-PC-2'


def test_g_pc3_g_pc4_g_pc13_order_header_consistency():
    _conn, ds = _build()
    guard = _guard(ds)
    base = {'contract_id': 1, 'supplier_party_id': 100, 'purchase_org_id': 1,
            'purchase_legal_entity_id': 5, 'currency_id': 1,
            'requested_date': '2026-06-01'}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(dict(base, supplier_party_id=999),
                                   is_create=True)
    assert ei.value.rule == 'G-PC-3'
    assert ei.value.field_name == 'supplier_party_id'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(dict(base, purchase_org_id=2), is_create=True)
    assert ei.value.rule == 'G-PC-4'
    assert ei.value.field_name == 'purchase_org_id'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(
            dict(base, purchase_legal_entity_id=9), is_create=True)
    assert ei.value.rule == 'G-PC-4'
    assert ei.value.field_name == 'purchase_legal_entity_id'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(dict(base, currency_id=2), is_create=True)
    assert ei.value.rule == 'G-PC-13'
    assert ei.value.field_name == 'currency_id'


def test_order_side_without_contract_is_noop():
    _conn, ds = _build()
    guard = _guard(ds)
    # 无 contract_id：不回读合同、不校验
    guard.validate_order_write(
        {'supplier_party_id': 999, 'currency_id': 2,
         'requested_date': '2027-01-01'}, is_create=True)
    # 无 contract_line_id：订单行零行为变化
    assert guard.validate_line_write(
        {'order_id': 1, 'qty': 999, 'unit_price': 1}, is_create=True) is None


# ---------------- 订单侧 G-PC-6/7/8 ----------------

def test_g_pc6_contract_must_be_active_when_linking():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write({'contract_id': 2}, is_create=True)
    assert ei.value.rule == 'G-PC-6'
    assert ei.value.field_name == 'contract_id'
    # 行侧：非 active 合同的行不能被引用
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'order_id': 1, 'contract_line_id': 21, 'qty': 5,
             'unit_price': 12.5, 'requested_date': '2026-06-01'}, is_create=True)
    assert ei.value.rule == 'G-PC-6'
    # 仅 link_changed 时判定：存量行未换挂 → 不拦（其它规则均满足）
    guard.validate_line_write(
        {'id': 41, 'order_id': 1, 'contract_line_id': 21, 'qty': 5,
         'unit_price': 12.5, 'requested_date': '2026-06-01'},
        old_data={'id': 41, 'order_id': 1, 'contract_line_id': 21, 'qty': 5,
                  'unit_price': 12.5},
        is_create=False)
    # 已确认订单不可改挂合同（存量已挂 A，改挂 B）
    conn = guard.ds.conn
    conn.execute("UPDATE purchase_orders SET status = 'confirmed' WHERE id = 1")
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(
            {'id': 1, 'contract_id': 1},
            old_data={'id': 1, 'contract_id': 2, 'status': 'confirmed'},
            is_create=False)
    assert ei.value.rule == 'G-PC-6'


def test_g_pc7_closed_contract_line_not_referencable():
    _conn, ds = _build(line_status='closed')
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_line_write(
            {'order_id': 1, 'contract_line_id': 11, 'qty': 5,
             'unit_price': 12.5}, is_create=True)
    assert ei.value.rule == 'G-PC-7'
    assert ei.value.field_name == 'contract_line_id'


def test_g_pc8_delete_only_draft_contract():
    conn, ds = _build()
    guard = _guard(ds)
    guard.validate_contract_delete(2)          # draft 可删
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_contract_delete(1)      # active 拒删
    assert ei.value.rule == 'G-PC-8'
    assert ei.value.field_name == 'id'


# ---------------- 订单侧 G-PC-1/5/11/12/14 ----------------

def test_g_pc1_over_release_block_and_self_exclusion():
    conn, ds = _build()
    _add_order_line(conn, line_id=31, qty=6)
    _seed_edge(conn, qty=6)
    guard = _guard(ds)
    assert _consumed(ds) == 6

    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'order_id': 1, 'contract_line_id': 11, 'qty': 9,
             'requested_date': '2026-06-01'}, is_create=True)
    assert ei.value.rule == 'G-PC-1'
    assert '可释放 4' in str(ei.value)

    # 自身已占用 6 先排除：10 放行，11 超量
    guard.validate_line_write(
        {'id': 31, 'order_id': 1, 'contract_line_id': 11, 'qty': 10},
        old_data={'id': 31, 'order_id': 1, 'contract_line_id': 11, 'qty': 6},
        is_create=False)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 31, 'order_id': 1, 'contract_line_id': 11, 'qty': 11},
            old_data={'id': 31, 'order_id': 1, 'contract_line_id': 11, 'qty': 6},
            is_create=False)
    assert ei.value.rule == 'G-PC-1'


def test_g_pc1_warn_mode_detaches():
    conn, ds = _build(over_release_mode='warn')
    _add_order_line(conn, line_id=31, qty=6, unit_price=12.5)
    _seed_edge(conn, qty=6)
    guard = _guard(ds)
    result = guard.validate_line_write(
        {'order_id': 1, 'contract_line_id': 11, 'qty': 9,
         'unit_price': 12.5, 'requested_date': '2026-06-01'}, is_create=True)
    assert result and result.get('detach') is True
    assert '超合同余量' in result.get('reason', '')


def test_g_pc5_min_release_qty_and_amount():
    _conn, ds = _build()
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'order_id': 1, 'contract_line_id': 11, 'qty': 4}, is_create=True)
    assert ei.value.rule == 'G-PC-5'
    assert ei.value.field_name == 'qty'
    guard.validate_line_write(
        {'order_id': 1, 'contract_line_id': 11, 'qty': 5}, is_create=True)

    # 头 min_release_amount：5 × 12.5 = 62.5 < 100
    conn, ds = _build(min_release_amount=100)
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_line_write(
            {'order_id': 1, 'contract_line_id': 11, 'qty': 5,
             'unit_price': 12.5, 'requested_date': '2026-06-01'},
            is_create=True)
    assert ei.value.rule == 'G-PC-5'
    assert '最小释放金额' in str(ei.value)


def test_g_pc9_line_category_mapping():
    conn, ds = _build()
    _types(conn, [
        (1, 'PCL_STD', 'purchase_contract', 'line', 'material'),
        (2, 'PCL_SVC', 'purchase_contract', 'line', 'service'),
        (3, 'POL_STD', 'purchase_order', 'line', 'material'),
        (4, 'POL_SVC', 'purchase_order', 'line', 'service'),
        (5, 'POL_AST', 'purchase_order', 'line', 'asset'),
    ])
    guard = _guard(ds)
    payload = {'order_id': 1, 'contract_line_id': 11, 'qty': 5,
               'requested_date': '2026-06-01'}

    # 物料合同行 → 物料 / 资产订单行均可
    guard.validate_line_write(dict(payload, line_type_id=3), is_create=True)
    guard.validate_line_write(dict(payload, line_type_id=5), is_create=True)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(dict(payload, line_type_id=4), is_create=True)
    assert ei.value.rule == 'G-PC-9'
    assert ei.value.field_name == 'line_type_id'

    # 服务合同行 → 只能服务订单行
    conn.execute('UPDATE purchase_contract_lines SET line_type_id = 2 WHERE id = 11')
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(dict(payload, line_type_id=3), is_create=True)
    assert ei.value.rule == 'G-PC-9'
    guard.validate_line_write(dict(payload, line_type_id=4), is_create=True)


def test_g_pc15_uom_must_match_contract_line():
    """G-PC-15：释放行单位必须与合同行一致（合同行 uom_id=3）。"""
    _conn, ds = _build()
    guard = _guard(ds)
    base = {'order_id': 1, 'contract_line_id': 11, 'qty': 5,
            'requested_date': '2026-06-01'}
    guard.validate_line_write(dict(base, uom_id=3), is_create=True)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(dict(base, uom_id=4), is_create=True)
    assert ei.value.rule == 'G-PC-15'
    assert ei.value.field_name == 'uom_id'


def test_g_pc16_item_must_match_contract_line():
    """G-PC-16：释放行物料必须与合同行一致；合同行无物料时不限（服务/文本行）。"""
    conn, ds = _build()
    guard = _guard(ds)
    base = {'order_id': 1, 'contract_line_id': 11, 'qty': 5,
            'requested_date': '2026-06-01'}
    guard.validate_line_write(dict(base, item_id=1), is_create=True)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(dict(base, item_id=2), is_create=True)
    assert ei.value.rule == 'G-PC-16'
    assert ei.value.field_name == 'item_id'
    conn.execute('UPDATE purchase_contract_lines SET item_id = NULL WHERE id = 11')
    guard.validate_line_write(dict(base, item_id=2), is_create=True)


def test_g_pc15_g_pc16_gated_by_link_or_qty_change():
    """单位 / 物料一致仅在建立关联或改数量时判定，改备注等无关字段不拦。"""
    _conn, ds = _build()
    guard = _guard(ds)
    old = {'id': 31, 'order_id': 1, 'contract_line_id': 11, 'qty': 6,
           'uom_id': 3, 'item_id': 1}
    assert guard.validate_line_write(
        {'id': 31, 'order_id': 1, 'contract_line_id': 11, 'qty': 6,
         'uom_id': 4, 'item_id': 2, 'description': '改备注'},
        old_data=old, is_create=False) is None


def test_line_defaults_carry_service_period():
    """服务期随释放带出，且不覆盖手工值。"""
    conn, ds = _build()
    conn.execute(
        "UPDATE purchase_contract_lines SET service_start_date = '2026-03-01', "
        "service_end_date = '2026-09-30', service_acceptance_required = 1 "
        "WHERE id = 11")
    guard = _guard(ds)
    defaults = guard.line_defaults({'contract_line_id': 11})
    assert defaults['service_start_date'] == '2026-03-01'
    assert defaults['service_end_date'] == '2026-09-30'
    manual = guard.line_defaults(
        {'contract_line_id': 11, 'service_start_date': '2026-04-01'})
    assert 'service_start_date' not in manual
    assert manual['service_end_date'] == '2026-09-30'


def test_order_defaults_carry_org_id():
    """业务实体随合同带出，手工值优先。"""
    _conn, ds = _build()
    guard = _guard(ds)
    assert guard.order_defaults({'contract_id': 1})['org_id'] == 1
    assert 'org_id' not in guard.order_defaults({'contract_id': 1, 'org_id': 7})


def test_g_pc4_order_business_entity_must_match_contract():
    """G-PC-4：订单业务实体与合同不一致即拦。"""
    _conn, ds = _build()
    guard = _guard(ds)
    base = {'contract_id': 1, 'supplier_party_id': 100, 'purchase_org_id': 1,
            'purchase_legal_entity_id': 5, 'currency_id': 1, 'org_id': 1,
            'requested_date': '2026-06-01'}
    guard.validate_order_write(dict(base), is_create=True)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_order_write(dict(base, org_id=2), is_create=True)
    assert ei.value.rule == 'G-PC-4'
    assert ei.value.field_name == 'org_id'


def test_g_pc11_value_cap_warn_block_and_head_limit():
    # 行 contract_amount 超限：block 抛错
    conn, ds = _build(measure='value', contract_amount=100, min_release_qty=0)
    _add_order_line(conn, line_id=31, qty=6, net_amount=75, unit_price=12.5)
    _seed_edge(conn, qty=6, amount=75)
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 32, 'order_id': 1, 'contract_line_id': 11, 'qty': 4,
             'unit_price': 12.5, 'requested_date': '2026-06-01'}, is_create=True)
    assert ei.value.rule == 'G-PC-11'
    assert '超合同行上限' in str(ei.value)

    # 行超限：warn 脱钩
    conn, ds = _build(measure='value', contract_amount=100, min_release_qty=0,
                      over_release_mode='warn')
    _add_order_line(conn, line_id=31, qty=6, net_amount=75, unit_price=12.5)
    _seed_edge(conn, qty=6, amount=75)
    guard = _guard(ds)
    result = guard.validate_line_write(
        {'id': 32, 'order_id': 1, 'contract_line_id': 11, 'qty': 4,
         'unit_price': 12.5, 'requested_date': '2026-06-01'}, is_create=True)
    assert result and result.get('detach') is True

    # 头 amount_limit 恒拦（warn 模式也不脱钩）
    conn, ds = _build(measure='value', contract_amount=1000, min_release_qty=0,
                      amount_limit=100, over_release_mode='warn')
    _add_order_line(conn, line_id=31, qty=6, net_amount=75, unit_price=12.5)
    _seed_edge(conn, qty=6, amount=75)
    guard = _guard(ds)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'id': 32, 'order_id': 1, 'contract_line_id': 11, 'qty': 4,
             'unit_price': 12.5, 'requested_date': '2026-06-01'}, is_create=True)
    assert ei.value.rule == 'G-PC-11'
    assert '合同金额上限' in str(ei.value)


def test_g_pc12_value_line_price_is_fixed():
    _conn, ds = _build(measure='value', contract_amount=1000,
                       min_release_qty=0)
    guard = _guard(ds)
    guard.validate_line_write(
        {'order_id': 1, 'contract_line_id': 11, 'qty': 6, 'unit_price': 12.5},
        is_create=True)
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            {'order_id': 1, 'contract_line_id': 11, 'qty': 6, 'unit_price': 11},
            is_create=True)
    assert ei.value.rule == 'G-PC-12'
    assert ei.value.field_name == 'unit_price'

    # 数量型不锁价
    _conn2, ds2 = _build()
    _guard(ds2).validate_line_write(
        {'order_id': 1, 'contract_line_id': 11, 'qty': 6, 'unit_price': 11},
        is_create=True)


def test_g_pc14_value_line_requires_order_price():
    _conn, ds = _build(measure='value', contract_amount=1000,
                       min_release_qty=0)
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_line_write(
            {'order_id': 1, 'contract_line_id': 11, 'qty': 6}, is_create=True)
    assert ei.value.rule == 'G-PC-14'
    assert ei.value.field_name == 'unit_price'


def test_g_pc3_g_pc4_g_pc13_order_line_fallbacks():
    conn, ds = _build()
    guard = _guard(ds)
    payload = {'order_id': 1, 'contract_line_id': 11, 'qty': 5,
               'requested_date': '2026-06-01'}

    conn.execute('UPDATE purchase_orders SET supplier_party_id = 999 WHERE id = 1')
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(payload, is_create=True)
    assert ei.value.rule == 'G-PC-3'
    conn.execute('UPDATE purchase_orders SET supplier_party_id = 100, '
                 'purchase_org_id = 2 WHERE id = 1')
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(payload, is_create=True)
    assert ei.value.rule == 'G-PC-4'
    conn.execute('UPDATE purchase_orders SET purchase_org_id = 1, '
                 'currency_id = 2 WHERE id = 1')
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(payload, is_create=True)
    assert ei.value.rule == 'G-PC-13'


def test_g_pc2_line_requested_date_range():
    _conn, ds = _build()
    guard = _guard(ds)
    base = {'order_id': 1, 'contract_line_id': 11, 'qty': 5}
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            dict(base, requested_date='2025-12-01'), is_create=True)
    assert ei.value.rule == 'G-PC-2'
    assert ei.value.field_name == 'requested_date'
    with pytest.raises(PurchaseContractGuardError) as ei:
        guard.validate_line_write(
            dict(base, requested_date='2027-01-01'), is_create=True)
    assert ei.value.rule == 'G-PC-2'


# ---------------- 引用取值（只填空不覆盖） ----------------

def test_reference_defaults_fill_blanks_only():
    _conn, ds = _build()
    guard = _guard(ds)

    order_defaults = guard.order_defaults({'contract_id': 1})
    assert order_defaults == {
        'payment_term_id': 9, 'incoterm_code': 'FOB', 'currency_id': 1,
        'supplier_party_id': 100, 'purchase_org_id': 1,
        'purchase_legal_entity_id': 5, 'org_id': 1}
    # 手工已填不覆盖
    assert guard.order_defaults(
        {'contract_id': 1, 'payment_term_id': 3, 'currency_id': 2}) == {
            'incoterm_code': 'FOB', 'supplier_party_id': 100,
            'purchase_org_id': 1, 'purchase_legal_entity_id': 5,
            'org_id': 1}
    assert guard.order_defaults({'order_no': 'PO-X'}) == {}

    line_defaults = guard.line_defaults({'contract_line_id': 11})
    assert line_defaults['unit_price'] == 12.5
    assert line_defaults['uom_id'] == 3
    assert line_defaults['tax_code_id'] == 7
    assert line_defaults['tax_rate_percent'] == 13
    assert 'price_source' not in line_defaults      # 无手填价 → 不标记 manual

    manual = guard.line_defaults({'contract_line_id': 11, 'unit_price': 99})
    assert 'unit_price' not in manual               # 手工价不覆盖
    assert manual['price_source'] == 'manual'
    assert guard.line_defaults({'order_id': 1}) == {}


# ---------------- 释放边（attach / 反冲 / 连续改量） ----------------

def test_consumed_views_aggregate_release_edges():
    """v_doc_flow_consumed_qty/_amount 对 normal / red 边的净额口径。"""
    conn, ds = _build()
    _seed_edge(conn, edge_id='e1', target_id=31, qty=6, amount=60)
    # 红字边以 rule_id 后缀锚定（uq_doc_flow_idem 七元组契约）
    _seed_edge(conn, edge_id='e2', target_id=31, qty=2, amount=20, sign='red',
               rule_id=RULE_ID + '#red:e1')
    _seed_edge(conn, edge_id='e3', target_id=32, qty=3, amount=30,
               status='cancelled')
    assert _consumed(ds) == 4
    assert _consumed_amount(ds) == 40


def test_release_edge_requantify_and_delete():
    conn, ds = _build()
    line = _add_order_line(conn, line_id=31, qty=6, net_amount=60)
    guard = _guard(ds)

    guard.sync_release_edge('crud_create', 31)
    assert _consumed(ds) == 6
    assert _consumed_amount(ds) == 60

    # 改量 6 → 8：先反冲 6 再 attach 8
    conn.execute('UPDATE purchase_order_lines SET qty = 8, net_amount = 80 '
                 'WHERE id = 31')
    guard.sync_release_edge('crud_update', 31, dict(line))
    assert _consumed(ds) == 8
    assert _consumed_amount(ds) == 80

    # 连续改量 8 → 9：每次都是新边（版本号防重放）
    conn.execute('UPDATE purchase_order_lines SET qty = 9, net_amount = 90 '
                 'WHERE id = 31')
    guard.sync_release_edge('crud_update', 31, dict(line, qty=8, net_amount=80))
    assert _consumed(ds) == 9
    assert _consumed_amount(ds) == 90

    # 取消 → 只反冲不 attach
    conn.execute("UPDATE purchase_order_lines SET status = 'cancelled' "
                 'WHERE id = 31')
    guard.sync_release_edge('crud_update', 31,
                            dict(line, qty=9, net_amount=90))
    assert _consumed(ds) == 0

    # 恢复后删除 → 归零
    conn.execute("UPDATE purchase_order_lines SET status = 'open', qty = 7, "
                 'net_amount = 70 WHERE id = 31')
    guard.sync_release_edge('crud_update', 31,
                            dict(line, qty=9, status='cancelled'))
    assert _consumed(ds) == 7
    guard.sync_release_edge('crud_delete', 31)
    assert _consumed(ds) == 0


# ---------------- 拦截器（异常映射 / 兜底 / 审批 / 释放边） ----------------

class _Meta:
    def __init__(self, object_id):
        self.id = object_id


class _Ctx:
    action = 'crud_create'
    old_data = None
    object_id = None
    result = None
    user_id = 'tester'

    def __init__(self, ds, object_id, params, action='crud_create',
                 old_data=None, object_id_value=None):
        self.data_source = ds
        self.meta_object = _Meta(object_id)
        self.action = action
        self.params = params
        self.old_data = old_data
        self.object_id = object_id_value
        self.extra = {}


def test_interceptor_maps_guard_error_to_validation_failed():
    _conn, ds = _build(contract_status='active')
    with pytest.raises(ValidationFailedError) as ei:
        PurchaseContractGuardInterceptor().before_action(
            _Ctx(ds, 'purchase_contract_line',
                 {'contract_id': 1, 'line_no': '30', 'item_id': 1, 'uom_id': 3,
                  'contract_qty': 2, 'line_type_id': 1}))
    assert ei.value.details[0]['rule'] == 'C-PC-7'
    assert ei.value.details[0]['field_name'] == 'contract_id'


def test_interceptor_resolves_default_line_type_on_create():
    conn, ds = _build()
    _types(conn, [(10, 'PC', 'purchase_contract', 'header', None),
                  (101, 'PCL_STD', 'purchase_contract', 'line', 'material')])
    conn.execute('UPDATE type_definitions SET default_type_id = 101 WHERE id = 10')
    conn.execute(
        'INSERT INTO line_type_assignments (id, document_type_id, item_group_id, '
        "specificity_rank, line_type_id, status) VALUES (1, 10, NULL, 100, 101, "
        "'active')")
    ctx = _Ctx(ds, 'purchase_contract_line',
               {'contract_id': 2, 'line_no': '30', 'item_id': 1, 'uom_id': 3,
                'contract_qty': 2})
    PurchaseContractGuardInterceptor().before_action(ctx)
    assert ctx.params['line_type_id'] == 101


_APPROVAL_TASKS_DDL = (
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


def _approval_tables(conn, seed=True, threshold=0.0):
    for _name, ddl in v178.TABLES:
        conn.execute(ddl)
    # v178 是历史快照 DDL；v278 / M5 之后审批步骤新增阶段与动作列
    for ddl in _APPROVAL_STEP_EXTRA_COLUMNS:
        conn.execute(ddl)
    conn.execute(_APPROVAL_TASKS_DDL[0])
    if not seed:
        return
    conn.execute(
        'INSERT INTO approval_policies '
        '(id, code, name, scope_bo, trigger_action, priority, status) '
        "VALUES (1, 'PC_APPROVAL_DEFAULT', '采购合同审批（默认）', "
        "'purchase_contract', 'submit', 100, 'active')")
    conn.execute(
        'INSERT INTO approval_policy_conditions '
        '(id, policy_id, group_no, logic, field_id, operator, value_number) '
        "VALUES (1, 1, 1, 'and', 'net_amount', '>=', ?)", [threshold])
    conn.execute(
        'INSERT INTO approval_policy_steps '
        '(id, policy_id, step_no, approver_type, approver_ref, approve_mode) '
        "VALUES (1, 1, 1, 'role', 'purchase_manager', 'any')")


def test_interceptor_no_policy_activation_exempt():
    conn, ds = _build()
    _approval_tables(conn, seed=False)
    ctx = _Ctx(ds, 'purchase_contract', {'id': 2, 'status': 'active'},
               action='crud_update',
               old_data={'id': 2, 'status': 'draft'}, object_id_value=2)
    PurchaseContractGuardInterceptor().before_action(ctx)
    assert ctx.params['approval_status'] == 'not_required'
    assert ctx.params['status'] == 'active'
    assert not ctx.extra

    ctx.result = SimpleNamespace(success=True, data=None)
    PurchaseContractGuardInterceptor().after_action(ctx)
    assert ds.query('SELECT id FROM tasks') == []


def test_interceptor_policy_hit_marks_pending_and_creates_task():
    conn, ds = _build()
    _approval_tables(conn, seed=True)
    conn.execute('UPDATE purchase_contracts SET net_amount = 1000 WHERE id = 2')
    ctx = _Ctx(ds, 'purchase_contract', {'id': 2, 'status': 'active'},
               action='crud_update',
               old_data={'id': 2, 'status': 'draft'}, object_id_value=2)
    PurchaseContractGuardInterceptor().before_action(ctx)
    assert ctx.params['approval_status'] == 'pending'
    assert ctx.params['status'] == 'draft'          # 状态不推进
    # 两段式建任务：写前登记统一键（document_approval_gate.DEFERRED_APPROVAL_KEY）
    from meta.services.document_approval_gate import DEFERRED_APPROVAL_KEY
    assert DEFERRED_APPROVAL_KEY in ctx.extra

    # pending 合同不得直接生效（C-PC-5）
    with pytest.raises(PurchaseContractGuardError) as ei:
        _guard(ds).validate_contract_write(
            {'id': 2, 'status': 'active', 'approval_status': 'pending'},
            old_data={'id': 2, 'status': 'draft'})
    assert ei.value.rule == 'C-PC-5'

    ctx.result = SimpleNamespace(success=True, data=None)
    PurchaseContractGuardInterceptor().after_action(ctx)
    rows = ds.query('SELECT type, status, doc_ref FROM tasks')
    assert len(rows) == 1
    assert rows[0]['type'] == 'approval'
    assert rows[0]['doc_ref'] == '2'


def test_interceptor_order_line_after_action_syncs_edge(monkeypatch):
    conn, ds = _build()
    _add_order_line(conn, line_id=31, qty=6, net_amount=60)
    calls = []
    monkeypatch.setattr(
        PurchaseContractGuardService, 'sync_release_edge',
        lambda self, action, line_id, old_data=None: calls.append(
            (action, line_id, old_data)))
    ctx = _Ctx(ds, 'purchase_order_line', {}, action='crud_create',
               object_id_value=31)
    PurchaseContractGuardInterceptor().after_action(ctx)
    assert calls == [('crud_create', 31, None)]

    # 合同头不触发释放边同步
    calls[:] = []
    PurchaseContractGuardInterceptor().after_action(
        _Ctx(ds, 'purchase_contract', {}, action='crud_update',
             object_id_value=2))
    assert calls == []


# ---------------- 合同行取价动作（Wave B / T5.4） ----------------

def _price_ds(contract_status='draft'):
    conn, ds = _build(contract_status=contract_status)
    conn.execute('CREATE TABLE currencies (id INTEGER PRIMARY KEY, code TEXT)')
    conn.execute("INSERT INTO currencies (id, code) VALUES (1, 'CNY')")
    return conn, ds


def test_price_line_action_writes_price_and_source(monkeypatch):
    _conn, ds = _price_ds()
    from meta.services import purchase_contract_price_action as act
    monkeypatch.setattr(act, '_get_ds', lambda: ds)
    monkeypatch.setattr(
        act._ContractLinePricingAdapter, '_resolve',
        lambda self, *a, **k: {'unit_price': 8.8,
                               'price_source': 'price_agreement',
                               'rate_table_id': None})

    result = act.purchase_contract_price_line_handler({'line_id': 11})

    assert result['success'] is True
    assert result['data']['price_source'] == 'price_agreement'
    row = ds.query('SELECT unit_price, price_source FROM purchase_contract_lines '
                   'WHERE id = 11')[0]
    assert float(row['unit_price']) == pytest.approx(8.8)
    assert row['price_source'] == 'price_agreement'


def test_price_line_action_no_hit_falls_back_manual(monkeypatch):
    _conn, ds = _price_ds()
    from meta.services import purchase_contract_price_action as act
    monkeypatch.setattr(act, '_get_ds', lambda: ds)
    monkeypatch.setattr(act._ContractLinePricingAdapter, '_resolve',
                        lambda self, *a, **k: None)

    result = act.purchase_contract_price_line_handler({'line_id': 11})

    assert result['success'] is True
    assert result['data']['price_source'] == 'manual'
    row = ds.query('SELECT unit_price, price_source FROM purchase_contract_lines '
                   'WHERE id = 11')[0]
    assert float(row['unit_price']) == pytest.approx(12.5)  # 原价保留
    assert row['price_source'] == 'manual'


def test_price_line_action_rejects_non_draft_contract(monkeypatch):
    _conn, ds = _price_ds(contract_status='active')
    from meta.services import purchase_contract_price_action as act
    monkeypatch.setattr(act, '_get_ds', lambda: ds)

    result = act.purchase_contract_price_line_handler({'line_id': 11})

    assert result['success'] is False
    assert result['code'] == 'NOT_PRICED'


def test_price_line_action_requires_line_id(monkeypatch):
    from meta.services import purchase_contract_price_action as act
    result = act.purchase_contract_price_line_handler({})
    assert result['success'] is False
    assert result['code'] == 'INVALID_ARGUMENT'


# ---------------- 派生余量字段（doc_flow_consumed） ----------------

def test_virtual_consumed_fields_use_purchase_contract_pool():
    """`computed_by: doc_flow_consumed` 必须按 BO 选池，不能用销售合同池。"""
    conn, ds = _build(contract_status='active')
    conn.execute(
        "INSERT INTO doc_flow_edges (id, source_bo, source_id, target_bo, "
        "target_id, quantity, amount, currency, quantity_sign, rule_id, "
        "status, pool, edge_kind) "
        "VALUES ('e-pc-1', 'purchase_contract_line', '11', "
        "'purchase_order_line', '99', 4, 50, 'CNY', 'normal', ?, "
        "'active', 'purchase_contract', 'normal')", [RULE_ID])

    from meta.services.computation_service import ComputationService
    records = [{'id': 11, 'measure': 'quantity', 'contract_qty': 10,
                'contract_amount': 0}]
    out = ComputationService().compute_by_semantics(
        'purchase_contract_line', records, data_source=ds)

    assert out[0]['released_qty'] == pytest.approx(4)
    assert out[0]['remaining_qty'] == pytest.approx(6)
    assert out[0]['released_amount'] == pytest.approx(50)
    assert out[0]['remaining_amount'] is None
