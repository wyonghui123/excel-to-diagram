# -*- coding: utf-8 -*-
"""[P0-1] HCM 应计作业：absence_accrual_service 单元测试。

依据: docs/specs/spec-hcm-attendance-leave-2026-12-10.md §2.4 / §2.5 / R-LEV-3/4/5
范围:
  · 固定额度按月发放 + 同周期幂等（不重复发 GRANT）
  · 工龄分档（TENURE_BAND）取档
  · 按服务天数折算（BY_SERVICE_DAYS）
  · 年度上限 / 账户上限裁剪
  · 年度结转：先到期后授予、结转上限、重复执行幂等
  · 到期作业：按 expire_date 追加 EXPIRE 且可重复执行收敛
  · 未支持基数（SERVICE_DAYS / ATTENDANCE）跳过
"""
import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit


_SCHEMA = """
CREATE TABLE absence_types (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(128) NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY'
);

CREATE TABLE absence_accrual_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(128) NOT NULL DEFAULT '规则',
    frequency VARCHAR(16) NOT NULL DEFAULT 'MONTHLY',
    amount REAL NOT NULL DEFAULT 0,
    basis VARCHAR(16) NOT NULL DEFAULT 'FIXED',
    tenure_bands TEXT,
    proration VARCHAR(16) NOT NULL DEFAULT 'NONE',
    max_per_year REAL,
    tenure_source VARCHAR(16) NOT NULL DEFAULT 'SENIORITY',
    rounding VARCHAR(16) NOT NULL DEFAULT 'NONE',
    effective_from DATE,
    effective_to DATE
);

CREATE TABLE absence_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL DEFAULT '计划',
    absence_type_id INTEGER NOT NULL,
    accrual_rule_id INTEGER,
    ceiling REAL,
    carryover_limit REAL,
    carryover_expire_month INTEGER,
    negative_limit REAL NOT NULL DEFAULT 0,
    eligibility_scope TEXT,
    eligibility_profile_id INTEGER,
    effective_from DATE,
    effective_to DATE
);

CREATE TABLE absence_eligibility_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    code VARCHAR(40) NOT NULL,
    name VARCHAR(128) NOT NULL,
    org_id INTEGER,
    min_service_days INTEGER,
    max_service_days INTEGER,
    min_weekly_hours REAL,
    max_weekly_hours REAL,
    gender_limit VARCHAR(16) NOT NULL DEFAULT 'ANY',
    effective_from DATE,
    effective_to DATE,
    status VARCHAR(16) NOT NULL DEFAULT 'active'
);

CREATE TABLE absence_ledgers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    employee_id INTEGER NOT NULL,
    plan_id INTEGER NOT NULL,
    event_type VARCHAR(24) NOT NULL,
    quantity REAL NOT NULL,
    unit VARCHAR(16) NOT NULL DEFAULT 'DAY',
    effective_date DATE,
    expire_date DATE,
    source_type VARCHAR(24) NOT NULL DEFAULT 'MANUAL',
    source_id INTEGER NOT NULL DEFAULT 0,
    batch_id INTEGER NOT NULL DEFAULT 0,
    remark VARCHAR(256),
    org_id INTEGER
);

CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(128) NOT NULL DEFAULT '员工',
    hire_date DATE,
    work_start_date DATE,
    termination_date DATE,
    org_id INTEGER
);
"""

T = 1
E = 100


@pytest.fixture
def conn():
    c = _tds.new_compat_conn()
    c.executescript(_SCHEMA)
    c.execute("INSERT INTO absence_types (tenant_id, name, unit) VALUES (1, '年假', 'DAY')")
    c.execute(
        "INSERT INTO employees (id, tenant_id, hire_date) VALUES (100, 1, '2020-01-01')")
    c.commit()
    yield c
    c.close()


def _add_rule(conn, **kwargs):
    fields = {
        'frequency': 'MONTHLY', 'amount': 1.5, 'basis': 'FIXED',
        'proration': 'NONE', 'max_per_year': None, 'tenure_bands': None,
        'tenure_source': 'SENIORITY', 'rounding': 'NONE',
    }
    fields.update(kwargs)
    cur = conn.execute(
        'INSERT INTO absence_accrual_rules '
        '(tenant_id, frequency, amount, basis, tenure_bands, proration, max_per_year, '
        ' tenure_source, rounding) '
        'VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)',
        (fields['frequency'], fields['amount'], fields['basis'],
         fields['tenure_bands'], fields['proration'], fields['max_per_year'],
         fields['tenure_source'], fields['rounding']))
    return cur.lastrowid


