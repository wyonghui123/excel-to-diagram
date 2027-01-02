# ALLOW_RAW_SQL: P0 售后测试自建最小扩展表（参数 / 枚举 / case_evidence / 附件）并直读落库结果
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批228 双后端化：售后 P0 测试自建 SQLite 扩展表，PG 下模块级 skip
"""交易域售后 P0（T1–T4）：可退性 / 预估退款 / 镜像链接与门禁 / 通用举证 / 时限任务与协商。"""
from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest
from meta.tests import test_db_support as _b227_tds

pytestmark = pytest.mark.skipif(
    _b227_tds.current_backend() != 'sqlite',
    reason='批228: 售后 P0 测试自建 SQLite 扩展表，PG 下模块级 skip')

from meta.migrations import v668__after_sale_p0_params as v606
from meta.migrations import v669__case_evidence as v607
from meta.migrations import v670__channel_after_sale_links as v608
from meta.migrations import v609__omni_task_kind_after_sale as v609
from meta.services import case_evidence_service as evidence_svc
from meta.services.omni_after_sale_service import OmniAfterSaleService
from meta.services.omni_common import OmniError
from meta.tests.omni import test_omni_after_sale_service as legacy
from meta.tests.omni.omni_fixtures import add_rule
from meta.tests.shared.mocks import MemDataSource

MOMENT = legacy.MOMENT
_STATE = {'ds': None}

EXTRA_P0_DDL = """
CREATE TABLE IF NOT EXISTS control_parameter_defs (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(60) NOT NULL,
    name VARCHAR(100) NOT NULL,
    domain VARCHAR(200) NOT NULL DEFAULT 'sales',
    value_type VARCHAR(200) NOT NULL DEFAULT 'string',
    enum_type_id INTEGER,
    target_bo VARCHAR(60),
    default_value TEXT,
    description TEXT,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    uid TEXT(40),
    UNIQUE (tenant_id, code)
);
CREATE TABLE IF NOT EXISTS control_parameter_values (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    control_parameter_id INTEGER NOT NULL,
    org_id INTEGER,
    document_type_id INTEGER,
    line_type_id INTEGER,
    item_group_id INTEGER,
    specificity_rank INTEGER NOT NULL DEFAULT 100,
    value TEXT NOT NULL,
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    created_at DATETIME,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS enum_types (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id VARCHAR(200) PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL,
    mutability VARCHAR(200) NOT NULL,
    dimension_schema TEXT,
    description TEXT,
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS enum_values (
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    enum_type_id VARCHAR(200) NOT NULL,
    code VARCHAR(200) NOT NULL,
    name VARCHAR(200) NOT NULL,
    name_en VARCHAR(200),
    dimensions TEXT,
    sort_order INTEGER DEFAULT 0,
    is_active INTEGER DEFAULT 1,
    is_system INTEGER DEFAULT 0,
    parent_code VARCHAR(200),
    metadata TEXT,
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS permissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(200) UNIQUE NOT NULL,
    name VARCHAR(200) NOT NULL,
    resource_type VARCHAR(200),
    action VARCHAR(200),
    description TEXT,
    resource_id INTEGER,
    scope VARCHAR(200) DEFAULT 'all'
);
CREATE TABLE IF NOT EXISTS attachments (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    original_file_name VARCHAR(200) NOT NULL,
    display_name VARCHAR(200),
    mime_type VARCHAR(200) NOT NULL,
    size_bytes INTEGER NOT NULL,
    sha256 VARCHAR(200) NOT NULL,
    storage_backend VARCHAR(200) NOT NULL DEFAULT 'fs',
    storage_key VARCHAR(200) NOT NULL,
    category VARCHAR(200) NOT NULL DEFAULT 'other',
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    scan_status VARCHAR(200) NOT NULL DEFAULT 'unchecked',
    supersedes_id INTEGER,
    uploaded_by VARCHAR(200) NOT NULL,
    uploaded_at DATETIME NOT NULL,
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS attachment_links (
    created_at DATETIME,
    created_by VARCHAR(200),
    updated_by VARCHAR(200),
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attachment_id INTEGER NOT NULL,
    target_type VARCHAR(200) NOT NULL,
    target_id INTEGER NOT NULL,
    link_role VARCHAR(200) NOT NULL DEFAULT 'supporting',
    seq INTEGER NOT NULL DEFAULT 10,
    is_primary INTEGER NOT NULL DEFAULT 0,
    visibility VARCHAR(200) NOT NULL DEFAULT 'internal',
    status VARCHAR(200) NOT NULL DEFAULT 'active',
    description TEXT,
    tenant_id INTEGER NOT NULL DEFAULT 1
);
"""


