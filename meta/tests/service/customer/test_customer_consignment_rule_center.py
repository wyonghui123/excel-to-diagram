# -*- coding: utf-8 -*-
"""批次 C：客户寄售规则是否被规则中心自动收录（不加只读伪规则）。

断言:
  · bo_yaml 适配器自动收录 customer_consignment_consumption 的 state_transition
  · doc_flow 适配器自动收录
    consignment_consumption_line_to_customer_invoice_line（v328 种子）
"""

import os
import sqlite3

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.doc_flow_rule_store import ensure_doc_flow_rule_table
from meta.services import rule_catalog_service
from meta.tests.inventory_test_doubles import MemDS

DOC_FLOW_RULE_ID = 'consignment_consumption_line_to_customer_invoice_line'


def _ensure_registry():
    from meta.core.models import registry
    if registry.get('customer_consignment_consumption') is None:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir, register_from_directory,
        )
        register_from_directory(get_yaml_schema_dir())
    return registry


def test_bo_yaml_collects_customer_consignment_state_transition():
    _ensure_registry()
    items = rule_catalog_service._bo_yaml_descriptors()
    matched = [item for item in items
               if item['source'] == 'bo_yaml'
               and item['scope_bo'] == 'customer_consignment_consumption'
               and item['rule_type'] == 'state_transition']
    assert matched, '客户寄售消耗状态迁移规则未被 bo_yaml 自动收录'
    assert any(item['detail'].get('declared_at', '').startswith(
        'meta/schemas/customer_consignment_consumption.yaml')
        for item in matched)


def test_doc_flow_collects_consumption_to_invoice_rule(tmp_path, monkeypatch):
    db_path = tmp_path / 'meta.db'
    conn = sqlite3.connect(str(db_path))
    ensure_doc_flow_rule_table(MemDS(conn))
    conn.commit()
    conn.close()

    from meta.migrations import v328__customer_consignment_core as v328
    assert v328.migrate(db_path) is True

    from meta.core.datasource import get_data_source
    monkeypatch.setattr(
        rule_catalog_service, '_meta_db',
        lambda: get_data_source('sqlite', database=str(db_path)))

    items = rule_catalog_service._doc_flow_descriptors()
    matched = [item for item in items if DOC_FLOW_RULE_ID in item['rule_key']]
    assert matched, '客户寄售消耗→发票行 doc_flow 规则未被自动收录'
    item = matched[0]
    assert item['source'] == 'doc_flow'
    assert item['rule_type'] == 'doc_flow'
    assert item['factors']['source_bo'] == \
        'customer_consignment_consumption_line'
    assert item['factors']['target_bo'] == 'customer_invoice_line'
    assert item['factors']['pool'] == 'billing'
    assert item['status'] == 'active'
