# -*- coding: utf-8 -*-
"""[DP-09 2026-11-22] 声明能力在所有写入路径上的一致性。

覆盖批量接口：默认值补齐、validations 校验、update 模式透传。
（单条 v2 路径由 test_sales_order_defaults / test_record_validations 覆盖。）
"""
import contextlib
from types import SimpleNamespace

from meta.services.manage_service import ManageService


class _DS:
    def transaction(self):
        @contextlib.contextmanager
        def _cm():
            yield

        return _cm()


class _Executor:
    def __init__(self):
        self.seen = []

    def execute(self, meta_obj, action, data, skip_rules=False):
        self.seen.append(dict(data))
        return SimpleNamespace(success=True, message='', error=None)


def _service(meta_obj, executor):
    service = ManageService.__new__(ManageService)
    service.data_source = _DS()
    service.executor = executor
    service._get_meta_object = lambda object_type: meta_obj
    service._validate_value_helps = lambda meta, data: []
    return service


def test_batch_create_applies_declared_defaults(monkeypatch):
    import meta.core.defaults_resolver as defaults_resolver

    monkeypatch.setattr(
        defaults_resolver, 'apply_defaults',
        lambda meta, data, **kwargs: {**dict(data), 'payment_term_id': 7})

    meta_obj = SimpleNamespace(
        defaults=[{'field': 'payment_term_id', 'from': 'customer_sales_org'}])
    executor = _Executor()
    service = _service(meta_obj, executor)

    result = service.batch_create('demo', [{'customer_account_id': 1}])

    assert result.success_count == 1
    assert executor.seen[0]['payment_term_id'] == 7


def test_batch_create_runs_declared_validations(monkeypatch):
    import meta.core.record_validations as record_validations

    monkeypatch.setattr(
        record_validations, 'validate_record',
        lambda meta, data, mode='create': ['数量超出范围'])

    service = _service(SimpleNamespace(defaults=None), _Executor())
    result = service.batch_create('demo', [{'qty': 5}])

    assert result.success_count == 0
    assert '数量超出范围' in result.errors[0]


def test_batch_update_passes_update_mode(monkeypatch):
    seen = []
    import meta.core.record_validations as record_validations

    def _validate(meta, data, mode='create'):
        seen.append(mode)
        return []

    monkeypatch.setattr(record_validations, 'validate_record', _validate)

    service = _service(SimpleNamespace(defaults=None), _Executor())
    service.batch_update('demo', [{'id': 1, 'qty': 2}])

    assert seen == ['update']