def _build():
    conn, ds = legacy._build()
    _STATE['ds'] = ds
    conn.executescript(EXTRA_P0_DDL)
    task_cols = {row[1] for row in conn.execute('PRAGMA table_info(tasks)')}
    if 'due_at' not in task_cols:
        conn.execute('ALTER TABLE tasks ADD COLUMN due_at DATETIME')
    v606.migrate_conn(conn)
    v607.migrate_conn(conn)
    conn.commit()
    return conn, ds


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    import meta.services.equipment_case_executor  # noqa: F401
    import meta.services.inventory_case_executor  # noqa: F401
    from meta.core import bo_framework as _bf_mod
    from meta.services import sales_order_return_actions as _so_ra
    from meta.services.document_number_service import DocumentNumberService

    seq = {'n': 0}

    def _fake_allocate(self, object_type, payload, *, required=False):
        seq['n'] += 1
        return 'SO-AS-P0-%04d' % seq['n']

    monkeypatch.setattr(DocumentNumberService, 'allocate_for', _fake_allocate)
    monkeypatch.setattr(_so_ra, 'ensure_idempotency_table', lambda ds: None)
    table_map = {
        'sales_order': 'sales_orders',
        'sales_order_line': 'sales_order_lines',
        'sales_order_schedule': 'sales_order_schedules',
    }

    def _fake_execute(object_type, action, params=None):
        if action != 'crud_create':
            raise AssertionError('unexpected bo action: %s' % action)
        ds = _STATE['ds']
        table = table_map[object_type]
        cols = set(ds.get_table_columns(table))
        data = {k: v for k, v in (params or {}).items() if k in cols}
        new_id = ds.insert(table, data)
        return SimpleNamespace(success=True, data={'id': new_id}, message='')

    monkeypatch.setattr(_bf_mod.bo_framework, 'execute', _fake_execute)
    yield


def _seed_fulfilled_order(conn, order_id=3, status='fulfilled',
                          item_id=900, qty=2, unit_price=100,
                          order_date='2026-12-10 08:00:00'):
    conn.execute(
        'INSERT OR REPLACE INTO sales_orders (id, order_no, document_type_id, '
        "order_date, customer_account_id, org_id, sales_org_id, currency_id, "
        "status, channel, order_source, created_at, updated_at, tenant_id) "
        "VALUES (?, ?, 1, ?, 1001, 1, 1, 'CNY', ?, 'ecommerce', 'channel', ?, "
        "?, 1)", [order_id, 'SO-P0-%s' % order_id, order_date, status,
                  order_date, order_date])
    net = round(qty * unit_price, 2)
    conn.execute(
        'INSERT OR REPLACE INTO sales_order_lines (id, order_id, line_no, '
        'line_type_id, item_id, description, qty, qty_authorized, uom_id, '
        'unit_price, net_amount, tax_base_amount, tax_amount, gross_amount, '
        'header_discount_amount, header_surcharge_amount, plant_location_id, '
        "status, tenant_id) VALUES (?, ?, 1, 1, ?, 'P0 商品', ?, ?, 3, ?, ?, "
        "?, 0, ?, 0, 0, 7, 'open', 1)",
        [order_id * 100 + 1, order_id, item_id, qty, qty, unit_price, net,
         net, net])
    conn.commit()
    return order_id * 100 + 1


