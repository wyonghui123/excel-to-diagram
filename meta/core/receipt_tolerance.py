# -*- coding: utf-8 -*-
"""收货超收容差解析 —— CAP-30 容差内核的薄封装（保留旧函数名，6 处调用点不变）。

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

from decimal import Decimal
from typing import Any

TOLERANCE_PARAM = 'receipt_over_tolerance_percent'


def resolve_receipt_tolerance_ratio(ds: Any, org_id: Any = None,
                                    document_type_id: Any = None) -> Decimal:
    """返回超收容差倍数（0.05 = 5%）。

    转调 `core.tolerance.ToleranceResolver.ratio`；解析失败不打断单据落库，
    按 0 处理（宁可拒绝超收，不可静默放大）。
    """
    from meta.core.tolerance import ToleranceResolver

    return ToleranceResolver(ds).ratio(
        TOLERANCE_PARAM,
        dims={'org_id': org_id, 'document_type_id': document_type_id})