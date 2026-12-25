# -*- coding: utf-8 -*-
"""[B17 2026-12-16] 规则 ID 入 YAML 守卫（spec §5）。

覆盖：
  1. 真实 schema 规则 ID 覆盖率 100%、格式/唯一性/别名/action_ref 零违规；
  2. 发布快照与 previous_ids / retired 契约（已删除 ID 不得复用）；
  3. 缺 id、非法 slug、重复 ID、别名冲突、悬空 action_ref 的负向拦截；
  4. lint_metamodel --rule-ids 与 declaration_gate 同口径接入。
"""
from meta.core.rule_ids import (
    RULE_KINDS,
    build_snapshot,
    collect_rule_entries,
    coverage_counts,
    lint_rule_ids,
)
from meta.tools import declaration_gate, lint_metamodel


def _doc(object_id, **extra):
    raw = {'id': object_id}
    raw.update(extra)
    return ('%s.yaml' % object_id, raw)


def test_real_schema_rule_ids_zero_violation_and_full_coverage():
    violations, scanned = lint_rule_ids()
    assert scanned > 0
    assert violations == [], violations[:20]
    counts = coverage_counts()
    for kind in RULE_KINDS:
        assert counts.get(kind, 0) > 0, (kind, counts)
    assert sum(counts.values()) == scanned


def test_snapshot_contract_is_in_sync():
    violations, _ = lint_rule_ids()
    assert not [v for v in violations if v[0] == 'rule_id_snapshot']


def test_rule_id_guard_rejects_missing_and_malformed_ids():
    docs = [
        _doc('synthetic_bad',
             deletion_policy={'restrict_on': []},
             approval={'approve_permission': 'synthetic_bad:approve'},
             state_field_policies={'draft': {'required': True}}),
    ]
    violations, _ = lint_rule_ids(docs)
    paths = {v[1] for v in violations if v[2] == '缺少规则 id'}
    assert {'deletion_policy', 'approval',
            'state_field_policies[draft]'} <= paths, violations

    bad_slug = [
        _doc('synthetic_bad', deletion_policy={'id': 'Bad-Slug'}),
    ]
    violations, _ = lint_rule_ids(bad_slug)
    assert any('slug 非法' in v[2] for v in violations), violations

    bad_kind = [
        _doc('synthetic_bad', rules=[{'id': 'x_rule', 'type': 'unknown_kind'}]),
    ]
    violations, _ = lint_rule_ids(bad_kind)
    assert any('kind 不在受控枚举' in v[2] for v in violations), violations


def test_rule_id_guard_rejects_duplicate_ids():
    docs = [
        _doc('synthetic_dup',
             document={'numbering': {'id': 'doc_no'}},
             numbering={'id': 'doc_no'}),
    ]
    violations, _ = lint_rule_ids(docs)
    assert any('规则 ID 重复' in v[2] for v in violations), violations


def test_rule_id_guard_rejects_alias_conflicts():
    docs = [
        _doc('synthetic_alias',
             deletion_policy={'id': 'restrict',
                              'previous_ids': ['restrict']}),
    ]
    violations, _ = lint_rule_ids(docs)
    assert any('不得等于当前 ID' in v[2] for v in violations), violations

    docs = [
        _doc('synthetic_alias',
             validations=[
                 {'id': 'first_check', 'field': 'a', 'rule': 'min',
                  'previous_ids': ['old_check']},
                 {'id': 'second_check', 'field': 'b', 'rule': 'min',
                  'previous_ids': ['old_check']},
             ]),
    ]
    violations, _ = lint_rule_ids(docs)
    assert any('已被其他规则占用' in v[2] for v in violations), violations

    docs = [
        _doc('synthetic_alias',
             deletion_policy={'id': 'restrict',
                              'previous_ids': ['old_mode', 'old_mode']}),
    ]
    violations, _ = lint_rule_ids(docs)
    assert any('previous_ids 别名重复' in v[2] for v in violations), violations

    docs = [
        _doc('synthetic_alias',
             deletion_policy={'id': 'restrict', 'previous_ids': ['Bad Alias']}),
    ]
    violations, _ = lint_rule_ids(docs)
    assert any('previous_ids slug 非法' in v[2] for v in violations), violations


def test_rule_id_guard_rejects_retired_id_reuse_and_drift():
    docs = [_doc('synthetic_retired', deletion_policy={'id': 'old'})]
    violations, _ = lint_rule_ids(
        docs, retired={'synthetic_retired:deletion:old'})
    assert any('retired' in v[2] and '不得再次分配' in v[2]
               for v in violations), violations

    snapshot = {
        'version': 1,
        'ids': ['synthetic_retired:deletion:old',
                'synthetic_retired:deletion:gone'],
        'previous_ids': [],
        'retired': [],
    }
    violations, _ = lint_rule_ids(docs, snapshot=snapshot, check_snapshot=True)
    assert any('消失但未登记' in v[2] for v in violations), violations

    snapshot['retired'] = ['synthetic_retired:deletion:gone']
    violations, _ = lint_rule_ids(docs, snapshot=snapshot, check_snapshot=True)
    assert not any('消失但未登记' in v[2] for v in violations), violations