def _add_fee_rule(ds, rule_key='AS_P0_FEE', fee_rate=0.1, window_days=30):
    add_rule(
        ds, rule_key, 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        {'type': 'batch', 'params': {'actions': [
            {'type': 'allow_return', 'params': {'window_days': window_days}},
            {'type': 'allow_exchange', 'params': {'allowed': True,
                                                  'window_days': window_days}},
            {'type': 'route_return_location', 'params': {}},
            {'type': 'refund_mode', 'params': {'mode': 'original'}},
            {'type': 'require_inspection', 'params': {'required': False}},
            {'type': 'require_platform_sync', 'params': {'required': False}},
            {'type': 'apply_return_fee', 'params': {'rate': fee_rate}},
        ]}},
        priority=1, channel='all', is_stop_on_match=1)


def _batch_payload(**overrides):
    data = {
        'sales_order_id': 3, 'line_id': 301, 'after_sale_type': 'return',
        'reason_code': 'quality', 'reason_text': '质量问题', 'as_of': MOMENT,
        'delivered_at': '2026-12-12 10:00:00',
    }
    data.update(overrides)
    return data


# ------------------------------------------------------------------ T1 可退性 / 预估退款
def test_check_returnable_fulfilled_qty_and_window():
    conn, ds = _build()
    line_id = _seed_fulfilled_order(conn, order_id=3)
    svc = OmniAfterSaleService(ds)

    # 非已履约订单 → AFTER_SALE_ORDER_NOT_FULFILLED
    not_fulfilled = svc.check_returnable(order_id=1, line_ids=[1],
                                          at=MOMENT)
    assert not_fulfilled['returnable'] is False
    assert not_fulfilled['code'] == 'AFTER_SALE_ORDER_NOT_FULFILLED'

    ok = svc.check_returnable(order_id=3, line_ids=[line_id], at=MOMENT,
                              payload={'qty': 2})
    assert ok['returnable'] is True
    assert ok['code'] is None
    assert ok['lines'][0]['available_qty'] == 2.0

    exceeded = svc.check_returnable(order_id=3, line_ids=[line_id],
                                    at=MOMENT, payload={'qty': 3})
    assert exceeded['returnable'] is False
    assert exceeded['code'] == 'AFTER_SALE_QTY_EXCEEDED'

    expired = svc.check_returnable(order_id=3, line_ids=[line_id],
                                   at='2026-12-25 10:00:00')
    assert expired['returnable'] is False
    assert expired['lines'][0]['code'] == 'AFTER_SALE_WINDOW_EXPIRED'


@pytest.mark.parametrize('item_set,payload,expected', [
    ('service', None, 'AFTER_SALE_NON_SHIPPABLE_ITEM'),
    ('asset', None, 'AFTER_SALE_ASSETABLE_ITEM'),
    ('goods', {'platform_allowed': False}, 'AFTER_SALE_PLATFORM_NOT_ALLOWED'),
])
def test_check_returnable_item_and_platform_rejections(item_set, payload,
                                                       expected):
    conn, ds = _build()
    line_id = _seed_fulfilled_order(conn, order_id=3)
    if item_set == 'service':
        conn.execute(
            "UPDATE items SET item_type = 'service' WHERE id = 900")
    elif item_set == 'asset':
        cols = {row[1] for row in conn.execute('PRAGMA table_info(items)')}
        if 'asset_managed' not in cols:
            conn.execute(
                'ALTER TABLE items ADD COLUMN asset_managed INTEGER DEFAULT 0')
        conn.execute('UPDATE items SET asset_managed = 1 WHERE id = 900')
    conn.commit()
    svc = OmniAfterSaleService(ds)
    result = svc.check_returnable(order_id=3, line_ids=[line_id], at=MOMENT,
                                  payload=payload)
    assert result['returnable'] is False
    assert result['lines'][0]['code'] == expected


