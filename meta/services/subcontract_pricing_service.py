# -*- coding: utf-8 -*-
"""工序委外取价（spec §15.7 / §17.7）。

口径:
  ① 取价链唯一 = rate_type(`subcontract_processing_fee` / `subcontract_rework_fee`)
     → `rate_tables.type='subcontract'`（`party_id` 为空表示通用价目表）
     → `rate_records.keys`（supplier_party_id + item_id + defect_type）。
  ② `defect_type` 缺档回落 `good`；返工未命中返回 0，普通加工未命中返回 None
     （由调用方决定手工价），不在此层编造价格。
  ③ 命中顺序：keys 命中字段多者优先 → `priority` 小者优先 → `id` 大者优先。
  ④ 不写库：调用方把返回值快照到 PO 行 / 发票行（SS12）。
"""

import json
from datetime import date, datetime
from typing import Any, Dict, Optional, Tuple

from meta.core.rate_record_match import (
    in_window, is_blank, keys_match, order_key)
from meta.core.coercion import today_str
from meta.core.tenant_sql_guard import tenant_condition

RATE_TYPE_PROCESSING = 'subcontract_processing_fee'
RATE_TYPE_REWORK = 'subcontract_rework_fee'
DEFECT_TYPES = ('good', 'process_defect', 'material_defect')


def _record_sql(ds, rate_type: str,
                supplier_party_id: int) -> Tuple[str, list]:
    rr_clause, rr_extra = tenant_condition(
        'rate_records', ds, column_prefix='rr.')
    rt_clause, rt_extra = tenant_condition(
        'rate_tables', ds, column_prefix='rt.')
    ty_clause, ty_extra = tenant_condition(
        'rate_types', ds, column_prefix='ty.')
    sql = (
        'SELECT rr.id, rr.keys, rr.rate, rr.value, rr.currency, rr.priority, '
        ' rr.valid_from, rr.valid_to '
        'FROM rate_records rr '
        'JOIN rate_tables rt ON rt.id = rr.rate_table_id '
        'JOIN rate_types ty ON ty.id = rr.rate_type_id '
        "WHERE ty.code = ? AND rr.status = 'active' AND rt.status = 'approved' "
        " AND rt.type = 'subcontract' "
        ' AND (rt.party_id IS NULL OR rt.party_id = ?)'
    )
    params = [rate_type, int(supplier_party_id)]
    for clause, extra in ((rr_clause, rr_extra), (rt_clause, rt_extra),
                          (ty_clause, ty_extra)):
        if clause:
            sql += ' AND ' + clause
            params += extra
    return sql, params


def _day(value: Any) -> str:
    if value is None:
        return today_str()
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    return str(value)[:10]


def _load_keys(raw: Any) -> Dict[str, Any]:
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _in_window(row: Dict[str, Any], on_date: str) -> bool:
    """有效期窗口：委外口径**含上界**（`valid_to` 当日仍有效）。"""
    return in_window(row, on_date, end_inclusive=True)


def _match(keys: Dict[str, Any], supplier_party_id: int, item_id: int,
           defect_type: str) -> Optional[int]:
    """返回命中字段数；任一已声明键不符返回 None（未声明字段不约束）。

    委托 `rate_record_match.keys_match`：以记录声明的键为维度（`skip_blank`
    跳过空值），仅对取价链认识的三个字段做比较（整数口径 + 字符串口径）。
    """
    context = {
        'supplier_party_id': supplier_party_id,
        'item_id': item_id,
        'defect_type': defect_type,
    }
    # 只把「记录已声明且非空」的认识字段纳入比对，取值来自本次上下文
    dims = {
        field: context[field]
        for field, value in keys.items()
        if field in context and not is_blank(value)
    }
    return keys_match(
        keys, dims,
        compare={
            'supplier_party_id': lambda actual, wanted: int(actual) == int(wanted),
            'item_id': lambda actual, wanted: int(actual) == int(wanted),
            'defect_type': lambda actual, wanted: str(actual) == str(wanted),
        },
    )


class SubcontractPricingService:
    """委外加工费取价。构造函数可注入 data_source（单测替身）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def resolve(self, supplier_party_id: int, item_id: int,
                defect_type: str = 'good', on_date: Any = None,
                is_rework: bool = False) -> Dict[str, Any]:
        requested = defect_type if defect_type in DEFECT_TYPES else 'good'
        rate_type = RATE_TYPE_REWORK if is_rework else RATE_TYPE_PROCESSING
        day = _day(on_date)
        sql, params = _record_sql(self.ds, rate_type, supplier_party_id)
        rows = self.ds.query(sql, params)

        best: Optional[Dict[str, Any]] = None
        best_key = None
        for row in rows:
            if not _in_window(row, day):
                continue
            keys = _load_keys(row.get('keys'))
            for candidate_defect, fallback in ((requested, False),
                                               ('good', requested != 'good')):
                score = _match(keys, supplier_party_id, item_id, candidate_defect)
                if score is None:
                    continue
                price = row.get('rate')
                if price is None:
                    price = row.get('value')
                if price is None:
                    continue
                order = order_key(row.get('priority'), row['id'],
                                  row.get('valid_from'),
                                  score=score, id_desc=True)
                if best_key is None or order < best_key:
                    best_key = order
                    best = {
                        'unit_price': float(price),
                        'rate_record_id': row['id'],
                        'currency': row.get('currency'),
                        'rate_type_code': rate_type,
                        'defect_type': candidate_defect,
                        'matched_keys': keys,
                        'fallback': fallback,
                        'matched': True,
                    }
                break

        if best is not None:
            return best
        return {
            'unit_price': 0.0 if is_rework else None,
            'rate_record_id': None,
            'currency': None,
            'rate_type_code': rate_type,
            'defect_type': requested,
            'matched_keys': {},
            'fallback': False,
            'matched': False,
        }
