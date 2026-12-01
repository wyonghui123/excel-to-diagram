"""销售报价单金额服务（零新增金额引擎）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §6.3

做法: 复用 `SalesOrderAmountService` 的算术内核（`compute_line_amounts`），
只覆写加载 / 汇总 / 写回四个钩子，把表名切到报价行 / 报价头。
禁止复制公式或新建平行金额服务。
"""

from meta.core.line_items import LineItems
from meta.services.sales_order_amount_service import SalesOrderAmountService

QUOTE_TABLE = 'sales_quotations'
LINE_TABLE = 'sales_quotation_lines'


def _as_float(value):
    """落库参数：sqlite3 不接受 Decimal / None（无税码时税率为空）。"""
    return None if value is None else float(value)


class SalesQuotationAmountService(SalesOrderAmountService):
    """报价行金额与抬头合计回写（R-SQ-5）。"""

    def _load_line(self, line_id):
        line = LineItems(self.ds, 'sales_quotation').load_one(
            line_id,
            columns=('id, quote_id, qty, unit_price, tax_code_id, '
                     'discount_percent'))
        if line:
            # 基类按 order_id 读取（报价单父键在 YAML 中为 quote_id）
            line['order_id'] = line.get('quote_id')
        return line

    def _load_order(self, order_id):
        rows = self.ds.query(
            'SELECT id, document_type_id, quote_date AS order_date, currency_id '
            'FROM %s WHERE id = ?' % QUOTE_TABLE, [order_id])
        return rows[0] if rows else None

    def _sum_lines(self, order_id):
        return LineItems(self.ds, 'sales_quotation').load(
            order_id, columns='net_amount, tax_amount, gross_amount')

    def _write_line(self, line_id, values):
        self.ds.execute(
            'UPDATE %s SET net_amount = ?, tax_base_amount = ?, '
            'tax_rate_percent = ?, tax_amount = ?, gross_amount = ?, '
            'discount_amount = ?, '
            "updated_at = datetime('now') WHERE id = ?" % LINE_TABLE,
            [_as_float(values['net_amount']), _as_float(values['tax_base_amount']),
             _as_float(values['tax_rate_percent']), _as_float(values['tax_amount']),
             _as_float(values['gross_amount']),
             _as_float(values.get('discount_amount') or 0), line_id])

    def _write_order(self, order_id, values):
        self.ds.execute(
            'UPDATE %s SET net_amount = ?, tax_amount = ?, gross_amount = ?, '
            "updated_at = datetime('now') WHERE id = ?" % QUOTE_TABLE,
            [_as_float(values['net_amount']), _as_float(values['tax_amount']),
             _as_float(values['gross_amount']), order_id])
