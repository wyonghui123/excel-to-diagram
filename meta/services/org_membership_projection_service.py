# -*- coding: utf-8 -*-
"""成员投影服务（Q11 M2-1b，唯一写者）。

依据:
  docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M2-1b
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7

职责:
  · 把「有效主职 assignment + 安全成员例外」投影为 ``org_members``：
      - 派生行 ``source='derived'``，带 ``source_assignment_id`` /
        ``effective_from`` / ``effective_to``；
      - 例外行 ``source='exception'``，``effective_to`` 取 ``expires_at`` 日期。
  · 同一事务内刷新 ``employees.position_id``（Q12 只读维度的取值来源）。
  · 全部函数幂等：``rebuild_user`` 是全量对齐，重复执行不产生重复行。

口径:
  · ``org_unit.security_org_id`` 未映射时抛业务异常（不静默跳过）；
  · ``employees.user_id`` 为空时跳过并计数；
  · 生效日比较统一 ``date`` 粒度；``as_of`` 由调用方传入，不在此处取
    ``date.today()``（仅公开入口在缺省时兜底）。

事务:
  · 任一环节失败 → 整个用户投影回滚（G3 闸门：无残留行）。

开关:
  · 本服务不主动被业务调用；M2-2 前由 ``HCM_MEMBERSHIP_SOURCE=legacy`` 保持关闭。
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

TABLE = 'org_members'
EMPLOYEES_TABLE = 'employees'
ASSIGNMENT_TABLE = 'assignment'
EXCEPTION_TABLE = 'security_member_exception'
SOURCE_DERIVED = 'derived'
SOURCE_EXCEPTION = 'exception'
ACCESS_READ = 'read'
ACCESS_WRITE = 'write'

#: 交接期默认天数（生效日前 N 天可读新组织）
HANDOVER_PARAM_KEY = 'hcm.transfer.handover_days'
DEFAULT_HANDOVER_DAYS = 7

#: 交接期旧组织保留到「生效日 + N 天」，避免生效当天权限断档
TRANSFER_KEEP_DAYS_AFTER = 1

CHANGE_TYPES = ('hire', 'transfer', 'update', 'end', 'terminate')
_REVOKE_CHANGE_TYPES = ('end', 'terminate')

_TS_FORMAT = '%Y-%m-%d %H:%M:%S'


class MembershipProjectionError(ValueError):
    """投影业务异常；``code`` 供 API 映射为 4xx。"""

    def __init__(self, code: str, message: str = ''):
        self.code = code
        super().__init__(message or code)


class MembershipWriteForbidden(MembershipProjectionError):
    """[M2-2] projection 模式下旧成员写入口被拒绝（规格 §M2-2）。"""

    def __init__(self, message: str = ''):
        super().__init__(
            'membership_source_projection',
            message or '成员关系已收敛到 HCM 投影服务，旧写入口在 projection 模式下禁用',
        )


# --------------------------------------------------------------------- 基础工具
def _now_text() -> str:
    return datetime.now().strftime(_TS_FORMAT)


def _current_tenant(tenant_id: Optional[int] = None) -> int:
    if tenant_id is not None:
        return int(tenant_id)
    try:
        return int(current_tenant_id())
    except Exception:  # noqa: BLE001 - 无租户上下文时按默认租户
        return 1


def _as_date(value: Any, field: str = 'value') -> date:
    """date / datetime / 字符串 → date；空值返回今天。"""
    if value is None or value == '':
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace('T', ' ')[:10]
    try:
        return datetime.strptime(text, '%Y-%m-%d').date()
    except ValueError as exc:
        raise MembershipProjectionError(
            'invalid_date', f'{field} 需为 YYYY-MM-DD: {value!r}') from exc


def _date_text(value: Any) -> Optional[str]:
    if value is None or value == '':
        return None
    return _as_date(value).isoformat()


def _table_exists(ds: Any, table: str) -> bool:
    """建表探针：PRAGMA table_info 在缺表时返回空集合，不抛错。"""
    try:
        rows = ds.execute(f'PRAGMA table_info({table})').fetchall()
        return bool(rows)
    except Exception:  # noqa: BLE001 - 旧库不支持时按缺表处理
        return False


def _has_column(ds: Any, table: str, column: str) -> bool:
    try:
        rows = ds.execute(f'PRAGMA table_info({table})').fetchall()
    except Exception:  # noqa: BLE001 - 缺表 / 旧库
        return False
    return any(str(row[1]) == column for row in rows)


def _tenant_scoped_values(ds: Any, table: str, tenant: int,
                          columns: List[str], values: List[Any]) -> None:
    """把 tenant_id 注入写入列；表无该列（旧库）时保持不变。"""
    if _has_column(ds, table, 'tenant_id'):
        columns.append('tenant_id')
        values.append(tenant)


def _tenant_scope_clauses(ds: Any, tenant: int,
                          tables: Sequence[Tuple[str, str]]) -> Tuple[str, List[Any]]:
    """返回可直接拼到 WHERE 末尾的 `` AND ...`` 片段与参数。"""
    clauses: List[str] = []
    params: List[Any] = []
    for table, prefix in tables:
        clause, clause_params = tenant_condition(
            table, ds, tenant_id=tenant, column_prefix=prefix)
        if clause:
            clauses.append(clause)
            params.extend(clause_params)
    if not clauses:
        return '', []
    return ' AND ' + ' AND '.join(clauses), params


@contextmanager
def _transaction(ds: Any):
    """兼容 DataSource（事务嵌套守卫）与测试用 sqlite3.Connection。"""
    txn = getattr(ds, 'transaction', None)
    if callable(txn):
        with txn():
            yield
        return
    try:
        yield
        commit = getattr(ds, 'commit', None)
        if callable(commit):
            commit()
    except BaseException:
        rollback = getattr(ds, 'rollback', None)
        if callable(rollback):
            rollback()
        raise


# --------------------------------------------------------------------- 读取
def _desired_assignments(ds: Any, user_id: int, as_of: date,
                         tenant: int) -> Dict[int, Dict[str, Any]]:
    """有效主职 → {security_org_id: 投影信息}；同组织取 assignment.id 最小者。"""
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [
        ('employees', 'e.'), ('employment', 'emp.'),
        ('assignment', 'a.'), ('org_unit', 'ou.'),
    ])
    sql = (
        'SELECT a.id, a.position_id, ou.security_org_id, '
        'a.effective_start_date, a.effective_end_date '
        'FROM employees e '
        'JOIN employment emp ON emp.employee_id = e.id '
        'JOIN assignment a ON a.employment_id = emp.id '
        'JOIN org_unit ou ON ou.id = a.org_unit_id '
        'WHERE e.user_id = ? '
        "AND emp.status = 'active' "
        'AND a.is_primary = 1 '
        "AND a.status = 'active' "
        'AND date(a.effective_start_date) <= date(?) '
        'AND (a.effective_end_date IS NULL OR date(a.effective_end_date) >= date(?))'
        + clause +
        ' ORDER BY a.id'
    )
    params: List[Any] = [int(user_id), as_of.isoformat(), as_of.isoformat()]
    params.extend(clause_params)
    rows = ds.execute(sql, params).fetchall()

    desired: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        org_id = row[2]
        if org_id is None:
            continue
        org_id = int(org_id)
        if org_id in desired:  # 同组织多主职：保留 id 最小者
            continue
        desired[org_id] = {
            'assignment_id': int(row[0]),
            'position_id': None if row[1] is None else int(row[1]),
            'effective_from': _date_text(row[3]),
            'effective_to': _date_text(row[4]),
        }
    return desired


def _unmapped_org_units(ds: Any, user_id: int, as_of: date,
                        tenant: int) -> List[Tuple[int, Optional[str]]]:
    """有效主职所在人事组织未映射安全组织的清单。"""
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [
        ('employees', 'e.'), ('employment', 'emp.'),
        ('assignment', 'a.'), ('org_unit', 'ou.'),
    ])
    sql = (
        'SELECT DISTINCT ou.id, ou.code '
        'FROM employees e '
        'JOIN employment emp ON emp.employee_id = e.id '
        'JOIN assignment a ON a.employment_id = emp.id '
        'JOIN org_unit ou ON ou.id = a.org_unit_id '
        'WHERE e.user_id = ? '
        "AND emp.status = 'active' "
        'AND a.is_primary = 1 '
        "AND a.status = 'active' "
        'AND ou.security_org_id IS NULL '
        'AND date(a.effective_start_date) <= date(?) '
        'AND (a.effective_end_date IS NULL OR date(a.effective_end_date) >= date(?))'
        + clause +
        ' ORDER BY ou.id'
    )
    params: List[Any] = [int(user_id), as_of.isoformat(), as_of.isoformat()]
    params.extend(clause_params)
    return [(int(row[0]), row[1]) for row in ds.execute(sql, params).fetchall()]


def _derived_rows(ds: Any, user_id: int, tenant: int) -> Dict[int, Tuple]:
    """现有派生行 → {org_id: (id, source_assignment_id, effective_from, effective_to, access_mode)}。"""
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [(TABLE, '')])
    sql = (f'SELECT id, org_id, source_assignment_id, effective_from, effective_to, '
           f'access_mode FROM {TABLE} WHERE user_id = ? AND source = ?' + clause)
    rows = ds.execute(sql, [int(user_id), SOURCE_DERIVED] + clause_params).fetchall()
    return {int(row[1]): tuple(row) for row in rows}


def _load_assignment(ds: Any, assignment_id: int, tenant: int) -> Dict[str, Any]:
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [
        ('assignment', 'a.'), ('employment', 'emp.'),
        ('employees', 'e.'), ('org_unit', 'ou.'),
    ])
    sql = (
        'SELECT a.id, a.position_id, a.effective_start_date, a.effective_end_date, '
        'a.status, e.user_id, ou.security_org_id '
        'FROM assignment a '
        'JOIN employment emp ON emp.id = a.employment_id '
        'JOIN employees e ON e.id = emp.employee_id '
        'JOIN org_unit ou ON ou.id = a.org_unit_id '
        'WHERE a.id = ?' + clause
    )
    row = ds.execute(sql, [int(assignment_id)] + clause_params).fetchone()
    if row is None:
        raise MembershipProjectionError(
            'assignment_not_found', f'assignment 不存在: {assignment_id}')
    return {
        'assignment_id': int(row[0]),
        'position_id': None if row[1] is None else int(row[1]),
        'effective_start_date': row[2],
        'effective_end_date': row[3],
        'status': row[4],
        'user_id': None if row[5] is None else int(row[5]),
        'security_org_id': None if row[6] is None else int(row[6]),
    }


def _handover_days(ds: Any) -> int:
    """租户配置交接天数；缺失 / 读取失败回落默认值。"""
    try:
        from meta.core.control_parameter_service import ControlParameterResolver
        value = ControlParameterResolver(ds).resolve(HANDOVER_PARAM_KEY, {})
        if value is not None:
            return max(int(value), 0)
    except Exception as exc:  # noqa: BLE001 - 配置不可用不阻断投影
        logger.debug('[membership_projection] handover days fallback: %s', exc)
    return DEFAULT_HANDOVER_DAYS


# --------------------------------------------------------------------- 写入
def _insert_member_row(ds: Any, tenant: int, user_id: int, org_id: int,
                       source: str, assignment_id: Optional[int],
                       effective_from: Optional[str], effective_to: Optional[str],
                       access_mode: str) -> None:
    columns = ['user_id', 'org_id', 'source', 'source_assignment_id',
               'effective_from', 'effective_to', 'access_mode', 'is_manager']
    values: List[Any] = [int(user_id), int(org_id), source,
                         None if assignment_id is None else int(assignment_id),
                         effective_from, effective_to, access_mode, 0]
    if _has_column(ds, TABLE, 'joined_at'):
        columns.append('joined_at')
        values.append(_now_text())
    _tenant_scoped_values(ds, TABLE, tenant, columns, values)
    placeholders = ', '.join('?' for _ in values)
    ds.execute(
        f'INSERT INTO {TABLE} ({", ".join(columns)}) VALUES ({placeholders})', values)


def _insert_derived(ds: Any, tenant: int, user_id: int, org_id: int,
                    assignment_id: int, effective_from: Optional[str],
                    effective_to: Optional[str], access_mode: str) -> None:
    _insert_member_row(ds, tenant, user_id, org_id, SOURCE_DERIVED,
                       assignment_id, effective_from, effective_to, access_mode)


def _upsert_derived(ds: Any, tenant: int, user_id: int, org_id: int,
                    assignment_id: int, effective_from: Optional[str],
                    effective_to: Optional[str], access_mode: str,
                    existing: Optional[Tuple] = None) -> str:
    """单组织派生行 upsert；返回 ``created`` / ``updated`` / ``unchanged``。"""
    if existing is None:
        _insert_derived(ds, tenant, user_id, org_id, assignment_id,
                        effective_from, effective_to, access_mode)
        return 'created'

    row_id = int(existing[0])
    current = (
        None if existing[2] is None else int(existing[2]),
        _date_text(existing[3]),
        _date_text(existing[4]),
        existing[5],
    )
    target = (int(assignment_id), effective_from, effective_to, access_mode)
    if current == target:
        return 'unchanged'
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [(TABLE, '')])
    ds.execute(
        f'UPDATE {TABLE} SET source_assignment_id = ?, effective_from = ?, '
        'effective_to = ?, access_mode = ? WHERE id = ?' + clause,
        [int(assignment_id), effective_from, effective_to, access_mode, row_id]
        + clause_params)
    return 'updated'


def _delete_member_row(ds: Any, tenant: int, row_id: int) -> None:
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [(TABLE, '')])
    ds.execute(f'DELETE FROM {TABLE} WHERE id = ?' + clause,
               [int(row_id)] + clause_params)


def _sync_exceptions(ds: Any, tenant: int, user_id: int, as_of: date) -> int:
    """全量重建该用户的例外行；返回写入行数（例外表缺失时返回 0）。"""
    if not _table_exists(ds, EXCEPTION_TABLE):
        return 0
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [(TABLE, '')])
    ds.execute(
        f'DELETE FROM {TABLE} WHERE user_id = ? AND source = ?' + clause,
        [int(user_id), SOURCE_EXCEPTION] + clause_params)

    ex_clause, ex_params = _tenant_scope_clauses(ds, tenant, [(EXCEPTION_TABLE, '')])
    now_text = _now_text()
    sql = (f'SELECT org_id, expires_at FROM {EXCEPTION_TABLE} '
           'WHERE user_id = ? AND expires_at > ?' + ex_clause +
           ' ORDER BY id')
    rows = ds.execute(sql, [int(user_id), now_text] + ex_params).fetchall()

    created = 0
    for org_id, expires_at in rows:
        _insert_member_row(ds, tenant, user_id, int(org_id), SOURCE_EXCEPTION,
                           None, as_of.isoformat(), _date_text(expires_at),
                           ACCESS_WRITE)
        created += 1
    return created


def _refresh_position(ds: Any, tenant: int, user_id: int,
                      desired: Dict[int, Dict[str, Any]]) -> Optional[int]:
    """同事务刷新 employees.position_id；列不存在（旧库）时跳过。"""
    if not _has_column(ds, EMPLOYEES_TABLE, 'position_id'):
        return None
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [(EMPLOYEES_TABLE, '')])
    position_id = next(iter(desired.values()))['position_id'] if desired else None
    ds.execute(
        f'UPDATE {EMPLOYEES_TABLE} SET position_id = ? WHERE user_id = ?' + clause,
        [position_id, int(user_id)] + clause_params)
    return position_id


# --------------------------------------------------------------------- 核心
def _rebuild_user_impl(ds: Any, user_id: int, as_of: date,
                       tenant: int) -> Dict[str, Any]:
    user_id = int(user_id)
    desired = _desired_assignments(ds, user_id, as_of, tenant)
    unmapped = _unmapped_org_units(ds, user_id, as_of, tenant)
    if unmapped:
        ids = ', '.join(str(oid) for oid, _ in unmapped)
        raise MembershipProjectionError(
            'org_unit_unmapped',
            f'人事组织未映射 security_org_id（user={user_id}）: {ids}')

    existing = _derived_rows(ds, user_id, tenant)
    created = updated = unchanged = deleted = 0
    for org_id, info in desired.items():
        result = _upsert_derived(
            ds, tenant, user_id, org_id, info['assignment_id'],
            info['effective_from'], info['effective_to'], ACCESS_WRITE,
            existing.get(org_id))
        if result == 'created':
            created += 1
        elif result == 'updated':
            updated += 1
        else:
            unchanged += 1

    for org_id, row in existing.items():
        if org_id not in desired:
            _delete_member_row(ds, tenant, row[0])
            deleted += 1

    exceptions = _sync_exceptions(ds, tenant, user_id, as_of)
    position_id = _refresh_position(ds, tenant, user_id, desired)

    return {
        'user_id': user_id,
        'as_of': as_of.isoformat(),
        'created': created,
        'updated': updated,
        'unchanged': unchanged,
        'deleted': deleted,
        'exceptions': exceptions,
        'position_id': position_id,
        'skipped_no_user': 0,
    }


def rebuild_user(ds: Any, user_id: int, *, as_of: Any = None,
                 tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """按 ``as_of`` 全量对齐单个用户的成员投影（派生 + 例外 + 岗位）。"""
    as_of_date = _as_date(as_of, 'as_of')
    tenant = _current_tenant(tenant_id)
    with _transaction(ds):
        return _rebuild_user_impl(ds, user_id, as_of_date, tenant)


def apply_assignment_change(ds: Any, assignment_id: int, *, change_type: str,
                            tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """主职变更入口：hire / transfer / update / end / terminate。

    ``end`` / ``terminate`` 以「生效日次日」重算，保证离职当天起不再保留授权。
    """
    if change_type not in CHANGE_TYPES:
        raise MembershipProjectionError(
            'invalid_change_type', f'未知 change_type: {change_type!r}')
    tenant = _current_tenant(tenant_id)
    assignment = _load_assignment(ds, assignment_id, tenant)
    if assignment['user_id'] is None:
        return {'assignment_id': int(assignment_id), 'user_id': None,
                'change_type': change_type, 'skipped_no_user': 1}

    if change_type in _REVOKE_CHANGE_TYPES:
        base = _as_date(assignment['effective_end_date'], 'effective_end_date')
        as_of = base + timedelta(days=1)
    elif change_type == 'hire':
        as_of = _as_date(assignment['effective_start_date'], 'effective_start_date')
    else:
        as_of = date.today()

    with _transaction(ds):
        result = _rebuild_user_impl(ds, assignment['user_id'], as_of, tenant)
    result['assignment_id'] = int(assignment_id)
    result['change_type'] = change_type
    return result


def apply_transfer_preview(ds: Any, transfer_id: int, *, effective_date: Any,
                           tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """交接期预览：新组织 ``read``（生效日前 N 天），旧组织保留到生效日次日。"""
    tenant = _current_tenant(tenant_id)
    assignment = _load_assignment(ds, transfer_id, tenant)
    if assignment['user_id'] is None:
        return {'transfer_id': int(transfer_id), 'user_id': None,
                'skipped_no_user': 1}
    if assignment['security_org_id'] is None:
        raise MembershipProjectionError(
            'org_unit_unmapped', f'transfer 目标组织未映射 security_org_id: {transfer_id}')

    effective = _as_date(effective_date, 'effective_date')
    handover_days = _handover_days(ds)
    open_from = effective - timedelta(days=handover_days)
    old_cutoff = (effective + timedelta(days=TRANSFER_KEEP_DAYS_AFTER)).isoformat()

    user_id = assignment['user_id']
    new_org = assignment['security_org_id']
    with _transaction(ds):
        existing = _derived_rows(ds, user_id, tenant)
        for org_id, row in existing.items():
            if org_id == new_org:
                continue
            current_to = _date_text(row[4])
            if current_to is None or current_to > old_cutoff:
                _upsert_derived(
                    ds, tenant, user_id, org_id, int(row[2] or 0),
                    _date_text(row[3]), old_cutoff, row[5], row)
        result = _upsert_derived(
            ds, tenant, user_id, new_org, int(transfer_id),
            open_from.isoformat(), _date_text(assignment['effective_end_date']),
            ACCESS_READ, existing.get(new_org))

    return {
        'transfer_id': int(transfer_id),
        'user_id': user_id,
        'effective_date': effective.isoformat(),
        'handover_days': handover_days,
        'effective_from': open_from.isoformat(),
        'old_effective_to': old_cutoff,
        'action': result,
    }


def activate_transfer(ds: Any, transfer_id: int, *, effective_date: Any,
                      tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """生效日切换：新组织派生行改为 ``write``，生效日从当日算起。"""
    tenant = _current_tenant(tenant_id)
    assignment = _load_assignment(ds, transfer_id, tenant)
    if assignment['user_id'] is None:
        return {'transfer_id': int(transfer_id), 'user_id': None,
                'skipped_no_user': 1}
    if assignment['security_org_id'] is None:
        raise MembershipProjectionError(
            'org_unit_unmapped', f'transfer 目标组织未映射 security_org_id: {transfer_id}')

    effective = _as_date(effective_date, 'effective_date')
    with _transaction(ds):
        existing = _derived_rows(ds, assignment['user_id'], tenant)
        result = _upsert_derived(
            ds, tenant, assignment['user_id'], assignment['security_org_id'],
            int(transfer_id), effective.isoformat(),
            _date_text(assignment['effective_end_date']), ACCESS_WRITE,
            existing.get(assignment['security_org_id']))

    return {
        'transfer_id': int(transfer_id),
        'user_id': assignment['user_id'],
        'effective_date': effective.isoformat(),
        'access_mode': ACCESS_WRITE,
        'action': result,
    }


def apply_employment_end(ds: Any, employment_id: int, *, effective_date: Any,
                         tenant_id: Optional[int] = None) -> Dict[str, Any]:
    """雇佣结束：生效日次日起撤销该雇佣下所有员工的成员投影。"""
    tenant = _current_tenant(tenant_id)
    clause, clause_params = _tenant_scope_clauses(ds, tenant, [
        ('employment', 'emp.'), ('employees', 'e.'),
    ])
    sql = ('SELECT e.id, e.user_id FROM employment emp '
           'JOIN employees e ON e.id = emp.employee_id '
           'WHERE emp.id = ?' + clause)
    rows = ds.execute(sql, [int(employment_id)] + clause_params).fetchall()
    if not rows:
        raise MembershipProjectionError(
            'employment_not_found', f'employment 不存在: {employment_id}')

    as_of = _as_date(effective_date, 'effective_date') + timedelta(days=1)
    end_text = _as_date(effective_date, 'effective_date').isoformat()
    affected = 0
    skipped = 0
    with _transaction(ds):
        # 雇佣结束同时收尾其下在职主职，投影重算才能感知「已结束」
        a_clause, a_params = _tenant_scope_clauses(ds, tenant, [('assignment', '')])
        ds.execute(
            f"UPDATE {ASSIGNMENT_TABLE} SET status = 'ended', "
            'effective_end_date = ? WHERE employment_id = ? '
            "AND status = 'active' AND (effective_end_date IS NULL OR effective_end_date > ?)"
            + a_clause,
            [end_text, int(employment_id), end_text] + a_params)
        for _employee_id, user_id in rows:
            if user_id is None:
                skipped += 1
                continue
            _rebuild_user_impl(ds, int(user_id), as_of, tenant)
            affected += 1

    return {
        'employment_id': int(employment_id),
        'effective_date': as_of.isoformat(),
        'affected': affected,
        'skipped_no_user': skipped,
    }