# -*- coding: utf-8 -*-
"""[P4-4 2026-11-23] 声明版本 / 迁移注册表 / deprecated_from 宽限期测试。"""
from datetime import date

from meta.core.transition_engine import (
    Transition,
    deprecation_notices,
    validate_schema,
)
from meta.tools import migration_registry

BO_ID = 'demo'
BASE = Transition(object_type=BO_ID, action='submit', from_states=('draft',),
                  to_state='submitted')


def test_fingerprint_is_stable():
    assert (migration_registry.transitions_fingerprint([BASE])
            == migration_registry.transitions_fingerprint([BASE]))


def test_fingerprint_changes_with_semantics():
    changed = Transition(object_type=BO_ID, action='submit',
                         from_states=('draft', 'legacy'), to_state='submitted')

    assert (migration_registry.transitions_fingerprint([BASE])
            != migration_registry.transitions_fingerprint([changed]))


def test_register_and_check_roundtrip(tmp_path):
    registry = tmp_path / 'registry.yaml'
    declared = {BO_ID: [BASE]}

    migration_registry.register(declared, path=registry)
    assert migration_registry.check(declared, registry) == []

    entry = migration_registry.load_registry(registry)['objects'][BO_ID]
    assert entry['declaration_version'] == 1


def test_declaration_change_requires_review(tmp_path):
    registry = tmp_path / 'registry.yaml'
    migration_registry.register({BO_ID: [BASE]}, path=registry)

    changed = {BO_ID: [Transition(object_type=BO_ID, action='submit',
                                  from_states=('draft', 'legacy'),
                                  to_state='submitted')]}
    issues = migration_registry.check(changed, registry)

    assert issues and '已变更' in issues[0]

    migration_registry.register(changed, path=registry)
    entry = migration_registry.load_registry(registry)['objects'][BO_ID]
    assert entry['declaration_version'] == 2
    assert migration_registry.check(changed, registry) == []


def test_unregistered_object_is_reported(tmp_path):
    registry = tmp_path / 'registry.yaml'
    issues = migration_registry.check({BO_ID: [BASE]}, registry)

    assert issues and '未登记' in issues[0]


def test_deprecated_from_within_grace_has_notice():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_from=('draft',),
                            deprecated_until='2999-12-31')

    notices = deprecation_notices([transition], today=date(2026, 11, 23))

    assert notices and '宽限期' in notices[0]
    assert validate_schema(BO_ID, [transition], ['draft', 'submitted']) == []


def test_expired_deprecation_is_error():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_from=('draft',),
                            deprecated_until='2000-01-01')

    problems = validate_schema(BO_ID, [transition], ['draft', 'submitted'])

    assert problems and '宽限期已' in problems[0]


def test_deprecated_from_must_be_subset_of_from():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_from=('legacy',),
                            deprecated_until='2999-12-31')

    problems = validate_schema(BO_ID, [transition], ['draft', 'submitted'])

    assert problems and 'deprecated_from 不在 from' in problems[0]


def test_deprecated_until_requires_deprecated_from():
    transition = Transition(object_type=BO_ID, action='submit',
                            from_states=('draft',), to_state='submitted',
                            deprecated_until='2999-12-31')

    problems = validate_schema(BO_ID, [transition], ['draft', 'submitted'])

    assert problems and '缺少 deprecated_from' in problems[0]
