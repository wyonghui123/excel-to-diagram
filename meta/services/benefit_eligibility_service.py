# -*- coding: utf-8 -*-
"""HCM 福利资格服务（B5-T4，福利域）。

依据:
  docs/specs/spec-hcm-benefits-b5-2026-12-12.md §C4（单 profile + 1..n 条件行 + combine_logic）
  docs/specs/tasks-hcm-benefits-b5-2026-12-12.md（T4 = 纯函数 + IO 分离）

职责:
  · build_context：资格判定所需的唯一 IO 入口（任职 / 员工 / 薪资口径 → 上下文）
  · evaluate_profile：纯函数，按 ALL / ANY 逐行匹配条件行，is_negated 取反
  · evaluate_plan_eligibility：计划级 profile 优先、组级 profile 兜底，无 profile 视为通过
  · evaluate_dependent_eligibility：家属关系 × 选项覆盖对象 × 年龄条件
  · compute_waiting_end：等待期结束日（不参与资格打分，S8）

约定:
  · 派生因子（AGE / SERVICE_YEARS / BASE_AMOUNT）读时计算，不落库。
  · 固定 8 个 field_code，新增必须走规格评审（R5）；未知 field_code / operator
    统一 ``BENEFIT_ELIGIBILITY_FIELD_INVALID``。
  · 员工出生日期当前无库表承载（employees / person_profiles 均无 birth_date 列），
    上下文 ``birth_date`` / ``age`` 为 None；AGE 条件行命中即报
    ``BENEFIT_ELIGIBILITY_FIELD_INVALID``（显式拒绝而非静默不通过），
    家属年龄条件用 ``dependents.birth_date`` 正常计算。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Mapping, Optional, Sequence

from meta.core.coercion import as_decimal
from meta.services import benefit_plan_service as plan_service

CODE_PROFILE_NOT_FOUND = 'BENEFIT_ELIGIBILITY_PROFILE_NOT_FOUND'
CODE_PROFILE_AMBIGUOUS = 'BENEFIT_ELIGIBILITY_PROFILE_AMBIGUOUS'
CODE_DEPENDENT_NOT_ELIGIBLE = 'BENEFIT_DEPENDENT_NOT_ELIGIBLE'
CODE_FIELD_INVALID = 'BENEFIT_ELIGIBILITY_FIELD_INVALID'

FIELD_CODES = (
    'EMPLOYMENT_TYPE',
    'JOB_GRADE',
    'LEGAL_ENTITY',
    'SERVICE_YEARS',
    'AGE',
    'BASE_AMOUNT',
    'SOCIAL_INSURANCE_CITY',
    'PAY_FREQUENCY',
)

OPERATORS = ('EQ', 'NE', 'GT', 'GE', 'LT', 'LE', 'IN', 'BETWEEN')

COMBINE_ALL = 'ALL'
COMBINE_ANY = 'ANY'

ACTIVE = 'ACTIVE'
_OPEN_END = '9999-12-31'

_WAITING_UNITS = ('DAY', 'WEEK', 'MONTH', 'YEAR')
_UNIT_DAYS = {'DAY': 1, 'WEEK': 7}

#: 选项覆盖对象 → 允许的家属关系（CUSTOM 不做关系限制，由条件行收窄）
_COVERAGE_RELATIONS = {
    'EMPLOYEE': (),
    'EMPLOYEE_SPOUSE': ('SPOUSE',),
    'EMPLOYEE_CHILD': ('CHILD', 'CHILD_MALE', 'CHILD_FEMALE'),
    'FAMILY': ('SPOUSE', 'CHILD', 'CHILD_MALE', 'CHILD_FEMALE', 'PARENT', 'OTHER'),
    'CUSTOM': None,
}


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _as_date(value: Any) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], '%Y-%m-%d').date()


def _to_number(value: Any) -> Optional[Decimal]:
    """条件行取值 → Decimal；空值 / 非法值返回 None（本函数不报错）。"""
    return as_decimal(value.strip() if isinstance(value, str) else value)


def _years_between(start: Optional[date], end: date) -> Optional[Decimal]:
    if start is None:
        return None
    days = (end - start).days
    return (Decimal(days) / Decimal('365.25')).quantize(
        Decimal('0.01'), rounding=ROUND_HALF_UP)


def _age_on(birth: Optional[date], end: date) -> Optional[Decimal]:
    if birth is None:
        return None
    years = end.year - birth.year
    if (end.month, end.day) < (birth.month, birth.day):
        years -= 1
    return Decimal(years)


def _rows(conn, sql: str, params: Sequence[Any]) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    names = [item[0] for item in (cursor.description or [])]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


# ----------------------------------------------------------------------
# IO 唯一入口
# ----------------------------------------------------------------------
def build_context(conn, tenant_id: int, employee_id: Any, employment_id: Any,
                  as_of: Any) -> Dict[str, Any]:
    """构造资格判定上下文（本模块唯一 IO）。

    薪资口径只经 ``benefit_plan_service.resolve_payroll_profile`` 解析（S7）；
    ``BENEFIT_PAYROLL_PROFILE_MISSING`` 视为尚未建档（金额类因子留空），
    歧义等其他错误照常抛出，不静默择一。
    """
    day = _as_date(as_of) or date.today()
    employment = _rows(
        conn,
        'SELECT * FROM employment WHERE id = ? AND tenant_id = ?',
        (employment_id, tenant_id))
    if not employment:
        raise ValueError('%s: 任职 %s 不存在' % (CODE_FIELD_INVALID, employment_id))
    employment = employment[0]

    employees = _rows(
        conn,
        'SELECT * FROM employees WHERE id = ? AND tenant_id = ?',
        (employee_id, tenant_id))
    if not employees:
        raise ValueError('%s: 员工 %s 不存在' % (CODE_FIELD_INVALID, employee_id))
    employees = employees[0]

    try:
        profile = plan_service.resolve_payroll_profile(
            conn, tenant_id, employment_id, day)
        profile_error = None
    except ValueError as exc:
        if plan_service.CODE_PROFILE_MISSING not in str(exc):
            raise
        profile = None
        profile_error = plan_service.CODE_PROFILE_MISSING

    service_start = _as_date(employment.get('service_start_date')) \
        or _as_date(employees.get('hire_date'))
    # 员工出生日期当前无库表承载（见模块头），保留 None 以显式暴露 AGE 条件不可用
    birth_date = None

    context = {
        'employee_id': employee_id,
        'employment_id': employment_id,
        'legal_entity_id': employment.get('legal_entity_id'),
        'employment_type': employment.get('employment_type')
        or employees.get('employment_type'),
        'job_grade': employees.get('job_grade'),
        'service_start_date': service_start.isoformat() if service_start else None,
        'birth_date': birth_date,
        'currency_id': (profile or {}).get('currency_id'),
        'pay_frequency': (profile or {}).get('pay_frequency'),
        'social_insurance_city_id': (profile or {}).get('social_insurance_city_id'),
        'base_amount': (profile or {}).get('base_amount'),
        'payroll_profile_id': (profile or {}).get('id'),
        'payroll_profile_error': profile_error,
        'as_of': day.isoformat(),
    }
    context['factors'] = {
        'EMPLOYMENT_TYPE': context['employment_type'],
        'JOB_GRADE': context['job_grade'],
        'LEGAL_ENTITY': context['legal_entity_id'],
        'SERVICE_YEARS': _years_between(service_start, day),
        'AGE': _age_on(birth_date, day),
        'BASE_AMOUNT': _to_number(context['base_amount']),
        'SOCIAL_INSURANCE_CITY': context['social_insurance_city_id'],
        'PAY_FREQUENCY': context['pay_frequency'],
    }
    return context


# ----------------------------------------------------------------------
# 纯函数：条件行匹配
# ----------------------------------------------------------------------
def _criterion_value(criterion: Mapping[str, Any]) -> Any:
    if criterion.get('value_number') is not None:
        return criterion.get('value_number')
    if criterion.get('value_text') not in (None, ''):
        return criterion.get('value_text')
    return None


def _match_operator(actual: Any, operator: str,
                    criterion: Mapping[str, Any]) -> bool:
    operator = str(operator or 'EQ').upper()
    number = _to_number(actual)

    if operator == 'BETWEEN':
        upper = _to_number(criterion.get('value_to'))
        lower = _to_number(criterion.get('value_number'))
        if lower is None or upper is None or number is None:
            raise ValueError('%s: BETWEEN 需要 value_number / value_to 与可比较因子'
                             % CODE_FIELD_INVALID)
        return lower <= number <= upper

    if operator == 'IN':
        text = criterion.get('value_text')
        if text in (None, ''):
            raise ValueError('%s: IN 需要 value_text（逗号分隔）' % CODE_FIELD_INVALID)
        allowed = [item.strip() for item in str(text).split(',') if item.strip()]
        if number is not None:
            numeric_allowed = [_to_number(item) for item in allowed]
            return number in [item for item in numeric_allowed if item is not None]
        return str(actual) in allowed

    expected = _criterion_value(criterion)
    if expected is None:
        raise ValueError('%s: %s 条件行缺少比较值' % (CODE_FIELD_INVALID, operator))

    if number is not None and _to_number(expected) is not None:
        left, right = number, _to_number(expected)
    else:
        left, right = str(actual), str(expected)

    if operator == 'EQ':
        return left == right
    if operator == 'NE':
        return left != right
    if operator == 'GT':
        return left > right
    if operator == 'GE':
        return left >= right
    if operator == 'LT':
        return left < right
    if operator == 'LE':
        return left <= right
    raise ValueError('%s: 未知操作符 %s' % (CODE_FIELD_INVALID, operator))


def evaluate_profile(profile: Mapping[str, Any], criteria: Sequence[Mapping[str, Any]],
                     context: Mapping[str, Any]) -> Dict[str, Any]:
    """纯函数：按 profile.combine_logic 求条件行结果（无 IO，无数据库连接）。"""
    combine_logic = str((profile or {}).get('combine_logic') or COMBINE_ALL).upper()
    if combine_logic not in (COMBINE_ALL, COMBINE_ANY):
        raise ValueError('%s: 未知 combine_logic %s'
                         % (CODE_FIELD_INVALID, combine_logic))

    factors = dict((context or {}).get('factors') or {})
    results: List[Dict[str, Any]] = []
    ordered = sorted(criteria or [], key=lambda row: (row.get('sort_order') or 0,
                                                      row.get('id') or 0))
    for criterion in ordered:
        field_code = str(criterion.get('field_code') or '').upper()
        if field_code not in FIELD_CODES:
            raise ValueError('%s: 未知资格字段 %s' % (CODE_FIELD_INVALID, field_code))
        actual = factors.get(field_code)
        if actual is None:
            raise ValueError('%s: 因子 %s 在上下文中无取值（先确认 build_context 输入）'
                             % (CODE_FIELD_INVALID, field_code))

        matched = _match_operator(actual, criterion.get('operator'), criterion)
        negated = bool(criterion.get('is_negated'))
        passed = (not matched) if negated else matched
        results.append({
            'criterion_id': criterion.get('id'),
            'field_code': field_code,
            'operator': str(criterion.get('operator') or 'EQ').upper(),
            'value_text': criterion.get('value_text'),
            'value_number': criterion.get('value_number'),
            'value_to': criterion.get('value_to'),
            'actual': str(actual),
            'is_negated': negated,
            'passed': passed,
        })

    if combine_logic == COMBINE_ALL:
        eligible = all(item['passed'] for item in results)
    else:
        eligible = any(item['passed'] for item in results)

    unmatched = [item for item in results if not item['passed']]
    reasons = [
        '%s %s %s%s 未命中（实际 %s）'
        % (item['field_code'], item['operator'],
           'NOT ' if item['is_negated'] else '',
           item['value_number'] if item['value_number'] is not None
           else item['value_text'], item['actual'])
        for item in unmatched
    ]
    return {
        'eligible': eligible,
        'combine_logic': combine_logic,
        'profile_id': (profile or {}).get('id'),
        'criteria_results': results,
        'unmatched': unmatched,
        'reason': '；'.join(reasons),
    }


# ----------------------------------------------------------------------
# 等待期（S8：不参与资格打分）
# ----------------------------------------------------------------------
def compute_waiting_end(group: Mapping[str, Any], start_date: Any) -> date:
    """按 ``waiting_period_value/unit`` + ``waiting_start_rule`` 算起保日。

    HIRE_DATE / PERIOD_START = 自 start_date 起算等待期；
    FIRST_OF_MONTH = 等待期结束后取次月 1 日（等待期为 0 时取 start_date 次月 1 日）。
    """
    base = _as_date(start_date)
    if base is None:
        raise ValueError('%s: 等待期缺少起算日' % CODE_FIELD_INVALID)

    unit = str(group.get('waiting_period_unit') or 'DAY').upper()
    if unit not in _WAITING_UNITS:
        raise ValueError('%s: 未知等待期单位 %s' % (CODE_FIELD_INVALID, unit))
    value = int(group.get('waiting_period_value') or 0)
    if value < 0:
        raise ValueError('%s: 等待期不能为负（%s）' % (CODE_FIELD_INVALID, value))

    rule = str(group.get('waiting_start_rule') or 'HIRE_DATE').upper()
    if rule not in ('HIRE_DATE', 'PERIOD_START', 'FIRST_OF_MONTH'):
        raise ValueError('%s: 未知等待期起算规则 %s' % (CODE_FIELD_INVALID, rule))

    if unit in _UNIT_DAYS:
        end = base + timedelta(days=value * _UNIT_DAYS[unit])
    else:
        months = value * 12 if unit == 'YEAR' else value
        year = base.year + (base.month - 1 + months) // 12
        month = (base.month - 1 + months) % 12 + 1
        day = min(base.day, [31, 29 if year % 4 == 0 and (year % 100 or year % 400 == 0)
                             else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
        end = date(year, month, day)

    if rule == 'FIRST_OF_MONTH':
        if end.month == 12:
            return date(end.year + 1, 1, 1)
        return date(end.year, end.month + 1, 1)
    return end


# ----------------------------------------------------------------------
# IO：计划 / 家属资格
# ----------------------------------------------------------------------
def _profile_rows(conn, tenant_id: int, day: date, *,
                  plan_id: Any = None, group_id: Any = None) -> List[Dict[str, Any]]:
    column = 'benefit_plan_id' if plan_id is not None else 'benefit_group_id'
    target = plan_id if plan_id is not None else group_id
    return _rows(
        conn,
        'SELECT * FROM benefit_eligibility_profiles WHERE tenant_id = ? '
        'AND %s = ? AND status = ? AND effective_from <= ? '
        "AND COALESCE(NULLIF(effective_to, ''), '%s') >= ? ORDER BY id"
        % (column, _OPEN_END),
        (tenant_id, target, ACTIVE, day.isoformat(), day.isoformat()))


def _criteria_rows(conn, tenant_id: int, profile_id: Any) -> List[Dict[str, Any]]:
    return _rows(
        conn,
        'SELECT * FROM benefit_eligibility_criteria WHERE tenant_id = ? '
        'AND profile_id = ? ORDER BY sort_order, id',
        (tenant_id, profile_id))


def _single_profile(profile_rows: Sequence[Mapping[str, Any]],
                    label: str) -> Optional[Mapping[str, Any]]:
    if not profile_rows:
        return None
    if len(profile_rows) > 1:
        raise ValueError('%s: %s 命中 %d 个生效资格档案（%s）'
                         % (CODE_PROFILE_AMBIGUOUS, label, len(profile_rows),
                            ','.join(str(row['id']) for row in profile_rows)))
    return profile_rows[0]


def evaluate_plan_eligibility(conn, tenant_id: int, employee_id: Any,
                              employment_id: Any, plan_id: Any,
                              option_id: Any, as_of: Any) -> Dict[str, Any]:
    """计划资格：计划级 profile 优先，组级 profile 兜底；均无 → 视为通过。"""
    day = _as_date(as_of) or date.today()
    plan = _rows(conn, 'SELECT * FROM benefit_plans WHERE id = ? AND tenant_id = ?',
                 (plan_id, tenant_id))
    if not plan:
        raise ValueError('%s: 福利计划 %s 不存在'
                         % (plan_service.CODE_PLAN_NOT_FOUND, plan_id))

    group = plan_service.resolve_group(conn, tenant_id, employee_id,
                                       employment_id, day)
    profile = _single_profile(_profile_rows(conn, tenant_id, day, plan_id=plan_id),
                              '计划 %s' % plan_id)
    scope = 'PLAN'
    if profile is None:
        profile = _single_profile(
            _profile_rows(conn, tenant_id, day, group_id=group['id']),
            '福利组 %s' % group['id'])
        scope = 'GROUP'

    context = build_context(conn, tenant_id, employee_id, employment_id, day)
    if profile is None:
        result = {
            'eligible': True,
            'combine_logic': None,
            'profile_id': None,
            'profile_scope': None,
            'criteria_results': [],
            'unmatched': [],
            'reason': '',
        }
    else:
        result = evaluate_profile(profile, _criteria_rows(conn, tenant_id,
                                                          profile['id']), context)
        result['profile_scope'] = scope

    result.update({
        'plan_id': plan_id,
        'option_id': option_id,
        'group_id': group['id'],
        'as_of': day.isoformat(),
        'context': context,
    })
    return result


def evaluate_dependent_eligibility(conn, tenant_id: int, dependent_id: Any,
                                   plan_id: Any, as_of: Any) -> Dict[str, Any]:
    """家属资格：关系 × 选项覆盖对象 × 计划级年龄条件行。"""
    day = _as_date(as_of) or date.today()
    dependent = _rows(conn, 'SELECT * FROM dependents WHERE id = ? AND tenant_id = ?',
                      (dependent_id, tenant_id))
    if not dependent:
        raise ValueError('%s: 家属 %s 不存在'
                         % (CODE_DEPENDENT_NOT_ELIGIBLE, dependent_id))
    dependent = dependent[0]

    plan = _rows(conn, 'SELECT * FROM benefit_plans WHERE id = ? AND tenant_id = ?',
                 (plan_id, tenant_id))
    if not plan:
        raise ValueError('%s: 福利计划 %s 不存在'
                         % (plan_service.CODE_PLAN_NOT_FOUND, plan_id))

    relation = str(dependent.get('relationship_code') or '').upper()
    targets = [row['coverage_target'] for row in _rows(
        conn,
        'SELECT DISTINCT o.coverage_target FROM benefit_plan_options po '
        'JOIN benefit_options o ON o.id = po.option_id '
        'WHERE po.tenant_id = ? AND po.plan_id = ? AND o.status = ?',
        (tenant_id, plan_id, ACTIVE))] or ['EMPLOYEE']

    allowed_relations: List[str] = []
    for target in targets:
        relations = _COVERAGE_RELATIONS.get(str(target).upper(), None)
        if relations is None:
            allowed_relations = None
            break
        allowed_relations.extend(relations)

    if allowed_relations is not None and relation not in allowed_relations:
        raise ValueError('%s: 家属 %s 关系 %s 不在计划覆盖对象 %s 内'
                         % (CODE_DEPENDENT_NOT_ELIGIBLE, dependent_id,
                            relation or '空', ','.join(targets)))

    birth = _as_date(dependent.get('birth_date'))
    profile = _single_profile(_profile_rows(conn, tenant_id, day, plan_id=plan_id),
                              '计划 %s' % plan_id)
    profile_result = None
    if profile is not None:
        context = {'factors': {
            'AGE': _age_on(birth, day),
            'DEPENDENT_RELATIONSHIP': relation,
        }, 'as_of': day.isoformat()}
        profile_result = evaluate_profile(
            profile, _criteria_rows(conn, tenant_id, profile['id']), context)
        if not profile_result['eligible']:
            raise ValueError('%s: 家属 %s 未通过计划 %s 资格条件（%s）'
                             % (CODE_DEPENDENT_NOT_ELIGIBLE, dependent_id,
                                plan_id, profile_result['reason']))

    return {
        'eligible': True,
        'dependent_id': dependent_id,
        'plan_id': plan_id,
        'relationship_code': relation,
        'coverage_targets': targets,
        'profile_result': profile_result,
        'as_of': day.isoformat(),
    }


__all__ = [
    'CODE_DEPENDENT_NOT_ELIGIBLE', 'CODE_FIELD_INVALID', 'CODE_PROFILE_AMBIGUOUS',
    'CODE_PROFILE_NOT_FOUND', 'FIELD_CODES', 'build_context',
    'compute_waiting_end', 'evaluate_dependent_eligibility',
    'evaluate_plan_eligibility', 'evaluate_profile',
]