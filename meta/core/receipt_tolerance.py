# -*- coding: utf-8 -*-
"""收货超收容差解析 —— 唯一入口。

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md v1.5
  SS28（容差基数唯一 = purchase_order_lines.qty）
  SS29（委外收货头必须写 document_type_id，否则按单据类型配置的容差静默失效）

口径:
  ① 参数唯一 = `receipt_over_tolerance_percent`（百分数，5 表示 5%）；
  ② 维度唯一 = org_id + document_type_id，具体度由 control_parameter_value 决定；
  ③ 无定义 / 取值非法 / 参数表缺失一律回落 0 —— 容差只能被显式配置放宽，
     缺省绝不允许超收。
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

logger = logging.getLogger(__name__)

TOLERANCE_PARAM = 'receipt_over_tolerance_percent'
_ZERO = Decimal('0')


def resolve_receipt_tolerance_ratio(ds: Any, org_id: Any = None,
                                    document_type_id: Any = None) -> Decimal:
    """返回超收容差倍数（0.05 = 5%）。

    解析失败不打断单据落库，按 0 处理（宁可拒绝超收，不可静默放大）。
    """
    percent = None
    try:
        from meta.services.control_parameter_service import ControlParameterResolver
        percent = ControlParameterResolver(ds).resolve(
            TOLERANCE_PARAM,
            {'org_id': org_id, 'document_type_id': document_type_id})
    except Exception as exc:  # noqa: BLE001 - 精简库/无参数表时按 0
        logger.debug('[receipt] 读取超收容差失败，按 0 处理: %s', exc)
    if percent in (None, ''):
        return _ZERO
    try:
        return Decimal(str(percent)) / Decimal('100')
    except Exception:  # noqa: BLE001
        return _ZERO
