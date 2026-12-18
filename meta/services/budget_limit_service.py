# -*- coding: utf-8 -*-
"""平台动态预算 / 额度预检框架（PF-14）。

口径：
  · 平台不新增通用预算表：预算定义仍以业务域配置表为唯一真源（费控 = expense_budgets）；
  · 用量始终由业务域 UsageProvider 动态聚合，平台不落 used/reserved 计数器；
  · 控制级别默认值由元数据/控制参数定义，平台只消费调用方传入的 severity/阈值；
  · check() 输出统一 {available, used, pending, severity, violations} 语义，并支持
    关键写入路径按需抛错（事务内防超限由调用方与领域事务配合）。
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Tuple, runtime_checkable

from meta.core.domain_repo import round_money

DEFAULT_TOLERANCE = 0.005
_PENDING_KEYS = ('reserved_amount', 'pending_amount', 'reserved', 'pending')


@runtime_checkable
class UsageProvider(Protocol):
    provider_id: str

    def compute_usage(self, ds, budget: Dict[str, Any],
                      as_of: Optional[str] = None) -> Dict[str, Any]:
        ...


class BudgetLimitService:
    """额度定义读取 + 动态用量 Provider + 预检引擎。"""

    def __init__(self, ds, *, budget_table: str,
                 providers: Optional[Dict[str, Any]] = None):
        self.ds = ds
        self.budget_table = budget_table
        self.providers: Dict[str, Any] = dict(providers or {})

    def register_provider(self, provider: Any) -> None:
        provider_id = str(getattr(provider, 'provider_id', '') or '').strip()
        if not provider_id:
            raise ValueError('UsageProvider.provider_id 必填')
        if not hasattr(provider, 'compute_usage'):
            raise TypeError('UsageProvider 缺少 compute_usage 方法')
        self.providers[provider_id] = provider

    def get_provider(self, provider_id: str) -> Any:
        provider = self.providers.get(str(provider_id or ''))
        if provider is None:
            raise KeyError('未注册的预算用量 Provider: %s' % provider_id)
        return provider

    @staticmethod
    def pending_of(usage: Dict[str, Any]) -> float:
        for key in _PENDING_KEYS:
            if usage.get(key) not in (None, ''):
                return float(usage.get(key) or 0)
        return 0.0

    def check(self, budget: Dict[str, Any], current_amount: Any, *,
              provider_id: str, as_of: Optional[str] = None,
              severity: str = 'warn', threshold_pct: Any = None,
              tolerance: float = DEFAULT_TOLERANCE) -> Dict[str, Any]:
        """按动态用量与本次金额评估单条预算。"""
        provider = self.get_provider(provider_id)
        usage = dict(provider.compute_usage(self.ds, budget, as_of) or {})
        budget_amount = round_money(budget.get('budget_amount') or 0, 4)
        used = round_money(self.pending_key_used(usage), 4)
        pending = round_money(self.pending_of(usage), 4)
        available = round_money(budget_amount - used - pending, 4)
        current = round_money(current_amount or 0, 4)
        consumed = round_money(used + pending + current, 4)
        exceeded = consumed > budget_amount + float(tolerance or 0)
        try:
            pct = float(threshold_pct) if threshold_pct not in (None, '') else 80.0
        except (TypeError, ValueError):
            pct = 80.0
        warning = (not exceeded and budget_amount > 0
                   and consumed >= budget_amount * pct / 100.0 - float(tolerance or 0))
        effective_severity = 'warn' if (warning and not exceeded) else severity
        result = {
            **usage,
            'budget_id': int(budget.get('id') or usage.get('budget_id') or 0),
            'budget_code': budget.get('budget_code'),
            'budget_type': budget.get('budget_type'),
            'currency_id': budget.get('currency_id'),
            'period_start': budget.get('period_start'),
            'period_end': budget.get('period_end'),
            'budget_amount': budget_amount,
            'available': available,
            'used': used,
            'pending': pending,
            'used_amount': used,
            'available_amount': available,
            'current_amount': current,
            'consumed_amount': consumed,
            'exceeded': exceeded,
            'warning': warning,
            'over_amount': round_money(max(0.0, consumed - budget_amount), 4)
            if exceeded else 0.0,
            'severity': effective_severity,
            'violations': [],
        }
        if exceeded or warning:
            result['violations'] = [{
                'code': 'budget_exceeded' if exceeded else 'budget_warning',
                'severity': effective_severity,
                'budget_id': result['budget_id'],
                'budget_code': result['budget_code'],
                'over_amount': result['over_amount'],
            }]
        return result

    @staticmethod
    def pending_key_used(usage: Dict[str, Any]) -> float:
        for key in ('used_amount', 'used'):
            if usage.get(key) not in (None, ''):
                return float(usage.get(key) or 0)
        return 0.0

    def check_many(self, budgets: Iterable[Dict[str, Any]], *,
                   current_amount_fn: Callable[[Dict[str, Any]], Optional[float]],
                   provider_id: str, as_of: Optional[str] = None,
                   severity_fn: Optional[Callable[[Dict[str, Any]], str]] = None,
                   threshold_pct_fn: Optional[Callable[[Dict[str, Any]], Any]] = None,
                   tolerance: float = DEFAULT_TOLERANCE) -> Dict[str, Any]:
        results: List[Dict[str, Any]] = []
        violations: List[Dict[str, Any]] = []
        blocked = False
        for budget in budgets or []:
            current = current_amount_fn(budget)
            if current is None:
                continue
            severity = severity_fn(budget) if severity_fn else 'warn'
            threshold = threshold_pct_fn(budget) if threshold_pct_fn else None
            evaluation = self.check(
                budget, current, provider_id=provider_id, as_of=as_of,
                severity=severity, threshold_pct=threshold, tolerance=tolerance)
            results.append(evaluation)
            violations.extend(evaluation['violations'])
            if evaluation['exceeded'] and evaluation['severity'] == 'block':
                blocked = True
        return {
            'budgets': results,
            'violations': violations,
            'blocked': blocked,
        }


__all__ = ['BudgetLimitService', 'DEFAULT_TOLERANCE', 'UsageProvider']
