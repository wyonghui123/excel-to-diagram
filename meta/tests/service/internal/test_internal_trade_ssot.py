# -*- coding: utf-8 -*-
"""内部交易单一事实源守卫（INV-IT-1）。

只读 schema 文件，不依赖数据库：
  · 交易事实单据不得声明 internal / external 判定字段（判定只挂 party_relation）；
  · purchase_order 不得声明 deliver_to_org_id（收货组织唯一真源 = org_id）。
"""

import os

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_SCHEMA_DIR = os.path.join(_ROOT, 'schemas')

#: 交易事实单据：内部/外部判定只能来自 party_relation.internal_mark
DOCUMENT_SCHEMAS = (
    'sales_order', 'purchase_order', 'receipt', 'delivery',
    'customer_invoice', 'vendor_invoice', 'transfer_order',
)

INTERNAL_TOKENS = ('internal', 'internal_mark', 'internal_flag', 'is_internal',
                   'external', 'is_external')


def _load(name):
    path = os.path.join(_SCHEMA_DIR, name + '.yaml')
    with open(path, encoding='utf-8') as handle:
        return yaml.safe_load(handle) or {}


def _field_ids(schema):
    return [str(field.get('id') or field.get('db_column') or '')
            for field in schema.get('fields') or []]


@pytest.mark.parametrize('name', DOCUMENT_SCHEMAS)
def test_documents_have_no_internal_flag(name):
    field_ids = _field_ids(_load(name))
    offending = [field for field in field_ids
                 if field.lower() in INTERNAL_TOKENS
                 or field.lower().startswith('is_internal')]
    assert not offending, (
        '%s 声明了内部/外部判定字段 %s；该判定唯一真源是 party_relation'
        '.internal_mark' % (name, offending))


def test_purchase_order_has_no_deliver_to_org_id():
    """收货组织唯一真源 org_id；跨法人应走内部购销 ISO，不新增第二收货主体。"""
    assert 'deliver_to_org_id' not in _field_ids(_load('purchase_order'))


# ---------- T8：ISO P2 数据层结构（spec-intercompany-iso-so-po §4）----------

def _field(schema, field_id):
    for field in schema.get('fields') or []:
        if str(field.get('id') or '') == field_id:
            return field
    raise AssertionError('字段 %s 不存在' % field_id)


def _enum_values(schema, field_id):
    return [str(item.get('value'))
            for item in _field(schema, field_id).get('enum_values') or []]


def test_sales_order_has_single_source_purchase_order():
    """内部 SO 只单向持有来源 PO（INV-IT-6：PO 侧不加反向字段）。"""
    schema = _load('sales_order')
    assert 'source_purchase_order_id' in _field_ids(schema)
    assert _field(schema, 'source_purchase_order_id').get('nullable') is True
    assert 'source_purchase_order_id' not in _field_ids(_load('purchase_order'))


def test_sales_order_line_pairing_and_internal_price_source():
    schema = _load('sales_order_line')
    assert 'source_purchase_order_line_id' in _field_ids(schema)
    assert 'internal_po' in _enum_values(schema, 'price_source')


def test_vendor_invoice_line_has_shipment_line_anchor():
    """直发无收货事实：AP 行锚发货行（与客户发票行同名同源）。"""
    schema = _load('vendor_invoice_line')
    field = _field(schema, 'shipment_line_id')
    target = ((field.get('semantics') or {}).get('display') or {}).get(
        'target_type')
    assert target == 'shipment_line'
    assert (field.get('ui') or {}).get('relation') == 'shipment_line'


def test_vendor_invoice_match_mode_supports_shipment_based():
    assert 'shipment_based' in _enum_values(_load('vendor_invoice'), 'match_mode')
