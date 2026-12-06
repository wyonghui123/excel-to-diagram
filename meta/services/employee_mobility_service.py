# -*- coding: utf-8 -*-
"""全球外派完结与回国计划联动（HCM P1-1）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §3.3 `repatriation_plan`、§5.3 外派结束、§6.3 ⑦、§11.2 ③、§15.1 命令契约。

口径:
  · **回国计划是完结前置**：``CompleteGlobalAssignment`` 要求该外派存在
    ``repatriation_plans`` 记录，且计划已执行（``planned_return_date <= as_of``）
    或显式豁免（``waived=True`` 且必须给出 ``waived_reason``）。
  · **状态机**：临近计划回国日（``expected_end_date <= as_of + lead_days``）
    的 active 外派置 ``pending_return``；缺失计划的记入 ``missing_plan_ids``，
    由人工补录，不擅自造计划。
  · **编制恢复走事件契约**（C8 / R4）：本模块只读 ``headcount_treatment``，
    **不改写**原字段（C9），把恢复口径放进
    ``global_assignment.completed`` 事件 payload 的 ``headcount_restore``，
    由编制服务只读消费（仓库当前无编制服务，故以事件为唯一出口）。
  · 完结后 ``status='completed'`` + ``actual_end_date``；重复完结幂等返回。
"""

from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.event_names import GLOBAL_ASSIGNMENT_COMPLETED
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)

ASSIGNMENT_TABLE = 'global_assignments'
PLAN_TABLE = 'repatriation_plans'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'global_assignment'

#: 允许执行「完结」的外派状态（已完结 / 草稿等拒绝）
CLOSABLE_STATUSES = ('active', 'pending_return', 'extended')

#: 待回国预警窗口（天）：expected_end_date 落在 [as_of, as_of + lead_days]
DEFAULT_LEAD_DAYS = 30

#: 回国后编制口径（与 headcount_treatment 枚举对齐）
TREATMENT_AFTER_RETURN = 'home_only'


