# -*- coding: utf-8 -*-
"""零售 R1.5：枚举三处一致性（D-R33）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.1 D-5 / §12.7.4
      D-R33（YAML ``enum_values`` / v561 seed / DDL CHECK 三处同值）

口径：
  · ``locked`` 枚举 = YAML 值集 == v561 seed == v560 DDL CHECK，三处必须完全相同；
  · ``tender_type`` 是 ``extensible``（门店可增值）→ **YAML 不写 enum_values**
    （D-R70：DB 枚举是唯一真源），且 DDL 不得出现 CHECK。
"""

from functools import lru_cache
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core import yaml_compat as yaml  # noqa: E402
from meta.migrations.v560__retail_store_tables import TABLE_SQLS  # noqa: E402
from meta.migrations.v561__retail_enum_seed import NEW_ENUMS  # noqa: E402
from meta.migrations.v565__retail_store_inventory_works import (  # noqa: E402
    COLUMN_ADDS as R2_COLUMN_ADDS,
    NEW_ENUMS as R2_ENUMS,
)
from meta.migrations.v566__retail_pricing_promotion import (  # noqa: E402
    NEW_ENUMS as R3_ENUMS, TABLE_SQLS as R3_TABLE_SQLS,
)
from meta.migrations.v568__retail_transactions import (  # noqa: E402
    NEW_ENUMS as R4_ENUMS, TABLE_SQLS as R4_TABLE_SQLS,
)
from meta.migrations.v570__retail_day_close import (  # noqa: E402
    NEW_ENUMS as R6_ENUMS, TABLE_SQLS as R6_TABLE_SQLS,
)
from meta.migrations.v575__retail_returns import (  # noqa: E402
    NEW_ENUMS as R5_ENUMS, TABLE_SQLS as R5_TABLE_SQLS,
)

SCHEMA_DIR = Path(__file__).resolve().parents[3] / 'schemas'

#: enum_type_id → (table, column)；locked 枚举（三处一致）
LOCKED_ENUM_TARGETS = (
    ('store_franchise_type', 'store_profiles', 'franchise_type'),
    ('store_price_control_mode', 'store_profiles', 'price_control_mode'),
    ('store_profile_status', 'store_profiles', 'status'),
    ('store_calendar_status', 'store_calendars', 'status'),
    ('store_cash_register_status', 'store_cash_registers', 'status'),
    ('store_shift_status', 'store_shifts', 'status'),
    ('shift_declaration_type', 'store_shift_declarations', 'type'),
    ('cash_drawer_session_status', 'cash_drawer_sessions', 'status'),
)

EXTENSIBLE_ENUM = 'tender_type'


def _seed_values(enum_type_id):
    for current, _name, _mutability, values in NEW_ENUMS:
        if current == enum_type_id:
            return {code for code, _n, _en in values}
    raise AssertionError('v561 未播种枚举 %s' % enum_type_id)


def _mutability(enum_type_id):
    for current, _name, mutability, _values in NEW_ENUMS:
        if current == enum_type_id:
            return mutability
    raise AssertionError('v561 未播种枚举 %s' % enum_type_id)


@lru_cache(maxsize=1)
def _enum_index():
    """一次性解析全部 schema：enum_type_id → 已声明值集（避免逐枚举重读）。"""
    index = {}
    for path in sorted(SCHEMA_DIR.glob('*.yaml')):
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        for field in data.get('fields') or []:
            if not isinstance(field, dict):
                continue
            source = ((field.get('value_help') or {}).get('source') or {})
            enum_type_id = source.get('enum_type_id')
            if not enum_type_id:
                continue
            values = {item.get('value') for item in (field.get('enum_values') or [])
                      if isinstance(item, dict)}
            index.setdefault(enum_type_id, set()).update(
                value for value in values if value)
    return {key: frozenset(value) for key, value in index.items()}


def _yaml_values(enum_type_id):
    """``enum_type_id`` 在全部 schema 中声明的 ``enum_values`` 值集。"""
    return set(_enum_index().get(enum_type_id) or ())


def _ddl_check_values(table, column):
    """从 v560 DDL 解析 ``CHECK (column IN (...))`` 的值集；无 CHECK 返回 None。"""
    sql = TABLE_SQLS.get(table) or ''
    marker = '%s IN (' % column
    index = sql.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = sql.find(')', start)
    raw = sql[start:end]
    return {item.strip().strip("'") for item in raw.split(',') if item.strip()}


