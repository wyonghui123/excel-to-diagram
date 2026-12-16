# -*- coding: utf-8 -*-
"""请购 → 采购合同自动寻源（Wave B / 阶段 10）。

依据: docs/specs/spec-purchase-contract-wave-b-2026-11-17.md §2

口径:
  · 只在转单时刻生效（`purchase_order.create_from_requisition`），不改请购表；
  · 开关 `pc_req_autosource_mode`：off（默认）/ auto；off 与现状逐字段一致；
  · 匹配条件：合同 active + 行 active、需求日期落在有效期、物料/单位相等、
    采购组织相等、显式供应商一致、余量（数量型）或剩余金额（价值型）足够；
  · 排序：失效日期升序 → 命中档价升序 → 合同行 id 升序，取第一条；
  · 全部行命中且同属一个合同 ⇒ 头带出 contract_id + 供应商/币种/付款条款；
    多合同混排只写行级 contract_line_id，不写头 contract_id。

本模块只读不写；写库 / 校验仍由转单服务与采购合同拦截器完成。
"""

import logging
from typing import Any, Dict, List, Optional

from meta.core.doc_flow_schema import POOL_PURCHASE_CONTRACT
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import as_float

logger = logging.getLogger(__name__)

MODE_PARAM = 'pc_req_autosource_mode'
MODE_OFF = 'off'
MODE_AUTO = 'auto'
MODES = (MODE_OFF, MODE_AUTO)

MEASURE_QUANTITY = 'quantity'
MEASURE_VALUE = 'value'
CONTRACT_LINE_OBJECT = 'purchase_contract_line'

_QTY_EPSILON = 1e-9
_FAR_FUTURE = '9999-12-31'


def _key(value: Any) -> str:
    return '' if value is None else str(value)


def _date(value: Any) -> Optional[str]:
    if _blank(value):
        return None
    return str(value)[:10]


