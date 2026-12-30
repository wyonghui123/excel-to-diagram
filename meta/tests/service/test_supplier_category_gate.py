# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 测试以 sqlite3 临时库自建表验证品类提交闸门（已登记 SQLITE_ONLY_TESTS）
"""供应商品类提交闸门（GATE-R01~R11）。

覆盖：
  ① off：不判定、不写事件；
  ② warn：逐行判定、拒绝写 deny 事件并放行；
  ③ enforce：首个失败行抛错，后续行不再判定；
  ④ 授权通过：每行一条 allow 事件（单据 / 行 / 物料 / 组织齐全）；
  ⑤ 拒绝原因矩阵：无映射、品类停用、未审批、已过期；
  ⑥ 单据类型范围（gate_objects）；
  ⑦ 关系解析复用（T3-1）与控制参数真实读取。
"""
# ALLOW_RAW_SQL: 测试夹具直插物料组 / 物料，模拟存量主数据。

from datetime import date, timedelta

import pytest


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


import meta.services.supplier_category_gate_service as gate_module
from meta.services.supplier_category_gate_service import (
    SupplierCategoryGateError,
    SupplierCategoryGateService,
)
from meta.services.supplier_category_service import SupplierCategoryService
from meta.services.supplier_gate_service import SupplierGateService
from meta.services.vendor_category_service import (
    REASON_SUPPLIER_CATEGORY_INACTIVE,
    REASON_VENDOR_CATEGORY_EXPIRED,
    REASON_VENDOR_CATEGORY_NOT_APPROVED,
    VendorCategoryService,
)
from meta.tests.shared import crm_p0_support
from meta.tests.shared.schema_subset import create_tables

TODAY = date.today()
PAST = (TODAY - timedelta(days=10)).isoformat()
FUTURE = (TODAY + timedelta(days=30)).isoformat()
FAR_FUTURE = (TODAY + timedelta(days=60)).isoformat()
AFTER_EXPIRY = (TODAY + timedelta(days=31)).isoformat()


def _new_env():
    conn = crm_p0_support.new_connection()
    create_tables(conn, [
        'supplier_categories',
        'vendor_categories',
        'vendor_category_authorization_events',
        'item_groups',
        'items',
        'orgs',
    ], backend='sqlite')
    return conn, crm_p0_support.SqliteDS(conn)


@pytest.fixture()
def env():
    conn, ds = _new_env()
    yield conn, ds
    conn.close()


@pytest.fixture()
def use_gate(monkeypatch):
    """覆盖控制参数读取，避免每例都建参数表。"""
    def _apply(mode='warn', objects=None):
        values = {
            'supplier.category.gate_mode': mode,
            'supplier.category.gate_objects':
                objects or ['purchase_order', 'purchase_contract',
                            'supplier_award'],
        }
        monkeypatch.setattr(
            gate_module, 'read_parameter',
            lambda ds, code, default=None, **kwargs: values.get(code, default))
    return _apply


# ── 夹具 ─────────────────────────────────────────────────────

def _category(ds, code='CAT-GATE', status='active'):
    category = SupplierCategoryService(ds).create({
        'code': code,
        'name': '品类%s' % code,
        'category_type': 'direct',
    })
    if status == 'inactive':
        SupplierCategoryService(ds).deactivate(category['id'])
    return category


def _vendor(conn, code='VGATE', stage='qualified', le_org_id=10):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        (code, '供应商%s' % code))
    party_id = cursor.lastrowid
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage, '
        ' le_org_id) '
        "VALUES (1, ?, 'vendor', 'external', 'active', ?, ?)",
        (party_id, stage, le_org_id))
    return party_id, cursor.lastrowid


def _asl(ds, relation_id, category_id, status='approved', valid_to=None):
    service = VendorCategoryService(ds)
    row = service.create({
        'vendor_relation_id': relation_id,
        'supplier_category_id': category_id,
        'valid_from': PAST,
        'valid_to': valid_to or FAR_FUTURE,
    })
    if status in ('approved', 'suspended'):
        service.approve(row['id'], actor=7)
    if status == 'suspended':
        service.suspend(row['id'], '暂停')
    return row['id']


def _group(conn, code='IG-1', category_id=None):
    cursor = conn.execute(
        'INSERT INTO item_groups (code, name, supplier_category_id) '
        "VALUES (?, ?, ?)", (code, '物料组%s' % code, category_id))
    return cursor.lastrowid


