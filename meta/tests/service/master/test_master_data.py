# -*- coding: utf-8 -*-
"""主数据治理通用能力（MDM-P0 2026-11-22）。

覆盖：
1. `item_xref` 身份声明：强键 `(item_id, partner_type, partner_id)`、弱键 `part_no`；
2. 通用查重：强键 block / 弱键 warn / 空值跳过 / 只读；
3. `mastered_by` 解析与 compose 逐层回退、on_conflict；
4. lint：缺 compose、非 CDE、未知 token、source='*' 约束、声明与索引打架。
"""

import os
import sys

import yaml

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.business_key_resolver import resolve_lookup_keys, resolve_unique_keys
from meta.core.master_data import check_duplicates, resolve_field_conflicts
from meta.core.models import (
    FieldStorage,
    FieldType,
    MetaAlternativeKey,
    MetaField,
    MetaObject,
)
from meta.core.models_annotations import SemanticAnnotation
from meta.core.yaml_loader import parse_meta_object
from meta.tools.lint_metamodel import lint_master_data


def _field(field_id, cde=False):
    return MetaField(
        id=field_id,
        name=field_id,
        field_type=FieldType.STRING,
        db_column=field_id,
        semantics=SemanticAnnotation(cde=cde),
        storage=FieldStorage.STORED,
    )


def _item_xref_object():
    obj = MetaObject(
        id='item_xref',
        name='物料伙伴对照',
        table_name='item_xrefs',
        fields=[
            _field('id'), _field('item_id'), _field('partner_type'),
            _field('partner_id'), _field('part_no'),
        ],
    )
    obj.alternative_keys = [
        MetaAlternativeKey(
            id='item_partner_key',
            fields=['item_id', 'partner_type', 'partner_id'],
            unique=True,
            primary=True,
        ),
        MetaAlternativeKey(
            id='partner_part_no_key',
            fields=['partner_type', 'partner_id', 'part_no'],
            unique=False,
            lookup=True,
        ),
    ]
    return obj


class _ScriptedDS:
    """按 SQL 片段返回固定行的只读假数据源。"""

    def __init__(self, mapping=None):
        self.mapping = mapping or {}
        self.calls = []

    def query(self, sql, params=()):
        self.calls.append((sql, params))
        for token, rows in self.mapping.items():
            if token in sql:
                return rows
        return []


# ─── 身份声明 ───────────────────────────────────────────────────────────

class TestItemXrefIdentity:

    def test_strong_and_weak_keys_resolved(self):
        obj = _item_xref_object()
        strong = {g.key_id: g for g in resolve_unique_keys(obj)}
        weak = {g.key_id: g for g in resolve_lookup_keys(obj)}

        assert 'item_partner_key' in strong
        assert list(strong['item_partner_key'].field_ids) == [
            'item_id', 'partner_type', 'partner_id']
        assert 'partner_part_no_key' in weak
        assert 'partner_part_no_key' not in strong

    def test_real_schema_declaration_matches_unique_index(self):
        path = os.path.join(PROJECT_ROOT, 'meta', 'schemas', 'item_xref.yaml')
        with open(path, encoding='utf-8') as handle:
            raw = yaml.safe_load(handle)

        keys = {item['id']: item for item in raw['alternative_keys']}
        assert keys['item_partner_key']['fields'] == [
            'item_id', 'partner_type', 'partner_id']
        assert keys['partner_part_no_key']['unique'] is False
        assert keys['partner_part_no_key']['lookup'] is True

        unique_indexes = [i for i in raw['indexes'] if i.get('unique')]
        assert any(i['fields'] == keys['item_partner_key']['fields']
                   for i in unique_indexes)


# ─── 通用查重 ───────────────────────────────────────────────────────────

class TestCheckDuplicates:

    def test_strong_key_hit_blocks(self):
        ds = _ScriptedDS({'item_id = ?': [{'id': 7, 'uid': 'U-7'}]})
        result = check_duplicates(
            _item_xref_object(),
            {'item_id': 1, 'partner_type': 'customer',
             'partner_id': 9, 'part_no': 'C-01'},
            data_source=ds,
        )
        assert result.decision == 'block'
        assert result.level == 'external'
        assert result.overridable is True
        assert result.hits[0].key_type == 'strong'
        assert result.hits[0].level == 'external'
        assert result.hits[0].object_id == 7

    def test_legal_identity_blocks_without_override(self):
        obj = MetaObject(
            id='party', name='往来单位', table_name='parties',
            fields=[_field('id'), _field('tax_id', cde=True)],
        )
        obj.alternative_keys = [
            MetaAlternativeKey(id='tax_id_key', fields=['tax_id'],
                               unique=True, primary=True),
        ]
        ds = _ScriptedDS({'tax_id = ?': [{'id': 3, 'uid': 'U-3'}]})
        result = check_duplicates(obj, {'tax_id': '91310000X'}, data_source=ds)
        assert result.decision == 'block'
        assert result.level == 'legal'
        assert result.overridable is False
        assert result.hits[0].level == 'legal'

    def test_weak_key_hit_warns(self):
        ds = _ScriptedDS({'part_no = ?': [{'id': 11, 'uid': None}]})
        result = check_duplicates(
            _item_xref_object(),
            {'item_id': 1, 'partner_type': 'customer',
             'partner_id': 9, 'part_no': 'C-01'},
            data_source=ds,
        )
        assert result.decision == 'warn'
        assert result.level == 'weak'
        assert result.overridable is True
        assert result.hits[0].key_type == 'weak'

    def test_empty_candidate_clears(self):
        result = check_duplicates(_item_xref_object(), {}, data_source=_ScriptedDS())
        assert result.decision == 'clear'

    def test_empty_key_value_skips_group(self):
        ds = _ScriptedDS()
        result = check_duplicates(
            _item_xref_object(),
            {'item_id': 1, 'partner_type': 'customer', 'partner_id': 9,
             'part_no': '   '},
            data_source=ds,
        )
        assert result.decision == 'clear'
        assert all('part_no = ?' not in sql for sql, _ in ds.calls)


