# -*- coding: utf-8 -*-
"""HCM 合规事实与准入评估（M3-3）。

依据: docs/specs/spec-hcm-compliance-subdomain-2026-12-09.md
      §4 评估语义 / §5 派生状态 / §6 事件 / §7 服务清单 / §9 到期扫描

口径:
  · 合规是**事实记录**，不是投影；``expired`` 只由 ``effective_status`` 读时派生，
    永不落库。
  · 类型由 ``compliance_defs.compliance_type`` 单一决定，事实表只存
    ``compliance_code``，服务内不再写第二套类型开关。
  · ``holder_party_id`` 统一指向 party person，内部员工与外部人员同表。
  · 准入阻断唯一入口 ``evaluate_compliance``，由
    ``hcm_downstream.staffing_gate`` 合并；闸门只返回结论码，不泄露报告 /
    限制说明等隐私字段。
  · 状态变更（完成 / 签发 / 撤销）写 outbox，payload 过
    ``hcm_downstream.validate_event_payload``；``scan_expiring`` 只读返回清单，
    不写库、不发事件。
  · 纯函数风格：接收 ``sqlite3.Connection``，不建连接、不 commit，事务由调用方控制。
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

from meta.core.contracts.hcm_downstream import validate_event_payload
from meta.core.event_names import (
    COMPLIANCE_BACKGROUND_CHECK_COMPLETED,
    COMPLIANCE_HEALTH_EXAM_COMPLETED,
    COMPLIANCE_PERMIT_ISSUED,
    COMPLIANCE_PERMIT_REVOKED,
)
from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.tenant_sql_guard import apply_tenant_scope

EVENT_APP_ID = 'platform'

BACKGROUND_CHECK_MISSING = 'BACKGROUND_CHECK_MISSING'
BACKGROUND_CHECK_FAILED = 'BACKGROUND_CHECK_FAILED'
BACKGROUND_CHECK_EXPIRED = 'BACKGROUND_CHECK_EXPIRED'
BACKGROUND_CHECK_CONDITIONAL = 'BACKGROUND_CHECK_CONDITIONAL'
HEALTH_EXAM_MISSING = 'HEALTH_EXAM_MISSING'
HEALTH_UNFIT = 'HEALTH_UNFIT'
HEALTH_RESTRICTED = 'HEALTH_RESTRICTED'
HEALTH_EXPIRED = 'HEALTH_EXPIRED'
SAFETY_PERMIT_MISSING = 'SAFETY_PERMIT_MISSING'
SAFETY_PERMIT_EXPIRED = 'SAFETY_PERMIT_EXPIRED'
SAFETY_PERMIT_REVOKED = 'SAFETY_PERMIT_REVOKED'
SAFETY_PERMIT_SUSPENDED = 'SAFETY_PERMIT_SUSPENDED'

#: §4.2 全量 reason code；与枚举 ``compliance_reason_code`` 保持一致
COMPLIANCE_REASON_CODES = (
    BACKGROUND_CHECK_MISSING,
    BACKGROUND_CHECK_FAILED,
    BACKGROUND_CHECK_EXPIRED,
    BACKGROUND_CHECK_CONDITIONAL,
    HEALTH_EXAM_MISSING,
    HEALTH_UNFIT,
    HEALTH_RESTRICTED,
    HEALTH_EXPIRED,
    SAFETY_PERMIT_MISSING,
    SAFETY_PERMIT_EXPIRED,
    SAFETY_PERMIT_REVOKED,
    SAFETY_PERMIT_SUSPENDED,
)

_BACKGROUND_STATUSES = ('requested', 'in_progress', 'completed', 'cancelled')
_BACKGROUND_RESULTS = ('pass', 'conditional', 'fail')
_HEALTH_EXAM_TYPES = ('pre_employment', 'periodic', 'post_transfer', 'exit')
_HEALTH_FITNESS = ('fit', 'fit_with_restriction', 'unfit')
_PERMIT_SCOPE_TYPES = ('site', 'org_unit', 'position')


class ComplianceRecordError(ValueError):
    """合规事实写入 / 读取参数错误。"""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _tenant_scoped(conn, sql: str, params: List[Any], table: str):
    """按租户守卫追加 tenant_id（非租户表 / 旧库自动跳过）。"""
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=conn)
    return scoped_sql, tuple(scoped_params)


def _tenant_scoped_execute(conn, sql: str, params: Optional[List[Any]] = None):
    """执行写语句；本组事实表无 tenant_id，与 ``_tenant_scoped`` 同口径降级。"""
    return conn.execute(sql, list(params or []))


def _tenant_scoped_rows(conn, sql: str, params: Optional[List[Any]] = None,
                        table: str = '') -> List[Dict[str, Any]]:
    scoped_sql, scoped_params = _tenant_scoped(conn, sql, list(params or []), table)
    cursor = conn.execute(scoped_sql, scoped_params)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _tenant_scoped_one(conn, sql: str, params: Optional[List[Any]] = None,
                       table: str = '') -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_rows(conn, sql, params, table)
    return rows[0] if rows else None


def _table_exists(conn, table: str) -> bool:
    row = _tenant_scoped_one(
        conn,
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        [table], 'sqlite_master')
    return row is not None


def _emit_event(conn, event_name: str, entity: str, entity_id: int,
                payload: Dict[str, Any], fingerprint: Any = None) -> None:
    """状态变更写 outbox（同事务、不 commit）；精简库无 outbox 表时跳过。

    payload 先过 ``hcm_downstream.validate_event_payload``，保证事件字段与
    下游契约（含排班订阅）一致；事件名在 ``event_names.ALL_EVENTS`` 登记。
    """
    if not _table_exists(conn, 'event_outbox'):
        return
    validate_event_payload(event_name, payload)
    enqueue_event(
        conn,
        PublisherContract(
            app_id=EVENT_APP_ID, name=event_name, entity=entity,
            trigger='event', payload=tuple(payload.keys())),
        entity_id=entity_id,
        payload=payload,
        transaction_id='%s:%s' % (event_name, entity_id),
        dedupe_key=build_dedupe_key(event_name, entity, entity_id, fingerprint),
    )


def _date_text(value: Any) -> Optional[str]:
    """把日期类值规范成 YYYY-MM-DD；空值返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return text[:10] if text else None


