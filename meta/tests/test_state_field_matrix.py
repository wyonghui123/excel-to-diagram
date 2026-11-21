# -*- coding: utf-8 -*-
"""S1 状态 × 字段矩阵测试（纯元数据层，不依赖 DB）。"""

import pytest

from meta.core.models import (
    MetaField,
    MetaObject,
    MetaStateDefinition,
    MetaStateFieldPolicy,
    MetaStateTransition,
)
from meta.core.yaml_loader import parse_meta_object
from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext


def _f(field_id, name):
    return MetaField(id=field_id, name=name, field_type="string", db_column=field_id)


def _build_object():
    return MetaObject(
        id="purchase_order_test",
        name="采购订单测试",
        table_name="purchase_order_test",
        fields=[_f("code", "编码"), _f("remark", "备注"), _f("reason", "取消原因")],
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
                readonly=["code"], required=["reason"], hidden=["remark"],
            ),
        },
    )


def _ctx(state):
    return PolicyContext(row={"status": state}, state=state, action="update")


def test_matrix_readonly_wins_over_field_default():
    """矩阵 readonly 优先于字段默认可编辑。"""
    engine = FieldPolicyEngine(_build_object())
    assert engine.is_field_editable("code", _ctx("submitted")) is False
    assert engine.is_field_editable("code", _ctx("draft")) is True


def test_matrix_required():
    engine = FieldPolicyEngine(_build_object())
    assert engine.is_field_required("reason", _ctx("submitted")) is True
    assert engine.is_field_required("reason", _ctx("draft")) is False


def test_matrix_hidden_blocks_visible_and_required():
    engine = FieldPolicyEngine(_build_object())
    assert engine.is_field_visible("remark", _ctx("submitted")) is False
    assert engine.is_field_required("remark", _ctx("submitted")) is False
    assert engine.is_field_editable("remark", _ctx("submitted")) is False


def test_no_state_declaration_keeps_legacy_behavior():
    """未声明矩阵的对象行为不变。"""
    engine = FieldPolicyEngine(MetaObject(
        id="plain_test", name="普通对象", table_name="plain_test",
        fields=[_f("code", "编码")],
    ))
    assert engine.is_field_editable("code", _ctx("anything")) is True


def test_parse_states_and_policies():
    obj = parse_meta_object({
        "id": "po_parse",
        "name": "解析测试",
        "table_name": "po_parse",
        "fields": [{"id": "code", "name": "编码", "type": "string"}],
        "rules": [{
            "id": "po_submit", "name": "提交", "type": "state_transition",
            "state_field": "status", "from_states": ["draft"], "to_state": "submitted",
        }],
        "states": [{"code": "draft", "label": "草稿", "category": "initial"},
                   {"code": "submitted", "label": "已提交"}],
        "state_field_policies": {"submitted": {"readonly": ["code"]}},
    })
    assert [s.code for s in obj.states] == ["draft", "submitted"]
    assert obj.states[0].category == "initial"
    assert obj.state_field_policies["submitted"].readonly == ["code"]


def test_invalid_state_ref_fails_fast():
    with pytest.raises(ValueError, match="未声明的状态"):
        parse_meta_object({
            "id": "po_bad_state",
            "name": "坏状态",
            "table_name": "po_bad_state",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "state_field_policies": {"ghost_state": {"readonly": ["code"]}},
        })


def test_invalid_field_ref_fails_fast():
    with pytest.raises(ValueError, match="不存在的字段"):
        parse_meta_object({
            "id": "po_bad_field",
            "name": "坏字段",
            "table_name": "po_bad_field",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "rules": [{
                "id": "po_submit", "name": "提交", "type": "state_transition",
                "state_field": "status", "from_states": ["draft"], "to_state": "submitted",
            }],
            "state_field_policies": {"submitted": {"readonly": ["ghost_field"]}},
        })


def test_duplicate_state_code_fails_fast():
    with pytest.raises(ValueError, match="重复声明"):
        parse_meta_object({
            "id": "po_dup_state",
            "name": "重复状态",
            "table_name": "po_dup_state",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "states": [{"code": "draft", "label": "草稿"},
                       {"code": "draft", "label": "又一份草稿"}],
        })


def test_invalid_state_category_fails_fast():
    with pytest.raises(ValueError, match="category"):
        parse_meta_object({
            "id": "po_bad_category",
            "name": "坏分类",
            "table_name": "po_bad_category",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "states": [{"code": "draft", "label": "草稿", "category": "draft"}],
        })


