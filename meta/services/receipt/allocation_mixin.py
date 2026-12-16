# -*- coding: utf-8 -*-
"""ReceiptAllocationMixin —— 由 receipt_service.py 拆分；方法体原样搬迁。"""

from decimal import Decimal
from typing import (
    Any,
    Dict,
    List,
)

from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query
from meta.services.receipt.common import (
    ReceiptError,
    _allocation_table,
    _dec,
    _q4,
)

class ReceiptAllocationMixin:
    """ReceiptAllocationMixin。"""

    # ------------------------------------------------------------------ 需求分配
    def _write_allocations(self, line: Dict[str, Any], receipt_id: Any,
                           schedule: Dict[str, Any], net: Decimal,
                           tol: Decimal, now: str) -> None:
        """标准单：按 PO 分配剩余量占比拆分（§6.1）。"""
        planned = self._po_allocations(schedule['id'])
        if not planned:
            # 计划行未挂需求分配（如人工建单）⇒ 无需求可追溯，跳过而不拦截
            return
        received = self._received_net_by_demand(schedule['id'])
        remaining = []
        total = Decimal('0')
        for row in planned:
            left = _dec(row.get('qty') or 0) - received.get(row['demand_line_id'], Decimal('0'))
            if left <= 0:
                continue
            remaining.append((row, left))
            total += left
        if total <= 0:
            raise ReceiptError('计划行的需求分配剩余量为 0，无法继续分配',
                               field_name='schedule_id', rule='RC_ALLOC_EXHAUSTED')
        cap = total + _dec(schedule.get('promised_qty') or 0) * tol
        if net > cap:
            raise ReceiptError('收货分配超过 PO 分配剩余量（可分配 %s）' % total,
                               field_name='qty_received', rule='RC_ALLOC_OVER')

        allocated = Decimal('0')
        for idx, (row, left) in enumerate(remaining):
            if idx == len(remaining) - 1:
                part = _q4(net - allocated)
            else:
                part = _q4(net * left / total)
                allocated += part
            self._insert_allocation(row, receipt_id, line, schedule, part, now)

    def _write_reversal_allocations(self, line: Dict[str, Any], red_receipt_id: Any,
                                    schedule: Dict[str, Any], tol: Decimal,
                                    now: str) -> None:
        """红字单：按原行分配逐行取负（§7）。"""
        if not line.get('reversal_of_line_id'):
            return
        source_rows = tenant_scoped_query(self.ds, 
            "SELECT * FROM %s WHERE target_bo = 'receipt' "
            'AND target_line_id = ? ORDER BY id' % _allocation_table(),
            [line['reversal_of_line_id']])
        for row in source_rows:
            self._insert_allocation(row, red_receipt_id, line, schedule,
                                    -_q4(_dec(row.get('qty') or 0)), now)

    def _po_allocations(self, schedule_id: Any) -> List[Dict[str, Any]]:
        return tenant_scoped_query(self.ds, 
            "SELECT * FROM %s WHERE target_bo = 'purchase_order' "
            "AND target_schedule_id = ? AND status = 'active' ORDER BY id"
            % _allocation_table(), [schedule_id])

    def _received_net_by_demand(self, schedule_id: Any) -> Dict[Any, Decimal]:
        rows = tenant_scoped_query(self.ds, 
            "SELECT demand_line_id, COALESCE(SUM(qty), 0) AS total FROM %s "
            "WHERE target_bo = 'receipt' AND target_schedule_id = ? "
            'GROUP BY demand_line_id' % _allocation_table(), [schedule_id])
        return {row['demand_line_id']: _dec(row.get('total') or 0) for row in rows}

    def _insert_allocation(self, source: Dict[str, Any], receipt_id: Any,
                           line: Dict[str, Any], schedule: Dict[str, Any],
                           qty: Decimal, now: str) -> None:
        """整行复制 PO 分配的需求 / 成本字段，只换 target_* 与 qty。"""
        tenant_scoped_execute(self.ds, 
            'INSERT INTO %s (demand_bo, demand_id, demand_line_id, demand_line_no, '
            'demand_need_date, project_id, project_task_id, target_bo, target_id, '
            'target_line_id, target_schedule_id, qty, uom_id, allocated_amount, '
            'cost_center_id, expense_account_code, asset_category_code, '
            'charge_basis, status, created_at, updated_at) '
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'receipt', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "'active', ?, ?)" % _allocation_table(),
            [source.get('demand_bo'), source.get('demand_id'),
             source.get('demand_line_id'), source.get('demand_line_no'),
             source.get('demand_need_date'), source.get('project_id'),
             source.get('project_task_id'), receipt_id, line.get('id'),
             schedule['id'], float(qty), source.get('uom_id'),
             source.get('allocated_amount'), source.get('cost_center_id'),
             source.get('expense_account_code'),
             source.get('asset_category_code'),
             source.get('charge_basis') or 'inventory', now, now])
