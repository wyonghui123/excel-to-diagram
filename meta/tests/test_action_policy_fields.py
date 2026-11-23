# -*- coding: utf-8 -*-
"""[P3-1 2026-11-23] action_runtime 执行策略字段：加载期校验与注册表默认值。"""
import pytest

from meta.core.action_runtime_loader import DeclarationError, load_declarations
from meta.core.bo_action_registry import BusinessActionMeta

_HANDLER = 'meta.core.action_kernel:inject_user_context'


def _schema(tmp_path, extra):
    (tmp_path / 'x.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.run\n'
        '    handler: {0}\n'.format(_HANDLER) + extra,
        encoding='utf-8')
    return tmp_path


def test_policy_fields_load(tmp_path):
    _schema(tmp_path, (
        '    side_effect: destructive\n'
        '    confirmation: required\n'
        '    rate_limit: {per_minute: 30, scope: tenant}\n'
        '    timeout_ms: 5000\n'
        '    exposure: [ui, agent]\n'
    ))
    declaration = load_declarations(tmp_path)[0]
    assert declaration.kwargs['side_effect'] == 'destructive'
    assert declaration.kwargs['confirmation'] == 'required'
    assert declaration.kwargs['rate_limit'] == {'per_minute': 30, 'scope': 'tenant'}
    assert declaration.kwargs['timeout_ms'] == 5000
    assert declaration.kwargs['exposure'] == ['ui', 'agent']


@pytest.mark.parametrize('extra', [
    '    side_effect: write_everything\n',
    '    confirmation: maybe\n',
    '    rate_limit: {per_minute: 0}\n',
    '    rate_limit: {per_minute: 10, scope: galaxy}\n',
    '    timeout_ms: -1\n',
    '    exposure: [ui, mobile]\n',
    '    exposure: []\n',
])
def test_invalid_policy_fields_raise(tmp_path, extra):
    _schema(tmp_path, extra)
    with pytest.raises(DeclarationError):
        load_declarations(tmp_path)


def test_registry_meta_defaults_are_backward_compatible():
    meta = BusinessActionMeta(action_id='x.run', handler=lambda: None)
    assert meta.side_effect == 'write'
    assert meta.confirmation == 'none'
    assert meta.rate_limit is None
    assert meta.timeout_ms is None
    assert meta.exposure is None


def test_declared_but_unenforced_policy_warns():
    from meta.core.action_runtime_loader import ActionRuntimeDeclaration
    from meta.tools.platform_check import collect_policies, ENFORCED_POLICIES

    # rate_limit 尚未落地（confirmation 已在 P3-1b 试点落地）
    declaration = ActionRuntimeDeclaration(
        action_ref='demo.reverse', handler_ref='m:f', object_type='demo',
        kwargs={'rate_limit': {'per_minute': 10}}, source='demo.yaml[0]')
    assert 'rate_limit' not in ENFORCED_POLICIES

    issues = collect_policies([declaration])
    assert len(issues) == 1
    assert 'rate_limit' in issues[0]['message']


def test_enforced_policy_does_not_warn():
    from meta.core.action_runtime_loader import ActionRuntimeDeclaration
    from meta.tools.platform_check import collect_policies

    declaration = ActionRuntimeDeclaration(
        action_ref='demo.reverse', handler_ref='m:f', object_type='demo',
        kwargs={'confirmation': 'required'}, source='demo.yaml[0]')
    assert collect_policies([declaration]) == []


def test_policy_check_silent_for_plain_declaration():
    from meta.core.action_runtime_loader import ActionRuntimeDeclaration
    from meta.tools.platform_check import collect_policies

    declaration = ActionRuntimeDeclaration(
        action_ref='demo.post', handler_ref='m:f', object_type='demo',
        kwargs={}, source='demo.yaml[0]')
    assert collect_policies([declaration]) == []
