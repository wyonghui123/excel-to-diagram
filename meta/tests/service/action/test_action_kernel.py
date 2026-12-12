# -*- coding: utf-8 -*-
"""[P3-1 2026-11-23] Action Kernel 基础件单元测试（无 DB / 无 Flask 依赖）。"""
from contextlib import contextmanager

from meta.core import action_kernel as kernel

SPEC = kernel.ActionSpec(
    action_ref='vendor_invoice.match',
    object_type='vendor_invoice',
    id_params=('invoice_id', 'id', 'source_doc_id'),
    ok_message='匹配成功',
    missing_id_code='VI_NOT_FOUND',
)


def test_id_candidates_uses_explicit_params():
    assert SPEC.id_candidates() == ('invoice_id', 'id', 'source_doc_id')


def test_id_candidates_defaults_by_object_type():
    spec = kernel.ActionSpec(action_ref='x', object_type='transfer_order')
    assert spec.id_candidates() == ('transfer_order_id', 'id', 'source_doc_id')


def test_resolve_prefers_declared_order():
    params = {'invoice_id': 3, 'id': 2, 'source_doc_id': 1}
    assert kernel.resolve_target_id(params, SPEC) == 3


def test_resolve_falls_back_to_source_doc_id():
    assert kernel.resolve_target_id({'source_doc_id': 9}, SPEC) == 9


def test_resolve_ignores_empty_string():
    assert kernel.resolve_target_id({'invoice_id': '', 'id': 7}, SPEC) == 7


def test_resolve_missing_returns_none():
    assert kernel.resolve_target_id({}, SPEC) is None


def test_success_shape():
    assert kernel.success({'a': 1}, 'ok') == {
        'success': True, 'data': {'a': 1}, 'message': 'ok'}


def test_failure_shape_keeps_code():
    assert kernel.failure('bad', 'VI_X') == {
        'success': False, 'data': None, 'message': 'bad', 'code': 'VI_X'}


def test_failure_default_code():
    assert kernel.failure('bad')['code'] == kernel.DEFAULT_ERROR_CODE


def test_run_success_passes_id_and_message(monkeypatch):
    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)
    seen = {}

    def fn(target_id):
        seen['id'] = target_id
        return {'matched': True}

    result = kernel.run(SPEC, {'invoice_id': 5}, fn)
    assert seen['id'] == 5
    assert result == {'success': True, 'data': {'matched': True}, 'message': '匹配成功'}


def test_run_missing_id_short_circuits(monkeypatch):
    injected = []
    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: injected.append(1))
    result = kernel.run(SPEC, {}, lambda _id: {'should': 'not run'})
    assert result['code'] == 'VI_NOT_FOUND'
    assert injected == []


def test_run_domain_error_maps_rule(monkeypatch):
    class DomainError(Exception):
        rule = 'VI_NOT_MATCHED'

    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)

    def fn(_id):
        raise DomainError('未匹配')

    result = kernel.run(SPEC, {'id': 1}, fn, domain_errors=(DomainError,))
    assert result == {
        'success': False, 'data': None, 'message': '未匹配', 'code': 'VI_NOT_MATCHED'}


def test_run_unexpected_error_becomes_failure(monkeypatch):
    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)

    def fn(_id):
        raise RuntimeError('boom')

    result = kernel.run(SPEC, {'id': 1}, fn)
    assert result['success'] is False
    assert result['code'] == kernel.DEFAULT_ERROR_CODE


def test_run_wraps_transaction(monkeypatch):
    events = []

    @contextmanager
    def tx():
        events.append('begin')
        try:
            yield
        finally:
            events.append('end')

    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)
    kernel.run(SPEC, {'id': 1}, lambda _id: events.append('body'), transaction=tx)
    assert events == ['begin', 'body', 'end']


def test_run_transaction_ends_on_error(monkeypatch):
    events = []

    @contextmanager
    def tx():
        events.append('begin')
        try:
            yield
        finally:
            events.append('end')

    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)

    def fn(_id):
        raise RuntimeError('boom')

    kernel.run(SPEC, {'id': 1}, fn, transaction=tx)
    assert events == ['begin', 'end']


def test_inject_user_context_without_request_is_safe():
    # 测试环境无 Flask 请求上下文：不得抛异常，只能返回 False
    assert kernel.inject_user_context() is False


def test_run_action_failure_short_circuits(monkeypatch):
    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)

    def fn(_id):
        raise kernel.ActionFailure('缺少参数', 'INVALID_ARGUMENT')

    result = kernel.run(SPEC, {'id': 1}, fn)
    assert result == {'success': False, 'data': None,
                      'message': '缺少参数', 'code': 'INVALID_ARGUMENT'}


def test_run_ok_message_builder(monkeypatch):
    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)
    result = kernel.run(
        SPEC, {'id': 1}, lambda _id: {'no': 'TS-1'},
        ok_message_builder=lambda d: '发货单 %s 已过账' % d.get('no'))
    assert result['message'] == '发货单 TS-1 已过账'


def test_run_domain_code_used_when_rule_empty(monkeypatch):
    class DomainError(Exception):
        rule = ''

    monkeypatch.setattr(kernel, 'inject_user_context', lambda *a, **k: True)

    def fn(_id):
        raise DomainError('失败')

    result = kernel.run(SPEC, {'id': 1}, fn,
                        domain_errors=(DomainError,), domain_code='TRS_POST_FAILED')
    assert result['code'] == 'TRS_POST_FAILED'
