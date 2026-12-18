# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 测试在临时库手写 items / enum_values 最小结构。
"""[T8] 商品主数据迁移 v549–v553。

依据: docs/specs/spec-item-master-data-2026-12-13.md §8
  · M-0 枚举种子 / item_barcodes 建表 + 旧唯一索引删除；
  · M-1 / M-2 回填主条码 + GTIN 校验位判型 + 重复码冲突不自动改码；
  · M-4 层级回填（factor 升序秩）+ is_sales_uom + 同层冲突不阻断。
"""

import pytest

from meta.migrations import v549__item_barcode_enum_seed as v549
from meta.migrations import v550__item_barcode_table as v550
from meta.migrations import v551__item_master_data_columns as v551
from meta.migrations import v552__item_barcode_backfill as v552
from meta.migrations import v553__item_uom_level_backfill as v553
from meta.migrations import v554__item_listing_table as v554
from meta.migrations import v555__item_listing_enum_seed as v555
from meta.migrations import v556__item_group_attribute_table as v556
from meta.migrations import v557__item_listing_backfill as v557
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

pytestmark = pytest.mark.unit

_BASE_DDL = (
    'CREATE TABLE enum_types (id TEXT PRIMARY KEY, name TEXT, category TEXT, '
    'mutability TEXT, dimension_schema TEXT, description TEXT, created_at TEXT)',
    'CREATE TABLE enum_values (enum_type_id TEXT, code TEXT, name TEXT, '
    'name_en TEXT, sort_order INTEGER, is_active INTEGER, is_system INTEGER, '
    'created_at TEXT)',
    'CREATE TABLE uoms (id INTEGER PRIMARY KEY, name TEXT)',
    'CREATE TABLE locations (id INTEGER PRIMARY KEY, name TEXT)',
    'CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id INTEGER '
    'NOT NULL DEFAULT 1, barcode VARCHAR(30), sales_uom INTEGER, status TEXT, '
    'created_at TEXT)',
    'CREATE TABLE item_uom_conversions (id INTEGER PRIMARY KEY AUTOINCREMENT, '
    'item_id INTEGER NOT NULL, uom_id INTEGER NOT NULL, factor REAL NOT NULL, '
    'description TEXT, tenant_id INTEGER NOT NULL DEFAULT 1, uid TEXT(40))',
)


def _conn():
    conn = _p2_mem_conn()
    for ddl in _BASE_DDL:
        conn.execute(ddl)
    conn.execute('CREATE UNIQUE INDEX uidx_items_barcode ON items(barcode)')
    conn.commit()
    return conn


def _seed_items(conn, rows):
    conn.executemany(
        'INSERT INTO items (id, tenant_id, barcode, sales_uom) VALUES (?, ?, ?, ?)',
        rows)
    conn.commit()


def test_enum_seed():
    conn = _conn()
    assert v549.migrate_conn(conn) is True
    conn.commit()
    types = {row[0] for row in conn.execute('SELECT id FROM enum_types').fetchall()}
    assert types == {'item_barcode_type', 'item_barcode_status'}
    values = {row[0] for row in conn.execute(
        "SELECT code FROM enum_values WHERE enum_type_id='item_barcode_type'").fetchall()}
    assert values == {'gtin', 'internal', 'plu', 'supplier'}
    # 幂等：重复执行不重复插入
    assert v549.migrate_conn(conn) is True
    assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 6
    conn.close()


def test_table_and_legacy_index_dropped():
    conn = _conn()
    assert v550.migrate_conn(conn) is True
    conn.commit()
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("item_barcodes")').fetchall()}
    assert {'uq_item_barcode_global', 'uq_item_barcode_store',
            'uq_item_barcode_primary'} <= indexes
    assert 'uidx_items_barcode' not in {
        row[1] for row in conn.execute('PRAGMA index_list("items")').fetchall()}
    conn.close()


def test_columns_added():
    conn = _conn()
    assert v551.migrate_conn(conn) is True
    conn.commit()
    items_cols = {row[1] for row in conn.execute('PRAGMA table_info("items")')}
    conv_cols = {row[1] for row in conn.execute(
        'PRAGMA table_info("item_uom_conversions")')}
    assert {'is_weighted', 'near_expiry_days',
            'min_remaining_shelf_life_days', 'style_code'} <= items_cols
    assert {'level_no', 'is_sales_uom'} <= conv_cols
    conn.close()


