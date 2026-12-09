"""v483 — 履约单头状态枚举补 exception

依据:
  docs/specs/spec-oms-supply-chain-unified-architecture-2026-12-06.md
  §6.2 H（头状态由行状态派生）与 §9.2 T11

范围:
  · fulfillment_orders.status 列级 CHECK 增加 'exception'（任一行 rejected 时派生）

为什么需要迁移:
  YAML 加枚举值不会自动改历史迁移里手写的 CHECK；新库「YAML 基线 + 全量迁移」
  后 reconcile 会漂移，必须重建表补值域（v256 写死旧五值）。

幂等 / 回滚:
  · rebuild_table_with_checks 在值域一致时自动 no-op
  · 回滚不回退枚举（保留最宽值域，避免存量 exception 行违反 CHECK）
"""
import sqlite3
from pathlib import Path

from meta.core.schema_generator import rebuild_table_with_checks

TABLE = 'fulfillment_orders'
STATUS_VALUES = ['draft', 'planned', 'in_progress', 'completed', 'exception', 'cancelled']


def _table_sql(db_path: Path, table: str):
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def migrate(db_path, skip_backup: bool = False) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v483] DB 不存在: %s' % db_path)
        return False

    print('[v483] 开始: fulfillment_orders.status 补 exception 枚举')
    if rebuild_table_with_checks(
            str(db_path), TABLE, {'status': STATUS_VALUES}):
        print('  - [REBUILD] fulfillment_orders 已补齐 status CHECK（含 exception）')
    else:
        print('  - [SKIP] status CHECK 值域已一致，无需重建')
    print('[v483] 迁移提交完成')
    return True


def verify(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v483 verify] FAIL: DB 不存在')
        return False
    sql = _table_sql(db_path, TABLE)
    if not sql:
        print('[v483 verify] FAIL: 缺表 %s' % TABLE)
        return False
    if "'exception'" not in sql:
        print('[v483 verify] FAIL: %s.status CHECK 未包含 exception' % TABLE)
        return False
    print('[v483 verify] OK: fulfillment_orders.status CHECK 含 exception')
    return True


def rollback(db_path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v483 rollback] FAIL: DB 不存在')
        return False
    print('[v483 rollback] 不回退枚举（保留最宽值域，避免存量行违反 CHECK）')
    return True