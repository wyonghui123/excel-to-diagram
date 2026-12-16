# -*- coding: utf-8 -*-
"""B2C P1-T4 电子面单 / 多包裹发货回传 / 轨迹与超时风险。

职责:
  - 面单取号（平台适配器 or 自营内部面单）、打印回执登记（幂等）；
  - 一单多包发货回传，幂等键 `shop_id + shipment_no`，复用 OmniOrderFlowService；
  - 按适配器 `capabilities()` 强制发货信息上传，不支持的能力降级为可见 task；
  - 发货时限预警/超时升级、轨迹拉取与退回/拒收/停滞异常、揽收超时与虚假发货
    风险、隐私号临期续期；
  - 所有失败落 `tasks` 可重试，成功回执落 `holds`（object_type 区分）。
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.services.channel_adapter_registry import (
    DEFAULT_CAPABILITIES, get_adapter,
)
from meta.services.channel_common import (
    OmniError, as_int, dumps_json, loads_json, now, rows, table_has_column,
    transaction_scope, write_audit,
)
from meta.services.omni_order_flow_service import OmniOrderFlowService

WAYBILL_OBJECT = 'waybill_receipt'
PRINT_OBJECT = 'waybill_print'
TRACKING_OBJECT = 'tracking_snapshot'
PRIVACY_OBJECT = 'privacy_number'

EXCEPTION_TRACKING_STATUSES = (
    'returned', 'returned_to_sender', 'rejected', 'refused', 'sign_rejected',
)
DELIVERED_TRACKING_STATUSES = ('delivered', 'signed', 'signed_for')


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    if '.' in text:
        text = text.split('.')[0]
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text[:len(fmt) + 4], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _fmt(dt: Optional[datetime]) -> Optional[str]:
    return dt.strftime('%Y-%m-%d %H:%M:%S') if dt else None


class ChannelWaybillService:
    def __init__(self, data_source, flow_service: Optional[OmniOrderFlowService] = None):
        self.ds = data_source
        self.flow = flow_service or OmniOrderFlowService(data_source)

    # ------------------------------------------------------------------ helpers
    def _cols(self, table: str) -> set:
        try:
            return {
                (item.get('name') if isinstance(item, dict) else item[1])
                for item in self.ds.query('PRAGMA table_info("%s")' % table)}
        except Exception:  # noqa: BLE001
            return set()

    def _order(self, sales_order_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM sales_orders WHERE id = ?',
                     [as_int(sales_order_id)])
        if not found:
            raise OmniError('SALES_ORDER_NOT_FOUND', '销售订单不存在', 404)
        return found[0]

    def _ext(self, sales_order_id: Any) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'channel_order_exts', 'sales_order_id'):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM channel_order_exts WHERE sales_order_id = ? LIMIT 1',
            [as_int(sales_order_id)])
        return found[0] if found else None

    def _shop(self, shop_id: Any) -> Optional[Dict[str, Any]]:
        shop_id = as_int(shop_id)
        if not shop_id or not table_has_column(self.ds, 'channel_shops', 'id'):
            return None
        found = rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                     [shop_id])
        return found[0] if found else None

    def _adapter(self, shop: Optional[Dict[str, Any]]):
        if not shop:
            return None
        try:
            return get_adapter(shop.get('channel_code'))
        except Exception:  # noqa: BLE001
            return None

    def _caps(self, adapter) -> Dict[str, Any]:
        caps = dict(DEFAULT_CAPABILITIES)
        if adapter is not None:
            try:
                caps.update(adapter.capabilities() or {})
            except Exception:  # noqa: BLE001
                pass
        return caps

    def _hold(self, object_type: str, record_id: int,
              key: str) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'holds', 'rule_key'):
            return None
        sql = ('SELECT * FROM holds WHERE object_type = ? AND record_id = ? '
               'AND rule_key = ?')
        if table_has_column(self.ds, 'holds', 'status'):
            sql += " AND status = 'active'"
        if table_has_column(self.ds, 'holds', 'released_at'):
            sql += ' AND released_at IS NULL'
        found = rows(self.ds, sql + ' ORDER BY id DESC LIMIT 1',
                     [object_type, as_int(record_id), str(key)])
        return found[0] if found else None

    def _create_hold(self, object_type: str, record_id: int, key: str,
                     payload: Dict[str, Any], actor: str, moment: str) -> None:
        if not table_has_column(self.ds, 'holds', 'rule_key'):
            return
        cols = self._cols('holds')
        row = {
            'object_type': object_type,
            'record_id': as_int(record_id),
            'rule_key': str(key),
            'qty': 1,
            'reason': dumps_json(payload or {}),
            'status': 'active',
            'applied_at': moment,
            'applied_by': actor or 'system:omni',
            'created_at': moment,
            'created_by': actor or 'system:omni',
            'tenant_id': 1,
        }
        insert_cols = [name for name in row if name in cols]
        if not insert_cols:
            return
        self.ds.execute(
            'INSERT INTO holds (%s) VALUES (%s)'
            % (', '.join(insert_cols),
               ', '.join('?' for _ in insert_cols)),
            [row[name] for name in insert_cols])

    def _task(self, code: str, title: str, kind: str,
              inputs: Dict[str, Any], moment: str,
              priority: str = 'P1') -> str:
        if not table_has_column(self.ds, 'tasks', 'id'):
            return ''
        if table_has_column(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT id FROM tasks WHERE code = ?',
                            [code])
            if existing:
                return str(existing[0].get('id'))
        row = {
            'id': code, 'code': code, 'title': title,
            'description': title, 'type': 'task', 'status': 'pending',
            'priority': priority, 'executor_type': 'human',
            'task_kind': kind, 'inputs': dumps_json(inputs or {}),
            'created_at': moment, 'created_by': 'system:omni',
        }
        cols = [key for key in row if table_has_column(self.ds, 'tasks', key)]
        if not cols:
            return ''
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(cols), ', '.join('?' for _ in cols)),
            [row[key] for key in cols])
        return code

    def _close_task(self, code: str, moment: str) -> None:
        if not table_has_column(self.ds, 'tasks', 'code') or not code:
            return
        found = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?', [code])
        if not found:
            return
        cols = self._cols('tasks')
        updates: Dict[str, Any] = {}
        if 'status' in cols:
            updates['status'] = 'done'
        if 'updated_at' in cols:
            updates['updated_at'] = moment
        if not updates:
            return
        self.ds.execute(
            'UPDATE tasks SET %s WHERE code = ?'
            % ', '.join('%s = ?' % key for key in updates),
            list(updates.values()) + [code])

    def _find_delivery(self, sales_order_id: int,
                       shipment_no: str) -> Optional[Dict[str, Any]]:
        if not table_has_column(self.ds, 'deliveries', 'delivery_no'):
            return None
        found = rows(
            self.ds,
            'SELECT * FROM deliveries WHERE order_id = ? AND delivery_no = ? '
            'ORDER BY id LIMIT 1',
            [as_int(sales_order_id), str(shipment_no)])
        return found[0] if found else None

    def _upsert_delivery(self, sales_order_id: int, shipment_no: str,
                         waybill_no: Optional[str] = None,
                         carrier_id: Any = None,
                         carrier_name: Optional[str] = None,
                         external_ref: Optional[str] = None,
                         tracking_no: Optional[str] = None,
                         status: Optional[str] = None,
                         moment: str = '', actor: str = 'system:omni',
                         shipped_at: Optional[str] = None) -> int:
        if not table_has_column(self.ds, 'deliveries', 'id'):
            return 0
        cols = self._cols('deliveries')
        existing = self._find_delivery(sales_order_id, shipment_no)
        if existing:
            updates: Dict[str, Any] = {}
            if waybill_no and 'waybill_no' in cols:
                updates['waybill_no'] = waybill_no
            if tracking_no and 'tracking_no' in cols:
                updates['tracking_no'] = tracking_no
            if carrier_id and 'carrier_id' in cols:
                updates['carrier_id'] = as_int(carrier_id)
            if carrier_name and 'carrier_name' in cols:
                updates['carrier_name'] = carrier_name
            if external_ref and 'external_ref' in cols:
                updates['external_ref'] = external_ref
            if status and 'status' in cols:
                updates['status'] = status
            if shipped_at and 'shipped_at' in cols:
                updates['shipped_at'] = shipped_at
            if 'updated_at' in cols:
                updates['updated_at'] = moment
            if updates:
                self.ds.execute(
                    'UPDATE deliveries SET %s WHERE id = ?'
                    % ', '.join('%s = ?' % key for key in updates),
                    list(updates.values()) + [as_int(existing.get('id'))])
            return as_int(existing.get('id'))
        row = {
            'delivery_no': str(shipment_no),
            'doc_type': 'shipment',
            'direction': 'outbound',
            'order_id': as_int(sales_order_id),
            'waybill_no': waybill_no,
            'tracking_no': tracking_no or waybill_no,
            'carrier_id': as_int(carrier_id) or None,
            'carrier_name': carrier_name,
            'external_ref': external_ref,
            'status': status or 'draft',
            'created_by': actor,
            'created_at': moment,
            'updated_at': moment,
            'tenant_id': 1,
        }
        if shipped_at:
            row['shipped_at'] = shipped_at
        insert_cols = [key for key in row if key in cols]
        if not insert_cols:
            return 0
        self.ds.execute(
            'INSERT INTO deliveries (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [row[key] for key in insert_cols])
        saved = self._find_delivery(sales_order_id, shipment_no)
        return as_int((saved or {}).get('id'))

    # ---------------------------------------------------------------- capability
    def capabilities(self, shop_id: Any) -> Dict[str, Any]:
        shop = self._shop(shop_id)
        if not shop:
            raise OmniError('CHANNEL_SHOP_NOT_FOUND', '渠道店铺不存在', 404)
        adapter = self._adapter(shop)
        caps = self._caps(adapter)
        caps.update({
            'shop_id': as_int(shop.get('id')),
            'channel_code': shop.get('channel_code'),
            'adapter_registered': adapter is not None,
        })
        return caps

    # ------------------------------------------------------------------ waybill
    def request_waybill(self, sales_order_id: Any,
                        payload: Optional[Dict[str, Any]] = None,
                        actor: Optional[str] = None,
                        moment: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        moment = str(moment or now())
        actor = actor or 'system:omni'
        order = self._order(sales_order_id)
        sid = as_int(order.get('id'))
        shipment_no = str(
            data.get('shipment_no') or data.get('delivery_no') or '').strip()
        if not shipment_no:
            raise OmniError('SHIPMENT_NO_REQUIRED', '缺少 shipment_no', 400)
        key = 'waybill:%s:%s' % (sid, shipment_no)
        hold = self._hold(WAYBILL_OBJECT, sid, key)
        if hold:
            cached = loads_json(hold.get('reason'), {}) or {}
            return {'success': True, 'idempotent': True, 'sales_order_id': sid,
                    'shipment_no': shipment_no, **cached}

        ext = self._ext(sid)
        shop = self._shop(ext.get('shop_id')) if ext else None
        shipping = self.flow.shipping_context(sid)
        carrier_id = data.get('carrier_id')
        carrier_name = data.get('carrier_name')

        if not ext or not shop:
            seed = '%s|%s|%s' % (sid, shipment_no, data.get('carrier_id') or '')
            code = hashlib.sha1(seed.encode('utf-8')).hexdigest()[:10].upper()
            waybill_no = 'SELF%s' % code
            result = {
                'waybill_no': waybill_no,
                'external_ref': 'SELF-WB:%s' % waybill_no,
                'print_data': {'template': 'self_standard',
                               'shipment_no': shipment_no},
            }
            with transaction_scope(self.ds):
                self._create_hold(
                    WAYBILL_OBJECT, sid, key,
                    {'waybill_no': waybill_no,
                     'external_ref': result['external_ref'],
                     'carrier_id': carrier_id,
                     'carrier_name': carrier_name,
                     'shipment_no': shipment_no,
                     'source': 'self'}, actor, moment)
                self._upsert_delivery(
                    sid, shipment_no, waybill_no=waybill_no,
                    carrier_id=carrier_id, carrier_name=carrier_name,
                    external_ref=result['external_ref'], moment=moment,
                    actor=actor)
                write_audit(self.ds, 'sales_order', sid,
                            'channel_waybill_request', actor=actor,
                            new={'shipment_no': shipment_no,
                                 'waybill_no': waybill_no, 'channel': 'self'},
                            extra={'reason': '自营内部面单取号'})
            return {'success': True, 'idempotent': False, 'sales_order_id': sid,
                    'shipment_no': shipment_no, 'channel': 'self', **result}

        adapter = self._adapter(shop)
        channel_code = str(shop.get('channel_code') or '')
        if adapter is None:
            return self._waybill_failed(
                sid, shipment_no, moment, {'error_code': 'CHANNEL_ADAPTER_NOT_FOUND',
                                           'error_message': '平台适配器未注册',
                                           'channel_code': channel_code})
        caps = self._caps(adapter)
        if not caps.get('waybill'):
            return self._waybill_failed(
                sid, shipment_no, moment,
                {'error_code': 'WAYBILL_NOT_SUPPORTED',
                 'error_message': '平台未声明面单取号能力',
                 'channel_code': channel_code}, kind='channel_waybill_manual')
        request = dict(data)
        request.update({
            'sales_order_id': sid,
            'order_no': order.get('order_no'),
            'shipment_no': shipment_no,
            'external_order_no': ext.get('external_order_no')
            or order.get('order_no'),
            'shop_id': as_int(shop.get('id')),
            'waybill_account_ref': shipping.get('waybill_account_ref'),
            'return_to_location_id': shipping.get('return_to_location_id'),
            'return_address_id': shipping.get('return_address_id'),
        })
        try:
            result = adapter.get_waybill(dict(shop), request)
        except Exception as exc:  # noqa: BLE001
            return self._waybill_failed(
                sid, shipment_no, moment,
                {'error_code': 'CHANNEL_WAYBILL_ERROR',
                 'error_message': str(exc), 'channel_code': channel_code,
                 'carrier_id': carrier_id,
                 'carrier_name': carrier_name})
        if not isinstance(result, dict) or not result.get('accepted'):
            return self._waybill_failed(
                sid, shipment_no, moment,
                {'error_code': str((result or {}).get('error_code')
                                   or 'WAYBILL_REJECTED'),
                 'error_message': str((result or {}).get('error_message')
                                      or '平台取号失败'),
                 'channel_code': channel_code,
                 'carrier_id': carrier_id,
                 'carrier_name': carrier_name,
                 'raw': result if isinstance(result, dict) else None})
        waybill_no = str(result.get('waybill_no') or '')
        if not waybill_no:
            return self._waybill_failed(
                sid, shipment_no, moment,
                {'error_code': 'WAYBILL_NO_MISSING',
                 'error_message': '适配器未返回 waybill_no',
                 'channel_code': channel_code})
        external_ref = result.get('external_ref') or (
            'WB:%s' % waybill_no)
        with transaction_scope(self.ds):
            self._create_hold(
                WAYBILL_OBJECT, sid, key,
                {'waybill_no': waybill_no,
                 'external_ref': external_ref,
                 'carrier_id': carrier_id,
                 'carrier_name': carrier_name,
                 'shipment_no': shipment_no,
                 'print_data': result.get('print_data'),
                 'waybills': result.get('waybills'),
                 'source': 'platform'}, actor, moment)
            self._upsert_delivery(
                sid, shipment_no, waybill_no=waybill_no,
                carrier_id=carrier_id, carrier_name=carrier_name,
                external_ref=external_ref, moment=moment, actor=actor)
            self._close_task(
                'channel_waybill_failed:%s:%s' % (sid, shipment_no), moment)
            write_audit(self.ds, 'sales_order', sid,
                        'channel_waybill_request', actor=actor,
                        new={'shipment_no': shipment_no,
                             'waybill_no': waybill_no,
                             'channel': channel_code},
                        extra={'reason': '平台面单取号成功'})
        return {'success': True, 'idempotent': False, 'sales_order_id': sid,
                'shipment_no': shipment_no, 'channel': channel_code,
                'waybill_no': waybill_no, 'external_ref': external_ref,
                'print_data': result.get('print_data'),
                'waybills': result.get('waybills') or []}

    def _waybill_failed(self, sales_order_id: int, shipment_no: str,
                        moment: str, error: Dict[str, Any],
                        kind: str = 'channel_waybill_failed') -> Dict[str, Any]:
        code = 'channel_waybill_failed:%s:%s' % (sales_order_id, shipment_no)
        with transaction_scope(self.ds):
            task_id = self._task(
                code, '面单取号失败 %s' % shipment_no, kind,
                {'sales_order_id': sales_order_id,
                 'shipment_no': shipment_no, **error}, moment)
            write_audit(self.ds, 'sales_order', sales_order_id,
                        'channel_waybill_failed',
                        new={'shipment_no': shipment_no, **error},
                        extra={'reason': '取号失败可重试/换承运商'})
        return {'success': False, 'status': 'failed', 'idempotent': False,
                'sales_order_id': sales_order_id, 'shipment_no': shipment_no,
                'task_id': task_id, 'error': error, 'retryable': True}

    def mark_printed(self, sales_order_id: Any, shipment_no: str,
                     printer: Optional[str] = None, copies: Any = 1,
                     actor: Optional[str] = None,
                     moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        actor = actor or 'system:omni'
        order = self._order(sales_order_id)
        sid = as_int(order.get('id'))
        shipment_no = str(shipment_no or '').strip()
        if not shipment_no:
            raise OmniError('SHIPMENT_NO_REQUIRED', '缺少 shipment_no', 400)
        waybill_hold = self._hold(
            WAYBILL_OBJECT, sid, 'waybill:%s:%s' % (sid, shipment_no))
        if not waybill_hold:
            raise OmniError('WAYBILL_NOT_FOUND', '面单未取号, 不能登记打印', 404)
        waybill = loads_json(waybill_hold.get('reason'), {}) or {}
        key = 'print:%s:%s' % (sid, shipment_no)
        hold = self._hold(PRINT_OBJECT, sid, key)
        if hold:
            cached = loads_json(hold.get('reason'), {}) or {}
            return {'printed': True, 'idempotent': True,
                    'sales_order_id': sid, 'shipment_no': shipment_no,
                    **cached}
        payload = {'shipment_no': shipment_no,
                   'waybill_no': waybill.get('waybill_no'),
                   'printer': printer,
                   'copies': max(1, as_int(copies) or 1),
                   'printed_at': moment}
        with transaction_scope(self.ds):
            self._create_hold(PRINT_OBJECT, sid, key, payload, actor, moment)
            write_audit(self.ds, 'sales_order', sid,
                        'channel_waybill_printed', actor=actor,
                        new={'shipment_no': shipment_no,
                             'printer': printer,
                             'copies': payload['copies']},
                        extra={'reason': '面单打印回执登记'})
        return {'printed': True, 'idempotent': False,
                'sales_order_id': sid, **payload}

    # ----------------------------------------------------------------- shipping
    def ship_shipments(self, sales_order_id: Any,
                       shipments: Any = None,
                       actor: Optional[str] = None,
                       moment: Optional[str] = None) -> Dict[str, Any]:
        moment = str(moment or now())
        actor = actor or 'system:omni'
        order = self._order(sales_order_id)
        sid = as_int(order.get('id'))
        if isinstance(shipments, dict):
            shipments = [shipments]
        items = [dict(item) for item in (shipments or []) if isinstance(item, dict)]
        if not items:
            raise OmniError('SHIPMENTS_REQUIRED', '缺少发货包裹明细', 400)
        ext = self._ext(sid)
        shop = self._shop(ext.get('shop_id')) if ext else None
        adapter = self._adapter(shop) if shop else None
        caps = self._caps(adapter) if shop else {}
        shop_id = as_int((shop or {}).get('id'))
        results: List[Dict[str, Any]] = []

        for raw in items:
            item = dict(raw)
            shipment_no = str(
                item.get('shipment_no') or item.get('delivery_no') or '').strip()
            if not shipment_no:
                results.append({'shipment_no': '', 'synced': False,
                                'idempotent': False, 'status': 'failed',
                                'error': {'error_code': 'SHIPMENT_NO_REQUIRED',
                                          'error_message': '缺少 shipment_no'}})
                continue
            waybill = {}
            hold = self._hold(WAYBILL_OBJECT, sid,
                              'waybill:%s:%s' % (sid, shipment_no))
            if hold:
                waybill = loads_json(hold.get('reason'), {}) or {}
            waybill_no = str(item.get('waybill_no') or waybill.get('waybill_no')
                             or '').strip()
            carrier_id = item.get('carrier_id') or waybill.get('carrier_id')
            carrier_name = (item.get('carrier_name')
                            or waybill.get('carrier_name'))
            item['shipment_no'] = shipment_no
            item['waybill_no'] = waybill_no or None
            if carrier_id:
                item['carrier_id'] = carrier_id
            if carrier_name:
                item['carrier_name'] = carrier_name

            if shop:
                if not caps.get('shipment_feedback'):
                    task_id = self._task(
                        'shipment_feedback_unsupported:%s:%s' % (sid, shipment_no),
                        '平台不支持发货回传 %s' % shipment_no,
                        'channel_order_exception',
                        {'sales_order_id': sid, 'shipment_no': shipment_no,
                         'error_code': 'SHIPMENT_FEEDBACK_UNSUPPORTED',
                         'channel_code': shop.get('channel_code')}, moment)
                    results.append({
                        'shipment_no': shipment_no, 'synced': False,
                        'idempotent': False, 'status': 'unsupported',
                        'task_id': task_id,
                        'error': {'error_code': 'SHIPMENT_FEEDBACK_UNSUPPORTED',
                                  'error_message': '平台未声明发货回传能力'}})
                    continue
                requires_info = bool(caps.get('shipment_info_upload_required'))
                if requires_info:
                    missing = []
                    if not waybill_no:
                        missing.append('waybill_no')
                    if not item.get('carrier_name') and not item.get('carrier_id'):
                        missing.append('carrier')
                    if missing:
                        task_id = self._task(
                            'shipment_info_required:%s:%s' % (sid, shipment_no),
                            '发货信息补全 %s' % shipment_no,
                            'channel_waybill_manual',
                            {'sales_order_id': sid,
                             'shipment_no': shipment_no,
                             'missing': missing,
                             'error_code': 'SHIPMENT_INFO_REQUIRED'}, moment)
                        results.append({
                            'shipment_no': shipment_no, 'synced': False,
                            'idempotent': False, 'status': 'failed',
                            'task_id': task_id,
                            'error': {'error_code': 'SHIPMENT_INFO_REQUIRED',
                                      'error_message': '平台要求完整发货信息: %s'
                                      % ','.join(missing)}})
                        continue
                    try:
                        uploaded = adapter.upload_shipment_info(dict(shop), {
                            'external_order_no': (ext or {}).get(
                                'external_order_no') or order.get('order_no'),
                            'shop_id': shop_id,
                            'sales_order_id': sid,
                            'shipment_no': shipment_no,
                            'waybill_no': waybill_no,
                            'carrier_id': carrier_id,
                            'carrier_name': carrier_name,
                        })
                    except Exception as exc:  # noqa: BLE001
                        uploaded = {'accepted': False,
                                    'error_code': 'SHIPMENT_INFO_UPLOAD_ERROR',
                                    'error_message': str(exc)}
                    if not isinstance(uploaded, dict) or not uploaded.get('accepted'):
                        task_id = self._task(
                            'shipment_info_upload_failed:%s:%s' % (sid, shipment_no),
                            '发货信息上传失败 %s' % shipment_no,
                            'channel_order_exception',
                            {'sales_order_id': sid,
                             'shipment_no': shipment_no,
                             'error_code': (uploaded or {}).get(
                                 'error_code') or 'SHIPMENT_INFO_UPLOAD_FAILED',
                             'error_message': (uploaded or {}).get(
                                 'error_message')}, moment)
                        results.append({
                            'shipment_no': shipment_no, 'synced': False,
                            'idempotent': False, 'status': 'failed',
                            'task_id': task_id,
                            'error': uploaded if isinstance(uploaded, dict)
                            else {'error_code': 'SHIPMENT_INFO_UPLOAD_FAILED'}})
                        continue
                    item['shipment_info_ref'] = uploaded.get('external_ref')

            idem_key = ('ship:%s:%s' % (shop_id, shipment_no)) if shop \
                else ('ship:self:%s' % shipment_no)
            item.setdefault('location_id', self.flow.shipping_context(
                sid).get('location_id'))
            item.setdefault('external_ref', waybill.get('external_ref'))
            feedback = self.flow.report_shipment(
                sid, item, idempotency_key=idem_key, actor=actor,
                moment=moment)
            synced = bool(feedback.get('synced'))
            entry = {
                'shipment_no': shipment_no,
                'key': idem_key,
                'synced': synced,
                'idempotent': bool(feedback.get('idempotent')),
                'status': 'synced' if synced else 'failed',
                'external_ref': feedback.get('external_ref'),
            }
            if not synced:
                entry['task_id'] = feedback.get('task_id')
                entry['error'] = feedback.get('error')
            else:
                with transaction_scope(self.ds):
                    self._upsert_delivery(
                        sid, shipment_no, waybill_no=waybill_no or None,
                        carrier_id=carrier_id, carrier_name=carrier_name,
                        external_ref=feedback.get('external_ref'),
                        tracking_no=item.get('tracking_no'),
                        status='shipped', moment=moment, actor=actor,
                        shipped_at=moment)
                    self._close_task(
                        'shipment_info_required:%s:%s' % (sid, shipment_no),
                        moment)
                    self._close_task(
                        'ship_deadline_warning:%s' % sid, moment)
                    self._close_task(
                        'ship_deadline_overdue:%s' % sid, moment)
            results.append(entry)

        synced_count = sum(1 for r in results if r.get('synced'))
        idempotent_count = sum(
            1 for r in results if r.get('synced') and r.get('idempotent'))
        failed_count = len(results) - synced_count
        with transaction_scope(self.ds):
            write_audit(self.ds, 'sales_order', sid, 'channel_ship_feedback',
                        actor=actor,
                        new={'shipments': [r.get('shipment_no') for r in results],
                             'synced': synced_count,
                             'failed': failed_count},
                        extra={'reason': '一单多包发货回传'})
        return {'sales_order_id': sid,
                'shop_id': shop_id or None,
                'results': results,
                'total': len(results),
                'synced_count': synced_count,
                'idempotent_count': idempotent_count,
                'failed_count': failed_count,
                'all_synced': failed_count == 0}

    # ---------------------------------------------------------------- deadlines
    def _has_shipped(self, sales_order_id: int) -> bool:
        if table_has_column(self.ds, 'holds', 'rule_key'):
            found = rows(
                self.ds,
                "SELECT id FROM holds WHERE object_type = 'order_feedback' "
                "AND record_id = ? AND rule_key LIKE 'ship:%' LIMIT 1",
                [as_int(sales_order_id)])
            if found:
                return True
        if table_has_column(self.ds, 'deliveries', 'order_id'):
            found = rows(
                self.ds,
                "SELECT id FROM deliveries WHERE order_id = ? AND status = 'shipped' "
                "LIMIT 1", [as_int(sales_order_id)])
            if found:
                return True
        return False

    def check_shipment_deadlines(self, moment: Optional[str] = None,
                                 warning_hours: float = 2) -> Dict[str, Any]:
        moment = str(moment or now())
        now_dt = _parse_dt(moment) or datetime.now()
        warnings: List[Dict[str, Any]] = []
        overdues: List[Dict[str, Any]] = []
        if not table_has_column(self.ds, 'channel_order_exts', 'sales_order_id'):
            return {'moment': moment, 'checked': 0, 'warnings': [],
                    'overdues': []}
        exts = rows(
            self.ds,
            'SELECT e.* FROM channel_order_exts e JOIN sales_orders o '
            'ON o.id = e.sales_order_id '
            "WHERE COALESCE(o.status, '') NOT IN ('cancelled', 'closed')",
            [])
        checked = 0
        for ext in exts:
            sid = as_int(ext.get('sales_order_id'))
            if not sid or self._has_shipped(sid):
                continue
            checked += 1
            order_rows = rows(
                self.ds, 'SELECT * FROM sales_orders WHERE id = ?', [sid])
            order = order_rows[0] if order_rows else {}
            deadline_raw = ext.get('ship_deadline_at') or ext.get(
                'promised_ship_at')
            deadline = _parse_dt(deadline_raw)
            if deadline is None:
                base = _parse_dt(order.get('created_at')) or now_dt
                deadline = base + timedelta(hours=48)
            hours_left = (deadline - now_dt).total_seconds() / 3600.0
            base_input = {
                'sales_order_id': sid,
                'order_no': order.get('order_no'),
                'external_order_no': ext.get('external_order_no'),
                'shop_id': as_int(ext.get('shop_id')) or None,
                'deadline_at': _fmt(deadline),
                'hours_left': round(hours_left, 2),
            }
            if hours_left <= 0:
                code = 'ship_deadline_overdue:%s' % sid
                task_id = self._task(
                    code, '发货超时 %s' % (order.get('order_no') or sid),
                    'ship_deadline_overdue', base_input, moment, priority='P0')
                overdues.append({**base_input, 'task_id': task_id})
            elif hours_left <= float(warning_hours):
                code = 'ship_deadline_warning:%s' % sid
                task_id = self._task(
                    code, '发货时限预警 %s' % (order.get('order_no') or sid),
                    'ship_deadline_warning', base_input, moment, priority='P1')
                warnings.append({**base_input, 'task_id': task_id})
        return {'moment': moment, 'checked': checked,
                'warnings': warnings, 'overdues': overdues}

    # ----------------------------------------------------------------- tracking
    def pull_tracking(self, sales_order_id: Any, shipment_no: Optional[str] = None,
                      tracking_events: Optional[List[Dict[str, Any]]] = None,
                      actor: Optional[str] = None,
                      moment: Optional[str] = None,
                      stalled_hours: float = 72) -> Dict[str, Any]:
        moment = str(moment or now())
        actor = actor or 'system:omni'
        now_dt = _parse_dt(moment) or datetime.now()
        order = self._order(sales_order_id)
        sid = as_int(order.get('id'))
        ext = self._ext(sid)
        shop = self._shop(ext.get('shop_id')) if ext else None
        if not ext or not shop:
            return {'sales_order_id': sid, 'supported': False,
                    'reason': 'SELF_ORDER', 'items': [], 'exceptions': []}
        adapter = self._adapter(shop)
        caps = self._caps(adapter) if adapter is not None else dict(
            DEFAULT_CAPABILITIES)
        shop_id = as_int(shop.get('id'))
        if adapter is None or not caps.get('tracking'):
            task_id = self._task(
                'tracking_unsupported:%s' % sid, '平台不支持轨迹查询',
                'channel_order_exception',
                {'sales_order_id': sid, 'shop_id': shop_id,
                 'error_code': 'TRACKING_UNSUPPORTED'}, moment)
            return {'sales_order_id': sid, 'supported': False,
                    'reason': 'TRACKING_UNSUPPORTED', 'task_id': task_id,
                    'items': [], 'exceptions': []}
        if not table_has_column(self.ds, 'deliveries', 'order_id'):
            return {'sales_order_id': sid, 'supported': True,
                    'items': [], 'exceptions': []}
        sql = 'SELECT * FROM deliveries WHERE order_id = ?'
        params: List[Any] = [sid]
        if shipment_no:
            sql += ' AND delivery_no = ?'
            params.append(str(shipment_no))
        deliveries = rows(self.ds, sql + ' ORDER BY id', params)
        items: List[Dict[str, Any]] = []
        exceptions: List[Dict[str, Any]] = []
        for delivery in deliveries:
            delivery_no = str(delivery.get('delivery_no') or '')
            waybill_no = str(delivery.get('waybill_no')
                             or delivery.get('tracking_no') or '')
            if not waybill_no:
                task_id = self._task(
                    'tracking_failed:%s:%s' % (sid, delivery_no),
                    '轨迹拉取缺面单号 %s' % delivery_no,
                    'tracking_exception',
                    {'sales_order_id': sid, 'delivery_no': delivery_no,
                     'error_code': 'WAYBILL_REQUIRED'}, moment)
                items.append({'delivery_no': delivery_no, 'status': 'failed',
                              'task_id': task_id,
                              'error_code': 'WAYBILL_REQUIRED'})
                continue
            payload = {
                'sales_order_id': sid,
                'shop_id': shop_id,
                'delivery_no': delivery_no,
                'shipment_no': delivery_no,
                'external_order_no': ext.get('external_order_no')
                or order.get('order_no'),
                'waybill_no': waybill_no,
                'tracking_no': delivery.get('tracking_no') or waybill_no,
                'tracking_events': tracking_events or [],
            }
            try:
                result = adapter.query_tracking(dict(shop), payload)
            except Exception as exc:  # noqa: BLE001
                result = {'accepted': False, 'error_code': 'CHANNEL_TRACKING_ERROR',
                          'error_message': str(exc)}
            if not isinstance(result, dict) or not result.get('accepted'):
                task_id = self._task(
                    'tracking_failed:%s:%s' % (sid, delivery_no),
                    '轨迹拉取失败 %s' % delivery_no, 'tracking_exception',
                    {'sales_order_id': sid, 'delivery_no': delivery_no,
                     'error_code': (result or {}).get('error_code')
                     or 'TRACKING_FAILED',
                     'error_message': (result or {}).get('error_message')},
                    moment)
                items.append({'delivery_no': delivery_no, 'status': 'failed',
                              'task_id': task_id,
                              'error_code': (result or {}).get('error_code')
                              or 'TRACKING_FAILED'})
                continue
            t_status = str(result.get('status') or 'unknown')
            events = result.get('events') or []
            last_event_at = result.get('last_event_at')
            key = 'tracking:%s:%s' % (shop_id, delivery_no)
            with transaction_scope(self.ds):
                self._create_hold(TRACKING_OBJECT, sid, key, {
                    'delivery_no': delivery_no,
                    'waybill_no': waybill_no,
                    'status': t_status,
                    'events': events,
                    'last_event_at': last_event_at,
                    'external_ref': result.get('external_ref'),
                }, actor, moment)
            entry: Dict[str, Any] = {
                'delivery_no': delivery_no,
                'waybill_no': waybill_no,
                'status': t_status,
                'event_count': len(events),
                'last_event_at': last_event_at,
                'external_ref': result.get('external_ref'),
                'exception_tasks': [],
            }
            exception_statuses = [t_status] + [
                str(ev.get('status') or '') for ev in events
                if isinstance(ev, dict)]
            bad = next((s for s in exception_statuses
                        if s in EXCEPTION_TRACKING_STATUSES), None)
            if bad:
                task_id = self._task(
                    'tracking_exception:%s:%s:%s' % (sid, delivery_no, bad),
                    '轨迹异常(%s) %s' % (bad, delivery_no),
                    'tracking_exception',
                    {'sales_order_id': sid, 'delivery_no': delivery_no,
                     'waybill_no': waybill_no, 'status': bad,
                     'events': events}, moment)
                entry['exception_tasks'].append(task_id)
                exceptions.append({'delivery_no': delivery_no, 'kind': bad,
                                   'task_id': task_id})
            if t_status not in DELIVERED_TRACKING_STATUSES:
                last_dt = _parse_dt(last_event_at)
                if last_dt is None and not events:
                    last_dt = _parse_dt(delivery.get('shipped_at')
                                        or delivery.get('created_at'))
                if last_dt is not None:
                    idle_hours = (now_dt - last_dt).total_seconds() / 3600.0
                    if idle_hours >= float(stalled_hours):
                        task_id = self._task(
                            'tracking_stalled:%s:%s' % (sid, delivery_no),
                            '轨迹停滞 %.1fh %s' % (idle_hours, delivery_no),
                            'tracking_exception',
                            {'sales_order_id': sid, 'delivery_no': delivery_no,
                             'waybill_no': waybill_no,
                             'idle_hours': round(idle_hours, 2),
                             'status': t_status}, moment)
                        entry['exception_tasks'].append(task_id)
                        exceptions.append({'delivery_no': delivery_no,
                                           'kind': 'stalled',
                                           'task_id': task_id})
            items.append(entry)
        return {'sales_order_id': sid, 'supported': True,
                'items': items, 'exceptions': exceptions}

    # ------------------------------------------------------------------ privacy
    def refresh_privacy_number(self, sales_order_id: Any, shipment_no: str,
                               privacy_number_ref: Optional[str] = None,
                               expires_at: Optional[str] = None,
                               force: bool = False,
                               actor: Optional[str] = None,
                               moment: Optional[str] = None,
                               within_hours: float = 24,
                               new_expires_at: Optional[str] = None
                               ) -> Dict[str, Any]:
        moment = str(moment or now())
        actor = actor or 'system:omni'
        order = self._order(sales_order_id)
        sid = as_int(order.get('id'))
        shipment_no = str(shipment_no or '').strip()
        if not shipment_no:
            raise OmniError('SHIPMENT_NO_REQUIRED', '缺少 shipment_no', 400)
        ext = self._ext(sid)
        shop = self._shop(ext.get('shop_id')) if ext else None
        if not ext or not shop:
            return {'refreshed': False, 'supported': False,
                    'reason': 'SELF_ORDER', 'sales_order_id': sid,
                    'shipment_no': shipment_no}
        adapter = self._adapter(shop)
        caps = self._caps(adapter) if adapter is not None else dict(
            DEFAULT_CAPABILITIES)
        if adapter is None or not caps.get('privacy_number_refresh'):
            return {'refreshed': False, 'supported': False,
                    'reason': 'PRIVACY_REFRESH_UNSUPPORTED',
                    'sales_order_id': sid, 'shipment_no': shipment_no}
        if not privacy_number_ref:
            raise OmniError('PRIVACY_REF_REQUIRED', '缺少 privacy_number_ref', 400)
        now_dt = _parse_dt(moment) or datetime.now()
        expiry = _parse_dt(expires_at)
        hours_left = None
        if expiry is not None:
            hours_left = (expiry - now_dt).total_seconds() / 3600.0
            if not force and hours_left > float(within_hours):
                return {'refreshed': False, 'supported': True,
                        'reason': 'NOT_NEAR_EXPIRY',
                        'sales_order_id': sid, 'shipment_no': shipment_no,
                        'privacy_number_ref': privacy_number_ref,
                        'expires_at': _fmt(expiry),
                        'hours_left': round(hours_left, 2)}
        key = 'privacy:%s:%s:%s' % (sid, shipment_no, privacy_number_ref)
        hold = self._hold(PRIVACY_OBJECT, sid, key)
        if hold:
            cached = loads_json(hold.get('reason'), {}) or {}
            return {'refreshed': True, 'idempotent': True, 'supported': True,
                    'sales_order_id': sid, 'shipment_no': shipment_no,
                    **cached}
        payload = {
            'sales_order_id': sid,
            'shop_id': as_int(shop.get('id')),
            'shipment_no': shipment_no,
            'external_order_no': ext.get('external_order_no')
            or order.get('order_no'),
            'privacy_number_ref': privacy_number_ref,
            'requested_at': moment,
            'new_expires_at': new_expires_at,
            'expires_at': expires_at,
        }
        try:
            result = adapter.refresh_privacy_number(dict(shop), payload)
        except Exception as exc:  # noqa: BLE001
            result = {'accepted': False, 'error_code': 'PRIVACY_REFRESH_ERROR',
                      'error_message': str(exc)}
        if not isinstance(result, dict) or not result.get('accepted'):
            task_id = self._task(
                'privacy_refresh_failed:%s:%s' % (sid, shipment_no),
                '隐私号续期失败 %s' % shipment_no, 'privacy_number_exception',
                {'sales_order_id': sid, 'shipment_no': shipment_no,
                 'privacy_number_ref': privacy_number_ref,
                 'error_code': (result or {}).get('error_code')
                 or 'PRIVACY_REFRESH_FAILED',
                 'error_message': (result or {}).get('error_message')},
                moment)
            return {'refreshed': False, 'supported': True,
                    'status': 'failed', 'sales_order_id': sid,
                    'shipment_no': shipment_no, 'task_id': task_id,
                    'error': result if isinstance(result, dict)
                    else {'error_code': 'PRIVACY_REFRESH_FAILED'}}
        new_ref = result.get('privacy_number_ref')
        result_expires = result.get('expires_at') or (
            _fmt(now_dt + timedelta(hours=24)) if not expiry else None)
        stored = {
            'privacy_number_ref': new_ref,
            'previous_ref': privacy_number_ref,
            'external_ref': result.get('external_ref'),
            'expires_at': result_expires,
        }
        with transaction_scope(self.ds):
            self._create_hold(PRIVACY_OBJECT, sid, key, stored, actor, moment)
            write_audit(self.ds, 'sales_order', sid,
                        'privacy_number_refreshed', actor=actor,
                        new={'shipment_no': shipment_no,
                             'previous_ref': privacy_number_ref,
                             'privacy_number_ref': new_ref},
                        extra={'reason': '隐私号续期'})
        return {'refreshed': True, 'idempotent': False, 'supported': True,
                'sales_order_id': sid, 'shipment_no': shipment_no,
                **stored}

    # ------------------------------------------------------------------- risks
    def audit_fulfillment_risks(self, moment: Optional[str] = None,
                                collect_hours: float = 24,
                                stalled_hours: float = 72) -> Dict[str, Any]:
        moment = str(moment or now())
        now_dt = _parse_dt(moment) or datetime.now()
        timeouts: List[Dict[str, Any]] = []
        false_risks: List[Dict[str, Any]] = []
        stalled: List[Dict[str, Any]] = []
        if not table_has_column(self.ds, 'deliveries', 'status'):
            return {'moment': moment, 'checked': 0,
                    'collection_timeouts': [], 'false_shipment_risks': [],
                    'stalled': []}
        cols = self._cols('deliveries')
        deliveries = rows(
            self.ds,
            "SELECT * FROM deliveries WHERE status = 'shipped' ORDER BY id", [])
        checked = 0
        for delivery in deliveries:
            checked += 1
            sid = as_int(delivery.get('order_id'))
            delivery_id = as_int(delivery.get('id'))
            delivery_no = str(delivery.get('delivery_no') or '')
            waybill_no = str(delivery.get('waybill_no')
                             or delivery.get('tracking_no') or '')
            ext = self._ext(sid)
            shop_id = as_int((ext or {}).get('shop_id'))
            base = {'sales_order_id': sid, 'delivery_id': delivery_id,
                    'delivery_no': delivery_no, 'waybill_no': waybill_no}
            if not waybill_no:
                task_id = self._task(
                    'false_shipment_risk:%s:%s' % (sid, delivery_no),
                    '虚假发货风险(缺面单号) %s' % delivery_no,
                    'false_shipment_risk',
                    {**base, 'reason': 'WAYBILL_MISSING'}, moment)
                false_risks.append({**base, 'reason': 'WAYBILL_MISSING',
                                    'task_id': task_id})
                continue
            key = 'tracking:%s:%s' % (shop_id, delivery_no)
            snap_row = None
            if table_has_column(self.ds, 'holds', 'rule_key'):
                found = rows(
                    self.ds,
                    'SELECT * FROM holds WHERE object_type = ? AND rule_key = ? '
                    'ORDER BY id DESC LIMIT 1',
                    [TRACKING_OBJECT, key])
                snap_row = found[0] if found else None
            snap = loads_json((snap_row or {}).get('reason'), {}) or {}
            events = snap.get('events') or []
            shipped_dt = _parse_dt(delivery.get('shipped_at')
                                   or delivery.get('created_at'))
            hours_since = None
            if shipped_dt is not None:
                hours_since = (now_dt - shipped_dt).total_seconds() / 3600.0
            if not events:
                if hours_since is not None and hours_since >= float(collect_hours):
                    code = 'collection_timeout:%s:%s' % (sid, delivery_no)
                    task_id = self._task(
                        code, '揽收超时 %.1fh %s' % (hours_since, delivery_no),
                        'collection_timeout',
                        {**base, 'hours_since_shipped': round(hours_since, 2),
                         'collect_hours': collect_hours}, moment)
                    timeouts.append({**base,
                                     'hours_since_shipped': round(hours_since, 2),
                                     'task_id': task_id})
                    risk_code = 'false_shipment_risk:%s:%s' % (sid, delivery_no)
                    risk_task = self._task(
                        risk_code, '虚假发货风险(无揽收轨迹) %s' % delivery_no,
                        'false_shipment_risk',
                        {**base, 'reason': 'NO_COLLECTION_TRACKING',
                         'hours_since_shipped': round(hours_since, 2)}, moment)
                    false_risks.append({**base,
                                        'reason': 'NO_COLLECTION_TRACKING',
                                        'task_id': risk_task})
                continue
            t_status = str(snap.get('status') or '')
            if t_status not in DELIVERED_TRACKING_STATUSES:
                last_dt = _parse_dt(snap.get('last_event_at'))
                if last_dt is not None:
                    idle_hours = (now_dt - last_dt).total_seconds() / 3600.0
                    if idle_hours >= float(stalled_hours):
                        task_id = self._task(
                            'tracking_stalled:%s:%s' % (sid, delivery_no),
                            '轨迹停滞 %.1fh %s' % (idle_hours, delivery_no),
                            'tracking_exception',
                            {**base, 'idle_hours': round(idle_hours, 2),
                             'status': t_status}, moment)
                        stalled.append({**base,
                                        'idle_hours': round(idle_hours, 2),
                                        'task_id': task_id})
        return {'moment': moment, 'checked': checked,
                'collection_timeouts': timeouts,
                'false_shipment_risks': false_risks,
                'stalled': stalled}
