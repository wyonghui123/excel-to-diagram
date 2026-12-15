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


# ------------------------------------------------- R4–R6 元数据遍历式契约（R-8）
RETAIL_ACTION_PREFIXES = frozenset({
    'store_shift', 'store_shift_declaration', 'cash_drawer_session',
    'store_receipt_note', 'store_stock_clearance', 'store_day_close',
    'retail_transaction', 'retail_return', 'promotion',
})


def _is_retail_action_ref(action_ref):
    text = str(action_ref or '')
    head = text.replace(':', '.').split('.')[0]
    return head in RETAIL_ACTION_PREFIXES


def _retail_action_schemas():
    """按元数据自动发现零售域动作文件，不手写表名清单。"""
    found = []
    for path in sorted(SCHEMA_DIR.glob('*.yaml')):
        data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        runtime = data.get('action_runtime') or []
        refs = [item.get('action_ref') for item in runtime
                if isinstance(item, dict)]
        if any(_is_retail_action_ref(ref) for ref in refs):
            found.append((path.name, data))
    return found


def test_all_retail_action_schemas_declared_and_consistent():
    """R-8：所有零售域 YAML 的 actions / action_runtime / guards 元数据完整。"""
    schemas = _retail_action_schemas()
    names = {name for name, _ in schemas}
    assert {
        'store_shifts.yaml', 'cash_drawer_sessions.yaml',
        'store_receipt_notes.yaml', 'store_stock_clearances.yaml',
        'store_day_closes.yaml', 'retail_transactions.yaml',
        'retail_returns.yaml', 'promotions.yaml',
    } <= names

    declared = {item.action_ref: item for item in load_declarations()}
    for name, data in schemas:
        actions = [item for item in data.get('actions') or []]
        runtime = [item for item in data.get('action_runtime') or []]
        action_refs = {item.get('action_ref') for item in actions}
        runtime_refs = {item.get('action_ref') for item in runtime}
        assert action_refs, '%s 未声明 actions[]' % name
        assert action_refs == runtime_refs, (
            '%s actions 与 action_runtime 不一致: %r'
            % (name, action_refs ^ runtime_refs))
        for item in actions:
            permission = ((item.get('authorization') or {})
                          .get('permission') or '')
            assert permission.startswith('retail:'), (
                '%s 动作 %s 缺 retail:* 权限码'
                % (name, item.get('action_ref')))
        for item in runtime:
            ref = item.get('action_ref')
            assert ref in declared, '%s 未在 action_runtime 加载: %s' % (name, ref)
            declaration = declared[ref]
            if declaration.handler_ref:
                assert callable(resolve_handler(declaration.handler_ref)), (
                    '%s handler 不可解析' % ref)
            else:
                assert declaration.is_generic, '%s 既无 handler 也非通用动作' % ref
            permission = (item.get('permission')
                          or declaration.kwargs.get('permission_required')
                          or '')
            assert permission.startswith('retail:'), (
                '%s 权限码未按 retail:* 登记：%r' % (ref, permission))
        assert validate_guard_references(data, source=name) == [], (
            '%s 声明了未实现的守卫' % name)
