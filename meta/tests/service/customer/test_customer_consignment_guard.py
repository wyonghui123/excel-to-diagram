# -*- coding: utf-8 -*-
"""批次 C：客户寄售守卫（spec §10 R1/R2/R5/R6/R8）。

覆盖:
  · R8 地点映射：location_type 必须 site、不得被其他客户占用、组织一致
  · R2 消耗头客户 / 组织必须与 site 映射一致（写时兜底）
  · R6 已确认消耗的行只读 / 单据禁删（一律走冲销）
  · R1 客户现场仓只接受寄售动作（库存过账侧 InventoryGuardService）
  · R5 已开票消耗不可红冲（服务层，复用批次 B 夹具）

夹具：内存 SQLite 精简库（inventory_test_doubles + v328 寄售表）。
"""

import os
import types

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.customer_consignment_guard_interceptor import (
    CC_CUSTOMER_MISMATCH,
    CC_SITE_INVALID,
    CustomerConsignmentGuardInterceptor,
)
from meta.migrations.v328__customer_consignment_core import TABLE_DDL
from meta.services.customer_consignment_service import (
    CC_INVOICED_LOCKED,
    CC_STATE_INVALID,
    CustomerConsignmentError,
)
from meta.services.inventory_guard_service import (
    CONSIGN_SITE_ACTION_DENIED,
    InventoryError,
    InventoryGuardService,
)
from meta.tests.inventory_test_doubles import (
    BATCH_ID,
    ITEM_ID,
    LOCATION_ID,
    ORG_ID,
    OTHER_LOCATION_ID,
    OTHER_ORG_ID,
    UOM_ID,
    MemDS,
    build_db,
    seed,
)
from meta.tests.service.customer.test_customer_consignment_consumption import (
    _env as consumption_env,
    _owned_balance,
    _payload,
    _service as consumption_service,
)

CUSTOMER_ID = 501
OTHER_CUSTOMER_ID = 502
SITE_ID = 21
DAY = '2026-11-20'

_INTERCEPTOR = CustomerConsignmentGuardInterceptor()
_SITE_DDL = dict(TABLE_DDL)['customer_consignment_sites']
_CONSUMPTION_DDL = dict(TABLE_DDL)['customer_consignment_consumptions']


# ----------------------------------------------------------------------
# 夹具
# ----------------------------------------------------------------------
def _env():
    conn = seed(build_db())
    conn.execute('ALTER TABLE locations ADD COLUMN location_type TEXT')
    conn.execute("UPDATE locations SET location_type = 'site' WHERE id = ?",
                 [LOCATION_ID])
    conn.execute(
        "UPDATE locations SET location_type = 'internal' WHERE id = ?",
        [OTHER_LOCATION_ID])
    conn.execute(
        "INSERT INTO locations (id, code, name, status, org_id, location_type) "
        "VALUES (30, 'LOC30', '库位30', 'active', ?, 'internal')", [ORG_ID])
    conn.execute(_SITE_DDL)
    conn.execute(
        'INSERT INTO customer_consignment_sites (id, code, org_id, '
        'customer_account_id, location_id, effective_from, is_active) '
        "VALUES (?, 'SITE-A', ?, ?, ?, '2026-01-01', 1)",
        [SITE_ID, ORG_ID, CUSTOMER_ID, LOCATION_ID])
    conn.execute(
        'INSERT OR IGNORE INTO inventory_transaction_types '
        '(code, name, category, direction, affects_on_hand, status, '
        "sort_order, created_at) VALUES ('CONSIGN_CONSUME', '寄售直接消耗', "
        "'issue', 'out', 1, 'active', 912, datetime('now'))")
    conn.commit()
    return conn


def _ctx(ds, object_id, action, params, old_data=None, row_id=None):
    return types.SimpleNamespace(
        meta_object=types.SimpleNamespace(id=object_id),
        action=action,
        params=params,
        old_data=old_data or {},
        extra={},
        data_source=ds,
        object_id=row_id,
        result=None,
    )


def _rule(error):
    assert isinstance(error.value, ValidationFailedError)
    return error.value.details[0]['rule']


def _site_payload(**over):
    payload = {
        'code': 'SITE-B',
        'org_id': ORG_ID,
        'customer_account_id': CUSTOMER_ID,
        'location_id': 10,
        'is_active': 1,
    }
    payload.update(over)
    return payload


def _guard(conn):
    return InventoryGuardService(MemDS(conn))


def _entry(type_code='ISSUE_TO_SHIP'):
    return {
        'transaction_type': type_code,
        'transaction_date': DAY,
        'org_id': ORG_ID,
        'location_id': LOCATION_ID,
        'item_id': ITEM_ID,
        'uom_id': UOM_ID,
        'qty': 1,
        'batch_id': BATCH_ID,
        'stock_status': 'unrestricted',
        'stock_segment_type': 'owned',
    }