@pytest.mark.parametrize('enum_type_id, table, column', LOCKED_ENUM_TARGETS)
def test_locked_enum_is_consistent(enum_type_id, table, column):
    """locked 枚举：YAML / seed / DDL CHECK 三处完全一致。"""
    assert _mutability(enum_type_id) == 'locked'
    seed = _seed_values(enum_type_id)
    assert _yaml_values(enum_type_id) == seed, 'YAML enum_values 与 v561 seed 漂移'
    assert _ddl_check_values(table, column) == seed, 'DDL CHECK 与 v561 seed 漂移'


def test_tender_type_is_extensible_without_ddl_check():
    """tender_type：DB 枚举唯一真源（YAML 不写 enum_values），且无 DDL CHECK。"""
    assert _mutability(EXTENSIBLE_ENUM) == 'extensible'
    assert _seed_values(EXTENSIBLE_ENUM) == {
        'cash', 'card', 'wechat', 'alipay', 'voucher', 'other'}
    # D-R70：R6 行 YAML 已删除 6 个 enum_values，值域只认 DB 枚举（可扩）
    assert _yaml_values(EXTENSIBLE_ENUM) == set()
    assert _ddl_check_values(
        'store_shift_declarations', 'tender_type') is None


def _r2_seed_values(enum_type_id):
    for current, _name, _mutability, values in R2_ENUMS:
        if current == enum_type_id:
            return {code for code, _n, _en in values}
    raise AssertionError('v565 未播种枚举 %s' % enum_type_id)


def _r2_ddl_check_values(column):
    """从 v565 扩列声明解析 ``CHECK (column IN (...))`` 的值集。"""
    declaration = dict(R2_COLUMN_ADDS).get(column) or ''
    marker = '%s IN (' % column
    index = declaration.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = declaration.find(')', start)
    raw = declaration[start:end]
    return {item.strip().strip("'") for item in raw.split(',') if item.strip()}


def test_transfer_order_source_is_consistent():
    """R2：``transfer_orders.source`` 三处一致（YAML / v565 seed / 扩列 CHECK）。"""
    seed = _r2_seed_values('transfer_order_source')
    assert seed == {'manual', 'replenishment'}
    assert _yaml_values('transfer_order_source') == seed, 'YAML 与 v565 seed 漂移'
    assert _r2_ddl_check_values('source') == seed, '扩列 CHECK 与 v565 seed 漂移'


# --------------------------------------------------------------- R3（v566）
#: enum_type_id → (table, column)；R3 全部 locked
R3_ENUM_TARGETS = (
    ('promotion_channel', 'promotions', 'channel'),
    ('promotion_status', 'promotions', 'status'),
    ('promotion_rule_type', 'promotion_rules', 'type'),
    ('promotion_concurrency_mode', 'promotion_rules', 'concurrency_mode'),
    ('promotion_scope_type', 'promotion_scopes', 'scope_type'),
    ('store_stock_clearance_status', 'store_stock_clearances', 'status'),
    ('store_clearance_disposal_mode', 'store_stock_clearance_lines',
     'disposal_mode'),
)


def _r3_seed_values(enum_type_id):
    for current, _name, _mutability, values in R3_ENUMS:
        if current == enum_type_id:
            return {code for code, _n, _en in values}
    raise AssertionError('v566 未播种枚举 %s' % enum_type_id)


def _r3_mutability(enum_type_id):
    for current, _name, mutability, _values in R3_ENUMS:
        if current == enum_type_id:
            return mutability
    raise AssertionError('v566 未播种枚举 %s' % enum_type_id)


def _r3_table_sql(table):
    prefix = 'CREATE TABLE IF NOT EXISTS %s (' % table
    for sql in R3_TABLE_SQLS:
        if sql.startswith(prefix):
            return sql
    return ''


def _r3_ddl_check_values(table, column):
    sql = _r3_table_sql(table)
    marker = '%s IN (' % column
    index = sql.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = sql.find(')', start)
    raw = sql[start:end]
    return {item.strip().strip("'") for item in raw.split(',') if item.strip()}


