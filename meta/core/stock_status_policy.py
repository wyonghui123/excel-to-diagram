# -*- coding: utf-8 -*-
"""库存状态策略常量 —— 可预留 / 可 ATP / 可拣的唯一入口（P3-4）。

依据: docs/specs/spec-wms-work-execution-d1-d6-2026-11-26.md §8.1 P3-4

口径:
  · 库存状态是跨层共享开关：同一状态同时决定「可预留 / 可计入 ATP / 可拣」，
    不给每层各写一套过滤（Fusion Material status control 同口径）。
  · 默认只认 `unrestricted`；`allow_blocked` 只放宽质量状态（冻结 / 检验中），
    批次生命周期 `closed` 永远排除。
  · 质量状态（`stock_status`）与批次生命周期（`batches.status`）是两套语义，不合并。
  · 本期只作为新代码（P3-1 / P3-2）的唯一入口；旧服务里的 `'unrestricted'`
    字面量增量迁移，不在本期批量重构。
"""

from typing import Iterable, Tuple

UNRESTRICTED = 'unrestricted'
INSPECTION = 'inspection'
BLOCKED = 'blocked'

ALL_STATUSES = (UNRESTRICTED, INSPECTION, BLOCKED)

#: 可被预留占用的质量状态
RESERVABLE = frozenset({UNRESTRICTED})
#: 可计入 ATP 承诺的质量状态
ATP_ELIGIBLE = frozenset({UNRESTRICTED})
#: 可拣货 / 可出库的质量状态
PICKABLE = frozenset({UNRESTRICTED})
#: `allow_blocked` 放宽后的可拣集合（仍由调用方排除关批）
PICKABLE_ALLOW_BLOCKED = frozenset({UNRESTRICTED, INSPECTION, BLOCKED})

#: 批次生命周期终态：任何层都不得再选
CLOSED_LIFECYCLE = 'closed'


def pickable_statuses(allow_blocked: bool = False) -> Tuple[str, ...]:
    """可拣质量状态集合；`allow_blocked` 放宽冻结 / 检验中。"""
    statuses = PICKABLE_ALLOW_BLOCKED if allow_blocked else PICKABLE
    return tuple(sorted(statuses))


def is_pickable(status: str, allow_blocked: bool = False) -> bool:
    """单个质量状态是否可拣。"""
    return str(status or '').strip() in pickable_statuses(allow_blocked)


def in_clause(statuses: Iterable[str]) -> Tuple[str, list]:
    """生成 SQL IN 占位符与参数，供候选集查询复用。"""
    values = [str(item) for item in statuses]
    return ', '.join('?' for _ in values), values
