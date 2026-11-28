# -*- coding: utf-8 -*-
"""[工序委外 P2 2026-11-28] work_order_cost 外协实际金额改视图定义

依据:
  docs/specs/spec-outsourcing-operation-2026-11-28.md §9 / §17.8（T8）
  meta/schemas/work_order_cost.yaml（唯一真源）

内容:
  `outsourced_actual_amount` 由固定 0 改为按发票行聚合：
    vendor_invoice_lines.net_amount
      → (order_line_id / receipt_line_id) → purchase_order_line.work_order_operation_id
      → work_order_id
  仅统计 line_category='subcontract' 的 PO 行（加工费与扣款同属委外行类型，
  负向扣款行自然抵减，spec §3.8 / §16.6 不新增第二个行类型）。
  `total_actual_amount` 同步 = 物料实际 + 外协实际。

幂等: 视图定义与声明一致则 [SKIP]；否则 DROP + CREATE。
回滚: 恢复 v358 的外协固定 0 定义（只读对象，无数据损失）。
"""

import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v399__work_order_cost_outsourced_amount'

VIEW_OBJECT_ID = 'work_order_cost'
VIEW_NAME = 'work_order_cost'

#: 回滚用：v358 交付的旧定义（外协固定 0）
LEGACY_VIEW_SQL = """CREATE VIEW work_order_cost AS SELECT
  wo.id AS id,
  wo.id AS work_order_id,
  wo.work_order_no AS work_order_no,
  wo.order_type AS order_type,
  wo.status AS status,
  wo.equipment_id AS equipment_id,
  COALESCE(m.material_actual_amount, 0) AS material_actual_amount,
  COALESCE(t.labor_minutes, 0) AS labor_minutes,
  0 AS labor_actual_amount,
  0 AS outsourced_actual_amount,
  0 AS overhead_allocated,
  COALESCE(m.material_actual_amount, 0) AS total_actual_amount,
  CASE WHEN wo.cost_finalized_at IS NOT NULL THEN 'finalized' ELSE 'draft' END
    AS cost_status,
  COALESCE(wo.cost_finalized_at, datetime('now')) AS as_of,
  wo.cost_finalized_at AS cost_finalized_at,
  wo.tenant_id AS tenant_id
FROM work_orders wo
LEFT JOIN (
    SELECT work_order_id,
           SUM(COALESCE(issue_cost_amount, 0)) AS material_actual_amount
    FROM work_order_components
    GROUP BY work_order_id
) m ON m.work_order_id = wo.id
LEFT JOIN (
    SELECT work_order_id,
           SUM(COALESCE(minutes, 0)) AS labor_minutes
    FROM time_entries
    WHERE work_order_id IS NOT NULL
    GROUP BY work_order_id
) t ON t.work_order_id = wo.id"""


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


def _current_view_sql(conn: sqlite3.Connection) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name=?",
        (VIEW_NAME,)).fetchone()
    return row[0] if row and row[0] else ''


def _replace_view(conn: sqlite3.Connection, create_sql: str) -> None:
    conn.execute('BEGIN IMMEDIATE')
    conn.execute('DROP VIEW IF EXISTS %s' % VIEW_NAME)
    conn.execute(create_sql)
    conn.commit()


def migrate(db_path, skip_backup: bool = False) -> bool:
    # skip_backup: MigrationRunner 已统一备份，迁移内部不再重复整库备份
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v399] DB 不存在: %s' % db_path)
        return False
    try:
        create_sql = _view_sql()
    except Exception as exc:  # noqa: BLE001
        print('[v399] 生成视图 SQL 失败: %s' % exc)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v399] 开始: 工单成本视图外协金额')
        current = _current_view_sql(conn)
        if current and _normalize(current) == _normalize(create_sql):
            print('  - [SKIP] 视图 %s 已是最新' % VIEW_NAME)
            print('[v399] 完成')
            return True
        _replace_view(conn, create_sql)
        print('  - [REBUILD] 视图 %s' % VIEW_NAME)
        print('[v399] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v399] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v399 verify] FAIL: DB 不存在')
        return False
    expected = _view_sql()
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        current = _current_view_sql(conn)
        if not current:
            print('[v399 verify] FAIL: 缺视图 %s' % VIEW_NAME)
            print('[v399 verify] FAIL')
            return False
        if _normalize(current) != _normalize(expected):
            print('[v399 verify] FAIL: 视图定义与声明不一致')
            print('[v399 verify] FAIL')
            return False
        if 'net_amount' not in _normalize(current):
            print('[v399 verify] FAIL: 视图未聚合发票净额')
            print('[v399 verify] FAIL')
            return False
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % VIEW_NAME)}
        required = {'id', 'work_order_no', 'material_actual_amount',
                    'labor_minutes', 'labor_actual_amount',
                    'outsourced_actual_amount', 'overhead_allocated',
                    'total_actual_amount', 'cost_status', 'as_of', 'tenant_id'}
        missing = required - columns
        if missing:
            print('[v399 verify] FAIL: 视图缺列 %s' % sorted(missing))
            print('[v399 verify] FAIL')
            return False
        print('[v399 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v399 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _current_view_sql(conn):
            print('[v399 rollback] 视图不存在，无需回滚')
            return True
        _replace_view(conn, LEGACY_VIEW_SQL)
        print('[v399 rollback] 已恢复外协固定 0 的视图定义')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v399 rollback] 失败: %s' % exc)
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
