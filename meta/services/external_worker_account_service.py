# -*- coding: utf-8 -*-
"""外部人员账号开通（P0-5 ProvisionWorkerAccount）。

契约（spec §5 外部用工 / §15.1 ProvisionWorkerAccount / SS23 / R3）：
- 账号以 party(person) 为身份锚：party 必须存在且为 active；
- 外部劳动力域只读 party(person)，**不创建/修改 employee / employment**；
- 角色集由 worker type（``external_workers.worker_category``）决定，
  只允许来自 ``external_worker`` 权限集；
- 明令禁止员工自助 / 经理 / 薪酬角色（SS23）；
- 开通后回写 ``external_workers.user_id``，并发 ``WorkerAccountProvisioned``
  （平台事件名 ``external_worker.account_provisioned``）。

角色授予统一走「用户 → 个人组织 → 权限集」路径（PermissionService），
不直接写 user_permission_sets。
"""

from __future__ import annotations

import json
import secrets
import string
from datetime import datetime
from typing import Any, Dict, List, Optional

from meta.core.event_names import (
    EXTERNAL_WORKER_ACCOUNT_PROVISIONED,
    EXTERNAL_WORKER_ACCOUNT_SUSPENDED,
    EXTERNAL_WORKER_OFFBOARDED,
)
from meta.core.event_outbox import PublisherContract, enqueue_event
from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import apply_tenant_scope
from meta.services.permission_service import PermissionService

#: worker type（worker_category）→ 允许的权限集编码。
#: SS23：外部人员只允许从 external_worker 权限集授权。
WORKER_TYPE_ROLE_SETS = {
    'contractor': ('external_worker',),
    'consultant': ('external_worker',),
    'intern': ('external_worker',),
    'volunteer': ('external_worker',),
    'student': ('external_worker',),
    'seasonal': ('external_worker',),
}

DEFAULT_WORKER_ROLE_SET = ('external_worker',)

#: SS23 明令禁止的角色（即使映射被误改也拒绝）。
FORBIDDEN_ROLE_CODES = frozenset({
    'employee',
    'employee_self_service',
    'manager',
    'manager_self_service',
    'payroll',
    'payroll_admin',
})

PERMISSION_SET_LABELS = {
    'external_worker': ('外部人员', '外部人员基础权限集（SS23）'),
}

EVENT_APP_ID = 'platform'


class ExternalWorkerAccountError(Exception):
    """账号开通校验/执行失败。"""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


# ── 数据访问（统一经租户守卫，便于 raw-SQL lint 识别）──────────────────────
def _tenant_scoped_query(ds, sql: str, params=None, table: Optional[str] = None):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=ds)
    query_fn = getattr(ds, 'query', None)
    if callable(query_fn):
        return list(query_fn(scoped_sql, scoped_params))
    cursor = ds.execute(scoped_sql, scoped_params)
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _tenant_scoped_execute(ds, sql: str, params=None,
                           table: Optional[str] = None):
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, table, data_source=ds)
    return ds.execute(scoped_sql, scoped_params)


# ── 读取 ──────────────────────────────────────────────────────────────────
def _load_worker(ds, external_worker_id=None, person_id=None) -> Optional[Dict[str, Any]]:
    if external_worker_id not in (None, ''):
        rows = _tenant_scoped_query(
            ds, 'SELECT * FROM external_workers WHERE id = ?',
            [external_worker_id], 'external_workers')
    else:
        rows = _tenant_scoped_query(
            ds, 'SELECT * FROM external_workers WHERE person_id = ? '
                'ORDER BY id DESC', [person_id], 'external_workers')
    return rows[0] if rows else None


