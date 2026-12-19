# -*- coding: utf-8 -*-
"""[S1] HCM 考勤配置域：考勤组解析、成员范围展开与规则装载。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md K1 / §2.1 / §11 S11–S12

口径:
  · 考勤组是一级规则容器（工时制度 / 打卡规则 / 日历 / 审批策略 / 默认班次），
    人员范围由成员表 ``scope_type`` 决定：
        EMPLOYEE → 直接员工
        ORG      → 任职人事组织（``org_unit``）及其后代组织
        POSITION → 在任岗位
        TAG      → 平台暂无员工标签模型，fail-closed
  · 同一员工同一日期只能命中一个 ACTIVE 组；命中多个 → ATTENDANCE_GROUP_CONFLICT。
  · 成员 / 组均按生效区间过滤；组状态非 ACTIVE 视为不可命中。
  · 全读路径，唯一写路径是调岗换组 ``transfer_group_member``（§4.10）。
  · 原生 SQL 均带 tenant_id；缺失一律 fail-closed。
"""
from __future__ import annotations

import json as _json
import sqlite3
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

SCOPE_EMPLOYEE = 'EMPLOYEE'
SCOPE_ORG = 'ORG'
SCOPE_POSITION = 'POSITION'
SCOPE_TAG = 'TAG'

STATUS_ACTIVE = 'ACTIVE'

_GROUP_MISSING = 'ATTENDANCE_GROUP_MISSING: employee has no group on work date'
_GROUP_CONFLICT = 'ATTENDANCE_GROUP_CONFLICT: employee matches multiple active groups %s'


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------

def _date_text(value: Any) -> str:
    text = str(value or '').strip().replace('T', ' ')
    return text[:10]


def _marks(count: int) -> str:
    return ', '.join('?' for _ in range(count))


def _rows_to_dicts(cursor: sqlite3.Cursor) -> List[Dict[str, Any]]:
    columns = [item[0] for item in cursor.description or ()]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _loads_list(value: Any) -> List[Any]:
    if not value:
        return []
    try:
        data = _json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def _active_assignments(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                        work_date: Any, column: str) -> List[int]:
    """员工在指定日期处于生效状态且 ``column`` 非空的任职记录字段值。"""
    sql = (
        'SELECT a.%s FROM assignment a '
        'JOIN employment e ON e.id = a.employment_id '
        'WHERE a.tenant_id = ? AND e.tenant_id = ? AND e.employee_id = ? '
        "  AND lower(COALESCE(a.status, '')) = 'active' "
        '  AND (a.effective_start_date IS NULL OR date(a.effective_start_date) <= ?) '
        '  AND (a.effective_end_date IS NULL OR date(a.effective_end_date) >= ?)'
    ) % column
    rows = conn.execute(
        sql, (tenant_id, tenant_id, employee_id, _date_text(work_date), _date_text(work_date)),
    ).fetchall()
    return [int(row[0]) for row in rows if row[0] is not None]


def _expand_org_scope(conn: sqlite3.Connection, tenant_id: int,
                      org_ids: Sequence[Optional[int]]) -> List[int]:
    """组织范围展开为「自身 + 全部后代组织」。"""
    ids = sorted({int(value) for value in org_ids if value is not None})
    if not ids:
        return []
    sql = (
        'WITH RECURSIVE scope(id) AS ('
        '  SELECT ou.id FROM org_unit ou WHERE ou.tenant_id = ? AND ou.id IN (%s)'
        '  UNION'
        '  SELECT child.id FROM org_unit child JOIN scope s ON child.parent_id = s.id '
        '  WHERE child.tenant_id = ?'
        ') SELECT id FROM scope'
    ) % _marks(len(ids))
    rows = conn.execute(sql, [tenant_id] + ids + [tenant_id]).fetchall()
    return [int(row[0]) for row in rows]


