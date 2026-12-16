# -*- coding: utf-8 -*-
"""B6 PII 声明与生命周期守卫（spec-domain-rule-config-completion-2026-12-15 §8）。

覆盖：
  1. 禁止 schema 再出现未被消费的 semantics.sensitive 键；
  2. 疑似 PII 字段名必须声明 semantics.pii 或 sensitivity，否则须在 allowlist 登记；
  3. 13 个业务对象补 deletion_policy: restrict；
  4. audit.enabled:false 的 5 个对象只核对不修改（记录性断言）。
"""
import re
from datetime import date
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
    # B16 定版（2026-12-16）：非个人 PII / 保留原样
    'address.formatted_address': '定版：企业/通用地址主数据文本，随地址对象访问控制',
    'vendor_invoice.supplier_tax_no': '定版：企业税号（对公商业标识），非自然人 PII',
    'user.email': '定版：内部登录/目录标识，不纳入个人 PII 揭示模型',
    'audit_log.ip_address': '定版：系统安全审计取证字段，仅审计管理角色可读',
    'task_kind_profile.mobile_profile': '任务类型配置',
    'task_kind_profile.is_mobile_enabled': '任务类型配置布尔',
    # B16 显式挂起（到期日 2027-01-31，owner: 产品负责人 + 合规）
    'sales_order.ship_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'sales_order.bill_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'sales_order_line.ship_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'sales_order_line.bill_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'shipment.ship_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'shipment_delivery.ship_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'customer_invoice.bill_to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    'delivery.to_address_text': '挂起至 2027-01-31：地址快照待产品/合规定版',
    # 历史/审计载荷（读面脱敏由统一策略兜底）
    'audit_log.new_value': '审计日志变更新值快照',
    'change_event.new_values': '变更事件载荷快照',
    'change_request_line.new_value': '通用变更申请行值',
    'contract_revision.payload_json': '合同修订快照载荷',
    'signature_event.payload_json': '签署事件独立审计载荷',
}

#: B16 PII 待确认项定版（spec-domain-rule-config-completion-p3 §4）。
#: decision: keep（③ 不属 PII/保留原样）| permanent_mask（① 永久脱敏，revealable: false）
#:           | reveal（② 可揭示，显式 <object>:sensitive_read）| suspend（显式挂起，须 owner+到期日）
PII_PENDING_DECISIONS = {
    'address.formatted_address': {
        'decision': 'keep',
        'reason': '企业/通用地址主数据文本，非自然人专属 PII；随地址对象访问控制',
    },
    'user.email': {
        'decision': 'keep',
        'reason': '内部登录/目录标识，不纳入个人 PII 揭示模型（研究 §3）',
    },
    'audit_log.ip_address': {
        'decision': 'keep',
        'reason': '系统安全审计取证字段，仅审计管理角色可读，非个人 PII 揭示面',
    },
    'vendor_invoice.supplier_tax_no': {
        'decision': 'keep',
        'reason': '企业纳税人识别号（对公商业标识），非自然人 PII',
    },
    'sales_order.ship_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '履约打印必备明文；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'sales_order.bill_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '开票打印必备明文；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'sales_order_line.ship_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '地址快照；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'sales_order_line.bill_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '地址快照；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'shipment.ship_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '发货/面单必备明文；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'shipment_delivery.ship_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '发货单快照；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'customer_invoice.bill_to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '开票必备明文；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
    'delivery.to_address_text': {
        'decision': 'suspend', 'owner': '产品负责人 + 合规', 'due': '2027-01-31',
        'reason': '配送必备明文；是否掩码需产品/合规确认，期间维持现状且不建揭示码',
    },
}

#: 允许清单里不得残留未定版标记；命中即要求进入 PII_PENDING_DECISIONS 且状态为 suspend
_PENDING_MARKERS = ('待产品确认', '待确认', '待拍板')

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


def _schema_field(object_id, field_id):
    path = SCHEMA_DIR / ('%s.yaml' % object_id)
    raw = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    for field in raw.get('fields') or []:
        if isinstance(field, dict) and str(field.get('id')) == field_id:
            return field
    raise AssertionError('字段不存在: %s.%s' % (object_id, field_id))


def test_pii_pending_decisions_closed_or_suspended_with_due_date():
    """B16：待确认项每项须有定版判定；挂起项必须有 owner 与未到期到期日。"""
    for key in sorted(PII_PENDING_DECISIONS):
        meta = PII_PENDING_DECISIONS[key]
        assert key in PII_ALLOWLIST, '待确认项未在 PII_ALLOWLIST 登记: %s' % key
        decision = meta.get('decision')
        assert decision in ('keep', 'permanent_mask', 'reveal', 'suspend'), (
            '%s 判定非法: %r' % (key, decision))
        assert str(meta.get('reason') or '').strip(), '%s 缺判定理由' % key

        object_id, field_id = key.split('.', 1)
        field = _schema_field(object_id, field_id)
        semantics = field.get('semantics') or {}
        pii = semantics.get('pii') if isinstance(semantics, dict) else None

        if decision == 'permanent_mask':
            assert isinstance(pii, dict), '%s 应落 YAML semantics.pii' % key
            assert pii.get('revealable') in (False, 'false', 0), (
                '%s 永久脱敏须 revealable: false' % key)
            assert pii.get('mask'), '%s 缺掩码策略' % key
        elif decision == 'reveal':
            assert isinstance(pii, dict), '%s 应落 YAML semantics.pii' % key
            code = str(pii.get('reveal_permission') or '').strip()
            assert code.endswith(':sensitive_read'), (
                '%s 揭示码须显式 <object>:sensitive_read，实际 %r' % (key, code))
        elif decision == 'keep':
            # ③ 不属 PII / 保留原样：不声明揭示码、不加掩码，读面行为不变
            assert not (isinstance(pii, dict) and pii.get('reveal_permission')), key
            assert not (isinstance(pii, dict) and pii.get('mask')), key
        elif decision == 'suspend':
            assert str(meta.get('owner') or '').strip(), '%s 挂起缺 owner' % key
            due_text = str(meta.get('due') or '').strip()
            assert due_text, '%s 挂起缺到期日' % key
            assert date.fromisoformat(due_text) >= date.today(), (
                '%s 挂起已到期（%s），须完成定版' % (key, due_text))
            # safe 默认：不得因挂起临时开放揭示或改变既有读面
            assert not (isinstance(pii, dict) and pii.get('reveal_permission')), key
            assert not (isinstance(pii, dict) and pii.get('mask')), key


def test_no_unfinalized_pending_markers_left_in_allowlist():
    """B16：允许清单不得残留未定版标记（挂起项须显式登记在 PII_PENDING_DECISIONS）。"""
    violations = []
    for key, reason in PII_ALLOWLIST.items():
        if not any(marker in str(reason) for marker in _PENDING_MARKERS):
            continue
        meta = PII_PENDING_DECISIONS.get(key)
        if meta is None or meta.get('decision') != 'suspend':
            violations.append(key)
    assert not violations, '允许清单残留未定版/未登记挂起项: %s' % violations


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
