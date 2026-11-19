# -*- coding: utf-8 -*-
"""采购合同行取价动作（Wave B / T5.4）。

复用 `PurchasePricingService` 的取价链路（价格协议 / 采购信息记录），
把合同行映射成服务期望的「订单行 + 订单头」形状：

  purchase_contract_lines.contract_qty → qty
  purchase_contract_lines.contract_id  → order_id
  purchase_contracts.contract_date     → order_date / price_date

写回仅 `unit_price` + `price_source`（合同行没有 `price_trace` 列），
命中来源即写入来源；无命中回落 `manual` 并保留原单价（与 PO 同口径）。

价格阶梯（Wave B）：合同行有 `rate_table_id` 时短路到 `tier_unit_price`，
按 `qty`（缺省合同数量）命中档位；累计口径用合同行已释放量 + 本次量。
"""

import logging
from typing import Any, Dict, Optional

from meta.services.purchase_pricing_service import (
    SOURCE_RATE_TABLE,
    PurchasePricingService,
    tier_unit_price,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)


def _envelope_error(message: str, code: str = None) -> Dict[str, Any]:
    payload = {'success': False, 'data': None, 'message': message}
    if code:
        payload['code'] = code
    return payload


def _get_ds():
    from meta.core.datasource import get_data_source
    from meta.core.db_path import get_meta_db_path
    return get_data_source('sqlite', database=get_meta_db_path())


def _set_user_context():
    """把当前请求用户塞进 BO 框架上下文（审计 / 权限拦截器依赖）。"""
    try:
        from flask import request
        from meta.services.auth_middleware import get_current_user
        from meta.core.bo_framework import bo_framework
        current_user = get_current_user()
        if not current_user:
            return
        bo_framework.set_user_context(
            user_id=current_user.get('user_id'),
            user_name=current_user.get('display_name') or current_user.get(
                'username', 'unknown'),
            ip_address=request.remote_addr,
        )
    except Exception:  # noqa: BLE001 - 无请求上下文（任务链路）时跳过审计用户
        pass


class _ContractLinePricingAdapter(PurchasePricingService):
    """合同行 → 取价服务行形状；仅写回单价与来源。"""

    def _load_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, contract_id AS order_id, item_id, contract_qty AS qty, '
            '       uom_id, unit_price, price_source, rate_table_id, '
            '       NULL AS deliver_to_location_id '
            'FROM purchase_contract_lines WHERE id = ?', [line_id])
        return rows[0] if rows else None

    def _load_order(self, contract_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, contract_no AS order_no, status, '
            '       contract_date AS order_date, contract_date AS price_date, '
            '       currency_id, supplier_party_id, purchase_org_id, '
            '       document_type_id, NULL AS deliver_to_location_id '
            'FROM purchase_contracts WHERE id = ?', [contract_id])
        return rows[0] if rows else None

    def _resolve(self, order: Dict[str, Any], line: Dict[str, Any], qty: float,
                 price_date: Optional[str], location_id: Any, currency: Any,
                 trace: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        rate_table_id = line.get('rate_table_id')
        if rate_table_id not in (None, ''):
            consumed = self._contract_consumed_qty(line.get('id'))
            cumulative = None if consumed is None else consumed + qty
            price = tier_unit_price(self.ds, rate_table_id, qty,
                                    cumulative_qty=cumulative)
            if price is not None:
                trace['tier'] = {'rate_table_id': rate_table_id, 'qty': qty}
                return {'unit_price': price,
                        'price_source': SOURCE_RATE_TABLE,
                        'rate_table_id': rate_table_id}
        return super()._resolve(order, line, qty, price_date, location_id,
                                currency, trace)

    def _contract_consumed_qty(self, contract_line_id: Any) -> Optional[float]:
        """合同行已释放量（doc_flow 池 purchase_contract）；视图缺失 → None。"""
        try:
            rows = self.ds.query(
                'SELECT consumed_qty FROM v_doc_flow_consumed_qty '
                'WHERE source_bo = ? AND source_id = ? AND pool = ?',
                ['purchase_contract_line', str(contract_line_id),
                 'purchase_contract'])
        except Exception:  # noqa: BLE001 - 视图缺失按未释放处理
            return None
        return sum(float(row.get('consumed_qty') or 0) for row in rows)

    def _lines_for_order(self, contract_id: Any):
        return self.ds.query(
            'SELECT id, price_source FROM purchase_contract_lines '
            'WHERE contract_id = ? AND status <> ?', [contract_id, 'cancelled'])

    def _write_line(self, line_id: Any, values: Dict[str, Any]) -> None:
        payload = {k: v for k, v in (values or {}).items()
                   if k in ('unit_price', 'price_source')}
        if not payload:
            return
        columns = ', '.join('{0} = ?'.format(k) for k in payload)
        sql, params = apply_tenant_scope(
            'UPDATE purchase_contract_lines SET {0} WHERE id = ?'.format(columns),
            list(payload.values()) + [line_id], 'purchase_contract_lines',
            data_source=self.ds)
        self.ds.execute(sql, params)

    def _write_order(self, contract_id: Any, values: Dict[str, Any]) -> None:
        # 合同没有 price_list_id 列（Wave B 不落取价表快照）
        return


def purchase_contract_price_line_handler(params: Dict[str, Any],
                                         context=None) -> Dict[str, Any]:
    """BO Action 入口：`purchase_contract.price_line`。"""
    p = params or {}
    line_id = p.get('line_id') or p.get('purchase_contract_line_id') or p.get('id')
    if line_id in (None, ''):
        return _envelope_error('缺少 line_id', 'INVALID_ARGUMENT')

    _set_user_context()
    try:
        result = _ContractLinePricingAdapter(_get_ds()).price_line(
            line_id, force=bool(p.get('force')), qty=p.get('qty'))
    except Exception as e:  # noqa: BLE001 - 取价异常以业务错误返回，不抛穿动作层
        logger.warning('[purchase_contract] 合同行 %s 取价失败: %s', line_id, e)
        return _envelope_error('取价失败: {0}'.format(e), 'PRICING_ERROR')

    if result is None:
        return _envelope_error(
            '该合同行不满足取价条件（仅草稿合同、非手工行、有物料且合同数量 > 0）',
            'NOT_PRICED')
    return {
        'success': True,
        'data': result,
        'message': '已按来源 {0} 取价'.format(result.get('price_source') or 'manual'),
    }
