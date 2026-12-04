# -*- coding: utf-8 -*-
"""BO API 的 5 个 Blueprint 对象（T13 从 bo_api.py 拆分）。"""

from flask import Blueprint

bo_bp = Blueprint('bo_v2', __name__, url_prefix='/api/v2/bo')


meta_v2_bp = Blueprint('meta_v2', __name__, url_prefix='/api/v2/meta')


# ── Role Unified Permissions (v2) ──

role_v2_bp = Blueprint('role_v2', __name__, url_prefix='/api/v2/roles')


# ── Permission Rules (v2) ──

permission_rule_v2_bp = Blueprint('permission_rule_v2', __name__, url_prefix='/api/v2/permission-rules')


# ── [P13-T4 2026-07-20] Permission Sets (v2) — Profile 瘦化 ──
# Spec: spec-permission-system-unification-2026-07-19 §4.13 / §8.13
# FR-030: Profile 瘦化 (role = 基础身份, permission_set = 附加权限)

permission_set_v2_bp = Blueprint('permission_set_v2', __name__, url_prefix='/api/v2/permission-sets')

