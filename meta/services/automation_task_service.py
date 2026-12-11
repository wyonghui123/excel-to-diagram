# -*- coding: utf-8 -*-
"""自动化任务服务（设备集成层 P2）——``automation_tasks`` 唯一状态写入方。

依据: docs/specs/spec-device-integration-p2-2026-11-30.md §3.3 / §4 / §5.3

状态机（7 态）::

    CREATED → DISPATCHED → ACCEPTED → IN_PROGRESS → COMPLETED
       │           │            │            │
       └───────────┴────────────┴────────────┴──→ CANCELLED
                   └────────────┴────────────┴──→ FAILED → (retry) DISPATCHED

口径（已定）:
  · task_no 是我方对外幂等键（唯一、不可改）；(external_system, external_ref)
    是外部来单去重键，重投返回既有任务（duplicate=True）；
  · 所有状态写入经 ``_transition`` 单点，其他代码不得直接 UPDATE status；
  · COMPLETED / CANCELLED 终态；FAILED 仅允许 retry；
  · 取号（NumberSequenceEngine）必须在事务外完成（引擎硬约束）；
  · 服务不 commit 之外的额外事务嵌套：每次写操作一个短事务。
"""

from __future__ import annotations
from meta.core.meta_repository import MetaRepository
from meta.core.metadata_resolver import MetadataResolver
from meta.core.state_machine_loader import get_state_machine

import json
import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

TASK_TABLE = MetadataResolver.table_name('automation_task', 'automation_tasks')
SEQUENCE_CODE = 'AUTOMATION_TASK_NO'
REASON_SCOPE = 'automation_task'

STATUSES = ('CREATED', 'DISPATCHED', 'ACCEPTED', 'IN_PROGRESS',
            'COMPLETED', 'FAILED', 'CANCELLED')
TERMINAL_STATUSES = ('COMPLETED', 'CANCELLED')
TASK_TYPES = ('MOVE', 'RETRIEVE', 'STORE', 'SORT', 'CHARGE', 'PROCESS', 'OTHER')
EXTERNAL_SYSTEMS = ('WCS', 'MES', 'PLC', 'WMS', 'OTHER')
DEFAULT_MAX_ATTEMPTS = 3

#: 迁移边唯一真源 = meta/schemas/automation_task.yaml（rules: type=state_transition）
def _load_transitions() -> Dict[str, Tuple[Tuple[str, ...], str]]:
    """从元模型状态机读取 action -> (允许的当前状态, 目标状态)。"""
    machine = get_state_machine('automation_task', 'status')
    if machine is None:
        return {}
    mapping: Dict[str, Tuple[Tuple[str, ...], str]] = {}
    for rule in machine.rules:
        action = str(getattr(rule, 'action_ref', '') or '').replace('.', ':')
        action = action.rsplit(':', 1)[-1]
        if not action:
            continue
        mapping[action] = (tuple(getattr(rule, 'from_states', ()) or ()),
                           str(getattr(rule, 'to_state', '') or ''))
    return mapping

# 入站回报的状态别名 -> action
REPORT_ACTIONS = {
    'dispatched': 'dispatch',
    'accepted': 'accept',
    'started': 'start',
    'in_progress': 'start',
    'completed': 'complete',
    'failed': 'fail',
    'cancelled': 'cancel',
    'canceled': 'cancel',
}

_TIME_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d')


class AutomationTaskError(ValueError):
    """自动化任务业务错误（机器可读 code + HTTP 状态 + 明细）。"""

    def __init__(self, code: str, message: str, status: int = 409,
                 details: Optional[Dict[str, Any]] = None):
        self.code = code
        self.status = status
        self.details = details or {}
        super().__init__('{0}: {1}'.format(code, message))


def _parse_dt(value: Any, field: str = '时间') -> Optional[datetime]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip().replace('T', ' ')
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text[:len(datetime.now().strftime(fmt))],
                                     fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        raise AutomationTaskError(
            'AUTOMATION_TASK_TIME_INVALID',
            '{0}格式非法：{1}'.format(field, value), status=422)


def _stamp(value: Any = None) -> str:
    dt = _parse_dt(value) or datetime.now()
    return dt.strftime('%Y-%m-%d %H:%M:%S')


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _max_attempts() -> int:
    raw = os.environ.get('DEVICE_TASK_MAX_ATTEMPTS', '')
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_ATTEMPTS
    return value if value > 0 else DEFAULT_MAX_ATTEMPTS


