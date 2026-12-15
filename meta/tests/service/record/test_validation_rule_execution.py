# -*- coding: utf-8 -*-
"""B5 声明式 rules[type=validation] 执行链校准守卫（spec §7.2）。

验证 6 个对象声明的 validation 规则均有执行覆盖：
  · contract / contract_revision / contract_template_version / contract_version /
    relationship：经 validate_record（通用 CRUD / 动作 / 批量 / 深插入共用）执行；
  · vendor_invoice_line：manual 触发，由寄售守卫拦截器经 RuleEngine 执行。
"""
import sys
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from meta.core.models import RuleTrigger  # noqa: E402
from meta.core.record_validations import validate_record  # noqa: E402
from meta.core.rule_executor import RuleEngine  # noqa: E402
from meta.core.yaml_loader import parse_meta_object  # noqa: E402

SCHEMA_DIR = _ROOT / 'meta' / 'schemas'

VALIDATION_OBJECTS = (
    'contract', 'contract_revision', 'contract_template_version',
    'contract_version', 'relationship', 'vendor_invoice_line',
)


def _meta_object(object_id):
    path = SCHEMA_DIR / ('%s.yaml' % object_id)
    raw = yaml.safe_load(path.read_text(encoding='utf-8'))
    return parse_meta_object(raw, str(path))


def test_all_six_objects_declare_validation_rules():
    for object_id in VALIDATION_OBJECTS:
        meta_obj = _meta_object(object_id)
        rules = [r for r in (meta_obj.rules or ())
                 if str(getattr(getattr(r, 'rule_type', None), 'value', '')) == 'validation']
        assert rules, object_id


def test_contract_before_save_validations_execute():
    meta_obj = _meta_object('contract')
    errors = validate_record(meta_obj, {
        'effective_from': '2026-02-01', 'effective_to': '2026-01-01',
        'counterparty_type': 'customer', 'customer_id': 1, 'amount': 10})
    assert any('合同结束日不得早于生效日' in message for message in errors), errors

    errors = validate_record(meta_obj, {
        'effective_from': '2026-02-01', 'effective_to': '2026-03-01',
        'counterparty_type': 'supplier', 'supplier_id': 2, 'amount': 10})
    assert errors == [], errors

    errors = validate_record(meta_obj, {
        'effective_from': '2026-02-01', 'effective_to': '2026-03-01',
        'counterparty_type': 'other', 'counterparty_name': '',
        'amount': -1})
    assert any('按相对方类型必须填写' in message for message in errors), errors
    assert any('合同金额不得为负' in message for message in errors), errors


def test_contract_revision_version_binding_executes():
    meta_obj = _meta_object('contract_revision')
    errors = validate_record(meta_obj, {
        'revision_type': 'amendment', 'to_version_id': None})
    assert any('仅 amendment 必须填写修订后版本' in message for message in errors), errors
    assert validate_record(meta_obj, {
        'revision_type': 'amendment', 'to_version_id': 5}) == []
    assert validate_record(meta_obj, {
        'revision_type': 'renewal', 'to_version_id': None}) == []


def test_contract_template_version_validations_execute():
    meta_obj = _meta_object('contract_template_version')
    errors = validate_record(meta_obj, {
        'effective_from': '2026-02-01', 'effective_to': '2026-01-01'})
    assert any('模板版本结束日不得早于生效日' in message for message in errors), errors
    errors = validate_record(meta_obj, {
        'effective_from': '2026-02-01', 'effective_to': '2026-03-01',
        'status': 'published', 'attachment_id': None})
    assert any('发布模板版本必须提供正文附件' in message for message in errors), errors
    assert validate_record(meta_obj, {
        'effective_from': '2026-02-01', 'effective_to': '2026-03-01',
        'status': 'published', 'attachment_id': 9}) == []


def test_contract_version_no_positive_executes():
    meta_obj = _meta_object('contract_version')
    errors = validate_record(meta_obj, {'version_no': 0})
    assert any('版本号必须为正整数' in message for message in errors), errors
    assert validate_record(meta_obj, {'version_no': 1}) == []


def test_relationship_source_target_executes():
    meta_obj = _meta_object('relationship')
    errors = validate_record(meta_obj, {'source_bo_id': 'a', 'target_bo_id': 'a'})
    assert any('源业务对象和目标业务对象不能相同' in message for message in errors), errors
    assert validate_record(meta_obj, {'source_bo_id': 'a', 'target_bo_id': 'b'}) == []


def test_vendor_invoice_line_manual_rule_executes_via_rule_engine():
    meta_obj = _meta_object('vendor_invoice_line')
    report = RuleEngine().execute_rules(
        meta_obj, RuleTrigger.MANUAL,
        {'header': {'match_mode': 'invoice_based'},
         'consignment_settlement_line_id': 12})
    failed = [r for r in report.results if not r.success]
    assert failed, report.to_dict()
    assert failed[0].message and '寄售结算行' in failed[0].message
