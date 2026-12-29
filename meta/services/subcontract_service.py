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
  ② §21 数量投影：qty_subcontracted / qty_sent / qty_consumed / qty_returned
     / qty_issued 全部由 `meta/core/aggregate_projection` 按事实流聚合后整列
     覆盖写（幂等）；B1（v513）起发料行写 `inventory_issue_lines.component_id`，
     qty_issued 并入工单组件事实流，不再有增量直写入口。
  ③ 幂等键严格使用 uq_inv_tx_source_line (tenant, source_event_key,
     source_line_id)。同一条单据行拆成两条分录时，第二条事件键追加
     ':custody' 后缀，避免撞唯一键；冲销逐条使用 'reversal:<原键>'。
"""

import json
import logging
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional

from meta.core.aggregate_projection import apply as apply_projection
from meta.core.aggregate_projection import register as register_projection
from meta.core.asset_rule_params import (
    PARAM_OVER_ISSUE_APPROVAL_REQUIRED,
    PARAM_OVER_ISSUE_TOLERANCE_PCT,
)
from meta.services.control_parameter_service import ControlParameterResolver
from meta.services.vendor_site_service import VendorSiteService
from meta.services.document_number_service import DocumentNumberService
from meta.core.inventory_errors import InventoryError
from meta.core.line_sequence import next_line_no
from meta.services.inventory_guard_service import INV_NEGATIVE_STOCK
from meta.services.inventory_posting_service import InventoryPostingService
from meta.core.receipt_tolerance import resolve_receipt_tolerance_ratio
from meta.services.stock_segment_service import (
    SEGMENT_OWNED, SEGMENT_SUPPLIER_CUSTODY,
)
from meta.services.subcontract_pricing_service import SubcontractPricingService
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import today_str
from meta.core.tenant_sql_guard import tenant_scoped_query

logger = logging.getLogger(__name__)

#: §3.9 委外专用移动类型（v397 播种）
TXN_ISSUE = 'ISSUE_TO_SUBCONTRACTOR'
TXN_CONSUME = 'CONSUME'
TXN_RETURN = 'RETURN_FROM_SUBCONTRACTOR'
TXN_SCRAP = 'SCRAP_AT_SUPPLIER'
#: 结算保管段的镜像分录沿用标准移库类型（见模块头注 ①）
TXN_TRANSFER_IN = 'RCV_TO'
TXN_TRANSFER_OUT = 'ISSUE_TO_SHIP'
#: 供应商处库存盘点调整（v402 播种，GAP-11）
TXN_ADJUST_IN = 'CUSTODY_ADJUST_IN'
TXN_ADJUST_OUT = 'CUSTODY_ADJUST_OUT'

#: §26.3 R2：保管段出库类 / 盘点调整类移动类型的唯一声明处
CUSTODY_OUTFLOW_CODES = (TXN_CONSUME, TXN_SCRAP, TXN_TRANSFER_OUT)
CUSTODY_ADJUST_CODES = (TXN_ADJUST_IN, TXN_ADJUST_OUT)

EVENT_ISSUE = 'subcontract_issue'
EVENT_CONSUME = 'subcontract_consume'
EVENT_SCRAP = 'subcontract_scrap'
EVENT_RETURN = 'subcontract_return'
EVENT_ADJUST = 'subcontract_adjust'

#: §19.3 返工责任方（R-OS-21）：决定是否计费与取价口径
REWORK_SUPPLIER = 'supplier'
REWORK_INTERNAL = 'internal'
REWORK_CUSTOMER = 'customer'
REWORK_RESPONSIBILITIES = (REWORK_SUPPLIER, REWORK_INTERNAL,
                           REWORK_CUSTOMER)

_EPS = 1e-6


def _day(value: Any = None) -> str:
    if _blank(value):
        return today_str()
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


# ---------------------------------------------------------------------------
# 事实流（spec §21.5）：只读事实表，返回 {父 id: {列: 净额}}
# ---------------------------------------------------------------------------
def operation_qty_stream(ds, parent_ids: Iterable[Any]
                         ) -> Dict[Any, Dict[str, float]]:
    """工序数量流：开放 PO 行数量（qty_subcontracted）+ 发料净额（qty_sent）。"""
    ids = [int(value) for value in parent_ids]
    if not ids:
        return {}
    marks = ','.join('?' * len(ids))
    result = {pid: {'qty_subcontracted': 0.0, 'qty_sent': 0.0}
              for pid in ids}
    rows = tenant_scoped_query(ds, 
        'SELECT work_order_operation_id AS pid, COALESCE(SUM(qty), 0) AS qty '
        'FROM purchase_order_lines '
        'WHERE status <> ? AND work_order_operation_id IN (%s) '
        'GROUP BY work_order_operation_id' % marks,
        ['cancelled'] + ids)
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_subcontracted'] = _qty(row.get('qty'))
    rows = tenant_scoped_query(ds, 
        'SELECT il.work_order_operation_id AS pid, '
        'COALESCE(SUM(CASE WHEN t.direction = ? THEN t.qty '
        'ELSE -t.qty END), 0) AS qty '
        'FROM inventory_transactions t '
        'JOIN inventory_issue_lines il ON CAST(il.id AS TEXT) = CAST(t.source_line_id AS TEXT) '
        'LEFT JOIN inventory_transactions o '
        'ON o.id = t.reversal_of_transaction_id '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
        'WHERE il.work_order_operation_id IN (%s) AND ty.code = ? '
        'GROUP BY il.work_order_operation_id' % marks,
        ['out'] + ids + [TXN_ISSUE])
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_sent'] = _qty(row.get('qty'))
    return result


def component_qty_stream(ds, parent_ids: Iterable[Any]
                         ) -> Dict[Any, Dict[str, float]]:
    """组件数量流：倒冲耗用（含报废）与退料，均取供应商保管段的有符号净额。"""
    ids = [int(value) for value in parent_ids]
    if not ids:
        return {}
    marks = ','.join('?' * len(ids))
    result = {pid: {'qty_consumed': 0.0, 'qty_returned': 0.0}
              for pid in ids}
    rows = tenant_scoped_query(ds, 
        'SELECT t.source_line_id AS pid, '
        'COALESCE(SUM(CASE WHEN t.direction = ? THEN t.qty '
        'ELSE -t.qty END), 0) AS qty '
        'FROM inventory_transactions t '
        'LEFT JOIN inventory_transactions o '
        'ON o.id = t.reversal_of_transaction_id '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
        'WHERE t.source_line_id IN (%s) AND t.stock_segment_type = ? '
        'AND ty.code IN (?, ?) '
        'GROUP BY t.source_line_id' % marks,
        ['out'] + ids + [SEGMENT_SUPPLIER_CUSTODY, TXN_CONSUME, TXN_SCRAP])
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_consumed'] = _qty(row.get('qty'))
    rows = tenant_scoped_query(ds, 
        'SELECT t.source_line_id AS pid, '
        'COALESCE(SUM(CASE WHEN t.direction = ? THEN t.qty '
        'ELSE -t.qty END), 0) AS qty '
        'FROM inventory_transactions t '
        'LEFT JOIN inventory_transactions o '
        'ON o.id = t.reversal_of_transaction_id '
        'JOIN inventory_transaction_types ty '
        'ON ty.id = COALESCE(o.transaction_type_id, t.transaction_type_id) '
        'WHERE t.source_line_id IN (%s) AND t.stock_segment_type = ? '
        'AND ty.code = ? '
        'GROUP BY t.source_line_id' % marks,
        ['out'] + ids + [SEGMENT_SUPPLIER_CUSTODY, TXN_TRANSFER_OUT])
    for row in rows:
        pid = int(row['pid'])
        if pid in result:
            result[pid]['qty_returned'] = _qty(row.get('qty'))
    return result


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
    # 工单工序外协快照（R-OS-01 / §6.1-1）
    # ------------------------------------------------------------------
    def ensure_operation_snapshot(self, operation_id: Any) -> Dict[str, Any]:
        """从 `work_definition_operation` 补齐工单工序的外协快照。

        R-OS-01：快照为准、来源仅溯源 —— **已有值一律不覆盖**，只补空值。
        只处理两列：`is_outside_processing`、`planned_subcontractor_party_id`
        （后者取源的 `default_subcontractor_party_id`）。幂等，可重复调用。
        """
        operation = self._load('work_order_operations', operation_id,
                               'OS_OPERATION_NOT_FOUND', '工序')
        flag = _int(operation.get('is_outside_processing'))
        supplier = _int(operation.get('planned_subcontractor_party_id'))
        definition_op_id = _int(operation.get('work_definition_operation_id'))
        updates: Dict[str, Any] = {}
        if definition_op_id:
            source = self.ds.find_by_id(
                'work_definition_operations', definition_op_id)
            if source:
                if not flag and _int(source.get('is_outside_processing')):
                    updates['is_outside_processing'] = 1
                    flag = 1
                default_supplier = _int(
                    source.get('default_subcontractor_party_id'))
                if not supplier and default_supplier:
                    updates['planned_subcontractor_party_id'] = default_supplier
                    supplier = default_supplier
        if updates:
            self.ds.update('work_order_operations', operation_id, updates)
        return {'operation_id': operation_id,
                'is_outside_processing': flag,
                'planned_subcontractor_party_id': supplier,
                'changed': sorted(updates)}

    # ------------------------------------------------------------------
    # 供应商停用影响清单（GAP-15：只读告警，不阻断停用）
    # ------------------------------------------------------------------
    def supplier_deactivation_impact(self, party_id: Any) -> Dict[str, Any]:
        """停用供应商前的存量影响清单（只读、不阻断、不改数据）。

        GAP-15 口径：R-OS-02 仍只在新建时校验供应商有效；停用不阻断，
        仅返回开放委外 PO 行与供应商处保管库存，由人工转单 / 退料处理。
        """
        supplier_id = _int(party_id)
        open_lines: List[Dict[str, Any]] = []
        custody_balances: List[Dict[str, Any]] = []
        if supplier_id:
            open_lines = [dict(row) for row in tenant_scoped_query(self.ds, 
                'SELECT pol.id AS line_id, pol.order_id, po.order_no AS po_no, '
                'pol.work_order_operation_id, pol.qty, pol.status '
                'FROM purchase_order_lines pol '
                'JOIN purchase_orders po ON po.id = pol.order_id '
                'WHERE po.supplier_party_id = ? '
                "AND pol.subcontract_scope = 'operation' "
                "AND pol.status NOT IN ('closed', 'cancelled') "
                'ORDER BY pol.id', [supplier_id])]
            custody_balances = [dict(row) for row in tenant_scoped_query(self.ds, 
                'SELECT ib.item_id, i.code AS item_code, i.name AS item_name, '
                'SUM(ib.qty_on_hand) AS qty '
                'FROM inventory_balances ib '
                'JOIN items i ON i.id = ib.item_id '
                'WHERE ib.stock_segment_type = ? AND ib.custodian_party_id = ? '
                'GROUP BY ib.item_id, i.code, i.name '
                'HAVING ABS(SUM(ib.qty_on_hand)) > ? ORDER BY i.code',
                [SEGMENT_SUPPLIER_CUSTODY, supplier_id, _EPS])]
        warnings = []
        if open_lines:
            warnings.append('存在 %d 行开放委外 PO 行，停用前需转单或取消'
                            % len(open_lines))
        if custody_balances:
            warnings.append('供应商处尚有 %d 项物料库存，停用前需退料或转仓'
                            % len(custody_balances))
        return {'party_id': supplier_id,
                'open_po_lines': open_lines,
                'custody_balances': custody_balances,
                'warnings': warnings,
                'has_impact': bool(open_lines or custody_balances)}

    # ------------------------------------------------------------------
    # PO 行（R-OS-01/02/03/04 + 价格快照）
    # ------------------------------------------------------------------
    def create_po_line(self, po_id: int, operation_id: int, item_id: int,
                       qty: Any = None, unit_price: Any = None,
                       uom_id: Any = None, transaction_date: Any = None,
                       line_no: Any = None,
                       rework_responsibility: Any = None) -> Dict[str, Any]:
        # R-OS-01：先补齐快照，避免工单下达漏拷导致误报「工序未标记委外」
        self.ensure_operation_snapshot(operation_id)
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

        exists = tenant_scoped_query(self.ds, 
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

        line_type = tenant_scoped_query(self.ds, 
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

        is_rework = str(work_order.get('source_demand_type') or '') == 'rework'
        responsibility = None
        if is_rework:
            responsibility = str(rework_responsibility or '').strip()
            if responsibility not in REWORK_RESPONSIBILITIES:
                raise SubcontractError(
                    'OS_REWORK_RESPONSIBILITY_REQUIRED',
                    '返工委外 PO 行必须指定责任方（supplier / internal / customer）',
                    {'operation_id': operation_id,
                     'allowed': list(REWORK_RESPONSIBILITIES)})

        price = _qty(unit_price)
        price_source = 'manual' if not _blank(unit_price) else None
        trace: Optional[Dict[str, Any]] = None
        if is_rework and responsibility == REWORK_SUPPLIER:
            # R-OS-21：原供应商责任免费返工，单价固定 0（忽略手工价）
            price = 0.0
            price_source = 'manual'
        elif _blank(unit_price):
            resolved = self.pricing.resolve(
                supplier_id, item_id, 'good', on_date=transaction_date,
                is_rework=is_rework)
            matched = bool(resolved.get('matched'))
            # §19.3：我方责任返工缺档时回落正常加工费；客户责任不回落
            if not matched and is_rework \
                    and responsibility == REWORK_INTERNAL:
                resolved = self.pricing.resolve(
                    supplier_id, item_id, 'good', on_date=transaction_date,
                    is_rework=False)
                matched = bool(resolved.get('matched'))
            if matched:
                price = _qty(resolved.get('unit_price'))
                price_source = 'rate_table'
                trace = resolved
            elif is_rework:
                raise SubcontractError(
                    'OS_PRICE_MISSING',
                    '返工责任非供应商时缺少有效加工费（返工价目表未命中）',
                    {'operation_id': operation_id,
                     'rework_responsibility': responsibility})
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
            'rework_responsibility': responsibility,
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
                    # B1（v513）：发料行指向工单组件，供 qty_issued 事实流归组
                    'component_id': component['id'],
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
                # B1（v513）：qty_issued 只由事实流投影覆盖写，禁止增量直写；
                # 投影失败必须回滚（与库存过账同属一个事务边界，spec §10.1 I-1）。
                apply_projection(self.ds, 'work_order_component_issue_qty',
                                 [component['id']])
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
                qty_received = _qty(raw.get('qty_received'))
                if qty_received <= 0:
                    raise SubcontractError('OS_QTY_INVALID',
                                           '收货数量必须大于 0',
                                           {'operation_id': operation_id})
                # SS26 一行一档位：档位与拒收数量必须自洽（缺陷行整行拒收）。
                defect_type, qty_rejected = self._receipt_quality(
                    raw, qty_received)
                if current_delivery in (None, ''):
                    current_delivery = self._create_delivery(
                        po_line, supplier_id, raw, actual_date, created_by)
                # R-OS-20：净收累计（基数 = PO 行 qty）不得超过容差。
                self._assert_receipt_tolerance(
                    po_line, current_delivery, qty_received - qty_rejected)
                delivery_line_id = self._create_delivery_line(
                    current_delivery, po_line, operation_id, raw)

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
                    posted = False
                    if consume_qty > 0:
                        self._post_custody_out(
                            component.get('component_item_id'),
                            consume_qty, supplier_location, supplier_id,
                            raw.get('batch_id'), component['id'],
                            '%s:%s' % (EVENT_CONSUME, delivery_line_id),
                            'work_order_operation', operation_id,
                            actual_date, remark, created_by)
                        posted = True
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
                        posted = True
                    if posted:
                        self._apply_qty_projection(
                            'subcontract_component_qty', [component['id']])
                transactions.extend(
                    self._recent_transactions(
                        ('%s:%s' % (EVENT_CONSUME, delivery_line_id),
                         '%s:%s' % (EVENT_SCRAP, delivery_line_id))))
                inspections = self._create_receipt_inspection(
                    current_delivery, delivery_line_id, po_line, raw,
                    supplier_id, supplier_location,
                    qty_received, created_by)
                results.append({'delivery_id': current_delivery,
                                'delivery_line_id': delivery_line_id,
                                'qty_good': qty_good,
                                'qty_rejected': qty_rejected,
                                'consumed': consumed,
                                'inspections': inspections})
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
                self._apply_qty_projection(
                    'subcontract_component_qty', [component['id']])
                results.append({'component_id': component['id'],
                                'qty': quantity, 'event_key': event_key})
        return {'lines': results, 'transactions': transactions}

    # ------------------------------------------------------------------
    # 拒收退货（R-OS-26 / GAP-13）
    # ------------------------------------------------------------------
    def reject_return(self, delivery_line_id: Any, return_date: Any = None,
                      remark: Optional[str] = None,
                      created_by: Optional[str] = None) -> Dict[str, Any]:
        """拒收退货过账：反向倒冲该收货行的耗用/报废子事务（R-OS-26）。

        复用 `reversal_of_transaction_id`，不新增移动类型（§22.3）。
        幂等：无未冲销子事务时直接返回既有红冲分录，不重复过账。
        """
        line = self._load('delivery_lines', delivery_line_id,
                          'OS_RECEIPT_LINE_NOT_FOUND', '收货行')
        disposition = str(line.get('rejection_disposition') or '')
        if disposition != 'return_to_supplier':
            raise SubcontractError(
                'OS_REJECT_NOT_REVERSED',
                '收货行处置不是「退回供应商」，不能做拒收退货过账',
                {'delivery_line_id': delivery_line_id,
                 'rejection_disposition': disposition or None})
        pending = self._receipt_sub_transactions(delivery_line_id)
        if pending:
            result = self.reverse_transaction(
                pending[0]['id'], transaction_date=return_date,
                remark=remark, created_by=created_by)
            reversed_ids = result.get('reversed') or []
        else:
            reversed_ids = self._reversal_transaction_ids(delivery_line_id)
        self.ds.update('delivery_lines', delivery_line_id, {'status': 'returned'})
        return {'delivery_line_id': delivery_line_id,
                'reversed': reversed_ids, 'status': 'returned'}

    # ------------------------------------------------------------------
    # 供应商处库存调整（R-OS-25 / GAP-11）
    # ------------------------------------------------------------------
    def adjust_custody(self, operation_id: int,
                       lines: List[Dict[str, Any]], reason: Optional[str],
                       adjust_date: Any = None,
                       remark: Optional[str] = None,
                       created_by: Optional[str] = None) -> Dict[str, Any]:
        """供应商处盘盈/盘亏调整（原因必填，单据复用 `inventory_issues`）。

        每条明细：`component_id`、`qty`（>0）、`direction` ∈ {in, out}。
        in = 盘盈（CUSTODY_ADJUST_IN），out = 盘亏（CUSTODY_ADJUST_OUT）。
        """
        if _blank(reason):
            raise SubcontractError('OS_CUSTODY_ADJUST_INVALID',
                                   '供应商处调整必须填写原因（R-OS-25）')
        if not lines:
            raise SubcontractError('OS_CUSTODY_ADJUST_INVALID',
                                   '调整明细不能为空')
        operation, work_order = self._operation(operation_id)
        supplier_id = self._supplier(operation)
        supplier_location = self._supplier_location(supplier_id)
        org_id = _int(supplier_location.get('org_id'))
        actual_date = _day(adjust_date)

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
            direction = str(raw.get('direction') or '').lower()
            if direction not in ('in', 'out'):
                raise SubcontractError(
                    'OS_CUSTODY_ADJUST_INVALID',
                    '调整方向必须是 in（盘盈）或 out（盘亏）',
                    {'component_id': component.get('id'),
                     'direction': raw.get('direction')})
            quantity = _qty(raw.get('qty'))
            if quantity <= 0:
                raise SubcontractError(
                    'OS_CUSTODY_ADJUST_INVALID', '调整数量必须大于 0',
                    {'component_id': component.get('id'), 'qty': quantity})
            if direction == 'out':
                balance = self._custody_balance(
                    supplier_location['id'],
                    component.get('component_item_id'),
                    raw.get('batch_id'), supplier_id)
                if quantity - balance > _EPS:
                    raise SubcontractError(
                        'OS_CUSTODY_NEGATIVE', '供应商处余额不足（R-OS-08）',
                        {'component_id': component.get('id'),
                         'qty': quantity, 'balance': balance})
            prepared.append((component, quantity, direction, raw))

        head_remark = reason if _blank(remark) else '%s / %s' % (reason, remark)
        issue_no = self._allocate_no('inventory_issue', 'SCA',
                                     'inventory_issues', 'issue_no', actual_date)
        result_lines: List[Dict[str, Any]] = []
        transactions: List[Dict[str, Any]] = []
        with self.ds.transaction():
            issue_id = self.ds.insert('inventory_issues', {
                'issue_no': issue_no,
                'issue_date': actual_date,
                'org_id': org_id,
                'location_id': supplier_location['id'],
                'issue_type': 'subcontract_issue',
                'source_doc_type': 'work_order_operation',
                'source_doc_id': operation_id,
                'status': 'issued',
                'remark': head_remark,
                'created_by': created_by,
            })
            for index, (component, quantity, direction, raw) in \
                    enumerate(prepared, 1):
                inbound = direction == 'in'
                issue_line_id = self.ds.insert('inventory_issue_lines', {
                    'inventory_issue_id': issue_id,
                    'line_no': index * 10,
                    'item_id': component.get('component_item_id'),
                    'uom_id': self._item_uom(component.get('component_item_id')),
                    'qty': quantity,
                    'issued_qty': quantity,
                    'from_location_id': None if inbound
                    else supplier_location['id'],
                    'to_location_id': supplier_location['id'] if inbound else None,
                    'work_order_operation_id': operation_id,
                    'batch_id': raw.get('batch_id'),
                    'line_status': 'issued',
                })
                posted = self._post([{
                    'transaction_type': TXN_ADJUST_IN if inbound
                    else TXN_ADJUST_OUT,
                    'org_id': org_id,
                    'location_id': supplier_location['id'],
                    'item_id': component.get('component_item_id'),
                    'qty': quantity,
                    'batch_id': raw.get('batch_id'),
                    'stock_status': raw.get('stock_status') or 'unrestricted',
                    'stock_segment_type': SEGMENT_SUPPLIER_CUSTODY,
                    'custodian_party_id': supplier_id,
                    'source_line_id': issue_line_id,
                    'remark': head_remark,
                }], {
                    'source_doc_type': 'inventory_issue',
                    'source_doc_id': issue_id,
                    'source_event_key': '%s:%s:%s'
                    % (EVENT_ADJUST, issue_id, issue_line_id),
                    'transaction_date': actual_date,
                    'remark': head_remark,
                    'created_by': created_by,
                })
                transactions.extend(posted.get('transactions') or [])
                result_lines.append({'issue_line_id': issue_line_id,
                                     'component_id': component['id'],
                                     'qty': quantity,
                                     'direction': direction})
        return {'issue_id': issue_id, 'issue_no': issue_no,
                'lines': result_lines, 'transactions': transactions}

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
        relation = tenant_scoped_query(self.ds, 
            "SELECT id FROM party_relations WHERE party2_id = ? "
            "AND role = 'vendor' AND status = 'active' LIMIT 1", [supplier_id])
        if not relation:
            raise SubcontractError(
                'OS_SUPPLIER_INACTIVE', '供应商缺少有效的 vendor 关系',
                {'supplier_id': supplier_id})
        return supplier_id

    def _supplier_account(self, supplier_id: int) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(self.ds,
            'SELECT va.id, va.relation_id, '
            'va.default_outsourcing_location_id, pr.party2_id '
            'FROM vendor_accounts va '
            'JOIN party_relations pr ON pr.id = va.relation_id '
            "WHERE pr.party2_id = ? AND pr.role = 'vendor' "
            "AND pr.status = 'active' ORDER BY va.id LIMIT 1", [supplier_id])
        return dict(rows[0]) if rows else None

    def _supplier_location(self, supplier_id: int) -> Dict[str, Any]:
        """默认委外地点解析（SASS B3 / D-SS-3）：真源 vendor_account → vendor_sites。

        不再直联 locations 取默认地点；先经 VendorSiteService.resolve_default_site
        解析绑定并要求 effective_status='active'，再做库位类型/主体校验。
        """
        account = self._supplier_account(supplier_id)
        pointer = account.get('default_outsourcing_location_id') if account else None
        if not account or _blank(pointer):
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID', '供应商未配置默认委外库位',
                {'supplier_id': supplier_id})

        site = VendorSiteService(self.ds).resolve_default_site(
            account_row=account, relation_id=account.get('relation_id'))
        if site is None:
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID',
                '默认委外地点未绑定到该供应商的 vendor_sites',
                {'supplier_id': supplier_id,
                 'vendor_account_id': account.get('id'),
                 'location_id': pointer})
        if site.get('effective_status') != 'active':
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID',
                '默认委外地点绑定当前未生效（effective_status=%s）'
                % site.get('effective_status'),
                {'supplier_id': supplier_id,
                 'vendor_account_id': account.get('id'),
                 'location_id': pointer,
                 'vendor_site_id': site.get('id'),
                 'effective_status': site.get('effective_status')})

        rows = tenant_scoped_query(
            self.ds, 'SELECT * FROM locations WHERE id = ? LIMIT 1', [pointer])
        if not rows:
            raise SubcontractError(
                'OS_ISSUE_LOCATION_INVALID', '供应商未配置默认委外库位',
                {'supplier_id': supplier_id, 'location_id': pointer})
        location = dict(rows[0])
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

    # ── 既有单据只读告警（SASS B3：不阻断）──

    def default_location_warning(self, supplier_id: Any) -> Optional[str]:
        """返回供应商默认委外地点告警文本；合法返回 None（不抛异常）。"""
        supplier = _int(supplier_id)
        if not supplier:
            return '未指定委外供应商'
        try:
            self._supplier_location(supplier)
        except SubcontractError as error:
            return error.message
        return None

    def default_location_status(self, operation_id: Any) -> Dict[str, Any]:
        """既有委外单据只读查询：附带 default_location_warning 派生字段。"""
        operation, _work_order = self._operation(operation_id)
        supplier_id = _int(operation.get('planned_subcontractor_party_id'))
        account = self._supplier_account(supplier_id) if supplier_id else None
        pointer = account.get('default_outsourcing_location_id') if account else None
        warning = self.default_location_warning(supplier_id)
        return {
            'operation_id': _int(operation.get('id')),
            'supplier_id': supplier_id,
            'vendor_account_id': account.get('id') if account else None,
            'default_outsourcing_location_id': pointer,
            'location_id': pointer if warning is None else None,
            'default_location_warning': warning,
        }

    def _plant_location(self, org_id: int, override: Any = None) -> Dict[str, Any]:
        if not _blank(override):
            return self._load('locations', override, 'OS_LOCATION_NOT_FOUND', '库位')
        org = self.ds.find_by_id('orgs', org_id) or {}
        location_id = org.get('default_inventory_location_id')
        if _blank(location_id):
            rows = tenant_scoped_query(self.ds, 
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
        # [P6-B4 2026-12-12] 行序号收敛到 core 单一入口（purchase_order 声明步长 10）
        return str(next_line_no(self.ds, 'purchase_order', parent_id=po_id,
                                numeric_only=True))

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
        rows = tenant_scoped_query(self.ds, 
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
        rows = tenant_scoped_query(self.ds, 
            'SELECT * FROM purchase_order_lines '
            'WHERE work_order_operation_id = ? AND status = ? '
            'ORDER BY id DESC LIMIT 1', [operation_id, 'open'])
        if not rows:
            raise SubcontractError(
                'OS_PO_LINE_NOT_FOUND', '工序没有未关闭的委外 PO 行',
                {'operation_id': operation_id})
        return rows[0]

    def _delivery_type_id(self, code: str):
        """按单据类型编码取 type_definitions.id（SS29：容差参数的第二维）。"""
        rows = tenant_scoped_query(self.ds, 
            "SELECT id FROM type_definitions WHERE scope_bo = 'delivery' "
            "AND level = 'header' AND code = ? AND status = 'active' "
            'ORDER BY id LIMIT 1', [code])
        return rows[0]['id'] if rows else None

    def _create_delivery(self, po_line: Dict[str, Any], supplier_id: int,
                         raw: Dict[str, Any], on_date: Any,
                         created_by: Optional[str]) -> int:
        delivery_no = self._allocate_no('delivery', 'SCD', 'deliveries',
                                        'delivery_no', on_date)
        po = self.ds.find_by_id('purchase_orders',
                                po_line.get('order_id')) or {}
        return self.ds.insert('deliveries', {
            'delivery_no': delivery_no,
            'doc_type': 'subcontract_receipt',
            'document_type_id': self._delivery_type_id('subcontract_receipt'),
            'direction': 'inbound',
            'org_id': po.get('org_id'),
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
        rows = tenant_scoped_query(self.ds, 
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

    # ------------------------------------------------------------------
    # 收货质量：一行一档位 / 超收容差 / 建检 / UD 回写 / 结算门禁
    #   spec §18（G6/G7），SS25–SS31，R-OS-18/19/20
    # ------------------------------------------------------------------
    DEFECT_TYPES = ('good', 'process_defect', 'material_defect')
    #: UD 处置 -> (defect_type, rejection_disposition)；None = 保留原值
    UD_LABELS = {
        'accept': ('good', None),
        'use_as_is': ('good', 'concession'),
        'return': (None, 'return_to_supplier'),
        'rework': (None, 'rework'),
        'scrap': (None, 'scrap'),
    }

    def _receipt_quality(self, raw: Dict[str, Any],
                         qty_received: float):
        """SS26：一行一档位；缺陷档位必须整行拒收，合格行不得混拒收。"""
        defect_type = str(raw.get('defect_type') or 'good')
        if defect_type not in self.DEFECT_TYPES:
            raise SubcontractError(
                'OS_DEFECT_TYPE_INVALID',
                '缺陷档位必须是 good/process_defect/material_defect',
                {'defect_type': defect_type})
        qty_rejected = _qty(raw.get('qty_rejected'))
        if qty_rejected < 0 or qty_rejected - qty_received > _EPS:
            raise SubcontractError(
                'OS_QTY_INVALID', '拒收数量必须在 0 ~ 收货数量之间',
                {'qty_received': qty_received, 'qty_rejected': qty_rejected})
        disposition = str(raw.get('rejection_disposition') or '')
        if defect_type == 'good':
            if qty_rejected > _EPS and disposition != 'concession':
                raise SubcontractError(
                    'OS_DEFECT_MIXED',
                    '合格行不得填写拒收数量；让步接收用 concession，其余请拆行',
                    {'qty_rejected': qty_rejected})
        elif abs(qty_received - qty_rejected) > _EPS:
            raise SubcontractError(
                'OS_DEFECT_MIXED',
                '缺陷行必须整行拒收（arrived_qty == qty_rejected），请拆行',
                {'qty_received': qty_received, 'qty_rejected': qty_rejected,
                 'defect_type': defect_type})
        return defect_type, qty_rejected

    @staticmethod
    def received_net_qty(ds, po_line_id: Any) -> float:
        """SS28 / §26.3 R4：委外累计净收的唯一实现（按 PO 行）。

        只按 `delivery_lines.order_line_id` 聚合，排除作废头/行与无到货行。
        """
        rows = tenant_scoped_query(ds, 
            'SELECT COALESCE(SUM(dl.arrived_qty - '
            'COALESCE(dl.rejected_qty, 0)), 0) AS qty '
            'FROM delivery_lines dl '
            'JOIN deliveries d ON d.id = dl.delivery_id '
            'WHERE dl.order_line_id = ? AND d.doc_type = ? '
            "AND COALESCE(d.status, '') NOT IN ('cancelled', 'reversed') "
            "AND COALESCE(dl.status, '') NOT IN ('cancelled', 'reversed') "
            'AND COALESCE(dl.arrived_qty, 0) > 0',
            [po_line_id, 'subcontract_receipt'])
        return _qty(rows[0].get('qty')) if rows else 0.0

    @staticmethod
    def received_net_qty_by_operation(ds,
                                      operation_ids: Iterable[Any]
                                      ) -> Dict[Any, float]:
        """净收按工序批量聚合（与 `received_net_qty` 同口径）。

        委外进度计算用：单次 IN 聚合，禁止逐工序 N+1。
        """
        ids = [int(value) for value in operation_ids]
        if not ids:
            return {}
        marks = ','.join('?' * len(ids))
        rows = tenant_scoped_query(ds, 
            'SELECT pol.work_order_operation_id AS operation_id, '
            'COALESCE(SUM(dl.arrived_qty - '
            'COALESCE(dl.rejected_qty, 0)), 0) AS qty '
            'FROM delivery_lines dl '
            'JOIN deliveries d ON d.id = dl.delivery_id '
            'JOIN purchase_order_lines pol ON pol.id = dl.order_line_id '
            'WHERE pol.work_order_operation_id IN (%s) AND d.doc_type = ? '
            "AND COALESCE(d.status, '') NOT IN ('cancelled', 'reversed') "
            "AND COALESCE(dl.status, '') NOT IN ('cancelled', 'reversed') "
            'AND COALESCE(dl.arrived_qty, 0) > 0 '
            'GROUP BY pol.work_order_operation_id' % marks,
            ids + ['subcontract_receipt'])
        return {int(row['operation_id']): _qty(row.get('qty'))
                for row in rows}

    def _received_net_qty(self, po_line_id: Any) -> float:
        """SS28：累计净收真源 = `received_net_qty`（§26.3 R4）。"""
        return self.received_net_qty(self.ds, po_line_id)

    def _assert_receipt_tolerance(self, po_line: Dict[str, Any],
                                  delivery_id: Any, net_qty: float) -> None:
        """R-OS-20/SS28：容差基数 = PO 行 qty，累计净收不得超限。"""
        base = _qty(po_line.get('qty'))
        if base <= 0:
            return
        header = self._load('deliveries', delivery_id,
                            'OS_RECEIPT_NOT_FOUND', '收货单')
        ratio = float(resolve_receipt_tolerance_ratio(
            self.ds, header.get('org_id'), header.get('document_type_id')))
        received = self._received_net_qty(po_line.get('id'))
        limit = base * (1 + ratio)
        if received + net_qty - limit > _EPS:
            raise SubcontractError(
                'RC_OVER_RECEIPT', '累计净收超过委外订单数量容差',
                {'order_line_id': po_line.get('id'), 'order_qty': base,
                 'received_qty': round(received + net_qty, 6),
                 'tolerance_ratio': ratio, 'limit_qty': round(limit, 6)})

    def _create_receipt_inspection(self, delivery_id: Any,
                                   delivery_line_id: Any,
                                   po_line: Dict[str, Any],
                                   raw: Dict[str, Any], supplier_id: int,
                                   supplier_location: Dict[str, Any],
                                   inspect_qty: float,
                                   created_by: Optional[str]) -> List[Any]:
        """G6/SS27/SS31：委外收货同事务建检；无批次落点按免检。

        `inspect_qty` = 到货量（含判废部分）：判废部分同样需要 UD 定档，
        故不以净收为 0 作为免检条件。
        """
        if inspect_qty <= _EPS:
            return []
        item_id = raw.get('item_id') or po_line.get('item_id')
        header = self._load('deliveries', delivery_id,
                            'OS_RECEIPT_NOT_FOUND', '收货单')
        # T-Q10：与采购收货共用三值解析器（检验触发模式参数一致生效）
        from meta.services.receipt.quality_mixin import resolve_inspection_required
        org_id = header.get('org_id') or supplier_location.get('org_id')
        if not resolve_inspection_required(
                self.ds, item_id,
                {'org_id': org_id, 'inventory_org_id': org_id,
                 'document_type_id': header.get('document_type_id')}):
            return []
        batch_id = raw.get('batch_id')
        serial_id = raw.get('serial_id')
        if _blank(batch_id) and _blank(serial_id):
            # SS31：需检验但无批次/序列落点 -> 免检，不冻结、不阻断。
            logger.warning(
                '[subcontract] 收货行 %s 需检验但无批次/序列落点，按免检处理',
                delivery_line_id)
            return []
        row = {
            'line_id': delivery_line_id,
            'inspection_required': 1,
            'net_qty': inspect_qty,
            'item_id': item_id,
            'org_id': header.get('org_id') or supplier_location.get('org_id'),
            'supplier_id': supplier_id,
            'supplier_site_id': supplier_location.get('id'),
            'batch_id': batch_id,
            'serial_id': serial_id,
            'uom_id': raw.get('uom_id') or po_line.get('uom_id'),
            'receipt_no': header.get('delivery_no'),
        }
        from meta.services.quality_decision import QualityError
        from meta.services.quality_inspection_service import (
            QualityInspectionService,
        )
        try:
            result = QualityInspectionService(self.ds).create_from_receipt(
                delivery_id, user_id=created_by, lines=[row],
                source_key_prefix='subcontract_receipt_line')
        except QualityError as exc:
            raise SubcontractError(
                'OS_RECEIPT_INSPECTION_FAILED', '委外收货建检失败: %s' % exc,
                {'delivery_line_id': delivery_line_id,
                 'quality_code': getattr(exc, 'code', None)})
        return list(result.get('created') or [])

    def apply_quality_decision(self, inspection_id: Any, disposition: str,
                               defect_type: Optional[str] = None
                               ) -> Dict[str, Any]:
        """R-OS-19/SS30：UD 是 defect_type / rejection_disposition 的唯一终态写者。"""
        inspection = self._load('inspections', inspection_id,
                                'OS_INSPECTION_NOT_FOUND', '检验单')
        if str(inspection.get('source_doc_type') or '') != 'receipt':
            raise SubcontractError('OS_RECEIPT_NOT_FOUND',
                                   '检验单来源不是收货单',
                                   {'inspection_id': inspection_id})
        delivery = self._load('deliveries', inspection.get('source_doc_id'),
                              'OS_RECEIPT_NOT_FOUND', '收货单')
        if str(delivery.get('doc_type') or '') != 'subcontract_receipt':
            raise SubcontractError('OS_RECEIPT_NOT_FOUND',
                                   '检验单来源不是委外收货单',
                                   {'inspection_id': inspection_id,
                                    'doc_type': delivery.get('doc_type')})
        if str(inspection.get('status') or '') not in ('accepted', 'rejected'):
            raise SubcontractError('OS_SETTLE_INSPECTION_PENDING',
                                   '检验单未到终态，禁止回写收货行',
                                   {'inspection_id': inspection_id,
                                    'status': inspection.get('status')})
        line = self._load('delivery_lines', inspection.get('source_line_id'),
                          'OS_RECEIPT_LINE_NOT_FOUND', '收货行')
        code = str(disposition or inspection.get('disposition') or '')
        if code not in self.UD_LABELS:
            raise SubcontractError('OS_RECEIPT_QUALITY_DECIDED',
                                   'UD 处置 %r 不回写收货行' % code,
                                   {'inspection_id': inspection_id,
                                    'disposition': code})
        decided = str(inspection.get('disposition') or '')
        if decided and decided != code:
            raise SubcontractError(
                'OS_RECEIPT_QUALITY_DECIDED',
                '收货行已按 %s 判定，禁止二次回写' % decided,
                {'delivery_line_id': line.get('id'),
                 'decided': decided, 'incoming': code})
        duplicate = tenant_scoped_query(self.ds, 
            'SELECT id FROM inspections WHERE source_doc_type = ? '
            'AND source_line_id = ? AND id <> ? '
            "AND status IN ('accepted', 'rejected') LIMIT 1",
            ['receipt', line.get('id'), inspection.get('id')])
        if duplicate:
            raise SubcontractError(
                'OS_RECEIPT_QUALITY_DECIDED',
                '同一收货行已存在终态检验单，禁止二次回写',
                {'delivery_line_id': line.get('id'),
                 'inspection_id': duplicate[0].get('id')})
        target_defect, target_disp = self.UD_LABELS[code]
        if code == 'scrap':
            chosen = str(defect_type or line.get('defect_type') or '')
            if chosen not in ('process_defect', 'material_defect'):
                raise SubcontractError(
                    'OS_DEFECT_TYPE_INVALID',
                    '判废必须指定 process_defect 或 material_defect',
                    {'delivery_line_id': line.get('id'),
                     'defect_type': chosen})
            target_defect = chosen
        elif code in ('return', 'rework'):
            target_defect = str(line.get('defect_type') or 'good')
        arrived = _qty(line.get('arrived_qty'))
        rejected = _qty(line.get('rejected_qty'))
        if target_defect == 'good':
            if rejected > _EPS and target_disp != 'concession':
                raise SubcontractError(
                    'OS_DEFECT_MIXED',
                    '收货行含拒收数量，不能按合格行回写（让步请用 use_as_is）',
                    {'delivery_line_id': line.get('id'),
                     'rejected_qty': rejected})
        elif abs(arrived - rejected) > _EPS:
            raise SubcontractError(
                'OS_DEFECT_MIXED', '缺陷行必须整行拒收，禁止部分行判废',
                {'delivery_line_id': line.get('id'),
                 'arrived_qty': arrived, 'rejected_qty': rejected})
        self.ds.update('delivery_lines', line.get('id'), {
            'defect_type': target_defect,
            'rejection_disposition': target_disp,
        })
        return {'delivery_line_id': line.get('id'),
                'defect_type': target_defect,
                'rejection_disposition': target_disp,
                'disposition': code}

    def resolve_settlement(self, delivery_line_id: Any) -> Dict[str, Any]:
        """R-OS-18/SS25：结算量 = arrived_qty（按该行档位价），未终态拒结算。"""
        line = self._load('delivery_lines', delivery_line_id,
                          'OS_RECEIPT_LINE_NOT_FOUND', '收货行')
        delivery = self._load('deliveries', line.get('delivery_id'),
                              'OS_RECEIPT_NOT_FOUND', '收货单')
        if str(delivery.get('doc_type') or '') != 'subcontract_receipt':
            raise SubcontractError('OS_RECEIPT_NOT_FOUND', '不是委外收货行',
                                   {'delivery_line_id': delivery_line_id})
        # R-OS-26：退回供应商的拒收行必须先完成倒冲，否则不得结算；倒冲后不可结算。
        if str(line.get('rejection_disposition') or '') == 'return_to_supplier':
            pending = self._receipt_sub_transactions(delivery_line_id)
            if pending:
                raise SubcontractError(
                    'OS_REJECT_NOT_REVERSED',
                    '拒收行退货未倒冲原耗用/报废分录，禁止结算（R-OS-26）',
                    {'delivery_line_id': delivery_line_id,
                     'transaction_ids': [tx['id'] for tx in pending]})
            return {'delivery_line_id': delivery_line_id, 'settleable': False,
                    'qty': 0.0,
                    'defect_type': str(line.get('defect_type') or 'good'),
                    'disposition': 'return', 'unit_price': None,
                    'amount': 0.0}
        inspections = tenant_scoped_query(self.ds, 
            'SELECT id, status, disposition FROM inspections '
            "WHERE source_doc_type = 'receipt' AND source_line_id = ? "
            'ORDER BY id', [delivery_line_id])
        finals = [row for row in inspections
                  if str(row.get('status') or '') in ('accepted', 'rejected')]
        if inspections and not finals:
            raise SubcontractError(
                'OS_SETTLE_INSPECTION_PENDING', '检验未到终态，不能结算',
                {'delivery_line_id': delivery_line_id})
        disposition = str(finals[0].get('disposition') or '') if finals else ''
        if finals and (not disposition or disposition == 'pending_mrb'):
            raise SubcontractError(
                'OS_SETTLE_INSPECTION_PENDING',
                '检验未给出可结算处置（pending_mrb），不能结算',
                {'delivery_line_id': delivery_line_id,
                 'disposition': disposition or None})
        qty = _qty(line.get('arrived_qty'))
        line_defect = str(line.get('defect_type') or 'good')
        if disposition in ('return', 'rework'):
            return {'delivery_line_id': delivery_line_id, 'settleable': False,
                    'qty': 0.0, 'defect_type': line_defect,
                    'disposition': disposition, 'unit_price': None,
                    'amount': 0.0}
        if not finals:
            settle_defect = line_defect            # SS30：无检验单人工值为终值
        elif disposition in ('accept', 'use_as_is'):
            settle_defect = 'good'
        else:                                       # scrap
            settle_defect = line_defect if line_defect != 'good' \
                else 'process_defect'
        po_line = self._load('purchase_order_lines', line.get('order_line_id'),
                             'OS_PO_LINE_NOT_FOUND', 'PO 行')
        resolved = self.pricing.resolve(
            _int(delivery.get('from_party_id')), po_line.get('item_id'),
            settle_defect, on_date=_day(delivery.get('arrived_at')))
        unit_price = _qty(resolved.get('unit_price')) \
            if resolved.get('matched') else None
        return {'delivery_line_id': delivery_line_id, 'settleable': True,
                'qty': qty, 'defect_type': settle_defect,
                'disposition': disposition or None,
                'unit_price': unit_price,
                'amount': round(qty * unit_price, 6)
                if unit_price is not None else None,
                'price_trace': resolved}

    # ------------------------------------------------------------------
    # 超耗扣款（R-OS-16 / §9 / GAP-14）
    # ------------------------------------------------------------------
    def resolve_over_issue(self, operation_id: Any) -> Dict[str, Any]:
        """按工序用料行计算超耗（实发 − 理论耗用 − 报废 − 已退料）。

        R-OS-16：
          · 补料（`over_issue_task_id` 非空）数量计入发料上限、不参与超耗扣款；
          · 超耗金额按材料成本（`issue_unit_cost`）计，方向为负。
        本方法只产出数据，不写库；落负向发票行见
        `create_over_issue_deduction_lines`。
        """
        operation, work_order = self._operation(operation_id)
        po_line = tenant_scoped_query(self.ds, 
            'SELECT id FROM purchase_order_lines '
            'WHERE work_order_operation_id = ? '
            "AND subcontract_scope = 'operation' "
            'ORDER BY id DESC LIMIT 1', [operation_id])
        order_line_id = po_line[0]['id'] if po_line else None
        lines: List[Dict[str, Any]] = []
        total = 0.0
        for component in self._receipt_components(work_order, operation, {}):
            item_id = component.get('component_item_id')
            if _blank(item_id):
                continue
            if not _blank(component.get('over_issue_task_id')):
                continue  # R-OS-16：补料数量不参与超耗扣款
            facts = self._custody_facts(
                operation_id=operation_id, item_id=item_id)
            # R-OS-16：超耗 = 发料 − 耗用 − 报废 − 退料（调整不计入超耗基数）
            over = round(facts['issued_qty'] - facts['consumed_qty']
                         - facts['scrapped_qty'] - facts['returned_qty'], 6)
            if over <= _EPS:
                continue
            cost = _qty(component.get('issue_unit_cost'))
            amount = round(-over * cost, 6)
            lines.append({
                'component_id': component.get('id'),
                'order_line_id': order_line_id,
                'work_order_operation_id': operation_id,
                'item_id': item_id,
                'uom_id': component.get('uom_id'),
                'description': component.get('component_name'),
                'issued_qty': facts['issued_qty'],
                'consumed_qty': facts['consumed_qty'],
                'scrapped_qty': facts['scrapped_qty'],
                'returned_qty': facts['returned_qty'],
                'over_qty': over,
                'unit_price': cost,
                'qty': round(-over, 6),
                'net_amount': amount,
            })
            total = round(total + amount, 6)
        return {'operation_id': operation_id,
                'work_order_id': work_order.get('id'),
                'order_line_id': order_line_id,
                'lines': lines,
                'total_amount': total}

    def create_over_issue_deduction_lines(self, invoice_id: Any,
                                          operation_id: Any,
                                          created_by: Optional[str] = None
                                          ) -> Dict[str, Any]:
        """把超耗以负向发票行写入草稿 `vendor_invoice_lines`（§9）。

        扣款行复用 `VI_LINE_DISCOUNT`（费用行不参与量价匹配），`order_line_id`
        锚定委外 PO 行，供 `work_order_cost` 归集为负向支出。
        """
        from meta.services.vendor_invoice_amount_service import (
            VendorInvoiceAmountService,
        )
        invoice = self._load('vendor_invoices', invoice_id,
                             'OS_INVOICE_NOT_FOUND', '采购发票')
        if str(invoice.get('status') or '') != 'draft':
            raise SubcontractError(
                'OS_INVOICE_NOT_DRAFT', '仅草稿发票可追加超耗扣款行',
                {'invoice_id': invoice_id, 'status': invoice.get('status')})
        result = self.resolve_over_issue(operation_id)
        if not result['lines']:
            return {'invoice_id': invoice_id, 'line_ids': [],
                    'total_amount': 0.0}
        line_type = tenant_scoped_query(self.ds, 
            "SELECT id FROM type_definitions WHERE code = 'VI_LINE_DISCOUNT' "
            'ORDER BY id LIMIT 1')
        if not line_type:
            raise SubcontractError(
                'OS_LINE_TYPE_MISSING', '未配置采购发票扣款行类型（VI_LINE_DISCOUNT）')
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(MAX(line_no), 0) AS line_no '
            'FROM vendor_invoice_lines WHERE invoice_id = ?', [invoice_id])
        next_no = _int(rows[0].get('line_no')) if rows else 0
        line_ids: List[int] = []
        amount_service = VendorInvoiceAmountService(self.ds)
        for line in result['lines']:
            next_no += 1
            line_id = self.ds.insert('vendor_invoice_lines', {
                'invoice_id': invoice_id,
                'line_no': next_no,
                'line_type_id': line_type[0]['id'],
                'order_line_id': line.get('order_line_id'),
                'item_id': line.get('item_id'),
                'uom_id': line.get('uom_id'),
                'description': line.get('description'),
                'qty': line.get('qty'),
                'unit_price': line.get('unit_price'),
                'net_amount': line.get('net_amount'),
                'price_source': 'manual',
                'price_trace': json.dumps(
                    {'source': 'over_issue_deduction',
                     'operation_id': operation_id},
                    ensure_ascii=False),
                'match_status': 'matched',
                'created_by': created_by,
            })
            line_ids.append(line_id)
            # 税额 / 价税合计按行重算，再汇总抬头（负数方向保持不变）
            amount_service.recompute_line(line_id)
        amount_service.recompute_order(invoice_id)
        return {'invoice_id': invoice_id, 'line_ids': line_ids,
                'total_amount': result['total_amount']}

    # ------------------------------------------------------------------
    # 供应商保管段事实的唯一聚合（§26.3 R1 / SS35）
    # ------------------------------------------------------------------
    def _custody_facts(self, *, operation_id: Optional[Any] = None,
                       work_order_id: Optional[Any] = None,
                       item_id: Optional[Any] = None,
                       location_id: Optional[Any] = None,
                       party_id: Optional[Any] = None,
                       group_by: Optional[Iterable[str]] = None
                       ) -> Dict[str, Any]:
        """供应商保管段事实的唯一聚合实现。

        净额 = 发料 − 耗用 − 退料 − 报废 − 调整
        （`adjusted_qty` 为净出库：盘亏为正、盘盈为负，已在净额中扣减）。

        归属口径（唯一写法，R-OS-27）：
          · 发料 / 调整：`inventory_issue_lines.work_order_operation_id`
            （发料腿在 owned 段，按移动类型 `ISSUE_TO_SUBCONTRACTOR` 识别；
            调整分录在 supplier_custody 段；镜像入库腿不计）
          · 耗用 / 退料 / 报废：`source_doc_type='work_order_operation'`
            AND `source_doc_id = 工序 id`
          · 工单级（`work_order_id`）：工序集合由 `work_order_operations`
            派生，故工单级恒等于 Σ 工序级（R-OS-24）
          · 冲销分录按 `reversal_of_transaction_id` 回溯原移动类型，
            方向相反，在求和中天然冲抵

        `group_by` 取 `location` / `item` / `party` 子集（对账台账侧使用）：
        返回各组的有符号净额（库存口径，入库为正），此时顶层 `net_qty`
        为各组之和。
        """
        if group_by:
            columns = {'location': 'location_id', 'item': 'item_id',
                       'party': 'custodian_party_id'}
            names = list(group_by)
            select = ', '.join('t.' + columns[name] for name in names)
            where = ['t.stock_segment_type = ?']
            params: List[Any] = [SEGMENT_SUPPLIER_CUSTODY]
            if location_id is not None:
                where.append('t.location_id = ?')
                params.append(location_id)
            if party_id is not None:
                where.append('t.custodian_party_id = ?')
                params.append(party_id)
            if item_id is not None:
                where.append('t.item_id = ?')
                params.append(item_id)
            rows = tenant_scoped_query(self.ds, 
                'SELECT %s, COALESCE(SUM(CASE WHEN t.direction = ? '
                'THEN -t.qty ELSE t.qty END), 0) AS net_qty '
                'FROM inventory_transactions t WHERE %s GROUP BY %s'
                % (select, ' AND '.join(where), select),
                ['out'] + params)
            result_rows: List[Dict[str, Any]] = []
            for row in rows:
                entry = {columns[name]: row.get(columns[name])
                         for name in names}
                entry['net_qty'] = round(_qty(row.get('net_qty')), 6)
                result_rows.append(entry)
            return {'rows': result_rows,
                    'net_qty': round(
                        sum(row['net_qty'] for row in result_rows), 6)}

        if operation_id is not None:
            issue_scope = 'il.work_order_operation_id = ?'
            issue_scope_params: List[Any] = [operation_id]
            doc_scope = ("t.source_doc_type = 'work_order_operation' "
                         'AND t.source_doc_id = ?')
            doc_scope_params: List[Any] = [str(operation_id)]
        elif work_order_id is not None:
            op_scope = ('(SELECT id FROM work_order_operations '
                        'WHERE work_order_id = ?)')
            doc_op_scope = ('(SELECT CAST(id AS TEXT) FROM work_order_operations '
                            'WHERE work_order_id = ?)')
            issue_scope = 'il.work_order_operation_id IN %s' % op_scope
            issue_scope_params = [work_order_id]
            doc_scope = ("t.source_doc_type = 'work_order_operation' "
                         'AND t.source_doc_id IN %s' % doc_op_scope)
            doc_scope_params = [work_order_id]
        else:
            issue_scope = '1 = 1'
            issue_scope_params = []
            doc_scope = "t.source_doc_type = 'work_order_operation'"
            doc_scope_params = []

        sign = ('CASE WHEN t.direction = ? THEN t.qty '
                'ELSE -t.qty END')
        issue_where = [
            issue_scope,
            "t.source_doc_type IN ('inventory_issue', "
            "'inventory_transaction')",
            '(ty.code = ? OR (ty.code IN (?, ?) '
            'AND t.stock_segment_type = ?))',
        ]
        issue_params = issue_scope_params + [
            TXN_ISSUE] + list(CUSTODY_ADJUST_CODES) + [
            SEGMENT_SUPPLIER_CUSTODY]
        if item_id is not None:
            issue_where.append('il.item_id = ?')
            issue_params.append(item_id)
        if location_id is not None:
            issue_where.append('t.location_id = ?')
            issue_params.append(location_id)
        if party_id is not None:
            issue_where.append('t.custodian_party_id = ?')
            issue_params.append(party_id)
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(CASE WHEN ty.code = ? THEN %s '
            'ELSE 0 END), 0) AS issued_qty, '
            'COALESCE(SUM(CASE WHEN ty.code IN (?, ?) THEN %s '
            'ELSE 0 END), 0) AS adjusted_qty '
            'FROM inventory_transactions t '
            'JOIN inventory_issue_lines il ON CAST(il.id AS TEXT) = CAST(t.source_line_id AS TEXT) '
            'LEFT JOIN inventory_transactions o '
            'ON o.id = t.reversal_of_transaction_id '
            'JOIN inventory_transaction_types ty '
            'ON ty.id = COALESCE(o.transaction_type_id, '
            't.transaction_type_id) WHERE %s'
            % (sign, sign, ' AND '.join(issue_where)),
            [TXN_ISSUE, 'out'] + list(CUSTODY_ADJUST_CODES) + ['out']
            + issue_params)
        issued = _qty(rows[0].get('issued_qty')) if rows else 0.0
        adjusted = _qty(rows[0].get('adjusted_qty')) if rows else 0.0

        doc_where = [doc_scope, 't.stock_segment_type = ?',
                     'ty.code IN (?, ?, ?)']
        doc_params = doc_scope_params + [
            SEGMENT_SUPPLIER_CUSTODY] + list(CUSTODY_OUTFLOW_CODES)
        if item_id is not None:
            doc_where.append('t.item_id = ?')
            doc_params.append(item_id)
        if location_id is not None:
            doc_where.append('t.location_id = ?')
            doc_params.append(location_id)
        if party_id is not None:
            doc_where.append('t.custodian_party_id = ?')
            doc_params.append(party_id)
        rows = tenant_scoped_query(self.ds, 
            'SELECT COALESCE(SUM(CASE WHEN ty.code = ? THEN %s '
            'ELSE 0 END), 0) AS consumed_qty, '
            'COALESCE(SUM(CASE WHEN ty.code = ? THEN %s '
            'ELSE 0 END), 0) AS returned_qty, '
            'COALESCE(SUM(CASE WHEN ty.code = ? THEN %s '
            'ELSE 0 END), 0) AS scrapped_qty '
            'FROM inventory_transactions t '
            'LEFT JOIN inventory_transactions o '
            'ON o.id = t.reversal_of_transaction_id '
            'JOIN inventory_transaction_types ty '
            'ON ty.id = COALESCE(o.transaction_type_id, '
            't.transaction_type_id) WHERE %s'
            % (sign, sign, sign, ' AND '.join(doc_where)),
            [TXN_CONSUME, 'out', TXN_TRANSFER_OUT, 'out', TXN_SCRAP,
             'out'] + doc_params)
        consumed = _qty(rows[0].get('consumed_qty')) if rows else 0.0
        returned = _qty(rows[0].get('returned_qty')) if rows else 0.0
        scrapped = _qty(rows[0].get('scrapped_qty')) if rows else 0.0

        net = issued - consumed - returned - scrapped - adjusted
        return {
            'issued_qty': round(issued, 6),
            'consumed_qty': round(consumed, 6),
            'returned_qty': round(returned, 6),
            'scrapped_qty': round(scrapped, 6),
            'adjusted_qty': round(adjusted, 6),
            'net_qty': round(net, 6),
        }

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
        rows = tenant_scoped_query(self.ds, 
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
        # 净发料（发料 − 红冲），不是超耗量；超耗 = 净发料 − 理论耗用
        net_issued = self._issued_qty(operation.get('id'),
                                      component.get('component_item_id'))
        total = net_issued + quantity
        if total - required <= _EPS:
            return
        task_id = raw.get('over_issue_task_id') \
            or component.get('over_issue_task_id')
        if _blank(task_id):
            raise SubcontractError(
                'OS_ISSUE_OVER_LIMIT', '超发必须关联已审批补料任务',
                {'component_id': component['id'], 'required': required,
                 'issued': net_issued, 'qty': quantity})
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
                 'issued': net_issued, 'qty': quantity,
                 'tolerance_pct': tolerance})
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
        """工序累计发料量（净额）：事实聚合统一委托 `_custody_facts`。"""
        return self._net_issued_qty(operation_id, item_id)

    def _net_issued_qty(self, operation_id: Any, item_id: Any = None) -> float:
        """发料净额（R-OS-05 发料上限口径）。

        只统计发料腿（`ISSUE_TO_SUBCONTRACTOR` 及其红冲），不减耗用/退料/
        报废、不加调整；镜像的 custodian 入库腿不计入。
        """
        return self._custody_facts(
            operation_id=operation_id, item_id=item_id)['issued_qty']

    def work_order_custody_net(self, work_order_id: Any) -> float:
        """工单级委外事实净额（R-OS-24）：发料 − 耗用 − 退料 − 报废 − 调整。

        全部按 `inventory_transactions` 事实聚合，不读投影；工序集合由
        `work_order_operations` 派生，故恒等于 Σ 工序净额（R-OS-27）。
        量纲 = 组件数量（与 `qty_sent` 一致）。
        """
        return self._custody_facts(work_order_id=work_order_id)['net_qty']

    def operation_custody_net(self, operation_id: Any) -> float:
        """工序级委外事实净额（R-OS-11 / R-OS-12）：
        发料 − 耗用 − 退料 − 报废 − 调整。

        全部按 `inventory_transactions` 事实聚合，不读投影；量纲 = 组件数量。
        """
        return self._custody_facts(operation_id=operation_id)['net_qty']

    def operation_custody_breakdown(self, operation_id: Any) -> Dict[str, Any]:
        """工序级委外对账分解（R-OS-12 左侧五项 + 净额）。

        口径：发料 − 耗用 − 退料 − 报废 − 调整；其中
        `adjusted_qty` 为净出库（盘亏 − 盘盈），已在净额中扣减。
        """
        return {'operation_id': operation_id,
                **self._custody_facts(operation_id=operation_id)}

    def reconcile_custody(self, supplier_location_id: Optional[Any] = None,
                          custodian_party_id: Optional[Any] = None
                          ) -> Dict[str, Any]:
        """R-OS-12 对账报表：供应商保管段台账净额 vs 库存余额投影。

        按 (location_id, item_id, custodian_party_id) 分组校验
        「Σ发料 − Σ耗用 − Σ退料 − Σ报废 + Σ调整 = 供应商处库存余额」。
        冲销分录方向与原分录相反（`reversal_of_transaction_id`），
        在台账求和中天然冲抵；`ok=False` 的行即台账与余额漂移。
        """
        ledger_rows = self._custody_facts(
            group_by=('location', 'item', 'party'),
            location_id=supplier_location_id,
            party_id=custodian_party_id)['rows']
        bal_where = ['stock_segment_type = ?']
        bal_params: List[Any] = [SEGMENT_SUPPLIER_CUSTODY]
        if supplier_location_id is not None:
            bal_where.append('location_id = ?')
            bal_params.append(supplier_location_id)
        if custodian_party_id is not None:
            bal_where.append('custodian_party_id = ?')
            bal_params.append(custodian_party_id)
        balance_rows = tenant_scoped_query(self.ds, 
            'SELECT location_id, item_id, custodian_party_id, '
            'COALESCE(SUM(qty_on_hand), 0) AS balance_qty '
            'FROM inventory_balances WHERE %s '
            'GROUP BY location_id, item_id, custodian_party_id'
            % ' AND '.join(bal_where), bal_params)

        def group_key(row: Dict[str, Any]) -> tuple:
            return (row.get('location_id'), row.get('item_id'),
                    row.get('custodian_party_id'))

        ledger = {group_key(row): _qty(row.get('net_qty'))
                  for row in ledger_rows}
        balance = {group_key(row): _qty(row.get('balance_qty'))
                   for row in balance_rows}
        rows: List[Dict[str, Any]] = []
        for group in sorted(set(ledger) | set(balance),
                            key=lambda item: tuple(str(part) for part in item)):
            ledger_qty = ledger.get(group, 0.0)
            balance_qty = balance.get(group, 0.0)
            diff = round(ledger_qty - balance_qty, 6)
            rows.append({
                'location_id': group[0],
                'item_id': group[1],
                'custodian_party_id': group[2],
                'ledger_qty': round(ledger_qty, 6),
                'balance_qty': round(balance_qty, 6),
                'diff_qty': diff,
                'ok': abs(diff) <= _EPS,
            })
        return {
            'ok': all(row['ok'] for row in rows),
            'checked_groups': len(rows),
            'rows': rows,
        }

    def assert_operation_cancel_allowed(self, operation_id: Any) -> Dict[str, Any]:
        """R-OS-11：取消工序前必须「PO 行已取消 + 供应商处余额为 0」。

        非外协工序直接放行；外协工序有未取消的委外 PO 行，或工序级
        委外净额不为 0 时抛 `OS_CANCEL_HAS_CUSTODY_BALANCE`。
        """
        operation = self._load('work_order_operations', operation_id,
                               'OS_OPERATION_NOT_FOUND', '工序')
        if not _int(operation.get('is_outside_processing')):
            return {'operation_id': operation_id, 'custody_net_qty': 0.0}
        open_lines = tenant_scoped_query(self.ds, 
            'SELECT id, line_no, status FROM purchase_order_lines '
            "WHERE work_order_operation_id = ? AND subcontract_scope = 'operation' "
            "AND COALESCE(status, '') NOT IN ('cancelled', 'closed') "
            'ORDER BY id', [operation_id])
        net = self.operation_custody_net(operation_id)
        if open_lines or abs(net) > _EPS:
            raise SubcontractError(
                'OS_CANCEL_HAS_CUSTODY_BALANCE',
                '取消工序前须先取消委外采购行并清空供应商处余额（R-OS-11）',
                {'operation_id': operation_id,
                 'open_po_lines': [
                     {'id': row.get('id'), 'line_no': row.get('line_no'),
                      'status': row.get('status')} for row in open_lines],
                 'custody_net_qty': round(net, 6)})
        return {'operation_id': operation_id,
                'custody_net_qty': round(net, 6)}

    def _custody_balance(self, location_id: Any, item_id: Any,
                         batch_id: Any, supplier_id: int) -> float:
        rows = tenant_scoped_query(self.ds, 
            'SELECT qty_on_hand FROM inventory_balances '
            'WHERE location_id = ? AND item_id = ? '
            'AND COALESCE(batch_id, 0) = ? '
            "AND stock_status = 'unrestricted' "
            'AND stock_segment_type = ? AND custodian_party_id = ?',
            [location_id, item_id, _int(batch_id), SEGMENT_SUPPLIER_CUSTODY,
             supplier_id])
        return _qty(rows[0].get('qty_on_hand')) if rows else 0.0

    def _return_seq(self, operation_id: Any, component_id: Any) -> int:
        rows = tenant_scoped_query(self.ds, 
            'SELECT COUNT(*) AS cnt FROM inventory_transactions '
            'WHERE source_doc_type = ? AND source_doc_id = ? '
            'AND source_event_key LIKE ?',
            ['work_order_operation', str(operation_id),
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
            return self.posting.post_entries(entries, source)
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

    def _apply_qty_projection(self, name: str, parent_ids: List[Any]) -> None:
        """数量投影覆盖写；失败仅告警，不阻断已落账事实（§21 验收 4）。"""
        try:
            apply_projection(self.ds, name, parent_ids)
        except Exception as error:  # noqa: BLE001 - 派生列失败不阻断过账
            logger.warning('数量投影 %s 失败（已忽略）: %s', name, error)

    def _recalc_operation(self, operation_id: Any) -> None:
        """qty_subcontracted / qty_sent 按事实流覆盖写（§21）。"""
        self._apply_qty_projection('subcontract_operation_qty', [operation_id])

    # ------------------------------------------------------------------
    # 冲销辅助
    # ------------------------------------------------------------------
    def _receipt_sub_transactions(self, delivery_line_id: Any
                                  ) -> List[Dict[str, Any]]:
        """该收货行未倒冲的耗用/报废子事务（R-OS-26 倒冲对象）。"""
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM inventory_transactions '
            'WHERE source_event_key IN (?, ?) '
            'AND (reversal_of_transaction_id IS NULL '
            'OR reversal_of_transaction_id = 0) '
            'AND id NOT IN (SELECT reversal_of_transaction_id '
            'FROM inventory_transactions '
            'WHERE reversal_of_transaction_id IS NOT NULL) ORDER BY id',
            ['%s:%s' % (EVENT_CONSUME, delivery_line_id),
             '%s:%s' % (EVENT_SCRAP, delivery_line_id)])

    def _reversal_transaction_ids(self, delivery_line_id: Any) -> List[int]:
        """该收货行已有的红冲分录 id（幂等返回用）。"""
        originals = tenant_scoped_query(self.ds, 
            'SELECT id FROM inventory_transactions '
            'WHERE source_event_key IN (?, ?) ORDER BY id',
            ['%s:%s' % (EVENT_CONSUME, delivery_line_id),
             '%s:%s' % (EVENT_SCRAP, delivery_line_id)])
        ids = [row['id'] for row in originals]
        if not ids:
            return []
        placeholders = ','.join('?' * len(ids))
        rows = tenant_scoped_query(self.ds, 
            'SELECT id FROM inventory_transactions '
            'WHERE reversal_of_transaction_id IN (%s) ORDER BY id' % placeholders,
            ids)
        return [row['id'] for row in rows]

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
            rows = tenant_scoped_query(self.ds, 
                'SELECT * FROM inventory_transactions '
                'WHERE source_event_key IN (?, ?) '
                'AND (reversal_of_transaction_id IS NULL '
                'OR reversal_of_transaction_id = 0)', keys)
        elif group not in (None, ''):
            rows = tenant_scoped_query(self.ds, 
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
        """R-OS-17：仅「有效」发票行阻止冲销。

        发票 `cancelled` / `reversed` 后自动解锁；红冲单自身
        （`reversal_of_invoice_id` 非空）不算有效凭证。
        """
        ids = [rid for rid in receipt_line_ids if rid]
        if not ids:
            return
        placeholders = ','.join('?' * len(ids))
        rows = tenant_scoped_query(self.ds, 
            'SELECT DISTINCT vil.receipt_line_id '
            'FROM vendor_invoice_lines vil '
            'JOIN vendor_invoices vi ON vi.id = vil.invoice_id '
            'WHERE vil.receipt_line_id IN (%s) '
            "AND COALESCE(vi.status, '') NOT IN ('cancelled', 'reversed') "
            'AND COALESCE(vi.reversal_of_invoice_id, 0) = 0'
            % placeholders, ids)
        if rows:
            raise SubcontractError(
                'OS_INVOICE_LINKED', '收货行已被有效发票引用，禁止冲销（R-OS-17）',
                {'receipt_line_ids': [row['receipt_line_id'] for row in rows]})

    def _refresh_projections_after_reversal(self, targets: List[Dict[str, Any]]
                                            ) -> None:
        """冲销后按事实流重算受影响的数量投影（§21 覆盖写，含耗用与退料）。"""
        component_ids = set()
        operation_ids = set()
        for tx in targets:
            source_line_id = tx.get('source_line_id')
            if _blank(source_line_id):
                continue
            key = str(tx.get('source_event_key') or '')
            if tx.get('source_doc_type') == 'inventory_issue':
                rows = tenant_scoped_query(self.ds, 
                    'SELECT work_order_operation_id FROM inventory_issue_lines '
                    'WHERE id = ?', [source_line_id])
                if rows and rows[0].get('work_order_operation_id'):
                    operation_ids.add(rows[0]['work_order_operation_id'])
            if key.startswith(EVENT_CONSUME + ':') or \
                    key.startswith(EVENT_SCRAP + ':') or \
                    key.startswith(EVENT_RETURN + ':'):
                component_ids.add(source_line_id)
        for operation_id in operation_ids:
            self._recalc_operation(operation_id)
        if component_ids:
            self._apply_qty_projection('subcontract_component_qty',
                                       sorted(component_ids))

    def _recent_transactions(self, event_keys: Iterable[str]
                             ) -> List[Dict[str, Any]]:
        keys = [key for key in event_keys if key]
        if not keys:
            return []
        placeholders = ','.join('?' * len(keys))
        return tenant_scoped_query(self.ds, 
            'SELECT * FROM inventory_transactions '
            'WHERE source_event_key IN (%s) AND (reversal_of_transaction_id IS NULL '
            'OR reversal_of_transaction_id = 0) ORDER BY id' % placeholders, keys)


# ---------------------------------------------------------------------------
# 数量投影注册（spec §21）：stream 在注册时解析，路径失败即 fail-closed
# ---------------------------------------------------------------------------
register_projection('subcontract_operation_qty', {
    'table': 'work_order_operations',
    'pk': 'id',
    'columns': ['qty_subcontracted', 'qty_sent'],
    'stream': 'meta.services.subcontract_service.operation_qty_stream',
    'updated_at': 'updated_at',
})

register_projection('subcontract_component_qty', {
    'table': 'work_order_components',
    'pk': 'id',
    'columns': ['qty_consumed', 'qty_returned'],
    'stream': 'meta.services.subcontract_service.component_qty_stream',
    'updated_at': 'updated_at',
})
