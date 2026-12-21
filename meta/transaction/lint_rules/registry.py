# -*- coding: utf-8 -*-
"""交易领域 lint 规则注册表（共享接口，规则号为 TINV-*/TQL-*/TFIN-*）。"""
from __future__ import annotations

from meta.governance.rules import RULES, Rule, issue, register, rules_for as _shared_rules_for

PREFIXES = ('TINV-', 'TQL-', 'TFIN-')


def rules_for(domain: str = '', rule_id: str = ''):
    result = [r for r in _shared_rules_for(domain=domain, rule_id=rule_id)
              if str(r.rule_id).startswith(PREFIXES)]
    return result


__all__ = ['RULES', 'Rule', 'issue', 'register', 'rules_for', 'PREFIXES']
