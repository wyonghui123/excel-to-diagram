# -*- coding: utf-8 -*-
"""主数据领域 lint 规则注册表（兼容 re-export，共享实现位于 meta.governance.rules）。"""
from __future__ import annotations

from meta.governance.rules import RULES, Rule, issue, register, rules_for  # noqa: F401
