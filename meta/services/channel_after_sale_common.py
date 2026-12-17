# -*- coding: utf-8 -*-
"""B2C 电商 P2 平台售后镜像与全渠道售后执行桥。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md
      §2.8 / §3.5 / §4.4 / §7.3 / §11.4 P2-T1/P2-T2

口径:
  · G-CA-1 平台售后仅镜像平台事实，执行事实（内部退货/换货单、退款请求、实际退款）
    只能由全渠道售后执行回执回写，且 `completed` 仅在执行完成时成立；
  · G-CA-2 items_mapping 缺失 item_id 时生成映射缺失 task，阻断自动退款；
    actual_refund_amount 不得超过可退金额，超限生成异常 task 且不落金额；
  · G-CA-3 internal_*/refund_request_ref 为执行回执字段，平台镜像同步不得写入；
  · 状态前向单调：received < processing < approved < returning < refunding < 终态，
    终态不可被平台镜像覆盖；
  · 未知平台状态/映射缺失/金额超限/时效超时/平台仲裁均落可见 task（幂等 code）；
  · 售后执行统一委托 OmniAfterSaleService（策略单一真源），本模块不重实现。
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.services.channel_adapter_registry import (
    DEFAULT_CAPABILITIES, get_adapter,
)
from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, transaction_scope, write_audit,
)

AFTER_SALE_OBJECT = 'channel_after_sale'
AFTER_SALE_TABLE = 'channel_after_sales'

STATUS_RANK = {
    'received': 0, 'processing': 1, 'approved': 2, 'returning': 3,
    'refunding': 4, 'completed': 5, 'rejected': 5, 'closed': 5,
}
TERMINAL_STATUSES = ('completed', 'rejected', 'closed')
AFTER_SALE_STATUSES = tuple(STATUS_RANK.keys())

AFTER_SALE_TYPES = ('refund_only', 'return_refund', 'exchange', 'reship')
TYPE_ALIASES = {
    'refund_only': 'refund_only', 'refund': 'refund_only',
    'only_refund': 'refund_only', 'refund_only_no_return': 'refund_only',
    'return_refund': 'return_refund', 'return': 'return_refund',
    'return_and_refund': 'return_refund', 'refund_return': 'return_refund',
    'exchange': 'exchange', 'reship': 'reship',
    'resend': 'reship', 'replacement': 'reship',
}
OMNI_TYPE_MAP = {
    'refund_only': 'refund_only',
    'return_refund': 'return',
    'exchange': 'exchange',
    'reship': 'exchange',
}
EXTERNAL_STATUS_MAP = {
    'received': 'received', 'applied': 'received', 'created': 'received',
    'pending': 'received', 'wait_buyer': 'received',
    'processing': 'processing', 'processing_buyer': 'processing',
    'approved': 'approved', 'agreed': 'approved',
    'returning': 'returning', 'returning_goods': 'returning',
    'buyer_shipped': 'returning', 'wait_seller_receive': 'returning',
    'refunding': 'refunding', 'refund_in_progress': 'refunding',
    'completed': 'completed', 'finished': 'completed',
    'success': 'completed', 'refund_success': 'completed',
    'rejected': 'rejected', 'refused': 'rejected',
    'closed': 'closed', 'cancelled': 'closed', 'canceled': 'closed',
}
ARBITRATION_VALUES = (
    'none', 'buyer_requested', 'platform_intervened', 'decided',
)
ACTIVE_ARBITRATION = ('buyer_requested', 'platform_intervened')
INTERCEPT_VALUES = ('none', 'requested', 'succeeded', 'failed')

#: 平台镜像同步不得写入的执行回执字段（G-CA-3）
READONLY_REF_FIELDS = (
    'internal_return_order_id', 'internal_exchange_order_id',
    'refund_request_ref', 'linked_case_id', 'linked_return_order_id',
)
#: 平台镜像同步允许写入的平台事实字段
MIRROR_FIELDS = (
    'external_status', 'reason_code', 'reason_text', 'applied_amount',
    'items_mapping', 'platform_deadline_at', 'arbitration_status',
    'logistics_intercept_status', 'return_tracking_no', 'return_shipped_at',
    'return_received_at', 'raw_payload_ref', 'remark',
)
EPS = 0.005


def _parse_dt(value: Any) -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ').replace('Z', '')
    if '.' in text:
        text = text.split('.')[0]
    for fmt, size in (('%Y-%m-%d %H:%M:%S', 19),
                      ('%Y-%m-%d %H:%M', 16),
                      ('%Y-%m-%d', 10)):
        try:
            return datetime.strptime(text[:size], fmt)
        except ValueError:
            continue
    return None


def _fmt(value: Any) -> Optional[str]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    parsed = _parse_dt(value)
    if parsed is not None:
        return parsed.strftime('%Y-%m-%d %H:%M:%S')
    return str(value).strip()


def _short_hash(text: str) -> str:
    return hashlib.sha1(str(text).encode('utf-8')).hexdigest()[:10].upper()