class AutomationTaskService:
    """自动化任务：建单 / 7 态转换 / 入站状态回报。"""

    def __init__(self, data_source=None):
        self._ds = data_source

    @property
    def ds(self):
        if self._ds is None:
            from meta.core.datasource import get_data_source
            from meta.core.db_path import get_meta_db_path
            self._ds = get_data_source('sqlite', database=get_meta_db_path())
        return self._ds

    # ------------------------------------------------------------------ 读取
    def get(self, task_id: Any) -> Dict[str, Any]:
        return self._fetch_by_id(task_id)

    def find_by_no(self, task_no: Any) -> Optional[Dict[str, Any]]:
        if _blank(task_no):
            return None
        return self._fetch(TASK_TABLE, task_no=str(task_no).strip())

    def _fetch_by_id(self, task_id: Any) -> Dict[str, Any]:
        if _blank(task_id):
            raise AutomationTaskError('INVALID_ARGUMENT', '缺少任务 id', 422)
        row = self._fetch(TASK_TABLE, id=task_id)
        if not row:
            raise AutomationTaskError(
                'AUTOMATION_TASK_NOT_FOUND',
                '任务不存在：{0}'.format(task_id), status=404)
        return row

    def _fetch(self, table: str, **filters) -> Optional[Dict[str, Any]]:
        keys = list(filters)
        sql = 'SELECT * FROM {0} WHERE {1}'.format(
            table, ' AND '.join('{0} = ?'.format(k) for k in keys))
        cursor = self.ds.execute(sql, [filters[k] for k in keys])
        row = cursor.fetchone()
        if not row:
            return None
        return dict(zip([item[0] for item in cursor.description], row))

    # ------------------------------------------------------------------ 建单
    def create(self, payload: Dict[str, Any], *, external: bool = False) -> Dict[str, Any]:
        """建单（内部或外部）。外部建单按 (external_system, external_ref) 去重。"""
        data = dict(payload or {})
        external_system = _upper(data.get('external_system'))
        external_ref = _text(data.get('external_ref'))
        if external_system and external_system not in EXTERNAL_SYSTEMS:
            raise AutomationTaskError(
                'AUTOMATION_TASK_EXTERNAL_SYSTEM_INVALID',
                '未知外部系统：{0}'.format(data.get('external_system')),
                status=422, details={'allowed': list(EXTERNAL_SYSTEMS)})
        task_type = _upper(data.get('task_type')) or 'MOVE'
        if task_type not in TASK_TYPES:
            raise AutomationTaskError(
                'AUTOMATION_TASK_TYPE_INVALID',
                '未知任务类型：{0}'.format(data.get('task_type')),
                status=422, details={'allowed': list(TASK_TYPES)})

        if external and (not external_system or not external_ref):
            raise AutomationTaskError(
                'AUTOMATION_TASK_EXTERNAL_REF_REQUIRED',
                '外部建单必须提供 external_system 与 external_ref', status=422)

        if external_system and external_ref:
            existing = self._find_external(external_system, external_ref)
            if existing:
                return dict(existing, duplicate=True)

        stamp = MetaRepository.now()
        record = {
            'task_no': self._next_task_no(),
            'task_type': task_type,
            'equipment_id': _as_int(data.get('equipment_id')),
            'external_system': external_system or None,
            'external_ref': external_ref or None,
            'status': 'CREATED',
            'payload': _json_payload(data.get('payload')),
            'is_retryable': 1 if _truthy(data.get('is_retryable')) else 0,
            'attempt_count': 0,
            'source_ref': _text(data.get('source_ref')) or None,
            'note': _text(data.get('note')) or None,
            'created_at': stamp,
            'updated_at': stamp,
        }
        with self.ds.transaction():
            task_id = self.ds.insert(TASK_TABLE, record)
        return dict(record, id=task_id, duplicate=False)

    def _find_external(self, external_system: str,
                       external_ref: str) -> Optional[Dict[str, Any]]:
        return self._fetch(TASK_TABLE, external_system=external_system,
                           external_ref=external_ref)

    def _next_task_no(self) -> str:
        rows = self.ds.query(
            'SELECT * FROM number_sequences WHERE code = ?', [SEQUENCE_CODE])
        if not rows:
            raise AutomationTaskError(
                'AUTOMATION_TASK_SEQUENCE_MISSING',
                '编号序列 {0} 未配置，请先执行 v415 迁移'.format(SEQUENCE_CODE),
                status=500)
        row = rows[0]
        config = {
            'code': row.get('code'),
            'name': row.get('name'),
            'pattern': row.get('pattern'),
            'date_field': row.get('date_field'),
            'start_value': row.get('start_value'),
            'on_exhaust': row.get('on_exhaust'),
            'scope_fields': row.get('scope_fields'),
        }
        from meta.core.number_sequence_engine import NumberSequenceEngine
        engine = NumberSequenceEngine(self.ds)
        date_field = config.get('date_field') or 'created_at'
        return engine.allocate(config, date_values={date_field: datetime.now()})

    # ------------------------------------------------------------------ 转换
    def dispatch(self, task_id: Any) -> Dict[str, Any]:
        task = self._fetch_by_id(task_id)
        if _blank(task.get('equipment_id')) and _blank(task.get('external_system')):
            raise AutomationTaskError(
                'AUTOMATION_TASK_TARGET_REQUIRED',
                '下发要求 equipment_id 或 external_system 至少一个', status=422)
        return self._transition(
            task, 'dispatch',
            extra={'attempt_count': _attempt_count(task) + 1},
            at_field='dispatched_at')

    def accept(self, task_id: Any) -> Dict[str, Any]:
        return self._transition(self._fetch_by_id(task_id), 'accept',
                                at_field='accepted_at')

    def start(self, task_id: Any) -> Dict[str, Any]:
        return self._transition(self._fetch_by_id(task_id), 'start',
                                at_field='started_at')

    def complete(self, task_id: Any) -> Dict[str, Any]:
        return self._transition(self._fetch_by_id(task_id), 'complete',
                                at_field='completed_at')

    def fail(self, task_id: Any, fail_reason_code: Any) -> Dict[str, Any]:
        task = self._fetch_by_id(task_id)
        reason = _text(fail_reason_code)
        if not reason:
            raise AutomationTaskError(
                'AUTOMATION_TASK_FAIL_REASON_REQUIRED',
                '失败必须有 fail_reason_code', status=422)
        return self._transition(task, 'fail',
                                extra={'fail_reason_code': reason[:30]},
                                at_field='completed_at')

    def cancel(self, task_id: Any) -> Dict[str, Any]:
        return self._transition(self._fetch_by_id(task_id), 'cancel',
                                at_field='completed_at')

    def retry(self, task_id: Any) -> Dict[str, Any]:
        task = self._fetch_by_id(task_id)
        if not _truthy(task.get('is_retryable')):
            raise AutomationTaskError(
                'AUTOMATION_TASK_NOT_RETRYABLE',
                '任务不可重试（is_retryable=false）')
        attempts = _attempt_count(task)
        limit = _max_attempts()
        if attempts >= limit:
            raise AutomationTaskError(
                'AUTOMATION_TASK_NOT_RETRYABLE',
                '重试次数已达上限（{0}/{1}）'.format(attempts, limit),
                details={'attempt_count': attempts, 'max_attempts': limit})
        return self._transition(
            task, 'retry',
            extra={'attempt_count': attempts + 1,
                   'fail_reason_code': None, 'completed_at': None},
            at_field='dispatched_at')

    def _transition(self, task: Dict[str, Any], action: str, *,
                    extra: Optional[Dict[str, Any]] = None,
                    at_field: Optional[str] = None,
                    at: Any = None) -> Dict[str, Any]:
        transitions = _load_transitions()
        if action not in transitions:
            raise AutomationTaskError(
                'AUTOMATION_TASK_TRANSITION_INVALID',
                '未知动作 {0}'.format(action))
        froms, to_status = transitions[action]
        current = (task.get('status') or '').upper()
        result = {'from_status': current, 'to_status': to_status,
                  'skipped': None}
        if current == to_status:
            return dict(result, task=dict(task), skipped='same_status')
        if current not in froms:
            raise AutomationTaskError(
                'AUTOMATION_TASK_TRANSITION_INVALID',
                '状态 {0} 不允许 {1}（目标 {2}）'.format(current, action, to_status),
                details={'from': current, 'to': to_status,
                         'allowed_from': list(froms)})
        stamp = _stamp(at)
        updates = {'status': to_status, 'updated_at': stamp}
        if at_field:
            updates[at_field] = stamp
        for key, value in (extra or {}).items():
            updates[key] = value
        with self.ds.transaction():
            self.ds.update(TASK_TABLE, task['id'], updates)
        return dict(result, task=dict(task, **updates))

    # ------------------------------------------------------------------ 回报
    def report(self, task_no: Any, to_status: Any, *, reason_code: Any = None,
               occurred_at: Any = None, event_id: Any = None,
               connection_id: Any = None) -> Dict[str, Any]:
        """入站状态回报统一入口（幂等：同状态 skipped；event_id 回执去重）。"""
        task = self.find_by_no(task_no)
        if not task:
            raise AutomationTaskError(
                'AUTOMATION_TASK_NOT_FOUND',
                '任务不存在：{0}'.format(task_no), status=404)

        key = str(to_status or '').strip().lower()
        action = REPORT_ACTIONS.get(key)
        if not action:
            raise AutomationTaskError(
                'AUTOMATION_TASK_STATUS_INVALID',
                '未知回报状态：{0}'.format(to_status), status=422,
                details={'allowed': sorted(REPORT_ACTIONS)})

        event_id = _text(event_id) or None
        receipt_id = None
        if event_id:
            if _blank(connection_id):
                raise AutomationTaskError(
                    'AUTOMATION_TASK_EVENT_SCOPE_REQUIRED',
                    '带 event_id 的回报必须提供连接上下文', status=422)
            existing = self._fetch(
                'device_events', connection_id=_as_int(connection_id),
                event_id=event_id)
            if existing:
                return {'task': task, 'status': (task.get('status') or ''),
                        'from_status': task.get('status'),
                        'to_status': task.get('status'),
                        'skipped': 'duplicate_event',
                        'duplicate': True, 'event_id': event_id,
                        'target_id': task['id']}
            receipt_id = self._reserve_receipt(
                connection_id=_as_int(connection_id), event_id=event_id,
                task=task, occurred_at=_stamp(occurred_at))
            if receipt_id is None:  # 并发重投
                return {'task': task, 'status': (task.get('status') or ''),
                        'from_status': task.get('status'),
                        'to_status': task.get('status'),
                        'skipped': 'duplicate_event',
                        'duplicate': True, 'event_id': event_id,
                        'target_id': task['id']}

        try:
            if action == 'fail' and _blank(reason_code):
                raise AutomationTaskError(
                    'AUTOMATION_TASK_FAIL_REASON_REQUIRED',
                    '失败回报必须提供 reason_code', status=422)
            if action == 'fail':
                outcome = self.fail(task['id'], reason_code)
            else:
                outcome = getattr(self, action)(task['id'])
            at_key = _AT_FIELDS.get(action)
            if at_key and occurred_at not in (None, ''):
                stamp = _stamp(occurred_at)
                self.ds.update(TASK_TABLE, task['id'], {at_key: stamp})
                outcome['task'][at_key] = stamp
        except AutomationTaskError as exc:
            if receipt_id is not None:
                self.ds.update('device_events', receipt_id,
                               {'status': 'REJECTED', 'error_code': exc.code})
            raise

        if receipt_id is not None:
            self.ds.update('device_events', receipt_id, {
                'target_object': 'automation_task',
                'target_id': task['id'],
            })
        return dict(outcome, event_id=event_id, duplicate=False,
                    target_id=task['id'])

    # ------------------------------------------------------------------ 回执
    def _reserve_receipt(self, *, connection_id, event_id, task,
                         occurred_at) -> Optional[int]:
        record = {
            'event_id': event_id,
            'connection_id': connection_id,
            'mapping_id': None,
            'event_type': 'TASK_EVENT',
            'equipment_id': task.get('equipment_id'),
            'occurred_at': occurred_at,
            'quality_code': None,
            'payload': None,
            'status': 'APPLIED',
            'error_code': None,
            'created_at': MetaRepository.now(),
        }
        import sqlite3
        try:
            return self.ds.insert('device_events', record)
        except sqlite3.IntegrityError:
            return None


_AT_FIELDS = {
    'dispatch': 'dispatched_at',
    'accept': 'accepted_at',
    'start': 'started_at',
    'complete': 'completed_at',
    'fail': 'completed_at',
    'cancel': 'completed_at',
    'retry': 'dispatched_at',
}


def _attempt_count(task: Dict[str, Any]) -> int:
    try:
        return int(task.get('attempt_count') or 0)
    except (TypeError, ValueError):
        return 0


def _upper(value: Any) -> str:
    return str(value or '').strip().upper()


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ''


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ('1', 'true', 'yes', 'y')
    return bool(value)


def _as_int(value: Any) -> Any:
    if value in (None, ''):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def _json_payload(value: Any) -> Optional[str]:
    if value in (None, ''):
        return None
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return None