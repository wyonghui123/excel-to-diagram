# -*- coding: utf-8 -*-
"""派遣包发布与成本分摊校验（HCM P0-3 §3.3 / §16 / SS6 / DQ5）。

口径:
  · **发布**：按唯一键 ``(global_assignment_id, component_code, effective_start)``
    幂等 upsert，重复发布会覆盖金额/币种/频率/应税标记，不产生重复行。
  · **成本分摊**：传入 ``cost_allocations`` 时整组替换该外派的分摊行（先删后插），
    保证同一次发布的分配口径是一个整体。
  · **校验**（§16 / SS6 / DQ5）：
    - ``host_share_pct ∈ [0, 100]``，最多两位小数；
    - ``cost_bearer='home'`` ⇒ 0；``'host'`` ⇒ 100；``'shared'`` ⇒ (0, 100)；
    - 分摊行数 > 1 时 ``host_share_pct`` 合计必须 = 100，否则拒绝发布；
      单行时允许 0–100（home 侧比例 = 100 − host，不落库）。
  · 本模块只写外派域两表，不改 ``global_assignment.status``；跨域只走事件，
    这里不发事件（发布不是状态变更）。
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from meta.core.bo_error import BoDomainError
from meta.core.coercion import as_date as _parse_date, now_iso
from meta.core.guard_support import REQUIRE_VALUE, as_decimal_or_raise
from meta.core.rounding import round_amount, round_by_mode
from meta.core.tenant_context import current_tenant_id
from meta.services.external_worker_account_service import (
    _tenant_scoped_execute,
    _tenant_scoped_query,
)

ASSIGNMENT_TABLE = 'global_assignments'
PACKAGE_TABLE = 'assignment_packages'
ALLOCATION_TABLE = 'cost_allocations'

#: 派遣包组成项闭集（与 enum_type assignment_package_component_code 对齐）
COMPONENT_CODES = frozenset({
    'housing', 'transport', 'education', 'cola', 'hardship',
    'relocation', 'home_leave',
})

#: 发放频率闭集（与 enum_type assignment_package_frequency 对齐）
FREQUENCIES = frozenset({'monthly', 'one_time', 'annual'})

#: 成本承担方闭集
COST_BEARERS = frozenset({'home', 'host', 'shared'})

#: 允许发布派遣包的外派状态（已完结 / 取消不允许）
PUBLISHABLE_STATUSES = ('draft', 'active', 'pending_return', 'extended')

#: 分摊合计容忍误差（两位小数）
SHARE_TOLERANCE = Decimal('0.001')

#: 单行分摊时 host_share_pct 的允许上限
MAX_SHARE = Decimal('100')


class PackageError(BoDomainError, ValueError):
    """派遣包发布校验失败（带机器可读 code）。"""

    def __init__(self, code: str, message: str, *,
                 field_name: Optional[str] = None, rule: str = '',
                 details: Any = None):
        super().__init__(message, code=code, rule=rule or None,
                         field_name=field_name, details=details)





def _package_error(message: str, *, field_name: Optional[str] = None,
                   rule: str = '', code: str = '',
                   details: Any = None) -> PackageError:
    """`as_decimal_or_raise` 适配：PackageError 的 code 是首个位置参数。"""
    return PackageError(code, message, field_name=field_name, rule=rule,
                        details=details)


def _decimal(value: Any, code: str, label: str) -> Decimal:
    return as_decimal_or_raise(
        value, default=REQUIRE_VALUE, error_cls=_package_error,
        message='%s 不是合法数值: %r' % (label, value), code=code)


def _normalize_components(components: Any) -> List[Dict[str, Any]]:
    if not isinstance(components, (list, tuple)) or not components:
        raise PackageError('package_empty', '派遣包至少需要一个组成项')

    normalized: List[Dict[str, Any]] = []
    seen = set()
    for raw in components:
        if not isinstance(raw, dict):
            raise PackageError('package_component_invalid', '组成项必须是字典')
        code = str(raw.get('component_code') or '').strip()
        if code not in COMPONENT_CODES:
            raise PackageError(
                'package_component_invalid',
                '未知组成项 %r（允许: %s）'
                % (code, ', '.join(sorted(COMPONENT_CODES))))

        amount = _decimal(raw.get('amount', 0), 'package_component_invalid',
                          'amount')
        if amount < 0:
            raise PackageError('package_component_invalid', 'amount 不能为负')

        currency = str(raw.get('currency_code') or '').strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise PackageError(
                'package_component_invalid',
                'currency_code 必须是 3 位字母: %r' % raw.get('currency_code'))

        frequency = str(raw.get('frequency') or 'monthly').strip()
        if frequency not in FREQUENCIES:
            raise PackageError(
                'package_component_invalid',
                '未知发放频率 %r（允许: %s）'
                % (frequency, ', '.join(sorted(FREQUENCIES))))

        start = _parse_date(raw.get('effective_start'))
        if start is None:
            raise PackageError('package_component_invalid',
                               'effective_start 必须是 YYYY-MM-DD')
        end = _parse_date(raw.get('effective_end'))
        if end is not None and end < start:
            raise PackageError('package_component_invalid',
                               'effective_end 不能早于 effective_start')

        key = (code, start.isoformat())
        if key in seen:
            raise PackageError(
                'package_component_duplicate',
                '组成项重复: %s @ %s' % (code, start.isoformat()))
        seen.add(key)

        normalized.append({
            'component_code': code,
            'amount': round_amount(amount, 4),
            'currency_code': currency,
            'frequency': frequency,
            'is_taxable': 1 if raw.get('is_taxable') else 0,
            'effective_start': start.isoformat(),
            'effective_end': end.isoformat() if end else None,
        })
    return normalized


def _normalize_allocations(rows: Any) -> Optional[List[Dict[str, Any]]]:
    """校验分摊行；``None`` 表示不修改既有分摊。"""
    if rows is None:
        return None
    if not isinstance(rows, (list, tuple)):
        raise PackageError('cost_allocation_invalid', 'cost_allocations 必须是列表')

    normalized: List[Dict[str, Any]] = []
    for raw in rows:
        if not isinstance(raw, dict):
            raise PackageError('cost_allocation_invalid', '分摊行必须是字典')

        bearer = str(raw.get('cost_bearer') or 'home').strip()
        if bearer not in COST_BEARERS:
            raise PackageError(
                'cost_allocation_invalid',
                '未知承担方 %r（允许: %s）'
                % (bearer, ', '.join(sorted(COST_BEARERS))))

        if raw.get('host_share_pct') is None:
            pct = Decimal('0')
        else:
            pct = _decimal(raw.get('host_share_pct'), 'cost_allocation_invalid',
                           'host_share_pct')
        if pct < 0 or pct > MAX_SHARE:
            raise PackageError(
                'cost_allocation_invalid',
                'host_share_pct 必须在 0–100: %s' % pct)
        pct = round_by_mode(pct, 2, 'round')

        if bearer == 'home' and pct != 0:
            raise PackageError(
                'cost_allocation_invalid',
                'cost_bearer=home 时 host_share_pct 必须为 0')
        if bearer == 'host' and pct != MAX_SHARE:
            raise PackageError(
                'cost_allocation_invalid',
                'cost_bearer=host 时 host_share_pct 必须为 100')
        if bearer == 'shared' and not (Decimal('0') < pct < MAX_SHARE):
            raise PackageError(
                'cost_allocation_invalid',
                'cost_bearer=shared 时 host_share_pct 必须在 (0, 100)')

        currency = str(raw.get('settlement_currency') or '').strip().upper()
        if currency and (len(currency) != 3 or not currency.isalpha()):
            raise PackageError(
                'cost_allocation_invalid',
                'settlement_currency 必须是 3 位字母: %r'
                % raw.get('settlement_currency'))

        cycle = raw.get('settlement_cycle')
        cycle = str(cycle).strip() if cycle is not None else ''
        if len(cycle) > 16:
            raise PackageError('cost_allocation_invalid',
                               'settlement_cycle 最长 16 字符')

        normalized.append({
            'cost_bearer': bearer,
            'host_share_pct': float(pct),
            'home_cost_center_id': raw.get('home_cost_center_id'),
            'host_cost_center_id': raw.get('host_cost_center_id'),
            'settlement_currency': currency or None,
            'settlement_cycle': cycle or None,
        })

    if len(normalized) > 1:
        total = sum((Decimal(str(row['host_share_pct'])) for row in normalized),
                    Decimal('0'))
        if abs(total - MAX_SHARE) > SHARE_TOLERANCE:
            raise PackageError(
                'cost_share_not_100',
                '多行分摊 host_share_pct 合计必须为 100，当前为 %s' % total)

    return normalized


def _load_assignment(ds, assignment_id) -> Optional[Dict[str, Any]]:
    rows = _tenant_scoped_query(
        ds, 'SELECT * FROM global_assignments WHERE id = ?',
        [assignment_id], ASSIGNMENT_TABLE)
    return rows[0] if rows else None


def publish_package(
        data_source, global_assignment_id, *,
        components: Any,
        cost_allocations: Any = None,
        actor: str = 'system',
        now: Optional[str] = None) -> Dict[str, Any]:
    """发布派遣包（``PublishAssignmentPackage``）。

    Args:
        data_source: 具备 ``query``/``execute`` 的数据源。
        global_assignment_id: 外派主记录 id。
        components: 组成项列表，字段见 ``assignment_package.yaml``。
        cost_allocations: 分摊行列表；``None`` 保留既有分摊，``[]`` 清空。
        actor: 操作人（返回体回显）。
        now: 覆盖当前时间（测试用）。

    Returns:
        ``{'assignment_id', 'created', 'updated', 'allocations',
        'host_share_total', 'published_by'}``。

    Raises:
        PackageError: code ∈ ``assignment_not_found / assignment_not_publishable /
        package_empty / package_component_invalid / package_component_duplicate /
        cost_allocation_invalid / cost_share_not_100``。
    """
    assignment = _load_assignment(data_source, global_assignment_id)
    if assignment is None:
        raise PackageError('assignment_not_found',
                           '外派记录不存在: %s' % global_assignment_id)
    if assignment.get('status') not in PUBLISHABLE_STATUSES:
        raise PackageError(
            'assignment_not_publishable',
            '外派状态 %s 不允许发布派遣包（允许: %s）'
            % (assignment.get('status'), ', '.join(PUBLISHABLE_STATUSES)))

    normalized_components = _normalize_components(components)
    normalized_allocations = _normalize_allocations(cost_allocations)

    tenant_id = int(assignment.get('tenant_id') or current_tenant_id())
    timestamp = now or now_iso()

    created = updated = 0
    for item in normalized_components:
        existing = _tenant_scoped_query(
            data_source,
            'SELECT id FROM assignment_packages WHERE global_assignment_id = ? '
            'AND component_code = ? AND effective_start = ?',
            [global_assignment_id, item['component_code'],
             item['effective_start']],
            PACKAGE_TABLE)
        if existing:
            _tenant_scoped_execute(
                data_source,
                'UPDATE assignment_packages SET amount = ?, currency_code = ?, '
                'frequency = ?, is_taxable = ?, effective_end = ?, '
                'updated_at = ? WHERE id = ?',
                [float(item['amount']), item['currency_code'],
                 item['frequency'], item['is_taxable'], item['effective_end'],
                 timestamp, existing[0].get('id')],
                PACKAGE_TABLE)
            updated += 1
        else:
            _tenant_scoped_execute(
                data_source,
                'INSERT INTO assignment_packages (global_assignment_id, '
                'component_code, amount, currency_code, frequency, is_taxable, '
                'effective_start, effective_end, created_at, updated_at, '
                'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [global_assignment_id, item['component_code'],
                 float(item['amount']), item['currency_code'],
                 item['frequency'], item['is_taxable'], item['effective_start'],
                 item['effective_end'], timestamp, timestamp, tenant_id],
                PACKAGE_TABLE)
            created += 1

    allocations = None
    host_total = None
    if normalized_allocations is not None:
        _tenant_scoped_execute(
            data_source,
            'DELETE FROM cost_allocations WHERE global_assignment_id = ?',
            [global_assignment_id], ALLOCATION_TABLE)
        for row in normalized_allocations:
            _tenant_scoped_execute(
                data_source,
                'INSERT INTO cost_allocations (global_assignment_id, '
                'cost_bearer, host_share_pct, home_cost_center_id, '
                'host_cost_center_id, settlement_currency, settlement_cycle, '
                'created_at, updated_at, tenant_id) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [global_assignment_id, row['cost_bearer'],
                 row['host_share_pct'], row['home_cost_center_id'],
                 row['host_cost_center_id'], row['settlement_currency'],
                 row['settlement_cycle'], timestamp, timestamp, tenant_id],
                ALLOCATION_TABLE)
        allocations = len(normalized_allocations)
        host_total = round(sum(row['host_share_pct']
                               for row in normalized_allocations), 2)

    return {
        'assignment_id': global_assignment_id,
        'created': created,
        'updated': updated,
        'allocations': allocations,
        'host_share_total': host_total,
        'published_by': actor,
    }


__all__ = [
    'PackageError',
    'publish_package',
    'COMPONENT_CODES',
    'FREQUENCIES',
    'COST_BEARERS',
    'PUBLISHABLE_STATUSES',
]