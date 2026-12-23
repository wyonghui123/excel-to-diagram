# -*- coding: utf-8 -*-
"""[OD-P4 2026-12-18] 组织角色分派唯一写手 + 读契约（OrgRoleService）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.6 / §3 OD-P4-2

契约摘要:
  · org_role_assignments 是组织负责人/管理角色 canonical 真源；
  · 角色码/承担者类型来自元数据枚举 org_role_type / org_assignee_type；
  · 同 (org_entity, org_id, role_code) 有效区间不重叠；主负责人同组织同天至多一个；
    manager 角色必须主负责人（is_primary=1），且 org 投影 user / org_unit 投影 employee；
  · orgs.manager_id / org_unit.manager_employee_id 仅为本服务同事务维护的兼容投影；
  · 与岗位汇报线（PositionHierarchyService）语义隔离、互不写入；不接入权限来源。
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core import org_adjustment_scope, org_domain, org_function
from meta.core.domain_error import DomainError

ROLE_TABLE = 'org_role_assignments'
ROLE_INVALID = 'ORG_ROLE_INVALID'
ROLE_CONFLICT = 'ORG_ROLE_ASSIGNMENT_CONFLICT'
ENTITY_TABLES = {'org': 'orgs', 'org_unit': 'org_unit'}


class OrgRoleService:
    def __init__(self, ds):
        self.ds = ds

    @staticmethod
    def _rows_to_dicts(cursor) -> List[Dict[str, Any]]:
        columns = [d[0] for d in cursor.description] if cursor.description else []
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    @staticmethod
    def _now() -> str:
        return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    def _table_exists(self, table: str) -> bool:
        return self.ds.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            [table]).fetchone() is not None

    def _columns(self, table: str) -> set:
        if not self._table_exists(table):
            return set()
        return {row[1] for row in self.ds.execute(
            'PRAGMA table_info({0})'.format(table))}

    def _ensure_table(self) -> None:
        if not self._table_exists(ROLE_TABLE):
            raise DomainError(
                ROLE_INVALID,
                '缺少组织角色分派表 %s（请先执行 v628 迁移）' % ROLE_TABLE, 422)

    def _role_codes(self) -> set:
        return set(org_domain.enum_codes().get('org_role_type') or ())

    def _assignee_types(self) -> set:
        return set(org_domain.enum_codes().get('org_assignee_type') or ())

    def _manager_code(self) -> str:
        return org_domain.get_org_role_policy().get('manager_code')

    def _validate_role(self, role_code: Any) -> str:
        allowed = self._role_codes()
        if not role_code or (allowed and role_code not in allowed):
            raise DomainError(
                ROLE_INVALID,
                '非法组织角色 role_code=%r（允许 %s）' % (role_code, sorted(allowed)), 422)
        return role_code

    def _validate_assignee_type(self, assignee_type: Any) -> str:
        allowed = self._assignee_types()
        if not assignee_type or (allowed and assignee_type not in allowed):
            raise DomainError(
                ROLE_INVALID,
                '非法 assignee_type=%r（允许 %s）' % (assignee_type, sorted(allowed)), 422)
        return assignee_type

    def _validate_entity(self, org_entity: Any) -> str:
        if org_entity not in ENTITY_TABLES:
            raise DomainError(
                ROLE_INVALID, '非法 org_entity=%r' % (org_entity,), 422)
        return org_entity

    def _entity_exists(self, org_entity: str, org_id: Any) -> bool:
        if isinstance(org_id, bool) or not isinstance(org_id, int):
            return False
        table = ENTITY_TABLES[org_entity]
        if not self._table_exists(table):
            return False
        return self.ds.execute(
            'SELECT 1 FROM {0} WHERE id = ?'.format(table), [org_id]).fetchone() is not None

    def _get_assignment(self, assignment_id: Any) -> Dict[str, Any]:
        self._ensure_table()
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM {0} WHERE id = ?'.format(ROLE_TABLE), [assignment_id]))
        if not rows:
            raise DomainError(
                'NOT_FOUND', '组织角色分派不存在: %r' % (assignment_id,), 404)
        return rows[0]

    # ------------------------------------------------------------------ 写
    def assign(self, org_entity: str, org_id: int, role_code: str,
               assignee_type: str, assignee_id: int, *,
               is_primary: bool = False,
               effective_from: Any = None,
               effective_to: Any = None) -> Dict[str, Any]:
        self._ensure_table()
        org_entity = self._validate_entity(org_entity)
        role_code = self._validate_role(role_code)
        assignee_type = self._validate_assignee_type(assignee_type)
        if not self._entity_exists(org_entity, org_id):
            raise DomainError(
                ROLE_INVALID,
                '组织目标不存在: %s#%r' % (org_entity, org_id), 422)
        if isinstance(assignee_id, bool) or not isinstance(assignee_id, int):
            raise DomainError(
                ROLE_INVALID, 'assignee_id 必须为整数: %r' % (assignee_id,), 422)
        start = org_adjustment_scope.iso_date(
            effective_from if effective_from is not None else date.today(),
            'effective_from')
        end = None
        if effective_to is not None:
            end = org_adjustment_scope.iso_date(effective_to, 'effective_to')
            if end <= start:
                raise DomainError(
                    ROLE_CONFLICT,
                    'effective_to=%s 必须晚于 effective_from=%s' % (end, start), 422)
        is_manager = role_code == self._manager_code()
        if is_manager:
            if not is_primary:
                raise DomainError(
                    ROLE_INVALID,
                    '%s 角色必须为主负责人（is_primary=true）' % role_code, 422)
            # [ORG-ALIGN-P0-5] 映射来自 org_domain.yaml 单一真源，禁止本地硬编码
            expected_type = org_domain.get_manager_assignee_type(org_entity)
            if assignee_type != expected_type:
                raise DomainError(
                    ROLE_INVALID,
                    '%s 主负责人投影要求承担者类型=%s（收到 %s）' % (
                        org_entity, expected_type, assignee_type), 422)
        self._assert_no_overlap(
            org_entity, org_id, role_code, start, end,
            is_primary=bool(is_primary))
        now = self._now()
        cols = self._columns(ROLE_TABLE)
        values = {
            'org_entity': org_entity,
            'org_id': org_id,
            'role_code': role_code,
            'assignee_type': assignee_type,
            'assignee_id': assignee_id,
            'is_primary': 1 if is_primary else 0,
            'effective_from': start,
            'effective_to': end,
            'status': 'active',
            'created_at': now,
            'updated_at': now,
            'tenant_id': 1,
        }
        insert_cols = [c for c in values if c in cols]
        cursor = self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(
                ROLE_TABLE, ', '.join(insert_cols),
                ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        self._sync_projection(org_entity, org_id)
        return self._get_assignment(cursor.lastrowid)

    def end_assignment(self, assignment_id: Any,
                       effective_to: Any = None) -> Dict[str, Any]:
        self._ensure_table()
        row = self._get_assignment(assignment_id)
        if row.get('status') != 'active':
            raise DomainError(
                ROLE_CONFLICT,
                '角色分派 #%r 已停用（status=%r）' % (assignment_id, row.get('status')), 422)
        end = org_adjustment_scope.iso_date(
            effective_to if effective_to is not None else date.today(), 'effective_to')
        start = str(row.get('effective_from'))[:10]
        if end <= start:
            # 未生效即结束：直接停用（不产生非法零长度区间）
            self.ds.execute(
                'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'.format(ROLE_TABLE),
                ['inactive', self._now(), assignment_id])
        else:
            updates = {'effective_to': end, 'updated_at': self._now()}
            assignments = ', '.join('%s = ?' % c for c in updates)
            self.ds.execute(
                'UPDATE {0} SET {1} WHERE id = ?'.format(ROLE_TABLE, assignments),
                list(updates.values()) + [assignment_id])
        self._sync_projection(row.get('org_entity'), row.get('org_id'))
        return self._get_assignment(assignment_id)

    def deactivate_assignment(self, assignment_id: Any) -> Dict[str, Any]:
        self._ensure_table()
        row = self._get_assignment(assignment_id)
        if row.get('status') == 'inactive':
            return row
        self.ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'.format(ROLE_TABLE),
            ['inactive', self._now(), assignment_id])
        self._sync_projection(row.get('org_entity'), row.get('org_id'))
        return self._get_assignment(assignment_id)

    def activate_assignment(self, assignment_id: Any) -> Dict[str, Any]:
        self._ensure_table()
        row = self._get_assignment(assignment_id)
        if row.get('status') == 'active':
            return row
        self._assert_no_overlap(
            row.get('org_entity'), row.get('org_id'), row.get('role_code'),
            str(row.get('effective_from'))[:10],
            str(row.get('effective_to'))[:10] if row.get('effective_to') else None,
            is_primary=bool(row.get('is_primary')), ignore_id=assignment_id)
        self.ds.execute(
            'UPDATE {0} SET status = ?, updated_at = ? WHERE id = ?'.format(ROLE_TABLE),
            ['active', self._now(), assignment_id])
        self._sync_projection(row.get('org_entity'), row.get('org_id'))
        return self._get_assignment(assignment_id)

    def _assert_no_overlap(self, org_entity: str, org_id: int, role_code: str,
                           start: str, end: Optional[str], *,
                           is_primary: bool = False,
                           ignore_id: Any = None) -> None:
        rows = self.ds.execute(
            'SELECT id, effective_from, effective_to, is_primary FROM {0} '
            "WHERE org_entity = ? AND org_id = ? AND role_code = ? AND status = 'active'"
            .format(ROLE_TABLE),
            [org_entity, org_id, role_code]).fetchall()
        for edge_id, eff_from, eff_to, primary in rows:
            if ignore_id is not None and edge_id == ignore_id:
                continue
            ef = str(eff_from)[:10]
            et = str(eff_to)[:10] if eff_to is not None else None
            overlaps = not (end is not None and ef >= end) and not (
                et is not None and start >= et)
            if not overlaps:
                continue
            if is_primary and primary in (1, True):
                raise DomainError(
                    ROLE_CONFLICT,
                    '组织 %s#%s 角色 %s 在区间内已有主负责人分派 #%s' % (
                        org_entity, org_id, role_code, edge_id), 422)
            raise DomainError(
                ROLE_CONFLICT,
                '组织 %s#%s 角色 %s 区间与已有分派 #%s [%s,%s) 重叠' % (
                    org_entity, org_id, role_code, edge_id, ef, et or '∞'), 422)

    # ------------------------------------------------------------------ 投影
    def _sync_projection(self, org_entity: str, org_id: int) -> None:
        table = ENTITY_TABLES.get(org_entity)
        if not table or not self._table_exists(table):
            return
        cols = self._columns(table)
        field = 'manager_id' if org_entity == 'org' else 'manager_employee_id'
        if field not in cols:
            return
        today = date.today().isoformat()
        rows = self.ds.execute(
            'SELECT assignee_id FROM {0} WHERE org_entity = ? AND org_id = ? '
            "AND role_code = ? AND status = 'active' AND is_primary = 1 "
            'AND substr(effective_from, 1, 10) <= ? '
            'AND (effective_to IS NULL OR substr(effective_to, 1, 10) > ?) '
            'ORDER BY effective_from DESC LIMIT 1'.format(ROLE_TABLE),
            [org_entity, org_id, self._manager_code(), today, today]).fetchall()
        value = rows[0][0] if rows else None
        updates = {field: value}
        if 'updated_at' in cols:
            updates['updated_at'] = self._now()
        assignments = ', '.join('%s = ?' % c for c in updates)
        self.ds.execute(
            'UPDATE {0} SET {1} WHERE id = ?'.format(table, assignments),
            list(updates.values()) + [org_id])

    # ------------------------------------------------------------------ 读
    def list_assignments(self, org_entity: str, org_id: int, *,
                         role_code: Optional[str] = None,
                         as_of: Any = None,
                         include_inactive: bool = False) -> List[Dict[str, Any]]:
        self._ensure_table()
        org_entity = self._validate_entity(org_entity)
        params: List[Any] = [org_entity, org_id]
        sql = 'SELECT * FROM {0} WHERE org_entity = ? AND org_id = ?'.format(ROLE_TABLE)
        if role_code is not None:
            sql += ' AND role_code = ?'
            params.append(self._validate_role(role_code))
        if not include_inactive:
            sql += " AND status = 'active'"
        if as_of is not None:
            point = org_adjustment_scope.iso_date(as_of, 'as_of')
            sql += (' AND substr(effective_from, 1, 10) <= ? '
                    'AND (effective_to IS NULL OR substr(effective_to, 1, 10) > ?)')
            params.extend([point, point])
        sql += ' ORDER BY effective_from DESC, id DESC'
        return self._rows_to_dicts(self.ds.execute(sql, params))

    def primary_manager(self, org_entity: str, org_id: int,
                        as_of: Any = None) -> Optional[Dict[str, Any]]:
        rows = self.list_assignments(
            org_entity, org_id, role_code=self._manager_code(),
            as_of=as_of if as_of is not None else date.today())
        for row in rows:
            if row.get('is_primary') in (1, True):
                return row
        return None
