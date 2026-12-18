# -*- coding: utf-8 -*-
"""T12：导入单元格填条码时，与 POS / WMS 共用同一解析入口

验证 `_resolve_bo_lookup` 在引用 items 时优先走
`ItemBarcodeService.resolve_by_barcode`，而不是各入口各写一套匹配。
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.core.hook_registry import register_hook  # noqa: E402
from meta.services.import_export.import_sheet_mixin import ImportSheetMixin  # noqa: E402
from meta.services.item_barcode_service import ItemBarcodeService  # noqa: E402
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

#: L0 导入框架经 hook 延迟解析商品条码服务（生产由 meta.api.wiring 登记）。
register_hook('item.barcode_service', ItemBarcodeService, replace=True)


@pytest.fixture
def ds():
    conn = _tds.new_compat_conn()
    create_tables(conn, ['item_groups', 'items', 'item_barcodes', 'uoms', 'locations'])
    ds = MemDataSource(conn)
    ds.insert('item_groups', {'id': 1, 'code': 'G1', 'name': '默认类目'})
    ds.insert('items', {'id': 1, 'code': 'SKU-1', 'name': '测试商品',
                        'item_type': 'goods', 'item_group_id': 1,
                        'base_uom': 1, 'status': 'active'})
    ds.insert('item_barcodes', {'id': 1, 'item_id': 1,
                                'barcode': '690123456789', 'barcode_type': 'gtin',
                                'is_primary': 1, 'status': 'active',
                                'tenant_id': 1})
    return ds


def test_import_resolves_item_by_barcode(ds):
    hit = ImportSheetMixin()._resolve_bo_lookup('690123456789', 'items', {}, ds)
    assert hit == {'id': 1, 'code': 'SKU-1', 'name': '测试商品'}


def test_import_unknown_barcode_returns_none(ds):
    assert ImportSheetMixin()._resolve_bo_lookup(
        '690000000000', 'items', {}, ds) is None


def test_import_still_prefers_code_lookup_index(ds):
    index = {('items', 'SKU-1'): {'id': 9, 'code': 'SKU-1', 'name': '索引优先'}}
    hit = ImportSheetMixin()._resolve_bo_lookup('SKU-1', 'items', index, ds)
    assert hit['id'] == 9