def _add_plan(conn, rule_id, **kwargs):
    fields = {
        'ceiling': None, 'carryover_limit': None, 'carryover_expire_month': None,
        'negative_limit': 0, 'eligibility_scope': None,
        'eligibility_profile_id': None,
    }
    fields.update(kwargs)
    cur = conn.execute(
        'INSERT INTO absence_plans '
        '(tenant_id, code, absence_type_id, accrual_rule_id, ceiling, carryover_limit, '
        ' carryover_expire_month, negative_limit, eligibility_scope, eligibility_profile_id) '
        'VALUES (1, ?, 1, ?, ?, ?, ?, ?, ?, ?)',
        ('PLAN-{0}'.format(rule_id), rule_id, fields['ceiling'],
         fields['carryover_limit'], fields['carryover_expire_month'],
         fields['negative_limit'], fields['eligibility_scope'],
         fields['eligibility_profile_id']))
    return cur.lastrowid


def _add_profile(conn, **kwargs):
    fields = {
        'code': 'PROF-1', 'name': '资格条件', 'min_service_days': None,
        'max_service_days': None, 'min_weekly_hours': None,
        'max_weekly_hours': None, 'status': 'active',
    }
    fields.update(kwargs)
    cur = conn.execute(
        'INSERT INTO absence_eligibility_profiles '
        '(tenant_id, code, name, min_service_days, max_service_days, '
        ' min_weekly_hours, max_weekly_hours, status) '
        'VALUES (1, ?, ?, ?, ?, ?, ?, ?)',
        (fields['code'], fields['name'], fields['min_service_days'],
         fields['max_service_days'], fields['min_weekly_hours'],
         fields['max_weekly_hours'], fields['status']))
    return cur.lastrowid


def _ledger_rows(conn, event_type=None):
    sql = 'SELECT event_type, quantity, effective_date, expire_date, remark FROM absence_ledgers'
    params = []
    if event_type:
        sql += ' WHERE event_type=?'
        params.append(event_type)
    return conn.execute(sql + ' ORDER BY id', params).fetchall()


from meta.services import absence_accrual_service as svc  # noqa: E402
from meta.services.absence_calc_service import open_batches, read_balance  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


# ---------------------------------------------------------------------------
# 1) 固定额度 + 幂等
# ---------------------------------------------------------------------------

def test_fixed_monthly_grant(conn):
    rule_id = _add_rule(conn, amount=1.5)
    plan_id = _add_plan(conn, rule_id)

    result = svc.run_accrual(conn, T, as_of_date='2026-03-15')

    assert result['granted_count'] == 1
    assert result['granted'][0]['quantity'] == 1.5
    assert read_balance(conn, T, E, plan_id) == 1.5
    row = _ledger_rows(conn)[0]
    assert row[0] == 'GRANT'
    assert row[2] == '2026-03-01'
    assert row[4] == 'accrual:{0}:{1}:2026-03-01'.format(rule_id, plan_id)


def test_fixed_monthly_is_idempotent(conn):
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id)

    first = svc.run_accrual(conn, T, as_of_date='2026-03-15')
    second = svc.run_accrual(conn, T, as_of_date='2026-03-20')

    assert first['granted_count'] == 1
    assert second['granted_count'] == 0
    assert second['skipped'][0]['reason'] == 'ALREADY_GRANTED'
    assert len(_ledger_rows(conn, 'GRANT')) == 1
    assert read_balance(conn, T, E, plan_id) == 1.5


# ---------------------------------------------------------------------------
# 2) 工龄分档 / 折算
# ---------------------------------------------------------------------------

def test_tenure_band_picks_matched_band(conn):
    rule_id = _add_rule(
        conn, basis='TENURE_BAND', amount=5,
        tenure_bands='[{"min_years": 0, "amount": 5}, {"min_years": 5, "amount": 10}]')
    plan_id = _add_plan(conn, rule_id)

    svc.run_accrual(conn, T, as_of_date='2026-03-15')

    # 2020-01-01 入职 → 2026-03 工龄 6 年 → 命中 10
    assert read_balance(conn, T, E, plan_id) == 10.0


