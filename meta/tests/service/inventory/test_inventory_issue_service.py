# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: EXTRA_DDL 为兼容连接夹具 DDL（SQLite/PG 双后端均验证通过）
"""P0-8b 领料出库单服务单测。

覆盖（对应 plan §13.12 / spec S2-6 ~ S2-10）:
  · 状态机：draft→submitted→approved→issued→closed，非法迁移拦截；
  · 守卫：超分配、服务物料、记账口径缺归属、库位组织、序列在库/数量；
  · 出库：事务 source_event_key、行 issued_qty、头 issued、分配回写、幂等；
  · 回滚：库存不足整单回滚（头保持 approved、无库存事务）；
  · 建卡：资产分支调用真实 AssetLifecycleService 且与出库同事务；
  · 红冲：红字单 + REVERSAL 事务 + 序列回库；INSTALLED / 已资本化拒绝。

口径：内存 SQLite + snapshot 建表（不连主库、不迁移）。snapshot 尚未包含
本轮声明的新表（inventory_issues / inventory_issue_lines），故在 EXTRA_DDL
中按 YAML 字段补建；demand_allocations 因 target_bo CHECK 尚未含
'inventory_issue'，同样在 EXTRA_DDL 中重建为宽松约束。
"""

import re
import shutil
import sqlite3
import uuid

import pytest

import meta.services.inventory_issue_service as issue_module
from meta.core.key_template_engine import _CREATE_TABLE_SQL
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.table_name_validator import register_table_name
from meta.services.inventory_issue_service import (
    InventoryIssueError,
    InventoryIssueService,
)
from meta.tests.shared.schema_subset import _load


