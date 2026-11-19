# -*- coding: utf-8 -*-
"""规则中心只读目录来源（D4b）：状态目录 + 编号序列。

依据: docs/specs/spec-sales-contract-object-model-2026-11-15.md
      「立项 ① D4b」（2026-11-16）

覆盖:
  · BO YAML `states` 经 bo_yaml 适配器输出（source_tags=state_machine）
  · number_sequences + type_definitions 默认序列产出 numbering 行
  · 号段表缺失时降级为 RuleCatalogError（由 _collect 记 error 状态）
"""

import pytest

from meta.core import rule_keys
from meta.services import rule_catalog_service as catalog


def _adapter(tmp_path):
    from meta.core.sql_adapters import SQLiteAdapter

    adapter = SQLiteAdapter()
    adapter.connect(path=str(tmp_path / 'catalog.db'))
    return adapter


# ----------------------------------------------------------------------
# 状态目录（state_machine，经 bo_yaml 载体）
# ----------------------------------------------------------------------

def test_bo_yaml_emits_state_catalog_rows():
    items = catalog._bo_yaml_descriptors()
    rows = [item for item in items
            if item['rule_type'] == 'state_machine'
            and item['scope_bo'] == 'sales_contract']

    assert {row['detail']['code'] for row in rows} == {
        'draft', 'active', 'closed', 'terminated'}
    for row in rows:
        assert row['source'] == 'bo_yaml'
        assert row['source_tags'] == ['state_machine']
        assert row['configurable'] is False
        assert row['rule_key'].startswith('bo_yaml:sales_contract.state.')
        assert rule_keys.split_key(row['rule_key'])[0] == 'bo_yaml'


# ----------------------------------------------------------------------
# 编号序列（numbering，只读来源）
# ----------------------------------------------------------------------

def test_numbering_descriptors_from_sequences(monkeypatch, tmp_path):
    from meta.tests.factories._raw_sql_bridge import insert

    adapter = _adapter(tmp_path)
    adapter.execute(
        'CREATE TABLE number_sequences (id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' code TEXT, name TEXT, pattern TEXT, scope_fields TEXT, date_field TEXT,'
        ' start_value INTEGER, on_exhaust TEXT, status TEXT)')
    adapter.execute(
        'CREATE TABLE type_definitions (id INTEGER PRIMARY KEY AUTOINCREMENT,'
        ' code TEXT, name TEXT, scope_bo TEXT, level TEXT, number_sequence_id INTEGER)')
    insert(adapter, 'number_sequences', id=1, code='CT', name='合同编号',
           pattern='CT-{DATE:yyyymm}-{SEQ:5}', scope_fields='org_id',
           date_field='sign_date', start_value=1, on_exhaust='error',
           status='active')
    insert(adapter, 'type_definitions', code='CT', name='销售合同',
           scope_bo='sales_contract', level='header', number_sequence_id=1)
    monkeypatch.setattr(catalog, '_meta_db', lambda: adapter)
    try:
        items = catalog._numbering_descriptors()
    finally:
        adapter.disconnect()

    assert len(items) == 1
    item = items[0]
    assert item['rule_key'] == rule_keys.numbering_key('CT')
    assert item['source'] == 'numbering'
    assert item['rule_type'] == 'numbering'
    assert item['scope_bo'] == 'sales_contract'
    assert item['configurable'] is False
    assert item['detail']['pattern'] == 'CT-{DATE:yyyymm}-{SEQ:5}'
    assert item['detail']['document_types'][0]['code'] == 'CT'
    assert item['factors']['usage_count'] == 1


def test_numbering_degrades_when_table_missing(monkeypatch, tmp_path):
    adapter = _adapter(tmp_path)
    monkeypatch.setattr(catalog, '_meta_db', lambda: adapter)
    try:
        with pytest.raises(catalog.RuleCatalogError):
            catalog._numbering_descriptors()
    finally:
        adapter.disconnect()