class RequisitionContractSourcing:
    """按控制参数为请购行匹配可用合同行（纯查询）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 模式
    def resolve_mode(self, explicit: Any = None, org_id: Any = None) -> str:
        """显式入参优先；否则读控制参数；读取失败按 off 处理。

        `org_id` 传单据业务组织（请购取 `requester_org_id`）；空则不参与匹配。
        """
        if isinstance(explicit, bool):
            return MODE_AUTO if explicit else MODE_OFF
        text = str(explicit or '').strip().lower()
        if text in MODES:
            return text
        dims = {} if _blank(org_id) else {'org_id': org_id}
        try:
            from meta.services.control_parameter_service import (
                ControlParameterResolver,
            )
            value = ControlParameterResolver(self.ds).resolve(MODE_PARAM, dims)
        except Exception as exc:  # noqa: BLE001 - 参数表缺失 → off
            logger.debug('[req_sourcing] 读取 %s 失败: %s', MODE_PARAM, exc)
            return MODE_OFF
        text = str(value or '').strip().lower()
        return MODE_AUTO if text == MODE_AUTO else MODE_OFF

    # ------------------------------------------------------------------ 匹配
    def match(self, requisition: Dict[str, Any],
              req_lines: List[Dict[str, Any]],
              header: Dict[str, Any]) -> Dict[str, Any]:
        """返回 `{mode, header, lines, skipped}`；无命中行留给人工处理。"""
        empty = {'mode': MODE_AUTO, 'header': {}, 'lines': {}, 'skipped': []}
        if not req_lines:
            return empty

        candidates = self._candidates()
        if not candidates:
            return {'mode': MODE_AUTO, 'header': {}, 'lines': {},
                    'skipped': [{'line_id': row['id'], 'reason': 'NO_CONTRACT'}
                                for row in req_lines]}

        consumed_qty, consumed_amount = self._consumed()
        org_id = header.get('purchase_org_id') or requisition.get('requester_org_id')
        supplier_id = header.get('supplier_party_id')
        currency_id = header.get('currency_id')

        matches: Dict[Any, Dict[str, Any]] = {}
        skipped: List[Dict[str, Any]] = []
        matched_contracts = set()
        matched_rows: List[Dict[str, Any]] = []
        for row in req_lines:
            best, reason = self._best_candidate(
                row, candidates, org_id, supplier_id, currency_id,
                consumed_qty, consumed_amount)
            if best is None:
                skipped.append({'line_id': row['id'], 'reason': reason})
                continue
            matches[row['id']] = {
                'contract_id': best['contract_id'],
                'contract_line_id': best['contract_line_id'],
                'unit_price': best['unit_price'],
            }
            matched_contracts.add(best['contract_id'])
            matched_rows.append(best)

        head_defaults: Dict[str, Any] = {}
        if not skipped and len(matched_contracts) == 1:
            source = matched_rows[0]
            head_defaults = {
                key: source.get(key)
                for key in ('contract_id', 'supplier_party_id', 'currency_id',
                            'payment_term_id')
                if not _blank(source.get(key))
            }

        return {'mode': MODE_AUTO, 'header': head_defaults,
                'lines': matches, 'skipped': skipped}

    # ------------------------------------------------------------------ 候选
    def _candidates(self) -> List[Dict[str, Any]]:
        try:
            from meta.core.tenant_sql_guard import tenant_condition
            c_clause, c_params = tenant_condition(
                'purchase_contracts', self.ds, column_prefix='c.')
            c_extra = (' AND ' + c_clause) if c_clause else ''
            rows = self.ds.query(
                'SELECT l.id AS contract_line_id, l.contract_id, l.item_id, '
                '       l.uom_id, l.unit_price, l.contract_qty, l.contract_amount, '
                '       l.measure, l.line_from, l.line_to, l.rate_table_id, '
                '       c.supplier_party_id, c.currency_id, c.payment_term_id, '
                '       c.purchase_org_id, c.effective_from, c.effective_to '
                '  FROM purchase_contract_lines l '
                '  JOIN purchase_contracts c ON c.id = l.contract_id '
                " WHERE c.status = 'active' AND l.status = 'active'"
                + c_extra +
                ' ORDER BY l.id ASC', list(c_params))
        except Exception as exc:  # noqa: BLE001 - 合同表缺失 → 无候选
            logger.warning('[req_sourcing] 读取合同候选失败: %s', exc)
            return []
        return [dict(row) for row in rows]

    def _consumed(self):
        qty_map: Dict[str, float] = {}
        amount_map: Dict[str, float] = {}
        try:
            rows = self.ds.query(
                'SELECT source_id, consumed_qty FROM v_doc_flow_consumed_qty '
                'WHERE source_bo = ? AND pool = ?',
                [CONTRACT_LINE_OBJECT, POOL_PURCHASE_CONTRACT])
            qty_map = {_key(r.get('source_id')): float(r.get('consumed_qty') or 0)
                       for r in rows}
        except Exception:  # noqa: BLE001 - 视图缺失 → 按未释放处理
            pass
        try:
            rows = self.ds.query(
                'SELECT source_id, consumed_amount FROM v_doc_flow_consumed_amount '
                'WHERE source_bo = ? AND pool = ?',
                [CONTRACT_LINE_OBJECT, POOL_PURCHASE_CONTRACT])
            amount_map = {_key(r.get('source_id')):
                          float(r.get('consumed_amount') or 0) for r in rows}
        except Exception:  # noqa: BLE001 - 视图缺失 → 按未释放处理
            pass
        return qty_map, amount_map

    # ------------------------------------------------------------------ 单行
    def _best_candidate(self, row: Dict[str, Any],
                        candidates: List[Dict[str, Any]],
                        org_id: Any, supplier_id: Any, currency_id: Any,
                        consumed_qty: Dict[str, float],
                        consumed_amount: Dict[str, float]):
        qty = as_float(row.get('qty')) or 0.0
        item_id = row.get('item_id')
        uom_id = row.get('uom_id')
        need_date = _date(row.get('need_date'))
        reason = None
        best = None
        best_key = None

        for cand in candidates:
            if not _blank(org_id) and _key(cand.get('purchase_org_id')) != _key(org_id):
                reason = reason or 'ORG_MISMATCH'
                continue
            if not _blank(supplier_id) \
                    and _key(cand.get('supplier_party_id')) != _key(supplier_id):
                reason = reason or 'SUPPLIER_MISMATCH'
                continue
            if not _blank(currency_id) \
                    and _key(cand.get('currency_id')) != _key(currency_id):
                reason = reason or 'CURRENCY_MISMATCH'
                continue
            if _blank(item_id) or _blank(cand.get('item_id')) \
                    or _key(cand.get('item_id')) != _key(item_id):
                reason = reason or 'ITEM_MISMATCH'
                continue
            if _blank(uom_id) or _blank(cand.get('uom_id')) \
                    or _key(cand.get('uom_id')) != _key(uom_id):
                reason = reason or 'UOM_MISMATCH'
                continue
            start = _date(cand.get('line_from')) or _date(cand.get('effective_from'))
            end = _date(cand.get('line_to')) or _date(cand.get('effective_to'))
            if need_date and start and need_date < start:
                reason = reason or 'OUT_OF_VALIDITY'
                continue
            if need_date and end and need_date > end:
                reason = reason or 'OUT_OF_VALIDITY'
                continue

            price = self._unit_price(cand, qty)
            measure = str(cand.get('measure') or MEASURE_QUANTITY).lower()
            if measure == MEASURE_VALUE:
                if price is None or price <= 0 or qty <= 0:
                    reason = reason or 'NO_PRICE'
                    continue
                remaining = (as_float(cand.get('contract_amount')) or 0.0) \
                    - consumed_amount.get(_key(cand.get('contract_line_id')), 0.0)
                if remaining + _QTY_EPSILON < qty * price:
                    reason = reason or 'INSUFFICIENT_REMAINING'
                    continue
            else:
                remaining = (as_float(cand.get('contract_qty')) or 0.0) \
                    - consumed_qty.get(_key(cand.get('contract_line_id')), 0.0)
                if remaining + _QTY_EPSILON < qty:
                    reason = reason or 'INSUFFICIENT_REMAINING'
                    continue

            key = (end or _FAR_FUTURE,
                   float('inf') if price is None else price,
                   cand.get('contract_line_id'))
            if best_key is None or key < best_key:
                candidate = dict(cand)
                candidate['unit_price'] = price
                best, best_key = candidate, key

        return best, (reason or 'NO_MATCH')

    def _unit_price(self, cand: Dict[str, Any], qty: float) -> Optional[float]:
        """合同行价格：有阶梯按档位解析，否则用合同行单价。"""
        if not _blank(cand.get('rate_table_id')):
            try:
                from meta.services.purchase_pricing_service import tier_unit_price
                price = tier_unit_price(self.ds, cand.get('rate_table_id'), qty)
            except Exception as exc:  # noqa: BLE001 - 阶梯异常 → 回落行价
                logger.warning('[req_sourcing] 阶梯取价失败 %s: %s',
                               cand.get('rate_table_id'), exc)
                price = None
            if price is not None:
                return price
        return as_float(cand.get('unit_price'))


def resolve_mode(data_source, explicit: Any = None, org_id: Any = None) -> str:
    """外部便捷入口（转单服务用）。"""
    return RequisitionContractSourcing(data_source).resolve_mode(explicit, org_id)


def match_lines(data_source, requisition: Dict[str, Any],
                req_lines: List[Dict[str, Any]],
                header: Dict[str, Any]) -> Dict[str, Any]:
    """外部便捷入口：直接匹配（假定 caller 已判定 mode=auto）。"""
    return RequisitionContractSourcing(data_source).match(
        requisition, req_lines, header)


__all__ = [
    'MODE_AUTO', 'MODE_OFF', 'MODE_PARAM', 'MODES',
    'RequisitionContractSourcing', 'match_lines', 'resolve_mode',
]
