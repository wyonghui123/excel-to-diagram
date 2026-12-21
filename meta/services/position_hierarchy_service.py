# -*- coding: utf-8 -*-
"""[OD-P4 2026-12-18] 岗位汇报线唯一写手 + 读契约（PositionHierarchyService）。

依据: docs/specs/spec-org-domain-unification-2026-12-18.md §2.6 / §3 OD-P4-2

契约摘要:
  · position_hierarchy_edges 为汇报线（reports_to/matrix/project）真源；
    有效状态由半开区间 [effective_from, effective_to) 派生，无 status 状态机；
  · 同 type 同岗位区间不重叠、每天至多一个上级；禁 self、禁同 type 环；上级岗位必须存在；
  · position.reports_to_position_id 降为当前 reports_to 投影（本服务同事务维护）；
  · 员工直属经理由主岗位 reports_to 边 → 上级岗位当前在职占用者推导：
    优先 primary active assignment；无 primary 且唯一 active 取之；多个 active 不唯一
    返回空并告警（不按行序乱选）；assignment.manager_employee_id 仅兼容快照，不参与推导。
"""
from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from meta.core import org_adjustment_scope, org_domain
from meta.core.domain_error import DomainError
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

EDGE_TABLE = 'position_hierarchy_edges'
POSITION_TABLE = 'position'
ASSIGNMENT_TABLE = 'assignment'
TYPE_INVALID = 'POSITION_HIERARCHY_TYPE_INVALID'
CYCLE_CODE = 'POSITION_HIERARCHY_CYCLE'
INITIAL_DATE = '1970-01-01'


