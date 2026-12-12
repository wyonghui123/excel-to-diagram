# -*- coding: utf-8 -*-
"""连接级入站协议参数（S7.A / AC-16 语义）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md §12.18

锁定三件事:
  1. ``resolve`` 精确匹配优先、回落 ``"*"``、未配置返回 ``None``；
  2. 默认值只在读取时合并（``DEFAULTS``），保存的原 JSON 不被回填；
  3. ``validate`` 的闭集 / exchangeable / exchange_scope 上界 / lines 前置条件。
"""

import pytest

from meta.core.collab_policy import (
    DEFAULTS,
    InboundPolicyError,
    resolve,
    validate,
)
from meta.core.models import MetaDocumentProfile, MetaObject, registry

pytestmark = pytest.mark.integration

EXCHANGEABLE = 'policy_exchangeable_doc'
EXCHANGEABLE_WITH_LINES = 'policy_lines_doc'
PLAIN_OBJECT = 'policy_plain_doc'


@pytest.fixture
def policy_registry():
    """临时注册 3 个对象：可交换有行 / 可交换无行 / 不可交换。"""
    original = dict(registry._objects)
    registry.register(MetaObject(
        id=EXCHANGEABLE, name='可交换（无行）', table_name='policy_exchangeable',
        exchangeable=True))
    registry.register(MetaObject(
        id=EXCHANGEABLE_WITH_LINES, name='可交换（有行）',
        table_name='policy_exchangeable_lines',
        exchangeable=True,
        document_profile=MetaDocumentProfile(line_object='policy_line'),
    ))
    registry.register(MetaObject(
        id=PLAIN_OBJECT, name='不可交换', table_name='policy_plain',
        exchangeable=False))
    try:
        yield
    finally:
        registry._objects = original


def test_resolve_exact_match_overrides_wildcard(policy_registry):
    policy = {
        '*': {'action': 'reject'},
        EXCHANGEABLE: {'action': 'accept', 'overwrite': False},
    }

    resolved = resolve(policy, EXCHANGEABLE)

    assert resolved['action'] == 'accept'
    assert resolved['overwrite'] is False


def test_resolve_falls_back_to_wildcard(policy_registry):
    resolved = resolve({'*': {'action': 'accept'}}, PLAIN_OBJECT)

    assert resolved['action'] == 'accept'


def test_resolve_returns_none_when_unconfigured(policy_registry):
    assert resolve(None, EXCHANGEABLE) is None
    assert resolve('', EXCHANGEABLE) is None
    assert resolve('{}', EXCHANGEABLE) is None
    assert resolve('not-json', EXCHANGEABLE) is None
    assert resolve('[1]', EXCHANGEABLE) is None


def test_defaults_applied_at_runtime_not_persisted(policy_registry):
    original = {'*': {'action': 'accept'}}

    saved = validate(original, None)
    resolved = resolve(original, EXCHANGEABLE)

    assert 'overwrite' not in saved['*'], '保存时不得回填默认值'
    assert DEFAULTS['overwrite'] is True
    assert resolved['overwrite'] is True


def test_validate_rejects_closed_set_violations(policy_registry):
    cases = [
        {'*': {'action': 'accept', 'unknown': 1}},
        {'*': {'action': 'defer'}},
        {'*': {'action': 'accept', 'overwrite': 'yes'}},
        {'*': {'action': 'accept', 'lines': 'sometimes'}},
        {'*': {'action': 'accept', 'lines': 'require'}},
        {},  # 空对象等价未配置，允许
    ]
    for policy in cases[:-1]:
        with pytest.raises(InboundPolicyError):
            validate(policy, None)
    assert validate(cases[-1], None) is None


def test_validate_requires_wildcard_and_exchangeable(policy_registry):
    with pytest.raises(InboundPolicyError):
        validate({EXCHANGEABLE: {'action': 'accept'}}, None)

    with pytest.raises(InboundPolicyError):
        validate({'*': {'action': 'accept'},
                  'missing_object': {'action': 'accept'}}, None)

    with pytest.raises(InboundPolicyError):
        validate({'*': {'action': 'accept'},
                  PLAIN_OBJECT: {'action': 'accept'}}, None)

    with pytest.raises(InboundPolicyError):
        validate({'*': {'action': 'accept'},
                  EXCHANGEABLE_WITH_LINES: {'action': 'accept', 'lines': 'require'}},
                 [EXCHANGEABLE])  # 超出 exchange_scope 上界

    # 有 document.line_object + 在范围内 → 通过
    assert validate({'*': {'action': 'accept'},
                     EXCHANGEABLE_WITH_LINES: {'action': 'accept', 'lines': 'require'}},
                    None)