def _org_scope_with_ancestors(conn: sqlite3.Connection, tenant_id: int,
                             org_ids: Sequence[Optional[int]]) -> List[int]:
    """员工组织（自身 + 全部祖先组织）。

    成员表 ``ORG`` 范围的语义是「该组织及其后代」，因此员工命中的条件是
    「员工组织 ∈ 成员 scope 的后代集合」=「成员 scope ∈ 员工组织的祖先链」。
    """
    ids = sorted({int(value) for value in org_ids if value is not None})
    if not ids:
        return []
    sql = (
        'WITH RECURSIVE chain(id) AS ('
        '  SELECT ou.id FROM org_unit ou WHERE ou.tenant_id = ? AND ou.id IN (%s)'
        '  UNION'
        '  SELECT parent.id FROM org_unit parent '
        '    JOIN org_unit child ON child.parent_id = parent.id '
        '    JOIN chain c ON c.id = child.id '
        '  WHERE parent.tenant_id = ?'
        ') SELECT id FROM chain'
    ) % _marks(len(ids))
    rows = conn.execute(sql, [tenant_id] + ids + [tenant_id]).fetchall()
    return [int(row[0]) for row in rows]


def _employee_ids_by_org(conn: sqlite3.Connection, tenant_id: int,
                         org_ids: Sequence[int], work_date: Any) -> List[int]:
    if not org_ids:
        return []
    sql = (
        'SELECT DISTINCT e.employee_id FROM assignment a '
        'JOIN employment e ON e.id = a.employment_id '
        'WHERE a.tenant_id = ? AND e.tenant_id = ? '
        "  AND lower(COALESCE(a.status, '')) = 'active' "
        '  AND a.org_unit_id IN (%s)'
    ) % _marks(len(org_ids))
    params: List[Any] = [tenant_id, tenant_id] + list(org_ids)
    if work_date is not None:
        sql += (
            ' AND (a.effective_start_date IS NULL OR date(a.effective_start_date) <= ?)'
            ' AND (a.effective_end_date IS NULL OR date(a.effective_end_date) >= ?)'
        )
        params += [_date_text(work_date), _date_text(work_date)]
    rows = conn.execute(sql, params).fetchall()
    return [int(row[0]) for row in rows if row[0] is not None]


def _employee_ids_by_position(conn: sqlite3.Connection, tenant_id: int,
                              position_ids: Sequence[int],
                              work_date: Any) -> List[int]:
    if not position_ids:
        return []
    sql = (
        'SELECT DISTINCT e.employee_id FROM assignment a '
        'JOIN employment e ON e.id = a.employment_id '
        'WHERE a.tenant_id = ? AND e.tenant_id = ? '
        "  AND lower(COALESCE(a.status, '')) = 'active' "
        '  AND a.position_id IN (%s)'
    ) % _marks(len(position_ids))
    params: List[Any] = [tenant_id, tenant_id] + list(position_ids)
    if work_date is not None:
        sql += (
            ' AND (a.effective_start_date IS NULL OR date(a.effective_start_date) <= ?)'
            ' AND (a.effective_end_date IS NULL OR date(a.effective_end_date) >= ?)'
        )
        params += [_date_text(work_date), _date_text(work_date)]
    rows = conn.execute(sql, params).fetchall()
    return [int(row[0]) for row in rows if row[0] is not None]


# ---------------------------------------------------------------------------
# 员工 → 考勤组解析
# ---------------------------------------------------------------------------

