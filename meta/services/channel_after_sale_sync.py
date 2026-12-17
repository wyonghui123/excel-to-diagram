# -*- coding: utf-8 -*-
"""B2C 电商 P2 平台售后镜像同步与时效/仲裁巡检（mixin）。"""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from meta.core.repository_support import column_exists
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


class ChannelAfterSaleSyncMixin:
    # ------------------------------------------------------------------ 平台镜像同步
    def sync_from_platform(self, payload: Dict[str, Any],
                           actor: Optional[str] = None,
                           moment: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        actor = actor or 'system:omni'
        moment = str(moment or now())

        shop_id = as_int(data.get('shop_id'))
        if not shop_id:
            raise OmniError('CHANNEL_SHOP_REQUIRED', '缺少 shop_id',
                            {'field': 'shop_id'}, http_status=400)
        shop = self._shop(shop_id)
        if str(shop.get('status') or '').lower() not in ('active', ''):
            raise OmniError('CHANNEL_SHOP_INACTIVE', '渠道店铺已停用，拒绝同步售后',
                            {'shop_id': shop_id, 'status': shop.get('status')},
                            http_status=409)

        external_no = str(data.get('external_after_sale_no') or '').strip()
        external_order_no = str(data.get('external_order_no') or '').strip()
        raw_type = str(data.get('after_sale_type') or '').strip().lower()
        after_sale_type = TYPE_ALIASES.get(raw_type)
        if raw_type and not after_sale_type:
            raise OmniError(
                'CHANNEL_AFTER_SALE_TYPE_INVALID',
                '不支持的售后类型: %s' % raw_type,
                {'after_sale_type': raw_type}, http_status=400)
        missing = [name for name, value in (
            ('external_after_sale_no', external_no),
            ('external_order_no', external_order_no),
            ('after_sale_type', after_sale_type),
        ) if not value]
        if missing:
            raise OmniError(
                'CHANNEL_AFTER_SALE_FIELDS_REQUIRED',
                '缺少必填字段: %s' % ', '.join(missing),
                {'fields': missing}, http_status=400)

        applied_raw = data.get('applied_amount')
        actual_raw = data.get('actual_refund_amount')
        for field_name, value in (('applied_amount', applied_raw),
                                  ('actual_refund_amount', actual_raw)):
            if value is not None and as_float(value) < 0:
                raise OmniError(
                    'CHANNEL_AFTER_SALE_AMOUNT_NEGATIVE',
                    '售后金额不可为负: %s' % field_name,
                    {'field': field_name, 'value': value}, http_status=400)

        arbitration = data.get('arbitration_status')
        if arbitration not in (None, '') and arbitration not in ARBITRATION_VALUES:
            raise OmniError(
                'CHANNEL_AFTER_SALE_FIELDS_INVALID',
                '仲裁状态非法: %s' % arbitration,
                {'field': 'arbitration_status', 'value': arbitration},
                http_status=400)
        intercept = data.get('logistics_intercept_status')
        if intercept not in (None, '') and intercept not in INTERCEPT_VALUES:
            raise OmniError(
                'CHANNEL_AFTER_SALE_FIELDS_INVALID',
                '物流拦截状态非法: %s' % intercept,
                {'field': 'logistics_intercept_status', 'value': intercept},
                http_status=400)

        existing_rows = rows(
            self.ds,
            'SELECT * FROM %s WHERE shop_id = ? AND external_after_sale_no = ? '
            'ORDER BY id ASC LIMIT 1' % AFTER_SALE_TABLE,
            [shop_id, external_no])
        existing = existing_rows[0] if existing_rows else None
        old_status = str(existing.get('status')) if existing else ''
        sales_order_id = self._resolve_order(
            shop, external_order_no,
            data.get('sales_order_id') or (existing or {}).get('sales_order_id'))
        issues: List[str] = []
        task_ids: List[str] = []

        # 商品行映射快照（G-CA-2）
        raw_items = data.get('items_mapping')
        items, mapping_missing = self._normalize_items(
            shop_id, sales_order_id, raw_items)
        if mapping_missing:
            issues.append('MAPPING_MISSING')

        # 可退金额校验（G-CA-2）
        actual_value = actual_raw
        if actual_value is not None:
            refundable = self._refundable_amount(sales_order_id, items)
            if refundable is not None and as_float(actual_value) > refundable + EPS:
                issues.append('REFUND_EXCEEDS_REFUNDABLE')
                actual_value = None  # 超限金额不落库

        # 状态解析（前向单调）
        external_status = data.get('external_status')
        requested_status = str(data.get('status') or '').strip().lower()
        status_unmapped = False
        if requested_status and requested_status not in AFTER_SALE_STATUSES:
            if not external_status:
                external_status = requested_status
            requested_status = ''
        status_target = requested_status
        if not status_target:
            if external_status:
                mapped = EXTERNAL_STATUS_MAP.get(
                    str(external_status).strip().lower())
                if mapped:
                    status_target = mapped
                else:
                    status_unmapped = True
                    status_target = old_status or 'received'
            else:
                status_target = old_status or 'received'
        if status_unmapped:
            issues.append('STATUS_UNMAPPED')

        new_status = status_target
        if existing:
            if old_status in TERMINAL_STATUSES:
                new_status = old_status
            elif (STATUS_RANK.get(status_target, 0) <
                  STATUS_RANK.get(old_status, 0)):
                new_status = old_status
        if new_status == 'completed':
            allowed = self._completion_allowed(
                existing or {}, after_sale_type,
                data.get('actual_refund_amount')
                if data.get('actual_refund_amount') is not None
                else (existing or {}).get('actual_refund_amount'))
            if not allowed:
                issues.append('COMPLETION_BLOCKED')
                new_status = (old_status if old_status in STATUS_RANK
                              else 'received')
                if new_status == 'completed':
                    new_status = 'processing'

        # 平台事实字段（不写执行回执字段）
        record_values: Dict[str, Any] = {
            'shop_id': shop_id,
            'external_after_sale_no': external_no,
            'external_order_no': external_order_no,
            'after_sale_type': after_sale_type,
            'status': new_status,
            'sales_order_id': sales_order_id,
            'last_synced_at': moment,
            'updated_at': moment,
            'updated_by': actor,
        }
        if external_status is not None:
            record_values['external_status'] = str(external_status)[:64]
        for source_key, column in (
            ('reason_code', 'reason_code'),
            ('reason_text', 'reason_text'),
            ('remark', 'remark'),
            ('return_tracking_no', 'return_tracking_no'),
            ('raw_payload_ref', 'raw_payload_ref'),
        ):
            if data.get(source_key) is not None:
                record_values[column] = data.get(source_key)
        if data.get('applied_amount') is not None:
            record_values['applied_amount'] = as_float(data.get('applied_amount'))
        if raw_items is not None:
            record_values['items_mapping'] = dumps_json(items or [])
        if data.get('platform_deadline_at') is not None:
            record_values['platform_deadline_at'] = _fmt(
                data.get('platform_deadline_at'))
        if arbitration is not None:
            record_values['arbitration_status'] = (
                str(arbitration) if arbitration else 'none')
        if intercept is not None:
            record_values['logistics_intercept_status'] = (
                str(intercept) if intercept else 'none')
        for source_key, column in (
            ('return_shipped_at', 'return_shipped_at'),
            ('return_received_at', 'return_received_at'),
        ):
            if data.get(source_key) is not None:
                record_values[column] = _fmt(data.get(source_key))
        # 执行回执字段仅允许执行桥写入，镜像同步显式忽略 payload 传入
        for readonly_key in READONLY_REF_FIELDS:
            data.pop(readonly_key, None)

        deadline_dt = _parse_dt(record_values.get('platform_deadline_at'))
        overdue = bool(
            deadline_dt is not None and new_status not in TERMINAL_STATUSES
            and deadline_dt <= _parse_dt(moment))

        # 空值补齐（更新时保持原有 sales_order_id 等）
        if existing and not sales_order_id:
            record_values.pop('sales_order_id', None)
        if existing:
            old_snapshot = {key: existing.get(key) for key in (
                'status', 'external_status', 'sales_order_id',
                'actual_refund_amount', 'applied_amount', 'items_mapping',
                'arbitration_status', 'platform_deadline_at')}
            update_fields = {
                key: value for key, value in record_values.items()
                if key in ('status', 'external_status', 'reason_code',
                           'reason_text', 'applied_amount', 'items_mapping',
                           'platform_deadline_at', 'arbitration_status',
                           'logistics_intercept_status', 'return_tracking_no',
                           'return_shipped_at', 'return_received_at',
                           'raw_payload_ref', 'remark', 'sales_order_id',
                           'external_order_no', 'after_sale_type')
                and _differs(existing.get(key), value)
            }
            if actual_value is not None:
                record_values['actual_refund_amount'] = as_float(actual_value)
                if _differs(existing.get('actual_refund_amount'),
                            record_values['actual_refund_amount']):
                    update_fields['actual_refund_amount'] = record_values[
                        'actual_refund_amount']
            update_fields['last_synced_at'] = moment
            update_fields['updated_at'] = moment
            update_fields['updated_by'] = actor
            changes = {key: value for key, value in update_fields.items()
                       if key not in ('last_synced_at', 'updated_at',
                                      'updated_by')}
            after_sale_id = as_int(existing.get('id'))
            idempotent = not changes
            with transaction_scope(self.ds):
                if changes:
                    self._update(AFTER_SALE_TABLE, after_sale_id, update_fields)
            record = self._decode(self._row(after_sale_id)) or {}
        else:
            if actual_value is not None:
                record_values['actual_refund_amount'] = as_float(actual_value)
            uid = hashlib.sha1(
                ('%s:%s' % (shop_id, external_no)).encode('utf-8')
            ).hexdigest()[:32]
            record_values.update({
                'created_at': moment, 'created_by': actor,
                'tenant_id': 1, 'uid': uid,
            })
            with transaction_scope(self.ds):
                after_sale_id = self._insert(AFTER_SALE_TABLE, record_values)
            if not after_sale_id:
                after_sale_id = as_int(rows(
                    self.ds,
                    'SELECT id FROM %s WHERE shop_id = ? AND '
                    'external_after_sale_no = ? LIMIT 1' % AFTER_SALE_TABLE,
                    [shop_id, external_no])[0].get('id'))
            record = self._decode(self._row(after_sale_id)) or {}
            idempotent = False
            old_snapshot = None

        # 异常任务（幂等 code，<=40 字符）
        with transaction_scope(self.ds):
            base_inputs = {
                'after_sale_id': after_sale_id, 'shop_id': shop_id,
                'external_after_sale_no': external_no,
                'external_order_no': external_order_no,
                'after_sale_type': after_sale_type,
            }
            if mapping_missing:
                task = self._ensure_task(
                    'CH-AS-MAP-%s' % after_sale_id,
                    '售后商品映射缺失：%s' % external_no,
                    'channel_map_missing',
                    dict(base_inputs, issue='MAPPING_MISSING', items=items),
                    moment)
                if task:
                    task_ids.append(task)
            if sales_order_id is None:
                task = self._ensure_task(
                    'CH-AS-ORD-%s' % after_sale_id,
                    '售后原单未匹配：%s' % external_order_no,
                    'channel_order_exception',
                    dict(base_inputs, issue='ORDER_NOT_FOUND'), moment)
                if task:
                    task_ids.append(task)
            if 'REFUND_EXCEEDS_REFUNDABLE' in issues:
                task = self._ensure_task(
                    'CH-AS-AMT-%s' % after_sale_id,
                    '售后金额超可退：%s' % external_no,
                    'channel_order_exception',
                    dict(base_inputs, issue='REFUND_EXCEEDS_REFUNDABLE',
                         actual_refund_amount=data.get('actual_refund_amount'),
                         refundable_amount=self._refundable_amount(
                             sales_order_id, items)), moment)
                if task:
                    task_ids.append(task)
            if status_unmapped:
                task = self._ensure_task(
                    'CH-AS-ST-%s' % after_sale_id,
                    '售后平台状态未映射：%s' % external_status,
                    'channel_status_unmapped',
                    dict(base_inputs, issue='STATUS_UNMAPPED',
                         external_status=external_status), moment)
                if task:
                    task_ids.append(task)
            if 'COMPLETION_BLOCKED' in issues:
                task = self._ensure_task(
                    'CH-AS-CMP-%s' % after_sale_id,
                    '售后完成缺少内部执行事实：%s' % external_no,
                    'channel_order_exception',
                    dict(base_inputs, issue='COMPLETION_BLOCKED'), moment)
                if task:
                    task_ids.append(task)
            arbit_effective = (record.get('arbitration_status')
                               if arbitration is None else str(arbitration))
            if arbit_effective in ACTIVE_ARBITRATION:
                task = self._ensure_task(
                    'CH-AS-ARB-%s' % after_sale_id,
                    '平台售后仲裁介入：%s' % external_no,
                    'channel_arbitration',
                    dict(base_inputs, issue='ARBITRATION',
                         arbitration_status=arbit_effective), moment)
                if task:
                    task_ids.append(task)
            if overdue:
                task = self._ensure_task(
                    'CH-AS-DL-%s' % after_sale_id,
                    '平台售后处理超时：%s' % external_no,
                    'channel_after_sale_deadline',
                    dict(base_inputs, issue='DEADLINE_OVERDUE',
                         platform_deadline_at=record.get('platform_deadline_at')),
                    moment)
                if task:
                    task_ids.append(task)

            if not idempotent or overdue:
                self._audit(
                    after_sale_id, 'channel.after_sale.synced',
                    old=old_snapshot, new=record, actor=actor,
                    extra={
                        'event': 'channel.after_sale.synced',
                        'shop_id': shop_id,
                        'external_after_sale_no': external_no,
                        'sales_order_id': sales_order_id,
                        'status': record.get('status'),
                        'after_sale_type': after_sale_type,
                        'mapping_missing': mapping_missing,
                        'issues': issues,
                    })

        return {
            'success': True,
            'idempotent': idempotent,
            'after_sale_id': after_sale_id,
            'after_sale': record,
            'issues': issues,
            'task_ids': task_ids,
            'mapping_missing': mapping_missing,
        }

    # ------------------------------------------------------------------ 时效 / 仲裁巡检
    def check_deadlines(self, now_value: Optional[str] = None,
                        actor: Optional[str] = None) -> Dict[str, Any]:
        moment = _fmt(now_value) or now()
        records = rows(
            self.ds,
            'SELECT * FROM %s WHERE status NOT IN '
            "('completed', 'rejected', 'closed')" % AFTER_SALE_TABLE)
        overdue: List[Dict[str, Any]] = []
        task_ids: List[str] = []
        created_any = False
        with transaction_scope(self.ds):
            for record in records:
                aid = as_int(record.get('id'))
                created = False
                deadline = _parse_dt(record.get('platform_deadline_at'))
                if deadline is not None and deadline <= _parse_dt(moment):
                    task, created = self._ensure_task_tracked(
                        'CH-AS-DL-%s' % aid,
                        '平台售后处理超时：%s' % record.get(
                            'external_after_sale_no'),
                        'channel_after_sale_deadline',
                        {
                            'after_sale_id': aid,
                            'shop_id': as_int(record.get('shop_id')),
                            'external_after_sale_no':
                                record.get('external_after_sale_no'),
                            'platform_deadline_at':
                                record.get('platform_deadline_at'),
                            'issue': 'DEADLINE_OVERDUE',
                        },
                        moment)
                    if task:
                        task_ids.append(task)
                        overdue.append({
                            'after_sale_id': aid, 'kind': 'deadline',
                            'task_id': task,
                            'platform_deadline_at':
                                record.get('platform_deadline_at'),
                        })
                    if created:
                        created_any = True
                if record.get('arbitration_status') in ACTIVE_ARBITRATION:
                    task, created = self._ensure_task_tracked(
                        'CH-AS-ARB-%s' % aid,
                        '平台售后仲裁介入：%s' % record.get(
                            'external_after_sale_no'),
                        'channel_arbitration',
                        {
                            'after_sale_id': aid,
                            'shop_id': as_int(record.get('shop_id')),
                            'external_after_sale_no':
                                record.get('external_after_sale_no'),
                            'arbitration_status':
                                record.get('arbitration_status'),
                            'issue': 'ARBITRATION',
                        },
                        moment)
                    if task:
                        task_ids.append(task)
                        overdue.append({
                            'after_sale_id': aid, 'kind': 'arbitration',
                            'task_id': task,
                            'arbitration_status':
                                record.get('arbitration_status'),
                        })
                    if created:
                        created_any = True
            if created_any:
                write_audit(
                    self.ds, AFTER_SALE_OBJECT, 0,
                    'channel.after_sale.deadline_scan',
                    extra={'moment': moment, 'overdue_count': len(overdue),
                           'task_ids': task_ids})
        return {
            'success': True, 'moment': moment, 'overdue': overdue,
            'task_ids': task_ids, 'checked': len(records),
        }

    def _ensure_task_tracked(self, code: str, title: str, kind: str,
                             inputs: Dict[str, Any], moment: str,
                             priority: str = 'P1') -> tuple:
        code = str(code)[:40]
        existed = False
        if column_exists(self.ds, 'tasks', 'code'):
            existed = bool(rows(
                self.ds, 'SELECT id FROM tasks WHERE code = ?', [code]))
        elif column_exists(self.ds, 'tasks', 'id'):
            existed = bool(rows(
                self.ds, 'SELECT id FROM tasks WHERE id = ?', [code]))
        task_id = self._ensure_task(code, title, kind, inputs, moment, priority)
        return task_id, bool(task_id) and not existed



def _differs(old: Any, new: Any) -> bool:
    if old is None and new is None:
        return False
    if isinstance(old, (int, float)) or isinstance(new, (int, float)):
        try:
            return abs(float(old or 0) - float(new or 0)) > 1e-9
        except (TypeError, ValueError):
            pass
    return str(old if old is not None else '') != str(
        new if new is not None else '')
