"""销售报价单金额服务（零新增金额引擎）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4 §6.3

做法: 复用 `meta.core.amount_writer.AmountWriter` 的流程与算术内核
（`compute_line_amounts`），只覆写加载 / 汇总 / 写回钩子，把表名切到
报价行 / 报价头。禁止复制公式或新建平行金额服务。
"""

from meta.core.amount_writer import AmountWriter, _as_float
from meta.core.line_items import LineItems
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

QUOTE_TABLE = 'sales_quotations'
LINE_TABLE = 'sales_quotation_lines'


class SalesQuotationAmountService(AmountWriter):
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
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id, document_type_id, quote_date AS order_date, currency_id '
            'FROM %s WHERE id = ?' % QUOTE_TABLE, [order_id])
        return rows[0] if rows else None

    def _sum_lines(self, order_id):
        return LineItems(self.ds, 'sales_quotation').load(
            order_id, columns='net_amount, tax_amount, gross_amount')

    def _write_line(self, line_id, values):
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET net_amount = ?, tax_base_amount = ?, '
            'tax_rate_percent = ?, tax_amount = ?, gross_amount = ?, '
            'discount_amount = ?, '
            "updated_at = datetime('now') WHERE id = ?" % LINE_TABLE,
            [_as_float(values['net_amount']), _as_float(values['tax_base_amount']),
             _as_float(values['tax_rate_percent']), _as_float(values['tax_amount']),
             _as_float(values['gross_amount']),
             _as_float(values.get('discount_amount') or 0), line_id])

    def _write_order(self, order_id, values):
        tenant_scoped_execute(
            self.ds,
            'UPDATE %s SET net_amount = ?, tax_amount = ?, gross_amount = ?, '
            "updated_at = datetime('now') WHERE id = ?" % QUOTE_TABLE,
            [_as_float(values['net_amount']), _as_float(values['tax_amount']),
             _as_float(values['gross_amount']), order_id])
