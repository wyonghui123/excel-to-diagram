# -*- coding: utf-8 -*-
"""CAP-20 批量执行器：分页扫描 + 逐项执行聚合。

收口服务层两类手写循环：

  1. `while True: SELECT ... LIMIT ? OFFSET ?` + `offset += len(rows)`
     （销售/采购履约单 `recompute_all`）
  2. `for item in items: try/except 记录成败`
     （Owner 批量转移 `bulk_transfer`）

约束（与 core 层约定一致）：

  · 不读全局配置、不写 trace、不做业务判断；
  · 不开启/提交事务 —— 事务边界仍由调用方持有；
  · 不吞异常：`on_error='raise'` 原样抛出，`'collect'` 收进 errors 后继续。
"""

from typing import Any, Callable, Dict, Iterator, List

DEFAULT_BATCH_SIZE = 500


class BatchItemError(RuntimeError):
    """单项失败：服务以返回值表达失败（如 `{'success': False}`）时，由 handler 转抛。"""


def normalize_batch_size(batch_size: Any, default: int = DEFAULT_BATCH_SIZE) -> int:
    """非法/缺省批大小回落默认值（与原各处 `... if batch_size and batch_size > 0` 一致）。"""
    try:
        size = int(batch_size)
    except (TypeError, ValueError):
        return default
    return size if size > 0 else default


def iter_batches(fetch_page: Callable[[int, int], List[Any]], *,
                 batch_size: Any = DEFAULT_BATCH_SIZE,
                 max_batches: int = None) -> Iterator[List[Any]]:
    """按 offset 逐页拉取，遇空页停止。

    fetch_page(limit, offset) -> 行列表；调用方必须保证稳定顺序（如 ORDER BY id），
    否则翻页会重复/遗漏。max_batches 供限流或测试使用。
    """
    size = normalize_batch_size(batch_size)
    offset = 0
    batches = 0
    while True:
        rows = fetch_page(size, offset)
        if not rows:
            return
        yield rows
        batches += 1
        offset += len(rows)
        if max_batches is not None and batches >= max_batches:
            return


def run_batched(items: Any, handler: Callable[[Any], Any], *,
                on_error: str = 'collect') -> Dict[str, Any]:
    """逐项执行 handler(item)，聚合成功/失败。

    返回::

        {'total': int, 'succeeded': int, 'failed': int,
         'results': [{'index','item','value'}],
         'errors':  [{'index','item','error','error_type'}]}

    `on_error='raise'` 时首个异常直接抛出（已完成项不回滚，由调用方事务兜底）。
    """
    if on_error not in ('collect', 'raise'):
        raise ValueError("on_error 只支持 'collect' 或 'raise'：%r" % (on_error,))
    results: List[Dict[str, Any]] = []
    errors: List[Dict[str, Any]] = []
    for index, item in enumerate(items):
        try:
            value = handler(item)
        except Exception as error:  # noqa: BLE001 - 由 on_error 决定是否上抛
            if on_error == 'raise':
                raise
            errors.append({'index': index, 'item': item,
                           'error': error, 'error_type': type(error).__name__})
            continue
        results.append({'index': index, 'item': item, 'value': value})
    return {
        'total': len(results) + len(errors),
        'succeeded': len(results),
        'failed': len(errors),
        'results': results,
        'errors': errors,
    }