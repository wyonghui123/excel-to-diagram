# -*- coding: utf-8 -*-
"""v585 —— 审批策略三表纳入租户隔离（tenant_id + 唯一键按租户）

依据:
  meta/core/tenancy.py（LEGACY_TENANT_TABLES 新增 approval_policies /
  approval_policy_conditions / approval_policy_steps）
  meta/migrations/v453__tenant_retrofit_late_tables.py（加列口径）
  meta/migrations/v178__approval_rule_model.py（建表；code 为全局 UNIQUE，
  需改为 (tenant_id, code)，否则多租户无法各自配置同 code 策略）

做什么:
  1. 三表缺 tenant_id 时 ALTER TABLE ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT 1；
  2. approval_policies 内联 UNIQUE(code) 无法 DROP，重建表去掉 UNIQUE，
     再建 uidx_approval_policy_code(tenant_id, code)；
  3. 每表补 idx_<table>_tenant。

幂等: 先探测列 / 索引 / 建表 SQL，重复执行打印 [SKIP]。
回滚: 加列与唯一键调整不做物理回滚；恢复迁移前备份。
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from meta.core.tenancy import DEFAULT_TENANT_ID

POLICY_TABLE = 'approval_policies'
CONDITION_TABLE = 'approval_policy_conditions'
STEP_TABLE = 'approval_policy_steps'
TABLES = (POLICY_TABLE, CONDITION_TABLE, STEP_TABLE)
REQUIRES_TABLES = TABLES


def prerequisites() -> list:
    """[B15] 依赖 v178 建表；表本体存在性由 requires_tables() 二次校验。"""
    return ['v178__approval_rule_model.py']


def requires_tables() -> list:
    return list(TABLES)


def _quote(name: str) -> str:
    return '"{0}"'.format(name.replace('"', '""'))


def _physical_tables(conn: sqlite3.Connection) -> set:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {row[0] for row in rows}


def _columns(conn: sqlite3.Connection, table: str) -> list:
    return [row[1] for row in conn.execute(
        'PRAGMA table_info({0})'.format(_quote(table)))]


def _table_sql(conn: sqlite3.Connection, table: str) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone()
    return row[0] if row and row[0] else ''


def _ensure_tenant_column(conn: sqlite3.Connection, table: str) -> bool:
    if 'tenant_id' in _columns(conn, table):
        return False
    conn.execute(
        'ALTER TABLE {0} ADD COLUMN tenant_id INTEGER NOT NULL DEFAULT {1}'
        .format(_quote(table), DEFAULT_TENANT_ID))
    print('[v585] [COLUMN] {0}.tenant_id'.format(table))
    return True


def _ensure_tenant_index(conn: sqlite3.Connection, table: str) -> None:
    index_name = 'idx_{0}_tenant'.format(table)
    conn.execute(
        'CREATE INDEX IF NOT EXISTS {0} ON {1}(tenant_id)'.format(
            _quote(index_name), _quote(table)))


def _rebuild_policy_remove_unique(conn: sqlite3.Connection) -> bool:
    """去掉 approval_policies 内联 UNIQUE(code)（含表级），以便按租户唯一。"""
    sql = _table_sql(conn, POLICY_TABLE)
    if not sql or not re.search(r'\bUNIQUE\b', sql, re.IGNORECASE):
        print('[v585] [SKIP] approval_policies 无内联 UNIQUE')
        return False

    tmp_table = POLICY_TABLE + '__v585_new'
    conn.execute('DROP TABLE IF EXISTS {0}'.format(_quote(tmp_table)))

    new_sql = re.sub(r'\bUNIQUE\b', '', sql, flags=re.IGNORECASE)
    new_sql = re.sub(
        r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
        r'(?:"?{0}"?|`?{0}`?|\[?{0}\]?)'.format(POLICY_TABLE),
        'CREATE TABLE {0}'.format(_quote(tmp_table)),
        new_sql, count=1, flags=re.IGNORECASE)
    body = new_sql.rstrip()
    assert body.endswith(')'), 'approval_policies DDL 异常: %s' % body
    body = body[:-1].rstrip()
    if 'tenant_id' not in _columns(conn, POLICY_TABLE):
        body += ', tenant_id INTEGER NOT NULL DEFAULT {0}'.format(
            DEFAULT_TENANT_ID)
    new_sql = body + '\n)'
    conn.execute(new_sql)

    columns = _columns(conn, POLICY_TABLE)
    col_sql = ', '.join(_quote(c) for c in columns)
    conn.execute(
        'INSERT INTO {new} ({cols}) SELECT {cols} FROM {old}'.format(
            new=_quote(tmp_table), cols=col_sql, old=_quote(POLICY_TABLE)))
    conn.execute('DROP TABLE {0}'.format(_quote(POLICY_TABLE)))
    conn.execute(
        'ALTER TABLE {new} RENAME TO {old}'.format(
            new=_quote(tmp_table), old=_quote(POLICY_TABLE)))
    print('[v585] [REBUILD] approval_policies 去除全局 UNIQUE(code)')
    return True


def _ensure_policy_indexes(conn: sqlite3.Connection) -> None:
    conn.execute('DROP INDEX IF EXISTS uidx_approval_policy_code')
    conn.execute(
        'CREATE UNIQUE INDEX IF NOT EXISTS uidx_approval_policy_code '
        'ON approval_policies(tenant_id, code)')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_approval_policy_scope '
        'ON approval_policies(scope_bo, trigger_action, status)')
    conn.execute(
        'CREATE INDEX IF NOT EXISTS idx_approval_policy_effective '
        'ON approval_policies(effective_from, effective_to)')


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    if not db_path.exists():
        print('[v585] DB 不存在: {0}'.format(db_path))
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        conn.execute('PRAGMA foreign_keys=OFF')
        existing = _physical_tables(conn)
        changed = 0
        for table in TABLES:
            if table not in existing:
                print('[v585] [SKIP] {0} 表不存在'.format(table))
                continue
            if _ensure_tenant_column(conn, table):
                changed += 1
            _ensure_tenant_index(conn, table)
        if POLICY_TABLE in existing:
            if _rebuild_policy_remove_unique(conn):
                changed += 1
            _ensure_policy_indexes(conn)
        conn.commit()
        print('[v585] 完成：变更 {0} 项'.format(changed))
        return True
    except Exception as e:
        conn.rollback()
        print('[v585] 失败: {0}'.format(e))
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    if not db_path.exists():
        print('[v585 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        existing = _physical_tables(conn)
        for table in TABLES:
            if table not in existing:
                continue
            if 'tenant_id' not in _columns(conn, table):
                print('[v585 verify] FAIL: {0} 缺 tenant_id'.format(table))
                return False
        if POLICY_TABLE in existing:
            sql = _table_sql(conn, POLICY_TABLE)
            if re.search(r'\bUNIQUE\b', sql, re.IGNORECASE):
                print('[v585 verify] FAIL: approval_policies 仍含内联 UNIQUE')
                return False
            indexes = conn.execute(
                'PRAGMA index_list({0})'.format(_quote(POLICY_TABLE))).fetchall()
            ok = False
            for row in indexes:
                name, unique = row[1], row[2]
                if not unique:
                    continue
                cols = [r[2] for r in conn.execute(
                    'PRAGMA index_info({0})'.format(_quote(name)))]
                if set(cols) == {'tenant_id', 'code'}:
                    ok = True
                    break
            if not ok:
                print('[v585 verify] FAIL: approval_policies 缺 (tenant_id, code) 唯一索引')
                return False
        print('[v585 verify] PASS')
        return True
    finally:
        conn.close()