def test_gtin_checksum():
    assert v552.gtin_valid('6901234567892') is True   # EAN-13 校验位合法
    assert v552.gtin_valid('12345678') is False       # 校验位错误
    assert v552.gtin_valid('ABC-001') is False        # 非纯数字
    assert v552.gtin_valid('') is False


def test_backfill_type_and_duplicate_conflict(capsys):
    conn = _conn()
    v550.migrate_conn(conn)
    v551.migrate_conn(conn)
    _seed_items(conn, [
        (1, 1, '6901234567892', 11),
        (2, 1, 'SKU-001', None),
        (3, 1, '6901234567892', None),  # 跨商品重复码：不自动改码
        (4, 1, None, None),
        (5, 1, '  ', None),
    ])
    assert v552.migrate_conn(conn) is True
    rows = conn.execute(
        'SELECT item_id, barcode, barcode_type, is_primary, description, tenant_id '
        'FROM item_barcodes ORDER BY item_id').fetchall()
    assert len(rows) == 2
    assert rows[0][:6] == (1, '6901234567892', 'gtin', 1, 'migrated', 1)
    assert rows[1][:6] == (2, 'SKU-001', 'internal', 1, 'migrated', 1)
    assert '[CONFLICT]' in capsys.readouterr().out


def test_level_backfill_and_sales_flag():
    conn = _conn()
    v550.migrate_conn(conn)
    v551.migrate_conn(conn)
    _seed_items(conn, [(1, 1, None, 12)])
    conn.executemany(
        'INSERT INTO item_uom_conversions (item_id, uom_id, factor, tenant_id) '
        'VALUES (?, ?, ?, 1)', [(1, 13, 100.0), (1, 11, 1.0), (1, 12, 10.0)])
    conn.commit()

    assert v553.migrate_conn(conn) is True
    conn.commit()
    rows = conn.execute(
        'SELECT uom_id, level_no, is_sales_uom FROM item_uom_conversions '
        'ORDER BY level_no').fetchall()
    assert rows == [(11, 1, 0), (12, 2, 1), (13, 3, 0)]
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("item_uom_conversions")').fetchall()}
    assert 'idx_item_uom_conv_level_unique' in indexes
    conn.close()


def test_level_backfill_same_factor_conflict_does_not_break(capsys):
    conn = _conn()
    v550.migrate_conn(conn)
    v551.migrate_conn(conn)
    _seed_items(conn, [(1, 1, None, 12)])
    conn.executemany(
        'INSERT INTO item_uom_conversions (item_id, uom_id, factor, tenant_id) '
        'VALUES (?, ?, ?, 1)', [(1, 11, 1.0), (1, 12, 10.0), (1, 13, 10.0)])
    conn.commit()

    assert v553.migrate_conn(conn) is True
    conn.commit()
    levels = [row[0] for row in conn.execute(
        'SELECT level_no FROM item_uom_conversions ORDER BY id').fetchall()]
    assert levels == [1, 2, 2]
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("item_uom_conversions")').fetchall()}
    assert 'idx_item_uom_conv_level_unique' not in indexes
    assert '[WARN]' in capsys.readouterr().out
    conn.close()


# ---------------------------------------------------------------- [T10] v554 / v555


def test_item_listing_table_and_indexes():
    conn = _conn()
    assert v554.migrate_conn(conn) is True
    conn.commit()
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info("item_listings")').fetchall()}
    assert {'item_id', 'location_id', 'status', 'valid_from', 'valid_to',
            'source', 'block_reason', 'tenant_id', 'uid'} <= columns
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("item_listings")').fetchall()}
    assert {'uq_item_listing_scope', 'idx_item_listing_location_status'} <= indexes
    # 幂等：重复执行不报错
    assert v554.migrate_conn(conn) is True
    conn.close()


def test_item_listing_enum_seed():
    conn = _conn()
    assert v555.migrate_conn(conn) is True
    conn.commit()
    types = {row[0] for row in conn.execute('SELECT id FROM enum_types').fetchall()}
    assert types == {'item_listing_status', 'item_listing_source'}
    values = {row[0] for row in conn.execute(
        "SELECT code FROM enum_values WHERE enum_type_id='item_listing_status'").fetchall()}
    assert values == {'listed', 'delisted', 'blocked'}
    assert v555.migrate_conn(conn) is True
    assert conn.execute('SELECT COUNT(*) FROM enum_values').fetchone()[0] == 5
    conn.close()


