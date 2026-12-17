# -*- coding: utf-8 -*-
"""渠道入站/原始单服务（B2C P0 / §2.3–2.4 / P0-T3）。

- 入站事件唯一键 (tenant, shop, external_event_id) 幂等；
- raw 版本追加（同 hash 幂等、变更 +1、旧版本 superseded 只读）；
- worker CAS received/failed → processing；失败重试与死信 task。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from meta.services.channel_adapter_registry import get_adapter
from meta.services.channel_common import (
    OmniError, as_int, create_exception_task, dumps_json, loads_json, now,
    rows, scoped_rows, sha256_hex, tenant_id, transaction_scope, write_audit,
)

EVENT_TYPES = (
    'order_push', 'order_update', 'order_cancel_push', 'after_sale_push',
    'refund_push', 'waybill_push', 'shipment_push', 'platform_message',
    'auth_event',
)
RAW_TYPES = ('order', 'refund')


class ChannelIngestService:
    EVENT_TABLE = 'channel_inbound_events'
    RAW_TABLE = 'channel_order_raws'

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 入站事件
    # ------------------------------------------------------------------
    def _shop(self, shop_id: int) -> Dict[str, Any]:
        found = scoped_rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                            [as_int(shop_id)], 'channel_shops')
        if not found:
            raise OmniError('CHANNEL_SHOP_NOT_FOUND',
                            '渠道店铺不存在: %s' % shop_id,
                            {'shop_id': shop_id}, http_status=404)
        return found[0]

    def get_event(self, event_id: int) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds, 'SELECT * FROM channel_inbound_events WHERE id = ?',
            [as_int(event_id)], self.EVENT_TABLE)
        if not found:
            raise OmniError('CHANNEL_EVENT_NOT_FOUND',
                            '入站事件不存在: %s' % event_id,
                            {'id': event_id}, http_status=404)
        return found[0]

    def receive_event(self, shop_id: int, event_type: str, payload: Any,
                      external_event_id: str = None,
                      occurred_at: Optional[str] = None,
                      payload_hash: Optional[str] = None,
                      actor: Any = None) -> Dict[str, Any]:
        shop = self._shop(shop_id)
        event_type = str(event_type or '')
        if event_type not in EVENT_TYPES:
            raise OmniError('CHANNEL_EVENT_TYPE_INVALID',
                            '不支持的事件类型: %s' % event_type,
                            {'allowed': list(EVENT_TYPES)})
        if event_type != 'auth_event' and \
                str(shop.get('status') or '') != 'active':
            raise OmniError('CHANNEL_SHOP_NOT_ACTIVE',
                            '店铺非 active，禁止接单/拉单: %s' % shop.get('status'),
                            {'shop_id': as_int(shop_id),
                             'status': shop.get('status')}, http_status=409)
        if not external_event_id:
            raise OmniError('CHANNEL_EVENT_ID_REQUIRED',
                            'external_event_id 必填（适配器负责生成）')
        existing = scoped_rows(
            self.ds,
            'SELECT * FROM channel_inbound_events WHERE shop_id = ? '
            'AND external_event_id = ?',
            [as_int(shop_id), str(external_event_id)], self.EVENT_TABLE)
        if existing:
            return {'created': False, 'idempotent': True,
                    'event': existing[0]}
        payload_text = dumps_json(payload if payload is not None else {})
        digest = payload_hash or sha256_hex(payload_text)
        stamp = now()
        record = {
            'shop_id': as_int(shop_id),
            'event_type': event_type,
            'external_event_id': str(external_event_id),
            'payload_hash': digest,
            'payload': payload_text,
            'occurred_at': occurred_at,
            'status': 'received',
            'retry_count': 0,
            'error_message': None,
            'received_at': stamp,
            'processed_at': None,
            'created_by': str(actor or 'system'),
            'updated_by': str(actor or 'system'),
            'created_at': stamp, 'updated_at': stamp,
            'tenant_id': tenant_id(),
        }
        keys = list(record.keys())
        with transaction_scope(self.ds):
            cursor = self.ds.execute(
                'INSERT INTO channel_inbound_events (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [record[key] for key in keys])
            event_id = as_int(getattr(cursor, 'lastrowid', 0))
            write_audit(self.ds, 'channel_inbound_event', event_id, 'receive',
                        None, record, actor)
        return {'created': True, 'idempotent': False,
                'event': self.get_event(event_id)}

    def list_events(self, shop_id: Optional[int] = None,
                    status: Optional[str] = None,
                    event_type: Optional[str] = None) -> list:
        sql = 'SELECT * FROM channel_inbound_events WHERE 1 = 1'
        params = []
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        if status:
            sql += ' AND status = ?'
            params.append(status)
        if event_type:
            sql += ' AND event_type = ?'
            params.append(event_type)
        sql += ' ORDER BY id DESC'
        return scoped_rows(self.ds, sql, params, self.EVENT_TABLE)

    def _default_processor(self, event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if event.get('event_type') == 'order_cancel_push':
            return self._process_cancel_event(event)
        if event.get('event_type') == 'platform_message':
            return self._process_platform_message(event)
        if event.get('event_type') not in (
                'order_push', 'order_update', 'refund_push'):
            return None
        payload = loads_json(event.get('payload'), {}) or {}
        adapter = get_adapter(self._shop(as_int(event.get('shop_id')))['channel_code'])
        normalized = adapter.parse_order(payload) if adapter else payload
        raw_type = 'refund' if event.get('event_type') == 'refund_push' else 'order'
        external_no = normalized.get('external_order_no') or \
            payload.get('external_order_no') or '%s' % event.get('external_event_id')
        return self.append_raw(
            as_int(event.get('shop_id')), raw_type, external_no, payload,
            external_status=normalized.get('external_status'),
            actor='system:ingest')

    def _process_platform_message(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """平台咨询消息 → 一键转 case（channel + external_message_id 幂等）。"""
        payload = loads_json(event.get('payload'), {}) or {}
        if not (payload.get('external_message_id') or payload.get('message_id')
                or payload.get('content') or payload.get('text')
                or payload.get('body')):
            return {'ignored': True,
                    'reason': 'PLATFORM_MESSAGE_NO_CONVERTIBLE_FIELDS'}
        from meta.services.omni_after_sale_service import OmniAfterSaleService
        result = OmniAfterSaleService(self.ds).convert_platform_message({
            'shop_id': as_int(event.get('shop_id')),
            'external_message_id': payload.get('external_message_id')
            or payload.get('message_id') or event.get('external_event_id'),
            'content': payload.get('content') or payload.get('text')
            or payload.get('body'),
            'buyer_nick': payload.get('buyer_nick') or payload.get('buyer_name'),
            'sales_order_id': payload.get('sales_order_id'),
            'case_type_code': payload.get('case_type_code'),
            'title': payload.get('title'),
            'inbound_event_id': as_int(event.get('id')),
            'at': event.get('occurred_at') or event.get('received_at'),
        }, actor='system:ingest')
        return {'platform_message': result}

    def convert_platform_message(self, event_id: int,
                                 actor: Any = None) -> Dict[str, Any]:
        """平台消息事件一键转 case（幂等，不改变事件处理状态）。"""
        event = self.get_event(event_id)
        if event.get('event_type') != 'platform_message':
            raise OmniError('CHANNEL_EVENT_TYPE_INVALID',
                            '仅 platform_message 事件可转 case',
                            {'event_type': event.get('event_type')},
                            http_status=400)
        result = self._process_platform_message(event)
        write_audit(self.ds, 'channel_inbound_event', as_int(event_id),
                    'convert_to_case', None, result, actor)
        return result

    def _process_cancel_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        payload = loads_json(event.get('payload'), {}) or {}
        adapter = get_adapter(
            self._shop(as_int(event.get('shop_id')))['channel_code'])
        normalized = adapter.parse_order(payload) if adapter else payload
        external_no = normalized.get('external_order_no') or \
            payload.get('external_order_no')
        if not external_no:
            return {'ignored': True, 'reason': 'EXTERNAL_ORDER_NO_REQUIRED'}
        ext_rows = scoped_rows(
            self.ds,
            'SELECT sales_order_id FROM channel_order_exts WHERE shop_id = ? '
            'AND external_order_no = ? ORDER BY id DESC LIMIT 1',
            [as_int(event.get('shop_id')), str(external_no)],
            'channel_order_exts')
        if not ext_rows:
            return {'ignored': True, 'reason': 'ORDER_EXT_NOT_FOUND',
                    'external_order_no': str(external_no)}
        from meta.services.channel_order_change_service import (
            ChannelOrderChangeService,
        )
        result = ChannelOrderChangeService(self.ds).cancel_order(
            as_int(ext_rows[0].get('sales_order_id')),
            reason_code=str(normalized.get('cancel_reason_code') or
                            payload.get('reason_code') or 'PLATFORM_CANCEL'),
            reason=normalized.get('cancel_reason') or payload.get('reason'),
            source='platform_event',
            actor='system:ingest')
        return {'order_cancel': result}

    def process_event(self, event_id: int,
                      processor: Optional[Callable[[Dict[str, Any]], Any]] = None,
                      actor: Any = None) -> Dict[str, Any]:
        event = self.get_event(event_id)
        if event.get('status') in ('processed', 'ignored'):
            return {'processed': False, 'idempotent': True, 'event': event}
        if event.get('status') in ('processing',) and as_int(event.get('retry_count')) == 0:
            return {'processed': False, 'idempotent': True, 'event': event}
        claim = self.ds.execute(
            "UPDATE channel_inbound_events SET " + "status = 'processing', "
            "updated_by = ?, updated_at = ? WHERE id = ? "
            "AND status IN ('received', 'failed')",
            [str(actor or 'system'), now(), as_int(event_id)])
        if getattr(claim, 'rowcount', 0) == 0:
            return {'processed': False, 'idempotent': True,
                    'event': self.get_event(event_id)}
        try:
            result = (processor or self._default_processor)(event)
            stamp = now()
            with transaction_scope(self.ds):
                self.ds.execute(
                    "UPDATE channel_inbound_events SET " + "status = 'processed', "
                    "processed_at = ?, updated_at = ?, updated_by = ? "
                    'WHERE id = ?',
                    [stamp, stamp, str(actor or 'system'), as_int(event_id)])
                write_audit(self.ds, 'channel_inbound_event', as_int(event_id),
                            'process', event, {'result': result if not isinstance(result, dict) or 'raw' not in result else {'raw_id': result.get('raw', {}).get('id')}}, actor)
            return {'processed': True, 'idempotent': False,
                    'event': self.get_event(event_id), 'result': result}
        except Exception as exc:
            retry_count = as_int(event.get('retry_count')) + 1
            message = str(exc)[:500]
            self.ds.execute(
                "UPDATE channel_inbound_events SET " + "status = 'failed', "
                "retry_count = ?, error_message = ?, updated_at = ? WHERE id = ?",
                [retry_count, message, now(), as_int(event_id)])
            shop = self._shop(as_int(event.get('shop_id')))
            sync_config = loads_json(shop.get('sync_config'), {}) or {}
            threshold = as_int(sync_config.get('dead_letter_threshold'), 5)
            task_id = None
            if retry_count >= threshold:
                task_id = create_exception_task(
                    self.ds, '渠道入站事件死信: %s' % event.get('external_event_id'),
                    message, 'channel_inbound_event', as_int(event_id), 'P0')
                write_audit(self.ds, 'channel_inbound_event', as_int(event_id),
                            'dead_letter', {'retry_count': retry_count},
                            {'task_id': task_id}, actor)
            return {'processed': False, 'failed': True,
                    'retry_count': retry_count, 'task_id': task_id,
                    'event': self.get_event(event_id)}

    def retry_event(self, event_id: int, actor: Any = None) -> Dict[str, Any]:
        event = self.get_event(event_id)
        if event.get('status') != 'failed':
            raise OmniError('CHANNEL_EVENT_STATE_INVALID',
                            '仅 failed 事件可重试',
                            {'status': event.get('status')}, http_status=409)
        return self.process_event(event_id, actor=actor)

    def ignore_event(self, event_id: int, reason: str = 'duplicate/expired',
                     actor: Any = None) -> Dict[str, Any]:
        event = self.get_event(event_id)
        if event.get('status') in ('processed', 'ignored'):
            return event
        self.ds.execute(
            "UPDATE channel_inbound_events SET " + "status = 'ignored', "
            'error_message = ?, updated_at = ? WHERE id = ?',
            [str(reason)[:500], now(), as_int(event_id)])
        write_audit(self.ds, 'channel_inbound_event', as_int(event_id),
                    'ignore', event, {'reason': reason}, actor)
        return self.get_event(event_id)

    # ------------------------------------------------------------------
    # 原始单（版本追加）
    # ------------------------------------------------------------------
    def latest_raw(self, shop_id: int, raw_type: str,
                   external_order_no: str) -> Optional[Dict[str, Any]]:
        found = scoped_rows(
            self.ds,
            'SELECT * FROM channel_order_raws WHERE shop_id = ? '
            'AND raw_type = ? AND external_order_no = ? '
            'ORDER BY raw_payload_version DESC, id DESC LIMIT 1',
            [as_int(shop_id), raw_type, str(external_order_no)], self.RAW_TABLE)
        return found[0] if found else None

    def get_raw(self, raw_id: int) -> Dict[str, Any]:
        found = scoped_rows(
            self.ds, 'SELECT * FROM channel_order_raws WHERE id = ?',
            [as_int(raw_id)], self.RAW_TABLE)
        if not found:
            raise OmniError('CHANNEL_RAW_NOT_FOUND',
                            '原始单不存在: %s' % raw_id,
                            {'id': raw_id}, http_status=404)
        return found[0]

    def append_raw(self, shop_id: int, raw_type: str, external_order_no: str,
                   raw_payload: Any, external_status: Optional[str] = None,
                   fetch_batch_no: Optional[str] = None,
                   actor: Any = None) -> Dict[str, Any]:
        self._shop(shop_id)
        raw_type = str(raw_type or 'order')
        if raw_type not in RAW_TYPES:
            raise OmniError('CHANNEL_RAW_TYPE_INVALID',
                            'raw_type 仅允许 order/refund', {'raw_type': raw_type})
        if not external_order_no:
            raise OmniError('CHANNEL_RAW_REQUIRED',
                            'external_order_no 必填', {'field_name': 'external_order_no'})
        payload_text = dumps_json(raw_payload if raw_payload is not None else {})
        digest = sha256_hex(payload_text)
        latest = self.latest_raw(shop_id, raw_type, external_order_no)
        if latest and str(latest.get('raw_payload_hash')) == digest:
            return {'created': False, 'idempotent': True, 'raw': latest}
        version = as_int(latest.get('raw_payload_version')) + 1 if latest else 1
        stamp = now()
        with transaction_scope(self.ds):
            if latest:
                self.ds.execute(
                    "UPDATE channel_order_raws SET parse_status = 'superseded', "
                    'updated_at = ? WHERE id = ?', [stamp, as_int(latest.get('id'))])
            record = {
                'shop_id': as_int(shop_id), 'raw_type': raw_type,
                'external_order_no': str(external_order_no),
                'external_status': external_status,
                'raw_payload': payload_text, 'raw_payload_hash': digest,
                'raw_payload_version': version, 'parse_status': 'received',
                'sales_order_id': None, 'error_code': None, 'error_message': None,
                'retry_count': 0, 'fetch_batch_no': fetch_batch_no,
                'fetched_at': stamp,
                'created_by': str(actor or 'system'),
                'updated_by': str(actor or 'system'),
                'created_at': stamp, 'updated_at': stamp,
                'tenant_id': tenant_id(),
            }
            keys = list(record.keys())
            cursor = self.ds.execute(
                'INSERT INTO channel_order_raws (%s) VALUES (%s)'
                % (', '.join(keys), ', '.join('?' for _ in keys)),
                [record[key] for key in keys])
            raw_id = as_int(getattr(cursor, 'lastrowid', 0))
            write_audit(self.ds, 'channel_order_raw', raw_id, 'receive',
                        {'superseded_id': as_int(latest.get('id')) if latest else None},
                        record, actor)
        return {'created': True, 'idempotent': False,
                'raw': self.get_raw(raw_id),
                'superseded_id': as_int(latest.get('id')) if latest else None}

    def update_parse_status(self, raw_id: int, status: str,
                            sales_order_id: Optional[int] = None,
                            error_code: Optional[str] = None,
                            error_message: Optional[str] = None,
                            actor: Any = None) -> Dict[str, Any]:
        raw = self.get_raw(raw_id)
        if str(raw.get('parse_status')) == 'superseded':
            raise OmniError('CHANNEL_RAW_SUPERSEDED',
                            '旧版本原始单 superseded 只读，不可流转',
                            {'id': as_int(raw_id)}, http_status=409)
        if status not in ('received', 'parsed', 'mapped', 'rejected',
                          'ignored', 'superseded'):
            raise OmniError('CHANNEL_PARSE_STATUS_INVALID',
                            'parse_status 不合法: %s' % status)
        if status == 'mapped' and not as_int(sales_order_id) and \
                not as_int(raw.get('sales_order_id')):
            raise OmniError('CHANNEL_RAW_MAPPED_REQUIRES_ORDER',
                            'mapped 必须绑定 sales_order_id')
        retry = as_int(raw.get('retry_count')) + (1 if status == 'rejected' else 0)
        fields = {'parse_status': status, 'retry_count': retry,
                  'updated_at': now(), 'updated_by': str(actor or 'system'),
                  'error_code': error_code, 'error_message': error_message}
        if as_int(sales_order_id):
            fields['sales_order_id'] = as_int(sales_order_id)
        set_clause = ', '.join('%s = ?' % key for key in fields)
        with transaction_scope(self.ds):
            self.ds.execute(
                'UPDATE channel_order_raws SET %s WHERE id = ?' % set_clause,
                list(fields.values()) + [as_int(raw_id)])
            write_audit(self.ds, 'channel_order_raw', as_int(raw_id),
                        'parse_status:%s' % status, raw, fields, actor)
        return self.get_raw(raw_id)

    def list_raws(self, shop_id: Optional[int] = None,
                  parse_status: Optional[str] = None,
                  latest_only: bool = False) -> list:
        sql = 'SELECT * FROM channel_order_raws WHERE 1 = 1'
        params = []
        if shop_id:
            sql += ' AND shop_id = ?'
            params.append(as_int(shop_id))
        if parse_status:
            sql += ' AND parse_status = ?'
            params.append(parse_status)
        sql += ' ORDER BY id DESC'
        items = scoped_rows(self.ds, sql, params, self.RAW_TABLE)
        if latest_only:
            seen = set()
            filtered = []
            for row in items:  # id DESC → 首次出现即最新版本
                key = (row.get('shop_id'), row.get('raw_type'),
                       row.get('external_order_no'))
                if key in seen:
                    continue
                seen.add(key)
                filtered.append(row)
            items = filtered
        return items
