# -*- coding: utf-8 -*-
"""M7-1 / FR-012：加载期规则声明校验接线。

覆盖：
  1. 未知 rule_type 默认抛 RULE_TYPE_UNKNOWN；RULE_LOAD_ALLOW_UNKNOWN=1 降级
  2. 无执行器的 rule_type 声明 hit_policy=first → RULE_HIT_POLICY_UNSUPPORTED
     （R5 起有执行器的类型都消费 first，故此处用 permission）
  3. 选择型（default）声明 hit_policy=first → 不报
  4. 未声明 hit_policy → 不误报
  5. load_yaml_file 接线：默认告警缓存；RULE_DECLARATION_STRICT=1 抛错

测试入口: python d:\\filework\\test.py --file meta/tests/test_rule_declaration_wiring.py
"""

import pytest

from meta.core import yaml_loader
from meta.core.models_enums import RuleTrigger, RuleType
from meta.core.rule_declaration_validator import (
    RuleDeclarationError,
    validate_hit_policies,
    validate_rule_lifecycle,
)


# ────────────────────────────────────────
# 1. 未知 rule_type
# ────────────────────────────────────────
def test_unknown_rule_type_raises_by_default(monkeypatch):
    monkeypatch.delenv('RULE_LOAD_ALLOW_UNKNOWN', raising=False)
    with pytest.raises(RuleDeclarationError) as exc_info:
        yaml_loader.parse_rule({'id': 'R1', 'name': '未知类型',
                                'type': 'no_such_type'})
    assert [error.code for error in exc_info.value.errors] == [
        'RULE_TYPE_UNKNOWN']


def test_unknown_rule_type_downgraded_with_flag(monkeypatch):
    monkeypatch.setenv('RULE_LOAD_ALLOW_UNKNOWN', '1')
    rule = yaml_loader.parse_rule({'id': 'R1', 'name': '未知类型',
                                   'type': 'no_such_type'})
    assert rule.rule_type == RuleType.VALIDATION


# ────────────────────────────────────────
# 2-4. hit_policy 声明合法性
# ────────────────────────────────────────
def _rule(rule_id, hit_policy='', condition='amount > 100',
          rule_type='validation'):
    return type('Rule', (), {
        'id': rule_id,
        'hit_policy': hit_policy,
        'condition': condition,
        'rule_type': rule_type,
    })()


def _object(rules):
    return type('MetaObject', (), {'id': 'purchase_order', 'rules': rules})()


def test_non_selective_rule_type_first_is_unsupported():
    # permission 无执行器：声明 first 没有运行期消费点，仍报不支持。
    errors = validate_hit_policies([_object([
        _rule('R1', 'first', rule_type='permission'),
    ])])
    assert [error.code for error in errors] == ['RULE_HIT_POLICY_UNSUPPORTED']
    assert 'R1' in errors[0].message


def test_validation_rule_type_first_is_allowed():
    # [R5 2026-11-21] RuleEngine 单对象循环消费 first，validation 声明合法。
    errors = validate_hit_policies([_object([
        _rule('R1', 'first', rule_type='validation'),
    ])])
    assert errors == []


def test_selective_rule_type_first_is_allowed():
    errors = validate_hit_policies([_object([
        _rule('R1', 'first', rule_type=RuleType.DEFAULT.value),
    ])])
    assert errors == []


def test_undeclared_hit_policy_not_reported():
    assert validate_hit_policies([_object([_rule('R1')])]) == []


# ────────────────────────────────────────
# 5. load_yaml_file 接线
# ────────────────────────────────────────
_DECLARATION = """\
id: wiring_demo
name: 接线演示
table_name: wiring_demos
fields:
  - id: name
    name: 名称
    type: string
rules:
  - id: first_hit_check
    name: 首命中声明
    type: permission
    condition: amount > 100
    hit_policy: first
"""