def _as_of_text(value: Any) -> str:
    return _date_text(value) or date.today().isoformat()


def _now_text() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _flag(row: Dict[str, Any], name: str, default: bool = False) -> bool:
    value = row.get(name)
    return default if value is None else bool(value)


def _reason(code: str, compliance_code: str, requirement_type: str,
            message: str, blocking: bool, mandatory: bool) -> Dict[str, Any]:
    """结论码 + 最小上下文；不含 document_id / 诊断 / 限制说明。"""
    return {
        'code': code,
        'domain': 'compliance',
        'compliance_code': compliance_code,
        'requirement_type': requirement_type,
        'message': message,
        'blocking': bool(blocking),
        'mandatory': bool(mandatory),
    }


# ── 派生状态 ────────────────────────────────────────────────────────────────

def effective_status(record_type: str, record: Dict[str, Any],
                     as_of: Any = None) -> str:
    """按日期派生背调 / 体检 / 许可的读时状态；``expired`` 只出现在返回值。"""
    as_of_text = _as_of_text(as_of)
    rtype = (record_type or '').strip()

    if rtype in ('background', 'background_check'):
        if (record.get('status') or '').strip() == 'cancelled':
            return 'cancelled'
        if not _date_text(record.get('completed_at')):
            return ('in_progress'
                    if (record.get('status') or '').strip() == 'in_progress'
                    else 'requested')
        valid_until = _date_text(record.get('valid_until'))
        return 'completed' if (not valid_until or valid_until >= as_of_text) \
            else 'expired'

    if rtype in ('health', 'health_exam'):
        exam_date = _date_text(record.get('exam_date'))
        valid_until = _date_text(record.get('valid_until'))
        if exam_date and exam_date > as_of_text:
            return 'planned'
        if valid_until and valid_until < as_of_text:
            return 'expired'
        return 'valid'

    if rtype in ('permit', 'safety_permit'):
        revoked_at = _date_text(record.get('revoked_at'))
        if revoked_at and revoked_at <= as_of_text:
            return 'revoked'
        suspended_at = _date_text(record.get('suspended_at'))
        resumed_at = _date_text(record.get('resumed_at'))
        if suspended_at and suspended_at <= as_of_text \
                and (not resumed_at or resumed_at > as_of_text):
            return 'suspended'
        valid_from = _date_text(record.get('valid_from'))
        valid_to = _date_text(record.get('valid_to'))
        if valid_from and as_of_text < valid_from:
            return 'planned'
        if valid_to and as_of_text >= valid_to:
            return 'expired'
        return 'active'

    raise ComplianceRecordError(
        'compliance_record_type_invalid', '未知合规记录类型: %s' % record_type)


# ── 准入评估 ────────────────────────────────────────────────────────────────

