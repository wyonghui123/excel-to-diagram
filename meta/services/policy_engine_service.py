# -*- coding: utf-8 -*-
"""平台政策规则引擎与快照冻结（PF-08）。

职责：
  · 政策头匹配（生效期、范围、优先级排序）；
  · 可插拔规则求值器注册表（RuleEvaluator Protocol），平台不内置费用业务规则类型；
  · 提交期快照冻结（内容摘要 + 只读副本，由业务服务写入单据）。
复用：policy_snapshot.py（结构校验版本号）、rule_decisions.py（判定结果词表）。
"""
from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Protocol, Tuple, runtime_checkable

from meta.core.domain_repo import dumps_json, fetch_all, parse_json


@runtime_checkable
class RuleEvaluator(Protocol):
    rule_type: str

    def evaluate(self, ds, policy: Dict[str, Any], rule: Dict[str, Any],
                 context: Dict[str, Any]) -> 'RuleResult':
        ...


@dataclass(frozen=True)
class RuleResult:
    """通用规则求值结果（平台只承载结论，不解释业务语义）。"""

    rule_type: str
    rule_code: str = ''
    decision: str = 'skip'  # pass / hit / skip / error
    severity: str = ''
    message: str = ''
    data: Dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return {
            'rule_type': self.rule_type,
            'rule_code': self.rule_code,
            'decision': self.decision,
            'severity': self.severity,
            'message': self.message,
            'data': dict(self.data or {}),
        }


_REGISTRY: Dict[str, Any] = {}
_REGISTRY_LOCK = threading.Lock()


def register_evaluator(evaluator: Any) -> None:
    """注册规则求值器（实例须实现 RuleEvaluator 协议）。"""
    rule_type = str(getattr(evaluator, 'rule_type', '') or '').strip()
    if not rule_type:
        raise ValueError('RuleEvaluator.rule_type 必填')
    if not hasattr(evaluator, 'evaluate'):
        raise TypeError('RuleEvaluator 缺少 evaluate 方法')
    with _REGISTRY_LOCK:
        _REGISTRY[rule_type] = evaluator


def get_evaluator(rule_type: str) -> Optional[Any]:
    return _REGISTRY.get(str(rule_type or ''))


def registered_rule_types() -> List[str]:
    with _REGISTRY_LOCK:
        return sorted(_REGISTRY)


def clear_evaluators() -> None:
    with _REGISTRY_LOCK:
        _REGISTRY.clear()


