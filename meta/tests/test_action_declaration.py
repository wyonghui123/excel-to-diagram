# -*- coding: utf-8 -*-
"""[P2-M1 2026-11-22] 动作运行期声明（action_runtime）测试。

覆盖：
  1. 试点 9 个动作全部由 YAML 声明（receipt 5 + purchase_order 4）；
  2. 注册结果与迁移前的 Python 注册块等价（object_type / 权限 / 治理 / schema）；
  3. handler 的 module:function 引用可导入；
  4. 顺序确定性（两次加载一致）；
  5. 重复 action_ref / 未知键在加载期即报错。
"""
import importlib

import pytest

pytestmark = pytest.mark.unit

from meta.core.action_runtime_loader import (
    ActionRuntimeDeclaration,
    DeclarationError,
    load_declarations,
    resolve_handler,
)

EXPECTED_ACTIONS = {
    'receipt.create_from_schedule',
    'receipt.create_vendor_return',
    'receipt.post',
    'receipt.reverse',
    'receipt.cancel',
    'purchase_order.approve',
    'purchase_order.reject',
    'purchase_order.create_from_requisition',
    'purchase_order.create_internal_so',
}


class _Recorder:
    """最小 registry 替身：只记录 register 入参，避免污染全局单例。"""

    def __init__(self):
        self.calls = {}

    def register(self, action_id, handler, **kwargs):
        self.calls[action_id] = dict(kwargs, handler=handler)
        return self


def _register_into_recorder():
    from meta.services.bo_action_registrations import _register_declared

    recorder = _Recorder()
    count = _register_declared(recorder)
    return recorder, count


def test_declarations_cover_m1_actions():
    declared = {d.action_ref for d in load_declarations()}
    assert EXPECTED_ACTIONS <= declared


def test_order_is_deterministic():
    first = [d.action_ref for d in load_declarations()]
    second = [d.action_ref for d in load_declarations()]
    assert first == second


def test_handlers_are_importable():
    for declaration in load_declarations():
        # [P4-2] 无 handler 的动作由通用执行器接管（目标态/门控来自 transitions）
        if declaration.is_generic:
            continue
        # [P4-6] service 调用型声明：校验服务与方法可解析（加载期只校验形态）
        if declaration.is_service:
            spec = declaration.service_spec()
            module_path, _, attr = spec['service'].partition(':')
            service = getattr(importlib.import_module(module_path), attr)
            assert callable(getattr(service, spec['method'], None))
            continue
        assert callable(resolve_handler(declaration.handler_ref))


def test_register_result_matches_legacy_contract():
    recorder, count = _register_into_recorder()
    assert count == len(recorder.calls)
    assert EXPECTED_ACTIONS <= set(recorder.calls)

    post = recorder.calls['receipt.post']
    assert post['object_type'] == 'receipt'
    assert post['permission_required'] == 'receipt:post'
    assert post['governance'] == 'audit'
    assert post['idempotent'] is True
    assert post['output_schema']['properties']['receipt_no'] == {'type': 'string'}

    vendor_return = recorder.calls['receipt.create_vendor_return']
    assert vendor_return['input_schema']['required'] == ['receipt_id']
    assert vendor_return['idempotent'] is False

    requisition = recorder.calls['purchase_order.create_from_requisition']
    assert requisition['object_type'] == 'purchase_order'
    assert requisition['governance'] == 'audit_scope'
    assert requisition['org_scope'] == {'param_field': 'org_id'}
    assert requisition['input_schema']['required'] == ['requisition_id']

    internal_so = recorder.calls['purchase_order.create_internal_so']
    assert internal_so['permission_required'] == 'sales_order:create'
    assert internal_so['idempotent'] is True

    approve = recorder.calls['purchase_order.approve']
    assert approve['output_schema']['properties']['success'] == {'type': 'boolean'}


def _write_yaml(path, action_ref):
    path.write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: {0}\n'
        '    handler: meta.services.receipt_actions:post_handler\n'.format(action_ref),
        encoding='utf-8')


