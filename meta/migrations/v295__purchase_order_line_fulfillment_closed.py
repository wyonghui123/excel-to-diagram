# -*- coding: utf-8 -*-
"""采购订单行履约状态 CHECK 补 closed。

依据: docs/specs/spec-platform-metadata-completeness-2026-11-17.md §6（P1-4 试点发现）
      docs/specs/spec-purchase-order-object-model-2026-11-01.md §10.4

问题:
  `PurchaseOrderFulfillmentService` 对「已取消 / 非交货相关」行写入
  fulfillment_status='closed'，但 purchase_order_lines 的 CHECK 只允许
  open / partially_received / received，重算时会 IntegrityError。
  手写 DDL 的测试造了宽松表把问题遮住了（P1-4 试点改用 generated_schema 后暴露）。

范围:
  1. purchase_order_lines.fulfillment_status CHECK 追加 'closed'（SQLite 重建表）。

幂等: CHECK 已含 closed 时跳过重建。
回滚: CHECK 保持放宽（超集），不回退。
"""
import re
import sqlite3
import sys
from pathlib import Path

TABLE = 'purchase_order_lines'
REBUILD_TABLE = 'purchase_order_lines__v295'

_CHECK_RE = re.compile(
    r'CHECK\s*\(\s*fulfillment_status\s+IN\s*\(([^)]*)\)\s*\)', re.IGNORECASE)


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _allows_closed(conn: sqlite3.Connection) -> bool:
    if not _table_exists(conn, TABLE):
        return True
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)
    ).fetchone()
    if not row or not row[0]:
        return True
    match = _CHECK_RE.search(row[0])
    if not match:
        return True  # 无 CHECK ⇒ 不受限
    return "'closed'" in match.group(1)


def _ensure_columns(conn: sqlite3.Connection, source: str, target: str) -> None:
    """补齐重建表中缺失的列.

    存量库的列可能是 ALTER TABLE 追加的（sqlite_master 的 CREATE 语句里没有），
    重建时若不补，后续 INSERT ... SELECT 会报 "table has no column"。
    """
    existing = {item[1] for item in conn.execute(
        'PRAGMA table_info({0})'.format(target))}
    for _cid, name, ctype, _notnull, _dflt, _pk in conn.execute(
            'PRAGMA table_info({0})'.format(source)):
        if name in existing:
            continue
        conn.execute('ALTER TABLE {0} ADD COLUMN "{1}" {2}'.format(
            target, name, ctype or 'TEXT'))
        print('  - [ADD] 重建表补列 {0}.{1}'.format(target, name))


def _do_check(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TABLE):
        print(f'  - [SKIP] 表 {TABLE} 不存在')
        return
    if _allows_closed(conn):
        print('  - [SKIP] fulfillment_status CHECK 已允许 closed')
        return
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)
    ).fetchone()
    sql = row[0]
    match = _CHECK_RE.search(sql)
    if not match:
        print('  - [SKIP] fulfillment_status 无 CHECK 约束')
        return
    new_sql = (sql[:match.start()]
               + 'CHECK (fulfillment_status IN ({0}, \'closed\'))'.format(
                   match.group(1))
               + sql[match.end():])
    # 表名可能被引号包裹（重建过的表 CREATE 语句形如 CREATE TABLE "x"），
    # 直接字符串替换会漏匹配并触发「表已存在」错误。
    new_sql = re.sub(
        r'(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)(["\[]?){0}(["\]]?)'.format(
            TABLE),
        r'\g<1>{0}'.format(REBUILD_TABLE), new_sql, count=1, flags=re.IGNORECASE)
    index_sqls = [item[0] for item in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (TABLE,))]
    columns = [item[1] for item in conn.execute(
        'PRAGMA table_info({0})'.format(TABLE))]
    col_list = ', '.join('"{0}"'.format(name) for name in columns)
    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute('PRAGMA legacy_alter_table=ON')
    try:
        conn.execute('BEGIN')
        conn.execute('DROP TABLE IF EXISTS {0}'.format(REBUILD_TABLE))
        conn.execute(new_sql)
        _ensure_columns(conn, TABLE, REBUILD_TABLE)
        conn.execute('INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(
            REBUILD_TABLE, col_list, TABLE))
        conn.execute('DROP TABLE {0}'.format(TABLE))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(REBUILD_TABLE, TABLE))
        for index_sql in index_sqls:
            conn.execute(index_sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA legacy_alter_table=OFF')
        conn.execute('PRAGMA foreign_keys=ON')
    print('  - [REBUILD] {0}.fulfillment_status CHECK 追加 closed'.format(TABLE))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    if not db_path.exists():
        print(f'[v295] DB 不存在: {db_path}')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        print('[v295] 开始: purchase_order_lines.fulfillment_status 补 closed')
        _do_check(conn)
        conn.commit()
        print('[v295] 迁移提交完成')
        return True
    except Exception as e:
        conn.rollback()
        print(f'[v295] 失败: {e}')
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v295 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if _table_exists(conn, TABLE) and not _allows_closed(conn):
            print('[v295 verify] FAIL: fulfillment_status CHECK 未包含 closed')
            return False
        print('[v295 verify] OK')
        return True
    finally:
        conn.close()


if __name__ == '__main__':
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if not target:
        print('用法: python v295__purchase_order_line_fulfillment_closed.py <db_path>')
        sys.exit(1)
    migrate(target)
    verify(target)
