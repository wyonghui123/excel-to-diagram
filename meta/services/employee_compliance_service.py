# -*- coding: utf-8 -*-
"""人员合规只读校验服务（HCM 资质合规 P0-2 / 人员查重 P0-4 / 外派与外包准入）

依据: docs/specs/spec-hcm-person-qualification-mobility-outsourcing-2026-12-05.md
      §5.5 ④⑤（匹配与阻断）、§6.1 伪代码、§3.6（人员查重）、§15.2 校验接口

口径:
  · 纯函数: 调用方传入 sqlite3.Connection, 本模块只读, 不建连接、不 commit。
  · `can_assign` 按 §6.1 伪代码实现: 只有 `is_mandatory` 要求参与 allowed 判定;
    非强制要求不阻断, 但会以 `blocking=False` 的 reasons 返回（便于提示 gap）。
  · `person_match_check`: 强匹配 = `(id_type, id_number_hash)` 命中
    `person_identification`; 弱匹配 = 邮箱命中 `person_profile.email` 或
    `person_contact(contact_type='email')`。强匹配 `matched=True`（禁止新建 party），
    弱匹配只提示候选。
  · 偏差登记: `person_profile` 已按 D2-A 移除 `birth_date`，出生日期仅存在于
    `external_workers.birth_date`；因此 birth_date 只作为弱匹配候选的辅助标记
    （`birth_date_match`），不改变内部员工的强弱判定。
  · 法定资质（`is_legally_required`）要求 `verification_status='verified'`，
    否则硬阻断（C3：法定资质过期/未验证即失效）。
  · `mobility_readiness` 对应 §15.2 外派提交/生效前校验：派遣包覆盖开始日、
    签证/工作许可/居留许可按「人 + 国家」取最新有效件、编制归属显式、
    localization 必须有 host 雇佣、host_only/split 必须有 host 职位。
    平台无 position 主数据，host 职位仅校验外键已填（偏差登记）。
  · `external_onboarding_check` 对应 §15.2 外部人员入场上岗前校验：供应商
    关系有效、合同（engagement）已批准且在有效窗口、资质满足
    `external_engagement` 要求、分类评估未过期、未命中不再录用/重复身份。
  · `supplier_eligible` 对应 §15.2 供应商派工/结算准入：供应商 party 有效、
    vendor 关系 active、且存在有效资格结论（`supplier_qualification` 为唯一真源）。
    平台无供应商黑名单字段，黑名单不校验（偏差登记）。
"""
import json
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.resource_matching_service import (
    _fetch_all,
    _fetch_one,
    _normalize_date,
)

#: 持有状态中直接判定失效的三态
_INVALID_HOLDING_STATUS = ('expired', 'revoked', 'suspended')


class EmployeeComplianceError(ValueError):
    """合规校验参数错误。"""

    def __init__(self, message: str, code: str = 'INVALID_ARGUMENT'):
        super().__init__(message)
        self.code = code


def _scoped(conn, sql: str, params: List[Any], table: str):
    """按租户守卫追加 tenant_id（非租户表 / 旧库自动跳过）。"""
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=conn)
    return scoped_sql, tuple(scoped_params)


