"""v481 — OMS 异步建行 / 拆行编排（幂等键 + 编排水位）

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §2.7.9.5 C4（建行幂等 / 编排水位）与 §9.2 T15

范围（仅元数据 + 索引，服务层在 sales_order_fulfillment_service.py）:
  · fulfillment_order_lines + decision_key / decided_at
                          + 部分唯一索引 uidx_fulfillment_order_line_decision
  · sales_order_schedules  + orchestration_started_at
  无新枚举值。

幂等:
  · 加列前查 PRAGMA table_info；已存在跳过
  · 索引 IF NOT EXISTS

回滚:
  删除索引，尽力删除新增列（SQLite >= 3.35）。
"""
import sqlite3
from pathlib import Path

FULFILLMENT_ORDER_LINE_COLUMNS = (
    ('decision_key', 'VARCHAR(120)'),
    ('decided_at', 'DATETIME'),
)

SALES_ORDER_SCHEDULE_COLUMNS = (
    ('orchestration_started_at', 'DATETIME'),
)

NEW_INDEXES = (
    # 建行幂等：同一计划行的同一决策只允许落一次（空值不入唯一键）
    ('uidx_fulfillment_order_line_decision', 'fulfillment_order_lines',
     ('tenant_id', 'schedule_line_id', 'decision_key'),
     'schedule_line_id IS NOT NULL AND decision_key IS NOT NULL'),
)


def _table_exists(conn, name: str) -> bool:
    return conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn, table: str) -> set:
    return {row[1] for row in conn.execute('PRAGMA table_info(%s)' % table)}


def _add_columns(conn, table: str, columns) -> None:
    if not _table_exists(conn, table):
        print('  - %s 不存在, 跳过加列' % table)
        return
    have = _columns(conn, table)
    for column, ddl in columns:
        if column in have:
            print('  - [SKIP] %s.%s 已存在' % (table, column))
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (table, column, ddl))
        print('  - [NEW] %s.%s' % (table, column))


def _drop_columns(conn, table: str, columns) -> None:
    if not _table_exists(conn, table):
        return
    have = _columns(conn, table)
    for column, _ddl in columns:
        if column not in have:
            continue
        try:
            conn.execute('ALTER TABLE %s DROP COLUMN %s' % (table, column))
            print('  - [DROP] %s.%s' % (table, column))
        except sqlite3.OperationalError as exc:
            print('  ! 无法删除 %s.%s（%s），保留' % (table, column, exc))


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v481] DB 不存在: %s' % db_path)
        return False

    print('[v481] 开始: OMS 异步建行 / 拆行编排（幂等键 + 编排水位）')
    conn = sqlite3.connect(str(db_path))
    try:
        _add_columns(conn, 'fulfillment_order_lines', FULFILLMENT_ORDER_LINE_COLUMNS)
        _add_columns(conn, 'sales_order_schedules', SALES_ORDER_SCHEDULE_COLUMNS)
        for name, table, columns, condition in NEW_INDEXES:
            have = _columns(conn, table) if _table_exists(conn, table) else set()
            if not have:
                print('  - %s 不存在, 跳过索引 %s' % (table, name))
                continue
            usable = [c for c in columns if c in have]
            conn.execute(
                'CREATE UNIQUE INDEX IF NOT EXISTS %s ON %s(%s) WHERE %s'
                % (name, table, ', '.join(usable), condition))
        print('  = [INDEX] 已确保 %d 条索引存在' % len(NEW_INDEXES))
        conn.commit()
        print('[v481] 迁移提交完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v481] migrate 失败: %s' % exc)
        raise
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v481 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        problems = []
        for table, columns in (
                ('fulfillment_order_lines', FULFILLMENT_ORDER_LINE_COLUMNS),
                ('sales_order_schedules', SALES_ORDER_SCHEDULE_COLUMNS)):
            if not _table_exists(conn, table):
                problems.append('缺表 %s' % table)
                continue
            have = _columns(conn, table)
            problems.extend('缺列 %s.%s' % (table, col)
                            for col, _ddl in columns if col not in have)
        if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' "
                "AND name='uidx_fulfillment_order_line_decision'").fetchone():
            problems.append('缺索引 uidx_fulfillment_order_line_decision')
        if problems:
            print('[v481 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v481 verify] OK: 3 张增量列 + 1 条幂等索引已就位')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v481 rollback] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(db_path))
    try:
        for index in ('uidx_fulfillment_order_line_decision',):
            conn.execute('DROP INDEX IF EXISTS %s' % index)
        _drop_columns(conn, 'sales_order_schedules', SALES_ORDER_SCHEDULE_COLUMNS)
        _drop_columns(conn, 'fulfillment_order_lines', FULFILLMENT_ORDER_LINE_COLUMNS)
        conn.commit()
        print('[v481 rollback] 完成')
        return True
    except Exception as exc:
        conn.rollback()
        print('[v481 rollback] 失败: %s' % exc)
        raise
    finally:
        conn.close()