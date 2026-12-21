# -*- coding: utf-8 -*-
"""员工入转调离编排的支撑件（HCM M2）。

只放与业务无关的读写 / 幂等 / 事件 / 旅程工具，供
``meta.services.employee_lifecycle_service`` 组合使用。
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.event_outbox import (
    PublisherContract,
    build_dedupe_key,
    enqueue_event,
)
from meta.core.idempotency import build_key
from meta.core.task_idempotency import (
    claim_idempotent,
    complete_idempotent,
    get_idempotent,
)
from meta.core.tenant_context import current_tenant_id
from meta.services.journey_service import create_journey
from meta.services.process_instance_service import create_process_instance
from meta.core.coercion import now_iso

EMPLOYEE_TABLE = 'employees'
EMPLOYMENT_TABLE = 'employment'
ASSIGNMENT_TABLE = 'assignment'
ORG_UNIT_TABLE = 'org_unit'
POSITION_TABLE = 'position'
PROBATION_TABLE = 'probation'
CHANGE_LOG_TABLE = 'object_change_log'
PARTY_TABLE = 'parties'
USER_TABLE = 'users'

EVENT_APP_ID = 'platform'
ACTIVE_ASSIGNMENT_STATUSES = ('active', 'planned')

#: 旅程模板（due_days 相对旅程基准日）
JOURNEY_TEMPLATES: Dict[str, List[Dict[str, Any]]] = {
    'onboarding': [
        {'task_code': 'onboarding_document', 'task_name': '入职材料收集',
         'assignee_role': 'hr', 'due_days': 0},
        {'task_code': 'access_provision', 'task_name': '账号与权限开通',
         'assignee_role': 'it', 'due_days': 1},
        {'task_code': 'probation_goal', 'task_name': '试用期目标设定',
         'assignee_role': 'manager', 'due_days': 7},
    ],
    'transfer': [
        {'task_code': 'work_handover', 'task_name': '工作交接',
         'assignee_role': 'manager', 'due_days': 0},
        {'task_code': 'access_update', 'task_name': '权限调整',
         'assignee_role': 'it', 'due_days': 0},
        {'task_code': 'payroll_notice', 'task_name': '薪酬社保变更',
         'assignee_role': 'hr', 'due_days': 0},
    ],
    'offboarding': [
        {'task_code': 'asset_return', 'task_name': '资产归还',
         'assignee_role': 'it', 'due_days': 0, 'is_blocking': True},
        {'task_code': 'access_revoke', 'task_name': '权限回收',
         'assignee_role': 'it', 'due_days': 0, 'is_blocking': True},
        {'task_code': 'final_payroll', 'task_name': '末次薪酬结算',
         'assignee_role': 'hr', 'due_days': 0},
    ],
}


class LifecycleError(ValueError):
    """入转调离校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str,
                 detail: Optional[Dict[str, Any]] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


# ── 时间 / 查询 ─────────────────────────────────────────────────────────────

def now() -> str:
    return now_iso()


def parse_date(value: Any) -> Optional[date]:
    if value is None:
        return None
    text = str(value).strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError:
        return None


def date_text(value: Any) -> str:
    parsed = parse_date(value)
    return parsed.isoformat() if parsed else str(value)


def day_before(value: date) -> date:
    return value - timedelta(days=1)


def query(ds, sql: str, params: Optional[List[Any]] = None) -> List[Dict[str, Any]]:
    cursor = ds.execute(sql, list(params or []))
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def one(ds, sql: str, params: Optional[List[Any]] = None) -> Optional[Dict[str, Any]]:
    rows = query(ds, sql, params)
    return rows[0] if rows else None


def execute(ds, sql: str, params: Optional[List[Any]] = None):
    return ds.execute(sql, list(params or []))


def table_exists(ds, table: str) -> bool:
    try:
        rows = ds.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,)).fetchall()
    except Exception:  # noqa: BLE001
        return False
    return bool(rows)


def has_column(ds, table: str, column: str) -> bool:
    try:
        rows = ds.execute('PRAGMA table_info(%s)' % table).fetchall()
    except Exception:  # noqa: BLE001
        return False
    return any(row[1] == column for row in rows)


def tenant_condition(ds, table: str, params: List[Any], tenant: int,
                  alias: str = '') -> str:
    if not has_column(ds, table, 'tenant_id'):
        return ''
    params.append(tenant)
    prefix = (alias + '.') if alias else ''
    return ' AND %stenant_id = ?' % prefix


def person_profile_table(ds) -> str:
    return 'person_profiles' if table_exists(ds, 'person_profiles') else 'person_profile'


# ── 事件 / 变更日志 ─────────────────────────────────────────────────────────

def emit(ds, event_name: str, entity: str, entity_id: Optional[int],
         payload: Dict[str, Any], fingerprint: Any) -> None:
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=event_name,
            entity=entity,
            trigger='event',
        ),
        entity_id=entity_id,
        payload=payload,
        transaction_id='%s:%s' % (event_name, entity_id),
        dedupe_key=build_dedupe_key(event_name, entity, entity_id, fingerprint),
    )


