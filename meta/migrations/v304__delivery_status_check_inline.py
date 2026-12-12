# -*- coding: utf-8 -*-
"""[v304 2026-11-19] deliveries 状态 CHECK 规范化为列内联（T2）

依据:
  docs/specs/spec-unified-delivery-2026-11-18.md §33.1 T2

问题:
  v296 把 direction / status 的 CHECK 写成表级约束，且 status 的 IN 列表跨行；
  而元数据生成器按列内联 CHECK 输出。两边语义相同但结构不同，
  sync_schema --check --against db 报 deliveries.status CHECK 不一致。

做法:
  重建 deliveries：丢弃表级 CHECK，改为 direction / status 列内联 CHECK，
  保持列顺序、数据、显式索引、引用本表的视图，以及视图上的
  INSTEAD OF 写穿透触发器（发货 / 收货 / 台账面）全部原样恢复。

幂等:
  已为列内联 CHECK 时直接跳过。

回滚:
  保留列内联 CHECK（语义等价），无需回滚数据。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v304__delivery_status_check_inline'

TABLE = 'deliveries'
STATUS_VALUES = ('draft', 'released', 'shipped', 'arrived',
                 'posted', 'closed', 'reversed', 'cancelled')
DIRECTION_VALUES = ('outbound', 'inbound', 'internal')
CHECK_COLUMNS = {'status': STATUS_VALUES, 'direction': DIRECTION_VALUES}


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
    return [p.strip() for p in parts if p.strip()]


def _column_name(definition):
    match = re.match(r'\s*([A-Za-z_][A-Za-z0-9_]*)', definition)
    if not match:
        return None
    return match.group(1)


def _has_inline_check(definition):
    return re.search(r'\bCHECK\s*\(', definition, re.IGNORECASE) is not None


def _normalized_ddl(create_sql):
    start = create_sql.find('(')
    if start < 0:
        raise RuntimeError('%s 建表语句无法解析' % TABLE)
    depth, end = 0, None
    for index in range(start, len(create_sql)):
        char = create_sql[index]
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
            if depth == 0:
                end = index
                break
    if end is None:
        raise RuntimeError('%s 建表语句括号不闭合' % TABLE)

    definitions = []
    for definition in _split_top_level(create_sql[start + 1:end]):
        name = _column_name(definition)
        if not name:
            # v296 遗留的表级 CHECK：丢弃，改由列内联表达
            continue
        if name in CHECK_COLUMNS and not _has_inline_check(definition):
            quoted = ', '.join("'%s'" % v for v in CHECK_COLUMNS[name])
            definition = '%s CHECK (%s IN (%s))' % (definition.rstrip(), name, quoted)
        definitions.append(definition)
    return '%s(%s)' % (create_sql[:start], ','.join(definitions))


def _is_inline_checked(create_sql):
    for definition in _split_top_level(
            create_sql[create_sql.find('(') + 1:create_sql.rfind(')')]):
        name = _column_name(definition)
        if name in CHECK_COLUMNS and not _has_inline_check(definition):
            return False
    return True


def _object_sql(conn, kind, name):
    row = conn.execute(
        'SELECT sql FROM sqlite_master WHERE type = ? AND name = ?',
        (kind, name)).fetchone()
    return row[0] if row else None


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v304] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.isolation_level = None
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (TABLE,)).fetchone()
        if not row or not row[0]:
            print('[v304] FAIL: 缺表 %s' % TABLE)
            return False
        create_sql = row[0]
        if _is_inline_checked(create_sql):
            print('[v304] SKIP: %s 已是列内联 CHECK' % TABLE)
            return True

        rows_before = conn.execute('SELECT count(1) FROM %s' % TABLE).fetchone()[0]
        index_sqls = [r[0] for r in conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' "
            "AND tbl_name=? AND sql IS NOT NULL", (TABLE,))]
        view_sqls = [(r[0], r[1]) for r in conn.execute(
            "SELECT name, sql FROM sqlite_master "
            "WHERE type='view' AND sql IS NOT NULL")]
        dropped_names = {name for name, _sql in view_sqls} | {TABLE}
        trigger_defs = [
            (name, sql) for name, sql, tbl in conn.execute(
                "SELECT name, sql, tbl_name FROM sqlite_master "
                "WHERE type='trigger' AND sql IS NOT NULL")
            if tbl in dropped_names
            or re.search(r'\bdeliveries\b', sql, re.IGNORECASE)]

        print('[v304] 开始: %s 列内联 CHECK（视图 %d / 触发器 %d）'
              % (TABLE, len(view_sqls), len(trigger_defs)))
        # [FIX 2026-12-12] sqlite_master 中的建表语句表名可能带引号
        # （如 CREATE TABLE "deliveries"），直接用 str.replace 不命中，
        # 会以原名再建一次 → table "deliveries" already exists。
        new_ddl, renamed = re.subn(
            r'^(CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?)["`\[]?'
            + re.escape(TABLE) + r'["`\]]?',
            lambda matched: matched.group(1) + TABLE + '__new',
            _normalized_ddl(create_sql), count=1, flags=re.IGNORECASE)
        if not renamed:
            raise RuntimeError('无法改写 CREATE TABLE 语句: %s' % TABLE)

        conn.execute('PRAGMA foreign_keys=OFF')
        conn.execute('BEGIN')
        try:
            for name, _sql in view_sqls:
                conn.execute('DROP VIEW IF EXISTS %s' % name)
            for name, _sql in trigger_defs:
                conn.execute('DROP TRIGGER IF EXISTS %s' % name)
            conn.execute(new_ddl)
            columns = ', '.join(
                r[1] for r in conn.execute('PRAGMA table_info(%s)' % TABLE))
            conn.execute('INSERT INTO %s__new (%s) SELECT %s FROM %s'
                         % (TABLE, columns, columns, TABLE))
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
            for _name, sql in trigger_defs:
                conn.execute(sql)
            conn.execute('COMMIT')
        except Exception:
            conn.execute('ROLLBACK')
            raise
        finally:
            conn.execute('PRAGMA foreign_keys=ON')

        rows_after = conn.execute('SELECT count(1) FROM %s' % TABLE).fetchone()[0]
        if rows_before != rows_after:
            raise RuntimeError('重建行数不一致: %d -> %d' % (rows_before, rows_after))
        print('[v304] 完成（行数 %d）' % rows_after)
        return True
    except Exception as exc:  # noqa: BLE001
        print('[v304] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v304 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        create_sql = _object_sql(conn, 'table', TABLE)
        if not create_sql:
            print('[v304 verify] FAIL: 缺表 %s' % TABLE)
            return False
        if not _is_inline_checked(create_sql):
            print('[v304 verify] FAIL: 仍有列缺列内联 CHECK')
            return False
        for view in ('shipments', 'shipment_lines', 'receipts', 'receipt_lines'):
            if not _object_sql(conn, 'view', view):
                print('[v304 verify] FAIL: 视图 %s 缺失' % view)
                return False
        for trigger in ('shipments_ins', 'shipments_upd', 'shipments_del'):
            if not _object_sql(conn, 'trigger', trigger):
                print('[v304 verify] FAIL: 触发器 %s 缺失' % trigger)
                return False
        print('[v304 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    """语义等价重建，无数据可回滚。"""
    print('[v304 rollback] 无需回滚（列内联 CHECK 与原表级 CHECK 语义一致）')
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
