# -*- coding: utf-8 -*-
"""P1-005: SQL操作符检测歧义修复的回归测试（按当前测试后端适配器验证）。"""

import pytest

pytestmark = pytest.mark.integration

from meta.tests import test_db_support as _tds


@pytest.fixture
def adapter(tmp_path):
    """当前测试后端的适配器（sqlite → SQLiteAdapter；pg → PostgreSQLAdapter）。"""
    return _tds.make_ds(tmp_path, 'filters_case.db')


class TestBuildConditionsOperators:

    def test_build_conditions_gte_operator(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"age >=": 18})
        assert f"age >= {ph}" in conditions[0]
        assert params[0] == 18

    def test_build_conditions_gt_operator(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"age >": 18})
        assert f"age > {ph}" in conditions[0]
        assert params[0] == 18

    def test_build_conditions_lte_operator(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"price <=": 100})
        assert f"price <= {ph}" in conditions[0]
        assert params[0] == 100

    def test_build_conditions_lt_operator(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"price <": 100})
        assert f"price < {ph}" in conditions[0]
        assert params[0] == 100

    def test_build_conditions_mixed_operators(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({
            "age >=": 18,
            "age <": 65,
            "status": "active",
        })
        condition_strs = " ".join(conditions)
        assert f"age >= {ph}" in condition_strs
        assert f"age < {ph}" in condition_strs
        assert f"status = {ph}" in condition_strs
        assert len(params) == 3

    def test_build_conditions_field_name_with_gt_in_name(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"hashtag": "test"})
        assert f"hashtag = {ph}" in conditions[0]
        assert params[0] == "test"

    def test_build_conditions_like_operator(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"name LIKE": "%test%"})
        assert f"name LIKE {ph}" in conditions[0]
        assert params[0] == "%test%"

    def test_build_conditions_in_operator(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"status IN": ["active", "pending"]})
        assert f"status IN ({ph}, {ph})" in conditions[0]
        assert params == ["active", "pending"]

    def test_build_conditions_gt_followed_by_equals_not_misinterpreted(self, adapter):
        ph = adapter._placeholder()
        conditions, params = adapter._build_conditions({"count >=": 5, "count <=": 10})
        condition_strs = " ".join(conditions)
        assert f"count >= {ph}" in condition_strs
        assert f"count <= {ph}" in condition_strs
        assert f"count > {ph}" not in condition_strs
        assert f"count < {ph}" not in condition_strs
        assert params == [5, 10]