class MobilityError(ValueError):
    """外派完结 / 回国联动校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def _as_of_date(value: Any) -> date:
    return _parse_date(value) or date.today()


def _load_assignment(ds, assignment_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM global_assignments WHERE id = ?',
        [assignment_id], ASSIGNMENT_TABLE)
    return rows[0] if rows else None


def _latest_plan(ds, assignment_id) -> Optional[Dict[str, Any]]:
    """取该外派最新的回国计划（spec：未建唯一约束，按 planned_return_date 取最新）。"""
    rows = _tenant_scoped_query(
        ds,
        'SELECT * FROM repatriation_plans WHERE global_assignment_id = ? '
        'ORDER BY planned_return_date DESC, id DESC',
        [assignment_id], PLAN_TABLE)
    return rows[0] if rows else None


def _headcount_restore(treatment: Optional[str]) -> Dict[str, Any]:
    """按外派期间编制口径推导「回国后」恢复动作（只读推导，不回写原字段）。

    ``host_only`` / ``split``：外派期占用东道实体编制 → 释放东道、恢复本国；
    ``home_only`` / ``excluded``：外派期本国编制未释放（或未计入）→ 无需动作。
    """
    release_host = treatment in ('host_only', 'split')
    resume_home = treatment in ('host_only', 'split')
    return {
        'treatment_before': treatment,
        'treatment_after': TREATMENT_AFTER_RETURN,
        'release_host': release_host,
        'resume_home': resume_home,
    }


def mark_pending_return(
        data_source, *, tenant_id: int,
        as_of: Optional[str] = None,
        lead_days: int = DEFAULT_LEAD_DAYS) -> Dict[str, Any]:
    """把临近结束的 active 外派置为 ``pending_return``（回国计划联动）。

    Args:
        data_source: 具备 ``query``/``execute`` 的数据源。
        tenant_id: 租户 id（调用方负责枚举租户）。
        as_of: 基准日期（默认今天）。
        lead_days: 预警窗口天数。

    Returns:
        ``{'tenant_id', 'as_of', 'cutoff', 'scanned', 'moved', 'assignment_ids',
        'missing_plan_ids'}``；缺计划的只报告不造数。
    """
    base = _as_of_date(as_of)
    cutoff = base + timedelta(days=lead_days)
    rows = _tenant_scoped_query(
        data_source,
        'SELECT * FROM global_assignments WHERE tenant_id = ? AND status = ? '
        'AND expected_end_date IS NOT NULL ORDER BY id ASC',
        [tenant_id, 'active'], ASSIGNMENT_TABLE)

    moved, assignment_ids, missing_plan_ids = 0, [], []
    for assignment in rows:
        expected_end = _parse_date(assignment.get('expected_end_date'))
        if expected_end is None or expected_end > cutoff:
            continue
        plan = _latest_plan(data_source, assignment.get('id'))
        planned_return = _parse_date(plan.get('planned_return_date')) if plan else None
        if plan is None or planned_return is None:
            missing_plan_ids.append(assignment.get('id'))
            continue
        if planned_return > cutoff:
            continue
        _tenant_scoped_execute(
            data_source,
            'UPDATE global_assignments SET status = ?, updated_at = ? '
            'WHERE id = ? AND tenant_id = ?',
            ['pending_return', datetime.now().isoformat(timespec='seconds'),
             assignment.get('id'), assignment.get('tenant_id') or tenant_id],
            ASSIGNMENT_TABLE)
        moved += 1
        assignment_ids.append(assignment.get('id'))

    return {
        'tenant_id': tenant_id,
        'as_of': base.isoformat(),
        'cutoff': cutoff.isoformat(),
        'scanned': len(rows),
        'moved': moved,
        'assignment_ids': assignment_ids,
        'missing_plan_ids': missing_plan_ids,
    }


def complete_global_assignment(
        data_source, assignment_id, *,
        as_of: Optional[str] = None,
        waived: bool = False,
        waived_reason: Optional[str] = None,
        actor: str = 'system') -> Dict[str, Any]:
    """完结全球外派（``CompleteGlobalAssignment``）。

    前置：外派处于可完结状态；存在回国计划；计划已执行（``planned_return_date
    <= as_of``）或显式豁免（``waived=True`` + ``waived_reason``）。

    执行：``status='completed'``、``actual_end_date=as_of``，并发
    ``global_assignment.completed``（payload 含 ``headcount_restore``）。
    已完结时幂等返回，不重复发事件。

    Raises:
        MobilityError: code ∈ ``assignment_not_found / assignment_not_closable /
        repatriation_plan_missing / planned_return_date_missing /
        return_not_reached / waiver_reason_required``。
    """
    base = _as_of_date(as_of)
    assignment = _load_assignment(data_source, assignment_id)
    if assignment is None:
        raise MobilityError('assignment_not_found',
                            '外派记录不存在: %s' % assignment_id)

    if assignment.get('status') == 'completed':
        return {
            'assignment_id': assignment.get('id'),
            'status': 'completed',
            'completed': False,
            'reason': 'already_completed',
            'actual_end_date': assignment.get('actual_end_date'),
            'event_id': None,
        }

    if assignment.get('status') not in CLOSABLE_STATUSES:
        raise MobilityError(
            'assignment_not_closable',
            '外派状态 %s 不允许完结（允许: %s）'
            % (assignment.get('status'), ', '.join(CLOSABLE_STATUSES)))

    plan = _latest_plan(data_source, assignment.get('id'))
    planned_return = _parse_date(plan.get('planned_return_date')) if plan else None
    if plan is None:
        if not waived:
            raise MobilityError(
                'repatriation_plan_missing',
                '外派缺少回国计划，需先补录或显式豁免')
    elif planned_return is None and not waived:
        raise MobilityError(
            'planned_return_date_missing',
            '回国计划缺少计划回国日，需补录或显式豁免')
    elif planned_return is not None and planned_return > base and not waived:
        raise MobilityError(
            'return_not_reached',
            '计划回国日 %s 晚于基准日 %s，未到回国时点'
            % (planned_return.isoformat(), base.isoformat()))

    if waived and not (waived_reason or '').strip():
        raise MobilityError(
            'waiver_reason_required', '显式豁免必须提供 waived_reason')

    now = datetime.now().isoformat(timespec='seconds')
    _tenant_scoped_execute(
        data_source,
        'UPDATE global_assignments SET status = ?, actual_end_date = ?, '
        'updated_at = ? WHERE id = ? AND tenant_id = ?',
        ['completed', base.isoformat(), now, assignment.get('id'),
         assignment.get('tenant_id') or 1],
        ASSIGNMENT_TABLE)

    restore = _headcount_restore(assignment.get('headcount_treatment'))
    payload = {
        'assignment_id': assignment.get('id'),
        'person_id': assignment.get('person_id'),
        'home_employment_id': assignment.get('home_employment_id'),
        'host_employment_id': assignment.get('host_employment_id'),
        'host_legal_entity_id': assignment.get('host_legal_entity_id'),
        'host_country': assignment.get('host_country'),
        'headcount_treatment': assignment.get('headcount_treatment'),
        'headcount_restore': restore,
        'repatriation_plan_id': plan.get('id') if plan else None,
        'planned_return_date': (
            planned_return.isoformat() if planned_return else None),
        'actual_end_date': base.isoformat(),
        'waived': bool(waived),
        'waived_reason': (waived_reason or '').strip() or None,
        'completed_by': actor,
    }
    event_name = GLOBAL_ASSIGNMENT_COMPLETED
    event_id = enqueue_event(
        data_source,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=event_name,
            entity=EVENT_ENTITY,
            trigger='event',
        ),
        entity_id=assignment.get('id'),
        payload=payload,
        transaction_id='global_assignment_completed:%s:%s'
                       % (assignment.get('id'), base.isoformat()),
        dedupe_key=build_dedupe_key(
            event_name, EVENT_ENTITY, assignment.get('id'), base.isoformat()),
    )

    return {
        'assignment_id': assignment.get('id'),
        'status': 'completed',
        'completed': True,
        'actual_end_date': base.isoformat(),
        'headcount_restore': restore,
        'waived': bool(waived),
        'event_id': event_id,
        'payload': payload,
    }


