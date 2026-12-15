# -*- coding: utf-8 -*-
"""零售 D11 · R2 门店收货确认服务（薄）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §4.4.12 / §7 R2 / §12.3

口径:
  · 收货数量的唯一事实源仍是 ``receipts`` / ``receipt_lines``；本服务只写店侧
    确认与差异，**禁止双写数量**到收货行；
  · 一收货单一条确认（``UNIQUE(tenant_id, receipt_id)``）；只允许对已过账
    （``status='posted'``）且目的库位 = 门店的收货单做确认；
  · 差异（``variance_qty`` / ``variance_amount`` 非 0）必须生成 ``tasks``
    并回填 ``dispute_task_id``，不允许静默确认（R2 验收③）；
  · ``confirmed`` 后不可改：更正走冲销收货单 + 新确认单（不原地改数）；
  · 任务按 ``origin_key = retail_receipt_note:<note_id>`` 幂等（同单重提不重复建）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from meta.core.child_task import ensure_task
from meta.core.coercion import as_int
from meta.services.retail_audit import log_retail_event
from meta.services.retail_common import (
    RetailError, now, scoped_rows, tenant_id, transaction_scope,
)
from meta.services.store_profile_service import StoreProfileService

RECEIPT_TABLE = 'receipts'
NOTE_TABLE = 'store_receipt_notes'
TASK_TABLE = 'tasks'

RECEIPT_POSTED = 'posted'
NOTE_DRAFT = 'draft'
NOTE_CONFIRMED = 'confirmed'
NOTE_DISPUTED = 'disputed'

ORIGIN_KEY_TEMPLATE = 'retail_receipt_note:%s'

VARIANCE_EPS = 1e-9


def _num(value: Any) -> float:
    if value in (None, ''):
        return 0.0
    try:
        return float(value)
    except (TypeError, ValueError):
        raise RetailError('RECEIPT_NOTE_VARIANCE_INVALID',
                          '差异必须是数字: %r' % value,
                          {'field_name': 'variance_qty'})


class StoreReceiptService:
    """门店收货确认：建单（draft）/ 确认（confirmed 或 disputed + 任务）。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读
    def get_note(self, note_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_receipt_notes WHERE id = ?',
            [note_id], NOTE_TABLE)
        return rows[0] if rows else None

    def require_note(self, note_id: Any) -> Dict[str, Any]:
        note = self.get_note(note_id)
        if note is None:
            raise RetailError('RECEIPT_NOTE_NOT_FOUND',
                              '门店收货确认不存在: %s' % note_id,
                              {'note_id': note_id})
        return note

    def find_by_receipt(self, receipt_id: Any) -> Optional[Dict[str, Any]]:
        rows = scoped_rows(
            self.ds, 'SELECT * FROM store_receipt_notes WHERE receipt_id = ?',
            [receipt_id], NOTE_TABLE)
        return rows[0] if rows else None

    def list_notes(self, store_id: Any,
                   status: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = ('SELECT * FROM store_receipt_notes WHERE store_id = ?')
        params: List[Any] = [store_id]
        if status:
            sql += ' AND status = ?'
            params.append(status)
        sql += ' ORDER BY received_at DESC, id DESC'
        return scoped_rows(self.ds, sql, params, NOTE_TABLE)

    def require_receipt(self, receipt_id: Any) -> Dict[str, Any]:
        rows = scoped_rows(
            self.ds,
            'SELECT id, receipt_no, status, deliver_to_location_id, '
            'source_doc_type, source_doc_id FROM receipts WHERE id = ?',
            [receipt_id], RECEIPT_TABLE)
        row = rows[0] if rows else None
        if row is None:
            raise RetailError('RECEIPT_NOT_FOUND',
                              '收货单不存在: %s' % receipt_id,
                              {'receipt_id': receipt_id})
        return row

    # ------------------------------------------------------------------ 写
    def create_note(self, payload: Dict[str, Any],
                    actor: Optional[str] = None) -> Dict[str, Any]:
        """建店侧确认（``draft``）：收货单已过账、归属门店、一单一确认。"""
        payload = dict(payload or {})
        receipt_id = as_int(payload.get('receipt_id'))
        store_id = as_int(payload.get('store_id'))
        received_by = as_int(payload.get('received_by_employee_id'))
        received_at = payload.get('received_at')
        for field_name, value in (
                ('receipt_id', receipt_id), ('store_id', store_id),
                ('received_by_employee_id', received_by),
                ('received_at', received_at)):
            if value in (None, ''):
                raise RetailError('RECEIPT_NOTE_REQUIRED_FIELD',
                                  '缺少必填字段: %s' % field_name,
                                  {'field_name': field_name})

        StoreProfileService(self.ds).assert_store_location(store_id)
        receipt = self.require_receipt(receipt_id)
        if as_int(receipt.get('deliver_to_location_id')) != store_id:
            raise RetailError(
                'RECEIPT_NOTE_STORE_MISMATCH',
                '收货单 %s 的目的库位 %s 与门店 %s 不一致'
                % (receipt_id, receipt.get('deliver_to_location_id'),
                   store_id),
                {'receipt_id': receipt_id, 'store_id': store_id,
                 'deliver_to_location_id': receipt.get('deliver_to_location_id')})
        if str(receipt.get('status') or '').strip() != RECEIPT_POSTED:
            raise RetailError(
                'RECEIPT_NOT_POSTED',
                '收货单 %s 状态为 %s，只有已过账收货单可做店侧确认'
                % (receipt_id, receipt.get('status')),
                {'receipt_id': receipt_id, 'status': receipt.get('status')})
        if self.find_by_receipt(receipt_id) is not None:
            raise RetailError(
                'RECEIPT_NOTE_DUPLICATE',
                '收货单 %s 已有店侧确认（一单一确认）' % receipt_id,
                {'receipt_id': receipt_id})

        values = {
            'receipt_id': receipt_id,
            'store_id': store_id,
            'received_by_employee_id': received_by,
            'received_at': received_at,
            'variance_qty': _num(payload.get('variance_qty')),
            'variance_amount': _num(payload.get('variance_amount')),
            'status': NOTE_DRAFT,
            'tenant_id': tenant_id(),
            'created_at': now(),
            'created_by': actor,
        }
        with transaction_scope(self.ds):
            note_id = self.ds.insert(NOTE_TABLE, values)
        return self.get_note(note_id) or {}

    def confirm_note(self, note_id: Any, payload: Dict[str, Any] = None,
                     actor: Optional[str] = None) -> Dict[str, Any]:
        """确认收货：差异非 0 → ``disputed`` + 差异任务；否则 ``confirmed``。"""
        payload = dict(payload or {})
        note = self.require_note(note_id)
        if str(note.get('status') or '').strip() != NOTE_DRAFT:
            raise RetailError(
                'RECEIPT_NOTE_IMMUTABLE',
                '收货确认 %s 状态为 %s，不能重复确认（更正走冲销 + 新确认单）'
                % (note_id, note.get('status')),
                {'note_id': note_id, 'status': note.get('status')})

        variance_qty = _num(payload.get('variance_qty', note.get('variance_qty')))
        variance_amount = _num(
            payload.get('variance_amount', note.get('variance_amount')))
        values: Dict[str, Any] = {
            'variance_qty': variance_qty,
            'variance_amount': variance_amount,
            'updated_by': actor,
        }
        if abs(variance_qty) > VARIANCE_EPS or abs(variance_amount) > VARIANCE_EPS:
            receipt = self.require_receipt(note.get('receipt_id'))
            with transaction_scope(self.ds):
                task_id = self._ensure_dispute_task(
                    note, receipt, variance_qty, variance_amount, actor)
                values.update({'status': NOTE_DISPUTED,
                               'dispute_task_id': task_id})
                self.ds.update(NOTE_TABLE, note['id'], values)
        else:
            values['status'] = NOTE_CONFIRMED
            with transaction_scope(self.ds):
                self.ds.update(NOTE_TABLE, note['id'], values)
        confirmed = self.get_note(note['id']) or {}
        log_retail_event(
            self.ds, object_type='store_receipt_note',
            object_id=note['id'],
            action='confirm_dispute'
            if confirmed.get('status') == NOTE_DISPUTED else 'confirm',
            actor=actor, store_id=note.get('store_id'),
            before={'status': NOTE_DRAFT},
            after={'status': confirmed.get('status'),
                   'variance_qty': variance_qty,
                   'variance_amount': variance_amount,
                   'dispute_task_id': confirmed.get('dispute_task_id')},
            reason_code=str(payload.get('reason')
                            or payload.get('reason_code') or '') or None,
            extra={'receipt_id': note.get('receipt_id')})
        return confirmed

    # ---------------------------------------------------------------- 任务
    def _ensure_dispute_task(self, note: Dict[str, Any],
                             receipt: Dict[str, Any],
                             variance_qty: float, variance_amount: float,
                             actor: Optional[str]) -> str:
        """差异任务（按 origin_key 幂等），任务事实源 = ``tasks``。"""
        origin_key = ORIGIN_KEY_TEMPLATE % note.get('id')
        receipt_label = receipt.get('receipt_no') or receipt.get('id')

        def factory() -> Dict[str, Any]:
            inputs = {
                'store_receipt_note_id': note.get('id'),
                'receipt_id': receipt.get('id'),
                'receipt_no': receipt.get('receipt_no'),
                'store_id': note.get('store_id'),
                'variance_qty': variance_qty,
                'variance_amount': variance_amount,
            }
            return {
                'title': '门店收货差异处理：收货单 %s' % receipt_label,
                'description': ('店侧实收与应收存在差异（数量 %s / 金额 %s），'
                                '需核实后走冲销或库存调整，不得改收货行'
                                % (variance_qty, variance_amount)),
                'type': 'story',
                'status': 'pending',
                'priority': 'P1',
                'executor_type': 'human',
                'assign_policy': 'claim',
                'inputs': json.dumps(inputs, ensure_ascii=False),
                'doc_ref': str(note.get('id')),
                'doc_ref_type': 'store_receipt_note',
                'doc_ref_id': str(note.get('id')),
                'created_by': actor,
                'created_at': now(),
                'tenant_id': tenant_id(),
            }

        task_id, _created = ensure_task(
            self.ds, key={'origin_key': origin_key}, factory=factory)
        if not task_id:
            raise RetailError(
                'RECEIPT_NOTE_TASK_FAILED',
                '差异任务创建失败（origin_key=%s）' % origin_key,
                {'origin_key': origin_key})
        return task_id
