# -*- coding: utf-8 -*-
"""跨法人内部购销守卫 —— 发票行 pair 锚点一致性（P2-3 T-3-3）。

优先级 50（早于 VendorInvoiceGuardInterceptor 51）：
  · 只处理「携带 shipment_line_id」的发票行写入，其余对象 / 动作零开销短路；
  · 锚点解析统一委托 `InternalIsoPairingService.parse_pair`（唯一实现），
    解析失败视为跨配对 → `PAIR_ANCHOR_MISMATCH`；
  · 批次差异不阻断：发票行无批次列，量价差异由匹配服务转 match exception
    （vendor_invoice_match_service），守卫只拦「跨 pair 引用」。
"""

from typing import Any, Dict, Optional

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.base import Interceptor
from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.services.internal_iso_pairing_service import InternalIsoPairingService

RULE = 'PAIR_ANCHOR_MISMATCH'
_WRITE_ACTIONS = ('crud_create', 'crud_update')
#: 受管行对象 → (side, 侧别键)
LINE_OBJECTS = {
    'vendor_invoice_line': 'ap',
    'customer_invoice_line': 'ar',
}


class InternalIsoGuardInterceptor(Interceptor):
    """发票行直发锚点必须落在同一内部购销 pair 内。"""

    @property
    def priority(self) -> int:
        return 50

    def should_execute(self, context) -> bool:
        object_id = getattr(context.meta_object, 'id', None)
        return object_id in LINE_OBJECTS and context.action in _WRITE_ACTIONS

    def before_action(self, context) -> None:
        params = context.params if isinstance(context.params, dict) else {}
        shipment_line_id = params.get('shipment_line_id')
        if shipment_line_id in (None, ''):
            return
        object_id = getattr(context.meta_object, 'id', None)
        side = LINE_OBJECTS[object_id]
        service = InternalIsoPairingService(context.data_source)
        pair = service.parse_pair({'shipment_line_id': shipment_line_id}, side=side)
        if pair is None:
            self._reject(
                '发运行不属于任何内部购销配对（shipment_line_id=%s）' % shipment_line_id)
        expected = self._expected_pair(service, side, params)
        if expected is None:
            return
        key = 'purchase_order_id' if side == 'ap' else 'sales_order_id'
        expected_id = expected.get(key)
        if expected_id not in (None, '') and expected_id != pair.get(key):
            self._reject(
                '发票行锚点跨配对：预期 %s=%s，实际 %s=%s'
                % (key, expected_id, key, pair.get(key)))

    def after_action(self, context) -> None:
        """锚点一致性为纯前置校验，无后置逻辑。"""
        return None

    @staticmethod
    def _expected_pair(service: InternalIsoPairingService, side: str,
                       params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """从同一行的其他锚点推导预期 pair 侧（拿不到则跳过校验）。"""
        if side == 'ap':
            po_line_id = params.get('order_line_id')
            schedule_id = params.get('schedule_id')
            if schedule_id not in (None, ''):
                rows = tenant_scoped_query(
                    service.ds,
                    'SELECT line_id FROM %s WHERE id = ?'
                    % MetadataResolver.table_name(
                        'purchase_order_schedule'),
                    [schedule_id])
                po_line_id = rows[0].get('line_id') if rows else None
            if po_line_id in (None, ''):
                return None
            rows = tenant_scoped_query(
                service.ds,
                'SELECT order_id FROM %s WHERE id = ?'
                % MetadataResolver.table_name(
                    'purchase_order_line'),
                [po_line_id])
            return {'purchase_order_id': rows[0].get('order_id')} if rows else None

        so_line_id = params.get('order_line_id')
        if so_line_id in (None, ''):
            return None
        rows = tenant_scoped_query(
            service.ds,
            'SELECT order_id FROM %s WHERE id = ?'
            % MetadataResolver.table_name('sales_order_line'),
            [so_line_id])
        return {'sales_order_id': rows[0].get('order_id')} if rows else None

    @staticmethod
    def _reject(message: str) -> None:
        raise ValidationFailedError(
            message=message,
            details=[{
                'field_name': 'shipment_line_id',
                'rule': RULE,
                'message': message,
                'i18n_key': '',
                'params': {},
            }],
        )
