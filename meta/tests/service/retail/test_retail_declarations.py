# -*- coding: utf-8 -*-
"""零售 R1.5：R1 三张表的动作 / 守卫登记契约（D-R32）。

依据: docs/specs/spec-retail-module-scope-2026-12-13.md §12.7.3 / §12.7.4

校验：
  1. 9 个 R1 动作在 ``action_runtime`` 声明，handler 可解析，权限码为 ``retail:*``；
  2. ``actions[]`` 与 ``action_runtime`` 动作集一致，且都声明了授权权限码；
  3. ``guards[]`` 全部指向已注册守卫（加载期 fail-closed 不会误报）。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core import yaml_compat as yaml  # noqa: E402
from meta.core.action_runtime_loader import (  # noqa: E402
    load_declarations, resolve_handler,
)
from meta.core.declaration_refs import validate_guard_references  # noqa: E402

SCHEMA_DIR = Path(__file__).resolve().parents[3] / 'schemas'

R1_SCHEMAS = (
    'store_shifts.yaml',
    'store_shift_declarations.yaml',
    'cash_drawer_sessions.yaml',
)

RETAIL_ACTIONS = {
    'store_shift.open', 'store_shift.suspend', 'store_shift.resume',
    'store_shift.blind_close', 'store_shift.close', 'store_shift.void',
    'store_shift_declaration.add',
    'cash_drawer_session.open', 'cash_drawer_session.close',
}


def _load(name):
    return yaml.safe_load((SCHEMA_DIR / name).read_text(encoding='utf-8')) or {}


def test_r1_actions_declared_and_handlers_resolvable():
    declared = {item.action_ref: item for item in load_declarations()}
    assert RETAIL_ACTIONS <= set(declared)
    for action_ref in RETAIL_ACTIONS:
        declaration = declared[action_ref]
        assert declaration.handler_ref, '%s 缺 handler' % action_ref
        assert callable(resolve_handler(declaration.handler_ref))
        permission = declaration.kwargs.get('permission_required') or ''
        assert permission.startswith('retail:'), (
            '%s 权限码未按 retail:<动作> 登记：%r' % (action_ref, permission))


def test_actions_match_action_runtime():
    """``actions[]``（前端按钮）与 ``action_runtime``（后端注册）动作集一致。"""
    for name in R1_SCHEMAS:
        data = _load(name)
        actions = {item.get('action_ref') for item in data.get('actions') or []}
        runtime = {item.get('action_ref')
                   for item in data.get('action_runtime') or []}
        assert actions, '%s 未声明 actions[]' % name
        assert actions == runtime, '%s actions 与 action_runtime 不一致' % name
        for item in data.get('actions') or []:
            permission = ((item.get('authorization') or {})
                          .get('permission') or '')
            assert permission.startswith('retail:'), (
                '%s 动作 %s 缺 retail:* 权限码'
                % (name, item.get('action_ref')))


def test_guards_are_declared_and_registered():
    for name in R1_SCHEMAS:
        data = _load(name)
        assert data.get('guards'), '%s 未声明 guards[]' % name
        assert validate_guard_references(data, source=name) == [], (
            '%s 声明了未实现的守卫' % name)


# ------------------------------------------------------------ R3.1 审批入口
R31_SCHEMA = 'promotions.yaml'
R31_ACTIONS = {
    'promotion.submit_approval', 'promotion.approve', 'promotion.reject',
    'promotion.publish', 'promotion.revoke',
}


def test_promotion_approval_entry_declared():
    """R3.1：促销提交审批 / 审批通过 / 驳回三件套 + `approval:` 注册。"""
    data = _load(R31_SCHEMA)
    actions = {item.get('action_ref') for item in data.get('actions') or []}
    runtime = {item.get('action_ref')
               for item in data.get('action_runtime') or []}
    assert R31_ACTIONS <= actions
    assert actions == runtime
    for item in data.get('actions') or []:
        permission = ((item.get('authorization') or {})
                      .get('permission') or '')
        assert permission.startswith('retail:'), (
            '动作 %s 缺 retail:* 权限码' % item.get('action_ref'))

    declared = {item.action_ref: item for item in load_declarations()}
    assert declared['promotion.submit_approval'].handler_ref
    assert declared['promotion.reject'].handler_ref
    approve = declared['promotion.approve']
    assert approve.is_generic
    assert approve.generic_options()['bo_status'] == 'approved'
    assert approve.generic_options()['require_status'] == ['draft']

    approval = data.get('approval') or {}
    assert approval.get('table') == 'promotions'
    assert approval.get('title_field') == 'code'
    assert approval.get('approve_permission') == 'retail:approve_promotion'
    permissions = (data.get('seeds') or {}).get('permissions') or []
    assert {'retail:submit_promotion', 'retail:approve_promotion'} \
        <= set(permissions)