@pytest.fixture()
def declaration_file(tmp_path):
    """落盘临时 schema，并清空加载器缓存避免缓存命中跳过校验。"""
    path = tmp_path / '_wiring_demo.yaml'
    path.write_text(_DECLARATION, encoding='utf-8')
    yaml_loader._yaml_cache.clear()
    yaml_loader._declaration_errors.clear()
    try:
        yield path
    finally:
        yaml_loader._yaml_cache.clear()
        yaml_loader._declaration_errors.clear()


def test_load_yaml_file_caches_declaration_errors(declaration_file, monkeypatch):
    monkeypatch.delenv('RULE_DECLARATION_STRICT', raising=False)

    obj = yaml_loader.load_yaml_file(str(declaration_file))
    assert obj is not None
    errors = yaml_loader._declaration_errors.get(str(declaration_file)) or []
    assert [error.code for error in errors] == ['RULE_HIT_POLICY_UNSUPPORTED']


def test_load_yaml_file_strict_mode_raises(declaration_file, monkeypatch):
    monkeypatch.setenv('RULE_DECLARATION_STRICT', '1')

    with pytest.raises(RuleDeclarationError):
        yaml_loader.load_yaml_file(str(declaration_file))


# ────────────────────────────────────────
# 6. 规则类型注册表契约（R6a / spec §10.2）
# ────────────────────────────────────────
def test_rule_type_registry_matches_enum_and_fields():
    """注册表 key 集合 == RuleType 枚举，且每个类型都有合法字段清单。"""
    from meta.core.rule_type_registry import (
        RULE_TYPE_MAP,
        RULE_TYPE_SPECS,
        allowed_fields_for,
    )

    enum_values = {item.value for item in RuleType}
    assert {spec.id for spec in RULE_TYPE_SPECS} == enum_values
    assert set(RULE_TYPE_MAP) == enum_values
    assert yaml_loader.RULE_TYPE_MAP == RULE_TYPE_MAP

    for spec in RULE_TYPE_SPECS:
        assert spec.allowed_fields, '%s 缺少 allowed_fields' % spec.id
        assert spec.description, '%s 缺少 description' % spec.id
        assert isinstance(spec.catalog_group, str)
        assert allowed_fields_for(spec.id) == spec.allowed_fields
        # 字段清单至少含基础声明键。
        assert {'id', 'name'} <= spec.allowed_fields


# ────────────────────────────────────────
# 7. anchor_policy 规则类型（R3a / spec §4.3）
# ────────────────────────────────────────
_ANCHOR_FIELDS = """\
fields:
  - id: line_no
    name: 行号
    type: integer
  - id: consignment_settlement_line_id
    name: 寄售结算行
    type: string
  - id: receipt_line_id
    name: 收货行
    type: string
  - id: receipt_schedule_id
    name: 收货计划
    type: string
  - id: shipment_line_id
    name: 发运行
    type: string
"""


def _anchor_rule(rule_id='consignment_invoice_line_anchor',
                 disposition='', forbidden='[receipt_line_id, receipt_schedule_id, shipment_line_id]'):
    disposition_line = ('    disposition: %s\n' % disposition) if disposition else ''
    return (
        '  - id: %s\n'
        '    name: 寄售发票行必须锚定结算行\n'
        '    type: anchor_policy\n'
        '    scope: object\n'
        '    header_context: vendor_invoice\n'
        '    required_field: consignment_settlement_line_id\n'
        '    required_when: "header.match_mode == \'consignment_based\'"\n'
        '    forbidden_fields: %s\n'
        '    resolution: single\n'
        '    message: 寄售发票行只能锚定寄售结算行\n'
        '    severity: error\n'
        '    priority: 100\n'
        '%s' % (rule_id, forbidden, disposition_line))


def _load_anchor_object(tmp_path, rules, object_id='anchor_demo'):
    path = tmp_path / ('_%s.yaml' % object_id)
    path.write_text(
        'id: {oid}\nname: 锚点演示\ntable_name: {oid}s\n{fields}\nrules:\n{rules}'
        .format(oid=object_id, fields=_ANCHOR_FIELDS, rules=rules),
        encoding='utf-8')
    yaml_loader._yaml_cache.clear()
    yaml_loader._declaration_errors.clear()
    return yaml_loader.load_yaml_file(str(path))


