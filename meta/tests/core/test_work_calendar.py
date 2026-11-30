# -*- coding: utf-8 -*-
"""CAP-33 业务日历内核测试（U-H2）。

口径：窗口展开 / 净工时 / 业务分钟推进三段纯计算；跨天、午休、
非工作日跳过与推进上限逐条覆盖。
"""

from datetime import date, datetime, time
from decimal import Decimal

import pytest

pytestmark = pytest.mark.unit

from meta.core.work_calendar import (
    Window,
    WorkCalendarError,
    advance_business_minutes,
    minutes_from_time,
    net_minutes,
    window_from_shift,
)


def _dt(text):
    return datetime.strptime(text, '%Y-%m-%d %H:%M:%S')


# ---------------- minutes_from_time ----------------

def test_minutes_from_time_accepts_text_time_and_datetime():
    assert minutes_from_time('09:30') == 570
    assert minutes_from_time('09:30:45') == 570
    assert minutes_from_time(time(18, 5)) == 1085
    assert minutes_from_time(datetime(2026, 11, 2, 8, 15)) == 495


def test_minutes_from_time_rejects_bad_input():
    with pytest.raises(WorkCalendarError) as caught:
        minutes_from_time('9点')
    assert caught.value.code == 'INVALID_TIME'
    with pytest.raises(WorkCalendarError) as caught:
        minutes_from_time('24:00')
    assert caught.value.code == 'INVALID_TIME'


# ---------------- window_from_shift ----------------

def test_window_from_shift_normal_day():
    window = window_from_shift('2026-11-02', '09:00', '18:00',
                               break_minutes=60)
    assert window.start == _dt('2026-11-02 09:00:00')
    assert window.end == _dt('2026-11-02 18:00:00')
    assert window.gross_minutes == 540
    assert window.net_minutes == 480
    assert window.effective_minutes == 480.0
    assert window.capacity_factor == Decimal('1')
    assert window.usable_end == _dt('2026-11-02 17:00:00')


def test_window_from_shift_crosses_midnight():
    window = window_from_shift('2026-11-02', '22:00', '02:00')
    assert window.end == _dt('2026-11-03 02:00:00')
    assert window.end.date() > window.start.date()
    assert window.gross_minutes == 240


def test_window_from_shift_equal_times_mean_full_day():
    window = window_from_shift(date(2026, 11, 2), '08:00', '08:00')
    assert window.gross_minutes == 24 * 60


def test_window_capacity_factor_scales_effective_only():
    window = window_from_shift('2026-11-02', '09:00', '17:00',
                               capacity_factor=0.5)
    assert window.net_minutes == 480
    assert window.effective_minutes == 240.0


def test_window_rejects_non_positive_capacity_factor():
    with pytest.raises(WorkCalendarError) as caught:
        Window(start=_dt('2026-11-02 09:00:00'),
               end=_dt('2026-11-02 10:00:00'), capacity_factor=0)
    assert caught.value.code == 'INVALID_WINDOW'


def test_window_rejects_negative_break_and_reversed_range():
    with pytest.raises(WorkCalendarError):
        Window(start=_dt('2026-11-02 09:00:00'),
               end=_dt('2026-11-02 10:00:00'), break_minutes=-1)
    with pytest.raises(WorkCalendarError):
        Window(start=_dt('2026-11-02 10:00:00'),
               end=_dt('2026-11-02 09:00:00'))


def test_net_minutes_sums_windows():
    windows = [
        window_from_shift('2026-11-02', '09:00', '12:00'),
        window_from_shift('2026-11-02', '13:00', '18:00', break_minutes=30),
    ]
    assert net_minutes(windows) == 180 + 270


# ---------------- advance_business_minutes ----------------

def _business_day(day, weekday_only=True):
    """默认口径：周一~周五 09:00-17:00，周末无窗口。"""
    if weekday_only and day.weekday() >= 5:
        return []
    return [window_from_shift(day, '09:00', '17:00')]


def test_advance_within_single_window():
    due = advance_business_minutes(
        _dt('2026-11-02 09:00:00'), 120, _business_day)
    assert due == _dt('2026-11-02 11:00:00')


def test_advance_starts_after_window_end_moves_to_next_day():
    due = advance_business_minutes(
        _dt('2026-11-02 17:30:00'), 60, _business_day)
    assert due == _dt('2026-11-03 10:00:00')


def test_advance_skips_weekend():
    # 2026-10-30 是周五，+120 越过周末落到周一
    due = advance_business_minutes(
        _dt('2026-10-30 16:00:00'), 120, _business_day)
    assert due == _dt('2026-11-02 10:00:00')


def test_advance_respects_break_minutes():
    def windows(day):
        return [window_from_shift(day, '09:00', '18:00', break_minutes=60)]

    # 可用区间 [09:00, 17:00]：16:00 起 120 分钟 → 次日 10:00
    due = advance_business_minutes(_dt('2026-11-02 16:00:00'), 120, windows)
    assert due == _dt('2026-11-03 10:00:00')


def test_advance_across_multiple_windows_same_day():
    def windows(day):
        return [window_from_shift(day, '09:00', '12:00'),
                window_from_shift(day, '13:00', '18:00')]

    due = advance_business_minutes(_dt('2026-11-02 11:00:00'), 180, windows)
    assert due == _dt('2026-11-02 15:00:00')


def test_advance_non_positive_minutes_returns_start():
    start = _dt('2026-11-02 09:00:00')
    assert advance_business_minutes(start, 0, _business_day) == start
    assert advance_business_minutes(start, -5, _business_day) == start


def test_advance_raises_when_calendar_never_opens():
    with pytest.raises(WorkCalendarError) as caught:
        advance_business_minutes(
            _dt('2026-11-02 09:00:00'), 60, lambda day: [])
    assert caught.value.code == 'CALENDAR_LOOP'