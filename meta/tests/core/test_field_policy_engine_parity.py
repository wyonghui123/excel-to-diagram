# -*- coding: utf-8 -*-
"""[DTBO-10 2026-12-25] 状态×字段策略求值单源等价测试。

覆盖：
- 全部声明 `state_field_policies` / `field_policies`（list/mapping 两形态）/
  `field_freezes` 的对象：`field_write_guard.readonly_fields` 与
  `FieldPolicyEngine.matches`（经归一模型）逐状态一致；
- `when.state: all`（通配）与 `state=None`（无状态上下文）口径一致；
- `freeze_all_except + except` 展开与 `field_freeze.assert_unlocked` 同口径
  （receipt posted/reversed 固定 fixture）。
"""

from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core import yaml_compat
from meta.core.declaration_loader import load_declaration
from meta.core.field_freeze import FieldFrozenError, assert_unlocked
from meta.core.field_policy_model import (
    EFFECT_READONLY,
    expand_fields,
    normalize_field_policies,
)
from meta.core.field_write_guard import readonly_fields
from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext

ROOT = Path(__file__).resolve().parents[3]
SCHEMAS_DIR = ROOT / 'meta' / 'schemas'

_WRITE_EFFECTS = (EFFECT_READONLY, 'forbidden')


def _declared_objects():
    """返回声明了任一字段策略机制的对象 id 列表。"""
    result = []
    for path in sorted(SCHEMAS_DIR.glob('*.yaml')):
        if path.name.startswith('_'):
            continue
        raw = yaml_compat.safe_load(path.read_text(encoding='utf-8')) or {}
        if not isinstance(raw, dict):
            continue
        if (raw.get('state_field_policies') or raw.get('field_policies')
                or raw.get('field_freezes')):
            result.append(str(raw.get('id') or path.stem))
    return result


def _expected_readonly(doc, state):
    """用归一模型 + FieldPolicyEngine.matches 独立重算只读集合。"""
    engine = FieldPolicyEngine()
    policy_set = normalize_field_policies(doc, include_field_freezes=True)
    all_fields = [str(item.get('id')) for item in doc.get('fields') or []
                  if isinstance(item, dict) and item.get('id')]
    context = PolicyContext(state=str(state) if state is not None else None)
    fields = set()
    for entry in policy_set.entries:
        if entry.effect not in _WRITE_EFFECTS:
            continue
        if not engine.matches(entry, context):
            continue
        fields.update(expand_fields(entry, all_fields))
    document = doc.get('document') or {}
    if isinstance(document, dict):
        fields.update(str(f) for f in document.get('snapshot_fields') or [])
    return {field for field in fields if field}


def _states_for(doc):
    """测试状态集合：显式 when.state + states 目录 + 'all' 代表态 + None。"""
    states = set()
    policy_set = normalize_field_policies(doc, include_field_freezes=True)
    for entry in policy_set.entries:
        for state in entry.when_states:
            if state != 'all':
                states.add(state)
    for item in doc.get('states') or []:
        if isinstance(item, dict) and item.get('code'):
            states.add(str(item['code']))
    if not states:
        states.add('draft')
    return sorted(states)


@pytest.mark.parametrize('object_id', _declared_objects())
def test_write_guard_matches_engine_for_all_declared_objects(object_id):
    doc = load_declaration(object_id)
    assert isinstance(doc, dict), object_id
    for state in _states_for(doc) + [None]:
        assert readonly_fields(object_id, state) == _expected_readonly(doc, state), (
            '%s state=%r' % (object_id, state))


def test_state_all_matches_any_state_and_none_context():
    """when.state: all 通配：FieldPolicyEngine.matches 在任意状态/None 上下文均命中。"""
    doc = load_declaration('expense_claim')
    policy_set = normalize_field_policies(doc)
    derived = [entry for entry in policy_set.entries
               if entry.policy_id == 'expense_claim_derived_readonly']
    assert derived, 'expense_claim 派生只读声明缺失'
    engine = FieldPolicyEngine()
    for state in ('draft', 'submitted', 'paid', None):
        assert engine.matches(derived[0], PolicyContext(state=state)) is True
    readonly = readonly_fields('expense_claim', 'draft')
    assert {'status', 'total_claimed_amount'} <= readonly
    # 无状态上下文时 state=all 声明仍生效（与旧写守卫口径一致）
    assert {'status', 'total_claimed_amount'} <= readonly_fields('expense_claim', None)


def test_migrated_list_objects_are_covered_by_engine():
    """[DTBO-M7] 原 mapping 形态 3 对象已迁列表形态，仍走归一模型求值。"""
    for object_id in ('sales_order', 'vendor_invoice', 'work_order'):
        doc = load_declaration(object_id)
        assert isinstance(doc, dict) and isinstance(doc.get('field_policies'), list)
        assert 'state_field_policies' not in doc
        for state in _states_for(doc) + [None]:
            assert readonly_fields(object_id, state) == _expected_readonly(doc, state)
        # 原映射角色规则等价迁入列表形态（viewer/editor）
        role_entries = [item for item in doc['field_policies']
                        if (item.get('when') or {}).get('role')]
        assert role_entries, object_id


@pytest.mark.parametrize('state', ['posted', 'reversed'])
def test_freeze_all_except_expands_to_all_fields_minus_whitelist(state):
    """freeze_all_except 与 field_freeze.assert_unlocked 同口径（receipt fixture）。"""
    readonly = readonly_fields('receipt', state)
    for allowed in ('status', 'actual_arrival_date', 'remark', 'updated_at'):
        assert allowed not in readonly, (state, allowed)
    # 未在 field_policies 列出的字段由 freeze_all_except 兜底冻结
    assert 'id' in readonly and 'created_at' in readonly

    doc = load_declaration('receipt')
    freeze_policies = doc.get('field_freezes') or []
    for field_name in sorted(readonly):
        with pytest.raises(FieldFrozenError):
            assert_unlocked(
                {field_name: 'changed'}, {field_name: 'old'},
                policies=freeze_policies, context={'state': state})


def test_receipt_posted_conflict_fixed_by_domain_intent():
    """§9#10 裁定：posted 允许补 actual_arrival_date（field_freezes.except 意图）。"""
    raw = yaml_compat.safe_load(
        (SCHEMAS_DIR / 'receipt.yaml').read_text(encoding='utf-8'))
    posted = next(item for item in raw['field_policies']
                  if item['id'] == 'receipt_posted_readonly')
    assert 'actual_arrival_date' not in posted['fields']
    assert 'actual_arrival_date' not in readonly_fields('receipt', 'posted')
