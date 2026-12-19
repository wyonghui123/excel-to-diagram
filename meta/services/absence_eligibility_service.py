# -*- coding: utf-8 -*-
"""[P1 T07] HCM 假期资格评估服务。

依据: docs/specs/spec-hcm-labor-p1-implementation-2026-12-19.md §2.3–§2.4

口径:
  · 资格条件对象 absence_eligibility_profiles 是唯一新源；计划优先读 eligibility_profile_id，
    未设置时回落旧 eligibility_scope（deprecated）。
  · 评估为纯读 + 显式原因码列表；不写库、不 commit。
  · 员工主数据暂无性别字段：gender_limit != ANY 时 fail-closed（GENDER_UNKNOWN）。
  · v1 周工时 = 生效主任职 fte × 40（FULL_TIME_WEEKLY_HOURS 常量），独立工时来源落地后替换。
  · 原生 SQL 均带 tenant_id。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any, Dict, List, Optional, Sequence

CODE_PROFILE_NOT_FOUND = 'ABSENCE_ELIGIBILITY_PROFILE_NOT_FOUND'
CODE_PLAN_NOT_FOUND = 'ABSENCE_PLAN_NOT_FOUND'
CODE_PLAN_TYPE_MISMATCH = 'ABSENCE_PLAN_TYPE_MISMATCH'
CODE_UNIT_MISMATCH = 'ABSENCE_UNIT_MISMATCH'
CODE_ELIGIBILITY_REJECTED = 'ABSENCE_ELIGIBILITY_REJECTED'

#: v1 口径：1.0 FTE 折合 40 小时/周（独立工时来源落地后替换）
FULL_TIME_WEEKLY_HOURS = 40.0

GENDER_ANY = 'ANY'


def _date_text(value: Any) -> str:
    return str(value or '').strip().replace('T', ' ')[:10]


def _columns(conn: sqlite3.Connection, table: str) -> set:
    try:
        rows = conn.execute('PRAGMA table_info("%s")' % table).fetchall()
    except sqlite3.Error:
        return set()
    return {row[1] for row in rows}


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def _parse_scope(raw_scope: Any) -> Dict[str, Any]:
    if not raw_scope:
        return {}
    try:
        scope = json.loads(raw_scope) if isinstance(raw_scope, str) else raw_scope
    except (TypeError, ValueError):
        return {}
    return scope if isinstance(scope, dict) else {}


# ---------------------------------------------------------------------------
# 装载
# ---------------------------------------------------------------------------

def _profile_to_dict(row: Sequence[Any]) -> Dict[str, Any]:
    return {
        'id': row[0], 'code': row[1], 'name': row[2], 'org_id': row[3],
        'min_service_days': row[4], 'max_service_days': row[5],
        'min_weekly_hours': row[6], 'max_weekly_hours': row[7],
        'gender_limit': row[8], 'effective_from': _date_text(row[9]),
        'effective_to': _date_text(row[10]), 'status': row[11],
    }


def load_profile(conn: sqlite3.Connection, tenant_id: int,
                 profile_id: int) -> Dict[str, Any]:
    """读取本租户资格条件；不存在抛 ABSENCE_ELIGIBILITY_PROFILE_NOT_FOUND。"""
    row = conn.execute(
        'SELECT id, code, name, org_id, min_service_days, max_service_days, '
        '       min_weekly_hours, max_weekly_hours, gender_limit, '
        '       effective_from, effective_to, status '
        'FROM absence_eligibility_profiles '
        'WHERE id = ? AND tenant_id = ? LIMIT 1',
        (profile_id, tenant_id),
    ).fetchone()
    if row is None:
        raise ValueError(
            '%s: profile_id=%s' % (CODE_PROFILE_NOT_FOUND, profile_id))
    return _profile_to_dict(row)


def load_employee_facts(conn: sqlite3.Connection, tenant_id: int,
                        employee_id: int, as_of: Any = None) -> Optional[Dict[str, Any]]:
    """装载资格评估所需员工事实（雇佣/组织/任职 FTE）；员工不存在返回 None。"""
    if not _has_table(conn, 'employees'):
        return None
    emp_cols = _columns(conn, 'employees')
    fields = ['id', 'hire_date', 'work_start_date', 'org_id']
    has_gender = 'gender' in emp_cols
    if has_gender:
        fields.append('gender')
    if 'termination_date' in emp_cols:
        fields.append('termination_date')
    row = conn.execute(
        'SELECT %s FROM employees WHERE id = ? AND tenant_id = ? LIMIT 1'
        % ', '.join(fields),
        (employee_id, tenant_id),
    ).fetchone()
    if row is None:
        return None
    values = dict(zip(fields, row))
    facts: Dict[str, Any] = {
        'id': values.get('id'),
        'hire_date': _date_text(values.get('hire_date')),
        'work_start_date': _date_text(values.get('work_start_date')),
        'termination_date': _date_text(values.get('termination_date')),
        'org_id': values.get('org_id'),
        'gender': values.get('gender') if has_gender else None,
        'org_ids': set(),
        'assignment_fte': None,
        'weekly_hours': None,
    }
    if facts['org_id'] is not None:
        facts['org_ids'].add(facts['org_id'])

    if _has_table(conn, 'assignment') and _has_table(conn, 'employment'):
        as_of_text = _date_text(as_of) or date.today().isoformat()
        try:
            rows = conn.execute(
                'SELECT a.org_unit_id, a.fte, a.is_primary '
                'FROM assignment a JOIN employment e ON e.id = a.employment_id '
                'WHERE a.tenant_id = ? AND e.tenant_id = ? AND e.employee_id = ? '
                "  AND lower(COALESCE(a.status, '')) = 'active' "
                '  AND (a.effective_start_date IS NULL OR date(a.effective_start_date) <= ?) '
                '  AND (a.effective_end_date IS NULL OR date(a.effective_end_date) >= ?) '
                'ORDER BY COALESCE(a.is_primary, 0) DESC, a.id',
                (tenant_id, tenant_id, employee_id, as_of_text, as_of_text),
            ).fetchall()
        except sqlite3.Error:
            rows = []
        for org_unit_id, fte, is_primary in rows:
            if org_unit_id is not None:
                facts['org_ids'].add(org_unit_id)
            if facts['assignment_fte'] is None and fte is not None:
                try:
                    facts['assignment_fte'] = float(fte)
                except (TypeError, ValueError):
                    pass
    if facts['assignment_fte'] is not None:
        facts['weekly_hours'] = round(
            facts['assignment_fte'] * FULL_TIME_WEEKLY_HOURS, 2)
    return facts


# ---------------------------------------------------------------------------
# 评估
# ---------------------------------------------------------------------------

def evaluate_profile(profile: Dict[str, Any], facts: Optional[Dict[str, Any]],
                     as_of: Any = None) -> Dict[str, Any]:
    """按资格条件评估员工事实，返回 {'eligible': bool, 'reasons': [code]}。"""
    as_of_text = _date_text(as_of) or date.today().isoformat()
    reasons: List[str] = []
    if str(profile.get('status') or '').strip().lower() != 'active':
        reasons.append('PROFILE_INACTIVE')
    eff_from = _date_text(profile.get('effective_from'))
    eff_to = _date_text(profile.get('effective_to'))
    if ((eff_from and as_of_text < eff_from)
            or (eff_to and as_of_text > eff_to)):
        reasons.append('PROFILE_NOT_EFFECTIVE')
    if facts is None:
        reasons.append('EMPLOYEE_NOT_FOUND')
        return {'eligible': False, 'reasons': reasons}

    profile_org = profile.get('org_id')
    if profile_org is not None and int(profile_org) not in facts.get('org_ids', set()):
        reasons.append('OUT_OF_ORG')

    min_days = profile.get('min_service_days')
    max_days = profile.get('max_service_days')
    if min_days is not None or max_days is not None:
        anchor = facts.get('hire_date') or facts.get('work_start_date')
        if not anchor:
            reasons.append('SERVICE_DATE_UNKNOWN')
        else:
            try:
                as_of_date = date.fromisoformat(as_of_text)
                start_date = date.fromisoformat(anchor)
                service_days = (as_of_date - start_date).days
            except ValueError:
                reasons.append('SERVICE_DATE_UNKNOWN')
                service_days = None
            if service_days is not None:
                if min_days is not None and service_days < int(min_days):
                    reasons.append('SERVICE_DAYS_BELOW_MIN')
                if max_days is not None and service_days > int(max_days):
                    reasons.append('SERVICE_DAYS_ABOVE_MAX')

    min_hours = profile.get('min_weekly_hours')
    max_hours = profile.get('max_weekly_hours')
    if min_hours is not None or max_hours is not None:
        weekly = facts.get('weekly_hours')
        if weekly is None:
            reasons.append('WEEKLY_HOURS_UNKNOWN')
        else:
            if min_hours is not None and float(weekly) < float(min_hours):
                reasons.append('WEEKLY_HOURS_BELOW_MIN')
            if max_hours is not None and float(weekly) > float(max_hours):
                reasons.append('WEEKLY_HOURS_ABOVE_MAX')

    gender_limit = str(profile.get('gender_limit') or GENDER_ANY).strip().upper()
    if gender_limit != GENDER_ANY:
        gender = str(facts.get('gender') or '').strip().upper()
        if not gender:
            reasons.append('GENDER_UNKNOWN')
        elif gender != gender_limit:
            reasons.append('GENDER_NOT_MATCH')

    return {'eligible': not reasons, 'reasons': reasons}


def evaluate_eligibility(conn: sqlite3.Connection, tenant_id: int, profile_id: int,
                         employee_id: int,
                         as_of_date: Any = None) -> Dict[str, Any]:
    """按资格条件 ID 评估员工（profile 不存在抛 ValueError）。"""
    profile = load_profile(conn, tenant_id, profile_id)
    as_of_text = _date_text(as_of_date) or date.today().isoformat()
    facts = load_employee_facts(conn, tenant_id, employee_id, as_of_text)
    evaluation = evaluate_profile(profile, facts, as_of_text)
    return {
        'employee_id': employee_id,
        'profile_id': profile_id,
        'as_of': as_of_text,
        'eligible': evaluation['eligible'],
        'reasons': evaluation['reasons'],
        'profile': profile,
    }


def evaluate_plan_eligibility(conn: sqlite3.Connection, tenant_id: int, plan_id: int,
                              employee_id: int, work_date: Any = None,
                              absence_type_id: Optional[int] = None,
                              unit: Optional[str] = None) -> Dict[str, Any]:
    """评估员工对假期计划的资格（优先 profile，回落旧 eligibility_scope）。

    Raises:
        ValueError: ABSENCE_PLAN_NOT_FOUND / ABSENCE_PLAN_TYPE_MISMATCH /
                    ABSENCE_UNIT_MISMATCH。
    """
    plan = conn.execute(
        'SELECT id, code, absence_type_id, eligibility_profile_id, '
        '       eligibility_scope, effective_from, effective_to '
        'FROM absence_plans WHERE id = ? AND tenant_id = ? LIMIT 1',
        (plan_id, tenant_id),
    ).fetchone()
    if plan is None:
        raise ValueError('%s: plan_id=%s' % (CODE_PLAN_NOT_FOUND, plan_id))
    plan_data = {
        'id': plan[0], 'code': plan[1], 'absence_type_id': plan[2],
        'eligibility_profile_id': plan[3], 'eligibility_scope': plan[4],
        'effective_from': _date_text(plan[5]), 'effective_to': _date_text(plan[6]),
    }
    if absence_type_id is not None and int(absence_type_id) != int(plan_data['absence_type_id']):
        raise ValueError(
            '%s: plan type=%s request type=%s'
            % (CODE_PLAN_TYPE_MISMATCH, plan_data['absence_type_id'], absence_type_id))

    as_of_text = _date_text(work_date) or date.today().isoformat()
    reasons: List[str] = []
    plan_from, plan_to = plan_data['effective_from'], plan_data['effective_to']
    if ((plan_from and as_of_text < plan_from)
            or (plan_to and as_of_text > plan_to)):
        reasons.append('PLAN_NOT_EFFECTIVE')

    if unit:
        type_row = conn.execute(
            'SELECT unit FROM absence_types WHERE id = ? AND tenant_id = ? LIMIT 1',
            (plan_data['absence_type_id'], tenant_id),
        ).fetchone()
        type_unit = str(type_row[0] or '').upper() if type_row else ''
        if type_unit and str(unit).strip().upper() != type_unit:
            raise ValueError(
                '%s: request unit=%s type unit=%s'
                % (CODE_UNIT_MISMATCH, unit, type_unit))

    facts = load_employee_facts(conn, tenant_id, employee_id, as_of_text)
    result: Dict[str, Any] = {
        'plan_id': plan_id,
        'plan_code': plan_data['code'],
        'employee_id': employee_id,
        'as_of': as_of_text,
        'eligible': False,
        'reasons': list(reasons),
        'profile_id': plan_data['eligibility_profile_id'],
        'source': 'NONE',
    }

    if plan_data['eligibility_profile_id']:
        result['source'] = 'PROFILE'
        try:
            profile = load_profile(
                conn, tenant_id, int(plan_data['eligibility_profile_id']))
        except ValueError:
            result['reasons'].append('PROFILE_NOT_FOUND')
            return result
        evaluation = evaluate_profile(profile, facts, as_of_text)
        result['reasons'].extend(evaluation['reasons'])
        result['profile'] = profile
    else:
        scope = _parse_scope(plan_data['eligibility_scope'])
        if scope:
            result['source'] = 'LEGACY_SCOPE'
            if facts is None:
                result['reasons'].append('EMPLOYEE_NOT_FOUND')
            else:
                org_ids = scope.get('org_ids') or []
                if org_ids and not (facts.get('org_ids', set()) & set(org_ids)):
                    result['reasons'].append('LEGACY_OUT_OF_SCOPE')
                min_days = scope.get('min_service_days')
                if min_days:
                    anchor = facts.get('hire_date') or facts.get('work_start_date')
                    if not anchor:
                        result['reasons'].append('SERVICE_DATE_UNKNOWN')
                    else:
                        try:
                            days = (date.fromisoformat(as_of_text)
                                    - date.fromisoformat(anchor)).days
                            if days < int(min_days):
                                result['reasons'].append('LEGACY_OUT_OF_SCOPE')
                        except ValueError:
                            result['reasons'].append('SERVICE_DATE_UNKNOWN')

    result['eligible'] = not result['reasons']
    return result