def _load_party(ds, party_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM parties WHERE id = ?', [party_id], 'parties')
    return rows[0] if rows else None


def _load_user(ds, user_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM users WHERE id = ?', [user_id], 'users')
    return rows[0] if rows else None


def _find_user_by_username(ds, username: str) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM users WHERE username = ?', [username], 'users')
    return rows[0] if rows else None


def _person_email(ds, person_id) -> str:
    rows = _tenant_scoped_query(
        ds, 'SELECT email FROM person_profiles WHERE party_id = ?',
        [person_id], 'person_profiles')
    for row in rows:
        email = str(row.get('email') or '').strip()
        if email:
            return email
    rows = _tenant_scoped_query(
        ds, "SELECT value FROM person_contacts WHERE person_id = ? "
            "AND contact_type = 'email' ORDER BY is_primary DESC, id",
        [person_id], 'person_contacts')
    for row in rows:
        email = str(row.get('value') or '').strip()
        if email:
            return email
    return ''


# ── 角色 ──────────────────────────────────────────────────────────────────
def resolve_worker_role_codes(worker_category: Optional[str]) -> List[str]:
    """worker type → 允许的角色编码集；未知类型回退到默认外部人员集。"""
    category = str(worker_category or '').strip().lower()
    codes = WORKER_TYPE_ROLE_SETS.get(category, DEFAULT_WORKER_ROLE_SET)
    forbidden = [code for code in codes if code in FORBIDDEN_ROLE_CODES]
    if forbidden:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_ROLE_NOT_ALLOWED',
            '外部人员禁止授予角色: %s' % ', '.join(sorted(forbidden)), 403)
    return list(codes)


def _ensure_permission_set(ds, code: str) -> int:
    rows = _tenant_scoped_query(
        ds, 'SELECT id FROM permission_sets WHERE code = ?',
        [code], 'permission_sets')
    if rows:
        return int(rows[0]['id'])
    name, description = PERMISSION_SET_LABELS.get(code, (code, ''))
    cursor = _tenant_scoped_execute(
        ds, 'INSERT INTO permission_sets '
            '(code, name, description, is_system, is_active) '
            'VALUES (?, ?, ?, 1, 1)',
        [code, name, description], 'permission_sets')
    new_id = getattr(cursor, 'lastrowid', None)
    if not new_id:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_PERMISSION_SET_FAILED',
            '权限集创建失败: %s' % code, 500)
    return int(new_id)


def _assign_roles(ds, user_id: int, role_codes: List[str]) -> List[int]:
    service = PermissionService(ds)
    permission_set_ids = []
    for code in role_codes:
        ps_id = _ensure_permission_set(ds, code)
        if not service.assign_permission_set(user_id, ps_id):
            raise ExternalWorkerAccountError(
                'WORKER_ACCOUNT_ROLE_ASSIGN_FAILED',
                '角色授予失败: %s' % code, 500)
        permission_set_ids.append(ps_id)
    return permission_set_ids


# ── 审计 / 事件 ───────────────────────────────────────────────────────────
def _write_audit(ds, actor, worker: Dict[str, Any], user_id: int,
                 role_codes: List[str]) -> None:
    extra = {
        'external_worker_id': worker.get('id'),
        'person_id': worker.get('person_id'),
        'user_id': user_id,
        'worker_category': worker.get('worker_category'),
        'role_codes': role_codes,
    }
    actor_id = actor if isinstance(actor, int) else None
    _tenant_scoped_execute(
        ds,
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        'object_id, action, field_name, old_value, new_value, user_id, '
        'user_name, created_at, reason_code, extra_data) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ['business', 'INFO', 'external_worker', worker.get('id'),
         'PROVISION_WORKER_ACCOUNT', 'user_id', None, str(user_id),
         actor_id, str(actor or 'system'),
         datetime.now().isoformat(timespec='seconds'),
         'PROVISION_WORKER_ACCOUNT',
         json.dumps(extra, ensure_ascii=False)],
        'audit_logs')