def _candidate_group_ids(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                         work_date: Any) -> List[int]:
    work_date_text = _date_text(work_date)
    org_ids = _org_scope_with_ancestors(
        conn, tenant_id, _active_assignments(conn, tenant_id, employee_id, work_date, 'org_unit_id'))
    position_ids = _active_assignments(conn, tenant_id, employee_id, work_date, 'position_id')

    clauses = [
        "(gm.scope_type = 'EMPLOYEE' AND (gm.employee_id = ? OR gm.scope_id = ?))",
    ]
    params: List[Any] = [
        tenant_id, tenant_id,
        work_date_text, work_date_text,
        work_date_text, work_date_text,
        employee_id, employee_id,
    ]
    if org_ids:
        clauses.append("(gm.scope_type = 'ORG' AND gm.scope_id IN (%s))" % _marks(len(org_ids)))
        params += org_ids
    if position_ids:
        clauses.append(
            "(gm.scope_type = 'POSITION' AND gm.scope_id IN (%s))" % _marks(len(position_ids)))
        params += position_ids

    sql = (
        'SELECT DISTINCT g.id FROM attendance_group_members gm '
        'JOIN attendance_groups g ON g.id = gm.group_id '
        'WHERE gm.tenant_id = ? AND g.tenant_id = ? '
        '  AND (gm.effective_from IS NULL OR date(gm.effective_from) <= ?) '
        '  AND (gm.effective_to IS NULL OR date(gm.effective_to) >= ?) '
        '  AND (g.effective_from IS NULL OR date(g.effective_from) <= ?) '
        '  AND (g.effective_to IS NULL OR date(g.effective_to) >= ?) '
        "  AND upper(COALESCE(g.status, '')) = 'ACTIVE' "
        '  AND (' + ' OR '.join(clauses) + ') '
        'ORDER BY g.id'
    )
    rows = conn.execute(sql, params).fetchall()
    return [int(row[0]) for row in rows]


def resolve_group_id(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                     work_date: Any) -> int:
    """解析员工在指定日期唯一命中的 ACTIVE 考勤组。

    Raises:
        ValueError: ATTENDANCE_GROUP_MISSING / ATTENDANCE_GROUP_CONFLICT。
    """
    group_ids = _candidate_group_ids(conn, tenant_id, employee_id, work_date)
    if not group_ids:
        raise ValueError(_GROUP_MISSING)
    if len(group_ids) > 1:
        raise ValueError(_GROUP_CONFLICT % group_ids)
    return group_ids[0]


def resolve_group(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                  work_date: Any) -> Dict[str, Any]:
    """解析员工当日考勤组，返回组配置快照（含 group_id 便于下游直取）。"""
    group_id = resolve_group_id(conn, tenant_id, employee_id, work_date)
    cursor = conn.execute(
        'SELECT g.id, g.code, g.name, g.group_type, g.work_time_system_id, '
        '       g.default_shift_id, g.calendar_id, g.work_location_id, g.punch_rule_id, '
        '       g.approval_policy_id, g.effective_from, g.effective_to, '
        '       g.org_id, g.status '
        'FROM attendance_groups g WHERE g.tenant_id = ? AND g.id = ? LIMIT 1',
        (tenant_id, group_id),
    )
    rows = _rows_to_dicts(cursor)
    if not rows:
        raise ValueError(_GROUP_MISSING)
    return rows[0]


# ---------------------------------------------------------------------------
# 考勤组 → 成员展开
# ---------------------------------------------------------------------------

def expand_members(conn: sqlite3.Connection, tenant_id: int, group_id: int,
                   work_date: Any = None) -> List[int]:
    """展开考勤组成员为员工 ID 列表（EMP/ORG/POSITION 并集，去重升序）。

    ``work_date`` 为空时只按成员/任职当前状态展开，不限制生效区间。
    Raises:
        ValueError: ATTENDANCE_GROUP_SCOPE_UNSUPPORTED（TAG 或未知范围类型）。
    """
    sql = (
        'SELECT gm.scope_type, gm.scope_id, gm.employee_id '
        'FROM attendance_group_members gm '
        'WHERE gm.tenant_id = ? AND gm.group_id = ?'
    )
    params: List[Any] = [tenant_id, group_id]
    if work_date is not None:
        sql += (
            ' AND (gm.effective_from IS NULL OR date(gm.effective_from) <= ?)'
            ' AND (gm.effective_to IS NULL OR date(gm.effective_to) >= ?)'
        )
        params += [_date_text(work_date), _date_text(work_date)]
    rows = conn.execute(sql, params).fetchall()

    members: set[int] = set()
    org_scope_ids: List[int] = []
    position_ids: List[int] = []
    for scope_type, scope_id, employee_id in rows:
        kind = str(scope_type or SCOPE_EMPLOYEE).strip().upper()
        if kind == SCOPE_EMPLOYEE:
            if employee_id is not None:
                members.add(int(employee_id))
            elif scope_id is not None:
                members.add(int(scope_id))
        elif kind == SCOPE_ORG:
            if scope_id is not None:
                org_scope_ids.append(int(scope_id))
        elif kind == SCOPE_POSITION:
            if scope_id is not None:
                position_ids.append(int(scope_id))
        elif kind == SCOPE_TAG:
            raise ValueError(
                'ATTENDANCE_GROUP_SCOPE_UNSUPPORTED: TAG scope requires employee tag model')
        else:
            raise ValueError(
                'ATTENDANCE_GROUP_SCOPE_UNSUPPORTED: unknown scope_type %r' % scope_type)

    if org_scope_ids:
        members.update(_employee_ids_by_org(
            conn, tenant_id, _expand_org_scope(conn, tenant_id, org_scope_ids), work_date))
    if position_ids:
        members.update(_employee_ids_by_position(conn, tenant_id, position_ids, work_date))
    return sorted(members)


