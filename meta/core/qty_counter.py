# -*- coding: utf-8 -*-
"""数量配额 CAS 内核（CAP-28 / U-G1a）。

把「累计量不得超过上限」的读改写收敛为**一条**条件 UPDATE：
`rowcount != 1` 即代表超限或行不存在，由调用方映射为业务错误码。
禁止先查后写，避免两个并发请求各自读到同一余量后双双通过。

硬约束：
  1. 表名经 `core/table_name_validator.py` 白名单（`register_table_name` 可登记测试表）；
  2. 列名 / `limit_expr` 只允许安全标识符与 `+ - * / ( ) .` 空白，拒绝注释符；
  3. 不回滚、不 commit —— 事务边界由调用方持有（与 CAP-03 一致）；
  4. 精度由调用方传 `decimals`，内部统一 `Decimal`，禁用 float 直算；
  5. `delta < 0`（红冲）跳过上限条件，但仍要求 `rowcount == 1`。
"""

import re
from decimal import Decimal
from typing import Any, Dict

from meta.core.table_name_validator import validate_table_name
from meta.core.tenant_sql_guard import tenant_condition

_IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
_IDENT_TOKEN = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_LIMIT_EXPR = re.compile(r'^[A-Za-z0-9_()+*/.? -]+$')


class QtyCounterError(ValueError):
    """累计量条件更新未命中（超限 / 行不存在）。"""

    def __init__(self, message: str, *, rule: str = 'QTY_EXCEEDED',
                 table: str = '', row_id: Any = None,
                 requested: Any = None, limit: Any = None):
        self.rule = rule
        self.table = table
        self.row_id = row_id
        self.requested = requested
        self.limit = limit
        super().__init__(message)


def _assert_ident(name: str, kind: str) -> str:
    """列名只允许安全标识符；表名额外走登记白名单。"""
    if not isinstance(name, str) or not _IDENT.match(name):
        raise ValueError('非法%s: %r' % (kind, name))
    return name


def _assert_limit_expr(limit_expr: str) -> str:
    """上限表达式白名单校验（不含注释符、至少含一个标识符）。"""
    if not isinstance(limit_expr, str) or not _LIMIT_EXPR.match(limit_expr):
        raise ValueError('非法 limit_expr: %r' % (limit_expr,))
    if '--' in limit_expr or '/*' in limit_expr or '*/' in limit_expr:
        raise ValueError('limit_expr 不允许注释符: %r' % (limit_expr,))
    if not _IDENT_TOKEN.search(limit_expr):
        raise ValueError('limit_expr 必须包含列名: %r' % (limit_expr,))
    if limit_expr.count('?') > 1:
        raise ValueError('limit_expr 至多一个占位符: %r' % (limit_expr,))
    return limit_expr