def write_change_log(ds, tenant: int, *, entity_type: str, entity_id: int,
                     change_type: str, effective_date: str, actor: str,
                     reason_code: Optional[str] = None,
                     process_instance_id: Optional[int] = None,
                     field_name: Optional[str] = None,
                     before_value: Any = None,
                     after_value: Any = None) -> None:
    if not table_exists(ds, CHANGE_LOG_TABLE):
        return
    execute(
        ds,
        'INSERT INTO object_change_log (entity_type, entity_id, change_type, '
        'field_name, before_value, after_value, effective_date, '
        'effective_sequence, applied_at, actor, reason_code, '
        'process_instance_id, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [entity_type, entity_id, change_type, field_name,
         None if before_value is None else str(before_value),
         None if after_value is None else str(after_value),
         effective_date, 1, now(), actor, reason_code,
         process_instance_id, tenant])


# ── 请求幂等 ────────────────────────────────────────────────────────────────

def begin_request(ds, scope: str, request_id: Optional[str]):
    """领取请求幂等键；重复请求返回首次结果。"""
    if not request_id:
        return None
    key = build_key(scope, request_id)
    if claim_idempotent(ds, key, scope='http'):
        return {'key': key, 'replay': None, 'claimed': True}
    stored = get_idempotent(ds, key) or {}
    if stored.get('status') != 'completed':
        raise LifecycleError('request_in_progress',
                             '同一 request_id 正在处理中: %s' % request_id)
    return {'key': key, 'replay': stored.get('result'), 'claimed': False}


def finish_request(ds, claim, result: Dict[str, Any]) -> None:
    if claim and claim.get('claimed'):
        complete_idempotent(ds, claim['key'], result)


def replay(claim) -> Optional[Dict[str, Any]]:
    if claim and claim.get('replay') is not None:
        result = dict(claim['replay'])
        result['idempotent'] = True
        return result
    return None


# ── 旅程（尽力而为） ────────────────────────────────────────────────────────

def create_journey_best_effort(ds, journey_type: str, person_id: int, *,
                               base_date: date,
                               effective_date: Optional[str] = None,
                               tenant: int,
                               actor: str = 'system') -> Optional[int]:
    try:
        process = create_process_instance(
            ds, process_type=journey_type,
            title='%s-%s' % (journey_type, person_id),
            subject_party_id=person_id, state='draft',
            effective_date=effective_date or base_date.isoformat(),
            tenant_id=tenant, created_by=actor)
        tasks = []
        for template in JOURNEY_TEMPLATES.get(journey_type, []):
            tasks.append({
                'task_code': template['task_code'],
                'task_name': template['task_name'],
                'assignee_role': template['assignee_role'],
                'due_date': (base_date + timedelta(
                    days=template.get('due_days') or 0)).isoformat(),
                'is_blocking': bool(template.get('is_blocking')),
            })
        journey = create_journey(
            ds, process_instance_id=process['id'],
            journey_type=journey_type, subject_party_id=person_id,
            owner_party_id=person_id,
            due_date=(base_date + timedelta(days=30)).isoformat(),
            tasks=tasks, tenant_id=tenant, created_by=actor)
        return journey['journey_id']
    except Exception:  # noqa: BLE001 - 旅程失败不阻断主数据事务
        return None


# ── 读取 ────────────────────────────────────────────────────────────────────

def load_position(ds, position_id: int, tenant: int) -> Dict[str, Any]:
    params: List[Any] = [position_id]
    sql = ('SELECT id, org_unit_id, title, hiring_status, status FROM position '
           'WHERE id = ?' + tenant_condition(ds, POSITION_TABLE, params, tenant))
    position = one(ds, sql, params)
    if position is None:
        raise LifecycleError('position_not_found', '岗位不存在: %s' % position_id)
    return position


def load_org_unit(ds, org_unit_id: int, tenant: int) -> Dict[str, Any]:
    params: List[Any] = [org_unit_id]
    sql = ('SELECT id, code, name, legal_entity_id, security_org_id'
           ' FROM org_unit WHERE id = ?'
           + tenant_condition(ds, ORG_UNIT_TABLE, params, tenant))
    org_unit = one(ds, sql, params)
    if org_unit is None:
        raise LifecycleError('org_unit_not_found', '组织不存在: %s' % org_unit_id)
    return org_unit


def load_active_primary_assignment(ds, tenant: int,
                                   person_id: int) -> Optional[Dict[str, Any]]:
    params: List[Any] = [person_id]
    sql = ('SELECT a.id, a.employment_id, a.org_unit_id, a.position_id, '
           'emp.legal_entity_id, emp.employee_id '
           'FROM assignment a JOIN employment emp ON emp.id = a.employment_id '
           'WHERE emp.person_id = ? AND emp.status = \'active\' '
           'AND a.status = \'active\' AND a.is_primary = 1'
           + tenant_condition(ds, EMPLOYMENT_TABLE, params, tenant, 'emp')
           + tenant_condition(ds, ASSIGNMENT_TABLE, params, tenant, 'a')
           + ' ORDER BY a.effective_start_date DESC, a.id DESC LIMIT 1')
    return one(ds, sql, params)