def _eval_background(conn, requirement: Dict[str, Any], person_id: int,
                     as_of_text: str) -> Optional[Dict[str, Any]]:
    code = requirement['compliance_code']
    mandatory = _flag(requirement, 'is_mandatory', True)
    rows = _tenant_scoped_rows(
        conn,
        'SELECT * FROM background_checks '
        'WHERE holder_party_id = ? AND compliance_code = ? '
        'ORDER BY completed_at DESC, id DESC',
        [person_id, code], 'background_checks')
    completed = [row for row in rows
                 if _date_text(row.get('completed_at'))
                 and _date_text(row.get('completed_at')) <= as_of_text]
    valid = [row for row in completed
             if not _date_text(row.get('valid_until'))
             or _date_text(row.get('valid_until')) >= as_of_text]

    if valid:
        result = (valid[0].get('result') or '').strip()
        if result == 'pass':
            return None
        if result == 'fail':
            return _reason(BACKGROUND_CHECK_FAILED, code, 'background',
                           '背景调查结论为不通过', True, mandatory)
        if result == 'conditional':
            allowed = _flag(requirement, 'is_conditional_allowed', True)
            return _reason(BACKGROUND_CHECK_CONDITIONAL, code, 'background',
                           '背景调查为有条件通过',
                           mandatory and not allowed, mandatory)
        return _reason(BACKGROUND_CHECK_MISSING, code, 'background',
                       '背景调查尚未形成结论', mandatory, mandatory)

    if completed:
        valid_required = _flag(requirement, 'is_valid_required', True)
        return _reason(BACKGROUND_CHECK_EXPIRED, code, 'background',
                       '背景调查结论已过期', mandatory and valid_required,
                       mandatory)

    return _reason(BACKGROUND_CHECK_MISSING, code, 'background',
                   '缺少背景调查记录', mandatory, mandatory)


def _factor_fitness(factor: Optional[Dict[str, Any]],
                    exam: Dict[str, Any]) -> str:
    override = (factor or {}).get('result')
    if isinstance(override, str) and override.strip() in _HEALTH_FITNESS:
        return override.strip()
    return (exam.get('fitness') or '').strip()


def _eval_health(conn, requirement: Dict[str, Any], person_id: int,
                 as_of_text: str) -> Optional[Dict[str, Any]]:
    code = requirement['compliance_code']
    mandatory = _flag(requirement, 'is_mandatory', True)
    exams = _tenant_scoped_rows(
        conn,
        'SELECT * FROM occupational_health_exams '
        'WHERE holder_party_id = ? '
        'ORDER BY exam_date DESC, id DESC',
        [person_id], 'occupational_health_exams')

    matched: List[Dict[str, Any]] = []
    expired = False
    for exam in exams:
        exam_date = _date_text(exam.get('exam_date'))
        if not exam_date or exam_date > as_of_text:
            continue
        factors = _tenant_scoped_rows(
            conn,
            'SELECT * FROM occupational_health_exam_factors WHERE exam_id = ?',
            [exam['id']], 'occupational_health_exam_factors')
        factor = next((item for item in factors
                       if item.get('factor_code') == code), None)
        if factor is None:
            continue
        valid_until = _date_text(exam.get('valid_until'))
        if valid_until and valid_until < as_of_text:
            expired = True
            continue
        matched.append({'exam': exam, 'factor': factor})

    if matched:
        item = matched[0]
        fitness = _factor_fitness(item['factor'], item['exam'])
        if fitness == 'unfit':
            return _reason(HEALTH_UNFIT, code, 'health_factor',
                           '职业健康检查结论为不适宜', True, mandatory)
        if fitness == 'fit_with_restriction':
            allowed = _flag(requirement, 'is_restriction_allowed', False)
            return _reason(HEALTH_RESTRICTED, code, 'health_factor',
                           '职业健康检查结论为带限制',
                           mandatory and not allowed, mandatory)
        return None

    if expired:
        valid_required = _flag(requirement, 'is_valid_required', True)
        return _reason(HEALTH_EXPIRED, code, 'health_factor',
                       '职业健康检查已过期', mandatory and valid_required,
                       mandatory)

    return _reason(HEALTH_EXAM_MISSING, code, 'health_factor',
                   '缺少覆盖该危害因素的职业健康检查', mandatory, mandatory)


def _org_covers(conn, ancestor_id: Any, descendant_id: Any,
                as_of_text: str) -> bool:
    if not _table_exists(conn, 'org_hierarchy'):
        return False
    row = _tenant_scoped_one(
        conn,
        'SELECT 1 FROM org_hierarchy WHERE ancestor_id = ? AND descendant_id = ? '
        'AND substr(effective_start_date, 1, 10) <= ? '
        "AND (effective_end_date IS NULL OR effective_end_date = '' "
        'OR substr(effective_end_date, 1, 10) > ?)',
        [ancestor_id, descendant_id, as_of_text, as_of_text], 'org_hierarchy')
    return row is not None


