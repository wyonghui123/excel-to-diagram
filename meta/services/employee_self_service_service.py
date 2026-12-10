# -*- coding: utf-8 -*-
"""员工自助门户只读服务（HCM 自助 P0 / T3a）

依据: docs/specs/spec-hcm-employee-self-service-portal-2026-12-09.md
      §5 接口契约 / §7 字段分级 / §10.3 读写路径 / §10.4 身份解析
      docs/specs/tasks-hcm-self-service-portal-2026-12-09.md T3a

口径:
  · 纯函数: 调用方传入 sqlite3.Connection; 本模块只读, 不建连接、不 commit。
  · 身份链: users.party_id → person_profiles.party_id ← employees.person_profile_id。
  · 失败语义（不静默择一）:
      users.party_id 为空 / 账号不存在   → 403 SELF_NO_PARTY
      无 status='active' 雇佣关系        → 403 SELF_NOT_EMPLOYED
      主职 assignment 数量 ≠ 1           → 409 SELF_ASSIGNMENT_AMBIGUOUS
  · profile_snapshot 只接收 ctx，不二次解析身份（§10.4）。
  · 字段分级（§7）: L1 自见明文；L2 末四位掩码；L3/L4 整列不返回。
    L3/L4 判定读元数据 semantics.pii.level（get_meta_object），不在本模块硬编码。
  · 合规总览复用 compliance_record_service.compliance_overview（唯一真源）。
"""
import json
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.services.resource_matching_service import _fetch_all, _fetch_one

#: L3 / L4 字段一律不进入自助响应（P0 无查看申请入口）
_DENY_LEVELS = ('L3', 'L4')

#: 元数据暂未标注 pii 但 §7 定为 L2 的字段：按末四位输出。
_L2_LAST4_FIELDS = {
    'qualification_holding': ('certificate_no',),
}

#: 需要以「****+末四位」派生输出、且不返回原列的字段（原列本身为 L3）。
_L2_LAST4_DERIVED = {
    'person_identification': (('id_number_last4', 'id_number_masked'),),
}


class SelfServiceError(ValueError):
    """自助服务身份 / 参数错误（API 层直接映射 status_code + code）。"""

    status_code = 400

    def __init__(self, message: str, code: str = 'SELF_SERVICE_ERROR',
                 status_code: Optional[int] = None):
        super().__init__(message)
        self.code = code
        if status_code is not None:
            self.status_code = status_code


@dataclass(frozen=True)
class SelfContext:
    """登录员工的自助身份上下文（由 resolve_self_context 一次性解析）。"""

    user_id: int
    party_id: int
    employee_id: int
    employment_id: int
    primary_assignment_id: int
    org_unit_id: int
    legal_entity_id: int
    employee_no: str
    name: str
    position: Optional[str] = None
    job_grade: Optional[str] = None
    employment_type: Optional[str] = None
    hire_date: Optional[str] = None
    location_id: Optional[int] = None
    manager_employee_id: Optional[int] = None
    assignment_type: Optional[str] = None


# ---------------------------------------------------------------------------
# 基础设施
# ---------------------------------------------------------------------------

def _scoped(conn, sql: str, params, table: str):
    """租户谓词统一入口（命名含 scoped，供 raw SQL 护栏识别）。"""
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=conn)
    return scoped_sql, tuple(scoped_params)


def _pii_levels(object_id: str) -> Dict[str, str]:
    """从元数据读取字段 → pii.level 映射（L3/L4 用于整列裁剪）。"""
    from meta.core.yaml_loader import get_meta_object

    levels: Dict[str, str] = {}
    try:
        obj = get_meta_object(object_id)
    except Exception:  # 元数据不可用时退化为「不裁剪」，由显式规则兜底
        return levels
    for field in getattr(obj, 'fields', []) or []:
        pii = getattr(getattr(field, 'semantics', None), 'pii', None) or {}
        level = pii.get('level') if isinstance(pii, dict) else None
        if level:
            levels[field.id] = level
    return levels


