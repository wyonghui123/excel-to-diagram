# -*- coding: utf-8 -*-
"""SQLite 表结构自省助手（双写期兼容旧库 / 测试替身）。

用途：新增列双写期，服务层按「列存在才写」过滤，避免旧 DDL 缺列失败。
"""

from typing import Any, Dict, Set


def existing_columns(data_source: Any, table: str) -> Set[str]:
    """返回表的列名集合；表不存在或查询失败时返回空集合（调用方原样写入）。"""
    try:
        rows = data_source.query('PRAGMA table_info(%s)' % table)
    except Exception:  # noqa: BLE001 —— 旧库 / 测试替身缺表
        return set()
    return {str(row.get('name')) for row in rows if row.get('name')}


def filter_columns(row: Dict[str, Any], columns: Set[str]) -> Dict[str, Any]:
    """列集合为空（无法自省）时原样返回，否则只保留表中真实存在的列。"""
    if not columns:
        return dict(row)
    return {key: value for key, value in row.items() if key in columns}