def _permit_scope_covers(conn, permit: Dict[str, Any],
                         requirement: Dict[str, Any], as_of_text: str) -> bool:
    permit_scope = (permit.get('scope_type') or '').strip()
    requirement_scope = (requirement.get('scope_type') or '').strip()
    if permit_scope == requirement_scope \
            and permit.get('scope_id') == requirement.get('scope_id'):
        return True
    if permit_scope == 'org_unit' and requirement_scope == 'org_unit':
        return _org_covers(conn, permit.get('scope_id'),
                           requirement.get('scope_id'), as_of_text)
    return False


def _eval_permit(conn, requirement: Dict[str, Any], person_id: int,
                 as_of_text: str) -> Optional[Dict[str, Any]]:
    code = requirement['compliance_code']
    mandatory = _flag(requirement, 'is_mandatory', True)
    permits = _tenant_scoped_rows(
        conn,
        'SELECT * FROM safety_permits '
        'WHERE holder_party_id = ? AND compliance_code = ? '
        'ORDER BY valid_from DESC, id DESC',
        [person_id, code], 'safety_permits')

    started = [
        permit for permit in permits
        if _permit_scope_covers(conn, permit, requirement, as_of_text)
        and _date_text(permit.get('valid_from'))
        and _date_text(permit.get('valid_from')) <= as_of_text
    ]
    if not started:
        return _reason(SAFETY_PERMIT_MISSING, code, 'permit',
                       '缺少有效的安全作业许可', mandatory, mandatory)

    statuses = [effective_status('permit', permit, as_of_text)
                for permit in started]
    if 'active' in statuses:
        return None
    if 'revoked' in statuses:
        return _reason(SAFETY_PERMIT_REVOKED, code, 'permit',
                       '安全作业许可已被撤销', True, mandatory)
    if 'suspended' in statuses:
        return _reason(SAFETY_PERMIT_SUSPENDED, code, 'permit',
                       '安全作业许可处于暂停状态', True, mandatory)
    return _reason(SAFETY_PERMIT_EXPIRED, code, 'permit',
                   '安全作业许可已过期', True, mandatory)


def evaluate_compliance(conn, person_id: int, scope_type: str,
                        scope_id: int,
                        as_of: Any = None) -> Dict[str, Any]:
    """评估 person 在 scope 上 as_of 时点的合规准入（只读）。

    :return: {'allowed': bool, 'reasons': [{code, domain, compliance_code,
        requirement_type, message, blocking, mandatory}]}
    """
    as_of_text = _as_of_text(as_of)
    if not (_table_exists(conn, 'compliance_requirements')
            and _table_exists(conn, 'compliance_defs')):
        return {'allowed': True, 'reasons': []}

    requirements = _tenant_scoped_rows(
        conn,
        'SELECT r.*, d.compliance_type AS compliance_type '
        'FROM compliance_requirements r '
        'LEFT JOIN compliance_defs d ON d.code = r.compliance_code '
        'WHERE r.scope_type = ? AND r.scope_id = ? '
        'AND substr(r.effective_start_date, 1, 10) <= ? '
        "AND (r.effective_end_date IS NULL OR r.effective_end_date = '' "
        'OR substr(r.effective_end_date, 1, 10) > ?) '
        'ORDER BY r.id',
        [scope_type, scope_id, as_of_text, as_of_text],
        'compliance_requirements')

    evaluators = {
        'background': _eval_background,
        'health_factor': _eval_health,
        'permit': _eval_permit,
    }
    reasons: List[Dict[str, Any]] = []
    for requirement in requirements:
        evaluator = evaluators.get(
            (requirement.get('compliance_type') or '').strip())
        if evaluator is None:
            continue
        reason = evaluator(conn, requirement, person_id, as_of_text)
        if reason is not None:
            reasons.append(reason)

    return {
        'allowed': not any(item['blocking'] for item in reasons),
        'reasons': reasons,
    }


# ── 事实写入（不 commit） ────────────────────────────────────────────────────

def _assert_def_type(conn, compliance_code: str, expected: str) -> None:
    """码表存在时校验类型；码表缺失（精简库）跳过。"""
    if not _table_exists(conn, 'compliance_defs'):
        return
    row = _tenant_scoped_one(conn,
               'SELECT compliance_type FROM compliance_defs WHERE code = ?',
               [compliance_code], 'compliance_defs')
    if row is None:
        return
    actual = (row.get('compliance_type') or '').strip()
    if actual != expected:
        raise ComplianceRecordError(
            'compliance_def_type_mismatch',
            '%s 的类型为 %s，期望 %s' % (compliance_code, actual, expected))


def _assert_option(value: Any, allowed: Iterable[str], code: str,
                   field: str) -> str:
    text = (value or '').strip()
    if text not in allowed:
        raise ComplianceRecordError(
            code, '%s 取值非法: %s' % (field, value))
    return text


