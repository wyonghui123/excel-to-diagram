# -*- coding: utf-8 -*-
"""「状态 × 字段策略」合并测试：矩阵求值 + 元模型/生成器/lint。

合并来源：
  · test_state_field_matrix.py（矩阵求值 / 声明校验 / 列表语法）
  · test_state_field_metamodel.py（元模型 / 生成器 / lint 验收）
"""

import sys
from functools import lru_cache
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pytest

from meta.core import yaml_compat as yaml  # 454 个 schema 全量扫描走 libyaml
from meta.core.exceptions import FieldPolicyViolationError
from meta.core.models import (
    MetaField,
    MetaObject,
    MetaStateDefinition,
    MetaStateFieldPolicy,
    MetaStateTransition,
)
from meta.core.yaml_loader import parse_meta_object
from meta.services.field_policy_engine import FieldPolicyEngine, PolicyContext
from meta.services.field_policy_validation import (
    FieldPolicyValidationInterceptor,
)
from meta.tools.gen_state_field_matrix import (
    OUT_PATH as MATRIX_PATH,
    _build_payload,
    _collect,
    _render,
)
from meta.tools.lint_metamodel import (
    SCHEMAS_DIR,
    _seed_role_codes,
    lint_field_policies,
)


# ===========================================================================
# 来源：test_state_field_matrix.py
# ===========================================================================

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

    path = Path(__file__).resolve().parents[3] / "schemas" / "purchase_order.yaml"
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


# ===========================================================================
# 来源：test_state_field_metamodel.py
# ===========================================================================

def _mm_f(field_id, name):
    return MetaField(id=field_id, name=name, field_type="number", db_column=field_id)


def _mm_build_object():
    return MetaObject(
        id="po_state_test",
        name="状态矩阵测试",
        table_name="po_state_test",
        fields=[_mm_f("amount", "金额"), _mm_f("remark", "备注")],
        rules=[
            MetaStateTransition(
                id="po_confirm", name="确认", state_field="status",
                from_states=["draft"], to_state="confirmed",
            ),
        ],
        states=[
            MetaStateDefinition(code="draft", label="草稿", category="initial", seq=1),
            MetaStateDefinition(code="confirmed", label="已确认", seq=2),
        ],
        state_field_policies={
            "confirmed": MetaStateFieldPolicy(readonly=["amount"]),
        },
    )


class _DataSource:
    """最小数据源：load 返回旧行，让 validate_update 不退化到创建分支。"""

    def __init__(self, row):
        self._row = dict(row)

    def load(self, object_id):
        return dict(self._row)


def _load_schema(name):
    return yaml.safe_load((SCHEMAS_DIR / name).read_text(encoding="utf-8")) or {}


@lru_cache(maxsize=1)
def _collect_cached():
    """全仓 schema 扫描按模块缓存：3 个用例本会重复扫 4 次（只读）。"""
    return _collect()


def test_a_03_1_lint_reports_full_fact_coverage_disclosure():
    violations, _scanned, report = lint_field_policies(_seed_role_codes())
    assert violations == []

    matrix = (_build_payload(*_collect_cached()))
    # lint 覆盖度与生成物 coverage 必须同口径（同一套事实单据判定）
    assert report["total"] == matrix["coverage"]["total"]
    assert report["covered"] == matrix["coverage"]["covered"]
    assert report["uncovered"] == matrix["coverage"]["uncovered"]


