# -*- coding: utf-8 -*-
"""delivery_change_service.py

T17 交付域变更窗口（spec §2.7.15.3 G6 / §2.7.21.8 D / U8）。

三阶段门禁（谓词实时取自交付单 / 箱，不新增 cutoff 列，D4 去双源）：
  A `editable`           未出面单（tracking_no 为空）→ 直接改地址，重新校验收货/税/运费；
  B `void_and_rebuild`   已出面单未交接（tracking_no 有值且 shipped_at 为空）
                         → 先作废源箱（hu_status=void + voided_at），旧面单号留痕到
                           change_requests.external_ref_no，再按新地址重建；
  C `intercept_only`     已交接（任一箱 shipped_at 非空或交付单已 shipped）
                         → 只允许 intercept / reroute，写 external_status，禁止本地改地址/数量。

已发货行禁改：交付行 shipped_qty > 0 时，变更明细中的数量字段一律拒绝（G6）。
"""
from __future__ import annotations

from datetime import datetime

from meta.core.date_windows import is_within
from typing import Any, Dict, Iterable, List, Optional
from meta.core.coercion import now_str

DELIVERY_TABLE = 'deliveries'
DELIVERY_LINE_TABLE = 'delivery_lines'
HU_TABLE = 'handling_units'
CR_TABLE = 'change_requests'
CRL_TABLE = 'change_request_lines'

STAGE_EDITABLE = 'editable'
STAGE_VOID_AND_REBUILD = 'void_and_rebuild'
STAGE_INTERCEPT_ONLY = 'intercept_only'

REASON_REROUTE = 'reroute'
REASON_INTERCEPT = 'intercept'
REASON_RETURN_TO_SENDER = 'return_to_sender'
REASON_CODES = (REASON_REROUTE, REASON_INTERCEPT, REASON_RETURN_TO_SENDER)

# C 阶段承运商能力校验（T27）：intercept / redirect 各查一行有效配置
CARRIER_CAPABILITY_TABLE = 'carrier_capability'
CAPABILITY_INTERCEPT = 'intercept'
CAPABILITY_REDIRECT = 'redirect'
CAPABILITY_BY_REASON = {
    REASON_INTERCEPT: CAPABILITY_INTERCEPT,
    REASON_REROUTE: CAPABILITY_REDIRECT,
}
# 成功回执才计费：accepted 只代表承运商受理，完成才算拦截成功
SUCCESS_CARRIER_STATUSES = frozenset({'completed', 'succeeded', 'success'})

# 地址 / 履约窗口字段：C 阶段本地禁改
ADDRESS_FIELDS = frozenset({
    'to_party_id', 'to_location_id', 'to_address_text',
    'delivery_slot_id', 'planned_date', 'carrier_name',
})
# 数量字段：B / C 阶段本地禁改（已出面单即锁量）
QTY_FIELDS = frozenset({
    'planned_qty', 'shipped_qty', 'arrived_qty', 'posted_qty',
    'rejected_qty', 'qty',
})
# C 阶段所有本地字段禁改（地址 + 数量 + 面单标识）
LOCAL_LOCKED_FIELDS = ADDRESS_FIELDS | QTY_FIELDS | frozenset({
    'tracking_no', 'waybill_no',
})

# 交付单一旦进入以下状态，视为已交接承运商（U8-C）
SHIPPED_DELIVERY_STATUSES = frozenset({
    'shipped', 'arrived', 'posted', 'closed', 'reversed', 'cancelled',
})


class DeliveryChangeError(ValueError):
    """交付变更窗口校验失败（由 change_request 层转成 ChangeRequestError）。"""

    def __init__(self, code: str, message: str,
                 field_name: str = '', stage: str = ''):
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_name = field_name
        self.stage = stage


def _text(value: Any) -> str:
    return str(value or '').strip()