def request_background_check(conn, holder_party_id: int, compliance_code: str,
                             provider: Optional[str] = None,
                             requested_at: Any = None,
                             process_instance_id: Optional[int] = None,
                             remark: Optional[str] = None) -> int:
    """登记背调请求（status=requested），返回记录 id。"""
    _assert_def_type(conn, compliance_code, 'background')
    now = _now_text()
    cursor = _tenant_scoped_execute(
        conn,
        'INSERT INTO background_checks (holder_party_id, compliance_code, '
        'provider, status, requested_at, process_instance_id, remark, '
        'created_at, updated_at) '
        "VALUES (?, ?, ?, 'requested', ?, ?, ?, ?, ?)",
        [holder_party_id, compliance_code, provider,
         _as_of_text(requested_at), process_instance_id, remark, now, now])
    return cursor.lastrowid


def complete_background_check(conn, check_id: int, result: str,
                              completed_at: Any = None,
                              valid_until: Any = None,
                              conditions: Optional[str] = None,
                              document_id: Optional[int] = None) -> None:
    """登记背调结论（status=completed）；``result`` 必填。"""
    result_text = _assert_option(
        result, _BACKGROUND_RESULTS, 'compliance_background_result_invalid',
        'result')
    row = _tenant_scoped_one(conn, 'SELECT id FROM background_checks WHERE id = ?',
               [check_id], 'background_checks')
    if row is None:
        raise ComplianceRecordError(
            'compliance_record_not_found', '背调记录不存在: %s' % check_id)
    _tenant_scoped_execute(
        conn,
        "UPDATE background_checks SET status = 'completed', result = ?, "
        'conditions = ?, completed_at = ?, valid_until = ?, document_id = ?, '
        'updated_at = ? WHERE id = ?',
        [result_text, conditions, _as_of_text(completed_at),
         _date_text(valid_until), document_id, _now_text(), check_id])

    record = _tenant_scoped_one(
        conn, 'SELECT * FROM background_checks WHERE id = ?', [check_id],
        'background_checks')
    if record is None:
        return
    payload = {
        'person_id': record.get('holder_party_id'),
        'check_id': check_id,
        'compliance_code': record.get('compliance_code'),
        'result': record.get('result'),
        'completed_at': _date_text(record.get('completed_at')),
        'valid_until': _date_text(record.get('valid_until')),
    }
    _emit_event(
        conn, COMPLIANCE_BACKGROUND_CHECK_COMPLETED, 'background_check',
        check_id, payload,
        fingerprint='%s|%s|%s' % (payload['result'], payload['completed_at'],
                                  payload['valid_until']))


def record_health_exam(conn, holder_party_id: int, exam_type: str,
                       exam_date: Any, valid_until: Any, fitness: str,
                       factors: Optional[List[Dict[str, Any]]] = None,
                       restriction_note: Optional[str] = None,
                       institution: Optional[str] = None,
                       is_occupational_disease: bool = False,
                       document_id: Optional[int] = None,
                       process_instance_id: Optional[int] = None,
                       remark: Optional[str] = None) -> Dict[str, Any]:
    """登记一次职业健康检查（头 + 危害因素行），返回 exam_id / factor_ids。"""
    exam_type_text = _assert_option(
        exam_type, _HEALTH_EXAM_TYPES, 'compliance_health_exam_type_invalid',
        'exam_type')
    fitness_text = _assert_option(
        fitness, _HEALTH_FITNESS, 'compliance_health_fitness_invalid', 'fitness')
    exam_text = _date_text(exam_date)
    valid_text = _date_text(valid_until)
    if not exam_text or not valid_text:
        raise ComplianceRecordError(
            'compliance_health_date_required', 'exam_date / valid_until 必填')
    if valid_text < exam_text:
        raise ComplianceRecordError(
            'compliance_health_date_invalid', 'valid_until 不能早于 exam_date')
    if is_occupational_disease and fitness_text not in (
            'fit_with_restriction', 'unfit'):
        raise ComplianceRecordError(
            'compliance_health_disease_requires_restriction',
            '职业病事实必须对应带限制或不适宜的体检结论')

    factor_rows: List[Dict[str, Any]] = []
    seen = set()
    for factor in (factors or []):
        factor_code = (factor.get('factor_code') or '').strip()
        if not factor_code:
            raise ComplianceRecordError(
                'compliance_health_factor_required', '危害因素编码必填')
        if factor_code in seen:
            raise ComplianceRecordError(
                'compliance_health_factor_duplicated',
                '危害因素重复: %s' % factor_code)
        seen.add(factor_code)
        _assert_def_type(conn, factor_code, 'health_factor')
        result_text = (factor.get('result') or '').strip() or None
        if result_text is not None and result_text not in _HEALTH_FITNESS:
            raise ComplianceRecordError(
                'compliance_health_factor_result_invalid',
                '危害因素结论非法: %s' % result_text)
        factor_rows.append(
            {'factor_code': factor_code, 'result': result_text})

    now = _now_text()
    cursor = _tenant_scoped_execute(
        conn,
        'INSERT INTO occupational_health_exams (holder_party_id, exam_type, '
        'exam_date, valid_until, fitness, restriction_note, institution, '
        'is_occupational_disease, document_id, process_instance_id, remark, '
        'created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [holder_party_id, exam_type_text, exam_text, valid_text, fitness_text,
         restriction_note, institution, 1 if is_occupational_disease else 0,
         document_id, process_instance_id, remark, now, now])
    exam_id = cursor.lastrowid

    factor_ids: List[int] = []
    for factor in factor_rows:
        factor_cursor = _tenant_scoped_execute(
            conn,
            'INSERT INTO occupational_health_exam_factors '
            '(exam_id, factor_code, result, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?)',
            [exam_id, factor['factor_code'], factor['result'], now, now])
        factor_ids.append(factor_cursor.lastrowid)

    payload = {
        'person_id': holder_party_id,
        'exam_id': exam_id,
        'exam_type': exam_type_text,
        'fitness': fitness_text,
        'exam_date': exam_text,
        'valid_until': valid_text,
    }
    _emit_event(
        conn, COMPLIANCE_HEALTH_EXAM_COMPLETED, 'occupational_health_exam',
        exam_id, payload,
        fingerprint='%s|%s' % (exam_text, valid_text))

    return {'exam_id': exam_id, 'factor_ids': factor_ids}