class PolicyEngineService:
    """按 BO 配置驱动政策匹配/规则求值/快照冻结的通用引擎。

    业务域提供：policy/rule 表名、范围匹配器、维度过滤、序列化函数；
    引擎不硬编码费用字段与规则类型。
    """

    def __init__(
        self,
        ds,
        *,
        policy_table: str,
        rule_table: str,
        scope_rank: Optional[Dict[str, int]] = None,
        scope_matchers: Optional[Dict[str, Callable[[Dict[str, Any], Dict[str, Any]], bool]]] = None,
        context_resolver: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        rule_filter: Optional[Callable[[Dict[str, Any], Dict[str, Any]], bool]] = None,
        policy_serializer: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        rule_serializer: Optional[Callable[[Dict[str, Any], Dict[str, Any]], Dict[str, Any]]] = None,
        snapshot_extras: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
        policy_id_field: str = 'id',
        policy_version_field: str = 'rule_version',
        snapshot_version_prefix: str = 'policy-snapshot/',
    ):
        self.ds = ds
        self.policy_table = policy_table
        self.rule_table = rule_table
        self.scope_rank = dict(scope_rank or {'global': 10})
        self.scope_matchers = dict(scope_matchers or {})
        self.scope_matchers.setdefault('global', lambda _policy, _ctx: True)
        self.context_resolver = context_resolver
        self.rule_filter = rule_filter
        self.policy_serializer = policy_serializer or (lambda policy: {
            'id': policy.get('id'), 'code': policy.get('code'),
            'name': policy.get('name'), 'scope_type': policy.get('scope_type'),
            'scope_id': policy.get('scope_id'),
            'effective_from': policy.get('effective_from'),
            'effective_to': policy.get('effective_to'),
        })
        self.rule_serializer = rule_serializer or (lambda rule, policy: {
            'id': int(rule['id']), 'policy_id': int(policy['id']),
            'policy_code': policy.get('code'), 'rule_code': rule.get('rule_code'),
            'rule_type': rule.get('rule_type'),
            'expense_category_id': rule.get('expense_category_id'),
            'limit_amount': rule.get('limit_amount'),
            'limit_unit': rule.get('limit_unit'),
            'currency_id': rule.get('currency_id'),
            'severity': rule.get('severity'),
            'params': parse_json(rule.get('params'), {}) or {},
            'priority': rule.get('priority'),
        })
        self.snapshot_extras = snapshot_extras
        self.policy_id_field = policy_id_field
        self.policy_version_field = policy_version_field
        self.snapshot_version_prefix = snapshot_version_prefix

    # ── 匹配 ─────────────────────────────────────────────────────────────
    def scope_matches(self, policy: Dict[str, Any], context: Dict[str, Any]) -> bool:
        scope_type = str(policy.get('scope_type') or 'global')
        matcher = self.scope_matchers.get(scope_type)
        if matcher is None:
            return False
        return bool(matcher(policy, context))

    def _resolve_context(self, context: Dict[str, Any]) -> Dict[str, Any]:
        resolved = dict(context or {})
        if self.context_resolver:
            resolved = self.context_resolver(resolved) or resolved
        return resolved

    def match_policies(self, context: Optional[Dict[str, Any]] = None,
                       *, as_of: Optional[str] = None, **context_kwargs) -> List[Dict[str, Any]]:
        ctx = dict(context or {})
        ctx.update({k: v for k, v in context_kwargs.items() if v is not None})
        ctx = self._resolve_context(ctx)
        as_of_date = str(as_of or ctx.get('as_of') or '')[:10]
        if not as_of_date:
            from meta.core.domain_repo import today_iso
            as_of_date = today_iso()
        rows = fetch_all(
            self.ds,
            "SELECT * FROM %s WHERE status = 'active' AND effective_from <= ? "
            "AND (effective_to IS NULL OR effective_to = '' OR effective_to >= ?)"
            % self.policy_table,
            (as_of_date, as_of_date), self.policy_table)
        matched = [row for row in rows if self.scope_matches(row, ctx)]
        matched.sort(key=lambda row: (
            -int(self.scope_rank.get(row.get('scope_type') or 'global', 0)),
            -len(str(row.get('effective_from') or '')),
            -int(row.get(self.policy_id_field) or 0),
        ))
        return matched

    def list_rules(self, policy: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = fetch_all(
            self.ds,
            'SELECT * FROM %s WHERE policy_id = ? ORDER BY priority ASC, id ASC'
            % self.rule_table,
            (int(policy[self.policy_id_field]),), self.rule_table)
        return [row for row in rows if row.get('status') == 'active']

    # ── 快照冻结 ─────────────────────────────────────────────────────────
    def build_snapshot(self, context: Optional[Dict[str, Any]] = None, *,
                       as_of: Optional[str] = None,
                       version_prefix: Optional[str] = None,
                       **context_kwargs) -> Tuple[Optional[int], Dict[str, Any]]:
        version_prefix = version_prefix or self.snapshot_version_prefix
        ctx = self._resolve_context({**(context or {}), **{
            k: v for k, v in context_kwargs.items() if v is not None}})
        requested_as_of = str(as_of or ctx.get('as_of') or '')[:10]
        matched = self.match_policies(ctx, as_of=requested_as_of or None)
        matched_sorted = sorted(matched, key=lambda policy: (
            -int(self.scope_rank.get(policy.get('scope_type') or 'global', 0)),
            -int(str(policy.get('effective_from') or '0000').replace('-', '') or 0),
            -int(policy.get(self.policy_id_field) or 0),
        ))
        matched_meta: List[Dict[str, Any]] = []
        rules_snapshot: List[Dict[str, Any]] = []
        scope_by_policy: Dict[Any, str] = {}
        for policy in matched_sorted:
            meta = self.policy_serializer(policy)
            matched_meta.append(meta)
            scope_by_policy[meta.get('id')] = policy.get('scope_type') or 'global'
            for rule in self.list_rules(policy):
                rule['params'] = parse_json(rule.get('params'), {}) or {}
                if self.rule_filter and not self.rule_filter(rule, ctx):
                    continue
                rules_snapshot.append(self.rule_serializer(rule, policy))
        rules_snapshot.sort(key=lambda item: (
            -int(self.scope_rank.get(
                scope_by_policy.get(item.get('policy_id'), 'global'), 0)),
            int(item.get('priority') or 100),
            int(item.get('id') or 0),
        ))
        primary_id = (int(matched_sorted[0][self.policy_id_field])
                      if matched_sorted else None)
        digest = hashlib.sha1(
            dumps_json({'policies': matched_meta, 'rules': rules_snapshot})
            .encode('utf-8')).hexdigest()[:16]
        snapshot: Dict[str, Any] = {
            'as_of': requested_as_of or None,
            'policy_id': primary_id,
            'matched_policies': matched_meta,
            'rules': rules_snapshot,
            self.policy_version_field: '%s%s' % (version_prefix, digest),
        }
        if self.snapshot_extras:
            snapshot.update(self.snapshot_extras(ctx) or {})
        return primary_id, snapshot

    # ── 规则求值 ─────────────────────────────────────────────────────────
    def evaluate_rule(self, policy: Dict[str, Any], rule: Dict[str, Any],
                      context: Optional[Dict[str, Any]] = None,
                      *, evaluator: Optional[Any] = None) -> RuleResult:
        rule_type = str(rule.get('rule_type') or '')
        evaluator = evaluator or get_evaluator(rule_type)
        if evaluator is None:
            return RuleResult(
                rule_type=rule_type,
                rule_code=str(rule.get('rule_code') or ''),
                decision='skip',
                message='no evaluator registered for rule_type=%s' % rule_type)
        result = evaluator.evaluate(self.ds, policy, rule, dict(context or {}))
        if not isinstance(result, RuleResult):
            raise TypeError('RuleEvaluator.evaluate 必须返回 RuleResult')
        return result

    def evaluate(self, policy: Dict[str, Any], rules: Optional[List[Dict[str, Any]]] = None,
                 context: Optional[Dict[str, Any]] = None) -> List[RuleResult]:
        items = list(self.list_rules(policy) if rules is None else rules)
        return [self.evaluate_rule(policy, rule, context) for rule in items]


__all__ = [
    'PolicyEngineService', 'RuleEvaluator', 'RuleResult', 'clear_evaluators',
    'get_evaluator', 'register_evaluator', 'registered_rule_types',
]