def _emit_provisioned(ds, worker: Dict[str, Any], user_id: int,
                      role_codes: List[str]) -> None:
    contract = PublisherContract(
        app_id=EVENT_APP_ID,
        name=EXTERNAL_WORKER_ACCOUNT_PROVISIONED,
        entity='external_worker',
        trigger='command',
    )
    payload = {
        'external_worker_id': worker.get('id'),
        'person_id': worker.get('person_id'),
        'user_id': user_id,
        'worker_category': worker.get('worker_category'),
        'role_codes': role_codes,
    }
    enqueue_event(
        ds, contract, entity_id=str(worker.get('id')), payload=payload,
        transaction_id='provision_worker_account:%s:%s'
                       % (worker.get('id'), user_id))


# ── 主流程 ────────────────────────────────────────────────────────────────
def _default_data_source():
    from meta.services.query_service import _get_data_source
    try:
        return _get_data_source()
    except Exception:
        return None


def _generate_temporary_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits + '!@#$%^&*'
    return ''.join(secrets.choice(alphabet) for _ in range(length))


def _hash_password(password: str) -> str:
    from meta.services.auth_provider import _hash_password_pbdkdf2
    return _hash_password_pbdkdf2(password)


def provision_worker_account(external_worker_id=None, *,
                             person_id=None,
                             username: Optional[str] = None,
                             email: Optional[str] = None,
                             display_name: Optional[str] = None,
                             actor: str = '',
                             data_source=None) -> Dict[str, Any]:
    """为外部人员开通登录账号（幂等：已绑定 user 时直接返回）。

    Args:
        external_worker_id: 外部用工记录 id（优先）。
        person_id: 未给 external_worker_id 时按 person（party id）定位。
        username: 登录名；缺省取 external_worker_no。
        email: 登录邮箱；缺省取人员档案 / 人员联系邮箱。
        display_name: 显示名；缺省取 party.name。
        actor: 操作人（审计留痕）。
        data_source: 可注入数据源（测试用）。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    if external_worker_id in (None, '') and person_id in (None, ''):
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_ARGUMENT_MISSING',
            'external_worker_id / person_id 不能同时为空')

    worker = _load_worker(ds, external_worker_id, person_id)
    if worker is None:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_WORKER_NOT_FOUND', '外部用工记录不存在', 404)

    worker_id = worker.get('id')
    party_id = worker.get('person_id')
    role_codes = resolve_worker_role_codes(worker.get('worker_category'))

    # 幂等：已开通账号直接返回，不重复建号 / 不覆盖角色。
    existing_user_id = worker.get('user_id')
    if existing_user_id not in (None, ''):
        existing_user = _load_user(ds, existing_user_id)
        if existing_user is not None:
            return {
                'created': False,
                'reused': True,
                'user_id': int(existing_user_id),
                'username': existing_user.get('username'),
                'party_id': party_id,
                'external_worker_id': worker_id,
                'worker_category': worker.get('worker_category'),
                'role_codes': role_codes,
                'permission_set_ids': [],
                'initial_password': None,
                'must_change_password': bool(
                    existing_user.get('must_change_password')),
                'event_name': EXTERNAL_WORKER_ACCOUNT_PROVISIONED,
            }

    party = _load_party(ds, party_id)
    if party is None:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_PARTY_NOT_FOUND', 'party(person) 不存在', 404)
    if party.get('party_type') not in (None, '', 'person'):
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_PARTY_NOT_PERSON',
            '外部人员账号只能绑定 party_type=person（R3）', 422)
    if str(party.get('status') or 'active') != 'active':
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_PARTY_INACTIVE',
            'party 已停用/已合并，禁止开通账号', 409)

    resolved_username = (username or '').strip() or str(
        worker.get('external_worker_no') or '').strip()
    if not resolved_username:
        resolved_username = 'ext-%s' % worker_id
    conflict = _find_user_by_username(ds, resolved_username)
    if conflict is not None:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_USERNAME_TAKEN',
            '登录名已被占用: %s' % resolved_username, 409)

    resolved_email = (email or '').strip() or _person_email(ds, party_id)
    if not resolved_email:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_EMAIL_REQUIRED',
            '缺少邮箱（人员档案 / 人员联系均未提供）', 422)

    resolved_display_name = ((display_name or '').strip()
                             or str(party.get('name') or '').strip()
                             or resolved_username)

    initial_password = _generate_temporary_password()
    cursor = _tenant_scoped_execute(
        ds,
        'INSERT INTO users (username, email, display_name, party_id, '
        'password_hash, status, must_change_password, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [resolved_username, resolved_email, resolved_display_name, party_id,
         _hash_password(initial_password), 'active', 1, current_tenant_id()],
        'users')
    user_id = getattr(cursor, 'lastrowid', None)
    if not user_id:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_USER_CREATE_FAILED', '账号创建失败', 500)

    try:
        permission_set_ids = _assign_roles(ds, int(user_id), role_codes)
        _tenant_scoped_execute(
            ds, 'UPDATE external_workers SET user_id = ? WHERE id = ?',
            [int(user_id), worker_id], 'external_workers')
        _write_audit(ds, actor, worker, int(user_id), role_codes)
        _emit_provisioned(ds, worker, int(user_id), role_codes)
    except Exception:
        # 角色/绑定失败时撤销账号，避免「有 user 无外部权限」的半成品。
        _tenant_scoped_execute(
            ds, 'DELETE FROM users WHERE id = ?', [int(user_id)], 'users')
        raise

    return {
        'created': True,
        'reused': False,
        'user_id': int(user_id),
        'username': resolved_username,
        'party_id': party_id,
        'external_worker_id': worker_id,
        'worker_category': worker.get('worker_category'),
        'role_codes': role_codes,
        'permission_set_ids': permission_set_ids,
        'initial_password': initial_password,
        'must_change_password': True,
        'event_name': EXTERNAL_WORKER_ACCOUNT_PROVISIONED,
    }


# ── 离场（P0-5 OffboardExternalWorker）───────────────────────────────────────
#: 已离场终态（幂等：重复调用直接返回，不再校验回收项）。
OFFBOARDED_STATUS = 'inactive'

#: 视为「未回收」的资产状态。
_OUTSTANDING_ASSET_STATUS = ('assigned',)
#: 视为「权限未回收」的访问状态。
_ACTIVE_ACCESS_STATUS = ('pending', 'active', 'suspended')
#: 视为「工时未封账」的工时单状态。
_UNSETTLED_TIMESHEET_STATUS = ('draft', 'submitted', 'rejected')


def _load_outstanding_assets(ds, worker_id) -> List[Dict[str, Any]]:
    placeholders = ', '.join('?' for _ in _OUTSTANDING_ASSET_STATUS)
    return _tenant_scoped_query(
        ds,
        'SELECT id FROM external_worker_assets WHERE external_worker_id = ? '
        'AND status IN (%s) '
        "AND (returned_at IS NULL OR returned_at = '') ORDER BY id"
        % placeholders,
        [worker_id] + list(_OUTSTANDING_ASSET_STATUS),
        'external_worker_assets')


def _load_revoked_pending_accesses(ds, worker_id) -> List[Dict[str, Any]]:
    placeholders = ', '.join('?' for _ in _ACTIVE_ACCESS_STATUS)
    return _tenant_scoped_query(
        ds,
        'SELECT id FROM security_accesses WHERE external_worker_id = ? '
        'AND status IN (%s) ORDER BY id' % placeholders,
        [worker_id] + list(_ACTIVE_ACCESS_STATUS),
        'security_accesses')


def _load_unsettled_timesheets(ds, worker_id) -> List[Dict[str, Any]]:
    work_orders = _tenant_scoped_query(
        ds, 'SELECT id FROM external_work_orders WHERE external_worker_id = ? '
            'ORDER BY id', [worker_id], 'external_work_orders')
    order_ids = [row['id'] for row in work_orders]
    if not order_ids:
        return []
    order_placeholders = ', '.join('?' for _ in order_ids)
    status_placeholders = ', '.join('?' for _ in _UNSETTLED_TIMESHEET_STATUS)
    return _tenant_scoped_query(
        ds,
        'SELECT id FROM timesheets WHERE external_work_order_id IN (%s) '
        'AND status IN (%s) ORDER BY id'
        % (order_placeholders, status_placeholders),
        order_ids + list(_UNSETTLED_TIMESHEET_STATUS),
        'timesheets')


def _write_offboard_audit(ds, actor, worker: Dict[str, Any], user_id,
                          previous_status: str, user_suspended: bool) -> None:
    extra = {
        'external_worker_id': worker.get('id'),
        'person_id': worker.get('person_id'),
        'user_id': user_id,
        'previous_status': previous_status,
        'status': OFFBOARDED_STATUS,
        'user_suspended': user_suspended,
    }
    actor_id = actor if isinstance(actor, int) else None
    _tenant_scoped_execute(
        ds,
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        'object_id, action, field_name, old_value, new_value, user_id, '
        'user_name, created_at, reason_code, extra_data) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ['business', 'INFO', 'external_worker', worker.get('id'),
         'OFFBOARD_WORKER_ACCOUNT', 'status', previous_status,
         OFFBOARDED_STATUS, actor_id, str(actor or 'system'),
         datetime.now().isoformat(timespec='seconds'),
         'OFFBOARD_WORKER_ACCOUNT',
         json.dumps(extra, ensure_ascii=False)],
        'audit_logs')


def _emit_offboarded(ds, worker: Dict[str, Any], user_id,
                     previous_status: str) -> List[str]:
    transaction_id = 'offboard_worker_account:%s' % worker.get('id')
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=EXTERNAL_WORKER_OFFBOARDED,
            entity='external_worker',
            trigger='command',
        ),
        entity_id=str(worker.get('id')),
        payload={
            'external_worker_id': worker.get('id'),
            'person_id': worker.get('person_id'),
            'user_id': user_id,
            'previous_status': previous_status,
            'status': OFFBOARDED_STATUS,
        },
        transaction_id=transaction_id,
    )
    event_names = [EXTERNAL_WORKER_OFFBOARDED]
    if user_id not in (None, ''):
        enqueue_event(
            ds,
            PublisherContract(
                app_id=EVENT_APP_ID,
                name=EXTERNAL_WORKER_ACCOUNT_SUSPENDED,
                entity='user',
                trigger='command',
            ),
            entity_id=str(user_id),
            payload={
                'user_id': user_id,
                'external_worker_id': worker.get('id'),
                'status': OFFBOARDED_STATUS,
            },
            transaction_id='%s:%s' % (transaction_id, user_id),
        )
        event_names.append(EXTERNAL_WORKER_ACCOUNT_SUSPENDED)
    return event_names


def offboard_worker_account(external_worker_id=None, *,
                            person_id=None,
                            actor: str = '',
                            data_source=None) -> Dict[str, Any]:
    """外部人员离场：停用登录账号并置外部用工为 inactive（幂等）。

    守卫（spec §15.1 OffboardExternalWorker / §5.4）：
    - 资产与权限已回收：无未归还资产、无未撤销的门禁/系统访问；
    - 工时结算已封账：关联工时单均为 approved / invoiced。

    保留 ``person_id`` 与历史记录（SS23）；只写 ``users`` / ``external_workers``，
    **不创建/修改 employee / employment**（R3）。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    if external_worker_id in (None, '') and person_id in (None, ''):
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_ARGUMENT_MISSING',
            'external_worker_id / person_id 不能同时为空')

    worker = _load_worker(ds, external_worker_id, person_id)
    if worker is None:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_WORKER_NOT_FOUND', '外部用工记录不存在', 404)

    worker_id = worker.get('id')
    user_id = worker.get('user_id')
    previous_status = str(worker.get('status') or '')

    # 幂等：已离场直接返回，不重复写审计/事件。
    if previous_status == OFFBOARDED_STATUS:
        return {
            'offboarded': False,
            'reused': True,
            'external_worker_id': worker_id,
            'user_id': user_id,
            'previous_status': previous_status,
            'status': OFFBOARDED_STATUS,
            'user_suspended': False,
            'event_names': [],
        }

    # 守卫 1：资产已回收
    outstanding_assets = _load_outstanding_assets(ds, worker_id)
    if outstanding_assets:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_ASSETS_OUTSTANDING',
            '仍有未归还资产，禁止离场: %s' % ', '.join(
                str(row['id']) for row in outstanding_assets), 409)

    # 守卫 2：权限已回收
    active_accesses = _load_revoked_pending_accesses(ds, worker_id)
    if active_accesses:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_ACCESS_NOT_REVOKED',
            '仍有未撤销的门禁/系统权限，禁止离场: %s' % ', '.join(
                str(row['id']) for row in active_accesses), 409)

    # 守卫 3：工时结算已封账
    unsettled = _load_unsettled_timesheets(ds, worker_id)
    if unsettled:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_TIMESHEET_UNSETTLED',
            '仍有未封账工时单（需 approved/invoiced），禁止离场: %s' % ', '.join(
                str(row['id']) for row in unsettled), 409)

    now = datetime.now().isoformat(timespec='seconds')
    user_suspended = False
    if user_id not in (None, ''):
        user = _load_user(ds, user_id)
        if user is not None and str(user.get('status') or '') != 'inactive':
            _tenant_scoped_execute(
                ds, 'UPDATE users SET status = ? WHERE id = ?',
                ['inactive', int(user_id)], 'users')
            user_suspended = True

    _tenant_scoped_execute(
        ds,
        'UPDATE external_workers SET status = ?, end_date = COALESCE(end_date, ?), '
        'updated_at = ? WHERE id = ?',
        [OFFBOARDED_STATUS, now[:10], now, worker_id], 'external_workers')
    _write_offboard_audit(ds, actor, worker, user_id, previous_status,
                          user_suspended)
    event_names = _emit_offboarded(ds, worker, user_id, previous_status)

    # 账号停用后令牌立即失效（token_version 独立存储，见 token_version_service）。
    if user_suspended:
        from meta.services.token_version_service import token_version_service
        token_version_service.bump([int(user_id)])

    return {
        'offboarded': True,
        'reused': False,
        'external_worker_id': worker_id,
        'user_id': user_id,
        'previous_status': previous_status,
        'status': OFFBOARDED_STATUS,
        'user_suspended': user_suspended,
        'event_names': event_names,
    }


