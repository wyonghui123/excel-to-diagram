# -*- coding: utf-8 -*-
"""[v302 2026-11-18] 销售报价 P2 字段与备选行种子

依据 docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §12 P2:
  · `order_probability`（AWAHR，0-100，抬头赢单概率）
  · 行级拒绝原因（ABGRU，`sales_quotation_lines.reject_reason`）
  · 备选行 `SQL_ALT`（line_category=material，delivery_relevant=1，
    配合 `parent_line_id`；默认不转单）

幂等:
  PRAGMA table_info 先查后加；类型种子先查后用（新库由 v298 已建时直接跳过）。

回滚:
  SQLite 旧版本不支持 DROP COLUMN，列保留 stub；SQL_ALT 类型行保留（可能已被引用）。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v302__sales_quotation_p2_fields'

COLUMNS = (
    ('sales_quotations', 'order_probability', 'INTEGER'),
    ('sales_quotation_lines', 'reject_reason', 'TEXT'),
)

ALT_TYPE = (
    'SQL_ALT', '备选行', 'sales_quotation', 'line', 'material', 1,
    '备选行：挂 parent_line_id，默认不转订单',
)


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _table_exists(conn, table):
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _do_columns(conn):
    for table, column, ddl in COLUMNS:
        columns = _columns(conn, table)
        if not columns:
            raise RuntimeError('缺少表 %s' % table)
        if column in columns:
            print('[v302] SKIP: 列 %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
        print('[v302] CREATE: 列 %s.%s' % (table, column))


def _do_alt_type(conn):
    if not _table_exists(conn, 'type_definitions'):
        print('[v302] SKIP: 表 type_definitions 不存在')
        return
    code, name, scope_bo, level, category, delivery, desc = ALT_TYPE
    row = conn.execute(
        'SELECT id FROM type_definitions WHERE scope_bo=? AND level=? AND code=?',
        (scope_bo, level, code)).fetchone()
    if row:
        print('[v302] SKIP: 类型 %s/%s 已存在 (id=%s)' % (scope_bo, code, row[0]))
        return
    conn.execute(
        'INSERT INTO type_definitions '
        '(code, name, scope_bo, level, line_category, delivery_relevant, '
        ' status, description, created_at) '
        "VALUES (?, ?, ?, ?, ?, ?, 'active', ?, datetime('now'))",
        (code, name, scope_bo, level, category, delivery, desc))
    print('[v302] CREATE: 类型 %s/%s' % (scope_bo, code))


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v302] 开始: 销售报价 P2 字段与备选行种子')
    conn = _connect(db_path)
    try:
        _do_columns(conn)
        _do_alt_type(conn)
        conn.commit()
        print('[v302] 迁移提交完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify(db_path: Path) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        ok = True
        for table, column, _ddl in COLUMNS:
            if column not in _columns(conn, table):
                print('[v302 verify] FAIL: 缺列 %s.%s' % (table, column))
                ok = False
        if _table_exists(conn, 'type_definitions'):
            row = conn.execute(
                'SELECT status FROM type_definitions WHERE scope_bo=? AND '
                'level=? AND code=?', ('sales_quotation', 'line', 'SQL_ALT')
            ).fetchone()
            if not row:
                print('[v302 verify] FAIL: 缺行类型 SQL_ALT')
                ok = False
            elif row[0] != 'active':
                print('[v302 verify] FAIL: 行类型 SQL_ALT 未启用')
                ok = False
        if ok:
            print('[v302 verify] OK')
        return ok
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    print('[v302] 回滚：保留新增列与 SQL_ALT（SQLite 禁止 DROP COLUMN / 类型可能已被引用）')
    return True