def _fields_of(lines: Iterable[Dict[str, Any]],
               want_line: bool) -> List[Dict[str, Any]]:
    """按 line_key 是否为空拆分头字段 / 行字段变更明细。"""
    result = []
    for line in lines or ():
        line_key = line.get('line_key')
        is_line = line_key not in (None, '')
        if is_line == want_line:
            result.append(line)
    return result


class DeliveryChangeService:
    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 阶段判定
    def _header(self, delivery_id: Any) -> Dict[str, Any]:
        try:
            header = self.ds.find_by_id(DELIVERY_TABLE, delivery_id)
        except Exception:  # noqa: BLE001 - 表不存在按单据不存在处理
            header = None
        if not header:
            raise DeliveryChangeError(
                'DELIVERY_NOT_FOUND', '交付单不存在: %s' % (delivery_id,))
        return header

    def _hus(self, delivery_id: Any) -> List[Dict[str, Any]]:
        try:
            return self.ds.find(HU_TABLE, {'delivery_id': delivery_id}) or []
        except Exception:  # noqa: BLE001 - 旧库无箱表时按无箱处理
            return []

    def classify_stage(self, delivery_id: Any) -> Dict[str, Any]:
        """U8 三阶段判定：A 未出面单 / B 已出面单未交接 / C 已交接。"""
        header = self._header(delivery_id)
        hus = self._hus(delivery_id)
        status = _text(header.get('status'))
        shipped_hu = any(_text(hu.get('shipped_at')) for hu in hus)
        has_label = bool(_text(header.get('tracking_no'))) or any(
            _text(hu.get('tracking_no')) for hu in hus)
        if status in SHIPPED_DELIVERY_STATUSES or _text(
                header.get('shipped_at')) or shipped_hu:
            stage = STAGE_INTERCEPT_ONLY
            predicate = 'shipped_at/status=%s' % (status or '-')
        elif has_label:
            stage = STAGE_VOID_AND_REBUILD
            predicate = 'tracking_no'
        else:
            stage = STAGE_EDITABLE
            predicate = 'no_label'
        return {
            'delivery_id': header.get('id'),
            'stage': stage,
            'predicate': predicate,
            'status': status,
            'header': header,
            'handling_units': hus,
        }

    # ------------------------------------------------------------------ 变更校验
    def _validate_line_changes(self, info: Dict[str, Any],
                               line_rows: Iterable[Dict[str, Any]]) -> None:
        stage = info['stage']
        for line in line_rows:
            field_name = _text(line.get('field_name'))
            line_key = line.get('line_key')
            if not field_name or line_key in (None, ''):
                continue
            if stage == STAGE_INTERCEPT_ONLY and field_name in LOCAL_LOCKED_FIELDS:
                raise DeliveryChangeError(
                    'DELIVERY_SHIPPED_LOCKED',
                    '已交接承运商，禁止本地修改行字段 %s' % field_name,
                    field_name=field_name, stage=stage)
            if field_name not in QTY_FIELDS:
                continue
            try:
                line_row = self.ds.find_by_id(DELIVERY_LINE_TABLE, line_key)
            except Exception:  # noqa: BLE001
                line_row = None
            if not line_row:
                raise DeliveryChangeError(
                    'INVALID_LINE_KEY',
                    '变更行 %s 不存在' % (line_key,),
                    field_name=field_name, stage=stage)
            if str(line_row.get('delivery_id')) != str(info['delivery_id']):
                raise DeliveryChangeError(
                    'INVALID_LINE_KEY',
                    '变更行 %s 不属于交付单 %s' % (line_key, info['delivery_id']),
                    field_name=field_name, stage=stage)
            try:
                shipped_qty = float(line_row.get('shipped_qty') or 0)
            except (TypeError, ValueError):
                shipped_qty = 0.0
            if shipped_qty > 0:
                raise DeliveryChangeError(
                    'DELIVERY_LINE_SHIPPED_LOCKED',
                    '交付行 %s 已发货（shipped_qty=%s），禁止修改数量' % (
                        line_key, shipped_qty),
                    field_name=field_name, stage=stage)

    def validate_request(self, delivery_id: Any, reason_code: Any,
                         changed_fields: Iterable[str] = (),
                         line_rows: Iterable[Dict[str, Any]] = ()) -> Dict[str, Any]:
        """按当前阶段校验变更指令与字段，返回判定摘要（不写库）。"""
        reason = _text(reason_code)
        if reason not in REASON_CODES:
            raise DeliveryChangeError(
                'INVALID_REASON_CODE',
                '不支持的变更指令: %s（允许: %s）' % (
                    reason or '(空)', ', '.join(REASON_CODES)),
                field_name='reason_code')
        info = self.classify_stage(delivery_id)
        stage = info['stage']
        fields = {str(field) for field in (changed_fields or ()) if field}
        carrier_capability = None
        if stage == STAGE_INTERCEPT_ONLY:
            if reason not in (REASON_INTERCEPT, REASON_REROUTE):
                raise DeliveryChangeError(
                    'CHANGE_WINDOW_CLOSED',
                    '已交接承运商，仅支持 intercept / reroute',
                    stage=stage)
            locked = fields & LOCAL_LOCKED_FIELDS
            if locked:
                field_name = sorted(locked)[0]
                raise DeliveryChangeError(
                    'DELIVERY_SHIPPED_LOCKED',
                    '已交接承运商，禁止本地修改 %s；请改由承运商回执 external_status' % (
                        ', '.join(sorted(locked))),
                    field_name=field_name, stage=stage)
            # T27：拦截/改派属于承运商能力，必须命中有效配置；缺配置显式失败（不兜底）
            carrier_capability = self._require_carrier_capability(
                info['header'], reason, stage)
        elif stage == STAGE_VOID_AND_REBUILD:
            qty_locked = fields & QTY_FIELDS
            if qty_locked:
                field_name = sorted(qty_locked)[0]
                raise DeliveryChangeError(
                    'DELIVERY_QTY_LOCKED',
                    '已打印面单，禁止修改数量 %s；请先作废面单后重建' % (
                        ', '.join(sorted(qty_locked))),
                    field_name=field_name, stage=stage)
        self._validate_line_changes(info, line_rows)
        return {
            'stage': stage,
            'predicate': info['predicate'],
            'reason_code': reason,
            'changed_fields': sorted(fields),
            'carrier_capability': carrier_capability,
        }

    def _require_carrier_capability(self, header: Dict[str, Any], reason: str,
                                    stage: str) -> Dict[str, Any]:
        """命中「承运商 × 服务等级 × 能力」的有效配置；缺配置即不可拦截。

        `effective_from` / `effective_to` 为闭区间（date_windows 统一实现）；
        `effective_to` 为空表示长期有效。优先按 carrier_id 命中，未命中回退当前
        carrier_name 且 carrier_id 为空的旧行（迁移前数据），再按名称解析。
        """
        capability = CAPABILITY_BY_REASON[reason]
        carrier_name = _text(header.get('carrier_name'))
        carrier_id = header.get('carrier_id')
        if not carrier_name and not carrier_id:
            raise DeliveryChangeError(
                'CARRIER_NOT_ASSIGNED',
                '已交接承运商但交付单未登记承运商名称，无法执行 %s' % reason,
                field_name='carrier_name', stage=stage)
        service_level = _text(header.get('service_level')) or 'standard'
        if carrier_id in (None, ''):
            try:
                from meta.services.transport_masterdata_service import (
                    TransportMasterdataService)
                resolved = TransportMasterdataService(self.ds).resolve_carrier(
                    carrier_name=carrier_name) if carrier_name else None
                carrier_id = resolved.get('id') if resolved else None
            except Exception:  # noqa: BLE001 - 旧库无 carriers 表时按未命中处理
                carrier_id = None

        rows: list = []
        legacy_rows: list = []
        if carrier_id not in (None, ''):
            try:
                rows = self.ds.find(CARRIER_CAPABILITY_TABLE, {
                    'carrier_id': carrier_id,
                    'service_level': service_level,
                    'capability': capability,
                    'status': 'active',
                }) or []
            except Exception:  # noqa: BLE001 - 旧库无 carrier_id 列时回退名称
                rows = []
            if carrier_name:
                try:
                    legacy_rows = [
                        row for row in (self.ds.find(
                            CARRIER_CAPABILITY_TABLE, {
                                'carrier_name': carrier_name,
                                'service_level': service_level,
                                'capability': capability,
                                'status': 'active',
                            }) or [])
                        if row.get('carrier_id') in (None, '')
                    ]
                except Exception:  # noqa: BLE001
                    legacy_rows = []
        elif carrier_name:
            try:
                rows = self.ds.find(CARRIER_CAPABILITY_TABLE, {
                    'carrier_name': carrier_name,
                    'service_level': service_level,
                    'capability': capability,
                    'status': 'active',
                }) or []
            except Exception:  # noqa: BLE001 - 旧库无能力表时按缺配置处理
                rows = []

        today = datetime.now().strftime('%Y-%m-%d')
        for row in list(rows) + list(legacy_rows):
            if not is_within(today, row.get('effective_from'),
                             row.get('effective_to'), end_inclusive=True):
                continue
            return {
                'id': row.get('id'),
                'carrier_id': row.get('carrier_id') or carrier_id,
                'carrier_name': carrier_name,
                'service_level': service_level,
                'capability': capability,
            }
        raise DeliveryChangeError(
            'CARRIER_CAPABILITY_MISSING',
            '承运商 %s（服务等级 %s）未配置有效的 %s 能力，不能执行 %s' % (
                carrier_name or carrier_id, service_level, capability, reason),
            field_name='carrier_name' if carrier_name else 'carrier_id',
            stage=stage)

    def validate_submission(self, cr_row: Dict[str, Any],
                            lines: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
        """change_request 提交钩子入口：校验 delivery 目标的三阶段门禁。"""
        lines = list(lines or ())
        header_lines = _fields_of(lines, want_line=False)
        line_rows = _fields_of(lines, want_line=True)
        header_fields = [_text(line.get('field_name')) for line in header_lines]
        return self.validate_request(
            cr_row.get('target_object_id'), cr_row.get('reason_code'),
            changed_fields=header_fields, line_rows=line_rows)

    # ------------------------------------------------------------------ 头字段落库
    def apply_fields(self, delivery_id: Any, changes: Dict[str, Any],
                     moment: Optional[str] = None) -> None:
        """A/B 阶段头字段落库并递增 revision_no（交付域统一写 deliveries）。"""
        updates = dict(changes or {})
        if not updates:
            return
        try:
            header = self.ds.find_by_id(DELIVERY_TABLE, delivery_id) or {}
        except Exception:  # noqa: BLE001
            header = {}
        if 'revision_no' in header:
            updates['revision_no'] = int(header.get('revision_no') or 0) + 1
        if moment:
            updates['updated_at'] = moment
        self.ds.update(DELIVERY_TABLE, delivery_id, updates)

    # ------------------------------------------------------------------ 面单作废
    def void_labels(self, delivery_id: Any, change_request_id: Any = None,
                    reason_code: Any = REASON_REROUTE) -> Dict[str, Any]:
        """B 阶段作废源箱面单并留痕（U8-B）；返回重建标记。

        仅作废「有面单号且未交接」的箱；已交接直接拒绝（须走承运商拦截）。
        """
        info = self.classify_stage(delivery_id)
        stage = info['stage']
        if stage == STAGE_INTERCEPT_ONLY:
            raise DeliveryChangeError(
                'CHANGE_WINDOW_CLOSED',
                '已交接承运商，不能本地作废面单；请走 intercept / reroute',
                stage=stage)
        if stage == STAGE_EDITABLE:
            return {
                'stage': stage, 'voided_hu_ids': [], 'old_tracking_nos': [],
                'external_ref_no': None, 'rebuild_required': False,
            }

        now = now_str()
        old_tracking: List[str] = []
        voided_hu_ids: List[Any] = []
        for hu in info['handling_units']:
            tracking_no = _text(hu.get('tracking_no'))
            if not tracking_no:
                continue
            if _text(hu.get('shipped_at')):
                raise DeliveryChangeError(
                    'CHANGE_WINDOW_CLOSED',
                    '箱 %s 已交接承运商，不能作废' % (hu.get('id'),),
                    stage=stage)
            if _text(hu.get('status')) in ('void',):
                continue
            self.ds.update(HU_TABLE, hu.get('id'), {
                'status': 'void',
                'voided_at': now,
                'updated_at': now,
            })
            voided_hu_ids.append(hu.get('id'))
            old_tracking.append(tracking_no)

        header_tracking = _text(info['header'].get('tracking_no'))
        if header_tracking:
            old_tracking.append(header_tracking)
            self.ds.update(DELIVERY_TABLE, delivery_id, {
                'tracking_no': None,
                'updated_at': now,
            })

        old_tracking = sorted(set(old_tracking))
        external_ref_no = ','.join(old_tracking) if old_tracking else None
        if change_request_id not in (None, ''):
            updates: Dict[str, Any] = {'external_status': 'label_voided'}
            if external_ref_no:
                updates['external_ref_no'] = external_ref_no
            self.ds.update(CR_TABLE, change_request_id, updates)
        return {
            'stage': stage,
            'voided_hu_ids': voided_hu_ids,
            'old_tracking_nos': old_tracking,
            'external_ref_no': external_ref_no,
            'rebuild_required': bool(old_tracking),
        }

    def record_carrier_result(self, change_request_id: Any,
                              external_ref_no: Optional[str] = None,
                              external_status: Optional[str] = None,
                              fee_amount: Optional[float] = None,
                              currency: Optional[str] = None) -> Dict[str, Any]:
        """承运商回执（C 阶段唯一可写的本地落点）。

        T27 计费口径：只有 `completed` 一类成功回执才 `billed=True`；
        `accepted` / `rejected` / `expired` 等失败或中间态一律不计费（fee_amount=0）。
        """
        updates: Dict[str, Any] = {}
        if external_ref_no is not None:
            updates['external_ref_no'] = external_ref_no
        if external_status is not None:
            updates['external_status'] = external_status
        if updates:
            self.ds.update(CR_TABLE, change_request_id, updates)

        status = _text(external_status)
        if not status:
            try:
                row = self.ds.find_by_id(CR_TABLE, change_request_id) or {}
            except Exception:  # noqa: BLE001
                row = {}
            status = _text(row.get('external_status'))
        billed = status in SUCCESS_CARRIER_STATUSES
        result = dict(updates)
        result['billed'] = billed
        if fee_amount is not None:
            result['fee_amount'] = float(fee_amount) if billed else 0.0
            if currency:
                result['currency'] = currency
        return result


# ---------------------------------------------------------------------- 模块入口
def validate_submission(ds, cr_row: Dict[str, Any],
                        lines: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    return DeliveryChangeService(ds).validate_submission(cr_row, lines)


def before_change_apply(ds, cr_row: Dict[str, Any]) -> Dict[str, Any]:
    """change_request 生效前复核（提交后可能已交接）并在 B 阶段作废面单。"""
    target_type = _text(cr_row.get('target_object_type'))
    if target_type != 'delivery':
        return {}
    service = DeliveryChangeService(ds)
    lines = []
    try:
        lines = ds.find(CRL_TABLE, {'change_request_id': cr_row.get('id')}) or []
    except Exception:  # noqa: BLE001 - 无明细表时按空明细处理
        lines = []
    summary = service.validate_submission(cr_row, lines)
    result: Dict[str, Any] = {'stage': summary['stage']}
    if summary['stage'] == STAGE_VOID_AND_REBUILD and summary['reason_code'] == REASON_REROUTE:
        result.update(service.void_labels(
            cr_row.get('target_object_id'),
            change_request_id=cr_row.get('id'),
            reason_code=summary['reason_code']))
    return result