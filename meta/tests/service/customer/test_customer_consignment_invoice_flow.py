# -*- coding: utf-8 -*-
"""批次 B：客户寄售消耗行 → 销售发票行 的开票来源（spec §8 / §19.4）。

说明（交接批次 C）:
  完整建票链路还差 v329：`customer_invoice_lines.source_doc_type` 的 CHECK
  需加入 'consignment_consumption'（v236 的旧约束不含），并补消耗行开票的
  过账 / 反写。本文件因此覆盖：来源常量与 SOURCE_TYPES、行来源分类、
  调拨行拒绝、doc_flow 规则与池注册、YAML line_source_policy、行快照构造
  与「非 confirmed 拒绝开票」。
"""

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
import yaml

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.doc_flow_registry import get_pools
from meta.core.doc_flow_schema import POOL_BILLING
from meta.services.customer_invoice_service import (
    CONSIGNMENT_DOC_FLOW_RULE_ID,
    LINE_SOURCE_CONSIGNMENT,
    SOURCE_CONSIGNMENT_CONSUMPTION,
    SOURCE_TYPES,
    CustomerInvoiceError,
    CustomerInvoiceService,
    _line_source_kind,
    expected_lineage_edges,
)
from meta.tests.factories._customer_invoice_helpers import (
    CURRENCY_ID,
    INVOICE_DATE,
    build_conn,
    make_ds,
)

SCHEMA_PATH = Path(__file__).resolve().parents[3] / 'schemas' \
    / 'customer_invoice.yaml'


def _service(conn):
    return CustomerInvoiceService(make_ds(conn))


def _add_consumption_tables(conn):
    conn.execute(
        'CREATE TABLE customer_consignment_consumptions (id INTEGER PRIMARY '
        'KEY, consumption_no TEXT, org_id INTEGER, customer_account_id '
        'INTEGER, site_id INTEGER, consumption_date TEXT, status TEXT)')
    conn.execute(
        'CREATE TABLE customer_consignment_consumption_lines (id INTEGER '
        'PRIMARY KEY, consumption_id INTEGER, line_no INTEGER, item_id '
        'INTEGER, uom_id INTEGER, qty REAL, unit_price REAL, price_source '
        'TEXT, amount REAL, tax_code_id INTEGER, remark TEXT)')
    conn.commit()


# ----------------------------------------------------------------------
# 来源常量 / 分类
# ----------------------------------------------------------------------
def test_consignment_source_registered():
    assert SOURCE_CONSIGNMENT_CONSUMPTION == 'consignment_consumption'
    assert SOURCE_CONSIGNMENT_CONSUMPTION in SOURCE_TYPES
    kind = _line_source_kind({
        'source_doc_type': SOURCE_CONSIGNMENT_CONSUMPTION,
        'source_line_id': 55,
    }, 'invoice')
    assert kind == LINE_SOURCE_CONSIGNMENT


def test_transfer_order_line_rejected_as_invoice_source():
    with pytest.raises(CustomerInvoiceError) as error:
        _line_source_kind({'source_doc_type': 'transfer_order_line',
                           'source_line_id': 1}, 'invoice')
    assert error.value.rule == 'INVOICE_SOURCE_NOT_BILLABLE'


def test_lineage_edges_declares_consumption_rule():
    edges = expected_lineage_edges({
        'source_doc_type': SOURCE_CONSIGNMENT_CONSUMPTION,
        'source_line_id': 55,
    })
    assert len(edges) == 1
    assert edges[0]['rule_id'] == CONSIGNMENT_DOC_FLOW_RULE_ID
    assert edges[0]['source_bo'] == 'customer_consignment_consumption_line'
    assert edges[0]['source_id'] == '55'


def test_billing_pool_registered_for_consumption_line():
    pools = get_pools('customer_consignment_consumption_line')
    assert pools == (POOL_BILLING,)


def test_yaml_line_source_policy_allows_consumption_line():
    with open(SCHEMA_PATH, 'r', encoding='utf-8') as handle:
        schema = yaml.safe_load(handle)
    policy = schema['line_source_policy']
    assert 'consignment_consumption_line' in policy['invoice']
    # 调拨行不属于任何开票来源
    for role, kinds in policy.items():
        assert 'transfer_order_line' not in kinds, role


