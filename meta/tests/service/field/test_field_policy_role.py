# -*- coding: utf-8 -*-
"""[S7.2 2026-11-06] 角色维度字段策略测试（纯元数据层，不依赖 DB）。

覆盖：
  · YAML field_policies 声明的角色规则命中 ⇒ 只读 / 必填；
  · 角色规则未命中 ⇒ 回落既有状态矩阵；
  · when_expr 需要 user_context.roles，无上下文时不得误命中；
  · 未声明 field_policies 的对象行为不变。
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from meta.core.models import (  # noqa: E402
    MetaField,
    MetaObject,
    MetaStateDefinition,
    MetaStateFieldPolicy,
    MetaStateTransition,
)
from meta.services.field_policy_engine import (  # noqa: E402
    FieldPolicyEngine,
    PolicyContext,
    UserContext,
)


def _f(field_id, name):
    return MetaField(id=field_id, name=name, field_type="string", db_column=field_id)


def _build_object(field_policies=None, with_matrix=True):
    return MetaObject(
        id="po_role_test",
        name="角色策略测试",
        table_name="po_role_test",
        fields=[_f("amount", "金额"), _f("remark", "备注")],
        rules=[
            MetaStateTransition(
                id="po_submit", name="提交", state_field="status",
                from_states=["draft"], to_state="submitted",
            ),
        ],
        states=[
            MetaStateDefinition(code="draft", label="草稿", category="initial", seq=1),
            MetaStateDefinition(code="submitted", label="已提交", seq=2),
        ],
        state_field_policies=(
            {"submitted": MetaStateFieldPolicy(readonly=["amount"])}
            if with_matrix else {}
        ),
        field_policies=field_policies or {},
    )


def _ctx(state="draft", roles=None):
    return PolicyContext(
        row={"status": state},
        state=state,
        action="update",
        user_context=UserContext(roles=roles or []),
    )


def test_role_rule_hit_marks_readonly():
    obj = _build_object(field_policies={
        "remark": {"editable": [{"when": "'auditor' in user.roles", "value": False}]},
    })
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_editable("remark", _ctx(roles=["auditor"])) is False


def test_role_rule_miss_falls_back_to_matrix():
    obj = _build_object(field_policies={
        "remark": {"editable": [{"when": "'auditor' in user.roles", "value": False}]},
    })
    engine = FieldPolicyEngine(obj)
    # 角色未命中 ⇒ 无意见；remark 未在矩阵 readonly 中 ⇒ 可编辑
    assert engine.is_field_editable("remark", _ctx(state="submitted", roles=["clerk"])) is True
    # amount 仍受状态矩阵约束
    assert engine.is_field_editable("amount", _ctx(state="submitted", roles=["clerk"])) is False


def test_role_relaxation_cannot_override_state_readonly(caplog):
    """[R2] 角色 editable: value: true 不得放松状态矩阵的 readonly。"""
    obj = _build_object(field_policies={
        "amount": {"editable": [{"when": "'admin' in user.roles", "value": True}]},
    })
    engine = FieldPolicyEngine(obj)
    with caplog.at_level("WARNING"):
        assert engine.is_field_editable("amount", _ctx(state="submitted", roles=["admin"])) is False
        # 同一规则只告警一次
        engine.is_field_editable("amount", _ctx(state="submitted", roles=["admin"]))
    warnings = [r for r in caplog.records if "allow_override" in r.getMessage()]
    assert len(warnings) == 1


def test_role_relaxation_with_allow_override_keeps_original_priority():
    """[R2] 显式 allow_override: true 的放松声明仍按原优先级生效。"""
    obj = _build_object(field_policies={
        "amount": {"editable": [
            {"when": "'admin' in user.roles", "value": True, "allow_override": True},
        ]},
    })
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_editable("amount", _ctx(state="submitted", roles=["admin"])) is True
    # 未命中角色 → 仍受状态矩阵约束
    assert engine.is_field_editable("amount", _ctx(state="submitted", roles=["clerk"])) is False


def test_role_rule_can_tighten_state_matrix():
    """[R2] 角色策略可以比状态矩阵更严格（draft 下额外只读）。"""
    obj = _build_object(field_policies={
        "remark": {"editable": [{"when": "'auditor' in user.roles", "value": False}]},
    })
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_editable("remark", _ctx(state="draft", roles=["auditor"])) is False
    assert engine.is_field_editable("remark", _ctx(state="draft", roles=["clerk"])) is True


def test_restrictive_merge_hidden_beats_readonly_beats_required():
    """[R2] 判定顺序 hidden > readonly > required > 字段定义默认。"""
    obj = MetaObject(
        id="po_order_test",
        name="限制性合并测试",
        table_name="po_order_test",
        fields=[
            _f("secret", "隐藏字段"),
            _f("locked", "只读字段"),
            _f("reason", "必填字段"),
        ],
        rules=[
            MetaStateTransition(
                id="po_submit", name="提交", state_field="status",
                from_states=["draft"], to_state="submitted",
            ),
        ],
        states=[
            MetaStateDefinition(code="draft", label="草稿", category="initial", seq=1),
            MetaStateDefinition(code="submitted", label="已提交", seq=2),
        ],
        state_field_policies={
            "submitted": MetaStateFieldPolicy(
                hidden=["secret"], readonly=["locked"], required=["reason"],
            ),
        },
        # 角色声明再收紧 secret（hidden）与 reason（required）→ 结果不变
        field_policies={
            "secret": {"visible": [{"when": "'viewer' in user.roles", "value": False}]},
            "reason": {"required": [{"when": "'editor' in user.roles", "value": True}]},
        },
    )
    engine = FieldPolicyEngine(obj)
    ctx = _ctx(state="submitted", roles=["viewer", "editor"])
    assert engine.is_field_visible("secret", ctx) is False
    assert engine.is_field_editable("secret", ctx) is False
    assert engine.is_field_required("secret", ctx) is False
    assert engine.is_field_editable("locked", ctx) is False
    assert engine.is_field_required("locked", ctx) is False
    assert engine.is_field_required("reason", ctx) is True


def test_role_hidden_beats_state_required():
    """[R2] hidden 优先于 required：角色隐藏后不再要求必填。"""
    obj = MetaObject(
        id="po_hidden_test",
        name="隐藏优先测试",
        table_name="po_hidden_test",
        fields=[_f("reason", "取消原因")],
        rules=[
            MetaStateTransition(
                id="po_submit", name="提交", state_field="status",
                from_states=["draft"], to_state="submitted",
            ),
        ],
        states=[
            MetaStateDefinition(code="draft", label="草稿", category="initial", seq=1),
            MetaStateDefinition(code="submitted", label="已提交", seq=2),
        ],
        state_field_policies={
            "submitted": MetaStateFieldPolicy(required=["reason"]),
        },
        field_policies={
            "reason": {"visible": [{"when": "'viewer' in user.roles", "value": False}]},
        },
    )
    engine = FieldPolicyEngine(obj)
    viewer = _ctx(state="submitted", roles=["viewer"])
    assert engine.is_field_required("reason", viewer) is False
    assert engine.is_field_visible("reason", viewer) is False
    # 其他角色保持状态矩阵
    assert engine.is_field_required("reason", _ctx(state="submitted", roles=["clerk"])) is True


def test_state_field_policies_normalized_equivalently():
    """[R2] 旧 state_field_policies 归一后语义不变（当 state=[confirmed], effect=readonly）。"""
    from meta.core.field_policy_model import SOURCE_STATE_MATRIX, normalize_field_policies

    obj = _build_object()
    entries = normalize_field_policies(obj).entries
    assert any(
        e.fields == ("amount",)
        and e.effect == "readonly"
        and e.when_states == ("submitted",)
        and e.source == SOURCE_STATE_MATRIX
        for e in entries
    )
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_editable("amount", _ctx(state="submitted")) is False
    assert engine.is_field_editable("amount", _ctx(state="draft")) is True


def test_no_user_context_keeps_legacy_behavior():
    obj = _build_object(field_policies={
        "remark": {"editable": [{"when": "'auditor' in user.roles", "value": False}]},
    })
    engine = FieldPolicyEngine(obj)
    plain = PolicyContext(row={"status": "draft"}, state="draft", action="update")
    assert engine.is_field_editable("remark", plain) is True


def test_required_role_rule():
    obj = _build_object(field_policies={
        "remark": {"required": [{"when": "'clerk' in user.roles", "value": True}]},
    })
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_required("remark", _ctx(roles=["clerk"])) is True
    assert engine.is_field_required("remark", _ctx(roles=["viewer"])) is False


def test_visible_role_rule():
    obj = _build_object(field_policies={
        "remark": {"visible": [{"when": "'external' in user.roles", "value": False}]},
    })
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_visible("remark", _ctx(roles=["external"])) is False
    assert engine.is_field_visible("remark", _ctx(roles=["internal"])) is True


def test_no_field_policies_behavior_unchanged():
    engine = FieldPolicyEngine(_build_object())
    assert engine.is_field_editable("remark", _ctx(roles=["auditor"])) is True
    assert engine.is_field_editable("amount", _ctx(state="submitted")) is False


# ---------------------------------------------------------------------------
# [R2b 2026-11-21] `field_policies` 列表形态的角色维度
# ---------------------------------------------------------------------------

def _inline_yaml(**overrides):
    data = {
        "id": "po_inline_role",
        "name": "列表角色策略",
        "table_name": "po_inline_role",
        "fields": [
            {"id": "amount", "name": "金额", "type": "string"},
            {"id": "remark", "name": "备注", "type": "string"},
        ],
        "rules": [{
            "id": "po_submit", "name": "提交", "type": "state_transition",
            "state_field": "status", "from_states": ["draft"], "to_state": "submitted",
        }],
        "states": [{"code": "draft", "label": "草稿", "category": "initial", "seq": 1},
                   {"code": "submitted", "label": "已提交", "seq": 2}],
    }
    data.update(overrides)
    return data


def test_inline_list_role_effect_applies_only_to_matching_role():
    """② 列表形态 when.role 生效，且只对命中角色起作用。"""
    from meta.core.yaml_loader import parse_meta_object

    obj = parse_meta_object(_inline_yaml(field_policies=[{
        "id": "gross_amount_hidden_for_viewer",
        "fields": ["remark"],
        "when": {"role": ["viewer"]},
        "effect": "hidden",
    }]))
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_visible("remark", _ctx(roles=["viewer"])) is False
    assert engine.is_field_visible("remark", _ctx(roles=["clerk"])) is True


def test_inline_list_role_cannot_relax_state_matrix():
    """② 列表形态角色策略只能收紧：不解除状态矩阵的 hidden。"""
    from meta.core.yaml_loader import parse_meta_object

    obj = parse_meta_object(_inline_yaml(
        state_field_policies={"submitted": {"hidden": ["remark"]}},
        field_policies=[{
            "fields": ["amount"],
            "when": {"role": ["viewer"]},
            "effect": "required",
        }],
    ))
    engine = FieldPolicyEngine(obj)
    viewer = _ctx(state="submitted", roles=["viewer"])
    assert engine.is_field_visible("remark", viewer) is False
    assert engine.is_field_required("remark", viewer) is False
    # 角色维度收紧在未受状态矩阵约束的字段上生效
    assert engine.is_field_required("amount", _ctx(state="draft", roles=["viewer"])) is True
    assert engine.is_field_required("amount", _ctx(state="draft", roles=["clerk"])) is False