# ---------------------------------------------------------------- [T14] v556


def test_item_group_attribute_table_and_indexes():
    conn = _conn()
    conn.execute('CREATE TABLE item_groups (id INTEGER PRIMARY KEY, '
                 'tenant_id INTEGER NOT NULL DEFAULT 1)')
    assert v556.migrate_conn(conn) is True
    conn.commit()
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info("item_group_attributes")').fetchall()}
    assert {'item_group_id', 'attribute_code', 'is_required',
            'default_value_text', 'display_order', 'tenant_id'} <= columns
    indexes = {row[1] for row in conn.execute(
        'PRAGMA index_list("item_group_attributes")').fetchall()}
    assert {'uq_item_group_attribute', 'idx_item_group_attribute_code'} <= indexes
    # 幂等：重复执行不报错
    assert v556.migrate_conn(conn) is True
    conn.close()


# ---------------------------------------------------------------- [T11] v557


_LISTING_DDL = (
    'CREATE TABLE items (id INTEGER PRIMARY KEY, status TEXT, structure_role TEXT, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE locations (id INTEGER PRIMARY KEY, warehouse_role TEXT, '
    'status TEXT, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE inventory_balances (id INTEGER PRIMARY KEY, item_id INTEGER, '
    'location_id INTEGER, qty_on_hand REAL, tenant_id INTEGER NOT NULL DEFAULT 1)',
    'CREATE TABLE inventory_transactions (id INTEGER PRIMARY KEY, item_id INTEGER, '
    'location_id INTEGER, direction TEXT, transaction_date TEXT, '
    'sales_order_line_id INTEGER NOT NULL DEFAULT 0, '
    'tenant_id INTEGER NOT NULL DEFAULT 1)',
)


def _listing_conn():
    conn = _p2_mem_conn()
    for ddl in _LISTING_DDL:
        conn.execute(ddl)
    assert v554.migrate_conn(conn) is True
    conn.executemany(
        'INSERT INTO items (id, status, structure_role) VALUES (?, ?, ?)',
        [(1, 'active', 'stocked'), (2, 'active', 'model'),
         (3, 'inactive', 'stocked'), (4, 'active', 'stocked')])
    conn.executemany(
        'INSERT INTO locations (id, warehouse_role, status) VALUES (?, ?, ?)',
        [(10, 'store', 'active'), (11, 'warehouse', 'active'),
         (12, 'store', 'inactive')])
    conn.executemany(
        'INSERT INTO inventory_balances (item_id, location_id, qty_on_hand) '
        'VALUES (?, ?, ?)',
        [(1, 10, 5), (1, 11, 9), (2, 10, 3), (3, 10, 3),
         (1, 12, 3), (1, 10, 0)])
    conn.executemany(
        'INSERT INTO inventory_transactions (item_id, location_id, direction, '
        'transaction_date, sales_order_line_id) VALUES (?, ?, ?, ?, ?)',
        [(1, 10, 'out', '2026-12-01 10:00:00', 900),   # 近 90 天销售（与库存行去重）
         (4, 10, 'out', '2026-11-20 09:00:00', 901),   # 仅销售来源
         (1, 10, 'out', '2026-01-01 10:00:00', 902),   # 超出 90 天
         (1, 11, 'out', '2026-12-01 10:00:00', 903),   # 非门店
         (1, 10, 'out', '2026-12-01 10:00:00', 0)])    # 非销售驱动
    conn.commit()
    return conn


def test_item_listing_backfill_n90():
    conn = _listing_conn()
    result = v557.backfill_conn(conn, as_of='2026-12-13')
    conn.commit()
    assert result == {'stock': 1, 'sales': 1, 'total': 2}
    rows = conn.execute(
        'SELECT item_id, location_id, status, source FROM item_listings '
        'ORDER BY item_id').fetchall()
    assert rows == [(1, 10, 'listed', 'rule'), (4, 10, 'listed', 'rule')]
    # 幂等：再跑不新增
    assert v557.backfill_conn(conn, as_of='2026-12-13')['total'] == 0
    conn.close()

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
