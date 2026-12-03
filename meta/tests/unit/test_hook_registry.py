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


def test_p4_domain_interceptors_use_shared_composition_root():
    """P4：域守卫拦截器由组合根统一装配，两条启动路径共用同一函数。"""
    import inspect

    import meta.server as server
    from meta.api import wiring
    from meta.core.app_builder import ApplicationBuilder

    assert hasattr(wiring, 'register_domain_interceptors')
    assert hasattr(wiring, 'register_bo_actions')
    assert 'register_domain_interceptors' in inspect.getsource(
        ApplicationBuilder.with_interceptors)
    # conftest 的 _safe_create_app_wrapper 会替换 create_app，
    # 原函数保存在 server._original_create_app。
    create_app = getattr(server, '_original_create_app', server.create_app)
    assert 'register_domain_interceptors' in inspect.getsource(create_app)
    assert 'register_bo_actions' in inspect.getsource(
        ApplicationBuilder.with_bo_actions)


def test_p4_register_domain_interceptors_registers_guards():
    """P4 启动冒烟：组合根函数把域守卫装到传入的框架上（不污染全局单例）。"""
    from meta.api.wiring import register_domain_interceptors

    class _FakeFramework:
        def __init__(self):
            self.interceptors = []

        def register_interceptor(self, interceptor):
            self.interceptors.append(interceptor)

    fake = _FakeFramework()
    register_domain_interceptors(fake)
    # 41 个域守卫；party 模块启用时再加 2 个（party_relation / party_account）。
    assert len(fake.interceptors) >= 41
    assert all(hasattr(item, 'priority') for item in fake.interceptors)


def test_p4_register_domain_interceptors_is_idempotent():
    """P4 护栏：同一 framework 重复装配不得把拦截器链翻倍。"""
    from meta.api.wiring import register_domain_interceptors

    class _FakeFramework:
        def __init__(self):
            self.interceptors = []

        def register_interceptor(self, interceptor):
            self.interceptors.append(interceptor)

    fake = _FakeFramework()
    register_domain_interceptors(fake)
    first = len(fake.interceptors)
    register_domain_interceptors(fake)
    assert len(fake.interceptors) == first


def test_p4_document_status_literals_reexported():
    """P4：状态字面量下沉 L0 后，receipt / shipment 仍可原路径导入。"""
    from meta.core.document_status import STATUS_POSTED, STATUS_SHIPPED
    from meta.services.receipt_service import STATUS_POSTED as receipt_posted
    from meta.services.shipment_service import STATUS_SHIPPED as shipment_shipped

    assert STATUS_POSTED == 'posted'
    assert STATUS_SHIPPED == 'shipped'
    assert receipt_posted == STATUS_POSTED
    assert shipment_shipped == STATUS_SHIPPED
