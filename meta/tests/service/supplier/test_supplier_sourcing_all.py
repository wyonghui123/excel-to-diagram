# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 本文件用裸 sqlite3 构造最小平台底座表 + 直接插入测试数据，
#   v325/v327 迁移函数本身以裸连接读写，测试必须复用同一临时库；不触碰生产库。
"""供应商寻源全链路验收（spec §11 / §16.2 / §17.3.3 / §18.3.1 / §19.3）

合并自:
  · test_supplier_sourcing.py（P0 迁移 / 发布 / 关闭 / 取消 / 转 RFQ / 报价修订 / 请购转寻源）
  · test_supplier_sourcing_flow.py（v327 单据流规则与边回填）
  · test_supplier_sourcing_import.py（受限 Excel 导入 I1-I6 + 端点上传）

依据：
  - `meta/migrations/v325__supplier_sourcing.py`（表 / 列 / 索引 / 种子）
  - `meta/migrations/v327__supplier_sourcing_flow.py`（单据流规则 / 边回填）
  - `meta/services/supplier_negotiation_service.py` / `supplier_response_service.py`
  - spec.md §6.1 / §6.2 / §11 / §16.2 / §19.3

口径：
  · 每个用例独立临时库（`tmp_path`），先建最小平台底座表再跑真实 `migrate`；
  · 迁移幂等：连跑两次，第二次不得出现 `[NEW]`，`verify()` 必须为 True；
  · 报价修订 N-24：同供应商 `revision_no` 递增，有效响应只取最新且排除 withdrawn。

本文件同时提供 `build_db / create_negotiation / add_response` 等夹具函数，
供 `test_supplier_compare_api.py` 与 `test_supplier_award_all.py` 复用，避免
多份 DDL 漂移。
"""

import io
import itertools
import json
import sqlite3
from contextlib import redirect_stdout
from types import SimpleNamespace

import pytest
from flask import Flask
from openpyxl import Workbook

import meta.api.decorators as api_decorators
import meta.services.auth_middleware as auth_mw
from meta.api.supplier_sourcing_api import (
    init_supplier_sourcing_services,
    supplier_sourcing_bp,
)
from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.migrations import v231__doc_flow_transfer_doc_rules as v231
from meta.migrations import v325__supplier_sourcing as v325
from meta.migrations import v327__supplier_sourcing_flow as v327
from meta.migrations import v573__supplier_negotiation_bidding_closed as v573
from meta.services.doc_flow_service import DocFlowService
from meta.services.stage_indicator_service import describe_stages
from meta.services.supplier_award_service import award
from meta.services.supplier_negotiation_service import (
    SupplierSourcingError,
    cancel,
    close,
    convert_to_rfq,
    create_negotiation as create_negotiation_record,
    create_from_requisition as create_from_requisition_record,
    effective_responses,
    publish,
    start_evaluation,
)
from meta.services.supplier_response_service import (
    submit_response,
    withdraw_response,
)
from meta.services.supplier_sourcing_import_service import (
    LINE_OBJECT,
    SUPPLIER_OBJECT,
    import_children,
)
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.shared.db_schema import create_audit_logs

pytestmark = pytest.mark.integration

STAMP = '2026-11-20 10:00:00'
DUE_FUTURE = '2099-01-01 00:00:00'
DUE_PAST = '2020-01-01 00:00:00'

SUPPLIER_A = 501
SUPPLIER_B = 502
OTHER_SUPPLIER = 999

_negotiation_seq = itertools.count(1)

