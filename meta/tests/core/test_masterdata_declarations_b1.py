# -*- coding: utf-8 -*-
"""[B1-0 2026-12-23] 元数据声明层测试（单一事实 + 元数据模型驱动）。

覆盖：
- master_data_profile 键白名单唯一真源（declaration_schema.KNOWN_KEYS）；
- party.yaml merge 声明与旧硬编码常量逐项等价；
- 非法声明被拒（加载期 + 声明校验 + registry 校验）；
- temporal_semantics 声明与 registry 读取（tax_rate=half_open / currency_rate=as_of_latest）；
- 汇率默认 rate_types 从 schema 默认值派生；
- 新键均在 CONSUMERS 且可解析到真实 callable。
"""
import importlib
from pathlib import Path

import yaml

from meta.core import master_data_merge as merge_mod
from meta.core import masterdata_registry as reg
from meta.core.currency_convert import DEFAULT_RATE_TYPES, default_rate_type
from meta.core.declaration_consumers import CONSUMERS, unconsumed_keys
from meta.core.declaration_schema import (
    ERROR,
    KNOWN_KEYS,
    validate_declaration,
)
from meta.core.yaml_loader import parse_master_data_profile

_SCHEMA_DIR = Path(__file__).resolve().parents[2] / 'schemas'


def _schema(name):
    with open(_SCHEMA_DIR / (name + '.yaml'), encoding='utf-8') as fh:
        return yaml.safe_load(fh)


def _decl_errors(doc):
    return [issue for issue in validate_declaration(doc) if issue.level == ERROR]


# ── B1-0a 白名单唯一真源 ──────────────────────────────────────────────

def test_profile_keys_single_source():
    assert reg.PROFILE_KEYS == frozenset(KNOWN_KEYS['master_data_profile'])
    assert 'merge' in KNOWN_KEYS['master_data_profile']
    assert 'enabled' in KNOWN_KEYS['master_data_profile.merge']
    assert {'table', 'column', 'role'} == set(
        KNOWN_KEYS['master_data_profile.merge.reference'])
    assert {'table', 'keys', 'reason'} == set(
        KNOWN_KEYS['master_data_profile.merge.conflict_key'])


def test_parse_profile_uses_known_keys_and_accepts_merge():
    raw = _schema('party')['master_data_profile']
    parsed = parse_master_data_profile(raw, 'party', 'party.yaml')
    assert parsed['merge']['enabled'] is True
    assert parsed['kind'] == 'core'


# ── B1-0b merge 声明与旧常量等价 ──────────────────────────────────────

_LEGACY_PARTY_REFERENCES = [
    ('party_addresses', 'party_id'),
    ('party_tax_registrations', 'party_id'),
    ('customer_accounts', 'relation_id'),
    ('vendor_accounts', 'relation_id'),
]
_LEGACY_PERSON_REFERENCES = [
    ('person_contacts', 'person_id'),
    ('person_identifications', 'person_id'),
    ('person_bank_accounts', 'person_id'),
    ('person_documents', 'person_id'),
    ('dependents', 'person_id'),
    ('dependents', 'dependent_person_id'),
    ('qualification_holdings', 'holder_party_id'),
    ('do_not_rehires', 'person_id'),
    ('external_workers', 'person_id'),
]
_LEGACY_PERSON_CONFLICTS = {
    'person_contacts': (('contact_type', 'value'), 'duplicate_contact'),
    'person_identifications': (('id_type', 'id_number_hash'), 'duplicate_identification'),
    'person_bank_accounts': (('account_no_hash',), 'duplicate_bank_account'),
    'person_documents': (('document_type_code', 'document_no'), 'duplicate_document'),
    'dependents': (('full_name', 'birth_date'), 'duplicate_dependent'),
    'qualification_holdings': (('qualification_code', 'issue_date'), 'duplicate_qualification'),
    'do_not_rehires': (('external_worker_id',), 'duplicate_do_not_rehire'),
}


