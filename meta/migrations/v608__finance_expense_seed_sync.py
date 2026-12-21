# -*- coding: utf-8 -*-
"""v608 — 费控 YAML seeds 幂等投影（EX-02/05/08）。

不从本文件新造配置事实：实际数据源 = `meta/schemas/expense_*.yaml` 的
`seeds.*`，迁移只调用统一同步工具 `meta.tools.sync_expense_seeds.sync_database`。
`CONTROL_PARAMETERS` 常量仅供历史测试/文档列出本次新增的控制参数声明。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Tuple

CONTROL_PARAMETERS: Tuple[Tuple[str, str, str, str, str], ...] = (
    ('expense_approval_empty_pool_policy', '审批空候选处理策略', 'string', 'block',
     '审批空候选处理：block / route_audit（不提供 legacy_auto）'),
    ('expense_verification_unknown_policy', '验真未决处理策略', 'string', 'manual',
     '验真结果 unknown 的处理：manual（audit 级 finding） / block（阻断级 finding）'),
    ('expense_verification_timeout_ms', '验真调用超时（毫秒）', 'int', '5000',
     '单次 provider 调用超时毫秒数'),
    ('expense_verification_max_retries', '验真最大重试次数', 'int', '2',
     '可重试错误的最大重试次数'),
    ('expense_verification_breaker_failures', '验真熔断失败阈值', 'int', '5',
     '连续失败达到阈值后熔断'),
    ('expense_verification_breaker_cooldown_s', '验真熔断冷却秒数', 'int', '60',
     '熔断后冷却时间（秒）'),
)

MENUS: Tuple[str, ...] = (
    'expense-my-claims', 'expense-claims', 'expense-policies',
    'expense-payments', 'expense-budgets',
)


def requires_tables() -> list:
    return []


def prerequisites() -> list:
    return ['v604__finance_expense_p1_metadata']


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone() is not None


def migrate(db_path: Path) -> bool:
    db_path = Path(db_path)
    if not db_path.exists():
        print('[v608] DB 不存在: %s' % db_path)
        return False
    conn = sqlite3.connect(str(db_path))
    has_control = _table_exists(conn, 'control_parameter_defs')
    has_menus = _table_exists(conn, 'menus')
    conn.close()
    if not (has_control or has_menus):
        print('[v608] 无费控种子目标表，跳过')
        return False
    if has_control:
        from meta.core.schema_generator import rebuild_table_with_checks
        rebuild_table_with_checks(
            str(db_path), 'control_parameter_defs',
            {'domain': ['sales', 'procurement', 'inventory', 'tolerance',
                        'platform', 'demand', 'billing', 'document', 'hcm',
                        'finance']})
    from meta.tools.sync_expense_seeds import sync_database
    sync_database(str(db_path))
    print('[v608] 费控 seeds（control_parameters/menus/approval/permissions）投影完成')
    return True


if __name__ == '__main__':
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('meta/app.db')
    raise SystemExit(0 if migrate(target) else 1)