def _run_anchor(obj, data):
    from meta.core.rule_executor import RuleEngine
    return RuleEngine().execute_rules(obj, RuleTrigger.BEFORE_SAVE, data)


def test_anchor_policy_registered_in_enum_registry_and_matrix():
    """① 枚举 / 注册表 1:1，且类型元数据与动作矩阵均已登记。"""
    from meta.core.rule_action_matrix import allowed_actions
    from meta.core.rule_type_registry import get_rule_type_spec

    assert RuleType.ANCHOR_POLICY.value == 'anchor_policy'
    assert yaml_loader.RULE_TYPE_MAP['anchor_policy'] == RuleType.ANCHOR_POLICY

    spec = get_rule_type_spec(RuleType.ANCHOR_POLICY)
    assert spec is not None
    assert spec.executor_key == 'anchor_policy'
    assert spec.parser == 'parse_anchor_policy_rule'
    assert spec.catalog_group == 'validation'
    assert {
        'header_context', 'required_field', 'required_when',
        'forbidden_fields', 'resolution', 'max_anchors', 'severity',
        'disposition', 'error_code',
    } <= spec.allowed_fields
    assert allowed_actions(RuleType.ANCHOR_POLICY) == frozenset(
        {'block', 'hold', 'warn_ack'})


def test_parse_anchor_policy_rule_keeps_unknown_fields():
    """② §4.3 合法声明可解析；未登记字段保留在 custom。"""
    from meta.core.models import MetaAnchorPolicy

    rule = yaml_loader.parse_rule({
        'id': 'consignment_invoice_line_anchor',
        'name': '寄售发票行必须锚定结算行',
        'type': 'anchor_policy',
        'scope': 'object',
        'header_context': 'vendor_invoice',
        'required_field': 'consignment_settlement_line_id',
        'required_when': "header.match_mode == 'consignment_based'",
        'forbidden_fields': ['receipt_line_id', 'receipt_schedule_id'],
        'resolution': 'single',
        'message': '寄售发票行只能锚定寄售结算行',
        'severity': 'error',
        'priority': 100,
        'future_field': 'keep-me',
    })

    assert isinstance(rule, MetaAnchorPolicy)
    assert rule.rule_type == RuleType.ANCHOR_POLICY
    assert rule.header_context == 'vendor_invoice'
    assert rule.required_field == 'consignment_settlement_line_id'
    assert rule.forbidden_fields == ['receipt_line_id', 'receipt_schedule_id']
    assert rule.anchor_fields == [
        'consignment_settlement_line_id', 'receipt_line_id', 'receipt_schedule_id']
    # 未登记字段不静默丢弃
    assert rule.custom['future_field'] == 'keep-me'


def test_anchor_policy_single_anchor_passes(tmp_path):
    """③ 单锚点通过。"""
    obj = _load_anchor_object(tmp_path, _anchor_rule())
    report = _run_anchor(obj, {
        'header': {'match_mode': 'consignment_based'},
        'consignment_settlement_line_id': 'S-1',
    })
    assert report.success is True
    assert report.failed == 0
    assert report.results[0].success is True


def test_anchor_policy_double_anchor_blocks(tmp_path):
    """③ 双锚点 → block（默认处置）。"""
    obj = _load_anchor_object(tmp_path, _anchor_rule())
    report = _run_anchor(obj, {
        'header': {'match_mode': 'consignment_based'},
        'consignment_settlement_line_id': 'S-1',
        'receipt_line_id': 'R-1',
    })
    result = report.results[0]
    assert report.success is False
    assert result.success is False
    assert result.data['error_code'] == 'ANCHOR_POLICY_VIOLATED'
    assert result.data['action'] == 'block'
    assert result.data['rule_id'] == 'consignment_invoice_line_anchor'


