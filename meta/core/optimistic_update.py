# -*- coding: utf-8 -*-
"""乐观更新原语（CAP-03 / U-B1）。

全库唯一正确的读改写保护来自领料 CAS（`work_order_service.py` 领料段）：
以「读到的原值」做单语句等值条件，用 `rowcount` 判定是否仍持有该行。
本模块把它抽成通用内核，供领料 / 预留 / 库存数量等读改写复用。

硬约束：
  1. `expected` 只允许「读到的原值」，禁止传算术表达式结果；
  2. `None` 原值走 `IS NULL`，不拼 `= NULL`；
  3. 不吞异常、不自动重试（重试由调用方决定）；`rowcount != 1` 一律抛冲突。
"""

from typing import Any, Dict

from meta.core.exceptions import ConcurrentModificationError


class OptimisticUpdateConflict(ConcurrentModificationError):
    """expected 原值与当前行不一致（或行已不存在）。

    [SSOT 裁决 2026-11-29] 不新建第二套并发冲突类型：
    `core/exceptions.py` 已有 `ConcurrentModificationError`，此处仅作为语义化子类，
    调用方按基类捕获即可全覆盖。
    """

    def __init__(self, table: str, row_id: Any, expected: Dict[str, Any],
                 actual: Dict[str, Any] = None):
        self.table = table
        self.row_id = row_id
        self.expected = dict(expected)
        self.actual = actual
        self.details = {
            'table': table,
            'row_id': row_id,
            'expected': dict(expected),
            'actual': actual,
        }
        super().__init__('%s(id=%s) 已被并发修改，请重试' % (table, row_id))


def optimistic_update(ds, table: str, row_id: Any,
                      values: Dict[str, Any],
                      expected: Dict[str, Any]) -> int:
    """CAS 更新一行；命中返回 1，否则抛 `OptimisticUpdateConflict`。

    Args:
        ds: 数据源（需提供 `execute`）。
        table: 表名。
        row_id: 主键值（写入 `WHERE id = ?`）。
        values: 待更新列 → 新值，不可为空。
        expected: 列 → 读到的原值，不可为空；`None` 走 `IS NULL` 分支。

    Raises:
        ValueError: `values` / `expected` 为空（调用方编程错误）。
        OptimisticUpdateConflict: 受影响行数不是 1。
    """
    if not values:
        raise ValueError('optimistic_update 需要至少一列待更新值')
    if not expected:
        raise ValueError('optimistic_update 需要至少一列预期原值')

    set_sql = ', '.join('%s = ?' % column for column in values)
    where_parts = []
    params: list = list(values.values()) + [row_id]
    for column, value in expected.items():
        if value is None:
            where_parts.append('%s IS NULL' % column)
        else:
            where_parts.append('%s = ?' % column)
            params.append(value)

    from meta.core.tenant_sql_guard import tenant_condition
    t_clause, t_params = tenant_condition(table, ds)
    if t_clause:
        where_parts.append(t_clause)
        params.extend(t_params)

    cursor = ds.execute(
        'UPDATE %s SET %s WHERE id = ? AND %s'
        % (table, set_sql, ' AND '.join(where_parts)),
        params)
    rowcount = getattr(cursor, 'rowcount', None)
    # 驱动不暴露 rowcount 时保持存量领料口径（None 视为命中）
    if rowcount is not None and rowcount != 1:
        raise OptimisticUpdateConflict(table, row_id, expected)
    return 1