# ---------------------------------------------------------------------------
# 最小平台底座（只含 v325 迁移与服务链路真正读写的表）
# ---------------------------------------------------------------------------
BASE_SCHEMA = """
CREATE TABLE rate_tables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT,
    type VARCHAR(20) NOT NULL DEFAULT 'standard' CHECK (type IN ('standard', 'contract', 'promotion')),
    scope_bo TEXT,
    status TEXT NOT NULL DEFAULT 'draft',
    currency TEXT,
    owner_org_id INTEGER,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    UNIQUE (tenant_id, code)
);
CREATE TABLE rate_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    rate_table_id INTEGER,
    key_schema_id INTEGER,
    keys TEXT,
    rate_type_id INTEGER,
    rate REAL,
    currency TEXT,
    rate_qty REAL,
    qty_from REAL,
    qty_to REAL,
    valid_from TEXT,
    valid_to TEXT,
    status TEXT DEFAULT 'active',
    priority INTEGER DEFAULT 100,
    hit_policy TEXT,
    distribution_basis TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_no TEXT NOT NULL UNIQUE,
    order_date TEXT,
    status TEXT DEFAULT 'draft',
    supplier_party_id INTEGER,
    org_id INTEGER,
    purchase_org_id INTEGER,
    currency_id INTEGER,
    payment_term_id INTEGER,
    incoterm_code TEXT,
    description TEXT,
    created_by TEXT,
    created_at TEXT,
    updated_at TEXT,
    version INTEGER NOT NULL DEFAULT 0,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE purchase_order_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL,
    line_no TEXT,
    line_type_id INTEGER,
    item_id INTEGER,
    description TEXT,
    qty REAL,
    uom_id INTEGER,
    unit_price REAL,
    net_amount REAL,
    tax_code_id INTEGER,
    tax_base_amount REAL DEFAULT 0,
    tax_rate_percent REAL,
    tax_amount REAL DEFAULT 0,
    gross_amount REAL DEFAULT 0,
    price_source TEXT,
    created_by TEXT,
    created_at TEXT,
    updated_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE type_definitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    scope_bo TEXT,
    level TEXT,
    document_category TEXT,
    document_role TEXT,
    direction INTEGER,
    is_default INTEGER DEFAULT 0,
    status TEXT DEFAULT 'active',
    description TEXT,
    line_category TEXT,
    delivery_relevant INTEGER,
    number_sequence_id INTEGER,
    created_at TEXT
);
CREATE TABLE number_sequences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    pattern TEXT,
    scope_fields TEXT,
    date_field TEXT,
    start_value INTEGER,
    on_exhaust TEXT,
    preview TEXT,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE,
    name TEXT,
    resource_type TEXT,
    action TEXT
);
CREATE TABLE control_parameter_defs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    domain TEXT,
    value_type TEXT,
    target_bo TEXT,
    default_value TEXT,
    description TEXT,
    status TEXT DEFAULT 'active',
    created_at TEXT
);
CREATE TABLE approval_policies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    scope_bo TEXT,
    trigger_action TEXT,
    priority INTEGER,
    status TEXT DEFAULT 'active',
    description TEXT,
    created_at TEXT
);
CREATE TABLE approval_policy_conditions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER,
    group_no INTEGER,
    logic TEXT,
    field_id TEXT,
    operator TEXT,
    value_number REAL,
    created_at TEXT
);
CREATE TABLE approval_policy_steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    policy_id INTEGER,
    step_no INTEGER,
    approver_type TEXT,
    approver_ref TEXT,
    approve_mode TEXT,
    created_at TEXT
);
CREATE TABLE menus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    menu_code TEXT UNIQUE,
    menu_name TEXT,
    menu_path TEXT,
    page_type TEXT,
    object_types TEXT,
    primary_object_type TEXT,
    bo_bindings TEXT,
    required_permissions TEXT,
    parent_menu TEXT,
    icon TEXT,
    color TEXT,
    description TEXT,
    sort_order INTEGER,
    is_active INTEGER DEFAULT 1,
    show_in_sidebar INTEGER DEFAULT 1,
    auto_generated INTEGER DEFAULT 0
);
CREATE TABLE parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    status TEXT DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE uoms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT
);
CREATE TABLE currencies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE key_schemas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT
);
CREATE TABLE rate_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    name TEXT,
    rate_class TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


# ---------------------------------------------------------------------------
# 夹具辅助（非 test_ 前缀，供其他测试文件复用）
# ---------------------------------------------------------------------------

def make_base_db(path):
    """建最小底座表（不清库，调用方保证 path 是新建临时库）。"""
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(BASE_SCHEMA)
        create_audit_logs(conn)
        conn.commit()
    finally:
        conn.close()


def migrate_quietly(path):
    """跑 v325 迁移并吞掉打印；返回 (ok, output)。"""
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        ok = v325.migrate(path, skip_backup=True)
    return ok, buffer.getvalue()


def seed_master_data(conn):
    """补供应商 / 单位 / 币种 / 价格索引 / PO 序列等主数据。"""
    conn.execute("INSERT OR IGNORE INTO parties (id, code, name, status) "
                 "VALUES (?, 'SUP-A', '甲供应商', 'active')", [SUPPLIER_A])
    conn.execute("INSERT OR IGNORE INTO parties (id, code, name, status) "
                 "VALUES (?, 'SUP-B', '乙供应商', 'active')", [SUPPLIER_B])
    conn.execute("INSERT OR IGNORE INTO parties (id, code, name, status) "
                 "VALUES (?, 'SUP-X', '其他供应商', 'active')", [OTHER_SUPPLIER])
    conn.execute("INSERT OR IGNORE INTO uoms (id, code, name) VALUES (3, 'PCS', '件')")
    conn.execute("INSERT OR IGNORE INTO currencies (id, code, name) "
                 "VALUES (1, 'CNY', '人民币')")
    conn.execute("INSERT OR IGNORE INTO key_schemas (id, code, name) "
                 "VALUES (1, 'KS-STD', '标准键模式')")
    conn.execute("INSERT OR IGNORE INTO rate_types (id, code, name, rate_class) "
                 "VALUES (1, 'PRICE_STD', '标准价', 'price')")
    cursor = conn.execute(
        "INSERT INTO number_sequences (code, name, pattern, date_field, "
        " start_value, on_exhaust, status) "
        "VALUES ('PO', '采购订单编号', 'PO-{DATE:yyyymmdd}-{SEQ:4}', "
        "'order_date', 1, 'error', 'active')")
    sequence_id = cursor.lastrowid
    conn.execute(
        "INSERT INTO type_definitions (code, name, scope_bo, level, direction, "
        " is_default, status, number_sequence_id) "
        "VALUES ('PO_STD', '标准采购订单', 'purchase_order', 'header', 1, 1, "
        "'active', ?)", [sequence_id])
    conn.execute(
        "INSERT INTO type_definitions (code, name, scope_bo, level, line_category, "
        " delivery_relevant, status) "
        "VALUES ('PO_GOODS', '物料行', 'purchase_order', 'line', 'material', 1, "
        "'active')")
    conn.commit()


_TEMPLATE_PATH = None


def _build_template_db():
    """底座表 + 真实 v325 迁移 + 主数据，只建一次，用例复制模板。"""
    import os
    import tempfile

    fd, path = tempfile.mkstemp(suffix='.db')
    os.close(fd)
    make_base_db(path)
    ok, _output = migrate_quietly(path)
    assert ok is True, 'v325 迁移失败'
    assert v573.migrate(path, skip_backup=True) is True, 'v573 迁移失败'
    conn = sqlite3.connect(str(path), isolation_level=None)
    try:
        seed_master_data(conn)
    finally:
        conn.close()
    return path


def build_db(tmp_path, name='supplier_sourcing.db'):
    """复制模板库（底座 + v325 迁移 + 主数据）到 tmp_path；返回 (conn, MemDS)。"""
    global _TEMPLATE_PATH
    from meta.tests.shared.db_schema import copy_sqlite_file

    if _TEMPLATE_PATH is None:
        _TEMPLATE_PATH = _build_template_db()
    path = tmp_path / name
    copy_sqlite_file(_TEMPLATE_PATH, path)
    conn = sqlite3.connect(str(path), isolation_level=None)
    return conn, MemDS(conn)


def create_negotiation(ds, *, negotiation_type='rfq', status='draft',
                       visibility_mode='sealed', due_at=DUE_FUTURE,
                       award_outcome='po', allow_over_award=0,
                       allow_late_response=0, currency_id=1,
                       line_qtys=(100,), supplier_ids=(SUPPLIER_A, SUPPLIER_B),
                       title='测试询价'):
    """插入一张谈判头 + 若干报价行 + 受邀供应商；返回 (id, [line_id])。"""
    negotiation_no = 'RFQ-T{0:05d}'.format(next(_negotiation_seq))
    cursor = ds.execute(
        'INSERT INTO supplier_negotiations (negotiation_no, title, '
        ' negotiation_type, status, purchase_org_id, buyer_user_id, currency_id, '
        ' due_at, visibility_mode, allow_late_response, allow_over_award, '
        ' award_outcome, created_by, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, 1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [negotiation_no, title, negotiation_type, status, currency_id, due_at,
         visibility_mode, allow_late_response, allow_over_award, award_outcome,
         'tester', STAMP, STAMP])
    negotiation_id = cursor.lastrowid

    line_ids = []
    for line_no, qty in enumerate(line_qtys, start=1):
        line_cursor = ds.execute(
            'INSERT INTO supplier_negotiation_lines (negotiation_id, line_no, '
            ' line_type, item_id, description, uom_id, qty, status, created_by, '
            ' created_at, updated_at) '
            "VALUES (?, ?, 'goods', ?, ?, 3, ?, 'open', 'tester', ?, ?)",
            [negotiation_id, line_no, 900 + line_no, '物料{0}'.format(line_no),
             qty, STAMP, STAMP])
        line_ids.append(line_cursor.lastrowid)

    for supplier_id in supplier_ids:
        ds.execute(
            'INSERT INTO supplier_negotiation_suppliers (negotiation_id, '
            ' supplier_party_id, invitation_status, invited_at, created_by, '
            ' created_at, updated_at) '
            "VALUES (?, ?, 'invited', ?, 'tester', ?, ?)",
            [negotiation_id, supplier_id, STAMP, STAMP, STAMP])
    ds.commit()
    return negotiation_id, line_ids


def add_response(ds, negotiation_id, supplier_party_id, revision_no, lines,
                 status='submitted', currency_id=1):
    """直接插入一份报价（绕开服务，便于构造任意修订 / 状态组合）。

    lines: [(negotiation_line_id, qty, unit_price), ...]
    """
    response_no = 'T{0}-S{1}-V{2}'.format(negotiation_id, supplier_party_id,
                                          revision_no)
    cursor = ds.execute(
        'INSERT INTO supplier_responses (response_no, negotiation_id, '
        ' supplier_party_id, revision_no, status, submitted_at, currency_id, '
        ' created_by, created_at, updated_at) '
        "VALUES (?, ?, ?, ?, ?, ?, ?, 'tester', ?, ?)",
        [response_no, negotiation_id, supplier_party_id, revision_no, status,
         STAMP, currency_id, STAMP, STAMP])
    response_id = cursor.lastrowid
    for negotiation_line_id, qty, unit_price in lines:
        ds.execute(
            'INSERT INTO supplier_response_lines (response_id, '
            ' negotiation_line_id, qty, unit_price, award_status, awarded_qty, '
            ' created_by, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, 'none', 0, 'tester', ?, ?)",
            [response_id, negotiation_line_id, qty, unit_price, STAMP, STAMP])
    ds.commit()
    return response_id


def response_line_id_of(ds, response_id, negotiation_line_id):
    rows = ds.query(
        'SELECT id FROM supplier_response_lines WHERE response_id = ? '
        ' AND negotiation_line_id = ?', [response_id, negotiation_line_id])
    assert rows, '响应行不存在'
    return int(rows[0]['id'])


# ---------------------------------------------------------------------------
# 迁移
# ---------------------------------------------------------------------------

def test_v325_migration_tables_columns_and_enum(tmp_path):
    """5 张新表 / 4 个归属列 / rate_tables.type 含 quotation；verify 通过。"""
    path = tmp_path / 'migrate.db'
    make_base_db(path)
    ok, output = migrate_quietly(path)
    assert ok is True, output

    conn = sqlite3.connect(str(path))
    try:
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
        for table in v325.NEW_TABLES:
            assert table in tables, '缺少表 %s' % table

        def columns(table):
            return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}

        assert 'source_negotiation_id' in columns('rate_tables')
        assert 'supplier_party_id' in columns('rate_tables')
        assert 'source_response_line_id' in columns('rate_records')
        assert 'source_quotation_line_id' in columns('purchase_order_lines')

        rate_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' "
            "AND name = 'rate_tables'").fetchone()[0]
        assert "'quotation'" in rate_sql
        # 重建后原有索引不得丢失
        rate_indexes = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' "
            "AND tbl_name = 'rate_tables'")}
        for index_name in ('idx_rate_table_code', 'idx_rate_table_status',
                           'idx_rate_table_currency', 'idx_rate_tables_name',
                           'idx_rate_tables_tenant'):
            assert index_name in rate_indexes, '重建后缺少索引 %s' % index_name
        # 新枚举可实际写入
        conn.execute("INSERT INTO rate_tables (code, name, type) "
                     "VALUES ('Q-TEST', '报价表', 'quotation')")
        conn.commit()

        # 种子：权限 / 参数 / 序列 / 审批策略 / 菜单
        assert conn.execute(
            "SELECT COUNT(1) FROM permissions WHERE code LIKE 'supplier_%'"
        ).fetchone()[0] == 11
        assert conn.execute(
            "SELECT COUNT(1) FROM control_parameter_defs "
            "WHERE code LIKE 'supplier_sourcing.%'").fetchone()[0] == 3
        assert {row[0] for row in conn.execute(
            "SELECT code FROM number_sequences WHERE code IN ('RFQ', 'RFI')")} \
            == {'RFQ', 'RFI'}
        assert conn.execute(
            "SELECT COUNT(1) FROM approval_policies WHERE code = 'SN_AWARD'"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(1) FROM menus WHERE menu_code = 'supplier-sourcing'"
        ).fetchone()[0] == 1
    finally:
        conn.close()

    assert v325.verify(path) is True


def test_v325_migration_is_idempotent(tmp_path):
    """连跑两次：第二次全部 SKIP（无 [NEW]），verify 仍为 True。"""
    path = tmp_path / 'migrate_twice.db'
    make_base_db(path)
    ok_first, first = migrate_quietly(path)
    ok_second, second = migrate_quietly(path)
    assert ok_first is True, first
    assert ok_second is True, second
    assert '[NEW]' not in second, '第二次迁移仍有新增输出:\n%s' % second
    assert second.count('[SKIP]') >= 5
    assert v325.verify(path) is True


# ---------------------------------------------------------------------------
# 发布校验
# ---------------------------------------------------------------------------

def _publish_error(ds, negotiation_id):
    with pytest.raises(SupplierSourcingError) as excinfo:
        publish(ds, negotiation_id, user_id=1)
    return excinfo.value


def test_publish_requires_at_least_one_line(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _ = create_negotiation(
            ds, line_qtys=(), supplier_ids=(SUPPLIER_A,))
        error = _publish_error(ds, negotiation_id)
        assert error.code == 'NO_NEGOTIATION_LINES'
    finally:
        conn.close()


def test_publish_requires_invited_supplier(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _ = create_negotiation(ds, supplier_ids=())
        error = _publish_error(ds, negotiation_id)
        assert error.code == 'NO_INVITED_SUPPLIERS'
    finally:
        conn.close()


def test_publish_requires_due_at(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _ = create_negotiation(ds, due_at='')
        error = _publish_error(ds, negotiation_id)
        assert error.code == 'DUE_AT_REQUIRED'
    finally:
        conn.close()


def test_publish_writes_published_at(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _ = create_negotiation(ds)
        row = publish(ds, negotiation_id, user_id=1, now=STAMP)
        assert row['status'] == 'published'
        assert row['published_at'] == STAMP
        audit = ds.query(
            "SELECT extra_data FROM audit_logs WHERE object_type = "
            "'supplier_negotiation' AND action = 'publish' AND object_id = ?",
            [negotiation_id])
        assert audit and json.loads(audit[0]['extra_data'])['to_status'] == 'published'
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 关闭 / 取消
# ---------------------------------------------------------------------------

def test_close_only_from_published(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _ = create_negotiation(ds)
        with pytest.raises(SupplierSourcingError) as excinfo:
            close(ds, negotiation_id)
        assert excinfo.value.code == 'INVALID_STATUS'
        assert excinfo.value.status_code == 409

        publish(ds, negotiation_id, user_id=1, now=STAMP)
        row = close(ds, negotiation_id, user_id=1, now=STAMP)
        assert row['status'] == 'bidding_closed'
        assert row['closed_at'] == STAMP
    finally:
        conn.close()


def test_cancel_cancels_header_and_lines(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, _ = create_negotiation(ds, line_qtys=(10, 20))
        row = cancel(ds, negotiation_id, user_id=1, reason='价格不合适')
        assert row['status'] == 'cancelled'
        line_statuses = {item['status'] for item in ds.query(
            'SELECT status FROM supplier_negotiation_lines WHERE negotiation_id = ?',
            [negotiation_id])}
        assert line_statuses == {'cancelled'}
        audit = ds.query(
            "SELECT extra_data FROM audit_logs WHERE action = 'cancel' "
            'AND object_id = ?', [negotiation_id])
        assert json.loads(audit[0]['extra_data'])['reason'] == '价格不合适'

        # 已取消不再允许重复取消
        with pytest.raises(SupplierSourcingError) as excinfo:
            cancel(ds, negotiation_id, user_id=1)
        assert excinfo.value.code == 'INVALID_STATUS'
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 转 RFQ
# ---------------------------------------------------------------------------

def test_convert_to_rfq_creates_new_draft_revision(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, line_ids = create_negotiation(ds, line_qtys=(10, 20))
        result = convert_to_rfq(ds, negotiation_id, user_id=1)
        assert result['id'] != negotiation_id
        assert result['revision_no'] == 2
        assert result['negotiation_no'].startswith('RFQ-')

        new_row = ds.query('SELECT * FROM supplier_negotiations WHERE id = ?',
                           [result['id']])[0]
        assert new_row['status'] == 'draft'
        assert new_row['parent_negotiation_id'] == negotiation_id
        assert new_row['revision_no'] == 2
        assert new_row['negotiation_type'] == 'rfq'

        new_lines = ds.query(
            'SELECT id, line_no, qty FROM supplier_negotiation_lines '
            'WHERE negotiation_id = ? ORDER BY line_no', [result['id']])
        assert len(new_lines) == len(line_ids)
        assert [line['qty'] for line in new_lines] == [10, 20]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 报价修订（N-24）
# ---------------------------------------------------------------------------

def test_submit_response_increments_revision(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, line_ids = create_negotiation(ds, status='published')
        payload = {'supplier_party_id': SUPPLIER_A,
                   'lines': [{'negotiation_line_id': line_ids[0],
                              'qty': 100, 'unit_price': 10}]}
        first = submit_response(ds, negotiation_id, payload, user_id=1)
        second = submit_response(
            ds, negotiation_id,
            {'supplier_party_id': SUPPLIER_A,
             'lines': [{'negotiation_line_id': line_ids[0],
                        'qty': 100, 'unit_price': 9}]},
            user_id=1)
        assert (first['revision_no'], second['revision_no']) == (1, 2)
        assert second['response_no'].endswith('-R2')
    finally:
        conn.close()


def test_effective_responses_latest_only_and_excludes_withdrawn(tmp_path):
    conn, ds = build_db(tmp_path)
    try:
        negotiation_id, line_ids = create_negotiation(ds, status='published')
        line_id = line_ids[0]
        # 供应商 A：两次修订；供应商 B：一次
        rev1 = add_response(ds, negotiation_id, SUPPLIER_A, 1,
                            [(line_id, 100, 10)])
        rev2 = add_response(ds, negotiation_id, SUPPLIER_A, 2,
                            [(line_id, 100, 12)])
        rev_b = add_response(ds, negotiation_id, SUPPLIER_B, 1,
                             [(line_id, 100, 11)])

        effective = effective_responses(ds, negotiation_id)
        assert {row['id'] for row in effective} == {rev2, rev_b}
        assert rev1 not in {row['id'] for row in effective}

        # 撤回最新修订 → N-24 口径下该供应商不再有有效响应
        withdraw_response(ds, rev2, user_id=1)
        effective = effective_responses(ds, negotiation_id)
        assert {row['id'] for row in effective} == {rev_b}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# stage_indicator：props.stages 内联阶段（spec §10）
# ---------------------------------------------------------------------------

class _NoDb:
    """内联阶段分支不应触库：任何数据源调用都视为失败。"""

    def query(self, *args, **kwargs):
        raise AssertionError('内联阶段分支不应访问数据源')


def test_describe_stages_inline_stages_does_not_touch_data_source():
    """对象 YAML 内联 stages 时，用 record 当前值定位下标，无需 stages_source。"""
    meta_obj = SimpleNamespace(
        ui_view_config=SimpleNamespace(detail=SimpleNamespace(tabs=[
            SimpleNamespace(type='stage_indicator', props={
                'current_field': 'status',
                'stages': [
                    {'code': 'draft', 'label': '草稿'},
                    {'code': 'published', 'label': '已发布'},
                ],
            }),
        ])))

    info = describe_stages(_NoDb(), meta_obj, {'status': 'published'})

    assert info is not None
    assert info['current'] == 'published'
    assert info['current_index'] == 1
    assert info['total'] == 2
    assert [stage['value'] for stage in info['stages']] == ['draft', 'published']


# ---------------------------------------------------------------------------
# 组合创建（spec §17.3.1 / P1-1）
# ---------------------------------------------------------------------------

def _create_payload(lines=None):
    return {
        'title': '液压件年度询价',
        'negotiation_type': 'rfq',
        'purchase_org_id': 1,
        'buyer_user_id': 1,
        'currency_id': 1,
        'due_at': DUE_FUTURE,
        'visibility_mode': 'sealed',
        'lines': lines if lines is not None else [
            {'description': '液压泵', 'uom_id': 3, 'qty': 10, 'item_id': 101},
            {'description': '密封圈', 'uom_id': 3, 'qty': 5},
        ],
        'supplier_ids': [SUPPLIER_A, SUPPLIER_B, SUPPLIER_A],
    }


def test_create_negotiation_writes_header_lines_and_suppliers(tmp_path):
    """头 + 行 + 受邀供应商单事务写入，供应商去重，写 create 审计。"""
    _conn, ds = build_db(tmp_path, 'create_ok.db')

    result = create_negotiation_record(ds, _create_payload(),
                                       user_id='tester', now=STAMP)

    assert result['negotiation_no'].startswith('RFQ-')
    assert result['status'] == 'draft'
    header = ds.query('SELECT * FROM supplier_negotiations WHERE id = ?',
                      [result['negotiation_id']])[0]
    assert header['status'] == 'draft'
    assert header['visibility_mode'] == 'sealed'
    assert header['revision_no'] == 1
    assert header['created_by'] == 'tester'

    lines = ds.query(
        'SELECT * FROM supplier_negotiation_lines WHERE negotiation_id = ? '
        'ORDER BY line_no', [result['negotiation_id']])
    assert [row['line_no'] for row in lines] == [1, 2]
    assert [float(row['qty']) for row in lines] == [10.0, 5.0]
    assert {row['status'] for row in lines} == {'open'}

    suppliers = ds.query(
        'SELECT * FROM supplier_negotiation_suppliers WHERE negotiation_id = ?',
        [result['negotiation_id']])
    assert len(suppliers) == 2
    assert {row['supplier_party_id'] for row in suppliers} == {SUPPLIER_A, SUPPLIER_B}
    assert {row['invitation_status'] for row in suppliers} == {'invited'}

    audits = ds.query(
        "SELECT * FROM audit_logs WHERE object_type = 'supplier_negotiation' "
        "AND object_id = ? AND action = 'create'", [result['negotiation_id']])
    assert len(audits) == 1


def test_create_negotiation_requires_lines(tmp_path):
    """无需求行直接拒绝，且不产生任何头记录。"""
    _conn, ds = build_db(tmp_path, 'create_no_lines.db')

    with pytest.raises(SupplierSourcingError) as exc:
        create_negotiation_record(ds, _create_payload(lines=[]))

    assert exc.value.code == 'VALIDATION_FAILED'
    assert exc.value.extra.get('field') == 'lines'
    assert ds.query('SELECT COUNT(*) AS c FROM supplier_negotiations')[0]['c'] == 0


def test_create_negotiation_is_atomic_on_invalid_line(tmp_path):
    """任一行非法时整单不落库（校验先于写库）。"""
    _conn, ds = build_db(tmp_path, 'create_bad_line.db')
    payload = _create_payload(lines=[
        {'description': '液压泵', 'uom_id': 3, 'qty': 10},
        {'description': '密封圈', 'uom_id': 3, 'qty': 0},
    ])

    with pytest.raises(SupplierSourcingError) as exc:
        create_negotiation_record(ds, payload)

    assert exc.value.code == 'VALIDATION_FAILED'
    assert exc.value.extra.get('field') == 'lines[2].qty'
    for table in ('supplier_negotiations', 'supplier_negotiation_lines',
                  'supplier_negotiation_suppliers'):
        assert ds.query('SELECT COUNT(*) AS c FROM {0}'.format(table))[0]['c'] == 0


# ---------------------------------------------------------------------------
# 请购转寻源（spec §17.3.2）
# ---------------------------------------------------------------------------

def _insert_requisition(ds, status='approved'):
    # 该测试库只建了寻源相关表，请购表按需补齐（最小列集）
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisitions ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_no TEXT,'
        ' status TEXT DEFAULT \'draft\', requester_org_id INTEGER,'
        ' deliver_to_org_id INTEGER, need_date TEXT, created_at TEXT,'
        ' updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisition_lines ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_id INTEGER,'
        ' line_no TEXT, line_type TEXT DEFAULT \'goods\', item_id INTEGER,'
        ' description TEXT, qty REAL, uom_id INTEGER, need_date TEXT,'
        ' status TEXT DEFAULT \'open\', created_at TEXT, updated_at TEXT,'
        ' tenant_id INTEGER NOT NULL DEFAULT 1)')
    cursor = ds.execute(
        'INSERT INTO requisitions (requisition_no, status, requester_org_id, '
        ' deliver_to_org_id, need_date, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        ['REQ-TEST-1', status, 1, 1, DUE_FUTURE, STAMP, STAMP])
    requisition_id = cursor.lastrowid
    line_ids = []
    for line_no, qty in (('10', 3), ('20', 4)):
        line_cursor = ds.execute(
            'INSERT INTO requisition_lines (requisition_id, line_no, line_type, '
            ' description, qty, uom_id, status, created_at, updated_at) '
            "VALUES (?, ?, 'goods', ?, ?, ?, 'open', ?, ?)",
            [requisition_id, line_no, '需求 {0}'.format(line_no), qty, 3,
             STAMP, STAMP])
        line_ids.append(line_cursor.lastrowid)
    return requisition_id, line_ids


def _from_requisition_payload(requisition_id, line_ids):
    return {
        'requisition_id': requisition_id,
        'line_ids': line_ids,
        'buyer_user_id': 1,
        'due_at': DUE_FUTURE,
        'supplier_ids': [SUPPLIER_A],
    }


def test_create_from_requisition_links_lines(tmp_path):
    """approved 请购单转寻源：生成 draft 询价单并回填行级请购引用。"""
    _conn, ds = build_db(tmp_path, 'req_to_sourcing.db')
    requisition_id, line_ids = _insert_requisition(ds)

    result = create_from_requisition_record(
        ds, _from_requisition_payload(requisition_id, line_ids),
        user_id='tester', now=STAMP)

    assert result['requisition_id'] == requisition_id
    assert result['status'] == 'draft'
    assert result['negotiation_no'].startswith('RFQ-')
    rows = ds.query(
        'SELECT requisition_line_id, qty FROM supplier_negotiation_lines '
        'WHERE negotiation_id = ? ORDER BY line_no', [result['negotiation_id']])
    assert [row['requisition_line_id'] for row in rows] == line_ids
    assert [float(row['qty']) for row in rows] == [3.0, 4.0]
    header = ds.query('SELECT title FROM supplier_negotiations WHERE id = ?',
                      [result['negotiation_id']])[0]
    assert 'REQ-TEST-1' in header['title']


def test_create_from_requisition_requires_approved(tmp_path):
    """非 approved 请购单直接拒绝。"""
    _conn, ds = build_db(tmp_path, 'req_not_approved.db')
    requisition_id, line_ids = _insert_requisition(ds, status='submitted')

    with pytest.raises(SupplierSourcingError) as exc:
        create_from_requisition_record(
            ds, _from_requisition_payload(requisition_id, line_ids))

    assert exc.value.code == 'VALIDATION_FAILED'
    assert exc.value.extra.get('field') == 'requisition_id'


def test_create_from_requisition_rejects_duplicate_sourcing(tmp_path):
    """同一请购行不得被两张未取消的询价单占用。"""
    _conn, ds = build_db(tmp_path, 'req_duplicate.db')
    requisition_id, line_ids = _insert_requisition(ds)
    payload = _from_requisition_payload(requisition_id, line_ids)
    create_from_requisition_record(ds, payload, user_id='tester', now=STAMP)

    with pytest.raises(SupplierSourcingError) as exc:
        create_from_requisition_record(ds, payload, user_id='tester', now=STAMP)

    assert exc.value.code == 'VALIDATION_FAILED'
    assert exc.value.extra.get('field') == 'line_ids'


# -------------------------------------- 来源: test_supplier_sourcing_flow

class _FlowDS(MemDS):
    """MemDS + insert（派生引擎写边走 ds.insert）。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid


