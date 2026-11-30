# -*- coding: utf-8 -*-
"""CAP-33 业务日历内核 —— 班次窗口的纯计算与业务分钟推进。

口径（spec §18.7）:
  · 纯计算：本模块不读 DB。窗口由调用方 resolver 提供——
    「员工排班 > 资源日历 > 默认 9:00–18:00」的优先级链刻意留在调用方
    （FR-015 规则），不写死进内核。
  · 时间统一 naive local datetime，不做时区转换。
  · `capacity_factor` 默认 1；非正数抛 `ValueError`（零产能窗口无业务含义）。
  · `break_minutes` 不携带具体时点，推进时按「窗口末段扣除」处理：
    可用区间 = `[start, end - break]`。工单业务日窗口 break=0，口径不变。
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Callable, Iterable, Sequence

_MINUTES_PER_DAY = 24 * 60

#: 业务分钟推进的日循环上限（与工单原 ST_CALENDAR_LOOP 阈值一致）。
MAX_ADVANCE_DAYS = 10000


class WorkCalendarError(ValueError):
    """内核错误；`code` 供调用方映射为各域错误码（口径不变）。"""

    def __init__(self, message: str, code: str = 'INVALID_WINDOW'):
        super().__init__(message)
        self.code = code


def minutes_from_time(value: Any) -> int:
    """把 `'HH:MM[:SS]'` / `time` / `datetime` 规范成当日分钟数。

    格式非法抛 `WorkCalendarError(code='INVALID_TIME')`。
    """
    if isinstance(value, datetime):
        return value.hour * 60 + value.minute
    if isinstance(value, time):
        return value.hour * 60 + value.minute
    text = str(value or '').strip()
    parts = text.split(':')
    if len(parts) < 2:
        raise WorkCalendarError(
            '时间格式非法(需 HH:MM): {0!r}'.format(value), 'INVALID_TIME')
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
    except ValueError:
        raise WorkCalendarError(
            '时间格式非法(需 HH:MM): {0!r}'.format(value), 'INVALID_TIME')
    if hours < 0 or hours > 23 or minutes < 0 or minutes > 59:
        raise WorkCalendarError('时间越界: {0!r}'.format(value), 'INVALID_TIME')
    return hours * 60 + minutes


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


@dataclass(frozen=True)
class Window:
    """一段绝对时间窗口（naive local datetime）。"""

    start: datetime
    end: datetime
    break_minutes: int = 0
    capacity_factor: Decimal = Decimal('1')

    def __post_init__(self) -> None:
        if self.end <= self.start:
            raise WorkCalendarError('窗口结束必须晚于开始: %s -> %s'
                                    % (self.start, self.end), 'INVALID_WINDOW')
        if int(self.break_minutes) < 0:
            raise WorkCalendarError('break_minutes 不能为负: %r'
                                    % (self.break_minutes,), 'INVALID_WINDOW')
        factor = Decimal(str(self.capacity_factor))
        if factor <= 0:
            raise WorkCalendarError('capacity_factor 必须为正数: %r'
                                    % (self.capacity_factor,), 'INVALID_WINDOW')
        # 统一成 Decimal，调用方可直接比较 / 参与计算
        object.__setattr__(self, 'capacity_factor', factor)

    @property
    def gross_minutes(self) -> int:
        """毛工时（含午休等休息段）。"""
        return int((self.end - self.start).total_seconds() // 60)

    @property
    def net_minutes(self) -> int:
        """净工时 = max(0, 毛工时 - 休息分钟)。"""
        return max(0, self.gross_minutes - int(self.break_minutes))

    @property
    def effective_minutes(self) -> float:
        """有效产能分钟 = 净工时 × 产能系数。"""
        return float(self.net_minutes * self.capacity_factor)

    @property
    def usable_end(self) -> datetime:
        """业务分钟推进的可用终点（休息段按窗口末段扣除）。"""
        cut = min(int(self.break_minutes), self.gross_minutes)
        return self.end - timedelta(minutes=cut)


def window_from_shift(day: Any, start_time: Any, end_time: Any, *,
                      break_minutes: int = 0,
                      capacity_factor: Any = 1) -> Window:
    """按「日期 + 班次起止时刻」构造窗口。

    `end_time <= start_time` 视为跨天（与原班次展开口径一致，等值按 24 小时）。
    """
    day_date = _as_date(day)
    start_minutes = minutes_from_time(start_time)
    end_minutes = minutes_from_time(end_time)
    gross = end_minutes - start_minutes
    if gross <= 0:
        gross += _MINUTES_PER_DAY
    start = datetime.combine(day_date, time()) + timedelta(minutes=start_minutes)
    return Window(start=start, end=start + timedelta(minutes=gross),
                  break_minutes=break_minutes,
                  capacity_factor=capacity_factor)


def net_minutes(windows: Iterable[Window]) -> int:
    """多窗口净工时合计。"""
    return sum(window.net_minutes for window in windows)


def advance_business_minutes(start: datetime, minutes: Any,
                             windows_by_day: Callable[[date], Sequence[Window]]
                             ) -> datetime:
    """从 `start` 起按业务日历推进 `minutes` 个业务分钟。

    `windows_by_day(day)` 返回该日生效窗口（空 = 非工作日），由调用方 resolver
    提供（可读 DB），内核只做推进。`minutes <= 0` 原样返回。
    全部日都无窗口时抛 `WorkCalendarError(code='CALENDAR_LOOP')`（由调用方映射
    为各域错误码）。
    """
    remaining = float(minutes)
    cursor = start
    if remaining <= 0:
        return cursor

    guard = 0
    while remaining > 0:
        guard += 1
        if guard > MAX_ADVANCE_DAYS:
            raise WorkCalendarError('业务日历推进超出上限', 'CALENDAR_LOOP')
        day = cursor.date()
        windows = sorted(windows_by_day(day), key=lambda window: window.start)
        for window in windows:
            usable_end = window.usable_end
            if usable_end <= cursor:
                continue
            segment_start = max(window.start, cursor)
            if segment_start >= usable_end:
                continue
            available = (usable_end - segment_start).total_seconds() / 60.0
            if remaining <= available:
                return segment_start + timedelta(minutes=remaining)
            remaining -= available
            cursor = usable_end
        cursor = datetime.combine(day + timedelta(days=1), time())
    return cursor