# -*- coding: utf-8 -*-
"""[DP-09 2026-11-22] 审批声明引用校验（declaration gate 扩展）。

只校验 YAML 内可判定的事实：字段引用、成对决策动作、上下文对象存在性。
不查库、不查权限码（权限存在性由权限同步负责）。
"""
import pytest

from meta.tools.declaration_gate import scan_approval_block

pytestmark = pytest.mark.unit


def _obj(**approval):
    return {
        'id': 'demo',
        'fields': [{'id': 'amount'}, {'id': 'order_no'}],
        'approval': approval,
    }


def _paths(issues):
    return [item[1] for item in issues]


class TestApprovalReference:

    def test_valid_block_passes(self):
        data = _obj(
            table='demos',
            amount_fields=['amount'],
            title_field='order_no',
            decision_actions={'approve': 'demo.approve', 'reject': 'demo.reject'},
        )
        assert scan_approval_block(data, 'demo.yaml', {'demo'}) == []

    def test_table_must_be_non_empty(self):
        issues = scan_approval_block(_obj(table=''), 'demo.yaml', {'demo'})
        assert 'approval.table' in _paths(issues)

    def test_amount_fields_all_missing_is_error(self):
        issues = scan_approval_block(
            _obj(table='demos', amount_fields=['no_such_amount']),
            'demo.yaml', {'demo'})
        assert 'approval.amount_fields' in _paths(issues)

    def test_amount_fields_partial_fallback_allowed(self):
        """允许回退候选：只要有一个命中已声明字段即可。"""
        issues = scan_approval_block(
            _obj(table='demos', amount_fields=['total_amount', 'amount']),
            'demo.yaml', {'demo'})
        assert issues == []

    def test_decision_actions_must_pair(self):
        issues = scan_approval_block(
            _obj(table='demos', decision_actions={'approve': 'demo.approve'}),
            'demo.yaml', {'demo'})
        assert 'approval.decision_actions' in _paths(issues)

    def test_context_object_must_exist(self):
        data = _obj(table='demos',
                    context_object={'object_type': 'no_such_object'})
        issues = scan_approval_block(data, 'demo.yaml', {'demo'})
        assert 'approval.context_object.object_type' in _paths(issues)
        assert scan_approval_block(data, 'demo.yaml',
                                   {'demo', 'no_such_object'}) == []

    def test_id_key_is_target_column_not_field_id(self):
        """id_key 是目标表列名（如 case_action_id），不要求是对象字段 id。"""
        issues = scan_approval_block(
            _obj(table='demos', id_key='demo_id'), 'demo.yaml', {'demo'})
        assert issues == []

    def test_title_field_must_exist(self):
        issues = scan_approval_block(
            _obj(table='demos', title_field='no_such_title'),
            'demo.yaml', {'demo'})
        assert 'approval.title_field' in _paths(issues)
