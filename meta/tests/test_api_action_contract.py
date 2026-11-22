# -*- coding: utf-8 -*-
"""[DP-06 2026-11-22] API 动作声明契约测试。"""
from meta.core.api_action_contract import check_actions


def test_valid_crud_action():
    assert check_actions([
        {'id': 'demo_read', 'type': 'crud', 'method': 'GET', 'path': '/api/v1/demo'},
    ]) == []


def test_missing_id():
    assert len(check_actions([{'type': 'crud', 'method': 'GET', 'path': '/x'}])) == 1


def test_duplicate_id():
    items = [
        {'id': 'demo_read', 'type': 'crud', 'method': 'GET', 'path': '/x'},
        {'id': 'demo_read', 'type': 'crud', 'method': 'GET', 'path': '/y'},
    ]
    problems = check_actions(items)
    assert len(problems) == 1
    assert '重复' in problems[0][1]


def test_invalid_method_and_path():
    problems = check_actions([
        {'id': 'demo_a', 'type': 'crud', 'method': 'FETCH', 'path': 'x'},
    ])
    assert len(problems) == 2


def test_non_crud_skips_method_and_path():
    assert check_actions([{'id': 'demo_submit', 'type': 'business'}]) == []


def test_empty_actions():
    assert check_actions([]) == []
