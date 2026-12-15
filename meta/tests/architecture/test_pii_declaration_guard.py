# -*- coding: utf-8 -*-
"""B6 PII 声明与生命周期守卫（spec-domain-rule-config-completion-2026-12-15 §8）。

覆盖：
  1. 禁止 schema 再出现未被消费的 semantics.sensitive 键；
  2. 疑似 PII 字段名必须声明 semantics.pii 或 sensitivity，否则须在 allowlist 登记；
  3. 13 个业务对象补 deletion_policy: restrict；
  4. audit.enabled:false 的 5 个对象只核对不修改（记录性断言）。
"""
import re
from pathlib import Path

import yaml

SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'

PII_TOKENS = (
    'mobile', 'phone', 'email', 'birth_date', 'id_number', 'id_card',
    'bank_account', 'iban', 'salary', 'password', 'contact_name',
    'contact_phone', 'address_text', 'reason_detail', 'payload_json',
    'new_value', 'tax_no', 'account_no',
)

#: 经复核不声明 semantics.pii 的字段（理由见 spec §8.3 / B6 实施记录）
PII_ALLOWLIST = {
    # 密文/密钥通道
    'user.password_hash': 'secret 通道',
    'user.password': 'secret 通道',
    'user.password_history': 'secret 通道',
    'user.must_change_password': '布尔标志，非 PII',
    # 内部末四位/哈希
    'person_bank_account.account_no_last4': '内部末四位',
    'person_bank_account.iban_last4': '内部末四位',
    'person_identification.id_number_last4': '内部末四位',
    'candidate.email_key_hash': '去标识化哈希键',
    'candidate.id_card_hash': '去标识化哈希键',
    # 配置/阈值/引用/企业信息
    'benefit_coverage_rule.salary_multiple': '配置倍率，非个人薪资',
    'social_insurance_city.min_wage_amount': '城市最低工资标准',
    'employee_payroll_profile.bank_account_id': '外键引用，非账号本体',
    'location.address_id': '外键引用',
    'party_address.address_id': '外键引用',
    'address.formatted_address': '企业/通用地址文本（地址快照待产品确认）',
    'vendor_invoice.supplier_tax_no': '企业税号，非个人 PII',
    'task_kind_profile.mobile_profile': '任务类型配置',
    'task_kind_profile.is_mobile_enabled': '任务类型配置布尔',
    # 待产品确认（暂列 allowlist）
    'sales_order.ship_to_address_text': '地址快照待产品确认',
    'sales_order.bill_to_address_text': '地址快照待产品确认',
    'sales_order_line.ship_to_address_text': '地址快照待产品确认',
    'sales_order_line.bill_to_address_text': '地址快照待产品确认',
    'shipment.ship_to_address_text': '地址快照待产品确认',
    'shipment_delivery.ship_to_address_text': '地址快照待产品确认',
    'customer_invoice.bill_to_address_text': '地址快照待产品确认',
    'delivery.to_address_text': '地址快照待产品确认',
    'user.email': '登录邮箱待产品确认',
    'audit_log.ip_address': '系统审计日志 IP',
    # 历史/审计载荷（读面脱敏由统一策略兜底）
    'audit_log.new_value': '审计日志变更新值快照',
    'change_event.new_values': '变更事件载荷快照',
    'change_request_line.new_value': '通用变更申请行值',
    'contract_revision.payload_json': '合同修订快照载荷',
    'signature_event.payload_json': '签署事件独立审计载荷',
}

DELETION_POLICY_OBJECTS = (
    'asset_task', 'change_request', 'fulfillment_pickup', 'hu_transaction',
    'production_task', 'signature_request', 'task_exception', 'task_group',
    'transport_appointment', 'transport_handover', 'warehouse_task',
    'wave', 'workflow_run',
)

AUDIT_DISABLED_OBJECTS = (
    'permission_resource', 'permission_resource_inheritance',
    'permission_set_dimension_scopes', 'signature_event', 'test_table',
)


def _iter_schema_docs():
    for path in sorted(SCHEMA_DIR.glob('*.yaml')):
        raw = yaml.safe_load(path.read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            yield path, raw


def test_no_unconsumed_semantics_sensitive_key():
    pattern = re.compile(r'^\s+sensitive\s*:\s*\S', re.MULTILINE)
    violations = []
    for path, _raw in _iter_schema_docs():
        text = path.read_text(encoding='utf-8')
        for match in pattern.finditer(text):
            line = text[:match.start()].count('\n') + 1
            violations.append('%s:%d' % (path.name, line))
    assert not violations, (
        'semantics.sensitive 未被 parse_semantics 消费，请改 pii/sensitivity: %s'
        % violations)


def test_suspected_pii_fields_are_declared_or_allowlisted():
    violations = []
    for _path, raw in _iter_schema_docs():
        object_id = raw.get('id') or _path.stem
        for field in raw.get('fields') or []:
            if not isinstance(field, dict) or not field.get('id'):
                continue
            field_id = str(field['id'])
            if not any(token in field_id.lower() for token in PII_TOKENS):
                continue
            semantics = field.get('semantics') or {}
            if not isinstance(semantics, dict):
                continue
            if semantics.get('pii') or semantics.get('sensitivity') in (
                    'restricted', 'secret'):
                continue
            key = '%s.%s' % (object_id, field_id)
            if key in PII_ALLOWLIST:
                continue
            violations.append(key)
    assert not violations, (
        '疑似 PII 字段未声明 semantics.pii/sensitivity 且未在 allowlist 登记: %s'
        % violations)


def test_deletion_policy_declared_for_thirteen_objects():
    for object_id in DELETION_POLICY_OBJECTS:
        path = SCHEMA_DIR / ('%s.yaml' % object_id)
        raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        policy = raw.get('deletion_policy') or {}
        assert policy.get('mode') == 'restrict', object_id
        assert 'restrict_on' in policy, object_id


def test_audit_disabled_objects_unchanged():
    for object_id in AUDIT_DISABLED_OBJECTS:
        path = SCHEMA_DIR / ('%s.yaml' % object_id)
        if not path.exists():
            continue
        raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
        audit = raw.get('audit') or {}
        assert audit.get('enabled') is False, object_id