def _ensure_registry():
    """单文件运行时不依赖 conftest 的 schema 加载。"""
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir, register_from_directory,
        )
        schema_dir = get_yaml_schema_dir()
        if schema_dir:
            register_from_directory(schema_dir)


def _enable_flow(db_path, ds):
    """临时库补 doc_flow 表 / 视图 + 跑 v327 迁移（规则 + 回填）。"""
    ensure_doc_flow_rule_table(ds)
    ds.execute(v231.EDGE_TABLE_DDL)
    for _name, ddl in v231.EDGE_INDEXES:
        ds.execute(ddl)
    ds.execute(v231.CONSUMED_VIEW_DDL)
    ds.commit()
    assert v327.migrate(str(db_path)) is True


@pytest.fixture(autouse=True)
def _platform_is_app(monkeypatch):
    """attach_edge 的平台库回退到应用库（单库测试口径）。"""
    from meta.core import datasource
    monkeypatch.setattr(datasource, 'get_platform_data_source', lambda: None)
    _ensure_registry()
    yield


def _edges(ds, rule_id):
    return ds.query(
        'SELECT * FROM doc_flow_edges WHERE rule_id = ? ORDER BY id', [rule_id])


def _insert_v327_requisition(ds):
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisitions ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_no TEXT,'
        " status TEXT DEFAULT 'draft', requester_org_id INTEGER,"
        ' deliver_to_org_id INTEGER, need_date TEXT, created_at TEXT,'
        ' updated_at TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)')
    ds.execute(
        'CREATE TABLE IF NOT EXISTS requisition_lines ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, requisition_id INTEGER,'
        ' line_no TEXT, line_type TEXT, item_id INTEGER, description TEXT,'
        ' qty REAL, uom_id INTEGER, need_date TEXT,'
        " status TEXT DEFAULT 'open', created_at TEXT, updated_at TEXT,"
        ' tenant_id INTEGER NOT NULL DEFAULT 1)')
    cursor = ds.execute(
        'INSERT INTO requisitions (requisition_no, status, requester_org_id, '
        ' deliver_to_org_id, need_date, created_at, updated_at) '
        "VALUES ('REQ-V327', 'approved', 1, 1, ?, ?, ?)",
        [DUE_FUTURE, STAMP, STAMP])
    requisition_id = cursor.lastrowid
    line_ids = []
    for line_no, qty in (('10', 3), ('20', 4)):
        line_cursor = ds.execute(
            'INSERT INTO requisition_lines (requisition_id, line_no, line_type, '
            ' description, qty, uom_id, status, created_at, updated_at) '
            "VALUES (?, ?, 'goods', ?, ?, 3, 'open', ?, ?)",
            [requisition_id, line_no, '需求 {0}'.format(line_no), qty,
             STAMP, STAMP])
        line_ids.append(line_cursor.lastrowid)
    ds.commit()
    return requisition_id, line_ids


