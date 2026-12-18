# -*- coding: utf-8 -*-
"""统一资源模型匹配 / 产能服务 (P2c)

依据: docs/specs/spec-unified-resource-model-2026-11-01-v1.0.md
      FR-003 资源能力与技能 / FR-005 产能与可用性 / FR-008 资源分配

口径:
  · 纯函数: 调用方传入 sqlite3.Connection, 本模块只读, 不建连接、不 commit。
  · 日历优先级唯一(FR-005):
      resource.calendar_id > resource_group.calendar_id
      > location.calendar_id > 调用方给的默认日历;
    高优先级为空才回退, 不做多日历叠加。
  · 班次 = 模板(shifts) + 日历挂载(calendar_shifts):
      净工时 = (跨天展开后的总时长 - break_minutes) × capacity_factor。
  · 例外日(calendar_days):
      day_type='holiday' 当日全部班次失效;
      day_type='workday' 无视周掩码强制开工(中国调休)。
  · 可用性例外(resource_availabilities, P2c):
      按绝对时间与班次窗口求交; unavailable 扣减、overtime 加成
      (窗口外加班分钟单独计入 overtime_minutes), available 只记录。
  · 无日历 = 无可用时间(返回 0), 不做"缺省 24 小时"猜测。
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from meta.core.tenant_sql_guard import apply_tenant_scope, tenant_condition
from meta.core.work_calendar import WorkCalendarError, window_from_shift
from meta.core.repository_support import table_exists
from meta.core.exceptions import FieldPolicyViolationError
from meta.core.interceptors.service_guard_interceptor import ServiceGuardInterceptor

WEEKDAY_FIELDS = (
    'day_mask_mon', 'day_mask_tue', 'day_mask_wed', 'day_mask_thu',
    'day_mask_fri', 'day_mask_sat', 'day_mask_sun',
)

#: 占用资源时间窗的分配状态(canceled / completed 不占用)
ACTIVE_ASSIGNMENT_STATUSES = ('planned', 'confirmed', 'in_progress')


class ResourceMatchingError(ValueError):
    """资源匹配 / 产能校验参数或业务规则冲突。"""

    status_code = 400

    def __init__(self, message: str, code: str = 'RESOURCE_MATCHING_ERROR'):
        super().__init__(message)
        self.code = code


def _fetch_all(conn, sql: str, params=()) -> List[Dict[str, Any]]:
    cursor = conn.execute(sql, params)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def _fetch_one(conn, sql: str, params=()) -> Optional[Dict[str, Any]]:
    rows = _fetch_all(conn, sql, params)
    return rows[0] if rows else None


def _normalize_date(value: Any) -> str:
    if value is None:
        return date.today().isoformat()
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if not text:
        return date.today().isoformat()
    text = text[:10]
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ResourceMatchingError(
            '日期格式非法(需 YYYY-MM-DD): {0!r}'.format(value), 'INVALID_DATE')
    return text


def _normalize_datetime(value: Any, label: str) -> str:
    if isinstance(value, datetime):
        return value.replace(microsecond=0, tzinfo=None).strftime(
            '%Y-%m-%d %H:%M:%S')
    text = str(value or '').strip().replace(' ', 'T')
    if not text:
        raise ResourceMatchingError('{0} 不能为空'.format(label), 'INVALID_WINDOW')
    if text.endswith('Z'):
        text = text[:-1]
    if len(text) > 10 and ('+' in text[10:] or text[10:].count('-') > 2):
        head, tail = text[:10], text[10:]
        for sep in ('+',):
            if sep in tail:
                tail = tail.split(sep)[0]
        text = head + tail
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise ResourceMatchingError(
            '{0} 时间格式非法: {1!r}'.format(label, value), 'INVALID_WINDOW')
    return parsed.replace(microsecond=0, tzinfo=None).strftime(
        '%Y-%m-%d %H:%M:%S')


def _minutes_from_time(value: Any, label: str) -> int:
    text = str(value or '').strip()
    parts = text.split(':')
    if len(parts) < 2:
        raise ResourceMatchingError(
            '{0} 时间格式非法(需 HH:MM): {1!r}'.format(label, value), 'INVALID_TIME')
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
    except ValueError:
        raise ResourceMatchingError(
            '{0} 时间格式非法(需 HH:MM): {1!r}'.format(label, value), 'INVALID_TIME')
    if hours < 0 or hours > 23 or minutes < 0 or minutes > 59:
        raise ResourceMatchingError(
            '{0} 时间越界: {1!r}'.format(label, value), 'INVALID_TIME')
    return hours * 60 + minutes


# ============================================================================
# 日历解析
# ============================================================================

def resolve_resource_calendar(conn, resource_id: int,
                              default_calendar_id: Optional[int] = None,
                              as_of: Any = None) -> Optional[int]:
    """按 FR-005 的唯一优先级解析资源实际使用的日历。

    资源 -> 所属组(priority 升序 / id 升序, 只看生效成员关系) -> 地点 -> 默认。
    返回 None 表示整条链路都没有日历。
    """
    the_date = _normalize_date(as_of)
    _sql, _params = apply_tenant_scope(
        'SELECT id, calendar_id, location_id FROM resources WHERE id = ?',
        (resource_id,), 'resources', data_source=conn)
    resource = _fetch_one(conn, _sql, _params)
    if not resource:
        raise ResourceMatchingError(
            '资源不存在: {0}'.format(resource_id), 'RESOURCE_NOT_FOUND')

    if resource['calendar_id']:
        return resource['calendar_id']

    # [租户模型 P2] join 场景用 m. 前缀消除 tenant_id 列名歧义
    _tc, _tp = tenant_condition('resource_group_members', conn, column_prefix='m.')
    groups = _fetch_all(
        conn,
        """
        SELECT m.group_id, g.calendar_id
        FROM resource_group_members m
        JOIN resource_groups g ON g.id = m.group_id
        WHERE m.resource_id = ?
          AND (m.valid_from IS NULL OR substr(m.valid_from, 1, 10) <= ?)
          AND (m.valid_to IS NULL OR substr(m.valid_to, 1, 10) >= ?)
          AND g.is_active = 1
          AND g.calendar_id IS NOT NULL
          {0}
        ORDER BY COALESCE(m.priority, 999999), m.id
        """.format('AND ' + _tc if _tc else ''),
        tuple([resource_id, the_date, the_date] + list(_tp)))
    if groups:
        return groups[0]['calendar_id']

    if resource['location_id']:
        _sql, _params = apply_tenant_scope(
            'SELECT calendar_id FROM locations WHERE id = ?',
            (resource['location_id'],), 'locations', data_source=conn)
        location = _fetch_one(conn, _sql, _params)
        if location and location['calendar_id']:
            return location['calendar_id']

    return default_calendar_id


# ============================================================================
# 班次展开
# ============================================================================

def shift_windows_for_date(conn, calendar_id: int,
                           the_date: Any = None) -> List[Dict[str, Any]]:
    """展开某日历某天生效的班次窗口。

    只读取本日历挂载的 calendar_shifts, 不递归 parent_calendar_id
    (与 FR-005「不做多日历叠加」一致)。
    """
    date_str = _normalize_date(the_date)
    _sql, _params = apply_tenant_scope(
        'SELECT id, status, {0} FROM calendars WHERE id = ?'.format(
            ', '.join(WEEKDAY_FIELDS)),
        (calendar_id,), 'calendars', data_source=conn)
    calendar = _fetch_one(conn, _sql, _params)
    if not calendar:
        raise ResourceMatchingError(
            '日历不存在: {0}'.format(calendar_id), 'CALENDAR_NOT_FOUND')
    if (calendar.get('status') or 'active') != 'active':
        return []

    _sql, _params = apply_tenant_scope(
        """
        SELECT day_type FROM calendar_days
        WHERE calendar_id = ? AND substr(date, 1, 10) = ?
        """,
        (calendar_id, date_str), 'calendar_days', data_source=conn)
    exception = _fetch_one(conn, _sql, _params)
    day_type = exception['day_type'] if exception else None
    if day_type == 'holiday':
        return []

    weekday = date.fromisoformat(date_str).weekday()
    if day_type == 'workday':
        mask_enabled = True
    else:
        raw_mask = calendar.get(WEEKDAY_FIELDS[weekday])
        mask_enabled = True if raw_mask is None else bool(raw_mask)

    if not mask_enabled:
        return []

    # [租户模型 P2] join 场景用 cs. 前缀消除 tenant_id 列名歧义
    _tc, _tp = tenant_condition('calendar_shifts', conn, column_prefix='cs.')
    rows = _fetch_all(
        conn,
        """
        SELECT cs.id AS calendar_shift_id, cs.seq, cs.capacity_factor,
               s.id AS shift_id, s.code AS shift_code, s.name AS shift_name,
               s.start_time, s.end_time, s.crosses_midnight, s.break_minutes
        FROM calendar_shifts cs
        JOIN shifts s ON s.id = cs.shift_id
        WHERE cs.calendar_id = ?
          AND (cs.valid_from IS NULL OR substr(cs.valid_from, 1, 10) <= ?)
          AND (cs.valid_to IS NULL OR substr(cs.valid_to, 1, 10) >= ?)
          AND s.is_active = 1
          AND (s.valid_from IS NULL OR substr(s.valid_from, 1, 10) <= ?)
          AND (s.valid_to IS NULL OR substr(s.valid_to, 1, 10) >= ?)
          {0}
        ORDER BY cs.seq, cs.id
        """.format('AND ' + _tc if _tc else ''),
        tuple([calendar_id, date_str, date_str, date_str, date_str] + list(_tp)))

    windows: List[Dict[str, Any]] = []
    for row in rows:
        try:
            window = window_from_shift(
                date_str, row['start_time'], row['end_time'],
                break_minutes=int(row['break_minutes'] or 0),
                capacity_factor=(1 if row['capacity_factor'] is None
                                 else row['capacity_factor']))
        except WorkCalendarError as exc:
            raise ResourceMatchingError(str(exc), exc.code)
        windows.append({
            'calendar_shift_id': row['calendar_shift_id'],
            'shift_id': row['shift_id'],
            'shift_code': row['shift_code'],
            'shift_name': row['shift_name'],
            'seq': row['seq'],
            'start_time': row['start_time'],
            'end_time': row['end_time'],
            'crosses_midnight': window.end.date() > window.start.date(),
            'gross_minutes': window.gross_minutes,
            'break_minutes': int(row['break_minutes'] or 0),
            'net_minutes': window.net_minutes,
            'capacity_factor': float(window.capacity_factor),
            'effective_minutes': window.effective_minutes,
            'weekday': weekday,
            'day_type': day_type,
        })
    return windows


# ============================================================================
# 可用性基准窗口 (P3 / FR-015 HR 分支)
# ============================================================================

def _resource_windows(conn, resource_id: int, the_date: Any,
                      default_calendar_id: Optional[int] = None,
                      ) -> List[Dict[str, Any]]:
    """资源当日可用性基准窗口(HR 排班优先, 否则回退资源日历)。

    FR-015 优先级:
      ① 人资源能解析到**在职**员工, 且当日有生效排班 ⇒ 以员工排班窗口为准,
        **不叠加**资源日历(避免双轨重复计数);
      ② 员工当日无排班(空岗/未排班) ⇒ 回退 `resolve_resource_calendar`
        + `shift_windows_for_date`;
      ③ 非人资源 / 未建雇佣关系 ⇒ 回退日历, 与原口径完全一致。
    返回项键与 `shift_windows_for_date` 一致, 可直接供例外求交复用。
    """
    from meta.services.employee_service import (
        employee_shift_windows,
        resolve_resource_employee,
    )

    employee = resolve_resource_employee(conn, resource_id, as_of=the_date)
    if employee:
        windows = employee_shift_windows(conn, employee['id'], the_date)
        if windows:
            return windows

    calendar_id = resolve_resource_calendar(
        conn, resource_id, default_calendar_id, as_of=the_date)
    return shift_windows_for_date(conn, calendar_id, the_date) \
        if calendar_id else []


# ============================================================================
# 可用性例外 (FR-005)
# ============================================================================

#: 例外类型: 可用(仅记录) / 不可用(扣减) / 加班(加成)
AVAILABILITY_TYPES = ('available', 'unavailable', 'overtime')

#: 例外时间兼容 `YYYY-MM-DD HH:MM:SS` 与 ISO `T` 分隔
_AVAILABILITY_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%dT%H:%M:%S')


def _parse_availability_datetime(value: Any, label: str) -> datetime:
    text = str(value or '').strip()
    if not text:
        raise ResourceMatchingError('{0} 不能为空'.format(label), 'INVALID_WINDOW')
    for fmt in _AVAILABILITY_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ResourceMatchingError(
        '{0} 时间格式非法: {1!r}'.format(label, value), 'INVALID_WINDOW')


def _window_bounds(date_str: str, window: Dict[str, Any]):
    """班次窗口的绝对时间边界: 起点 = 日期 + start_time, 终点 = 起点 + gross。"""
    day = date.fromisoformat(date_str)
    start = datetime(day.year, day.month, day.day) + timedelta(
        minutes=_minutes_from_time(window['start_time'], 'start_time'))
    return start, start + timedelta(minutes=int(window['gross_minutes']))


def _overlap_minutes(a_start: datetime, a_end: datetime,
                     b_start: datetime, b_end: datetime) -> float:
    start = max(a_start, b_start)
    end = min(a_end, b_end)
    if end <= start:
        return 0.0
    return (end - start).total_seconds() / 60.0


def _availability_entries(conn, resource_id: int,
                          date_str: str) -> List[Dict[str, Any]]:
    """读取与当天有交集的例外行(resource_availabilities)。"""
    day_start = datetime.strptime(date_str, '%Y-%m-%d')
    day_end = day_start + timedelta(days=1)
    _sql, _params = apply_tenant_scope(
        """
        SELECT id, resource_id, availability_type, start_at, end_at, reason, source
        FROM resource_availabilities
        WHERE resource_id = ?
          AND substr(start_at, 1, 19) < ?
          AND substr(end_at, 1, 19) > ?
        ORDER BY start_at, id
        """,
        (resource_id, day_end.strftime('%Y-%m-%d %H:%M:%S'),
         day_start.strftime('%Y-%m-%d %H:%M:%S')), 'resource_availabilities',
        data_source=conn)
    rows = _fetch_all(conn, _sql, _params)
    entries: List[Dict[str, Any]] = []
    for row in rows:
        start = _parse_availability_datetime(row['start_at'], 'start_at')
        end = _parse_availability_datetime(row['end_at'], 'end_at')
        if end <= start:
            raise ResourceMatchingError(
                '例外结束必须晚于开始: {0} -> {1}'.format(
                    row['start_at'], row['end_at']), 'INVALID_WINDOW')
        entries.append({
            'id': row['id'],
            'availability_type': row['availability_type'],
            'start_at': row['start_at'],
            'end_at': row['end_at'],
            'reason': row['reason'],
            'source': row['source'],
            'start': start,
            'end': end,
        })
    return entries


def _availability_effect(conn, resource_id: int, date_str: str,
                         calendar_id: Optional[int],
                         windows: Optional[List[Dict[str, Any]]] = None
                         ) -> Dict[str, Any]:
    """按绝对时间求交, 汇总当天例外对班次窗口的扣减 / 加成。

    · unavailable: 与窗口的重叠分钟扣减(× 该窗口 capacity_factor);
    · overtime: 窗口内重叠分钟加成(× factor), 窗口外部分也全部计入加班分钟;
    · available: 只记录, 不加成。
    · windows 为空时按日历展开(保持 P2c 旧口径); 传入时按调用方给的基准窗口
      (P3 员工排班分支)求交, 例外规则不变。
    """
    if windows is None:
        windows = shift_windows_for_date(conn, calendar_id, date_str) \
            if calendar_id else []
    entries = _availability_entries(conn, resource_id, date_str)

    bounds = [_window_bounds(date_str, window) for window in windows]
    unavailable_minutes = 0.0
    capacity_minutes = 0.0
    for window, (w_start, w_end) in zip(windows, bounds):
        factor = window['capacity_factor']
        unavailable = 0.0
        overtime = 0.0
        for entry in entries:
            overlap = _overlap_minutes(entry['start'], entry['end'], w_start, w_end)
            if entry['availability_type'] == 'unavailable':
                unavailable += overlap
            elif entry['availability_type'] == 'overtime':
                overtime += overlap
        unavailable_minutes += unavailable
        capacity_minutes += (window['effective_minutes']
                             - unavailable * factor + overtime * factor)

    overtime_minutes = 0.0
    for entry in entries:
        if entry['availability_type'] != 'overtime':
            continue
        # 窗口外部分也算加班: 整段计入(窗口内重叠已在上面的 capacity 里加成)
        overtime_minutes += (entry['end'] - entry['start']).total_seconds() / 60.0

    return {
        'windows': windows,
        'entries': entries,
        'unavailable_minutes': unavailable_minutes,
        'overtime_minutes': overtime_minutes,
        'capacity_minutes': max(0.0, capacity_minutes),
    }


def availability_overrides(conn, resource_id: int,
                           the_date: Any = None) -> Dict[str, Any]:
    """资源当天的可用性例外汇总(纯只读)。

    available_minutes 与 `available_minutes()` 同口径(含 units × util%);
    overtime_minutes 含班次外的加班段。
    """
    date_str = _normalize_date(the_date)
    _sql, _params = apply_tenant_scope(
        'SELECT id, capacity_units, utilization_pct FROM resources WHERE id = ?',
        (resource_id,), 'resources', data_source=conn)
    resource = _fetch_one(conn, _sql, _params)
    if not resource:
        raise ResourceMatchingError(
            '资源不存在: {0}'.format(resource_id), 'RESOURCE_NOT_FOUND')

    calendar_id = resolve_resource_calendar(conn, resource_id, None, as_of=date_str)
    windows = _resource_windows(conn, resource_id, date_str)
    effect = _availability_effect(conn, resource_id, date_str, calendar_id,
                                  windows)
    units = float(resource['capacity_units'] or 1)
    utilization = float(resource['utilization_pct']
                        if resource['utilization_pct'] is not None else 100)
    entries = [
        {key: value for key, value in entry.items() if key not in ('start', 'end')}
        for entry in effect['entries']
    ]
    return {
        'resource_id': resource_id,
        'as_of': date_str,
        'calendar_id': calendar_id,
        'unavailable_minutes': effect['unavailable_minutes'],
        'overtime_minutes': effect['overtime_minutes'],
        'available_minutes': effect['capacity_minutes'] * units * utilization / 100.0,
        'entries': entries,
    }


def available_minutes(conn, resource_id: int, the_date: Any = None,
                      default_calendar_id: Optional[int] = None,
                      calendar_id: Optional[int] = None) -> float:
    """资源当日可用分钟(FR-005 产能公式)。

    = Σ (班次净工时 - 窗口内 unavailable 重叠 × factor
                    + 窗口内 overtime 重叠 × factor)
      × resource.capacity_units × utilization_pct / 100

    显式传入 calendar_id 时跳过优先级解析(用于"临时日历"模拟)。
    None / 无日历且无例外时返回 0.0。
    · P3(FR-015): 人资源有在职员工且当日有排班 ⇒ 排班窗口优先、不叠加日历;
      员工无排班 ⇒ 回退资源日历(原 P2c 口径)。
    """
    the_date = _normalize_date(the_date)
    _sql, _params = apply_tenant_scope(
        'SELECT id, capacity_units, utilization_pct FROM resources WHERE id = ?',
        (resource_id,), 'resources', data_source=conn)
    resource = _fetch_one(conn, _sql, _params)
    if not resource:
        raise ResourceMatchingError(
            '资源不存在: {0}'.format(resource_id), 'RESOURCE_NOT_FOUND')

    if calendar_id is None:
        calendar_id = resolve_resource_calendar(
            conn, resource_id, default_calendar_id, as_of=the_date)
        windows = _resource_windows(conn, resource_id, the_date,
                                    default_calendar_id)
    else:
        windows = shift_windows_for_date(conn, calendar_id, the_date) \
            if calendar_id else []

    effect = _availability_effect(conn, resource_id, the_date, calendar_id,
                                  windows)
    units = float(resource['capacity_units'] or 1)
    utilization = float(resource['utilization_pct']
                        if resource['utilization_pct'] is not None else 100)
    return effect['capacity_minutes'] * units * utilization / 100.0


# ============================================================================
# 多口径产能 (FR-005)
# ============================================================================

#: 按时间计量的产能口径: 有效值由日历开机时长推导; 其余口径按声明值展开
TIME_CAPACITY_CATEGORIES = frozenset({'labor_hours', 'machine_hours'})


def capacity_by_category(conn, resource_id: Optional[int] = None,
                         group_id: Optional[int] = None,
                         the_date: Any = None,
                         default_calendar_id: Optional[int] = None,
                         ) -> Dict[str, Any]:
    """读取资源/组的多口径日产能(resource_capacities)。

    口径:
      · 同一类别多条有效期重叠时, 取 valid_from 最新的有效行(同等取 id 最大);
      · labor_hours / machine_hours 的有效值 = 日历开机时长 × units × util%;
      · tool_count / vehicle_weight / vehicle_volume / facility_capacity
        按声明值 capacity_per_day × units × util%(日历不影响计量单位);
      · 日历: 资源用 FR-005 优先级链路, 组用 resource_group.calendar_id。
    """
    the_date = _normalize_date(the_date)
    if resource_id is None and group_id is None:
        raise ResourceMatchingError(
            'resource_id 与 group_id 至少提供一个', 'INVALID_ARGUMENT')

    if resource_id is not None and group_id is not None:
        scope_sql = '(resource_id = ? OR resource_group_id = ?)'
        scope_params: List[Any] = [resource_id, group_id]
    elif resource_id is not None:
        scope_sql = 'resource_id = ?'
        scope_params = [resource_id]
    else:
        scope_sql = 'resource_group_id = ?'
        scope_params = [group_id]

    _sql, _params = apply_tenant_scope(
        """
        SELECT id, resource_id, resource_group_id, capacity_category,
               capacity_uom_id, capacity_per_day, capacity_units,
               utilization_pct, valid_from, valid_to
        FROM resource_capacities
        WHERE {0}
          AND (valid_from IS NULL OR substr(valid_from, 1, 10) <= ?)
          AND (valid_to IS NULL OR substr(valid_to, 1, 10) >= ?)
        ORDER BY capacity_category ASC,
                 COALESCE(valid_from, '0000-00-00') DESC, id DESC
        """.format(scope_sql),
        tuple(scope_params + [the_date, the_date]), 'resource_capacities',
        data_source=conn)
    rows = _fetch_all(conn, _sql, _params)

    calendar_id: Optional[int] = None
    if resource_id is not None:
        calendar_id = resolve_resource_calendar(
            conn, resource_id, default_calendar_id, as_of=the_date)
        # P3(FR-015): TIME 口径以「员工排班优先 / 回退日历」的实际窗口算开机时长
        windows = _resource_windows(conn, resource_id, the_date,
                                    default_calendar_id)
    else:
        _sql, _params = apply_tenant_scope(
            'SELECT calendar_id FROM resource_groups WHERE id = ?',
            (group_id,), 'resource_groups', data_source=conn)
        group = _fetch_one(conn, _sql, _params)
        calendar_id = group['calendar_id'] if group and group['calendar_id'] \
            else default_calendar_id
        windows = shift_windows_for_date(conn, calendar_id, the_date) \
            if calendar_id else []
    window_minutes = float(sum(w['effective_minutes'] for w in windows))

    categories: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        category = row['capacity_category']
        if category in categories:
            continue
        units = float(row['capacity_units'] or 1)
        utilization = float(row['utilization_pct']
                            if row['utilization_pct'] is not None else 100)
        if category in TIME_CAPACITY_CATEGORIES and window_minutes > 0:
            effective = window_minutes * units * utilization / 100.0
        else:
            effective = float(row['capacity_per_day'] or 0) * units \
                * utilization / 100.0
        categories[category] = {
            'capacity_category': category,
            'scope': 'resource' if row['resource_id'] else 'group',
            'capacity_uom_id': row['capacity_uom_id'],
            'declared_per_day': row['capacity_per_day'],
            'capacity_units': units,
            'utilization_pct': utilization,
            'effective_per_day': effective,
            'valid_from': row['valid_from'],
            'valid_to': row['valid_to'],
        }

    return {
        'resource_id': resource_id,
        'group_id': group_id,
        'as_of': the_date,
        'calendar_id': calendar_id,
        'calendar_minutes': window_minutes,
        'categories': categories,
    }


# ============================================================================
# 技能匹配
# ============================================================================

def match_resources(conn, skill_id: Optional[int] = None,
                    min_level: Optional[int] = None,
                    group_id: Optional[int] = None,
                    as_of: Any = None,
                    resource_kind: Optional[str] = None) -> List[Dict[str, Any]]:
    """按技能 / 最低等级 / 组 / 资源类型筛可用资源。

    · 传 skill_id 时要求存在**当时有效**的能力(valid_to < as_of 视为过期并排除);
    · 结果按能力等级降序, 同级按 code 升序, 保证确定性。
    """
    if min_level is not None and skill_id is None:
        raise ResourceMatchingError(
            'min_level 必须与 skill_id 同时使用', 'INVALID_ARGUMENT')

    as_of_date = _normalize_date(as_of)
    selected = [
        'r.id AS resource_id', 'r.code', 'r.name', 'r.resource_kind',
        'r.capacity_per_day', 'r.capacity_uom_id',
    ]
    joins: List[str] = []
    join_params: List[Any] = []
    where = [
        'r.is_active = 1',
        '(r.valid_from IS NULL OR substr(r.valid_from, 1, 10) <= ?)',
        '(r.valid_to IS NULL OR substr(r.valid_to, 1, 10) >= ?)',
    ]
    where_params: List[Any] = [as_of_date, as_of_date]

    # [租户模型 P2] 资源列表按租户收敛（join 场景用 r. 前缀消歧）
    _tc, _tp = tenant_condition('resources', conn, column_prefix='r.')
    if _tc:
        where.append(_tc)
        where_params.extend(_tp)

    # [方案 A] 技能匹配经适配层按资源 kind 分流：人员类资源读 person_skills，
    # 非人员资源仍读 resource_capabilities（见 skill_holding_adapter）。
    if skill_id is None:
        if group_id is not None:
            where.append(
                'EXISTS (SELECT 1 FROM resource_group_members m '
                'WHERE m.group_id = ? AND m.resource_id = r.id '
                'AND (m.valid_from IS NULL OR substr(m.valid_from, 1, 10) <= ?) '
                'AND (m.valid_to IS NULL OR substr(m.valid_to, 1, 10) >= ?))')
            where_params.extend([group_id, as_of_date, as_of_date])
        if resource_kind:
            where.append('r.resource_kind = ?')
            where_params.append(resource_kind)
        sql = 'SELECT {0} FROM resources r {1} WHERE {2} ORDER BY r.code ASC'.format(
            ', '.join(selected), ' '.join(joins), ' AND '.join(where))
        return _fetch_all(conn, sql, tuple(join_params + where_params))

    if group_id is not None:
        where.append(
            'EXISTS (SELECT 1 FROM resource_group_members m '
            'WHERE m.group_id = ? AND m.resource_id = r.id '
            'AND (m.valid_from IS NULL OR substr(m.valid_from, 1, 10) <= ?) '
            'AND (m.valid_to IS NULL OR substr(m.valid_to, 1, 10) >= ?))')
        where_params.extend([group_id, as_of_date, as_of_date])

    if resource_kind:
        where.append('r.resource_kind = ?')
        where_params.append(resource_kind)

    try:
        resource_columns = {row[1] for row in conn.execute(
            'PRAGMA table_info(resources)')}
    except Exception:  # noqa: BLE001
        resource_columns = set()
    extra_select = [
        ('r.person_ref' if 'person_ref' in resource_columns else 'NULL AS person_ref'),
        ('r.party_id' if 'party_id' in resource_columns else 'NULL AS party_id'),
    ]
    base_select = ', '.join(selected + extra_select)
    sql = 'SELECT {0} FROM resources r {1} WHERE {2} ORDER BY r.code ASC'.format(
        base_select, ' '.join(joins), ' AND '.join(where))
    candidates = _fetch_all(conn, sql, tuple(join_params + where_params))
    if not candidates:
        return []
    from meta.services.skill_holding_adapter import batch_holding_levels
    levels = batch_holding_levels(conn, candidates, skill_id, as_of=as_of_date)
    result: List[Dict[str, Any]] = []
    for row in candidates:
        level = levels.get(int(row['resource_id']))
        if level is None:
            continue
        if min_level is not None and int(level) < int(min_level):
            continue
        item = {key: value for key, value in row.items()
                if key not in ('person_ref', 'party_id')}
        item['level'] = int(level)
        result.append(item)
    result.sort(key=lambda r: (-int(r['level']), str(r.get('code') or '')))
    return result


# ============================================================================
# 分配校验 (FR-008)
# ============================================================================

def _merge_intervals(intervals):
    ordered = sorted(
        (item[0], item[1]) for item in intervals if item[1] > item[0])
    merged = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def _intervals_cover(intervals, start_dt, end_dt) -> bool:
    merged = _merge_intervals(intervals)
    cursor = start_dt
    for start, end in merged:
        if end <= cursor:
            continue
        if start > cursor:
            return False
        if end >= cursor:
            cursor = end
        if cursor >= end_dt:
            return True
    return cursor >= end_dt


def _day_allowed_intervals(conn, resource_id: int, date_str: str):
    windows = _resource_windows(conn, resource_id, date_str)
    entries = _availability_entries(conn, resource_id, date_str)
    intervals = [tuple(_window_bounds(date_str, window))
                 for window in windows]
    for entry in entries:
        if entry['availability_type'] in ('available', 'overtime'):
            intervals.append((entry['start'], entry['end']))
    for entry in entries:
        if entry['availability_type'] != 'unavailable':
            continue
        remaining = []
        for start, end in intervals:
            if entry['end'] <= start or entry['start'] >= end:
                remaining.append((start, end))
                continue
            if start < entry['start']:
                remaining.append((start, entry['start']))
            if entry['end'] < end:
                remaining.append((entry['end'], end))
        intervals = remaining
    return intervals, bool(windows or entries)


def _assert_resource_availability(conn, resource_id: int,
                                  start_text: str, end_text: str) -> None:
    """PE-M7：班次/可用性覆盖约束（无日历且无例外 → 不限制）。"""
    start_dt = _parse_availability_datetime(start_text, 'planned_start')
    end_dt = _parse_availability_datetime(end_text, 'planned_end')
    start_date = start_dt.date()
    end_date = end_dt.date()
    calendar_id = None
    try:
        calendar_id = resolve_resource_calendar(
            conn, resource_id, None, as_of=start_date.isoformat())
    except Exception:  # noqa: BLE001 - 精简夹具 fail-open
        calendar_id = None
    probe = start_date - timedelta(days=1)
    last_probe = end_date
    configured = calendar_id is not None
    intervals = []
    while probe <= last_probe:
        try:
            day_intervals, day_configured = _day_allowed_intervals(
                conn, resource_id, probe.isoformat())
        except Exception:  # noqa: BLE001 - 缺表/缺列 fail-open
            day_intervals, day_configured = [], False
        if day_configured:
            configured = True
        intervals.extend(day_intervals)
        probe += timedelta(days=1)
    if not configured:
        return
    if not _intervals_cover(intervals, start_dt, end_dt):
        raise ResourceMatchingError(
            '资源 {0} 在 {1} ~ {2} 不在可用班次/可用窗口内'.format(
                resource_id, start_text, end_text),
            'ASSIGNMENT_OUTSIDE_AVAILABILITY')


def _assert_equipment_downtime(conn, resource_id: int,
                               start_text: str, end_text: str) -> None:
    """PE-M7：设备停机区间与计划窗口重叠阻断。"""
    if (not table_exists(conn, 'equipment')
            or not table_exists(conn, 'equipment_downtimes')):
        return
    _sql, _params = apply_tenant_scope(
        'SELECT id FROM equipment WHERE resource_id = ?',
        (resource_id,), 'equipment', data_source=conn)
    equipment = _fetch_one(conn, _sql, _params)
    if not equipment:
        return
    _sql, _params = apply_tenant_scope(
        'SELECT id, start_at, end_at FROM equipment_downtimes '
        'WHERE equipment_id = ? '
        'AND substr(start_at, 1, 19) < ? '
        'AND (end_at IS NULL OR end_at = \'\' OR substr(end_at, 1, 19) > ?) '
        'LIMIT 1',
        (equipment['id'], end_text, start_text),
        'equipment_downtimes', data_source=conn)
    try:
        row = _fetch_one(conn, _sql, _params)
    except Exception:  # noqa: BLE001 - 精简夹具缺表 fail-open
        return
    if row:
        raise ResourceMatchingError(
            '设备在 {0} ~ {1} 处于停机区间(downtime id={2})'.format(
                start_text, end_text, row.get('id')),
            'EQUIPMENT_DOWNTIME_CONFLICT')


def validate_assignment(conn, work_order_operation_id: int, resource_id: int,
                        planned_start: Any, planned_end: Any,
                        planned_qty: Optional[float] = None,
                        max_qty: Optional[float] = None,
                        allow_overlap: bool = False,
                        exclude_assignment_id: Optional[int] = None,
                        skill_policy: str = 'warn',
                        enforce_equipment: bool = True,
                        enforce_availability: bool = True,
                        ) -> Dict[str, Any]:
    """校验一次资源分配是否可落库。违规抛 ResourceMatchingError。

    校验顺序: 工序存在 -> 资源存在且启用 -> 时间窗合法 -> 数量
              -> 属工序指定组 -> 同资源时间窗不重叠 -> 技能
              -> 设备校准/寿命 -> 班次/可用性 -> 设备停机。
    工序本身无数字段(work_order_operations 无 qty), 故上限由调用方 max_qty 传入。
    skill_policy: 'warn'（默认，兼容旧调用）| 'block'（生产写入入口阻断）。
    """
    if skill_policy not in ('warn', 'block'):
        raise ResourceMatchingError(
            '未知的 skill_policy: %r' % (skill_policy,), 'INVALID_ARGUMENT')
    _sql, _params = apply_tenant_scope(
        'SELECT * FROM work_order_operations WHERE id = ?',
        (work_order_operation_id,), 'work_order_operations', data_source=conn)
    operation = _fetch_one(conn, _sql, _params)
    if not operation:
        raise ResourceMatchingError(
            '工序不存在: {0}'.format(work_order_operation_id),
            'OPERATION_NOT_FOUND')

    _sql, _params = apply_tenant_scope(
        'SELECT id, is_active, code FROM resources WHERE id = ?',
        (resource_id,), 'resources', data_source=conn)
    resource = _fetch_one(conn, _sql, _params)
    if not resource:
        raise ResourceMatchingError(
            '资源不存在: {0}'.format(resource_id), 'RESOURCE_NOT_FOUND')
    if not resource['is_active']:
        raise ResourceMatchingError(
            '资源已停用: {0}'.format(resource['code']), 'RESOURCE_INACTIVE')

    start_text = _normalize_datetime(planned_start, 'planned_start')
    end_text = _normalize_datetime(planned_end, 'planned_end')
    if start_text >= end_text:
        raise ResourceMatchingError(
            '计划结束必须晚于开始: {0} -> {1}'.format(start_text, end_text),
            'INVALID_WINDOW')

    if planned_qty is not None:
        if planned_qty <= 0:
            raise ResourceMatchingError(
                '计划量必须大于 0: {0}'.format(planned_qty), 'INVALID_QTY')
        if max_qty is not None and planned_qty > max_qty:
            raise ResourceMatchingError(
                '计划量 {0} 超过工序可分配量 {1}'.format(planned_qty, max_qty),
                'QTY_EXCEEDS_OPERATION')

    group_id = operation['resource_group_id']
    if group_id:
        _sql, _params = apply_tenant_scope(
            """
            SELECT 1 AS ok FROM resource_group_members
            WHERE group_id = ? AND resource_id = ?
              AND (valid_from IS NULL OR substr(valid_from, 1, 10) <= ?)
              AND (valid_to IS NULL OR substr(valid_to, 1, 10) >= ?)
            LIMIT 1
            """,
            (group_id, resource_id, start_text[:10], start_text[:10]),
            'resource_group_members', data_source=conn)
        member = _fetch_one(conn, _sql, _params)
        if not member:
            raise ResourceMatchingError(
                '资源 {0} 不属于工序指定的组 {1}'.format(
                    resource['code'], group_id), 'RESOURCE_NOT_IN_GROUP')

    if not allow_overlap:
        overlap_sql = """
            SELECT id, resource_id, planned_start, planned_end,
                   work_order_operation_id
            FROM resource_assignments
            WHERE resource_id = ?
              AND status IN ({0})
              AND planned_start IS NOT NULL AND planned_end IS NOT NULL
              AND substr(planned_start, 1, 19) < ?
              AND substr(planned_end, 1, 19) > ?
        """.format(', '.join("'{0}'".format(s)
                      for s in ACTIVE_ASSIGNMENT_STATUSES))
        overlap_params: List[Any] = [resource_id, end_text, start_text]
        if exclude_assignment_id is not None:
            overlap_sql += ' AND id <> ?'
            overlap_params.append(exclude_assignment_id)
        overlap_sql += ' ORDER BY planned_start, id LIMIT 1'
        overlap_sql, overlap_params = apply_tenant_scope(
            overlap_sql, tuple(overlap_params), 'resource_assignments',
            data_source=conn)
        overlap = _fetch_one(conn, overlap_sql, overlap_params)
        if overlap:
            raise ResourceMatchingError(
                '资源 {0} 在 {1} ~ {2} 已有分配(id={3})'.format(
                    resource['code'], overlap['planned_start'],
                    overlap['planned_end'], overlap['id']),
                'ASSIGNMENT_OVERLAP')

    warnings: List[str] = []
    skill_level = None
    required_min_level = None
    required_skill_id = operation.get('required_skill_id')
    if required_skill_id:
        from meta.services.skill_holding_adapter import get_resource_skill_level
        level = get_resource_skill_level(
            conn, resource_id, required_skill_id,
            as_of=start_text[:10])
        skill_level = level
        def_op_id = operation.get('work_definition_operation_id')
        if def_op_id not in (None, '') and table_exists(
                conn, 'operation_resource_requirements'):
            try:
                _sql, _params = apply_tenant_scope(
                    'SELECT MAX(min_level) AS ml FROM '
                    'operation_resource_requirements '
                    'WHERE operation_id = ? AND required_skill_id = ?',
                    (def_op_id, required_skill_id),
                    'operation_resource_requirements', data_source=conn)
                min_row = _fetch_one(conn, _sql, _params)
                if min_row and min_row.get('ml') not in (None, ''):
                    required_min_level = int(min_row.get('ml'))
            except Exception:  # noqa: BLE001 - 精简夹具 fail-open
                required_min_level = None
        if level is None:
            warnings.append('SKILL_NOT_VERIFIED')
            if skill_policy == 'block':
                raise ResourceMatchingError(
                    '资源 {0} 缺少所需技能 {1} 的有效持有记录'.format(
                        resource['code'], required_skill_id),
                    'SKILL_NOT_VERIFIED')
        elif required_min_level is not None:
            try:
                actual_level = int(float(level))
            except (TypeError, ValueError):
                actual_level = None
            if actual_level is None or actual_level < required_min_level:
                warnings.append('SKILL_BELOW_MIN_LEVEL')
                if skill_policy == 'block':
                    raise ResourceMatchingError(
                        '资源 {0} 技能等级 {1} 低于要求等级 {2}'.format(
                            resource['code'], level, required_min_level),
                        'SKILL_BELOW_MIN_LEVEL')

    if enforce_equipment:
        from meta.core.equipment_state import get_equipment_dispatch_state
        equipment_state = get_equipment_dispatch_state(
            conn, resource_id, as_of=start_text[:10])
        if equipment_state.get('calibration_block'):
            raise ResourceMatchingError(
                '资源 {0} 对应设备校准已过期，不能派工'.format(
                    resource['code']),
                'EQUIPMENT_CALIBRATION_OVERDUE')
        if equipment_state.get('life_block'):
            raise ResourceMatchingError(
                '资源 {0} 对应设备寿命已超限，不能派工'.format(
                    resource['code']),
                'EQUIPMENT_LIFE_EXCEEDED')

    if enforce_availability:
        _assert_resource_availability(
            conn, resource_id, start_text, end_text)
    _assert_equipment_downtime(conn, resource_id, start_text, end_text)

    return {
        'ok': True,
        'operation_id': operation.get('id'),
        'resource_id': resource_id,
        'planned_start': start_text,
        'planned_end': end_text,
        'planned_qty': planned_qty,
        'warnings': warnings,
        'skill_level': skill_level,
        'required_min_level': required_min_level,
    }


def create_validated_assignment(conn, work_order_operation_id: int,
                                resource_id: int, planned_start: Any,
                                planned_end: Any,
                                planned_qty: Optional[float] = None,
                                status: str = 'planned',
                                source: str = 'manual',
                                skill_policy: str = 'block',
                                enforce_equipment: bool = True,
                                enforce_availability: bool = True,
                                ) -> Dict[str, Any]:
    """PE-M6：生产派工写入薄包装 —— 先 validate_assignment 再写分配。

    生产写入入口默认 skill_policy='block'（技能/设备不合规直接阻断）。
    """
    result = validate_assignment(
        conn, work_order_operation_id, resource_id, planned_start,
        planned_end, planned_qty=planned_qty, skill_policy=skill_policy,
        enforce_equipment=enforce_equipment,
        enforce_availability=enforce_availability)
    sql = (
        'INSERT INTO resource_assignments '
        '(work_order_operation_id, resource_id, planned_start, planned_end, '
        'planned_qty, status, source) VALUES (?, ?, ?, ?, ?, ?, ?)')
    params = (
        work_order_operation_id, resource_id, result['planned_start'],
        result['planned_end'], planned_qty, status, source)
    scoped_sql, scoped_params = apply_tenant_scope(
        sql, params, 'resource_assignments', data_source=conn)
    cursor = conn.execute(scoped_sql, scoped_params)
    if hasattr(conn, 'commit'):
        conn.commit()
    result = dict(result)
    result['id'] = getattr(cursor, 'lastrowid', None)
    return result


# ── [EM-P1-2 2026-12-18] resource_assignment BO 写前守卫（只做参数映射） ─────

_ASSIGNMENT_OBJECT = 'resource_assignment'
_ASSIGNMENT_SCHEDULING_FIELDS = (
    'work_order_operation_id', 'resource_id', 'planned_start', 'planned_end',
    'planned_qty',
)


class ResourceAssignmentGuardViolation(FieldPolicyViolationError):
    """BO 写路径守卫异常：保留 ResourceMatchingError.code 错误码。"""

    status_code = 400

    def __init__(self, message: str = '', code: str = 'RESOURCE_MATCHING_ERROR'):
        super().__init__(message, code=code)


class ResourceAssignmentGuardInterceptor(ServiceGuardInterceptor):
    """resource_assignments 写前委托 validate_assignment（优先级 58）。

    唯一校验实现仍是 ``validate_assignment``；本类只做参数映射/调度字段变更短路。
    """

    objects = (_ASSIGNMENT_OBJECT,)
    guard_priority = 58
    error_types = (ResourceMatchingError,)

    def _validation_error(self, error):
        return ResourceAssignmentGuardViolation(
            str(error), code=getattr(error, 'code', 'RESOURCE_MATCHING_ERROR'))

    def _guard(self, context, params, old):
        merged = dict(old or {})
        merged.update(params or {})
        if old and context.action == 'crud_update':
            changed = any(
                (old.get(field) != merged.get(field))
                for field in _ASSIGNMENT_SCHEDULING_FIELDS
            )
            if not changed:
                return
        required = ('work_order_operation_id', 'resource_id',
                    'planned_start', 'planned_end')
        if any(merged.get(field) in (None, '') for field in required):
            return
        exclude_id = None
        if context.action == 'crud_update':
            exclude_id = getattr(context, 'object_id', None)
            if exclude_id in (None, ''):
                exclude_id = (params or {}).get('id') or old.get('id')
        validate_assignment(
            context.data_source,
            merged.get('work_order_operation_id'),
            merged.get('resource_id'),
            merged.get('planned_start'),
            merged.get('planned_end'),
            planned_qty=merged.get('planned_qty'),
            exclude_assignment_id=exclude_id,
            skill_policy='block',
            enforce_equipment=True,
            enforce_availability=True,
        )
