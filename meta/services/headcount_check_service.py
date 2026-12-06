# -*- coding: utf-8 -*-
"""编制校验服务（HCM P1-2，C7 / R4）。

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §15.2 headcount_check、C5 / C7 / R4、§14 SS7。

口径:
  · **只读**（R4）：本模块只读 ``employees`` / ``global_assignments`` 等事实，
    **不落编制上下文表**；校验结果以返回值 + （阻断时）事件给出。
  · **六校验点**（C7）：招聘需求、Offer、入职、调动、外派、外包准入统一调用
    ``headcount_check``，由 ``CHECKPOINTS`` 约束调用方取值。
  · **强度可配**：``block / warn / off``；优先级 = 入参 mode > 校验点环境变量
    ``HCM_HEADCOUNT_MODE_<CHECKPOINT>`` > 全局 ``HCM_HEADCOUNT_CHECK_MODE`` > ``block``。
  · **不重复计数**（C5 / SS7）：按 ``headcount_treatment`` 解释外派占用——
      home_only  → 仅本国计（东道不计）；
      host_only  → 本国剔除、东道计入；
      split      → 两边均计（FTE 拆分比例待 SS3 决议，暂不折算）；
      excluded   → 两边均不计。
  · 平台暂无 ``position_budget`` 表：容量由调用方显式传 ``budgeted_fte``；
    未提供时视为「未配置预算」，返回 ok=True 且 ``reason='no_budget'``。
"""
import os
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.event_names import HEADCOUNT_CHECK_BLOCKED
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import (
    _tenant_scoped_query,
)

EMPLOYEE_TABLE = 'employees'
ASSIGNMENT_TABLE = 'global_assignments'
EVENT_APP_ID = 'platform'
EVENT_ENTITY = 'headcount'
EVENT_MODE_ENV = 'HCM_HEADCOUNT_CHECK_MODE'
EVENT_CHECKPOINT_ENV = 'HCM_HEADCOUNT_MODE_%s'

#: C7 六个校验点
CHECKPOINTS = frozenset({
    'requisition', 'offer', 'onboarding', 'transfer', 'mobility',
    'external_admission',
})

#: 校验强度
MODES = ('block', 'warn', 'off')

#: 占用东道编制的有效外派状态
ACTIVE_ASSIGNMENT_STATUSES = ('active', 'pending_return', 'extended')

#: headcount_treatment 枚举（C5）
TREATMENTS = ('home_only', 'host_only', 'split', 'excluded')

#: 会从本国编制中剔除的口径
HOME_EXCLUDING_TREATMENTS = frozenset({'host_only', 'excluded'})

#: 会占用东道编制的口径
HOST_ADDING_TREATMENTS = frozenset({'host_only', 'split'})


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


def _resolve_mode(mode: Optional[str], checkpoint: Optional[str]) -> str:
    if mode in MODES:
        return mode
    if checkpoint:
        override = os.environ.get(EVENT_CHECKPOINT_ENV % checkpoint.upper())
        if override in MODES:
            return override
    global_mode = os.environ.get(EVENT_MODE_ENV)
    if global_mode in MODES:
        return global_mode
    return 'block'


def _active_employees(ds, tenant_id: int, org_id: Optional[int],
                      position: Optional[str], as_of: str) -> List[Dict[str, Any]]:
    sql = ('SELECT id, org_id, position FROM employees '
           'WHERE tenant_id = ? AND status = ? AND hire_date <= ? '
           'AND (termination_date IS NULL OR termination_date >= ?)')
    params: List[Any] = [tenant_id, 'active', as_of, as_of]
    if org_id is not None:
        sql += ' AND org_id = ?'
        params.append(org_id)
    if position:
        sql += ' AND position = ?'
        params.append(position)
    return _tenant_scoped_query(ds, sql, params, EMPLOYEE_TABLE)


def _active_assignments(ds, tenant_id: int, as_of: str) -> List[Dict[str, Any]]:
    placeholders = ','.join('?' for _ in ACTIVE_ASSIGNMENT_STATUSES)
    sql = ('SELECT id, home_employment_id, host_org_id, headcount_treatment '
           'FROM global_assignments WHERE tenant_id = ? '
           'AND status IN (%s) AND start_date <= ? '
           'AND (actual_end_date IS NULL OR actual_end_date >= ?)'
           % placeholders)
    params = [tenant_id] + list(ACTIVE_ASSIGNMENT_STATUSES) + [as_of, as_of]
    return _tenant_scoped_query(ds, sql, params, ASSIGNMENT_TABLE)


