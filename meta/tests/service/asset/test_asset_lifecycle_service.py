# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: EXTRA_DDL 为兼容连接夹具 DDL（SQLite/PG 双后端均验证通过）
"""P0-8a 资产生命周期服务单测。

覆盖（对应 plan §13.9 / tasks T6）:
  · 建卡：收货按序列拆卡、领用按数量拆卡、幂等重跑、非资产行跳过；
  · 安装：位置类型/挂载校验、位置投影回写、旧使用期收口、退役设备拦截；
  · 投运：结论落安装记录 + 状态投影、FAIL 拒绝、无安装记录拒绝；
  · 资本化：状态/金额/日期 + 财务关联、低值/阈值拒绝、冲销收口关联；
  · 退役 / RTV：未关闭工单 / 案件 / active 安装阻断，退役收口关联。

口径：全部走真实 SQLiteAdapter + snapshot 建表（不用 pytest 直连主库）。
"""

import re
import shutil
import sqlite3
import uuid

import pytest

from meta.core.key_template_engine import _CREATE_TABLE_SQL
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.table_name_validator import register_table_name
from meta.services.asset_lifecycle_service import (
    AssetLifecycleError,
    AssetLifecycleService,
)
from meta.tests.shared.schema_subset import _load

# 历史字典表无 YAML 声明：显式注册后复用 DataSource CRUD（避免测试内裸 DML）
register_table_name('inventory_transaction_types')