# ---------------------------------------------------------------------------
# 考勤组 → 规则装载
# ---------------------------------------------------------------------------

def resolve_rules(conn: sqlite3.Connection, tenant_id: int, group_id: int,
                  work_date: Any = None) -> Dict[str, Any]:
    """装载考勤组规则束：组 + 工时制度 + 打卡规则 + 站点/日历/班次/审批策略引用。

    ``work_date`` 用于判定打卡规则时点有效性（默认今日）。

    Raises:
        ValueError: ATTENDANCE_GROUP_MISSING / WORK_TIME_SYSTEM_MISSING /
                    PUNCH_RULE_MISSING / PUNCH_RULE_NOT_EFFECTIVE /
                    WORK_LOCATION_MISSING / WORK_LOCATION_GEO_INVALID /
                    APPROVAL_POLICY_MISSING。
    """
    group = resolve_group_by_id(conn, tenant_id, group_id)
    effective_date = _date_text(work_date) or date.today().isoformat()

    work_time_system: Optional[Dict[str, Any]] = None
    if group.get('work_time_system_id'):
        work_time_system = _load_by_id(
            conn, tenant_id, 'attendance_work_time_systems', group['work_time_system_id'],
            ('id', 'code', 'name', 'system_type', 'cycle_type', 'day_start_time',
             'standard_daily_minutes', 'standard_weekly_minutes',
             'ot_daily_threshold_minutes', 'ot_weekly_threshold_minutes', 'ot_rates'))
        work_time_system = dict(work_time_system) if work_time_system else None
        if work_time_system is not None:
            work_time_system['ot_rates'] = _loads_dict(work_time_system.get('ot_rates'))
    if not work_time_system:
        raise ValueError('WORK_TIME_SYSTEM_MISSING: attendance group has no work time system')

    punch_rule: Optional[Dict[str, Any]] = None
    if group.get('punch_rule_id'):
        punch_rule = _load_by_id(
            conn, tenant_id, 'attendance_punch_rules', group['punch_rule_id'],
            ('id', 'code', 'name', 'methods', 'gps_radius_m', 'wifi_bssids', 'device_ids',
             'allow_before_minutes', 'allow_after_minutes', 'is_face_required',
             'is_face_consent_required', 'rounding_mark_minutes', 'rounding_break_minutes',
             'is_round_to_schedule', 'late_grace_minutes', 'early_grace_minutes',
             'makeup_max_days_after', 'makeup_max_times_per_month', 'makeup_max_minutes',
             'makeup_escalate_after', 'status', 'effective_from', 'effective_to'))
        punch_rule = dict(punch_rule) if punch_rule else None
        if punch_rule is not None:
            for key in ('methods', 'wifi_bssids', 'device_ids'):
                punch_rule[key] = _loads_list(punch_rule.get(key))
    if not punch_rule or str(punch_rule.get('status') or '').strip().lower() != 'active':
        raise ValueError('PUNCH_RULE_MISSING: attendance group has no active punch rule')
    rule_start = _date_text(punch_rule.get('effective_from'))
    rule_end = _date_text(punch_rule.get('effective_to'))
    if ((rule_start and effective_date < rule_start)
            or (rule_end and effective_date > rule_end)):
        raise ValueError(
            'PUNCH_RULE_NOT_EFFECTIVE: punch rule %s not effective on %s'
            % (punch_rule.get('id'), effective_date))

    work_location: Optional[Dict[str, Any]] = None
    work_location_id = group.get('work_location_id')
    if work_location_id:
        work_location = _load_by_id(
            conn, tenant_id, 'locations', work_location_id,
            ('id', 'code', 'name', 'latitude', 'longitude'))
        if not work_location:
            raise ValueError(
                'WORK_LOCATION_MISSING: work location %s not found' % work_location_id)
        work_location = dict(work_location)
        lat, lng = work_location.get('latitude'), work_location.get('longitude')
        if (lat is None) != (lng is None):
            raise ValueError(
                'WORK_LOCATION_GEO_INVALID: work location %s has incomplete coordinates'
                % work_location_id)

    approval_policy_id = group.get('approval_policy_id')
    if approval_policy_id:
        sql = "SELECT 1 FROM approval_policies WHERE id = ? AND lower(COALESCE(status, '')) = 'active'"
        params: List[Any] = [approval_policy_id]
        if _table_has_column(conn, 'approval_policies', 'tenant_id'):
            sql += ' AND tenant_id = ?'
            params.append(tenant_id)
        if not conn.execute(sql + ' LIMIT 1', params).fetchone():
            raise ValueError(
                'APPROVAL_POLICY_MISSING: approval policy %s not found or inactive'
                % approval_policy_id)

    return {
        'group': group,
        'work_time_system': work_time_system,
        'punch_rule': punch_rule,
        'calendar_id': group.get('calendar_id'),
        'default_shift_id': group.get('default_shift_id'),
        'work_location_id': work_location_id,
        'work_location': work_location,
        'approval_policy_id': approval_policy_id,
    }