def issue_safety_permit(conn, holder_party_id: int, compliance_code: str,
                        scope_type: str, scope_id: int, valid_from: Any,
                        valid_to: Any, permit_no: Optional[str] = None,
                        document_id: Optional[int] = None,
                        process_instance_id: Optional[int] = None,
                        remark: Optional[str] = None) -> int:
    """签发安全作业许可，返回记录 id；有效期左闭右开。"""
    _assert_def_type(conn, compliance_code, 'permit')
    scope_text = _assert_option(
        scope_type, _PERMIT_SCOPE_TYPES, 'compliance_permit_scope_invalid',
        'scope_type')
    from_text = _date_text(valid_from)
    to_text = _date_text(valid_to)
    if not from_text or not to_text:
        raise ComplianceRecordError(
            'compliance_permit_date_required', 'valid_from / valid_to 必填')
    if from_text >= to_text:
        raise ComplianceRecordError(
            'compliance_permit_date_invalid', 'valid_from 必须早于 valid_to')
    now = _now_text()
    cursor = _tenant_scoped_execute(
        conn,
        'INSERT INTO safety_permits (holder_party_id, compliance_code, '
        'permit_no, scope_type, scope_id, valid_from, valid_to, '
        'document_id, process_instance_id, remark, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [holder_party_id, compliance_code, permit_no, scope_text, scope_id,
         from_text, to_text, document_id, process_instance_id, remark,
         now, now])
    permit_id = cursor.lastrowid
    payload = {
        'person_id': holder_party_id,
        'permit_id': permit_id,
        'compliance_code': compliance_code,
        'scope_type': scope_text,
        'scope_id': scope_id,
        'valid_from': from_text,
        'valid_to': to_text,
    }
    _emit_event(
        conn, COMPLIANCE_PERMIT_ISSUED, 'safety_permit', permit_id, payload,
        fingerprint='%s|%s' % (from_text, to_text))
    return permit_id


def revoke_safety_permit(conn, permit_id: int, revoked_at: Any = None,
                         reason: Optional[str] = None) -> None:
    """登记许可撤销事实（撤销不可恢复，状态由日期派生）。"""
    row = _tenant_scoped_one(conn, 'SELECT id FROM safety_permits WHERE id = ?',
               [permit_id], 'safety_permits')
    if row is None:
        raise ComplianceRecordError(
            'compliance_record_not_found', '许可记录不存在: %s' % permit_id)
    _tenant_scoped_execute(
        conn,
        'UPDATE safety_permits SET revoked_at = ?, revoked_reason = ?, '
        'updated_at = ? WHERE id = ?',
        [_as_of_text(revoked_at), reason, _now_text(), permit_id])

    record = _tenant_scoped_one(
        conn, 'SELECT * FROM safety_permits WHERE id = ?', [permit_id],
        'safety_permits')
    if record is None:
        return
    revoked_text = _date_text(record.get('revoked_at'))
    payload = {
        'person_id': record.get('holder_party_id'),
        'permit_id': permit_id,
        'compliance_code': record.get('compliance_code'),
        'revoked_at': revoked_text,
        'reason_code': record.get('revoked_reason'),
    }
    _emit_event(
        conn, COMPLIANCE_PERMIT_REVOKED, 'safety_permit', permit_id, payload,
        fingerprint=revoked_text)


