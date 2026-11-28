# -*- coding: utf-8 -*-
"""[工序委外 2026-11-28] 存量库补列：事务层依赖的新增字段

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md §3.1–§3.7、§15.3
声明唯一真源: meta/schemas/*.yaml（列定义直接抄自 generated_schema.sql）

背景:
  P0 阶段只交付了 YAML 声明，存量库（meta/architecture.db）未补列，
  导致 `subcontract_service`（发料/耗用/退料）与 §17.8 成本视图在真实库
  无法执行（no such column）。本迁移按声明补齐本 spec 依赖的列。

范围（仅本 spec 新增列，不动其它 spec 的漂移列）:
  purchase_order_lines      subcontract_scope / work_order_operation_id
  work_order_operations     is_outside_processing / planned_subcontractor_party_id
                            / qty_subcontracted / qty_sent
  work_order_components     operation_seq / qty_consumed / over_issue_task_id
  inventory_issue_lines     to_location_id / work_order_operation_id
  delivery_lines            work_order_operation_id / defect_type
  locations                 party_id
  vendor_accounts           default_outsourcing_location_id
  work_definition_operations is_outside_processing / default_subcontractor_party_id

幂等: 列已存在则 [SKIP]；表不存在则 [WARN] 跳过。
回滚: SQLite >= 3.35 时逐列 DROP（视图 work_order_cost 依赖
  purchase_order_lines.work_order_operation_id，须先回滚 v399）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v398__subcontract_schema_columns'

#: (表, 列, 声明片段) —— 与 generated_schema.sql 一致
COLUMNS = (
    ('purchase_order_lines', 'subcontract_scope',
     "VARCHAR(20) CHECK (subcontract_scope IN ('whole_order', 'operation'))"),
    ('purchase_order_lines', 'work_order_operation_id', 'INTEGER'),
    ('work_order_operations', 'is_outside_processing',
     'INTEGER NOT NULL DEFAULT 0'),
    ('work_order_operations', 'planned_subcontractor_party_id', 'INTEGER'),
    ('work_order_operations', 'qty_subcontracted',
     'REAL NOT NULL DEFAULT 0'),
    ('work_order_operations', 'qty_sent', 'REAL NOT NULL DEFAULT 0'),
    ('work_order_components', 'operation_seq', 'INTEGER'),
    ('work_order_components', 'qty_consumed', 'REAL NOT NULL DEFAULT 0'),
    ('work_order_components', 'over_issue_task_id', 'VARCHAR(64)'),
    ('inventory_issue_lines', 'to_location_id', 'INTEGER'),
    ('inventory_issue_lines', 'work_order_operation_id', 'INTEGER'),
    ('delivery_lines', 'work_order_operation_id', 'INTEGER'),
    ('delivery_lines', 'defect_type',
     "VARCHAR(20) NOT NULL DEFAULT 'good' "
     "CHECK (defect_type IN ('good', 'process_defect', 'material_defect'))"),
    ('locations', 'party_id', 'INTEGER'),
    ('vendor_accounts', 'default_outsourcing_location_id', 'INTEGER'),
    ('work_definition_operations', 'is_outside_processing',
     'INTEGER NOT NULL DEFAULT 0'),
    ('work_definition_operations', 'default_subcontractor_party_id',
     'INTEGER'),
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


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v398] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v398] 开始: 工序委外新增列')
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
        conn.commit()
        print('[v398] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v398] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v398 verify] FAIL: DB 不存在')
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
            print('[v398 verify] FAIL: 缺列 %s' % missing)
            print('[v398 verify] FAIL')
            return False
        print('[v398 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v398 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if sqlite3.sqlite_version_info < (3, 35, 0):
            print('[v398 rollback] SQLite < 3.35 不支持 DROP COLUMN，需人工处理')
            return False
        for table, column, _ddl in reversed(COLUMNS):
            if not _table_exists(conn, table):
                continue
            if column in _columns(conn, table):
                conn.execute('ALTER TABLE "%s" DROP COLUMN "%s"'
                             % (table, column))
                print('  - [DROP] %s.%s' % (table, column))
        conn.commit()
        print('[v398 rollback] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v398 rollback] 失败: %s' % exc)
        return False
    finally:
        conn.close()


downgrade = rollback


if __name__ == '__main__':
    _bootstrap()
    from meta.core.db_path import get_meta_db_path

    db = Path(sys.argv[1]) if len(sys.argv) > 1 and not sys.argv[1].startswith('-') \
        else Path(get_meta_db_path())
    print('DB: %s' % db)
    if '--verify' in sys.argv:
        sys.exit(0 if verify(db) else 1)
    if '--rollback' in sys.argv:
        sys.exit(0 if rollback(db) else 1)
    if not migrate(db):
        sys.exit(1)
    sys.exit(0 if verify(db) else 1)
