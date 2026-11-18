# -*- coding: utf-8 -*-
"""采购合同期次 → 预付款发票（Wave B / 阶段 12）。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §4.2

范围:
  1. vendor_invoices.document_category CHECK 放开 prepayment（SQLite 重建表）；
  2. type_definitions 新增 VENDOR_PREPAYMENT（scope_bo='vendor_invoice'，
     level='header'，category=prepayment，role=invoice，direction=1，is_default=0）；
  3. number_sequences 新增 VPI：VPI-{DATE:yyyymm}-{SEQ:5}；
  4. vendor_invoices 增列 contract_id；
  5. vendor_invoice_lines 增列 contract_line_id / contract_schedule_id。

幂等: 类型 / 序列按 code 先查后插（已存在对齐身份值）；列先查后加；
      CHECK 已含 prepayment 时跳过重建。
回滚: 删 3 列 → 删序列 VPI → 删类型 VENDOR_PREPAYMENT；CHECK 保持放宽（超集）。
"""
import re
import sqlite3
import sys
from pathlib import Path

TYPE_TABLE = 'type_definitions'
SEQUENCE_TABLE = 'number_sequences'
HEADER_TABLE = 'vendor_invoices'
LINE_TABLE = 'vendor_invoice_lines'
REBUILD_TABLE = 'vendor_invoices__v294'
REBUILD_TYPE_TABLE = 'type_definitions__v294'

SCOPE_BO = 'vendor_invoice'
LEVEL = 'header'

TYPE_CODE = 'VENDOR_PREPAYMENT'
TYPE_SPEC = {
    'name': '采购预付款',
    'document_category': 'prepayment',
    'document_role': 'invoice',
    'direction': 1,
    'is_default': 0,
    'description': '合同预付款：由合同期次（milestone_type=advance）生成，'
                   '不冲抵后续发票（冲抵在后续 Wave）',
}
SEQUENCE_CODE = 'VPI'
SEQUENCE_NAME = '采购预付款编号'
SEQUENCE_PATTERN = 'VPI-{DATE:yyyymm}-{SEQ:5}'
SEQUENCE_DATE_FIELD = 'invoice_date'

COLUMNS = (
    (HEADER_TABLE, 'contract_id', 'INTEGER'),
    (LINE_TABLE, 'contract_line_id', 'INTEGER'),
    (LINE_TABLE, 'contract_schedule_id', 'INTEGER'),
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
    for table, column, column_type in COLUMNS:
        if not _table_exists(conn, table):
            print(f'  - [SKIP] 表 {table} 不存在')
            continue
        if column in _columns(conn, table):
            print(f'  - [SKIP] 列 {table}.{column} 已存在')
            continue
        conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {column_type}')
        print(f'  - [ADD] 列 {table}.{column} {column_type}')


_CATEGORY_CHECK_RE = re.compile(
    r'CHECK\s*\(\s*document_category\s+IN\s*\(([^)]*)\)\s*\)', re.IGNORECASE)


def _retarget_create_table(sql: str, source: str, target: str) -> str:
    """把 CREATE TABLE <source> 改成 <target>；兼容带引号（重建后 SQLite 会加引号）。"""
    pattern = re.compile(
        r'(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(["\']?)'
        + re.escape(source) + r'\2', re.IGNORECASE)
    return pattern.sub(lambda m: m.group(1) + target, sql, count=1)


def _document_category_check(conn: sqlite3.Connection) -> bool:
    """vendor_invoices.document_category CHECK 是否已允许 prepayment。"""
    if not _table_exists(conn, HEADER_TABLE):
        return True
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (HEADER_TABLE,)).fetchone()
    if not row or not row[0]:
        return True
    match = _CATEGORY_CHECK_RE.search(row[0])
    if not match:
        return True  # 无 CHECK 约束 ⇒ 插入不受限
    return "'prepayment'" in match.group(1)