def test_a_03_3_field_policies_declared_at_least_three():
    declared = []
    for path in sorted(SCHEMAS_DIR.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        # [R2 2026-11-21] 映射形态（旧）与列表形态（统一语法）都是声明。
        if isinstance(raw, dict) and isinstance(raw.get("field_policies"), (dict, list)):
            declared.append(raw.get("id") or path.stem)
    assert len(declared) >= 3, "顶层 field_policies 声明数不足：%s" % declared


def test_a_03_4_write_rejected_in_confirmed_state():
    interceptor = FieldPolicyValidationInterceptor(
        meta_object=_mm_build_object(),
        data_source=_DataSource({"status": "confirmed", "amount": 100}),
    )
    result = interceptor.validate_update(1, {"amount": 200})
    assert result.valid is False
    codes = [e.error_code for e in result.errors]
    assert "field_not_writable_in_state" in codes


def test_a_03_4_rejection_error_carries_400():
    err = FieldPolicyViolationError("x", code="field_not_writable_in_state")
    assert err.code == "field_not_writable_in_state"
    assert err.status_code == 400


def test_a_03_4_purchase_order_declares_posting_lock():
    from meta.core.field_policy_model import (
        EFFECT_READONLY,
        normalize_field_policies,
    )
    from meta.core.yaml_loader import load_yaml_file

    raw = _load_schema("purchase_order.yaml")
    document = raw.get("document") or {}
    assert document.get("posting_state") == "confirmed"
    # [R2 2026-11-21] 矩阵走单一归一模型（旧键已并入 field_policies 列表语法）。
    obj = load_yaml_file(str(SCHEMAS_DIR / "purchase_order.yaml"))
    readonly = set()
    for entry in normalize_field_policies(obj).entries:
        if entry.effect == EFFECT_READONLY and "confirmed" in entry.when_states:
            readonly.update(entry.fields)
    # 过账锁：编号 / 业务日期 / 单据类型在已确认态必须一起锁死
    for key in ("number_field", "business_date_field", "document_type_field"):
        assert document.get(key) in readonly


def test_a_03_5_matrix_generation_is_idempotent():
    first = _render(_build_payload(*_collect_cached()))
    second = _render(_build_payload(*_collect_cached()))
    assert first == second

    assert MATRIX_PATH.exists()
    on_disk = MATRIX_PATH.read_text(encoding="utf-8").replace("\r\n", "\n")
    assert on_disk == first


_ASPECT_YAML = """\
doc_type_aspect:
  fields:
    - id: doc_type_id
      name: 单据类型
      type: string
      db_column: doc_type_id
"""

_PO_TEMPLATE = """\
id: {object_id}
name: 演示单据
table_name: {object_id}
aspects: {aspects}
fields:
  - id: status
    name: 状态
    type: string
states:
  - code: draft
    label: 草稿
    category: initial
    seq: 1
  - code: confirmed
    label: 已确认
    seq: 2
state_field_policies:
  confirmed:
    readonly:
      - doc_type_id
"""


def test_s1_state_matrix_accepts_aspect_injected_fields(tmp_path):
    """P0 回归：state_field_policies 可引用本对象 aspects 注入的字段。"""
    from meta.core.yaml_loader import parse_meta_object

    (tmp_path / "aspects.yaml").write_text(_ASPECT_YAML, encoding="utf-8")
    data = yaml.safe_load(_PO_TEMPLATE.format(
        object_id="demo_with_aspect", aspects="[doc_type_aspect]"))
    obj = parse_meta_object(data, str(tmp_path / "demo_with_aspect.yaml"))

    # 切面字段不并入 obj.fields（装载语义不变），但 S1 ⑤ 校验接纳
    assert "doc_type_id" not in {f.id for f in obj.fields}
    assert obj.state_field_policies["confirmed"].readonly == ["doc_type_id"]


def test_s1_state_matrix_rejects_undeclared_aspect_field(tmp_path):
    """反向夹具：未声明 aspects 却引用切面字段 → S1 fail-fast。"""
    from meta.core.yaml_loader import parse_meta_object

    (tmp_path / "aspects.yaml").write_text(_ASPECT_YAML, encoding="utf-8")
    data = yaml.safe_load(_PO_TEMPLATE.format(
        object_id="demo_without_aspect", aspects="[]"))

    try:
        parse_meta_object(data, str(tmp_path / "demo_without_aspect.yaml"))
    except ValueError as exc:
        assert "不存在的字段" in str(exc) and "doc_type_id" in str(exc)
    else:
        raise AssertionError("未声明 aspects 时引用切面字段应触发 S1 校验失败")


def test_a_03_1_purchase_order_loads_after_aspect_policy(tmp_path):
    """P0 回归：真实 purchase_order.yaml 必须可装载（document_type_id 过账锁合法）。"""
    from meta.core.yaml_loader import load_yaml_file

    obj = load_yaml_file(str(SCHEMAS_DIR / "purchase_order.yaml"))
    assert obj is not None, "purchase_order.yaml 装载失败（S1 校验回归）"
    assert obj.id == "purchase_order"


def test_lint_field_policies_scopes_aspect_fields_per_object(tmp_path, monkeypatch):
    """lint 不得用切面字段全局并集：未声明 aspects 的对象引用切面字段须报违规。"""
    import meta.tools.lint_metamodel as lint_metamodel

    (tmp_path / "aspects.yaml").write_text(_ASPECT_YAML, encoding="utf-8")
    (tmp_path / "with_aspect.yaml").write_text(_PO_TEMPLATE.format(
        object_id="with_aspect", aspects="[doc_type_aspect]"), encoding="utf-8")
    (tmp_path / "without_aspect.yaml").write_text(_PO_TEMPLATE.format(
        object_id="without_aspect", aspects="[]"), encoding="utf-8")

    monkeypatch.setattr(lint_metamodel, "SCHEMAS_DIR", tmp_path)
    violations, _scanned, _report = lint_field_policies(_seed_role_codes())

    labels = {v[0] for v in violations}
    assert "with_aspect.yaml" not in labels
    assert "without_aspect.yaml" in labels


#: [P3-lite 2026-12-05] 覆盖率棘轮基线：P3 补 D03/D06 后已覆盖 20/36，D03 收尾再补 3 张 → 23/36，只增不减。
_COVERED_BASELINE = frozenset({
    "change_request", "consignment_consumption", "consignment_settlement",
    "contract", "customer_consignment_consumption", "customer_invoice",
    "engineering_change", "fulfillment_order", "inspection", "inspection_plan",
    "inventory_adjustment", "inventory_count",
    "inventory_issue", "inventory_lock", "purchase_order", "rebate_contract",
    "rebate_settlement", "receipt", "sales_quotation", "shipment",
    "supplier_lifecycle_process", "transfer_order", "transfer_shipment",
})


def test_a_03_1_state_field_coverage_ratchet():
    """A-03-1 棘轮：事实单据总数不变，已覆盖对象只增不减。"""
    objects, coverage, errors = _collect_cached()
    assert errors == []
    assert coverage["total"] == 36
    covered = set(objects) - set(coverage["uncovered"])
    assert len(covered) >= len(_COVERED_BASELINE)
    missing = sorted(_COVERED_BASELINE - covered)
    assert not missing, "已覆盖对象出现回退：%s" % missing


def test_a_03_4_posting_state_locks_identity_fields():
    """A-03-4 推广：已声明策略的过账对象必须锁编号 / 业务日期 / 单据类型。"""
    from meta.core.field_policy_model import (
        EFFECT_READONLY,
        normalize_field_policies,
    )
    from meta.core.yaml_loader import load_yaml_file

    objects, coverage, _errors = _collect_cached()
    covered = set(objects) - set(coverage["uncovered"])
    checked = 0
    for object_id in sorted(covered):
        document = _load_schema(objects[object_id]["schema"]).get("document") or {}
        posting_state = document.get("posting_state")
        if not posting_state:
            continue
        obj = load_yaml_file(str(SCHEMAS_DIR / objects[object_id]["schema"]))
        readonly = set()
        for entry in normalize_field_policies(obj).entries:
            if entry.effect == EFFECT_READONLY and posting_state in entry.when_states:
                readonly.update(entry.fields)
        for key in ("number_field", "business_date_field", "document_type_field"):
            field_id = document.get(key)
            if field_id:
                assert field_id in readonly, (
                    "%s 在 %s 未锁 %s" % (object_id, posting_state, field_id))
        checked += 1
    assert checked >= 9