def _item(conn, code='ITEM-1', group_id=None):
    cursor = conn.execute(
        'INSERT INTO items (code, name, item_group_id, base_uom) '
        "VALUES (?, ?, ?, 1)", (code, '物料%s' % code, group_id))
    return cursor.lastrowid


def _events(ds):
    return ds.query(
        'SELECT * FROM vendor_category_authorization_events ORDER BY id')


# ── ① off ────────────────────────────────────────────────────

def test_off_mode_skips_and_writes_no_event(env, use_gate):
    conn, ds = env
    use_gate('off')
    _, relation_id = _vendor(conn)
    group_id = _group(conn)
    item_id = _item(conn, group_id=group_id)

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', document_no='PO-1',
        party_id=1, org_id=10, relation_id=relation_id,
        lines=[{'line_id': 1, 'item_id': item_id}])

    assert result == {'mode': 'off', 'checked': 0, 'warnings': []}
    assert _events(ds) == []


# ── ② warn ───────────────────────────────────────────────────

def test_warn_mode_writes_deny_event_and_allows(env, use_gate):
    conn, ds = env
    use_gate('warn')
    _, relation_id = _vendor(conn)
    group_id = _group(conn)                       # 物料组无品类映射
    item_id = _item(conn, group_id=group_id)

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', document_no='PO-2',
        party_id=1, org_id=10, relation_id=relation_id,
        lines=[{'line_id': 11, 'item_id': item_id}])

    assert result['mode'] == 'warn' and result['checked'] == 1
    assert result['warnings'][0]['reason'] == 'SUPPLIER_CATEGORY_MISSING'
    events = _events(ds)
    assert len(events) == 1
    assert events[0]['decision'] == 'deny'
    assert events[0]['gate_mode'] == 'warn'
    assert events[0]['document_line_id'] == 11
    assert events[0]['item_id'] == item_id


# ── ③ enforce ────────────────────────────────────────────────

def test_enforce_mode_raises_on_first_denied_line(env, use_gate):
    conn, ds = env
    use_gate('enforce')
    _, relation_id = _vendor(conn)
    category = _category(ds)
    _asl(ds, relation_id, category['id'])
    bad_item = _item(conn, code='ITEM-BAD', group_id=_group(conn, 'IG-BAD'))
    good_item = _item(conn, code='ITEM-OK',
                      group_id=_group(conn, 'IG-OK', category['id']))

    with pytest.raises(SupplierCategoryGateError) as error:
        SupplierCategoryGateService(ds).check_document(
            document_type='purchase_order', document_no='PO-3',
            party_id=1, org_id=10, relation_id=relation_id,
            lines=[{'line_id': 21, 'item_id': bad_item},
                   {'line_id': 22, 'item_id': good_item}])

    assert error.value.code == 'SUPPLIER_CATEGORY_MISSING'
    assert error.value.line_id == 21
    # 首个失败行即中断，后续行不判定、不写事件
    assert len(_events(ds)) == 1


# ── ④ 全部通过 ───────────────────────────────────────────────

def test_all_lines_authorized_writes_allow_events(env, use_gate):
    conn, ds = env
    use_gate('warn')
    _, relation_id = _vendor(conn)
    category = _category(ds)
    asl_id = _asl(ds, relation_id, category['id'])
    group_id = _group(conn, category_id=category['id'])
    first = _item(conn, code='ITEM-A', group_id=group_id)
    second = _item(conn, code='ITEM-B', group_id=group_id)

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', document_no='PO-4',
        document_id=99, party_id=1, org_id=10, relation_id=relation_id,
        lines=[{'line_id': 31, 'item_id': first},
               {'line_id': 32, 'item_id': second}])

    assert result['checked'] == 2 and result['warnings'] == []
    events = _events(ds)
    assert [event['decision'] for event in events] == ['allow', 'allow']
    assert [event['document_line_id'] for event in events] == [31, 32]
    assert all(event['asl_id'] == asl_id for event in events)
    assert all(event['supplier_category_id'] == category['id']
               for event in events)
    assert all(event['document_type'] == 'purchase_order' for event in events)
    assert all(event['document_no'] == 'PO-4' for event in events)
    assert all(event['document_id'] == 99 for event in events)
    assert all(event['org_id'] == 10 for event in events)
    assert all(event['vendor_relation_id'] == relation_id for event in events)


