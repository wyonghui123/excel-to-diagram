# -*- coding: utf-8 -*-
"""PII 可揭示目标派生层测试（spec D-PT-02/03）。

覆盖: 现有三对象快照 / 别名兼容 / 虚拟字段与无 pii 字段排除 /
      新增对象零代码改动 / L4 集合推导 / 条件揭示判断。
"""
import pytest

from meta.core import pii_targets
from meta.core.models import (
    FieldType,
    MetaField,
    MetaObject,
    SemanticAnnotation,
    registry,
)


@pytest.fixture(autouse=True)
def _clean_cache():
    pii_targets.reset_cache()
    yield
    pii_targets.reset_cache()


def test_person_identification_snapshot():
    target = pii_targets.resolve_target(
        'person_identification', 'id_number')
    assert target == {
        'table': 'person_identifications',
        'column': 'id_number_encrypted',
        'level': 'L3',
        'encrypted': True,
        'permission': 'person_identification:decrypt',
        'conditional_on': '',
    }


def test_bank_account_snapshot_and_iban_alias():
    account = pii_targets.resolve_target(
        'person_bank_account', 'account_no')
    assert account['column'] == 'account_no_encrypted'
    assert account['permission'] == 'person_bank_account:decrypt'
    assert account['encrypted'] is True

    # YAML 揭示键是 plain_field=iban_plain，物理列是 iban；
    # 历史调用方传 'iban' 必须继续命中。
    iban = pii_targets.resolve_target('person_bank_account', 'iban')
    assert iban is not None
    assert iban['column'] == 'iban'
    assert iban['permission'] == 'person_bank_account:decrypt'

    by_key = pii_targets.resolve_target('person_bank_account', 'iban_plain')
    assert by_key['column'] == 'iban'


def test_person_document_is_l4_conditional():
    targets = pii_targets.get_targets()['person_document']
    assert set(targets) == {'document_ref', 'document_no'}
    for target in targets.values():
        assert target.level == 'L4'
        assert target.encrypted is False
        assert target.permission == 'person_document:sensitive_read'
        assert target.conditional_on == 'is_sensitive'
    assert pii_targets.is_l4_object('person_document') is True
    assert pii_targets.is_l4_object('person_identification') is False


def test_dependent_masked_fields_resolve_to_object_permission():
    targets = pii_targets.get_targets()['dependent']
    assert set(targets) == {'full_name', 'birth_date'}
    for target in targets.values():
        assert target.level == 'L3'
        assert target.encrypted is False
        assert target.permission == 'dependent:decrypt'
    assert pii_targets.is_l4_object('dependent') is False


def test_conditional_hit_requires_row_flag():
    target = pii_targets.resolve_target(
        'person_document', 'document_ref')
    assert pii_targets.is_conditional_hit(target, {'is_sensitive': 1}) is True
    assert pii_targets.is_conditional_hit(target, {'is_sensitive': True}) is True
    assert pii_targets.is_conditional_hit(target, {'is_sensitive': 0}) is False
    assert pii_targets.is_conditional_hit(target, {}) is False

    # 未声明 conditional_on 的目标恒为真
    plain = pii_targets.resolve_target(
        'person_identification', 'id_number')
    assert pii_targets.is_conditional_hit(plain, {}) is True


def test_virtual_and_plain_alias_fields_excluded():
    # id_number_plain 是虚拟明文字段（virtual），不应成为独立目标
    assert pii_targets.resolve_target(
        'person_identification', 'id_number_plain') is None
    # 未声明 pii 的虚拟字段同样不进入目标
    assert pii_targets.resolve_target('person_identification', 'id') is None


def test_new_object_needs_no_code_change():
    probe = MetaObject(
        id='pii_probe_bo', name='PII 探测对象', table_name='pii_probe_bo')
    probe.fields.append(MetaField(
        id='secret_text', name='敏感文本',
        field_type=FieldType.STRING, db_column='secret_text',
        semantics=SemanticAnnotation(
            pii={'level': 'L4', 'mask': 'redacted'})))
    registry.register(probe)
    pii_targets.reset_cache()
    try:
        target = pii_targets.resolve_target('pii_probe_bo', 'secret_text')
        assert target is not None
        assert target['permission'] == 'pii_probe_bo:decrypt'
        assert pii_targets.is_l4_object('pii_probe_bo') is True
    finally:
        registry.unregister('pii_probe_bo')
        pii_targets.reset_cache()


def test_unknown_object_or_field_returns_none():
    assert pii_targets.resolve_target('no_such_object', 'x') is None
    assert pii_targets.resolve_target('person_identification', 'nope') is None
    assert pii_targets.is_l4_object('no_such_object') is False


def test_revealable_false_fields_are_not_targets():
    """显式 revealable: false（永久脱敏）不得派生揭示目标，也不参与 L4 判定。"""
    probe = MetaObject(
        id='pii_probe_hidden', name='永久脱敏探测对象',
        table_name='pii_probe_hidden')
    probe.fields.append(MetaField(
        id='permanent_secret', name='永久脱敏字段',
        field_type=FieldType.STRING, db_column='permanent_secret',
        semantics=SemanticAnnotation(
            pii={'level': 'L4', 'mask': 'redacted', 'revealable': False})))
    probe.fields.append(MetaField(
        id='flagged_hidden', name='字符串 false 同样不可揭示',
        field_type=FieldType.STRING, db_column='flagged_hidden',
        semantics=SemanticAnnotation(
            pii={'level': 'L3', 'mask': 'name', 'revealable': 'false'})))
    registry.register(probe)
    pii_targets.reset_cache()
    try:
        assert pii_targets.resolve_target(
            'pii_probe_hidden', 'permanent_secret') is None
        assert pii_targets.resolve_target(
            'pii_probe_hidden', 'flagged_hidden') is None
        assert 'pii_probe_hidden' not in pii_targets.get_targets()
        assert pii_targets.is_l4_object('pii_probe_hidden') is False
    finally:
        registry.unregister('pii_probe_hidden')
        pii_targets.reset_cache()


def test_revealable_default_still_derives_target():
    """未声明 revealable 时保持既有默认口径（可揭示），兼容存量声明。"""
    probe = MetaObject(
        id='pii_probe_default', name='默认可揭示探测对象',
        table_name='pii_probe_default')
    probe.fields.append(MetaField(
        id='secret_text', name='敏感文本',
        field_type=FieldType.STRING, db_column='secret_text',
        semantics=SemanticAnnotation(
            pii={'level': 'L3', 'mask': 'redacted'})))
    registry.register(probe)
    pii_targets.reset_cache()
    try:
        target = pii_targets.resolve_target(
            'pii_probe_default', 'secret_text')
        assert target is not None
        assert target['permission'] == 'pii_probe_default:decrypt'
    finally:
        registry.unregister('pii_probe_default')
        pii_targets.reset_cache()