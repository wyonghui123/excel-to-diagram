# -*- coding: utf-8 -*-
"""[v373 2026-11-25] 非移动类作业：事务类型 category 扩 5 值 + STS 种子。

依据:
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §4.2 / §4.3（TS-4）
  - docs/specs/tasks-wms-work-execution-2026-11-25.md B3 / §7-6

内容:
  1. `inventory_transaction_types.category` CHECK 由 4 值扩为 5 值，
     新增 'status'（receipt / issue / transfer / adjustment / status）。
  2. 种子 STS_OUT / STS_IN（category='status'）：同库位同数量的状态转移对
     （检验/质检状态变更），不改变组织总在手量。

口径:
  · SQLite 不支持改 CHECK ⇒ 按 v294 的 12 步重建法扩枚举，幂等。
  · 只扩字典，不写库存事务；AC-07 的状态转移全链留 P2。

回滚:
  rollback() 只删除本迁移新增的两个类型码；CHECK 不回收（SQLite 列约束）。
"""
import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v373__work_execution_non_move'

TYPES_TABLE = 'inventory_transaction_types'
REBUILD_TABLE = '_inventory_transaction_types_v373'

_CATEGORY_CHECK_RE = re.compile(
    r'CHECK\s*\(\s*category\s+IN\s*\(([^)]*)\)\s*\)', re.IGNORECASE)