def test_proration_by_service_days(conn):
    conn.execute("UPDATE employees SET hire_date='2026-03-16' WHERE id=?", (E,))
    rule_id = _add_rule(conn, amount=10, proration='BY_SERVICE_DAYS')
    plan_id = _add_plan(conn, rule_id)

    svc.run_accrual(conn, T, as_of_date='2026-03-20')

    # 按周期内任职天数折算：3/16-3/31 共 16 天 / 3 月 31 天
    assert read_balance(conn, T, E, plan_id) == round(10 * 16 / 31, 4)


def test_unsupported_basis_skipped(conn):
    for basis in ('SERVICE_DAYS', 'ATTENDANCE'):
        rule_id = _add_rule(conn, basis=basis)
        _add_plan(conn, rule_id)

    result = svc.run_accrual(conn, T, as_of_date='2026-03-15')

    assert result['granted_count'] == 0
    assert {item['reason'] for item in result['skipped']} == {'UNSUPPORTED_BASIS'}
    # spec L255 只枚举、未定义算法：回报 rule_id + basis，供动作层提示口径待定
    assert {item['basis'] for item in result['unsupported']} == {
        'SERVICE_DAYS', 'ATTENDANCE'}
    assert all(item['rule_id'] for item in result['unsupported'])
    assert _ledger_rows(conn) == []


# ---------------------------------------------------------------------------
# 2.1) 工龄口径（H12）与取整口径（H13）
# ---------------------------------------------------------------------------

_BANDS_8 = '[{"min_years": 0, "amount": 5}, {"min_years": 8, "amount": 10}]'


def test_tenure_source_work_years_uses_work_start_date(conn):
    """法定年假按工龄（work_start_date）：11 年 → 高档；司龄仅 6 年 → 低档。"""
    conn.execute(
        "UPDATE employees SET hire_date='2020-01-01', work_start_date='2015-01-01' "
        'WHERE id=?', (E,))
    plan_work = _add_plan(conn, _add_rule(
        conn, basis='TENURE_BAND', amount=5, tenure_bands=_BANDS_8,
        tenure_source='WORK_YEARS'))
    plan_senior = _add_plan(conn, _add_rule(
        conn, basis='TENURE_BAND', amount=5, tenure_bands=_BANDS_8,
        tenure_source='SENIORITY'))

    svc.run_accrual(conn, T, as_of_date='2026-03-15')

    assert read_balance(conn, T, E, plan_work) == 10.0
    assert read_balance(conn, T, E, plan_senior) == 5.0


def test_tenure_anchor_falls_back_to_hire_date(conn):
    """WORK_YEARS 缺 work_start_date 时回退入职日期，不臆造。"""
    from datetime import date
    employee = {'hire_date': date(2020, 1, 1), 'work_start_date': None}
    assert svc._tenure_anchor(employee, 'WORK_YEARS') == date(2020, 1, 1)
    assert svc._tenure_anchor(
        dict(employee, work_start_date=date(2015, 1, 1)), 'WORK_YEARS') == date(2015, 1, 1)
    assert svc._tenure_anchor(
        dict(employee, work_start_date=date(2015, 1, 1)), 'SENIORITY') == date(2020, 1, 1)


def test_rounding_applied_after_proration(conn):
    """取整在折算后：20 × 3/31 = 1.9355 → 半天 1.5 / 整天 1.0 / 不取整原值。"""
    conn.execute("UPDATE employees SET hire_date='2026-03-29' WHERE id=?", (E,))
    plan_none = _add_plan(conn, _add_rule(
        conn, amount=20, proration='BY_SERVICE_DAYS', rounding='NONE'))
    plan_half = _add_plan(conn, _add_rule(
        conn, amount=20, proration='BY_SERVICE_DAYS', rounding='HALF_DAY'))
    plan_full = _add_plan(conn, _add_rule(
        conn, amount=20, proration='BY_SERVICE_DAYS', rounding='FULL_DAY'))

    svc.run_accrual(conn, T, as_of_date='2026-03-30')

    assert read_balance(conn, T, E, plan_none) == round(20 * 3 / 31, 4)
    assert read_balance(conn, T, E, plan_half) == 1.5
    assert read_balance(conn, T, E, plan_full) == 1.0


