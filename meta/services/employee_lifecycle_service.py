# -*- coding: utf-8 -*-
"""员工入转调离编排（HCM M2）。

依据: docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §7。

口径:
  · 主数据落账（employment / assignment / probation / employees）+ object_change_log
    + outbox 事件在同一调用内完成；事件名统一登记在 ``meta.core.event_names``。
  · 编制校验复用 ``headcount_check_service``，按岗位口径取容量与占用（C7）。
  · 投影接线复用 ``org_membership_projection_service``，主职变更后即时重算
    成员投影；员工无 user_id 时投影自行跳过。
  · 旅程为**尽力而为**：流程 / 旅程创建失败不影响主数据事务，返回 ``journey_id=None``。
  · ``request_id`` 提供时按 ``meta.core.idempotency.build_key`` 去重，重放返回首次结果。
  · 读写 / 幂等 / 事件 / 旅程等无业务工具在 ``employee_lifecycle_support``。
"""
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from meta.core.event_names import (
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
    EMPLOYEE_HIRED,
    EMPLOYEE_PROBATION_CONFIRMED,
    EMPLOYEE_TERMINATED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYMENT_ENDED,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.employee_lifecycle_support import (
    ASSIGNMENT_TABLE,
    EMPLOYEE_TABLE,
    EMPLOYMENT_TABLE,
    PROBATION_TABLE,
    LifecycleError,
    begin_request,
    create_journey_best_effort,
    date_text,
    day_before,
    emit,
    end_assignment,
    end_employment,
    ensure_person_profile,
    execute,
    find_active_employment,
    find_user_id,
    finish_request,
    insert_assignment,
    load_active_primary_assignment,
    load_org_unit,
    load_position,
    one,
    parse_date,
    party_name,
    query,
    replay,
    tenant_condition,
    update_employee_location,
    write_change_log,
)
from meta.services.headcount_check_service import (
    count_position_occupancy,
    headcount_check,
    resolve_position_capacity,
)
from meta.services.org_membership_projection_service import (
    apply_assignment_change,
    apply_employment_end,
)

__all__ = [
    'LifecycleError',
    'hire',
    'transfer',
    'confirm_probation',
    'terminate',
    'expire_due_assignments',
]


# ── 入职 ────────────────────────────────────────────────────────────────────

def hire(data_source, *, person_id: int, org_unit_id: int, position_id: int,
         effective_date: Any, legal_entity_id: Optional[int] = None,
         employee_no: Optional[str] = None,
         employment_type: str = 'full_time',
         probation_months: int = 3,
         probation_review_date: Optional[str] = None,
         request_id: Optional[str] = None,
         process_instance_id: Optional[int] = None,
         actor: str = 'system',
         reason_code: str = 'new_hire',
         tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """入职：建雇佣 / 主职 / 试用期，并接线投影、事件与入职旅程。"""
    tenant = tenant_id or current_tenant_id()
    effective = parse_date(effective_date)
    if effective is None:
        raise LifecycleError('invalid_effective_date',
                             '入职生效日期非法: %r' % (effective_date,))
    if employment_type not in ('full_time', 'part_time', 'intern', 'fixed_term'):
        raise LifecycleError('invalid_employment_type',
                             '未知的雇佣类型: %s' % employment_type)

    claim = begin_request(data_source, 'hire', request_id)
    replayed = replay(claim)
    if replayed is not None:
        return replayed

    position = load_position(data_source, position_id, tenant)
    if position['hiring_status'] != 'open':
        raise LifecycleError('position_not_open',
                             '岗位未开放招聘: %s' % position['hiring_status'])
    if position.get('status') != 'active':
        raise LifecycleError('position_inactive', '岗位已停用')

    org_unit = load_org_unit(data_source, org_unit_id, tenant)
    if org_unit.get('security_org_id') is None:
        raise LifecycleError('org_not_mapped',
                             '组织未映射安全组织: %s' % org_unit_id)
    legal = legal_entity_id if legal_entity_id is not None else org_unit.get(
        'legal_entity_id')
    if legal is None:
        raise LifecycleError('legal_entity_required', '缺少法人主体')

    capacity = resolve_position_capacity(
        data_source, position_id, as_of_date=effective.isoformat(),
        tenant_id=tenant)
    if capacity.get('allow_overlap'):
        occupied = 0
    else:
        occupied = count_position_occupancy(
            data_source, position_id, as_of_date=effective.isoformat(),
            tenant_id=tenant)['occupied']
    check = headcount_check(
        data_source, org_id=org_unit_id, position=str(position_id),
        delta=1, as_of_date=effective.isoformat(),
        budgeted_fte=capacity.get('capacity'),
        checkpoint='onboarding', tenant_id=tenant,
        occupied_override=occupied)
    if not check['ok']:
        raise LifecycleError('headcount_exceeded', '岗位编制已满',
                             detail=check.get('detail'))

    profile_id = ensure_person_profile(data_source, tenant, person_id)
    user_id = find_user_id(data_source, tenant, person_id)
    employee_name = party_name(data_source, person_id) or ('Person %s' % person_id)
    employee_no = employee_no or 'EMP-%s-%s' % (
        person_id, effective.strftime('%Y%m%d'))

    # [OD-P1 2026-12-18] employees.org_id = 主雇佣法人雇主兼容投影（唯一写手 HCM）
    employee_org_id = legal if legal is not None else org_unit['security_org_id']
    employee = execute(
        data_source,
        'INSERT INTO employees (employee_no, name, person_profile_id, user_id, '
        'org_id, position, position_id, employment_type, status, hire_date, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [employee_no, employee_name, profile_id, user_id,
         employee_org_id, position.get('title'), position_id,
         employment_type, 'active', effective.isoformat(), tenant])
    employee_id = employee.lastrowid

    employment = find_active_employment(data_source, tenant, person_id)
    if employment is None:
        cursor = execute(
            data_source,
            'INSERT INTO employment (person_id, employee_id, legal_entity_id, '
            'employment_type, service_start_date, status, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            [person_id, employee_id, legal, employment_type,
             effective.isoformat(), 'active', tenant])
        employment_id = cursor.lastrowid
    else:
        employment_id = employment['id']
        params = ([employee_id, legal, employment_id]
                  if employment.get('legal_entity_id') is None
                  else [employee_id, employment_id])
        sql = ('UPDATE employment SET employee_id = ?%s WHERE id = ?'
               % (', legal_entity_id = ?'
                  if employment.get('legal_entity_id') is None else ''))
        execute(
            data_source,
            sql + tenant_condition(
                data_source, EMPLOYMENT_TABLE, params, tenant),
            params)

    probation_pending = 1 if (probation_months or 0) > 0 else 0
    assignment = execute(
        data_source,
        'INSERT INTO assignment (employment_id, position_id, org_unit_id, '
        'fte, assignment_type, is_primary, status, probation_status, source, '
        'effective_start_date, effective_sequence, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [employment_id, position_id, org_unit_id, 1.0, 'primary', True,
         'active', 'pending' if probation_pending else 'none', 'hire',
         effective.isoformat(), 1, tenant])
    assignment_id = assignment.lastrowid

    probation_id = None
    if probation_pending:
        review = parse_date(probation_review_date) or (
            effective + timedelta(days=30 * int(probation_months)))
        cursor = execute(
            data_source,
            'INSERT INTO probation (assignment_id, start_date, review_date, '
            'outcome, extended_count, process_instance_id, '
            'effective_start_date, effective_sequence, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            [assignment_id, effective.isoformat(), review.isoformat(),
             'pending', 0, process_instance_id, effective.isoformat(), 1,
             tenant])
        probation_id = cursor.lastrowid

    write_change_log(
        data_source, tenant, entity_type='employment', entity_id=employment_id,
        change_type='create', effective_date=effective.isoformat(),
        actor=actor, reason_code=reason_code,
        process_instance_id=process_instance_id)
    write_change_log(
        data_source, tenant, entity_type='assignment', entity_id=assignment_id,
        change_type='create', effective_date=effective.isoformat(),
        actor=actor, reason_code=reason_code,
        process_instance_id=process_instance_id)
    if probation_id is not None:
        write_change_log(
            data_source, tenant, entity_type='probation',
            entity_id=probation_id, change_type='create',
            effective_date=effective.isoformat(), actor=actor,
            reason_code=reason_code, process_instance_id=process_instance_id)

    emit(data_source, EMPLOYEE_HIRED, 'employee', employee_id, {
        'employee_id': employee_id,
        'person_id': person_id,
        'employment_id': employment_id,
        'assignment_id': assignment_id,
        'org_unit_id': org_unit_id,
        'position_id': position_id,
        'legal_entity_id': legal,
        'effective_date': effective.isoformat(),
    }, '%s:%s' % (employee_id, effective.isoformat()))
    emit(data_source, ASSIGNMENT_CREATED, 'assignment', assignment_id, {
        'assignment_id': assignment_id,
        'employment_id': employment_id,
        'employee_id': employee_id,
        'org_unit_id': org_unit_id,
        'position_id': position_id,
        'assignment_type': 'primary',
        'effective_start_date': effective.isoformat(),
        'effective_date': effective.isoformat(),
    }, '%s:%s' % (assignment_id, effective.isoformat()))

    apply_assignment_change(
        data_source, assignment_id, change_type='hire', tenant_id=tenant)

    journey_id = create_journey_best_effort(
        data_source, 'onboarding', person_id, base_date=effective,
        effective_date=effective.isoformat(), tenant=tenant, actor=actor)

    result = {
        'employee_id': employee_id,
        'person_id': person_id,
        'employment_id': employment_id,
        'assignment_id': assignment_id,
        'probation_id': probation_id,
        'effective_date': effective.isoformat(),
        'journey_id': journey_id,
        'idempotent': False,
    }
    finish_request(data_source, claim, result)
    return result


