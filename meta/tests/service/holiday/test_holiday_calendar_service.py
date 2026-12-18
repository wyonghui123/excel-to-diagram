# -*- coding: utf-8 -*-
"""[S1] HCM 考勤配置域：holiday_calendar_service 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md K7 / §2.1 / §11 S2
范围:
  · 周掩码派生 workday / holiday
  · 例外日: statutory_holiday / holiday / workday(→makeup_workday)
  · 未知 day_type、日历缺失/非 ACTIVE 一律 fail-closed
  · 倍率优先级: calendar_day.ot_rate > ot_rates[ot_type] > 内置默认
  · 区间工作日统计
"""
import json
import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.services import holiday_calendar_service as svc

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE calendars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    day_mask_mon INTEGER NOT NULL DEFAULT 1,
    day_mask_tue INTEGER NOT NULL DEFAULT 1,
    day_mask_wed INTEGER NOT NULL DEFAULT 1,
    day_mask_thu INTEGER NOT NULL DEFAULT 1,
    day_mask_fri INTEGER NOT NULL DEFAULT 1,
    day_mask_sat INTEGER NOT NULL DEFAULT 0,
    day_mask_sun INTEGER NOT NULL DEFAULT 0,
    status VARCHAR(16) NOT NULL DEFAULT 'active',
    UNIQUE (tenant_id, code)
);

CREATE TABLE calendar_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    calendar_id INTEGER NOT NULL,
    date DATE NOT NULL,
    day_type VARCHAR(32) NOT NULL DEFAULT 'workday',
    ot_rate REAL
);

CREATE TABLE attendance_groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    work_time_system_id INTEGER,
    calendar_id INTEGER
);