# ----------------------------------------------------------------------
# R7 / R8 地点映射
# ----------------------------------------------------------------------
def test_site_location_type_must_be_site():
    conn = _env()
    conn.execute(
        "INSERT INTO locations (id, code, name, status, org_id, location_type) "
        "VALUES (10, 'LOC10', '库位10', 'active', ?, 'internal')", [ORG_ID])
    conn.commit()
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(
            _ctx(MemDS(conn), 'customer_consignment_site', 'crud_create',
                 _site_payload()))
    assert _rule(error) == CC_SITE_INVALID
    assert error.value.details[0]['field_name'] == 'location_id'


def test_site_location_occupied_by_other_customer_rejected():
    conn = _env()
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(
            _ctx(MemDS(conn), 'customer_consignment_site', 'crud_create',
                 _site_payload(location_id=LOCATION_ID,
                               customer_account_id=OTHER_CUSTOMER_ID)))
    assert _rule(error) == CC_SITE_INVALID
    assert error.value.details[0]['field_name'] == 'location_id'


def test_site_org_must_match_location_org():
    conn = _env()
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(
            _ctx(MemDS(conn), 'customer_consignment_site', 'crud_create',
                 _site_payload(org_id=OTHER_ORG_ID, location_id=LOCATION_ID)))
    assert _rule(error) == CC_SITE_INVALID


def test_valid_site_mapping_accepted():
    conn = _env()
    conn.execute(
        "INSERT INTO locations (id, code, name, status, org_id, location_type) "
        "VALUES (10, 'LOC10', '库位10', 'active', ?, 'site')", [ORG_ID])
    conn.commit()
    _INTERCEPTOR.before_action(
        _ctx(MemDS(conn), 'customer_consignment_site', 'crud_create',
             _site_payload()))
    assert _INTERCEPTOR.should_execute(
        _ctx(MemDS(conn), 'customer_consignment_site', 'crud_create', {}))


def test_site_update_moving_to_non_site_location_rejected():
    conn = _env()
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            MemDS(conn), 'customer_consignment_site', 'crud_update',
            {'location_id': OTHER_LOCATION_ID},
            old_data={'org_id': ORG_ID, 'customer_account_id': CUSTOMER_ID,
                      'location_id': LOCATION_ID},
            row_id=SITE_ID))
    assert _rule(error) == CC_SITE_INVALID


# ----------------------------------------------------------------------
# R2 消耗头客户 / 组织匹配
# ----------------------------------------------------------------------
def test_consumption_customer_must_match_site():
    conn = _env()
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            MemDS(conn), 'customer_consignment_consumption', 'crud_create',
            {'site_id': SITE_ID, 'customer_account_id': OTHER_CUSTOMER_ID,
             'org_id': ORG_ID}))
    assert _rule(error) == CC_CUSTOMER_MISMATCH
    assert error.value.details[0]['field_name'] == 'customer_account_id'


def test_consumption_org_must_match_site():
    conn = _env()
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            MemDS(conn), 'customer_consignment_consumption', 'crud_create',
            {'site_id': SITE_ID, 'customer_account_id': CUSTOMER_ID,
             'org_id': OTHER_ORG_ID}))
    assert _rule(error) == CC_SITE_INVALID
    assert error.value.details[0]['field_name'] == 'org_id'


def test_consumption_matching_site_accepted():
    conn = _env()
    assert _INTERCEPTOR.before_action(_ctx(
        MemDS(conn), 'customer_consignment_consumption', 'crud_create',
        {'site_id': SITE_ID, 'customer_account_id': CUSTOMER_ID,
         'org_id': ORG_ID})) is None


def test_guard_ignores_unrelated_objects():
    conn = _env()
    ctx = _ctx(MemDS(conn), 'sales_order', 'crud_create', {})
    assert _INTERCEPTOR.should_execute(ctx) is False


# ----------------------------------------------------------------------
# R1 客户现场仓动作守卫（库存过账侧）
# ----------------------------------------------------------------------
def test_site_rejects_ordinary_shipment_out():
    conn = _env()
    with pytest.raises(InventoryError) as error:
        _guard(conn).normalize_entry(_entry(), source_doc_type='shipment')
    assert error.value.code == CONSIGN_SITE_ACTION_DENIED


def test_site_allows_transfer_out():
    conn = _env()
    entry = _guard(conn).normalize_entry(
        _entry(), source_doc_type='transfer_shipment')
    assert entry['direction'] == 'out'


def test_site_allows_consignment_consume():
    conn = _env()
    entry = _guard(conn).normalize_entry(
        _entry('CONSIGN_CONSUME'), source_doc_type=None)
    assert entry['transaction_type_code'] == 'CONSIGN_CONSUME'


def test_site_allows_inbound_receipt():
    conn = _env()
    payload = _entry('RCV_PO')
    entry = _guard(conn).normalize_entry(payload, source_doc_type='receipt')
    assert entry['direction'] == 'in'