# ── 调动 ────────────────────────────────────────────────────────────────────

def transfer(data_source, *, person_id: int, to_org_unit_id: int,
             to_position_id: Optional[int], effective_date: Any,
             to_legal_entity_id: Optional[int] = None,
             transfer_type: Optional[str] = None,
             secondment_end_date: Optional[str] = None,
             manager_employee_id: Optional[int] = None,
             reason_code: Optional[str] = None,
             process_instance_id: Optional[int] = None,
             request_id: Optional[str] = None,
             actor: str = 'system',
             tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """调动：同法人 / 跨法人 / 借调三形态。"""
    tenant = tenant_id or current_tenant_id()
    effective = parse_date(effective_date)
    if effective is None:
        raise LifecycleError('invalid_effective_date',
                             '调动生效日期非法: %r' % (effective_date,))

    claim = begin_request(data_source, 'transfer', request_id)
    replayed = replay(claim)
    if replayed is not None:
        return replayed

    current = load_active_primary_assignment(data_source, tenant, person_id)
    if current is None:
        raise LifecycleError('no_active_assignment', '员工无在职主职')

    target_org = load_org_unit(data_source, to_org_unit_id, tenant)
    if target_org.get('security_org_id') is None:
        raise LifecycleError('org_not_mapped',
                             '目标组织未映射安全组织: %s' % to_org_unit_id)
    target_legal = (to_legal_entity_id if to_legal_entity_id is not None
                    else target_org.get('legal_entity_id'))

    kind = transfer_type or _resolve_transfer_type(
        current.get('legal_entity_id'), target_legal, secondment_end_date)
    if kind not in ('same_legal', 'cross_legal', 'secondment'):
        raise LifecycleError('invalid_transfer_type',
                             '未知的调动形态: %s' % kind)

    if kind == 'secondment':
        if not secondment_end_date:
            raise LifecycleError('secondment_end_date_required',
                                 '借调必须提供结束日期')
        new_assignment_id = insert_assignment(
            data_source, tenant, current['employment_id'], to_position_id,
            to_org_unit_id, effective, assignment_type='secondment',
            is_primary=0, status='active', source='transfer',
            effective_end_date=date_text(secondment_end_date),
            manager_employee_id=manager_employee_id)
        write_change_log(
            data_source, tenant, entity_type='assignment',
            entity_id=new_assignment_id, change_type='create',
            effective_date=effective.isoformat(), actor=actor,
            reason_code=reason_code, process_instance_id=process_instance_id)
        emit(data_source, EMPLOYEE_TRANSFERRED, 'employee', current.get('employee_id'), {
            'person_id': person_id,
            'transfer_type': kind,
            'from_org_unit_id': current.get('org_unit_id'),
            'to_org_unit_id': to_org_unit_id,
            'from_assignment_id': current['id'],
            'to_assignment_id': new_assignment_id,
            'assignment_id': new_assignment_id,
            'effective_date': effective.isoformat(),
        }, '%s:%s:%s' % (person_id, new_assignment_id, effective.isoformat()))
        emit(data_source, ASSIGNMENT_CREATED, 'assignment', new_assignment_id, {
            'assignment_id': new_assignment_id,
            'employment_id': current['employment_id'],
            'org_unit_id': to_org_unit_id,
            'position_id': to_position_id,
            'assignment_type': 'secondment',
            'effective_start_date': effective.isoformat(),
            'effective_end_date': date_text(secondment_end_date),
            'effective_date': effective.isoformat(),
        }, '%s:%s' % (new_assignment_id, effective.isoformat()))
        apply_assignment_change(
            data_source, new_assignment_id, change_type='update',
            tenant_id=tenant)
        result = {
            'person_id': person_id,
            'transfer_type': kind,
            'old_assignment_id': current['id'],
            'new_assignment_id': new_assignment_id,
            'employment_id': current['employment_id'],
            'effective_date': effective.isoformat(),
            'journey_id': create_journey_best_effort(
                data_source, 'transfer', person_id, base_date=effective,
                effective_date=effective.isoformat(), tenant=tenant,
                actor=actor),
            'idempotent': False,
        }
        finish_request(data_source, claim, result)
        return result

    previous_day = day_before(effective)
    end_assignment(data_source, tenant, current['id'],
                   previous_day.isoformat(), actor=actor,
                   reason_code=reason_code,
                   process_instance_id=process_instance_id)
    emit(data_source, ASSIGNMENT_ENDED, 'assignment', current['id'], {
        'assignment_id': current['id'],
        'employment_id': current['employment_id'],
        'position_id': current.get('position_id'),
        'org_unit_id': current.get('org_unit_id'),
        'effective_end_date': previous_day.isoformat(),
        'effective_date': previous_day.isoformat(),
    }, '%s:%s' % (current['id'], previous_day.isoformat()))

    employment_id = current['employment_id']
    if kind == 'cross_legal':
        employment = one(
            data_source,
            'SELECT employee_id, employment_type, service_start_date'
            ' FROM employment WHERE id = ?', [employment_id])
        end_employment(data_source, tenant, employment_id,
                       previous_day.isoformat(), actor=actor,
                       reason_code=reason_code,
                       process_instance_id=process_instance_id)
        emit(data_source, EMPLOYMENT_ENDED, 'employment', employment_id, {
            'employment_id': employment_id,
            'person_id': person_id,
            'legal_entity_id': current.get('legal_entity_id'),
            'service_end_date': previous_day.isoformat(),
            'end_date': previous_day.isoformat(),
            'reason_code': reason_code,
        }, '%s:%s' % (employment_id, previous_day.isoformat()))
        cursor = execute(
            data_source,
            'INSERT INTO employment (person_id, employee_id, legal_entity_id, '
            'employment_type, service_start_date, status, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            [person_id, employment.get('employee_id'), target_legal,
             employment.get('employment_type') or 'full_time',
             (employment.get('service_start_date')
              or effective.isoformat()), 'active', tenant])
        employment_id = cursor.lastrowid
        write_change_log(
            data_source, tenant, entity_type='employment',
            entity_id=employment_id, change_type='create',
            effective_date=effective.isoformat(), actor=actor,
            reason_code=reason_code, process_instance_id=process_instance_id)
    elif target_legal is not None and current.get('legal_entity_id') is not None:
        params = [target_legal, employment_id]
        execute(
            data_source,
            'UPDATE employment SET legal_entity_id = ? WHERE id = ?'
            + tenant_condition(
                data_source, EMPLOYMENT_TABLE, params, tenant),
            params)

    new_assignment_id = insert_assignment(
        data_source, tenant, employment_id, to_position_id, to_org_unit_id,
        effective, assignment_type='primary', is_primary=1, status='active',
        source='transfer', manager_employee_id=manager_employee_id)
    write_change_log(
        data_source, tenant, entity_type='assignment',
        entity_id=new_assignment_id, change_type='create',
        effective_date=effective.isoformat(), actor=actor,
        reason_code=reason_code, process_instance_id=process_instance_id)
    # [OD-P1 2026-12-18] employees.org_id 与主 employment.legal_entity_id 保持 parity
    update_employee_location(
        data_source, tenant, current.get('employee_id'),
        target_legal if target_legal is not None else target_org['security_org_id'],
        to_position_id)

    emit(data_source, EMPLOYEE_TRANSFERRED, 'employee', current.get('employee_id'), {
        'person_id': person_id,
        'transfer_type': kind,
        'from_org_unit_id': current.get('org_unit_id'),
        'to_org_unit_id': to_org_unit_id,
        'from_legal_entity_id': current.get('legal_entity_id'),
        'to_legal_entity_id': target_legal,
        'from_assignment_id': current['id'],
        'to_assignment_id': new_assignment_id,
        'assignment_id': new_assignment_id,
        'effective_date': effective.isoformat(),
    }, '%s:%s:%s' % (person_id, new_assignment_id, effective.isoformat()))
    emit(data_source, ASSIGNMENT_CREATED, 'assignment', new_assignment_id, {
        'assignment_id': new_assignment_id,
        'employment_id': employment_id,
        'employee_id': current.get('employee_id'),
        'org_unit_id': to_org_unit_id,
        'position_id': to_position_id,
        'assignment_type': 'primary',
        'effective_start_date': effective.isoformat(),
        'effective_date': effective.isoformat(),
    }, '%s:%s' % (new_assignment_id, effective.isoformat()))

    if kind == 'cross_legal':
        apply_employment_end(
            data_source, current['employment_id'],
            effective_date=previous_day.isoformat(), tenant_id=tenant)
    else:
        apply_assignment_change(
            data_source, current['id'], change_type='end', tenant_id=tenant)
    apply_assignment_change(
        data_source, new_assignment_id, change_type='transfer',
        tenant_id=tenant)

    result = {
        'person_id': person_id,
        'transfer_type': kind,
        'old_assignment_id': current['id'],
        'new_assignment_id': new_assignment_id,
        'employment_id': employment_id,
        'effective_date': effective.isoformat(),
        'journey_id': create_journey_best_effort(
            data_source, 'transfer', person_id, base_date=effective,
            effective_date=effective.isoformat(), tenant=tenant, actor=actor),
        'idempotent': False,
    }
    finish_request(data_source, claim, result)
    return result


