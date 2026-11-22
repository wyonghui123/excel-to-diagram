# -*- coding: utf-8 -*-
"""[P1-4 2026-11-22] 集成字段映射对象声明。

只守声明层：对象可被加载、关键字段与唯一约束存在、通用 CRUD 关闭。
"""
import pytest

from meta.core.models import generic_api_mode_of, registry

pytestmark = pytest.mark.unit


def _field(obj, field_id):
    for field in obj.fields:
        if field.id == field_id:
            return field
    return None


def test_object_registered():
    obj = registry.get('integration_mapping')
    assert obj is not None
    assert obj.table_name == 'integration_mappings'
    assert generic_api_mode_of(obj) == 'disabled'


def test_required_fields_declared():
    obj = registry.get('integration_mapping')
    for field_id in ('code', 'connection_id', 'direction',
                     'object_type', 'mapping', 'enabled'):
        assert _field(obj, field_id) is not None, field_id

    assert _field(obj, 'direction').default == 'outbound'
    assert _field(obj, 'enabled').default is True


def test_scope_is_unique():
    obj = registry.get('integration_mapping')
    unique_indexes = [idx for idx in obj.indexes if idx.unique]
    assert any(set(idx.fields) == {'connection_id', 'object_type', 'direction'}
               for idx in unique_indexes)


def test_connection_relation_declared():
    obj = registry.get('integration_mapping')
    targets = {rel.target_object for rel in obj.relations}
    assert 'integration_connection' in targets
