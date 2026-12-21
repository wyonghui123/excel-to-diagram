# -*- coding: utf-8 -*-
"""过程指令服务 —— 单表双形态（text / parameter）的写前校验。

依据: docs/specs/spec-routing-process-manufacturing-benchmark-2026-11-01.md §10.5 / §10.7
      docs/specs/spec-mes-masterdata-followup-2026-12-18.md PE-M5

校验规则唯一实现位于 `meta/core/process_instruction_rules.py`（供 BO 拦截器与
guard_registry 共用）；本服务只负责注入数据源资源查询。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from meta.core.process_instruction_rules import (
    BINDABLE_RESOURCE_KINDS,
    DATA_TYPE_NUMERIC,
    DATA_TYPES,
    DIRECTION_COLLECT,
    DIRECTION_SET,
    DIRECTIONS,
    INSTRUCTION_KINDS,
    KIND_PARAMETER,
    KIND_TEXT,
    ProcessInstructionError,
    validate_process_instruction,
)
from meta.core.guard_support import is_blank as _blank

logger = logging.getLogger(__name__)

RESOURCE_TABLE = 'resources'


class ProcessInstructionService:
    """过程指令的形态 / 参数矩阵校验。"""

    def __init__(self, data_source):
        self.ds = data_source

    def validate(self, payload: Dict[str, Any],
                 existing: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """校验创建 / 更新，返回归一化的合并值（只读，不落库）。"""
        return validate_process_instruction(
            payload, existing, resource_lookup=self._load_resource)

    def _load_resource(self, resource_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(resource_id):
            return None
        try:
            from meta.core.tenant_sql_guard import apply_tenant_scope
            res_sql, res_params = apply_tenant_scope(
                'SELECT * FROM %s WHERE id = ?' % RESOURCE_TABLE,
                [resource_id], RESOURCE_TABLE, data_source=self.ds)
            rows = self.ds.query(res_sql, res_params) or []
        except Exception:  # pragma: no cover - 数据源异常交由上层处理
            logger.exception('process instruction resource query failed')
            return None
        return rows[0] if rows else None


__all__ = [
    'ProcessInstructionService', 'ProcessInstructionError',
    'KIND_TEXT', 'KIND_PARAMETER', 'INSTRUCTION_KINDS',
    'DATA_TYPE_NUMERIC', 'DATA_TYPES', 'DIRECTION_SET',
    'DIRECTION_COLLECT', 'DIRECTIONS', 'BINDABLE_RESOURCE_KINDS',
]
