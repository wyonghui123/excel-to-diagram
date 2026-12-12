# -*- coding: utf-8 -*-
"""[HCM P1 T14] view_meta 单测：列 / 详情分区只从 YAML 派生，并按端点数据裁剪。"""

from meta.services import view_meta


def test_list_columns_derives_from_yaml_and_prunes_to_payload():
    rows = [{
        'line_no': 1,
        'catalog_item_id': 7,
        'catalog_name': '在职证明',
        'description': None,
        'status': 'submitted',
    }]
    columns = view_meta.list_columns('service_request_line', rows)
    assert [col['field'] for col in columns] == [
        'line_no', 'catalog_item_id', 'description', 'status']
    catalog = columns[1]
    assert catalog['label'] == '目录项'
    assert catalog['display_field'] == 'catalog_name'
    # 行内无该键的列（line_type / item_id / qty / uom_id / need_date）不下发
    assert 'item_id' not in [col['field'] for col in columns]


def test_list_columns_exclude_is_endpoint_level_only():
    rows = [{'holder_party_id': 101, 'qualification_code': 'PMP',
             'level': 'senior', 'issue_date': '2024-01-01',
             'expiry_date': '2027-01-01', 'status': 'valid', 'name': '项目管理'}]
    kept = view_meta.list_columns('qualification_holding', rows)
    assert kept[0]['field'] == 'holder_party_id'
    assert kept[0]['display_field'] == 'name'
    narrowed = view_meta.list_columns(
        'qualification_holding', rows, exclude=('holder_party_id',))
    assert [col['field'] for col in narrowed] == [
        'qualification_code', 'level', 'issue_date', 'expiry_date', 'status']


def test_list_columns_enum_falls_back_to_field_enum_values():
    columns = view_meta.list_columns('service_request', [{'status': 'submitted'}])
    status = [col for col in columns if col['field'] == 'status'][0]
    assert status['label'] == '状态'
    labels = {opt['value']: opt['label'] for opt in status['enum_values']}
    assert labels['submitted'] == '已提交'
    assert labels['approved'] == '已批准'


def test_detail_facets_merges_tabs_and_skips_foreign_keys():
    facets = view_meta.detail_facets(
        'employee',
        {'name': '张三', 'employee_no': 'E1', 'position': '工程师',
         'location_id': 3, 'manager_employee_id': 21},
        skip_foreign_keys=True)
    codes = [field['field'] for facet in facets for field in facet['fields']]
    assert 'name' in codes and 'employee_no' in codes
    assert 'location_id' not in codes and 'manager_employee_id' not in codes


def test_detail_facets_prunes_absent_fields():
    facets = view_meta.detail_facets(
        'service_request', {'request_no': 'SR1', 'status': 'submitted'})
    codes = [field['field'] for facet in facets for field in facet['fields']]
    assert codes == ['request_no', 'status']
    status = facets[0]['fields'][1]
    assert status['label'] == '状态'
    assert status['enum_values']


def test_unknown_object_returns_empty_descriptors():
    assert view_meta.list_columns('not_a_real_object', [{'a': 1}]) == []
    assert view_meta.detail_facets('not_a_real_object', {'a': 1}) == []