# ── 离场（P0-5 OffboardExternalWorker）───────────────────────────────────────
#: 已离场终态（幂等：重复调用直接返回，不再校验回收项）。
OFFBOARDED_STATUS = 'inactive'

#: 视为「未回收」的资产状态。
_OUTSTANDING_ASSET_STATUS = ('assigned',)
#: 视为「权限未回收」的访问状态。
_ACTIVE_ACCESS_STATUS = ('pending', 'active', 'suspended')
#: 视为「工时未封账」的工时单状态。
_UNSETTLED_TIMESHEET_STATUS = ('draft', 'submitted', 'rejected')


def _load_outstanding_assets(ds, worker_id) -> List[Dict[str, Any]]:
    placeholders = ', '.join('?' for _ in _OUTSTANDING_ASSET_STATUS)
    return _tenant_scoped_query(
        ds,
        'SELECT id FROM external_worker_assets WHERE external_worker_id = ? '
        'AND status IN (%s) '
        "AND (returned_at IS NULL OR returned_at = '') ORDER BY id"
        % placeholders,
        [worker_id] + list(_OUTSTANDING_ASSET_STATUS),
        'external_worker_assets')


def _load_revoked_pending_accesses(ds, worker_id) -> List[Dict[str, Any]]:
    placeholders = ', '.join('?' for _ in _ACTIVE_ACCESS_STATUS)
    return _tenant_scoped_query(
        ds,
        'SELECT id FROM security_accesses WHERE external_worker_id = ? '
        'AND status IN (%s) ORDER BY id' % placeholders,
        [worker_id] + list(_ACTIVE_ACCESS_STATUS),
        'security_accesses')


