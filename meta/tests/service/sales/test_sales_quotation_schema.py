# -*- coding: utf-8 -*-
"""销售报价单 schema / 种子结构断言（P0）

依据: docs/specs/spec-sales-quotation-object-model-2026-11-17.md v1.4
      §3 字段 · §4 类型 · §5 状态机 · §7 迁移

口径：只读真实 YAML / 迁移常量 / 生成 SQL，结构漂移立即失败。
"""

import os
from pathlib import Path

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[4]
_SCHEMA_DIR = _ROOT / 'meta' / 'schemas'

from meta.core.models import registry
from meta.migrations import v296__sales_quotation as v296
from meta.migrations import v298__sales_quotation_seed as v298
from meta.migrations import v299__sales_quotation_control_params as v299


def _load(name):
    return yaml.safe_load((_SCHEMA_DIR / name).read_text(encoding='utf-8'))


def _fields(schema):
    return {f['id']: f for f in schema['fields']}


def _rules(schema):
    return {r['id']: r for r in schema['rules']}


# ---------------------------------------------------------------------------
# 头 schema
# ---------------------------------------------------------------------------

def test_schema_files_exist():
    for name in ('sales_quotation.yaml', 'sales_quotation_line.yaml'):
        assert (_SCHEMA_DIR / name).exists(), name


def test_header_document_profile():
    schema = _load('sales_quotation.yaml')
    doc = schema['document']
    assert schema['id'] == 'sales_quotation'
    assert schema['table_name'] == 'sales_quotations'
    assert doc['number_field'] == 'quote_no'
    assert doc['business_date_field'] == 'quote_date'
    assert doc['state_field'] == 'status'
    assert doc['posting_state'] == 'accepted'
    assert doc['document_type_field'] == 'document_type_id'
    assert doc['line_object'] == 'sales_quotation_line'
    assert doc['line_parent_field'] == 'quote_id'
    assert doc['line_sequence_field'] == 'line_no'
    for field in ('customer_account_id', 'quote_date', 'valid_to', 'currency_id',
                  'exchange_rate', 'net_amount', 'tax_amount', 'gross_amount'):
        assert field in doc['snapshot_fields'], field


def test_header_key_fields_and_validity():
    fields = _fields(_load('sales_quotation.yaml'))
    quote_no = fields['quote_no']
    assert quote_no['required'] is True
    assert quote_no['semantics'].get('immutable') is True
    for name in ('quote_date', 'document_type_id', 'customer_account_id',
                 'currency_id', 'org_id', 'sales_org_id'):
        assert fields[name]['required'] is True, name
    # 有效期起允许为空（读取时取 quote_date），止必填
    assert fields['valid_from'].get('nullable') is True
    assert fields['valid_to']['required'] is True


def test_header_status_enum_and_states():
    schema = _load('sales_quotation.yaml')
    status = {v['value']: v for v in _fields(schema)['status']['enum_values']}
    assert set(status) == {'draft', 'submitted', 'accepted', 'rejected',
                           'expired', 'revised', 'cancelled'}
    assert status['draft'].get('is_initial') is True
    assert status['draft'].get('category') == 'draft'
    for value in ('rejected', 'revised', 'cancelled'):
        assert status[value].get('category') == 'inactive', value

    states = {s['code']: s for s in schema['states']}
    assert set(states) == set(status)
    assert states['draft']['category'] == 'initial'
    for value in ('rejected', 'revised', 'cancelled'):
        assert states[value]['category'] == 'terminal', value


def test_header_state_machine_rules():
    rules = _rules(_load('sales_quotation.yaml'))
    assert rules['submit_quotation']['from_states'] == ['draft']
    assert rules['submit_quotation']['to_state'] == 'submitted'
    assert rules['accept_quotation']['from_states'] == ['submitted']
    assert rules['accept_quotation']['to_state'] == 'accepted'
    assert rules['reject_quotation']['to_state'] == 'rejected'
    assert rules['withdraw_quotation']['to_state'] == 'draft'
    assert rules['expire_quotation']['from_states'] == ['submitted']
    assert rules['cancel_quotation']['from_states'] == ['draft', 'submitted']
    assert rules['revise_quotation']['from_states'] == [
        'draft', 'submitted', 'accepted']
    assert rules['renew_quotation']['to_state'] == 'submitted'


def test_header_policies_and_cascade():
    schema = _load('sales_quotation.yaml')
    assert schema['deletion_policy']['mode'] == 'cascade'
    assert 'sales_quotation_lines' in schema['deletion_policy']['cascade_delete']
    assert schema['org_scope']['field'] == 'sales_org_id'
    # [B11 2026-12-25] 取号单源迁入 document.numbering（编号规则在 seeds.numbering）
    assert schema['document']['numbering']['id'] == 'sq'
    assert schema['document']['number_field'] == 'quote_no'
    assert schema['seeds']['numbering']['pattern']
    # valid_to 不能进 readonly：renew 需要写
    # [R2 2026-11-21] 矩阵走单一归一模型（旧 state_field_policies 已并入列表语法）。
    from meta.core.field_policy_model import (
        EFFECT_READONLY,
        normalize_field_policies,
    )
    from meta.core.yaml_loader import load_yaml_file

    obj = load_yaml_file(str(_SCHEMA_DIR / 'sales_quotation.yaml'))
    readonly_by_state = {}
    for entry in normalize_field_policies(obj).entries:
        if entry.effect != EFFECT_READONLY:
            continue
        for state in entry.when_states:
            readonly_by_state.setdefault(state, set()).update(entry.fields)
    assert 'valid_to' not in readonly_by_state['submitted']
    assert 'valid_to' not in readonly_by_state['expired']


