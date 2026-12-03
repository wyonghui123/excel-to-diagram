# -*- coding: utf-8 -*-
"""[跨层收敛 B5 2026-12-03] 平台模块已归位 `meta.core.control_parameter_service`，此处为导入兼容壳。

`meta.services.control_parameter_service` 与 `meta.core.control_parameter_service` 指向同一模块对象，
保证既有 import、monkeypatch 与 `from ... import *` 行为不变。
"""
import sys

from meta.core import control_parameter_service as _impl

sys.modules[__name__] = _impl