def test_migration_registers_rules_and_params_idempotently(tmp_path):
    db_path = tmp_path / 'platform.db'
    conn = sqlite3.connect(str(db_path))
    ensure_doc_flow_rule_table(MemDS(conn))
    conn.execute(v231.EDGE_TABLE_DDL)
    for _name, ddl in v231.EDGE_INDEXES:
        conn.execute(ddl)
    conn.execute(v231.CONSUMED_VIEW_DDL)
    conn.execute(
        'CREATE TABLE control_parameter_defs ('
        ' id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, name TEXT,'
        ' domain TEXT, value_type TEXT, target_bo TEXT, default_value TEXT,'
        ' description TEXT, status TEXT, created_at TEXT)')
    conn.commit()

    assert v327.migrate(str(db_path)) is True
    assert v327.migrate(str(db_path)) is True  # 幂等重放
    result = v327.verify(str(db_path))
    assert result['ok'] is True
    assert result['checks']['rules_active'] is True

    rows = conn.execute(
        'SELECT rule_id, source_bo, target_bo, source_qty_field, '
        'target_qty_field, pool, status FROM doc_flow_rule '
        'WHERE rule_id IN (?, ?, ?) ORDER BY rule_id',
        [rule['rule_id'] for rule in v327.RULES]).fetchall()
    assert rows == [
        ('REQ_TO_SOURCING', 'requisition_line', 'supplier_negotiation_line',
         'qty', 'qty', 'sourcing', 'active'),
        ('SOURCING_TO_CONTRACT', 'supplier_negotiation_line',
         'purchase_contract_line', 'qty', 'contract_qty', 'contract', 'active'),
        ('SOURCING_TO_PO', 'supplier_negotiation_line', 'purchase_order_line',
         'qty', 'qty', 'po', 'active'),
    ]
    params = dict(conn.execute(
        'SELECT code, default_value FROM control_parameter_defs').fetchall())
    assert params == {
        'supplier_sourcing.allow_expired_award': '0',
        'supplier_sourcing.fx_rate_type': 'spot',
    }
    conn.close()


