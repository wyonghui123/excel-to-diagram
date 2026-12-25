# -*- coding: utf-8 -*-
"""月台预约服务（C1）：门 + 时段 + 状态机。

依据:
  - docs/specs/spec-wms-work-execution-impl-2026-11-23.md §12.5 / §12.6
  - docs/specs/spec-wms-transport-execution-c1-c6-2026-11-25.md §2

口径:
  · 本表只存计划门 / 计划时段 / 状态；实际车牌 / 封条 / 司机 / 门唯一权威在
    `transport_handovers.actual_*`（SOT-E19 / SOT-E28），本服务不复制实际值。
  · 状态机：requested → confirmed → checked_in → completed；
    requested / confirmed / checked_in → cancelled；只经本服务迁移。
  · 改窗 / 改门通过 updated_at + audit_aspect 留痕，不另建事件表。
"""
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.meta_repository import MetaRepository
from meta.core.document_lifecycle import ConfirmationSpec, DocumentLifecycleService
from meta.core.asset_rule_codes import (
    RULES, TM_APPOINTMENT_DUPLICATE, TM_APPOINTMENT_STATE_INVALID,
    TM_APPOINTMENT_TIME_INVALID, TM_APPOINTMENT_WINDOW_CONFLICT,
)
from meta.core.asset_rule_params import (
    PARAM_TM_APPOINTMENT_CONFLICT_MODE,
    PARAM_TM_APPOINTMENT_WINDOW_MINUTES, typed_default,
)
from meta.core.parameter_reader import read_parameter
from meta.core.rule_mode import read_mode
from meta.core.rule_trace import trace_code, trace_error
from meta.core.state_machine_loader import get_state_machine
from meta.services.transport_dims import dims_for_shipment
from meta.core.guard_support import is_blank as _blank
from meta.core.coercion import as_int
from meta.core.tenant_sql_guard import tenant_scoped_execute, tenant_scoped_query

logger = logging.getLogger(__name__)

TABLE = 'transport_appointments'
TRACE_OBJECT_TYPE = 'transport_appointment'
HANDOVER_TYPES = ('load', 'unload', 'return')

#: 迁移边唯一真源 = meta/schemas/transport_appointment.yaml（rules: state_transition）
def _load_transitions() -> Dict[str, tuple]:
    machine = get_state_machine('transport_appointment', 'status')
    if machine is None:
        return {}
    mapping: Dict[str, tuple] = {}
    for rule in machine.rules:
        raw_action = getattr(rule, 'action', '') or getattr(rule, 'action_ref', '')
        action = str(raw_action or '').replace('.', ':')
        action = action.rsplit(':', 1)[-1]
        if not action:
            continue
        mapping[action] = (tuple(getattr(rule, 'from_states', ()) or ()),
                           str(getattr(rule, 'to_state', '') or ''))
    return mapping

APPOINTMENT_NOT_FOUND = 'APPOINTMENT_NOT_FOUND'
APPOINTMENT_FIELD_REQUIRED = 'APPOINTMENT_FIELD_REQUIRED'
APPOINTMENT_HANDOVER_TYPE_INVALID = 'APPOINTMENT_HANDOVER_TYPE_INVALID'
APPOINTMENT_CANCEL_REASON_REQUIRED = 'APPOINTMENT_CANCEL_REASON_REQUIRED'
# 已入册规则码（asset_rule_codes.RULES）；旧常量名保留以兼容调用方
APPOINTMENT_STATUS_INVALID = TM_APPOINTMENT_STATE_INVALID
APPOINTMENT_NO_DUPLICATE = TM_APPOINTMENT_DUPLICATE
APPOINTMENT_TIME_INVALID = TM_APPOINTMENT_TIME_INVALID


def _to_int(value: Any) -> int:
    return as_int(value, default=0)


