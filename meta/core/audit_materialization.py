# -*- coding: utf-8 -*-
"""审计物化列 updated_at 双后端刷新（SSOT）。

updated_at 是审计派生字段（audit_logs 中 action='UPDATE' 的 MAX(created_at)，
无 UPDATE 记录时读路径回退 created_at）。audit_callback 策略表
（users / enum_types / enum_values）额外维护物化列 updated_at 以消除
列表读取/排序的聚合开销：

- Schema: schema_generator 按 materialization_registry 的 audit_callback 表
  在 SQLite / PostgreSQL 两种方言统一产出 updated_at 列；
- 写入: 审计日志成功落库后由本模块按 audit_logs 的最新 UPDATE 时间刷新物化列；
- 读取: audit_derived_fields / materialization_registry 优先读物化列。

本模块只依赖 data_source 适配器接口（``?`` 占位符由适配器翻译），
SQLite 与 PostgreSQL 共用同一实现。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Tuple

from meta.core.table_name_validator import validate_table_name

logger = logging.getLogger(__name__)


def get_audit_callback_table_map() -> Dict[str, str]:
    """返回 {object_type: table_name}（仅 audit_callback 策略表）。"""
    try:
        from meta.core.materialization_registry import get_registry

        result: Dict[str, str] = {}
        for table_name, object_type in get_registry().get_audit_callback_tables():
            if object_type:
                result[object_type] = table_name
        return result
    except Exception as e:  # noqa: BLE001 - 注册表不可用时不阻塞审计写入
        logger.warning("[AuditMaterialization] load registry failed: %s", e)
        return {}


def refresh_materialized_updated_at(
    data_source: Any,
    updates: Iterable[Tuple[str, Any]],
) -> int:
    """按 audit_logs 刷新 audit_callback 表的物化列 updated_at。

    Args:
        data_source: 数据源适配器（SQLite / PostgreSQL，必须实现 execute）
        updates: 可迭代的 ``(object_type, object_id)`` 序列（仅 UPDATE 动作触发）

    Returns:
        成功刷新的对象数量；任何失败仅记录 warning，不阻断审计主流程。
    """
    if data_source is None or updates is None:
        return 0

    table_by_object = get_audit_callback_table_map()
    if not table_by_object:
        return 0

    grouped: Dict[str, List[Any]] = defaultdict(list)
    for item in updates:
        if not item:
            continue
        try:
            object_type, object_id = item
        except (TypeError, ValueError):
            continue
        if object_id is None or object_type not in table_by_object:
            continue
        grouped[str(object_type)].append(object_id)

    if not grouped:
        return 0

    from meta.core.audit_derived_fields import _batch_read_audit_derived

    refreshed = 0
    for object_type, object_ids in grouped.items():
        table_name = validate_table_name(table_by_object[object_type])
        # 去重但保留原始类型（SQLite/PostgreSQL 都能正确匹配主键类型）
        orig_by_str: Dict[str, Any] = {}
        for oid in object_ids:
            orig_by_str.setdefault(str(oid), oid)
        if not orig_by_str:
            continue
        try:
            latest_map = _batch_read_audit_derived(
                data_source, object_type, list(orig_by_str.values())
            )
        except Exception as e:  # noqa: BLE001
            logger.warning(
                "[AuditMaterialization] read audit derived failed (object_type=%s): %s",
                object_type, e,
            )
            continue

        if not latest_map:
            continue

        update_sql = f"UPDATE {table_name} SET updated_at = ? WHERE id = ?"
        table_refreshed = 0
        for oid_str, latest_ts in latest_map.items():
            if not latest_ts:
                continue
            original_id = orig_by_str.get(str(oid_str))
            if original_id is None:
                continue
            try:
                data_source.execute(update_sql, [latest_ts, original_id])
                table_refreshed += 1
            except Exception as e:  # noqa: BLE001
                logger.warning(
                    "[AuditMaterialization] refresh %s(id=%s) failed: %s",
                    table_name, original_id, e,
                )

        refreshed += table_refreshed
        if table_refreshed and not getattr(data_source, "in_transaction", False):
            commit = getattr(data_source, "commit", None)
            if callable(commit):
                try:
                    commit()
                except Exception:  # noqa: BLE001
                    pass

    return refreshed
