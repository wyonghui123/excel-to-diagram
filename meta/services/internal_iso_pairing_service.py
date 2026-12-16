# -*- coding: utf-8 -*-
"""跨法人内部购销：内部 PO → 内部 SO 配对服务（P2-2）。

依据:
  docs/specs/spec-intercompany-iso-so-po-2026-11-20.md v1.7 §4 / §5 / §6
  docs/specs/spec-internal-trade-ssot-2026-11-19.md v1.8 D6 / D10 / D11
  docs/specs/spec-intercompany-iso-p2-2026-11-20/spec.md §4.1

单一事实:
  · 转移价唯一 owner = purchase_order_line.unit_price；本服务只复制，不改写 PO；
  · 配对单向：只写 sales_order.source_purchase_order_id / 行 source_purchase_order_line_id；
  · 内部判定不落字段：卖方必须是 party.source='org'，法人由组织树上溯；
  · 价格快照写 price_source='internal_po' + price_trace，之后只读（拦截器守卫）。

口径:
  · 只从「已确认」的内部 PO 派单（confirmed），重复派单返回既有 SO；
  · 头 1:1 + 行 1:1，不拆分 pair；
  · 双方必须不同法人，同法人走 transfer_order；
  · 建单走 BO 框架（crud_create），取号在事务外完成。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from meta.core.metadata_resolver import MetadataResolver
from meta.core.action_kernel import created_id
from meta.core.tenant_sql_guard import (
    tenant_scoped_execute, tenant_scoped_query,
)

logger = logging.getLogger(__name__)

OBJECT_TYPE = 'purchase_order'
SALES_ORDER = 'sales_order'

INTERNAL_PO_TYPE_CODE = 'INTERNAL_PO'
INTERNAL_SO_TYPE_CODE = 'INTERNAL_SO'
REQUIRED_PO_STATUS = 'confirmed'

SO_GOODS_TYPE_CODE = 'STD'
SO_SERVICE_TYPE_CODE = 'SVC'


class InternalIsoPairingError(Exception):
    """配对失败（message 直接回给调用方，code 用于区分原因）。"""

    def __init__(self, message: str, code: str = 'INTERNAL_ISO_FAILED'):
        super().__init__(message)
        self.message = message
        self.code = code


def build_so_header(
    po: Dict[str, Any],
    *,
    document_type_id: Any,
    customer_account_id: Any,
    order_no: Any,
) -> Dict[str, Any]:
    """组装内部 SO 头（纯函数，供单测直接断言字段复制口径）。"""
    data = {
        'order_no': order_no,
        'document_type_id': document_type_id,
        'order_date': po.get('order_date'),
        'customer_account_id': customer_account_id,
        'org_id': po.get('seller_org_id'),
        'currency_id': po.get('currency_id'),
        'payment_term_id': po.get('payment_term_id'),
        'source_purchase_order_id': po.get('id'),
        'status': 'draft',
        'ship_to_party_id': po.get('buyer_party_id'),
        'description': po.get('description'),
    }
    return {k: v for k, v in data.items() if v is not None}


def build_so_line(
    po_line: Dict[str, Any],
    *,
    sales_order_id: Any,
    sequence: int,
    line_type_id: Any,
    snapshot_at: Optional[str] = None,
) -> Dict[str, Any]:
    """组装内部 SO 行：数量 / 单位 / 单价 / 税码复制，写 internal_po 快照。"""
    qty = po_line.get('qty')
    unit_price = po_line.get('unit_price')
    net_amount = None
    if qty is not None and unit_price is not None:
        net_amount = float(qty) * float(unit_price)
    trace = {
        'po_id': po_line.get('order_id'),
        'po_line_id': po_line.get('id'),
        'po_unit_price': unit_price,
        'snapshot_at': snapshot_at or po_line.get('snapshot_at'),
    }
    data = {
        'order_id': sales_order_id,
        'line_no': '%04d' % sequence,
        'line_type_id': line_type_id,
        'item_id': po_line.get('item_id'),
        'description': po_line.get('description') or '',
        'qty': qty,
        'uom_id': po_line.get('uom_id'),
        'unit_price': unit_price,
        'net_amount': net_amount,
        'tax_code_id': po_line.get('tax_code_id'),
        'price_source': 'internal_po',
        'price_trace': json.dumps(trace, ensure_ascii=False),
        'source_purchase_order_line_id': po_line.get('id'),
        'requested_date': po_line.get('requested_date'),
    }
    return {k: v for k, v in data.items() if v is not None}


class InternalIsoPairingService:
    """内部 PO → 内部 SO（头 1:1 + 行 1:1）。"""

    def __init__(self, data_source=None, framework=None, number_service=None):
        self._ds = data_source
        self._framework = framework
        self._number_service = number_service

    # ------------------------------------------------------------------ 依赖
    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    @property
    def framework(self):
        if self._framework is None:
            from meta.core.bo_framework import bo_framework
            self._framework = bo_framework
        return self._framework

    @property
    def number_service(self):
        if self._number_service is None:
            from meta.services.document_number_service import DocumentNumberService
            self._number_service = DocumentNumberService(self.ds)
        return self._number_service

    # ------------------------------------------------------------------ 主入口
    def create_internal_so(self, purchase_order_id: int) -> Dict[str, Any]:
        """从内部 PO 派发内部 SO；重复请求返回既有 SO（幂等）。"""
        po = self._load_po(purchase_order_id)
        self._assert_po_status(po)
        self._assert_internal_po_type(po)
        po = self._enrich_parties(po)
        po['seller_org_id'] = self._seller_org_id(po['supplier_party_id'])
        self._assert_distinct_legal_entities(po['org_id'], po['seller_org_id'])

        po_lines = self._load_po_lines(purchase_order_id)
        if not po_lines:
            raise InternalIsoPairingError(
                '内部采购订单 %s 没有可派发的行' % po.get('order_no'),
                'PO_LINES_EMPTY')

        document_type_id = self._resolve_type_id(
            SALES_ORDER, 'header', INTERNAL_SO_TYPE_CODE)
        customer_account_id = self._resolve_customer_account(
            po['supplier_party_id'], po['buyer_party_id'])
        line_type_ids = self._resolve_line_type_ids(po_lines)

        order_no = self.number_service.allocate_for(
            SALES_ORDER,
            {'document_type_id': document_type_id, 'order_date': po.get('order_date')})

        header_data = build_so_header(
            po, document_type_id=document_type_id,
            customer_account_id=customer_account_id, order_no=order_no)

        result: Dict[str, Any] = {
            'sales_order_id': None, 'order_no': order_no,
            'created': False, 'lines': [],
        }
        with self.framework.transaction():
            existing = self._find_existing_sales_order(purchase_order_id)
            if existing:
                result.update({
                    'sales_order_id': existing.get('id'),
                    'order_no': existing.get('order_no'),
                    'created': False,
                })
                return result

            created = self.framework.execute(
                SALES_ORDER, 'crud_create', header_data)
            if not created or not created.success:
                concurrent = self._find_existing_sales_order(purchase_order_id)
                if concurrent:
                    result.update({
                        'sales_order_id': concurrent.get('id'),
                        'order_no': concurrent.get('order_no'),
                        'created': False,
                    })
                    return result
                raise InternalIsoPairingError(
                    '创建内部销售订单失败: %s'
                    % getattr(created, 'message', '未知错误'),
                    'SALES_ORDER_CREATE_FAILED')
            sales_order_id = self._created_id(created)

            for sequence, po_line in enumerate(po_lines, start=1):
                line_data = build_so_line(
                    po_line, sales_order_id=sales_order_id,
                    sequence=sequence,
                    line_type_id=self._line_type_for(po_line, line_type_ids),
                    snapshot_at=datetime.utcnow().isoformat(timespec='seconds'))
                line_result = self.framework.execute(
                    'sales_order_line', 'crud_create', line_data)
                if not line_result or not line_result.success:
                    raise InternalIsoPairingError(
                        '创建内部销售订单行失败（PO 行 %s）: %s'
                        % (po_line.get('line_no'),
                           getattr(line_result, 'message', '未知错误')),
                        'SALES_ORDER_LINE_CREATE_FAILED')
                result['lines'].append({
                    'source_purchase_order_line_id': po_line.get('id'),
                    'sales_order_line_id': self._created_id(line_result),
                    'qty': po_line.get('qty'),
                    'unit_price': po_line.get('unit_price'),
                })

        result.update({'sales_order_id': sales_order_id, 'created': True})
        logger.info('[InternalIso] PO#%s → SO#%s（%d 行）',
                    purchase_order_id, sales_order_id, len(result['lines']))
        return result

    # ------------------------------------------------------------------ 读
    def _load_po(self, purchase_order_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?'
            % MetadataResolver.table_name('purchase_order'),
            [purchase_order_id])
        if not rows:
            raise InternalIsoPairingError(
                '采购订单不存在: %s' % purchase_order_id, 'PO_NOT_FOUND')
        return dict(rows[0])

    def _load_po_lines(self, purchase_order_id: Any) -> List[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE order_id = ? ORDER BY line_no, id'
            % MetadataResolver.table_name('purchase_order_line'),
            [purchase_order_id])
        lines = [dict(r) for r in rows]
        type_ids = {r.get('line_type_id') for r in lines if r.get('line_type_id')}
        if not type_ids:
            return lines
        placeholders = ','.join(['?'] * len(type_ids))
        type_rows = tenant_scoped_query(
            self.ds,
            'SELECT id, code FROM type_definitions WHERE id IN (%s)' % placeholders,
            sorted(type_ids))
        code_by_id = {r['id']: r['code'] for r in type_rows}
        for line in lines:
            line['line_type_code'] = code_by_id.get(line.get('line_type_id'))
        return lines

    def _find_existing_sales_order(
            self, purchase_order_id: Any) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE source_purchase_order_id = ?'
            % MetadataResolver.table_name(SALES_ORDER, 'sales_orders'),
            [purchase_order_id])
        return dict(rows[0]) if rows else None

    # ---------------------------------------------------------------- 配对解析
    def parse_pair(self, line: Dict[str, Any],
                   side: str = 'ap') -> Optional[Dict[str, Any]]:
        """发票行锚点 → pair（唯一解析实现，Spec §4.3）。

        side='ar': order_line_id 视为 SO 行；shipment_line_id → 发运行 → SO 行。
        side='ap': schedule_id → 计划行 → PO 行；order_line_id → PO 行；
                   直发 shipment_line_id → 发运行 → SO 行 → PO 行。
        解析失败返回 None（调用方进 exception，不阻断）。
        """
        try:
            return self._parse_pair(line or {}, side)
        except Exception as exc:  # 解析只服务守卫，任何异常一律降级为「无 pair」
            logger.warning('[internal_iso] parse_pair failed: %s', exc)
            return None

    def _parse_pair(self, line: Dict[str, Any],
                    side: str) -> Optional[Dict[str, Any]]:
        shipment_line_id = line.get('shipment_line_id')
        if side == 'ar':
            if shipment_line_id:
                return self._pair_from_shipment(shipment_line_id)
            return self._pair_from_so_line(line.get('order_line_id'))
        # ap
        if shipment_line_id:
            return self._pair_from_shipment(shipment_line_id)
        schedule_id = line.get('schedule_id')
        if schedule_id:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT * FROM %s WHERE id = ?'
                % MetadataResolver.table_name('purchase_order_schedule'),
                [schedule_id])
            if rows:
                return self._pair_from_po_line(dict(rows[0]).get('line_id'))
        return self._pair_from_po_line(line.get('order_line_id'))

    def _pair_from_shipment(self, shipment_line_id: Any) -> Optional[Dict[str, Any]]:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?'
            % MetadataResolver.table_name('shipment_line'),
            [shipment_line_id])
        if not rows:
            return None
        shipment = dict(rows[0])
        return self._pair_from_so_line(
            shipment.get('order_line_id'),
            shipment_line_id=shipment.get('id'),
            delivery_id=shipment.get('delivery_id'))

    def _pair_from_so_line(self, so_line_id: Any,
                           shipment_line_id: Any = None,
                           delivery_id: Any = None) -> Optional[Dict[str, Any]]:
        if so_line_id in (None, ''):
            return None
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?'
            % MetadataResolver.table_name('sales_order_line'),
            [so_line_id])
        if not rows:
            return None
        so_line = dict(rows[0])
        so = self._load_sales_order(so_line.get('order_id'))
        po_id = so.get('source_purchase_order_id') if so else None
        if po_id in (None, ''):
            return None
        return {
            'sales_order_id': so_line.get('order_id'),
            'sales_order_line_id': so_line.get('id'),
            'purchase_order_id': po_id,
            'purchase_order_line_id': so_line.get('source_purchase_order_line_id'),
            'shipment_line_id': shipment_line_id,
            'delivery_id': delivery_id,
        }

    def _pair_from_po_line(self, po_line_id: Any) -> Optional[Dict[str, Any]]:
        if po_line_id in (None, ''):
            return None
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?'
            % MetadataResolver.table_name('purchase_order_line'),
            [po_line_id])
        if not rows:
            return None
        po_line = dict(rows[0])
        so_rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE source_purchase_order_line_id = ?'
            % MetadataResolver.table_name('sales_order_line'),
            [po_line_id])
        if not so_rows:
            return None
        so_line = dict(so_rows[0])
        return {
            'sales_order_id': so_line.get('order_id'),
            'sales_order_line_id': so_line.get('id'),
            'purchase_order_id': po_line.get('order_id'),
            'purchase_order_line_id': po_line.get('id'),
            'shipment_line_id': None,
            'delivery_id': None,
        }

    def _load_sales_order(self, sales_order_id: Any) -> Dict[str, Any]:
        if sales_order_id in (None, ''):
            return {}
        rows = tenant_scoped_query(
            self.ds,
            'SELECT * FROM %s WHERE id = ?'
            % MetadataResolver.table_name(SALES_ORDER, 'sales_orders'),
            [sales_order_id])
        return dict(rows[0]) if rows else {}

    # ---------------------------------------------------------------- 变更传播
    def propagate_po_change(self, purchase_order_id: int,
                            change_type: str,
                            payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """PO 为源的单向传播（spec §6.2）。

        change_type: reduce / cancel / close / reopen
        · 已发生履约（存在非草稿交货）时禁止 reduce / cancel；
        · reopen 不自动恢复已关闭 SO，只回执说明；
        · 只改 SO，不回写 PO。
        """
        payload = payload or {}
        so = self._find_existing_sales_order(purchase_order_id)
        if not so:
            raise InternalIsoPairingError(
                '内部采购订单 %s 尚未派生内部销售订单' % purchase_order_id,
                'PAIR_NOT_FOUND')

        if change_type == 'reopen':
            return {'sales_order_id': so.get('id'), 'changed': False,
                    'reason': 'reopen 不自动恢复已关闭的内部销售订单'}

        if change_type not in ('reduce', 'cancel', 'close'):
            raise InternalIsoPairingError(
                '不支持的变更类型: %s' % change_type, 'INVALID_CHANGE_TYPE')

        if change_type in ('reduce', 'cancel'):
            self._assert_pair_not_fulfilled(so.get('id'))

        if change_type == 'cancel':
            return self._update_so_status(so, 'cancelled')
        if change_type == 'close':
            return self._update_so_status(so, 'closed')
        return self._sync_line_qty(so)

    def _assert_pair_not_fulfilled(self, sales_order_id: Any) -> None:
        try:
            rows = tenant_scoped_query(
                self.ds,
                'SELECT COUNT(*) AS n FROM %s WHERE sales_order_id = ? '
                "AND status NOT IN ('draft', 'cancelled')"
                % MetadataResolver.table_name('delivery'), [sales_order_id])
            fulfilled = int(rows[0].get('n') or 0) if rows else 0
        except Exception as e:  # noqa: BLE001 - 交货表结构差异时按未履约处理
            logger.warning('[InternalIso] 履约探测失败，按未履约处理: %s', e)
            fulfilled = 0
        if fulfilled > 0:
            raise InternalIsoPairingError(
                '内部销售订单 %s 已发生履约，只能红字，不能减量或取消'
                % sales_order_id, 'PAIR_ALREADY_FULFILLED')

    def _update_so_status(
            self, so: Dict[str, Any], status: str) -> Dict[str, Any]:
        """系统侧状态传播：沿用 customer_invoice_service._write_status 的
        直接写库模式，避免触发「用户单方取消」守卫。"""
        now = datetime.utcnow().isoformat(timespec='seconds')
        with self.framework.transaction():
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET status = ?, updated_at = ? WHERE id = ?'
                % MetadataResolver.table_name(SALES_ORDER, 'sales_orders'),
                [status, now, so.get('id')])
        return {'sales_order_id': so.get('id'), 'changed': True,
                'status': status}

    def _sync_line_qty(self, so: Dict[str, Any]) -> Dict[str, Any]:
        """按 PO 行当前数量同步未履约的 SO 行数量。"""
        so_lines = tenant_scoped_query(
            self.ds,
            'SELECT id, source_purchase_order_line_id, qty FROM %s '
            'WHERE order_id = ? AND source_purchase_order_line_id IS NOT NULL'
            % MetadataResolver.table_name('sales_order_line'),
            [so.get('id')])
        po_lines = self._load_po_lines(so.get('source_purchase_order_id'))
        po_qty = {r.get('id'): r.get('qty') for r in po_lines}
        updated = []
        for line in so_lines:
            target = po_qty.get(line.get('source_purchase_order_line_id'))
            if target is None:
                continue
            if float(line.get('qty') or 0) == float(target):
                continue
            now = datetime.utcnow().isoformat(timespec='seconds')
            tenant_scoped_execute(
                self.ds,
                'UPDATE %s SET qty = ?, updated_at = ? WHERE id = ?'
                % MetadataResolver.table_name('sales_order_line'),
                [target, now, line.get('id')])
            updated.append({'sales_order_line_id': line.get('id'),
                            'qty': target})
        return {'sales_order_id': so.get('id'), 'changed': bool(updated),
                'lines': updated}

    # ------------------------------------------------------------------ 校验
    def _assert_po_status(self, po: Dict[str, Any]) -> None:
        status = str(po.get('status') or '')
        if status != REQUIRED_PO_STATUS:
            raise InternalIsoPairingError(
                '内部采购订单 %s 状态为 %s，只有 confirmed 才能派单'
                % (po.get('order_no'), status), 'PO_NOT_CONFIRMED')

    def _assert_internal_po_type(self, po: Dict[str, Any]) -> None:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT code FROM type_definitions WHERE id = ?',
            [po.get('document_type_id')])
        code = str(rows[0].get('code') or '') if rows else ''
        if code != INTERNAL_PO_TYPE_CODE:
            raise InternalIsoPairingError(
                '采购订单 %s 单据类型为 %s，不是 %s'
                % (po.get('order_no'), code, INTERNAL_PO_TYPE_CODE),
                'NOT_INTERNAL_PO')

    def _enrich_parties(self, po: Dict[str, Any]) -> Dict[str, Any]:
        po = dict(po)
        buyer = tenant_scoped_query(
            self.ds,
            "SELECT id, org_id FROM parties WHERE source = 'org' AND org_id = ?",
            [po.get('org_id')])
        if not buyer:
            raise InternalIsoPairingError(
                '采购方法人 %s 缺少内部 party 表示' % po.get('org_id'),
                'BUYER_PARTY_NOT_FOUND')
        po['buyer_party_id'] = buyer[0]['id']
        return po

    def _seller_org_id(self, supplier_party_id: Any) -> Any:
        rows = tenant_scoped_query(
            self.ds,
            "SELECT org_id FROM parties WHERE id = ? AND source = 'org'",
            [supplier_party_id])
        if not rows or rows[0].get('org_id') is None:
            raise InternalIsoPairingError(
                '供应商主体 %s 不是本系统组织，不能作为内部供应商'
                % supplier_party_id, 'SELLER_NOT_INTERNAL_ORG')
        return rows[0]['org_id']

    def _assert_distinct_legal_entities(
            self, buyer_org_id: Any, seller_org_id: Any) -> None:
        buyer_le = self._legal_entity(buyer_org_id)
        seller_le = self._legal_entity(seller_org_id)
        if buyer_le is None or seller_le is None:
            raise InternalIsoPairingError(
                '无法解析双方所属法人（买方 %s / 卖方 %s）'
                % (buyer_org_id, seller_org_id), 'LEGAL_ENTITY_NOT_FOUND')
        if int(buyer_le) == int(seller_le):
            raise InternalIsoPairingError(
                '买卖双方同属法人 %s，同法人必须走 transfer_order'
                % buyer_le, 'PAIR_SAME_LEGAL_ENTITY')

    def _legal_entity(self, org_id: Any) -> Any:
        from meta.services.purchase_order_guard_service import (
            PurchaseOrderGuardService,
        )
        return PurchaseOrderGuardService(self.ds).resolve_legal_entity(org_id)

    # ------------------------------------------------------------------ 解析
    def _resolve_type_id(self, scope_bo: str, level: str, code: str) -> Any:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT id FROM type_definitions WHERE scope_bo = ? AND level = ? '
            'AND code = ?', [scope_bo, level, code])
        if not rows:
            raise InternalIsoPairingError(
                '缺少单据类型种子 %s/%s/%s' % (scope_bo, level, code),
                'TYPE_DEFINITION_MISSING')
        return rows[0]['id']

    def _resolve_customer_account(
            self, seller_party_id: Any, buyer_party_id: Any) -> Any:
        rows = tenant_scoped_query(
            self.ds,
            'SELECT ca.id FROM customer_accounts ca '
            'JOIN party_relations pr ON pr.id = ca.relation_id '
            "WHERE pr.party1_id = ? AND pr.party2_id = ? AND pr.role = 'customer' "
            "AND pr.status = 'active' LIMIT 1",
            [seller_party_id, buyer_party_id])
        if not rows:
            raise InternalIsoPairingError(
                '内部买方 %s 在卖方 %s 下缺少启用中的客户档案（customer_account）'
                % (buyer_party_id, seller_party_id), 'CUSTOMER_ACCOUNT_NOT_FOUND')
        return rows[0]['id']

    def _resolve_line_type_ids(
            self, po_lines: List[Dict[str, Any]]) -> Dict[str, Any]:
        rows = tenant_scoped_query(
            self.ds,
            "SELECT code, id FROM type_definitions WHERE scope_bo = ? "
            "AND level = 'line' AND code IN (?, ?)",
            [SALES_ORDER, SO_GOODS_TYPE_CODE, SO_SERVICE_TYPE_CODE])
        mapping = {r['code']: r['id'] for r in rows}
        for code in (SO_GOODS_TYPE_CODE, SO_SERVICE_TYPE_CODE):
            if code not in mapping:
                raise InternalIsoPairingError(
                    '缺少销售订单行类型种子 %s' % code, 'TYPE_DEFINITION_MISSING')
        return mapping

    def _line_type_for(
            self, po_line: Dict[str, Any], mapping: Dict[str, Any]) -> Any:
        code = str(po_line.get('line_type_code') or '').upper()
        if 'SERVICE' in code:
            return mapping[SO_SERVICE_TYPE_CODE]
        return mapping[SO_GOODS_TYPE_CODE]

    @staticmethod
    def _created_id(result) -> Any:
        return created_id(result, InternalIsoPairingError, 'CREATE_RESULT_MISSING_ID')
