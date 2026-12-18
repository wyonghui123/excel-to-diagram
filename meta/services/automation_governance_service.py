# -*- coding: utf-8 -*-
"""平台 AI 辅助审核与自动化治理（PF-10）。

配置唯一归属：
  · 自动化开关（模式、置信度阈值）只在 control_parameter_defs 定义/默认值一处；
  · 自动通过金额/类别白名单、抽检规则与比例只由业务政策规则承载（PF-08 求值器配置）；
  · 本模块常量仅作为「control_parameter_defs 表缺失」时的测试兜底，不是第二份业务配置。

治理契约：
  · AI 只输出建议 / finding / draft，不直接写业务状态与金额；
  · 自动决策写入唯一决策台账（复用 audit_logs 结构化 new_value：输入快照、规则命中、
    结果、是否抽检、人工复核要求），展示口径从台账投影。
"""
from __future__ import annotations

import json
import random
from typing import Any, Callable, Dict, Iterable, List, Optional

from meta.core.domain_repo import audit, fetch_all, get_param, parse_json

AUTOMATION_MODES = ('suggest', 'half_auto', 'full_auto')
# 仅当 control_parameter_defs 缺失时的兜底值（真源见迁移/YAML seed）
_FALLBACK_MODE = 'suggest'
_FALLBACK_CONFIDENCE_THRESHOLD = 0.6
MODE_PARAM_CODE = 'expense_automation_mode'
CONFIDENCE_PARAM_CODE = 'expense_ai_confidence_threshold'
LEDGER_ACTION = 'automation_auto_approve'


