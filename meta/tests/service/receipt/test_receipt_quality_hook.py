# -*- coding: utf-8 -*-
"""收货过账质量建检接线（T10 / W4 出口）。

覆盖 spec §17.13.5-a：
  · inspection_required 物料收货过账 → 同事务生成 pending 检验单
  · no_plan_policy=block 且无计划 → 建检失败并整单回滚（收据仍为 draft）
  · 服务物料 / 未开启开关的物料不建单
"""

import pytest

pytestmark = pytest.mark.unit

from meta.services.receipt_service import ReceiptError, ReceiptService
from meta.tests.inventory_test_doubles import install_inventory
from meta.tests.receipt_test_doubles import (
    MemDS,
    add_item,
    add_org_function,
    assign_location_org,
    seeded_db,
    set_order_item,
    set_org_default_location,
)
from meta.tests.shared.quality_fixtures import (
    enable_item_inspection,
    ensure_item_quality_columns,
)
from meta.tests.shared.schema_subset import create_tables


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

QUALITY_TABLES = (
    'inspection_characteristics', 'inspection_plans', 'inspection_plan_lines',
    'inspections', 'inspection_lines',
)


def _db(item_id=900, *, with_plan=True, switch_on=True):
    conn = seeded_db()
    install_inventory(conn)
    add_org_function(conn, 1, 'inventory')
    assign_location_org(conn, 7, 1)
    set_org_default_location(conn, 1, 7)
    add_item(conn, item_id=item_id)
    create_tables(conn, QUALITY_TABLES)
    ensure_item_quality_columns(conn)
    set_order_item(conn, item_id)
    if switch_on:
        enable_item_inspection(conn, item_id, org_id=1, with_plan=with_plan)
    _svc = ReceiptService(MemDS(conn))
    receipt = _svc.create_receipt(
        {'document_type_id': 1, 'receipt_date': '2026-11-01',
         'source_doc_id': 1, 'inventory_org_id': 1},
        [{'schedule_id': 1, 'qty_received': 100.0}])
    return conn, _svc, receipt


def _count(conn, table):
    return conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]


def test_post_creates_receiving_inspection():
    conn, svc, receipt = _db()
    with MemDS(conn).transaction():
        svc.post(receipt['id'])
    assert _count(conn, 'inspections') == 1
    row = MemDS(conn).query('SELECT * FROM inspections')[0]
    assert row['inspection_type'] == 'receiving'
    assert row['source_doc_type'] == 'receipt'
    assert row['source_doc_id'] == receipt['id']
    assert row['status'] == 'pending'
    assert _count(conn, 'inspection_lines') == 1


def test_post_blocks_and_rolls_back_without_plan():
    conn, svc, receipt = _db(with_plan=False)
    with pytest.raises(ReceiptError) as exc:
        with MemDS(conn).transaction():
            svc.post(receipt['id'])
    assert exc.value.rule == 'NO_INSPECTION_PLAN'
    assert _count(conn, 'inspections') == 0
    status = conn.execute('SELECT status FROM receipts WHERE id=?',
                          (receipt['id'],)).fetchone()[0]
    assert status == 'draft'


def test_post_skips_item_without_switch():
    conn, svc, receipt = _db(switch_on=False)
    with MemDS(conn).transaction():
        svc.post(receipt['id'])
    assert _count(conn, 'inspections') == 0