def suspend_safety_permit(conn, permit_id: int,
                          suspended_at: Any = None) -> None:
    """登记许可暂停事实。"""
    row = _tenant_scoped_one(conn, 'SELECT id FROM safety_permits WHERE id = ?',
               [permit_id], 'safety_permits')
    if row is None:
        raise ComplianceRecordError(
            'compliance_record_not_found', '许可记录不存在: %s' % permit_id)
    _tenant_scoped_execute(
        conn,
        'UPDATE safety_permits SET suspended_at = ?, updated_at = ? '
        'WHERE id = ?',
        [_as_of_text(suspended_at), _now_text(), permit_id])


def resume_safety_permit(conn, permit_id: int, resumed_at: Any = None) -> None:
    """登记许可恢复事实；未暂停的许可不允许恢复。"""
    row = _tenant_scoped_one(
        conn,
        'SELECT id, suspended_at FROM safety_permits WHERE id = ?',
        [permit_id], 'safety_permits')
    if row is None:
        raise ComplianceRecordError(
            'compliance_record_not_found', '许可记录不存在: %s' % permit_id)
    if not _date_text(row.get('suspended_at')):
        raise ComplianceRecordError(
            'compliance_permit_not_suspended', '许可未处于暂停状态')
    _tenant_scoped_execute(
        conn,
        'UPDATE safety_permits SET resumed_at = ?, updated_at = ? '
        'WHERE id = ?',
        [_as_of_text(resumed_at), _now_text(), permit_id])


# ── 到期扫描（只读） ────────────────────────────────────────────────────────

def _expiry_stage(valid_text: str, as_of_date: date):
    """按有效期末计算剩余天数与提醒阶段（overdue / due / warning）。"""
    try:
        days_left = (date.fromisoformat(valid_text) - as_of_date).days
    except (TypeError, ValueError):
        return None, None
    if days_left < 0:
        return 'overdue', days_left
    if days_left <= 30:
        return 'due', days_left
    return 'warning', days_left


def scan_expiring(conn, as_of: Any = None,
                  within_days: int = 30) -> Dict[str, Any]:
    """到期只读扫描：返回背调 / 体检 / 许可三类清单（不写库、不发事件）。

    口径与资质复检一致：``within_days`` 默认 30 天为催办，传 90 得预警；
    已过期记录（剩余天数 < 0）同样返回，``stage='overdue'``。
    只返回最小字段，不含 ``document_id`` / 限制说明等隐私内容。
    """
    as_of_text = _as_of_text(as_of)
    as_of_date = date.fromisoformat(as_of_text)
    horizon_text = (as_of_date
                    + timedelta(days=max(int(within_days), 0))).isoformat()

    background: List[Dict[str, Any]] = []
    if _table_exists(conn, 'background_checks'):
        rows = _tenant_scoped_rows(
            conn,
            'SELECT * FROM background_checks '
            "WHERE valid_until IS NOT NULL AND valid_until <> '' "
            'AND substr(valid_until, 1, 10) <= ? '
            'ORDER BY valid_until, id',
            [horizon_text], 'background_checks')
        for row in rows:
            status = effective_status('background', row, as_of_text)
            if status in ('cancelled', 'requested', 'in_progress'):
                continue
            valid_text = _date_text(row.get('valid_until'))
            stage, days_left = _expiry_stage(valid_text, as_of_date)
            background.append({
                'id': row.get('id'),
                'holder_party_id': row.get('holder_party_id'),
                'compliance_code': row.get('compliance_code'),
                'valid_until': valid_text,
                'days_left': days_left,
                'stage': stage,
                'status': status,
            })

    health: List[Dict[str, Any]] = []
    if _table_exists(conn, 'occupational_health_exams'):
        rows = _tenant_scoped_rows(
            conn,
            'SELECT * FROM occupational_health_exams '
            'WHERE valid_until IS NOT NULL AND valid_until <> ? '
            'AND substr(valid_until, 1, 10) <= ? '
            'ORDER BY valid_until, id',
            ['', horizon_text], 'occupational_health_exams')
        for row in rows:
            status = effective_status('health', row, as_of_text)
            if status == 'planned':
                continue
            valid_text = _date_text(row.get('valid_until'))
            stage, days_left = _expiry_stage(valid_text, as_of_date)
            health.append({
                'id': row.get('id'),
                'holder_party_id': row.get('holder_party_id'),
                'exam_type': row.get('exam_type'),
                'fitness': row.get('fitness'),
                'valid_until': valid_text,
                'days_left': days_left,
                'stage': stage,
                'status': status,
            })

    permits: List[Dict[str, Any]] = []
    if _table_exists(conn, 'safety_permits'):
        rows = _tenant_scoped_rows(
            conn,
            'SELECT * FROM safety_permits '
            "WHERE valid_to IS NOT NULL AND valid_to <> '' "
            'AND substr(valid_to, 1, 10) <= ? '
            'ORDER BY valid_to, id',
            [horizon_text], 'safety_permits')
        for row in rows:
            status = effective_status('permit', row, as_of_text)
            if status in ('revoked', 'planned'):
                continue
            valid_text = _date_text(row.get('valid_to'))
            stage, days_left = _expiry_stage(valid_text, as_of_date)
            permits.append({
                'id': row.get('id'),
                'holder_party_id': row.get('holder_party_id'),
                'compliance_code': row.get('compliance_code'),
                'scope_type': row.get('scope_type'),
                'scope_id': row.get('scope_id'),
                'valid_to': valid_text,
                'days_left': days_left,
                'stage': stage,
                'status': status,
            })

    return {
        'as_of': as_of_text,
        'within_days': int(within_days),
        'background_checks': background,
        'occupational_health_exams': health,
        'safety_permits': permits,
    }


