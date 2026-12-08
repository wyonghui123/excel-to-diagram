# -*- coding: utf-8 -*-
"""[v473 2026-12-08] org_members 扩列：来源 / 生效区间 / 访问模式（Q11 M2-1a）

依据:
  docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M2-1a
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7

范围:
  · org_members 新增 source（derived / manual / exception，默认 manual）
  · 新增 source_assignment_id / effective_from / effective_to
  · 新增 access_mode（read / write，默认 write）
  · 唯一索引由 (user_id, org_id) 改为 (user_id, org_id, source)
    （租户表按平台口径自动前置 tenant_id）
  · 存量回填：source='manual'、access_mode='write'、effective_from=DATE(joined_at)

语义:
  · access_mode=read 的成员行只参与读范围，写作用域拦截器忽略；
  · effective_to 为空表示长期有效，到期由投影/巡检更新，不做读时 Python 过滤；
  · source_assignment_id 仅 source='derived' 时非空。

幂等:
  · 加列前查 PRAGMA table_info；已存在跳过；
  · CHECK 补齐走 rebuild_table_with_checks（值域一致时自动 no-op）；
  · 索引 DROP/CREATE 均 IF EXISTS / IF NOT EXISTS。

回滚:
  · 若存在同 (tenant, user, org) 多来源冲突行，直接拒绝（需先合并行），不改动 schema；
  · 否则按旧列形态重建表（彻底删掉 5 个新增列及其 CHECK），同一事务内
    恢复 (tenant_id, user_id, org_id) 原唯一索引与其余索引/触发器/依赖视图。
"""
import re
import sqlite3
import sys
from pathlib import Path

from meta.core.schema_generator import rebuild_table_with_checks

TABLE = 'org_members'
UNIQUE_INDEX = 'idx_org_member_unique'

#: 增量列（先加列；CHECK 由 rebuild_table_with_checks 补齐）
MEMBER_COLUMNS = (
    ('source', "VARCHAR(20) NOT NULL DEFAULT 'manual'"),
    ('source_assignment_id', 'INTEGER'),
    ('effective_from', 'DATETIME'),
    ('effective_to', 'DATETIME'),
    ('access_mode', "VARCHAR(20) NOT NULL DEFAULT 'write'"),
)

SOURCE_VALUES = ['derived', 'manual', 'exception']
ACCESS_MODE_VALUES = ['read', 'write']


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> set:
    if not _table_exists(conn, table):
        return set()
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()}


def _add_columns(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TABLE):
        print('  - %s 不存在, 跳过加列' % TABLE)
        return
    have = _columns(conn, TABLE)
    for column, ddl in MEMBER_COLUMNS:
        if column in have:
            print('  - [SKIP] %s.%s 已存在' % (TABLE, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, column, ddl))
        print('  - [NEW] %s.%s' % (TABLE, column))


def _backfill(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, TABLE):
        return
    have = _columns(conn, TABLE)
    updates = []
    if 'source' in have:
        updates.append("UPDATE org_members SET source='manual' WHERE source IS NULL")
    if 'access_mode' in have:
        updates.append("UPDATE org_members SET access_mode='write' "
                       "WHERE access_mode IS NULL")
    if 'effective_from' in have:
        updates.append("UPDATE org_members SET effective_from=DATE(joined_at) "
                       "WHERE effective_from IS NULL AND joined_at IS NOT NULL")
    for sql in updates:
        cur = conn.execute(sql)
        print('  - [BACKFILL] %s -> %d 行' % (sql.split('SET ')[1].split(' WHERE')[0], cur.rowcount))


def _rebuild_index(conn: sqlite3.Connection) -> None:
    """把唯一索引改为 (tenant_id, user_id, org_id, source)。"""
    if not _table_exists(conn, TABLE):
        return
    have = _columns(conn, TABLE)
    columns = (['tenant_id'] if 'tenant_id' in have else []) + ['user_id', 'org_id', 'source']
    conn.execute('DROP INDEX IF EXISTS %s' % UNIQUE_INDEX)
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(%s)'
                 % (UNIQUE_INDEX, TABLE, ', '.join(columns)))
    print('  - [INDEX] %s -> (%s)' % (UNIQUE_INDEX, ', '.join(columns)))


def migrate(db_path, skip_backup: bool = False) -> bool:
    """注意签名：migration_runner 以 `migrate(db_path, skip_backup=True)` 调用。"""
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v473] DB 不存在: %s' % db_path)
        return False

    print('[v473] 开始: org_members 来源 / 生效区间 / 访问模式')

    # 1) 增量加列 + 回填（需先提交，rebuild 使用独立 autocommit 连接）
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        _add_columns(conn)
        _backfill(conn)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        print('[v473] 加列/回填失败: %s' % exc)
        raise
    finally:
        conn.close()

    # 2) 补齐列级 CHECK（值域一致时 no-op）
    if rebuild_table_with_checks(
            str(db_path), TABLE,
            {'source': SOURCE_VALUES, 'access_mode': ACCESS_MODE_VALUES}):
        print('  - [REBUILD] org_members 已补 source / access_mode CHECK')

    # 3) 唯一索引切换到来源维度
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        _rebuild_index(conn)
        conn.commit()
        print('[v473] 迁移完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v473] 索引切换失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v473 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v473 verify] FAIL: 缺表 %s' % TABLE)
            return False
        have = _columns(conn, TABLE)
        missing = [col for col, _ddl in MEMBER_COLUMNS if col not in have]
        if missing:
            print('[v473 verify] FAIL: 缺列 %s' % missing)
            return False

        bad_source = conn.execute(
            "SELECT COUNT(*) FROM org_members WHERE source IS NULL "
            "OR source NOT IN ('derived','manual','exception')").fetchone()[0]
        bad_mode = conn.execute(
            "SELECT COUNT(*) FROM org_members WHERE access_mode IS NULL "
            "OR access_mode NOT IN ('read','write')").fetchone()[0]
        if bad_source or bad_mode:
            print('[v473 verify] FAIL: 非法 source=%d / access_mode=%d' % (bad_source, bad_mode))
            return False

        index_rows = conn.execute('PRAGMA index_list(org_members)').fetchall()
        unique_index = [row for row in index_rows if row[1] == UNIQUE_INDEX and row[2]]
        if not unique_index:
            print('[v473 verify] FAIL: 缺唯一索引 %s' % UNIQUE_INDEX)
            return False
        index_cols = {row[2] for row in conn.execute(
            'PRAGMA index_info(%s)' % UNIQUE_INDEX).fetchall()}
        if not {'user_id', 'org_id', 'source'}.issubset(index_cols):
            print('[v473 verify] FAIL: 索引列不含来源维度 %s' % sorted(index_cols))
            return False

        print('[v473 verify] PASS')
        return True
    finally:
        conn.close()


