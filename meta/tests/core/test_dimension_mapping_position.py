# -*- coding: utf-8 -*-
"""[Q12 M3-1a] position 维度映射登记测试

覆盖:
  1. position 维度登记字段（generic / value_table / 汇报父字段 / 只读 / 优先级）
  2. 既有维度缺省行为不变（parent_field 默认 parent_id, read_only 默认 False）
  3. 非法 parent_field 在加载期抛 ValueError（白名单, 禁止任意列）

依据: docs/specs/tasks-hcm-permission-projection-2026-12-08.md §M3-1a
"""
import os
import textwrap

import pytest

from meta.core.dimension_object_mapping_loader import (
    DimensionObjectMappingLoader,
    get_dimension_object_mapping_loader,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def loader():
    """真实 schema 目录的单例 loader（确保 YAML 已登记 position）"""
    return get_dimension_object_mapping_loader()


class TestPositionMappingRegistered:
    def test_position_is_generic_dimension(self, loader):
        assert loader.get_dimension_type('position') == 'generic'
        # value_table 使用实际表名 position（规格示例 positions 为笔误）
        assert loader.get_value_table('position') == 'position'
        assert loader.get_value_field('position') == 'id'

    def test_position_uses_reports_to_position_id(self, loader):
        assert loader.is_filter_through_hierarchy('position') is True
        assert loader.get_parent_field('position') == 'reports_to_position_id'

    def test_position_is_read_only(self, loader):
        assert loader.is_read_only('position') is True

    def test_position_priority_between_org_and_territory(self, loader):
        assert loader.get_priority('position') == 55
        assert loader.get_priority('org') < loader.get_priority('position')
        assert loader.get_priority('position') < loader.get_priority('territory')

    def test_position_applies_to_employee_and_assignment(self, loader):
        bindings = {
            b.get('bo'): b.get('field')
            for b in loader.get_applies_to('position')
        }
        assert bindings == {
            'employee': 'position_id',
            'assignment': 'position_id',
        }


class TestExistingDimensionDefaultsUnchanged:
    def test_parent_field_defaults_to_parent_id(self, loader):
        assert loader.get_parent_field('org') == 'parent_id'
        assert loader.get_parent_field('territory') == 'parent_id'

    def test_read_only_defaults_to_false(self, loader):
        assert loader.is_read_only('org') is False
        assert loader.is_read_only('territory') is False

    def test_unknown_dimension_defaults(self, loader):
        assert loader.get_parent_field('not_registered_xyz') == 'parent_id'
        assert loader.is_read_only('not_registered_xyz') is False


class TestInvalidParentFieldRejectedAtLoad:
    def _write_yaml(self, tmp_dir, parent_field):
        path = os.path.join(tmp_dir, 'dimension_object_mapping.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(textwrap.dedent(f"""
                dimension_object_mappings:
                  - dimension_code: position
                    dimension_type: generic
                    value_table: position
                    parent_field: "{parent_field}"
            """).strip())
        return DimensionObjectMappingLoader(schema_dir=tmp_dir)

    def test_invalid_parent_field_raises(self, tmp_path):
        loader = self._write_yaml(str(tmp_path), 'parent_id; DROP TABLE x')
        with pytest.raises(ValueError):
            loader.get_mapping('position')

    def test_allowed_parent_field_loads(self, tmp_path):
        loader = self._write_yaml(str(tmp_path), 'reports_to_position_id')
        assert loader.get_parent_field('position') == 'reports_to_position_id'