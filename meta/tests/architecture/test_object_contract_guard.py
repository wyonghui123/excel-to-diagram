# -*- coding: utf-8 -*-
"""§11 对象结构契约（OC）守卫测试（T0-09，G10）。"""
import copy
import datetime as _dt
from pathlib import Path

from meta.governance import runtime
from meta.governance.schema_index import SchemaIndex
from meta.tools import ptom_gate

_ROOT = Path(__file__).resolve().parents[3]


def _cfg():
    return runtime.load_yaml_file(_ROOT / 'meta' / 'config' / 'ptom_governance.yaml')


def _write_schema(root: Path, name: str, text: str) -> None:
    directory = root / 'meta' / 'schemas'
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(text, encoding='utf-8')


def test_oc01_missing_archetype_detected():
    cfg = _cfg()
    broken = copy.deepcopy(cfg)
    broken['objects'].pop('task', None)
    issues = ptom_gate._check_oc01(
        _ROOT, SchemaIndex(_ROOT), broken, _dt.date.today(), False)
    assert any(i.get('object') == 'task' and i.get('field') == 'archetype'
               for i in issues)


def test_oc02_exception_required_for_non_shared_pk(tmp_path):
    cfg = {
        'objects': {
            'foo_ext': {
                'archetype': 'execution_extension',
                'id_strategy': 'auto_int',
            },
        },
    }
    issues = ptom_gate._check_oc02(
        tmp_path, SchemaIndex(tmp_path), cfg, _dt.date.today(), False)
    assert any(i.get('object') == 'foo_ext' and i.get('severity') == 'WARN'
               for i in issues)


def test_oc03_unregistered_polymorphic_pair(tmp_path):
    _write_schema(tmp_path, 'foo_task.yaml', (
        'id: foo_task\n'
        'table_name: foo_tasks\n'
        'fields:\n'
        '  - id: foo_type\n'
        '    type: string\n'
        '  - id: foo_id\n'
        '    type: string\n'
    ))
    cfg = {
        'objects': {'foo_task': {'archetype': 'closure_document'}},
        'scope_patterns': ['^foo_task$'],
        'object_contract': {
            'reference_contract': {
                'known_pair_prefixes': ['doc_ref'],
                'unpaired_allowed': [],
            },
        },
    }
    issues = ptom_gate._check_oc03(
        tmp_path, SchemaIndex(tmp_path), cfg, _dt.date.today(), False)
    assert any(i.get('object') == 'foo_task' and i.get('field') == 'foo_type'
               for i in issues)


def test_oc04_missing_states_uses_baseline_key(tmp_path):
    _write_schema(tmp_path, 'case_action.yaml', (
        'id: case_action\n'
        'table_name: case_actions\n'
        'fields:\n'
        '  - id: status\n'
        '    type: string\n'
    ))
    cfg = {
        'object_contract': {
            'state_contract': {
                'required_objects': ['case_action'],
                'no_fsm': [],
                'definition_lifecycle': [],
                'field_overrides': {},
                'derived_fields': [],
            },
        },
    }
    issues = ptom_gate._check_oc04(
        tmp_path, SchemaIndex(tmp_path), cfg, _dt.date.today(), False)
    assert any(
        i.get('baseline_key') == 'OC-04|meta/schemas/case_action.yaml|case_action|missing-states'
        for i in issues
    )


def test_oc06_unknown_extension_profile_rejected():
    cfg = _cfg()
    broken = copy.deepcopy(cfg)
    broken['objects']['task']['extension_profile'] = '__missing__'
    issues = ptom_gate._check_oc06(
        _ROOT, SchemaIndex(_ROOT), broken, _dt.date.today(), False)
    assert any(i.get('object') == 'task' and i.get('field') == 'extension_profile'
               for i in issues)


def test_oc08_legacy_aux_requires_target():
    cfg = {
        'object_contract': {
            'legacy_aux_tasks': {
                'project_task': {'role': 'legacy_aux_task', 'owner': 'x'},
            },
        },
    }
    issues = ptom_gate._check_oc08(
        _ROOT, SchemaIndex(_ROOT), cfg, _dt.date.today(), False)
    assert any(i.get('object') == 'project_task' and i.get('field') == 'legacy_target'
               for i in issues)
