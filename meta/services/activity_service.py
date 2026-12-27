# -*- coding: utf-8 -*-
"""[2026-12-04] 活动服务（spec-crm-platform §5.9 / §14.3 P0-06 / P0-11）。

定位:
  activity 是统一互动时间线（拜访 / 电话 / 邮件 / 会议 / 微信 / 其他），
  与 task（待办）语义互斥、禁止双写；界面对应「留言与待办」。
  活动无物理删除，取消走 cancelled，保证时间线不可篡改。

本模块职责:
  1. 关联守卫：lead / opportunity / contact / account / case 五选一至少一项；
  2. 时间守卫：planned 必须有 scheduled_at，completed 必须有 occurred_at；
  3. 终态只读：completed / cancelled 不允许普通更新；
  4. 状态动作：schedule / reschedule / start / complete / cancel。
"""
import logging
from typing import Any, Dict, Mapping, Optional

from meta.core.state_action import apply_state
from meta.core.tenant_sql_guard import apply_tenant_scope

logger = logging.getLogger(__name__)

TABLE = 'activities'
OBJECT_TYPE = 'activity'

LINK_FIELDS = ('lead_id', 'opportunity_id', 'contact_id', 'account_id', 'case_id')
TERMINAL_STATUS = ('completed', 'cancelled')

CODE_REF_REQUIRED = 'ACTIVITY_REF_REQUIRED'
CODE_REF_INVALID = 'ACTIVITY_REF_INVALID'
CODE_TIME_REQUIRED = 'ACTIVITY_TIME_REQUIRED'
CODE_TIME_INVALID = 'ACTIVITY_TIME_INVALID'
CODE_TERMINAL_LOCKED = 'ACTIVITY_TERMINAL_LOCKED'
CODE_TRANSITION_DENIED = 'ACTIVITY_TRANSITION_DENIED'
CODE_NOT_FOUND = 'ACTIVITY_NOT_FOUND'
CODE_REASON_REQUIRED = 'ACTIVITY_REASON_REQUIRED'

_LINK_TABLES = {
    'lead_id': 'crm_leads',
    'opportunity_id': 'crm_opportunities',
    'contact_id': 'contacts',
    'account_id': 'customer_accounts',
    'case_id': 'cases',
}


class ActivityError(ValueError):
    """活动领域错误。"""

    def __init__(self, code: str, message: str, *,
                 field_name: Optional[str] = None,
                 rule: Optional[str] = None):
        self.code = code
        self.field_name = field_name
        self.rule = rule or code
        super().__init__('{0}: {1}'.format(code, message))


def _exists(ds, table: str, record_id: Any) -> bool:
    sql = 'SELECT 1 FROM {0} WHERE id = ? LIMIT 1'.format(table)  # noqa: S608
    sql, params = apply_tenant_scope(
        sql, [record_id], table, data_source=ds)
    return ds.execute(sql, params).fetchone() is not None


def validate_refs(ds, payload: Mapping) -> None:
    """五关联至少一个，且所填关联必须存在。"""
    payload = payload or {}
    present = [name for name in LINK_FIELDS if payload.get(name) not in (None, '')]
    if not present:
        raise ActivityError(
            CODE_REF_REQUIRED,
            '活动必须关联线索 / 商机 / 联系人 / 客户 / 工单 中的至少一个',
            field_name='lead_id')
    for name in present:
        table = _LINK_TABLES[name]
        if not _exists(ds, table, payload.get(name)):
            raise ActivityError(
                CODE_REF_INVALID,
                '关联对象 {0}={1} 不存在'.format(name, payload.get(name)),
                field_name=name)


def validate_times(status: Any, scheduled_at: Any, occurred_at: Any) -> None:
    """状态与时间一致性。"""
    status = status or 'planned'
    if status == 'planned' and not scheduled_at:
        raise ActivityError(
            CODE_TIME_REQUIRED, '计划中的活动必须填写计划时间',
            field_name='scheduled_at')
    if status == 'completed' and not occurred_at:
        raise ActivityError(
            CODE_TIME_REQUIRED, '已完成的活动必须填写实际发生时间',
            field_name='occurred_at')
    if scheduled_at and occurred_at and str(occurred_at) < str(scheduled_at):
        raise ActivityError(
            CODE_TIME_INVALID, '实际发生时间不能早于计划时间',
            field_name='occurred_at')


