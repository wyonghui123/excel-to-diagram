# -*- coding: utf-8 -*-
"""安全成员例外服务（Q11 M1-2b）。

依据:
  docs/specs/tasks-hcm-permission-projection-2026-12-08.md §3 M1-2b
  docs/specs/spec-hcm-core-master-data-hire-transfer-exit-2026-12-08.md §11.7

职责:
  - grant  : 授予例外（校验用户/组织存在、到期时间在未来、同组织无未过期重复）
  - revoke : 撤销例外（删除行；审计日志保留，禁止把 expires_at 改成过去来伪装）
  - list_active : 只列未过期行；M1 不接入权限解析器

约束:
  - 所有读写按 tenant_id 隔离（orgs 为平台表，无租户列时不加谓词）
  - 不产生「永久例外」：expires_at 必填且必须晚于当前时间
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core.tenant_context import current_tenant_id
from meta.core.tenant_sql_guard import has_tenant_column, tenant_condition

logger = logging.getLogger(__name__)

TABLE = 'security_member_exception'
_TS_FORMAT = '%Y-%m-%d %H:%M:%S'


class SecurityMemberExceptionError(ValueError):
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
        raise SecurityMemberExceptionError(
            'invalid_timestamp', f'{field} 需为 YYYY-MM-DD HH:MM:SS: {value!r}') from exc
    return text


def _row_to_dict(row: Any) -> Dict[str, Any]:
    keys = ('id', 'user_id', 'org_id', 'reason', 'expires_at', 'created_by')
    return {key: row[idx] for idx, key in enumerate(keys)}


class SecurityMemberExceptionService:
    """安全成员例外的授予 / 撤销 / 有效列表。"""

    def __init__(self, data_source: Any = None, audit_service: Any = None):
        self.ds = data_source or _default_data_source()
        self._audit = audit_service

    # ------------------------------------------------------------------ 查询
    def list_active(self, user_id: int, as_of: Any = None, *,
                    tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
        """返回 ``expires_at > as_of`` 的例外行（按到期时间、id 升序）。"""
        as_of_text = _to_text(as_of, 'as_of') if as_of is not None else _now_text()
        tenant = _tenant_id(tenant_id)
        clause, params = tenant_condition(TABLE, self.ds, tenant_id=tenant)
        sql = ('SELECT id, user_id, org_id, reason, expires_at, created_by '
               f'FROM {TABLE} WHERE user_id = ? AND expires_at > ?')
        query_params: List[Any] = [int(user_id), as_of_text]
        if clause:
            sql += f' AND {clause}'
            query_params.extend(params)
        sql += ' ORDER BY expires_at, id'
        rows = self.ds.execute(sql, query_params).fetchall()
        return [_row_to_dict(row) for row in rows]

    # ------------------------------------------------------------------ 写入
    def grant(self, user_id: int, org_id: int, reason: str, expires_at: Any, *,
              tenant_id: Optional[int] = None,
              operator: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """授予例外；返回新行。失败抛 :class:`SecurityMemberExceptionError`。"""
        reason_text = str(reason or '').strip()
        if not reason_text:
            raise SecurityMemberExceptionError('reason_required', 'reason 必填')
        if len(reason_text) > 512:
            raise SecurityMemberExceptionError('reason_too_long', 'reason 最长 512 字符')

        expires_text = _to_text(expires_at)
        now_text = _now_text()
        if expires_text <= now_text:
            raise SecurityMemberExceptionError(
                'expires_at_not_future', 'expires_at 必须晚于当前时间')

        tenant = _tenant_id(tenant_id)
        user_id = int(user_id)
        org_id = int(org_id)
        if not self._tenant_scoped_exists('users', user_id, tenant):
            raise SecurityMemberExceptionError('user_not_found', f'用户不存在: {user_id}')
        if not self._tenant_scoped_exists('orgs', org_id, tenant):
            raise SecurityMemberExceptionError('org_not_found', f'组织不存在: {org_id}')

        if self._find_active_id(user_id, org_id, now_text, tenant) is not None:
            raise SecurityMemberExceptionError(
                'duplicate_active', '同一用户与组织已存在未过期例外')

        columns = ['user_id', 'org_id', 'reason', 'expires_at']
        values: List[Any] = [user_id, org_id, reason_text, expires_text]
        if has_tenant_column(self.ds, TABLE):
            columns.append('tenant_id')
            values.append(tenant)
        placeholders = ', '.join('?' for _ in values)
        cursor = self.ds.execute(
            f'INSERT INTO {TABLE} ({", ".join(columns)}) VALUES ({placeholders})', values)
        row = {
            'id': getattr(cursor, 'lastrowid', None),
            'user_id': user_id,
            'org_id': org_id,
            'reason': reason_text,
            'expires_at': expires_text,
            'created_by': (operator or {}).get('user_name'),
        }
        self._log('create', row['id'], None, row, operator)
        return row

    def revoke(self, exception_id: int, *, tenant_id: Optional[int] = None,
               operator: Optional[Dict[str, Any]] = None) -> bool:
        """删除例外行；不存在时返回 False（幂等，不报错）。"""
        tenant = _tenant_id(tenant_id)
        clause, params = tenant_condition(TABLE, self.ds, tenant_id=tenant)
        select_sql = (f'SELECT id, user_id, org_id, reason, expires_at, created_by '
                      f'FROM {TABLE} WHERE id = ?')
        select_params: List[Any] = [int(exception_id)]
        if clause:
            select_sql += f' AND {clause}'
            select_params.extend(params)
        row = self.ds.execute(select_sql, select_params).fetchone()
        if row is None:
            return False

        delete_sql = f'DELETE FROM {TABLE} WHERE id = ?'
        delete_params: List[Any] = [int(exception_id)]
        if clause:
            delete_sql += f' AND {clause}'
            delete_params.extend(params)
        self.ds.execute(delete_sql, delete_params)
        self._log('delete', int(exception_id), _row_to_dict(row), None, operator)
        return True

    # ------------------------------------------------------------------ 内部
    def _tenant_scoped_exists(self, table: str, row_id: int, tenant: int) -> bool:
        clause, params = tenant_condition(table, self.ds, tenant_id=tenant)
        sql = f'SELECT 1 FROM {table} WHERE id = ?'
        query_params: List[Any] = [row_id]
        if clause:
            sql += f' AND {clause}'
            query_params.extend(params)
        return self.ds.execute(sql, query_params).fetchone() is not None

    def _find_active_id(self, user_id: int, org_id: int, now_text: str,
                        tenant: int) -> Optional[int]:
        clause, params = tenant_condition(TABLE, self.ds, tenant_id=tenant)
        sql = (f'SELECT id FROM {TABLE} '
               'WHERE user_id = ? AND org_id = ? AND expires_at > ?')
        query_params: List[Any] = [user_id, org_id, now_text]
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
                logger.warning('[security_member_exception] audit init failed: %s', exc)
                return
        try:
            sink.log(object_type=TABLE, object_id=object_id, action=action,
                     user_id=user.get('user_id'), user_name=user.get('user_name'),
                     old_data=old_data, new_data=new_data,
                     ip_address=user.get('ip_address'),
                     user_agent=user.get('user_agent'))
        except Exception as exc:  # noqa: BLE001 - 审计失败不阻断业务
            logger.warning('[security_member_exception] audit log failed: %s', exc)