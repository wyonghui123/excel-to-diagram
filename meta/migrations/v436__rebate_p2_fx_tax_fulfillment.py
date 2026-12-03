# -*- coding: utf-8 -*-
"""返利域 P2 扩展：多币种折算时点 / 含税口径 / 兑现形态（F-4 / F-5 / F-2）。

范围:
  1. rebate_contract / rebate_contract_type 增 `conversion_date_type`、`fixed_rate`
     （F-4：合同级折算时点唯一真源）；
  2. rebate_volume_snapshot 增 `rate_source`（汇率来源留痕）；
  3. rebate_settlement 增 `tax_amount`、`fulfillment_doc_type/id`（F-5 / F-2）；
  4. rebate_settlement_line 增税额 / 税码 / 税率 / 税码来源（F-5）；
  5. 枚举 `rebate_conversion_date_type` 新建；`rebate_settlement_method`
     增加 `ap_offset` / `cash`（`free_goods` 不在 P2）。

口径:
  · 列结构以 `meta/schemas/*.yaml` + `python -m meta.tools.sync_schema` 为准，
    本迁移仅为存量库补列，不改变字段语义；
  · 默认值：conversion_date_type='document_date'，其余可空；
  · 历史单据 rate_source 为空，读数侧按事实行汇率解释。

幂等: 列 / 枚举类型 / 枚举值均先查后用。
回滚: 删除本迁移新增的枚举值；列保留（向后兼容）。
"""
import sqlite3
from pathlib import Path

COLUMNS = (
    ('rebate_contract', (
        ('conversion_date_type', "TEXT DEFAULT 'document_date'"),
        ('fixed_rate', 'REAL'),
        ('tax_code_id', 'INTEGER'),
    )),
    ('rebate_contract_type', (
        ('default_conversion_date_type', "TEXT DEFAULT 'document_date'"),
        ('default_fixed_rate', 'REAL'),
        ('default_tax_code_id', 'INTEGER'),
    )),
    ('rebate_volume_snapshot', (
        ('rate_source', 'TEXT'),
    )),
    ('rebate_settlement', (
        ('tax_amount', 'REAL'),
        ('fulfillment_doc_type', 'TEXT'),
        ('fulfillment_doc_id', 'INTEGER'),
    )),
    ('rebate_settlement_line', (
        ('tax_amount', 'REAL'),
        ('tax_code_id', 'INTEGER'),
        ('tax_rate_percent', 'REAL'),
        ('tax_source', 'TEXT'),
    )),
)

NEW_ENUM_TYPES = (
    ('rebate_conversion_date_type', '返利折算日期口径', '外币折算取汇率的日期口径',
     (('document_date', '单据日期', 'Document Date'),
      ('posting_date', '过账日期', 'Posting Date'),
      ('settlement_date', '结算日期', 'Settlement Date'),
      ('fixed', '固定汇率', 'Fixed Rate'))),
)

EXTRA_ENUM_VALUES = (
    ('rebate_settlement_method', (
        ('ap_offset', '冲抵应付', 'AP Offset'),
        ('cash', '现金/付款', 'Cash'),
    )),
)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}


def _do_columns(conn: sqlite3.Connection) -> None:
    for table, columns in COLUMNS:
        if not _table_exists(conn, table):
            print(f'  - [SKIP] 表 {table} 不存在')
            continue
        existing = _columns(conn, table)
        for column, ctype in columns:
            if column in existing:
                print(f'  - [SKIP] 列 {table}.{column} 已存在')
                continue
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {ctype}')
            print(f'  - [ADD] 列 {table}.{column} {ctype}')


def _do_enums(conn: sqlite3.Connection) -> None:
    if not (_table_exists(conn, 'enum_types') and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] enum_types / enum_values 不存在')
        return

    for type_id, type_name, description, values in NEW_ENUM_TYPES:
        if conn.execute('SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
            print(f'  - [SKIP] 枚举类型 {type_id} 已存在')
        else:
            conn.execute(
                'INSERT INTO enum_types (id, name, category, mutability, '
                "dimension_schema, description, created_at) "
                "VALUES (?, ?, 'business', 'extensible', NULL, ?, datetime('now'))",
                (type_id, type_name, description))
            print(f'  - [CREATE] 枚举类型 {type_id}')
        for sort_order, (code, value_name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)).fetchone():
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, value_name, name_en, sort_order))
            print(f'    - [CREATE] 枚举值 {type_id}.{code}')

    for type_id, values in EXTRA_ENUM_VALUES:
        if not conn.execute(
                'SELECT 1 FROM enum_types WHERE id=?', (type_id,)).fetchone():
            print(f'  - [SKIP] 枚举类型 {type_id} 不存在，跳过值扩展')
            continue
        max_sort = conn.execute(
            'SELECT COALESCE(MAX(sort_order), 0) FROM enum_values WHERE enum_type_id=?',
            (type_id,)).fetchone()[0]
        for offset, (code, value_name, name_en) in enumerate(values, start=1):
            if conn.execute(
                    'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                    (type_id, code)).fetchone():
                print(f'  - [SKIP] 枚举值 {type_id}.{code} 已存在')
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, name_en, '
                'sort_order, is_active, is_system, created_at) '
                "VALUES (?, ?, ?, ?, ?, 1, 0, datetime('now'))",
                (type_id, code, value_name, name_en, max_sort + offset))
            print(f'  - [CREATE] 枚举值 {type_id}.{code}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print(f'[v436] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v436] 开始: 返利 P2 扩展（折算时点 / 含税 / 兑现形态）')
        _do_columns(conn)
        _do_enums(conn)
        conn.commit()
        print('[v436] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v436] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v436 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        for table, columns in COLUMNS:
            existing = _columns(conn, table)
            for column, _ctype in columns:
                if column not in existing:
                    print(f'[v436 verify] FAIL: 缺列 {table}.{column}')
                    ok = False
        if _table_exists(conn, 'enum_types'):
            for type_id, _name, _desc, values in NEW_ENUM_TYPES:
                for code, _value_name, _name_en in values:
                    if not conn.execute(
                            'SELECT 1 FROM enum_values WHERE enum_type_id=? AND code=?',
                            (type_id, code)).fetchone():
                        print(f'[v436 verify] FAIL: 缺枚举值 {type_id}.{code}')
                        ok = False
        if ok:
            print('[v436 verify] OK')
        return ok
    finally:
        conn.close()