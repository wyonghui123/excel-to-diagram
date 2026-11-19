# -*- coding: utf-8 -*-
"""租户隔离拦截器（P2）

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §6.3 / §11.1

行为:
- 查询: 向 ``context.extra['tenant_conditions']`` 注入 ``tenant_id = ?``（硬条件，
  位于 data_permission 的 owner OR 例外之外，避免被 OR 包覆绕过）。
- 创建: 强制 ``params['tenant_id'] = 当前租户``（关闭开关时也写，即"只写不筛"）。
- 更新/删除: 校验 ``old_data['tenant_id']``，不匹配抛 ``TenantMismatchError``（403）。
- 后置: 复核结果行 tenant_id，剔除异常行并告警（兜底 raw SQL 漏筛）。
- ``TENANT_ENFORCE_ENABLED=0/false`` 时不做查询过滤，仅打标 + 后置复核日志。
- 平台租户 0：视为跨租户运维作用域，「不过滤」也不强制改写写入归属（T7.7）。

priority=10，必须早于 DataPermissionInterceptor(30)。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from meta.core.interceptors.base import Interceptor
from meta.core.tenancy import PLATFORM_TENANT_ID, TENANT_SCOPED_TABLES

logger = logging.getLogger(__name__)

QUERY_ACTIONS = frozenset({'crud_query', 'query', 'list'})
WRITE_ACTIONS = frozenset({'crud_create', 'crud_update', 'crud_delete'})


class TenantMismatchError(Exception):
    """跨租户读写被拒绝（映射 403 tenant_mismatch）。"""

    code = 'tenant_mismatch'
    status_code = 403


def is_tenant_enforce_enabled() -> bool:
    """租户强制隔离开关；与 ``tenant_context.is_enforce_enabled`` 共用同一判据。"""
    from meta.core.tenant_context import is_enforce_enabled

    return is_enforce_enabled()


_COLUMN_CACHE: dict = {}


def _has_tenant_column(data_source: Any, table: str) -> bool:
    from meta.core.tenant_sql_guard import has_tenant_column

    return has_tenant_column(data_source, table)


class TenantIsolationInterceptor(Interceptor):
    """行级租户隔离：查询追加谓词、写入强制归属、越权读写拒绝。"""

    @property
    def name(self) -> str:
        return 'tenant_isolation'

    @property
    def priority(self) -> int:
        return 10

    def should_execute(self, context) -> bool:
        table = getattr(getattr(context, 'meta_object', None), 'table_name', None)
        if not table or table not in TENANT_SCOPED_TABLES:
            return False
        # 兼容历史/最小测试库：表上确实有 tenant_id 列才启用隔离
        return _has_tenant_column(getattr(context, 'data_source', None), table)

    # ------------------------------------------------------------------
    def _tenant_id(self, context) -> int:
        from meta.core.tenant_context import current_tenant_id

        tid = getattr(context, 'tenant_id', None)
        if tid is None:
            tid = current_tenant_id()
            context.tenant_id = tid
        return int(tid)

    def before_action(self, context) -> None:
        tid = self._tenant_id(context)
        enforce = is_tenant_enforce_enabled()
        platform = tid == PLATFORM_TENANT_ID
        context.extra['tenant_id'] = tid
        context.extra['tenant_enforce'] = enforce
        context.extra['tenant_bypass'] = platform

        action = context.action
        if action in QUERY_ACTIONS:
            # 平台租户 0 = 跨租户运维作用域：不过滤（而不是 tenant_id = 0）
            if enforce and not platform:
                context.extra['tenant_conditions'] = [
                    {'type': 'raw', 'expr': 'tenant_id = ?', 'params': [tid]}
                ]
            return

        if action == 'crud_create':
            # 写入侧始终强制归属（防客户端伪造 tenant_id）；平台作用域不强制 0
            if not platform:
                context.params['tenant_id'] = tid
            return

        if action in ('crud_update', 'crud_delete'):
            if platform:
                return
            owner = self._load_row_tenant(context)
            if owner is None:
                return  # 行不存在：交给持久化层返回"记录不存在"
            if int(owner) != tid and enforce:
                raise TenantMismatchError('记录不属于当前租户')
            if action == 'crud_update':
                context.params['tenant_id'] = tid

    # ------------------------------------------------------------------
    def _load_row_tenant(self, context) -> Optional[int]:
        old = getattr(context, 'old_data', None)
        if isinstance(old, dict) and old.get('tenant_id') is not None:
            return int(old['tenant_id'])
        object_id = context.object_id
        if object_id is None:
            return None
        table = context.meta_object.table_name
        try:
            cursor = context.data_source.execute(
                'SELECT tenant_id FROM "%s" WHERE id = ?' % table, [object_id]
            )
            row = cursor.fetchone()
            if not row:
                return None
            value = row[0] if not isinstance(row, dict) else row.get('tenant_id')
            return int(value) if value is not None else None
        except Exception as e:  # noqa: BLE001 - 兼容未迁移表
            logger.warning('[TenantIsolation] load tenant failed table=%s id=%s: %s',
                           table, object_id, e)
            return None

    # ------------------------------------------------------------------
    def after_action(self, context) -> None:
        result = getattr(context, 'result', None)
        if result is None or not getattr(result, 'data', None):
            return
        tid = context.extra.get('tenant_id', getattr(context, 'tenant_id', None))
        if tid is None or int(tid) == PLATFORM_TENANT_ID:
            return
        data = result.data
        if isinstance(data, dict) and not isinstance(data.get('items'), list):
            # 单记录读取（crud_read）越租户 → 按"记录不存在"处理，避免 403 暴露存在性
            if not self._row_ok(data, int(tid)):
                from meta.core.action_context import ActionResult

                logger.warning('[TenantIsolation] read tenant mismatch object=%s', context.object_type)
                context.result = ActionResult(
                    success=False, message='记录不存在', status_code=404, code='not_found'
                )
            return
        context.result.data = self._scrub(data, int(tid), context.object_type)

    def _scrub(self, data: Any, tid: int, object_type: str):
        if isinstance(data, list):
            return [row for row in data if self._row_ok(row, tid)]
        if isinstance(data, dict):
            items = data.get('items')
            if isinstance(items, list):
                kept = [row for row in items if self._row_ok(row, tid)]
                if len(kept) != len(items):
                    logger.warning(
                        '[TenantIsolation] scrubbed %s rows (tenant=%s, object=%s)',
                        len(items) - len(kept), tid, object_type,
                    )
                    data['items'] = kept
                    if isinstance(data.get('total'), int):
                        data['total'] = max(0, data['total'] - (len(items) - len(kept)))
                return data
            if not self._row_ok(data, tid):
                logger.warning('[TenantIsolation] row tenant mismatch object=%s', object_type)
            return data
        return data

    @staticmethod
    def _row_ok(row: Any, tid: int) -> bool:
        if not isinstance(row, dict):
            return True
        value = row.get('tenant_id')
        return value is None or int(value) == tid
