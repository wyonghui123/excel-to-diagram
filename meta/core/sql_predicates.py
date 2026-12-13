# -*- coding: utf-8 -*-
"""SQL 谓词构造 —— 占位符拼接的统一入口。

调用方负责参数顺序与值的原样传递：本模块不做类型转换
（历史实现 `str()` 强转整数会把主键比较变成文本比较）。
空集合返回恒假谓词，避免 SQLite 对 `IN ()` 报语法错误。
"""


def in_clause(column: str, values) -> str:
    """返回 `column IN (?, ...)` 片段；空集合返回 `0 = 1`。"""
    values = list(values)
    if not values:
        return '0 = 1'
    return '{0} IN ({1})'.format(column, ', '.join(['?'] * len(values)))