class AutomationGovernanceService:
    def __init__(self, ds, *, object_type: str = 'expense_claim',
                 ledger_action: str = LEDGER_ACTION):
        self.ds = ds
        self.object_type = object_type
        self.ledger_action = ledger_action

    # ── 配置读取（唯一来源：控制参数 / 政策规则）────────────────────────
    def get_mode(self) -> str:
        mode = str(get_param(self.ds, MODE_PARAM_CODE, _FALLBACK_MODE)
                   or _FALLBACK_MODE).lower()
        return mode if mode in AUTOMATION_MODES else _FALLBACK_MODE

    def get_confidence_threshold(self) -> float:
        raw = get_param(self.ds, CONFIDENCE_PARAM_CODE,
                        _FALLBACK_CONFIDENCE_THRESHOLD)
        try:
            return float(raw)
        except (TypeError, ValueError):
            return _FALLBACK_CONFIDENCE_THRESHOLD

    def resolve_config(self) -> Dict[str, Any]:
        return {
            'mode': self.get_mode(),
            'confidence_threshold': self.get_confidence_threshold(),
        }

    # ── 抽样（可注入随机源）──────────────────────────────────────────────
    @staticmethod
    def _rule_params(rule: Dict[str, Any]) -> Dict[str, Any]:
        params = rule.get('params') or {}
        if not isinstance(params, dict):
            params = parse_json(params, {}) or {}
        return params

    @classmethod
    def sampling_rule(cls, rules: Iterable[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        return next((rule for rule in (rules or [])
                     if rule.get('rule_type') in ('audit_sampling_rate', 'audit_sampling')),
                    None)

    @classmethod
    def sampling_rate(cls, rule: Optional[Dict[str, Any]]) -> float:
        if not rule:
            return 0.0
        params = cls._rule_params(rule)
        raw = params.get('rate', rule.get('limit_amount'))
        try:
            rate = float(raw) if raw not in (None, '') else 0.0
        except (TypeError, ValueError):
            rate = 0.0
        if rate > 1:
            rate = rate / 100.0
        return rate

    @classmethod
    def draw_random(cls, *, random_value: Optional[float] = None,
                    random_source: Optional[Any] = None) -> float:
        if random_value is not None:
            return float(random_value)
        if random_source is None:
            return random.random()
        if callable(random_source):
            return float(random_source())
        if hasattr(random_source, 'random'):
            return float(random_source.random())
        return float(random_source)

    def should_sample(self, rules: Iterable[Dict[str, Any]], *,
                      random_value: Optional[float] = None,
                      random_source: Optional[Any] = None) -> bool:
        rule = self.sampling_rule(rules)
        if not rule:
            return False
        rate = self.sampling_rate(rule)
        roll = self.draw_random(random_value=random_value,
                                random_source=random_source)
        return roll < rate

    # ── 决策台账 ─────────────────────────────────────────────────────────
    def record_decision(self, *, object_id: Any, result: Dict[str, Any],
                        sampled: bool = False,
                        input_snapshot: Optional[Dict[str, Any]] = None,
                        rule_hits: Optional[List[Dict[str, Any]]] = None,
                        manual_review_required: Optional[bool] = None,
                        actor: Any = None,
                        extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        decision_payload: Dict[str, Any] = {
            'decision': result.get('decision'),
            'mode': result.get('mode'),
            'reason': result.get('reason'),
            'sampled': bool(sampled),
            'eligible': bool(result.get('eligible')),
            'confidence_threshold': result.get('confidence_threshold'),
            'manual_review_required': bool(
                manual_review_required if manual_review_required is not None
                else (sampled or result.get('audit_required'))),
            'input_snapshot': input_snapshot or {},
            'rule_hits': rule_hits or [],
            'result': {
                'decision': result.get('decision'),
                'reason': result.get('reason'),
                'audit_required': result.get('audit_required'),
                'open_findings': result.get('open_findings'),
                'max_severity': result.get('max_severity'),
            },
        }
        if extra:
            decision_payload.update(extra)
        audit(self.ds, self.object_type, int(object_id or 0), self.ledger_action,
              after=decision_payload, actor=actor or 'automation')
        return decision_payload

    def list_decisions(self, object_id: Any) -> List[Dict[str, Any]]:
        if not self._table_exists('audit_logs'):
            return []
        rows = fetch_all(
            self.ds,
            'SELECT * FROM audit_logs WHERE object_type = ? AND object_id = ? '
            'AND action = ? ORDER BY id ASC',
            (self.object_type, int(object_id or 0), self.ledger_action))
        decisions: List[Dict[str, Any]] = []
        for row in rows:
            payload = parse_json(row.get('new_value'), {}) or {}
            payload['_audit_id'] = int(row.get('id') or 0)
            payload['_created_at'] = row.get('created_at')
            decisions.append(payload)
        return decisions

    def latest_decision(self, object_id: Any) -> Optional[Dict[str, Any]]:
        rows = self.list_decisions(object_id)
        return rows[-1] if rows else None

    def rebuild_decision_view(self, object_id: Any) -> Dict[str, Any]:
        """从唯一决策台账重建展示口径（不依赖任何无来源结论字段）。"""
        latest = self.latest_decision(object_id)
        if not latest:
            return {'object_type': self.object_type, 'object_id': int(object_id or 0),
                    'decision': None, 'mode': None, 'sampled': False,
                    'manual_review_required': False, 'decisions': 0}
        return {
            'object_type': self.object_type,
            'object_id': int(object_id or 0),
            'decision': latest.get('decision'),
            'mode': latest.get('mode'),
            'reason': latest.get('reason'),
            'sampled': bool(latest.get('sampled')),
            'manual_review_required': bool(latest.get('manual_review_required')),
            'confidence_threshold': latest.get('confidence_threshold'),
            'rule_hits': latest.get('rule_hits') or [],
            'decisions': len(self.list_decisions(object_id)),
        }

    def _table_exists(self, table: str) -> bool:
        from meta.core.domain_repo import table_exists
        return table_exists(self.ds, table)


__all__ = [
    'AUTOMATION_MODES', 'AutomationGovernanceService', 'CONFIDENCE_PARAM_CODE',
    'LEDGER_ACTION', 'MODE_PARAM_CODE',
]