def _date_text(value: Any) -> Optional[str]:
    """把日期类值规范成 YYYY-MM-DD; 空值返回 None。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:10]


def _reason(code: str, qualification_code: str, message: str,
            blocking: bool) -> Dict[str, Any]:
    return {
        'code': code,
        'qualification_code': qualification_code,
        'message': message,
        'blocking': blocking,
    }


def _level_sequence(level_model: Any) -> List[str]:
    """解析资质等级模型 JSON，返回按低→高排序的等级值列表。"""
    if not level_model:
        return []
    try:
        data = json.loads(level_model) if isinstance(level_model, str) else level_model
    except (TypeError, ValueError):
        return []
    if isinstance(data, dict):
        data = data.get('levels') or data.get('items') or []
    if not isinstance(data, list):
        return []
    sequence: List[str] = []
    for item in data:
        if isinstance(item, str):
            sequence.append(item)
        elif isinstance(item, dict):
            value = (item.get('value') or item.get('code')
                     or item.get('label') or item.get('name'))
            if value is not None:
                sequence.append(str(value))
    return sequence


def _level_rank(level: Any, level_model: Any) -> Optional[int]:
    """把等级映射为可比较的序号; 无法解析返回 None。"""
    if level is None:
        return None
    text = str(level).strip()
    if not text:
        return None
    sequence = _level_sequence(level_model)
    if text in sequence:
        return sequence.index(text) + 1
    try:
        return int(text)
    except ValueError:
        return None


def _latest_holding(conn, person_id: int, qualification_code: str,
                    as_of: str) -> Optional[Dict[str, Any]]:
    """取 as_of 时点已签发的最新持有记录。"""
    sql = (
        'SELECT id, status, expiry_date, level, verification_status, issue_date '
        'FROM qualification_holdings '
        'WHERE holder_party_id = ? AND qualification_code = ? '
        'AND substr(issue_date, 1, 10) <= ? '
        'ORDER BY substr(issue_date, 1, 10) DESC, id DESC LIMIT 1'
    )
    sql, params = _scoped(
        conn, sql, [person_id, qualification_code, as_of],
        'qualification_holdings')
    return _fetch_one(conn, sql, params)


def _evaluate_requirement(conn, person_id: int, requirement: Dict[str, Any],
                          as_of: str) -> Optional[Dict[str, Any]]:
    """评估单条要求; 满足返回 None, 否则返回 reason（blocking 视强制/非强制）。"""
    code = requirement['qualification_code']
    mandatory = bool(requirement.get('is_mandatory'))
    blocking = mandatory

    definition_sql, definition_params = _scoped(
        conn,
        'SELECT code, name, is_legally_required, level_model, status '
        'FROM qualification_defs WHERE code = ?',
        [code], 'qualification_defs')
    definition = _fetch_one(conn, definition_sql, definition_params)
    display_name = (definition or {}).get('name') or code

    if definition is not None and (definition.get('status') or '').lower() == 'inactive':
        return _reason(
            'QUALIFICATION_DEF_RETIRED', code,
            '资质定义已停用：{0}'.format(display_name), False)

    holding = _latest_holding(conn, person_id, code, as_of)
    if holding is None:
        return _reason(
            'QUALIFICATION_MISSING', code,
            '缺少资质：{0}'.format(display_name), blocking)

    status = (holding.get('status') or '').lower()
    if status in _INVALID_HOLDING_STATUS:
        return _reason(
            'QUALIFICATION_{0}'.format(status.upper()), code,
            '资质{0}：{1}'.format(status, display_name), blocking)

    is_require_valid = requirement.get('is_require_valid')
    if is_require_valid is None or int(is_require_valid) != 0:
        expiry = _date_text(holding.get('expiry_date'))
        if expiry and expiry < as_of:
            return _reason(
                'QUALIFICATION_EXPIRED', code,
                '资质已过期：{0}（到期 {1}）'.format(display_name, expiry), blocking)

    min_level = requirement.get('min_level')
    if min_level:
        model = (definition or {}).get('level_model')
        got_rank = _level_rank(holding.get('level'), model)
        need_rank = _level_rank(min_level, model)
        if not holding.get('level'):
            return _reason(
                'QUALIFICATION_LEVEL_MISSING', code,
                '缺少资质等级：{0}（要求 {1}）'.format(display_name, min_level),
                blocking)
        if got_rank is not None and need_rank is not None and got_rank < need_rank:
            return _reason(
                'QUALIFICATION_LEVEL_INSUFFICIENT', code,
                '资质等级不足：{0}（当前 {1}，要求 {2}）'.format(
                    display_name, holding.get('level'), min_level),
                blocking)

    if definition is not None and definition.get('is_legally_required'):
        verification = (holding.get('verification_status') or '').lower()
        if verification != 'verified':
            return _reason(
                'QUALIFICATION_LEGALLY_UNVERIFIED', code,
                '法定资质未完成验证：{0}'.format(display_name), True)

    return None


def can_assign(conn, person_id: int, scope_type: str, scope_id: int,
               as_of_date: Any = None) -> Dict[str, Any]:
    """判断人员在指定作用域、指定时点能否上岗（§6.1 伪代码）。

    :param person_id: 人员 party(person) ID（= qualification_holdings.holder_party_id）
    :param scope_type: job / position / assignment / org / project / external_engagement
    :param scope_id: 作用域业务 ID（软引用）
    :param as_of_date: 业务日期，缺省为今天
    :return: {'allowed': bool, 'reasons': [{code, qualification_code, message, blocking, mandatory}]}
    """
    as_of = _normalize_date(as_of_date)
    sql = (
        'SELECT qualification_code, is_mandatory, min_level, is_require_valid '
        'FROM qualification_requirements '
        'WHERE scope_type = ? AND scope_id = ? '
        'AND substr(effective_start_date, 1, 10) <= ? '
        "AND (effective_end_date IS NULL OR effective_end_date = '' "
        'OR substr(effective_end_date, 1, 10) >= ?) '
        'ORDER BY qualification_code, effective_start_date'
    )
    sql, params = _scoped(
        conn, sql, [scope_type, scope_id, as_of, as_of],
        'qualification_requirements')
    requirements = _fetch_all(conn, sql, params)

    reasons: List[Dict[str, Any]] = []
    for requirement in requirements:
        reason = _evaluate_requirement(conn, person_id, requirement, as_of)
        if reason is None:
            continue
        reason['mandatory'] = bool(requirement.get('is_mandatory'))
        reasons.append(reason)

    return {
        'allowed': not any(item['blocking'] for item in reasons),
        'reasons': reasons,
    }


def _party_candidates(conn, party_ids: List[int]) -> Dict[int, Dict[str, Any]]:
    if not party_ids:
        return {}
    placeholders = ', '.join('?' for _ in party_ids)
    sql = (
        'SELECT id, code, name, party_type, status FROM parties '
        'WHERE id IN ({0})'.format(placeholders)
    )
    sql, params = _scoped(conn, sql, list(party_ids), 'parties')
    rows = _fetch_all(conn, sql, params)
    return {row['id']: row for row in rows
            if (row.get('party_type') or '') == 'person'}


def _employee_ids_by_party(conn, party_ids: List[int]) -> Dict[int, List[int]]:
    if not party_ids:
        return {}
    placeholders = ', '.join('?' for _ in party_ids)
    clause, clause_params = tenant_condition(
        'employees', conn, column_prefix='e.')
    sql = (
        'SELECT e.id, pp.party_id FROM employees e '
        'JOIN person_profiles pp ON pp.id = e.person_profile_id '
        'WHERE pp.party_id IN ({0})'.format(placeholders)
        + ((' AND ' + clause) if clause else '')
        + ' ORDER BY e.id'
    )
    result: Dict[int, List[int]] = {}
    for row in _fetch_all(conn, sql, tuple(party_ids) + tuple(clause_params)):
        result.setdefault(row['party_id'], []).append(row['id'])
    return result


def _external_worker_rows(conn, party_ids: List[int]) -> Dict[int, List[Dict[str, Any]]]:
    if not party_ids:
        return {}
    placeholders = ', '.join('?' for _ in party_ids)
    sql, params = _scoped(
        conn,
        'SELECT id, person_id, birth_date FROM external_workers '
        'WHERE person_id IN ({0}) ORDER BY id'.format(placeholders),
        list(party_ids), 'external_workers')
    result: Dict[int, List[Dict[str, Any]]] = {}
    for row in _fetch_all(conn, sql, params):
        result.setdefault(row['person_id'], []).append(row)
    return result


def person_match_check(conn, id_type: Optional[str] = None,
                       id_number_hash: Optional[str] = None,
                       email: Optional[str] = None,
                       birth_date: Any = None,
                       exclude_party_id: Optional[int] = None
                       ) -> Dict[str, Any]:
    """建 employee / external_worker 前的查重（§3.6 / §15.2）。

    :return: {'matched': bool, 'strength': 'strong'|'weak'|'none',
              'candidates': [{party_id, party_code, party_name, party_status,
                              match_on, strength, employee_ids,
                              external_worker_ids, birth_date_match}]}
    """
    has_hash = bool(id_number_hash)
    has_type = bool(id_type)
    if has_hash != has_type:
        raise EmployeeComplianceError(
            'id_type 与 id_number_hash 必须同时提供', 'INVALID_IDENTITY_INPUT')
    if not has_hash and not email:
        raise EmployeeComplianceError(
            '至少提供证件哈希或邮箱之一', 'INVALID_IDENTITY_INPUT')

    strong_ids: List[int] = []
    if has_hash:
        rows = _fetch_all(
            conn,
            'SELECT person_id FROM person_identifications '
            'WHERE id_type = ? AND id_number_hash = ?',
            (id_type, id_number_hash))
        strong_ids = [row['person_id'] for row in rows]

    weak_ids: List[int] = []
    if email:
        sql, params = _scoped(
            conn,
            'SELECT party_id AS person_id FROM person_profiles '
            'WHERE lower(email) = lower(?)',
            [email], 'person_profiles')
        weak_ids.extend(row['person_id'] for row in _fetch_all(conn, sql, params))
        weak_ids.extend(
            row['person_id'] for row in _fetch_all(
                conn,
                "SELECT person_id FROM person_contacts "
                "WHERE contact_type = 'email' AND lower(value) = lower(?)",
                (email,)))

    party_ids = sorted(set(strong_ids) | set(weak_ids))
    if exclude_party_id is not None:
        party_ids = [pid for pid in party_ids if pid != exclude_party_id]

    parties = _party_candidates(conn, party_ids)
    employee_map = _employee_ids_by_party(conn, list(parties))
    worker_map = _external_worker_rows(conn, list(parties))
    given_birth = _date_text(birth_date) if birth_date else None

    strong_set = set(strong_ids)
    candidates: List[Dict[str, Any]] = []
    for party_id in sorted(parties):
        party = parties[party_id]
        match_on: List[str] = []
        if party_id in strong_set:
            match_on.append('identification')
        if party_id in set(weak_ids):
            match_on.append('email')
        if not match_on:
            continue

        birth_match: Optional[bool] = None
        if given_birth:
            worker_births = [
                _date_text(row.get('birth_date'))
                for row in worker_map.get(party_id, [])
                if row.get('birth_date')
            ]
            if worker_births:
                birth_match = given_birth in worker_births

        candidates.append({
            'party_id': party_id,
            'party_code': party.get('code'),
            'party_name': party.get('name'),
            'party_status': party.get('status'),
            'match_on': match_on,
            'strength': 'strong' if 'identification' in match_on else 'weak',
            'employee_ids': employee_map.get(party_id, []),
            'external_worker_ids': [row['id'] for row in worker_map.get(party_id, [])],
            'birth_date_match': birth_match,
        })

    candidates.sort(key=lambda item: (item['strength'] != 'strong', item['party_id']))
    has_strong = any(item['strength'] == 'strong' for item in candidates)
    if has_strong:
        strength = 'strong'
    elif candidates:
        strength = 'weak'
    else:
        strength = 'none'

    return {
        'matched': has_strong,
        'strength': strength,
        'candidates': candidates,
    }


#: 创建链路需要执行人员查重的对象（§3.6「建人前置」）
PERSON_MATCH_CREATE_OBJECTS = ('employee', 'external_worker')


def _create_person_party_id(conn, object_id: str,
                            data: Dict[str, Any]) -> Optional[int]:
    """从待创建记录解析 party(person) id；非目标对象或缺引用返回 None。"""
    if object_id == 'external_worker':
        value = data.get('person_id')
        return int(value) if value not in (None, '') else None
    if object_id == 'employee':
        profile_id = data.get('person_profile_id')
        if profile_id in (None, ''):
            return None
        sql, params = _scoped(
            conn, 'SELECT party_id FROM person_profiles WHERE id = ?',
            [profile_id], 'person_profiles')
        row = _fetch_one(conn, sql, params)
        if not row or row.get('party_id') in (None, ''):
            return None
        return int(row['party_id'])
    return None


def _person_strong_identity(conn, party_id: int):
    """取人员最新一条证件的 (id_type, id_number_hash)；无证件返回 (None, None)。"""
    sql, params = _scoped(
        conn,
        'SELECT id_type, id_number_hash FROM person_identifications '
        'WHERE person_id = ? ORDER BY id DESC LIMIT 1',
        [party_id], 'person_identifications')
    row = _fetch_one(conn, sql, params)
    if not row:
        return None, None
    return row.get('id_type'), row.get('id_number_hash')


def check_create_person_duplicate(conn, object_id: str,
                                  data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """建 employee / external_worker 前人员查重（§3.6「建人前置」）。

    口径: 仅**强匹配**（同证件已挂到**其它** party）才阻断，返回拒绝信息；
    非目标对象、缺少人员引用、无证件或仅弱匹配（邮箱）都不阻断，返回 None。
    调用方据此避免同一自然人产生第二个 party（复用已有人员建档）。
    """
    if object_id not in PERSON_MATCH_CREATE_OBJECTS:
        return None
    try:
        party_id = _create_person_party_id(conn, object_id, data)
        if party_id is None:
            return None
        id_type, id_number_hash = _person_strong_identity(conn, party_id)
        if not (id_type and id_number_hash):
            return None
        result = person_match_check(
            conn, id_type=id_type, id_number_hash=id_number_hash,
            exclude_party_id=party_id)
    except Exception:
        # 查重是创建前的额外安全网：旧库无相关表/字段时 fail-open，不阻断主流程。
        return None
    if not result['matched']:
        return None
    duplicate = result['candidates'][0]
    return {
        'code': 'PERSON_IDENTITY_DUPLICATE',
        'message': '证件已关联其它人员（party id={0}），请复用已有人员建档，不得重复建人'.format(
            duplicate['party_id']),
        'party_id': party_id,
        'candidates': result['candidates'],
    }


# ------------------------------------------------ 外派 / 外包 / 供应商准入（§15.2）

#: 已结束的外派状态（§5.3 状态机）
_TERMINAL_ASSIGNMENT_STATUS = ('completed',)
#: 可用于跨境外派的证件类型（§3.2 / SS3）
_MOBILITY_ID_TYPES = ('visa', 'work_permit', 'residence_permit')
#: 编制归属要求 host 职位的取值（§5.3）
_HOST_POSITION_TREATMENTS = ('host_only', 'split')
#: 外部人员不可再入场的终态（SS13）
_TERMINAL_WORKER_STATUS = ('offboarding', 'inactive', 'blocked')
#: 合同已批准可派工的状态（SS13）
_APPROVED_ENGAGEMENT_STATUS = ('approved', 'active')


def _blocker(code: str, message: str, blocking: Optional[bool] = None,
             **detail) -> Dict[str, Any]:
    """构造校验结论项；blocking 仅在调用方关心时输出。"""
    item: Dict[str, Any] = {'code': code, 'message': message}
    if blocking is not None:
        item['blocking'] = blocking
    item.update(detail)
    return item


def _fetch_global_assignment(conn, global_assignment_id: int) -> Dict[str, Any]:
    sql, params = _scoped(
        conn,
        'SELECT id, person_id, assignment_type, host_employment_id, '
        'host_country, host_position_id, start_date, expected_end_date, '
        'status, headcount_treatment FROM global_assignments WHERE id = ?',
        [global_assignment_id], 'global_assignments')
    row = _fetch_one(conn, sql, params)
    if row is None:
        raise EmployeeComplianceError(
            '外派记录不存在: {0}'.format(global_assignment_id),
            'GLOBAL_ASSIGNMENT_NOT_FOUND')
    return row


def _package_covers(conn, global_assignment_id: int, start: str) -> bool:
    """派遣包是否覆盖外派开始日（assignment_package 为生效型附表）。"""
    sql, params = _scoped(
        conn,
        'SELECT id FROM assignment_packages '
        'WHERE global_assignment_id = ? '
        'AND substr(effective_start, 1, 10) <= ? '
        "AND (effective_end IS NULL OR effective_end = '' "
        'OR substr(effective_end, 1, 10) >= ?) LIMIT 1',
        [global_assignment_id, start, start], 'assignment_packages')
    return _fetch_one(conn, sql, params) is not None


def _identification_blocker(conn, person_id: int, host_country: Optional[str],
                            start: str) -> Optional[Dict[str, Any]]:
    """按「人 + 国家 + 签证/许可」取最新有效件；不合规返回 blocker。"""
    if not host_country:
        return _blocker(
            'HOST_COUNTRY_MISSING', '外派缺少 host 国家，无法校验签证/许可')

    placeholders = ', '.join('?' for _ in _MOBILITY_ID_TYPES)
    sql = (
        'SELECT id, id_type, status, expiry_date FROM person_identifications '
        "WHERE person_id = ? AND issuing_country = ? AND id_type IN ({0}) "
        'ORDER BY substr(issue_date, 1, 10) DESC, id DESC'.format(placeholders)
    )
    sql, params = _scoped(
        conn, sql, [person_id, host_country] + list(_MOBILITY_ID_TYPES),
        'person_identifications')
    rows = _fetch_all(conn, sql, params)

    for row in rows:
        expiry = _date_text(row.get('expiry_date'))
        if (row.get('status') or '').lower() == 'active' and expiry \
                and expiry >= start:
            return None

    if not rows:
        return _blocker(
            'MOBILITY_IDENTIFICATION_MISSING',
            '缺少 {0} 签发的签证/工作许可/居留许可'.format(host_country))

    latest = rows[0]
    if (latest.get('status') or '').lower() != 'active':
        return _blocker(
            'MOBILITY_IDENTIFICATION_INACTIVE',
            '签证/许可状态不可用：{0}（{1}）'.format(
                latest.get('status'), latest.get('id_type')))
    if not _date_text(latest.get('expiry_date')):
        return _blocker(
            'MOBILITY_IDENTIFICATION_EXPIRY_MISSING',
            '签证/许可缺少到期日：{0}'.format(latest.get('id_type')))
    return _blocker(
        'MOBILITY_IDENTIFICATION_EXPIRED',
        '签证/许可在开始日前已到期：{0}（到期 {1}）'.format(
            latest.get('id_type'), _date_text(latest.get('expiry_date'))))


def mobility_readiness(conn, global_assignment_id: int) -> Dict[str, Any]:
    """外派提交/生效前就绪校验（§6.2 ② / §15.2）。

    :return: {'ready': bool, 'blockers': [{code, message, ...}]}
    """
    assignment = _fetch_global_assignment(conn, global_assignment_id)
    blockers: List[Dict[str, Any]] = []

    status = (assignment.get('status') or '').lower()
    if status in _TERMINAL_ASSIGNMENT_STATUS:
        blockers.append(_blocker(
            'ASSIGNMENT_STATUS_INVALID',
            '外派已结束，不能再提交或生效：{0}'.format(status)))

    start = _date_text(assignment.get('start_date'))
    if not start:
        blockers.append(_blocker(
            'ASSIGNMENT_START_DATE_MISSING', '外派缺少开始日期，无法校验就绪状态'))
    else:
        end = _date_text(assignment.get('expected_end_date'))
        if end and end < start:
            blockers.append(_blocker(
                'ASSIGNMENT_DATE_INVALID',
                '外派预计结束日期早于开始日期：{0} < {1}'.format(end, start)))

    treatment = (assignment.get('headcount_treatment') or '').strip().lower()
    if not treatment:
        blockers.append(_blocker(
            'HEADCOUNT_TREATMENT_MISSING', '外派编制归属未显式设置（C5）'))
    elif treatment in _HOST_POSITION_TREATMENTS and not assignment.get('host_position_id'):
        blockers.append(_blocker(
            'HOST_POSITION_MISSING',
            '编制归属为 {0} 时必须指定 host 职位（§5.3）'.format(treatment)))

    if (assignment.get('assignment_type') or '').lower() == 'localization' \
            and not assignment.get('host_employment_id'):
        blockers.append(_blocker(
            'HOST_EMPLOYMENT_REQUIRED', '本地化外派必须指定 host 雇佣记录（§3.3）'))

    if start:
        if not _package_covers(conn, global_assignment_id, start):
            blockers.append(_blocker(
                'DISPATCH_PACKAGE_MISSING',
                '未配置覆盖 {0} 的派遣包（assignment_package）'.format(start)))
        if assignment.get('person_id') is not None:
            identification = _identification_blocker(
                conn, assignment['person_id'], assignment.get('host_country'), start)
            if identification is not None:
                blockers.append(identification)

    return {'ready': not blockers, 'blockers': blockers}


def _fetch_external_worker(conn, external_worker_id: int) -> Dict[str, Any]:
    sql, params = _scoped(
        conn,
        'SELECT id, supplier_party_id, person_id, engagement_id, start_date, '
        'end_date, status, classification_status, classification_review_date, '
        'is_do_not_rehire FROM external_workers WHERE id = ?',
        [external_worker_id], 'external_workers')
    row = _fetch_one(conn, sql, params)
    if row is None:
        raise EmployeeComplianceError(
            '外部人员记录不存在: {0}'.format(external_worker_id),
            'EXTERNAL_WORKER_NOT_FOUND')
    return row


def _supplier_blockers(conn, supplier_party_id: Optional[int],
                       blockers: List[Dict[str, Any]]) -> None:
    """校验供应商 party 有效且存在 active 的 vendor 关系。"""
    if not supplier_party_id:
        blockers.append(_blocker(
            'SUPPLIER_MISSING', '外部人员未关联供应商（supplier_party_id 为空）'))
        return

    sql, params = _scoped(
        conn, 'SELECT id, name, status FROM parties WHERE id = ?',
        [supplier_party_id], 'parties')
    party = _fetch_one(conn, sql, params)
    if party is None or (party.get('status') or '').lower() != 'active':
        blockers.append(_blocker(
            'SUPPLIER_INVALID', '供应商主体不存在或非 active：{0}'.format(
                supplier_party_id)))
        return

    sql, params = _scoped(
        conn,
        "SELECT id FROM party_relations WHERE party2_id = ? "
        "AND role = 'vendor' AND status = 'active' LIMIT 1",
        [supplier_party_id], 'party_relations')
    if _fetch_one(conn, sql, params) is None:
        blockers.append(_blocker(
            'SUPPLIER_RELATION_INACTIVE',
            '供应商 {0} 无 active 的 vendor 关系'.format(party.get('name') or supplier_party_id)))


def _engagement_blockers(conn, worker: Dict[str, Any],
                         blockers: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """校验合同有效并返回合同记录（用于资质按 external_engagement 校验）。"""
    engagement_id = worker.get('engagement_id')
    if not engagement_id:
        blockers.append(_blocker(
            'ENGAGEMENT_REQUIRED', '外部人员未关联合同（engagement_id），无法校验资质'))
        return None

    sql, params = _scoped(
        conn,
        'SELECT id, supplier_party_id, status, start_date, end_date '
        'FROM engagements WHERE id = ?',
        [engagement_id], 'engagements')
    engagement = _fetch_one(conn, sql, params)
    if engagement is None:
        blockers.append(_blocker(
            'ENGAGEMENT_NOT_FOUND', '合同不存在：{0}'.format(engagement_id)))
        return None

    status = (engagement.get('status') or '').lower()
    if status not in _APPROVED_ENGAGEMENT_STATUS:
        blockers.append(_blocker(
            'ENGAGEMENT_NOT_APPROVED',
            '合同未批准或已终止：{0}'.format(status or 'unknown')))

    supplier_id = worker.get('supplier_party_id')
    if supplier_id and engagement.get('supplier_party_id') \
            and engagement['supplier_party_id'] != supplier_id:
        blockers.append(_blocker(
            'ENGAGEMENT_SUPPLIER_MISMATCH',
            '合同供应商与外部人员所属供应商不一致（合同 {0} / 人员 {1}）'.format(
                engagement['supplier_party_id'], supplier_id)))

    worker_start = _date_text(worker.get('start_date'))
    engagement_start = _date_text(engagement.get('start_date'))
    engagement_end = _date_text(engagement.get('end_date'))
    if worker_start and engagement_start and worker_start < engagement_start:
        blockers.append(_blocker(
            'ENGAGEMENT_WINDOW_INVALID',
            '人员开始日期早于合同开始日期：{0} < {1}'.format(
                worker_start, engagement_start)))
    elif worker_start and engagement_end and worker_start > engagement_end:
        blockers.append(_blocker(
            'ENGAGEMENT_WINDOW_INVALID',
            '人员开始日期晚于合同结束日期：{0} > {1}'.format(
                worker_start, engagement_end)))
    return engagement


def _classification_blockers(worker: Dict[str, Any], as_of: str,
                             blockers: List[Dict[str, Any]]) -> None:
    """校验用工分类评估未过期（§5.4 入场守卫）。"""
    status = (worker.get('classification_status') or '').lower()
    review = _date_text(worker.get('classification_review_date'))

    if status == 'pending_review':
        blockers.append(_blocker(
            'CLASSIFICATION_PENDING', '用工分类评估尚未完成（pending_review）'))
        return
    if status in ('contractor', 'employee_like'):
        if not review:
            blockers.append(_blocker(
                'CLASSIFICATION_REVIEW_MISSING', '用工分类缺少复核日期'))
        elif review < as_of:
            blockers.append(_blocker(
                'CLASSIFICATION_REVIEW_EXPIRED',
                '用工分类复核已过期：{0} < {1}'.format(review, as_of)))


def _do_not_rehire_blockers(conn, worker: Dict[str, Any],
                            blockers: List[Dict[str, Any]]) -> None:
    if worker.get('is_do_not_rehire'):
        blockers.append(_blocker(
            'DO_NOT_REHIRE', '外部人员标记为不再录用（is_do_not_rehire）'))
        return

    sql, params = _scoped(
        conn,
        "SELECT id FROM do_not_rehires WHERE status = 'active' "
        'AND (person_id = ? OR external_worker_id = ?) LIMIT 1',
        [worker.get('person_id'), worker.get('id')], 'do_not_rehires')
    if _fetch_one(conn, sql, params) is not None:
        blockers.append(_blocker(
            'DO_NOT_REHIRE', '命中不再录用记录（is_do_not_rehire）'))


def _duplicate_identity_blockers(conn, person_id: Optional[int],
                                 blockers: List[Dict[str, Any]]) -> None:
    """同一证件 hash 挂到多个 party 时阻断入场（SS19/SS21）。"""
    if not person_id:
        return
    sql, params = _scoped(
        conn,
        'SELECT a.id_number_hash, b.person_id AS other_person_id '
        'FROM person_identifications a '
        'JOIN person_identifications b ON b.id_number_hash = a.id_number_hash '
        'AND b.person_id <> a.person_id '
        "WHERE a.person_id = ? AND a.id_number_hash IS NOT NULL "
        "AND a.id_number_hash <> '' LIMIT 1",
        [person_id], 'person_identifications')
    row = _fetch_one(conn, sql, params)
    if row is not None:
        blockers.append(_blocker(
            'DUPLICATE_PERSON_IDENTIFICATION',
            '证件已存在于其他人员（party {0}），需先走人员合并（SS22）'.format(
                row['other_person_id']),
            duplicate_party_id=row['other_person_id']))


def external_onboarding_check(conn, external_worker_id: int) -> Dict[str, Any]:
    """外部人员入场上岗前校验（§5.4 / §6.3 / §15.2）。

    :return: {'ready': bool, 'blockers': [{code, message, ...}]}
    """
    worker = _fetch_external_worker(conn, external_worker_id)
    blockers: List[Dict[str, Any]] = []
    as_of = _date_text(worker.get('start_date')) or _normalize_date(None)
    person_id = worker.get('person_id')

    status = (worker.get('status') or '').lower()
    if status in _TERMINAL_WORKER_STATUS:
        blockers.append(_blocker(
            'WORKER_STATUS_INVALID',
            '外部人员当前状态不可入场：{0}'.format(status)))
    if not person_id:
        blockers.append(_blocker(
            'PERSON_IDENTITY_MISSING', '外部人员缺少身份锚 person_id（SS21）'))

    _supplier_blockers(conn, worker.get('supplier_party_id'), blockers)
    engagement = _engagement_blockers(conn, worker, blockers)
    if engagement is not None and person_id:
        result = can_assign(
            conn, person_id, 'external_engagement', engagement['id'], as_of)
        for reason in result['reasons']:
            if not reason.get('blocking'):
                continue
            blockers.append(_blocker(
                reason['code'], reason['message'],
                qualification_code=reason.get('qualification_code')))

    _classification_blockers(worker, as_of, blockers)
    _do_not_rehire_blockers(conn, worker, blockers)
    _duplicate_identity_blockers(conn, person_id, blockers)

    return {'ready': not blockers, 'blockers': blockers}


def _supplier_reason(code: str, message: str, blocking: bool = True,
                     **detail) -> Dict[str, Any]:
    return _blocker(code, message, blocking=blocking, **detail)


def _active_supplier_relations(conn, supplier_party_id: int) -> List[int]:
    sql, params = _scoped(
        conn,
        "SELECT id FROM party_relations WHERE party2_id = ? "
        "AND role = 'vendor' AND status = 'active' ORDER BY id",
        [supplier_party_id], 'party_relations')
    return [row['id'] for row in _fetch_all(conn, sql, params)]


def _supplier_qualification_decision(conn, relation_ids: List[int],
                                     as_of: str) -> Optional[Dict[str, Any]]:
    """取 as_of 时点有效资格结论中优先级最高的一条（合格 > 有条件合格 > 不合格）。"""
    if not relation_ids:
        return None
    placeholders = ', '.join('?' for _ in relation_ids)
    sql = (
        "SELECT qualification_no, decision, valid_to FROM supplier_qualification "
        "WHERE relation_id IN ({0}) AND status = 'active' "
        'AND substr(valid_from, 1, 10) <= ? '
        "AND (valid_to IS NULL OR valid_to = '' "
        'OR substr(valid_to, 1, 10) >= ?) '
        'ORDER BY id DESC'.format(placeholders)
    )
    sql, params = _scoped(
        conn, sql, list(relation_ids) + [as_of, as_of], 'supplier_qualification')
    rows = _fetch_all(conn, sql, params)
    if not rows:
        return None
    priority = {'qualified': 3, 'conditionally_qualified': 2, 'not_qualified': 1}
    rows.sort(key=lambda row: priority.get(
        (row.get('decision') or '').lower(), 0), reverse=True)
    return rows[0]


def supplier_eligible(conn, supplier_id: int,
                      as_of_date: Any = None) -> Dict[str, Any]:
    """供应商派工/结算准入校验（§15.2）。

    :param supplier_id: 供应商 party ID（= party_relations.party2_id）
    :param as_of_date: 业务日期，缺省为今天
    :return: {'eligible': bool, 'reasons': [{code, message, blocking, ...}]}
    """
    as_of = _normalize_date(as_of_date)
    sql, params = _scoped(
        conn, 'SELECT id, code, name, status FROM parties WHERE id = ?',
        [supplier_id], 'parties')
    party = _fetch_one(conn, sql, params)
    if party is None:
        return {'eligible': False, 'reasons': [_supplier_reason(
            'SUPPLIER_NOT_FOUND', '供应商不存在：{0}'.format(supplier_id))]}

    reasons: List[Dict[str, Any]] = []
    if (party.get('status') or '').lower() != 'active':
        reasons.append(_supplier_reason(
            'SUPPLIER_INACTIVE', '供应商主体非 active：{0}'.format(
                party.get('status'))))

    relation_ids = _active_supplier_relations(conn, supplier_id)
    if not relation_ids:
        reasons.append(_supplier_reason(
            'SUPPLIER_RELATION_INACTIVE', '供应商无 active 的 vendor 关系'))
    else:
        decision = _supplier_qualification_decision(conn, relation_ids, as_of)
        verdict = ((decision or {}).get('decision') or '').lower()
        if verdict == 'qualified':
            pass
        elif verdict == 'conditionally_qualified':
            reasons.append(_supplier_reason(
                'SUPPLIER_CONDITIONALLY_QUALIFIED',
                '供应商为有条件合格：{0}'.format(
                    decision.get('qualification_no') or ''),
                blocking=False))
        elif verdict == 'not_qualified':
            reasons.append(_supplier_reason(
                'SUPPLIER_NOT_QUALIFIED', '供应商资格结论为不合格'))
        else:
            reasons.append(_supplier_reason(
                'SUPPLIER_NOT_QUALIFIED',
                '缺少在 {0} 有效的供应商资格结论'.format(as_of)))

    return {
        'eligible': not any(reason['blocking'] for reason in reasons),
        'reasons': reasons,
    }