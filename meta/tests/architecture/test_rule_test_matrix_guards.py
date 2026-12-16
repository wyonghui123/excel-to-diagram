# -*- coding: utf-8 -*-
"""规则测试矩阵生成物守卫（B20）。

钉死的行为:
- 生成物（JSON + 生成测试）与当前声明一致（`--check` 通过）；
- 生成测试带「自动生成勿手改」头与 unit 标记，且内嵌矩阵与磁盘一致；
- top 域状态机 / 字段策略 / 删除 / 编号 / 审批用例非空。
"""
import json

import pytest

from meta.tools import rule_test_matrix as matrix_tool

pytestmark = pytest.mark.unit


@pytest.fixture(scope='module')
def matrix():
    return matrix_tool.build_matrix()


def test_matrix_check_passes():
    assert matrix_tool.main(['--check']) == 0


def test_matrix_matches_disk_artifact(matrix):
    on_disk = json.loads(matrix_tool.OUT_JSON.read_text(encoding='utf-8'))
    assert on_disk == matrix
    assert on_disk['digest'] == matrix['digest']


def test_generated_test_is_up_to_date_and_marked(matrix):
    content = matrix_tool.OUT_TEST.read_text(encoding='utf-8')
    assert content == matrix_tool.render_test_file(matrix)
    assert 'DO NOT EDIT' in content
    assert matrix_tool.GENERATOR in content
    assert 'pytestmark = pytest.mark.unit' in content


def test_matrix_covers_top_domains(matrix):
    summary = matrix['summary']
    assert summary['transition_objects'] > 0
    assert summary['declared_transitions'] > 0
    assert summary['legal_cases'] > 0
    assert summary['illegal_cases'] > 0
    assert summary['state_field_policy_cases'] > 0
    assert summary['deletion_cases'] > 0
    assert summary['numbering_cases'] > 0
    assert summary['approval_cases'] > 0
    transition_objects = {
        machine['object_type'] for machine in matrix['state_machines']
    }
    for object_type in ('sales_order', 'purchase_order',
                        'fulfillment_order_line', 'work_order'):
        assert object_type in transition_objects
    cases = matrix['cases']
    assert cases['state_field_policies']
    assert cases['deletion']
    assert cases['numbering']
    assert cases['approval']