# ── 外部人员覆盖与合规总览 ──────────────────────────────────────────────────

def evaluate_external_worker_compliance(conn, external_worker_id: int,
                                        scope_type: str, scope_id: int,
                                        as_of: Any = None) -> Dict[str, Any]:
    """外部人员准入评估：实时 join ``external_workers.person_id`` 后走同口径。

    外部人员不建第二套事实表（K2）；本函数只做身份锚解析，评估逻辑与内部
    员工完全一致。
    """
    if not _table_exists(conn, 'external_workers'):
        raise ComplianceRecordError(
            'compliance_external_worker_not_found',
            '缺少 external_workers 表，无法解析外部人员身份')
    row = _tenant_scoped_one(
        conn, 'SELECT person_id FROM external_workers WHERE id = ?',
        [external_worker_id], 'external_workers')
    if row is None or not row.get('person_id'):
        raise ComplianceRecordError(
            'compliance_external_worker_not_found',
            '外部人员不存在或未绑定自然人身份: %s' % external_worker_id)
    return evaluate_compliance(
        conn, row['person_id'], scope_type, scope_id, as_of)


def compliance_overview(conn, person_id: int,
                        as_of: Any = None) -> Dict[str, Any]:
    """人员合规总览（只读）：三类事实 + 读时派生状态。

    内部员工与外部人员同口径（``holder_party_id`` 均为 party person）。
    要求层判定仍由 ``evaluate_compliance`` 按 scope 提供；本函数只汇总事实，
    不返回 ``document_id`` / 限制说明 / 诊断内容。
    """
    as_of_text = _as_of_text(as_of)
    background: List[Dict[str, Any]] = []
    health: List[Dict[str, Any]] = []
    permits: List[Dict[str, Any]] = []

    if _table_exists(conn, 'background_checks'):
        rows = _tenant_scoped_rows(
            conn,
            'SELECT * FROM background_checks WHERE holder_party_id = ? '
            'ORDER BY completed_at DESC, id DESC',
            [person_id], 'background_checks')
        for row in rows:
            background.append({
                'id': row.get('id'),
                'compliance_code': row.get('compliance_code'),
                'result': row.get('result'),
                'completed_at': _date_text(row.get('completed_at')),
                'valid_until': _date_text(row.get('valid_until')),
                'status': effective_status('background', row, as_of_text),
            })

    if _table_exists(conn, 'occupational_health_exams'):
        rows = _tenant_scoped_rows(
            conn,
            'SELECT * FROM occupational_health_exams WHERE holder_party_id = ? '
            'ORDER BY exam_date DESC, id DESC',
            [person_id], 'occupational_health_exams')
        for row in rows:
            health.append({
                'id': row.get('id'),
                'exam_type': row.get('exam_type'),
                'fitness': row.get('fitness'),
                'exam_date': _date_text(row.get('exam_date')),
                'valid_until': _date_text(row.get('valid_until')),
                'status': effective_status('health', row, as_of_text),
            })

    if _table_exists(conn, 'safety_permits'):
        rows = _tenant_scoped_rows(
            conn,
            'SELECT * FROM safety_permits WHERE holder_party_id = ? '
            'ORDER BY valid_from DESC, id DESC',
            [person_id], 'safety_permits')
        for row in rows:
            permits.append({
                'id': row.get('id'),
                'compliance_code': row.get('compliance_code'),
                'scope_type': row.get('scope_type'),
                'scope_id': row.get('scope_id'),
                'valid_from': _date_text(row.get('valid_from')),
                'valid_to': _date_text(row.get('valid_to')),
                'status': effective_status('permit', row, as_of_text),
            })

    return {
        'person_id': person_id,
        'as_of': as_of_text,
        'background_checks': background,
        'occupational_health_exams': health,
        'safety_permits': permits,
    }