def test_non_site_location_unaffected():
    conn = _env()
    payload = _entry()
    payload['location_id'] = 30
    entry = _guard(conn).normalize_entry(payload, source_doc_type='shipment')
    assert entry['location_id'] == 30


def test_r1_skipped_when_site_table_absent():
    conn = seed(build_db())
    entry = _guard(conn).normalize_entry(_entry(), source_doc_type='shipment')
    assert entry['direction'] == 'out'


# ----------------------------------------------------------------------
# R5 / R6 服务层继承覆盖（批次 B 已实现，此处回归）
# ----------------------------------------------------------------------
def test_r5_invoiced_consumption_cannot_reverse():
    conn = consumption_env()
    service = consumption_service(conn)
    created = service.create_draft(_payload(qty=2, idem='ccc-guard-r5'))
    service.confirm(created['id'])
    conn.execute(
        'CREATE TABLE doc_flow_edges (id TEXT, source_bo TEXT, source_id TEXT, '
        'source_item TEXT, target_bo TEXT, target_id TEXT, target_item TEXT, '
        'quantity REAL, amount REAL, rule_id TEXT, status TEXT)')
    line = conn.execute(
        'SELECT id FROM customer_consignment_consumption_lines '
        'WHERE consumption_id = ?', [created['id']]).fetchone()
    conn.execute(
        "INSERT INTO doc_flow_edges (id, source_bo, source_id, target_bo, "
        "target_id, quantity, rule_id, status) VALUES ('e-r5', ?, ?, "
        "'customer_invoice_line', '901', 2, "
        "'consignment_consumption_line_to_customer_invoice_line', 'active')",
        ['customer_consignment_consumption_line', str(line[0])])
    conn.commit()
    with pytest.raises(CustomerConsignmentError) as error:
        service.reverse(created['id'], '已开票')
    assert error.value.rule == CC_INVOICED_LOCKED
    assert _owned_balance(conn) == pytest.approx(8)


def test_r6_reverse_draft_rejected():
    conn = consumption_env()
    service = consumption_service(conn)
    created = service.create_draft(_payload(qty=1, idem='ccc-guard-r6'))
    with pytest.raises(CustomerConsignmentError) as error:
        service.reverse(created['id'], '草稿')
    assert error.value.rule == CC_STATE_INVALID


# ----------------------------------------------------------------------
# R6 已确认单据行只读 / 禁删（拦截器层）
# ----------------------------------------------------------------------
def _consumption_row(conn, status='draft', cid=900):
    conn.execute(_CONSUMPTION_DDL)
    conn.execute(
        'INSERT INTO customer_consignment_consumptions (id, consumption_no, '
        'org_id, customer_account_id, site_id, consumption_date, status) '
        "VALUES (?, 'CCC-T', ?, ?, ?, '2026-11-20', ?)",
        [cid, ORG_ID, CUSTOMER_ID, SITE_ID, status])
    conn.commit()
    return cid


def test_confirmed_consumption_line_write_rejected():
    conn = _env()
    cid = _consumption_row(conn, status='confirmed')
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            MemDS(conn), 'customer_consignment_consumption_line', 'crud_create',
            {'consumption_id': cid, 'item_id': ITEM_ID, 'qty': 1}))
    assert _rule(error) == CC_STATE_INVALID
    assert error.value.details[0]['field_name'] == 'consumption_id'


def test_draft_consumption_line_write_accepted():
    conn = _env()
    cid = _consumption_row(conn, status='draft')
    assert _INTERCEPTOR.before_action(_ctx(
        MemDS(conn), 'customer_consignment_consumption_line', 'crud_create',
        {'consumption_id': cid, 'item_id': ITEM_ID, 'qty': 1})) is None


def test_confirmed_consumption_delete_rejected():
    conn = _env()
    cid = _consumption_row(conn, status='confirmed')
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            MemDS(conn), 'customer_consignment_consumption', 'crud_delete',
            {}, row_id=cid))
    assert _rule(error) == CC_STATE_INVALID


def test_reversed_line_delete_rejected():
    conn = _env()
    cid = _consumption_row(conn, status='reversed')
    with pytest.raises(ValidationFailedError) as error:
        _INTERCEPTOR.before_action(_ctx(
            MemDS(conn), 'customer_consignment_consumption_line', 'crud_delete',
            {}, old_data={'consumption_id': cid}, row_id=1))
    assert _rule(error) == CC_STATE_INVALID


def test_draft_consumption_delete_accepted():
    conn = _env()
    cid = _consumption_row(conn, status='draft')
    assert _INTERCEPTOR.before_action(_ctx(
        MemDS(conn), 'customer_consignment_consumption', 'crud_delete', {},
        row_id=cid)) is None


def test_site_delete_not_guarded():
    ctx = _ctx(MemDS(_env()), 'customer_consignment_site', 'crud_delete', {})
    assert _INTERCEPTOR.should_execute(ctx) is False


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
