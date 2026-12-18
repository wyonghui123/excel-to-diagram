# -*- coding: utf-8 -*-
"""物料组属性模板服务（T14）

依据: docs/specs/spec-item-master-data-2026-12-13.md §4.5 / §5.2 I-19 / I-20
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.services.item_group_attribute_service import (  # noqa: E402
    ItemGroupAttributeError,
    ItemGroupAttributeService,
)
from meta.tests.shared.mocks import MemDataSource  # noqa: E402
from meta.tests.shared.schema_subset import create_tables  # noqa: E402
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class _AuditSpy:
    def __init__(self):
        self.entries = []

    def log(self, object_type, object_id, action, **kwargs):
        self.entries.append({
            'object_type': object_type, 'object_id': object_id,
            'action': action, **kwargs})
        return True


@pytest.fixture
def env():
    conn = _tds.new_compat_conn()
    create_tables(conn, ['item_groups', 'attribute_definitions',
                         'enum_values', 'item_group_attributes'])
    ds = MemDataSource(conn)
    # 类目树：1 根 → 2 子 → 3 孙
    for group_id, code, parent_id in ((1, 'G1', None), (2, 'G2', 1),
                                      (3, 'G3', 2)):
        ds.insert('item_groups', {'id': group_id, 'code': code,
                                  'name': code, 'parent_id': parent_id,
                                  'status': 'active'})
    ds.insert('enum_values', {'enum_type_id': 'attr_color', 'code': 'red',
                              'name': '红', 'is_active': 1})
    for attr_id, code, data_type, domain_type, domain_ref, status in (
            (1, 'paint_color', 'string', 'list', 'attr_color', 'active'),
            (2, 'shelf_life_days', 'integer', 'range', '[0, 365]', 'active'),
            (3, 'is_fragile', 'boolean', 'none', None, 'active'),
            (4, 'legacy_flag', 'string', 'none', None, 'inactive')):
        ds.insert('attribute_definitions', {
            'id': attr_id, 'tenant_id': 0, 'code': code, 'name': code,
            'data_type': data_type, 'usage_class': 'descriptive',
            'value_domain_type': domain_type, 'value_domain_ref': domain_ref,
            'status': status, 'revision': 1, 'multi_value_flag': 0,
            'is_configurable': 0})
    audit = _AuditSpy()
    return {'ds': ds, 'audit': audit,
            'svc': ItemGroupAttributeService(ds, audit)}


def test_upsert_create_with_defaults_and_audit(env):
    row = env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'is_fragile'})
    assert row['id']
    assert row['is_required'] == 0
    assert row['display_order'] == 100
    entry = env['audit'].entries[-1]
    assert entry['action'] == 'CREATE'
    assert entry['object_type'] == 'item_group_attribute'


def test_upsert_unknown_attribute_rejected(env):
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'nope'})
    assert err.value.code == 'ATTRIBUTE_NOT_FOUND'


def test_upsert_inactive_attribute_rejected(env):
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'legacy_flag'})
    assert err.value.code == 'ATTRIBUTE_INACTIVE'


def test_upsert_unknown_group_rejected(env):
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].upsert({'item_group_id': 99, 'attribute_code': 'is_fragile'})
    assert err.value.code == 'ITEM_GROUP_NOT_FOUND'


def test_default_value_type_mismatch(env):
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'shelf_life_days',
                           'default_value_text': 'abc'})
    assert err.value.code == 'DEFAULT_VALUE_TYPE_MISMATCH'
    assert err.value.field_name == 'default_value_text'


def test_default_value_range_violation(env):
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'shelf_life_days',
                           'default_value_text': '400'})
    assert err.value.code == 'DEFAULT_VALUE_DOMAIN_VIOLATION'
    ok = env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'shelf_life_days',
                            'default_value_text': '30'})
    assert ok['default_value_text'] == '30'


def test_default_value_list_domain(env):
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'paint_color',
                           'default_value_text': 'blue'})
    assert err.value.code == 'DEFAULT_VALUE_DOMAIN_VIOLATION'
    ok = env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'paint_color',
                            'default_value_text': 'red'})
    assert ok['default_value_text'] == 'red'


def test_default_boolean_canonicalized(env):
    row = env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'is_fragile',
                             'default_value_text': 'yes'})
    assert row['default_value_text'] == 'true'


def test_upsert_updates_same_row(env):
    first = env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'is_fragile',
                               'is_required': True, 'display_order': 5})
    second = env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'is_fragile',
                                'default_value_text': 'false'})
    assert second['id'] == first['id']
    assert second['is_required'] == 1
    assert second['display_order'] == 5
    assert env['audit'].entries[-1]['action'] == 'UPDATE'
    rows = env['ds'].query(
        'SELECT id FROM item_group_attributes WHERE item_group_id = ?', [1])
    assert len(rows) == 1


def test_resolve_template_inherits_and_overrides(env):
    env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'paint_color',
                       'is_required': True, 'default_value_text': 'red',
                       'display_order': 10})
    env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'shelf_life_days',
                       'display_order': 20})
    env['svc'].upsert({'item_group_id': 2, 'attribute_code': 'shelf_life_days',
                       'is_required': True, 'default_value_text': '7'})

    template = env['svc'].resolve_template(2)
    by_code = {item['attribute_code']: item for item in template}
    assert set(by_code) == {'paint_color', 'shelf_life_days'}
    # 父类目行：继承可用
    assert by_code['paint_color']['item_group_id'] == 1
    assert by_code['paint_color']['inherited'] is True
    assert by_code['paint_color']['is_required'] is True
    # 子类目同 code 覆盖父项，且不复制行
    assert by_code['shelf_life_days']['item_group_id'] == 2
    assert by_code['shelf_life_days']['inherited'] is False
    assert by_code['shelf_life_days']['default_value_text'] == '7'
    rows = env['ds'].query(
        'SELECT id FROM item_group_attributes ORDER BY id', [])
    assert len(rows) == 3

    # 孙类目继续继承合并
    template3 = env['svc'].resolve_template(3)
    assert {item['attribute_code'] for item in template3} == {
        'paint_color', 'shelf_life_days'}
    assert all(item['inherited'] for item in template3)


def test_resolve_template_rejects_cycle(env):
    env['ds'].insert('item_groups', {'id': 4, 'code': 'G4', 'name': 'G4',
                                     'parent_id': 5, 'status': 'active'})
    env['ds'].insert('item_groups', {'id': 5, 'code': 'G5', 'name': 'G5',
                                     'parent_id': 4, 'status': 'active'})
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].resolve_template(4)
    assert err.value.code == 'TEMPLATE_CYCLE'


def test_validate_values_required(env):
    env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'paint_color',
                       'is_required': True})
    with pytest.raises(ItemGroupAttributeError) as err:
        env['svc'].validate_values(1, {'paint_color': '  '})
    assert err.value.code == 'ATTRIBUTE_REQUIRED'
    assert err.value.field_name == 'paint_color'
    # 给出取值即通过（含子类目继承的必填）
    env['svc'].validate_values(2, {'paint_color': 'red'})


def test_apply_defaults_does_not_overwrite(env):
    env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'paint_color',
                       'default_value_text': 'red'})
    env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'shelf_life_days',
                       'default_value_text': '30'})
    result = env['svc'].apply_defaults(2, {'shelf_life_days': '7'})
    assert result == {'paint_color': 'red', 'shelf_life_days': '7'}


def test_list_for_group_excludes_inherited(env):
    env['svc'].upsert({'item_group_id': 1, 'attribute_code': 'paint_color'})
    env['svc'].upsert({'item_group_id': 2, 'attribute_code': 'shelf_life_days'})
    rows = env['svc'].list_for_group(2)
    assert [row['attribute_code'] for row in rows] == ['shelf_life_days']