def _has_duplicate_members(conn: sqlite3.Connection) -> bool:
    """同 (tenant, user, org) 是否存在多来源行；存在则旧唯一键无法恢复。"""
    have = _columns(conn, TABLE)
    keys = (['tenant_id'] if 'tenant_id' in have else []) + ['user_id', 'org_id']
    row = conn.execute(
        'SELECT COUNT(*) FROM (SELECT 1 FROM %s GROUP BY %s HAVING COUNT(*) > 1)'
        % (TABLE, ', '.join(keys))).fetchone()
    return bool(row and row[0])


def _dependent_views(conn: sqlite3.Connection):
    """引用本表的视图（含链式依赖），DROP TABLE 前需先降后升。"""
    all_views = [(row[0], row[1]) for row in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='view' AND sql IS NOT NULL")]
    found, known = [], {TABLE}
    while True:
        wave = [(name, sql) for name, sql in all_views
                if name not in known and any(
                    re.search(r'\b%s\b' % re.escape(dep), sql, re.IGNORECASE)
                    for dep in known)]
        if not wave:
            return found
        found.extend(wave)
        known.update(name for name, _sql in wave)


def _legacy_column_defs(conn: sqlite3.Connection):
    """按 PRAGMA 还原新增列之前的列定义（保留主键/非空/默认值）。"""
    new_columns = {name for name, _ddl in MEMBER_COLUMNS}
    defs = []
    for _cid, name, ctype, notnull, dflt, pk in conn.execute(
            'PRAGMA table_info(%s)' % TABLE).fetchall():
        if name in new_columns:
            continue
        ddl = '"%s" %s' % (name, ctype or 'TEXT')
        if pk:
            ddl += ' PRIMARY KEY'
            if (ctype or '').upper() == 'INTEGER':
                ddl += ' AUTOINCREMENT'
        elif notnull:
            ddl += ' NOT NULL'
        if dflt is not None:
            ddl += ' DEFAULT %s' % dflt
        defs.append((name, ddl))
    return defs


def _rebuild_legacy_table(conn: sqlite3.Connection) -> None:
    """重建为旧列形态，并在同一事务内恢复旧唯一索引与其余索引/触发器/视图。"""
    legacy_defs = _legacy_column_defs(conn)
    legacy_names = [name for name, _ddl in legacy_defs]
    need_tenant = 'tenant_id' in legacy_names

    other_objects = [(name, sql) for name, sql in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type IN ('index','trigger') "
        "AND tbl_name=? AND sql IS NOT NULL", (TABLE,)) if name != UNIQUE_INDEX]
    views = _dependent_views(conn)

    conn.execute('PRAGMA foreign_keys=OFF')
    try:
        conn.execute('BEGIN')
        for name, _sql in views:
            conn.execute('DROP VIEW IF EXISTS "%s"' % name)
        conn.execute('CREATE TABLE %s__rollback (%s)'
                     % (TABLE, ', '.join(ddl for _name, ddl in legacy_defs)))
        conn.execute('INSERT INTO %s__rollback (%s) SELECT %s FROM %s'
                     % (TABLE, ', '.join(legacy_names), ', '.join(legacy_names), TABLE))
        conn.execute('DROP TABLE %s' % TABLE)
        conn.execute('ALTER TABLE %s__rollback RENAME TO %s' % (TABLE, TABLE))
        for _name, sql in other_objects:
            conn.execute(sql)
        conn.execute('CREATE UNIQUE INDEX %s ON %s(%s)'
                     % (UNIQUE_INDEX, TABLE,
                        ', '.join((['tenant_id'] if need_tenant else [])
                                  + ['user_id', 'org_id'])))
        for _name, sql in views:
            conn.execute(sql)
        conn.execute('COMMIT')
    except Exception:
        conn.execute('ROLLBACK')
        raise
    finally:
        conn.execute('PRAGMA foreign_keys=ON')
    print('  - [REBUILD] 已删除新增列并恢复旧索引 (%s)'
          % ', '.join((['tenant_id'] if need_tenant else []) + ['user_id', 'org_id']))


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v473 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.isolation_level = None  # 显式事务（DDL 与索引恢复需原子）
    try:
        if not _table_exists(conn, TABLE):
            print('[v473 rollback] SKIP: 缺表 %s' % TABLE)
            return True
        if _has_duplicate_members(conn):
            print('  ! 存在同 (tenant, user, org) 多来源行：请先合并后再回滚')
            return False
        _rebuild_legacy_table(conn)
        print('[v473 rollback] 完成')
        return True
    except Exception as exc:
        print('[v473 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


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
        sys.exit(0 if migrate(db, skip_backup=True) else 1)