# -*- coding: utf-8 -*-
"""DTBO-17 D2 pseudo 取值单元测试（spec §13.13.1 验收）

覆盖：
- pseudo_variables 单一实现：$today / $now / $user.id / $user.name / $uuid
- user 上下文归一（audit dict / current_user dict 双形态）
- DefaultExecutor._resolve_source pseudo 分支（含 RuleContext 透传与兜底）
- 加载期校验：source_type 白名单 + pseudo 变量白名单
- mutant 基线：删 _resolve_source pseudo 分支 → pseudo 用例 FAIL（由
  TestResolveSourcePseudo 持有）；白名单删 $today → 校验用例 FAIL（由
  TestLoadTimeWhitelist.test_pseudo_today_pass 持有）
"""

from datetime import date, datetime

import pytest

from meta.core.models import MetaObject, MetaField, MetaDefaultRule
from meta.core.models_enums import FieldType, ObjectType, RuleTrigger
from meta.core.pseudo_variables import (
    PSEUDO_VARIABLES,
    PseudoVariableResolver,
    resolve_pseudo_variable,
    user_context_from_dict,
)
from meta.core.rule_declaration_validator import (
    DEFAULT_ALLOWED_SOURCE_TYPES,
    validate_default_rule_sources,
)
from meta.core.rule_executor import DefaultExecutor, RuleContext


def _make_object(rules=None):
    obj = MetaObject(id="so", name="销售订单", table_name="t_so",
                     object_type=ObjectType.ENTITY)
    obj.fields = [
        MetaField(id="invoice_date", name="开票日期", field_type=FieldType.STRING,
                  db_column="invoice_date"),
        MetaField(id="created_by", name="创建人", field_type=FieldType.STRING,
                  db_column="created_by"),
    ]
    obj.rules = list(rules or [])
    return obj


def _rule(rid, target, source_type, source_value):
    return MetaDefaultRule(id=rid, name=rid, target_fields=[target],
                           source_type=source_type, source_value=source_value,
                           triggers=[RuleTrigger.BEFORE_CREATE])


def _resolve(rule, user_context=None):
    obj = _make_object([rule])
    ctx = RuleContext(obj, {"invoice_date": "", "created_by": ""},
                      user_context=user_context)
    return DefaultExecutor()._resolve_source(rule, ctx)


class TestPseudoVariables:
    """pseudo_variables 单一实现核心语义。"""

    def test_today_format(self):
        value = resolve_pseudo_variable("$today")
        assert value == date.today().isoformat()
        datetime.strptime(value, "%Y-%m-%d")

    def test_now_iso(self):
        parsed = datetime.fromisoformat(resolve_pseudo_variable("$now"))
        assert parsed is not None

    def test_user_id_and_name(self):
        ctx = {"user_id": 42, "user_name": "alice"}
        assert resolve_pseudo_variable("$user.id", ctx) == 42
        assert resolve_pseudo_variable("$user.name", ctx) == "alice"

    def test_user_missing_context_empty(self):
        assert resolve_pseudo_variable("$user.id", {}) == ""
        assert resolve_pseudo_variable("$user.name", {}) == ""

    def test_uuid(self):
        v1 = resolve_pseudo_variable("$uuid")
        v2 = resolve_pseudo_variable("$uuid")
        assert len(v1) == 36 and v1 != v2

    def test_non_pseudo_passthrough(self):
        assert resolve_pseudo_variable("hello") == "hello"
        assert resolve_pseudo_variable("") == ""
        assert resolve_pseudo_variable(None) is None
        assert resolve_pseudo_variable(123) == 123

    def test_unknown_pseudo_passthrough_runtime(self):
        # 运行期宽容（声明期拦截）；保持与历史 auto_fill 一致。
        assert resolve_pseudo_variable("$foo") == "$foo"

    def test_whitelist_contents(self):
        assert set(PSEUDO_VARIABLES) == {
            "$today", "$now", "$user.id", "$user.name", "$uuid"}

    def test_user_context_normalization(self):
        # audit_logger._current_user 形态
        assert user_context_from_dict(
            {"user_id": 1, "user_name": "a"}) == {"user_id": 1, "user_name": "a"}
        # current_user() 形态（id/username/display_name）
        assert user_context_from_dict(
            {"id": 7, "username": "bob"}) == {"user_id": 7, "user_name": "bob"}
        assert user_context_from_dict(
            {"id": 7, "display_name": "Bob"}) == {"user_id": 7, "user_name": "Bob"}
        assert user_context_from_dict(None) == {"user_id": "", "user_name": ""}

    def test_resolver_instance_and_explicit_ctx(self):
        resolver = PseudoVariableResolver({"user_id": 1, "user_name": "x"})
        assert resolver.resolve("$user.name") == "x"
        assert resolver.resolve("$user.id", {"user_id": 9}) == 9
        # 非 falsy 构造保留引用（audit_logger 同步行为依赖）
        shared = {"user_id": 5}
        r2 = PseudoVariableResolver(shared)
        r2.user_context = {"user_id": 6}
        assert r2.resolve("$user.id") == 6