def find_active_employment(ds, tenant: int,
                           person_id: int) -> Optional[Dict[str, Any]]:
    params: List[Any] = [person_id]
    sql = ("SELECT id, employee_id, legal_entity_id FROM employment "
           "WHERE person_id = ? AND status = 'active'"
           + tenant_condition(ds, EMPLOYMENT_TABLE, params, tenant)
           + ' ORDER BY id DESC LIMIT 1')
    return one(ds, sql, params)


def ensure_person_profile(ds, tenant: int, person_id: int) -> int:
    table = person_profile_table(ds)
    params: List[Any] = [person_id]
    sql = 'SELECT id FROM %s WHERE party_id = ?' % table
    sql += tenant_condition(ds, table, params, tenant)
    row = one(ds, sql, params)
    if row is not None:
        return int(row['id'])
    columns = ['party_id']
    values: List[Any] = [person_id]
    if has_column(ds, table, 'tenant_id'):
        columns.append('tenant_id')
        values.append(tenant)
    cursor = execute(
        ds,
        'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ','.join(columns), ','.join('?' for _ in columns)),
        values)
    return int(cursor.lastrowid)


def find_user_id(ds, tenant: int, person_id: int) -> Optional[int]:
    if not table_exists(ds, USER_TABLE) or not has_column(
            ds, USER_TABLE, 'party_id'):
        return None
    params: List[Any] = [person_id]
    sql = 'SELECT id FROM users WHERE party_id = ?'
    sql += tenant_condition(ds, USER_TABLE, params, tenant)
    sql += ' ORDER BY id LIMIT 1'
    row = one(ds, sql, params)
    return int(row['id']) if row else None


def party_name(ds, person_id: int) -> Optional[str]:
    if not table_exists(ds, PARTY_TABLE) or not has_column(
            ds, PARTY_TABLE, 'name'):
        return None
    params = [person_id]
    sql = 'SELECT name FROM parties WHERE id = ?'
    sql += tenant_condition(ds, PARTY_TABLE, params, current_tenant_id())
    row = one(ds, sql, params)
    return row.get('name') if row else None


# ── 写入 ────────────────────────────────────────────────────────────────────

def insert_assignment(ds, tenant: int, employment_id: int,
                      position_id: Optional[int], org_unit_id: int,
                      effective: date, *, assignment_type: str,
                      is_primary: int, status: str, source: str,
                      effective_end_date: Optional[str] = None,
                      manager_employee_id: Optional[int] = None) -> int:
    cursor = execute(
        ds,
        'INSERT INTO assignment (employment_id, position_id, org_unit_id, '
        'manager_employee_id, fte, assignment_type, is_primary, status, '
        'probation_status, source, effective_start_date, effective_end_date, '
        'effective_sequence, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [employment_id, position_id, org_unit_id, manager_employee_id, 1.0,
         assignment_type, bool(is_primary), status, 'none', source,
         effective.isoformat(), effective_end_date, 1, tenant])
    return int(cursor.lastrowid)


def end_assignment(ds, tenant: int, assignment_id: int, end_date: str, *,
                   actor: str, reason_code: Optional[str] = None,
                   process_instance_id: Optional[int] = None) -> None:
    params = [end_date, assignment_id]
    sql = ("UPDATE assignment SET status = 'ended', effective_end_date = ? "
           'WHERE id = ?')
    execute(ds, sql + tenant_condition(ds, ASSIGNMENT_TABLE, params, tenant),
            params)
    write_change_log(
        ds, tenant, entity_type='assignment', entity_id=assignment_id,
        change_type='end', effective_date=end_date, actor=actor,
        reason_code=reason_code, process_instance_id=process_instance_id,
        field_name='status', before_value='active', after_value='ended')


def end_employment(ds, tenant: int, employment_id: int, end_date: str, *,
                   actor: str, reason_code: Optional[str] = None,
                   process_instance_id: Optional[int] = None) -> None:
    params = [end_date, employment_id]
    sql = ("UPDATE employment SET status = 'ended', service_end_date = ? "
           'WHERE id = ?')
    execute(ds, sql + tenant_condition(ds, EMPLOYMENT_TABLE, params, tenant),
            params)
    write_change_log(
        ds, tenant, entity_type='employment', entity_id=employment_id,
        change_type='end', effective_date=end_date, actor=actor,
        reason_code=reason_code, process_instance_id=process_instance_id,
        field_name='status', before_value='active', after_value='ended')


def update_employee_location(ds, tenant: int, employee_id: Optional[int],
                             legal_entity_id: int,
                             position_id: Optional[int]) -> None:
    """更新 employees 兼容投影：org_id=主雇佣法人雇主，position_id=主职岗位。"""
    if employee_id is None:
        return
    params = [legal_entity_id, position_id, employee_id]
    sql = 'UPDATE employees SET org_id = ?, position_id = ? WHERE id = ?'
    execute(ds, sql + tenant_condition(ds, EMPLOYEE_TABLE, params, tenant),
            params)