# -*- coding: utf-8 -*-
"""[v429 2026-12-02] 销售订单审批状态（商品域）

依据:
  docs/specs/spec-cpq-reference-2026-12-01.md §17.4 T6（订单侧审批闭环）

范围:
  sales_orders:
    approval_status   审批状态缓存（事实源 tasks(type=approval)），五态
    reject_reason     审批驳回原因（只读缓存）
  control_parameter_defs:
    so_line_discount_threshold   订单行折扣审批阈值（%），默认 0 = 有折扣即需审批

幂等:
  PRAGMA table_info 判断列是否存在，缺列才 ADD COLUMN；参数按 code 先查后插。

回滚:
  删除新增列（SQLite >= 3.35）与参数定义；不支持 DROP COLUMN 时打印警告。
"""

import sqlite3
from pathlib import Path

MIGRATION_NAME = 'v429__sales_order_approval'

TABLE = 'sales_orders'
PARAM_TABLE = 'control_parameter_defs'
PARAM_CODE = 'so_line_discount_threshold'

#: (column, ddl)
COLUMNS = [
    ('approval_status',
     "VARCHAR(20) NOT NULL DEFAULT 'not_required' "
     "CHECK (approval_status IN ('not_required', 'pending', 'approved', "
     "'rejected', 'withdrawn'))"),
    ('reject_reason', 'TEXT'),
]


def _connect(db_path):
    return sqlite3.connect(str(db_path))


def _table_exists(conn, table):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table]).fetchone()
    return row is not None


def _columns(conn, table):
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table).fetchall()}


def _do_columns(conn):
    if not _table_exists(conn, TABLE):
        raise RuntimeError('缺少表 %s' % TABLE)
    existing = _columns(conn, TABLE)
    for column, ddl in COLUMNS:
        if column in existing:
            print('[v429] SKIP: %s.%s 已存在' % (TABLE, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (TABLE, column, ddl))
        print('[v429] CREATE: %s.%s' % (TABLE, column))


def _do_param(conn):
    if not _table_exists(conn, PARAM_TABLE):
        raise RuntimeError('缺少表 %s' % PARAM_TABLE)
    row = conn.execute('SELECT id FROM %s WHERE code = ?' % PARAM_TABLE,
                       [PARAM_CODE]).fetchone()
    if row:
        conn.execute(
            'UPDATE %s SET name = ?, domain = ?, value_type = ?, target_bo = ?, '
            'default_value = ?, status = ?, description = ? WHERE id = ?' % PARAM_TABLE,
            ['订单行折扣审批阈值', 'sales', 'decimal', 'sales_order', '0',
             'active', '行折扣率或改价标记触发审批的阈值（%）；0 = 有折扣/改价即需审批',
             row[0]])
        print('[v429] SKIP: 参数 %s 已存在（已对齐定义）' % PARAM_CODE)
        return
    conn.execute(
        'INSERT INTO %s (code, name, domain, value_type, target_bo, '
        'default_value, status, description, created_at) '
        "VALUES (?, ?, 'sales', 'decimal', 'sales_order', '0', 'active', ?, datetime('now'))"
        % PARAM_TABLE,
        [PARAM_CODE, '订单行折扣审批阈值',
         '行折扣率或改价标记触发审批的阈值（%）；0 = 有折扣/改价即需审批'])
    print('[v429] CREATE: 参数 %s' % PARAM_CODE)


def migrate(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    print('[v429] 开始: 销售订单审批状态')
    conn = _connect(db_path)
    try:
        _do_columns(conn)
        _do_param(conn)
        conn.commit()
        print('[v429] 完成: 销售订单审批状态')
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
        problems = []
        if not _table_exists(conn, TABLE):
            problems.append('缺少表 %s' % TABLE)
        else:
            existing = _columns(conn, TABLE)
            for column, _ddl in COLUMNS:
                if column not in existing:
                    problems.append('缺少列 %s.%s' % (TABLE, column))
        if _table_exists(conn, PARAM_TABLE):
            row = conn.execute(
                'SELECT domain, target_bo, status FROM %s WHERE code = ?' % PARAM_TABLE,
                [PARAM_CODE]).fetchone()
            if not row:
                problems.append('缺参数 %s' % PARAM_CODE)
            elif row[0] != 'sales' or row[1] != 'sales_order' or row[2] != 'active':
                problems.append('参数 %s 维度/状态不符' % PARAM_CODE)
        else:
            problems.append('缺少表 %s' % PARAM_TABLE)
        for problem in problems:
            print('[v429 verify] FAIL: %s' % problem)
        if problems:
            return False
        print('[v429 verify] OK: 列 / 参数均通过')
        return True
    finally:
        conn.close()


def rollback(db_path: Path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    conn = _connect(db_path)
    try:
        if sqlite3.sqlite_version_info >= (3, 35, 0):
            if _table_exists(conn, TABLE):
                existing = _columns(conn, TABLE)
                for column, _ddl in COLUMNS:
                    if column in existing:
                        conn.execute('ALTER TABLE %s DROP COLUMN %s' % (TABLE, column))
        else:
            print('[v429] WARN: SQLite < 3.35 不支持 DROP COLUMN，保留新增列')
        if _table_exists(conn, PARAM_TABLE):
            conn.execute('DELETE FROM %s WHERE code = ?' % PARAM_TABLE, [PARAM_CODE])
        conn.commit()
        print('[v429] 回滚完成')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()