CREATE TABLE attendance_work_time_systems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    ot_rates TEXT
);
"""


@pytest.fixture
def conn():
    c = _p2_mem_conn()
    c.executescript(_SCHEMA)
    c.execute("""INSERT INTO calendars (tenant_id, code, name) VALUES (1, 'CN', '中国日历')""")
    c.execute("""INSERT INTO calendars (tenant_id, code, name, status)
                 VALUES (1, 'OLD', '停用日历', 'inactive')""")
    c.execute("""INSERT INTO attendance_groups (tenant_id, code, name, work_time_system_id, calendar_id)
                 VALUES (1, 'G1', '默认组', 1, 1)""")
    c.execute("""INSERT INTO attendance_groups (tenant_id, code, name, work_time_system_id, calendar_id)
                 VALUES (1, 'G2', '无日历组', 1, NULL)""")
    c.execute("""INSERT INTO attendance_work_time_systems (tenant_id, code, name, ot_rates)
                 VALUES (1, 'STD', '标准工时', ?)""",
              (json.dumps({'WEEKDAY': 1.5, 'REST_DAY': 2.5, 'HOLIDAY': 3.0}),))
    c.commit()
    yield c
    c.close()


# ---------------------------------------------------------------------------
# 日类型派生
# ---------------------------------------------------------------------------

def test_week_mask_derives_workday_and_weekend(conn):
    monday = svc.resolve_calendar_day(conn, 1, 1, '2026-12-14')
    assert monday['day_type'] == svc.DAY_TYPE_WORKDAY
    assert monday['is_workday'] is True
    assert monday['source'] == 'WEEK_MASK'
    assert monday['ot_rate'] is None

    saturday = svc.resolve_calendar_day(conn, 1, 1, '2026-12-19')
    assert saturday['day_type'] == svc.DAY_TYPE_HOLIDAY
    assert saturday['is_workday'] is False


def test_statutory_holiday_exception_keeps_type_and_override_rate(conn):
    conn.execute("""INSERT INTO calendar_days (tenant_id, calendar_id, date, day_type, ot_rate)
                    VALUES (1, 1, '2026-12-15', 'statutory_holiday', 3.5)""")
    conn.commit()
    day = svc.resolve_calendar_day(conn, 1, 1, '2026-12-15')
    assert day['day_type'] == svc.DAY_TYPE_STATUTORY_HOLIDAY
    assert day['is_workday'] is False
    assert day['ot_rate'] == 3.5
    assert day['source'] == 'EXCEPTION'


def test_makeup_workday_exception_counts_as_workday(conn):
    conn.execute("""INSERT INTO calendar_days (tenant_id, calendar_id, date, day_type)
                    VALUES (1, 1, '2026-12-20', 'workday')""")
    conn.commit()
    day = svc.resolve_calendar_day(conn, 1, 1, '2026-12-20')
    assert day['day_type'] == svc.DAY_TYPE_MAKEUP_WORKDAY
    assert day['is_workday'] is True
    assert day['source'] == 'EXCEPTION'


def test_unknown_exception_day_type_fails_closed(conn):
    conn.execute("""INSERT INTO calendar_days (tenant_id, calendar_id, date, day_type)
                    VALUES (1, 1, '2026-12-16', 'festival')""")
    conn.commit()
    with pytest.raises(ValueError, match='CALENDAR_MISSING'):
        svc.resolve_calendar_day(conn, 1, 1, '2026-12-16')


def test_missing_and_inactive_calendar_fail_closed(conn):
    with pytest.raises(ValueError, match='CALENDAR_MISSING'):
        svc.resolve_calendar_day(conn, 1, 404, '2026-12-14')
    with pytest.raises(ValueError, match='CALENDAR_MISSING'):
        svc.resolve_calendar_day(conn, 1, 2, '2026-12-14')


def test_group_without_calendar_fails_closed(conn):
    with pytest.raises(ValueError, match='attendance group has no active calendar'):
        svc.resolve_group_day(conn, 1, 2, '2026-12-14')


def test_group_day_type_returns_compat_tuple(conn):
    day_type, ot_rate = svc.resolve_group_day_type(conn, 1, 1, '2026-12-19')
    assert day_type == svc.DAY_TYPE_HOLIDAY
    assert ot_rate is None


# ---------------------------------------------------------------------------
# 倍率
# ---------------------------------------------------------------------------

def test_effective_rate_priority(conn):
    assert svc.resolve_effective_rate(conn, 1, 1, 'REST_DAY') == 2.5
    assert svc.resolve_effective_rate(conn, 1, 1, 'REST_DAY', 3.2) == 3.2
    assert svc.resolve_effective_rate(conn, 1, 1, 'HOLIDAY') == 3.0
    with pytest.raises(ValueError, match='INVALID_OT_TYPE'):
        svc.resolve_effective_rate(conn, 1, 1, 'NIGHT')


def test_group_rate_uses_derived_day_type(conn):
    # 周六 → REST_DAY，命中工时制度 2.5
    assert svc.resolve_group_rate(conn, 1, 1, '2026-12-19') == 2.5
    # 周一 → WEEKDAY，命中工时制度 1.5
    assert svc.resolve_group_rate(conn, 1, 1, '2026-12-14') == 1.5


def test_calendar_override_wins_in_group_rate(conn):
    conn.execute("""INSERT INTO calendar_days (tenant_id, calendar_id, date, day_type, ot_rate)
                    VALUES (1, 1, '2026-12-15', 'statutory_holiday', 3.8)""")
    conn.commit()
    assert svc.resolve_group_rate(conn, 1, 1, '2026-12-15') == 3.8


def test_invalid_ot_rates_json_logs_warning_and_falls_back(conn, caplog):
    """R4：存量脏数据读取侧不静默——回落内置默认但记录 OT_RATES_INVALID。"""
    conn.execute("UPDATE attendance_work_time_systems SET ot_rates='{not json' WHERE id=1")
    conn.commit()
    with caplog.at_level('WARNING', logger='meta.services.holiday_calendar_service'):
        assert svc.resolve_effective_rate(conn, 1, 1, 'REST_DAY') == 2.0
    messages = [r.getMessage() for r in caplog.records]
    assert any('OT_RATES_INVALID' in m and 'system_id=1' in m and 'ot_rates' in m
               for m in messages)


def test_invalid_ot_rate_values_log_warning(conn, caplog):
    """R4：非数值 / 非正数倍率跳过并告警，不静默吞掉。"""
    conn.execute('UPDATE attendance_work_time_systems SET ot_rates=? WHERE id=1',
                 (json.dumps({'WEEKDAY': 'abc', 'REST_DAY': 0, 'HOLIDAY': 3.0}),))
    conn.commit()
    with caplog.at_level('WARNING', logger='meta.services.holiday_calendar_service'):
        assert svc.resolve_effective_rate(conn, 1, 1, 'WEEKDAY') == 1.5
        assert svc.resolve_effective_rate(conn, 1, 1, 'REST_DAY') == 2.0
    messages = [r.getMessage() for r in caplog.records]
    assert any('WEEKDAY' in m and '不是数字' in m for m in messages)
    assert any('REST_DAY' in m and '必须大于 0' in m for m in messages)


# ---------------------------------------------------------------------------
# 区间统计
# ---------------------------------------------------------------------------

def test_list_and_count_workdays(conn):
    conn.execute("""INSERT INTO calendar_days (tenant_id, calendar_id, date, day_type)
                    VALUES (1, 1, '2026-12-16', 'holiday')""")
    conn.commit()
    days = svc.list_workdays(conn, 1, 1, '2026-12-14', '2026-12-20')
    assert days == ['2026-12-14', '2026-12-15', '2026-12-17', '2026-12-18']
    assert svc.count_workdays(conn, 1, 1, '2026-12-14', '2026-12-20') == 4


def test_resolve_range_invalid_dates(conn):
    with pytest.raises(ValueError, match='INVALID_DATE_RANGE'):
        svc.resolve_range(conn, 1, 1, '2026-12-20', '2026-12-14')

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