def test_estimate_refund_is_read_only_and_applies_fee():
    conn, ds = _build()
    line_id = _seed_fulfilled_order(conn, order_id=3)
    _add_fee_rule(ds, fee_rate=0.1)
    before = conn.execute('SELECT COUNT(*) FROM cases').fetchone()[0]
    svc = OmniAfterSaleService(ds)
    est = svc.estimate_refund(order_id=3, lines=[{'line_id': line_id,
                                                  'qty': 1}],
                              payload={'currency': 'USD'})
    assert est['currency'] == 'CNY'
    assert est['manual_required'] is True
    assert est['lines'][0]['qty'] == 1.0
    assert est['lines'][0]['paid_share'] == 100.0
    assert est['lines'][0]['restocking_fee'] == 10.0
    assert est['lines'][0]['refundable'] == 90.0
    assert est['total'] == 90.0
    assert est['rule_refs']
    after = conn.execute('SELECT COUNT(*) FROM cases').fetchone()[0]
    assert after == before


def test_dsl_allow_cancel_and_cancel_not_allowed_code():
    conn, ds = _build()
    line_id = _seed_fulfilled_order(conn, order_id=3)
    add_rule(
        ds, 'AS_P0_CANCEL', 'after_sale',
        {'all': [{'field': 'sales_channel', 'op': 'eq', 'value': 'ecommerce'}]},
        {'type': 'batch', 'params': {'actions': [
            {'type': 'allow_return', 'params': {'window_days': 30}},
            {'type': 'allow_cancel', 'params': {'allowed': False}},
        ]}},
        priority=1, channel='all', is_stop_on_match=1)
    svc = OmniAfterSaleService(ds)
    result = svc.check_returnable(
        order_id=3, line_ids=[line_id], at=MOMENT,
        payload={'after_sale_type': 'cancel', 'sales_channel': 'ecommerce'})
    assert result['returnable'] is False
    assert result['lines'][0]['code'] == 'AFTER_SALE_CANCEL_NOT_ALLOWED'


def test_v606_params_seeded_and_override_priority():
    conn, ds = _build()
    row = conn.execute(
        "SELECT default_value FROM control_parameter_defs WHERE code = ?",
        ['after_sale.window_days']).fetchone()
    assert row is not None and row[0] == '7'
    assert conn.execute(
        "SELECT 1 FROM enum_types WHERE id = 'after_sale_reject_reason'"
    ).fetchone() is not None
    # 幂等：重复 migrate 不重复插入
    v606.migrate_conn(conn)
    assert conn.execute(
        "SELECT COUNT(*) FROM control_parameter_defs WHERE code LIKE "
        "'after_sale.%'").fetchone()[0] == 6


# ------------------------------------------------------------------ T2 镜像链接 / 退款门禁
def test_v608_channel_after_sale_links_migration_backfill():
    conn = sqlite3.connect(':memory:')
    conn.executescript("""
        CREATE TABLE channel_after_sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER DEFAULT 1,
            sales_order_id INTEGER,
            external_after_sale_no TEXT,
            internal_return_order_id INTEGER
        );
        CREATE TABLE cases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tenant_id INTEGER DEFAULT 1,
            external_ref TEXT,
            source_object_type TEXT,
            source_object_id TEXT
        );
    """)
    conn.execute(
        "INSERT INTO channel_after_sales (id, tenant_id, sales_order_id, "
        "external_after_sale_no, internal_return_order_id) VALUES "
        "(1, 1, 10, 'AS-EXT-1', 88)")
    conn.execute(
        "INSERT INTO cases (id, tenant_id, external_ref, source_object_type, "
        "source_object_id) VALUES (1, 1, 'AS-EXT-1', 'sales_order', '10')")
    assert v608.migrate_conn(conn) is True
    assert v608.verify_conn(conn) is True
    row = conn.execute(
        'SELECT linked_case_id, linked_return_order_id FROM channel_after_sales '
        'WHERE id = 1').fetchone()
    assert row[0] == 1
    assert row[1] == 88


