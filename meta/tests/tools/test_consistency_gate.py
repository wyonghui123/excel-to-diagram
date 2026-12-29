# -*- coding: utf-8 -*-
"""[AIE-03 2026-12-27] consistency_gate 单元测试。

依据: docs/specs/spec-agent-iteration-efficiency-2026-12-27.md §3 AIE-03 / §5 测试矩阵。
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from meta.tools.consistency_gate import (
    STEPS,
    Step,
    first_error_line,
    invoke_step,
    select_steps,
)

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]

EXPECTED_STEP_IDS = (
    'schema-drift', 'tenant-tables-drift', 'uid-type-codes-drift',
    'layering-domain-guard', 'message-catalog-check', 'declaration-gate',
    'party-merge-registry', 'legacy-registry', 'capability-matrix-drift',
    'expense-ui-config-drift', 'masterdata-registry-drift', 'rule-catalog-drift',
    'rule-data-config-matrix-drift', 'rule-execution-matrix-drift',
    'rule-test-matrix-drift', 'state-field-matrix-drift', 'state-codes-drift',
    'doc-flow-rules-drift', 'masterdata-target', 'masterdata-declaration-lint',
    'ui-view-config', 'ssot-lint', 'ptom-gate', 'specs-index', 'dirty-baseline',
)


def test_step_catalog_covers_all_merged_hooks():
    ids = tuple(s.step_id for s in STEPS)
    assert ids == EXPECTED_STEP_IDS
    assert len(set(ids)) == len(ids)


def test_changed_only_docs_skips_file_triggered_steps():
    selected = select_steps(STEPS, ['docs/README.md'], all_mode=False)
    selected_ids = {s.step_id for s, _ in selected}
    assert selected_ids == {s.step_id for s in STEPS if s.always_run}


def test_changed_only_schema_yaml_selects_generator_steps():
    selected = select_steps(STEPS, ['meta/schemas/crm_lead.yaml'], all_mode=False)
    selected_ids = {s.step_id for s, _ in selected}
    for step_id in ('schema-drift', 'tenant-tables-drift', 'uid-type-codes-drift',
                    'capability-matrix-drift', 'rule-catalog-drift', 'ssot-lint'):
        assert step_id in selected_ids
    for step_id in ('doc-flow-rules-drift', 'message-catalog-check', 'specs-index'):
        assert step_id not in selected_ids


def test_layering_guard_switches_args_in_incremental_mode():
    selected = dict(select_steps(STEPS, ['meta/schemas/crm_lead.yaml'], all_mode=False))
    layering = next(s for s in STEPS if s.step_id == 'layering-domain-guard')
    assert selected[layering] is True
    assert layering.changed_args == ('--changed-only',)
    assert layering.args == ()


def test_all_mode_selects_every_step_with_full_args():
    selected = select_steps(STEPS, [], all_mode=True)
    assert len(selected) == len(STEPS)
    assert all(incremental is False for _, incremental in selected)


def test_first_error_line_prefers_failure_marker():
    text = 'loading...\nline ok\n[FAIL] schema drift: x != y\nmore info\n'
    assert first_error_line(text) == '[FAIL] schema drift: x != y'
    assert first_error_line('single line only') == 'single line only'


def test_invoke_step_propagates_return_code_and_output(tmp_path):
    script = tmp_path / 'fake_gate_step.py'
    script.write_text(
        'def main():\n'
        '    print("FAIL demo drift")\n'
        '    print("extra detail", file=__import__("sys").stderr)\n'
        '    return 3\n',
        encoding='utf-8')
    step = Step('fake-step', str(script), (), r'^x$')
    argv_before = list(sys.argv)
    rc, text, seconds = invoke_step(step, incremental=False)
    assert rc == 3
    assert 'FAIL demo drift' in text
    assert 'extra detail' in text
    assert first_error_line(text) == 'FAIL demo drift'
    assert seconds >= 0
    assert list(sys.argv) == argv_before


def test_invoke_step_catches_system_exit_and_exception(tmp_path):
    exit_script = tmp_path / 'fake_exit_step.py'
    exit_script.write_text(
        'def main():\n'
        '    raise SystemExit(2)\n',
        encoding='utf-8')
    rc, _text, _seconds = invoke_step(Step('exit-step', str(exit_script), (), r'^x$'),
                                      incremental=False)
    assert rc == 2

    boom_script = tmp_path / 'fake_boom_step.py'
    boom_script.write_text(
        'def main():\n'
        '    raise RuntimeError("boom-marker")\n',
        encoding='utf-8')
    rc, text, _seconds = invoke_step(Step('boom-step', str(boom_script), (), r'^x$'),
                                     incremental=False)
    assert rc == 1
    assert 'boom-marker' in text


def test_compare_config_has_no_mismatch_with_repo_config():
    path = ROOT / 'scripts' / 'compare_gate_parity.py'
    spec = importlib.util.spec_from_file_location('_aie_compare_gate_parity', str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mismatches, _info = module.compare_config()
    assert mismatches == []
