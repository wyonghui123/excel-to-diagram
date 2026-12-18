# -*- coding: utf-8 -*-
"""规则场景注册表（spec 2026-11-09 §9.3.1 / FR-001）。

唯一声明源：场景、载体、语义分类、命中策略、因子轴、trace 接入状态与目录能力。
本模块只依赖标准库，禁止 import 平台内其它模块，避免与 ``rule_keys`` 循环引用。

派生（下游只能 import，不得另写清单）：
    SOURCES                   全部载体（含无场景的只读来源）
    NOT_INSTRUMENTED_SOURCES  尚未接入 trace 求值的载体
    SCENARIO_FACTOR_KEYS      场景 → 因子轴
    TRACE_SCENARIO_HANDLERS   场景 → trace 处理器键
    DIMENSION_FIELDS          旧 4 维因子轴的只读投影（仅供旧代码兼容）

闭合校验在 import 时执行：登记错误直接启动失败，不允许运行时静默降级。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, Mapping, Optional, Tuple


class ScenarioRegistryError(ValueError):
    """场景注册表不合闭合约束（启动期报错，不得吞掉）。"""


@dataclass(frozen=True)
class ScenarioSpec:
    """单个规则场景的声明。

    ``stage_map`` 用于声明场景内部阶段 → 统一 stage（如 sourcing 的三段解释）；
    ``stage`` 是旧 trace 信封的整场景阶段，仅已接入场景需要。
    """

    scenario: str
    source: str
    semantic_class: str
    semantic_type: str
    legacy_rule_type: str
    #: trace 解释口径（first / best / all），决定 explain 展示几条命中
    trace_policy: str
    factor_keys: Tuple[str, ...]
    instrumented: bool
    configurable: bool
    publishable: bool
    stage: Optional[str] = None
    stage_map: Mapping[str, str] = field(default_factory=dict)
    handler: Optional[str] = None
    #: 运行期选择口径（first / all）；与 trace_policy 正交，未声明表示不参与选择
    selection_hit_policy: Optional[str] = None
    #: 求值排序键（F-6：命中顺序进元数据，求值与 trace 不各写一份）
    order_by: Tuple[str, ...] = ('priority', 'rule_key')
    #: 是否参与旧 DIMENSION_FIELDS 并集投影（旧 6 场景专用，新场景应为 False）
    global_projection: bool = True
    #: 解释能力登记（spec-rule-model-evolution M3 / FR-004）
    explain_supported: bool = True
    explain_reason: str = ''
    #: 试算能力登记；unsupported 时必须给出明确原因，不允许静默空结果
    simulate_supported: bool = True
    simulate_reason: str = ''


SCENARIOS: Tuple[ScenarioSpec, ...] = (
    ScenarioSpec(
        scenario='default', source='bo_yaml',
        semantic_class='action', semantic_type='computation',
        legacy_rule_type='default', trace_policy='first',
        factor_keys=(), instrumented=True,
        configurable=False, publishable=False,
        stage='before_save', handler='core',
    ),
    ScenarioSpec(
        scenario='control_parameter', source='control_parameter',
        semantic_class='decision', semantic_type='determination',
        legacy_rule_type='control_parameter', trace_policy='best',
        factor_keys=('org_id', 'document_type_id', 'line_type_id', 'item_group_id'),
        instrumented=True, configurable=True, publishable=True,
        stage='calc', handler='control_parameter',
        explain_supported=False,
        explain_reason='控制参数候选集与命中通过 rule_simulate_service / rule_trace 查看',
    ),
    ScenarioSpec(
        scenario='line_type', source='line_type',
        semantic_class='decision', semantic_type='determination',
        legacy_rule_type='line_type_assignment', trace_policy='best',
        factor_keys=('document_type_id', 'item_group_id'),
        instrumented=True, configurable=True, publishable=True,
        stage='calc', handler='line_type',
        explain_supported=False,
        explain_reason='行类型候选集与命中通过 rule_simulate_service / rule_trace 查看',
    ),
    ScenarioSpec(
        scenario='approval', source='approval',
        semantic_class='decision', semantic_type='approval',
        legacy_rule_type='approval', trace_policy='all',
        factor_keys=(), instrumented=True,
        configurable=False, publishable=False,
        stage='approve', handler='core',
        selection_hit_policy='first',
    ),
    ScenarioSpec(
        scenario='state_transition', source='bo_yaml',
        semantic_class='decision', semantic_type='transition',
        legacy_rule_type='state_transition', trace_policy='all',
        factor_keys=(), instrumented=True,
        configurable=False, publishable=False,
        stage='status_transition', handler='core',
        explain_supported=True,
        simulate_supported=True,
        simulate_reason='需 object_type、data/record_id 与 to_state',
    ),
    ScenarioSpec(
        scenario='doc_flow', source='doc_flow',
        semantic_class='constraint', semantic_type='declaration',
        legacy_rule_type='doc_flow', trace_policy='all',
        factor_keys=(), instrumented=True,
        configurable=False, publishable=False,
        stage='validate', handler='doc_flow',
        explain_supported=False,
        explain_reason='单据流声明由 rule_trace 的 doc_flow 场景呈现',
    ),
    ScenarioSpec(
        scenario='sourcing', source='sourcing',
        semantic_class='decision', semantic_type='determination',
        legacy_rule_type='sourcing', trace_policy='first',
        factor_keys=('dest_org_id', 'item_id', 'usage', 'eval_date'),
        instrumented=True, configurable=False, publishable=False,
        stage_map={
            'assignment': 'scope',
            'line_filter': 'filter',
            'line_pick': 'select',
        },
        handler='sourcing', global_projection=False,
        explain_supported=False,
        explain_reason='供应来源三段解释由 rule_trace 的 sourcing 场景呈现',
    ),
    # [notification M8-1 2026-11-16] spec-rule-model §13.3：
    # 事件消费侧路由规则；规则写在 BO YAML（type=trigger + source_tags）。
    ScenarioSpec(
        scenario='notification', source='notification',
        semantic_class='action', semantic_type='notification',
        legacy_rule_type='trigger', trace_policy='all',
        factor_keys=('object_type', 'event_name', 'org_id'),
        instrumented=True, configurable=False, publishable=False,
        stage='notify', handler='notification', global_projection=False,
        explain_supported=False,
        explain_reason='通知路由由 rule_trace 的 notification 场景呈现',
    ),
    # [integration_route P1-1 2026-11-18] spec-rule-model-platform-expansion §6.5：
    # 事件出站路由（订阅 → 目标端点 → 失败处置），与 notification 并列。
    # P1-6 已接 trace：instrumented=True + stage='route'/handler='integration'，
    # 与 notification 同为事件域场景，不再按单据流求值。
    ScenarioSpec(
        scenario='integration_route', source='integration',
        semantic_class='decision', semantic_type='routing',
        legacy_rule_type='trigger', trace_policy='all',
        factor_keys=('event_name', 'object_type', 'connection_id'),
        instrumented=True, configurable=False, publishable=False,
        stage='route', handler='integration', global_projection=False,
        selection_hit_policy='all',
        explain_supported=False,
        explain_reason='事件出站路由通过 rule_simulate_service / rule_trace 的 integration_route 场景查看',
    ),
    # [contract_clause M2 2026-12-03] spec-rule-model-scope §9.3.4：
    # 合同条款触发（条件 → 强制条款集合），命中全部规则后取并集，
    # 缺任一强制条款即由发布门禁阻断（constraint / block）。
    ScenarioSpec(
        scenario='contract_clause', source='contract_clause',
        semantic_class='constraint', semantic_type='declaration',
        legacy_rule_type='constraint', trace_policy='all',
        factor_keys=('contract_type_id', 'contract_amount', 'currency',
                     'org_id'),
        instrumented=True, configurable=True, publishable=True,
        stage='publish_gate', handler='contract_clause',
        selection_hit_policy='all', global_projection=False,
        explain_supported=False,
        explain_reason='合同条款触发由 rule_trace 的 contract_clause 场景呈现',
    ),
    # [spec-rule-model M4 2026-12-18] 通用决策表（条件 AST → typed output）。
    ScenarioSpec(
        scenario='decision_table', source='decision_table',
        semantic_class='decision', semantic_type='determination',
        legacy_rule_type='decision_table', trace_policy='all',
        factor_keys=('object_type',),
        instrumented=True, configurable=True, publishable=True,
        stage='calc', handler='decision_table', global_projection=False,
        explain_supported=False,
        explain_reason='决策表候选行与命中解释通过 decision_table 求值/试算接口查看',
    ),
    # [spec-rule-model M5 2026-12-18] 命名决策（DAG 运行期 + decisions.* 事实）。
    ScenarioSpec(
        scenario='decision_definition', source='decision_definition',
        semantic_class='decision', semantic_type='determination',
        legacy_rule_type='decision_definition', trace_policy='all',
        factor_keys=('object_type',),
        instrumented=True, configurable=True, publishable=True,
        stage='calc', handler='decision_definition', global_projection=False,
        explain_supported=False,
        explain_reason='命名决策按 key 求值与解释通过 decision_definition 接口/试算查看',
    ),
)

# 载体序列化顺序（视图 sources / 筛选项展示用；新增来源追加到末尾）
SOURCE_ORDER: Tuple[str, ...] = (
    'bo_yaml', 'doc_flow', 'approval', 'control_parameter',
    'line_type', 'state_machine', 'numbering', 'validation', 'notification',
    'integration', 'reverse_contract', 'contract_clause',
    'decision_table', 'decision_definition', 'decision_variant',
)

# 逻辑来源 → 实际载体（validation / notification 由 bo_yaml 规则以 source_tags 承载；
# state_machine 的「状态目录」同样声明在 BO YAML 的 states 段，由 bo_yaml 适配器输出）
SOURCE_CARRIERS: Mapping[str, str] = {
    'validation': 'bo_yaml',
    'notification': 'bo_yaml',
    'state_machine': 'bo_yaml',
}

# 只读目录来源：有统一读取 adapter（规则中心可见），但不参与 trace 求值。
# 与 SOURCE_CARRIERS 的区别：它的载体不是任何 instrumented 场景，故单独登记。
READ_ONLY_SOURCES: Tuple[str, ...] = (
    'numbering', 'reverse_contract', 'decision_variant')

# 全部载体：显式顺序 + 注册表场景引入的新载体
SOURCES: Tuple[str, ...] = tuple(dict.fromkeys(
    list(SOURCE_ORDER) + [spec.source for spec in SCENARIOS]
))


def _covered_sources() -> frozenset:
    """已有统一读取入口的载体：instrumented 场景来源 + 逻辑来源载体 + 只读来源。"""
    return frozenset(
        [spec.source for spec in SCENARIOS if spec.instrumented]
    ) | frozenset(SOURCE_CARRIERS) | frozenset(READ_ONLY_SOURCES)


NOT_INSTRUMENTED_SOURCES: Tuple[str, ...] = tuple(
    source for source in SOURCES if source not in _covered_sources()
)

SCENARIO_FACTOR_KEYS: Dict[str, Tuple[str, ...]] = {
    spec.scenario: spec.factor_keys for spec in SCENARIOS
}

#: 已接入 trace 的场景（视图 trace.scenarios 同源）
TRACE_SCENARIOS: Tuple[str, ...] = tuple(
    spec.scenario for spec in SCENARIOS if spec.instrumented
)

TRACE_SCENARIO_HANDLERS: Dict[str, str] = {
    spec.scenario: spec.handler
    for spec in SCENARIOS if spec.handler
}

#: trace 节点可出现的全部 stage（整场景 stage + 场景内部 stage_map 值域）
TRACE_STAGES: Tuple[str, ...] = tuple(dict.fromkeys(
    [spec.stage for spec in SCENARIOS if spec.instrumented and spec.stage]
    + [
        stage
        for spec in SCENARIOS if spec.instrumented
        for stage in spec.stage_map.values()
    ]
))

#: 旧 4 维因子轴 = 兼容投影场景的 factor_keys 并集（顺序按首次出现）
DIMENSION_FIELDS: Tuple[str, ...] = tuple(dict.fromkeys(
    key
    for spec in SCENARIOS if spec.global_projection
    for key in spec.factor_keys
))


def get_scenario(scenario: str) -> Optional[ScenarioSpec]:
    for spec in SCENARIOS:
        if spec.scenario == scenario:
            return spec
    return None


#: 无场景/非场景来源的能力登记（M3 能力矩阵基线）
_SOURCE_CAPABILITY_OVERRIDES: Dict[str, Dict[str, object]] = {
    'validation': {
        'explain_supported': False,
        'explain_reason': 'validation 规则由 RuleExecutor 批处理求值，暂无单条 explain 门面',
        'simulate_supported': False,
        'simulate_reason': 'validation 规则不在 rule_trace 场景白名单内，暂无试算',
    },
    'state_machine': {
        'explain_supported': True,
        'explain_reason': '',
        'simulate_supported': True,
        'simulate_reason': '经 state_transition 场景试算，需 object_type、data/record_id 与 to_state',
    },
    'numbering': {
        'explain_supported': False,
        'explain_reason': '只读编号目录，不参与规则求值',
        'simulate_supported': False,
        'simulate_reason': '只读编号目录，不参与规则求值',
    },
    'reverse_contract': {
        'explain_supported': False,
        'explain_reason': '只读逆向契约索引，执行方为服务层',
        'simulate_supported': False,
        'simulate_reason': '只读逆向契约索引，执行方为服务层',
    },
    # [spec-rule-model M9a-3 2026-12-18] 决策变体：governance 目录来源，
    # 求值经决策表/命名决策 + customization_context 解析，不单列 trace 场景。
    'decision_variant': {
        'explain_supported': False,
        'explain_reason': '决策变体通过 decision_table / decision_definition 上下文试算与 explain 展示',
        'simulate_supported': False,
        'simulate_reason': '决策变体通过 decision_table / decision_definition 试算传入 customization_context',
    },
}


def _capability_status(supported: bool) -> str:
    return 'supported' if supported else 'unsupported'


def scenario_capability(spec: ScenarioSpec) -> Dict[str, object]:
    """场景能力登记（解释/模拟状态与真实原因）。"""
    return {
        'scenario': spec.scenario,
        'source': spec.source,
        'instrumented': bool(spec.instrumented),
        'handler': spec.handler or '',
        'stage': spec.stage or '',
        'explain_status': _capability_status(spec.explain_supported),
        'explain_reason': '' if spec.explain_supported else spec.explain_reason,
        'simulate_status': _capability_status(spec.simulate_supported),
        'simulate_reason': (
            '' if spec.simulate_supported else spec.simulate_reason),
    }


def source_capabilities() -> Dict[str, Dict[str, object]]:
    """全部目录来源的解释/模拟能力（由场景规格 + 只读来源覆盖派生）。"""
    result: Dict[str, Dict[str, object]] = {}
    for source in SOURCES:
        if source in _SOURCE_CAPABILITY_OVERRIDES:
            override = _SOURCE_CAPABILITY_OVERRIDES[source]
            result[source] = {
                'source': source,
                'explain_status': _capability_status(
                    bool(override['explain_supported'])),
                'explain_reason': (
                    '' if override['explain_supported']
                    else str(override['explain_reason'])),
                'simulate_status': _capability_status(
                    bool(override['simulate_supported'])),
                'simulate_reason': (
                    '' if override['simulate_supported']
                    else str(override['simulate_reason'])),
            }
            continue
        specs = [spec for spec in SCENARIOS if spec.source == source]
        if not specs:
            raise ScenarioRegistryError(
                f'来源 {source!r} 未登记解释/模拟能力（缺少场景或只读能力覆盖）')
        explain_supported = any(spec.explain_supported for spec in specs)
        simulate_supported = any(spec.simulate_supported for spec in specs)
        explain_reason = '' if explain_supported else next(
            (spec.explain_reason for spec in specs if spec.explain_reason), '')
        simulate_reason = '' if simulate_supported else next(
            (spec.simulate_reason for spec in specs if spec.simulate_reason), '')
        result[source] = {
            'source': source,
            'explain_status': _capability_status(explain_supported),
            'explain_reason': explain_reason,
            'simulate_status': _capability_status(simulate_supported),
            'simulate_reason': simulate_reason,
        }
    return result


def source_capability(source: str) -> Optional[Dict[str, object]]:
    return source_capabilities().get(source)


def validate_registry() -> None:
    """闭合校验：场景唯一、载体可追溯、已接入场景必须有 stage 与 handler。"""
    names = [spec.scenario for spec in SCENARIOS]
    if len(names) != len(set(names)):
        raise ScenarioRegistryError(f'场景重复登记: {names}')

    declared = set(SOURCES)
    for source in SOURCE_ORDER:
        if source not in declared:
            raise ScenarioRegistryError(f'来源 {source!r} 未登记到 SOURCES')

    covered = _covered_sources()
    for source in SOURCES:
        if source in covered or source in NOT_INSTRUMENTED_SOURCES:
            continue
        raise ScenarioRegistryError(
            f'来源 {source!r} 既无 instrumented 场景，也未登记为未接入来源')

    for source, carrier in SOURCE_CARRIERS.items():
        if source not in declared:
            raise ScenarioRegistryError(f'逻辑来源 {source!r} 未登记到 SOURCES')
        if carrier not in declared:
            raise ScenarioRegistryError(
                f'逻辑来源 {source!r} 的载体 {carrier!r} 未登记到 SOURCES')
        if carrier not in covered:
            raise ScenarioRegistryError(
                f'逻辑来源 {source!r} 的载体 {carrier!r} 未接入 trace')

    for spec in SCENARIOS:
        if spec.instrumented:
            if not (spec.stage or spec.stage_map):
                raise ScenarioRegistryError(
                    f'已接入场景 {spec.scenario!r} 缺少 stage 声明')
            if not spec.handler:
                raise ScenarioRegistryError(
                    f'已接入场景 {spec.scenario!r} 缺少 trace handler')
        elif spec.handler:
            raise ScenarioRegistryError(
                f'未接入场景 {spec.scenario!r} 不得声明 handler')
        if not spec.explain_supported and not spec.explain_reason:
            raise ScenarioRegistryError(
                f'场景 {spec.scenario!r} 未登记 explain unsupported 原因')
        if not spec.simulate_supported and not spec.simulate_reason:
            raise ScenarioRegistryError(
                f'场景 {spec.scenario!r} 未登记 simulate unsupported 原因')
    # 每个目录来源都必须可派生能力（缺失即启动失败）
    source_capabilities()


def validate_attribute_factor_namespace(attribute_codes: Iterable[str]) -> None:
    """FR-010：扩展属性 code 不得与任一场景的因子轴重名。

    属性只能作为条件变量；需要参与因子/审计键时必须先经 attribute_promotion
    提升为物理字段（物理字段名不再属于属性命名空间）。
    """
    codes = {str(code) for code in attribute_codes}
    conflicts = sorted(
        codes & {key for spec in SCENARIOS for key in spec.factor_keys}
    )
    if conflicts:
        raise ScenarioRegistryError(
            '扩展属性不得作为因子轴：{0}；请先经 attribute_promotion 提升为物理字段'
            .format(conflicts))


validate_registry()
