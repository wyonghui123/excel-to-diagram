# -*- coding: utf-8 -*-
"""B2C 电商 P2 平台账单导入 / 匹配 / 差异任务 / 财务确认只读。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md
      §2.9 / §3.6 / §7.3 P2-T3 / P2-T4

口径:
  · 表归属电商域（channel_settlement_bills / channel_settlement_lines），
    财务域/全渠道只读消费；本模块不生成凭证/总账/资金流水；
  · 导入幂等键 `(shop_id, bill_no)` 与 `source_file_hash`；
  · 匹配：订单收入/费用按 external_order_no，SKU 行按 channel_listing，
    退款行按 external_after_sale_no → channel_after_sale；无订单号费用
    归店铺级（matchend，不关联订单）；差异行落 diff_reason + task；
  · 财务确认（权限 channel_settlement_bill:confirm）后 confirmed 只读，
    修正走新批次/冲正任务；重跑匹配仅限未确认批次；
  · 利润口径输入只读聚合，不建财务表、不写第二套账。
"""
from __future__ import annotations

import hashlib
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, tenant_id, transaction_scope, write_audit,
)

BILL_OBJECT = 'channel_settlement_bill'
LINE_OBJECT = 'channel_settlement_line'
BILL_TABLE = 'channel_settlement_bills'
LINE_TABLE = 'channel_settlement_lines'
AFTER_SALE_TABLE = 'channel_after_sales'

BILL_TYPES = ('settlement', 'commission', 'promotion', 'refund', 'other')
from meta.generated.state_codes import states_of as _states_of
BILL_STATUSES = _states_of('channel_settlement_bill')
LINE_TYPES = (
    'order_income', 'commission', 'promotion_fee', 'slot_fee',
    'shipping_insurance', 'influencer_commission', 'subsidy',
    'technical_service_fee', 'refund', 'other',
)
FEE_LINE_TYPES = (
    'commission', 'promotion_fee', 'slot_fee', 'shipping_insurance',
    'influencer_commission', 'subsidy', 'technical_service_fee', 'other',
)
MATCH_STATUSES = ('unmatched', 'matched', 'difference', 'ignored')
CONFIRM_PERMISSION = 'channel_settlement_bill:confirm'
EPS = 0.005

DIFF_TEXT = {
    'NO_ORDER': '平台订单号不存在或无法匹配内部销售单',
    'AMOUNT_MISMATCH': '账单金额与内部订单行金额不一致',
    'REFUND_MISMATCH': '平台退款行与内部售后/退款回执不一致',
    'DUPLICATE_LINE': '账单明细存在重复行',
    'TYPE_UNKNOWN': '未知账单行类型',
    'AFTER_SALE_NO_MISSING': '退款行缺少平台售后单号',
    'AFTER_SALE_NOT_FOUND': '平台已退款但内部无对应售后单',
    'ORDER_NOT_MAPPED': '售后单未关联内部销售单',
    'SKU_UNMAPPED': '平台 SKU 未映射内部商品',
    'ORDER_LINE_NOT_FOUND': '内部销售单缺少对应订单行',
}


def _short_hash(text: str) -> str:
    return hashlib.sha1(str(text).encode('utf-8')).hexdigest()[:10].upper()


def _parse_dt(value: Any) -> Optional[str]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    text = str(value).strip().replace('T', ' ')
    if '.' in text:
        text = text.split('.')[0]
    for fmt, size in (('%Y-%m-%d %H:%M:%S', 19),
                      ('%Y-%m-%d %H:%M', 16),
                      ('%Y-%m-%d', 10)):
        try:
            return datetime.strptime(text[:size], fmt).strftime(
                '%Y-%m-%d %H:%M:%S')
        except ValueError:
            continue
    return str(value).strip()


def _round(value: float) -> float:
    return round(as_float(value), 4)
