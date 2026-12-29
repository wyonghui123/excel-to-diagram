# -*- coding: utf-8 -*-
"""商品条码服务（T4）：派生列同步 / 门店码优先 / 冲突拒扫 / 入参剥离

依据: docs/specs/spec-item-master-data-2026-12-13.md §4.2 / §5.1 / §6.1 / §12.2 T4
覆盖:
  - 新增条码后 items.barcode 与真源一致（主码优先）
  - 门店码优先于全局码；店内码与全局码指向不同商品 ⇒ 拒扫
  - PLU 4–5 位数字解析走 plu 分支，数量留给 POS 输入
  - 重复码 / 第二主码 / 非换算单位 / 非门店地点 / PLU 用于服务物料 ⇒ 抛错
  - 调用方传入 items_barcode（派生列）被剥离
"""

import pytest

pytestmark = pytest.mark.unit

from meta.services.item_barcode_service import (  # noqa: E402
    ItemBarcodeError,
    ItemBarcodeService,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import (  # noqa: E402
    create_tables,
    snapshot_path,
)
from meta.tests.test_db_support import new_compat_conn  # noqa: E402


def _create_item_barcode_indexes(conn):
    """按行创建 item_barcodes 索引（含 WHERE，保留部分唯一语义）。

    schema_subset.create_tables 的索引解析在列括号处截断，会丢掉 WHERE，
    导致部分唯一退化为全表唯一；本测试改为按当前后端快照行原样执行。
    """
    for line in snapshot_path().read_text(encoding='utf-8').splitlines():
        if line.startswith('CREATE ') and 'INDEX' in line \
                and ' ON item_barcodes' in line:
            conn.execute(line.rstrip(';'))


class _AuditSpy:
    def __init__(self):
        self.entries = []

    def log(self, object_type, object_id, action, **kwargs):
        self.entries.append({
            'object_type': object_type, 'object_id': object_id,
            'action': action, **kwargs})
        return True


def _gtin(body: str) -> str:
    """按 GS1 mod-10 给 body 补校验位。"""
    total = 0
    for index, char in enumerate(reversed(body)):
        total += int(char) * (3 if index % 2 == 0 else 1)
    return body + str((10 - total % 10) % 10)


@pytest.fixture
def env():
    conn = new_compat_conn('item_barcode.db')
    create_tables(conn, [
        'item_groups', 'items', 'item_uom_conversions',
        'item_barcodes', 'locations'])
    _create_item_barcode_indexes(conn)
    ds = MemDataSource(conn)
    ds.insert('item_groups', {'id': 1, 'code': 'G1', 'name': '生鲜'})
    ds.insert('locations', {'id': 10, 'code': 'S01', 'name': '一号店',
                            'location_type': 'site', 'warehouse_role': 'store'})
    ds.insert('locations', {'id': 11, 'code': 'W01', 'name': '总仓',
                            'location_type': 'warehouse', 'warehouse_role': 'storage'})
    for item_id, code, name, weighted in (
            (1, 'I1', '苹果', 1), (2, 'I2', '牛奶', 0), (3, 'I3', '服务', 0)):
        ds.insert('items', {
            'id': item_id, 'code': code, 'name': name, 'item_type':
            'service' if item_id == 3 else 'goods',
            'item_group_id': 1, 'base_uom': 1, 'is_weighted': weighted})
    ds.insert('item_uom_conversions', {
        'item_id': 1, 'uom_id': 2, 'factor': 0.5, 'level_no': 1,
        'is_sales_uom': 1})
    audit = _AuditSpy()
    return {'ds': ds, 'audit': audit, 'svc': ItemBarcodeService(ds, audit)}


def _items_barcode(env, item_id):
    return env['ds'].find_by_id('items', item_id)['barcode']


def test_create_syncs_derived_column_and_audits(env):
    code = _gtin('690123456789')
    row = env['svc'].create({
        'item_id': 1, 'barcode': code, 'barcode_type': 'gtin',
        'is_primary': True})
    assert row['id']
    assert _items_barcode(env, 1) == code
    assert env['audit'].entries[-1]['action'] == 'CREATE'
    assert env['audit'].entries[-1]['object_type'] == 'item_barcode'


def test_primary_barcode_wins_over_earlier_global_code(env):
    first = _gtin('690123456780')
    primary = _gtin('690123456789')
    env['svc'].create({'item_id': 2, 'barcode': first})
    assert _items_barcode(env, 2) == first
    env['svc'].create({'item_id': 2, 'barcode': primary, 'is_primary': True})
    assert _items_barcode(env, 2) == primary


def test_store_barcode_resolves_only_in_its_store(env):
    store_code = _gtin('690123456780')
    env['svc'].create({'item_id': 1, 'barcode': store_code, 'location_id': 10})

    hit = env['svc'].resolve_by_barcode(store_code, location_id=10)
    assert (hit['item_id'], hit['source']) == (1, 'store')
    # 店内码不进全局解析，也不进派生列
    assert env['svc'].resolve_by_barcode(store_code) is None
    assert _items_barcode(env, 1) is None


def test_conflicting_store_and_global_codes_are_rejected(env):
    code = _gtin('690123456789')
    env['svc'].create({'item_id': 2, 'barcode': code})
    env['svc'].create({'item_id': 1, 'barcode': code, 'location_id': 10})

    # 同码在店内指向商品 1、全局指向商品 2 ⇒ 拒扫（§5.1.1）
    with pytest.raises(ItemBarcodeError) as exc:
        env['svc'].resolve_by_barcode(code, location_id=10)
    assert exc.value.code == 'BARCODE_CONFLICT'


def test_plu_resolves_with_quantity_left_to_pos(env):
    env['svc'].create({'item_id': 1, 'barcode': '12345',
                       'barcode_type': 'plu', 'is_primary': True})
    hit = env['svc'].resolve_by_barcode('12345')
    assert hit['source'] == 'plu'
    assert hit['quantity'] is None and hit['amount'] is None
    assert hit['uom_id'] == 1  # 无 sales_uom/uom_id ⇒ 基本单位
    assert hit['is_weighted'] is True


def test_unknown_barcode_returns_none(env):
    assert env['svc'].resolve_by_barcode('4900000000000') is None


def test_duplicate_global_barcode_rejected(env):
    code = _gtin('690123456789')
    env['svc'].create({'item_id': 1, 'barcode': code})
    with pytest.raises(ItemBarcodeError) as exc:
        env['svc'].create({'item_id': 2, 'barcode': code})
    assert exc.value.code == 'BARCODE_DUPLICATED'


def test_second_primary_barcode_rejected(env):
    env['svc'].create({'item_id': 1, 'barcode': _gtin('690123456789'),
                       'is_primary': True})
    with pytest.raises(ItemBarcodeError) as exc:
        env['svc'].create({
            'item_id': 1, 'barcode': _gtin('690123456780'),
            'is_primary': True})
    assert exc.value.code == 'BARCODE_PRIMARY_DUPLICATED'


def test_uom_must_exist_in_item_conversions(env):
    with pytest.raises(ItemBarcodeError) as exc:
        env['svc'].create({'item_id': 2, 'barcode': _gtin('690123456789'),
                           'uom_id': 2})
    assert exc.value.code == 'UOM_NOT_CONVERTIBLE'


def test_location_must_be_store(env):
    with pytest.raises(ItemBarcodeError) as exc:
        env['svc'].create({'item_id': 1, 'barcode': _gtin('690123456789'),
                           'location_id': 11})
    assert exc.value.code == 'LOCATION_NOT_STORE'


def test_plu_rejected_for_service_item(env):
    with pytest.raises(ItemBarcodeError) as exc:
        env['svc'].create({'item_id': 3, 'barcode': '12345',
                           'barcode_type': 'plu'})
    assert exc.value.code == 'PLU_ITEM_TYPE_INVALID'


def test_derived_column_payload_is_stripped(env):
    code = _gtin('690123456789')
    env['svc'].create({'item_id': 1, 'barcode': code,
                       'items_barcode': 'HACK-999'})
    assert _items_barcode(env, 1) == code


def test_deactivate_primary_clears_derived_column(env):
    code = _gtin('690123456789')
    row = env['svc'].create({'item_id': 1, 'barcode': code,
                             'is_primary': True})
    env['svc'].deactivate(row['id'])
    assert _items_barcode(env, 1) is None
    assert env['audit'].entries[-1]['new_data']['status'] == 'inactive'


def test_delete_recomputes_derived_column(env):
    primary = _gtin('690123456789')
    other = _gtin('690123456780')
    first = env['svc'].create({'item_id': 1, 'barcode': primary,
                               'is_primary': True})
    env['svc'].create({'item_id': 1, 'barcode': other})
    assert _items_barcode(env, 1) == primary
    env['svc'].delete(first['id'])
    assert _items_barcode(env, 1) == other
    assert env['audit'].entries[-1]['action'] == 'DELETE'


# ----------------------------------------------------------------------
# T9：派生一致性 / 解析新用例
# ----------------------------------------------------------------------
def test_update_barcode_value_resyncs_derived(env):
    old_code = _gtin('690123456789')
    new_code = _gtin('690123456780')
    row = env['svc'].create({'item_id': 1, 'barcode': old_code,
                             'is_primary': True})
    env['svc'].update(row['id'], {'barcode': new_code})
    assert _items_barcode(env, 1) == new_code
    assert env['svc'].resolve_by_barcode(new_code)['item_id'] == 1
    assert env['svc'].resolve_by_barcode(old_code) is None


def test_update_primary_flag_resyncs_derived(env):
    first = _gtin('690123456789')
    second = _gtin('690123456780')
    a = env['svc'].create({'item_id': 2, 'barcode': first,
                           'is_primary': True})
    b = env['svc'].create({'item_id': 2, 'barcode': second})
    assert _items_barcode(env, 2) == first
    env['svc'].update(a['id'], {'is_primary': False})
    env['svc'].update(b['id'], {'is_primary': True})
    assert _items_barcode(env, 2) == second


def test_update_status_inactive_resyncs_and_stops_resolving(env):
    primary = _gtin('690123456789')
    other = _gtin('690123456780')
    row = env['svc'].create({'item_id': 1, 'barcode': primary,
                             'is_primary': True})
    env['svc'].create({'item_id': 1, 'barcode': other})
    env['svc'].update(row['id'], {'status': 'inactive'})
    assert _items_barcode(env, 1) == other
    assert env['svc'].resolve_by_barcode(primary) is None


def test_store_plu_resolves_in_store_only(env):
    env['svc'].create({'item_id': 1, 'barcode': '12345',
                       'barcode_type': 'plu', 'location_id': 10})
    hit = env['svc'].resolve_by_barcode('12345', location_id=10)
    assert (hit['item_id'], hit['source']) == (1, 'plu')
    # 其他门店拿不到本店 PLU，且无全局 PLU 时按未建档处理
    assert env['svc'].resolve_by_barcode('12345', location_id=11) is None


def test_global_plu_resolves_in_any_store(env):
    env['svc'].create({'item_id': 1, 'barcode': '12345',
                       'barcode_type': 'plu'})
    for location_id in (10, 11, None):
        hit = env['svc'].resolve_by_barcode('12345', location_id=location_id)
        assert (hit['item_id'], hit['source']) == (1, 'plu')


def test_other_store_code_is_not_visible(env):
    code = _gtin('690123456780')
    env['svc'].create({'item_id': 1, 'barcode': code, 'location_id': 10})
    assert env['svc'].resolve_by_barcode(code, location_id=11) is None


def test_resolve_prefers_barcode_uom(env):
    env['ds'].update('items', 1, {'sales_uom': 2})
    code = _gtin('690123456789')
    env['svc'].create({'item_id': 1, 'barcode': code, 'uom_id': 2})
    assert env['svc'].resolve_by_barcode(code)['uom_id'] == 2


def test_resolve_falls_back_to_sales_uom(env):
    env['ds'].update('items', 1, {'sales_uom': 2})
    code = _gtin('690123456789')
    env['svc'].create({'item_id': 1, 'barcode': code})
    hit = env['svc'].resolve_by_barcode(code)
    assert hit['uom_id'] == 2


def test_derived_column_matches_global_resolution(env):
    code = _gtin('690123456789')
    env['svc'].create({'item_id': 1, 'barcode': code, 'is_primary': True})
    hit = env['svc'].resolve_by_barcode(code)
    assert hit['source'] == 'global'
    assert hit['item_id'] == 1
    assert _items_barcode(env, 1) == code

# --- P2 PG 兼容（批 64）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
