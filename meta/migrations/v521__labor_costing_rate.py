# -*- coding: utf-8 -*-
"""v521：工时计价列 + 工单成本视图人工口径切换。

依据 docs/specs/research-mto-fulfillment-fusion-2026-12-11.md
  §4.5 T4 硬伤 H-T4-2（labor_actual_amount 恒 0）与 §P1 第 6 条。

内容:
  ① `time_entries` 增加计价列：rate_id / rate_amount / ot_multiplier / cost_amount
     （空 = 未计价；不写 0 冒充零成本）。
  ② 按声明重建 `work_order_cost` 视图：人工实际 = SUM(cost_amount)，
     total_actual_amount 计入人工（原口径只有物料 + 外协，劳务零成本）。
  ③ 索引 idx_time_entry_rate（按费率行归集成本）。

口径说明:
  · 本迁移不回填历史工时成本：历史行没有费率依据，回填即为伪造。
  · 视图重建幂等；重复执行只做 SKIP。
"""
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v521__labor_costing_rate'

VIEW_OBJECT_ID = 'work_order_cost'
VIEW_NAME = 'work_order_cost'
TIME_ENTRY_TABLE = 'time_entries'

#: 工时计价列（列名, sqlite 类型）
COSTING_COLUMNS = (
    ('rate_id', 'INTEGER'),
    ('rate_amount', 'NUMERIC(18,4)'),
    ('ot_multiplier', 'NUMERIC(8,4)'),
    ('cost_amount', 'NUMERIC(18,4)'),
)
INDEX_NAME = 'idx_time_entry_rate'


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
            return SchemaGenerator('sqlite').generate_create_table(obj)
    raise RuntimeError('声明缺对象: %s' % VIEW_OBJECT_ID)


def _normalize(sql: str) -> str:
    return ' '.join(sql.replace('IF NOT EXISTS', '').split()).strip()


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        [name]).fetchone())


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column
               for row in conn.execute('PRAGMA table_info(%s)' % table))


def _current_view_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (VIEW_NAME,)).fetchone()
    return row[0] if row and row[0] else ''


def _add_columns(conn: sqlite3.Connection) -> int:
    if not _has_table(conn, TIME_ENTRY_TABLE):
        print('  - [SKIP] %s 不存在（先跑建表）' % TIME_ENTRY_TABLE)
        return 0
    added = 0
    for column, ddl_type in COSTING_COLUMNS:
        if _has_column(conn, TIME_ENTRY_TABLE, column):
            continue
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s'
                     % (TIME_ENTRY_TABLE, column, ddl_type))
        added += 1
    return added


def _seed_index(conn: sqlite3.Connection) -> bool:
    conn.execute(
        'CREATE INDEX IF NOT EXISTS %s ON %s(rate_id)'
        % (INDEX_NAME, TIME_ENTRY_TABLE))
    return True


def _replace_view(conn: sqlite3.Connection, create_sql: str) -> bool:
    current = _current_view_sql(conn)
    if current and _normalize(current) == _normalize(create_sql):
        return False
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    conn.execute(create_sql)
    return True


def migrate(db_path, skip_backup: bool = False) -> bool:  # noqa: ARG001
    """执行迁移；返回是否成功。skip_backup 保留签名兼容 MigrationRunner。"""
    path = Path(db_path)
    if not path.exists():
        print('[v521] DB 不存在: %s' % path)
        return False
    try:
        create_sql = _view_sql()
    except Exception as exc:  # noqa: BLE001
        print('[v521] 生成视图 SQL 失败: %s' % exc)
        return False

    conn = sqlite3.connect(str(path), timeout=60)
    try:
        print('[v521] 开始: 工时计价列 + 工单成本人工口径')
        conn.execute('BEGIN IMMEDIATE')

        added = _add_columns(conn)
        print('  - time_entries 新增列: %d' % added)
        _seed_index(conn)
        print('  - 索引: %s' % INDEX_NAME)

        if _replace_view(conn, create_sql):
            print('  - [REBUILD] 视图 %s' % VIEW_NAME)
        else:
            print('  - [SKIP] 视图 %s 已是最新' % VIEW_NAME)

        conn.commit()
        print('[v521] 完成（历史工时成本不回填：无费率依据）')
        return True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


upgrade = migrate


def verify(db_path) -> bool:
    path = Path(db_path)
    if not path.exists():
        print('[v521 verify] FAIL: DB 不存在')
        return False
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        problems = []
        for column, _ddl_type in COSTING_COLUMNS:
            if not _has_column(conn, TIME_ENTRY_TABLE, column):
                problems.append('time_entries.%s 缺失' % column)
        view_sql = _current_view_sql(conn)
        if 'cost_amount' not in view_sql:
            problems.append('work_order_cost 视图未接人工成本')
        if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                [INDEX_NAME]).fetchone():
            problems.append('索引 %s 缺失' % INDEX_NAME)
        if problems:
            print('[v521 verify] FAIL: %s' % '; '.join(problems))
            return False
        print('[v521 verify] OK')
        return True
    finally:
        conn.close()