@pytest.mark.parametrize('enum_type_id, table, column', R3_ENUM_TARGETS)
def test_r3_locked_enum_is_consistent(enum_type_id, table, column):
    """R3 locked 枚举：YAML / v566 seed / DDL CHECK 三处完全一致。"""
    assert _r3_mutability(enum_type_id) == 'locked'
    seed = _r3_seed_values(enum_type_id)
    assert _yaml_values(enum_type_id) == seed, 'YAML enum_values 与 v566 seed 漂移'
    assert _r3_ddl_check_values(table, column) == seed, 'DDL CHECK 与 v566 seed 漂移'


def test_r3_enum_targets_cover_all_seeded_enums():
    """R3 播种的 7 个枚举都必须有对应的三处一致性断言。"""
    assert {row[0] for row in R3_ENUM_TARGETS} == {
        row[0] for row in R3_ENUMS}


# --------------------------------------------------------------- R4（v568）
#: enum_type_id → (table, column)；R4 全部 locked；tender_type 复用 v561
R4_ENUM_TARGETS = (
    ('retail_channel', 'retail_transactions', 'channel'),
    ('retail_transaction_status', 'retail_transactions', 'status'),
    ('retail_posting_state', 'retail_transactions', 'posting_state'),
    ('retail_line_type', 'retail_transaction_lines', 'line_type'),
    ('retail_price_source', 'retail_transaction_lines', 'price_source'),
    ('retail_payment_direction', 'retail_payments', 'direction'),
    ('retail_payment_status', 'retail_payments', 'status'),
    ('retail_discount_type', 'retail_transaction_discounts', 'source'),
)


def _r4_seed_values(enum_type_id):
    for current, _name, _mutability, values in R4_ENUMS:
        if current == enum_type_id:
            return {code for code, _n, _en in values}
    raise AssertionError('v568 未播种枚举 %s' % enum_type_id)


def _r4_mutability(enum_type_id):
    for current, _name, mutability, _values in R4_ENUMS:
        if current == enum_type_id:
            return mutability
    raise AssertionError('v568 未播种枚举 %s' % enum_type_id)


def _r4_table_sql(table):
    prefix = 'CREATE TABLE IF NOT EXISTS %s (' % table
    for sql in R4_TABLE_SQLS:
        if sql.startswith(prefix):
            return sql
    return ''


def _r4_ddl_check_values(table, column):
    sql = _r4_table_sql(table)
    marker = '%s IN (' % column
    index = sql.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = sql.find(')', start)
    raw = sql[start:end]
    return {item.strip().strip("'") for item in raw.split(',') if item.strip()}


@pytest.mark.parametrize('enum_type_id, table, column', R4_ENUM_TARGETS)
def test_r4_locked_enum_is_consistent(enum_type_id, table, column):
    """R4 locked 枚举：YAML / v568 seed / DDL CHECK 三处完全一致。"""
    assert _r4_mutability(enum_type_id) == 'locked'
    seed = _r4_seed_values(enum_type_id)
    assert _yaml_values(enum_type_id) == seed, 'YAML enum_values 与 v568 seed 漂移'
    assert _r4_ddl_check_values(table, column) == seed, 'DDL CHECK 与 v568 seed 漂移'


def test_r4_enum_targets_cover_all_seeded_enums():
    """R4 播种的 8 个枚举都必须有对应的三处一致性断言。"""
    assert {row[0] for row in R4_ENUM_TARGETS} == {
        row[0] for row in R4_ENUMS}


# --------------------------------------------------------------- R6（v570）
#: enum_type_id → (table, column)；R6 全部 locked；tender_type 复用 v561
R6_ENUM_TARGETS = (
    ('store_day_close_status', 'store_day_closes', 'status'),
    ('store_day_close_diff_type', 'store_day_close_lines', 'diff_type'),
)


def _r6_seed_values(enum_type_id):
    for current, _name, _mutability, values in R6_ENUMS:
        if current == enum_type_id:
            return {code for code, _n, _en in values}
    raise AssertionError('v570 未播种枚举 %s' % enum_type_id)


def _r6_mutability(enum_type_id):
    for current, _name, mutability, _values in R6_ENUMS:
        if current == enum_type_id:
            return mutability
    raise AssertionError('v570 未播种枚举 %s' % enum_type_id)


def _r6_table_sql(table):
    prefix = 'CREATE TABLE IF NOT EXISTS %s (' % table
    for sql in R6_TABLE_SQLS:
        if sql.startswith(prefix):
            return sql
    return ''


