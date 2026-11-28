# -*- coding: utf-8 -*-
"""工序委外事务层 —— 发料 / 收货回冲 / 退料 / 冲销的唯一写入口。

依据: docs/specs/spec-outsourcing-operation-2026-11-28.md v1.3
  §17.3 方法清单 / §17.4 发料 / §17.5 收货回冲 / §17.6 退料 / §17.7 冲销
  R-OS-01 ~ R-OS-17（§12 规则表）

口径（与 spec 的差异及原因）:
  ① 库存余额投影按 direction 记符号（in 加 / out 减），而 spec §17.4 要求
     发料分录 direction='out' 且落在供应商保管段。若只落一条 out 分录，
     供应商保管余额首次发料即为负，与 R-OS-08 冲突。因此发料/退料按
     「本厂库位 ↔ 供应商库位」成对过账：
       发料: ISSUE_TO_SUBCONTRACTOR(out @本厂 owned)
           + RCV_TO(in @供应商库位 supplier_custody)
       退料: ISSUE_TO_SHIP(out @供应商库位 supplier_custody)
           + RETURN_FROM_SUBCONTRACTOR(in @本厂 owned)
     耗用 / 报废是保管段内的净出库，单条 out 分录即可，语义与 spec 一致。
  ② §14.4 要求 qty_* 投影只经 apply_projection 写；当前
     meta/core/status_projection.py 只支持字符串状态投影，无法写数量。
     故数量投影由本服务在事务内回填，且一律以事实表聚合结果为准（SS11）。
  ③ 幂等键严格使用 uq_inv_tx_source_line (tenant, source_event_key,
     source_line_id)。同一条单据行拆成两条分录时，第二条事件键追加
     ':custody' 后缀，避免撞唯一键；冲销逐条使用 'reversal:<原键>'。
"""

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.asset_rule_params import (
    PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
    PARAM_OVER_ISSUE_TOLERANCE_PCT,
)
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.document_number_service import DocumentNumberService
from meta.services.inventory_guard_service import INV_NEGATIVE_STOCK, InventoryError
from meta.services.inventory_posting_service import InventoryPostingService
from meta.services.stock_segment_service import (
    SEGMENT_OWNED, SEGMENT_SUPPLIER_CUSTODY,
)
from meta.services.subcontract_pricing_service import SubcontractPricingService

logger = logging.getLogger(__name__)

#: §3.9 委外专用移动类型（v397 播种）
TXN_ISSUE = 'ISSUE_TO_SUBCONTRACTOR'
TXN_CONSUME = 'CONSUME'
TXN_RETURN = 'RETURN_FROM_SUBCONTRACTOR'
TXN_SCRAP = 'SCRAP_AT_SUPPLIER'
#: 结算保管段的镜像分录沿用标准移库类型（见模块头注 ①）
TXN_TRANSFER_IN = 'RCV_TO'
TXN_TRANSFER_OUT = 'ISSUE_TO_SHIP'

EVENT_ISSUE = 'subcontract_issue'
EVENT_CONSUME = 'subcontract_consume'
EVENT_SCRAP = 'subcontract_scrap'
EVENT_RETURN = 'subcontract_return'

_EPS = 1e-6


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def _day(value: Any = None) -> str:
    if _blank(value):
        return date.today().strftime('%Y-%m-%d')
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, date):
        return value.strftime('%Y-%m-%d')
    return str(value)[:10]


def _qty(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


class SubcontractError(ValueError):
    """委外域业务错误；`rule` 为 spec §12 的稳定规则码。"""

    def __init__(self, rule: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (rule, message))
        self.rule = rule
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.rule, 'message': self.message,
                'details': self.details, 'success': False}


