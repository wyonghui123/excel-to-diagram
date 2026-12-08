# -*- coding: utf-8 -*-
"""任职临时授权服务（Q13 M3-2b）。

依据:
  docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M3-2b
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7

职责:
  - grant       : 授予临时授权（仅 primary 任职、到期时间在未来、同键无未过期重复）
  - revoke      : 撤销（删除行；审计保留，禁止把 expires_at 改成过去来伪装撤销）
  - list_active : 只列未过期行；到期不物化，由解析器按 expires_at > as_of 判定

约束:
  - 所有读写按 tenant_id 隔离
  - 不提供 update：expires_at 不可修改，撤销只能删除
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import has_tenant_column, tenant_condition

logger = logging.getLogger(__name__)

TABLE = 'assignment_permission_grant'
_TS_FORMAT = '%Y-%m-%d %H:%M:%S'


class AssignmentPermissionGrantError(ValueError):
    """业务校验失败，``code`` 供 API 映射为 4xx。"""

    def __init__(self, code: str, message: str = ''):
        self.code = code
        super().__init__(message or code)


def _default_data_source():
    from meta.services.query_service import _get_data_source
    return _get_data_source()


def _tenant_id(tenant_id: Optional[int]) -> int:
    return int(tenant_id) if tenant_id is not None else int(current_tenant_id())


def _now_text(now: Optional[datetime] = None) -> str:
    return (now or datetime.now()).strftime(_TS_FORMAT)


def _to_text(value: Any, field: str = 'expires_at') -> str:
    """把 date / datetime / 字符串归一为 ``YYYY-MM-DD HH:MM:SS``。"""
    if isinstance(value, datetime):
        return value.strftime(_TS_FORMAT)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day).strftime(_TS_FORMAT)
    text = str(value or '').strip().replace('T', ' ')
    if len(text) == 10:
        text += ' 00:00:00'
    elif len(text) == 16:
        text += ':00'
    elif len(text) > 19:
        text = text[:19]
    try:
        datetime.strptime(text, _TS_FORMAT)
    except ValueError as exc:
        raise AssignmentPermissionGrantError(
            'invalid_timestamp',
            f'{field} 需为 YYYY-MM-DD HH:MM:SS: {value!r}') from exc
    return text


def _row_to_dict(row: Any) -> Dict[str, Any]:
    keys = ('id', 'assignment_id', 'permission_set_id', 'expires_at',
            'reason', 'approved_by', 'created_by')
    return {key: row[idx] for idx, key in enumerate(keys)}


class AssignmentPermissionGrantService:
    """任职临时授权的授予 / 撤销 / 有效列表。"""

    def __init__(self, data_source: Any = None, audit_service: Any = None):
        self.ds = data_source or _default_data_source()
        self._audit = audit_service

    # ------------------------------------------------------------------ 查询
    def list_active(self, assignment_id: int, as_of: Any = None, *,
                    tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """返回 ``expires_at > as_of`` 的授权行（按到期时间、id 升序）。"""
        as_of_text = _to_text(as_of, 'as_of') if as_of is not None else _now_text()
        tenant = _tenant_id(tenant_id)
        clause, params = tenant_condition(TABLE, self.ds, tenant_id=tenant)
        sql = ('SELECT id, assignment_id, permission_set_id, expires_at, '
               'reason, approved_by, created_by '
               f'FROM {TABLE} WHERE assignment_id = ? AND expires_at > ?')
        query_params: List[Any] = [int(assignment_id), as_of_text]
        if clause:
            sql += f' AND {clause}'
            query_params.extend(params)
        sql += ' ORDER BY expires_at, id'
        rows = self.ds.execute(sql, query_params).fetchall()
        return [_row_to_dict(row) for row in rows]

    # ------------------------------------------------------------------ 写入
    def grant(self, assignment_id: int, permission_set_id: int, reason: str,
              approved_by: str, expires_at: Any, *,
              tenant_id: Optional[int] = None,
              operator: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """授予临时授权；返回新行。失败抛 :class:`AssignmentPermissionGrantError`。"""
        reason_text = str(reason or '').strip()
        if not reason_text:
            raise AssignmentPermissionGrantError('reason_required', 'reason 必填')
        if len(reason_text) > 512:
            raise AssignmentPermissionGrantError(
                'reason_too_long', 'reason 最长 512 字符')

        approver_text = str(approved_by or '').strip()
        if not approver_text:
            raise AssignmentPermissionGrantError(
                'approved_by_required', 'approved_by 必填')
        if len(approver_text) > 64:
            raise AssignmentPermissionGrantError(
                'approved_by_too_long', 'approved_by 最长 64 字符')

        expires_text = _to_text(expires_at)
        now_text = _now_text()
        if expires_text <= now_text:
            raise AssignmentPermissionGrantError(
                'expires_at_not_future', 'expires_at 必须晚于当前时间')

        tenant = _tenant_id(tenant_id)
        assignment_id = int(assignment_id)
        permission_set_id = int(permission_set_id)

        assignment = self._assignment_row(assignment_id, tenant)
        if assignment is None:
            raise AssignmentPermissionGrantError(
                'assignment_not_found', f'任职不存在: {assignment_id}')
        if not int(assignment[1] or 0):
            raise AssignmentPermissionGrantError(
                'not_primary_assignment', '仅 primary 任职可授予临时权限')

        if not self._tenant_scoped_exists(
                'permission_sets', permission_set_id, tenant):
            raise AssignmentPermissionGrantError(
                'permission_set_not_found', f'权限集不存在: {permission_set_id}')

        if self._find_active_id(
                assignment_id, permission_set_id, now_text, tenant) is not None:
            raise AssignmentPermissionGrantError(
                'duplicate_active', '同一任职与权限集已存在未过期授权')

        columns = ['assignment_id', 'permission_set_id', 'expires_at',
                   'reason', 'approved_by']
        values: List[Any] = [assignment_id, permission_set_id, expires_text,
                             reason_text, approver_text]
        if has_tenant_column(self.ds, TABLE):
            columns.append('tenant_id')
            values.append(tenant)
        placeholders = ', '.join('?' for _ in values)
        cursor = self.ds.execute(
            f'INSERT INTO {TABLE} ({", ".join(columns)}) VALUES ({placeholders})',
            values)
        row = {
            'id': getattr(cursor, 'lastrowid', None),
            'assignment_id': assignment_id,
            'permission_set_id': permission_set_id,
            'expires_at': expires_text,
            'reason': reason_text,
            'approved_by': approver_text,
            'created_by': (operator or {}).get('user_name'),
        }
        self._log('create', row['id'], None, row, operator)
        return row

    def revoke(self, grant_id: int, *, tenant_id: Optional[int] = None,
               operator: Optional[Dict[str, Any]] = None) -> bool:
        """删除授权行；不存在时返回 False（幂等，不报错）。"""
        tenant = _tenant_id(tenant_id)
        clause, params = tenant_condition(TABLE, self.ds, tenant_id=tenant)
        select_sql = ('SELECT id, assignment_id, permission_set_id, expires_at, '
                      'reason, approved_by, created_by '
                      f'FROM {TABLE} WHERE id = ?')
        select_params: List[Any] = [int(grant_id)]
        if clause:
            select_sql += f' AND {clause}'
            select_params.extend(params)
        row = self.ds.execute(select_sql, select_params).fetchone()
        if row is None:
            return False

        delete_sql = f'DELETE FROM {TABLE} WHERE id = ?'
        delete_params: List[Any] = [int(grant_id)]
        if clause:
            delete_sql += f' AND {clause}'
            delete_params.extend(params)
        self.ds.execute(delete_sql, delete_params)
        self._log('delete', int(grant_id), _row_to_dict(row), None, operator)
        return True

    # ------------------------------------------------------------------ 内部
    def _assignment_row(self, assignment_id: int,
                        tenant: int) -> Optional[Any]:
        clause, params = tenant_condition('assignment', self.ds, tenant_id=tenant)
        sql = 'SELECT id, is_primary FROM assignment WHERE id = ?'
        query_params: List[Any] = [assignment_id]
        if clause:
            sql += f' AND {clause}'
            query_params.extend(params)
        return self.ds.execute(sql, query_params).fetchone()

    def _tenant_scoped_exists(self, table: str, row_id: int, tenant: int) -> bool:
        clause, params = tenant_condition(table, self.ds, tenant_id=tenant)
        sql = f'SELECT 1 FROM {table} WHERE id = ?'
        query_params: List[Any] = [row_id]
        if clause:
            sql += f' AND {clause}'
            query_params.extend(params)
        return self.ds.execute(sql, query_params).fetchone() is not None

    def _find_active_id(self, assignment_id: int, permission_set_id: int,
                        now_text: str, tenant: int) -> Optional[int]:
        clause, params = tenant_condition(TABLE, self.ds, tenant_id=tenant)
        sql = (f'SELECT id FROM {TABLE} '
               'WHERE assignment_id = ? AND permission_set_id = ? AND expires_at > ?')
        query_params: List[Any] = [assignment_id, permission_set_id, now_text]
        if clause:
            sql += f' AND {clause}'
            query_params.extend(params)
        sql += ' ORDER BY id LIMIT 1'
        row = self.ds.execute(sql, query_params).fetchone()
        return int(row[0]) if row else None

    def _log(self, action: str, object_id: Any, old_data: Optional[Dict[str, Any]],
             new_data: Optional[Dict[str, Any]],
             operator: Optional[Dict[str, Any]]) -> None:
        user = operator or {}
        sink = self._audit
        if sink is None:
            try:
                from meta.services.audit_service import AuditService
                sink = AuditService(self.ds)
            except Exception as exc:  # noqa: BLE001 - 审计不可用不阻断业务
                logger.warning('[assignment_permission_grant] audit init failed: %s', exc)
                return
        try:
            sink.log(object_type=TABLE, object_id=object_id, action=action,
                     user_id=user.get('user_id'), user_name=user.get('user_name'),
                     old_data=old_data, new_data=new_data,
                     ip_address=user.get('ip_address'),
                     user_agent=user.get('user_agent'))
        except Exception as exc:  # noqa: BLE001 - 审计失败不阻断业务
            logger.warning('[assignment_permission_grant] audit log failed: %s', exc)