def count_occupied(
        data_source, *, org_id: Optional[int] = None,
        position: Optional[str] = None,
        as_of_date: Optional[str] = None,
        tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """统计指定组织（+职位）在基准日的人力占用（已按外派口径去重）。

    Returns:
        ``{'org_id', 'position', 'as_of_date', 'home_employees', 'dropped_home',
        'added_host', 'occupied', 'treatment_counts'}``。
    """
    if org_id is None and not position:
        raise ValueError('org_id 与 position 至少提供一个')

    tenant = tenant_id or current_tenant_id()
    as_of = (_parse_date(as_of_date) or date.today()).isoformat()

    employees = _active_employees(data_source, tenant, org_id, position, as_of)
    assignments = _active_assignments(data_source, tenant, as_of)

    treatment_by_employee: Dict[int, str] = {}
    treatment_counts: Dict[str, int] = {}
    for assignment in assignments:
        treatment = assignment.get('headcount_treatment') or 'home_only'
        treatment_by_employee[assignment.get('home_employment_id')] = treatment
        treatment_counts[treatment] = treatment_counts.get(treatment, 0) + 1

    home_ids = {employee.get('id') for employee in employees}
    dropped_home = [eid for eid in home_ids
                    if treatment_by_employee.get(eid) in HOME_EXCLUDING_TREATMENTS]

    added_host = 0
    if org_id is not None:
        for assignment in assignments:
            if assignment.get('host_org_id') != org_id:
                continue
            if assignment.get('headcount_treatment') not in HOST_ADDING_TREATMENTS:
                continue
            # 已在本组织员工列表中的人不再重复计入
            if assignment.get('home_employment_id') in home_ids:
                continue
            added_host += 1

    occupied = len(home_ids) - len(dropped_home) + added_host
    return {
        'org_id': org_id,
        'position': position,
        'as_of_date': as_of,
        'home_employees': len(home_ids),
        'dropped_home': len(dropped_home),
        'added_host': added_host,
        'occupied': occupied,
        'treatment_counts': treatment_counts,
    }


def headcount_check(
        data_source, *, org_id: Optional[int] = None,
        position: Optional[str] = None,
        delta: int = 1,
        as_of_date: Optional[str] = None,
        mode: Optional[str] = None,
        budgeted_fte: Optional[float] = None,
        tenant_id: Optional[int] = None,
        checkpoint: Optional[str] = None) -> Dict[str, Any]:
    """编制校验（只读）：``occupied + delta`` 是否超出 ``budgeted_fte``。

    Returns:
        ``{'ok', 'mode', 'detail'}``；``detail`` 含 ``occupied`` / ``delta`` /
        ``projected`` / ``budgeted_fte`` / ``reason`` / ``warned`` / ``checkpoint``。
        仅在 block 强度判超编时发 ``headcount.check_blocked`` 事件。
    """
    resolved_mode = _resolve_mode(mode, checkpoint)
    counts = count_occupied(
        data_source, org_id=org_id, position=position,
        as_of_date=as_of_date, tenant_id=tenant_id)

    detail: Dict[str, Any] = dict(counts)
    detail.update({
        'delta': delta,
        'projected': counts['occupied'] + delta,
        'budgeted_fte': budgeted_fte,
        'checkpoint': checkpoint,
        'warned': False,
        'reason': None,
    })

    if resolved_mode == 'off':
        detail['reason'] = 'mode_off'
        return {'ok': True, 'mode': resolved_mode, 'detail': detail}

    if budgeted_fte is None:
        detail['reason'] = 'no_budget'
        return {'ok': True, 'mode': resolved_mode, 'detail': detail}

    exceeded = detail['projected'] > budgeted_fte
    if not exceeded:
        return {'ok': True, 'mode': resolved_mode, 'detail': detail}

    detail['reason'] = 'exceeded'
    if resolved_mode == 'warn':
        detail['warned'] = True
        return {'ok': True, 'mode': resolved_mode, 'detail': detail}

    _emit_blocked(data_source, detail)
    return {'ok': False, 'mode': resolved_mode, 'detail': detail}


def _emit_blocked(ds, detail: Dict[str, Any]) -> None:
    entity_id = detail.get('org_id')
    try:
        entity_id = int(entity_id)
    except (TypeError, ValueError):
        entity_id = None
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=HEADCOUNT_CHECK_BLOCKED,
            entity=EVENT_ENTITY,
            trigger='event',
        ),
        entity_id=entity_id,
        payload={
            'org_id': detail.get('org_id'),
            'position': detail.get('position'),
            'checkpoint': detail.get('checkpoint'),
            'as_of_date': detail.get('as_of_date'),
            'occupied': detail.get('occupied'),
            'delta': detail.get('delta'),
            'projected': detail.get('projected'),
            'budgeted_fte': detail.get('budgeted_fte'),
        },
        transaction_id='headcount_check:%s:%s:%s:%s' % (
            detail.get('checkpoint') or '-', detail.get('org_id'),
            detail.get('position') or '-', detail.get('as_of_date')),
        dedupe_key=build_dedupe_key(
            HEADCOUNT_CHECK_BLOCKED, EVENT_ENTITY, entity_id,
            '%s:%s:%s:%s:%s' % (
                detail.get('checkpoint') or '-', detail.get('org_id'),
                detail.get('position') or '-', detail.get('as_of_date'),
                detail.get('projected'))),
    )


def admission_check(
        data_source, *, checkpoint: str,
        org_id: Optional[int] = None, position: Optional[str] = None,
        delta: int = 1, as_of_date: Optional[str] = None,
        mode: Optional[str] = None, budgeted_fte: Optional[float] = None,
        tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """六校验点统一入口（招聘需求 / Offer / 入职 / 调动 / 外派 / 外包准入）。

    仅校验 ``checkpoint`` 取值合法后委托 ``headcount_check``，保证六个调用点
    使用同一口径（C7）。
    """
    if checkpoint not in CHECKPOINTS:
        raise ValueError('未知的编制校验点: %s' % checkpoint)
    return headcount_check(
        data_source, org_id=org_id, position=position, delta=delta,
        as_of_date=as_of_date, mode=mode, budgeted_fte=budgeted_fte,
        tenant_id=tenant_id, checkpoint=checkpoint)