def _load_unsettled_timesheets(ds, worker_id) -> List[Dict[str, Any]]:
    work_orders = _tenant_scoped_query(
        ds, 'SELECT id FROM external_work_orders WHERE external_worker_id = ? '
            'ORDER BY id', [worker_id], 'external_work_orders')
    order_ids = [row['id'] for row in work_orders]
    if not order_ids:
        return []
    order_placeholders = ', '.join('?' for _ in order_ids)
    status_placeholders = ', '.join('?' for _ in _UNSETTLED_TIMESHEET_STATUS)
    return _tenant_scoped_query(
        ds,
        'SELECT id FROM timesheets WHERE external_work_order_id IN (%s) '
        'AND status IN (%s) ORDER BY id'
        % (order_placeholders, status_placeholders),
        order_ids + list(_UNSETTLED_TIMESHEET_STATUS),
        'timesheets')


def _write_offboard_audit(ds, actor, worker: Dict[str, Any], user_id,
                          previous_status: str, user_suspended: bool) -> None:
    extra = {
        'external_worker_id': worker.get('id'),
        'person_id': worker.get('person_id'),
        'user_id': user_id,
        'previous_status': previous_status,
        'status': OFFBOARDED_STATUS,
        'user_suspended': user_suspended,
    }
    actor_id = actor if isinstance(actor, int) else None
    _tenant_scoped_execute(
        ds,
        'INSERT INTO audit_logs (log_category, log_level, object_type, '
        'object_id, action, field_name, old_value, new_value, user_id, '
        'user_name, created_at, reason_code, extra_data) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ['business', 'INFO', 'external_worker', worker.get('id'),
         'OFFBOARD_WORKER_ACCOUNT', 'status', previous_status,
         OFFBOARDED_STATUS, actor_id, str(actor or 'system'),
         datetime.now().isoformat(timespec='seconds'),
         'OFFBOARD_WORKER_ACCOUNT',
         json.dumps(extra, ensure_ascii=False)],
        'audit_logs')


