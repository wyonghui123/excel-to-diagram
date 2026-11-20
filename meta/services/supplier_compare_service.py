# -*- coding: utf-8 -*-
"""供应商报价比价矩阵服务。

依据: spec.md §6.3（输出结构契约）
      docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md v1.2（密封 / 盲评可见性）

口径:
  · `sealed` / `blind` 在 `due_at` 前（且未授标）对所有人不可见 → 403 `SEALED_BEFORE_DUE`；
  · `blind` 截止后只隐藏供应商名（P0 返回 `***`），报价数据照常可见；
  · 只取 N-24 有效响应（同谈判同供应商 revision_no 最大且未撤回）；
  · 输出键名严格按 spec §6.3：negotiation / responses / lines[].offers / summary。
"""

import logging
from typing import Any, Dict, List

from meta.services.supplier_negotiation_service import (
    NEGOTIATION_LINE_TABLE,
    RESPONSE_LINE_TABLE,
    SupplierSourcingError,
    _load,
    _now_text,
    _parse_datetime,
    effective_responses,
)

logger = logging.getLogger(__name__)

#: 截止前不可见的可见性模式
SEALED_MODES = ('sealed', 'blind')
#: 已授标后密封失效的状态
AWARDED_STATUS = 'awarded'


def _codes(ds, table: str, ids: List[Any]) -> Dict[int, str]:
    """批量把 id 解析为 code（表不存在 / 无行时返回空映射）。"""
    keys = [int(i) for i in ids if i not in (None, '')]
    if not keys:
        return {}
    placeholders = ', '.join('?' * len(keys))
    try:
        rows = ds.query(
            'SELECT id, code FROM {0} WHERE id IN ({1})'.format(table, placeholders),
            keys)
    except Exception as error:  # noqa: BLE001 - 主数据表缺失不应阻断比价
        logger.warning('[supplier_compare] 解析 %s code 失败: %s', table, error)
        return {}
    return {int(row['id']): row.get('code') for row in rows}


def _party_names(ds, ids: List[Any]) -> Dict[int, str]:
    """批量解析供应商名称（优先 name，缺失回退 code）。"""
    keys = [int(i) for i in ids if i not in (None, '')]
    if not keys:
        return {}
    placeholders = ', '.join('?' * len(keys))
    try:
        rows = ds.query(
            'SELECT id, code, name FROM parties WHERE id IN ({0})'.format(placeholders),
            keys)
    except Exception as error:  # noqa: BLE001
        logger.warning('[supplier_compare] 解析 parties 名称失败: %s', error)
        return {}
    return {int(row['id']): (row.get('name') or row.get('code')) for row in rows}


def _price_break(line: Dict[str, Any]) -> List[Dict[str, Any]]:
    """单条报价行的阶梯价（无阶梯时为空列表）。"""
    if line.get('qty_from') in (None, ''):
        return []
    return [{'qty_from': line.get('qty_from'),
             'qty_to': line.get('qty_to'),
             'unit_price': line.get('unit_price')}]


