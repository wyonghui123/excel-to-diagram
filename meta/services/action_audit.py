# -*- coding: utf-8 -*-
"""[跨层收敛 B5 2026-12-03] 平台模块已归位 `meta.core.action_audit`，此处为导入兼容壳。

`meta.services.action_audit` 与 `meta.core.action_audit` 指向同一模块对象，
保证既有 import、monkeypatch 与 `from ... import *` 行为不变。
"""
import sys

from meta.core import action_audit as _impl

sys.modules[__name__] = _impl