@pytest.fixture(autouse=True)
def _p2_instance_code(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', 'SZ01')


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


_ASSET_TABLES = (
    'asset_financial_links', 'batches', 'cases', 'control_parameter_defs',
    'control_parameter_values', 'currencies', 'customer_consignment_sites',
    'deliveries', 'delivery_lines', 'demand_allocations',
    'document_serial_links', 'equipment', 'equipment_installations',
    'inventory_balances', 'inventory_issue_lines', 'inventory_issues',
    'inventory_locks', 'inventory_reservations', 'inventory_transactions',
    'items', 'key_schemas', 'locations', 'number_sequences', 'org_functions',
    'orgs', 'production_task_outputs', 'production_tasks',
    'purchase_order_lines', 'purchase_orders', 'requisition_lines',
    'serial_numbers', 'serial_transactions', 'type_definitions', 'uoms',
    'work_order_components', 'work_order_equipments', 'work_order_operations',
    'work_orders',
)


# 历史字典表无 YAML 声明：显式注册后复用 DataSource CRUD
for _table in ('inventory_transaction_types', 'org_functions', 'event_outbox',
               'inventory_issues', 'inventory_issue_lines',
               'demand_allocations'):
    register_table_name(_table)

EXTRA_DDL = """
CREATE TABLE IF NOT EXISTS event_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    event_name TEXT NOT NULL,
    source_app TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    payload TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    transaction_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    dedupe_key TEXT,
    next_retry_at TEXT,
    dead_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_outbox_dedupe
    ON event_outbox (dedupe_key) WHERE dedupe_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS inventory_transaction_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL UNIQUE,
    name VARCHAR(100) NOT NULL,
    category VARCHAR(20) NOT NULL DEFAULT 'receipt',
    direction VARCHAR(10) NOT NULL DEFAULT 'in',
    affects_on_hand INTEGER NOT NULL DEFAULT 1,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    sort_order INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    created_at DATETIME
);

CREATE TABLE IF NOT EXISTS org_functions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    org_id INTEGER NOT NULL,
    function_type VARCHAR(30) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    created_at DATETIME
);

DROP TABLE IF EXISTS demand_allocations;
CREATE TABLE demand_allocations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    demand_bo VARCHAR(40) NOT NULL,
    demand_id INTEGER NOT NULL,
    demand_line_id INTEGER NOT NULL,
    demand_line_no INTEGER,
    demand_need_date DATETIME,
    project_id INTEGER,
    project_task_id INTEGER,
    target_bo VARCHAR(40),
    target_id INTEGER NOT NULL DEFAULT 0,
    target_line_id INTEGER NOT NULL DEFAULT 0,
    target_schedule_id INTEGER,
    qty REAL NOT NULL,
    uom_id INTEGER,
    allocated_amount REAL,
    cost_center_id INTEGER,
    expense_account_code VARCHAR(40),
    asset_category_code VARCHAR(40),
    charge_basis VARCHAR(20) NOT NULL DEFAULT 'inventory',
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    reversed_at DATETIME,
    created_at DATETIME,
    updated_at DATETIME
);

CREATE TABLE IF NOT EXISTS inventory_issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_no VARCHAR(64) NOT NULL,
    document_type_id INTEGER,
    issue_date DATETIME NOT NULL,
    org_id INTEGER NOT NULL,
    location_id INTEGER,
    issue_type VARCHAR(30) NOT NULL,
    source_doc_type VARCHAR(40),
    source_doc_id INTEGER,
    requested_by VARCHAR(200),
    approved_by VARCHAR(200),
    status VARCHAR(20) NOT NULL DEFAULT 'draft',
    closed_at DATETIME,
    reversal_of_issue_id INTEGER,
    version INTEGER NOT NULL DEFAULT 0,
    remark TEXT,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_issue_no ON inventory_issues (issue_no);
CREATE UNIQUE INDEX IF NOT EXISTS ux_issue_source
    ON inventory_issues (source_doc_type, source_doc_id)
    WHERE source_doc_type IS NOT NULL;

CREATE TABLE IF NOT EXISTS inventory_issue_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inventory_issue_id INTEGER NOT NULL,
    line_no INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    uom_id INTEGER NOT NULL,
    qty REAL NOT NULL,
    from_location_id INTEGER,
    batch_id INTEGER,
    unit_cost REAL,
    charge_basis VARCHAR(20) NOT NULL DEFAULT 'inventory',
    asset_category_code VARCHAR(40),
    project_id INTEGER,
    project_task_id INTEGER,
    cost_center_id INTEGER,
    line_status VARCHAR(20) NOT NULL DEFAULT 'draft',
    issued_qty REAL NOT NULL DEFAULT 0,
    created_at DATETIME,
    updated_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_issue_line_head
    ON inventory_issue_lines (inventory_issue_id);

-- snapshot 不导出索引：余额 UPSERT 的 ON CONFLICT 目标需要同名唯一索引
-- （与 v395 迁移的 uq_inv_balance_segment 列集/顺序一致，含保管方维度）
CREATE UNIQUE INDEX IF NOT EXISTS uq_inv_balance_segment_test
    ON inventory_balances (org_id, location_id, item_id, batch_id,
    stock_status, stock_segment_type, project_id, project_task_id,
    sales_order_line_id, owner_party_id, custodian_party_id);
""" 

ORG_ID = 10
OTHER_ORG_ID = 11
UOM_ID = 1


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _strip_foreign_keys(ddl: str) -> str:
    if 'FOREIGN KEY' not in ddl.upper():
        return ddl
    kept = [line for line in ddl.splitlines()
            if 'FOREIGN KEY' not in line.upper()]
    return re.sub(r',\s*\)\s*$', ')', '\n'.join(kept).strip())


def _set_param(ds, code: str, value, domain: str = 'inventory') -> None:
    def_id = ds.insert('control_parameter_defs', {
        'code': code, 'name': code, 'domain': domain,
        'value_type': 'string', 'default_value': str(value), 'status': 'active',
    })
    ds.insert('control_parameter_values', {
        'control_parameter_id': def_id, 'specificity_rank': 100,
        'value': str(value), 'status': 'active',
    })


def _seed(ds) -> dict:
    ctx = {'ds': ds}
    ds.insert('number_sequences', {
        'code': 'INV', 'name': '库存事务号', 'pattern': 'INV-{SEQ:6}',
        'start_value': 1, 'on_exhaust': 'error', 'status': 'active'})
    issue_seq = ds.insert('number_sequences', {
        'code': 'ISSUE_NO', 'name': '领料出库单号', 'pattern': 'ISS-{SEQ:5}',
        'start_value': 1, 'on_exhaust': 'error', 'status': 'active'})
    ds.insert('number_sequences', {
        'code': 'EQUIPMENT_NO', 'name': '设备编号', 'pattern': 'EQ-{SEQ:6}',
        'date_field': 'created_at', 'start_value': 1, 'on_exhaust': 'error',
        'status': 'active'})
    ds.insert('type_definitions', {
        'code': 'ISSUE_STD', 'name': '标准领料出库', 'scope_bo': 'inventory_issue',
        'level': 'header', 'status': 'active', 'is_default': 1,
        'number_sequence_id': issue_seq})
    _set_param(ds, 'inventory_posting_enabled', '1')
    _set_param(ds, 'asset.registration.default_asset_class', 'PRODUCTION',
               domain='platform')
    _set_param(ds, 'asset.ledger.creation_timing', 'inventory_issue',
               domain='platform')

    # 显式指定 id：库存守卫按 org_id 直接查 orgs 校验存在性
    ds.insert('orgs', {
        'id': ORG_ID, 'code': 'ORG-%s' % _uid(), 'name': '主组织',
        'status': 'active'})
    ds.insert('orgs', {
        'id': OTHER_ORG_ID, 'code': 'ORG-%s' % _uid(), 'name': '其他组织',
        'status': 'active'})
    ds.insert('org_functions', {'org_id': ORG_ID, 'function_type': 'inventory'})
    ds.insert('org_functions', {
        'org_id': OTHER_ORG_ID, 'function_type': 'inventory'})

    ctx['bin_id'] = ds.insert('locations', {
        'code': 'BIN-%s' % _uid(), 'name': '主库位', 'location_type': 'bin',
        'serials_allowed': 1, 'status': 'active', 'org_id': ORG_ID})
    ctx['bin_other_id'] = ds.insert('locations', {
        'code': 'BIN-%s' % _uid(), 'name': '他组织库位', 'location_type': 'bin',
        'serials_allowed': 1, 'status': 'active', 'org_id': OTHER_ORG_ID})

    ctx['item_id'] = ds.insert('items', {
        'code': 'IT-%s' % _uid(), 'name': '普通物料', 'item_group_id': 1,
        'base_uom': UOM_ID, 'status': 'active', 'serial_tracked': 0})
    ctx['serial_item_id'] = ds.insert('items', {
        'code': 'IT-%s' % _uid(), 'name': '序列物料', 'item_group_id': 1,
        'base_uom': UOM_ID, 'status': 'active', 'serial_tracked': 1})
    ctx['asset_item_id'] = ds.insert('items', {
        'code': 'IT-%s' % _uid(), 'name': '资产物料', 'item_group_id': 1,
        'base_uom': UOM_ID, 'status': 'active', 'serial_tracked': 0,
        'asset_managed': 1})
    ctx['service_item_id'] = ds.insert('items', {
        'code': 'IT-%s' % _uid(), 'name': '服务项', 'item_group_id': 1,
        'base_uom': UOM_ID, 'status': 'active', 'item_type': 'service'})
    ctx['batch_id'] = ds.insert('batches', {
        'batch_no': 'B-%s' % _uid(), 'item_id': ctx['item_id'],
        'org_id': ORG_ID, 'qty': 100, 'qty_uom_id': UOM_ID,
        'status': 'closed', 'quality_status': 'unrestricted'})

    for code, name, direction in (
            ('ISSUE_TO_WO', '领料出库', 'out'),
            ('ISSUE_TO_ASSET', '领用转资产', 'out'),
            ('ISSUE_TO_COST_CENTER', '费用出库', 'out'),
            ('ISSUE_TO_PROJECT', '项目出库', 'out')):
        ds.insert('inventory_transaction_types', {
            'code': code, 'name': name, 'category': 'issue',
            'direction': direction, 'affects_on_hand': 1, 'status': 'active'})
    ds.insert('inventory_transaction_types', {
        'code': 'REVERSAL', 'name': '红字冲销', 'category': 'reversal',
        'direction': 'in', 'affects_on_hand': 1, 'status': 'active'})
    return ctx


@pytest.fixture()
def env(tmp_path):
    from meta.core import db_backends as _p2_db
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables
    conn = _tds.new_compat_conn('issue.db', tmp_path=tmp_path)
    create_tables(conn, _ASSET_TABLES)
    create_audit_logs(conn)
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        conn.execute('ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
    conn.executescript(EXTRA_DDL)
    conn.executescript(_CREATE_TABLE_SQL)
    conn.commit()
    ctx = _seed(_tds.CompatSchemaDS(conn))
    yield ctx


# ──────────────────────────────────────────── 测试助手
def _service(ctx) -> InventoryIssueService:
    return InventoryIssueService(ctx['ds'])


def _stock(ctx, item_id, qty, *, location_id=None, batch_id=0):
    ctx['ds'].insert('inventory_balances', {
        'org_id': ORG_ID,
        'location_id': location_id or ctx['bin_id'],
        'item_id': item_id,
        'batch_id': batch_id or 0,
        'stock_status': 'unrestricted',
        'qty_on_hand': qty,
        'stock_segment_type': 'owned',
    })


def _make_issue(ctx, *, status='approved', qty=3.0, issue_type='production_issue',
                charge_basis='inventory', item_id=None,
                from_location_id=None, batch_id=None, allocation_qty=None,
                serials=0, serial_status='in_stores',
                asset_category_code=None, org_id=ORG_ID, location_id=None):
    ds = ctx['ds']
    suffix = _uid()
    header_id = ds.insert('inventory_issues', {
        'issue_no': 'ISS-T-%s' % suffix,
        'document_type_id': ds.query(
            "SELECT id FROM type_definitions WHERE code = 'ISSUE_STD'",
            [])[0]['id'],
        'issue_date': '2026-11-23',
        'org_id': org_id,
        'location_id': location_id or ctx['bin_id'],
        'issue_type': issue_type,
        'status': status,
        'version': 0,
        'created_at': '2026-11-23 08:00:00',
        'updated_at': '2026-11-23 08:00:00',
    })
    line_id = ds.insert('inventory_issue_lines', {
        'inventory_issue_id': header_id,
        'line_no': 10,
        'item_id': item_id or ctx['item_id'],
        'uom_id': UOM_ID,
        'qty': qty,
        'from_location_id': from_location_id or ctx['bin_id'],
        'batch_id': batch_id,
        'charge_basis': charge_basis,
        'asset_category_code': asset_category_code,
        'line_status': 'draft',
        'issued_qty': 0,
        'created_at': '2026-11-23 08:00:00',
        'updated_at': '2026-11-23 08:00:00',
    })
    if allocation_qty is not None:
        ds.insert('demand_allocations', {
            'demand_bo': 'requisition', 'demand_id': 1, 'demand_line_id': 1,
            'demand_line_no': 10, 'target_bo': 'inventory_issue',
            'target_id': header_id, 'target_line_id': line_id,
            'qty': allocation_qty, 'uom_id': UOM_ID,
            'charge_basis': charge_basis, 'status': 'active',
            'created_at': '2026-11-23 08:00:00',
            'updated_at': '2026-11-23 08:00:00',
        })
    for index in range(serials):
        serial_id = ds.insert('serial_numbers', {
            'serial_no': 'SN-%s-%s' % (suffix, index),
            'item_id': item_id or ctx['item_id'],
            'org_id': org_id,
            'current_location_id': ctx['bin_id'],
            'usage_status': serial_status,
            'quality_status': 'unrestricted',
            'source_type': 'received',
        })
        ds.insert('document_serial_links', {
            'doc_type': 'inventory_issue', 'doc_id': header_id,
            'line_id': line_id, 'serial_id': serial_id,
            'direction': 'out', 'created_at': '2026-11-23 08:00:00',
        })
    return header_id, line_id


def _txn_rows(ctx, issue_id):
    return ctx['ds'].query(
        'SELECT * FROM inventory_transactions WHERE source_event_key = ?',
        ['inventory_issue:%s:issue' % issue_id])


def _error_code(callable_, *args, **kwargs) -> str:
    with pytest.raises(InventoryIssueError) as info:
        callable_(*args, **kwargs)
    return info.value.code


# ──────────────────────────────────────────── 状态机
def test_full_state_machine_and_issue(env):
    _stock(env, env['item_id'], 10)
    issue_id, line_id = _make_issue(env, status='draft', qty=3,
                                    allocation_qty=3)
    service = _service(env)

    assert service.submit(issue_id)['status'] == 'submitted'
    assert service.submit(issue_id)['already_done'] is True
    assert service.approve(issue_id)['status'] == 'approved'
    result = service.issue(issue_id)

    header = env['ds'].find('inventory_issues', {'id': issue_id})[0]
    line = env['ds'].find('inventory_issue_lines', {'id': line_id})[0]
    txns = _txn_rows(env, issue_id)
    assert header['status'] == 'issued'
    assert line['issued_qty'] == 3
    assert line['line_status'] == 'issued'
    assert len(txns) == 1
    assert txns[0]['transaction_type_id']
    assert result['transaction_ids'] == [txns[0]['id']]

    allocation = env['ds'].query(
        'SELECT * FROM demand_allocations WHERE target_line_id = ?', [line_id])[0]
    assert allocation['target_bo'] == 'inventory_issue'
    assert allocation['target_id'] == issue_id
    assert allocation['status'] == 'active'

    assert service.close(issue_id)['status'] == 'closed'
    assert service.close(issue_id)['already_done'] is True
    balance = env['ds'].query(
        'SELECT qty_on_hand FROM inventory_balances WHERE item_id = ?',
        [env['item_id']])[0]
    assert balance['qty_on_hand'] == 7


def test_issue_requires_approved(env):
    issue_id, _ = _make_issue(env, status='draft')
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_STATE_INVALID'


def test_submit_requires_draft(env):
    issue_id, _ = _make_issue(env, status='approved')
    assert _error_code(_service(env).submit, issue_id) == 'ISSUE_STATE_INVALID'


def test_close_requires_issued(env):
    issue_id, _ = _make_issue(env, status='approved')
    assert _error_code(_service(env).close, issue_id) == 'ISSUE_STATE_INVALID'


def test_issue_state_blocks_cancel_after_issued(env):
    _stock(env, env['item_id'], 10)
    issue_id, _ = _make_issue(env, qty=2)
    service = _service(env)
    service.issue(issue_id)
    assert _error_code(service.cancel, issue_id) == 'ISSUE_STATE_INVALID'


def test_cancel_draft_releases_allocation(env):
    issue_id, line_id = _make_issue(env, status='draft', qty=2,
                                    allocation_qty=2)
    allocation_id = env['ds'].query(
        'SELECT id FROM demand_allocations', [])[0]['id']
    service = _service(env)
    assert service.cancel(issue_id)['status'] == 'cancelled'
    # 取消后 target 指向被归零，必须按主键回查
    allocation = env['ds'].find('demand_allocations', {'id': allocation_id})[0]
    assert allocation['target_id'] == 0
    assert allocation['target_line_id'] == 0
    assert allocation['status'] == 'active'


# ──────────────────────────────────────────── 守卫
def test_qty_exceeds_allocation(env):
    _stock(env, env['item_id'], 10)
    issue_id, _ = _make_issue(env, qty=5, allocation_qty=2)
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_QTY_EXCEEDS_ALLOCATION'


def test_service_item_rejected(env):
    issue_id, _ = _make_issue(env, status='draft', qty=1,
                              item_id=env['service_item_id'])
    assert _error_code(_service(env).submit, issue_id) == 'ISSUE_STATE_INVALID'


def test_charge_basis_incomplete(env):
    _stock(env, env['item_id'], 10)
    issue_id, _ = _make_issue(env, qty=1, issue_type='asset_issue',
                              charge_basis='asset', asset_category_code=None)
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_CHARGE_BASIS_INCOMPLETE'


def test_location_org_mismatch(env):
    _stock(env, env['item_id'], 10)
    issue_id, _ = _make_issue(env, qty=1, from_location_id=env['bin_other_id'])
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_LOCATION_ORG_MISMATCH'


def test_serial_qty_mismatch(env):
    _stock(env, env['serial_item_id'], 10)
    issue_id, _ = _make_issue(env, qty=2, item_id=env['serial_item_id'],
                              serials=1)
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_SERIAL_QTY_MISMATCH'


def test_serial_not_in_stores(env):
    _stock(env, env['serial_item_id'], 10)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['serial_item_id'],
                              serials=1, serial_status='issued')
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_SERIAL_NOT_IN_STORES'


def test_issue_not_found(env):
    assert _error_code(_service(env).issue, 999999) == 'ISSUE_NOT_FOUND'


# ──────────────────────────────────────────── 出库 · 幂等 · 回滚
def test_issue_is_idempotent(env):
    _stock(env, env['item_id'], 10)
    issue_id, _ = _make_issue(env, qty=2)
    service = _service(env)
    first = service.issue(issue_id)
    second = service.issue(issue_id)
    assert second['already_issued'] is True
    assert second['transaction_ids'] == first['transaction_ids']
    assert len(_txn_rows(env, issue_id)) == 1
    balance = env['ds'].query(
        'SELECT qty_on_hand FROM inventory_balances WHERE item_id = ?',
        [env['item_id']])[0]
    assert balance['qty_on_hand'] == 8


def test_insufficient_onhand_rolls_back(env):
    _stock(env, env['item_id'], 1)
    issue_id, line_id = _make_issue(env, qty=3)
    assert _error_code(_service(env).issue, issue_id) == 'ISSUE_INSUFFICIENT_ONHAND'
    header = env['ds'].find('inventory_issues', {'id': issue_id})[0]
    line = env['ds'].find('inventory_issue_lines', {'id': line_id})[0]
    assert header['status'] == 'approved'
    assert line['issued_qty'] == 0
    assert _txn_rows(env, issue_id) == []
    balance = env['ds'].query(
        'SELECT qty_on_hand FROM inventory_balances WHERE item_id = ?',
        [env['item_id']])[0]
    assert balance['qty_on_hand'] == 1


def test_issue_writes_event(env):
    _stock(env, env['item_id'], 10)
    issue_id, _ = _make_issue(env, qty=1)
    _service(env).issue(issue_id)
    rows = env['ds'].query(
        "SELECT * FROM event_outbox WHERE event_name = 'inventory.issued'", [])
    assert len(rows) == 1
    assert str(issue_id) in (rows[0]['payload'] or '')


# ──────────────────────────────────────────── 资产建卡
def test_asset_issue_creates_card(env):
    _stock(env, env['asset_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['asset_item_id'],
                              issue_type='asset_issue', charge_basis='asset',
                              asset_category_code='PRODUCTION')
    result = _service(env).issue(issue_id)
    txn_id = _txn_rows(env, issue_id)[0]['id']
    cards = env['ds'].query(
        'SELECT * FROM equipment WHERE source_inventory_txn_id = ?', [txn_id])
    assert len(cards) == 1
    assert cards[0]['lifecycle_status'] == 'DRAFT'
    assert cards[0]['source_type'] == 'INVENTORY_ISSUE'
    assert result['transaction_ids'] == [txn_id]


def test_asset_card_created_inside_outer_transaction(env, monkeypatch):
    _stock(env, env['asset_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['asset_item_id'],
                              issue_type='asset_issue', charge_basis='asset',
                              asset_category_code='PRODUCTION')
    observed = {}
    real_ds = env['ds']

    class _StubAssetService:
        def __init__(self, data_source):
            self.ds = data_source

        def create_from_inventory_issue(self, transaction_id, asset_class=None,
                                        actor=None):
            observed['in_transaction'] = real_ds.in_transaction
            return {'created': 1, 'existing': 0, 'equipment_ids': [12345]}

    monkeypatch.setattr(
        issue_module, 'get_hook',
        lambda name: _StubAssetService if name == 'asset.lifecycle' else None)
    _service(env).issue(issue_id)
    assert observed.get('in_transaction') is True


def test_asset_card_failure_rolls_back_inventory(env, monkeypatch):
    _stock(env, env['asset_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['asset_item_id'],
                              issue_type='asset_issue', charge_basis='asset',
                              asset_category_code='PRODUCTION')

    class _BoomAssetService:
        def __init__(self, data_source):
            self.ds = data_source

        def create_from_inventory_issue(self, transaction_id, asset_class=None,
                                        actor=None):
            raise RuntimeError('建卡失败')

    monkeypatch.setattr(
        issue_module, 'get_hook',
        lambda name: _BoomAssetService if name == 'asset.lifecycle' else None)
    with pytest.raises(RuntimeError):
        _service(env).issue(issue_id)
    header = env['ds'].find('inventory_issues', {'id': issue_id})[0]
    assert header['status'] == 'approved'
    assert _txn_rows(env, issue_id) == []
    balance = env['ds'].query(
        'SELECT qty_on_hand FROM inventory_balances WHERE item_id = ?',
        [env['asset_item_id']])[0]
    assert balance['qty_on_hand'] == 5


# ──────────────────────────────────────────── 红冲
def test_reverse_success(env):
    _stock(env, env['serial_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['serial_item_id'],
                              serials=1)
    service = _service(env)
    service.issue(issue_id)
    original_txn = _txn_rows(env, issue_id)[0]
    serial = env['ds'].query('SELECT * FROM serial_numbers', [])[0]
    assert serial['usage_status'] == 'issued'

    result = service.reverse(issue_id, remark='发错料')
    header = env['ds'].find('inventory_issues', {'id': issue_id})[0]
    line = env['ds'].query(
        'SELECT * FROM inventory_issue_lines WHERE inventory_issue_id = ?',
        [issue_id])[0]
    assert header['status'] == 'reversed'
    assert line['line_status'] == 'reversed'

    red = env['ds'].find('inventory_issues', {'id': result['red_letter']['id']})[0]
    assert red['reversal_of_issue_id'] == issue_id
    assert red['status'] == 'reversed'

    reversal = env['ds'].query(
        "SELECT * FROM inventory_transactions WHERE reversal_of_transaction_id = ?",
        [original_txn['id']])
    assert len(reversal) == 1
    type_row = env['ds'].query(
        'SELECT code FROM inventory_transaction_types WHERE id = ?',
        [reversal[0]['transaction_type_id']])[0]
    assert type_row['code'] == 'REVERSAL'

    serial_after = env['ds'].find('serial_numbers', {'id': serial['id']})[0]
    assert serial_after['usage_status'] == 'in_stores'
    assert serial_after['current_location_id'] == env['bin_id']
    balance = env['ds'].query(
        'SELECT qty_on_hand FROM inventory_balances WHERE item_id = ?',
        [env['serial_item_id']])[0]
    assert balance['qty_on_hand'] == 5

    again = service.reverse(issue_id)
    assert again['already_reversed'] is True


def test_reverse_rejected_when_installed(env):
    _stock(env, env['asset_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['asset_item_id'],
                              issue_type='asset_issue', charge_basis='asset',
                              asset_category_code='PRODUCTION')
    service = _service(env)
    service.issue(issue_id)
    card = env['ds'].query('SELECT * FROM equipment', [])[0]
    env['ds'].update('equipment', card['id'], {'lifecycle_status': 'INSTALLED'})

    assert _error_code(service.reverse, issue_id) == 'ISSUE_NOT_REVERSIBLE'
    assert env['ds'].find('inventory_issues', {'id': issue_id})[0]['status'] == 'issued'


def test_reverse_rejected_when_capitalized(env):
    _stock(env, env['asset_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['asset_item_id'],
                              issue_type='asset_issue', charge_basis='asset',
                              asset_category_code='PRODUCTION')
    service = _service(env)
    service.issue(issue_id)
    card = env['ds'].query('SELECT * FROM equipment', [])[0]
    env['ds'].update('equipment', card['id'],
                     {'capitalization_status': 'CAPITALIZED'})

    assert _error_code(service.reverse, issue_id) == 'ISSUE_NOT_REVERSIBLE'
    assert env['ds'].find('inventory_issues', {'id': issue_id})[0]['status'] == 'issued'


def test_reverse_retires_instock_card(env):
    _stock(env, env['asset_item_id'], 5)
    issue_id, _ = _make_issue(env, qty=1, item_id=env['asset_item_id'],
                              issue_type='asset_issue', charge_basis='asset',
                              asset_category_code='PRODUCTION')
    service = _service(env)
    service.issue(issue_id)
    card = env['ds'].query('SELECT * FROM equipment', [])[0]
    env['ds'].update('equipment', card['id'], {'lifecycle_status': 'IN_STOCK'})

    service.reverse(issue_id, remark='退货')
    card_after = env['ds'].find('equipment', {'id': card['id']})[0]
    assert card_after['lifecycle_status'] == 'RETIRED'


# ──────────────────────────────────────────── 分配 → 出库单
def test_create_from_allocation(env):
    ds = env['ds']
    req_line_id = ds.insert('requisition_lines', {
        'requisition_id': 1, 'line_no': 10, 'line_type': 'goods',
        'item_id': env['item_id'], 'qty': 5, 'uom_id': UOM_ID,
        'resolved_source_org_id': ORG_ID,
        'deliver_to_location_id': env['bin_id'],
        'status': 'open',
    })
    allocation_id = ds.insert('demand_allocations', {
        'demand_bo': 'requisition', 'demand_id': 1,
        'demand_line_id': req_line_id, 'demand_line_no': 10,
        'qty': 4, 'uom_id': UOM_ID, 'charge_basis': 'inventory',
        'status': 'active',
    })
    result = _service(env).create_from_allocation(
        allocation_id, issue_date='2026-11-23')
    header = ds.find('inventory_issues', {'id': result['inventory_issue_id']})[0]
    line = ds.find('inventory_issue_lines', {'id': result['line_ids'][0]})[0]
    allocation = ds.find('demand_allocations', {'id': allocation_id})[0]
    assert header['status'] == 'draft'
    assert header['issue_type'] == 'production_issue'
    assert line['qty'] == 4
    assert line['item_id'] == env['item_id']
    assert allocation['target_bo'] == 'inventory_issue'
    assert allocation['target_id'] == header['id']
    assert allocation['target_line_id'] == line['id']

    again = _service(env).create_from_allocation(allocation_id)
    assert again['idempotent'] is True
    assert again['inventory_issue_id'] == header['id']


def test_create_from_allocation_replays_claimed_key(env):
    """CAP-16 并发分支：键已被并发请求领取 → 返回首次结果，不重复建单。"""
    from meta.core.idempotency import build_key
    from meta.core.task_idempotency import (
        claim_idempotent, complete_idempotent, ensure_idempotency_table)

    ds = env['ds']
    req_line_id = ds.insert('requisition_lines', {
        'requisition_id': 1, 'line_no': 20, 'line_type': 'goods',
        'item_id': env['item_id'], 'qty': 5, 'uom_id': UOM_ID,
        'resolved_source_org_id': ORG_ID,
        'deliver_to_location_id': env['bin_id'],
        'status': 'open',
    })
    allocation_id = ds.insert('demand_allocations', {
        'demand_bo': 'requisition', 'demand_id': 1,
        'demand_line_id': req_line_id, 'demand_line_no': 20,
        'qty': 4, 'uom_id': UOM_ID, 'charge_basis': 'inventory',
        'status': 'active',
    })

    # 模拟并发请求已领取并回写首次结果（本请求进入时业务侧还看不到目标单）
    key = build_key('inventory_issue', str(allocation_id))
    ensure_idempotency_table(ds)
    seed = {
        'inventory_issue_id': 990001, 'issue_no': 'ISS-SEED',
        'status': 'draft', 'org_id': ORG_ID, 'location_id': env['bin_id'],
        'issue_type': 'production_issue', 'line_ids': [990002],
        'allocation_ids': [allocation_id], 'idempotent': False,
    }
    with ds.transaction():
        assert claim_idempotent(ds, key) is True
        complete_idempotent(ds, key, seed)

    replay = _service(env).create_from_allocation(allocation_id)
    assert replay['idempotent'] is True
    assert replay['inventory_issue_id'] == 990001
    assert replay['issue_no'] == 'ISS-SEED'
    # 未真正建单，也未回写分配指向
    assert ds.query('SELECT id FROM inventory_issues', []) == []
    assert ds.find('demand_allocations', {'id': allocation_id})[0]['target_bo'] is None