def test_party_merge_declaration_matches_legacy_snapshot():
    raw = _schema('party')
    merge_profile = merge_mod._merge_profile(raw)
    assert merge_profile['enabled'] is True
    assert merge_mod._reference_entries(merge_profile) == [
        (t, c, {'customer_accounts': 'customer',
                'vendor_accounts': 'vendor'}.get(t, ''))
        for t, c in _LEGACY_PARTY_REFERENCES
    ]
    assert [(t, c) for t, c, _r in merge_mod._reference_entries(
        merge_profile, 'person_references')] == _LEGACY_PERSON_REFERENCES
    assert merge_mod._person_conflict_map(merge_profile) == _LEGACY_PERSON_CONFLICTS
    assert set(merge_profile['forbidden_direct_tables']) == {
        'employees', 'external_workers'}


# ── 非法声明被拒 ──────────────────────────────────────────────────────

def _base_profile(**merge):
    return {
        'kind': 'core', 'domain': 'party', 'owner': 'masterdata.party',
        'sharing': 'tenant', 'merge': merge,
    }


def test_merge_declaration_invalid_cases_rejected():
    # enabled=true 但 references 为空
    issues = _decl_errors({
        'id': 'demo',
        'master_data_profile': _base_profile(enabled=True, references=[]),
    })
    assert any('references 必须非空' in i.message for i in issues)

    # merge 未知键
    issues = _decl_errors({
        'id': 'demo',
        'master_data_profile': _base_profile(enabled=False, bogus_key=1),
    })
    assert any('bogus_key' in i.message for i in issues)

    # person_conflict_keys.table 不在 person_references
    issues = _decl_errors({
        'id': 'demo',
        'master_data_profile': _base_profile(
            enabled=True,
            references=[{'table': 'party_addresses', 'column': 'party_id'}],
            person_references=[{'table': 'person_contacts', 'column': 'person_id'}],
            person_conflict_keys=[{
                'table': 'person_documents', 'keys': ['document_no'],
                'reason': 'duplicate_document',
            }],
        ),
    })
    assert any('未出现在 person_references' in i.message for i in issues)

    # disabled=false 仍声明 references（死配置）
    issues = _decl_errors({
        'id': 'demo',
        'master_data_profile': _base_profile(
            enabled=False,
            references=[{'table': 'party_addresses', 'column': 'party_id'}],
        ),
    })
    assert any('不得声明 references' in i.message for i in issues)

    # person_references 为空时，person_conflict_keys.table 同样必须被拒
    issues = _decl_errors({
        'id': 'demo',
        'master_data_profile': _base_profile(
            enabled=True,
            references=[{'table': 'party_addresses', 'column': 'party_id'}],
            person_conflict_keys=[{
                'table': 'person_contacts', 'keys': ['value'],
                'reason': 'duplicate_contact',
            }],
        ),
    })
    assert any('未出现在 person_references' in i.message for i in issues)


def test_mdl04_role_must_be_in_party_relation_enum(tmp_path):
    from meta.masterdata.lint_rules.declarations import _check_mdl04
    schemas = tmp_path / 'meta' / 'schemas'
    schemas.mkdir(parents=True)
    (schemas / 'party_relation.yaml').write_text(
        yaml.safe_dump(_schema('party_relation'), allow_unicode=True),
        encoding='utf-8')
    bad = {
        'id': 'demo',
        'table_name': 'party_addresses',
        'fields': [{'id': 'id'}],
        'master_data_profile': _base_profile(
            enabled=True,
            references=[{'table': 'party_addresses', 'column': 'party_id',
                         'role': 'not_a_role'}],
        ),
    }
    (schemas / 'demo.yaml').write_text(
        yaml.safe_dump(bad, allow_unicode=True), encoding='utf-8')
    messages = [item['message'] for item in _check_mdl04(tmp_path)]
    assert any('不在 party_relation.role 枚举内' in m for m in messages)

    # 合法声明（真实 party.yaml）不被误报
    assert _check_mdl04(_SCHEMA_DIR.parents[1]) == []