def test_anchor_policy_hold_and_warn_dispositions(tmp_path):
    """④ hold 返回需人工释放；warn 归一为 warn_ack 仅记录。"""
    bad_data = {
        'header': {'match_mode': 'consignment_based'},
        'consignment_settlement_line_id': 'S-1',
        'receipt_line_id': 'R-1',
    }

    hold_obj = _load_anchor_object(
        tmp_path, _anchor_rule(disposition='hold'), object_id='anchor_hold')
    hold_report = _run_anchor(hold_obj, dict(bad_data))
    hold_result = hold_report.results[0]
    assert hold_result.success is False
    assert hold_result.data['action'] == 'hold'
    assert hold_result.data['requires_release'] is True
    # hold 不判失败（warning 级），释放由调用方负责
    assert hold_report.success is True
    assert hold_report.warnings == 1

    warn_obj = _load_anchor_object(
        tmp_path, _anchor_rule(disposition='warn'), object_id='anchor_warn')
    warn_rule = warn_obj.rules[0]
    assert warn_rule.disposition == 'warn_ack'
    warn_result = _run_anchor(warn_obj, dict(bad_data)).results[0]
    assert warn_result.success is True
    assert warn_result.data['action'] == 'warn_ack'
    assert warn_result.data['requires_ack'] is True


def test_anchor_policy_required_missing_and_not_applicable(tmp_path):
    """⑤ required 缺失违规；required_when 未命中时规则不参与。"""
    obj = _load_anchor_object(tmp_path, _anchor_rule())

    missing = _run_anchor(obj, {'header': {'match_mode': 'consignment_based'}})
    assert missing.success is False
    assert missing.results[0].data['error_code'] == 'ANCHOR_POLICY_VIOLATED'
    assert '缺少必填锚点字段' in missing.results[0].data['reason']

    not_applicable = _run_anchor(obj, {
        'header': {'match_mode': 'po_based'},
        'receipt_line_id': 'R-1',
    })
    assert not_applicable.success is True
    assert not_applicable.results[0].message == 'Anchor policy not applicable'


def test_anchor_policy_undeclared_object_unchanged(tmp_path):
    """⑥ 未声明 anchor_policy 的对象：旧执行路径与结果不变。"""
    obj = _load_anchor_object(
        tmp_path,
        '  - id: plain_validation\n    name: 普通校验\n    type: validation\n',
        object_id='anchor_plain')
    report = _run_anchor(obj, {
        'consignment_settlement_line_id': 'S-1',
        'receipt_line_id': 'R-1',
    })
    assert report.success is True
    assert [res.rule_id for res in report.results] == ['plain_validation']
    assert all(res.data.get('error_code') != 'ANCHOR_POLICY_VIOLATED'
               for res in report.results)


def test_anchor_policy_unknown_field_rejected(tmp_path):
    """不能引用不存在的字段：加载期报 RULE_ANCHOR_FIELD_UNKNOWN，执行期同码。"""
    obj = _load_anchor_object(
        tmp_path,
        _anchor_rule(forbidden='[no_such_field]'),
        object_id='anchor_unknown_field')
    errors = yaml_loader.get_declaration_errors()
    codes = [error.code for items in errors.values() for error in items]
    assert 'RULE_ANCHOR_FIELD_UNKNOWN' in codes

    report = _run_anchor(obj, {
        'header': {'match_mode': 'consignment_based'},
        'consignment_settlement_line_id': 'S-1',
    })
    assert report.success is False
    assert report.results[0].data['error_code'] == 'ANCHOR_FIELD_UNKNOWN'


# ────────────────────────────────────────
# 8. quantity_limit 规则类型（R3c / spec §4.3）
# ────────────────────────────────────────
_QUANTITY_FIELDS = """\
fields:
  - id: line_no
    name: 行号
    type: integer
  - id: received_qty
    name: 本次收货数量
    type: float
  - id: schedule_qty
    name: 计划数量
    type: float
"""