def test_request_refund_requires_inspection_gate():
    conn, ds = _build()
    add_rule(
        ds, 'AS_P0_INSPECT', 'after_sale',
        {'all': [{'field': 'channel', 'op': 'eq', 'value': 'ecommerce'}]},
        {'type': 'batch', 'params': {'actions': [
            {'type': 'allow_return', 'params': {'window_days': 30}},
            {'type': 'route_return_location', 'params': {}},
            {'type': 'refund_mode', 'params': {'mode': 'original'}},
            {'type': 'require_inspection', 'params': {'required': True}},
            {'type': 'require_platform_sync', 'params': {'required': False}},
        ]}},
        priority=1, channel='all', is_stop_on_match=1)
    svc = OmniAfterSaleService(ds)
    created = svc.create_after_sale(
        _batch_payload(sales_order_id=1, line_id=1), actor='tester')
    case_id = created['case']['id']
    svc.approve_after_sale(case_id, {'approved': True}, actor='tester')
    with pytest.raises(OmniError) as err:
        svc.request_refund(case_id, {'amount': 50, 'refund_seq': 1},
                           actor='tester')
    assert err.value.code == 'AFTER_SALE_INSPECTION_REQUIRED'
    assert err.value.http_status == 409


# ------------------------------------------------------------------ T3 通用举证
def test_v607_case_evidence_constraints_and_append_only():
    conn, ds = _build()
    assert v607.verify_conn(conn) is True
    # case_id 与 (subject_type, subject_id) 至少一个非空
    with pytest.raises(evidence_svc.CaseEvidenceError) as err:
        evidence_svc.submit_evidence(ds, {
            'scene': 'platform_arbitration', 'evidence_type': 'TEXT',
            'content': '缺主体'})
    assert err.value.code == 'CASE_EVIDENCE_SUBJECT_REQUIRED'
    # 多态 subject（非 case）
    ev = evidence_svc.submit_evidence(ds, {
        'subject_type': 'rma_order', 'subject_id': 77,
        'scene': 'rma_appeal', 'evidence_type': 'LOGISTICS_NO',
        'content': 'SF123456'}, actor='agent1', at=MOMENT)
    assert ev['id'] > 0
    assert ev['subject_type'] == 'rma_order'
    assert ev['result'] == 'PENDING'
    assert ev['submitted_by_type'] == 'AGENT'
    # 可扩展字典校验
    with pytest.raises(evidence_svc.CaseEvidenceError) as err:
        evidence_svc.submit_evidence(ds, {
            'case_id': 1, 'scene': 'not_a_scene',
            'evidence_type': 'TEXT'})
    assert err.value.code == 'CASE_EVIDENCE_ENUM_INVALID'
    # 仅 result 字段可更新
    updated = evidence_svc.set_result(ds, ev['id'], {
        'result': 'ACCEPTED', 'result_by': 9, 'remark': 'ok'},
        actor='reviewer', at=MOMENT)
    assert updated['result'] == 'ACCEPTED'
    assert updated['result_by'] == 9
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "UPDATE case_evidence SET content = '篡改' WHERE id = ?",
            [ev['id']])
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute('DELETE FROM case_evidence WHERE id = ?', [ev['id']])


def test_case_evidence_attachment_links_and_list():
    conn, ds = _build()
    conn.execute(
        "INSERT INTO attachments (id, original_file_name, mime_type, "
        "size_bytes, sha256, storage_key, uploaded_by, uploaded_at) VALUES "
        "(11, 'photo.jpg', 'image/jpeg', 1024, 'abc', 'k/11', 'tester', ?)",
        [MOMENT])
    conn.commit()
    ev = evidence_svc.submit_evidence(ds, {
        'case_id': 5, 'scene': 'after_sale_negotiation',
        'evidence_type': 'IMAGE', 'content': '破损照片',
        'attachment_ids': [11]}, actor='agent1', at=MOMENT)
    assert len(ev['attachments']) == 1
    assert ev['attachments'][0]['attachment_id'] == 11
    assert ev['attachments'][0]['link_role'] == 'supporting'
    listing = evidence_svc.list_evidence(ds, case_id=5,
                                         scene='after_sale_negotiation')
    assert listing['total'] == 1
    assert listing['items'][0]['id'] == ev['id']
    assert listing['items'][0]['attachments'][0]['attachment_id'] == 11


