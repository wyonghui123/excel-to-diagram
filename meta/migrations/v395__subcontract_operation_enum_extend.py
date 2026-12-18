# -*- coding: utf-8 -*-
"""v395 —— 工序委外枚举 CHECK 扩展 + 余额唯一键纳入保管方

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §16.1 / §16.2 / §16.4

背景:
  `schema_generator.rebuild_table_with_checks` 对「已有 CHECK」的列一律跳过，
  因此 `sync_schema --apply` 无法把存量库的枚举 CHECK 扩出新值（先例 v266）。

范围（6 张表的既有枚举列）:
  1. work_orders.source_demand_type      += rework
  2. inventory_transactions.stock_segment_type += supplier_custody
  3. inventory_balances.stock_segment_type += supplier_custody
  4. locations.location_type             += supplier_site
  5. inventory_issues.issue_type          += subcontract_issue
  6. rate_tables.type                     += subcontract

附加:
  `inventory_balances.uq_inv_balance_segment` 纳入 custodian_party_id
  （否则同库位同物料不同保管方会撞唯一键）。迁移自行保证该列存在，
  再 DROP/CREATE 唯一键，并建 idx_inv_balance_custodian（幂等）。

做法:
  读取 sqlite_master 的 CREATE TABLE 原文 → 只替换目标列 CHECK 子句 →
  建 `__new` 表 → INSERT SELECT 复制 → DROP 旧表 → RENAME →
  按 sqlite_master 重建索引 / 触发器 / 引用本表的视图。全程单事务。

幂等:
  目标值已存在时打印 [SKIP]；唯一键已含 custodian_party_id 时不再重建。
回滚:
  若已存在新枚举行数据则拒绝回滚（避免静默删业务数据），否则 CHECK 收窄；
  唯一键恢复为不含 custodian_party_id 的旧定义。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v395__subcontract_operation_enum_extend'

# (表, 列, 旧值, 新值)
ENUM_TARGETS = [
    ('work_orders', 'source_demand_type',
     ('sales_order_schedule', 'sales_order_line', 'project_task', 'manual'),
     'rework'),
    ('inventory_transactions', 'stock_segment_type',
     ('owned', 'project_task', 'sales_order_line', 'supplier_consignment',
      'customer_owned'),
     'supplier_custody'),
    ('inventory_balances', 'stock_segment_type',
     ('owned', 'project_task', 'sales_order_line', 'supplier_consignment',
      'customer_owned'),
     'supplier_custody'),
    ('locations', 'location_type',
     ('site', 'warehouse', 'zone', 'bin'),
     'supplier_site'),
    ('inventory_issues', 'issue_type',
     ('production_issue', 'asset_issue', 'expense_issue', 'project_issue',
      'other_issue'),
     'subcontract_issue'),
    ('rate_tables', 'type',
     ('standard', 'contract', 'promotion', 'quotation', 'quote', 'agreement',
      'bpa'),
     'subcontract'),
]

TX_TABLE = 'inventory_transactions'
BALANCE_TABLE = 'inventory_balances'
BALANCE_INDEX = 'uq_inv_balance_segment'
BALANCE_INDEX_COLUMNS = (
    'org_id', 'location_id', 'item_id', 'batch_id', 'stock_status',
    'stock_segment_type', 'project_id', 'project_task_id',
    'sales_order_line_id', 'owner_party_id', 'custodian_party_id')
CUSTODIAN_INDEX = 'idx_inv_balance_custodian'

#: 平台字典播种（LINT-2 要求 enum_values 与 enum_types/enum_values 一致）
ENUM_DICTS = (
    ('subcontract_scope', '委外作用域',
     (('whole_order', '整单委外'), ('operation', '工序委外'))),
    ('defect_type', '委外缺陷类型',
     (('good', '合格'), ('process_defect', '工废'), ('material_defect', '料废'))),
)


def _check_re(column):
    return re.compile(
        r"CHECK\s*\(\s*[\"`\[]?" + re.escape(column)
        + r"[\"`\]]?\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE)


def _table_sql(conn, table):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone()
    return row[0] if row and row[0] else None


def _check_values(conn, table, column):
    sql = _table_sql(conn, table)
    if not sql:
        return None
    match = _check_re(column).search(sql)
    if not match:
        return []
    return [item.strip().strip("'\"") for item in match.group(1).split(',')]


def _rebuild_check(conn, table, column, values):
    """把 table.column 的 CHECK 替换为给定取值集合；返回是否发生重建。"""
    sql = _table_sql(conn, table)
    if not sql:
        return False
    match = _check_re(column).search(sql)
    if not match:
        raise RuntimeError(
            '{0}.{1} 缺少 CHECK 子句，请用 sync_schema --check 人工确认'.format(
                table, column))

    quoted = ', '.join("'" + value.replace("'", "''") + "'" for value in values)
    new_sql = (sql[:match.start()]
               + 'CHECK ({0} IN ({1}))'.format(column, quoted)
               + sql[match.end():])

    new_table = table + '__new'
    create_new, replaced = re.subn(
        r'^(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)["`\[]?'
        + re.escape(table) + r'["`\]]?',
        lambda mo: mo.group(1) + new_table,
        new_sql, count=1, flags=re.IGNORECASE)
    if not replaced:
        raise RuntimeError('无法改写 CREATE TABLE 语句: {0}'.format(table))

    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index','trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (table,))]
    view_sqls = [
        (row[0], row[1]) for row in conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")
        if re.search(r'\b{0}\b'.format(re.escape(table)), row[1], re.IGNORECASE)
    ]

    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('BEGIN')
        for name, _sql in view_sqls:
            conn.execute('DROP VIEW IF EXISTS "{0}"'.format(name))
        conn.execute(create_new)
        conn.execute('INSERT INTO "{0}" SELECT * FROM "{1}"'.format(new_table, table))
        conn.execute('DROP TABLE "{0}"'.format(table))
        conn.execute('ALTER TABLE "{0}" RENAME TO "{1}"'.format(new_table, table))
        for sql_text in index_sqls:
            conn.execute(sql_text)
        for _name, sql_text in view_sqls:
            conn.execute(sql_text)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
    return True


def _column_exists(conn, table, column):
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info("{0}")'.format(table)))


def _table_has_columns(conn, table):
    """表存在性判断：不依赖 sqlite_master.sql（PG 兼容视图该列为 NULL）。"""
    try:
        return bool(conn.execute(
            'PRAGMA table_info("{0}")'.format(table)).fetchall())
    except Exception:  # noqa: BLE001
        return False


def _ensure_custodian_column(conn):
    changed = False
    for table in (TX_TABLE, BALANCE_TABLE):
        if not _table_has_columns(conn, table):
            continue
        if _column_exists(conn, table, 'custodian_party_id'):
            continue
        conn.execute(
            'ALTER TABLE "{0}" ADD COLUMN custodian_party_id INTEGER NOT NULL '
            'DEFAULT 0'.format(table))
        print('[v395] 已补列 {0}.custodian_party_id'.format(table))
        changed = True
    return changed


def _index_columns(conn, index_name, table):
    rows = conn.execute('PRAGMA index_info("{0}")'.format(index_name)).fetchall()
    if not rows:
        return None
    _ = table
    return tuple(row[2] for row in rows)


def _expected_balance_columns(conn):
    """目标唯一键列序 = inventory_balance.yaml 的 uq_inv_balance_segment。

    注意：不含 tenant_id —— InventoryPostingService 的 ON CONFLICT 目标就是
    这 11 列；索引多出 tenant_id 会导致 UPSERT 找不到匹配唯一键而报错。
    """
    return BALANCE_INDEX_COLUMNS


def _ensure_balance_index(conn):
    if not _table_has_columns(conn, BALANCE_TABLE):
        return
    expected = _expected_balance_columns(conn)
    current = _index_columns(conn, BALANCE_INDEX, BALANCE_TABLE)
    if current == expected:
        print('[v395] [SKIP] {0} 已与 generated_schema 一致'.format(BALANCE_INDEX))
    else:
        conn.execute('DROP INDEX IF EXISTS "{0}"'.format(BALANCE_INDEX))
        conn.execute(
            'CREATE UNIQUE INDEX "{0}" ON "{1}" ({2})'.format(
                BALANCE_INDEX, BALANCE_TABLE, ', '.join(expected)))
        print('[v395] 重建唯一键 {0}({1})'.format(BALANCE_INDEX, ', '.join(expected)))
    conn.execute(
        'CREATE INDEX IF NOT EXISTS "{0}" ON "{1}" (stock_segment_type, '
        'custodian_party_id)'.format(CUSTODIAN_INDEX, BALANCE_TABLE))


def apply_custodian_schema(conn):
    """在给定连接上补齐 custodian 段（列 + CHECK + 余额唯一键）。

    迁移与内存测试替身共用，保证 DDL 单一来源。
    """
    for table in (TX_TABLE, BALANCE_TABLE):
        if not _table_sql(conn, table):
            continue
        current = _check_values(conn, table, 'stock_segment_type')
        if current and 'supplier_custody' not in current:
            _rebuild_check(conn, table, 'stock_segment_type',
                           list(current) + ['supplier_custody'])
    _ensure_custodian_column(conn)
    _ensure_balance_index(conn)


def _ensure_enum_dictionary(conn):
    for table in ('enum_types', 'enum_values'):
        if not _table_sql(conn, table):
            print('[v395] [SKIP] 缺平台字典表 {0}'.format(table))
            return
    from datetime import datetime
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for type_id, type_name, values in ENUM_DICTS:
        row = conn.execute(
            'SELECT id FROM enum_types WHERE id=?', (type_id,)).fetchone()
        if row:
            print('[v395] [SYNC] 枚举类型 {0} 已存在'.format(type_id))
        else:
            conn.execute(
                "INSERT INTO enum_types (id, name, category, mutability, created_at) "
                "VALUES (?, ?, 'business', 'extensible', ?)",
                (type_id, type_name, now))
            print('[v395] [NEW] 枚举类型 {0}'.format(type_id))
        for order, (code, name) in enumerate(values):
            exists = conn.execute(
                'SELECT id FROM enum_values WHERE enum_type_id=? AND code=?',
                (type_id, code)).fetchone()
            if exists:
                print('[v395] [SYNC] {0}.{1} 已存在'.format(type_id, code))
                continue
            conn.execute(
                'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
                'is_active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
                (type_id, code, name, order, now))
            print('[v395] [NEW] {0}.{1}'.format(type_id, code))


def migrate(db_path, skip_backup=False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    path = Path(db_path)
    if not path.exists():
        print('[v395] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        print('[v395] 开始: 工序委外枚举 CHECK 扩展')
        for table, column, legacy, new_value in ENUM_TARGETS:
            if not _table_sql(conn, table):
                print('[v395] [WARN] 表 {0} 不存在，跳过'.format(table))
                continue
            current = _check_values(conn, table, column)
            if new_value in (current or []):
                print('[v395] [SKIP] {0}.{1} 已含 {2}'.format(table, column, new_value))
                continue
            if current == []:
                # 存量库该列本就没有 CHECK（早期建表），新值可直接写入
                print('[v395] [SKIP] {0}.{1} 无 CHECK 约束'.format(table, column))
                continue
            values = list(current) + [new_value]
            _rebuild_check(conn, table, column, values)
            print('[v395] {0}.{1} CHECK -> {2}'.format(table, column, values))

        _ensure_custodian_column(conn)
        conn.execute('BEGIN')
        try:
            _ensure_balance_index(conn)
            _ensure_enum_dictionary(conn)
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        print('[v395] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v395] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v395 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=30)
    try:
        ok = True
        for table, column, _legacy, new_value in ENUM_TARGETS:
            current = _check_values(conn, table, column)
            if current is None:
                print('[v395 verify] FAIL: 表 {0} 不存在'.format(table))
                ok = False
                continue
            if new_value not in (current or []):
                print('[v395 verify] FAIL: {0}.{1} 缺 {2}（实际 {3}）'.format(
                    table, column, new_value, current))
                ok = False
        current_index = _index_columns(conn, BALANCE_INDEX, BALANCE_TABLE)
        if current_index != _expected_balance_columns(conn):
            print('[v395 verify] FAIL: {0} 列序 {1}'.format(
                BALANCE_INDEX, current_index))
            ok = False
        if _table_sql(conn, 'enum_types'):
            for type_id, _type_name, values in ENUM_DICTS:
                row = conn.execute(
                    'SELECT COUNT(*) FROM enum_values WHERE enum_type_id=?',
                    (type_id,)).fetchone()
                if not row or row[0] < len(values):
                    print('[v395 verify] FAIL: 字典 {0} 值不完整'.format(type_id))
                    ok = False
        print('[v395 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v395 rollback] DB 不存在: %s' % path)
        return False
    conn = sqlite3.connect(str(path), timeout=60)
    conn.isolation_level = None
    try:
        # 有业务数据使用新枚举值时不回滚，避免静默丢数据
        for table, column, _legacy, new_value in ENUM_TARGETS:
            if not _table_sql(conn, table):
                continue
            row = conn.execute(
                'SELECT COUNT(*) FROM "{0}" WHERE {1}=?'.format(table, column),
                (new_value,)).fetchone()
            if row and row[0]:
                print('[v395 rollback] [ABORT] {0}.{1}={2} 仍有 {3} 行，'
                      '请先清理数据'.format(table, column, new_value, row[0]))
                return False
        for table, column, legacy, _new in ENUM_TARGETS:
            if not _table_sql(conn, table):
                continue
            _rebuild_check(conn, table, column, legacy)
            print('[v395 rollback] {0}.{1} CHECK -> {2}'.format(
                table, column, list(legacy)))

        if _table_sql(conn, BALANCE_TABLE):
            legacy = tuple(col for col in _expected_balance_columns(conn)
                           if col != 'custodian_party_id')
            conn.execute('DROP INDEX IF EXISTS "{0}"'.format(BALANCE_INDEX))
            conn.execute(
                'CREATE UNIQUE INDEX "{0}" ON "{1}" ({2})'.format(
                    BALANCE_INDEX, BALANCE_TABLE, ', '.join(legacy)))
            conn.execute('DROP INDEX IF EXISTS "{0}"'.format(CUSTODIAN_INDEX))
            print('[v395 rollback] 唯一键恢复为旧定义')

        if _table_sql(conn, 'enum_types'):
            for type_id, _type_name, _values in ENUM_DICTS:
                conn.execute('DELETE FROM enum_values WHERE enum_type_id=?', (type_id,))
                conn.execute('DELETE FROM enum_types WHERE id=?', (type_id,))
                print('[v395 rollback] 删除字典 {0}'.format(type_id))
        print('[v395 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v395 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    root_dir = Path(__file__).resolve().parents[2]
    if str(root_dir) not in sys.path:
        sys.path.insert(0, str(root_dir))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
