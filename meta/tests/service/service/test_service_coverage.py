# -*- coding: utf-8 -*-
"""P5 G-5 SLA 权益覆盖判定测试（spec-oms-generic-fulfillment-execution §12.9.4）。

覆盖:
  · 未配置覆盖组 / 未命中行 → 100% 覆盖（合同全包）
  · 费用类型列（labor / parts / freight）独立读取
  · 覆盖金额 2 位四舍五入 + 覆盖上限金额截断
  · 覆盖上限按「上限 − 已占用」判余量
  · 旧库缺列 fail-open 按 100% 覆盖
"""

import os
from decimal import Decimal
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.services.service_coverage_service import (
    EXPENSE_TYPES,
    ServiceCoverageService,
)
from meta.tests.receipt_test_doubles import MemDS

SCHEMA = """
CREATE TABLE sla_coverages (
    id INTEGER PRIMARY KEY,
    labor_coverage_percent REAL DEFAULT 100,
    parts_coverage_percent REAL DEFAULT 100,
    freight_coverage_percent REAL DEFAULT 100,
    coverage_limit_amount REAL
);
"""

SCHEMA_LEGACY = """
CREATE TABLE sla_coverages (id INTEGER PRIMARY KEY);
"""


def _ds(schema=SCHEMA, **row):
    conn = _p2_mem_conn()
    conn.executescript(schema)
    values = dict(row)
    coverage_id = values.pop('id', 1)
    if values:
        columns = ', '.join(values)
        marks = ', '.join(['?'] * len(values))
        conn.execute(
            'INSERT INTO sla_coverages (id, {0}) VALUES (?, {1})'.format(
                columns, marks),
            [coverage_id] + list(values.values()))
    return MemDS(conn)


def test_expense_types():
    assert EXPENSE_TYPES == ('labor', 'parts', 'freight')


def test_default_percent_when_no_coverage():
    service = ServiceCoverageService(_ds())
    for expense in EXPENSE_TYPES:
        assert service.coverage_percent(None, expense) == Decimal('100')
        assert service.coverage_percent(999, expense) == Decimal('100')


def test_percent_per_expense_type():
    service = ServiceCoverageService(_ds(
        labor_coverage_percent=80, parts_coverage_percent=50,
        freight_coverage_percent=0))
    assert service.coverage_percent(1, 'labor') == Decimal('80')
    assert service.coverage_percent(1, 'parts') == Decimal('50')
    assert service.coverage_percent(1, 'freight') == Decimal('0')


def test_covered_amount_rounding():
    # 33.333 × 50% = 16.6665 → 16.67（2 位四舍五入）
    assert ServiceCoverageService.covered_amount('33.333', 50) \
        == Decimal('16.67')


def test_covered_amount_limit_clamp():
    service = ServiceCoverageService(_ds(
        coverage_limit_amount=15))
    result = service.resolve(1, 'parts', 100)
    assert result['percent'] == Decimal('100')
    assert result['limit_amount'] == Decimal('15')
    assert result['covered_amount'] == Decimal('15.00')


def test_resolve_uses_remaining_limit():
    service = ServiceCoverageService(_ds(coverage_limit_amount=100))
    result = service.resolve(1, 'labor', 80, consumed=60)
    # 覆盖 100%，上限余量 40 → 截断到 40
    assert result['covered_amount'] == Decimal('40.00')


def test_resolve_without_limit():
    service = ServiceCoverageService(_ds(labor_coverage_percent=75))
    result = service.resolve(1, 'labor', 200)
    assert result['limit_amount'] is None
    assert result['covered_amount'] == Decimal('150.00')


def test_legacy_schema_fail_open():
    service = ServiceCoverageService(_ds(schema=SCHEMA_LEGACY))
    assert service.coverage_percent(1, 'labor') == Decimal('100')
    assert service.coverage_limit(1) is None
    assert service.covered_amount(10, 100) == Decimal('10.00')


def test_invalid_expense_type():
    service = ServiceCoverageService(_ds())
    with pytest.raises(ValueError):
        service.coverage_percent(1, 'travel')