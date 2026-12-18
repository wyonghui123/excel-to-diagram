# -*- coding: utf-8 -*-
"""CAP-30 容差内核测试（U-G1c）。

覆盖：percent / absolute / 方向 / 维度取值 / 缺参数不放宽 /
非零容差未声明基准报错 / 显式 basis 覆盖 / 无参数场景（计划超量）/ ratio。
"""

import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.tenant_context import tenant_scope


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield

from meta.core.tolerance import (
    Bounds,
    ToleranceError,
    ToleranceResolver,
    epsilon,
    is_close,
)
from meta.tests import test_db_support as _tds
from meta.tests.factories._raw_sql_bridge import insert
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection

_DDL = (
    'CREATE TABLE control_parameter_defs ('
    ' id INTEGER PRIMARY KEY, code TEXT, default_value TEXT, value_type TEXT,'
    ' tolerance_basis TEXT, tolerance_direction TEXT, status TEXT)',
    'CREATE TABLE control_parameter_values ('
    ' id INTEGER PRIMARY KEY, control_parameter_id INTEGER, org_id INTEGER,'
    ' document_type_id INTEGER, line_type_id INTEGER, item_group_id INTEGER,'
    ' value TEXT, specificity_rank INTEGER, status TEXT)',
)


def _ds():
    tmpdir = tempfile.mkdtemp(prefix='tolerance_')
    conn = _AdapterCompatConnection(_tds.make_ds(Path(tmpdir), 'tolerance.db'))
    for ddl in _DDL:
        conn.executescript(ddl)
    insert(conn, 'control_parameter_defs', id=1, code='pct_tol',
           default_value='5', value_type='decimal', tolerance_basis='percent',
           tolerance_direction='upper', status='active')
    insert(conn, 'control_parameter_defs', id=2, code='abs_tol',
           default_value='2', value_type='decimal', tolerance_basis='absolute',
           tolerance_direction='both', status='active')
    insert(conn, 'control_parameter_defs', id=3, code='no_basis_tol',
           default_value='3', value_type='decimal', tolerance_basis=None,
           tolerance_direction=None, status='active')
    insert(conn, 'control_parameter_defs', id=4, code='pct_lower',
           default_value='5', value_type='decimal', tolerance_basis='percent',
           tolerance_direction='lower', status='active')
    insert(conn, 'control_parameter_values', id=1, control_parameter_id=1,
           org_id=7, value='10', status='active')
    return MemDataSource(conn)


def test_percent_bounds_default_upper():
    bounds = ToleranceResolver(_ds()).bounds('pct_tol', 100)
    assert bounds.upper == Decimal('105')
    assert bounds.lower is None
    assert bounds.contains(105) and not bounds.contains(105.01)


def test_absolute_bounds_both_sides():
    bounds = ToleranceResolver(_ds()).bounds('abs_tol', 100)
    assert (bounds.lower, bounds.upper) == (Decimal('98'), Decimal('102'))


def test_direction_lower_from_definition():
    bounds = ToleranceResolver(_ds()).bounds('pct_lower', 200)
    assert bounds.lower == Decimal('190')
    assert bounds.upper is None


def test_dimension_value_beats_default():
    ds = _ds()
    default = ToleranceResolver(ds).bounds('pct_tol', 100)
    scoped = ToleranceResolver(ds).bounds('pct_tol', 100, dims={'org_id': 7})
    assert default.upper == Decimal('105')
    assert scoped.upper == Decimal('110')


def test_missing_parameter_never_relaxes():
    bounds = ToleranceResolver(_ds()).bounds('absent_tol', 100)
    assert (bounds.lower, bounds.upper) == (None, Decimal('100'))


def test_unknown_basis_with_nonzero_value_raises():
    with pytest.raises(ToleranceError):
        ToleranceResolver(_ds()).bounds('no_basis_tol', 100)


def test_explicit_basis_overrides_definition():
    bounds = ToleranceResolver(_ds()).bounds('no_basis_tol', 100,
                                             basis='percent')
    assert bounds.upper == Decimal('103')


def test_zero_override_skips_basis_requirement():
    bounds = ToleranceResolver(_ds()).bounds('no_basis_tol', 100, overrides=0)
    assert bounds == Bounds(lower=None, upper=Decimal('100'))


def test_no_code_with_override():
    bounds = ToleranceResolver(_ds()).bounds(None, 100, overrides=0)
    assert bounds.upper == Decimal('100')
    assert bounds.lower is None


def test_ratio_returns_fraction():
    assert ToleranceResolver(_ds()).ratio('pct_tol') == Decimal('0.05')


# ---------------------------------------------------------------------------
# 量纲容差派生（替代服务内写死的 1e-9 / 1e-6 / 0.005 / 0.01）
# ---------------------------------------------------------------------------
def test_epsilon_amount_half_step():
    """金额半档 = 10^-decimals / 2（四舍五入对称容差）。"""
    assert epsilon('amount', 2) == Decimal('0.005')
    assert epsilon('amount', 4) == Decimal('0.00005')


def test_epsilon_amount_full_step():
    """金额整档 = 10^-decimals（最小货币单位）。"""
    assert epsilon('amount', 2, half=False) == Decimal('0.01')
    assert epsilon('amount', 4, half=False) == Decimal('0.0001')


def test_epsilon_unit_kinds_ignore_decimals():
    """数量档 / 比率档与业务精度无关。"""
    assert epsilon('qty', 2) == epsilon('qty', 6) == Decimal('1e-9')
    assert epsilon('ratio', 2) == epsilon('ratio', 6) == Decimal('1e-6')


def test_epsilon_default_is_amount_half():
    assert epsilon() == Decimal('0.005')


def test_epsilon_unknown_kind_raises():
    """未知量纲不静默按金额档处理。"""
    with pytest.raises(ToleranceError):
        epsilon('weight')


def test_is_close_half_step_is_inclusive():
    assert is_close(Decimal('100.00'), Decimal('99.995'))
    assert not is_close(Decimal('100.00'), Decimal('99.994'))


def test_is_close_full_step():
    assert is_close(Decimal('100.00'), Decimal('100.01'), half=False)
    assert not is_close(Decimal('100.00'), Decimal('100.02'), half=False)


# ---------------------------------------------------------------------------
# 试点迁移等价：服务常量派生后必须与原字面值逐位相同
# ---------------------------------------------------------------------------
def test_service_invoice_epsilon_unchanged():
    from meta.services.service_invoice_service import AMOUNT_EPSILON
    assert AMOUNT_EPSILON == Decimal('0.005')


def test_vendor_invoice_tax_tolerance_unchanged():
    from meta.services.vendor_invoice_amount_service import DEFAULT_TAX_TOLERANCE
    assert DEFAULT_TAX_TOLERANCE == Decimal('0.01')


def test_schedule_amount_epsilon_unchanged():
    from meta.services.vendor_invoice_match.helpers import SCHEDULE_AMOUNT_EPSILON
    assert SCHEDULE_AMOUNT_EPSILON == Decimal('0.0001')


def test_billing_plan_epsilon_unchanged():
    from meta.services.billing_plan_service import EPSILON
    assert EPSILON == Decimal('0.0001')