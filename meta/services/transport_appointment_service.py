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
from datetime import datetime
from typing import Any, Dict, Optional

TABLE = 'transport_appointments'
HANDOVER_TYPES = ('load', 'unload', 'return')

#: action -> (允许的来源状态, 目标状态)
TRANSITIONS = {
    'confirm': (('requested',), 'confirmed'),
    'check_in': (('confirmed',), 'checked_in'),
    'complete': (('checked_in',), 'completed'),
    'cancel': (('requested', 'confirmed', 'checked_in'), 'cancelled'),
}

APPOINTMENT_NOT_FOUND = 'APPOINTMENT_NOT_FOUND'
APPOINTMENT_STATUS_INVALID = 'APPOINTMENT_STATUS_INVALID'
APPOINTMENT_NO_DUPLICATE = 'APPOINTMENT_NO_DUPLICATE'
APPOINTMENT_FIELD_REQUIRED = 'APPOINTMENT_FIELD_REQUIRED'
APPOINTMENT_HANDOVER_TYPE_INVALID = 'APPOINTMENT_HANDOVER_TYPE_INVALID'
APPOINTMENT_TIME_INVALID = 'APPOINTMENT_TIME_INVALID'
APPOINTMENT_CANCEL_REASON_REQUIRED = 'APPOINTMENT_CANCEL_REASON_REQUIRED'


def _now() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _to_int(value: Any) -> int:
    if value is None or value == '':
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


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
        if self.ds.query('SELECT id FROM %s WHERE appointment_no = ?' % TABLE,
                         [data.get('appointment_no')]):
            raise AppointmentError(
                APPOINTMENT_NO_DUPLICATE, '预约号已存在',
                {'appointment_no': data.get('appointment_no')})

        now = _now()
        with self.ds.transaction():
            cursor = self.ds.execute(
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
        return self._apply(appointment_id, 'confirm', {}, actor)

    def check_in(self, appointment_id: Any,
                 payload: Optional[Dict[str, Any]] = None,
                 actor: Optional[str] = None) -> Dict[str, Any]:
        data = dict(payload or {})
        updates = {'checked_in_at': data.get('checked_in_at') or _now()}
        return self._apply(appointment_id, 'check_in', updates, actor)

    def complete(self, appointment_id: Any,
                 actor: Optional[str] = None) -> Dict[str, Any]:
        return self._apply(appointment_id, 'complete',
                           {'completed_at': _now()}, actor)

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
                {'scheduled_start_at': scheduled_start_at,
                 'scheduled_end_at': scheduled_end_at})
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE %s SET scheduled_start_at = ?, scheduled_end_at = ?, '
                'updated_at = ? WHERE id = ?' % TABLE,
                [str(scheduled_start_at),
                 scheduled_end_at or None, _now(), _to_int(row.get('id'))])
        return self.get(appointment_id)

    def change_dock(self, appointment_id: Any, dock_resource_id: Any,
                    actor: Optional[str] = None) -> Dict[str, Any]:
        row = self.get(appointment_id)
        self._assert_editable(row, 'change_dock')
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE %s SET dock_resource_id = ?, updated_at = ? '
                'WHERE id = ?' % TABLE,
                [_to_int(dock_resource_id) or None, _now(),
                 _to_int(row.get('id'))])
        return self.get(appointment_id)

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------
    def get(self, appointment_id: Any) -> Dict[str, Any]:
        rows = self.ds.query('SELECT * FROM %s WHERE id = ?' % TABLE,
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
        row = self.get(appointment_id)
        allowed, target = TRANSITIONS[action]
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
        columns['updated_at'] = _now()
        assignments = ', '.join('%s = ?' % name for name in columns)
        with self.ds.transaction():
            self.ds.execute(
                'UPDATE %s SET %s WHERE id = ?' % (TABLE, assignments),
                list(columns.values()) + [_to_int(row.get('id'))])
        return self.get(row.get('id'))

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