def _do_document_category_check(conn: sqlite3.Connection) -> None:
    """SQLite 不支持改 CHECK：按官方 12 步重建表并放开 document_category 枚举。

    仅当现存 CHECK 明确不含 prepayment 时重建；幂等（已含则跳过）。
    重建前先取索引 SQL，重建后原样执行；无视图引用该表（已核对 generated_schema）。
    """
    if not _table_exists(conn, HEADER_TABLE):
        print(f'  - [SKIP] 表 {HEADER_TABLE} 不存在')
        return
    if _document_category_check(conn):
        print('  - [SKIP] document_category CHECK 已允许 prepayment')
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (HEADER_TABLE,)).fetchone()
    sql = row[0]
    match = _CATEGORY_CHECK_RE.search(sql)
    if not match:
        print('  - [SKIP] document_category 无 CHECK 约束')
        return
    values = match.group(1)
    extends = values + ", 'prepayment'"
    new_sql = (sql[:match.start()]
               + 'CHECK (document_category IN ({0}))'.format(extends)
               + sql[match.end():])
    new_sql = _retarget_create_table(new_sql, HEADER_TABLE, REBUILD_TABLE)
    index_sqls = [item[0] for item in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (HEADER_TABLE,))]
    columns = [item[1] for item in conn.execute(
        'PRAGMA table_info({0})'.format(HEADER_TABLE))]
    col_list = ', '.join('"{0}"'.format(name) for name in columns)
    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute('PRAGMA legacy_alter_table=ON')
    try:
        conn.execute('BEGIN')
        conn.execute('DROP TABLE IF EXISTS {0}'.format(REBUILD_TABLE))
        conn.execute(new_sql)
        conn.execute('INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(
            REBUILD_TABLE, col_list, HEADER_TABLE))
        conn.execute('DROP TABLE {0}'.format(HEADER_TABLE))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(
            REBUILD_TABLE, HEADER_TABLE))
        for index_sql in index_sqls:
            conn.execute(index_sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
    print('  - [REBUILD] {0}.document_category CHECK 追加 prepayment'.format(
        HEADER_TABLE))


def _ensure_type_category(conn: sqlite3.Connection, value: str) -> None:
    """type_definitions.document_category CHECK 放开 value（SQLite 仅能重建表）。

    幂等（已含则跳过）；legacy_alter_table=ON 避免 RENAME 阶段解析既有视图。
    """
    if not _table_exists(conn, TYPE_TABLE):
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (TYPE_TABLE,)).fetchone()
    if not row or not row[0]:
        return
    match = _CATEGORY_CHECK_RE.search(row[0])
    if match is None or ("'%s'" % value) in match.group(1):
        print('  - [SKIP] type_definitions.document_category 已允许 %s' % value)
        return
    new_sql = (row[0][:match.start()]
               + "CHECK (document_category IN ({0}, '{1}'))".format(
                   match.group(1), value)
               + row[0][match.end():])
    new_sql = _retarget_create_table(new_sql, TYPE_TABLE, REBUILD_TYPE_TABLE)
    index_sqls = [item[0] for item in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (TYPE_TABLE,))]
    columns = [item[1] for item in conn.execute(
        'PRAGMA table_info({0})'.format(TYPE_TABLE))]
    col_list = ', '.join('"{0}"'.format(name) for name in columns)
    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute('PRAGMA legacy_alter_table=ON')
    try:
        conn.execute('BEGIN')
        conn.execute('DROP TABLE IF EXISTS {0}'.format(REBUILD_TYPE_TABLE))
        conn.execute(new_sql)
        conn.execute('INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(
            REBUILD_TYPE_TABLE, col_list, TYPE_TABLE))
        conn.execute('DROP TABLE {0}'.format(TYPE_TABLE))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(
            REBUILD_TYPE_TABLE, TYPE_TABLE))
        for index_sql in index_sqls:
            conn.execute(index_sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
    print('  - [REBUILD] type_definitions.document_category 追加 %s' % value)



def _do_sequence(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, SEQUENCE_TABLE):
        print(f'  - [SKIP] 表 {SEQUENCE_TABLE} 不存在')
        return
    row = conn.execute('SELECT id FROM number_sequences WHERE code = ?',
                       (SEQUENCE_CODE,)).fetchone()
    if row:
        conn.execute(
            'UPDATE number_sequences SET name = ?, pattern = ?, date_field = ?, '
            "status = 'active' WHERE id = ?",
            (SEQUENCE_NAME, SEQUENCE_PATTERN, SEQUENCE_DATE_FIELD, row[0]))
        print(f'  - [SKIP] 序列 {SEQUENCE_CODE} 已存在（已对齐 pattern）')
        return
    conn.execute(
        'INSERT INTO number_sequences (code, name, pattern, date_field, '
        "start_value, on_exhaust, status) VALUES (?, ?, ?, ?, 1, 'error', 'active')",
        (SEQUENCE_CODE, SEQUENCE_NAME, SEQUENCE_PATTERN, SEQUENCE_DATE_FIELD))
    print(f'  - [CREATE] 序列 {SEQUENCE_CODE}')


def _do_type(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TYPE_TABLE):
        print(f'  - [SKIP] 表 {TYPE_TABLE} 不存在')
        return
    sequence = None
    if _table_exists(conn, SEQUENCE_TABLE):
        row = conn.execute('SELECT id FROM number_sequences WHERE code = ?',
                           (SEQUENCE_CODE,)).fetchone()
        sequence = int(row[0]) if row else None
    existing = conn.execute(
        'SELECT id FROM type_definitions WHERE scope_bo = ? AND level = ? AND code = ?',
        (SCOPE_BO, LEVEL, TYPE_CODE)).fetchone()
    if existing:
        conn.execute(
            'UPDATE type_definitions SET name = ?, document_category = ?, '
            'document_role = ?, direction = ?, is_default = ?, '
            "number_sequence_id = ?, status = 'active', description = ? WHERE id = ?",
            (TYPE_SPEC['name'], TYPE_SPEC['document_category'],
             TYPE_SPEC['document_role'], TYPE_SPEC['direction'],
             TYPE_SPEC['is_default'], sequence, TYPE_SPEC['description'], existing[0]))
        print(f'  - [SKIP] 类型 {TYPE_CODE} 已存在（已对齐身份值）')
        return
    conn.execute(
        'INSERT INTO type_definitions (code, name, scope_bo, level, '
        'document_category, document_role, direction, is_default, '
        "number_sequence_id, status, description, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
        (TYPE_CODE, TYPE_SPEC['name'], SCOPE_BO, LEVEL,
         TYPE_SPEC['document_category'], TYPE_SPEC['document_role'],
         TYPE_SPEC['direction'], TYPE_SPEC['is_default'], sequence,
         TYPE_SPEC['description']))
    print(f'  - [CREATE] 类型 {TYPE_CODE}')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v294] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v294] 开始: 预付款类型 / VPI 序列 / 发票合同列')
        _do_document_category_check(conn)
        _ensure_type_category(conn, TYPE_SPEC['document_category'])
        _do_sequence(conn)
        _do_type(conn)
        _do_columns(conn)
        conn.commit()
        print('[v294] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v294] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v294 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        ok = True
        if _table_exists(conn, TYPE_TABLE):
            row = conn.execute(
                'SELECT id FROM type_definitions WHERE scope_bo = ? AND code = ?',
                (SCOPE_BO, TYPE_CODE)).fetchone()
            if not row:
                print(f'[v294 verify] FAIL: 缺类型 {TYPE_CODE}')
                ok = False
        if _table_exists(conn, SEQUENCE_TABLE):
            row = conn.execute('SELECT id FROM number_sequences WHERE code = ?',
                               (SEQUENCE_CODE,)).fetchone()
            if not row:
                print(f'[v294 verify] FAIL: 缺序列 {SEQUENCE_CODE}')
                ok = False
        for table, column, _type in COLUMNS:
            if column not in _columns(conn, table):
                print(f'[v294 verify] FAIL: 缺列 {table}.{column}')
                ok = False
        if not _document_category_check(conn):
            print('[v294 verify] FAIL: document_category CHECK 未包含 prepayment')
            ok = False
        if ok:
            print('[v294 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    """回滚：删列（sqlite ≥3.35）→ 删序列 → 删类型。"""
    if not db_path.exists():
        print(f'[v294] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        for table, column, _type in reversed(COLUMNS):
            if column in _columns(conn, table):
                try:
                    conn.execute(f'ALTER TABLE {table} DROP COLUMN {column}')
                except sqlite3.OperationalError as exc:
                    print(f'  - [WARN] 无法删除 {table}.{column}: {exc}')
        if _table_exists(conn, TYPE_TABLE):
            conn.execute(
                'DELETE FROM type_definitions WHERE scope_bo = ? AND code = ?',
                (SCOPE_BO, TYPE_CODE))
        if _table_exists(conn, SEQUENCE_TABLE):
            conn.execute('DELETE FROM number_sequences WHERE code = ?',
                         (SEQUENCE_CODE,))
        conn.commit()
        print('[v294] 回滚完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v294] 回滚失败: {e}')
        raise
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v294__purchase_contract_prepayment.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
