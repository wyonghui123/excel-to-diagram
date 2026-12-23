# -*- coding: utf-8 -*-
"""[MTD P0 2026-12-23] 主数据目标依赖契约 P0 单测。

覆盖 P0-1：system_object / reference_kind / snapshot_source.invalidation
声明契约与 declaration_consumers 双向完备（D-MTD-21）。
"""
from __future__ import annotations

from meta.core import declaration_consumers, declaration_schema
from meta.core.declaration_schema import ERROR, validate_declaration


def _base(**overrides):
    data = {
        'id': 'demo_object',
        'table_name': 'demo_objects',
        'fields': [
            {'id': 'id', 'type': 'uuid'},
            {'id': 'code', 'type': 'string'},
            {'id': 'org_kind', 'type': 'string'},
            {'id': 'ref_id', 'type': 'uuid', 'nullable': True, 'readonly': True},
        ],
    }
    data.update(overrides)
    return data


def _errors(data):
    return [item for item in validate_declaration(data) if item.level == ERROR]


# ── D-MTD-21 双向完备 ────────────────────────────────────────────────
def test_consumer_keys_are_all_known():
    assert declaration_consumers.orphan_consumer_keys() == []


def test_new_mtd_keys_registered_as_consumers():
    for kind, key in (
        ('system_object', 'role'),
        ('system_object', 'derived_from'),
        ('system_object', 'constraint'),
        ('system_object', 'owner'),
        ('system_object', 'write_owner'),
        ('system_object', 'reason'),
        ('relation_item', 'reference_kind'),
        ('field_snapshot', 'invalidation'),
        ('field_snapshot', 'ttl_seconds'),
    ):
        assert declaration_consumers.consumers_for(kind, key), (
            '{0}.{1} 缺少消费者'.format(kind, key))


# ── system_object ────────────────────────────────────────────────────
def test_system_object_derived_view_valid():
    data = _base(system_object={
        'role': 'derived_view',
        'derived_from': 'org',
        'constraint': {'field': 'org_kind', 'value': 'legal_entity'},
        'owner': 'masterdata.organization',
        'reason': '法人主体是组织域按 org_kind 切片的只读视图',
    })
    assert _errors(data) == []


def test_system_object_rejects_unknown_key_and_bad_role():
    data = _base(system_object={
        'role': 'snapshot',
        'owner': 'masterdata.platform',
        'reason': '角色非法且附带未建模键',
        'readonly': True,
    })
    messages = ' '.join(item.message for item in _errors(data))
    assert '未知声明键' in messages
    assert 'role 非法' in messages


def test_system_object_derived_view_requires_derived_from():
    data = _base(system_object={
        'role': 'derived_view',
        'owner': 'masterdata.organization',
        'reason': '缺少 derived_from 的视图声明',
    })
    messages = ' '.join(item.message for item in _errors(data))
    assert 'derived_from' in messages


def test_system_object_reason_must_be_readable():
    data = _base(system_object={
        'role': 'system_reference',
        'write_owner': 'pricing',
        'owner': 'masterdata.platform',
        'reason': '短',
    })
    messages = ' '.join(item.message for item in _errors(data))
    assert 'reason' in messages


# ── snapshot_source.invalidation ────────────────────────────────────
def test_snapshot_source_invalidation_valid():
    data = _base(fields=[
        {'id': 'id', 'type': 'uuid'},
        {
            'id': 'party_name', 'type': 'string',
            'snapshot_source': {
                'object': 'party', 'field': 'name', 'via': 'party_id',
                'sync': 'on_write', 'invalidation': 'ttl', 'ttl_seconds': 3600,
            },
        },
    ])
    assert _errors(data) == []


def test_snapshot_source_invalidation_enum_and_ttl():
    data = _base(fields=[
        {'id': 'id', 'type': 'uuid'},
        {
            'id': 'party_name', 'type': 'string',
            'snapshot_source': {
                'object': 'party', 'field': 'name', 'via': 'party_id',
                'invalidation': 'eventually', 'ttl_seconds': 0,
            },
        },
    ])
    messages = ' '.join(item.message for item in _errors(data))
    assert 'invalidation 非法' in messages
    assert 'ttl_seconds 必须是正整数' in messages

    data = _base(fields=[
        {'id': 'id', 'type': 'uuid'},
        {
            'id': 'party_name', 'type': 'string',
            'snapshot_source': {
                'object': 'party', 'field': 'name', 'via': 'party_id',
                'invalidation': 'ttl',
            },
        },
    ])
    messages = ' '.join(item.message for item in _errors(data))
    assert 'ttl 必须声明 ttl_seconds' in messages


# ── relation reference_kind=evidence_snapshot ────────────────────────
def _evidence_schema(relation_overrides=None, field_overrides=None):
    field = {'id': 'ref_id', 'type': 'uuid', 'nullable': True, 'readonly': True}
    field.update(field_overrides or {})
    relation = {
        'id': 'demo_to_target', 'type': 'reference', 'target': 'target_object',
        'source_field': 'ref_id', 'target_field': 'id', 'cardinality': 'N:1',
        'enforcement': 'application', 'on_delete': 'set_null',
        'reference_kind': 'evidence_snapshot',
    }
    relation.update(relation_overrides or {})
    return _base(
        fields=[
            {'id': 'id', 'type': 'uuid'},
            {'id': 'code', 'type': 'string'},
            field,
        ],
        relations=[relation],
    )


def test_evidence_snapshot_valid():
    assert _errors(_evidence_schema()) == []


def test_evidence_snapshot_forbids_database_and_cascade():
    data = _evidence_schema(relation_overrides={
        'enforcement': 'database', 'cascade_delete': True,
    })
    messages = ' '.join(item.message for item in _errors(data))
    assert 'evidence_snapshot 必须 enforcement: application' in messages
    assert '禁止 cascade_delete' in messages


def test_evidence_snapshot_requires_set_null_and_nullable_readonly():
    data = _evidence_schema(
        relation_overrides={'on_delete': 'restrict'},
        field_overrides={'nullable': False, 'readonly': False},
    )
    messages = ' '.join(item.message for item in _errors(data))
    assert 'on_delete: set_null' in messages
    assert '必须 nullable: true' in messages
    assert '必须 readonly: true' in messages


def test_evidence_snapshot_forbids_role_constraint():
    data = _evidence_schema(relation_overrides={
        'role_constraint': {'field': 'code', 'value': 'x'},
    })
    messages = ' '.join(item.message for item in _errors(data))
    assert '禁止业务校验型 role_constraint' in messages


def test_unknown_reference_kind_rejected():
    data = _evidence_schema(relation_overrides={'reference_kind': 'weak'})
    messages = ' '.join(item.message for item in _errors(data))
    assert 'reference_kind 非法' in messages
