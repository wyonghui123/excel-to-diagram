# -*- coding: utf-8 -*-
"""共享规则注册表（T-00）：领域规则包向同一注册表登记，runner 按 domain/rule_id 查询。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, List

from meta.governance import runtime


@dataclass
class Rule:
    rule_id: str
    domain: str
    name: str
    severity: str
    spec_ref: str
    owner: str
    check: Callable[[object], List[Dict]] = field(repr=False)


RULES: List[Rule] = []


def register(rule: Rule) -> Rule:
    RULES.append(rule)
    return rule


def rules_for(domain: str = '', rule_id: str = '') -> List[Rule]:
    result = list(RULES)
    if domain and domain != 'all':
        result = [r for r in result if r.domain == domain]
    if rule_id:
        result = [r for r in result if r.rule_id == rule_id]
    return result


def issue(rule: Rule, message: str, *, file: str = '', line: int = 0,
          object: str = '', field: str = '', fix_hint: str = '',
          severity: str = '', baseline_key: str = '') -> Dict:
    return runtime.make_issue(
        rule.rule_id, message, severity=severity or rule.severity,
        check_id=rule.rule_id, file=file, line=line, object=object, field=field,
        fix_hint=fix_hint or '按规则 %s 规格修正（%s）' % (rule.rule_id, rule.spec_ref),
        owner=rule.owner, spec_ref=rule.spec_ref,
        baseline_key=baseline_key or None)