def _quantity_rule(rule_id='receipt_over_receive', disposition=''):
    disposition_line = ('    disposition: %s\n' % disposition) if disposition else ''
    return (
        '  - id: %s\n'
        '    name: 收货数量不得超过计划剩余可收\n'
        '    type: quantity_limit\n'
        '    scope: line\n'
        '    edge: {source_bo: purchase_order_schedule, pool: purchasing}\n'
        '    measure: {increment: received_qty, cap: schedule_qty, used: edge_consumed}\n'
        '    tolerance_parameter: vi_qty_tolerance_receipt\n'
        '    message: 收货数量超过计划剩余可收量\n'
        '    severity: error\n'
        '    priority: 100\n'
        '%s' % (rule_id, disposition_line))


def _load_quantity_object(tmp_path, rules, object_id='quantity_demo'):
    path = tmp_path / ('_%s.yaml' % object_id)
    path.write_text(
        'id: {oid}\nname: 数量上限演示\ntable_name: {oid}s\n{fields}\nrules:\n{rules}'
        .format(oid=object_id, fields=_QUANTITY_FIELDS, rules=rules),
        encoding='utf-8')
    yaml_loader._yaml_cache.clear()
    yaml_loader._declaration_errors.clear()
    return yaml_loader.load_yaml_file(str(path))


def _run_quantity(obj, data):
    from meta.core.rule_executor import RuleEngine
    return RuleEngine().execute_rules(obj, RuleTrigger.BEFORE_SAVE, data)


class _FakeParamResolver:
    """最小参数解析器替身：避免测试依赖真实 control_parameter 表。"""

    def __init__(self, values=None, definitions=None):
        self._values = dict(values or {})
        self._definitions = dict(definitions or {})

    def resolve(self, code, dims):
        return self._values.get(code)

    def candidates(self, code, dims):
        return {'definition': self._definitions.get(code)}


def _patch_params(monkeypatch, values=None, definitions=None):
    fake = _FakeParamResolver(values, definitions)
    monkeypatch.setattr(
        'meta.services.control_parameter_service.get_control_parameter_resolver',
        lambda: fake)
    return fake


def _patch_used(monkeypatch, quantity):
    monkeypatch.setattr(
        'meta.core.rule_atoms.edge_consumed',
        lambda *args, **kwargs: quantity)


def test_quantity_limit_registered_in_enum_registry_and_matrix():
    """① 枚举 / 注册表 1:1，且类型元数据与动作矩阵均已登记。"""
    from meta.core.rule_action_matrix import allowed_actions
    from meta.core.rule_type_registry import get_rule_type_spec

    assert RuleType.QUANTITY_LIMIT.value == 'quantity_limit'
    assert yaml_loader.RULE_TYPE_MAP['quantity_limit'] == RuleType.QUANTITY_LIMIT

    spec = get_rule_type_spec(RuleType.QUANTITY_LIMIT)
    assert spec is not None
    assert spec.executor_key == 'quantity_limit'
    assert spec.parser == 'parse_quantity_limit_rule'
    assert spec.catalog_group == 'validation'
    assert {
        'edge', 'measure', 'source_bo', 'pool', 'key_field',
        'limit', 'limit_parameter', 'cap_field', 'quantity_field',
        'tolerance_parameter', 'severity', 'disposition', 'error_code',
    } <= spec.allowed_fields
    assert allowed_actions(RuleType.QUANTITY_LIMIT) == frozenset(
        {'block', 'hold', 'warn_ack'})


def test_parse_quantity_limit_rule_keeps_unknown_fields():
    """② §4.3 合法声明可解析（edge/measure 嵌套）；未登记字段保留在 custom。"""
    from meta.core.models import MetaQuantityLimit
    from meta.core.models_enums import RuleScope

    rule = yaml_loader.parse_rule({
        'id': 'receipt_over_receive',
        'name': '收货数量不得超过计划剩余可收',
        'type': 'quantity_limit',
        'scope': 'line',
        'edge': {'source_bo': 'purchase_order_schedule', 'pool': 'purchasing'},
        'measure': {'increment': 'received_qty', 'cap': 'schedule_qty',
                    'used': 'edge_consumed'},
        'tolerance_parameter': 'vi_qty_tolerance_receipt',
        'message': '收货数量超过计划剩余可收量',
        'severity': 'error',
        'priority': 100,
        'future_field': 'keep-me',
    })

    assert isinstance(rule, MetaQuantityLimit)
    assert rule.rule_type == RuleType.QUANTITY_LIMIT
    assert rule.scope == RuleScope.CROSS_FIELD
    assert rule.quantity_field == 'received_qty'
    assert rule.cap_field == 'schedule_qty'
    assert rule.source_bo == 'purchase_order_schedule'
    assert rule.pool == 'purchasing'
    assert rule.key_field == 'id'
    assert rule.tolerance_parameter == 'vi_qty_tolerance_receipt'
    assert rule.custom['future_field'] == 'keep-me'