def _mode_for(ds: Any, dims: Dict[str, Any]) -> str:
    """读预约冲突判定模式；非法取值按 off 处理（统一走 rule_mode）。"""
    return read_mode(ds, PARAM_TM_APPOINTMENT_CONFLICT_MODE, dims=dims)


def _parse_dt(value: Any) -> Optional[datetime]:
    if _blank(value):
        return None
    text = str(value).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M',
                '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _overlaps(row_start: Any, row_end: Any, start: Any, end: Any,
              window_minutes: int) -> bool:
    """时段重叠判定；空结束时间视为单点，前后放宽 window_minutes 分钟。"""
    first_start = _parse_dt(row_start)
    second_start = _parse_dt(start)
    if first_start is None or second_start is None:
        return False
    first_end = _parse_dt(row_end) or first_start
    second_end = _parse_dt(end) or second_start
    delta = timedelta(minutes=max(int(window_minutes or 0), 0))
    return (second_start + delta <= first_end - delta
            and first_start + delta <= second_end - delta)


def _trace_error(ds: Any, trace_id: str, error: 'AppointmentError') -> None:
    """block 轨迹补写：只对已入册规则码留痕（统一走 core.rule_trace.trace_error）。"""
    trace_error(ds, error=error, trace_id=trace_id,
                object_type=TRACE_OBJECT_TYPE,
                object_id_key='appointment_id')


class AppointmentError(ValueError):
    """月台预约域业务错误；`code` 为稳定错误码。"""

    def __init__(self, code: str, message: str,
                 details: Optional[Dict[str, Any]] = None):
        super().__init__('[%s] %s' % (code, message))
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {'code': self.code, 'message': self.message,
                'details': self.details, 'success': False}


