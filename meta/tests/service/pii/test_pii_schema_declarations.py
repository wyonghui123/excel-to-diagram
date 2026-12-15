# -*- coding: utf-8 -*-
"""跨领域 PII 声明测试（spec-pii-permission-adaptation-2026-12-15 批 2）。

覆盖非 HCM 外部联系人：提货授权人永久脱敏、销售/采购订单联系人共享域码、
电子签参与者脱敏 + 域码揭示、以及导出排除。
"""
from types import SimpleNamespace

import pytest

from meta.core.field_masking_service import _mask_pii_value, mask_record
from meta.core.models import registry
from meta.core.pii_targets import resolve_target
from meta.services.import_export.export_headers_mixin import ExportHeadersMixin
from meta.services.permission_sync_service import derive_object_permissions


def _field(object_type, field_id):
    obj = registry.get(object_type)
    assert obj is not None, '对象未注册: %s' % object_type
    for meta_field in obj.fields:
        if meta_field.id == field_id:
            return obj, meta_field
    raise AssertionError('字段不存在: %s.%s' % (object_type, field_id))


def _export_checker():
    holder = SimpleNamespace(_build_default_exclude_fields=lambda meta_obj: set())
    return lambda meta_obj, field: ExportHeadersMixin._should_export_field(
        holder, meta_obj, field)


def test_fulfillment_pickup_permanent_mask_without_target():
    assert resolve_target('fulfillment_pickup', 'authorized_pickup_name') is None
    assert resolve_target('fulfillment_pickup', 'authorized_pickup_phone') is None
    assert 'fulfillment_pickup:decrypt' not in derive_object_permissions(
        registry.get('fulfillment_pickup'))

    masked = mask_record('fulfillment_pickup', {
        'id': 1,
        'pickup_code': '8888',
        'authorized_pickup_name': '张三',
        'authorized_pickup_phone': '13800001234',
    })
    assert masked['pickup_code'] == '8888'
    assert masked['authorized_pickup_name'] == '张*'
    assert masked['authorized_pickup_phone'] == '*******1234'

    obj, name_field = _field('fulfillment_pickup', 'authorized_pickup_name')
    _, phone_field = _field('fulfillment_pickup', 'authorized_pickup_phone')
    check = _export_checker()
    assert check(obj, name_field) is False
    assert check(obj, phone_field) is False


@pytest.mark.parametrize('object_type', ['sales_order', 'purchase_order'])
def test_order_contact_shared_permission_and_mask(object_type):
    assert 'order_contact:sensitive_read' in derive_object_permissions(
        registry.get(object_type))

    name_target = resolve_target(object_type, 'contact_name_text')
    phone_target = resolve_target(object_type, 'contact_phone_text')
    assert name_target is not None
    assert phone_target is not None
    assert name_target['permission'] == 'order_contact:sensitive_read'
    assert name_target['level'] == 'L3'
    assert phone_target['permission'] == 'order_contact:sensitive_read'
    assert phone_target['level'] == 'L3'

    masked = mask_record(object_type, {
        'id': 1,
        'order_no': 'SO-1',
        'contact_name_text': '李四',
        'contact_phone_text': '13912345678',
    })
    assert masked['order_no'] == 'SO-1'
    assert masked['contact_name_text'] == '李*'
    assert masked['contact_phone_text'] == '*******5678'

    obj, name_field = _field(object_type, 'contact_name_text')
    _, phone_field = _field(object_type, 'contact_phone_text')
    check = _export_checker()
    assert check(obj, name_field) is False
    assert check(obj, phone_field) is False


def test_signature_participant_contact_masked_and_revealable():
    assert 'esign_contact:sensitive_read' in derive_object_permissions(
        registry.get('signature_participant'))

    email_target = resolve_target('signature_participant', 'email')
    mobile_target = resolve_target('signature_participant', 'mobile')
    assert email_target is not None
    assert mobile_target is not None
    assert email_target['permission'] == 'esign_contact:sensitive_read'
    assert mobile_target['permission'] == 'esign_contact:sensitive_read'
    assert email_target['level'] == 'L3'
    assert mobile_target['level'] == 'L3'

    masked = mask_record('signature_participant', {
        'id': 1,
        'display_name': '王五',
        'email': 'wang@example.com',
        'mobile': '13700001234',
    })
    assert masked['display_name'] == '王五'
    assert masked['email'] == '[REDACTED]'
    assert masked['mobile'] == '*******1234'

    obj, email_field = _field('signature_participant', 'email')
    _, mobile_field = _field('signature_participant', 'mobile')
    check = _export_checker()
    assert check(obj, email_field) is False
    assert check(obj, mobile_field) is False


@pytest.mark.parametrize('object_type,field_id,mask', [
    ('person_profile', 'mobile', 'phone'),
    ('person_profile', 'email', 'email'),
    ('person_contact', 'value', 'auto'),
    ('occupational_health_exam', 'restriction_note', 'redacted'),
])
def test_hcm_legacy_restricted_declared_in_semantics_pii(object_type, field_id, mask):
    """HCM 遗留 restricted 字段补齐 semantics.pii，保持 restricted 兼容且不可揭示。"""
    obj, field = _field(object_type, field_id)
    assert field.semantics.sensitivity == 'restricted'
    pii = field.semantics.pii
    assert pii['level'] == 'L3'
    assert pii['mask'] == mask
    assert pii['revealable'] is False
    assert resolve_target(object_type, field_id) is None
    assert ('%s:decrypt' % object_type) not in derive_object_permissions(obj)


def test_hcm_pii_mask_strategies_preserve_restricted_output():
    assert _mask_pii_value('phone', '13800138000') == '138****8000'
    assert _mask_pii_value('email', 'alice@example.com') == 'a***@example.com'
    assert _mask_pii_value('auto', 'alice@example.com') == 'a***@example.com'
    assert _mask_pii_value('auto', '13800138000') == '138****8000'
    assert _mask_pii_value('auto', '上海市浦东新区 1 号') == '[REDACTED]'


def test_person_profile_and_contact_mask_output_unchanged():
    profile = mask_record('person_profile', {
        'id': 1,
        'mobile': '13800138000',
        'email': 'alice@example.com',
    })
    assert profile['mobile'] == '138****8000'
    assert profile['email'] == 'a***@example.com'

    phone_contact = mask_record('person_contact', {
        'contact_type': 'mobile',
        'value': '13800138000',
    })
    assert phone_contact['contact_type'] == 'mobile'
    assert phone_contact['value'] == '138****8000'

    email_contact = mask_record('person_contact', {
        'contact_type': 'email',
        'value': 'alice@example.com',
    })
    assert email_contact['value'] == 'a***@example.com'

    address_contact = mask_record('person_contact', {
        'contact_type': 'address',
        'value': '上海市浦东新区 1 号',
    })
    assert address_contact['value'] == '[REDACTED]'