def test_quantity_limit_within_cap_passes(tmp_path, monkeypatch):
    """③ 已占用 + 本次 <= 上限 → 通过。"""
    _patch_params(monkeypatch, {'vi_qty_tolerance_receipt': 0})
    _patch_used(monkeypatch, 5)
    obj = _load_quantity_object(tmp_path, _quantity_rule())
    report = _run_quantity(obj, {'id': 'S-1', 'received_qty': 4,
                                 'schedule_qty': 10})
    assert report.success is True
    assert report.results[0].success is True
    assert report.results[0].data['used'] == 5.0


def test_quantity_limit_exceeded_blocks(tmp_path, monkeypatch):
    """④ 超限 → block，错误码 QUANTITY_LIMIT_EXCEEDED。"""
    _patch_params(monkeypatch, {'vi_qty_tolerance_receipt': 0})
    _patch_used(monkeypatch, 8)
    obj = _load_quantity_object(tmp_path, _quantity_rule())
    report = _run_quantity(obj, {'id': 'S-1', 'received_qty': 5,
                                 'schedule_qty': 10})
    result = report.results[0]
    assert report.success is False
    assert result.success is False
    assert result.data['error_code'] == 'QUANTITY_LIMIT_EXCEEDED'
    assert result.data['action'] == 'block'
    assert result.data['rule_id'] == 'receipt_over_receive'


def test_quantity_limit_tolerance_parameter_changes_behavior(tmp_path, monkeypatch):
    """⑤ 容差内放行；容差参数变更后同一输入行为随之变化。"""
    _patch_used(monkeypatch, 8)
    data = {'id': 'S-1', 'received_qty': 3, 'schedule_qty': 10}

    _patch_params(monkeypatch, {'vi_qty_tolerance_receipt': 0})
    strict = _run_quantity(
        _load_quantity_object(tmp_path, _quantity_rule(), 'quantity_strict'),
        dict(data))
    assert strict.success is False
    assert strict.results[0].data['error_code'] == 'QUANTITY_LIMIT_EXCEEDED'
    assert strict.results[0].data['tolerance'] == 0.0

    _patch_params(monkeypatch, {'vi_qty_tolerance_receipt': 10})
    lenient = _run_quantity(
        _load_quantity_object(tmp_path, _quantity_rule(), 'quantity_lenient'),
        dict(data))
    assert lenient.success is True
    # 10% × cap 10 = 1：8 + 3 = 11 <= 10 + 1
    assert lenient.results[0].data['tolerance'] == 1.0


def test_quantity_limit_cap_from_parameter(tmp_path, monkeypatch):
    """上限来源支持参数（limit_parameter），复用 control_parameters 读取。"""
    _patch_params(monkeypatch, {'receipt_qty_cap': '10',
                                'vi_qty_tolerance_receipt': 0})
    _patch_used(monkeypatch, 7)
    rule = (
        '  - id: receipt_cap_param\n'
        '    name: 收货数量不得超过参数上限\n'
        '    type: quantity_limit\n'
        '    scope: line\n'
        '    edge: {source_bo: purchase_order_schedule, pool: purchasing}\n'
        '    measure: {increment: received_qty}\n'
        '    limit_parameter: receipt_qty_cap\n'
        '    tolerance_parameter: vi_qty_tolerance_receipt\n'
        '    severity: error\n')
    obj = _load_quantity_object(tmp_path, rule, 'quantity_param_cap')
    report = _run_quantity(obj, {'id': 'S-1', 'received_qty': 3})
    assert report.success is True
    assert report.results[0].data['cap'] == 10.0


