# -*- coding: utf-8 -*-
"""v522：工单成本快照保修覆盖列 + 视图责任方口径（P1-c）。

依据 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md
  §3.4 G-T4-3（ServiceCoverageService 无生产调用点）与 §4.5 融合要点③
  （覆盖率接到成本结算 → 可计费金额）。

内容:
  ① `work_order_cost_snapshot` 增加责任方列：
     coverage_id / covered_labor_amount / covered_parts_amount /
     covered_actual_amount / billable_actual_amount；
     总成本 total_actual_amount 口径不变，覆盖只标责任方。
  ② 存量快照回填：covered_* = 0、billable = total（历史终算无覆盖依据，
     不猜测比例）。
  ③ 按声明重建 `work_order_cost` 视图，补 finalized_covered_amount /
     finalized_billable_amount 两列。

幂等: 列存在跳过、回填仅处理 NULL、视图一致跳过。
回滚: 视图可回 v521 定义；新增列可保留（可空，旧代码不读）。
"""
import sqlite3
import sys
from pathlib import Path

from meta.migrations._migration_schema import (
    has_table as _ms_has_table,
    table_columns as _ms_table_columns,
)

MIGRATION_NAME = 'v522__work_order_coverage'

VIEW_OBJECT_ID = 'work_order_cost'
VIEW_NAME = 'work_order_cost'
SNAPSHOT_TABLE = 'work_order_cost_snapshot'

#: 责任方列（列名, sqlite 类型）
COVERAGE_COLUMNS = (
    ('coverage_id', 'INTEGER'),
    ('covered_labor_amount', 'NUMERIC(18,4) DEFAULT 0'),
    ('covered_parts_amount', 'NUMERIC(18,4) DEFAULT 0'),
    ('covered_actual_amount', 'NUMERIC(18,4) DEFAULT 0'),
    ('billable_actual_amount', 'NUMERIC(18,4)'),
)


def _bootstrap() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _view_sql() -> str:
    """从声明生成 CREATE VIEW（不手抄 SQL）。"""
    _bootstrap()
    from meta.core.schema_generator import SchemaGenerator
    from meta.tools.sync_schema import get_all_meta_objects
    for obj in get_all_meta_objects():
        if getattr(obj, 'id', None) == VIEW_OBJECT_ID:
            return SchemaGenerator('sqlite').generate_create_table(obj).replace(
                "datetime('now')", 'CURRENT_TIMESTAMP')
    raise RuntimeError('声明缺对象: %s' % VIEW_OBJECT_ID)


def _normalize(sql: str) -> str:
    return ' '.join(sql.replace('IF NOT EXISTS', '').split()).strip()


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return _ms_has_table(conn, name)


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return column in set(_ms_table_columns(conn, table))


def _current_view_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (VIEW_NAME,)).fetchone()
    return row[0] if row and row[0] else ''


def _add_columns(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, SNAPSHOT_TABLE):
        print('  - [SKIP] %s 不存在（先跑建表）' % SNAPSHOT_TABLE)
        return 0
    added = 0
    for column, ddl_type in COVERAGE_COLUMNS:
        if _has_column(conn, SNAPSHOT_TABLE, column):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (SNAPSHOT_TABLE, column, ddl_type))
        added += 1
    return added


def _backfill(conn: sqlite3.Connection) -> int:
    """存量快照：无覆盖依据 → 覆盖 0、可计费 = 合计（只处理 NULL）。"""
    if not (_has_table(conn, SNAPSHOT_TABLE)
            and _has_column(conn, SNAPSHOT_TABLE, 'billable_actual_amount')):
        return 0
    cursor = conn.execute(
        "UPDATE %s SET "
        "  covered_labor_amount = COALESCE(covered_labor_amount, 0), "
        "  covered_parts_amount = COALESCE(covered_parts_amount, 0), "
        "  covered_actual_amount = COALESCE(covered_actual_amount, 0), "
        "  billable_actual_amount = COALESCE(billable_actual_amount, "
        "                                    total_actual_amount, 0) "
        "WHERE billable_actual_amount IS NULL" % SNAPSHOT_TABLE)
    return cursor.rowcount or 0


def _replace_view(conn: sqlite3.Connection, create_sql: str) -> bool:
    current = _current_view_sql(conn)
    if current and _normalize(current) == _normalize(create_sql):
        return False
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    conn.execute(create_sql)
    return True


def migrate_conn(conn: sqlite3.Connection) -> bool:
    print('[v522] 开始: 快照保修覆盖列 + 视图责任方口径')
    create_sql = _view_sql()
    added = _add_columns(conn)
    print('  - %s 新增列: %d' % (SNAPSHOT_TABLE, added))
    backfilled = _backfill(conn)
    print('  - 存量快照回填: %d 行' % backfilled)

    if _replace_view(conn, create_sql):
        print('  - [REBUILD] 视图 %s' % VIEW_NAME)
    else:
        print('  - [SKIP] 视图 %s 已是最新' % VIEW_NAME)
    conn.commit()
    print('[v522] 完成')
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    """执行迁移；返回是否成功。skip_backup 保留签名兼容 MigrationRunner。"""
    path = Path(db_path)
    if not path.exists():
        print('[v522] DB 不存在: %s' % path)
        return False
    try:
        _view_sql()
    except Exception as exc:  # noqa: BLE001
        print('[v522] 生成视图 SQL 失败: %s' % exc)
        return False

    conn = sqlite3.connect(str(path), timeout=60)
    try:
        return migrate_conn(conn)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify_conn(conn: sqlite3.Connection) -> bool:
    problems = []
    for column, _ddl_type in COVERAGE_COLUMNS:
        if not _has_column(conn, SNAPSHOT_TABLE, column):
            problems.append('%s.%s 缺失' % (SNAPSHOT_TABLE, column))
    view_sql = _current_view_sql(conn)
    if 'finalized_billable_amount' not in view_sql:
        problems.append('work_order_cost 视图未暴露可计费金额')
    if problems:
        print('[v522 verify] FAIL: %s' % '; '.join(problems))
        return False
    print('[v522 verify] OK')
    return True


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v522 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        return verify_conn(conn)
    finally:
        conn.close()