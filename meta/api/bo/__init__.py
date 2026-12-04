# -*- coding: utf-8 -*-
"""BO API 路由包（T13 从 meta/api/bo_api.py 拆分）。

导入本包即完成全部路由注册；`meta.api.bo_api` 作为门面 re-export。
"""
from meta.api.bo.blueprints import (  # noqa: F401
    bo_bp, meta_v2_bp, role_v2_bp, permission_rule_v2_bp, permission_set_v2_bp,
)
from meta.api.bo import common  # noqa: F401
from meta.api.bo import helpers  # noqa: F401
from meta.api.bo import openapi_helpers  # noqa: F401
from meta.api.bo import crud  # noqa: F401
from meta.api.bo import relations  # noqa: F401
from meta.api.bo import activity  # noqa: F401
from meta.api.bo import actions  # noqa: F401
from meta.api.bo import architecture  # noqa: F401
from meta.api.bo import meta_v2  # noqa: F401
from meta.api.bo import permissions  # noqa: F401