def resolve_group_by_id(conn: sqlite3.Connection, tenant_id: int,
                        group_id: int) -> Dict[str, Any]:
    cursor = conn.execute(
        'SELECT g.id, g.code, g.name, g.group_type, g.work_time_system_id, '
        '       g.default_shift_id, g.calendar_id, g.work_location_id, g.punch_rule_id, '
        '       g.approval_policy_id, g.effective_from, g.effective_to, '
        '       g.org_id, g.status '
        'FROM attendance_groups g WHERE g.tenant_id = ? AND g.id = ? LIMIT 1',
        (tenant_id, group_id),
    )
    rows = _rows_to_dicts(cursor)
    if not rows:
        raise ValueError('ATTENDANCE_GROUP_MISSING: group %s not found' % group_id)
    return rows[0]


def _table_has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    """探测表是否存在指定列（approval_policies 为平台级表，可能无 tenant_id）。"""
    try:
        rows = conn.execute('PRAGMA table_info("%s")' % table).fetchall()
    except sqlite3.Error:
        return False
    return any(row[1] == column for row in rows)


def _load_by_id(conn: sqlite3.Connection, tenant_id: int, table: str, row_id: int,
                columns: Sequence[str]) -> Optional[Dict[str, Any]]:
    sql = 'SELECT %s FROM %s WHERE tenant_id = ? AND id = ? LIMIT 1' % (
        ', '.join(columns), table)
    cursor = conn.execute(sql, (tenant_id, row_id))
    rows = _rows_to_dicts(cursor)
    return rows[0] if rows else None


def _loads_dict(value: Any) -> Dict[str, Any]:
    if not value:
        return {}
    try:
        data = _json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------------------
# 组织变动：调岗换组（§4.10 / S11–S12）
# ---------------------------------------------------------------------------