# ----------------------------------------------------------------------
# create_from_consumption 守卫
# ----------------------------------------------------------------------
def test_create_from_consumption_requires_confirmed_header():
    conn = build_conn()
    _add_consumption_tables(conn)
    conn.execute(
        "INSERT INTO customer_consignment_consumptions (id, consumption_no, "
        "org_id, customer_account_id, site_id, consumption_date, status) "
        "VALUES (1, 'CCC-1', 10, 900, 21, '2026-11-09', 'draft')")
    conn.commit()
    with pytest.raises(CustomerInvoiceError) as error:
        _service(conn).create_from_consumption({
            'consumption_id': 1,
            'currency_id': CURRENCY_ID,
            'invoice_date': INVOICE_DATE,
        })
    assert error.value.rule == 'INVOICE_SOURCE_NOT_BILLABLE'


def test_create_from_consumption_rejects_missing_header():
    conn = build_conn()
    _add_consumption_tables(conn)
    with pytest.raises(CustomerInvoiceError) as error:
        _service(conn).create_from_consumption({
            'consumption_id': 404,
            'currency_id': CURRENCY_ID,
            'invoice_date': INVOICE_DATE,
        })
    assert error.value.rule == 'INVOICE_SOURCE_INVALID'


def test_create_from_consumption_rejects_transfer_source_line():
    conn = build_conn()
    _add_consumption_tables(conn)
    conn.execute(
        "INSERT INTO customer_consignment_consumptions (id, consumption_no, "
        "org_id, customer_account_id, site_id, consumption_date, status) "
        "VALUES (1, 'CCC-1', 10, 900, 21, '2026-11-09', 'confirmed')")
    conn.execute(
        "INSERT INTO customer_consignment_consumption_lines (id, "
        "consumption_id, line_no, item_id, uom_id, qty, unit_price, "
        "price_source, amount) VALUES (7, 1, 1, 900, 3, 3, 12.5, "
        "'rate_record', 37.5)")
    conn.commit()
    with pytest.raises(CustomerInvoiceError) as error:
        _service(conn).create_from_consumption({
            'consumption_id': 1,
            'currency_id': CURRENCY_ID,
            'invoice_date': INVOICE_DATE,
            'lines': [{'source_doc_type': 'transfer_order_line',
                       'source_line_id': 7, 'qty': 1}],
        })
    assert error.value.rule == 'INVOICE_SOURCE_NOT_BILLABLE'


# ----------------------------------------------------------------------
# 行快照构造（最小的建票分支，不落库以规避 v329 前的 CHECK 约束）
# ----------------------------------------------------------------------
def test_build_line_from_consumption_snapshots_confirm_price():
    conn = build_conn()
    service = _service(conn)
    line = {
        'id': 7,
        'consumption_id': 1,
        'line_no': 1,
        'item_id': 900,
        'uom_id': 3,
        'qty': 3,
        'unit_price': 12.5,
        'price_source': 'rate_record',
        'tax_code_id': None,
        'remark': None,
    }
    built = service._build_line_from_consumption_line(line, 2)
    assert built['source_doc_type'] == SOURCE_CONSIGNMENT_CONSUMPTION
    assert built['source_doc_id'] == 1
    assert built['source_line_id'] == 7
    assert built['line_type_id']
    assert float(built['qty']) == pytest.approx(2)
    assert float(built['unit_price']) == pytest.approx(12.5)
    assert float(built['net_amount']) == pytest.approx(25.0)
    assert built['price_source'] == 'rate_record'
    assert float(built['tax_amount']) == 0.0


def test_build_line_rejects_qty_over_available():
    conn = build_conn()
    service = _service(conn)
    line = {'id': 7, 'consumption_id': 1, 'line_no': 1, 'item_id': 900,
            'uom_id': 3, 'qty': 3, 'unit_price': 12.5,
            'price_source': 'rate_record'}
    with pytest.raises(CustomerInvoiceError) as error:
        service._build_line_from_consumption_line(line, 4)
    assert error.value.rule == 'INVOICE_QTY_EXCEEDED'


def test_build_line_rejects_unpriced_consumption_line():
    conn = build_conn()
    service = _service(conn)
    line = {'id': 7, 'consumption_id': 1, 'line_no': 1, 'item_id': 900,
            'uom_id': 3, 'qty': 3, 'unit_price': 0,
            'price_source': None}
    with pytest.raises(CustomerInvoiceError) as error:
        service._build_line_from_consumption_line(line, 1)
    assert error.value.rule == 'INVOICE_PRICE_MISSING'