#: snapshot 未包含的平台/字典表：按主库物理结构补建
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
"""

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


ORG_ID = 10
LEGAL_ENTITY_ID = 20


def _uid() -> str:
    return uuid.uuid4().hex[:8]


def _d(value) -> str:
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d')
    return str(value)[:10]


def _dt(value) -> str:
    if hasattr(value, 'strftime'):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    return str(value)[:19]


def _strip_foreign_keys(ddl: str) -> str:
    """去掉表级 FOREIGN KEY 子句（测试库不建父表时避免约束失败）。"""
    if 'FOREIGN KEY' not in ddl.upper():
        return ddl
    kept = [line for line in ddl.splitlines()
            if 'FOREIGN KEY' not in line.upper()]
    return re.sub(r',\s*\)\s*$', ')', '\n'.join(kept).strip())


def _set_param(ds, code: str, value, value_type: str = 'string') -> None:
    def_id = ds.insert('control_parameter_defs', {
        'code': code, 'name': code, 'domain': 'inventory',
        'value_type': value_type, 'default_value': str(value), 'status': 'active',
    })
    ds.insert('control_parameter_values', {
        'control_parameter_id': def_id, 'specificity_rank': 100,
        'value': str(value), 'status': 'active',
    })


def _seed(ds) -> dict:
    ctx = {'ds': ds}

    ds.insert('number_sequences', {
        'code': 'EQUIPMENT_NO', 'name': '设备编号', 'pattern': 'EQ-{SEQ:6}',
        'date_field': 'created_at', 'start_value': 1, 'on_exhaust': 'error',
        'status': 'active',
    })
    _set_param(ds, 'asset.registration.default_asset_class', 'PRODUCTION')

    ctx['currency_id'] = ds.insert('currencies', {
        'code': 'CNY', 'name': '人民币', 'status': 'active',
    })
    ctx['item_id'] = ds.insert('items', {
        'code': 'IT-%s' % _uid(), 'name': '测试服务器',
        'item_group_id': 1, 'base_uom': 1, 'status': 'active',
        'serial_tracked': 1,
    })
    ctx['site_id'] = ds.insert('locations', {
        'code': 'SITE-%s' % _uid(), 'name': 'A 厂区',
        'location_type': 'site', 'serials_allowed': 1, 'status': 'active',
    })
    ctx['zone_id'] = ds.insert('locations', {
        'code': 'ZONE-%s' % _uid(), 'name': 'A-1 区域',
        'location_type': 'zone', 'serials_allowed': 1, 'status': 'active',
        'parent_id': ctx['site_id'],
    })
    ctx['bin_id'] = ds.insert('locations', {
        'code': 'BIN-%s' % _uid(), 'name': 'A-1-01 库位',
        'location_type': 'bin', 'serials_allowed': 1, 'status': 'active',
        'parent_id': ctx['zone_id'],
    })
    ctx['tnx_type_id'] = ds.insert('inventory_transaction_types', {
        'code': 'ISSUE_TO_ASSET', 'name': '领用转资产',
        'category': 'issue', 'direction': 'out',
    })
    return ctx


@pytest.fixture()
def env(tmp_path):
    from meta.core import db_backends as _p2_db
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables
    conn = _tds.new_compat_conn('asset.db', tmp_path=tmp_path)
    create_tables(conn, _ASSET_TABLES)
    create_audit_logs(conn)
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        conn.execute('ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
    conn.executescript(EXTRA_DDL)
    conn.executescript(_CREATE_TABLE_SQL)
    conn.commit()
    ctx = _seed(_tds.CompatSchemaDS(conn))
    yield ctx


def _service(ctx) -> AssetLifecycleService:
    return AssetLifecycleService(ctx['ds'])


def _equipment_row(ctx, equipment_id):
    return ctx['ds'].find('equipment', {'id': equipment_id})[0]


def _make_equipment(ctx, **overrides):
    payload = {
        'equipment_no': 'MAN-%s' % _uid(),
        'name': '手工设备',
        'asset_class': 'PRODUCTION',
        'lifecycle_status': 'IN_STOCK',
        'org_id': ORG_ID,
    }
    payload.update(overrides)
    return ctx['ds'].insert('equipment', payload)


def _make_receipt(ctx, *, qty=1, unit_price=25000.0, serials=0,
                  charge_basis='ASSET'):
    """建 PO + 收货单 + 资产行（可选序列关联），返回 (receipt_id, line_id)。"""
    ds = ctx['ds']
    suffix = _uid()
    po_id = ds.insert('purchase_orders', {
        'order_no': 'PO-%s' % suffix, 'order_date': '2026-11-01',
        'supplier_party_id': 1, 'org_id': ORG_ID, 'purchase_org_id': ORG_ID,
        'currency_id': ctx['currency_id'], 'status': 'confirmed',
    })
    pol_id = ds.insert('purchase_order_lines', {
        'order_id': po_id, 'line_no': '10', 'line_type_id': 1,
        'item_id': ctx['item_id'], 'qty': qty, 'unit_price': unit_price,
        'status': 'open',
    })
    receipt_id = ds.insert('deliveries', {
        'delivery_no': 'RCV-%s' % suffix, 'doc_type': 'purchase_receipt',
        'direction': 'inbound', 'status': 'posted', 'inventory_org_id': ORG_ID,
    })
    line_id = ds.insert('delivery_lines', {
        'delivery_id': receipt_id, 'line_no': 1, 'item_id': ctx['item_id'],
        'order_id': po_id, 'order_line_id': pol_id,
        'charge_basis': charge_basis, 'planned_qty': qty, 'posted_qty': qty,
        'status': 'posted',
    })
    for _ in range(serials):
        serial_id = ds.insert('serial_numbers', {
            'serial_no': 'SN-%s' % _uid(), 'item_id': ctx['item_id'],
            'org_id': ORG_ID, 'source_type': 'received',
        })
        ds.insert('document_serial_links', {
            'doc_type': 'receipt', 'doc_id': receipt_id, 'line_id': line_id,
            'serial_id': serial_id, 'direction': 'in',
        })
    return receipt_id, line_id


def _make_issue_txn(ctx, *, qty=3, direction='out'):
    return ctx['ds'].insert('inventory_transactions', {
        'transaction_no': 'ITX-%s' % _uid(), 'transaction_type_id': ctx['tnx_type_id'],
        'transaction_date': '2026-11-20', 'org_id': ORG_ID,
        'location_id': ctx['bin_id'], 'item_id': ctx['item_id'], 'uom_id': 1,
        'qty': qty, 'base_qty': qty, 'direction': direction,
        'source_doc_type': 'inventory_issue', 'source_doc_id': 1,
        'source_line_id': 1, 'source_event_key': 'k-%s' % _uid(),
    })


def _event_rows(ctx, event_name):
    return ctx['ds'].query(
        'SELECT * FROM event_outbox WHERE event_name = ?', [event_name])


# ──────────────────────────────────────────── 建卡 · 收货
def test_create_from_receipt_serial_cards(env):
    receipt_id, _ = _make_receipt(env, qty=2, serials=2)
    result = _service(env).create_from_receipt(receipt_id)

    assert result['created'] == 2
    assert result['existing'] == 0
    rows = env['ds'].find('equipment', {'source_type': 'RECEIPT'})
    assert len(rows) == 2
    assert sorted(r['card_seq'] for r in rows) == [1, 2]
    assert all(r['equipment_no'].startswith('EQ-') for r in rows)
    assert all(r['acquisition_cost'] == 25000.0 for r in rows)
    assert all(r['currency'] == 'CNY' for r in rows)
    assert all(r['lifecycle_status'] == 'DRAFT' for r in rows)
    assert all(r['serial_number_id'] for r in rows)
    assert len(_event_rows(env, 'asset.registered')) == 2


def test_create_from_receipt_is_idempotent(env):
    receipt_id, _ = _make_receipt(env, qty=2, serials=2)
    service = _service(env)
    service.create_from_receipt(receipt_id)
    again = service.create_from_receipt(receipt_id)

    assert again['created'] == 0
    assert again['existing'] == 2
    assert again['reason'] == 'ALREADY_REGISTERED'
    assert len(env['ds'].find('equipment', {'source_type': 'RECEIPT'})) == 2


def test_create_from_receipt_skips_non_asset_lines(env):
    receipt_id, _ = _make_receipt(env, charge_basis='INVENTORY')
    result = _service(env).create_from_receipt(receipt_id)

    assert result['skipped'] is True
    assert result['reason'] == 'NO_ASSET_LINES'
    assert env['ds'].find('equipment', {'source_type': 'RECEIPT'}) == []


def test_create_from_receipt_nonserial_single_card(env):
    receipt_id, _ = _make_receipt(env, qty=5, serials=0)
    result = _service(env).create_from_receipt(receipt_id)

    assert result['created'] == 1
    row = env['ds'].find('equipment', {'source_type': 'RECEIPT'})[0]
    assert row['quantity'] == 5
    assert row['card_seq'] == 1
    assert row['acquisition_cost'] == 125000.0


# ──────────────────────────────────────────── 建卡 · 领用
def test_create_from_inventory_issue_unit_cards(env):
    _set_param(env['ds'], 'asset.nonserial.unit_card', 'true', 'bool')
    _set_param(env['ds'], 'asset.ledger.creation_timing', 'inventory_issue')
    txn_id = _make_issue_txn(env, qty=3)
    result = _service(env).create_from_inventory_issue(txn_id)

    assert result['created'] == 3
    rows = env['ds'].find('equipment', {'source_inventory_txn_id': txn_id})
    assert sorted(r['card_seq'] for r in rows) == [1, 2, 3]
    assert all(r['quantity'] == 1 for r in rows)
    assert all(r['source_type'] == 'INVENTORY_ISSUE' for r in rows)

    again = _service(env).create_from_inventory_issue(txn_id)
    assert again['created'] == 0
    assert again['existing'] == 3


def test_create_from_inventory_issue_rejects_inbound(env):
    txn_id = _make_issue_txn(env, direction='in')
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).create_from_inventory_issue(txn_id)
    assert exc.value.code == 'ASSET_STATE_INVALID'
    assert '出库' in str(exc.value)


def test_create_from_inventory_issue_rejects_wrong_type(env):
    bad_type = env['ds'].insert('inventory_transaction_types', {
        'code': 'GENERAL_ISSUE', 'name': '普通领用',
        'category': 'issue', 'direction': 'out',
    })
    txn_id = _make_issue_txn(env)
    env['ds'].update('inventory_transactions', txn_id,
                     {'transaction_type_id': bad_type})
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).create_from_inventory_issue(txn_id)
    assert exc.value.code == 'ASSET_STATE_INVALID'
    assert 'ISSUE_TO_ASSET' in str(exc.value)


# ──────────────────────────────────────────── 安装 / 拆卸
def test_install_writes_projection_and_event(env):
    equipment_id = _make_equipment(env)
    result = _service(env).install(equipment_id, env['site_id'])

    assert result['idempotent'] is False
    row = _equipment_row(env, equipment_id)
    assert row['location_id'] == env['site_id']
    assert row['lifecycle_status'] == 'INSTALLED'
    installs = env['ds'].find('equipment_installations', {'equipment_id': equipment_id})
    assert len(installs) == 1
    assert installs[0]['dismantled_at'] is None
    assert len(_event_rows(env, 'asset.installed')) == 1


def test_install_rejects_bin_location(env):
    equipment_id = _make_equipment(env)
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).install(equipment_id, env['bin_id'])
    assert exc.value.code == 'ASSET_LOCATION_INVALID'
    assert _equipment_row(env, equipment_id)['location_id'] is None


def test_install_is_idempotent_for_same_location(env):
    equipment_id = _make_equipment(env)
    service = _service(env)
    first = service.install(equipment_id, env['site_id'])
    second = service.install(equipment_id, env['site_id'])

    assert second['idempotent'] is True
    assert second['installation_id'] == first['installation_id']
    assert len(env['ds'].find('equipment_installations',
                              {'equipment_id': equipment_id})) == 1


def test_install_closes_previous_period(env):
    equipment_id = _make_equipment(env)
    service = _service(env)
    first = service.install(equipment_id, env['site_id'])
    service.install(equipment_id, env['zone_id'])

    installs = env['ds'].find('equipment_installations', {'equipment_id': equipment_id})
    old = [i for i in installs if i['id'] == first['installation_id']][0]
    assert old['dismantled_at'] is not None
    assert len([i for i in installs if i['dismantled_at'] is None]) == 1
    assert _equipment_row(env, equipment_id)['location_id'] == env['zone_id']


def test_install_rejects_retired_equipment(env):
    equipment_id = _make_equipment(env, lifecycle_status='RETIRED')
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).install(equipment_id, env['site_id'])
    assert exc.value.code == 'ASSET_STATE_INVALID'


def test_dismantle_clears_projection(env):
    equipment_id = _make_equipment(env)
    service = _service(env)
    service.install(equipment_id, env['site_id'])

    result = service.dismantle(equipment_id)
    assert result['idempotent'] is False
    row = _equipment_row(env, equipment_id)
    assert row['location_id'] is None
    assert row['lifecycle_status'] == 'IN_STOCK'

    again = service.dismantle(equipment_id)
    assert again['idempotent'] is True


# ──────────────────────────────────────────── 投运
def test_commission_sets_in_service(env):
    equipment_id = _make_equipment(env)
    service = _service(env)
    service.install(equipment_id, env['site_id'])

    result = service.commission(equipment_id, commissioned_at='2026-11-21 09:00:00')
    assert result['commission_result'] == 'PASS'
    row = _equipment_row(env, equipment_id)
    assert row['lifecycle_status'] == 'IN_SERVICE'
    assert _d(row['commission_date']) == '2026-11-21'
    install = env['ds'].find('equipment_installations',
                             {'equipment_id': equipment_id})[0]
    assert _dt(install['commissioned_at']) == '2026-11-21 09:00:00'
    assert install['commission_result'] == 'PASS'
    assert len(_event_rows(env, 'asset.in_service')) == 1

    again = service.commission(equipment_id)
    assert again['idempotent'] is True


def test_commission_fail_is_rejected(env):
    equipment_id = _make_equipment(env)
    service = _service(env)
    service.install(equipment_id, env['site_id'])

    with pytest.raises(AssetLifecycleError) as exc:
        service.commission(equipment_id, commission_result='FAIL')
    assert exc.value.code == 'ASSET_COMMISSION_FAILED'
    assert _equipment_row(env, equipment_id)['lifecycle_status'] == 'INSTALLED'


def test_commission_requires_active_installation(env):
    equipment_id = _make_equipment(env)
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).commission(equipment_id)
    assert exc.value.code == 'ASSET_STATE_INVALID'


# ──────────────────────────────────────────── 资本化
def _commissioned_equipment(ctx, *, unit_price=25000.0):
    receipt_id, _ = _make_receipt(ctx, qty=1, unit_price=unit_price)
    service = _service(ctx)
    equipment_id = service.create_from_receipt(receipt_id)['equipment_ids'][0]
    service.install(equipment_id, ctx['site_id'])
    service.commission(equipment_id, commissioned_at='2026-11-21 09:00:00')
    return equipment_id


def test_capitalize_writes_status_and_financial_link(env):
    equipment_id = _commissioned_equipment(env)
    result = _service(env).capitalize(
        equipment_id, external_system='SAP', external_asset_id='ANL-001',
        legal_entity_org_id=LEGAL_ENTITY_ID)

    assert result['capitalization_status'] == 'CAPITALIZED'
    assert _d(result['capitalization_date']) == '2026-11-21'
    row = _equipment_row(env, equipment_id)
    assert row['capitalization_status'] == 'CAPITALIZED'
    assert row['capitalized_cost'] == 25000.0

    links = env['ds'].find('asset_financial_links', {'equipment_id': equipment_id})
    assert len(links) == 1
    assert _d(links[0]['valid_from']) == '2026-11-21'
    assert links[0]['valid_to'] is None
    assert len(_event_rows(env, 'asset.capitalized')) == 1


def test_capitalize_is_idempotent(env):
    equipment_id = _commissioned_equipment(env)
    service = _service(env)
    service.capitalize(equipment_id)
    again = service.capitalize(equipment_id)
    assert again['idempotent'] is True


def test_capitalize_rejects_low_value(env):
    equipment_id = _commissioned_equipment(env, unit_price=10000.0)
    assert _equipment_row(env, equipment_id)['low_value_flag'] == 1
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).capitalize(equipment_id)
    assert exc.value.code == 'ASSET_LOW_VALUE'


def test_capitalize_rejects_below_threshold(env):
    equipment_id = _commissioned_equipment(env, unit_price=1000.0)
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).capitalize(equipment_id)
    assert exc.value.code == 'ASSET_BELOW_THRESHOLD'


def test_reverse_capitalization_closes_link(env):
    equipment_id = _commissioned_equipment(env)
    service = _service(env)
    service.capitalize(equipment_id, external_system='SAP',
                       external_asset_id='ANL-002',
                       legal_entity_org_id=LEGAL_ENTITY_ID)

    result = service.reverse_capitalization(equipment_id, reason='错记')
    assert result['capitalization_status'] == 'REVERSED'
    assert _equipment_row(env, equipment_id)['capitalization_status'] == 'REVERSED'
    link = env['ds'].find('asset_financial_links', {'equipment_id': equipment_id})[0]
    assert link['valid_to'] is not None
    assert len(_event_rows(env, 'asset.capitalization_reversed')) == 1

    with pytest.raises(AssetLifecycleError):
        service.reverse_capitalization(equipment_id)


# ──────────────────────────────────────────── 退役 / RTV
def test_retire_blocked_by_active_installation(env):
    equipment_id = _make_equipment(env)
    _service(env).install(equipment_id, env['site_id'])

    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).retire(equipment_id)
    assert exc.value.code == 'ASSET_RETIRE_BLOCKED'
    blocker = next(b for b in exc.value.details['blockers'] if '安装使用期' in b)
    # G4 验收：阻断项必须列出安装位置与安装时间
    assert 'A 厂区' in blocker
    install = env['ds'].query(
        'SELECT installed_at FROM equipment_installations WHERE equipment_id = ?',
        [equipment_id])[0]
    assert str(install['installed_at'])[:10] in blocker


def test_retire_blocked_by_open_work_order(env):
    equipment_id = _make_equipment(env)
    env['ds'].insert('work_orders', {
        'work_order_no': 'WO-%s' % _uid(), 'order_type': 'repair',
        'order_id': 1, 'order_line_id': 1, 'status': 'In Progress',
        'equipment_id': equipment_id,
    })
    blockers = _service(env).retire_blockers(equipment_id)
    assert any('工单' in b for b in blockers)


def test_retire_blocked_by_open_case(env):
    equipment_id = _make_equipment(env)
    env['ds'].insert('cases', {
        'case_no': 'CASE-%s' % _uid(), 'case_type_id': 1, 'case_type_code': 'FAULT',
        'source_object_type': 'equipment', 'source_object_id': str(equipment_id),
        'title': '设备故障', 'status': 'open', 'detected_at': '2026-11-20 08:00:00',
        'opened_at': '2026-11-20 08:00:00', 'opened_by': 'u1',
    })
    blockers = _service(env).retire_blockers(equipment_id)
    assert any('案件' in b for b in blockers)


def test_retire_success_closes_financial_links(env):
    equipment_id = _commissioned_equipment(env)
    service = _service(env)
    service.capitalize(equipment_id, external_system='SAP',
                       external_asset_id='ANL-003',
                       legal_entity_org_id=LEGAL_ENTITY_ID)
    service.dismantle(equipment_id)

    result = service.retire(equipment_id, retired_at='2026-11-22 10:00:00',
                            retirement_reason='寿命到期')
    assert result['lifecycle_status'] == 'RETIRED'
    row = _equipment_row(env, equipment_id)
    assert row['lifecycle_status'] == 'RETIRED'
    assert _d(row['retirement_date']) == '2026-11-22'
    assert _dt(row['retired_at']) == '2026-11-22 10:00:00'
    link = env['ds'].find('asset_financial_links', {'equipment_id': equipment_id})[0]
    assert link['valid_to'] is not None
    assert len(_event_rows(env, 'asset.retired')) == 1

    again = service.retire(equipment_id)
    assert again['idempotent'] is True


def test_rtv_blocked_when_capitalized(env):
    equipment_id = _commissioned_equipment(env)
    service = _service(env)
    service.capitalize(equipment_id)
    service.dismantle(equipment_id)

    blockers = service.rtv_blockers(equipment_id)
    assert blockers and any('资本化' in b for b in blockers)
    with pytest.raises(AssetLifecycleError) as exc:
        service.assert_rtv_allowed(equipment_id)
    assert exc.value.code == 'ASSET_RTV_BLOCKED'


# ──────────────────────────────────────────── A1 水位回写 / A5 建卡时点
def test_create_from_receipt_marks_line_created(env):
    receipt_id, line_id = _make_receipt(env, qty=1, serials=1)
    _service(env).create_from_receipt(receipt_id)

    line = env['ds'].find('delivery_lines', {'id': line_id})[0]
    assert line['asset_card_status'] == 'CREATED'


def test_create_from_receipt_skips_when_issue_timing(env):
    _set_param(env['ds'], 'asset.ledger.creation_timing', 'inventory_issue')
    receipt_id, line_id = _make_receipt(env, qty=1, serials=1)
    result = _service(env).create_from_receipt(receipt_id)

    assert result['skipped'] is True
    assert result['reason'] == 'CREATION_TIMING_MISMATCH'
    assert env['ds'].find('equipment', {'source_receipt_line_id': line_id}) == []
    line = env['ds'].find('delivery_lines', {'id': line_id})[0]
    assert line['asset_card_status'] == 'SKIPPED'


def test_create_from_inventory_issue_rejects_receipt_timing(env):
    txn_id = _make_issue_txn(env, qty=1)
    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).create_from_inventory_issue(txn_id)
    assert exc.value.code == 'CREATION_TIMING_MISMATCH'


# ──────────────────────────────────────────── A3/A4 状态集中派生
def test_dismantle_after_commission_returns_in_stock(env):
    equipment_id = _commissioned_equipment(env)
    _service(env).dismantle(equipment_id)

    assert _equipment_row(env, equipment_id)['lifecycle_status'] == 'IN_STOCK'


def test_retire_scrapped_is_derived_scrapped(env):
    equipment_id = _make_equipment(env)
    result = _service(env).retire(equipment_id, scrapped=True)

    assert result['lifecycle_status'] == 'SCRAPPED'
    assert _equipment_row(env, equipment_id)['lifecycle_status'] == 'SCRAPPED'


# ──────────────────────────────────────────── A6 资本化前置
def test_capitalize_requires_commission(env):
    equipment_id = _make_equipment(env)
    service = _service(env)
    service.install(equipment_id, env['site_id'])

    with pytest.raises(AssetLifecycleError) as exc:
        service.capitalize(equipment_id)
    assert exc.value.code == 'ASSET_NOT_COMMISSIONED'


def test_capitalize_rejects_fail_commission(env):
    equipment_id = _commissioned_equipment(env)
    install = env['ds'].find('equipment_installations',
                             {'equipment_id': equipment_id})[0]
    env['ds'].update('equipment_installations', install['id'],
                     {'commission_result': 'FAIL'})

    with pytest.raises(AssetLifecycleError) as exc:
        _service(env).capitalize(equipment_id)
    assert exc.value.code == 'ASSET_COMMISSION_FAILED'