def test_rounding_full_day_to_zero_is_skipped(conn):
    """不足一天按整天取整归零：10 × 2/31 = 0.645 → 0，不写台账。"""
    conn.execute("UPDATE employees SET hire_date='2026-03-30' WHERE id=?", (E,))
    rule_id = _add_rule(conn, amount=10, proration='BY_SERVICE_DAYS', rounding='FULL_DAY')
    _add_plan(conn, rule_id)

    result = svc.run_accrual(conn, T, as_of_date='2026-03-30')

    assert result['granted_count'] == 0
    assert result['skipped'][0]['reason'] == 'ZERO_AMOUNT'
    assert _ledger_rows(conn) == []


# ---------------------------------------------------------------------------
# 3) 年度上限 / 账户上限
# ---------------------------------------------------------------------------

def test_max_per_year_trims_remaining_headroom(conn):
    rule_id = _add_rule(conn, amount=6, max_per_year=10)
    plan_id = _add_plan(conn, rule_id)

    first = svc.run_accrual(conn, T, as_of_date='2026-03-15')
    second = svc.run_accrual(conn, T, as_of_date='2026-04-15')
    third = svc.run_accrual(conn, T, as_of_date='2026-05-15')

    assert first['granted'][0]['quantity'] == 6.0
    assert second['granted'][0]['quantity'] == 4.0
    assert third['skipped'][0]['reason'] == 'YEARLY_CAP_REACHED'
    assert read_balance(conn, T, E, plan_id) == 10.0


def test_plan_ceiling_trims_grant(conn):
    rule_id = _add_rule(conn, amount=5)
    plan_id = _add_plan(conn, rule_id, ceiling=2)

    first = svc.run_accrual(conn, T, as_of_date='2026-03-15')
    second = svc.run_accrual(conn, T, as_of_date='2026-04-15')

    assert first['granted'][0]['quantity'] == 2.0
    assert second['skipped'][0]['reason'] == 'BALANCE_CEILING_REACHED'
    assert read_balance(conn, T, E, plan_id) == 2.0


# ---------------------------------------------------------------------------
# 4) 年度结转
# ---------------------------------------------------------------------------

def _seed_prior_year_grant(conn, plan_id, quantity=10, day='2025-06-01'):
    cur = conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, source_type, source_id) '
        "VALUES (1, ?, ?, 'GRANT', ?, 'DAY', ?, 'MANUAL', 0)",
        (E, plan_id, quantity, day))
    ledger_id = cur.lastrowid
    # H11：授予行即批号（batch_id = 自身 id），余额/到期作业据此逐批核销
    conn.execute('UPDATE absence_ledgers SET batch_id=id WHERE id=?', (ledger_id,))
    conn.commit()
    return ledger_id


def test_carryover_limits_and_sets_expire_date(conn):
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_limit=3, carryover_expire_month=3)
    _seed_prior_year_grant(conn, plan_id, quantity=10)

    result = svc.apply_carryover(conn, T, year=2026)

    assert result['carried_count'] == 1
    assert result['carried'][0]['quantity'] == 3.0
    rows = _ledger_rows(conn)
    expire = [r for r in rows if r[0] == 'EXPIRE']
    grant = [r for r in rows if r[0] == 'GRANT' and r[2] == '2026-01-01']
    assert expire and expire[0][1] == 10.0
    assert grant and grant[0][3] == '2026-03-31'
    # 上年余额整笔到期 + 结转 3 → 余额 3
    assert read_balance(conn, T, E, plan_id) == 3.0


def test_carryover_is_idempotent(conn):
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_limit=3, carryover_expire_month=3)
    _seed_prior_year_grant(conn, plan_id, quantity=10)

    svc.apply_carryover(conn, T, year=2026)
    again = svc.apply_carryover(conn, T, year=2026)

    assert again['carried_count'] == 0
    assert again['skipped'][0]['reason'] == 'ALREADY_CARRIED'
    assert read_balance(conn, T, E, plan_id) == 3.0


