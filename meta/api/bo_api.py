# -*- coding: utf-8 -*-
"""BO API 门面（T13 拆分）。

路由实现已拆分至 `meta/api/bo/` 包；本模块只做 re-export，
保持 `from meta.api.bo_api import X` 与 5 个 Blueprint 名的原有导入路径不变。
"""
from meta.api import bo as _bo  # noqa: F401  触发子模块导入与路由注册
from meta.api.bo.blueprints import (  # noqa: F401
    bo_bp, meta_v2_bp, role_v2_bp, permission_rule_v2_bp, permission_set_v2_bp,
)
from meta.api.bo.common import *  # noqa: F401,F403
from meta.api.bo.helpers import *  # noqa: F401,F403
from meta.api.bo.openapi_helpers import *  # noqa: F401,F403
from meta.api.bo.crud import _reject_skip_generic_api_objects  # noqa: F401