def test_create_from_requisition_writes_sourcing_edge(tmp_path):
    conn, base = build_db(tmp_path, 'req_flow.db')
    ds = _FlowDS(conn)
    _enable_flow(tmp_path / 'req_flow.db', ds)
    requisition_id, requisition_line_ids = _insert_v327_requisition(ds)

    result = create_from_requisition_record(ds, {
        'requisition_id': requisition_id,
        'line_ids': requisition_line_ids,
        'buyer_user_id': 1,
        'due_at': DUE_FUTURE,
        'supplier_ids': [SUPPLIER_A],
    }, user_id='tester', now=STAMP)

    edges = _edges(ds, 'REQ_TO_SOURCING')
    assert len(edges) == len(requisition_line_ids) == 2
    assert {edge['source_id'] for edge in edges} == {
        str(line_id) for line_id in requisition_line_ids}
    assert {edge['target_id'] for edge in edges} == {
        str(line_id) for line_id in result['line_ids']}
    assert {edge['pool'] for edge in edges} == {'sourcing'}
    assert {edge['status'] for edge in edges} == {'active'}

    trace = DocFlowService(ds, ds).list_edges(
        source_bo='requisition_line', source_id=requisition_line_ids[0])
    assert trace['total'] == 1
    assert trace['items'][0]['target_bo'] == 'supplier_negotiation_line'

    # 迁移重复回填：运行时边已存在 → 7 元组幂等，零新增
    assert v327.migrate(str(tmp_path / 'req_flow.db')) is True
    assert len(_edges(ds, 'REQ_TO_SOURCING')) == 2
    conn.close()