def test_carryover_without_positive_balance(conn):
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_limit=3)
    # 上年余额净额为 0（发放后被用完，USE 指向该授予批次）
    grant_id = _seed_prior_year_grant(conn, plan_id, quantity=2)
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, source_type, source_id, batch_id) '
        "VALUES (1, ?, ?, 'USE', 2, 'DAY', '2025-07-01', 'REQUEST', 1, ?)",
        (E, plan_id, grant_id))
    conn.commit()

    result = svc.apply_carryover(conn, T, year=2026)

    assert result['carried_count'] == 0
    assert result['skipped'][0]['reason'] == 'NO_POSITIVE_BALANCE'


# ---------------------------------------------------------------------------
# 5) 到期
# ---------------------------------------------------------------------------

def _seed_carryover_grant(conn, plan_id, quantity=3, expire_date='2026-03-31'):
    cur = conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, expire_date, source_type, source_id, remark) '
        "VALUES (1, ?, ?, 'GRANT', ?, 'DAY', '2026-01-01', ?, 'ACCRUAL_JOB', 0, ?)",
        (E, plan_id, quantity, expire_date,
         'carryover:{0}:{1}:2026'.format(plan_id, E)))
    ledger_id = cur.lastrowid
    conn.execute('UPDATE absence_ledgers SET batch_id=id WHERE id=?', (ledger_id,))
    conn.commit()
    return ledger_id


def test_expire_ledger_writes_expire_and_converges(conn):
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_expire_month=3)
    _seed_carryover_grant(conn, plan_id, quantity=3)

    first = svc.expire_ledger(conn, T, as_of_date='2026-04-01')
    second = svc.expire_ledger(conn, T, as_of_date='2026-04-02')

    assert first['expired_count'] == 1
    assert first['expired'][0]['quantity'] == 3.0
    assert second['expired_count'] == 0
    assert read_balance(conn, T, E, plan_id) == 0.0


def test_expire_ledger_skips_unexpired_grants(conn):
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_expire_month=3)
    _seed_carryover_grant(conn, plan_id, quantity=3, expire_date='2026-12-31')

    result = svc.expire_ledger(conn, T, as_of_date='2026-04-01')

    assert result['expired_count'] == 0
    assert read_balance(conn, T, E, plan_id) == 3.0


# ---------------------------------------------------------------------------
# 6) 批号（H11）：结转/到期按批核销，互不挪用
# ---------------------------------------------------------------------------

def test_carryover_expires_each_batch_by_remaining(conn):
    """上年两批：A 5 用了 2、B 3 未动 → 逐批 EXPIRE 3/3，再结转 6。"""
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_limit=100)
    batch_a = _seed_prior_year_grant(conn, plan_id, quantity=5, day='2025-02-01')
    batch_b = _seed_prior_year_grant(conn, plan_id, quantity=3, day='2025-08-01')
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, source_type, source_id, batch_id) '
        "VALUES (1, ?, ?, 'USE', 2, 'DAY', '2025-03-01', 'REQUEST', 1, ?)",
        (E, plan_id, batch_a))
    conn.commit()

    result = svc.apply_carryover(conn, T, year=2026)

    expire_rows = conn.execute(
        'SELECT batch_id, quantity FROM absence_ledgers '
        "WHERE event_type='EXPIRE' AND source_type='ACCRUAL_JOB' ORDER BY id"
    ).fetchall()
    assert expire_rows == [(batch_a, 3.0), (batch_b, 3.0)]
    assert result['carried'][0]['quantity'] == 6.0
    assert read_balance(conn, T, E, plan_id) == 6.0

    again = svc.apply_carryover(conn, T, year=2026)
    assert again['carried_count'] == 0
    assert again['skipped'][0]['reason'] == 'ALREADY_CARRIED'


def test_expire_ledger_uses_batch_remaining(conn):
    """到期只核销该批剩余：授予 3、已用 1 → 到期 2，不跨批挪用余额。"""
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_expire_month=3)
    batch_id = _seed_carryover_grant(conn, plan_id, quantity=3)
    # 另一批未到期余额，不得被本批到期挪用
    other = _seed_carryover_grant(conn, plan_id, quantity=4, expire_date='2026-12-31')
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, source_type, source_id, batch_id) '
        "VALUES (1, ?, ?, 'USE', 1, 'DAY', '2026-02-01', 'REQUEST', 1, ?)",
        (E, plan_id, batch_id))
    conn.commit()

    result = svc.expire_ledger(conn, T, as_of_date='2026-04-01')

    assert result['expired_count'] == 1
    assert result['expired'][0]['batch_id'] == batch_id
    assert result['expired'][0]['quantity'] == 2.0
    assert read_balance(conn, T, E, plan_id) == 4.0
    assert open_batches(conn, T, E, plan_id, '2026-04-01') == [(other, 4.0)]