def test_quantity_limit_hold_and_warn_dispositions(tmp_path, monkeypatch):
    """⑥ hold 需人工释放；warn 归一为 warn_ack 仅记录。"""
    _patch_params(monkeypatch, {'vi_qty_tolerance_receipt': 0})
    _patch_used(monkeypatch, 8)
    bad_data = {'id': 'S-1', 'received_qty': 5, 'schedule_qty': 10}

    hold_obj = _load_quantity_object(
        tmp_path, _quantity_rule(disposition='hold'), 'quantity_hold')
    hold_report = _run_quantity(hold_obj, dict(bad_data))
    hold_result = hold_report.results[0]
    assert hold_result.success is False
    assert hold_result.data['action'] == 'hold'
    assert hold_result.data['requires_release'] is True
    assert hold_report.success is True
    assert hold_report.warnings == 1

    warn_obj = _load_quantity_object(
        tmp_path, _quantity_rule(disposition='warn'), 'quantity_warn')
    assert warn_obj.rules[0].disposition == 'warn_ack'
    warn_result = _run_quantity(warn_obj, dict(bad_data)).results[0]
    assert warn_result.success is True
    assert warn_result.data['action'] == 'warn_ack'
    assert warn_result.data['requires_ack'] is True


def test_quantity_limit_invalid_pool_and_double_cap_rejected(tmp_path):
    """⑦ 非法 pool / 双上限来源 → 加载期声明错误。"""
    bad_pool_rule = _quantity_rule().replace('pool: purchasing', 'pool: no_such_pool')
    _load_quantity_object(tmp_path, bad_pool_rule, 'quantity_bad_pool')
    codes = [error.code for items in yaml_loader.get_declaration_errors().values()
             for error in items]
    assert 'RULE_QUANTITY_LIMIT_INVALID' in codes

    double_cap_rule = (
        '  - id: double_cap_source\n'
        '    name: 双上限来源\n'
        '    type: quantity_limit\n'
        '    scope: line\n'
        '    measure: {increment: received_qty}\n'
        '    limit: 100\n'
        '    limit_parameter: vi_qty_tolerance_receipt\n'
        '    severity: error\n')
    _load_quantity_object(tmp_path, double_cap_rule, 'quantity_double_cap')
    codes = [error.code for items in yaml_loader.get_declaration_errors().values()
             for error in items]
    assert 'RULE_QUANTITY_LIMIT_INVALID' in codes


def test_quantity_limit_missing_cap_fails_closed(tmp_path, monkeypatch):
    """上限解析失败 fail-closed：返回声明错误结果，不静默放行。"""
    _patch_params(monkeypatch, {'vi_qty_tolerance_receipt': 0})
    _patch_used(monkeypatch, 0)
    obj = _load_quantity_object(tmp_path, _quantity_rule(), 'quantity_missing_cap')
    report = _run_quantity(obj, {'id': 'S-1', 'received_qty': 1})
    assert report.success is False
    assert report.results[0].data['error_code'] == 'QUANTITY_LIMIT_INVALID'


def test_quantity_limit_undeclared_object_unchanged(tmp_path):
    """⑧ 未声明 quantity_limit 的对象：旧执行路径与结果不变。"""
    obj = _load_quantity_object(
        tmp_path,
        '  - id: plain_validation\n    name: 普通校验\n    type: validation\n',
        'quantity_plain')
    report = _run_quantity(obj, {'received_qty': 999, 'schedule_qty': 1})
    assert report.success is True
    assert [res.rule_id for res in report.results] == ['plain_validation']
    assert all(res.data.get('error_code') != 'QUANTITY_LIMIT_EXCEEDED'
               for res in report.results)