# ─── mastered_by 解析与裁决 ─────────────────────────────────────────────

def _party_object(mastered_by):
    obj = MetaObject(
        id='party',
        name='往来单位',
        table_name='parties',
        fields=[_field('id'), _field('legal_name', cde=True)],
    )
    obj.mastered_by = list(mastered_by)
    return obj


def _mastered(source='SZ01', compose=None, on_conflict='reject'):
    return {
        'field': 'legal_name',
        'source': source,
        'compose': compose or ['source', 'most_recent', 'tiebreaker_keep_local'],
        'on_conflict': on_conflict,
    }


class TestMasteredBy:

    def test_parse_meta_object_reads_declaration(self):
        obj = parse_meta_object({
            'id': 'party',
            'name': '往来单位',
            'table_name': 'parties',
            'fields': [
                {'id': 'id', 'name': 'ID', 'type': 'integer', 'db_column': 'id'},
                {'id': 'legal_name', 'name': '法定名称', 'type': 'string',
                 'db_column': 'legal_name', 'semantics': {'cde': True}},
            ],
            'mastered_by': [_mastered()],
        })
        assert obj.mastered_by[0]['field'] == 'legal_name'
        assert obj.mastered_by[0]['compose'][0] == 'source'
        assert obj.get_field('legal_name').semantics.cde is True

    def test_source_token_takes_incoming(self):
        obj = _party_object([_mastered(compose=['source', 'tiebreaker_keep_local'])])
        result = resolve_field_conflicts(
            obj, {'legal_name': '本地'}, {'legal_name': '报文'}, 'SZ01')
        assert result.decision == 'applied'
        assert result.fields[0].action == 'take_incoming'
        assert result.fields[0].token == 'source'

    def test_source_mismatch_falls_back_to_keep_local(self):
        obj = _party_object([_mastered(compose=['source', 'tiebreaker_keep_local'])])
        result = resolve_field_conflicts(
            obj, {'legal_name': '本地'}, {'legal_name': '报文'}, 'OTHER')
        assert result.fields[0].action == 'keep_local'

    def test_unresolved_hits_on_conflict_reject(self):
        obj = _party_object([_mastered(source='*', compose=['most_recent'],
                                       on_conflict='reject')])
        result = resolve_field_conflicts(
            obj, {'legal_name': '本地'}, {'legal_name': '报文'}, 'OTHER')
        assert result.decision == 'rejected'
        assert 'legal_name' in result.conflicts


# ─── lint ───────────────────────────────────────────────────────────────

def _raw_mastered(mastered_by, fields=None):
    return {
        'id': 'party',
        'name': '往来单位',
        'table_name': 'parties',
        'fields': fields or [
            {'id': 'id', 'name': 'ID', 'db_column': 'id'},
            {'id': 'legal_name', 'name': '法定名称', 'db_column': 'legal_name',
             'semantics': {'cde': True}},
        ],
        'mastered_by': mastered_by,
    }


def _reasons(violations):
    return ' | '.join(reason for _label, _where, reason in violations)


class TestLintMasterData:

    def test_missing_compose_fails(self):
        violations, _ = lint_master_data([
            ('party.yaml', _raw_mastered([{
                'field': 'legal_name', 'source': 'SZ01', 'on_conflict': 'reject',
            }])),
        ])
        assert 'compose' in _reasons(violations)

    def test_non_cde_field_fails(self):
        fields = [
            {'id': 'id', 'name': 'ID', 'db_column': 'id'},
            {'id': 'legal_name', 'name': '法定名称', 'db_column': 'legal_name'},
        ]
        violations, _ = lint_master_data([
            ('party.yaml', _raw_mastered([_mastered()], fields=fields)),
        ])
        assert 'cde' in _reasons(violations)

    def test_unknown_token_fails(self):
        violations, _ = lint_master_data([
            ('party.yaml', _raw_mastered([_mastered(compose=['bogus'])])),
        ])
        assert '未知 compose token' in _reasons(violations)

    def test_source_star_cannot_start_with_source(self):
        violations, _ = lint_master_data([
            ('party.yaml', _raw_mastered([
                _mastered(source='*', compose=['source', 'most_recent']),
            ])),
        ])
        assert "source='*'" in _reasons(violations)

    def test_key_declaration_conflicts_with_index(self):
        raw = {
            'id': 'x',
            'name': 'x',
            'table_name': 'xs',
            'fields': [{'id': 'a', 'name': 'a'}, {'id': 'b', 'name': 'b'}],
            'alternative_keys': [
                {'id': 'k', 'fields': ['a', 'b'], 'unique': False, 'lookup': True},
            ],
            'indexes': [{'fields': ['a', 'b'], 'unique': True}],
        }
        violations, _ = lint_master_data([('x.yaml', raw)])
        assert '声明 unique=false' in _reasons(violations)
