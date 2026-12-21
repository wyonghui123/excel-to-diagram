# -*- coding: utf-8 -*-
"""交易领域 lint 规则包（导入即注册 TINV-*/TQL-*/TFIN-* 插件）。"""
from meta.transaction.lint_rules import common as _common  # noqa: F401
from meta.transaction.lint_rules import domains as _domains  # noqa: F401
from meta.transaction.lint_rules.registry import PREFIXES, RULES, Rule, issue, register, rules_for  # noqa: F401

__all__ = ['RULES', 'PREFIXES', 'Rule', 'issue', 'register', 'rules_for']