def test_mdl03_requires_half_open_for_effective_from(tmp_path):
    from meta.masterdata.lint_rules.declarations import _check_mdl03
    schemas = tmp_path / 'meta' / 'schemas'
    schemas.mkdir(parents=True)
    (schemas / 'demo.yaml').write_text(
        yaml.safe_dump({'id': 'demo', 'table_name': 'demos',
                        'fields': [{'id': 'effective_from'}]}, allow_unicode=True),
        encoding='utf-8')
    messages = [item['message'] for item in _check_mdl03(tmp_path)]
    assert any('必须声明 temporal_semantics: half_open' in m for m in messages)

    # 真实 schema 全量已声明，不产生 MDL-03 违规
    assert _check_mdl03(_SCHEMA_DIR.parents[1]) == []


def test_parse_profile_rejects_invalid_merge_at_load():
    bad = _base_profile(enabled=True, references=[])
    try:
        parse_master_data_profile(
            {'kind': 'core', 'domain': 'party', 'owner': 'x',
             'sharing': 'tenant', 'merge': bad['merge']}, 'demo', 'demo.yaml')
    except ValueError as exc:
        assert 'merge 声明非法' in str(exc)
    else:
        raise AssertionError('应为非法 merge 声明抛 ValueError')


def test_temporal_semantics_invalid_value_rejected():
    issues = _decl_errors({'id': 'demo', 'temporal_semantics': 'bogus'})
    assert any('temporal_semantics' in i.message for i in issues)

    # registry 校验：tax_rate 缺声明 / 值错
    violations = reg.validate_registry([
        {'id': 'tax_rate', 'table_name': 'tax_rates',
         'fields': [{'id': 'effective_from'}], 'temporal_semantics': 'as_of_latest'},
    ])
    messages = '\n'.join(v[2] for v in violations)
    assert 'L13' in messages and 'half_open' in messages


# ── B1-0c temporal_semantics 读取 ─────────────────────────────────────

def test_temporal_semantics_of_reads_schema_declarations():
    assert reg.temporal_semantics_of(_schema('tax_rate')) == 'half_open'
    assert reg.temporal_semantics_of(_schema('currency_rate')) == 'as_of_latest'
    assert reg.temporal_semantics_of({'id': 'x'}) == ''


# ── B1-0d 默认汇率类型从 schema 派生 ─────────────────────────────────

def test_default_rate_types_derived_from_schema():
    currency_rate = _schema('currency_rate')
    rate_type_field = next(f for f in currency_rate['fields']
                           if isinstance(f, dict) and f.get('id') == 'rate_type')
    assert default_rate_type() == rate_type_field['default']
    assert DEFAULT_RATE_TYPES == (rate_type_field['default'],)


# ── 声明消费登记（四件套）────────────────────────────────────────────

def test_new_declaration_keys_registered_with_real_consumers():
    assert unconsumed_keys() == {}
    for kind, key in (
        ('master_data_profile', 'merge'),
        ('master_data_profile.merge', 'enabled'),
        ('master_data_profile.merge.reference', 'table'),
        ('master_data_profile.merge.conflict_key', 'reason'),
        ('bo', 'temporal_semantics'),
    ):
        path = '%s.%s' % (kind, key)
        consumers = (CONSUMERS.get(path)
                     or CONSUMERS.get(kind + '.*')
                     or CONSUMERS.get(kind))
        assert consumers, '缺少 CONSUMERS 登记: %s' % path
        for dotted in consumers:
            module_name, attr = dotted.rsplit('.', 1)
            module = importlib.import_module(module_name)
            assert hasattr(module, attr), '消费方不可解析: %s' % dotted
