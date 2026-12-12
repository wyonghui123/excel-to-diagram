# -*- coding: utf-8 -*-
"""[Q12 M3-1b] position 只读维度范围测试

覆盖:
  1. 子树展开沿 position.reports_to_position_id（而非默认 parent_id）
  2. 缺省 parent_field='parent_id' 的既有维度行为不变（org 树回归）
  3. 非法 parent_field 抛 ValueError（SQL 列白名单）
  4. 引擎自动展开读取 YAML parent_field（position）
  5. 读路径：选中职位自动含汇报子树
  6. 写路径：只读维度被跳过（不生成数据条件 / 不进 expanded）

依据: docs/specs/tasks-hcm-permission-projection-2026-12-08.md §M3-1b
"""
import unittest.mock as mock

import pytest

from meta.tests.factories._dimension_scope_engine_helpers import (
    make_dim_scope_engine_ds,
    seed_org_tree,
    seed_position_tree,
)
from meta.tests.factories._spec20_bizkey_helpers import add_scope

pytestmark = pytest.mark.unit


@pytest.fixture
def position_ds():
    g = make_dim_scope_engine_ds()
    ds = next(g)
    seed_position_tree(ds)
    yield ds


@pytest.fixture
def org_ds():
    g = make_dim_scope_engine_ds()
    ds = next(g)
    seed_org_tree(ds)
    yield ds


class TestGenericSubtreeParentField:
    def test_position_subtree_uses_reports_to_position_id(self, position_ds):
        from meta.services.permission_dimension_engine import (
            expand_generic_dimension_subtree,
        )
        expanded = expand_generic_dimension_subtree(
            position_ds, 'position', 'id', [1],
            parent_field='reports_to_position_id')
        assert expanded == {1, 2, 3, 4}

    def test_position_middle_node(self, position_ds):
        from meta.services.permission_dimension_engine import (
            expand_generic_dimension_subtree,
        )
        expanded = expand_generic_dimension_subtree(
            position_ds, 'position', 'id', [2],
            parent_field='reports_to_position_id')
        assert expanded == {2, 3}

    def test_default_parent_field_keeps_org_behavior(self, org_ds):
        from meta.services.permission_dimension_engine import (
            expand_generic_dimension_subtree,
        )
        expanded = expand_generic_dimension_subtree(
            org_ds, 'orgs', 'id', [1])
        assert expanded == {1, 2, 3, 4, 5}

    def test_invalid_parent_field_raises(self, position_ds):
        from meta.services.permission_dimension_engine import (
            expand_generic_dimension_subtree,
        )
        with pytest.raises(ValueError):
            expand_generic_dimension_subtree(
                position_ds, 'position', 'id', [1],
                parent_field='reports_to_position_id; DROP TABLE position')


class TestEngineAutoExpandReadsParentField:
    def test_apply_generic_dimension_auto_expand_position(self, position_ds):
        from meta.services.permission_dimension_engine import (
            PermissionDimensionEngine,
        )
        engine = PermissionDimensionEngine(position_ds)
        assert engine._apply_generic_dimension_auto_expand(
            'position', [2]) == [2, 3]


class TestPositionReadScope:
    def test_read_scope_expands_position_subtree(self, position_ds):
        from meta.services.dimension_scope_engine import DimensionScopeEngine
        engine = DimensionScopeEngine(position_ds)
        add_scope(position_ds, 1, 'position', [1])
        assert engine.expand_dimension_values(1)['position'] == {1, 2, 3, 4}

    def test_read_conditions_include_position_subtree(self, position_ds):
        from meta.services.dimension_scope_engine import DimensionScopeEngine
        engine = DimensionScopeEngine(position_ds)
        add_scope(position_ds, 1, 'position', [1])
        with mock.patch.object(
            engine, '_get_all_resource_types',
            return_value=['employee', 'assignment'],
        ):
            conditions = engine.derive_data_conditions(1)
        assert conditions.get('employee') == 'position_id IN (1,2,3,4)'
        assert conditions.get('assignment') == 'position_id IN (1,2,3,4)'


class TestPositionReadOnlyExcludedFromWrite:
    def test_write_expansion_skips_position(self, position_ds):
        from meta.services.dimension_scope_engine import (
            DimensionScopeEngine, drop_read_only_dimensions,
        )
        engine = DimensionScopeEngine(position_ds)
        add_scope(position_ds, 1, 'position', [1])
        add_scope(position_ds, 1, 'org', [1])

        # 读路径: position 维度存在（子树已展开）
        read_expanded = engine.expand_dimension_values(1)
        assert read_expanded['position'] == {1, 2, 3, 4}

        # 写路径: 剔除只读维度, 非只读维度保留
        write_expanded = drop_read_only_dimensions(read_expanded)
        assert 'position' not in write_expanded
        assert 'org' in write_expanded
        # 不修改入参
        assert 'position' in read_expanded

    def test_drop_read_only_without_position_is_noop(self, org_ds):
        from meta.services.dimension_scope_engine import (
            DimensionScopeEngine, drop_read_only_dimensions,
        )
        engine = DimensionScopeEngine(org_ds)
        add_scope(org_ds, 1, 'org', [1])
        expanded = engine.expand_dimension_values(1)
        filtered = drop_read_only_dimensions(expanded)
        assert filtered == expanded