class TransportAppointmentService:
    """月台预约的创建、确认与状态迁移。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------
    # 写
    # ------------------------------------------------------------------
    def create(self, payload: Dict[str, Any],
               actor: Optional[str] = None) -> Dict[str, Any]:
        trace_id = uuid.uuid4().hex
        try:
            return self._create(payload, actor, trace_id)
        except AppointmentError as error:
            _trace_error(self.ds, trace_id, error)
            raise

    def _create(self, payload: Dict[str, Any], actor: Optional[str],
                trace_id: str) -> Dict[str, Any]:
        data = dict(payload or {})
        for field in ('appointment_no', 'doc_ref_type', 'doc_ref_id',
                      'handover_type', 'scheduled_start_at', 'org_id'):
            if _blank(data.get(field)):
                raise AppointmentError(
                    APPOINTMENT_FIELD_REQUIRED, '预约缺少必填字段 %s' % field,
                    {'field': field})
        handover_type = str(data.get('handover_type'))
        if handover_type not in HANDOVER_TYPES:
            raise AppointmentError(
                APPOINTMENT_HANDOVER_TYPE_INVALID,
                '交接类型不在枚举内',
                {'handover_type': handover_type,
                 'allowed': list(HANDOVER_TYPES)})
        start_at = str(data.get('scheduled_start_at'))
        end_at = data.get('scheduled_end_at')
        if not _blank(end_at) and str(end_at) < start_at:
            raise AppointmentError(
                APPOINTMENT_TIME_INVALID, '计划结束早于计划开始',
                {'scheduled_start_at': start_at,
                 'scheduled_end_at': end_at})
        if tenant_scoped_query(self.ds, 'SELECT id FROM %s WHERE appointment_no = ?' % TABLE,
                         [data.get('appointment_no')]):
            raise AppointmentError(
                APPOINTMENT_NO_DUPLICATE, '预约号已存在',
                {'appointment_no': data.get('appointment_no')})
        self._guard_window(
            dock_resource_id=data.get('dock_resource_id'),
            start_at=start_at, end_at=end_at, org_id=data.get('org_id'),
            trace_id=trace_id,
            inputs={'appointment_no': data.get('appointment_no')})

        now = MetaRepository.now()
        with self.ds.transaction():
            cursor = tenant_scoped_execute(self.ds, 
                'INSERT INTO %s (appointment_no, doc_ref_type, doc_ref_id, '
                'handover_type, dock_resource_id, scheduled_start_at, '
                'scheduled_end_at, status, org_id, note, created_by, '
                'created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'requested', ?, ?, ?, ?, ?)"
                % TABLE,
                [_trim(data.get('appointment_no')),
                 _trim(data.get('doc_ref_type')),
                 _to_int(data.get('doc_ref_id')), handover_type,
                 _to_int(data.get('dock_resource_id')) or None, start_at,
                 end_at or None, _to_int(data.get('org_id')),
                 data.get('note'), actor, now, now])
            appointment_id = cursor.lastrowid
        return self.get(appointment_id)

    def confirm(self, appointment_id: Any,
                actor: Optional[str] = None) -> Dict[str, Any]:
        trace_id = uuid.uuid4().hex
        allowed, target = _load_transitions().get('confirm', ((), ''))
        state: Dict[str, Any] = {}

        def load() -> Dict[str, Any]:
            row = self.get(appointment_id)
            state['row'] = row
            return row

        def apply_status(row: Dict[str, Any], context: Any) -> None:
            columns = {'status': target, 'updated_at': MetaRepository.now()}
            assignments = ', '.join('%s = ?' % name for name in columns)
            with self.ds.transaction():
                tenant_scoped_execute(self.ds,
                    'UPDATE %s SET %s WHERE id = ?' % (TABLE, assignments),
                    list(columns.values()) + [_to_int(row.get('id'))])

        def state_error(_message: str, current: str) -> AppointmentError:
            row = state.get('row') or {}
            return AppointmentError(
                APPOINTMENT_STATUS_INVALID,
                '预约 %s 处于 %s，不能执行 confirm' % (
                    row.get('appointment_no'), current),
                {'appointment_id': row.get('id'), 'status': current,
                 'action': 'confirm', 'allowed': list(allowed),
                 'target': target})

        try:
            DocumentLifecycleService(self.ds).run_confirmation(
                ConfirmationSpec(
                    record_id=appointment_id,
                    to_status=target,
                    load=load,
                    from_status=tuple(allowed),
                    apply_status=apply_status,
                    action='confirm',
                    error=state_error))
        except AppointmentError as error:
            _trace_error(self.ds, trace_id, error)
            raise
        return self.get(appointment_id)

    def check_in(self, appointment_id: Any,
                 payload: Optional[Dict[str, Any]] = None,
                 actor: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        updates = {'checked_in_at': data.get('checked_in_at') or MetaRepository.now()}
        return self._apply(appointment_id, 'check_in', updates, actor)

    def complete(self, appointment_id: Any,
                 actor: Optional[str] = None) -> Dict[str, Any]:
        return self._apply(appointment_id, 'complete',
                           {'completed_at': MetaRepository.now()}, actor)

    def cancel(self, appointment_id: Any, reason: Any,
               actor: Optional[str] = None) -> Dict[str, Any]:
        if _blank(reason):
            raise AppointmentError(
                APPOINTMENT_CANCEL_REASON_REQUIRED, '取消预约必须填写原因',
                {'appointment_id': appointment_id})
        return self._apply(appointment_id, 'cancel',
                           {'cancelled_reason': str(reason)}, actor)

    def reschedule(self, appointment_id: Any, scheduled_start_at: Any,
                   scheduled_end_at: Any = None,
                   actor: Optional[str] = None) -> Dict[str, Any]:
        trace_id = uuid.uuid4().hex
        try:
            return self._reschedule(appointment_id, scheduled_start_at,
                                    scheduled_end_at, actor, trace_id)
        except AppointmentError as error:
            _trace_error(self.ds, trace_id, error)
            raise

    def _reschedule(self, appointment_id: Any, scheduled_start_at: Any,
                    scheduled_end_at: Any, actor: Optional[str],
                    trace_id: str) -> Dict[str, Any]:
        row = self.get(appointment_id)
        self._assert_editable(row, 'reschedule')
        if _blank(scheduled_start_at):
            raise AppointmentError(
                APPOINTMENT_FIELD_REQUIRED, '改窗必须提供计划开始',
                {'field': 'scheduled_start_at'})
        if not _blank(scheduled_end_at) \
                and str(scheduled_end_at) < str(scheduled_start_at):
            raise AppointmentError(
                APPOINTMENT_TIME_INVALID, '计划结束早于计划开始',
                {'appointment_id': row.get('id'),
                 'scheduled_start_at': scheduled_start_at,
                 'scheduled_end_at': scheduled_end_at})
        with self.ds.transaction():
            self._guard_window(
                dock_resource_id=row.get('dock_resource_id'),
                start_at=scheduled_start_at, end_at=scheduled_end_at,
                org_id=row.get('org_id'), trace_id=trace_id,
                exclude_id=row.get('id'),
                inputs={'appointment_id': row.get('id')})
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET scheduled_start_at = ?, scheduled_end_at = ?, '
                'updated_at = ? WHERE id = ?' % TABLE,
                [str(scheduled_start_at),
                 scheduled_end_at or None, MetaRepository.now(), _to_int(row.get('id'))])
        return self.get(appointment_id)

    def change_dock(self, appointment_id: Any, dock_resource_id: Any,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        trace_id = uuid.uuid4().hex
        try:
            return self._change_dock(appointment_id, dock_resource_id,
                                     actor, trace_id)
        except AppointmentError as error:
            _trace_error(self.ds, trace_id, error)
            raise

    def _change_dock(self, appointment_id: Any, dock_resource_id: Any,
                     actor: Optional[str], trace_id: str) -> Dict[str, Any]:
        row = self.get(appointment_id)
        self._assert_editable(row, 'change_dock')
        with self.ds.transaction():
            self._guard_window(
                dock_resource_id=dock_resource_id,
                start_at=row.get('scheduled_start_at'),
                end_at=row.get('scheduled_end_at'),
                org_id=row.get('org_id'), trace_id=trace_id,
                exclude_id=row.get('id'),
                inputs={'appointment_id': row.get('id')})
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET dock_resource_id = ?, updated_at = ? '
                'WHERE id = ?' % TABLE,
                [_to_int(dock_resource_id) or None, MetaRepository.now(),
                 _to_int(row.get('id'))])
        return self.get(appointment_id)

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------
    def get(self, appointment_id: Any) -> Dict[str, Any]:
        rows = tenant_scoped_query(self.ds, 'SELECT * FROM %s WHERE id = ?' % TABLE,
                             [_to_int(appointment_id)])
        if not rows:
            raise AppointmentError(
                APPOINTMENT_NOT_FOUND, '月台预约不存在',
                {'appointment_id': appointment_id})
        return rows[0]

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------
    def _apply(self, appointment_id: Any, action: str,
               updates: Dict[str, Any], actor: Optional[str]) -> Dict[str, Any]:
        trace_id = uuid.uuid4().hex
        try:
            return self._apply_inner(appointment_id, action, updates, actor)
        except AppointmentError as error:
            _trace_error(self.ds, trace_id, error)
            raise

    def _apply_inner(self, appointment_id: Any, action: str,
                     updates: Dict[str, Any],
                     actor: Optional[str]) -> Dict[str, Any]:
        row = self.get(appointment_id)
        allowed, target = _load_transitions().get(action, ((), ''))
        current = str(row.get('status') or '')
        if current not in allowed:
            raise AppointmentError(
                APPOINTMENT_STATUS_INVALID,
                '预约 %s 处于 %s，不能执行 %s' % (
                    row.get('appointment_no'), current, action),
                {'appointment_id': row.get('id'), 'status': current,
                 'action': action, 'allowed': list(allowed),
                 'target': target})
        columns = dict(updates)
        columns['status'] = target
        columns['updated_at'] = MetaRepository.now()
        assignments = ', '.join('%s = ?' % name for name in columns)
        with self.ds.transaction():
            tenant_scoped_execute(self.ds, 
                'UPDATE %s SET %s WHERE id = ?' % (TABLE, assignments),
                list(columns.values()) + [_to_int(row.get('id'))])
        return self.get(row.get('id'))

    def _guard_window(self, *, dock_resource_id: Any, start_at: Any,
                      end_at: Any, org_id: Any, trace_id: str,
                      exclude_id: Any = None,
                      inputs: Optional[Dict[str, Any]] = None) -> None:
        """G2 预约时段冲突：off/warn/block 三档；off 时零查询零留痕。"""
        dims = {'org_id': _to_int(org_id)} if _to_int(org_id) else {}
        mode = _mode_for(self.ds, dims)
        if mode == 'off':
            return
        conflict_ids = self._conflict_ids(
            dock_resource_id=dock_resource_id, start_at=start_at,
            end_at=end_at, dims=dims, exclude_id=exclude_id)
        if not conflict_ids:
            return
        payload = dict(inputs or {})
        payload.update({
            'dock_resource_id': _to_int(dock_resource_id) or None,
            'scheduled_start_at': start_at,
            'scheduled_end_at': end_at,
            'conflict_appointment_ids': conflict_ids,
        })
        if mode == 'block':
            raise AppointmentError(
                TM_APPOINTMENT_WINDOW_CONFLICT,
                RULES[TM_APPOINTMENT_WINDOW_CONFLICT]['message'],
                dict(payload,
                     parameter_code=PARAM_TM_APPOINTMENT_CONFLICT_MODE,
                     parameter_value=mode))
        trace_code(self.ds, code=TM_APPOINTMENT_WINDOW_CONFLICT,
                   trace_id=trace_id, object_type=TRACE_OBJECT_TYPE,
                   object_id=payload.get('appointment_id'),
                   parameter_code=PARAM_TM_APPOINTMENT_CONFLICT_MODE,
                   parameter_value=mode, inputs=payload)

    def _conflict_ids(self, *, dock_resource_id: Any, start_at: Any,
                      end_at: Any, dims: Dict[str, Any],
                      exclude_id: Any = None) -> List[Any]:
        """同门同时段重叠预约（状态 pending/confirmed/checked_in）。"""
        dock_id = _to_int(dock_resource_id)
        if not dock_id:
            return []
        window_minutes = _to_int(read_parameter(
            self.ds, PARAM_TM_APPOINTMENT_WINDOW_MINUTES,
            typed_default(PARAM_TM_APPOINTMENT_WINDOW_MINUTES), dims=dims))
        sql = ('SELECT id, scheduled_start_at, scheduled_end_at FROM %s '
               "WHERE dock_resource_id = ? AND status IN "
               "('requested', 'confirmed', 'checked_in')" % TABLE)
        params = [dock_id]
        if exclude_id is not None:
            sql += ' AND id <> ?'
            params.append(_to_int(exclude_id))
        rows = tenant_scoped_query(self.ds, sql, params)
        return [row.get('id') for row in rows
                if _overlaps(row.get('scheduled_start_at'),
                             row.get('scheduled_end_at'),
                             start_at, end_at, window_minutes)]

    @staticmethod
    def _assert_editable(row: Dict[str, Any], action: str) -> None:
        current = str(row.get('status') or '')
        if current not in ('requested', 'confirmed'):
            raise AppointmentError(
                APPOINTMENT_STATUS_INVALID,
                '预约 %s 处于 %s，不能执行 %s' % (
                    row.get('appointment_no'), current, action),
                {'appointment_id': row.get('id'), 'status': current,
                 'action': action,
                 'allowed': ['requested', 'confirmed']})


def _trim(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value