# ------------------------------------------------------------------ T4 时限任务 / 协商 / 平台消息
def test_platform_sla_tasks_kind_due_at_and_arbitration():
    conn, ds = _build()
    line_id = _seed_fulfilled_order(conn, order_id=3)
    svc = OmniAfterSaleService(ds)
    admin = svc.create_after_sale(_batch_payload(
        line_id=line_id, platform_after_sale_no='TB-AS-1',
        platform_deadline_at='2026-12-17 10:00:00',
        require_platform_sync=True), actor='tester')
    case_id = admin['case']['id']
    task = conn.execute(
        'SELECT alert_type, payload FROM alert_events WHERE alert_key = ?',
        ['after_sale_deadline:%s' % case_id]).fetchone()
    assert task is not None
    assert task[0] == 'after_sale_deadline'
    assert '2026-12-17 10:00:00' in str(task[1])
    # 到点前 6 小时：预警（默认提前量 12h）
    warning = svc.check_platform_sla(
        case_id, {'as_of': '2026-12-17 04:00:00'}, actor='tester')
    assert warning['sla']['warning'] is True
    assert warning['sla']['warn_hours'] == 12
    assert warning['sla']['warn_at'] == '2026-12-16 22:00:00'
    assert warning['sla']['overdue'] is False
    # 超时 → 仲裁任务 + overdue 审计
    overdue = svc.check_platform_sla(
        case_id, {'as_of': '2026-12-18 10:00:00'}, actor='tester')
    assert overdue['sla']['overdue'] is True
    assert overdue['sla']['arbitration_task_id']
    arb_task = conn.execute(
        'SELECT alert_type, payload FROM alert_events WHERE alert_key = ?',
        ['after_sale_arbitration:%s' % case_id]).fetchone()
    assert arb_task is not None
    assert arb_task[0] == 'after_sale_arbitration'
    assert '2026-12-17 10:00:00' in str(arb_task[1])


def test_negotiation_requires_reason_and_writes_evidence():
    conn, ds = _build()
    line_id = _seed_fulfilled_order(conn, order_id=3)
    svc = OmniAfterSaleService(ds)
    created = svc.create_after_sale(_batch_payload(line_id=line_id),
                                    actor='tester')
    case_id = created['case']['id']
    with pytest.raises(OmniError) as err:
        svc.record_negotiation_event(case_id, {'result': 'REJECTED'},
                                     actor='agent1')
    assert err.value.code == 'AFTER_SALE_NEGOTIATION_REASON_REQUIRED'
    detail = svc.record_negotiation_event(case_id, {
        'result': 'REJECTED', 'reason_code': 'OUT_OF_WINDOW',
        'reason_text': '超过售后期限', 'content': '客户举证照片',
        'evidence_type': 'IMAGE', 'scene': 'platform_arbitration',
    }, actor='agent1')
    assert detail['negotiation']['seq'] == 1
    assert detail['negotiation']['result'] == 'REJECTED'
    assert detail['evidence']['id'] > 0
    assert detail['evidence']['scene'] == 'platform_arbitration'
    row = conn.execute(
        "SELECT action FROM audit_logs WHERE object_type = 'case' "
        "AND object_id = ? AND action = 'after_sale_negotiation'",
        [case_id]).fetchone()
    assert row is not None


