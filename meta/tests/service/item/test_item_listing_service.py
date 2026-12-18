# -*- coding: utf-8 -*-
"""商品门店可售服务（T10）

依据: docs/specs/spec-item-master-data-2026-12-13.md §4.4 / §5.2 I-14…I-18
"""

import pytest
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

from meta.services.item_listing_service import (  # noqa: E402
    ItemListingError,
    ItemListingService,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402


class _AuditSpy:
    def __init__(self):
        self.entries = []

    def log(self, object_type, object_id, action, **kwargs):
        self.entries.append({
            'object_type': object_type, 'object_id': object_id,
            'action': action, **kwargs})
        return True


@pytest.fixture
def env():
    conn = _p2_mem_conn()
    create_tables(conn, ['item_groups', 'items', 'locations', 'item_listings'])
    ds = MemDataSource(conn)
    ds.insert('item_groups', {'id': 1, 'code': 'G1', 'name': '生鲜'})
    ds.insert('item_groups', {'id': 2, 'code': 'G2', 'name': '饮料'})
    for loc_id, code, role in ((10, 'S01', 'store'), (11, 'W01', 'storage'),
                                (12, 'S02', 'store')):
        ds.insert('locations', {
            'id': loc_id, 'code': code, 'name': code,
            'location_type': 'site', 'warehouse_role': role})
    # 1 正常 active；2 父商品 model；3 停用 inactive；4 另一类目 active
    for item_id, code, group_id, status, role in (
            (1, 'I1', 1, 'active', 'none'),
            (2, 'I2', 1, 'active', 'model'),
            (3, 'I3', 1, 'inactive', 'none'),
            (4, 'I4', 2, 'active', 'none')):
        ds.insert('items', {
            'id': item_id, 'code': code, 'name': code, 'item_type': 'goods',
            'item_group_id': group_id, 'base_uom': 1, 'status': status,
            'structure_role': role})
    audit = _AuditSpy()
    return {'ds': ds, 'audit': audit,
            'svc': ItemListingService(ds, audit)}


def test_create_defaults_listed_and_audits(env):
    row = env['svc'].create({'item_id': 1, 'location_id': 10})
    assert row['id']
    assert row['status'] == 'listed'
    assert row['source'] == 'manual'
    assert env['audit'].entries[-1]['action'] == 'CREATE'
    assert env['audit'].entries[-1]['object_type'] == 'item_listing'


def test_create_rejects_model_parent(env):
    with pytest.raises(ItemListingError) as err:
        env['svc'].create({'item_id': 2, 'location_id': 10})
    assert err.value.code == 'LISTING_MODEL_FORBIDDEN'


def test_create_rejects_non_store_location(env):
    with pytest.raises(ItemListingError) as err:
        env['svc'].create({'item_id': 1, 'location_id': 11})
    assert err.value.code == 'LOCATION_NOT_STORE'


def test_create_rejects_duplicate_scope(env):
    env['svc'].create({'item_id': 1, 'location_id': 10})
    with pytest.raises(ItemListingError) as err:
        env['svc'].create({'item_id': 1, 'location_id': 10})
    assert err.value.code == 'LISTING_DUPLICATED'


def test_create_rejects_reversed_window(env):
    with pytest.raises(ItemListingError) as err:
        env['svc'].create({'item_id': 1, 'location_id': 10,
                           'valid_from': '2026-02-01', 'valid_to': '2026-01-01'})
    assert err.value.code == 'LISTING_WINDOW_INVALID'


def test_block_requires_reason(env):
    row = env['svc'].create({'item_id': 1, 'location_id': 10})
    with pytest.raises(ItemListingError) as err:
        env['svc'].update(row['id'], {'status': 'blocked'})
    assert err.value.code == 'BLOCK_REASON_REQUIRED'
    blocked = env['svc'].block(row['id'], '临期召回')
    assert blocked['status'] == 'blocked'
    assert blocked['block_reason'] == '临期召回'


def test_update_rejects_scope_change(env):
    row = env['svc'].create({'item_id': 1, 'location_id': 10})
    with pytest.raises(ItemListingError) as err:
        env['svc'].update(row['id'], {'location_id': 12})
    assert err.value.code == 'LISTING_SCOPE_IMMUTABLE'


def test_deactivate_keeps_row(env):
    row = env['svc'].create({'item_id': 1, 'location_id': 10})
    assert env['svc'].deactivate(row['id'])['status'] == 'delisted'
    assert env['ds'].find_by_id('item_listings', row['id']) is not None


def test_is_sellable_no_listing(env):
    result = env['svc'].is_sellable(1, 10)
    assert result == {'sellable': False, 'reason': 'NO_LISTING',
                      'listing_id': None, 'status': None, 'block_reason': None}


def test_is_sellable_listed_within_window(env):
    env['svc'].create({'item_id': 1, 'location_id': 10,
                       'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
    assert env['svc'].is_sellable(1, 10, '2026-06-01')['sellable'] is True
    out = env['svc'].is_sellable(1, 10, '2027-01-01')
    assert out['sellable'] is False and out['reason'] == 'OUT_OF_WINDOW'


def test_is_sellable_blocked_wins_window(env):
    row = env['svc'].create({'item_id': 1, 'location_id': 10,
                             'valid_from': '2026-01-01', 'valid_to': '2026-12-31'})
    env['svc'].block(row['id'], '抽检不合格')
    result = env['svc'].is_sellable(1, 10, '2026-06-01')
    assert result['sellable'] is False
    assert result['reason'] == 'BLOCKED'
    assert result['block_reason'] == '抽检不合格'


def test_is_sellable_delisted(env):
    row = env['svc'].create({'item_id': 1, 'location_id': 10})
    env['svc'].deactivate(row['id'])
    assert env['svc'].is_sellable(1, 10)['reason'] == 'DELISTED'


def test_is_sellable_item_inactive_intersection(env):
    env['svc'].create({'item_id': 3, 'location_id': 10})
    result = env['svc'].is_sellable(3, 10)
    assert result['sellable'] is False and result['reason'] == 'ITEM_INACTIVE'


def test_is_sellable_not_store_and_unknown_item(env):
    assert env['svc'].is_sellable(1, 11)['reason'] == 'NOT_STORE'
    assert env['svc'].is_sellable(999, 10)['reason'] == 'ITEM_NOT_FOUND'
    assert env['svc'].is_sellable(1, 999)['reason'] == 'LOCATION_NOT_FOUND'


def test_batch_generate_expands_group_by_store(env):
    result = env['svc'].batch_generate([1], [10, 12],
                                       valid_from='2026-01-01',
                                       valid_to='2026-12-31')
    # 类目 1 中 active 且非 model 的只有商品 1；两门店 = 2 行
    assert result == {'created': 2, 'skipped': 0}
    rows = env['ds'].query(
        'SELECT item_id, location_id, status, source FROM item_listings')
    assert len(rows) == 2
    assert all(row['status'] == 'listed' and row['source'] == 'rule'
               for row in rows)


def test_batch_generate_skips_existing_and_requires_scope(env):
    env['svc'].create({'item_id': 1, 'location_id': 10})
    result = env['svc'].batch_generate([1], [10, 12])
    assert result == {'created': 1, 'skipped': 1}
    with pytest.raises(ItemListingError) as err:
        env['svc'].batch_generate([], [10])
    assert err.value.code == 'LISTING_BATCH_SCOPE_REQUIRED'


def test_list_for_item(env):
    env['svc'].create({'item_id': 1, 'location_id': 10})
    env['svc'].create({'item_id': 1, 'location_id': 12})
    rows = env['svc'].list_for_item(1)
    assert [row['location_id'] for row in rows] == [10, 12]


# ─────────────────────────────────────────────────────────────────────────────
# I-06：有可售记录的商品必须至少 1 条 active 条码
#   商品 1 有 active 条码；商品 4 只有停用条码（缺表 / 查询失败时 fail-open）
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def barcode_env():
    conn = _p2_mem_conn()
    create_tables(conn, ['item_groups', 'items', 'locations', 'item_listings',
                         'item_barcodes'])
    ds = MemDataSource(conn)
    ds.insert('item_groups', {'id': 1, 'code': 'G1', 'name': '生鲜'})
    for item_id, code, group_id in ((1, 'I1', 1), (4, 'I4', 1)):
        ds.insert('items', {
            'id': item_id, 'code': code, 'name': code, 'item_type': 'goods',
            'item_group_id': group_id, 'base_uom': 1, 'status': 'active',
            'structure_role': 'none'})
    ds.insert('locations', {
        'id': 10, 'code': 'S01', 'name': 'S01',
        'location_type': 'site', 'warehouse_role': 'store'})
    ds.insert('item_barcodes', {
        'id': 1, 'item_id': 1, 'barcode': '690000000001', 'barcode_type': 'gtin',
        'is_primary': True, 'status': 'active', 'tenant_id': 1})
    ds.insert('item_barcodes', {
        'id': 2, 'item_id': 4, 'barcode': '690000000004', 'barcode_type': 'gtin',
        'is_primary': True, 'status': 'inactive', 'tenant_id': 1})
    return {'ds': ds, 'svc': ItemListingService(ds, _AuditSpy())}


def test_create_listed_requires_active_barcode(barcode_env):
    assert barcode_env['svc'].create(
        {'item_id': 1, 'location_id': 10})['status'] == 'listed'
    with pytest.raises(ItemListingError) as err:
        barcode_env['svc'].create({'item_id': 4, 'location_id': 10})
    assert err.value.code == 'LISTING_BARCODE_REQUIRED'
    assert err.value.field_name == 'item_id'


def test_create_delisted_without_active_barcode_allowed(barcode_env):
    row = barcode_env['svc'].create(
        {'item_id': 4, 'location_id': 10, 'status': 'delisted'})
    assert row['status'] == 'delisted'


def test_update_to_listed_requires_active_barcode(barcode_env):
    row = barcode_env['svc'].create(
        {'item_id': 4, 'location_id': 10, 'status': 'delisted'})
    with pytest.raises(ItemListingError) as err:
        barcode_env['svc'].update(row['id'], {'status': 'listed'})
    assert err.value.code == 'LISTING_BARCODE_REQUIRED'


def test_batch_generate_skips_items_without_active_barcode(barcode_env):
    result = barcode_env['svc'].batch_generate([1], [10])
    assert result == {'created': 1, 'skipped': 1}
    rows = barcode_env['ds'].query(
        'SELECT item_id FROM item_listings ORDER BY item_id')
    assert [row['item_id'] for row in rows] == [1]

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
