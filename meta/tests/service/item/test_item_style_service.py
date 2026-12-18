# -*- coding: utf-8 -*-
"""款式聚合只读查询（T15）

依据: docs/specs/spec-item-master-data-2026-12-13.md §4.9 / §5.2 I-40
覆盖:
  - 按 style_code 等值分组，不混入其他款式；
  - 只读：不新增商品父行、不建 style 表 / 外键；
  - 空 style_code 拒绝，未命中返回空列表；
  - 变体稳定排序。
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

from meta.services.item_style_service import (  # noqa: E402
    ItemStyleError,
    ItemStyleService,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402


@pytest.fixture
def env():
    conn = _p2_mem_conn()
    create_tables(conn, ['item_groups', 'items'])
    ds = MemDataSource(conn)
    ds.insert('item_groups', {'id': 1, 'code': 'G1', 'name': '服装'})
    for item_id, code, style in (
            (1, 'TS-B-RED-XL', 'TS-B'), (2, 'TS-B-WHITE-M', 'TS-B'),
            (3, 'TS-B-RED-M', 'TS-B'), (4, 'TS-C-BLUE-L', 'TS-C'),
            (5, 'TS-NOSTYLE', None)):
        ds.insert('items', {
            'id': item_id, 'code': code, 'name': code, 'item_type': 'goods',
            'item_group_id': 1, 'base_uom': 1, 'status': 'active',
            'style_code': style})
    return {'conn': conn, 'ds': ds, 'svc': ItemStyleService(ds)}


def _count_items(env):
    return env['conn'].execute('SELECT COUNT(*) FROM items').fetchone()[0]


def test_groups_only_same_style_code(env):
    result = env['svc'].list_variants('TS-B')
    codes = [row['code'] for row in result['variants']]
    assert result['style_code'] == 'TS-B'
    assert result['variant_count'] == 3
    assert codes == ['TS-B-RED-M', 'TS-B-RED-XL', 'TS-B-WHITE-M']
    assert {row['style_code'] for row in result['variants']} == {'TS-B'}


def test_blank_style_code_rejected(env):
    with pytest.raises(ItemStyleError) as err:
        env['svc'].list_variants('  ')
    assert err.value.code == 'STYLE_CODE_REQUIRED'


def test_unknown_style_returns_empty(env):
    result = env['svc'].list_variants('NO-SUCH-STYLE')
    assert result == {
        'style_code': 'NO-SUCH-STYLE', 'variants': [], 'variant_count': 0}


def test_query_is_read_only_and_creates_no_parent_row(env):
    before = _count_items(env)
    env['svc'].list_variants('TS-B')
    assert _count_items(env) == before
    # I-40：不新建 style 主数据表，也不建立到款式的任何外键
    tables = {row[0] for row in env['conn'].execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert not any('style' in name for name in tables)
    fk_columns = {row[3] for row in env['conn'].execute(
        'PRAGMA foreign_key_list(items)')}
    assert 'style_code' not in fk_columns


def test_null_style_items_are_not_grouped(env):
    result = env['svc'].list_variants('TS-B')
    assert 'TS-NOSTYLE' not in [row['code'] for row in result['variants']]

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