def test_v609_task_kinds_and_platform_message_case_type():
    conn = sqlite3.connect(':memory:')
    conn.executescript("""
        CREATE TABLE tasks (
            id VARCHAR(200) PRIMARY KEY,
            code VARCHAR(200),
            title VARCHAR(200) NOT NULL,
            type VARCHAR(200) NOT NULL DEFAULT 'story',
            status VARCHAR(200) NOT NULL DEFAULT 'pending',
            executor_type VARCHAR(200) NOT NULL,
            task_kind VARCHAR(40) CHECK (task_kind IN ('wms_pick'))
        );
        CREATE TABLE enum_types (
            id VARCHAR(200) PRIMARY KEY, name VARCHAR(200) NOT NULL,
            category VARCHAR(200) NOT NULL, mutability VARCHAR(200) NOT NULL
        );
        CREATE TABLE enum_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT, enum_type_id VARCHAR(200),
            code VARCHAR(200), name VARCHAR(200), name_en VARCHAR(200),
            sort_order INTEGER, is_active INTEGER, is_system INTEGER,
            created_at DATETIME
        );
        CREATE TABLE task_kind_profiles (
            id INTEGER PRIMARY KEY AUTOINCREMENT, kind VARCHAR(40),
            label VARCHAR(120), category VARCHAR(40),
            allowed_doc_ref_types VARCHAR(200), phase VARCHAR(20),
            is_enabled INTEGER, created_at DATETIME, tenant_id INTEGER
        );
        CREATE TABLE case_types (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code VARCHAR(60),
            name VARCHAR(120), domain VARCHAR(40), source_object_types TEXT,
            default_severity VARCHAR(20), stages TEXT,
            allowed_action_codes TEXT, liability_mode VARCHAR(20),
            due_days INTEGER, config TEXT, status VARCHAR(20),
            sort_order INTEGER, description TEXT, created_at DATETIME,
            created_by VARCHAR(60), updated_by VARCHAR(60), tenant_id INTEGER
        );
    """)
    conn.execute("INSERT INTO enum_types VALUES ('task_kind', '任务类型', "
                 "'business', 'extensible')")
    conn.execute(
        "INSERT INTO tasks (id, code, title, status, executor_type, task_kind) "
        "VALUES ('T1', 'C1', '旧任务', 'pending', 'human', 'wms_pick')")
    result = v609.migrate_conn(conn)
    assert result['rebuilt'] is True
    assert result['enum_values'] == 2
    assert result['case_types'] == 1
    assert v609.verify_conn(conn) is True
    kinds = {row[0] for row in conn.execute(
        'SELECT kind FROM task_kind_profiles')}
    assert {'after_sale_deadline', 'after_sale_arbitration'} <= kinds
    # 既有数据保留 + 新 kind 可写入
    assert conn.execute(
        "SELECT COUNT(*) FROM tasks WHERE id = 'T1'").fetchone()[0] == 1
    conn.execute(
        "INSERT INTO tasks (id, code, title, status, executor_type, task_kind) "
        "VALUES ('T2', 'C2', '新任务', 'pending', 'human', "
        "'after_sale_deadline')")
    assert conn.execute('SELECT task_kind FROM tasks WHERE id = \'T2\'').fetchone()[0] \
        == 'after_sale_deadline'


def test_platform_message_convert_to_case_idempotent():
    conn, ds = _build()
    conn.execute(
        "INSERT OR IGNORE INTO case_types (code, name, domain, "
        "source_object_types, default_severity, stages, allowed_action_codes, "
        "liability_mode, status, sort_order, tenant_id) VALUES "
        "('omni_platform_message', '平台消息咨询', 'service', "
        "'[\"platform_message\", \"sales_order\"]', 'minor', "
        "'[\"open\", \"handling\", \"resolved\"]', '[\"resolve\"]', 'none', "
        "'active', 90, 1)")
    conn.commit()
    svc = OmniAfterSaleService(ds)
    payload = {
        'shop_id': 5, 'external_message_id': 'MSG-001',
        'content': '我的订单什么时候发货？', 'buyer_nick': 'buyer_a',
    }
    first = svc.convert_platform_message(payload, actor='agent1')
    assert first['idempotent'] is False
    assert first['case']['source_object_type'] == 'platform_message'
    assert first['case']['external_ref'] == 'platform_message:TB:MSG-001'
    second = svc.convert_platform_message(payload, actor='agent2')
    assert second['idempotent'] is True
    assert second['case']['id'] == first['case']['id']
    count = conn.execute(
        "SELECT COUNT(*) FROM cases WHERE source_object_type = "
        "'platform_message'").fetchone()[0]
    assert count == 1
