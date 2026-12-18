# -*- coding: utf-8 -*-
"""[MODULE] SLA 权益覆盖判定（G-5）

[DESCRIPTION] 按费用类型（labor / parts / freight）读取覆盖组的覆盖百分比，
并计算权益覆盖金额（可受覆盖上限金额截断）。仅提供判定原语，供后续
发票 / 抵扣流程按需接入；未配置覆盖组或字段缺省时按 100% 覆盖。
"""

import logging
from decimal import Decimal
from typing import Any, Dict, Optional

from meta.core.metadata_resolver import MetadataResolver
from meta.core.tenant_sql_guard import tenant_condition

logger = logging.getLogger(__name__)

#: G-5 覆盖费用类型（spec §12.9.4）
EXPENSE_TYPES = ('labor', 'parts', 'freight')

#: 费用类型 → 覆盖百分比列
PERCENT_COLUMNS = {
    'labor': 'labor_coverage_percent',
    'parts': 'parts_coverage_percent',
    'freight': 'freight_coverage_percent',
}

LIMIT_COLUMN = 'coverage_limit_amount'
_DEFAULT_PERCENT = Decimal('100')
_CENT = Decimal('0.01')


def _table() -> str:
    """覆盖组物理表名走元模型 SSOT；未声明时回退字面量。"""
    return MetadataResolver.get_table_name('sla_coverage') or 'sla_coverages'


def _clamp_percent(value: Any) -> Decimal:
    """覆盖百分比收敛到 [0, 100]；空值视为 100%（合同全包）。"""
    if value is None or (isinstance(value, str) and not value.strip()):
        return _DEFAULT_PERCENT
    try:
        percent = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError):
        return _DEFAULT_PERCENT
    if percent < 0:
        return Decimal('0')
    if percent > 100:
        return _DEFAULT_PERCENT
    return percent


class ServiceCoverageService:
    """G-5 权益覆盖判定：覆盖百分比 + 覆盖金额。"""

    def __init__(self, data_source):
        self.ds = data_source

    # ------------------------------------------------------------------ 读取
    def _load(self, coverage_id: Any) -> Dict[str, Any]:
        """读取覆盖组配置；表 / 列缺失时 fail-open 返回空 dict。"""
        if coverage_id in (None, ''):
            return {}
        table = _table()
        clause, params = tenant_condition(table, self.ds)
        columns = list(PERCENT_COLUMNS.values()) + [LIMIT_COLUMN]
        sql = 'SELECT {0} FROM {1} WHERE id = ?'.format(', '.join(columns), table)
        if clause:
            sql += ' AND ' + clause
        try:
            rows = self.ds.query(sql, [coverage_id] + list(params))
        except Exception as error:  # noqa: BLE001 - 旧库缺列 / 缺表按未配置处理
            message = str(error)
            if not any(token in message for token in (
                    'no such table', 'no such column', 'does not exist')):
                raise
            logger.warning('[sla_coverage] 覆盖组字段不可读，按 100%% 覆盖: %s', error)
            return {}
        return rows[0] if rows else {}

    def coverage_percent(self, coverage_id: Any, expense_type: str) -> Decimal:
        """覆盖百分比：未配置覆盖组 / 字段 → 100。"""
        if expense_type not in PERCENT_COLUMNS:
            raise ValueError('不支持的覆盖费用类型: %r' % (expense_type,))
        row = self._load(coverage_id)
        return _clamp_percent(row.get(PERCENT_COLUMNS[expense_type]))

    def coverage_limit(self, coverage_id: Any) -> Optional[Decimal]:
        """覆盖上限金额；未配置返回 None（不截断）。"""
        row = self._load(coverage_id)
        raw = row.get(LIMIT_COLUMN)
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return None
        try:
            limit = Decimal(str(raw))
        except (ArithmeticError, TypeError, ValueError):
            return None
        return limit if limit > 0 else None

    # ------------------------------------------------------------------ 计算
    @staticmethod
    def covered_amount(amount: Any, percent: Any,
                       limit_amount: Any = None) -> Decimal:
        """按覆盖百分比折算金额（2 位四舍五入）；可选上限截断。"""
        if amount is None or (isinstance(amount, str) and not amount.strip()):
            return Decimal('0.00')
        try:
            value = Decimal(str(amount))
        except (ArithmeticError, TypeError, ValueError):
            return Decimal('0.00')
        covered = (value * _clamp_percent(percent) / 100).quantize(
            _CENT, rounding='ROUND_HALF_UP')
        if limit_amount is not None \
                and not (isinstance(limit_amount, str) and not limit_amount.strip()):
            try:
                cap = Decimal(str(limit_amount))
            except (ArithmeticError, TypeError, ValueError):
                cap = None
            if cap is not None and covered > cap:
                covered = cap.quantize(_CENT, rounding='ROUND_HALF_UP')
        return covered

    def resolve(self, coverage_id: Any, expense_type: str, amount: Any,
                consumed: Any = 0) -> Dict[str, Any]:
        """返回某费用类型的覆盖判定结果。

        `consumed` 为已占用额度；存在覆盖上限时按「上限 − 已占用」截断。
        """
        percent = self.coverage_percent(coverage_id, expense_type)
        limit = self.coverage_limit(coverage_id)
        remaining = None
        if limit is not None:
            try:
                remaining = limit - Decimal(str(consumed or 0))
            except (ArithmeticError, TypeError, ValueError):
                remaining = limit
            if remaining < 0:
                remaining = Decimal('0')
        return {
            'expense_type': expense_type,
            'percent': percent,
            'limit_amount': limit,
            'covered_amount': self.covered_amount(amount, percent, remaining),
        }