def test_transition_outside_state_catalog_fails_fast():
    with pytest.raises(ValueError, match="未在 states 声明"):
        parse_meta_object({
            "id": "po_ghost_transition",
            "name": "越界转换",
            "table_name": "po_ghost_transition",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "rules": [{
                "id": "po_submit", "name": "提交", "type": "state_transition",
                "state_field": "status", "from_states": ["draft"], "to_state": "ghost",
            }],
            "states": [{"code": "draft", "label": "草稿"}],
        })


def test_hidden_and_required_conflict_fails_fast():
    """[R2] 同一 fields + when 同时 hidden 与 required → 加载期报错。"""
    with pytest.raises(ValueError, match="hidden 与 required"):
        parse_meta_object({
            "id": "po_conflict",
            "name": "冲突声明",
            "table_name": "po_conflict",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "states": [{"code": "draft", "label": "草稿"},
                       {"code": "submitted", "label": "已提交"}],
            "state_field_policies": {
                "submitted": {"hidden": ["code"], "required": ["code"]},
            },
        })


def test_role_hidden_required_conflict_fails_fast():
    """[R2] field_policies 内同一字段同一角色 hidden + required → 加载期报错。"""
    with pytest.raises(ValueError, match="hidden 与 required"):
        parse_meta_object({
            "id": "po_role_conflict",
            "name": "角色冲突声明",
            "table_name": "po_role_conflict",
            "fields": [{"id": "code", "name": "编码", "type": "string"}],
            "field_policies": {
                "code": {
                    "visible": [{"when": "'viewer' in user.roles", "value": False}],
                    "required": [{"when": "'viewer' in user.roles", "value": True}],
                },
            },
        })


def test_hidden_and_readonly_keeps_hidden():
    """[R2] 同一 fields + when 同时 hidden 与 readonly → 保留 hidden，不报错。"""
    obj = parse_meta_object({
        "id": "po_hidden_readonly",
        "name": "隐藏加只读",
        "table_name": "po_hidden_readonly",
        "fields": [{"id": "code", "name": "编码", "type": "string"}],
        "states": [{"code": "draft", "label": "草稿"},
                   {"code": "submitted", "label": "已提交"}],
        "state_field_policies": {
            "submitted": {"hidden": ["code"], "readonly": ["code"]},
        },
    })
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_visible("code", _ctx("submitted")) is False
    assert engine.is_field_editable("code", _ctx("submitted")) is False


def test_purchase_order_pilot_declared():
    """试点对象 purchase_order 的真实声明可解析，且矩阵字段全部存在。"""
    import yaml
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "schemas" / "purchase_order.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    obj = parse_meta_object(data, "purchase_order.yaml")

    assert [s.code for s in obj.states] == [
        "draft", "submitted", "confirmed", "closed", "cancelled",
    ]
    assert obj.states[0].category == "initial"
    # [R2 2026-11-21] 矩阵走单一归一模型（旧 state_field_policies 已并入列表语法）。
    from meta.core.field_policy_model import (
        EFFECT_READONLY,
        normalize_field_policies,
    )

    readonly_by_state = {}
    for entry in normalize_field_policies(obj).entries:
        if entry.effect != EFFECT_READONLY:
            continue
        for state in entry.when_states:
            readonly_by_state.setdefault(state, set()).update(entry.fields)
    assert "exchange_rate" in readonly_by_state["confirmed"]
    assert "supplier_party_id" in readonly_by_state["confirmed"]
    assert "payment_term_id" in readonly_by_state["closed"]
    # 草稿未声明矩阵 ⇒ 行为不变
    assert "draft" not in readonly_by_state


# ---------------------------------------------------------------------------
# [R2b 2026-11-21] `field_policies` 列表形态（统一语法 + when 维度）
# ---------------------------------------------------------------------------

def _inline_yaml(**overrides):
    data = {
        "id": "po_inline",
        "name": "列表策略",
        "table_name": "po_inline",
        "fields": [
            {"id": "amount", "name": "金额", "type": "string"},
            {"id": "remark", "name": "备注", "type": "string"},
        ],
        "rules": [{
            "id": "po_confirm", "name": "确认", "type": "state_transition",
            "state_field": "status", "from_states": ["draft"], "to_state": "confirmed",
        }],
        "states": [{"code": "draft", "label": "草稿", "category": "initial"},
                   {"code": "confirmed", "label": "已确认"}],
    }
    data.update(overrides)
    return data


