# -*- coding: utf-8 -*-
"""FR-003：L0 跨层回调注册表单测。

覆盖:
  · register/get 往返；
  · 重复注册需显式 replace；
  · 未注册 → HookNotRegistered（明确错误，不静默降级）；
  · 启动装配（meta.server）完成后，L1 所需的 3 个 hook 均可解析。
"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.hook_registry import (  # noqa: E402
    HookAlreadyRegistered,
    HookNotRegistered,
    get_hook,
    register_hook,
    registered_hooks,
)


def test_register_and_get_roundtrip():
    register_hook('test.roundtrip', lambda: 'ok', replace=True)
    assert get_hook('test.roundtrip')() == 'ok'
    assert 'test.roundtrip' in registered_hooks()


def test_duplicate_requires_replace():
    register_hook('test.duplicate', lambda: 1, replace=True)
    with pytest.raises(HookAlreadyRegistered):
        register_hook('test.duplicate', lambda: 2)
    register_hook('test.duplicate', lambda: 2, replace=True)
    assert get_hook('test.duplicate')() == 2


def test_unregistered_raises_explicit_error():
    with pytest.raises(HookNotRegistered) as info:
        get_hook('test.never_registered')
    assert 'test.never_registered' in str(info.value)


def test_blank_inputs_rejected():
    with pytest.raises(ValueError):
        register_hook('', lambda: None)
    with pytest.raises(ValueError):
        register_hook('test.blank_impl', None)


def test_startup_registers_l1_required_hooks():
    import meta.server  # noqa: F401 - 启动装配导入上层模块完成 hook 注册

    assert callable(get_hook('case_executor.maintenance'))
    assert callable(get_hook('case_executor.task_exception'))
    stage = get_hook('task_stage')
    assert callable(stage.resolve_stage)
    assert callable(stage.settle_auto)

    # P2：L3→L4 库存/分包端口（meta/api/wiring 注册）
    assert callable(get_hook('inventory.reservation'))
    assert callable(get_hook('inventory.availability'))
    assert callable(get_hook('inventory.sequence'))
    assert callable(get_hook('subcontract.service'))

    # P3：L4→L3 端口
    assert callable(get_hook('work.order_service'))
    assert callable(get_hook('asset.lifecycle'))
