# -*- coding: utf-8 -*-
"""兼容门面：转发 ``meta.core.backend_contracts`` / profiles / 测试登记表。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.1、§3.11.5.3 WP2.1/WP2.6

边界:
- 本模块只做 re-export，不新增逻辑；兼容期至 Phase 5（到期删除，调用方改从
  ``meta.core.backend_contracts`` 与 ``meta.core.backend_profiles`` 导入）；
- 通过模块别名让旧调用方拿到的对象就是契约核心模块（monkeypatch 契约测试依赖）；
- 本模块不得静态 import 任何后端专有模块或测试包。
"""

from __future__ import annotations

import importlib
import sys

_contracts = importlib.import_module('meta.core.backend_contracts')
_profiles = importlib.import_module('meta.core.backend_profiles')
_registry = importlib.import_module('meta.core.backend_test_registry')

for _module in (_profiles, _registry):
    for _name in getattr(_module, '__all__', ()):
        if _name == 'PROFILE':
            continue
        setattr(_contracts, _name, getattr(_module, _name))
        if _name not in _contracts.__all__:
            _contracts.__all__.append(_name)

# 旧模块级私有/派生名兼容（不在 __all__，仅保证既有属性访问不断裂）
for _name in (
    'MIN_PG_VERSION',
    'ROLE_APP',
    'ROLE_MIGRATOR',
    'ROLE_OPS',
    '_mask_dsn',
):
    setattr(_contracts, _name, getattr(_profiles, _name))

setattr(_contracts, '_SQLITE_ONLY_PATTERN_RE', _registry._SQLITE_ONLY_PATTERN_RE)

# 模块别名：后续 import 与 from meta.core import db_backends 均解析到契约核心
sys.modules[__name__] = _contracts
setattr(sys.modules['meta.core'], 'db_backends', _contracts)