def build_comparison(ds, negotiation_id: Any, *, user_id: Any = None,
                     now: Any = None) -> Dict[str, Any]:
    """构建比价矩阵；密封未截止时抛 403。"""
    negotiation = _load(ds, negotiation_id)
    stamp = _now_text(now)
    current = _parse_datetime(stamp) or _parse_datetime(_now_text())
    due_at = _parse_datetime(negotiation.get('due_at'))
    visibility_mode = str(negotiation.get('visibility_mode') or 'sealed')
    status = str(negotiation.get('status') or '')

    sealed_before_due = (
        visibility_mode in SEALED_MODES
        and due_at is not None and current is not None and current < due_at
        and status != AWARDED_STATUS)
    if sealed_before_due:
        raise SupplierSourcingError(
            'SEALED_BEFORE_DUE',
            '谈判 {0} 报价截止前不可见'.format(negotiation.get('negotiation_no')),
            hint='请在 {0} 之后查看比价'.format(negotiation.get('due_at')),
            status_code=403)

    responses = effective_responses(ds, negotiation_id)
    response_ids = [row['id'] for row in responses]
    response_by_id = {int(row['id']): row for row in responses}

    supplier_ids = [row.get('supplier_party_id') for row in responses]
    supplier_names = _party_names(ds, supplier_ids)
    masked = visibility_mode == 'blind'

    negotiation_lines = ds.query(
        'SELECT * FROM {0} WHERE negotiation_id = ? AND status = ? '
        ' ORDER BY line_no ASC, id ASC'.format(NEGOTIATION_LINE_TABLE),
        [negotiation_id, 'open'])
    uom_codes = _codes(ds, 'uoms', [line.get('uom_id') for line in negotiation_lines])

    response_lines: List[Dict[str, Any]] = []
    if response_ids:
        placeholders = ', '.join('?' * len(response_ids))
        response_lines = ds.query(
            'SELECT * FROM {0} WHERE response_id IN ({1}) '
            ' ORDER BY response_id ASC, negotiation_line_id ASC, id ASC'.format(
                RESPONSE_LINE_TABLE, placeholders), response_ids)

    currency_ids = ([row.get('currency_id') for row in responses]
                    + [negotiation.get('currency_id')])
    currency_codes = _codes(ds, 'currencies', currency_ids)
    negotiation_currency = currency_codes.get(
        int(negotiation.get('currency_id'))
    ) if negotiation.get('currency_id') not in (None, '') else None

    offers_by_line: Dict[int, List[Dict[str, Any]]] = {}
    awarded_qty_total = 0.0
    for line in response_lines:
        response = response_by_id.get(int(line.get('response_id')))
        if response is None:
            continue
        supplier_id = response.get('supplier_party_id')
        supplier_name = None
        if masked:
            supplier_name = '***'
        elif supplier_id not in (None, ''):
            supplier_name = supplier_names.get(int(supplier_id))
        currency_id = response.get('currency_id')
        currency = (currency_codes.get(int(currency_id))
                    if currency_id not in (None, '') else negotiation_currency)
        offer = {
            'response_id': int(line.get('response_id')),
            'response_line_id': int(line.get('id')),
            'supplier_party_id': supplier_id,
            'supplier_name': supplier_name,
            'unit_price': line.get('unit_price'),
            'currency': currency,
            'moq': line.get('moq'),
            'lead_time_days': line.get('lead_time_days'),
            'valid_to': line.get('valid_to'),
            'award_status': line.get('award_status'),
            'awarded_qty': line.get('awarded_qty') or 0,
            'price_break': _price_break(line),
        }
        offers_by_line.setdefault(int(line.get('negotiation_line_id')), []).append(offer)
        if str(line.get('award_status')) == 'awarded':
            awarded_qty_total += float(line.get('awarded_qty') or 0)

    lines_out = [{
        'negotiation_line_id': int(line['id']),
        'line_no': line.get('line_no'),
        'description': line.get('description'),
        'qty': line.get('qty'),
        'uom': uom_codes.get(int(line['uom_id'])) if line.get('uom_id') not in (None, '') else None,
        'offers': offers_by_line.get(int(line['id']), []),
    } for line in negotiation_lines]

    responses_out = []
    for row in responses:
        supplier_id = row.get('supplier_party_id')
        supplier_name = None
        if masked:
            supplier_name = '***'
        elif supplier_id not in (None, ''):
            supplier_name = supplier_names.get(int(supplier_id))
        responses_out.append({
            'id': int(row['id']),
            'supplier_party_id': supplier_id,
            'supplier_name': supplier_name,
            'status': row.get('status'),
            'revision_no': row.get('revision_no'),
        })

    return {
        'negotiation': {
            'id': int(negotiation['id']),
            'negotiation_no': negotiation.get('negotiation_no'),
            'title': negotiation.get('title'),
            'status': negotiation.get('status'),
            'due_at': negotiation.get('due_at'),
            'visibility_mode': negotiation.get('visibility_mode'),
            'award_outcome': negotiation.get('award_outcome'),
            'currency': negotiation_currency,
        },
        'responses': responses_out,
        'lines': lines_out,
        'summary': {
            'line_count': len(lines_out),
            'response_count': len(responses_out),
            'awarded_qty_total': awarded_qty_total,
        },
    }