#: (code, name, category, direction, affects_on_hand, sort_order, description)
TRANSACTION_TYPES = (
    ('STS_OUT', '状态转出', 'status', 'out', 1, 930,
     '状态转移的转出腿（同库位同数量，检验/质检状态变更）'),
    ('STS_IN', '状态转入', 'status', 'in', 1, 931,
     '状态转移的转入腿（与 STS_OUT 成对，不改变组织总在手量）'),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT type FROM sqlite_master WHERE name = ?", (name,)).fetchone()
    return bool(row) and row[0] == 'table'


def _table_sql(conn, name: str):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return row[0] if row and row[0] else None


def _check_allows_status(conn) -> bool:
    """现存 CHECK 是否已允许 category='status'；无 CHECK 视为已允许。"""
    sql = _table_sql(conn, TYPES_TABLE)
    if not sql:
        return True
    match = _CATEGORY_CHECK_RE.search(sql)
    if not match:
        return True
    return "'status'" in match.group(1)


def _ensure_status_category_pg(conn):
    """PG 兼容分支：直接重建 CHECK 约束（SQLite 的 sqlite_master 重建法在 PG 无效）。"""
    adapter = getattr(conn, '_adapter', None)
    dialect = str(getattr(adapter, 'dialect', '') or '').lower()
    if dialect not in ('postgresql', 'postgres', 'pg'):
        return None
    rows = []
    try:
        cur = adapter.execute(
            "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c "
            "JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE t.relname = ? AND n.nspname = current_schema() "
            "AND c.contype = 'c' "
            "AND c.conname = 'inventory_transaction_types_category_check'",
            ('inventory_transaction_types',))
        rows = cur.fetchall()
    except Exception:  # noqa: BLE001 - 约束探测失败时按需重建
        rows = []
    if rows and "'status'" in str(rows[0][0] or ''):
        return False
    adapter.execute(
        'ALTER TABLE inventory_transaction_types '
        'DROP CONSTRAINT IF EXISTS inventory_transaction_types_category_check')
    adapter.execute(
        'ALTER TABLE inventory_transaction_types '
        'ADD CONSTRAINT inventory_transaction_types_category_check '
        "CHECK (category IN ('receipt', 'issue', 'transfer', "
        "'adjustment', 'status'))")
    try:
        conn.commit()
    except Exception:  # noqa: BLE001
        pass
    return True


def ensure_status_category(conn) -> bool:
    """把 category CHECK 扩为 5 值；已含 status 或无表时跳过。

    返回 True 表示执行了重建。测试夹具复用本函数，避免 DDL 双维护。
    """
    pg_result = _ensure_status_category_pg(conn)
    if pg_result is not None:
        return pg_result
    if not _table_exists(conn, TYPES_TABLE):
        return False
    if _check_allows_status(conn):
        return False
    sql = _table_sql(conn, TYPES_TABLE)
    match = _CATEGORY_CHECK_RE.search(sql or '')
    if not match:
        return False
    values = match.group(1)
    new_sql = (sql[:match.start()]
               + "CHECK (category IN ({0}, 'status'))".format(values)
               + sql[match.end():])
    new_sql = re.sub(
        r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?["`\[]?{0}["`\]]?'.format(
            re.escape(TYPES_TABLE)),
        'CREATE TABLE {0}'.format(REBUILD_TABLE), new_sql, count=1,
        flags=re.IGNORECASE)
    index_sqls = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type IN ('index', 'trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (TYPES_TABLE,))]
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(TYPES_TABLE))]
    col_list = ', '.join('"{0}"'.format(name) for name in columns)

    fk_was_on = conn.execute('PRAGMA foreign_keys').fetchone()[0]
    conn.execute('PRAGMA foreign_keys=OFF')
    conn.execute('PRAGMA legacy_alter_table=ON')
    try:
        conn.execute('BEGIN')
        conn.execute('DROP TABLE IF EXISTS {0}'.format(REBUILD_TABLE))
        conn.execute(new_sql)
        conn.execute('INSERT INTO {0} ({1}) SELECT {1} FROM {2}'.format(
            REBUILD_TABLE, col_list, TYPES_TABLE))
        conn.execute('DROP TABLE {0}'.format(TYPES_TABLE))
        conn.execute('ALTER TABLE {0} RENAME TO {1}'.format(
            REBUILD_TABLE, TYPES_TABLE))
        for index_sql in index_sqls:
            conn.execute(index_sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        # 恢复调用前的开关状态（测试替身默认 FK=OFF，不能被迁移副作用打开）
        conn.execute('PRAGMA legacy_alter_table=OFF')
        conn.execute('PRAGMA foreign_keys={0}'.format(fk_was_on))
    print('  - [REBUILD] {0}.category CHECK 追加 status'.format(TYPES_TABLE))
    return True


def _do_seed(conn: sqlite3.Connection) -> int:
    added = 0
    for code, name, category, direction, affects, order, desc in \
            TRANSACTION_TYPES:
        if conn.execute(
                'SELECT 1 FROM %s WHERE code = ?' % TYPES_TABLE,
                (code,)).fetchone():
            print('  - [SKIP] 事务类型 %s 已存在' % code)
            continue
        conn.execute(
            'INSERT INTO %s (code, name, category, direction, affects_on_hand, '
            'status, sort_order, description, created_at) '
            "VALUES (?, ?, ?, ?, ?, 'active', ?, ?, datetime('now'))"
            % TYPES_TABLE,
            (code, name, category, direction, affects, order, desc))
        added += 1
        print('  - [NEW] 事务类型 %s (%s)' % (code, name))
    return added


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v373] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        if not _table_exists(conn, TYPES_TABLE):
            print('[v373] %s 不存在，跳过（精简库）' % TYPES_TABLE)
            return True
        ensure_status_category(conn)
        conn.execute('BEGIN IMMEDIATE')
        _do_seed(conn)
        conn.commit()
        print('[v373] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v373] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v373 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _table_exists(conn, TYPES_TABLE):
            print('[v373 verify] SKIP: 无 %s（精简库）' % TYPES_TABLE)
            return True
        ok = True
        if not _check_allows_status(conn):
            print('[v373 verify] FAIL: category CHECK 仍不含 status')
            ok = False
        for code, *_rest in TRANSACTION_TYPES:
            row = conn.execute(
                'SELECT category, status FROM %s WHERE code = ?' % TYPES_TABLE,
                (code,)).fetchone()
            if row is None:
                print('[v373 verify] FAIL: 缺事务类型 %s' % code)
                ok = False
            elif row[0] != 'status' or row[1] != 'active':
                print('[v373 verify] FAIL: 事务类型 %s 属性不符 %s'
                      % (code, row))
                ok = False
        print('[v373 verify]', 'PASS' if ok else 'FAIL')
        return ok
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if _table_exists(conn, TYPES_TABLE):
            conn.execute(
                'DELETE FROM %s WHERE code IN (%s)' % (
                    TYPES_TABLE, ','.join('?' * len(TRANSACTION_TYPES))),
                [item[0] for item in TRANSACTION_TYPES])
            conn.commit()
        print('[v373 rollback] 已删除 STS 事务类型（CHECK 不回收）')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v373 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse

    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    parser = argparse.ArgumentParser(description='v373 非移动类事务类型')
    parser.add_argument('command', choices=('migrate', 'verify', 'rollback'))
    parser.add_argument('--db-path', default=None)
    args = parser.parse_args()
    target = Path(args.db_path) if args.db_path else Path(get_meta_db_path())
    fn = {'migrate': migrate, 'verify': verify, 'rollback': rollback}[
        args.command]
    sys.exit(0 if fn(target) else 1)