# ────────────────────────────────────────
# 9. 规则生命周期：effective_from / effective_to / dry_run / hit_policy
#    （R5 / spec §4.5）
# ────────────────────────────────────────
def test_parse_rule_lifecycle_fields_default_and_declared():
    """① 四个字段未声明时保持空 / False（默认行为不变）；声明时原样解析。"""
    default = yaml_loader.parse_rule({'id': 'R1', 'name': '无生命周期声明',
                                      'type': 'validation'})
    assert default.effective_from == ''
    assert default.effective_to == ''
    assert default.dry_run is False
    assert default.hit_policy == ''

    declared = yaml_loader.parse_rule({
        'id': 'R2', 'name': '生命周期声明', 'type': 'validation',
        'effective_from': '2026-01-01', 'effective_to': '2026-12-31',
        'dry_run': True, 'hit_policy': 'FIRST',
    })
    assert declared.effective_from == '2026-01-01'
    assert declared.effective_to == '2026-12-31'
    assert declared.dry_run is True
    assert declared.hit_policy == 'first'


def _lifecycle_rule(rule_id='R1', start='', end='', dry_run=False,
                    hit_policy='', rule_type='validation'):
    return type('Rule', (), {
        'id': rule_id,
        'effective_from': start,
        'effective_to': end,
        'dry_run': dry_run,
        'hit_policy': hit_policy,
        'condition': 'amount > 100',
        'rule_type': rule_type,
    })()


def test_rule_lifecycle_undeclared_is_valid():
    """② 未声明生命周期字段：不报错（存量 YAML 不受影响）。"""
    assert validate_rule_lifecycle([_object([_lifecycle_rule()])]) == []


def test_rule_lifecycle_invalid_date_and_range_reported():
    """⑥ 非法日期 / 倒置区间 → 加载期报错。"""
    errors = validate_rule_lifecycle([_object([
        _lifecycle_rule('BAD_DATE', start='2026-13-01'),
        _lifecycle_rule('BAD_RANGE', start='2026-12-31', end='2026-01-01'),
        _lifecycle_rule('OK', start='2026-01-01', end='2026-01-01'),
    ])])
    assert [error.code for error in errors] == [
        'RULE_EFFECTIVE_DATE_INVALID', 'RULE_EFFECTIVE_RANGE_INVALID']


def test_rule_lifecycle_dry_run_must_be_bool():
    """⑥ dry_run 非布尔（如 'yes'）→ RULE_DRY_RUN_INVALID。"""
    errors = validate_rule_lifecycle([_object([
        _lifecycle_rule('R1', dry_run='yes')])])
    assert [error.code for error in errors] == ['RULE_DRY_RUN_INVALID']


def test_rule_lifecycle_illegal_hit_policy_reported():
    """⑥ hit_policy 非法值 → RULE_HIT_POLICY_INVALID。"""
    errors = validate_hit_policies([_object([_rule('R1', 'sometimes')])])
    assert [error.code for error in errors] == ['RULE_HIT_POLICY_INVALID']


_LIFECYCLE_DECLARATION = """\
id: lifecycle_demo
name: 生命周期演示
table_name: lifecycle_demos
fields:
  - id: name
    name: 名称
    type: string
rules:
  - id: bad_effective_date
    name: 非法生效日
    type: validation
    condition: amount > 100
    effective_from: '2026/01/01'
"""


def test_load_yaml_file_reports_invalid_effective_date(tmp_path, monkeypatch):
    """⑥ load_yaml_file 接线：非法日期进声明错误缓存。"""
    monkeypatch.delenv('RULE_DECLARATION_STRICT', raising=False)
    path = tmp_path / '_lifecycle_demo.yaml'
    path.write_text(_LIFECYCLE_DECLARATION, encoding='utf-8')
    yaml_loader._yaml_cache.clear()
    yaml_loader._declaration_errors.clear()
    try:
        obj = yaml_loader.load_yaml_file(str(path))
        assert obj is not None
        errors = yaml_loader._declaration_errors.get(str(path)) or []
        assert 'RULE_EFFECTIVE_DATE_INVALID' in [e.code for e in errors]
    finally:
        yaml_loader._yaml_cache.clear()
        yaml_loader._declaration_errors.clear()
