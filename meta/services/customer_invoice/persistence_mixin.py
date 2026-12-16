# -*- coding: utf-8 -*-
"""[MODULE] 销售发票服务 —— 发票头/行/期次落库与状态写入

[DESCRIPTION] 从 customer_invoice_service.py 抽离（P1-③ 拆分），供 CustomerInvoiceService 继承。
方法体为原样搬迁，逻辑零变更。
"""
import logging
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.rounding import round_amount
from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.customer_invoice.constants import (
    HEADER_TABLE,
    LINE_TABLE,
    SCHEDULE_TABLE
)
from meta.services.customer_invoice.common import (
    CustomerInvoiceError,
    _now,
    _to_decimal,
    _check_line_source_policy
)

logger = logging.getLogger('meta.services.customer_invoice_service')


class InvoicePersistenceMixin:
    """发票头/行/期次落库与状态写入。"""

    def _insert_header(self, row: Dict[str, Any]) -> int:
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            HEADER_TABLE, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = tenant_scoped_execute(self.ds, sql, [self._db_value(row[c]) for c in columns])
        invoice_id = int(getattr(cursor, 'lastrowid', 0) or 0)
        row['id'] = invoice_id
        return invoice_id

    def _line_source_policy(self) -> Dict[str, List[str]]:
        """[FR-8] 读取 YAML `line_source_policy`（元数据单一事实源）。"""
        from meta.core.yaml_loader import (
            get_meta_object,
            get_yaml_schema_dir,
            register_from_directory,
        )

        meta = get_meta_object('customer_invoice')
        if meta is None:
            try:
                register_from_directory(get_yaml_schema_dir())
            except Exception:  # pragma: no cover - 元数据损坏属部署故障
                logger.exception('加载 customer_invoice 元数据失败，行来源策略未启用')
            meta = get_meta_object('customer_invoice')
        return (dict(getattr(meta, 'line_source_policy', None) or {})
                if meta else {})

    def _assert_line_source_policy(self, invoice_id: int,
                                   lines: List[Dict[str, Any]]) -> None:
        """按头表角色快照校验行来源组合（与 YAML 声明一致）。"""
        rows = tenant_scoped_query(self.ds, 
            'SELECT document_category, direction FROM %s WHERE id = ?'
            % HEADER_TABLE, [invoice_id])
        if not rows:
            return
        _check_line_source_policy(
            rows[0].get('document_category'), rows[0].get('direction'),
            lines, self._line_source_policy())

    def _insert_lines(self, invoice_id: int,
                      lines: List[Dict[str, Any]]) -> List[int]:
        self._assert_line_source_policy(invoice_id, lines)
        now = _now()
        line_ids = []
        for index, line in enumerate(lines, start=1):
            row = dict(line)
            row['invoice_id'] = invoice_id
            row['line_no'] = row.get('line_no') or index
            row.setdefault('created_at', now)
            row.setdefault('updated_at', now)
            columns = list(row.keys())
            sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
                LINE_TABLE, ', '.join(columns), ', '.join('?' * len(columns)))
            cursor = tenant_scoped_execute(self.ds, 
                sql, [self._db_value(row[c]) for c in columns])
            line['id'] = int(getattr(cursor, 'lastrowid', 0) or 0)
            line['invoice_id'] = invoice_id
            line_ids.append(line['id'])
        return line_ids

    def _insert_schedule(self, row: Dict[str, Any]) -> int:
        row = dict(row)
        row.pop('id', None)
        columns = list(row.keys())
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            SCHEDULE_TABLE, ', '.join(columns), ', '.join('?' * len(columns)))
        cursor = tenant_scoped_execute(self.ds, sql, [self._db_value(row[c]) for c in columns])
        return int(getattr(cursor, 'lastrowid', 0) or 0)

    def _recalc_impl(self, invoice_id: Any) -> Dict[str, float]:
        header = self._require_header(invoice_id)
        decimals = self._currency_decimals(header.get('currency_id'))
        lines = self._load_invoice_lines(invoice_id)
        net = tax = gross = Decimal('0')
        rounding_diff = Decimal('0')
        discount = surcharge = Decimal('0')
        for line in lines:
            # 重算仅做算术归一；行类型/负数校验在写入时已执行
            # （on-account 贷项行天然为负且无来源键）
            finalized = self._finalize_line(line, validate=False,
                                            decimals=decimals)
            net += finalized['net_amount']
            tax += finalized['tax_amount']
            gross += finalized['gross_amount']
            # 抬头分摊汇总（spec FR-002 规则 2：头 = Σ 行，唯一聚合入口）
            discount += _to_decimal(finalized.get('header_discount_amount'))
            surcharge += _to_decimal(finalized.get('header_surcharge_amount'))
            # 抬头舍入差 = Σ(算术重建净额 - 净额快照)，为分摊/比例拆分留痕
            rounding_diff += (self._rebuild_net(line)
                              - finalized['net_amount'])
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET net_amount = ?, tax_amount = ?, gross_amount = ?, '
                'updated_at = ? WHERE id = ?' % LINE_TABLE,
                [float(finalized['net_amount']), float(finalized['tax_amount']),
                 float(finalized['gross_amount']), _now(), line['id']])
        net = round_amount(net, decimals)
        tax = round_amount(tax, decimals)
        gross = round_amount(gross, decimals)
        rounding_diff = round_amount(rounding_diff, decimals)
        discount = round_amount(discount, decimals)
        surcharge = round_amount(surcharge, decimals)
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET net_amount = ?, tax_amount = ?, gross_amount = ?, '
            'rounding_diff = ?, header_discount_amount = ?, '
            'header_surcharge_amount = ?, updated_at = ? WHERE id = ?'
            % HEADER_TABLE,
            [float(net), float(tax), float(gross), float(rounding_diff),
             float(discount), float(surcharge), _now(), invoice_id])
        return {'net_amount': float(net), 'tax_amount': float(tax),
                'gross_amount': float(gross)}

    def _apply_status(self, header: Dict[str, Any], action: str, *,
                      extra_sets: Optional[Dict[str, Any]] = None) -> None:
        """[P4-0] 提交 / 过账 / 取消统一走 apply_state（读状态 → guard → CAS）。

        红字发票创建时由 draft 直接置 posted，不在声明状态机内，
        仍由 `_write_status` 写入（见 create_red_invoice）。
        """
        apply_state(
            self.ds, 'customer_invoice', HEADER_TABLE, action, header['id'],
            extra_fields=extra_sets,
            error_factory=lambda error: CustomerInvoiceError(
                '发票状态已被并发修改，请刷新后重试', field_name='status',
                rule='INVOICE_STATE_INVALID'))

    def _write_status(self, invoice_id: Any, status: str) -> None:
        tenant_scoped_execute(self.ds, 
            'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
            % HEADER_TABLE, [status, _now(), invoice_id])

    @staticmethod
    def _db_value(value: Any) -> Any:
        if isinstance(value, Decimal):
            return float(value)
        if isinstance(value, date) and not isinstance(value, datetime):
            return value.strftime('%Y-%m-%d')
        return value
