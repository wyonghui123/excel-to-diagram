# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库建表（复用迁移 DDL）并手写少量数据构造重叠场景。
"""[B1-T1] 员工薪资关系服务：金额口径 / 最低工资告警 / 区间重叠 / 按日解析 / 关闭版本。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §3
  · HOURLY 必填 hourly_rate 且不得填 base_amount；其余频率必填 base_amount
  · 最低工资阈值优先级：城市月最低工资（按工时制度换算小时）> 平台最低小时工资 > 无
  · 生效期重叠 → PAYROLL_PROFILE_AMBIGUOUS；按日解析命中多条同样报歧义
  · 最低工资不足只产出告警码，不阻断落库
"""
import pytest

from meta.migrations import v536__hcm_employee_payroll_profile as v536
from meta.services import payroll_profile_service as svc
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

#: 480 分钟/日 × 21.75 天 ÷ 60 = 174 小时/月；月最低工资 2690 → 约 15.4598 元/小时
SITE = {'min_wage_amount': 2690, 'standard_daily_minutes': 480,
        'month_work_days': 21.75}


@pytest.fixture
def conn():
    connection = _p2_mem_conn()
    connection.execute(v536.TABLE_SQL)
    for sql in v536.INDEX_SQLS:
        connection.execute(sql)
    try:
        yield connection
    finally:
        connection.close()


def _profile(**overrides):
    data = {
        'employee_id': 1,
        'employment_id': None,
        'pay_frequency': 'MONTHLY',
        'currency_id': 1,
        'base_amount': 3000,
        'hourly_rate': None,
        'effective_from': '2026-01-01',
        'effective_to': '2026-06-30',
    }
    data.update(overrides)
    return data


def _status(conn, profile_id):
    return conn.execute(
        'SELECT status, effective_to FROM employee_payroll_profiles WHERE id = ?',
        (profile_id,)).fetchone()


# ----------------------------------------------------------------------
# 金额口径
# ----------------------------------------------------------------------
def test_hourly_必填时薪且禁填金额():
    with pytest.raises(ValueError, match=svc.CODE_RATE_REQUIRED):
        svc.validate_profile({'pay_frequency': 'HOURLY'})
    with pytest.raises(ValueError, match=svc.CODE_AMOUNT_CONFLICT):
        svc.validate_profile({'pay_frequency': 'HOURLY', 'hourly_rate': 20,
                              'base_amount': 3000})
    result = svc.validate_profile({'pay_frequency': 'HOURLY', 'hourly_rate': 20})
    assert result['warning_codes'] == []


@pytest.mark.parametrize('frequency', ['MONTHLY', 'SEMI_MONTHLY', 'WEEKLY'])
def test_非hourly_必填金额(frequency):
    with pytest.raises(ValueError, match=svc.CODE_AMOUNT_REQUIRED):
        svc.validate_profile({'pay_frequency': frequency})


# ----------------------------------------------------------------------
# 最低工资比对（只告警）
# ----------------------------------------------------------------------
def test_月薪低于城市最低工资出告警():
    result = svc.validate_profile(_profile(base_amount=2500), SITE)
    assert result['warning_codes'] == [svc.WARNING_BELOW_MIN_WAGE]
    assert abs(result['min_hourly_wage'] - 2690 / 174.0) < 1e-5
    assert result['effective_hourly_rate'] < result['min_hourly_wage']


def test_月薪达标不告警():
    result = svc.validate_profile(_profile(base_amount=2800), SITE)
    assert result['warning_codes'] == []


def test_时薪低于平台最低小时工资出告警():
    result = svc.validate_profile(
        {'pay_frequency': 'HOURLY', 'hourly_rate': 10}, {'min_hourly_wage': 15})
    assert result['warning_codes'] == [svc.WARNING_BELOW_MIN_WAGE]


def test_无阈值不告警():
    result = svc.validate_profile(_profile(base_amount=1000))
    assert result['warning_codes'] == []
    assert result['min_hourly_wage'] is None
    # 缺月计薪天数 → 无法换算月薪的小时口径
    assert result['effective_hourly_rate'] is None


