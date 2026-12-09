# -*- coding: utf-8 -*-
"""HCM 下游契约（M3-5）：薪酬 / 排班 / 权限中心的只读契约与事件声明。

依据:
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md
  §5 事件契约 / §8 M3-5「下游适配：薪酬、排班、权限中心（只给契约与事件）」

口径:
  · 下游只读、只订阅事件，不回写 HCM 主数据；本模块不写业务表、不发事件。
  · 排班: ``staffing_gate`` 合并资质（employee_compliance_service.can_assign）
    与技能（skill_service.evaluate_skill_match）；强制项不满足即阻断上岗。
  · 薪酬: ``payroll_snapshot`` 输出 as_of 时点的雇佣 / 任职只读快照，
    不做任何计薪计算。
  · 权限中心: ``PERMISSION_EVENTS`` 声明订阅事件；授权解析仍由既有
    assignment_permission_grant_service / permission_grant_resolver 提供。
"""
from datetime import date
from importlib import import_module
from typing import Any, Dict, List, Optional

from meta.core.event_names import (
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
    COMPLIANCE_BACKGROUND_CHECK_COMPLETED,
    COMPLIANCE_HEALTH_EXAM_COMPLETED,
    COMPLIANCE_PERMIT_EXPIRED,
    COMPLIANCE_PERMIT_ISSUED,
    COMPLIANCE_PERMIT_REVOKED,
    EMPLOYEE_HIRED,
    EMPLOYEE_PROBATION_CONFIRMED,
    EMPLOYEE_TERMINATED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYMENT_ENDED,
    is_known_event,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

QUALIFICATION_SERVICE = 'meta.services.employee_compliance_service'
SKILL_SERVICE = 'meta.services.skill_service'
COMPLIANCE_SERVICE = 'meta.services.compliance_record_service'

#: 规格 §5 最小 payload（字段必须出现；值允许为 None，如无岗位的任职）
EVENT_PAYLOAD_FIELDS: Dict[str, tuple] = {
    EMPLOYEE_HIRED: ('person_id', 'employee_id', 'employment_id', 'assignment_id',
                     'legal_entity_id', 'org_unit_id', 'position_id',
                     'effective_date'),
    EMPLOYEE_TRANSFERRED: ('person_id', 'from_assignment_id', 'to_assignment_id',
                           'transfer_type', 'effective_date'),
    EMPLOYEE_PROBATION_CONFIRMED: ('assignment_id', 'outcome', 'review_date',
                                   'extended_count'),
    EMPLOYEE_TERMINATED: ('person_id', 'employment_id', 'assignment_id',
                          'termination_type', 'last_working_date', 'reason_code'),
    ASSIGNMENT_CREATED: ('assignment_id', 'employment_id', 'position_id',
                         'org_unit_id', 'effective_date'),
    ASSIGNMENT_ENDED: ('assignment_id', 'employment_id', 'position_id',
                       'org_unit_id', 'effective_date'),
    EMPLOYMENT_ENDED: ('employment_id', 'person_id', 'legal_entity_id',
                       'end_date', 'reason_code'),
    COMPLIANCE_BACKGROUND_CHECK_COMPLETED: (
        'person_id', 'check_id', 'compliance_code', 'result', 'completed_at',
        'valid_until'),
    COMPLIANCE_HEALTH_EXAM_COMPLETED: (
        'person_id', 'exam_id', 'exam_type', 'fitness', 'exam_date',
        'valid_until'),
    COMPLIANCE_PERMIT_ISSUED: (
        'person_id', 'permit_id', 'compliance_code', 'scope_type', 'scope_id',
        'valid_from', 'valid_to'),
    COMPLIANCE_PERMIT_REVOKED: (
        'person_id', 'permit_id', 'compliance_code', 'revoked_at',
        'reason_code'),
    COMPLIANCE_PERMIT_EXPIRED: (
        'person_id', 'permit_id', 'compliance_code', 'expired_at'),
}

#: 排班订阅：入转调离 + 任职变化 + 合规事实变化（刷新可排班人员池）
SCHEDULING_EVENTS = (
    EMPLOYEE_HIRED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYEE_TERMINATED,
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
    COMPLIANCE_BACKGROUND_CHECK_COMPLETED,
    COMPLIANCE_HEALTH_EXAM_COMPLETED,
    COMPLIANCE_PERMIT_ISSUED,
    COMPLIANCE_PERMIT_REVOKED,
    COMPLIANCE_PERMIT_EXPIRED,
)

#: 薪酬订阅：雇佣与任职事实变化（不订阅审批类事件）
PAYROLL_EVENTS = (
    EMPLOYEE_HIRED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYEE_TERMINATED,
    EMPLOYMENT_ENDED,
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
)

#: 权限中心订阅：任职即授权来源，离职 / 离职生效即回收
PERMISSION_EVENTS = (
    EMPLOYEE_HIRED,
    EMPLOYEE_TRANSFERRED,
    EMPLOYEE_TERMINATED,
    ASSIGNMENT_CREATED,
    ASSIGNMENT_ENDED,
)


class HcmContractError(ValueError):
    """HCM 下游契约校验失败。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def validate_event_payload(event_name: str, payload: Dict[str, Any]) -> bool:
    """按规格 §5 校验事件 payload 的最小字段集；缺失即拒绝。

    :raises HcmContractError: 事件未登记 / 不在契约内 / 缺字段
    """
    if not is_known_event(event_name):
        raise HcmContractError(
            'hcm_event_unknown', '未登记事件: %s' % event_name)
    fields = EVENT_PAYLOAD_FIELDS.get(event_name)
    if fields is None:
        raise HcmContractError(
            'hcm_event_not_contract',
            '事件不在 HCM 下游契约内: %s' % event_name)
    if not isinstance(payload, dict):
        raise HcmContractError(
            'hcm_event_payload_invalid', 'payload 必须是对象: %s' % event_name)
    missing = [field for field in fields if field not in payload]
    if missing:
        raise HcmContractError(
            'hcm_event_payload_missing',
            '%s 缺少字段: %s' % (event_name, ', '.join(missing)))
    return True


def _as_of_text(value: Any) -> str:
    if value is None:
        return date.today().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if text else date.today().isoformat()


def _table_exists(conn, table: str) -> bool:
    row = conn.execute(
        'SELECT 1 FROM sqlite_master WHERE type = \'table\' AND name = ?',
        [table]).fetchone()
    return bool(row)


def _rows(conn, sql: str, params: List[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def staffing_gate(conn, person_id: int, scope_type: str, scope_id: int,
                  as_of_date: Any = None) -> Dict[str, Any]:
    """排班上岗闸门：资质 + 技能 + 合规合并判定（只读）。

    技能 / 合规表尚未落地（旧库 / 精简库）时自动跳过对应评估，保持存量行为。

    :return: {'allowed': bool, 'reasons': [{code, domain, blocking, ...}]}
    """
    qualification = import_module(QUALIFICATION_SERVICE).can_assign(
        conn, person_id, scope_type, scope_id, as_of_date)
    reasons: List[Dict[str, Any]] = [
        dict(item, domain='qualification')
        for item in qualification.get('reasons', [])]

    skill_allowed = True
    if _table_exists(conn, 'skill_requirements') and _table_exists(conn, 'person_skills'):
        skill = import_module(SKILL_SERVICE).evaluate_skill_match(
            conn, person_id, scope_type, scope_id, as_of_date)
        skill_allowed = bool(skill.get('allowed'))
        reasons.extend(
            dict(item, domain='skill') for item in skill.get('reasons', []))

    compliance_allowed = True
    if _table_exists(conn, 'compliance_requirements'):
        compliance = import_module(COMPLIANCE_SERVICE).evaluate_compliance(
            conn, person_id, scope_type, scope_id, as_of_date)
        compliance_allowed = bool(compliance.get('allowed'))
        reasons.extend(
            dict(item, domain='compliance')
            for item in compliance.get('reasons', []))

    return {
        'allowed': (bool(qualification.get('allowed')) and skill_allowed
                    and compliance_allowed),
        'reasons': reasons,
    }


def payroll_snapshot(conn, *, as_of: Any = None,
                     legal_entity_id: Optional[int] = None) -> Dict[str, Any]:
    """薪酬只读快照：as_of 时点有效雇佣及其任职（不做计薪计算）。

    雇佣有效 = service_start_date <= as_of 且（无结束日 或 结束日 >= as_of）；
    任职有效 = effective_start_date <= as_of 且（无结束日 或 结束日 >= as_of）。
    """
    as_of_text = _as_of_text(as_of)
    sql = (
        'SELECT id, person_id, employee_id, legal_entity_id, employment_type, '
        'service_start_date, service_end_date, status FROM employment '
        'WHERE substr(service_start_date, 1, 10) <= ? '
        "AND (service_end_date IS NULL OR service_end_date = '' "
        'OR substr(service_end_date, 1, 10) >= ?)'
    )
    params: List[Any] = [as_of_text, as_of_text]
    if legal_entity_id is not None:
        sql += ' AND legal_entity_id = ?'
        params.append(int(legal_entity_id))
    sql += ' ORDER BY id'
    sql, params = apply_tenant_scope(
        sql, params, 'employment', data_source=conn)
    employments = _rows(conn, sql, list(params))

    employment_ids = [row['id'] for row in employments]
    assignments_by_employment: Dict[int, List[Dict[str, Any]]] = {}
    if employment_ids:
        placeholders = ', '.join('?' for _ in employment_ids)
        assignment_sql = (
            'SELECT id, employment_id, position_id, org_unit_id, '
            'assignment_type, is_primary, fte, probation_status, status, '
            'effective_start_date, effective_end_date FROM assignment '
            'WHERE employment_id IN ({0}) '
            'AND substr(effective_start_date, 1, 10) <= ? '
            "AND (effective_end_date IS NULL OR effective_end_date = '' "
            'OR substr(effective_end_date, 1, 10) >= ?) '
            'ORDER BY employment_id, effective_start_date, id'
        ).format(placeholders)
        assignment_params: List[Any] = list(employment_ids) + [as_of_text, as_of_text]
        assignment_sql, assignment_params = apply_tenant_scope(
            assignment_sql, assignment_params, 'assignment', data_source=conn)
        for row in _rows(conn, assignment_sql, list(assignment_params)):
            assignments_by_employment.setdefault(
                row['employment_id'], []).append(row)

    for row in employments:
        row['assignments'] = assignments_by_employment.get(row['id'], [])

    return {'as_of': as_of_text, 'employments': employments}