# ---------------------------------------------------------------------------
# 7) P1 T07：资格条件（profile）过滤
# ---------------------------------------------------------------------------

def test_accrual_profile_eligible_grants(conn):
    rule_id = _add_rule(conn, amount=2.0)
    profile_id = _add_profile(conn, min_service_days=30)
    plan_id = _add_plan(conn, rule_id, eligibility_profile_id=profile_id)

    result = svc.run_accrual(conn, T, as_of_date='2026-03-15')

    assert result['granted_count'] == 1
    assert result['granted'][0]['plan_id'] == plan_id
    assert read_balance(conn, T, E, plan_id) == 2.0


def test_accrual_profile_ineligible_skips(conn):
    rule_id = _add_rule(conn, amount=2.0)
    profile_id = _add_profile(conn, min_service_days=9999)
    _add_plan(conn, rule_id, eligibility_profile_id=profile_id)

    result = svc.run_accrual(conn, T, as_of_date='2026-03-15')

    assert result['granted_count'] == 0
    out = [s for s in result['skipped'] if s.get('reason') == 'OUT_OF_SCOPE']
    assert out and out[0]['eligibility_reasons'] == ['SERVICE_DAYS_BELOW_MIN']


def test_accrual_missing_profile_skips(conn):
    rule_id = _add_rule(conn, amount=2.0)
    _add_plan(conn, rule_id, eligibility_profile_id=404)

    result = svc.run_accrual(conn, T, as_of_date='2026-03-15')

    assert result['granted_count'] == 0
    out = [s for s in result['skipped'] if s.get('reason') == 'OUT_OF_SCOPE']
    assert out and out[0]['eligibility_reasons'] == ['PROFILE_NOT_FOUND']


def test_expire_ledger_ignores_legacy_uncored_grant(conn):
    """batch_id != id 的存量授予（未经 v516 回填）不参与按批到期，避免误扣。"""
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_expire_month=3)
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, expire_date, source_type, source_id) '
        "VALUES (1, ?, ?, 'GRANT', 3, 'DAY', '2026-01-01', '2026-03-31', "
        "'ACCRUAL_JOB', 0)",
        (E, plan_id))
    conn.commit()

    result = svc.expire_ledger(conn, T, as_of_date='2026-04-01')

    assert result['expired_count'] == 0
    assert read_balance(conn, T, E, plan_id) == 3.0


# ---------------------------------------------------------------------------
# 7) remark 前缀受控（S36）
# ---------------------------------------------------------------------------

def test_remark_prefixes_are_single_source(conn):
    """实现层只允许 S36 的 4 个前缀；批号落 batch_id 列，不再拼 remark 后缀。"""
    rule_id = _add_rule(conn)
    plan_id = _add_plan(conn, rule_id, carryover_limit=3, carryover_expire_month=3)
    _seed_prior_year_grant(conn, plan_id, quantity=10)

    svc.run_accrual(conn, T, as_of_date='2026-03-15')
    svc.apply_carryover(conn, T, year=2026)
    svc.expire_ledger(conn, T, as_of_date='2026-04-01')

    remarks = [row[0] for row in conn.execute(
        'SELECT remark FROM absence_ledgers WHERE remark IS NOT NULL').fetchall()]
    assert remarks
    for remark in remarks:
        assert str(remark).startswith(svc.REMARK_PREFIXES)

    expire_remarks = {row[0] for row in conn.execute(
        "SELECT remark FROM absence_ledgers WHERE event_type='EXPIRE'").fetchall()}
    assert expire_remarks == {
        svc._marker(svc.REMARK_CARRYOVER_EXPIRE, plan_id, E, 2026),
        svc._marker(svc.REMARK_EXPIRE, plan_id, E, '2026-04-01'),
    }

    with pytest.raises(ValueError, match='REMARK_PREFIX_NOT_ALLOWED'):
        svc._marker('unknown:', 1)