def test_缺月计薪天数时跳过换算():
    settings = {'min_wage_amount': 2690, 'standard_daily_minutes': 480}
    result = svc.validate_profile(_profile(base_amount=1000), settings)
    assert result['warning_codes'] == []
    assert result['min_hourly_wage'] is None


# ----------------------------------------------------------------------
# 建版本 / 区间重叠
# ----------------------------------------------------------------------
def test_生效区间重叠被拒(conn):
    svc.create_profile(conn, 1, _profile())
    with pytest.raises(ValueError, match=svc.CODE_AMBIGUOUS):
        svc.create_profile(conn, 1, _profile(
            effective_from='2026-06-30', effective_to='2026-12-31'))
    # 闭区间：6-30 已被上一条占用，7-01 起才允许
    created = svc.create_profile(conn, 1, _profile(
        effective_from='2026-07-01', effective_to=None, base_amount=3200))
    assert created['id']


def test_任职级与员工级区间互不干扰(conn):
    svc.create_profile(conn, 1, _profile())
    created = svc.create_profile(conn, 1, _profile(
        employment_id=99, effective_from='2026-02-01', base_amount=5000))
    assert created['id']


def test_建版本带最低工资告警仍落库(conn):
    created = svc.create_profile(conn, 1, _profile(base_amount=2500), SITE)
    assert created['warning_codes'] == [svc.WARNING_BELOW_MIN_WAGE]
    assert _status(conn, created['id']) is not None


# ----------------------------------------------------------------------
# 按日解析
# ----------------------------------------------------------------------
def test_按日解析生效版本(conn):
    first = svc.create_profile(conn, 1, _profile())
    second = svc.create_profile(conn, 1, _profile(
        effective_from='2026-07-01', effective_to=None, base_amount=3200))

    assert svc.resolve_profile(conn, 1, 1, '2026-03-01')['id'] == first['id']
    assert svc.resolve_profile(conn, 1, 1, '2026-06-30')['id'] == first['id']
    assert svc.resolve_profile(conn, 1, 1, '2026-07-01')['id'] == second['id']
    assert svc.resolve_profile(conn, 1, 1, '2025-12-31') is None


def test_解析命中多条报歧义(conn):
    conn.execute(
        'INSERT INTO employee_payroll_profiles '
        '(employee_id, pay_frequency, currency_id, base_amount, effective_from, '
        "status, tenant_id) VALUES (1, 'MONTHLY', 1, 3000, '2026-01-01', 'active', 1)")
    conn.execute(
        'INSERT INTO employee_payroll_profiles '
        '(employee_id, pay_frequency, currency_id, base_amount, effective_from, '
        "status, tenant_id) VALUES (1, 'MONTHLY', 1, 3100, '2026-02-01', 'active', 1)")
    with pytest.raises(ValueError, match=svc.CODE_AMBIGUOUS):
        svc.resolve_profile(conn, 1, 1, '2026-03-01')


def test_跨租户隔离(conn):
    svc.create_profile(conn, 1, _profile())
    created = svc.create_profile(conn, 2, _profile())
    assert created['id']
    assert svc.resolve_profile(conn, 1, 1, '2026-03-01') is not None
    assert svc.resolve_profile(conn, 2, 1, '2026-03-01')['id'] == created['id']


# ----------------------------------------------------------------------
# 关闭版本
# ----------------------------------------------------------------------
def test_关闭版本写生效止与inactive(conn):
    created = svc.create_profile(conn, 1, _profile(effective_to=None))
    result = svc.close_profile(conn, 1, created['id'], '2026-03-31')
    assert result == {'id': created['id'], 'status': 'inactive',
                      'effective_to': '2026-03-31', 'changed': True}
    status, effective_to = _status(conn, created['id'])
    assert status == 'inactive'
    assert effective_to == '2026-03-31'
    assert svc.resolve_profile(conn, 1, 1, '2026-04-01') is None

    again = svc.close_profile(conn, 1, created['id'], '2026-04-15')
    assert again['changed'] is False
    assert _status(conn, created['id']) == ('inactive', '2026-03-31')


def test_关闭不存在的版本报not_found(conn):
    with pytest.raises(ValueError, match=svc.CODE_NOT_FOUND):
        svc.close_profile(conn, 1, 9999)

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