def _fetch(ds, activity_id: Any) -> Dict[str, Any]:
    if activity_id in (None, ''):
        raise ActivityError(CODE_NOT_FOUND, '缺少活动 ID', field_name='id')
    sql = 'SELECT * FROM {0} WHERE id = ?'.format(TABLE)  # noqa: S608
    sql, params = apply_tenant_scope(sql, [activity_id], TABLE, data_source=ds)
    rows = ds.query(sql, params)
    if not rows:
        raise ActivityError(
            CODE_NOT_FOUND, '活动 {0} 不存在'.format(activity_id), field_name='id')
    return dict(rows[0])


def ensure_editable(ds, activity_id: Any) -> Dict[str, Any]:
    """终态（completed / cancelled）只读守卫。"""
    row = _fetch(ds, activity_id)
    if row.get('status') in TERMINAL_STATUS:
        raise ActivityError(
            CODE_TERMINAL_LOCKED,
            '活动 {0} 已结束（{1}），不可再修改'.format(activity_id, row.get('status')),
            field_name='status')
    return row


class ActivityService:
    """活动写服务（action_runtime service 目标）。"""

    def __init__(self, data_source):
        self.ds = data_source

    def _apply(self, activity_id: Any, action: str, *,
               extra_fields: Optional[Dict[str, Any]] = None,
               reason_code: Any = None) -> Dict[str, Any]:
        from meta.core.transition_service import TransitionConflict

        ensure_editable(self.ds, activity_id)
        try:
            return apply_state(
                self.ds, OBJECT_TYPE, TABLE, action, activity_id,
                extra_fields=extra_fields, reason_code=reason_code,
                updated_at_column=None,
            )
        except TransitionConflict as exc:
            raise ActivityError(
                CODE_TRANSITION_DENIED,
                '活动动作 {0} 不允许：{1}'.format(action, exc),
                rule=getattr(exc, 'code', '') or CODE_TRANSITION_DENIED,
            ) from exc

    def schedule(self, activity_id: Any = None, actor: Any = None,
                 scheduled_at: Any = None, owner_user_id: Any = None) -> Dict[str, Any]:
        if not scheduled_at:
            raise ActivityError(
                CODE_TIME_REQUIRED, '排期必须填写计划时间', field_name='scheduled_at')
        extra: Dict[str, Any] = {'scheduled_at': scheduled_at}
        if owner_user_id not in (None, ''):
            extra['owner_user_id'] = owner_user_id
        if actor:
            extra['updated_by'] = actor
        return self._apply(activity_id, 'schedule', extra_fields=extra)

    def reschedule(self, activity_id: Any = None, actor: Any = None,
                   scheduled_at: Any = None) -> Dict[str, Any]:
        if not scheduled_at:
            raise ActivityError(
                CODE_TIME_REQUIRED, '改期必须填写新的计划时间',
                field_name='scheduled_at')
        extra: Dict[str, Any] = {'scheduled_at': scheduled_at}
        if actor:
            extra['updated_by'] = actor
        return self._apply(activity_id, 'reschedule', extra_fields=extra)

    def start(self, activity_id: Any = None, actor: Any = None) -> Dict[str, Any]:
        extra = {'updated_by': actor} if actor else None
        return self._apply(activity_id, 'start', extra_fields=extra)

    def complete(self, activity_id: Any = None, actor: Any = None,
                 occurred_at: Any = None, duration_min: Any = None,
                 result: Any = None, next_step: Any = None,
                 direction: Any = None) -> Dict[str, Any]:
        if not occurred_at:
            raise ActivityError(
                CODE_TIME_REQUIRED, '完成活动必须填写实际发生时间',
                field_name='occurred_at')
        extra: Dict[str, Any] = {'occurred_at': occurred_at}
        if duration_min not in (None, ''):
            extra['duration_min'] = duration_min
        if result not in (None, ''):
            extra['result'] = result
        if next_step not in (None, ''):
            extra['next_step'] = next_step
        if direction not in (None, ''):
            extra['direction'] = direction
        if actor:
            extra['updated_by'] = actor
        return self._apply(activity_id, 'complete', extra_fields=extra)

    def cancel(self, activity_id: Any = None, actor: Any = None,
               reason: Any = None) -> Dict[str, Any]:
        if not reason:
            raise ActivityError(
                CODE_REASON_REQUIRED, '取消活动必须填写原因', field_name='reason')
        extra = {'updated_by': actor} if actor else None
        return self._apply(activity_id, 'cancel', extra_fields=extra,
                           reason_code=reason)