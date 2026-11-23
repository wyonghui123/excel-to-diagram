# -*- coding: utf-8 -*-
"""[P0-5 2026-11-23] 创建 work_order_cost 只读视图（主库 rollout）

依据:
  docs/specs/decision-asset-p0-2026-11-22.md §6 R6 / F15
  docs/specs/plan-asset-management-p0-implementation-2026-11-22.md §P0-5 验收第 7 条
  meta/schemas/work_order_cost.yaml（唯一真源）

内容:
  work_order_cost = 物料实际（work_order_components.issue_cost_amount 求和）
                  + 人工工时（time_entries.minutes 求和；P0 无费率，金额 0）
                  + 外协 / 间接（P0 未启用，固定 0）

幂等: 视图不存在则建；存在但定义与声明不一致则重建；一致则 [SKIP]。
回滚: 删除该视图（只读对象，无数据损失）。
"""

import re
import sqlite3
import sys
from pathlib import Path

MIGRATION_NAME = 'v358__work_order_cost_view'

VIEW_OBJECT_ID = 'work_order_cost'
VIEW_NAME = 'work_order_cost'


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


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v358] DB 不存在: %s' % db_path)
        return False
    try:
        create_sql = _view_sql()
    except Exception as exc:  # noqa: BLE001
        print('[v358] 生成视图 SQL 失败: %s' % exc)
        return False
    conn = sqlite3.connect(str(db_path), timeout=60)
    try:
        print('[v358] 开始: 工单成本视图')
        current = _current_view_sql(conn)
        if current and _normalize(current) == _normalize(create_sql):
            print('  - [SKIP] 视图 %s 已是最新' % VIEW_NAME)
            print('[v358] 完成')
            return True
        conn.execute('BEGIN IMMEDIATE')
        if current:
            conn.execute('DROP VIEW %s' % VIEW_NAME)
            print('  - [REBUILD] 视图 %s' % VIEW_NAME)
        else:
            print('  - [NEW] 视图 %s' % VIEW_NAME)
        conn.execute(create_sql)
        conn.commit()
        print('[v358] 完成')
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v358] 失败: %s' % exc)
        return False
    finally:
        conn.close()


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v358 verify] FAIL: DB 不存在')
        return False
    expected = _view_sql()
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        current = _current_view_sql(conn)
        if not current:
            print('[v358 verify] FAIL: 缺视图 %s' % VIEW_NAME)
            print('[v358 verify] FAIL')
            return False
        if _normalize(current) != _normalize(expected):
            print('[v358 verify] FAIL: 视图定义与声明不一致')
            print('[v358 verify] FAIL')
            return False
        columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(%s)' % VIEW_NAME)}
        required = {'id', 'work_order_no', 'material_actual_amount',
                    'labor_minutes', 'labor_actual_amount',
                    'outsourced_actual_amount', 'overhead_allocated',
                    'total_actual_amount', 'cost_status', 'as_of', 'tenant_id'}
        missing = required - columns
        if missing:
            print('[v358 verify] FAIL: 视图缺列 %s' % sorted(missing))
            print('[v358 verify] FAIL')
            return False
        print('[v358 verify] PASS')
        return True
    finally:
        conn.close()


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v358 rollback] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path), timeout=30)
    try:
        if not _current_view_sql(conn):
            print('[v358 rollback] 视图不存在，无需回滚')
            return True
        conn.execute('DROP VIEW %s' % VIEW_NAME)
        conn.commit()
        print('[v358 rollback] 已删除视图 %s' % VIEW_NAME)
        return True
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        print('[v358 rollback] 失败: %s' % exc)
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