def _signed(value: Any) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def increment(ds, *, table: str, row_id: Any, column: str, delta: Any,
              limit_expr: str = 'qty', tolerance: Any = 0, decimals: int = 4,
              allow_negative: bool = True, rule: str = 'QTY_EXCEEDED',
              extra: Dict[str, Any] = None, set_values: Dict[str, Any] = None,
              where: str = None, where_params=(), limit_nullable: bool = False
              ) -> float:
    """条件累加一列（可同时累加伴随列），返回累加后的新余额。

    Args:
        ds: 数据源（需提供 `execute` / `query`）。
        table: 目标表（必须已登记）。
        row_id: 主键值。
        column: 被累加列（如 `billed_qty`）。
        delta: 增量，可负（红冲）；内部转 `Decimal`。
        limit_expr: 上限表达式，如 `qty` / `promised_qty*(1+?)`；
            `?` 由 `tolerance` 绑定。
        tolerance: 上限表达式的占位符参数。
        decimals: SQL `ROUND` 精度（开票 4 / 收货 6）。
        allow_negative: 是否允许负增量；`False` 时负增量直接报错。
        rule: 错误码（供调用方映射业务错误时复用）。
        extra: 同一 UPDATE 内一起累加的伴随列 → 增量（方向与 `delta` 一致）。
        set_values: 同一 UPDATE 内的字面量赋值（如 `updated_at`）。
        where: 附加过滤条件（开发者常量，禁止外部拼接）；出现在 `id` 之后。
        where_params: `where` 中的占位符参数。
        limit_nullable: 上限表达式为 NULL 时视为不限制（原 SQL
            `promised_qty IS NULL OR ...` 的等价语义）。

    Raises:
        ValueError: 表/列/表达式非法，或 `delta < 0` 且 `allow_negative=False`。
        QtyCounterError: 条件更新未命中（`rowcount != 1`）。
    """
    validate_table_name(table)
    _assert_ident(column, '列名')
    _assert_limit_expr(limit_expr)
    for name in list(extra or {}) + list(set_values or {}):
        _assert_ident(name, '伴随列名')
    if where is not None:
        if not isinstance(where, str) or ';' in where or '--' in where \
                or '/*' in where or '*/' in where:
            raise ValueError('非法 where 片段: %r' % (where,))
    if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= 8:
        raise ValueError('非法 decimals: %r' % (decimals,))

    delta_value = _signed(delta)
    if delta_value < 0 and not allow_negative:
        raise QtyCounterError('不允许负向累加', rule=rule, table=table,
                              row_id=row_id, requested=delta_value)
    tenant_clause, tenant_params = tenant_condition(table, ds)
    if delta_value == 0:
        sql = 'SELECT %s AS v FROM %s WHERE id = ?' % (column, table)
        params = [row_id]
        if tenant_clause:
            sql += ' AND ' + tenant_clause
            params += tenant_params
        rows = ds.query(sql, params)
        return float((rows[0] if rows else {}).get('v') or 0)

    signed_delta = delta_value
    set_parts = ['%s = ROUND(COALESCE(%s, 0) + ?, %d)'
                 % (column, column, decimals)]
    params = [float(signed_delta)]
    for name, value in (extra or {}).items():
        set_parts.append('%s = ROUND(COALESCE(%s, 0) + ?, %d)'
                         % (name, name, decimals))
        params.append(float(_signed(value)))
    for name, value in (set_values or {}).items():
        set_parts.append('%s = ?' % name)
        params.append(value)

    params.append(row_id)
    if where:
        params.extend(where_params or ())
    # 租户谓词参数必须排在辅助 where 之后、上限条件参数之前
    if tenant_clause:
        params.extend(tenant_params)

    if signed_delta > 0:
        compare = ('ROUND(COALESCE(%s, 0) + ?, %d) <= ROUND((%s), %d)'
                   % (column, decimals, limit_expr, decimals))
        tol_param = float(_signed(tolerance))
        has_tol = '?' in limit_expr
        if limit_nullable:
            condition = '((%s) IS NULL OR %s)' % (limit_expr, compare)
            # SQL 文本顺序：IS NULL 处的 ?（容差） → 比较式增量 → 比较式容差
            if has_tol:
                params.append(tol_param)
            params.append(float(signed_delta))
            if has_tol:
                params.append(tol_param)
        else:
            condition = compare
            params.append(float(signed_delta))
            if has_tol:
                params.append(tol_param)
    else:
        condition = ('ROUND(COALESCE(%s, 0) + ?, %d) >= 0'
                     % (column, decimals))
        params.append(float(signed_delta))

    where_sql = 'id = ?'
    if where:
        where_sql += ' AND ' + where
    if tenant_clause:
        where_sql += ' AND ' + tenant_clause
    cursor = ds.execute('UPDATE %s SET %s WHERE %s AND %s'
                        % (table, ', '.join(set_parts), where_sql, condition),
                        params)
    if int(getattr(cursor, 'rowcount', 0) or 0) != 1:
        raise QtyCounterError('累计量条件更新未命中（超限或行不存在）',
                              rule=rule, table=table, row_id=row_id,
                              requested=signed_delta)

    sql = 'SELECT %s AS v FROM %s WHERE id = ?' % (column, table)
    params = [row_id]
    if tenant_clause:
        sql += ' AND ' + tenant_clause
        params += tenant_params
    rows = ds.query(sql, params)
    return float((rows[0] if rows else {}).get('v') or 0)