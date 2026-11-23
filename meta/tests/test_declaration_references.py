# -*- coding: utf-8 -*-
"""[C1/S1 2026-11-21] 声明引用完整性：悬空引用必须报 ERROR。"""
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from meta.core.declaration_refs import (
    ReferenceSnapshot,
    build_snapshot,
    validate_cross,
    validate_local,
)


def _bo(**overrides):
    data = {'id': 'demo', 'name': '演示对象'}
    data.update(overrides)
    return data


def test_new_pool_declaration_does_not_require_preregistration():
    """doc_flow.pools 是注册来源：声明新池不再在加载期被反查拦下。"""
    issues = validate_local(_bo(doc_flow={
        'pools': [{'pool': 'drill_brand_new_pool'}]}))
    assert issues == []


def test_known_pool_passes():
    from meta.core.doc_flow_schema import POOL_BILLING
    assert validate_local(_bo(doc_flow={'pools': [{'pool': POOL_BILLING}]})) == []


def test_unknown_guard_is_error():
    issues = validate_local(_bo(states=[{
        'code': 'draft', 'label': '草稿', 'category': 'initial', 'seq': 1,
        'guards': ['no_such_guard'],
    }]))
    assert [item.path for item in issues] == ['states[0].guards']


def test_unknown_primitive_is_error():
    issues = validate_local(_bo(doc_effect={
        'faces': [{'id': 'f1', 'primitive': 'no_such_primitive'}]}))
    assert [item.path for item in issues] == ['doc_effect.faces[0].primitive']


def test_rule_literal_reference_to_missing_object():
    objects = [
        SimpleNamespace(id='demo', rules=[
            SimpleNamespace(id='r1', condition="exists('ghost_bo', {'code': 'A'})"),
        ]),
    ]
    issues = validate_cross(objects)
    assert [item.path for item in issues] == ['rules.r1']
    assert 'ghost_bo' in issues[0].message


def test_rule_literal_reference_to_loaded_object():
    objects = [
        SimpleNamespace(id='demo', rules=[
            SimpleNamespace(id='r1', condition="exists('other_bo', {'code': 'A'})"),
        ]),
        SimpleNamespace(id='other_bo', rules=[]),
    ]
    snapshot = build_snapshot(objects)
    assert validate_cross(objects, snapshot) == []


def test_snapshot_without_guards_skips_check():
    empty = ReferenceSnapshot(objects=frozenset({'demo'}))
    data = _bo(states=[{
        'code': 'draft', 'label': '草稿', 'category': 'initial', 'seq': 1,
        'guards': ['whatever'],
    }])
    assert validate_local(data, snapshot=empty) == []
