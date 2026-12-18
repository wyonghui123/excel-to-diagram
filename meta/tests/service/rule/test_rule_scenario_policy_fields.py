# -*- coding: utf-8 -*-
"""规则场景字段守卫（spec-rule-model-evolution M2 / FR-003）。

``trace_policy`` 与 ``selection_hit_policy`` 拆分为正交字段后，不得回退到
旧 ``hit_policy`` 场景字段；值域必须落在各自封闭词表内。
"""
import dataclasses
import re
from pathlib import Path

from meta.core.rule_hit_policy import HIT_POLICIES, SELECTION_POLICIES
from meta.core.rule_scenarios import (
    NOT_INSTRUMENTED_SOURCES,
    SCENARIOS,
    SOURCES,
    validate_registry,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[4]


def test_scenario_spec_has_split_policy_fields_without_legacy_hit_policy():
    field_names = {f.name for f in dataclasses.fields(SCENARIOS[0])}
    assert 'trace_policy' in field_names
    assert 'selection_hit_policy' in field_names
    assert 'hit_policy' not in field_names
    for spec in SCENARIOS:
        assert not hasattr(spec, 'hit_policy')


def test_scenario_policy_value_domains_are_closed():
    assert SELECTION_POLICIES == ('first', 'all')
    assert set(SELECTION_POLICIES) <= set(HIT_POLICIES)
    for spec in SCENARIOS:
        assert spec.trace_policy in ('first', 'best', 'all'), spec.scenario
        assert spec.selection_hit_policy in (None,) + SELECTION_POLICIES, (
            spec.scenario)


def test_scenarios_registry_closed_and_sources_coverable():
    validate_registry()
    sources = set(SOURCES)
    assert set(NOT_INSTRUMENTED_SOURCES) <= sources
    for spec in SCENARIOS:
        assert spec.source in sources


def test_rule_scenarios_module_does_not_reference_legacy_hit_policy():
    source = (_PROJECT_ROOT / 'meta' / 'core' / 'rule_scenarios.py').read_text(
        encoding='utf-8')
    # 允许 selection_hit_policy，禁止裸 hit_policy 场景字段
    legacy = re.findall(r'(?<![A-Za-z_])hit_policy\b', source)
    assert legacy == []


def test_rule_center_code_does_not_read_scenario_hit_policy():
    for relative in (
            'meta/services/rule_catalog_service.py',
            'meta/services/rule_simulate_service.py',
            'meta/core/rule_trace_service.py'):
        source = (_PROJECT_ROOT / relative).read_text(encoding='utf-8')
        assert not re.search(r'(?:spec|scenario)\s*\.\s*hit_policy\b', source), relative