def transfer_group_member(conn: sqlite3.Connection, tenant_id: int, employee_id: int,
                          new_group_id: int, effective_date: Any) -> Dict[str, Any]:
    """调岗换组：关闭旧直接成员区间，新组自 ``effective_date`` 起生效（幂等）。

    · 历史日结果不回改（组快照已落在日结行上）。
    · 只关闭 ``EMPLOYEE`` 直接成员行；ORG / POSITION 继承范围由主数据组织变动决定。
    · 重复调用同一参数不产生新成员行（``inserted=False``）。

    Returns:
        {'employee_id','group_id','effective_date','closed_member_ids','member_id','inserted'}

    Raises:
        ValueError: ATTENDANCE_GROUP_MISSING（目标组不存在 / 非 ACTIVE / 超生效区间）。
    """
    date_text = _date_text(effective_date)
    if not date_text:
        raise ValueError('INVALID_EFFECTIVE_DATE: effective date is required')
    date.fromisoformat(date_text)

    group = resolve_group_by_id(conn, tenant_id, new_group_id)
    if str(group.get('status') or '').strip().upper() != STATUS_ACTIVE:
        raise ValueError('ATTENDANCE_GROUP_MISSING: group %s is not active' % new_group_id)
    group_start = group.get('effective_from')
    group_end = group.get('effective_to')
    if ((group_start and _date_text(group_start) > date_text)
            or (group_end and _date_text(group_end) < date_text)):
        raise ValueError(
            'ATTENDANCE_GROUP_MISSING: group %s not effective on %s' % (new_group_id, date_text))

    close_to = (date.fromisoformat(date_text) - timedelta(days=1)).isoformat()

    rows = conn.execute(
        "SELECT id FROM attendance_group_members "
        "WHERE tenant_id = ? AND COALESCE(scope_type, 'EMPLOYEE') = 'EMPLOYEE' "
        "  AND (employee_id = ? OR scope_id = ?) "
        "  AND (effective_from IS NULL OR date(effective_from) < ?) "
        "  AND (effective_to IS NULL OR date(effective_to) >= ?) "
        "  AND group_id <> ?",
        (tenant_id, employee_id, employee_id, date_text, date_text, new_group_id),
    ).fetchall()
    closed_member_ids = [int(row[0]) for row in rows]
    for member_id in closed_member_ids:
        conn.execute(
            "UPDATE attendance_group_members SET effective_to = ?, "
            "  updated_at = datetime('now') "
            "WHERE tenant_id = ? AND id = ?",
            (close_to, tenant_id, member_id),
        )

    existing = conn.execute(
        "SELECT id FROM attendance_group_members "
        "WHERE tenant_id = ? AND group_id = ? "
        "  AND COALESCE(scope_type, 'EMPLOYEE') = 'EMPLOYEE' "
        "  AND (employee_id = ? OR scope_id = ?) "
        "  AND (effective_from IS NULL OR date(effective_from) <= ?) "
        "  AND (effective_to IS NULL OR date(effective_to) >= ?) LIMIT 1",
        (tenant_id, new_group_id, employee_id, employee_id, date_text, date_text),
    ).fetchone()
    if existing:
        return {
            'employee_id': employee_id,
            'group_id': new_group_id,
            'effective_date': date_text,
            'closed_member_ids': closed_member_ids,
            'member_id': int(existing[0]),
            'inserted': False,
        }

    cur = conn.execute(
        'INSERT INTO attendance_group_members '
        '(tenant_id, group_id, employee_id, scope_type, scope_id, effective_from, '
        ' created_at, updated_at) '
        "VALUES (?, ?, ?, 'EMPLOYEE', ?, ?, datetime('now'), datetime('now'))",
        (tenant_id, new_group_id, employee_id, employee_id, date_text),
    )
    return {
        'employee_id': employee_id,
        'group_id': new_group_id,
        'effective_date': date_text,
        'closed_member_ids': closed_member_ids,
        'member_id': cur.lastrowid,
        'inserted': True,
    }