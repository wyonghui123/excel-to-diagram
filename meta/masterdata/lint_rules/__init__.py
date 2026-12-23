# -*- coding: utf-8 -*-
"""注册全部领域 lint 规则模块（导入即注册）。"""
from meta.masterdata.lint_rules import common as _common  # noqa: F401
from meta.masterdata.lint_rules import declarations as _declarations  # noqa: F401
from meta.masterdata.lint_rules import domains as _domains  # noqa: F401
from meta.masterdata.lint_rules.registry import RULES, Rule, register, rules_for  # noqa: F401