class PositionHierarchyService:
    def __init__(self, ds):
        self.ds = ds

    # ------------------------------------------------------------------ 基础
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

    def _ensure_edge_table(self) -> None:
        if not self._table_exists(EDGE_TABLE):
            raise DomainError(
                TYPE_INVALID,
                '缺少岗位汇报线表 %s（请先执行 v628 迁移）' % EDGE_TABLE, 422)

    def _primary_type(self) -> str:
        return org_domain.get_position_hierarchy_policy().get('primary_code')

    def _allowed_types(self) -> set:
        return set(org_domain.enum_codes().get('position_hierarchy_type') or ())

    def _validate_type(self, code: Optional[str]) -> str:
        resolved = code or self._primary_type()
        allowed = self._allowed_types()
        if not resolved or (allowed and resolved not in allowed):
            raise DomainError(
                TYPE_INVALID,
                '非法岗位汇报线类型 %r（允许 %s）' % (resolved, sorted(allowed)), 422)
        return resolved

    def _position_exists(self, position_id: Any) -> bool:
        if not self._table_exists(POSITION_TABLE):
            return True
        return self.ds.execute(
            'SELECT 1 FROM position WHERE id = ?', [position_id]).fetchone() is not None

    def _get_edge(self, edge_id: Any) -> Dict[str, Any]:
        self._ensure_edge_table()
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM {0} WHERE id = ?'.format(EDGE_TABLE), [edge_id]))
        if not rows:
            raise DomainError(
                'NOT_FOUND', '岗位汇报线边不存在: %r' % (edge_id,), 404)
        return rows[0]

    # ------------------------------------------------------------------ 写
    def add_edge(self, position_id: int, reports_to_position_id: int,
                 hierarchy_type_code: Optional[str] = None,
                 effective_from: Any = None,
                 effective_to: Any = None) -> Dict[str, Any]:
        self._ensure_edge_table()
        edge_type = self._validate_type(hierarchy_type_code)
        if not self._position_exists(position_id):
            raise DomainError(
                TYPE_INVALID, '岗位不存在: position_id=%r' % (position_id,), 422)
        if not self._position_exists(reports_to_position_id):
            raise DomainError(
                TYPE_INVALID, '上级岗位不存在: reports_to_position_id=%r' % (
                    reports_to_position_id,), 422)
        if position_id == reports_to_position_id:
            raise DomainError(CYCLE_CODE, '岗位不能向自己汇报', 422)
        start = org_adjustment_scope.iso_date(
            effective_from if effective_from is not None else date.today(),
            'effective_from')
        end = None
        if effective_to is not None:
            end = org_adjustment_scope.iso_date(effective_to, 'effective_to')
            if end <= start:
                raise DomainError(
                    TYPE_INVALID,
                    'effective_to=%s 必须晚于 effective_from=%s' % (end, start), 422)
        self._assert_no_cycle(edge_type, position_id, reports_to_position_id)
        self._assert_no_overlap(
            position_id, edge_type, start, end)
        now = self._now()
        cols = self._columns(EDGE_TABLE)
        values = {
            'hierarchy_type_code': edge_type,
            'position_id': position_id,
            'reports_to_position_id': reports_to_position_id,
            'effective_from': start,
            'effective_to': end,
            'created_at': now,
            'updated_at': now,
            'tenant_id': 1,
        }
        insert_cols = [c for c in values if c in cols]
        cursor = self.ds.execute(
            'INSERT INTO {0} ({1}) VALUES ({2})'.format(
                EDGE_TABLE, ', '.join(insert_cols),
                ', '.join('?' for _ in insert_cols)),
            [values[c] for c in insert_cols])
        self._sync_reports_to_projection(position_id)
        return self._get_edge(cursor.lastrowid)

    def set_reports_to(self, position_id: int, reports_to_position_id: Optional[int],
                       effective_from: Any = None) -> Dict[str, Any]:
        """主汇报线变更：同生效日合并，否则关闭旧开放边并新增新边。"""
        self._ensure_edge_table()
        primary = self._primary_type()
        start = org_adjustment_scope.iso_date(
            effective_from if effective_from is not None else date.today())
        if reports_to_position_id is None:
            return self.end_primary(position_id, start)
        open_row = self._open_edge(position_id, primary)
        if open_row is not None and str(open_row['effective_from'])[:10] == start:
            if reports_to_position_id == position_id:
                raise DomainError(CYCLE_CODE, '岗位不能向自己汇报', 422)
            if not self._position_exists(reports_to_position_id):
                raise DomainError(
                    TYPE_INVALID, '上级岗位不存在: %r' % (reports_to_position_id,), 422)
            self._assert_no_cycle(primary, position_id, reports_to_position_id,
                                  ignore_edge_id=open_row['id'])
            self.ds.execute(
                'UPDATE {0} SET reports_to_position_id = ?, updated_at = ? '
                'WHERE id = ?'.format(EDGE_TABLE),
                [reports_to_position_id, self._now(), open_row['id']])
            self._sync_reports_to_projection(position_id)
            return self._get_edge(open_row['id'])
        if open_row is not None:
            self._close_open_edge(open_row, start)
        try:
            return self.add_edge(position_id, reports_to_position_id, primary, start)
        except Exception:
            if open_row is not None:
                self.ds.execute(
                    'UPDATE {0} SET effective_to = NULL, updated_at = ? WHERE id = ?'
                    .format(EDGE_TABLE), [self._now(), open_row['id']])
            raise

    def end_primary(self, position_id: int, effective_to: Any = None) -> Dict[str, Any]:
        self._ensure_edge_table()
        primary = self._primary_type()
        open_row = self._open_edge(position_id, primary)
        if open_row is None:
            raise DomainError(
                TYPE_INVALID, '岗位 %r 没有开放的 %s 汇报边' % (position_id, primary), 422)
        end = org_adjustment_scope.iso_date(
            effective_to if effective_to is not None else date.today(), 'effective_to')
        closed = self._close_open_edge(open_row, end)
        self._sync_reports_to_projection(position_id)
        return closed

    def end_edge(self, edge_id: Any, effective_to: Any = None) -> Dict[str, Any]:
        self._ensure_edge_table()
        edge = self._get_edge(edge_id)
        if edge.get('effective_to') is not None:
            raise DomainError(
                TYPE_INVALID,
                '汇报线边 %r 已关闭（effective_to=%s）' % (
                    edge_id, edge.get('effective_to')), 422)
        end = org_adjustment_scope.iso_date(
            effective_to if effective_to is not None else date.today(), 'effective_to')
        if end <= str(edge.get('effective_from'))[:10]:
            raise DomainError(
                TYPE_INVALID,
                'effective_to=%s 必须晚于 effective_from=%s' % (
                    end, str(edge.get('effective_from'))[:10]), 422)
        self.ds.execute(
            'UPDATE {0} SET effective_to = ?, updated_at = ? WHERE id = ?'.format(
                EDGE_TABLE), [end, self._now(), edge_id])
        self._sync_reports_to_projection(edge.get('position_id'))
        return self._get_edge(edge_id)

    def _close_open_edge(self, open_row: Dict[str, Any], end: str) -> Dict[str, Any]:
        start = str(open_row.get('effective_from'))[:10]
        if end <= start:
            end = start
        # 同日起算即结束：改为在同日新建时合并/或直接标 end=start+?  SQLite 无日期加法约束，
        # 这里采用将 open 行 effective_from 也设为 end 会形成非法零长度，故用 end 取 start 次日
        if end <= start:
            end = self._next_day(start)
        self.ds.execute(
            'UPDATE {0} SET effective_to = ?, updated_at = ? WHERE id = ?'.format(
                EDGE_TABLE), [end, self._now(), open_row.get('id')])
        return self._get_edge(open_row.get('id'))

    @staticmethod
    def _next_day(value: str) -> str:
        from datetime import timedelta
        day = datetime.strptime(value[:10], '%Y-%m-%d').date() + timedelta(days=1)
        return day.isoformat()

    def _open_edge(self, position_id: int, edge_type: str) -> Optional[Dict[str, Any]]:
        rows = self._rows_to_dicts(self.ds.execute(
            'SELECT * FROM {0} WHERE position_id = ? AND hierarchy_type_code = ? '
            'AND effective_to IS NULL ORDER BY effective_from DESC LIMIT 1'.format(
                EDGE_TABLE), [position_id, edge_type]))
        return rows[0] if rows else None

    def _assert_no_overlap(self, position_id: int, edge_type: str,
                           start: str, end: Optional[str],
                           ignore_edge_id: Any = None) -> None:
        rows = self.ds.execute(
            'SELECT id, effective_from, effective_to FROM {0} '
            'WHERE position_id = ? AND hierarchy_type_code = ?'.format(EDGE_TABLE),
            [position_id, edge_type]).fetchall()
        for edge_id, eff_from, eff_to in rows:
            if ignore_edge_id is not None and edge_id == ignore_edge_id:
                continue
            ef = str(eff_from)[:10]
            et = str(eff_to)[:10] if eff_to is not None else None
            if end is not None and ef >= end:
                continue
            if et is not None and start >= et:
                continue
            raise DomainError(
                TYPE_INVALID,
                '岗位 %s 的 %s 汇报边区间与已有边 #%s [%s,%s) 重叠' % (
                    position_id, edge_type, edge_id, ef, et or '∞'), 422)

    def _assert_no_cycle(self, edge_type: str, position_id: int,
                         new_parent_id: int, ignore_edge_id: Any = None) -> None:
        """同 type 图内从 new_parent 向上走，若可达 position_id 则成环。"""
        current = new_parent_id
        visited = set()
        while current is not None:
            if current == position_id:
                raise DomainError(
                    CYCLE_CODE,
                    '岗位汇报线成环: %s -> %s (%s)' % (
                        position_id, new_parent_id, edge_type), 422)
            if current in visited:
                break
            visited.add(current)
            row = self.ds.execute(
                'SELECT id, reports_to_position_id FROM {0} '
                'WHERE position_id = ? AND hierarchy_type_code = ? '
                'AND effective_to IS NULL'.format(EDGE_TABLE),
                [current, edge_type]).fetchall()
            rows = [r for r in row if ignore_edge_id is None or r[0] != ignore_edge_id]
            if not rows:
                break
            # 同一 type 单父：取唯一开放边
            current = rows[0][1]

    # ------------------------------------------------------------------ 投影
    def _sync_reports_to_projection(self, position_id: int) -> None:
        if not self._table_exists(POSITION_TABLE):
            return
        cols = self._columns(POSITION_TABLE)
        if 'reports_to_position_id' not in cols:
            return
        primary = self._primary_type()
        open_row = self._open_edge(position_id, primary)
        parent = open_row.get('reports_to_position_id') if open_row else None
        updates = {'reports_to_position_id': parent}
        if 'updated_at' in cols:
            updates['updated_at'] = self._now()
        assignments = ', '.join('%s = ?' % c for c in updates)
        self.ds.execute(
            'UPDATE {0} SET {1} WHERE id = ?'.format(POSITION_TABLE, assignments),
            list(updates.values()) + [position_id])

    # ------------------------------------------------------------------ 读
    def _covering(self, table: str, entity_col: str, entity_id: int,
                  as_of: str, extra: str = '', extra_params: Optional[List[Any]] = None
                  ) -> List[Dict[str, Any]]:
        params: List[Any] = [entity_id, as_of, as_of]
        sql = ('SELECT * FROM {0} WHERE {1} = ? '
               'AND substr(effective_from, 1, 10) <= ? '
               'AND (effective_to IS NULL OR substr(effective_to, 1, 10) > ?)'
               .format(table, entity_col))
        if extra:
            sql += ' AND ' + extra
            params.extend(extra_params or [])
        sql += ' ORDER BY effective_from DESC'
        return self._rows_to_dicts(self.ds.execute(sql, params))

    def reports_by_type(self, position_id: int,
                        hierarchy_type_code: Optional[str] = None,
                        as_of: Any = None) -> List[Dict[str, Any]]:
        self._ensure_edge_table()
        point = org_adjustment_scope.iso_date(
            as_of if as_of is not None else date.today(), 'as_of')
        if hierarchy_type_code:
            edge_type = self._validate_type(hierarchy_type_code)
            return self._covering(
                EDGE_TABLE, 'position_id', position_id, point,
                'hierarchy_type_code = ?', [edge_type])
        return self._covering(EDGE_TABLE, 'position_id', position_id, point)

    def reports_to(self, position_id: int, as_of: Any = None) -> Optional[Dict[str, Any]]:
        rows = self.reports_by_type(
            position_id, self._primary_type(), as_of=as_of)
        return rows[0] if rows else None

    def manager_of_position(self, position_id: int, as_of: Any = None) -> Dict[str, Any]:
        """岗位直属经理推导（确定且冲突不静默）。

        返回 {'position_id', 'manager_position_id', 'employee_id', 'status', 'reason'}；
        status: ok | no_edge | no_assignment | ambiguous
        """
        point = org_adjustment_scope.iso_date(
            as_of if as_of is not None else date.today(), 'as_of')
        edge = self.reports_to(position_id, as_of=point)
        if not edge:
            return {'position_id': position_id, 'manager_position_id': None,
                    'employee_id': None, 'status': 'no_edge', 'reason': None}
        manager_pos = edge.get('reports_to_position_id')
        if not self._table_exists(ASSIGNMENT_TABLE):
            return {'position_id': position_id, 'manager_position_id': manager_pos,
                    'employee_id': None, 'status': 'no_assignment', 'reason': None}
        cols = self._columns(ASSIGNMENT_TABLE)
        params: List[Any] = [manager_pos, 'active', point, point]
        sql = ('SELECT id, employee_id, is_primary FROM assignment '
               "WHERE position_id = ? AND status = ? "
               'AND substr(effective_start_date, 1, 10) <= ? '
               'AND (effective_end_date IS NULL OR substr(effective_end_date, 1, 10) > ?)'
               if 'effective_start_date' in cols and 'effective_end_date' in cols else
               'SELECT id, employee_id, is_primary FROM assignment '
               "WHERE position_id = ? AND status = ? AND ? = ?")
        rows = self.ds.execute(sql, params).fetchall()
        if not rows:
            return {'position_id': position_id, 'manager_position_id': manager_pos,
                    'employee_id': None, 'status': 'no_assignment', 'reason': None}
        primary = [r for r in rows if r[2] in (1, True)]
        pool = primary if primary else rows
        employees = {r[1] for r in pool if r[1] is not None}
        if len(employees) == 1:
            return {'position_id': position_id, 'manager_position_id': manager_pos,
                    'employee_id': next(iter(employees)), 'status': 'ok',
                    'reason': None}
        reason = 'multiple_active_primary' if primary else 'multiple_active_assignments'
        logger.warning(
            '[position_hierarchy] 岗位 %s 上级岗位 %s 在职占用不唯一(%s)，返回空',
            position_id, manager_pos, reason)
        return {'position_id': position_id, 'manager_position_id': manager_pos,
                'employee_id': None, 'status': 'ambiguous', 'reason': reason}