# ── ⑤ 拒绝原因矩阵 ───────────────────────────────────────────

def test_inactive_category_denies(env, use_gate):
    conn, ds = env
    use_gate('warn')
    _, relation_id = _vendor(conn)
    category = _category(ds)
    _asl(ds, relation_id, category['id'])
    SupplierCategoryService(ds).deactivate(category['id'])
    item_id = _item(conn, group_id=_group(conn, category_id=category['id']))

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', party_id=1, org_id=10,
        relation_id=relation_id, lines=[{'line_id': 41, 'item_id': item_id}])

    assert result['warnings'][0]['reason'] == REASON_SUPPLIER_CATEGORY_INACTIVE
    assert _events(ds)[0]['reason_code'] == REASON_SUPPLIER_CATEGORY_INACTIVE


def test_pending_asl_denies_not_approved(env, use_gate):
    conn, ds = env
    use_gate('warn')
    _, relation_id = _vendor(conn)
    category = _category(ds)
    _asl(ds, relation_id, category['id'], status='pending')
    item_id = _item(conn, group_id=_group(conn, category_id=category['id']))

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', party_id=1, org_id=10,
        relation_id=relation_id, lines=[{'line_id': 51, 'item_id': item_id}])

    assert result['warnings'][0]['reason'] == REASON_VENDOR_CATEGORY_NOT_APPROVED


def test_expired_asl_denies(env, use_gate):
    conn, ds = env
    use_gate('warn')
    _, relation_id = _vendor(conn)
    category = _category(ds)
    _asl(ds, relation_id, category['id'], valid_to=FUTURE)
    item_id = _item(conn, group_id=_group(conn, category_id=category['id']))

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', party_id=1, org_id=10,
        relation_id=relation_id, as_of=AFTER_EXPIRY,
        lines=[{'line_id': 61, 'item_id': item_id}])

    assert result['warnings'][0]['reason'] == REASON_VENDOR_CATEGORY_EXPIRED
    assert _events(ds)[0]['as_of'] == AFTER_EXPIRY


# ── ⑥ gate_objects ───────────────────────────────────────────

def test_gate_objects_scope_excludes_other_documents(env, use_gate):
    conn, ds = env
    use_gate('enforce', objects=['purchase_order'])
    _, relation_id = _vendor(conn)
    item_id = _item(conn, group_id=_group(conn))

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_contract', party_id=1, org_id=10,
        relation_id=relation_id, lines=[{'line_id': 71, 'item_id': item_id}])

    assert result['checked'] == 0
    assert _events(ds) == []


def test_unresolvable_relation_skips(env, use_gate):
    conn, ds = env
    use_gate('enforce')
    item_id = _item(conn, group_id=_group(conn))

    result = SupplierCategoryGateService(ds).check_document(
        document_type='purchase_order', party_id=999, org_id=10,
        lines=[{'line_id': 81, 'item_id': item_id}])

    assert result['checked'] == 0
    assert _events(ds) == []


# ── ⑦ T3-1 关系解析 & 控制参数真实读取 ───────────────────────

def test_resolve_vendor_relation_returns_relation_id(env):
    conn, ds = env
    party_id, relation_id = _vendor(conn, le_org_id=10)
    resolved = SupplierGateService(ds).resolve_vendor_relation(
        party_id=party_id, org_id=10)

    assert resolved['relation_id'] == relation_id
    assert resolved['le_org_id'] == 10
    assert resolved['stage'] == 'qualified'


def test_gate_mode_read_from_control_parameter(env):
    conn, ds = env
    create_tables(conn, ['control_parameter_defs', 'control_parameter_values'], backend='sqlite')
    conn.execute(
        'INSERT INTO control_parameter_defs '
        '(code, name, domain, value_type, default_value, status, created_at) '
        "VALUES ('supplier.category.gate_mode', '闸门模式', 'procurement', "
        "'string', 'enforce', 'active', datetime('now'))")
    _, relation_id = _vendor(conn)
    item_id = _item(conn, group_id=_group(conn))

    with pytest.raises(SupplierCategoryGateError):
        SupplierCategoryGateService(ds).check_document(
            document_type='purchase_order', party_id=1, org_id=10,
            relation_id=relation_id,
            lines=[{'line_id': 91, 'item_id': item_id}])