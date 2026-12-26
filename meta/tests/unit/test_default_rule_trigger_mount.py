# -*- coding: utf-8 -*-
"""DTBO-17 D1 触发陷阱修复单元测试（spec §13.13.1 验收）

覆盖：
- 声明 triggers=[before_update] 的 DEFAULT 规则在 update 挂载点（BEFORE_UPDATE）执行、
  在 create 挂载点（BEFORE_CREATE）不执行
- 声明 triggers=[before_save] 与 triggers=[]（缺省）在 create/update 两挂载点都执行
- 加载期白名单：非法 trigger（after_save 等）报 RULE_DEFAULT_TRIGGER_INVALID；
  空 triggers 与白名单内值不报错
- mutant 基线：去掉 BEFORE_SAVE 通配分支后 before_update 规则在 update 失效
  （以「before_save 规则在 BEFORE_UPDATE 挂载点命中」为可观测断言，mutant 移除
  该分支即 FAIL —— 由 test_before_save_rule_fires_on_update_mount 持有）
"""

import pytest

from meta.core.models import MetaObject, MetaField, MetaDefaultRule
from meta.core.models_enums import FieldType, ObjectType, RuleTrigger
from meta.core.rule_declaration_validator import (
    DeclarationError,
    DEFAULT_ALLOWED_TRIGGERS,
    validate_default_rule_triggers,
)
from meta.core.rule_executor import RuleEngine, RuleContext
from meta.core.rule_type_registry import RULE_TYPE_SPECS


def _make_object(rules=None):
    obj = MetaObject(id="so", name="销售订单", table_name="t_so",
                     object_type=ObjectType.ENTITY)
    obj.fields = [
        MetaField(id="order_type", name="订单类型", field_type=FieldType.STRING,
                  db_column="order_type"),
        MetaField(id="payment_terms", name="付款条件", field_type=FieldType.STRING,
                  db_column="payment_terms"),
    ]
    obj.rules = list(rules or [])
    return obj


def _rule(rid, target, value, triggers):
    # 注意：triggers 必须经构造参数传入 —— __post_init__ 在构造期补缺省
    # [BEFORE_SAVE]，构造后再赋空列表会把它抹掉（与 YAML 加载路径不一致）。
    return MetaDefaultRule(id=rid, name=rid, target_fields=[target],
                           source_type="constant", source_value=value,
                           triggers=list(triggers))


def _run(rules, trigger, data=None):
    obj = _make_object(rules)
    engine = RuleEngine()
    ctx = RuleContext(obj, dict(data or {"payment_terms": ""}))
    engine.default_by_priority(obj, ctx, trigger=trigger)
    return ctx


class TestTriggerMountSemantics:
    """D1 核心：触发时机与挂载点的匹配语义。"""

    def test_before_update_rule_fires_on_update_mount_only(self):
        rule = _rule("d_upd", "payment_terms", "UPD", [RuleTrigger.BEFORE_UPDATE])
        ctx = _run([rule], RuleTrigger.BEFORE_UPDATE)
        assert ctx.data["payment_terms"] == "UPD"

    def test_before_update_rule_silent_on_create_mount(self):
        rule = _rule("d_upd", "payment_terms", "UPD", [RuleTrigger.BEFORE_UPDATE])
        ctx = _run([rule], RuleTrigger.BEFORE_CREATE)
        assert ctx.data["payment_terms"] == ""

    def test_before_create_rule_fires_on_create_mount_only(self):
        rule = _rule("d_crt", "payment_terms", "CRT", [RuleTrigger.BEFORE_CREATE])
        ctx = _run([rule], RuleTrigger.BEFORE_CREATE)
        assert ctx.data["payment_terms"] == "CRT"

    def test_before_create_rule_silent_on_update_mount(self):
        rule = _rule("d_crt", "payment_terms", "CRT", [RuleTrigger.BEFORE_CREATE])
        ctx = _run([rule], RuleTrigger.BEFORE_UPDATE)
        assert ctx.data["payment_terms"] == ""

    def test_before_save_rule_fires_on_update_mount(self):
        # 通配语义持有者：mutant（去掉 BEFORE_SAVE 通配分支）会使本用例 FAIL。
        rule = _rule("d_save", "payment_terms", "SAV", [RuleTrigger.BEFORE_SAVE])
        ctx = _run([rule], RuleTrigger.BEFORE_UPDATE)
        assert ctx.data["payment_terms"] == "SAV"

    def test_before_save_rule_fires_on_create_mount(self):
        rule = _rule("d_save", "payment_terms", "SAV", [RuleTrigger.BEFORE_SAVE])
        ctx = _run([rule], RuleTrigger.BEFORE_CREATE)
        assert ctx.data["payment_terms"] == "SAV"

    def test_empty_triggers_wildcard_on_both_mounts(self):
        # 存量 items 2 条试点形态：triggers 为空 → __post_init__ 补 [BEFORE_SAVE]。
        rule = _rule("d_legacy", "payment_terms", "LEG", [])
        assert rule.triggers == [RuleTrigger.BEFORE_SAVE]
        ctx_create = _run([rule], RuleTrigger.BEFORE_CREATE)
        assert ctx_create.data["payment_terms"] == "LEG"
        rule2 = _rule("d_legacy2", "payment_terms", "LEG2", [])
        ctx_update = _run([rule2], RuleTrigger.BEFORE_UPDATE)
        assert ctx_update.data["payment_terms"] == "LEG2"

    def test_after_save_rule_never_fires_on_save_mounts(self):
        # 白名单外的时机在任何 DEFAULT 挂载点都不执行（陷阱本质）。
        rule = _rule("d_bad", "payment_terms", "BAD", [RuleTrigger.AFTER_SAVE])
        ctx = _run([rule], RuleTrigger.BEFORE_CREATE)
        assert ctx.data["payment_terms"] == ""
        rule2 = _rule("d_bad2", "payment_terms", "BAD2", [RuleTrigger.AFTER_SAVE])
        ctx2 = _run([rule2], RuleTrigger.BEFORE_UPDATE)
        assert ctx2.data["payment_terms"] == ""


