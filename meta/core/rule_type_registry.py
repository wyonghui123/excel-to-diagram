# -*- coding: utf-8 -*-
"""规则类型元数据注册表（spec-rule-model-business-consolidation §10.2 / R6a）。

规则类型的「唯一元数据真源」：类型标识、合法字段清单、解析器 key、
执行器 key 与目录分组都只在本模块声明；其余模块只能读取派生视图：

  - :data:`RULE_TYPE_MAP`      → ``yaml_loader.RULE_TYPE_MAP``
  - :attr:`RuleTypeSpec.parser` → ``yaml_loader.parse_rule`` 分派
  - :attr:`RuleTypeSpec.executor_key` → ``rule_executor.RuleEngine`` 分派
  - :attr:`RuleTypeSpec.allowed_fields` → ``rule_declaration_validator`` 字段门控
  - :attr:`RuleTypeSpec.catalog_group` → ``rule_catalog_service`` 目录标签

新增规则类型 = 加一条 ``RuleTypeSpec`` + 模型类 + 解析器/执行器实现，
不再改上述 5 处分派代码；``RuleType`` 枚举与注册表的一致性在模块加载期
与 ``meta/tests/test_rule_declaration_wiring.py`` 契约测试中双向校验。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Optional, Tuple

from meta.core.models_enums import RuleType

#: 所有规则类型共用的声明字段（``parse_rule`` 统一消费/注入）。
COMMON_RULE_FIELDS: FrozenSet[str] = frozenset({
    'id', 'name', 'type', 'rule_type', 'scope', 'triggers', 'condition',
    'action', 'priority', 'enabled', 'message', 'description', 'semantics',
    'depends_on', 'source_tags', 'disposition', 'hit_policy', 'combine_mode',
    'version', 'effective_from', 'effective_to', 'order_by', 'dry_run',
})


@dataclass(frozen=True)
class RuleTypeSpec:
    """单个规则类型的元数据声明（只读）。"""

    id: str
    allowed_fields: FrozenSet[str]
    executor_key: str
    catalog_group: str
    description: str
    #: ``yaml_loader`` 中的解析函数名；空串 = 无专用解析器（落基类 ``MetaRule``）。
    parser: str = ''


RULE_TYPE_SPECS: Tuple[RuleTypeSpec, ...] = (
    RuleTypeSpec(
        id=RuleType.VALIDATION.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'rule', 'severity', 'error_code', 'target_fields',
            'validation_mode',
        }),
        executor_key='validation',
        catalog_group='validation',
        description='校验规则：条件不满足时按 severity 阻断/告警',
        parser='parse_validation',
    ),
    RuleTypeSpec(
        id=RuleType.CONSTRAINT.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'constraint_type', 'deferrable', 'keys', 'release_action',
        }),
        executor_key='validation',
        catalog_group='validation',
        description='约束规则：复用校验执行器，支持多 key 判定与 hold 释放',
        parser='parse_constraint',
    ),
    RuleTypeSpec(
        id=RuleType.COMPUTATION.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'formula', 'source_fields', 'target_field', 'compute_on_change',
        }),
        executor_key='computation',
        catalog_group='',
        description='计算规则：对象内字段到字段的表达式同步计算',
        parser='parse_computation',
    ),
    RuleTypeSpec(
        id=RuleType.STATE_TRANSITION.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'state_field', 'from_states', 'to_state', 'action_ref',
            'allowed_roles', 'validation_expression', 'validation_message',
            'side_effects', 'ui_hints', 'preconditions', 'guards',
        }),
        executor_key='state_transition',
        catalog_group='',
        description='状态迁移规则：声明式状态机 guard 的载体',
        parser='parse_state_transition',
    ),
    RuleTypeSpec(
        id=RuleType.PERMISSION.value,
        allowed_fields=COMMON_RULE_FIELDS,
        executor_key='',
        catalog_group='',
        description='权限规则：仅有枚举与声明，暂无专用解析器与执行器',
        parser='',
    ),
    RuleTypeSpec(
        id=RuleType.TRIGGER.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'event_type', 'handler', 'async_exec', 'retry_count',
            'retry_delay', 'event_name', 'channels', 'recipients',
            'template', 'dedupe', 'augment_subscribers',
        }),
        executor_key='trigger',
        catalog_group='',
        description='触发规则：事件驱动 handler，亦承载通知路由声明',
        parser='parse_trigger_rule',
    ),
    RuleTypeSpec(
        id=RuleType.DERIVATION.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'derivation_type', 'strategy', 'source_object', 'target_object',
            'source_fields', 'field_mappings', 'aggregates', 'group_by',
            'having', 'filter', 'order_by', 'schedule_cron', 'batch_size',
            'incremental',
        }),
        executor_key='derivation',
        catalog_group='',
        description='派生规则：跨对象聚合/转换/过滤/富化（当前无专用解析器）',
        parser='',
    ),
    RuleTypeSpec(
        id=RuleType.DEFAULT.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'target_fields', 'target_field', 'source_type', 'source_value',
            'apply_mode', 'apply_on', 'recompute',
        }),
        executor_key='default',
        catalog_group='validation',
        description='属性确定规则：条件命中 + 首个命中 + FILL_IF_EMPTY/OVERRIDE',
        parser='parse_default_rule',
    ),
    RuleTypeSpec(
        id=RuleType.ANCHOR_POLICY.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'severity', 'error_code', 'header_context', 'required_field',
            'required_when', 'forbidden_fields', 'resolution', 'max_anchors',
        }),
        executor_key='anchor_policy',
        catalog_group='validation',
        description='锚点策略：声明锚点字段的必填/互斥与命中上限（§4.3）',
        parser='parse_anchor_policy_rule',
    ),
    RuleTypeSpec(
        id=RuleType.QUANTITY_LIMIT.value,
        allowed_fields=COMMON_RULE_FIELDS | frozenset({
            'severity', 'error_code', 'quantity_field', 'increment',
            'cap', 'cap_field', 'limit', 'limit_parameter',
            'edge', 'measure', 'source_bo', 'pool', 'key_field',
            'tolerance_parameter',
        }),
        executor_key='quantity_limit',
        catalog_group='validation',
        description='数量上限：本次数量 + 已占用量不得超过上限（含容差参数，§4.3）',
        parser='parse_quantity_limit_rule',
    ),
)

#: ``rule_type 字面量 → RuleType``（``yaml_loader.RULE_TYPE_MAP`` 的派生源）。
RULE_TYPE_MAP: Dict[str, RuleType] = {
    spec.id: RuleType(spec.id) for spec in RULE_TYPE_SPECS
}

_SPECS_BY_ID: Dict[str, RuleTypeSpec] = {spec.id: spec for spec in RULE_TYPE_SPECS}


def get_rule_type_spec(rule_type: Any) -> Optional[RuleTypeSpec]:
    """按 ``RuleType`` 枚举 / 字面量取规格；未知或空返回 ``None``。"""
    value = getattr(rule_type, 'value', rule_type)
    key = str(value or '').strip().lower()
    return _SPECS_BY_ID.get(key)


def allowed_fields_for(rule_type: Any) -> FrozenSet[str]:
    """该规则类型的合法声明字段；未登记类型返回空集。"""
    spec = get_rule_type_spec(rule_type)
    return spec.allowed_fields if spec is not None else frozenset()


def _validate_registry() -> None:
    """加载期自检：id 唯一、字段非空、与 ``RuleType`` 枚举严格一致。"""
    ids = [spec.id for spec in RULE_TYPE_SPECS]
    if len(ids) != len(set(ids)):
        raise RuntimeError('rule_type_registry: 规则类型 id 重复')
    enum_values = {item.value for item in RuleType}
    if set(ids) != enum_values:
        raise RuntimeError(
            'rule_type_registry 与 RuleType 枚举不一致: 仅注册表 %s / 仅枚举 %s'
            % (sorted(set(ids) - enum_values), sorted(enum_values - set(ids))))
    for spec in RULE_TYPE_SPECS:
        if not spec.allowed_fields:
            raise RuntimeError(
                'rule_type_registry: %r 的 allowed_fields 不得为空' % spec.id)


_validate_registry()
