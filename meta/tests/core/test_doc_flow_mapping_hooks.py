# -*- coding: utf-8 -*-
"""单据流映射三钩子场景：condition / transform / lookup_ref。

业务场景（依据 spec-integration-module §5.2，钩子插在字段映射优先级链上）：

  S1 钩子上下文只暴露 4 个名字：source / head / now / user
  S2 condition：空表达式恒成立；不成立 ⇒ 整条规则不生效；表达式非法按不成立
  S3 transform：空表达式不产出值；非法表达式产出字段级错误而非中断整行
  S4 lookup_ref：整表载入并按实例缓存；未命中产出字段级错误
  S5 码表载入失败降级为空表（不阻断派生）

该模块此前覆盖率为 0%：只在派生引擎的函数内延迟导入触达。
"""
import pytest

import meta.core.doc_flow_mapping_hooks as hooks_mod
from meta.core.doc_flow_mapping_hooks import (
    ERROR_LOOKUP_NOT_FOUND,
    ERROR_TRANSFORM,
    DocFlowMappingHooks,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def ctx():
    return DocFlowMappingHooks.build_context(
        {'qty': 3}, {'doc_no': 'D-1'}, user='u1', now='2026-12-14T10:00:00')


# ──────────────────── S1 上下文 ────────────────────

def test_build_context_exposes_only_four_names(ctx):
    assert set(ctx) == {'source', 'head', 'now', 'user'}
    assert ctx['now'] == '2026-12-14T10:00:00'
    assert ctx['user'] == 'u1'
    # 字段访问器支持属性式读取
    assert ctx['source'].qty == 3
    assert ctx['head'].doc_no == 'D-1'


def test_build_context_tolerates_none():
    ctx = DocFlowMappingHooks.build_context(None, None)

    assert ctx['source'] is not None
    assert ctx['head'] is not None
    assert ctx['now'] == '' and ctx['user'] == ''


# ──────────────────── S2 condition ────────────────────

def test_empty_condition_is_always_true(ctx):
    hooks = DocFlowMappingHooks()

    assert hooks.eval_condition(None, ctx) is True
    assert hooks.eval_condition('   ', ctx) is True


def test_condition_truthy_and_falsy(ctx):
    hooks = DocFlowMappingHooks()

    assert hooks.eval_condition("user == 'u1'", ctx) is True
    assert hooks.eval_condition("user == 'u2'", ctx) is False


def test_condition_evaluation_error_counts_as_false(ctx, monkeypatch):
    hooks = DocFlowMappingHooks()

    def _boom(expr, context):
        raise ValueError('bad syntax')

    monkeypatch.setattr(hooks_mod, 'safe_evaluate', _boom)

    assert hooks.eval_condition('not a valid expr', ctx) is False


# ──────────────────── S3 transform ────────────────────

def test_empty_transform_produces_nothing(ctx):
    hooks = DocFlowMappingHooks()

    assert hooks.eval_transform('doc_date', None, ctx) == (None, None)
    assert hooks.eval_transform('doc_date', '  ', ctx) == (None, None)


def test_transform_returns_evaluated_value(ctx):
    hooks = DocFlowMappingHooks()

    value, error = hooks.eval_transform('doc_date', 'now', ctx)

    assert value == '2026-12-14T10:00:00'
    assert error is None


def test_invalid_transform_expression_is_field_level_error(ctx, monkeypatch):
    hooks = DocFlowMappingHooks()
    monkeypatch.setattr(hooks_mod, 'validate_expression', lambda expr: 'unsupported node: Call')

    value, error = hooks.eval_transform('qty', '__import__("os")', ctx)

    assert value is None
    assert error == {
        'field': 'qty',
        'code': ERROR_TRANSFORM,
        'message': 'unsupported node: Call',
    }


def test_transform_runtime_error_is_field_level_error(ctx, monkeypatch):
    hooks = DocFlowMappingHooks()

    def _boom(expr, context):
        raise ZeroDivisionError('division by zero')

    monkeypatch.setattr(hooks_mod, 'safe_evaluate', _boom)

    value, error = hooks.eval_transform('qty', '1 / 0', ctx)

    assert value is None
    assert error['code'] == ERROR_TRANSFORM
    assert 'division by zero' in error['message']


# ──────────────────── S4 lookup_ref ────────────────────

def test_lookup_without_datasource_returns_empty():
    hooks = DocFlowMappingHooks()

    assert hooks.lookup_map('unit_map') == {}
    assert hooks.resolve_lookup('unit_map', 'kg') is None


def test_lookup_map_is_loaded_once_and_applied(monkeypatch):
    calls = []

    def _load(ds, code):
        calls.append((ds, code))
        return {'kg': 'KG', '': 'EMPTY'}

    monkeypatch.setattr('meta.core.doc_flow_lookup_store.load_lookup_map', _load)
    ds = object()
    hooks = DocFlowMappingHooks(ds)

    assert hooks.apply_lookup('unit', 'unit_map', 'kg') == ('KG', None)
    # None 源值走空串键
    assert hooks.apply_lookup('unit', 'unit_map', None) == ('EMPTY', None)
    assert len(calls) == 1  # 同实例复用缓存


def test_lookup_miss_returns_field_level_error():
    hooks = DocFlowMappingHooks()
    hooks._lookup_cache[(0, 'unit_map')] = {'kg': 'KG'}

    value, error = hooks.apply_lookup('unit', 'unit_map', 'lb')

    assert value is None
    assert error['field'] == 'unit'
    assert error['code'] == ERROR_LOOKUP_NOT_FOUND == 'DOC_FLOW_LOOKUP_MISSING'
    assert error['details'] == {
        'lookup_code': 'unit_map', 'source_value': 'lb'}
    assert "'lb'" in error['message']


# ──────────────────── S5 码表载入失败降级 ────────────────────

def test_lookup_load_failure_degrades_to_empty_map(monkeypatch):
    def _boom(ds, code):
        raise RuntimeError('no such table: doc_flow_lookup')

    monkeypatch.setattr('meta.core.doc_flow_lookup_store.load_lookup_map', _boom)
    hooks = DocFlowMappingHooks(object())

    assert hooks.lookup_map('unit_map') == {}
    assert hooks.resolve_lookup('unit_map', 'kg') is None