def test_inline_list_state_effect_applies():
    """① 列表形态按 when.state 生效，并经归一器（source='inline'）复用。"""
    from meta.core.field_policy_model import normalize_field_policies

    obj = parse_meta_object(_inline_yaml(field_policies=[{
        "id": "amount_locked_when_confirmed",
        "fields": ["amount", "remark"],
        "when": {"state": ["confirmed"]},
        "effect": "readonly",
        "allow_override": False,
    }]))
    entries = normalize_field_policies(obj).entries
    assert any(
        e.fields == ("amount", "remark")
        and e.effect == "readonly"
        and e.when_states == ("confirmed",)
        and e.source == "inline"
        and e.allow_override is False
        for e in entries
    )
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_editable("amount", _ctx("confirmed")) is False
    assert engine.is_field_editable("amount", _ctx("draft")) is True


def test_inline_and_state_field_policies_same_field_fails_fast():
    """③ 同一字段同时被列表形态与旧 state_field_policies 约束 → 加载期报错。"""
    with pytest.raises(ValueError, match="同时被 state_field_policies"):
        parse_meta_object(_inline_yaml(
            state_field_policies={"confirmed": {"readonly": ["amount"]}},
            field_policies=[{
                "fields": ["amount"],
                "when": {"state": ["draft"]},
                "effect": "readonly",
            }],
        ))


def test_inline_invalid_effect_fails_fast():
    """④ effect 只允许 hidden / readonly / required。"""
    with pytest.raises(ValueError, match="effect"):
        parse_meta_object(_inline_yaml(field_policies=[{
            "fields": ["amount"], "when": {"state": ["confirmed"]},
            "effect": "editable",
        }]))


def test_inline_missing_when_fails_fast():
    """④ when 必须至少含 state 或 role。"""
    with pytest.raises(ValueError, match="when"):
        parse_meta_object(_inline_yaml(field_policies=[{
            "fields": ["amount"], "effect": "readonly", "when": {},
        }]))


def test_inline_unknown_field_fails_fast():
    """④ 字段必须属于对象。"""
    with pytest.raises(ValueError, match="不存在的字段"):
        parse_meta_object(_inline_yaml(field_policies=[{
            "fields": ["ghost_field"], "when": {"state": ["confirmed"]},
            "effect": "readonly",
        }]))


def test_inline_unknown_key_fails_fast():
    """④ 未知键报错（沿用 yaml_loader 现有报错风格）。"""
    with pytest.raises(ValueError, match="未知键"):
        parse_meta_object(_inline_yaml(field_policies=[{
            "fields": ["amount"], "when": {"state": ["confirmed"]},
            "effect": "readonly", "editable": False,
        }]))


def test_legacy_state_field_policies_warning_toggle(caplog):
    """⑤ 告警开关 FIELD_POLICY_LEGACY_WARN 默认关闭，打开后输出 1 条 warning。"""
    from meta.core import feature_flags

    data = _inline_yaml(state_field_policies={"confirmed": {"readonly": ["amount"]}})
    feature_flags.clear_cache()
    try:
        with caplog.at_level("WARNING", logger="meta.core.yaml_loader"):
            parse_meta_object(data)
        assert not [r for r in caplog.records if "已弃用" in r.getMessage()]

        caplog.clear()
        feature_flags.set_flag("FIELD_POLICY_LEGACY_WARN", True)
        with caplog.at_level("WARNING", logger="meta.core.yaml_loader"):
            parse_meta_object(data)
        warnings = [r for r in caplog.records if "已弃用" in r.getMessage()]
        assert len(warnings) == 1
    finally:
        feature_flags.clear_cache()


def test_legacy_mapping_field_policies_still_dict():
    """⑥ 旧映射形态行为不变：仍以 dict 挂在 field_policies，不产生 inline 条目。"""
    obj = parse_meta_object(_inline_yaml(field_policies={
        "amount": {"editable": [{"when": "'clerk' in user.roles", "value": False}]},
    }))
    assert isinstance(obj.field_policies, dict)
    assert obj.inline_field_policies == []
    engine = FieldPolicyEngine(obj)
    assert engine.is_field_editable("amount", _ctx("draft")) is True
