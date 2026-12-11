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
    effective_from DATE,
    effective_to DATE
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
    remark VARCHAR(256),
    org_id INTEGER
);

CREATE TABLE employees (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL DEFAULT 1,
    name VARCHAR(128) NOT NULL DEFAULT '员工',
    hire_date DATE,
    termination_date DATE,
    org_id INTEGER
);
"""

T = 1
E = 100


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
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
    }
    fields.update(kwargs)
    cur = conn.execute(
        'INSERT INTO absence_accrual_rules '
        '(tenant_id, frequency, amount, basis, tenure_bands, proration, max_per_year) '
        'VALUES (1, ?, ?, ?, ?, ?, ?)',
        (fields['frequency'], fields['amount'], fields['basis'],
         fields['tenure_bands'], fields['proration'], fields['max_per_year']))
    return cur.lastrowid


def _add_plan(conn, rule_id, **kwargs):
    fields = {
        'ceiling': None, 'carryover_limit': None, 'carryover_expire_month': None,
        'negative_limit': 0, 'eligibility_scope': None,
    }
    fields.update(kwargs)
    cur = conn.execute(
        'INSERT INTO absence_plans '
        '(tenant_id, code, absence_type_id, accrual_rule_id, ceiling, carryover_limit, '
        ' carryover_expire_month, negative_limit, eligibility_scope) '
        'VALUES (1, ?, 1, ?, ?, ?, ?, ?, ?)',
        ('PLAN-{0}'.format(rule_id), rule_id, fields['ceiling'],
         fields['carryover_limit'], fields['carryover_expire_month'],
         fields['negative_limit'], fields['eligibility_scope']))
    return cur.lastrowid


def _ledger_rows(conn, event_type=None):
    sql = 'SELECT event_type, quantity, effective_date, expire_date, remark FROM absence_ledgers'
    params = []
    if event_type:
        sql += ' WHERE event_type=?'
        params.append(event_type)
    return conn.execute(sql + ' ORDER BY id', params).fetchall()


from meta.services import absence_accrual_service as svc  # noqa: E402
from meta.services.absence_calc_service import read_balance  # noqa: E402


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
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, source_type, source_id) '
        "VALUES (1, ?, ?, 'GRANT', ?, 'DAY', ?, 'MANUAL', 0)",
        (E, plan_id, quantity, day))
    conn.commit()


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
    # 上年余额净额为 0（发放后被用完）
    _seed_prior_year_grant(conn, plan_id, quantity=2)
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, source_type, source_id) '
        "VALUES (1, ?, ?, 'USE', 2, 'DAY', '2025-07-01', 'REQUEST', 1)",
        (E, plan_id))
    conn.commit()

    result = svc.apply_carryover(conn, T, year=2026)

    assert result['carried_count'] == 0
    assert result['skipped'][0]['reason'] == 'NO_POSITIVE_BALANCE'


# ---------------------------------------------------------------------------
# 5) 到期
# ---------------------------------------------------------------------------

def _seed_carryover_grant(conn, plan_id, quantity=3, expire_date='2026-03-31'):
    conn.execute(
        'INSERT INTO absence_ledgers '
        '(tenant_id, employee_id, plan_id, event_type, quantity, unit, '
        ' effective_date, expire_date, source_type, source_id, remark) '
        "VALUES (1, ?, ?, 'GRANT', ?, 'DAY', '2026-01-01', ?, 'ACCRUAL_JOB', 0, ?)",
        (E, plan_id, quantity, expire_date,
         'carryover:{0}:{1}:2026'.format(plan_id, E)))
    conn.commit()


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