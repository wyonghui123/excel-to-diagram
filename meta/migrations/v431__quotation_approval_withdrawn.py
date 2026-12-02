# -*- coding: utf-8 -*-
"""[v431 2026-12-02] 报价单审批状态补 withdrawn（商品域）

依据:
  docs/specs/spec-state-semantics-2026-11-17.md D-SU-18（撤回记在审批轴）
  meta/core/approval_flow.py WITHDRAW_HANDLERS（sales_quotation 默认
  approval_target='withdrawn'）

背景:
  sales_quotations.approval_status 的 CHECK 只有四态，而 CAP-07 撤回门面
  写 withdrawn 会被 CHECK 拒绝。YAML 已补第五态，本迁移在存量库上同步
  CHECK（SQLite 不支持原地改约束，需重建表）。

幂等:
  现有 CHECK 已含 'withdrawn' 时跳过；无 CHECK（精简测试库）同样跳过。

回滚:
  CHECK 属放宽（四态 ⊂ 五态）。仅当库中不存在 withdrawn 数据时回退为四态；
  存在撤回数据时保留五态，避免回滚后被历史数据反噬。
"""

import re
import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v431__quotation_approval_withdrawn'

TABLE = 'sales_quotations'
COLUMN = 'approval_status'
WITHDRAWN = 'withdrawn'

_CHECK_VALUES_RE = re.compile(
    r'{0}\s+IN\s*\(([^)]*)\)'.format(re.escape(COLUMN)), re.IGNORECASE)


def _table_exists(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _create_sql(conn, table):
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row[0] if row else None


def _rebuild_table(conn, table, new_sql):
    """用新 DDL 重建表：保留数据 / 索引 / 触发器（同 v421 手法）。"""
    tmp = '{0}__v431_new'.format(table)
    create = re.sub(
        r'^CREATE TABLE\s+(IF NOT EXISTS\s+)?["\'`]?{0}["\'`]?'.format(
            re.escape(table)),
        'CREATE TABLE "{0}"'.format(tmp), new_sql, count=1, flags=re.IGNORECASE)
    indexes = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? "
        "AND sql IS NOT NULL", (table,)).fetchall()]
    triggers = [row[0] for row in conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name=? "
        "AND sql IS NOT NULL", (table,)).fetchall()]
    columns = [row[1] for row in conn.execute(
        'PRAGMA table_info("{0}")'.format(table)).fetchall()]
    col_list = ', '.join('"{0}"'.format(name) for name in columns)

    conn.execute(create)
    conn.execute('INSERT INTO "{0}" ({1}) SELECT {1} FROM "{2}"'.format(
        tmp, col_list, table))
    conn.execute('DROP TABLE "{0}"'.format(table))
    # 历史库可能残留失效视图，RENAME 重解析会直接报错；legacy 模式只做改名
    conn.execute('PRAGMA legacy_alter_table = ON')
    try:
        conn.execute('ALTER TABLE "{0}" RENAME TO "{1}"'.format(tmp, table))
    finally:
        conn.execute('PRAGMA legacy_alter_table = OFF')
    for ddl in indexes + triggers:
        conn.execute(ddl)
    print('[v431] REBUILD: {0}.{1} 补 {2}'.format(
        table, COLUMN, WITHDRAWN))


def _with_withdrawn(sql):
    """返回 (新 DDL, 是否需变更)。"""
    match = _CHECK_VALUES_RE.search(sql or '')
    if not match:
        return sql, False
    values = match.group(1)
    if "'{0}'".format(WITHDRAWN) in values:
        return sql, False
    new_values = values.rstrip() + ", '{0}'".format(WITHDRAWN)
    return sql[:match.start(1)] + new_values + sql[match.end(1):], True


def _without_withdrawn(sql):
    """回滚用：从 CHECK 列表中移除 withdrawn。"""
    match = _CHECK_VALUES_RE.search(sql or '')
    if not match:
        return sql, False
    values = match.group(1)
    if "'{0}'".format(WITHDRAWN) not in values:
        return sql, False
    items = [item.strip() for item in values.split(',') if item.strip()]
    kept = [item for item in items if item != "'{0}'".format(WITHDRAWN)]
    new_values = ', '.join(kept)
    return sql[:match.start(1)] + new_values + sql[match.end(1):], True


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v431] 开始: 报价单审批状态补撤回')
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v431] SKIP: 缺少表 {0}'.format(TABLE))
            return True
        sql = _create_sql(conn, TABLE)
        new_sql, changed = _with_withdrawn(sql)
        if not changed:
            print('[v431] SKIP: {0}.{1} CHECK 已含 {2}'.format(
                TABLE, COLUMN, WITHDRAWN))
            return True
        previous_fk = conn.execute('PRAGMA foreign_keys').fetchone()[0]
        conn.execute('PRAGMA foreign_keys = OFF')
        try:
            _rebuild_table(conn, TABLE, new_sql)
            conn.commit()
        finally:
            conn.execute('PRAGMA foreign_keys = {0}'.format(int(previous_fk)))
        print('[v431] 完成: 报价单审批状态补撤回')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v431 verify] FAIL: 缺少表 {0}'.format(TABLE))
            return False
        sql = _create_sql(conn, TABLE) or ''
        match = _CHECK_VALUES_RE.search(sql)
        if not match or "'{0}'".format(WITHDRAWN) not in match.group(1):
            print('[v431 verify] FAIL: {0}.{1} 缺 {2}'.format(
                TABLE, COLUMN, WITHDRAWN))
            return False
        print('[v431 verify] OK: {0}.{1} 五态'.format(TABLE, COLUMN))
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        if not _table_exists(conn, TABLE):
            print('[v431 rollback] SKIP: 缺少表 {0}'.format(TABLE))
            return True
        used = conn.execute(
            'SELECT COUNT(*) FROM "{0}" WHERE {1} = ?'.format(TABLE, COLUMN),
            (WITHDRAWN,)).fetchone()[0]
        if used:
            print('[v431 rollback] WARN: 存在 {0} 条 {1} 数据，保留五态'.format(
                used, WITHDRAWN))
            return True
        sql = _create_sql(conn, TABLE)
        new_sql, changed = _without_withdrawn(sql)
        if not changed:
            print('[v431 rollback] SKIP: CHECK 不含 {0}'.format(WITHDRAWN))
            return True
        previous_fk = conn.execute('PRAGMA foreign_keys').fetchone()[0]
        conn.execute('PRAGMA foreign_keys = OFF')
        try:
            _rebuild_table(conn, TABLE, new_sql)
            conn.commit()
        finally:
            conn.execute('PRAGMA foreign_keys = {0}'.format(int(previous_fk)))
        print('[v431] 回滚完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()