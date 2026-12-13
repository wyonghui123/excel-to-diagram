# -*- coding: utf-8 -*-
"""`meta.core.sql_predicates.in_clause` 契约测试。"""
import pytest

from meta.core.sql_predicates import in_clause

pytestmark = pytest.mark.unit


def test_non_empty_builds_positional_placeholders():
    assert in_clause('id', [1, 2, 3]) == 'id IN (?, ?, ?)'


def test_single_value():
    assert in_clause('task_id', ['t1']) == 'task_id IN (?)'


def test_empty_returns_false_predicate():
    assert in_clause('id', []) == '0 = 1'


def test_accepts_generator():
    assert in_clause('id', (x for x in range(2))) == 'id IN (?, ?)'


def test_placeholders_are_positional_for_any_value_type():
    assert in_clause('id', [1, '2', None]) == 'id IN (?, ?, ?)'