def _r6_ddl_check_values(table, column):
    sql = _r6_table_sql(table)
    marker = '%s IN (' % column
    index = sql.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = sql.find(')', start)
    raw = sql[start:end]
    return {item.strip().strip("'") for item in raw.split(',') if item.strip()}


@pytest.mark.parametrize('enum_type_id, table, column', R6_ENUM_TARGETS)
def test_r6_locked_enum_is_consistent(enum_type_id, table, column):
    """R6 locked 枚举：YAML / v570 seed / DDL CHECK 三处完全一致。"""
    assert _r6_mutability(enum_type_id) == 'locked'
    seed = _r6_seed_values(enum_type_id)
    assert _yaml_values(enum_type_id) == seed, 'YAML enum_values 与 v570 seed 漂移'
    assert _r6_ddl_check_values(table, column) == seed, 'DDL CHECK 与 v570 seed 漂移'


def test_r6_enum_targets_cover_all_seeded_enums():
    """R6 播种的 2 个枚举都必须有对应的三处一致性断言。"""
    assert {row[0] for row in R6_ENUM_TARGETS} == {
        row[0] for row in R6_ENUMS}


def test_r6_tender_type_has_no_ddl_check():
    """R6 行 tender_type 不写 CHECK（值域只认 DB 枚举，D-R70）。"""
    assert _r6_ddl_check_values(
        'store_day_close_lines', 'tender_type') is None


# --------------------------------------------------------------- R5（v575）
#: enum_type_id → (table, column)；R5 4 个枚举全部 locked；inventory_disposition 复用 R4 既有枚举
R5_ENUM_TARGETS = (
    ('retail_return_type', 'retail_returns', 'return_type'),
    ('retail_return_status', 'retail_returns', 'status'),
    ('retail_refund_tender_mode', 'retail_returns', 'refund_tender_mode'),
    ('retail_return_reason_code', 'retail_return_lines', 'reason_code'),
)


def _r5_seed_values(enum_type_id):
    for current, _name, _mutability, values in R5_ENUMS:
        if current == enum_type_id:
            return {code for code, _n, _en in values}
    raise AssertionError('v575 未播种枚举 %s' % enum_type_id)


def _r5_mutability(enum_type_id):
    for current, _name, mutability, _values in R5_ENUMS:
        if current == enum_type_id:
            return mutability
    raise AssertionError('v575 未播种枚举 %s' % enum_type_id)


def _r5_table_sql(table):
    prefix = 'CREATE TABLE IF NOT EXISTS %s (' % table
    for sql in R5_TABLE_SQLS:
        if sql.startswith(prefix):
            return sql
    return ''


def _r5_ddl_check_values(table, column):
    sql = _r5_table_sql(table)
    marker = '%s IN (' % column
    index = sql.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = sql.find(')', start)
    raw = sql[start:end]
    return {item.strip().strip("'") for item in raw.split(',') if item.strip()}


@pytest.mark.parametrize('enum_type_id, table, column', R5_ENUM_TARGETS)
def test_r5_locked_enum_is_consistent(enum_type_id, table, column):
    """R5 locked 枚举：YAML / v575 seed / DDL CHECK 三处完全一致。"""
    assert _r5_mutability(enum_type_id) == 'locked'
    seed = _r5_seed_values(enum_type_id)
    assert _yaml_values(enum_type_id) == seed, 'YAML enum_values 与 v575 seed 漂移'
    assert _r5_ddl_check_values(table, column) == seed, 'DDL CHECK 与 v575 seed 漂移'


def test_r5_enum_targets_cover_all_seeded_enums():
    """R5 播种的 4 个枚举都必须有对应的三处一致性断言。"""
    assert {row[0] for row in R5_ENUM_TARGETS} == {
        row[0] for row in R5_ENUMS}


def test_r5_inventory_disposition_reuses_sales_enum():
    """退货行处置唯一落点复用 sales_order_line_inventory_disposition（D-R84）。"""
    assert _yaml_values('sales_order_line_inventory_disposition') == {
        'restock', 'repair', 'scrap', 'return_to_vendor',
        'return_to_customer', 'none'}
    assert _r5_ddl_check_values(
        'retail_return_lines', 'inventory_disposition') == _yaml_values(
            'sales_order_line_inventory_disposition')
