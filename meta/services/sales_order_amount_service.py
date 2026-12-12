# -*- coding: utf-8 -*-
"""销售订单金额 —— W0-R7 / R11 / R12 的计算与快照回写。

依据: meta/schemas/sales_order_line.yaml 头注释「行级口径 ③」
      docs/superpowers/specs/2026-10-24-sales-order-wave0-detailed-plan.md §1.4

口径:
  · 行：net = qty × unit_price + 抬头折扣/附加费分摊额，按订单币种
        decimal_places 四舍五入（R11）；
        tax_base = net；tax = round(tax_base × tax_rate_percent / 100, 精度)；
        gross = net + tax。税率按订单日期从 tax_rates 的生效区间取（R12）。
  · 符号（R3）：订单抬头 order_type.document_category = 'return' 时，
        整行金额乘以 -1；非退货单为正。qty 恒正（R2 由守卫保证）。
  · 抬头（R7）：net/tax/gross 三项 = 该订单所有行的对应项之和。

[D 2026-10-27] 税额舍入方向改为按税码 `tax_code.rounding` 执行（此前一律
  ROUND_HALF_UP，该字段是死字段——配了不生效且静默失效）。精度（位数）仍唯一
  取自币种 `currency.decimal_places`，税码只管方向。
  依据: docs/superpowers/specs/2026-10-27-sales-order-business-type-and-rounding-spec.md
        FR-005 / FR-010

只在行写入（创建 / 更新 / 删除）后调用，属「快照式」回写：下游主数据变动
（税率、物料价）不会触发重算，已确认单据的金额因此保持不变（R9）。

已知边界：与守卫相同，只覆盖 bo_api 写路径。

[P6-B3 2026-12-12] 流程与算术已下沉 `meta/core/amount_writer.py`
（SO / PO / 报价 / 供应商发票共用同一骨架）；本模块只保留销售订单的表名与
列集合（5 个加载/写回钩子），并 re-export `SalesOrderAmountError` /
`compute_line_amounts` / `DEFAULT_DECIMALS`，既有 import 路径不变。
"""

from typing import Any, Dict, Optional

from meta.core.amount_errors import SalesOrderAmountError
from meta.core.amount_writer import (
    DEFAULT_DECIMALS,
    AmountWriter,
    _ZERO,
    _as_float,
    compute_line_amounts,
)
from meta.core.line_items import LineItems
from meta.core.tenant_sql_guard import apply_tenant_scope

__all__ = [
    'DEFAULT_DECIMALS',
    'SalesOrderAmountError',
    'SalesOrderAmountService',
    'compute_line_amounts',
]


class SalesOrderAmountService(AmountWriter):
    """销售订单金额：行重算与抬头汇总回写。

    流程 / 算术钩子见 `meta.core.amount_writer.AmountWriter`；
    覆写 `_load_line` / `_load_order` / `_currency_decimals` /
    `_document_category` / `_lookup_rate_percent` / `_write_line` / `_write_order`
    即可注入测试数据（不依赖真实库）。
    """

    # ---------------- 加载 / 写回（本域表名与列集合） ----------------

    def _load_line(self, line_id: Any) -> Optional[Dict[str, Any]]:
        return LineItems(self.ds, 'sales_order').load_one(
            line_id,
            columns=('id, order_id, qty, unit_price, tax_code_id, '
                     'discount_percent, '
                     'header_discount_amount, header_surcharge_amount'))

    def _load_order(self, order_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.ds.query(
            'SELECT id, document_type_id, order_date, currency_id '
            'FROM sales_orders WHERE id = ?', [order_id])
        return rows[0] if rows else None

    def _sum_lines(self, order_id: Any):
        return LineItems(self.ds, 'sales_order').load(
            order_id, columns='net_amount, tax_amount, gross_amount')

    def _write_line(self, line_id: Any, values: Dict[str, Any]) -> None:
        sql, params = apply_tenant_scope(
            "UPDATE sales_order_lines SET net_amount = ?, tax_base_amount = ?, "
            "tax_rate_percent = ?, tax_amount = ?, gross_amount = ?, "
            "discount_amount = ?, updated_at = datetime('now') WHERE id = ?",
            [_as_float(values['net_amount']), _as_float(values['tax_base_amount']),
             _as_float(values['tax_rate_percent']), _as_float(values['tax_amount']),
             _as_float(values['gross_amount']),
             _as_float(values.get('discount_amount') or _ZERO), line_id],
            'sales_order_lines', data_source=self.ds)
        self.ds.execute(sql, params)

    def _write_order(self, order_id: Any, values: Dict[str, Any]) -> None:
        sql, params = apply_tenant_scope(
            "UPDATE sales_orders SET net_amount = ?, tax_amount = ?, "
            "gross_amount = ?, updated_at = datetime('now') WHERE id = ?",
            [_as_float(values['net_amount']), _as_float(values['tax_amount']),
             _as_float(values['gross_amount']), order_id],
            'sales_orders', data_source=self.ds)
        self.ds.execute(sql, params)