def test_award_po_writes_sourcing_to_po_edge(tmp_path):
    conn, base = build_db(tmp_path, 'award_flow.db')
    ds = _FlowDS(conn)
    _enable_flow(tmp_path / 'award_flow.db', ds)

    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(100, 50), supplier_ids=(SUPPLIER_A,),
        due_at=DUE_FUTURE, award_outcome='po')
    publish(ds, negotiation_id, user_id=1)
    close(ds, negotiation_id, user_id=1)
    start_evaluation(ds, negotiation_id, user_id=1)
    response_id = submit_response(
        ds, negotiation_id,
        {'supplier_party_id': SUPPLIER_A,
         'lines': [
             {'negotiation_line_id': line_ids[0], 'qty': 60, 'unit_price': 10},
             {'negotiation_line_id': line_ids[1], 'qty': 50, 'unit_price': 20},
         ]},
        user_id=1)['response_id']

    award(ds, negotiation_id, [
        {'response_line_id': response_line_id_of(ds, response_id, line_ids[0]),
         'awarded_qty': 60},
        {'response_line_id': response_line_id_of(ds, response_id, line_ids[1]),
         'awarded_qty': 50},
    ], user_id=1)

    po_lines = ds.query(
        'SELECT id, qty FROM purchase_order_lines ORDER BY id')
    assert len(po_lines) == 2
    edges = _edges(ds, 'SOURCING_TO_PO')
    assert len(edges) == 2
    assert {edge['source_id'] for edge in edges} == {
        str(line_id) for line_id in line_ids}
    assert {edge['target_id'] for edge in edges} == {
        str(row['id']) for row in po_lines}
    assert {edge['pool'] for edge in edges} == {'po'}
    assert sum(float(edge['quantity']) for edge in edges) == pytest.approx(110.0)
    conn.close()