def test_duplicate_action_ref_rejected(tmp_path):
    _write_yaml(tmp_path / 'a.yaml', 'demo.post')
    _write_yaml(tmp_path / 'b.yaml', 'demo.post')
    with pytest.raises(DeclarationError, match='重复声明'):
        load_declarations(tmp_path)


def test_unknown_item_key_rejected(tmp_path):
    (tmp_path / 'a.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.post\n'
        '    handler: meta.services.receipt_actions:post_handler\n'
        '    permision: demo:post\n',
        encoding='utf-8')
    with pytest.raises(DeclarationError, match='未知键'):
        load_declarations(tmp_path)


def test_missing_handler_rejected(tmp_path):
    (tmp_path / 'a.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.post\n'
        '    handler: meta.services.receipt_actions:not_exists\n',
        encoding='utf-8')
    with pytest.raises(DeclarationError, match='不可调用'):
        resolve_handler(load_declarations(tmp_path)[0].handler_ref)


# ── [P4-5a 2026-11-23] T9 ui_hints ────────────────────────────────────────

PILOT_UI_HINTS = {'refresh': ['header', 'list'], 'toast': '状态已更新'}


def test_ui_hints_declared_on_pilot_actions():
    declarations = {d.action_ref: d for d in load_declarations()}
    assert declarations['service_request.approve'].ui_hints == PILOT_UI_HINTS
    assert declarations['purchase_order.approve'].ui_hints == PILOT_UI_HINTS
    # 未声明的动作不得凭空出现该键
    assert declarations['service_request.reject'].ui_hints == {}


def _declaration(handler_ref, ui_hints=None):
    kwargs = {} if ui_hints is None else {'ui_hints': ui_hints}
    return ActionRuntimeDeclaration(
        action_ref='demo.post',
        handler_ref=handler_ref,
        object_type='demo',
        kwargs=kwargs,
        source='test',
    )


def test_ui_hints_injected_on_success():
    # action_kernel.success 作替身 handler：data 即入参，便于断言注入结果
    recorder = _Recorder()
    _declaration('meta.core.action_kernel:success',
                 {'toast': 'ok'}).register_into(recorder)
    result = recorder.calls['demo.post']['handler']({'id': 1}, None)
    assert result == {'success': True, 'data': {'id': 1, 'ui_hints': {'toast': 'ok'}}}
    # ui_hints 不进注册表元数据
    assert 'ui_hints' not in recorder.calls['demo.post']


def test_ui_hints_absent_keeps_receipt_shape():
    recorder = _Recorder()
    _declaration('meta.core.action_kernel:success').register_into(recorder)
    result = recorder.calls['demo.post']['handler']({'id': 1}, None)
    assert result == {'success': True, 'data': {'id': 1}}


def test_ui_hints_not_injected_on_failure():
    recorder = _Recorder()
    _declaration('meta.core.action_kernel:failure',
                 {'toast': 'ok'}).register_into(recorder)
    result = recorder.calls['demo.post']['handler']('boom', 'E_X')
    assert result['success'] is False
    assert result['data'] is None
    assert 'ui_hints' not in result


def test_ui_hints_unknown_key_rejected(tmp_path):
    (tmp_path / 'a.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.post\n'
        '    ui_hints:\n'
        '      reload: [list]\n',
        encoding='utf-8')
    with pytest.raises(DeclarationError, match='ui_hints 含未知键'):
        load_declarations(tmp_path)


def test_ui_hints_invalid_refresh_rejected(tmp_path):
    (tmp_path / 'a.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.post\n'
        '    ui_hints:\n'
        '      refresh: [sidebar]\n',
        encoding='utf-8')
    with pytest.raises(DeclarationError, match='未知刷新面'):
        load_declarations(tmp_path)


def test_ui_hints_toast_too_long_rejected(tmp_path):
    (tmp_path / 'a.yaml').write_text(
        'id: demo\n'
        'action_runtime:\n'
        '  - action_ref: demo.post\n'
        '    ui_hints:\n'
        '      toast: "{0}"\n'.format('x' * 101),
        encoding='utf-8')
    with pytest.raises(DeclarationError, match='长度不得超过 100'):
        load_declarations(tmp_path)