def _emit_offboarded(ds, worker: Dict[str, Any], user_id,
                     previous_status: str) -> List[str]:
    transaction_id = 'offboard_worker_account:%s' % worker.get('id')
    enqueue_event(
        ds,
        PublisherContract(
            app_id=EVENT_APP_ID,
            name=EXTERNAL_WORKER_OFFBOARDED,
            entity='external_worker',
            trigger='command',
        ),
        entity_id=str(worker.get('id')),
        payload={
            'external_worker_id': worker.get('id'),
            'person_id': worker.get('person_id'),
            'user_id': user_id,
            'previous_status': previous_status,
            'status': OFFBOARDED_STATUS,
        },
        transaction_id=transaction_id,
    )
    event_names = [EXTERNAL_WORKER_OFFBOARDED]
    if user_id not in (None, ''):
        enqueue_event(
            ds,
            PublisherContract(
                app_id=EVENT_APP_ID,
                name=EXTERNAL_WORKER_ACCOUNT_SUSPENDED,
                entity='user',
                trigger='command',
            ),
            entity_id=str(user_id),
            payload={
                'user_id': user_id,
                'external_worker_id': worker.get('id'),
                'status': OFFBOARDED_STATUS,
            },
            transaction_id='%s:%s' % (transaction_id, user_id),
        )
        event_names.append(EXTERNAL_WORKER_ACCOUNT_SUSPENDED)
    return event_names