# ------------------------------------ 来源: test_supplier_sourcing_import

AUTH_HEADERS = {'Authorization': 'Bearer supplier-import-test'}


class _ImportDS(MemDS):
    """MemDS + insert/update/find_by_id（导入内核经 ActionExecutor 写库）。"""

    def insert(self, table, data):
        cols = list(data)
        cur = self.conn.execute(
            'INSERT INTO %s (%s) VALUES (%s)'
            % (table, ', '.join(cols), ', '.join('?' * len(cols))),
            [data[c] for c in cols])
        return cur.lastrowid

    def update(self, table, record_id, data):
        cols = list(data)
        self.conn.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (table, ', '.join('{0} = ?'.format(c) for c in cols)),
            [data[c] for c in cols] + [record_id])
        self.conn.commit()
        return True

    def find_by_id(self, table, record_id):
        rows = self.query(
            'SELECT * FROM {0} WHERE id = ?'.format(table), [record_id])
        return rows[0] if rows else None


class _StubTokenService:
    @staticmethod
    def verify_token(token):
        return {'user_id': 1, 'username': 'tester', 'token_version': 0}


class _StubBlacklist:
    @staticmethod
    def is_blacklisted(token):
        return False


@pytest.fixture(autouse=True)
def _platform_is_app_import(monkeypatch):
    from meta.core import datasource
    monkeypatch.setattr(datasource, 'get_platform_data_source', lambda: None)
    from meta.core.models import registry
    if not registry._initialized:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir, register_from_directory,
        )
        schema_dir = get_yaml_schema_dir()
        if schema_dir:
            register_from_directory(schema_dir)
    yield


def _ds_for(tmp_path, name):
    conn, _base = build_db(tmp_path, name)
    return conn, _ImportDS(conn)