# ---------------------------------------------------------------------------
# 行 schema
# ---------------------------------------------------------------------------

def test_line_schema_profile():
    schema = _load('sales_quotation_line.yaml')
    assert schema['id'] == 'sales_quotation_line'
    assert schema['table_name'] == 'sales_quotation_lines'
    assert schema['parent_object'] == 'sales_quotation'

    states = {s['code']: s for s in schema['states']}
    assert set(states) == {'open', 'closed', 'cancelled'}
    assert states['open']['category'] == 'initial'

    # p2 B9.1：单据行禁止 transitions / state_transition 规则 / action_runtime
    assert 'transitions' not in schema
    assert not schema.get('rules')
    assert 'action_runtime' not in schema


def test_line_price_fields():
    fields = _fields(_load('sales_quotation_line.yaml'))
    # 单价可空：取价在 after_action 回写，草稿保存允许暂时无价
    assert fields['unit_price'].get('nullable') is True
    transfer = {v['value'] for v in fields['price_transfer_mode']['enum_values']}
    assert transfer == {'carry', 'recompute_amount', 'repricing'}
    source = {v['value'] for v in fields['price_source']['enum_values']}
    assert {'rate_table', 'manual'} <= source


# ---------------------------------------------------------------------------
# 注册表 / 生成 SQL
# ---------------------------------------------------------------------------

def test_registry_loads_quotation_objects():
    quote = registry.get('sales_quotation')
    line = registry.get('sales_quotation_line')
    assert quote.table_name == 'sales_quotations'
    assert line.table_name == 'sales_quotation_lines'
    assert quote.document_profile is not None
    assert quote.document_profile.line_object == 'sales_quotation_line'


def test_generated_schema_contains_tables_and_indexes():
    sql = (_SCHEMA_DIR / 'generated_schema.sql').read_text(encoding='utf-8')
    assert 'CREATE TABLE IF NOT EXISTS sales_quotations' in sql
    assert 'CREATE TABLE IF NOT EXISTS sales_quotation_lines' in sql
    assert 'CREATE TABLE IF NOT EXISTS sales_quotation_conversions' in sql
    for index in ('uidx_sales_quotation_no', 'uidx_sales_quotation_revised_from',
                  'uidx_sales_quotation_line_no', 'idx_sales_quotation_customer_date',
                  'idx_sales_quotation_line_quote_status',
                  'uidx_sales_quotation_conversion_order',
                  'idx_sales_quotation_conversion_quote'):
        assert index in sql, index
    assert 'quote_id INTEGER' in sql
    assert 'quote_line_id INTEGER' in sql


def test_conversion_schema_profile():
    schema = _load('sales_quotation_conversion.yaml')
    assert schema['table_name'] == 'sales_quotation_conversions'
    assert 'audit_aspect' in schema['aspects']
    assert schema['ui_view_config']['skip_auto_menu'] is True
    assert schema['ui_view_config']['detail']['actions'] == []
    fields = _fields(schema)
    assert fields['quote_id']['required'] is True
    assert fields['order_id']['required'] is True
    assert fields['order_id'].get('unique') is True
    modes = {v['value'] for v in fields['price_mode']['enum_values']}
    assert modes == {'carry', 'recompute_amount', 'repricing'}
    assert registry.get('sales_quotation_conversion').table_name == \
        'sales_quotation_conversions'


# ---------------------------------------------------------------------------
# 迁移常量
# ---------------------------------------------------------------------------

def test_v296_declares_tables_and_indexes():
    assert v296.QUOTE_TABLE == 'sales_quotations'
    assert v296.LINE_TABLE == 'sales_quotation_lines'
    assert 'quote_no' in v296.QUOTE_DDL and 'valid_to' in v296.QUOTE_DDL
    assert 'quote_id' in v296.LINE_DDL and 'price_source' in v296.LINE_DDL
    names = {entry[0] for entry in v296.INDEXES}
    for index in ('uidx_sales_quotation_no', 'uidx_sales_quotation_revised_from',
                  'uidx_sales_quotation_line_no'):
        assert index in names, index


def test_v298_seed_codes():
    assert v298.SCOPE_BO == 'sales_quotation'
    header_codes = {entry[0] for entry in v298.HEADER_TYPES}
    line_codes = {entry[0] for entry in v298.LINE_TYPES}
    assert header_codes == {'SQ_STD', 'SQ_SVC'}
    assert line_codes == {'SQL_STD', 'SQL_SVC', 'SQL_TXT', 'SQL_ALT'}
    assert v298.NUMBER_SEQUENCE[0] == 'SQ'
    assert v298.MENU['menu_code'] == 'sales-quotation-management'
    assert {action for action, _label in v298.PERMISSION_ACTIONS} == {
        'create', 'read', 'update', 'delete'}


def test_v299_control_parameter_codes():
    assert v299.SCOPE_BO == 'sales_quotation'
    assert set(v299.PARAM_CODES) == {
        'quote_default_validity_days',
        'quote_allow_multiple_conversion',
        'quote_conversion_qty_tolerance',
        'quote_min_margin_percent',
        'quote_accept_requires_proof',
    }