def _mask_last4(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return '****' + text[-4:]


def _project_rows(object_id: str, rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按元数据裁剪隐私列：L3/L4 整列不返回，L2 末四位掩码。"""
    levels = _pii_levels(object_id)
    last4_fields = _L2_LAST4_FIELDS.get(object_id, ())
    derived = _L2_LAST4_DERIVED.get(object_id, ())

    projected: List[Dict[str, Any]] = []
    for row in rows:
        item = {}
        for key, value in row.items():
            if levels.get(key) in _DENY_LEVELS:
                continue
            item[key] = _mask_last4(value) if key in last4_fields else value
        for last4_key, target_key in derived:
            masked = _mask_last4(item.pop(last4_key, None))
            if masked:
                item[target_key] = masked
        projected.append(item)
    return projected


# ---------------------------------------------------------------------------
# 身份解析（唯一入口）
# ---------------------------------------------------------------------------

def resolve_self_context(conn, user_id: int) -> SelfContext:
    """解析登录员工自助上下文；失败不静默择一。"""
    sql, params = _scoped(
        conn, 'SELECT id, party_id FROM users WHERE id = ?', (user_id,), 'users')
    user = _fetch_one(conn, sql, params)
    party_id = user.get('party_id') if user else None
    if not party_id:
        raise SelfServiceError(
            '当前账号未绑定自然人身份', 'SELF_NO_PARTY', 403)

    # employment: 同一自然人仅取 status='active' 的雇佣关系
    emp_cond, emp_params = tenant_condition(
        'employees', conn, column_prefix='e.')
    prof_cond, prof_params = tenant_condition(
        'person_profiles', conn, column_prefix='pp.')
    where = ['pp.party_id = ?', "e.status = 'active'"]
    emp_query_params: List[Any] = [party_id]
    if emp_cond:
        where.append(emp_cond)
        emp_query_params.extend(emp_params)
    if prof_cond:
        where.append(prof_cond)
        emp_query_params.extend(prof_params)
    employees = _fetch_all(
        conn,
        """
        SELECT e.id, e.employee_no, e.name, e.org_id, e.location_id,
               e.position, e.job_grade, e.employment_type,
               e.manager_employee_id, e.hire_date, e.status,
               pp.id AS person_profile_id
        FROM employees e
        JOIN person_profiles pp ON pp.id = e.person_profile_id
        WHERE {0}
        """.format(' AND '.join(where)),
        tuple(emp_query_params))
    if not employees:
        raise SelfServiceError(
            '当前账号没有在职雇佣关系', 'SELF_NOT_EMPLOYED', 403)
    if len(employees) > 1:
        raise SelfServiceError(
            '在职雇佣关系不唯一，需人工确认', 'SELF_EMPLOYMENT_AMBIGUOUS', 409)
    employee = employees[0]

    # primary assignment: 数量必须恰为 1（0 或 >1 均拒绝，不静默择一）
    sql, params = _scoped(
        conn,
        """
        SELECT id, org_unit_id, assignment_type, location_id
        FROM assignment
        WHERE employment_id = ? AND is_primary = 1 AND status = 'active'
        """,
        (employee['id'],), 'assignment')
    assignments = _fetch_all(conn, sql, params)
    if len(assignments) != 1:
        raise SelfServiceError(
            '主职任职记录不唯一，需人工确认', 'SELF_ASSIGNMENT_AMBIGUOUS', 409)
    assignment = assignments[0]

    return SelfContext(
        user_id=int(user['id']),
        party_id=int(party_id),
        employee_id=int(employee['id']),
        employment_id=int(employee['id']),
        primary_assignment_id=int(assignment['id']),
        org_unit_id=int(assignment['org_unit_id']),
        # 平台 employee 以 org_id 承载法人雇主（employee.yaml org_id 口径）：
        # employment.legal_entity_id ≡ employees.org_id。
        legal_entity_id=int(employee['org_id']),
        employee_no=employee.get('employee_no') or '',
        name=employee.get('name') or '',
        position=employee.get('position'),
        job_grade=employee.get('job_grade'),
        employment_type=employee.get('employment_type'),
        hire_date=employee.get('hire_date'),
        location_id=(assignment.get('location_id')
                     or employee.get('location_id')),
        manager_employee_id=employee.get('manager_employee_id'),
        assignment_type=assignment.get('assignment_type'),
    )


# ---------------------------------------------------------------------------
# 本人档案聚合（≤7 条 SQL，禁 N+1）
# ---------------------------------------------------------------------------

def profile_snapshot(conn, ctx: SelfContext) -> Dict[str, Any]:
    """本人档案聚合：基础信息 + 联系方式 + 家庭 + 证件 + 资质 + 合规概览。

    固定 5 条明细 SQL + 1 次 compliance_overview（内部多表聚合）；
    不逐行回查，不二次解析身份。
    """
    today = date.today().isoformat()

    sql, params = _scoped(
        conn,
        'SELECT id, party_id, mobile, email FROM person_profiles WHERE party_id = ?',
        (ctx.party_id,), 'person_profiles')
    profile = _fetch_one(conn, sql, params) or {}

    sql, params = _scoped(
        conn,
        """
        SELECT id, contact_type, value, is_primary, is_verified,
               effective_start_date, effective_end_date
        FROM person_contacts
        WHERE person_id = ?
          AND (effective_end_date IS NULL OR effective_end_date >= ?)
        ORDER BY is_primary DESC, id
        """,
        (ctx.party_id, today), 'person_contacts')
    contacts = _project_rows('person_contact', _fetch_all(conn, sql, params))

    sql, params = _scoped(
        conn,
        """
        SELECT id, relationship_code, gender_code, nationality_code,
               is_tax_dependent, is_benefit_eligible,
               effective_start_date, effective_end_date
        FROM dependents
        WHERE person_id = ?
          AND (effective_end_date IS NULL OR effective_end_date >= ?)
        ORDER BY id
        """,
        (ctx.party_id, today), 'dependents')
    dependents = _project_rows('dependent', _fetch_all(conn, sql, params))

    sql, params = _scoped(
        conn,
        """
        SELECT id, id_type, id_number_last4, issuing_country, issue_date,
               expiry_date, status
        FROM person_identifications
        WHERE person_id = ?
        ORDER BY id
        """,
        (ctx.party_id,), 'person_identifications')
    identifications = _project_rows(
        'person_identification', _fetch_all(conn, sql, params))

    sql, params = _scoped(
        conn,
        """
        SELECT id, qualification_code, certificate_no, level, issue_date,
               expiry_date, status, verification_status
        FROM qualification_holdings
        WHERE holder_party_id = ?
        ORDER BY id
        """,
        (ctx.party_id,), 'qualification_holdings')
    qualifications = _project_rows(
        'qualification_holding', _fetch_all(conn, sql, params))

    from meta.services.compliance_record_service import compliance_overview

    compliance = compliance_overview(conn, ctx.party_id)

    return {
        'basic': {
            'party_id': ctx.party_id,
            'employee_id': ctx.employee_id,
            'employee_no': ctx.employee_no,
            'name': ctx.name,
            'legal_entity_id': ctx.legal_entity_id,
            'org_unit_id': ctx.org_unit_id,
            'primary_assignment_id': ctx.primary_assignment_id,
            'position': ctx.position,
            'job_grade': ctx.job_grade,
            'employment_type': ctx.employment_type,
            'hire_date': ctx.hire_date,
            'location_id': ctx.location_id,
            'manager_employee_id': ctx.manager_employee_id,
            'assignment_type': ctx.assignment_type,
        },
        'profile': {
            'id': profile.get('id'),
            'mobile': profile.get('mobile'),
            'email': profile.get('email'),
        },
        'contacts': contacts,
        'dependents': dependents,
        'identifications': identifications,
        'qualifications': qualifications,
        'compliance_overview': compliance,
    }


# ---------------------------------------------------------------------------
# 申请提交 / 撤销 / 履约（T3b）
# ---------------------------------------------------------------------------

_SERVICE_REQUEST_OBJECT = 'service_request'

#: 目标状态 → 服务请求 YAML 声明的迁移动作（单一事实源在 transitions:）
_STATUS_ACTIONS = {
    'submitted': 'submit',
    'approved': 'approve',
    'rejected': 'reject',
    'completed': 'complete',
    'cancelled': 'cancel',
}

#: 审批任务 status → task 对象声明的取消动作（未列出的终态不处理）
_TASK_CANCEL_ACTIONS = {
    'pending': 'task_pending_to_cancelled',
    'ready': 'task_ready_to_cancelled',
    'claimed': 'task_claimed_to_cancelled',
    'in_progress': 'task_in_progress_to_cancelled',
    'waiting_approval': 'task_waiting_approval_to_cancelled',
    'failed': 'task_failed_to_cancelled',
}


def _now() -> str:
    return datetime.now().isoformat(timespec='seconds')


def _scoped_query(ds, sql: str, params, table: str) -> List[Dict[str, Any]]:
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=ds)
    return ds.query(scoped_sql, list(scoped_params))


def _scoped_one(ds, sql: str, params, table: str) -> Optional[Dict[str, Any]]:
    rows = _scoped_query(ds, sql, params, table)
    return rows[0] if rows else None


def _scoped_execute(ds, sql: str, params, table: str):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=ds)
    return ds.execute(scoped_sql, list(scoped_params))


def _error(message: str, code: str, status_code: int = 422) -> SelfServiceError:
    return SelfServiceError(message, code=code, status_code=status_code)


def _parse_date(value: Any, path: str) -> Optional[date]:
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        raise _error('%s 不是合法日期（YYYY-MM-DD）' % path, 'SELF_INVALID_DATE')


def _declared_kind(field) -> str:
    declared = str(getattr(field, 'declared_type', '') or '').lower()
    if declared:
        return declared
    field_type = getattr(field, 'field_type', None)
    raw = getattr(field_type, 'value', field_type)
    return str(raw or '').lower().replace('fieldtype.', '')


def _enum_options(field) -> List[Any]:
    options: List[Any] = []
    for item in getattr(field, 'enum_values', None) or []:
        if isinstance(item, dict):
            options.append(item.get('value'))
        else:
            options.append(getattr(item, 'value', item))
    return options


def _meta_field(object_id: str, field_name: str):
    from meta.core.yaml_loader import get_meta_object

    obj = get_meta_object(object_id)
    return obj.get_field(field_name) if obj is not None else None


def _coerce_value(object_id: str, field_name: str, raw: Any, path: str) -> Any:
    """按元数据校验并转换为可落库/可履约的类型。"""
    from meta.services.self_service_handlers import is_writable_field

    if not is_writable_field(object_id, field_name):
        raise _error('%s 字段不可自助修改或不存在: %s' % (path, field_name),
                     'SELF_FIELD_NOT_WRITABLE')
    field = _meta_field(object_id, field_name)
    kind = _declared_kind(field)
    options = _enum_options(field)
    if options and raw not in options:
        raise _error('%s 取值不在枚举范围: %r' % (path, raw), 'SELF_INVALID_ENUM')
    max_length = getattr(field, 'max_length', None)
    if max_length and kind in ('string', 'text', '') and raw is not None:
        if len(str(raw)) > int(max_length):
            raise _error('%s 长度超过上限 %s' % (path, max_length),
                         'SELF_VALUE_TOO_LONG')
    if raw is None or raw == '':
        if getattr(field, 'required', False):
            raise _error('%s 不能为空' % path, 'SELF_REQUIRED_FIELD')
        return None
    try:
        if kind == 'integer':
            return int(raw)
        if kind == 'float':
            return float(raw)
        if kind == 'boolean':
            if isinstance(raw, bool):
                return raw
            text = str(raw).strip().lower()
            if text in ('1', 'true', 'yes', 'y'):
                return True
            if text in ('0', 'false', 'no', 'n'):
                return False
            raise ValueError(raw)
        if kind == 'json':
            return raw if isinstance(raw, (dict, list)) else json.loads(raw)
    except (TypeError, ValueError):
        raise _error('%s 类型不合法（期望 %s）' % (path, kind), 'SELF_INVALID_TYPE')
    return raw


def _storage_value(value: Any) -> Any:
    """明细表 new_value 为 TEXT：结构化值统一 JSON 序列化。"""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    if isinstance(value, bool):
        return '1' if value else '0'
    if value is None:
        return None
    return str(value)


def _coerce_from_storage(object_id: str, field_name: str, raw: Any) -> Any:
    if raw is None:
        return None
    field = _meta_field(object_id, field_name)
    if field is None:
        return raw
    kind = _declared_kind(field)
    try:
        if kind == 'integer':
            return int(raw)
        if kind == 'float':
            return float(raw)
        if kind == 'boolean':
            return str(raw).strip().lower() in ('1', 'true', 'yes', 'y')
        if kind == 'json':
            return json.loads(raw)
    except (TypeError, ValueError):
        return raw
    return raw


def _target_version(ds, table: str, target_id: int) -> Optional[int]:
    """目标行 version（表无该列时返回 None，跳过乐观锁）。"""
    probe = ds.execute('PRAGMA table_info("%s")' % table).fetchall()
    if not any(row[1] == 'version' for row in probe):
        return None
    row = _scoped_one(
        ds, 'SELECT version FROM %s WHERE id = ?' % table, [target_id], table)
    return row.get('version') if row else None


def _validate_changes(ds, ctx: SelfContext, handler, changes: Any) -> List[Dict[str, Any]]:
    """校验并展开 changes → 明细行（create 每项一行，update 每字段一行）。"""
    if not isinstance(changes, list) or not changes:
        raise _error('changes 不能为空', 'SELF_CHANGES_REQUIRED')

    rows: List[Dict[str, Any]] = []
    for index, item in enumerate(changes):
        path = 'changes[%d]' % index
        if not isinstance(item, dict):
            raise _error('%s 必须是对象' % path, 'SELF_INVALID_CHANGE')
        target_object = str(item.get('target_object') or '')
        action = str(item.get('change_action') or '')
        if target_object not in handler.change_targets:
            raise _error('%s.target_object 不支持: %s' % (path, target_object or '-'),
                         'SELF_INVALID_TARGET')
        if action not in ('create', 'update'):
            raise _error('%s.change_action 必须是 create/update' % path,
                         'SELF_INVALID_ACTION')

        if action == 'update':
            field_name = str(item.get('field_name') or '')
            allowed = handler.allowed_fields(target_object, 'update')
            if field_name not in allowed:
                raise _error('%s.field_name 不在可自助修改范围: %s'
                             % (path, field_name or '-'),
                             'SELF_FIELD_NOT_ALLOWED')
            target_id = item.get('target_id')
            if target_id in (None, ''):
                raise _error('%s.target_id 必填' % path, 'SELF_INVALID_TARGET')
            target_id = int(target_id)
            table = _target_table(target_object)
            owned = _scoped_one(
                ds,
                'SELECT id FROM %s WHERE id = ? AND person_id = ?' % table,
                [target_id, ctx.party_id], table)
            if owned is None:
                raise _error('%s 变更目标不存在或不属于当前员工' % path,
                             'SELF_CHANGE_TARGET_NOT_FOUND', 404)
            current_version = _target_version(ds, table, target_id)
            base_version = item.get('base_version')
            if (base_version not in (None, '') and current_version is not None
                    and int(base_version) != int(current_version)):
                raise _error('%s 数据已被修改，请刷新后重试' % path,
                             'SELF_VERSION_CONFLICT', 409)
            value = _coerce_value(
                target_object, field_name, item.get('new_value'),
                '%s.new_value' % path)
            rows.append({
                'target_object': target_object,
                'target_id': target_id,
                'change_action': 'update',
                'field_name': field_name,
                'new_value': _storage_value(value),
                'base_version': current_version,
            })
        else:
            values = item.get('new_value')
            if not isinstance(values, dict) or not values:
                raise _error('%s.new_value 必须是字段对象' % path,
                             'SELF_INVALID_CHANGE')
            allowed = handler.allowed_fields(target_object, 'create')
            unknown = [name for name in values if name not in allowed]
            if unknown:
                raise _error('%s.new_value 含不允许的字段: %s'
                             % (path, ', '.join(unknown)), 'SELF_FIELD_NOT_ALLOWED')
            missing = [name for name in handler.required_on_create(target_object)
                       if values.get(name) in (None, '')]
            if missing:
                raise _error('%s.new_value 缺少必填字段: %s'
                             % (path, ', '.join(missing)), 'SELF_REQUIRED_FIELD')
            typed = {}
            for field_name, raw in values.items():
                typed[field_name] = _coerce_value(
                    target_object, field_name, raw,
                    '%s.new_value.%s' % (path, field_name))
            rows.append({
                'target_object': target_object,
                'target_id': None,
                'change_action': 'create',
                'field_name': None,
                'new_value': _storage_value(typed),
                'base_version': None,
            })
    return rows


def _target_table(target_object: str) -> str:
    from meta.services.self_service_handlers import _TARGET_TABLES

    table = _TARGET_TABLES.get(target_object)
    if not table:
        raise _error('未知变更目标: %s' % target_object, 'SELF_INVALID_TARGET')
    return table


def _resolve_catalog(ds, catalog_code: str) -> Dict[str, Any]:
    catalog = _scoped_one(
        ds,
        """
        SELECT id, code, name, status, default_priority,
               default_provider_org_id, requires_approval, approval_policy
        FROM service_catalog_items
        WHERE code = ?
        """,
        [catalog_code], 'service_catalog_items')
    if catalog is None:
        raise _error('服务目录项不存在: %s' % catalog_code,
                     'SELF_CATALOG_NOT_FOUND', 404)
    if catalog.get('status') != 'active':
        raise _error('服务目录项未启用: %s' % catalog_code,
                     'SELF_CATALOG_INACTIVE')
    return catalog


def _scoped_legal_entity_code(ds, legal_entity_id: int) -> str:
    row = _scoped_one(
        ds, 'SELECT code FROM orgs WHERE id = ?', [legal_entity_id], 'orgs')
    return str((row or {}).get('code') or '')


def _resolve_provider_org(ds, catalog: Dict[str, Any], ctx: SelfContext) -> int:
    """承接组织：目录项默认值 → 按法人的控制参数；未配置则 422（不跨法人兜底）。"""
    if catalog.get('default_provider_org_id'):
        return int(catalog['default_provider_org_id'])
    from meta.core.control_parameter_service import ControlParameterResolver

    code = _scoped_legal_entity_code(ds, ctx.legal_entity_id)
    resolver = ControlParameterResolver(ds)
    value = None
    if code:
        value = resolver.resolve(
            'hcm.hr_service_org.%s' % code,
            {'legal_entity_id': ctx.legal_entity_id})
    if not value:
        raise _error('未配置 HR 服务承接组织（按法人 hcm.hr_service_org.*）',
                     'SELF_PROVIDER_ORG_UNRESOLVED')
    return int(value)


def _needs_approval(catalog: Dict[str, Any]) -> bool:
    if int(catalog.get('requires_approval') or 0):
        return True
    policy = str(catalog.get('approval_policy') or '').strip()
    return policy not in ('', 'null', '{}', '[]')


def _emit_event(ds, event_name: str, request: Dict[str, Any],
                extra: Optional[Dict[str, Any]] = None) -> None:
    from meta.core.event_outbox import (
        PublisherContract, enqueue_event, ensure_outbox_table)

    ensure_outbox_table(ds)
    contract = PublisherContract(
        app_id='service_center', name=event_name,
        entity=_SERVICE_REQUEST_OBJECT, trigger='self_service')
    payload = {
        'request_id': request.get('id'),
        'request_no': request.get('request_no'),
        'status': request.get('status'),
        'requester_party_id': request.get('requester_party_id'),
    }
    payload.update(extra or {})
    enqueue_event(ds, contract, request.get('id'), payload,
                  transaction_id='self-service:%s:%s'
                  % (request.get('id'), event_name))


def _transition(ds, request_id: int, current: str, target: str) -> None:
    """状态迁移走声明式入口（禁止裸写 service_requests.status，K11）。"""
    from meta.core.state_action import apply_state

    action = _STATUS_ACTIONS.get(target)
    if action is None:
        raise _error('不支持的目标状态: %s' % target,
                     'SELF_STATUS_TRANSITION_INVALID')
    apply_state(ds, _SERVICE_REQUEST_OBJECT, 'service_requests', action,
                request_id, record={'status': current})


def _cancel_approval_tasks(ds, request_id: int) -> None:
    """取消在途审批任务（逐行按 task 声明迁移，不裸写 tasks.status）。"""
    from meta.core.state_action import apply_state

    rows = _scoped_query(
        ds,
        """
        SELECT id, status FROM tasks
        WHERE type = 'approval' AND doc_ref_type = ? AND doc_ref_id = ?
        """,
        [_SERVICE_REQUEST_OBJECT, str(request_id)], 'tasks')
    for row in rows:
        action = _TASK_CANCEL_ACTIONS.get(row.get('status'))
        if action:
            apply_state(ds, 'task', 'tasks', action, row['id'])


def _next_request_no(ds) -> str:
    """旧格式回落：SR-yyyyMMdd-6 位流水（门面未声明取号规则时使用）。"""
    day = datetime.now().strftime('%Y%m%d')
    prefix = 'SR-%s-' % day
    rows = _scoped_query(
        ds,
        """
        SELECT request_no AS v FROM service_requests
        WHERE request_no LIKE ? ORDER BY request_no DESC LIMIT 1
        """,
        [prefix + '%'], 'service_requests')
    seq = 1
    if rows and rows[0].get('v'):
        try:
            seq = int(str(rows[0]['v']).rsplit('-', 1)[-1]) + 1
        except (TypeError, ValueError):
            seq = 1
    return '%s%06d' % (prefix, seq)


def _allocate_request_no(ds) -> str:
    """提交取号：优先编号门面，未声明规则时回落到本地旧格式。"""
    from meta.services.document_number_service import DocumentNumberService

    number, _via_facade = DocumentNumberService(ds).allocate_or_fallback(
        _SERVICE_REQUEST_OBJECT, {'request_no': None},
        lambda: _next_request_no(ds))
    return number


def submit_request(ds, ctx: SelfContext, catalog_code: str,
                   payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """发起自助申请：请求头 + 行 + 明细 + 审批任务 + 事件，全有或全无。"""
    from meta.services.self_service_handlers import get_handler

    payload = payload or {}
    catalog = _resolve_catalog(ds, catalog_code)
    handler = get_handler(catalog_code)
    if handler is None:
        raise _error('服务目录项缺少履约执行器: %s' % catalog_code,
                     'SELF_HANDLER_UNSUPPORTED')

    changes = payload.get('changes')
    if handler.change_targets:
        detail_rows = _validate_changes(ds, ctx, handler, changes)
    else:
        detail_rows = []

    provider_org_id = _resolve_provider_org(ds, catalog, ctx)
    need_date = _parse_date(payload.get('need_date'), 'need_date')
    title = str(payload.get('title') or catalog.get('name') or catalog_code)
    description = payload.get('description')

    request_no = _allocate_request_no(ds)
    with ds.transaction():
        now = _now()
        request_id = ds.insert('service_requests', {
            'request_no': request_no,
            'title': title,
            'status': 'draft',
            'priority': catalog.get('default_priority') or 'medium',
            'requester_org_id': ctx.org_unit_id,
            'provider_org_id': provider_org_id,
            'requester_party_id': ctx.party_id,
            'need_date': need_date.isoformat() if need_date else None,
            'description': description,
            'created_at': now,
            'updated_at': now,
        })
        line_id = ds.insert('service_request_lines', {
            'request_id': request_id,
            'line_no': 1,
            'line_type': 'service',
            'catalog_item_id': catalog['id'],
            'description': title,
            'status': 'open',
        })
        for seq, row in enumerate(detail_rows, start=1):
            ds.insert('person_change_request_lines', {
                'request_line_id': line_id,
                'seq': seq,
                'target_object': row['target_object'],
                'target_id': row['target_id'],
                'change_action': row['change_action'],
                'field_name': row['field_name'],
                'new_value': row['new_value'],
                'base_version': row['base_version'],
                'apply_status': 'pending',
                'created_at': now,
                'updated_at': now,
            })

        _transition(ds, request_id, 'draft', 'submitted')
        request = _scoped_one(
            ds,
            """
            SELECT id, request_no, status, requester_party_id, need_date
            FROM service_requests WHERE id = ?
            """,
            [request_id], 'service_requests')
        _emit_event(ds, 'service.request_submitted', request,
                    {'catalog_code': catalog_code})

        if _needs_approval(catalog):
            from meta.services.approval_task_service import ApprovalTaskService

            task_id = ApprovalTaskService(ds).create_task(
                _SERVICE_REQUEST_OBJECT, request_id, actor=ctx.name)
            if not task_id:
                raise _error('审批任务创建失败', 'SELF_APPROVAL_TASK_FAILED', 500)
            return {
                'request_id': request_id,
                'request_no': request_no,
                'status': 'submitted',
                'approval_task_id': task_id,
            }

        _transition(ds, request_id, 'submitted', 'approved')
        fulfilled = fulfill_request(ds, request_id, approved_at=date.today())
        return {
            'request_id': request_id,
            'request_no': request_no,
            'status': fulfilled['status'],
            'approval_task_id': None,
            'target_rows_written': fulfilled.get('target_rows_written', 0),
        }


def cancel_request(ds, ctx: SelfContext, request_id: int) -> Dict[str, Any]:
    """撤销草稿 / 待审批申请；已决或已履约不可撤销。"""
    with ds.transaction():
        request = _scoped_one(
            ds,
            """
            SELECT id, request_no, status, requester_party_id
            FROM service_requests WHERE id = ?
            """,
            [int(request_id)], 'service_requests')
        if (request is None
                or int(request.get('requester_party_id') or 0) != ctx.party_id):
            raise _error('申请不存在或不属于当前员工',
                         'SELF_REQUEST_NOT_FOUND', 404)
        current = request.get('status')
        if current not in ('draft', 'submitted'):
            raise _error('当前状态不可撤销: %s' % current,
                         'SELF_REQUEST_CANNOT_CANCEL', 409)

        _cancel_approval_tasks(ds, int(request_id))
        _transition(ds, int(request_id), current, 'cancelled')
        request['status'] = 'cancelled'
        _emit_event(ds, 'service.request_cancelled', request)
        return {'request_id': int(request_id), 'status': 'cancelled'}


def _detail_changes(ds, line_id: int) -> List[Dict[str, Any]]:
    return _scoped_query(
        ds,
        """
        SELECT id, seq, target_object, target_id, change_action,
               field_name, new_value, apply_status
        FROM person_change_request_lines
        WHERE request_line_id = ?
        ORDER BY seq, id
        """,
        [line_id], 'person_change_request_lines')


def _build_handler_changes(pending: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    changes: List[Dict[str, Any]] = []
    for row in pending:
        target_object = row['target_object']
        if row['change_action'] == 'create':
            raw = row.get('new_value')
            values = json.loads(raw) if raw else {}
            typed = {
                name: _coerce_from_storage(target_object, name, value)
                for name, value in values.items()
            }
            changes.append({
                'target_object': target_object,
                'change_action': 'create',
                'new_value': typed,
            })
        else:
            changes.append({
                'target_object': target_object,
                'target_id': int(row['target_id']),
                'change_action': 'update',
                'field_name': row['field_name'],
                'new_value': _coerce_from_storage(
                    target_object, row['field_name'], row.get('new_value')),
            })
    return changes


def _scoped_employee_identity(ds, party_id: int) -> tuple:
    profile = _scoped_one(
        ds, 'SELECT id FROM person_profiles WHERE party_id = ?',
        [party_id], 'person_profiles')
    if not profile:
        return '', ''
    row = _scoped_one(
        ds,
        """
        SELECT name, employee_no FROM employees
        WHERE person_profile_id = ? AND status = 'active'
        """,
        [profile['id']], 'employees')
    if not row:
        return '', ''
    return row.get('name') or '', row.get('employee_no') or ''


def fulfill_request(ds, request_id: int, *, approved_at: Optional[date] = None,
                    storage=None) -> Dict[str, Any]:
    """按明细履约并置 completed；已 applied 的明细跳过（幂等）。"""
    from meta.services.self_service_handlers import (
        fulfill_employment_certificate, fulfill_profile_change, get_handler)

    with ds.transaction():
        request = _scoped_one(
            ds,
            """
            SELECT id, request_no, status, requester_party_id, need_date
            FROM service_requests WHERE id = ?
            """,
            [int(request_id)], 'service_requests')
        if request is None:
            raise _error('申请不存在', 'SELF_REQUEST_NOT_FOUND', 404)
        status = request.get('status')
        if status == 'completed':
            return {'request_id': int(request_id), 'status': 'completed',
                    'target_rows_written': 0, 'already_completed': True}
        if status != 'approved':
            raise _error('申请未审批通过，不能履约: %s' % status,
                         'SELF_REQUEST_NOT_APPROVED', 409)

        approved = approved_at or date.today()
        need_date = _parse_date(request.get('need_date'), 'need_date')
        effective = max(approved, need_date) if need_date else approved

        lines = _scoped_query(
            ds,
            """
            SELECT id AS line_id, catalog_item_id
            FROM service_request_lines
            WHERE request_id = ?
            ORDER BY line_no, id
            """,
            [int(request_id)], 'service_request_lines')

        written = 0
        for line in lines:
            pending = [row for row in _detail_changes(ds, line['line_id'])
                       if row.get('apply_status') != 'applied']
            catalog = _scoped_one(
                ds, 'SELECT code FROM service_catalog_items WHERE id = ?',
                [line.get('catalog_item_id')], 'service_catalog_items') or {}
            handler = get_handler(catalog.get('code') or '')
            if handler is None:
                raise _error('目录项缺少履约执行器: %s'
                             % (catalog.get('code') or '-'),
                             'SELF_HANDLER_UNSUPPORTED')
            if handler.change_targets:
                if not pending:
                    continue
                result = fulfill_profile_change(
                    ds, int(request['requester_party_id']),
                    _build_handler_changes(pending), effective)
                written += int(result.get('target_rows_written') or 0)
            elif handler.document_type_code:
                name, employee_no = _scoped_employee_identity(
                    ds, int(request['requester_party_id']))
                fulfill_employment_certificate(
                    ds, request, approved_at=approved,
                    employee_name=name, employee_no=employee_no,
                    storage=storage)
                written += 1
            applied_at = _now()
            for row in pending:
                _scoped_execute(
                    ds,
                    """
                    UPDATE person_change_request_lines
                    SET apply_status = 'applied', applied_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    [applied_at, applied_at, row['id']],
                    'person_change_request_lines')

        _transition(ds, int(request_id), 'approved', 'completed')
        request['status'] = 'completed'
        _emit_event(ds, 'service.request_completed', request)
        return {'request_id': int(request_id), 'status': 'completed',
                'target_rows_written': written}


# ---------------------------------------------------------------- 读接口（T5）

def list_catalog(ds) -> List[Dict[str, Any]]:
    """上架且具备履约执行器的自助目录项（P0 = HR 两项）。"""
    from meta.services.self_service_handlers import HANDLERS

    rows = _scoped_query(
        ds,
        """
        SELECT id, code, name, requires_approval, default_priority
        FROM service_catalog_items
        WHERE status = 'active'
        ORDER BY id
        """,
        [], 'service_catalog_items')
    return [row for row in rows if row.get('code') in HANDLERS]


def list_requests(ds, ctx: SelfContext, *, status: Optional[str] = None,
                  cursor: Optional[int] = None,
                  limit: int = 20) -> Dict[str, Any]:
    """我的申请（按登录人 party_id 过滤，id 倒序键集分页）。"""
    size = max(1, min(int(limit or 20), 100))
    clauses = ['requester_party_id = ?']
    params: List[Any] = [ctx.party_id]
    if status:
        clauses.append('status = ?')
        params.append(status)
    if cursor:
        clauses.append('id < ?')
        params.append(int(cursor))
    # LIMIT 直接内联：租户谓词由 apply_tenant_scope 追加到参数尾部，
    # 若用占位符会与 WHERE 中的 ? 顺序错位（size 被当成 tenant_id）。
    rows = _scoped_query(
        ds,
        """
        SELECT id, request_no, title, status, priority, created_at, updated_at
        FROM service_requests
        WHERE %s
        ORDER BY id DESC
        LIMIT %d
        """ % (' AND '.join(clauses), size),
        params, 'service_requests')
    next_cursor = rows[-1]['id'] if len(rows) == size else None
    return {'items': rows, 'next_cursor': next_cursor}


def _current_values(ds, details: List[Dict[str, Any]]) -> None:
    """update 明细的前值按 (target_object, field) 批量取受控行，不落快照。"""
    groups: Dict[tuple, set] = {}
    for row in details:
        if (row.get('change_action') != 'update'
                or not row.get('target_id') or not row.get('field_name')):
            continue
        groups.setdefault(
            (row['target_object'], row['field_name']), set()).add(
                int(row['target_id']))
    values: Dict[tuple, Any] = {}
    for (target_object, field_name), ids in groups.items():
        table = _target_table(target_object)
        field = _meta_field(target_object, field_name)
        if field is None:
            continue
        column = getattr(field, 'db_column', None) or field_name
        ordered = sorted(ids)
        rows = _scoped_query(
            ds,
            'SELECT id, %s AS value FROM %s WHERE id IN (%s)'
            % (column, table, ', '.join('?' * len(ordered))),
            ordered, table)
        for row in rows:
            values[(target_object, field_name, int(row['id']))] = row['value']
    for row in details:
        if row.get('change_action') != 'update' or not row.get('target_id'):
            continue
        row['current_value'] = values.get(
            (row['target_object'], row.get('field_name'), int(row['target_id'])))


def request_detail(ds, ctx: SelfContext,
                   request_id: int) -> Dict[str, Any]:
    """申请详情：仅本人可见（他人申请一律 404，不泄露存在性）。"""
    request = _scoped_one(
        ds,
        """
        SELECT id, request_no, title, status, priority, need_date,
               description, created_at, updated_at, closed_at,
               requester_party_id
        FROM service_requests
        WHERE id = ?
        """,
        [int(request_id)], 'service_requests')
    if request is None or int(request.get('requester_party_id') or 0) != \
            int(ctx.party_id):
        raise _error('申请不存在', 'SELF_REQUEST_NOT_FOUND', 404)
    request.pop('requester_party_id', None)

    lines = _scoped_query(
        ds,
        """
        SELECT id, line_no, catalog_item_id, description, status
        FROM service_request_lines
        WHERE request_id = ?
        ORDER BY line_no, id
        """,
        [int(request_id)], 'service_request_lines')
    catalog_ids = sorted({int(line['catalog_item_id'])
                          for line in lines if line.get('catalog_item_id')})
    catalogs: Dict[int, Dict[str, Any]] = {}
    if catalog_ids:
        for row in _scoped_query(
                ds,
                'SELECT id, code, name FROM service_catalog_items '
                'WHERE id IN (%s)' % ', '.join('?' * len(catalog_ids)),
                catalog_ids, 'service_catalog_items'):
            catalogs[int(row['id'])] = row
    for line in lines:
        catalog = catalogs.get(int(line.get('catalog_item_id') or 0)) or {}
        line['catalog_code'] = catalog.get('code')
        line['catalog_name'] = catalog.get('name')
        details = _detail_changes(ds, int(line['id']))
        _current_values(ds, details)
        line['details'] = details

    tasks = _scoped_query(
        ds,
        """
        SELECT id, title, status, created_at, finished_at
        FROM tasks
        WHERE doc_ref_type = ? AND doc_ref_id = ?
        ORDER BY id
        """,
        [_SERVICE_REQUEST_OBJECT, int(request_id)], 'tasks')

    from meta.services.self_service_handlers import (
        DOC_TYPE_EMPLOYMENT_CERTIFICATE)

    documents = _scoped_query(
        ds,
        """
        SELECT id, document_type_code, document_no, issue_date,
               expiry_date, status
        FROM person_documents
        WHERE person_id = ? AND document_type_code = ?
        ORDER BY id DESC
        """,
        [int(ctx.party_id), DOC_TYPE_EMPLOYMENT_CERTIFICATE],
        'person_documents')

    return {'request': request, 'lines': lines, 'tasks': tasks,
            'documents': documents}


def document_for_download(ds, ctx: SelfContext, request_id: int,
                          document_id: int) -> Dict[str, Any]:
    """下载前校验：申请归属本人 + 文书归属本人，返回存储引用。"""
    request = _scoped_one(
        ds,
        """
        SELECT id, requester_party_id FROM service_requests WHERE id = ?
        """,
        [int(request_id)], 'service_requests')
    if request is None or int(request.get('requester_party_id') or 0) != \
            int(ctx.party_id):
        raise _error('申请不存在', 'SELF_REQUEST_NOT_FOUND', 404)
    document = _scoped_one(
        ds,
        """
        SELECT id, person_id, document_no, document_ref
        FROM person_documents WHERE id = ?
        """,
        [int(document_id)], 'person_documents')
    if document is None or int(document.get('person_id') or 0) != \
            int(ctx.party_id) or not document.get('document_ref'):
        raise _error('文书不存在', 'SELF_DOCUMENT_NOT_FOUND', 404)
    return document