class TestLoadTimeWhitelist:
    """D1 加载期校验：白名单外 triggers 报错，不静默忽略。"""

    def _obj_with_default_rule(self, triggers):
        rule = MetaDefaultRule(id="d1", name="d1",
                               target_fields=["payment_terms"],
                               source_type="constant", source_value="X",
                               triggers=list(triggers))
        return _make_object([rule])

    def test_invalid_trigger_reported(self):
        obj = self._obj_with_default_rule([RuleTrigger.AFTER_SAVE])
        errors = validate_default_rule_triggers([obj])
        assert len(errors) == 1
        assert errors[0].code == "RULE_DEFAULT_TRIGGER_INVALID"
        assert "after_save" in errors[0].message

    def test_mixed_triggers_report_invalid_one_only(self):
        obj = self._obj_with_default_rule(
            [RuleTrigger.BEFORE_UPDATE, RuleTrigger.AFTER_CREATE])
        errors = validate_default_rule_triggers([obj])
        assert len(errors) == 1
        assert "after_create" in errors[0].message

    def test_whitelist_triggers_pass(self):
        for triggers in ([RuleTrigger.BEFORE_SAVE],
                         [RuleTrigger.BEFORE_CREATE],
                         [RuleTrigger.BEFORE_UPDATE],
                         [RuleTrigger.BEFORE_CREATE, RuleTrigger.BEFORE_UPDATE]):
            obj = self._obj_with_default_rule(triggers)
            assert validate_default_rule_triggers([obj]) == []

    def test_empty_triggers_pass(self):
        obj = self._obj_with_default_rule([])
        assert validate_default_rule_triggers([obj]) == []

    def test_non_default_rules_ignored(self):
        from meta.core.models import MetaRule
        from meta.core.models_enums import RuleType
        obj = _make_object([MetaRule(id="v1", name="v1",
                                     rule_type=RuleType.VALIDATION,
                                     triggers=[RuleTrigger.AFTER_SAVE])])
        assert validate_default_rule_triggers([obj]) == []

    def test_whitelist_constant_matches_docstring(self):
        assert DEFAULT_ALLOWED_TRIGGERS == frozenset({
            RuleTrigger.BEFORE_SAVE,
            RuleTrigger.BEFORE_CREATE,
            RuleTrigger.BEFORE_UPDATE,
        })


class TestWireIntoValidateAll:
    """新校验已挂入 validate_all 横向校验链（防漏接线）。"""

    def test_validate_all_reports_invalid_default_trigger(self):
        from meta.core.rule_declaration_validator import validate_all
        rule = MetaDefaultRule(id="d1", name="d1",
                               target_fields=["payment_terms"],
                               source_type="constant", source_value="X",
                               triggers=[RuleTrigger.AFTER_SAVE])
        obj = _make_object([rule])
        errors = validate_all(objects=[obj], doc_flow_rules=None)
        codes = [e.code for e in errors]
        assert "RULE_DEFAULT_TRIGGER_INVALID" in codes


class TestActionExecutorMountWiring:
    """挂载点接线：create/update 路径必须显式传对应 trigger（源码级断言，
    与 spec §13.13.1 挂点一致；运行期等价行为由上面挂载语义用例覆盖）。"""

    def test_create_mount_passes_before_create(self):
        import inspect
        from meta.core import action_executor
        src = inspect.getsource(action_executor.ActionExecutor)
        # create 段：apply_defaults 带 BEFORE_CREATE
        assert "trigger=RuleTrigger.BEFORE_CREATE" in src
        assert "trigger=RuleTrigger.BEFORE_UPDATE" in src

    def test_apply_defaults_signature_has_trigger(self):
        import inspect
        from meta.core.rule_executor import RuleEngine
        sig = inspect.signature(RuleEngine.apply_defaults)
        assert "trigger" in sig.parameters


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
