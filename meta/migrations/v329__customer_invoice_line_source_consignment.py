# -*- coding: utf-8 -*-
"""[v329 2026-11-21] 销售发票行来源 CHECK 放行「客户寄售消耗」

依据:
  docs/specs/spec-customer-consignment-2026-11-21.md §8 / §19.4 / §19.5

问题:
  v236/v242/v248 重建后的 ``customer_invoice_lines.source_doc_type`` CHECK 只允许
  shipment / sales_order / manual / billing_schedule / service_confirmation /
  return_shipment；批次 B 已把 ``consignment_consumption`` 作为合法开票来源，
  落库时会被旧 CHECK 拒绝。

做法:
  沿用 v304 的安全重建方式：保留原列、显式索引、外键与数据，重建
  ``customer_invoice_lines`` 并把 ``consignment_consumption`` 追加进 CHECK 列表
  （已有值原样保留，不重排）。

幂等:
  CHECK 已包含 ``consignment_consumption`` 时直接跳过。

回滚:
  语义等价重建，无数据可回滚。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v329__customer_invoice_line_source_consignment'

TABLE = 'customer_invoice_lines'
COLUMN = 'source_doc_type'
SOURCE_VALUES = ('shipment', 'sales_order', 'manual', 'billing_schedule',
                 'service_confirmation', 'return_shipment',
                 'consignment_consumption')

#: 生成快照中的显式索引（重建后必须恢复）
EXPECTED_INDEXES = (
    'uq_customer_invoice_line_no',
    'idx_customer_invoice_line_shipment',
    'idx_customer_invoice_line_schedule',
    'idx_customer_invoice_line_order',
    'idx_customer_invoice_lines_tenant',
)

_CHECK_RE = re.compile(
    r'CHECK\s*\(\s*%s\s+IN\s*\(([^)]*)\)\s*\)' % COLUMN, re.IGNORECASE)


def _split_top_level(text):
    parts, buf, depth, quote = [], [], 0, None
    for ch in text:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == '(':
            depth += 1
            buf.append(ch)
        elif ch == ')':
            depth -= 1
            buf.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(buf))
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append(''.join(buf))
    return [part.strip() for part in parts if part.strip()]


def _column_name(definition):
    match = re.match(r'\s*["`\[]?([A-Za-z_][A-Za-z0-9_]*)', definition)
    return match.group(1) if match else None


def _check_values(definition):
    match = _CHECK_RE.search(definition)
    if not match:
        return None
    return re.findall(r"'([^']*)'", match.group(1))


def _column_check(create_sql):
    start = create_sql.find('(')
    end = _matching_paren(create_sql, start)
    for definition in _split_top_level(create_sql[start + 1:end]):
        if _column_name(definition) == COLUMN:
            return _check_values(definition)
    return None


def _matching_paren(text, start):
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0:
                return index
    raise RuntimeError('%s 建表语句括号不闭合' % TABLE)


def _expanded_ddl(create_sql):
    """在源列 CHECK 中追加缺失的合法值，其余列/约束逐字保留。"""
    start = create_sql.find('(')
    end = _matching_paren(create_sql, start)
    definitions, found = [], False
    for definition in _split_top_level(create_sql[start + 1:end]):
        if _column_name(definition) == COLUMN:
            found = True
            values = _check_values(definition) or []
            for value in SOURCE_VALUES:
                if value not in values:
                    values.append(value)
            check = 'CHECK (%s IN (%s))' % (
                COLUMN, ', '.join("'%s'" % value for value in values))
            match = _CHECK_RE.search(definition)
            definition = definition[:match.start()] + check \
                + definition[match.end():]
        definitions.append(definition)
    if not found:
        raise RuntimeError('%s 缺少列 %s' % (TABLE, COLUMN))
    return '%s(%s)' % (create_sql[:start], ','.join(definitions))


def _object_sql(conn, kind, name):
    row = conn.execute(
        'SELECT sql FROM sqlite_master WHERE type = ? AND name = ?',
        (kind, name)).fetchone()
    return row[0] if row else None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v329] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.isolation_level = None
    try:
        create_sql = _object_sql(conn, 'table', TABLE)
        if not create_sql:
            print('[v329] FAIL: 缺表 %s' % TABLE)
            return False
        values = _column_check(create_sql)
        if values is None:
            print('[v329] FAIL: %s 缺少 %s CHECK' % (TABLE, COLUMN))
            return False
        if 'consignment_consumption' in values:
            print('[v329] SKIP: CHECK 已允许 consignment_consumption')
            return True

        rows_before = conn.execute(
            'SELECT count(1) FROM %s' % TABLE).fetchone()[0]
        columns = [row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % TABLE)]
        index_sqls = [row[0] for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name=? AND sql IS NOT NULL", (TABLE,))]
        view_sqls = [
            (row[0], row[1]) for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='view' "
                'AND sql IS NOT NULL')
            if re.search(r'\b%s\b' % TABLE, row[1], re.IGNORECASE)]
        trigger_sqls = [
            (row[0], row[1]) for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='trigger' "
                'AND sql IS NOT NULL')
            if re.search(r'\b%s\b' % TABLE, row[1], re.IGNORECASE)]

        new_ddl = re.sub(
            r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?%s["`\]]?'
            % TABLE, 'CREATE TABLE %s__new' % TABLE,
            _expanded_ddl(create_sql), count=1, flags=re.IGNORECASE)
        print('[v329] 开始: %s CHECK 追加 consignment_consumption'
              '（行数 %d / 索引 %d）'
              % (TABLE, rows_before, len(index_sqls)))

        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN')
        try:
            for name, _sql in view_sqls:
                conn.execute('DROP VIEW IF EXISTS "%s"' % name)
            for name, _sql in trigger_sqls:
                conn.execute('DROP TRIGGER IF EXISTS "%s"' % name)
            conn.execute(new_ddl)
            joined = ', '.join(columns)
            conn.execute(
                'INSERT INTO %s__new (%s) SELECT %s FROM %s'
                % (TABLE, joined, joined, TABLE))
            conn.execute('DROP TABLE %s' % TABLE)
            conn.execute('ALTER TABLE %s__new RENAME TO %s' % (TABLE, TABLE))
            for sql in index_sqls:
                conn.execute(sql)
            pending = list(view_sqls)
            while pending:
                remaining, errors = [], []
                for name, sql in pending:
                    try:
                        conn.execute(sql)
                    except sqlite3.OperationalError as exc:
                        if 'no such table' not in str(exc):
                            raise
                        remaining.append((name, sql))
                        errors.append(str(exc))
                if len(remaining) == len(pending):
                    raise RuntimeError('视图重建无法收敛: %s' % errors[0])
                pending = remaining
            for _name, sql in trigger_sqls:
                conn.execute(sql)
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        finally:
            conn.execute('PRAGMA foreign_keys=ON')

        rows_after = conn.execute(
            'SELECT count(1) FROM %s' % TABLE).fetchone()[0]
        if rows_before != rows_after:
            raise RuntimeError(
                '重建行数不一致: %d -> %d' % (rows_before, rows_after))
        print('[v329] 完成（行数 %d）' % rows_after)
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v329] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v329 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        create_sql = _object_sql(conn, 'table', TABLE)
        if not create_sql:
            print('[v329 verify] FAIL: 缺表 %s' % TABLE)
            return False
        values = _column_check(create_sql) or []
        missing = [value for value in SOURCE_VALUES if value not in values]
        if missing:
            print('[v329 verify] FAIL: CHECK 缺少 %s' % missing)
            return False
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % TABLE)}
        required = {'id', 'invoice_id', 'line_no', COLUMN, 'item_id', 'qty',
                    'unit_price', 'tax_code_id', 'tenant_id'}
        if not required.issubset(columns):
            print('[v329 verify] FAIL: 缺少列 %s' % sorted(required - columns))
            return False
        for name in EXPECTED_INDEXES:
            if not _object_sql(conn, 'index', name):
                print('[v329 verify] FAIL: 索引 %s 缺失' % name)
                return False
        print('[v329 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """语义等价重建，无数据可回滚。"""
    print('[v329 rollback] 无需回滚（仅放宽 CHECK 枚举）')
    return True


downgrade = rollback


if __name__ == '__main__':
    _REPO_ROOT = Path(__file__).resolve().parents[2]
    if str(_REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(_REPO_ROOT))
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)

    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    elif '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    else:
        if not migrate(db):
            sys.exit(1)
        sys.exit(0 if verify(db) else 1)