class SubcontractService:
    """委外工序事务服务。

    `posting` / `pricing` 可注入替身；默认真实实现。
    """

    def __init__(self, data_source, posting=None, pricing=None):
        self.ds = data_source
        self.posting = posting or InventoryPostingService(data_source)
        self.pricing = pricing or SubcontractPricingService(data_source)
        self.parameters = ControlParameterResolver(data_source)

    # ------------------------------------------------------------------
    # PO 行（R-OS-01/02/03/04 + 价格快照）
    # ------------------------------------------------------------------
    def create_po_line(self, po_id: int, operation_id: int, item_id: int,
                       qty: Any = None, unit_price: Any = None,
                       uom_id: Any = None, transaction_date: Any = None,
                       line_no: Any = None) -> Dict[str, Any]:
        operation, work_order = self._operation(operation_id)
        supplier_id = self._supplier(operation)
        po = self._load('purchase_orders', po_id, 'OS_PO_NOT_FOUND', '采购订单')
        if _int(po.get('supplier_party_id')) != supplier_id:
            raise SubcontractError(
                'OS_SUPPLIER_MISMATCH', 'PO 供应商与工序指定供应商不一致',
                {'po_id': po_id, 'po_supplier_id': po.get('supplier_party_id'),
                 'operation_supplier_id': supplier_id})
        if po.get('status') in ('closed', 'cancelled'):
            raise SubcontractError('OS_PO_CLOSED', '采购订单已关闭，不能新增委外行',
                                   {'po_id': po_id, 'status': po.get('status')})

        exists = self.ds.query(
            'SELECT id FROM purchase_order_lines '
            'WHERE work_order_operation_id = ? AND status = ? LIMIT 1',
            [operation_id, 'open'])
        if exists:
            raise SubcontractError(
                'OS_OPEN_PO_EXISTS', '同一工序已存在未关闭的委外 PO 行',
                {'operation_id': operation_id, 'po_line_id': exists[0]['id']})

        item = self._load('items', item_id, 'OS_ITEM_NOT_FOUND', '物料')
        if item.get('item_type') != 'service':
            raise SubcontractError(
                'OS_LINE_SCOPE_INVALID', '委外工序 PO 行必须是服务类物料',
                {'item_id': item_id, 'item_type': item.get('item_type')})

        line_type = self.ds.query(
            'SELECT id FROM type_definitions '
            "WHERE scope_bo = 'purchase_order' AND level = 'line' "
            "AND line_category = 'subcontract' AND status = 'active' "
            'ORDER BY id LIMIT 1')
        if not line_type:
            raise SubcontractError(
                'OS_LINE_SCOPE_INVALID', '未配置委外 PO 行类型（line_category=subcontract）')

        quantity = _qty(qty)
        if quantity <= 0:
            quantity = _qty(operation.get('qty_subcontracted'))
        if quantity <= 0:
            quantity = _qty(work_order.get('planned_qty'))
        if quantity <= 0:
            raise SubcontractError('OS_LINE_SCOPE_INVALID',
                                   '无法确定委外数量，请显式传入 qty')

        price = _qty(unit_price)
        price_source = 'manual' if not _blank(unit_price) else None
        trace: Optional[Dict[str, Any]] = None
        if _blank(unit_price):
            resolved = self.pricing.resolve(
                supplier_id, item_id, 'good', on_date=transaction_date,
                is_rework=str(work_order.get('source_demand_type') or '') == 'rework')
            if resolved.get('matched'):
                price = _qty(resolved.get('unit_price'))
                price_source = 'rate_table'
                trace = resolved
        if price_source is None:
            price_source = 'manual'

        order_line_no = str(line_no) if line_no is not None \
            else self._next_line_no(po_id)
        payload = {
            'order_id': po_id,
            'line_no': order_line_no,
            'line_type_id': line_type[0]['id'],
            'item_id': item_id,
            'description': item.get('name'),
            'qty': quantity,
            'uom_id': _int(uom_id) or _int(item.get('base_uom')),
            'unit_price': price,
            'net_amount': round(quantity * price, 6),
            'subcontract_fee_basis': 'per_unit',
            'component_issue_required': 0,
            'subcontract_scope': 'operation',
            'work_order_operation_id': operation_id,
            'price_source': price_source,
            'price_trace': json.dumps(trace, ensure_ascii=False)
            if trace else None,
            'status': 'open',
            'fulfillment_status': 'open',
        }
        with self.ds.transaction():
            line_id = self.ds.insert('purchase_order_lines', payload)
            self._recalc_operation(operation_id)
        return {'po_line_id': line_id, 'order_id': po_id,
                'line_no': order_line_no, 'qty': quantity,
                'unit_price': price, 'price_source': price_source}

    # ------------------------------------------------------------------
    # 发料（R-OS-05/06/07 + 超发容差）
    # ------------------------------------------------------------------
    def issue_materials(self, operation_id: int, lines: List[Dict[str, Any]],
                        issue_date: Any = None,
                        remark: Optional[str] = None,
                        from_location_id: Any = None,
                        created_by: Optional[str] = None) -> Dict[str, Any]:
        if not lines:
            raise SubcontractError('OS_ISSUE_EMPTY', '发料明细不能为空')
        operation, work_order = self._operation(operation_id)
        supplier_id = self._supplier(operation)
        supplier_location = self._supplier_location(supplier_id)
        plant_location = self._plant_location(
            _int(supplier_location.get('org_id')), from_location_id)
        actual_date = _day(issue_date)

        prepared = []
        for raw in lines:
            component = self._load('work_order_components',
                                   raw.get('component_id'),
                                   'OS_COMPONENT_NOT_FOUND', '用料行')
            if _int(component.get('work_order_id')) != _int(work_order.get('id')):
                raise SubcontractError(
                    'OS_COMPONENT_NOT_FOUND', '用料行不属于该工单',
                    {'component_id': component.get('id'),
                     'work_order_id': work_order.get('id')})
            quantity = _qty(raw.get('qty'))
            if quantity <= 0:
                raise SubcontractError('OS_QTY_INVALID', '发料数量必须大于 0',
                                       {'component_id': component.get('id')})
            from_loc = self._load(
                'locations', raw.get('from_location_id') or plant_location.get('id'),
                'OS_LOCATION_NOT_FOUND', '发料库位')
            self._assert_issue_limit(operation, work_order, component,
                                     quantity, raw)
            prepared.append((component, quantity, from_loc, raw))

        issue_no = self._allocate_no('inventory_issue', 'SCO',
                                     'inventory_issues', 'issue_no', actual_date)
        org_id = _int(plant_location.get('org_id'))
        result_lines: List[Dict[str, Any]] = []
        transactions: List[Dict[str, Any]] = []
        with self.ds.transaction():
            issue_id = self.ds.insert('inventory_issues', {
                'issue_no': issue_no,
                'issue_date': actual_date,
                'org_id': org_id,
                'location_id': plant_location['id'],
                'issue_type': 'subcontract_issue',
                'source_doc_type': 'work_order_operation',
                'source_doc_id': operation_id,
                'status': 'issued',
                'remark': remark,
                'created_by': created_by,
            })
            for index, (component, quantity, from_loc, raw) in enumerate(prepared, 1):
                issue_line_id = self.ds.insert('inventory_issue_lines', {
                    'inventory_issue_id': issue_id,
                    'line_no': index * 10,
                    'item_id': component.get('component_item_id'),
                    'uom_id': self._item_uom(component.get('component_item_id')),
                    'qty': quantity,
                    'issued_qty': quantity,
                    'from_location_id': from_loc['id'],
                    'to_location_id': supplier_location['id'],
                    'work_order_operation_id': operation_id,
                    'batch_id': raw.get('batch_id'),
                    'line_status': 'issued',
                })
                event_key = '%s:%s' % (EVENT_ISSUE, issue_id)
                group = 'SC-ISSUE-%s' % issue_id
                base_entry = {
                    'transaction_type': TXN_ISSUE,
                    'org_id': org_id,
                    'location_id': from_loc['id'],
                    'item_id': component.get('component_item_id'),
                    'qty': quantity,
                    'batch_id': raw.get('batch_id'),
                    'stock_status': raw.get('stock_status') or 'unrestricted',
                    'stock_segment_type': SEGMENT_OWNED,
                    'source_line_id': issue_line_id,
                    'transfer_group_id': group,
                    'remark': remark,
                }
                custody_entry = dict(base_entry)
                custody_entry.update({
                    'transaction_type': TXN_TRANSFER_IN,
                    'location_id': supplier_location['id'],
                    'stock_segment_type': SEGMENT_SUPPLIER_CUSTODY,
                    'custodian_party_id': supplier_id,
                })
                posted = self._post(
                    [custody_entry], {
                        'source_doc_type': 'inventory_issue',
                        'source_doc_id': issue_id,
                        'source_event_key': event_key + ':custody',
                        'transaction_date': actual_date,
                        'remark': remark,
                        'created_by': created_by,
                    })
                posted_out = self._post(
                    [base_entry], {
                        'source_doc_type': 'inventory_issue',
                        'source_doc_id': issue_id,
                        'source_event_key': event_key,
                        'transaction_date': actual_date,
                        'remark': remark,
                        'created_by': created_by,
                    })
                transactions.extend(posted.get('transactions') or [])
                transactions.extend(posted_out.get('transactions') or [])
                self._add_projection('work_order_components',
                                     component['id'], 'qty_issued', quantity)
                result_lines.append({'issue_line_id': issue_line_id,
                                     'component_id': component['id'],
                                     'qty': quantity})
            self._recalc_operation(operation_id)
        return {'issue_id': issue_id, 'issue_no': issue_no,
                'lines': result_lines, 'transactions': transactions}

    # ------------------------------------------------------------------
    # 收货回冲（CONSUME + 报废）
    # ------------------------------------------------------------------
    def receive_and_consume(self, receipt_lines: List[Dict[str, Any]],
                            receipt_date: Any = None,
                            delivery_id: Any = None,
                            remark: Optional[str] = None,
                            created_by: Optional[str] = None) -> Dict[str, Any]:
        if not receipt_lines:
            raise SubcontractError('OS_RECEIPT_EMPTY', '收货明细不能为空')
        actual_date = _day(receipt_date)
        results: List[Dict[str, Any]] = []
        transactions: List[Dict[str, Any]] = []

        with self.ds.transaction():
            current_delivery = delivery_id
            for raw in receipt_lines:
                operation_id = raw.get('work_order_operation_id')
                operation, work_order = self._operation(operation_id)
                supplier_id = self._supplier(operation)
                supplier_location = self._supplier_location(supplier_id)
                po_line = self._open_po_line(operation_id,
                                             raw.get('order_line_id'))
                if current_delivery in (None, ''):
                    current_delivery = self._create_delivery(
                        po_line, supplier_id, raw, actual_date, created_by)
                delivery_line_id = self._create_delivery_line(
                    current_delivery, po_line, operation_id, raw)

                qty_received = _qty(raw.get('qty_received'))
                if qty_received <= 0:
                    raise SubcontractError('OS_QTY_INVALID',
                                           '收货数量必须大于 0',
                                           {'operation_id': operation_id})
                defect_type = raw.get('defect_type') or 'good'
                qty_rejected = _qty(raw.get('qty_rejected'))
                if defect_type == 'good':
                    qty_good = max(qty_received - qty_rejected, 0.0)
                else:
                    qty_good = 0.0

                components = self._receipt_components(
                    work_order, operation, raw)
                consumed = []
                for component in components:
                    qty_per = _qty(component.get('qty_per'))
                    consume_qty = round(qty_per * qty_good, 6)
                    if consume_qty > 0:
                        self._post_custody_out(
                            component.get('component_item_id'),
                            consume_qty, supplier_location, supplier_id,
                            raw.get('batch_id'), component['id'],
                            '%s:%s' % (EVENT_CONSUME, delivery_line_id),
                            'work_order_operation', operation_id,
                            actual_date, remark, created_by)
                        self._add_projection('work_order_components',
                                             component['id'],
                                             'qty_consumed', consume_qty)
                        consumed.append({'component_id': component['id'],
                                         'qty': consume_qty})
                    scrap_qty = 0.0
                    if (raw.get('rejection_disposition') == 'scrap'
                            and qty_rejected > 0):
                        scrap_qty = round(qty_per * qty_rejected, 6)
                    if scrap_qty > 0:
                        self._post_custody_out(
                            component.get('component_item_id'),
                            scrap_qty, supplier_location, supplier_id,
                            raw.get('batch_id'), component['id'],
                            '%s:%s' % (EVENT_SCRAP, delivery_line_id),
                            'work_order_operation', operation_id,
                            actual_date, remark, created_by)
                transactions.extend(
                    self._recent_transactions(
                        ('%s:%s' % (EVENT_CONSUME, delivery_line_id),
                         '%s:%s' % (EVENT_SCRAP, delivery_line_id))))
                results.append({'delivery_id': current_delivery,
                                'delivery_line_id': delivery_line_id,
                                'qty_good': qty_good,
                                'qty_rejected': qty_rejected,
                                'consumed': consumed})
                self._recalc_operation(operation_id)
        return {'delivery_id': current_delivery, 'lines': results,
                'transactions': transactions}

    # ------------------------------------------------------------------
    # 退料（R-OS-15：退料量 ≤ 供应商处余额）
    # ------------------------------------------------------------------
    def return_materials(self, operation_id: int,
                         lines: List[Dict[str, Any]],
                         return_date: Any = None,
                         remark: Optional[str] = None,
                         to_location_id: Any = None,
                         created_by: Optional[str] = None) -> Dict[str, Any]:
        if not lines:
            raise SubcontractError('OS_RETURN_EMPTY', '退料明细不能为空')
        operation, work_order = self._operation(operation_id)
        supplier_id = self._supplier(operation)
        supplier_location = self._supplier_location(supplier_id)
        plant_location = self._plant_location(
            _int(supplier_location.get('org_id')), to_location_id)
        actual_date = _day(return_date)

        results: List[Dict[str, Any]] = []
        transactions: List[Dict[str, Any]] = []
        with self.ds.transaction():
            for raw in lines:
                component = self._load('work_order_components',
                                       raw.get('component_id'),
                                       'OS_COMPONENT_NOT_FOUND', '用料行')
                if _int(component.get('work_order_id')) != _int(work_order.get('id')):
                    raise SubcontractError(
                        'OS_COMPONENT_NOT_FOUND', '用料行不属于该工单',
                        {'component_id': component.get('id')})
                quantity = _qty(raw.get('qty'))
                if quantity <= 0:
                    raise SubcontractError('OS_QTY_INVALID',
                                           '退料数量必须大于 0',
                                           {'component_id': component.get('id')})
                balance = self._custody_balance(
                    supplier_location['id'],
                    component.get('component_item_id'),
                    raw.get('batch_id'), supplier_id)
                if quantity - balance > _EPS:
                    raise SubcontractError(
                        'OS_RETURN_EXCEEDS_BALANCE',
                        '退料数量超过供应商处余额（R-OS-15）',
                        {'component_id': component.get('id'),
                         'qty': quantity, 'balance': balance})

                seq = self._return_seq(operation_id, component['id'])
                event_key = '%s:%s:%s:%s' % (EVENT_RETURN, operation_id,
                                             component['id'], seq)
                group = 'SC-RETURN-%s-%s' % (operation_id, seq)
                custody_entry = {
                    'transaction_type': TXN_TRANSFER_OUT,
                    'org_id': supplier_location.get('org_id'),
                    'location_id': supplier_location['id'],
                    'item_id': component.get('component_item_id'),
                    'qty': quantity,
                    'batch_id': raw.get('batch_id'),
                    'stock_status': 'unrestricted',
                    'stock_segment_type': SEGMENT_SUPPLIER_CUSTODY,
                    'custodian_party_id': supplier_id,
                    'source_line_id': component['id'],
                    'transfer_group_id': group,
                    'remark': remark,
                }
                plant_entry = {
                    'transaction_type': TXN_RETURN,
                    'org_id': plant_location.get('org_id'),
                    'location_id': plant_location['id'],
                    'item_id': component.get('component_item_id'),
                    'qty': quantity,
                    'batch_id': raw.get('batch_id'),
                    'stock_status': 'unrestricted',
                    'stock_segment_type': SEGMENT_OWNED,
                    'source_line_id': component['id'],
                    'transfer_group_id': group,
                    'remark': remark,
                }
                source = {
                    'source_doc_type': 'work_order_operation',
                    'source_doc_id': operation_id,
                    'transaction_date': actual_date,
                    'remark': remark,
                    'created_by': created_by,
                }
                posted_out = self._post(
                    [custody_entry],
                    dict(source, source_event_key=event_key + ':custody'))
                posted_in = self._post(
                    [plant_entry], dict(source, source_event_key=event_key))
                transactions.extend(posted_out.get('transactions') or [])
                transactions.extend(posted_in.get('transactions') or [])
                self._add_projection('work_order_components',
                                     component['id'], 'qty_returned', quantity)
                results.append({'component_id': component['id'],
                                'qty': quantity, 'event_key': event_key})
        return {'lines': results, 'transactions': transactions}

    # ------------------------------------------------------------------
    # 冲销（§17.7：按分组级联，收货类按事件键前缀）
    # ------------------------------------------------------------------
    def reverse_transaction(self, transaction_id: int,
                            transaction_date: Any = None,
                            remark: Optional[str] = None,
                            created_by: Optional[str] = None) -> Dict[str, Any]:
        original = self.ds.find_by_id('inventory_transactions', transaction_id)
        if not original:
            raise SubcontractError('OS_TX_NOT_FOUND', '库存分录不存在',
                                   {'transaction_id': transaction_id})
        if not _blank(original.get('reversal_of_transaction_id')):
            raise SubcontractError('OS_TX_IS_REVERSAL', '冲销分录不能再被冲销',
                                   {'transaction_id': transaction_id})

        targets = self._reversal_targets(original)
        receipt_line_ids = set()
        for tx in targets:
            key = str(tx.get('source_event_key') or '')
            if key.startswith(EVENT_CONSUME + ':') or \
                    key.startswith(EVENT_SCRAP + ':'):
                receipt_line_ids.add(_int(key.split(':', 1)[1]))
        self._assert_not_invoiced(receipt_line_ids)

        actual_date = _day(transaction_date)
        reversed_ids: List[int] = []
        existing_ids: List[int] = []
        with self.ds.transaction():
            for tx in targets:
                result = self.posting.reverse(
                    [tx['id']], {
                        'source_doc_type': 'inventory_transaction',
                        'source_doc_id': tx['id'],
                        'source_event_key': 'reversal:%s'
                        % (tx.get('source_event_key') or tx['id']),
                        'transaction_date': actual_date,
                        'remark': remark,
                        'created_by': created_by,
                    })
                reversed_ids.extend(
                    row['id'] for row in (result.get('transactions') or []))
                existing_ids.extend(
                    row['id'] for row in (result.get('existing') or []))
            self._refresh_projections_after_reversal(targets)
        return {'reversed': reversed_ids, 'existing': existing_ids,
                'targets': [tx['id'] for tx in targets]}

    # ------------------------------------------------------------------
    # 主数据校验
    # ------------------------------------------------------------------
    def _load(self, table: str, pk: Any, rule: str, label: str) -> Dict[str, Any]:
        if _blank(pk):
            raise SubcontractError(rule, '%s 主键为空' % label)
        row = self.ds.find_by_id(table, pk)
        if not row:
            raise SubcontractError(rule, '%s %s 不存在' % (label, pk),
                                   {'table': table, 'id': pk})
        return row

    def _operation(self, operation_id: Any):
        operation = self._load('work_order_operations', operation_id,
                               'OS_OPERATION_NOT_FOUND', '工序')
        if not _int(operation.get('is_outside_processing')):
            raise SubcontractError(
                'OS_OPERATION_NOT_OUTSOURCED', '工序未标记为委外',
                {'operation_id': operation_id})
        work_order = self._load('work_orders', operation.get('work_order_id'),
                               'OS_WORK_ORDER_NOT_FOUND', '工单')
        return operation, work_order

    def _supplier(self, operation: Dict[str, Any]) -> int:
        supplier_id = _int(operation.get('planned_subcontractor_party_id'))
        if not supplier_id:
            raise SubcontractError(
                'OS_SUPPLIER_REQUIRED', '委外工序未指定供应商',
                {'operation_id': operation.get('id')})
        party = self._load('parties', supplier_id, 'OS_SUPPLIER_NOT_FOUND', '供应商')
        if str(party.get('status') or 'active') != 'active':
            raise SubcontractError(
                'OS_SUPPLIER_INACTIVE', '供应商未启用',
                {'supplier_id': supplier_id, 'status': party.get('status')})
        relation = self.ds.query(
            "SELECT id FROM party_relations WHERE party2_id = ? "
            "AND role = 'vendor' AND status = 'active' LIMIT 1", [supplier_id])
        if not relation:
            raise SubcontractError(
                'OS_SUPPLIER_INACTIVE', '供应商缺少有效的 vendor 关系',
                {'supplier_id': supplier_id})
        return supplier_id

    def _supplier_location(self, supplier_id: int) -> Dict[str, Any]:
        rows = self.ds.query(
            'SELECT l.* FROM vendor_accounts va '
            'JOIN party_relations pr ON pr.id = va.relation_id '
            'JOIN locations l ON l.id = va.default_outsourcing_location_id '
            "WHERE pr.party2_id = ? AND pr.role = 'vendor' "
            "AND pr.status = 'active' ORDER BY l.id LIMIT 1", [supplier_id])
        if not rows:
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID', '供应商未配置默认委外库位',
                {'supplier_id': supplier_id})
        location = rows[0]
        if location.get('location_type') != 'supplier_site' \
                or location.get('status') != 'active':
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID',
                '委外库位必须为启用状态的 supplier_site',
                {'location_id': location.get('id'),
                 'location_type': location.get('location_type'),
                 'status': location.get('status')})
        if _int(location.get('party_id')) != supplier_id:
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID',
                '委外库位的 party_id 必须等于供应商',
                {'location_id': location.get('id'),
                 'party_id': location.get('party_id'),
                 'supplier_id': supplier_id})
        return location

    def _plant_location(self, org_id: int, override: Any = None) -> Dict[str, Any]:
        if not _blank(override):
            return self._load('locations', override, 'OS_LOCATION_NOT_FOUND', '库位')
        org = self.ds.find_by_id('orgs', org_id) or {}
        location_id = org.get('default_inventory_location_id')
        if _blank(location_id):
            rows = self.ds.query(
                "SELECT id FROM locations WHERE org_id = ? AND status = 'active' "
                "AND location_type = 'warehouse' ORDER BY id LIMIT 1", [org_id])
            location_id = rows[0]['id'] if rows else None
        if _blank(location_id):
            raise SubcontractError(
                'OS_LOCATION_NOT_FOUND', '组织 %s 未配置可用库存库位' % org_id,
                {'org_id': org_id})
        return self._load('locations', location_id, 'OS_LOCATION_NOT_FOUND', '库位')

    def _item_uom(self, item_id: Any) -> int:
        item = self._load('items', item_id, 'OS_ITEM_NOT_FOUND', '物料')
        uom_id = _int(item.get('base_uom'))
        if not uom_id:
            raise SubcontractError('OS_ITEM_NOT_FOUND', '物料缺少基本计量单位',
                                   {'item_id': item_id})
        return uom_id

    # ------------------------------------------------------------------
    # 单据辅助
    # ------------------------------------------------------------------
    def _next_line_no(self, po_id: int) -> str:
        rows = self.ds.query(
            'SELECT MAX(CAST(line_no AS INTEGER)) AS no FROM purchase_order_lines '
            'WHERE order_id = ?', [po_id])
        current = _int(rows[0].get('no')) if rows else 0
        return str(current + 10)

    def _allocate_no(self, object_type: str, prefix: str, table: str,
                     column: str, on_date: Any) -> str:
        """配置了编号序列时走 DocumentNumberService，否则按日期兜底。"""
        try:
            number = DocumentNumberService(self.ds).allocate_for(
                object_type, {'issue_date': _day(on_date),
                              'delivery_date': _day(on_date),
                              'order_date': _day(on_date)})
            if number:
                return number
        except Exception as error:  # noqa: BLE001 - 未配置序列/表缺失均回落
            logger.debug('[subcontract] 取号回落: %s', error)
        day = _day(on_date).replace('-', '')
        rows = self.ds.query(
            'SELECT %s AS no FROM %s WHERE %s LIKE ? ORDER BY id DESC LIMIT 1'
            % (column, table, column), [prefix + day + '%'])
        seq = 1
        if rows and rows[0].get('no'):
            tail = str(rows[0]['no'])[len(prefix) + len(day):]
            seq = _int(tail) + 1
        return '%s%s%04d' % (prefix, day, seq)

    def _open_po_line(self, operation_id: Any, order_line_id: Any = None
                      ) -> Dict[str, Any]:
        if not _blank(order_line_id):
            return self._load('purchase_order_lines', order_line_id,
                              'OS_PO_LINE_NOT_FOUND', 'PO 行')
        rows = self.ds.query(
            'SELECT * FROM purchase_order_lines '
            'WHERE work_order_operation_id = ? AND status = ? '
            'ORDER BY id DESC LIMIT 1', [operation_id, 'open'])
        if not rows:
            raise SubcontractError(
                'OS_PO_LINE_NOT_FOUND', '工序没有未关闭的委外 PO 行',
                {'operation_id': operation_id})
        return rows[0]

    def _create_delivery(self, po_line: Dict[str, Any], supplier_id: int,
                         raw: Dict[str, Any], on_date: Any,
                         created_by: Optional[str]) -> int:
        delivery_no = self._allocate_no('delivery', 'SCD', 'deliveries',
                                        'delivery_no', on_date)
        return self.ds.insert('deliveries', {
            'delivery_no': delivery_no,
            'doc_type': 'subcontract_receipt',
            'direction': 'inbound',
            'order_id': po_line.get('order_id'),
            'from_party_id': supplier_id,
            'to_location_id': raw.get('putaway_location_id'),
            'planned_date': on_date,
            'arrived_at': on_date,
            'status': 'arrived',
            'source_doc_type': 'work_order_operation',
            'source_doc_id': raw.get('work_order_operation_id'),
            'created_by': created_by,
        })

    def _create_delivery_line(self, delivery_id: int, po_line: Dict[str, Any],
                              operation_id: Any, raw: Dict[str, Any]) -> int:
        rows = self.ds.query(
            'SELECT MAX(line_no) AS no FROM delivery_lines WHERE delivery_id = ?',
            [delivery_id])
        line_no = (_int(rows[0].get('no')) if rows else 0) + 10
        return self.ds.insert('delivery_lines', {
            'delivery_id': delivery_id,
            'line_no': line_no,
            'order_id': po_line.get('order_id'),
            'order_line_id': po_line.get('id'),
            'item_id': raw.get('item_id') or po_line.get('item_id'),
            'uom_id': raw.get('uom_id') or po_line.get('uom_id'),
            'planned_qty': _qty(raw.get('qty_received')),
            'arrived_qty': _qty(raw.get('qty_received')),
            'rejected_qty': _qty(raw.get('qty_rejected')),
            'rejection_disposition': raw.get('rejection_disposition'),
            'work_order_operation_id': operation_id,
            'defect_type': raw.get('defect_type') or 'good',
            'putaway_location_id': raw.get('putaway_location_id'),
            'status': 'arrived',
        })

    def _receipt_components(self, work_order: Dict[str, Any],
                            operation: Dict[str, Any],
                            raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        component_ids = raw.get('component_ids')
        if raw.get('component_id'):
            component_ids = [raw.get('component_id')]
        if component_ids:
            return [self._load('work_order_components', cid,
                               'OS_COMPONENT_NOT_FOUND', '用料行')
                    for cid in component_ids]
        rows = self.ds.query(
            'SELECT * FROM work_order_components WHERE work_order_id = ? '
            'ORDER BY id', [work_order.get('id')])
        seq = operation.get('seq')
        selected = [row for row in rows
                    if row.get('operation_seq') in (None, '', seq)]
        if not selected:
            raise SubcontractError(
                'OS_COMPONENT_NOT_FOUND', '工单未维护用料清单',
                {'work_order_id': work_order.get('id')})
        return selected

    # ------------------------------------------------------------------
    # 发料限制（R-OS-05 + 容差 / 补料任务）
    # ------------------------------------------------------------------
    def _assert_issue_limit(self, operation: Dict[str, Any],
                            work_order: Dict[str, Any],
                            component: Dict[str, Any], quantity: float,
                            raw: Dict[str, Any]) -> None:
        required = _qty(component.get('qty_required'))
        if required <= 0:
            required = _qty(component.get('qty_per')) * _qty(
                work_order.get('planned_qty'))
        if required <= 0:
            return
        issued = self._issued_qty(operation.get('id'),
                                  component.get('component_item_id'))
        total = issued + quantity
        if total - required <= _EPS:
            return
        task_id = raw.get('over_issue_task_id') \
            or component.get('over_issue_task_id')
        if _blank(task_id):
            raise SubcontractError(
                'OS_ISSUE_OVER_LIMIT', '超发必须关联已审批补料任务',
                {'component_id': component['id'], 'required': required,
                 'issued': issued, 'qty': quantity})
        task = self.ds.find_by_id('tasks', task_id)
        if not task or str(task.get('status')) in ('cancelled', 'void'):
            raise SubcontractError(
                'OS_ISSUE_OVER_LIMIT', '补料任务无效',
                {'component_id': component['id'], 'task_id': task_id})

        tolerance = self.parameters.resolve(
            PARAM_OVER_ISSUE_TOLERANCE_PCT,
            {'org_id': work_order.get('org_id'),
             'item_id': component.get('component_item_id')})
        tolerance = _qty(tolerance)
        if total > required * (1 + tolerance / 100.0) + _EPS:
            raise SubcontractError(
                'OS_ISSUE_OVER_LIMIT', '超发数量超出容差',
                {'component_id': component['id'], 'required': required,
                 'issued': issued, 'qty': quantity, 'tolerance_pct': tolerance})
        approval_required = self.parameters.resolve(
            PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
            {'org_id': work_order.get('org_id'),
             'item_id': component.get('component_item_id')})
        if approval_required is True and str(task.get('status')) not in (
                'approved', 'completed', 'done', 'closed'):
            raise SubcontractError(
                'OS_ISSUE_OVER_LIMIT', '补料任务未审批完成',
                {'component_id': component['id'], 'task_id': task_id,
                 'status': task.get('status')})

    def _issued_qty(self, operation_id: Any, item_id: Any) -> float:
        """工序累计发料量（净额）：按用料行归属工序 + 物料聚合事实分录。"""
        return self._net_issued_qty(operation_id, item_id)

    def _net_issued_qty(self, operation_id: Any, item_id: Any = None) -> float:
        """发料净额。

        冲销分录的 source_doc_type 为 inventory_transaction，无法直接按类型过滤；
        故按 `reversal_of_transaction_id` 回溯原分录类型，只统计发料腿
        （ISSUE_TO_SUBCONTRACTOR 及其红冲），镜像的 custodian 入库腿不计入。
        """
        sql = (
            'SELECT COALESCE(SUM(CASE WHEN t.direction = ? THEN t.qty '
            'ELSE -t.qty END), 0) AS qty '
            'FROM inventory_transactions t '
            'JOIN inventory_issue_lines il ON il.id = t.source_line_id '
            'LEFT JOIN inventory_transactions o '
            'ON o.id = t.reversal_of_transaction_id '
            'JOIN inventory_transaction_types ty '
            'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
            'WHERE il.work_order_operation_id = ? AND ty.code = ?')
        params: List[Any] = ['out', operation_id, TXN_ISSUE]
        if item_id is not None:
            sql += ' AND il.item_id = ?'
            params.append(item_id)
        rows = self.ds.query(sql, params)
        return _qty(rows[0].get('qty')) if rows else 0.0

    def _custody_balance(self, location_id: Any, item_id: Any,
                         batch_id: Any, supplier_id: int) -> float:
        rows = self.ds.query(
            'SELECT qty_on_hand FROM inventory_balances '
            'WHERE location_id = ? AND item_id = ? '
            'AND COALESCE(batch_id, 0) = ? '
            "AND stock_status = 'unrestricted' "
            'AND stock_segment_type = ? AND custodian_party_id = ?',
            [location_id, item_id, _int(batch_id), SEGMENT_SUPPLIER_CUSTODY,
             supplier_id])
        return _qty(rows[0].get('qty_on_hand')) if rows else 0.0

    def _return_seq(self, operation_id: Any, component_id: Any) -> int:
        rows = self.ds.query(
            'SELECT COUNT(*) AS cnt FROM inventory_transactions '
            'WHERE source_doc_type = ? AND source_doc_id = ? '
            'AND source_event_key LIKE ?',
            ['work_order_operation', operation_id,
             '%s:%s:%s:%%' % (EVENT_RETURN, operation_id, component_id)])
        return (_int(rows[0].get('cnt')) if rows else 0) + 1

    # ------------------------------------------------------------------
    # 过账封装与投影
    # ------------------------------------------------------------------
    def _post(self, entries: List[Dict[str, Any]],
              source: Dict[str, Any]) -> Dict[str, Any]:
        for entry in entries:
            if _blank(entry.get('uom_id')) and not _blank(entry.get('item_id')):
                entry['uom_id'] = self._item_uom(entry['item_id'])
        try:
            return self.posting.post(entries, source)
        except InventoryError as error:
            if error.code == INV_NEGATIVE_STOCK:
                raise SubcontractError(
                    'OS_CUSTODY_NEGATIVE', '供应商处余额不足（R-OS-08）',
                    error.details)
            raise SubcontractError('OS_POSTING_FAILED', error.message,
                                   {'code': error.code, **error.details})

    def _post_custody_out(self, item_id: Any, qty: float,
                          supplier_location: Dict[str, Any], supplier_id: int,
                          batch_id: Any, source_line_id: Any,
                          event_key: str, doc_type: str, doc_id: Any,
                          on_date: Any, remark: Optional[str],
                          created_by: Optional[str]) -> Dict[str, Any]:
        return self._post([{
            'transaction_type': TXN_CONSUME if event_key.startswith(EVENT_CONSUME)
            else TXN_SCRAP,
            'org_id': supplier_location.get('org_id'),
            'location_id': supplier_location['id'],
            'item_id': item_id,
            'qty': qty,
            'batch_id': batch_id,
            'stock_status': 'unrestricted',
            'stock_segment_type': SEGMENT_SUPPLIER_CUSTODY,
            'custodian_party_id': supplier_id,
            'source_line_id': source_line_id,
            'remark': remark,
        }], {
            'source_doc_type': doc_type,
            'source_doc_id': doc_id,
            'source_event_key': event_key,
            'transaction_date': on_date,
            'remark': remark,
            'created_by': created_by,
        })

    def _add_projection(self, table: str, pk: Any, field: str,
                        delta: float) -> None:
        """数量投影回填（见模块头注 ②）；只做增量，不覆盖事实。"""
        row = self.ds.find_by_id(table, pk)
        if not row:
            return
        current = _qty(row.get(field))
        self.ds.update(table, pk, {field: round(current + delta, 6)})

    def _recalc_operation(self, operation_id: Any) -> None:
        """qty_subcontracted / qty_sent 以事实表聚合结果回写。"""
        rows = self.ds.query(
            'SELECT COALESCE(SUM(qty), 0) AS qty FROM purchase_order_lines '
            'WHERE work_order_operation_id = ? AND status <> ?',
            [operation_id, 'cancelled'])
        contracted = _qty(rows[0].get('qty')) if rows else 0.0
        sent = self._net_issued_qty(operation_id)
        self.ds.update('work_order_operations', operation_id,
                       {'qty_subcontracted': round(contracted, 6),
                        'qty_sent': round(sent, 6)})

    # ------------------------------------------------------------------
    # 冲销辅助
    # ------------------------------------------------------------------
    def _reversal_targets(self, original: Dict[str, Any]) -> List[Dict[str, Any]]:
        keys: List[str] = []
        group = original.get('transfer_group_id')
        event_key = str(original.get('source_event_key') or '')
        cascade_key = None
        for prefix in (EVENT_CONSUME, EVENT_SCRAP):
            if event_key.startswith(prefix + ':'):
                receipt_line_id = event_key.split(':', 1)[1]
                cascade_key = receipt_line_id
                keys = ['%s:%s' % (EVENT_CONSUME, receipt_line_id),
                        '%s:%s' % (EVENT_SCRAP, receipt_line_id)]
                break
        if cascade_key:
            rows = self.ds.query(
                'SELECT * FROM inventory_transactions '
                'WHERE source_event_key IN (?, ?) '
                'AND (reversal_of_transaction_id IS NULL '
                'OR reversal_of_transaction_id = 0)', keys)
        elif group not in (None, ''):
            rows = self.ds.query(
                'SELECT * FROM inventory_transactions WHERE transfer_group_id = ? '
                'AND (reversal_of_transaction_id IS NULL '
                'OR reversal_of_transaction_id = 0)', [group])
        else:
            rows = [original]
        if not rows:
            raise SubcontractError('OS_TX_NOT_FOUND', '没有可冲销的分录',
                                   {'transaction_id': original.get('id')})
        return rows

    def _assert_not_invoiced(self, receipt_line_ids: Iterable[int]) -> None:
        ids = [rid for rid in receipt_line_ids if rid]
        if not ids:
            return
        placeholders = ','.join('?' * len(ids))
        rows = self.ds.query(
            'SELECT DISTINCT receipt_line_id FROM vendor_invoice_lines '
            'WHERE receipt_line_id IN (%s)' % placeholders, ids)
        if rows:
            raise SubcontractError(
                'OS_INVOICE_LINKED', '收货行已被发票引用，禁止冲销（R-OS-17）',
                {'receipt_line_ids': [row['receipt_line_id'] for row in rows]})

    def _refresh_projections_after_reversal(self, targets: List[Dict[str, Any]]
                                            ) -> None:
        component_ids = set()
        operation_ids = set()
        for tx in targets:
            doc_type = tx.get('source_doc_type')
            source_line_id = tx.get('source_line_id')
            if doc_type == 'inventory_issue' and source_line_id:
                rows = self.ds.query(
                    'SELECT work_order_operation_id FROM inventory_issue_lines '
                    'WHERE id = ?', [source_line_id])
                if rows and rows[0].get('work_order_operation_id'):
                    operation_ids.add(rows[0]['work_order_operation_id'])
            key = str(tx.get('source_event_key') or '')
            if key.startswith(EVENT_CONSUME + ':') and source_line_id:
                component_ids.add(source_line_id)
        for operation_id in operation_ids:
            self._recalc_operation(operation_id)
        for component_id in component_ids:
            rows = self.ds.query(
                'SELECT COALESCE(SUM(CASE WHEN t.direction = ? THEN t.qty '
                'ELSE -t.qty END), 0) AS qty '
                'FROM inventory_transactions t '
                'LEFT JOIN inventory_transactions o '
                'ON o.id = t.reversal_of_transaction_id '
                'JOIN inventory_transaction_types ty '
                'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
                'WHERE t.source_line_id = ? AND ty.code IN (?, ?)',
                ['out', component_id, TXN_CONSUME, TXN_SCRAP])
            # 投影以事实净额回写：累计消耗 = Σ(消耗/报废腿含红冲的有符号数量)
            net = _qty(rows[0].get('qty')) if rows else 0.0
            self.ds.update('work_order_components', component_id,
                           {'qty_consumed': round(net, 6)})

    def _recent_transactions(self, event_keys: Iterable[str]
                             ) -> List[Dict[str, Any]]:
        keys = [key for key in event_keys if key]
        if not keys:
            return []
        placeholders = ','.join('?' * len(keys))
        return self.ds.query(
            'SELECT * FROM inventory_transactions '
            'WHERE source_event_key IN (%s) AND (reversal_of_transaction_id IS NULL '
            'OR reversal_of_transaction_id = 0) ORDER BY id' % placeholders, keys)