class TestResolveSourcePseudo:
    """DefaultExecutor._resolve_source pseudo 分支（mutant 持有者）。"""

    def test_pseudo_today(self):
        rule = _rule("d_today", "invoice_date", "pseudo", "$today")
        assert _resolve(rule) == date.today().isoformat()

    def test_pseudo_user_via_context(self):
        rule = _rule("d_user", "created_by", "pseudo", "$user.name")
        assert _resolve(rule, {"user_id": 1, "user_name": "op-1"}) == "op-1"

    def test_pseudo_user_fallback_thread_context(self):
        # 无显式 user_context → 兜底 current_user()；单测无 flask 且无线程
        # user 时为空 dict，$user.name 解析为空串（不抛异常）。
        from meta.core.user_context import set_thread_user
        set_thread_user({"user_id": 88, "username": "job-runner"})
        try:
            rule = _rule("d_user2", "created_by", "pseudo", "$user.name")
            assert _resolve(rule) == "job-runner"
        finally:
            from meta.core.user_context import clear_thread_user_id
            clear_thread_user_id()

    def test_pseudo_unknown_runtime_passthrough(self):
        rule = _rule("d_bad", "invoice_date", "pseudo", "$foo")
        assert _resolve(rule) == "$foo"

    def test_other_source_types_unaffected(self):
        # 存量四类行为不变（回归锚点）
        obj = _make_object([])
        ctx = RuleContext(obj, {"invoice_date": ""})
        r_const = _rule("d_c", "invoice_date", "constant", "2026-01-01")
        assert DefaultExecutor._resolve_source(r_const, ctx) == "2026-01-01"
        ctx2 = RuleContext(obj, {"invoice_date": "", "ref": "F1"})
        r_field = _rule("d_f", "invoice_date", "field", "ref")
        assert DefaultExecutor._resolve_source(r_field, ctx2) == "F1"


class TestLoadTimeWhitelist:
    """加载期校验：source_type 与 pseudo 变量白名单。"""

    def _obj(self, rule):
        return _make_object([rule])

    def test_pseudo_today_pass(self):
        # $today 白名单持有者：白名单删 $today 则本用例 FAIL（mutant 基线）。
        rule = _rule("d_t", "invoice_date", "pseudo", "$today")
        assert validate_default_rule_sources([self._obj(rule)]) == []

    def test_all_whitelist_pseudo_pass(self):
        for var in PSEUDO_VARIABLES:
            rule = _rule("d_" + var.strip("$").replace(".", "_"),
                         "invoice_date", "pseudo", var)
            assert validate_default_rule_sources([self._obj(rule)]) == []

    def test_unknown_pseudo_reported(self):
        rule = _rule("d_u", "invoice_date", "pseudo", "$foo")
        errors = validate_default_rule_sources([self._obj(rule)])
        assert len(errors) == 1
        assert errors[0].code == "RULE_DEFAULT_PSEUDO_UNKNOWN"

    def test_pseudo_without_dollar_reported(self):
        rule = _rule("d_nd", "invoice_date", "pseudo", "today")
        errors = validate_default_rule_sources([self._obj(rule)])
        assert len(errors) == 1
        assert errors[0].code == "RULE_DEFAULT_PSEUDO_UNKNOWN"

    def test_invalid_source_type_reported(self):
        rule = _rule("d_st", "invoice_date", "lookup", "x")
        errors = validate_default_rule_sources([self._obj(rule)])
        assert len(errors) == 1
        assert errors[0].code == "RULE_DEFAULT_SOURCE_TYPE_INVALID"
        assert "lookup" in errors[0].message

    def test_legacy_source_types_pass(self):
        for st, sv in (("constant", "2026-01-01"), ("field", "ref"),
                       ("expression", "1 + 1"), ("cross_object", "so.amount")):
            rule = _rule("d_" + st, "invoice_date", st, sv)
            assert validate_default_rule_sources([self._obj(rule)]) == []

    def test_non_default_rules_ignored(self):
        from meta.core.models import MetaRule
        from meta.core.models_enums import RuleType
        # MetaRule（非 DEFAULT 类型）无 source_type 语义，校验必须跳过。
        obj = _make_object([MetaRule(id="v1", name="v1",
                                     rule_type=RuleType.VALIDATION)])
        assert validate_default_rule_sources([obj]) == []

    def test_source_type_constant_matches_registry(self):
        assert DEFAULT_ALLOWED_SOURCE_TYPES == frozenset({
            'constant', 'field', 'expression', 'cross_object', 'pseudo'})

    def test_wire_into_validate_all(self):
        from meta.core.rule_declaration_validator import validate_all
        rule = _rule("d_u2", "invoice_date", "pseudo", "$nope")
        errors = validate_all(objects=[_make_object([rule])], doc_flow_rules=None)
        codes = [e.code for e in errors]
        assert "RULE_DEFAULT_PSEUDO_UNKNOWN" in codes


class TestRuleContextUserContext:
    """RuleContext 透传 user_context（D2 接线）。"""

    def test_context_carries_user_context(self):
        obj = _make_object([])
        ctx = RuleContext(obj, {}, user_context={"user_id": 3})
        assert ctx.user_context == {"user_id": 3}
        assert RuleContext(obj, {}).user_context is None

    def test_apply_defaults_accepts_user_context(self):
        import inspect
        from meta.core.rule_executor import RuleEngine
        sig = inspect.signature(RuleEngine.apply_defaults)
        assert "user_context" in sig.parameters


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
