# -*- coding: utf-8 -*-
"""B2C 电商 P2 发票上传 SPI → channel_order_ext.invoice_info 回写。

依据: docs/specs/spec-b2c-ecommerce-module-scope-2026-12-15.md
      §3.7 / §7.3 P2-T4

口径:
  · 不上传平台开票主数据，仅调用平台适配器 upload_invoice 能力并回写
    channel_order_ext.invoice_info（JSON）；
  · 平台不支持（未声明 invoice_upload 能力或适配器缺失）→ 登记线下处理
    并落 task，不阻断订单主流程；
  · 幂等键 request_key（缺省 = sha1(sales_order_id|invoice_no|amount)），
    同键已上传直接返回幂等结果；
  · 失败不覆盖既有已上传发票信息，落 task（CH-INV-<hash>）+ 审计；
  · 不新增表、不写第二套账/凭证。
"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from meta.core.repository_support import column_exists
from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, transaction_scope, write_audit,
)
from meta.services.adapter_registry import get_adapter

ORDER_EXT_OBJECT = 'channel_order_ext'
ORDER_EXT_TABLE = 'channel_order_exts'
INVOICE_CAPABILITY = 'invoice_upload'


def _short_hash(text: str) -> str:
    return hashlib.sha1(str(text).encode('utf-8')).hexdigest()[:10].upper()


class ChannelInvoiceService:
    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ helpers
    def _update_ext(self, ext_id: Any, values: Dict[str, Any]) -> None:
        updates = {
            key: value for key, value in (values or {}).items()
            if column_exists(self.ds, ORDER_EXT_TABLE, key)}
        if not updates:
            return
        self.ds.execute(
            'UPDATE %s SET %s WHERE id = ?'
            % (ORDER_EXT_TABLE, ', '.join('%s = ?' % key for key in updates)),
            list(updates.values()) + [ext_id])

    def _ext_by_order(self, sales_order_id: Any) -> Dict[str, Any]:
        found = rows(
            self.ds,
            'SELECT * FROM %s WHERE sales_order_id = ? ORDER BY id ASC LIMIT 1'
            % ORDER_EXT_TABLE, [as_int(sales_order_id)])
        if not found:
            raise OmniError('CHANNEL_ORDER_EXT_NOT_FOUND', '渠道订单扩展不存在',
                            {'sales_order_id': as_int(sales_order_id)},
                            http_status=404)
        return found[0]

    def _shop(self, shop_id: Any) -> Dict[str, Any]:
        found = rows(self.ds, 'SELECT * FROM channel_shops WHERE id = ?',
                     [as_int(shop_id)])
        if not found:
            raise OmniError('CHANNEL_SHOP_NOT_FOUND', '渠道店铺不存在',
                            {'shop_id': as_int(shop_id)}, http_status=404)
        return found[0]

    def _ensure_task(self, code: str, title: str, kind: str,
                     inputs: Dict[str, Any], moment: str,
                     priority: str = 'P1') -> str:
        code = str(code)[:40]
        if not table_has_column(self.ds, 'tasks', 'id'):
            return ''
        if column_exists(self.ds, 'tasks', 'code'):
            existing = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?',
                            [code])
        else:
            existing = rows(self.ds, 'SELECT * FROM tasks WHERE id = ?',
                            [code])
        if existing:
            return str(existing[0].get('id') or code)
        row = {
            'id': code, 'code': code, 'title': title[:200],
            'description': title, 'type': 'exception', 'status': 'pending',
            'priority': priority, 'executor_type': 'human',
            'task_kind': kind, 'inputs': dumps_json(inputs or {}),
            'created_at': moment,
        }
        insert_cols = [key for key in row
                       if column_exists(self.ds, 'tasks', key)]
        if not insert_cols:
            return ''
        self.ds.execute(
            'INSERT INTO tasks (%s) VALUES (%s)'
            % (', '.join(insert_cols), ', '.join('?' for _ in insert_cols)),
            [row[key] for key in insert_cols])
        return code

    def _close_task(self, code: Any, moment: str) -> None:
        code = str(code or '')[:40]
        if not code or not table_has_column(self.ds, 'tasks', 'id'):
            return
        if column_exists(self.ds, 'tasks', 'code'):
            found = rows(self.ds, 'SELECT * FROM tasks WHERE code = ?', [code])
        else:
            found = rows(self.ds, 'SELECT * FROM tasks WHERE id = ?', [code])
        if not found:
            return
        updates: Dict[str, Any] = {}
        if column_exists(self.ds, 'tasks', 'status'):
            updates['status'] = 'done'
        if column_exists(self.ds, 'tasks', 'updated_at'):
            updates['updated_at'] = moment
        if not updates:
            return
        self.ds.execute(
            'UPDATE tasks SET %s WHERE id = ?'
            % ', '.join('%s = ?' % key for key in updates),
            list(updates.values()) + [found[0].get('id')])

    @staticmethod
    def _extract_invoice(payload: Dict[str, Any]) -> Dict[str, Any]:
        data = dict(payload or {})
        nested = data.get('invoice')
        source = nested if isinstance(nested, dict) else data

        def pick(key: str, default: Any = None) -> Any:
            value = source.get(key)
            if value in (None, ''):
                value = data.get(key)
            return default if value in (None, '') else value

        return {
            'invoice_no': str(pick('invoice_no', '') or '').strip(),
            'invoice_code': pick('invoice_code'),
            'invoice_type': pick('invoice_type'),
            'amount': as_float(pick('amount'), 0.0),
            'tax_amount': as_float(pick('tax_amount'), 0.0),
            'buyer_name': pick('buyer_name'),
            'buyer_tax_no': pick('buyer_tax_no'),
            'invoice_file_ref': pick('invoice_file_ref'),
            'request_key': str(pick('request_key', '') or '').strip(),
        }

    # ------------------------------------------------------------------ 入口
    def get_invoice_info(self, sales_order_id: Any) -> Dict[str, Any]:
        ext = self._ext_by_order(sales_order_id)
        info = loads_json(ext.get('invoice_info'), {})
        if not isinstance(info, dict):
            info = {}
        return {
            'sales_order_id': as_int(sales_order_id),
            'shop_id': as_int(ext.get('shop_id')),
            'ext_id': as_int(ext.get('id')),
            'uploaded': info.get('upload_status') == 'uploaded',
            'invoice_info': info or None,
        }

    def upload_invoice(self, sales_order_id: Any,
                       payload: Optional[Dict[str, Any]] = None,
                       actor: Optional[str] = None,
                       moment: Optional[str] = None) -> Dict[str, Any]:
        sid = as_int(sales_order_id)
        moment = str(moment or now())
        actor_name = str(actor or 'system')
        invoice = self._extract_invoice(payload or {})
        if not invoice.get('invoice_no'):
            raise OmniError('INVOICE_NO_REQUIRED', '缺少发票号码',
                            {'sales_order_id': sid}, http_status=400)
        ext = self._ext_by_order(sid)
        shop = self._shop(ext.get('shop_id'))
        request_key = invoice.get('request_key') or hashlib.sha1(
            ('%s|%s|%s' % (sid, invoice.get('invoice_no'),
                           invoice.get('amount'))).encode('utf-8')
        ).hexdigest()[:24]
        existing_info = loads_json(ext.get('invoice_info'), {})
        if not isinstance(existing_info, dict):
            existing_info = {}
        if existing_info.get('upload_status') == 'uploaded' and \
                existing_info.get('request_key') == request_key:
            return {
                'success': True, 'idempotent': True, 'supported': True,
                'sales_order_id': sid, 'invoice_info': existing_info,
                'issues': [], 'task_ids': [],
            }

        adapter: Any = None
        error = ''
        try:
            adapter = get_adapter(shop.get('channel_code'))
        except Exception as exc:  # noqa: BLE001
            error = 'adapter unavailable: %s: %s' % (type(exc).__name__, exc)
        caps: Dict[str, Any] = {}
        if adapter is not None:
            try:
                caps = dict(adapter.capabilities() or {})
            except Exception:  # noqa: BLE001
                caps = {}
        supported = bool(caps.get(INVOICE_CAPABILITY))
        task_code = 'CH-INV-%s' % _short_hash(
            '%s|%s|%s' % (sid, shop.get('id'), request_key))
        base_info = {
            'invoice_no': invoice.get('invoice_no'),
            'invoice_code': invoice.get('invoice_code'),
            'invoice_type': invoice.get('invoice_type'),
            'amount': invoice.get('amount'),
            'tax_amount': invoice.get('tax_amount'),
            'buyer_name': invoice.get('buyer_name'),
            'buyer_tax_no': invoice.get('buyer_tax_no'),
            'invoice_file_ref': invoice.get('invoice_file_ref'),
            'request_key': request_key,
            'shop_id': as_int(shop.get('id')),
            'channel_code': shop.get('channel_code'),
            'sales_order_id': sid,
        }

        if adapter is None or not supported:
            reason = error or (
                'invoice_upload not supported by channel %s'
                % shop.get('channel_code'))
            info = dict(existing_info) if existing_info.get(
                'upload_status') == 'uploaded' else dict(base_info)
            if not existing_info.get('upload_status') == 'uploaded':
                info.update({
                    'upload_status': 'manual_pending',
                    'upload_note': '平台不支持发票上传，转线下处理：%s' % reason,
                    'updated_at': moment, 'updated_by': actor_name,
                })
            with transaction_scope(self.ds):
                if not existing_info.get('upload_status') == 'uploaded':
                    self._update_ext(ext.get('id'), {
                        'invoice_info': dumps_json(info),
                        'updated_at': moment, 'updated_by': actor_name,
                    })
                task_id = self._ensure_task(
                    task_code, '发票上传待线下处理：%s' % invoice.get('invoice_no'),
                    'channel_invoice_upload',
                    {
                        'sales_order_id': sid, 'shop_id': as_int(shop.get('id')),
                        'channel_code': shop.get('channel_code'),
                        'invoice_no': invoice.get('invoice_no'),
                        'request_key': request_key,
                        'reason': reason, 'issue': 'INVOICE_UPLOAD_UNSUPPORTED',
                        'fallback': 'manual',
                    },
                    moment)
                write_audit(
                    self.ds, ORDER_EXT_OBJECT, as_int(ext.get('id')),
                    'channel.invoice_upload_unsupported',
                    new={'invoice_no': invoice.get('invoice_no'),
                         'upload_status': info.get('upload_status')},
                    actor=actor_name,
                    extra={'sales_order_id': sid, 'reason': reason})
            return {
                'success': False, 'idempotent': False, 'supported': False,
                'fallback': 'manual', 'sales_order_id': sid,
                'invoice_info': info, 'task_id': task_id,
                'error': reason, 'issues': ['INVOICE_UPLOAD_UNSUPPORTED'],
                'task_ids': [task_id] if task_id else [],
            }

        platform_result: Any = None
        if not error:
            try:
                platform_result = adapter.upload_invoice(dict(shop), {
                    'sales_order_id': sid,
                    'shop_id': as_int(shop.get('id')),
                    'external_order_no': ext.get('external_order_no'),
                    'invoice_no': invoice.get('invoice_no'),
                    'invoice': invoice,
                })
                if isinstance(platform_result, dict) and \
                        platform_result.get('accepted') is False:
                    error = str(platform_result.get('message')
                                or 'platform rejected')
            except Exception as exc:  # noqa: BLE001
                error = '%s: %s' % (type(exc).__name__, exc)

        if error:
            info = dict(existing_info) if existing_info.get(
                'upload_status') == 'uploaded' else dict(base_info)
            if not existing_info.get('upload_status') == 'uploaded':
                info.update({
                    'upload_status': 'failed', 'last_error': error,
                    'attempted_at': moment, 'updated_at': moment,
                    'updated_by': actor_name,
                })
            with transaction_scope(self.ds):
                if not existing_info.get('upload_status') == 'uploaded':
                    self._update_ext(ext.get('id'), {
                        'invoice_info': dumps_json(info),
                        'updated_at': moment, 'updated_by': actor_name,
                    })
                task_id = self._ensure_task(
                    task_code, '发票上传失败：%s' % invoice.get('invoice_no'),
                    'channel_invoice_upload',
                    {
                        'sales_order_id': sid, 'shop_id': as_int(shop.get('id')),
                        'channel_code': shop.get('channel_code'),
                        'invoice_no': invoice.get('invoice_no'),
                        'request_key': request_key, 'error': error,
                        'issue': 'INVOICE_UPLOAD_FAILED',
                    },
                    moment)
                write_audit(
                    self.ds, ORDER_EXT_OBJECT, as_int(ext.get('id')),
                    'channel.invoice_upload_failed',
                    new={'invoice_no': invoice.get('invoice_no'),
                         'upload_status': info.get('upload_status')},
                    actor=actor_name,
                    extra={'sales_order_id': sid, 'error': error})
            return {
                'success': False, 'idempotent': False, 'supported': True,
                'sales_order_id': sid, 'invoice_info': info,
                'task_id': task_id, 'error': error,
                'issues': ['INVOICE_UPLOAD_FAILED'],
                'task_ids': [task_id] if task_id else [],
            }

        result_dict = platform_result if isinstance(platform_result, dict) \
            else {'raw': platform_result}
        external_ref = str(
            result_dict.get('external_ref') or result_dict.get('invoice_url')
            or result_dict.get('platform_invoice_id') or '') or None
        info = dict(existing_info) if existing_info.get(
            'upload_status') == 'uploaded' else {}
        info.update(base_info)
        info.update({
            'upload_status': 'uploaded',
            'external_ref': external_ref,
            'uploaded_at': moment, 'uploaded_by': actor_name,
            'platform_result': result_dict,
        })
        with transaction_scope(self.ds):
            self._update_ext(ext.get('id'), {
                'invoice_info': dumps_json(info),
                'updated_at': moment, 'updated_by': actor_name,
            })
            self._close_task(task_code, moment)
            write_audit(
                self.ds, ORDER_EXT_OBJECT, as_int(ext.get('id')),
                'channel.invoice_uploaded',
                old={'upload_status': existing_info.get('upload_status')},
                new={'invoice_no': invoice.get('invoice_no'),
                     'upload_status': 'uploaded',
                     'external_ref': external_ref},
                actor=actor_name,
                extra={'sales_order_id': sid,
                       'request_key': request_key,
                       'platform_result': result_dict})
        return {
            'success': True, 'idempotent': False, 'supported': True,
            'sales_order_id': sid, 'invoice_info': info,
            'external_ref': external_ref, 'issues': [], 'task_ids': [],
        }