def offboard_worker_account(external_worker_id=None, *,
                            person_id=None,
                            actor: str = '',
                            data_source=None) -> Dict[str, Any]:
    """外部人员离场：停用登录账号并置外部用工为 inactive（幂等）。

    守卫（spec §15.1 OffboardExternalWorker / §5.4）：
    - 资产与权限已回收：无未归还资产、无未撤销的门禁/系统访问；
    - 工时结算已封账：关联工时单均为 approved / invoiced。

    保留 ``person_id`` 与历史记录（SS23）；只写 ``users`` / ``external_workers``，
    **不创建/修改 employee / employment**（R3）。
    """
    ds = data_source or _default_data_source()
    if ds is None:
        raise ExternalWorkerAccountError(
            'WORKER_ACCOUNT_DATA_SOURCE_UNAVAILABLE', '数据源不可用', 503)

    if external_worker_id in (None, '') and person_id in (None, ''):
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_ARGUMENT_MISSING',
            'external_worker_id / person_id 不能同时为空')

    worker = _load_worker(ds, external_worker_id, person_id)
    if worker is None:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_WORKER_NOT_FOUND', '外部用工记录不存在', 404)

    worker_id = worker.get('id')
    user_id = worker.get('user_id')
    previous_status = str(worker.get('status') or '')

    # 幂等：已离场直接返回，不重复写审计/事件。
    if previous_status == OFFBOARDED_STATUS:
        return {
            'offboarded': False,
            'reused': True,
            'external_worker_id': worker_id,
            'user_id': user_id,
            'previous_status': previous_status,
            'status': OFFBOARDED_STATUS,
            'user_suspended': False,
            'event_names': [],
        }

    # 守卫 1：资产已回收
    outstanding_assets = _load_outstanding_assets(ds, worker_id)
    if outstanding_assets:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_ASSETS_OUTSTANDING',
            '仍有未归还资产，禁止离场: %s' % ', '.join(
                str(row['id']) for row in outstanding_assets), 409)

    # 守卫 2：权限已回收
    active_accesses = _load_revoked_pending_accesses(ds, worker_id)
    if active_accesses:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_ACCESS_NOT_REVOKED',
            '仍有未撤销的门禁/系统权限，禁止离场: %s' % ', '.join(
                str(row['id']) for row in active_accesses), 409)

    # 守卫 3：工时结算已封账
    unsettled = _load_unsettled_timesheets(ds, worker_id)
    if unsettled:
        raise ExternalWorkerAccountError(
            'WORKER_OFFBOARD_TIMESHEET_UNSETTLED',
            '仍有未封账工时单（需 approved/invoiced），禁止离场: %s' % ', '.join(
                str(row['id']) for row in unsettled), 409)

    now = datetime.now().isoformat(timespec='seconds')
    user_suspended = False
    if user_id not in (None, ''):
        user = _load_user(ds, user_id)
        if user is not None and str(user.get('status') or '') != 'inactive':
            _tenant_scoped_execute(
                ds, 'UPDATE users SET status = ? WHERE id = ?',
                ['inactive', int(user_id)], 'users')
            user_suspended = True

    _tenant_scoped_execute(
        ds,
        'UPDATE external_workers SET status = ?, end_date = COALESCE(end_date, ?), '
        'updated_at = ? WHERE id = ?',
        [OFFBOARDED_STATUS, now[:10], now, worker_id], 'external_workers')
    _write_offboard_audit(ds, actor, worker, user_id, previous_status,
                          user_suspended)
    event_names = _emit_offboarded(ds, worker, user_id, previous_status)

    # 账号停用后令牌立即失效（token_version 独立存储，见 token_version_service）。
    if user_suspended:
        from meta.services.token_version_service import token_version_service
        token_version_service.bump([int(user_id)])

    return {
        'offboarded': True,
        'reused': False,
        'external_worker_id': worker_id,
        'user_id': user_id,
        'previous_status': previous_status,
        'status': OFFBOARDED_STATUS,
        'user_suspended': user_suspended,
        'event_names': event_names,
    }