def _write_xlsx(tmp_path, name, headers, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    path = tmp_path / name
    workbook.save(str(path))
    return str(path)


def _draft_negotiation(ds):
    negotiation_id, line_ids = create_negotiation(
        ds, line_qtys=(10,), supplier_ids=(SUPPLIER_A,), due_at=DUE_FUTURE)
    return negotiation_id, line_ids


# ---------------------------------------------------------------------------
# I1 draft 导入 2 行 + upsert
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_import_lines_into_draft_and_upsert(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_lines.db')
    negotiation_id, line_ids = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'lines.xlsx',
        ['行号', '描述', '数量', '单位', '备注'],
        [[30, '新增行 A', 5, 3, '首轮'], [40, '新增行 B', 6, 3, '首轮']])

    result = import_children(ds, negotiation_id, LINE_OBJECT, path,
                             mode='execute', user_id=1)
    assert result['success'] == 2
    assert result['failed'] == 0
    assert result['created'] == 2
    assert result['rolled_back'] is False
    assert ds.query(
        'SELECT COUNT(*) AS n FROM supplier_negotiation_lines '
        'WHERE negotiation_id = ?', [negotiation_id])[0]['n'] == 3

    # 重复导入 → upsert 更新，不新增
    again = import_children(ds, negotiation_id, LINE_OBJECT, path,
                            mode='execute', user_id=1)
    assert again['success'] == 2
    assert again['created'] == 0
    assert again['updated'] == 2
    assert ds.query(
        'SELECT COUNT(*) AS n FROM supplier_negotiation_lines '
        'WHERE negotiation_id = ?', [negotiation_id])[0]['n'] == 3
    conn.close()


# ---------------------------------------------------------------------------
# I2 published 谈判拒绝
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_import_rejected_when_not_draft(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_published.db')
    negotiation_id, _ = _draft_negotiation(ds)
    publish(ds, negotiation_id, user_id=1)
    path = _write_xlsx(
        tmp_path, 'published.xlsx', ['行号', '描述', '数量', '单位'],
        [[50, '不应写入', 1, 3]])

    with pytest.raises(SupplierSourcingError) as exc:
        import_children(ds, negotiation_id, LINE_OBJECT, path,
                        mode='execute', user_id=1)
    assert exc.value.code == 'NEGOTIATION_NOT_DRAFT'
    assert exc.value.status_code == 409
    assert ds.query(
        "SELECT COUNT(*) AS n FROM supplier_negotiation_lines "
        "WHERE negotiation_id = ? AND line_no = '50'",
        [negotiation_id])[0]['n'] == 0
    conn.close()


# ---------------------------------------------------------------------------
# I3 物料编码不存在 → 行级 CODE_NOT_FOUND，整批不写
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_import_unknown_item_code_rolls_back(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_code.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'code.xlsx',
        ['行号', '物料编码', '描述', '数量', '单位'],
        [[60, 'NOPE-001', '不存在物料', 1, 3]])

    with pytest.raises(SupplierSourcingError) as exc:
        import_children(ds, negotiation_id, LINE_OBJECT, path,
                        mode='execute', user_id=1)
    assert exc.value.code == 'IMPORT_VALIDATION_FAILED'
    assert exc.value.status_code == 422
    errors = (exc.value.extra or {}).get('errors') or []
    assert errors and errors[0]['code'] == 'CODE_NOT_FOUND'
    assert ds.query(
        "SELECT COUNT(*) AS n FROM supplier_negotiation_lines "
        "WHERE negotiation_id = ? AND line_no = '60'",
        [negotiation_id])[0]['n'] == 0
    conn.close()


# ---------------------------------------------------------------------------
# I4 不支持的对象
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_import_disabled_for_response_line(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_disabled.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'resp.xlsx', ['行号', '描述', '数量', '单位'],
        [[70, 'x', 1, 3]])

    with pytest.raises(SupplierSourcingError) as exc:
        import_children(ds, negotiation_id, 'supplier_response_line', path,
                        mode='execute', user_id=1)
    assert exc.value.code == 'IMPORT_DISABLED'
    assert exc.value.status_code == 400
    conn.close()


# ---------------------------------------------------------------------------
# I5 授标列被丢弃
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_award_columns_are_dropped(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_award_cols.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'award.xlsx',
        ['行号', '描述', '数量', '单位', '授标状态', '授标数量'],
        [[80, '带授标列', 2, 3, 'awarded', 99]])

    result = import_children(ds, negotiation_id, LINE_OBJECT, path,
                             mode='execute', user_id=1)
    assert result['success'] == 1
    assert result['failed'] == 0
    columns = {row['name'] for row in ds.query(
        'PRAGMA table_info(supplier_negotiation_lines)')}
    assert 'award_status' not in columns
    assert 'awarded_qty' not in columns
    conn.close()


# ---------------------------------------------------------------------------
# I6 供应商导入 + upsert
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_import_suppliers_by_code(tmp_path):
    conn, ds = _ds_for(tmp_path, 'import_supplier.db')
    negotiation_id, _ = _draft_negotiation(ds)
    ds.execute('CREATE TABLE IF NOT EXISTS parties '
               '(id INTEGER PRIMARY KEY, code TEXT, name TEXT)')
    ds.execute("INSERT INTO parties (id, code, name) VALUES (9, 'SUP-9', '测试供应商')")
    ds.commit()

    path = _write_xlsx(
        tmp_path, 'suppliers.xlsx', ['供应商编码', '备注'],
        [['SUP-9', '首轮邀请']])

    result = import_children(ds, negotiation_id, SUPPLIER_OBJECT, path,
                             mode='execute', user_id=1)
    assert result['success'] == 1
    assert ds.query(
        'SELECT COUNT(*) AS n FROM supplier_negotiation_suppliers '
        'WHERE negotiation_id = ? AND supplier_party_id = 9',
        [negotiation_id])[0]['n'] == 1

    again = import_children(ds, negotiation_id, SUPPLIER_OBJECT, path,
                            mode='execute', user_id=1)
    assert again['success'] == 1
    assert again['created'] == 0
    assert again['updated'] == 1
    conn.close()


# ---------------------------------------------------------------------------
# 端点：multipart 上传
# ---------------------------------------------------------------------------
@pytest.mark.api
def test_import_endpoint_accepts_upload(tmp_path, monkeypatch):
    conn, ds = _ds_for(tmp_path, 'import_api.db')
    negotiation_id, _ = _draft_negotiation(ds)
    path = _write_xlsx(
        tmp_path, 'api.xlsx', ['行号', '描述', '数量', '单位'],
        [[90, '端点导入', 3, 3]])

    monkeypatch.setattr(auth_mw, 'TokenService', _StubTokenService)
    monkeypatch.setattr(auth_mw, 'token_blacklist_service', _StubBlacklist)
    monkeypatch.setattr(api_decorators, 'evaluate_code',
                        lambda user_info, permission_code: True)

    app = Flask(__name__)
    app.config.update(TESTING=True)
    app.register_blueprint(supplier_sourcing_bp)
    init_supplier_sourcing_services(ds)

    with open(path, 'rb') as handle:
        payload = io.BytesIO(handle.read())
    with app.test_client() as client:
        response = client.post(
            '/api/v2/supplier-sourcing/negotiations/{0}/lines/import'.format(
                negotiation_id),
            headers=AUTH_HEADERS,
            data={'file': (payload, 'api.xlsx'), 'mode': 'execute'},
            content_type='multipart/form-data')
    assert response.status_code == 200
    body = response.get_json()['data']
    assert body['success'] == 1
    conn.close()