def _resolve_transfer_type(old_legal, target_legal,
                           secondment_end_date) -> str:
    if secondment_end_date:
        return 'secondment'
    if (target_legal is not None and old_legal is not None
            and int(target_legal) != int(old_legal)):
        return 'cross_legal'
    return 'same_legal'


def _resolve_review_date(probation: Dict[str, Any],
                         review_date: Optional[str]) -> date:
    parsed = parse_date(review_date) or parse_date(probation.get('review_date'))
    return parsed or date.today()


# ── 试用期确认 ──────────────────────────────────────────────────────────────

def confirm_probation(data_source, *, assignment_id: int, outcome: str,
                      review_date: Optional[str] = None,
                      reviewer_employee_id: Optional[int] = None,
                      process_instance_id: Optional[int] = None,
                      actor: str = 'system',
                      tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """确认试用期结论：passed / extended / failed。"""
    tenant = tenant_id or current_tenant_id()
    if outcome not in ('passed', 'extended', 'failed'):
        raise LifecycleError('invalid_outcome', '未知的试用期结论: %s' % outcome)

    params: List[Any] = [assignment_id]
    sql = ('SELECT * FROM probation WHERE assignment_id = ?'
           + tenant_condition(data_source, PROBATION_TABLE, params, tenant)
           + ' ORDER BY id DESC LIMIT 1')
    probation = one(data_source, sql, params)
    if probation is None:
        raise LifecycleError('probation_not_found',
                             '任职无试用期记录: %s' % assignment_id)

    review = _resolve_review_date(probation, review_date)
    extended_count = int(probation.get('extended_count') or 0)
    if outcome == 'extended':
        extended_count += 1
    end_date = review.isoformat() if outcome in ('passed', 'failed') else None

    params = [outcome, extended_count, review.isoformat(), end_date,
              reviewer_employee_id, process_instance_id, probation['id']]
    execute(
        data_source,
        'UPDATE probation SET outcome = ?, extended_count = ?, review_date = ?, '
        'end_date = ?, reviewer_employee_id = COALESCE(?, reviewer_employee_id), '
        'process_instance_id = COALESCE(?, process_instance_id) WHERE id = ?'
        + tenant_condition(data_source, PROBATION_TABLE, params, tenant),
        params)
    params = [outcome, assignment_id]
    execute(
        data_source,
        'UPDATE assignment SET probation_status = ? WHERE id = ?'
        + tenant_condition(data_source, ASSIGNMENT_TABLE, params, tenant),
        params)
    write_change_log(
        data_source, tenant, entity_type='probation',
        entity_id=probation['id'], change_type='update',
        effective_date=review.isoformat(), actor=actor,
        process_instance_id=process_instance_id, field_name='outcome',
        before_value=probation.get('outcome'), after_value=outcome)

    emit(data_source, EMPLOYEE_PROBATION_CONFIRMED, 'probation',
         probation['id'], {
             'probation_id': probation['id'],
             'assignment_id': assignment_id,
             'outcome': outcome,
             'extended_count': extended_count,
             'review_date': review.isoformat(),
         }, '%s:%s' % (probation['id'], outcome))

    return {
        'probation_id': probation['id'],
        'assignment_id': assignment_id,
        'outcome': outcome,
        'extended_count': extended_count,
        'review_date': review.isoformat(),
    }


# ── 离职 ────────────────────────────────────────────────────────────────────

def terminate(data_source, *, person_id: int, last_working_date: Any,
              termination_type: str, reason_code: str,
              process_instance_id: Optional[int] = None,
              request_id: Optional[str] = None,
              actor: str = 'system',
              tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """离职：结束全部任职与雇佣，接线投影、事件与离场旅程。"""
    tenant = tenant_id or current_tenant_id()
    last_day = parse_date(last_working_date)
    if last_day is None:
        raise LifecycleError('invalid_last_working_date',
                             '离职日期非法: %r' % (last_working_date,))

    claim = begin_request(data_source, 'terminate', request_id)
    replayed = replay(claim)
    if replayed is not None:
        return replayed

    params: List[Any] = [person_id]
    sql = ('SELECT id, employee_id, legal_entity_id FROM employment WHERE person_id = ? '
           "AND status = 'active'"
           + tenant_condition(data_source, EMPLOYMENT_TABLE, params, tenant)
           + ' ORDER BY id DESC LIMIT 1')
    employment = one(data_source, sql, params)
    if employment is None:
        raise LifecycleError('employment_not_found',
                             '员工无在职雇佣: %s' % person_id)
    employment_id = employment['id']
    employee_id = employment.get('employee_id')

    a_params: List[Any] = [employment_id]
    a_sql = ('SELECT id, position_id, org_unit_id FROM assignment '
             'WHERE employment_id = ? '
             "AND status IN ('active', 'planned')"
             + tenant_condition(data_source, ASSIGNMENT_TABLE, a_params, tenant))
    assignments = query(data_source, a_sql, a_params)
    ended_ids: List[int] = []
    for assignment in assignments:
        end_assignment(data_source, tenant, assignment['id'],
                       last_day.isoformat(), actor=actor,
                       reason_code=reason_code,
                       process_instance_id=process_instance_id)
        ended_ids.append(int(assignment['id']))
        emit(data_source, ASSIGNMENT_ENDED, 'assignment', assignment['id'], {
            'assignment_id': assignment['id'],
            'employment_id': employment_id,
            'position_id': assignment.get('position_id'),
            'org_unit_id': assignment.get('org_unit_id'),
            'effective_end_date': last_day.isoformat(),
            'effective_date': last_day.isoformat(),
        }, '%s:%s' % (assignment['id'], last_day.isoformat()))

    end_employment(data_source, tenant, employment_id, last_day.isoformat(),
                   actor=actor, reason_code=reason_code,
                   process_instance_id=process_instance_id)
    if employee_id is not None:
        params = ['terminated', last_day.isoformat(), employee_id]
        execute(
            data_source,
            'UPDATE employees SET status = ?, termination_date = ? WHERE id = ?'
            + tenant_condition(data_source, EMPLOYEE_TABLE, params, tenant),
            params)

    emit(data_source, EMPLOYMENT_ENDED, 'employment', employment_id, {
        'employment_id': employment_id,
        'person_id': person_id,
        'legal_entity_id': employment.get('legal_entity_id'),
        'service_end_date': last_day.isoformat(),
        'end_date': last_day.isoformat(),
        'termination_type': termination_type,
        'reason_code': reason_code,
    }, '%s:%s' % (employment_id, last_day.isoformat()))
    emit(data_source, EMPLOYEE_TERMINATED, 'employee', employee_id, {
        'employee_id': employee_id,
        'person_id': person_id,
        'employment_id': employment_id,
        'assignment_id': ended_ids[0] if ended_ids else None,
        'last_working_date': last_day.isoformat(),
        'termination_type': termination_type,
        'reason_code': reason_code,
    }, '%s:%s' % (employee_id, last_day.isoformat()))

    apply_employment_end(
        data_source, employment_id, effective_date=last_day.isoformat(),
        tenant_id=tenant)

    journey_id = create_journey_best_effort(
        data_source, 'offboarding', person_id, base_date=last_day,
        effective_date=last_day.isoformat(), tenant=tenant, actor=actor)

    result = {
        'person_id': person_id,
        'employee_id': employee_id,
        'employment_id': employment_id,
        'ended_assignment_ids': ended_ids,
        'last_working_date': last_day.isoformat(),
        'journey_id': journey_id,
        'idempotent': False,
    }
    finish_request(data_source, claim, result)
    return result


def expire_due_assignments(data_source, as_of: Any, *,
                           tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """结束生效区间已过期的 active 任职（定时扫描用）。"""
    tenant = tenant_id or current_tenant_id()
    as_of_date = parse_date(as_of)
    if as_of_date is None:
        raise LifecycleError('invalid_as_of', '基准日非法: %r' % (as_of,))
    params: List[Any] = []
    sql = ("UPDATE assignment SET status = 'ended' "
           "WHERE status = 'active' AND effective_end_date IS NOT NULL "
           'AND date(effective_end_date) < date(?)')
    params.append(as_of_date.isoformat())
    sql += tenant_condition(data_source, ASSIGNMENT_TABLE, params, tenant)
    cursor = execute(data_source, sql, params)
    return {'as_of': as_of_date.isoformat(),
            'ended': cursor.rowcount if cursor.rowcount >= 0 else 0}