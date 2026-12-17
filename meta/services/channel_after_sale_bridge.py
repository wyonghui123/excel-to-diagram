# -*- coding: utf-8 -*-
"""B2C 电商 P2 全渠道售后执行桥 / 凭证 / 退货面单 / 退货物流（mixin）。"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from meta.services.channel_adapter_registry import (
    DEFAULT_CAPABILITIES, get_adapter,
)
from meta.services.channel_after_sale_common import (
    ACTIVE_ARBITRATION, AFTER_SALE_OBJECT, AFTER_SALE_STATUSES,
    AFTER_SALE_TABLE, AFTER_SALE_TYPES, ARBITRATION_VALUES, EPS,
    EXTERNAL_STATUS_MAP, INTERCEPT_VALUES, MIRROR_FIELDS, OMNI_TYPE_MAP,
    READONLY_REF_FIELDS, STATUS_RANK, TERMINAL_STATUSES, TYPE_ALIASES,
    _fmt, _parse_dt, _short_hash,
)
from meta.services.channel_common import (
    OmniError, as_bool, as_float, as_int, dumps_json, loads_json, now, rows,
    table_has_column, transaction_scope, write_audit,
)

PASSTHROUGH_ERROR_CODES = (
    'AFTER_SALE_CHARGEBACK_NO_EVIDENCE', 'AFTER_SALE_EARLY_REFUND_BLOCKED')


class ChannelAfterSaleBridgeMixin:
    # ------------------------------------------------------------------ 全渠道执行桥
    def bridge_after_sale(self, after_sale_id: Any,
                          payload: Optional[Dict[str, Any]] = None,
                          actor: Optional[str] = None,
                          moment: Optional[str] = None) -> Dict[str, Any]:
        """把平台售后镜像转为全渠道售后执行（委托 OmniAfterSaleService）。"""
        data = dict(payload or {})
        aid = as_int(after_sale_id)
        moment = str(moment or now())
        actor = actor or 'system:omni'
        record = self._row(aid)
        items = loads_json(record.get('items_mapping'), []) or []
        if not isinstance(items, list):
            items = []
        task_ids: List[str] = []

        # G-CA-2 映射缺失阻断自动退款/执行
        if items and any(not as_int(item.get('item_id')) for item in items):
            with transaction_scope(self.ds):
                task = self._ensure_task(
                    'CH-AS-MAP-%s' % aid,
                    '售后商品映射缺失：%s' % record.get('external_after_sale_no'),
                    'channel_map_missing',
                    {
                        'after_sale_id': aid,
                        'shop_id': as_int(record.get('shop_id')),
                        'external_after_sale_no':
                            record.get('external_after_sale_no'),
                        'issue': 'MAPPING_MISSING', 'items': items,
                    },
                    moment)
            raise OmniError(
                'CHANNEL_AFTER_SALE_MAPPING_MISSING',
                '售后商品映射缺失，阻断自动退款/执行',
                {'after_sale_id': aid, 'task_id': task}, http_status=409)

        status = str(record.get('status') or '')
        if status in ('rejected', 'closed'):
            raise OmniError(
                'CHANNEL_AFTER_SALE_STATUS_INVALID',
                '当前售后状态不可执行: %s' % status,
                {'after_sale_id': aid, 'status': status}, http_status=409)
        sales_order_id = as_int(record.get('sales_order_id'))
        if not sales_order_id:
            raise OmniError(
                'CHANNEL_AFTER_SALE_ORDER_MISSING',
                '售后单未关联销售订单，无法触发全渠道售后执行',
                {'after_sale_id': aid}, http_status=409)

        after_sale_type = str(record.get('after_sale_type') or 'refund_only')
        omni_type = OMNI_TYPE_MAP.get(after_sale_type, 'refund_only')
        first_item = items[0] if items else {}
        line_id = (as_int(data.get('line_id'))
                   or as_int(first_item.get('sales_order_line_id')))
        if not line_id:
            lines = rows(
                self.ds,
                'SELECT id FROM sales_order_lines WHERE order_id = ? '
                'ORDER BY id ASC LIMIT 1',
                [sales_order_id])
            line_id = as_int(lines[0].get('id')) if lines else 0
        qty = as_float(data.get('qty'), 0.0)
        if not qty:
            qty = sum(as_float(item.get('qty'), 1.0) for item in items) \
                if items else 1.0
        amount = data.get('amount')
        if amount is None:
            amount = record.get('applied_amount')
        if amount is None and items:
            amount = sum(as_float(item.get('amount'), 0.0) for item in items)

        service_payload: Dict[str, Any] = {
            'platform_after_sale_no': '%s:%s' % (
                as_int(record.get('shop_id')),
                record.get('external_after_sale_no')),
            'sales_order_id': sales_order_id,
            'line_id': line_id or None,
            'after_sale_type': omni_type,
            'qty': qty,
            'amount': amount,
            'reason_code': record.get('reason_code') or (
                data.get('reason_code') or 'platform_after_sale'),
            'reason_text': record.get('reason_text') or (
                data.get('reason_text') or '平台售后'),
            'entry_channel': data.get('entry_channel') or 'ecommerce',
            'source_channel': data.get('source_channel') or 'ecommerce',
            'shop_id': as_int(record.get('shop_id')),
            'external_order_no': record.get('external_order_no'),
            'external_after_sale_no': record.get('external_after_sale_no'),
            'source_object_type': 'channel_after_sale',
            'source_object_id': str(aid),
            'channel_after_sale_id': aid,
            'auto_create': as_bool(
                data.get('auto_create', data.get('auto', True)), True),
            # warranty 只读快照：无数据统一为 none，规则可放开窗口/免退货费
            'warranty_status': str(
                data.get('warranty_status')
                or record.get('warranty_status') or 'none'),
        }
        if after_sale_type == 'reship':
            service_payload['exchange_mode'] = data.get(
                'exchange_mode') or 'reship'
        for key in ('as_of', 'delivered_at', 'refund_mode',
                    'replacement_qty', 'exchange_mode', 'description',
                    'is_quality_issue', 'buyer_tier', 'return_rate',
                    'return_count_90d', 'disposition_suggested',
                    'item_tag', 'member_tier_rank',
                    'platform_arbitration_status', 'payment_status',
                    'is_logistics_intercepted', 'order_fulfillment_type'):
            if key in data:
                service_payload[key] = data[key]

        impl = self._after_sale()
        detail = impl.create_after_sale(service_payload, actor=actor) or {}
        case = detail.get('case') or {}
        case_id = as_int(case.get('id')) or as_int(detail.get('case_id'))
        execution = detail.get('execution') or {}
        return_order_id = (as_int(execution.get('return_order_id'))
                           or as_int(execution.get('exchange_order_id')))
        pending_approval = bool(detail.get('pending_approval'))

        # 扩展动作透传：inspect / early_refund / assign_disposition
        extension_results: Dict[str, Any] = {}
        extension_error_code: Optional[str] = None
        extension_error_details: Dict[str, Any] = {}
        extension_error_message: Optional[str] = None
        extension_error_codes: List[str] = []
        for action_key, method_name in (
                ('inspect', 'inspect_after_sale'),
                ('early_refund', 'early_refund_on_first_scan'),
                ('assign_disposition', 'assign_disposition')):
            action_payload = data.get(action_key)
            if action_payload is None or not case_id:
                continue
            if not isinstance(action_payload, dict):
                action_payload = {}
            call_payload = {'as_of': action_payload.get('as_of') or moment}
            call_payload.update({key: value for key, value in
                                 action_payload.items() if key != 'as_of'})
            try:
                extension_results[action_key] = getattr(
                    impl, method_name)(case_id, call_payload,
                                       actor=actor) or {}
            except OmniError as exc:
                code = str(getattr(exc, 'code', '') or '')
                extension_error_code = code or extension_error_code
                if code and code not in extension_error_codes:
                    extension_error_codes.append(code)
                extension_error_details = dict(
                    getattr(exc, 'details', {}) or {})
                extension_error_message = str(exc)
                with transaction_scope(self.ds):
                    task = self._ensure_task(
                        'CH-AS-EXT-%s-%s' % (aid, action_key),
                        '售后扩展动作被拒绝：%s' % record.get(
                            'external_after_sale_no'),
                        'channel_order_exception',
                        {'after_sale_id': aid, 'case_id': case_id,
                         'issue': code or 'AFTER_SALE_ACTION_ERROR',
                         'action': action_key, 'error': str(exc),
                         'details': extension_error_details},
                        moment)
                if task:
                    task_ids.append(task)

        update_values: Dict[str, Any] = {}
        if case_id:
            update_values['linked_case_id'] = case_id
        if return_order_id:
            if after_sale_type in ('exchange', 'reship'):
                update_values['internal_exchange_order_id'] = return_order_id
            else:
                update_values['internal_return_order_id'] = return_order_id
                update_values['linked_return_order_id'] = return_order_id
        if not detail.get('rejection') and status in (
                'received', 'processing'):
            if pending_approval:
                update_values['status'] = 'processing'
            elif return_order_id or execution:
                update_values['status'] = 'approved'

        refund_obj: Optional[Dict[str, Any]] = None
        refund_error: Optional[str] = None
        refund_error_code: Optional[str] = None
        if data.get('request_refund') and case_id:
            refund_payload: Dict[str, Any] = {
                'refund_mode': data.get('refund_mode') or 'original',
                'amount': data.get('refund_amount', amount),
                'reason_code': record.get('reason_code') or 'platform_after_sale',
                'request_seq': as_int(data.get('request_seq'), 1) or 1,
            }
            for key in ('as_of', 'provider', 'refund_channel'):
                if key in data:
                    refund_payload[key] = data[key]
            try:
                refund_detail = impl.request_refund(
                    case_id, refund_payload, actor=actor) or {}
                refund_obj = refund_detail.get('refund')
                if not isinstance(refund_obj, dict):
                    refunds = refund_detail.get('refunds') or []
                    refund_obj = refunds[-1] if refunds else {}
                if refund_obj and refund_obj.get('status') != 'failed':
                    ref = (refund_obj.get('provider_ref')
                           or refund_obj.get('l1_refund_id')
                           or refund_obj.get('refund_no')
                           or 'refund:%s:%s' % (
                               case_id, refund_obj.get('seq') or 1))
                    update_values['refund_request_ref'] = str(ref)[:128]
                    refund_amount = refund_obj.get('amount')
                    if refund_amount is None:
                        refund_amount = amount
                    if refund_amount is not None:
                        update_values['actual_refund_amount'] = as_float(
                            refund_amount)
                    if refund_obj.get('status') == 'succeeded' \
                            and after_sale_type == 'refund_only':
                        update_values['status'] = 'completed'
                    elif STATUS_RANK.get(
                            str(record.get('status')), 0) < STATUS_RANK[
                            'refunding']:
                        update_values['status'] = 'refunding'
            except Exception as exc:  # noqa: BLE001 - 失败可见 task，不阻断桥
                refund_error = str(exc)
                refund_error_code = str(
                    getattr(exc, 'code', None) or 'REFUND_REQUEST_FAILED')
                issue_code = refund_error_code
                with transaction_scope(self.ds):
                    task = self._ensure_task(
                        'CH-AS-RFD-%s' % aid,
                        '售后退款请求失败：%s' % record.get(
                            'external_after_sale_no'),
                        'channel_order_exception',
                        {
                            'after_sale_id': aid, 'case_id': case_id,
                            'issue': issue_code,
                            'error_code': refund_error_code,
                            'error': refund_error,
                        },
                        moment)
                if task:
                    task_ids.append(task)

        if update_values:
            update_values['updated_at'] = moment
            update_values['updated_by'] = actor
            # 状态前向单调 + 终态保护
            if 'status' in update_values:
                old_rank = STATUS_RANK.get(status, 0)
                target = update_values['status']
                if status in TERMINAL_STATUSES:
                    update_values.pop('status')
                elif target != 'completed' and STATUS_RANK.get(target, 0) < old_rank:
                    update_values.pop('status')
                elif target == 'completed' and not self._completion_allowed(
                        record, after_sale_type,
                        update_values.get('actual_refund_amount')):
                    update_values['status'] = 'refunding'
            with transaction_scope(self.ds):
                self._update(AFTER_SALE_TABLE, aid, update_values)
                self._audit(
                    aid, 'channel.after_sale.bridged',
                    old={'status': status,
                         'internal_return_order_id': record.get(
                             'internal_return_order_id'),
                         'internal_exchange_order_id': record.get(
                             'internal_exchange_order_id'),
                         'refund_request_ref': record.get('refund_request_ref')},
                    new=update_values, actor=actor,
                    extra={
                        'event': 'channel.after_sale.bridged',
                        'case_id': case_id,
                        'after_sale_type': after_sale_type,
                        'omni_after_sale_type': omni_type,
                        'return_order_id': return_order_id,
                        'refund_error': refund_error,
                    })

        record = self._decode(self._row(aid)) or {}
        inspect_result = extension_results.get('inspect') or {}
        inspection = inspect_result.get('inspection') or {}
        refund_issue_code = (refund_error_code
                             if refund_error else None)
        extensions = {
            'apply_return_fee': (
                execution.get('return_fee')
                or (refund_obj or {}).get('return_fee_detail')
                or (refund_obj or {}).get('return_fee')
                or (detail.get('prejudge') or {}).get('apply_return_fee')),
            'chargeback_deduction': (
                execution.get('chargeback_deduction')
                or execution.get('chargeback')
                or (refund_obj or {}).get('chargeback_detail')
                or (refund_obj or {}).get('chargeback_deduction')),
            'early_refund_on_first_scan': (
                extension_results.get('early_refund')
                or execution.get('early_refund_on_first_scan')),
            'assign_disposition': (
                extension_results.get('assign_disposition')
                or inspection.get('disposition')
                or execution.get('assign_disposition')),
        }
        issues: List[str] = []
        if refund_issue_code:
            issues.append(refund_issue_code)
        for code in extension_error_codes:
            if code not in issues:
                issues.append(code)
        return {
            'success': refund_error is None and extension_error_code is None,
            'idempotent': bool(detail.get('idempotent', False)),
            'after_sale_id': aid,
            'after_sale': record,
            'case_id': case_id,
            'case': case,
            'execution': execution,
            'prejudge': detail.get('prejudge'),
            'rejection': detail.get('rejection'),
            'refund': refund_obj,
            'refund_error': refund_error,
            'pending_approval': pending_approval,
            'extensions': extensions,
            'extension_results': extension_results,
            'error_code': extension_error_code or refund_issue_code,
            'error_details': (extension_error_details
                              if extension_error_code else {}),
            'error_message': (extension_error_message
                              if extension_error_code else refund_error),
            'issues': issues,
            'task_ids': task_ids,
        }

    # ------------------------------------------------------------------ 举证 / 退货面单 / 退货物流
    def _adapter_for(self, shop: Dict[str, Any]):
        try:
            adapter = get_adapter(shop.get('channel_code'))
        except Exception:  # noqa: BLE001
            adapter = None
        return adapter

    def _caps(self, adapter: Any) -> Dict[str, Any]:
        caps = dict(DEFAULT_CAPABILITIES)
        if adapter is not None:
            try:
                caps.update(adapter.capabilities() or {})
            except Exception:  # noqa: BLE001
                pass
        return caps

    def _append_evidence_ref(self, aid: int, record: Dict[str, Any],
                             entry: Dict[str, Any], moment: str,
                             actor: str) -> List[Dict[str, Any]]:
        refs = loads_json(record.get('platform_evidence_refs'), []) or []
        if not isinstance(refs, list):
            refs = []
        refs.append(entry)
        refs_json = dumps_json(refs)
        with transaction_scope(self.ds):
            self._update(AFTER_SALE_TABLE, aid, {
                'platform_evidence_refs': refs_json,
                'updated_at': moment, 'updated_by': actor,
            })
        return refs

    def submit_evidence(self, after_sale_id: Any,
                        evidence: Optional[Dict[str, Any]] = None,
                        actor: Optional[str] = None,
                        moment: Optional[str] = None) -> Dict[str, Any]:
        aid = as_int(after_sale_id)
        moment = str(moment or now())
        actor = actor or 'system:omni'
        record = self._row(aid)
        shop = self._shop(record.get('shop_id'))
        adapter = self._adapter_for(shop)
        data = evidence if isinstance(evidence, dict) else {'evidence': evidence}
        payload = {
            'after_sale_id': aid,
            'shop_id': as_int(record.get('shop_id')),
            'external_after_sale_no': record.get('external_after_sale_no'),
            'external_order_no': record.get('external_order_no'),
            'evidence': data.get('evidence', data),
        }
        result: Any = None
        error = ''
        if adapter is None:
            error = 'adapter not registered: %s' % shop.get('channel_code')
        else:
            try:
                result = adapter.submit_after_sale_evidence(
                    dict(shop), payload)
                if isinstance(result, dict) and result.get('accepted') is False:
                    error = str(result.get('message') or 'platform rejected')
            except Exception as exc:  # noqa: BLE001
                error = '%s: %s' % (type(exc).__name__, exc)
        if error:
            with transaction_scope(self.ds):
                task = self._ensure_task(
                    'CH-AS-EVD-%s' % aid,
                    '售后举证提交失败：%s' % record.get(
                        'external_after_sale_no'),
                    'channel_order_exception',
                    {
                        'after_sale_id': aid, 'shop_id': as_int(
                            record.get('shop_id')),
                        'external_after_sale_no':
                            record.get('external_after_sale_no'),
                        'issue': 'EVIDENCE_SUBMIT_FAILED', 'error': error,
                    },
                    moment)
                self._audit(aid, 'channel.after_sale.evidence_failed',
                            actor=actor, extra={'error': error})
            return {
                'success': False, 'after_sale_id': aid, 'error': error,
                'task_id': task, 'issues': ['EVIDENCE_SUBMIT_FAILED'],
                'task_ids': [task] if task else [],
                'after_sale': self._decode(self._row(aid)) or {},
            }
        result_dict = result if isinstance(result, dict) else {'raw': result}
        ref = (result_dict.get('evidence_ref')
               or result_dict.get('external_ref')
               or 'evidence:%s:%s' % (
                   aid, len(loads_json(
                       record.get('platform_evidence_refs'), []) or []) + 1))
        refs = self._append_evidence_ref(aid, record, {
            'type': 'evidence_submission', 'ref': str(ref),
            'submitted_at': moment, 'submitted_by': actor,
            'result': result_dict,
        }, moment, actor)
        with transaction_scope(self.ds):
            self._audit(aid, 'channel.after_sale.evidence_submitted',
                        actor=actor, extra={
                            'evidence_ref': str(ref), 'result': result_dict,
                        })
        return {
            'success': True, 'idempotent': False, 'after_sale_id': aid,
            'evidence_ref': str(ref), 'platform_result': result_dict,
            'platform_evidence_refs': refs, 'issues': [], 'task_ids': [],
            'after_sale': self._decode(self._row(aid)) or {},
        }

    def request_return_label(self, after_sale_id: Any,
                             payload: Optional[Dict[str, Any]] = None,
                             actor: Optional[str] = None,
                             moment: Optional[str] = None) -> Dict[str, Any]:
        aid = as_int(after_sale_id)
        moment = str(moment or now())
        actor = actor or 'system:omni'
        data = dict(payload or {})
        record = self._row(aid)
        shop = self._shop(record.get('shop_id'))
        adapter = self._adapter_for(shop)
        caps = self._caps(adapter)
        if adapter is None or not caps.get('return_label'):
            with transaction_scope(self.ds):
                task = self._ensure_task(
                    'CH-AS-RLB-%s' % aid,
                    '平台不支持退货面单，请自行寄回并登记单号：%s'
                    % record.get('external_after_sale_no'),
                    'channel_order_exception',
                    {
                        'after_sale_id': aid,
                        'shop_id': as_int(record.get('shop_id')),
                        'external_after_sale_no':
                            record.get('external_after_sale_no'),
                        'issue': 'RETURN_LABEL_UNSUPPORTED',
                        'fallback': 'self_ship',
                    },
                    moment)
                self._audit(aid, 'channel.after_sale.return_label_unsupported',
                            actor=actor, extra={'fallback': 'self_ship'})
            return {
                'success': False, 'supported': False, 'fallback': 'self_ship',
                'after_sale_id': aid, 'task_id': task,
                'issues': ['RETURN_LABEL_UNSUPPORTED'],
                'task_ids': [task] if task else [],
                'after_sale': self._decode(self._row(aid)) or {},
            }
        label_payload = {
            'after_sale_id': aid,
            'shop_id': as_int(record.get('shop_id')),
            'external_after_sale_no': record.get('external_after_sale_no'),
            'external_order_no': record.get('external_order_no'),
            'return_address': data.get('return_address'),
            'receiver': data.get('receiver'),
            'carrier_code': data.get('carrier_code'),
        }
        label: Any = None
        error = ''
        try:
            label = adapter.get_return_label(dict(shop), label_payload)
            if isinstance(label, dict) and label.get('accepted') is False:
                error = str(label.get('message') or 'platform rejected')
        except Exception as exc:  # noqa: BLE001
            error = '%s: %s' % (type(exc).__name__, exc)
        if error:
            with transaction_scope(self.ds):
                task = self._ensure_task(
                    'CH-AS-RLB-%s' % aid,
                    '退货面单取号失败：%s' % record.get(
                        'external_after_sale_no'),
                    'channel_order_exception',
                    {
                        'after_sale_id': aid,
                        'shop_id': as_int(record.get('shop_id')),
                        'issue': 'RETURN_LABEL_FAILED', 'error': error,
                    },
                    moment)
                self._audit(aid, 'channel.after_sale.return_label_failed',
                            actor=actor, extra={'error': error})
            return {
                'success': False, 'supported': True, 'after_sale_id': aid,
                'error': error, 'task_id': task,
                'issues': ['RETURN_LABEL_FAILED'],
                'task_ids': [task] if task else [],
                'after_sale': self._decode(self._row(aid)) or {},
            }
        label_dict = label if isinstance(label, dict) else {'raw': label}
        ref = (label_dict.get('label_ref') or label_dict.get('external_ref')
               or label_dict.get('waybill_no')
               or 'return_label:%s' % aid)
        refs = self._append_evidence_ref(aid, record, {
            'type': 'return_label', 'ref': str(ref),
            'requested_at': moment, 'requested_by': actor,
            'result': label_dict,
        }, moment, actor)
        with transaction_scope(self.ds):
            updates: Dict[str, Any] = {}
            tracking_no = (label_dict.get('return_tracking_no')
                           or label_dict.get('tracking_no'))
            if tracking_no:
                updates['return_tracking_no'] = str(tracking_no)[:64]
            if updates:
                updates['updated_at'] = moment
                updates['updated_by'] = actor
                self._update(AFTER_SALE_TABLE, aid, updates)
            self._audit(aid, 'channel.after_sale.return_label_requested',
                        actor=actor, extra={'label_ref': str(ref)})
        return {
            'success': True, 'supported': True, 'after_sale_id': aid,
            'label': label_dict, 'label_ref': str(ref),
            'platform_evidence_refs': refs, 'issues': [], 'task_ids': [],
            'after_sale': self._decode(self._row(aid)) or {},
        }

    def register_return_logistics(self, after_sale_id: Any,
                                  payload: Optional[Dict[str, Any]] = None,
                                  actor: Optional[str] = None,
                                  moment: Optional[str] = None) -> Dict[str, Any]:
        aid = as_int(after_sale_id)
        moment = str(moment or now())
        actor = actor or 'system:omni'
        data = dict(payload or {})
        record = self._row(aid)
        tracking_no = str(
            data.get('return_tracking_no') or data.get('tracking_no')
            or '').strip()
        if not tracking_no:
            raise OmniError('RETURN_TRACKING_REQUIRED', '缺少退货物流单号',
                            {'after_sale_id': aid}, http_status=400)
        shipped_raw = data.get('return_shipped_at')
        shipped_at = _fmt(shipped_raw) if shipped_raw else moment
        received_raw = data.get('return_received_at')
        received_at = _fmt(received_raw) if received_raw else None
        if received_at and shipped_at and received_at < shipped_at:
            raise OmniError(
                'RETURN_TIME_INVALID', '退货签收时间不得早于寄出时间',
                {'shipped_at': shipped_at, 'received_at': received_at},
                http_status=400)
        updates: Dict[str, Any] = {
            'return_tracking_no': tracking_no[:64],
            'return_shipped_at': shipped_at,
            'updated_at': moment, 'updated_by': actor,
        }
        if received_at:
            updates['return_received_at'] = received_at
        status = str(record.get('status') or '')
        if status not in TERMINAL_STATUSES and STATUS_RANK.get(
                status, 0) < STATUS_RANK['returning']:
            updates['status'] = 'returning'
        with transaction_scope(self.ds):
            self._update(AFTER_SALE_TABLE, aid, updates)
            self._audit(
                aid, 'channel.after_sale.return_logistics',
                old={'return_tracking_no': record.get('return_tracking_no'),
                     'return_shipped_at': record.get('return_shipped_at'),
                     'return_received_at': record.get('return_received_at')},
                new=updates, actor=actor,
                extra={'tracking_no': tracking_no})
        return {
            'success': True, 'after_sale_id': aid,
            'after_sale': self._decode(self._row(aid)) or {},
            'issues': [], 'task_ids': [],
        }