def test_rule_id_guard_rejects_dangling_action_ref():
    bad = [
        _doc('synthetic_action', rules=[{
            'id': 'do_it', 'type': 'state_transition',
            'action_ref': 'synthetic_action:not_a_real_verb',
        }]),
    ]
    violations, _ = lint_rule_ids(bad)
    assert any('action_ref 悬空' in v[2] for v in violations), violations

    good = [
        _doc('synthetic_action', rules=[{
            'id': 'do_it', 'type': 'state_transition',
            'action_ref': 'activate',
        }]),
        _doc('inspection', rules=[{
            'id': 'do_it', 'type': 'state_transition',
            'action_ref': 'quality_inspection:submit',
        }]),
    ]
    violations, _ = lint_rule_ids(good)
    assert not [v for v in violations if 'action_ref' in v[2]], violations


def test_lint_and_declaration_gate_consume_rule_ids():
    violations, scanned = lint_metamodel.lint_rule_ids()
    assert scanned > 0 and violations == [], violations[:20]

    errors = declaration_gate.collect_errors()
    assert errors == [], errors[:20]


def test_build_snapshot_round_trip():
    docs = [
        _doc('synthetic_snap',
             deletion_policy={'id': 'restrict', 'previous_ids': ['old_mode']}),
    ]
    snapshot = build_snapshot(docs, retired=['synthetic_snap:deletion:gone'])
    assert snapshot['ids'] == ['synthetic_snap:deletion:restrict']
    assert snapshot['previous_ids'] == ['synthetic_snap:deletion:old_mode']
    assert snapshot['retired'] == ['synthetic_snap:deletion:gone']
    violations, _ = lint_rule_ids(docs, snapshot=snapshot, check_snapshot=True)
    assert violations == [], violations


def test_collect_entries_skips_anchor_policy():
    docs = [
        _doc('synthetic_anchor', rules=[
            {'id': 'anchor_rule', 'type': 'anchor_policy'},
            {'id': 'real_rule', 'type': 'validation'},
        ]),
    ]
    entries = collect_rule_entries(docs)
    assert [e.slug for e in entries] == ['real_rule']


def test_guard_kind_collects_validation_guards():
    """[DTBO-09 M5] validation_guards 进入受控 kind=guard，ID = <object>:guard:<slug>。"""
    docs = [
        _doc('synthetic_guard', validation_guards=[
            {'id': 'qty_positive', 'type': 'guard_rule',
             'handler': 'meta.services.demo_guard_service:DemoGuardService.check',
             'trigger': ['before_create'], 'severity': 'error',
             'message': 'qty > 0'},
        ]),
    ]
    assert 'guard' in RULE_KINDS
    entries = collect_rule_entries(docs)
    assert [(e.kind, e.full_id, e.path) for e in entries] == [
        ('guard', 'synthetic_guard:guard:qty_positive', 'validation_guards[0]'),
    ]
    bad = [_doc('synthetic_guard', validation_guards=[
        {'id': 'Bad-Slug', 'handler': 'm:f', 'trigger': ['before_create']},
    ])]
    violations, _ = lint_rule_ids(bad, check_snapshot=False)
    assert any('slug 非法' in v[2] for v in violations), violations


def test_list_form_field_policy_ids_collected():
    """[DTBO-10 补遗] field_policies/field_freezes 列表形态纳入 state_field_policy kind 校验。"""
    docs = [
        _doc('synthetic_fp',
             field_policies=[{'id': 'code_readonly', 'fields': ['code'],
                              'when': {'state': ['submitted']},
                              'effect': 'readonly'}],
             field_freezes=[{'id': 'code_frozen', 'fields': ['code'],
                             'when': {'state': ['submitted']},
                             'effect': 'readonly'}]),
    ]
    entries = collect_rule_entries(docs)
    assert [(e.kind, e.full_id, e.path) for e in entries] == [
        ('state_field_policy', 'synthetic_fp:state_field_policy:code_readonly',
         'field_policies[0]'),
        ('state_field_policy', 'synthetic_fp:state_field_policy:code_frozen',
         'field_freezes[0]'),
    ]
    bad = [
        _doc('synthetic_fp_bad',
             field_policies=[{'fields': ['code'], 'when': {'state': ['draft']},
                              'effect': 'readonly'}]),
    ]
    violations, _ = lint_rule_ids(bad, check_snapshot=False)
    assert any(v[1] == 'field_policies[0]' and v[2] == '缺少规则 id'
               for v in violations), violations


# --- P2 PG 兼容（批 55 lite）: 仅默认租户上下文（无平台种子克隆）---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
