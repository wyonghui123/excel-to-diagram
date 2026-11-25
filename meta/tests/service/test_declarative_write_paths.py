# -*- coding: utf-8 -*-
"""[DP-09 2026-11-22] 声明能力在所有写入路径上的一致性。

覆盖批量接口：默认值补齐、validations 校验、update 模式透传。
[DP-06b 2026-11-22] 增补深插入路径：defaults / validations / skip_declarative。
（单条 v2 路径由 test_sales_order_defaults / test_record_validations 覆盖。）
"""
import contextlib
import os
from types import SimpleNamespace

from meta.services.manage_service import ManageService


class _DS:
    def transaction(self):
        @contextlib.contextmanager
        def _cm():
            yield

        return _cm()

    def query(self, sql, params=None):
        return [{'id': 1, 'customer_account_id': 9, 'payment_term_id': 1}]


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


# ── 深插入路径（DP-06b） ──

def _engine_with(monkeypatch, meta_obj):
    from meta.core import deep_insert_engine

    engine = deep_insert_engine.DeepInsertEngine()
    monkeypatch.setattr(deep_insert_engine.registry, 'get', lambda object_type: meta_obj)
    return engine


def test_deep_insert_applies_declared_defaults(monkeypatch):
    import meta.core.defaults_resolver as defaults_resolver

    seen = {}

    def _apply(meta, data, **kwargs):
        seen.update(kwargs)
        return {**dict(data), 'payment_term_id': 7}

    monkeypatch.setattr(defaults_resolver, 'apply_defaults', _apply)
    meta_obj = SimpleNamespace(
        defaults=[{'field': 'payment_term_id', 'from': 'customer_sales_org'}],
        validations=[], table_name='demo')
    engine = _engine_with(monkeypatch, meta_obj)

    payload, error = engine._prepare_declared_data(
        'demo', {'customer_account_id': 1}, _DS(), {})

    assert error is None
    assert payload['payment_term_id'] == 7
    assert seen['mode'] == 'create' and seen['current'] is None


def test_deep_insert_runs_declared_validations(monkeypatch):
    import meta.core.record_validations as record_validations

    monkeypatch.setattr(
        record_validations, 'validate_record',
        lambda meta, data, mode='create': ['要求交货日不得早于订单日期'])
    engine = _engine_with(monkeypatch, SimpleNamespace(
        defaults=None, validations=[{}], table_name='demo'))

    payload, error = engine._prepare_declared_data(
        'demo', {'order_date': '2026-11-22'}, _DS(), {})

    assert error is not None
    assert error.success is False and error.status_code == 400
    assert '要求交货日不得早于订单日期' in error.message
    assert payload == {'order_date': '2026-11-22'}


def test_deep_insert_skip_declarative(monkeypatch):
    import meta.core.defaults_resolver as defaults_resolver
    import meta.core.record_validations as record_validations

    monkeypatch.setattr(
        defaults_resolver, 'apply_defaults',
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError('不应解析默认值')))
    monkeypatch.setattr(
        record_validations, 'validate_record',
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError('不应校验')))
    engine = _engine_with(monkeypatch, SimpleNamespace(
        defaults=[{'field': 'x', 'from': 'y'}], validations=[{}],
        table_name='demo'))

    payload, error = engine._prepare_declared_data(
        'demo', {'x': 1}, _DS(), {'skip_declarative': True})

    assert error is None and payload == {'x': 1}


def test_deep_insert_update_passes_current_row(monkeypatch):
    import meta.core.defaults_resolver as defaults_resolver

    seen = {}

    def _apply(meta, data, **kwargs):
        seen.update(kwargs)
        return dict(data)

    monkeypatch.setattr(defaults_resolver, 'apply_defaults', _apply)
    engine = _engine_with(monkeypatch, SimpleNamespace(
        defaults=[{'field': 'payment_term_id', 'from': 'x'}],
        validations=[], table_name='sales_orders'))

    engine._prepare_declared_data('demo', {'id': 1, 'customer_account_id': 2}, _DS(), {})

    assert seen['mode'] == 'update'
    assert seen['current']['payment_term_id'] == 1


def test_sales_order_validations_declared_in_schema():
    """首个真实 declarations：销售订单交期不得早于订单日期。"""
    from meta.core.record_validations import validate_record
    from meta.core.yaml_loader import get_yaml_schema_dir, load_yaml_file

    meta_obj = load_yaml_file(os.path.join(get_yaml_schema_dir(), 'sales_order.yaml'))
    assert meta_obj is not None and len(meta_obj.validations) >= 2

    assert validate_record(
        meta_obj, {'order_date': '2026-11-22', 'requested_date': '2026-11-01'}) \
        == ['要求交货日不得早于订单日期']
    assert validate_record(
        meta_obj, {'order_date': '2026-11-22', 'requested_date': '2026-11-25'}) == []
    assert validate_record(meta_obj, {'order_date': '2026-11-22'}) == []
