# -*- coding: utf-8 -*-
"""[v404 2026-11-29] 委外返工责任方（GAP-10 / R-OS-21）

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §19.3 / R-OS-21

范围:
  purchase_order_lines 新增 `rework_responsibility`（可空）：
  supplier 原供应商免费返工 / internal 我方责任 / customer 客户责任。
  仅返工工单（work_order.source_demand_type='rework'）的委外 PO 行填写，
  服务层缺省直接拒绝；非返工行保持 NULL。

幂等:
  已存在该列则 [SKIP]。

回滚:
  SQLite >= 3.35 使用 DROP COLUMN；更低版本需人工处理。
"""
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

MIGRATION_NAME = 'v404__po_line_rework_responsibility'

#: 平台字典播种（LINT-2：YAML enum_values 需有已注册枚举类型）
ENUM_DICT = ('rework_responsibility', '返工责任方',
             (('supplier', '供应商责任'), ('internal', '我方责任'),
              ('customer', '客户责任')))

#: (表, 列, 声明片段) —— 与 generated_schema.sql 一致
COLUMNS = (
    ('purchase_order_lines', 'rework_responsibility',
     "VARCHAR(20) CHECK (rework_responsibility IN "
     "('supplier', 'internal', 'customer'))"),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _table_exists(conn, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,)).fetchone() is not None


def _columns(conn, table: str):
    return {row[1] for row in conn.execute(
        'PRAGMA table_info("%s")' % table)}


def _ensure_enum_dictionary(conn) -> None:
    """注册返工责任方枚举（LINT-2 要求 YAML enum_values 有对应枚举类型）。"""
    if not (_table_exists(conn, 'enum_types')
            and _table_exists(conn, 'enum_values')):
        print('  - [SKIP] 缺枚举字典表')
        return
    type_id, type_name, values = ENUM_DICT
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    if conn.execute('SELECT id FROM enum_types WHERE id=?',
                    (type_id,)).fetchone():
        print('  - [SKIP] 枚举类型 %s 已存在' % type_id)
    else:
        conn.execute(
            "INSERT INTO enum_types (id, name, category, mutability, created_at) "
            "VALUES (?, ?, 'business', 'extensible', ?)",
            (type_id, type_name, now))
        print('  - [NEW] 枚举类型 %s' % type_id)
    for order, (code, name) in enumerate(values):
        exists = conn.execute(
            'SELECT id FROM enum_values WHERE enum_type_id=? AND code=?',
            (type_id, code)).fetchone()
        if exists:
            continue
        conn.execute(
            'INSERT INTO enum_values (enum_type_id, code, name, sort_order, '
            'is_active, created_at) VALUES (?, ?, ?, ?, 1, ?)',
            (type_id, code, name, order, now))
        print('  - [NEW] %s.%s' % (type_id, code))


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v404] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v404] 开始: 委外返工责任方列')
        for table, column, ddl in COLUMNS:
            if not _table_exists(conn, table):
                print('  - [WARN] 缺表 %s，跳过 %s' % (table, column))
                continue
            if column in _columns(conn, table):
                print('  - [SKIP] %s.%s 已存在' % (table, column))
                continue
            conn.execute('ALTER TABLE "%s" ADD COLUMN "%s" %s'
                         % (table, column, ddl))
            print('  - [ADD] %s.%s' % (table, column))
        _ensure_enum_dictionary(conn)
        conn.commit()
        print('[v404] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v404] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v404 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        missing = []
        for table, column, _ddl in COLUMNS:
            if not _table_exists(conn, table):
                continue
            if column not in _columns(conn, table):
                missing.append('%s.%s' % (table, column))
        if missing:
            print('[v404 verify] FAIL: 缺列 %s' % missing)
            return False
        print('[v404 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v404 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if sqlite3.sqlite_version_info < (3, 35, 0):
            print('[v404 rollback] SQLite < 3.35 不支持 DROP COLUMN，需人工处理')
            return False
        for table, column, _ddl in reversed(COLUMNS):
            if not _table_exists(conn, table):
                continue
            if column in _columns(conn, table):
                conn.execute('ALTER TABLE "%s" DROP COLUMN "%s"'
                             % (table, column))
                print('  - [DROP] %s.%s' % (table, column))
        conn.commit()
        print('[v404 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v404 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()