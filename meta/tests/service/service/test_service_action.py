# -*- coding: utf-8 -*-
"""service 调用型动作（P4-6 / spec §16.2.2）单元测试。"""
import textwrap

import pytest

from meta.core.action_runtime_loader import DeclarationError, load_declarations
from meta.core.service_action import make_handler

SERVICE = 'meta.tests.service.service.test_service_action:DemoService'


class DemoFailure(Exception):
    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


class DemoService:
    """测试替身：无必填构造参数，方法覆盖成功/领域异常/未知异常。"""

    def ping(self, demo_id=None, actor=None, note=None):
        return {'demo_id': demo_id, 'actor': actor, 'note': note, 'no': 'DM-1'}

    def boom(self, demo_id=None):
        raise DemoFailure('坏掉了', 'DEMO_FAIL')

    def crash(self, demo_id=None):
        raise RuntimeError('意外的错误')


def _load(tmp_path, item):
    path = tmp_path / 'demo.yaml'
    path.write_text(textwrap.dedent(item), encoding='utf-8')
    return load_declarations(tmp_path)


def _decl(tmp_path, extra=''):
    return _load(tmp_path, """
        id: demo
        action_runtime:
          - action_ref: demo.ping
            service: "{service}"
            method: ping
            arg_map:
              demo_id: "{{id}}"
              actor: "{{actor}}"
            success_message: "{{no}} 完成"
        {extra}
    """.format(service=SERVICE, extra=extra))[0]


def _handler(decl):
    return make_handler(decl.object_type, decl.action_ref, decl.service_spec())


def test_service_declaration_loaded(tmp_path):
    decl = _decl(tmp_path)
    assert decl.is_service is True
    assert decl.is_generic is False
    assert decl.service_spec()['method'] == 'ping'


def test_handler_and_service_conflict(tmp_path):
    with pytest.raises(DeclarationError):
        _load(tmp_path, """
            id: demo
            action_runtime:
              - action_ref: demo.ping
                handler: meta.core.service_action:make_handler
                service: "{service}"
                method: ping
        """.format(service=SERVICE))


def test_missing_method_rejected(tmp_path):
    with pytest.raises(DeclarationError):
        _load(tmp_path, """
            id: demo
            action_runtime:
              - action_ref: demo.ping
                service: "{service}"
        """.format(service=SERVICE))


def test_bad_service_ref_rejected(tmp_path):
    with pytest.raises(DeclarationError):
        _load(tmp_path, """
            id: demo
            action_runtime:
              - action_ref: demo.ping
                service: "demo_service"
                method: ping
        """)


def test_private_method_rejected(tmp_path):
    with pytest.raises(DeclarationError):
        _load(tmp_path, """
            id: demo
            action_runtime:
              - action_ref: demo.ping
                service: "{service}"
                method: _ping
        """.format(service=SERVICE))


def test_unknown_placeholder_rejected(tmp_path):
    with pytest.raises(DeclarationError):
        _load(tmp_path, """
            id: demo
            action_runtime:
              - action_ref: demo.ping
                service: "{service}"
                method: ping
                arg_map:
                  demo_id: "{{unknown}}"
        """.format(service=SERVICE))


def test_invoke_success(tmp_path):
    handler = _handler(_decl(tmp_path))
    result = handler({'demo_id': 7, 'actor': 'u1'}, None)
    assert result['success'] is True
    assert result['data']['demo_id'] == 7
    assert result['data']['actor'] == 'u1'
    assert result['message'] == 'DM-1 完成'


def test_missing_target_id(tmp_path):
    handler = _handler(_decl(tmp_path))
    result = handler({}, None)
    assert result['success'] is False
    assert result['code'] == 'INVALID_ARGUMENT'


def test_domain_error_mapped(tmp_path):
    decl = _load(tmp_path, """
        id: demo
        action_runtime:
          - action_ref: demo.boom
            service: "{service}"
            method: boom
            error_map: {{DEMO_FAIL: DEMO_MAPPED}}
    """.format(service=SERVICE))[0]
    result = _handler(decl)({'demo_id': 1}, None)
    assert result['success'] is False
    assert result['code'] == 'DEMO_MAPPED'


def test_domain_error_passthrough(tmp_path):
    decl = _load(tmp_path, """
        id: demo
        action_runtime:
          - action_ref: demo.boom
            service: "{service}"
            method: boom
    """.format(service=SERVICE))[0]
    result = _handler(decl)({'demo_id': 1}, None)
    assert result['success'] is False
    assert result['code'] == 'DEMO_FAIL'


def test_unknown_error_reraised(tmp_path):
    decl = _load(tmp_path, """
        id: demo
        action_runtime:
          - action_ref: demo.crash
            service: "{service}"
            method: crash
    """.format(service=SERVICE))[0]
    with pytest.raises(RuntimeError):
        _handler(decl)({'demo_id': 1}, None)
