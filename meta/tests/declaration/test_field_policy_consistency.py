# -*- coding: utf-8 -*-
"""[DTBO-10 2026-12-25] 状态×字段策略交叉一致性门禁测试（含 mutant 反例）。"""

import json
from pathlib import Path

from meta.tools import domain_tx_bo_gate as gate

ROOT = Path(__file__).resolve().parents[3]

_DEMO_FIELDS = [
    {'id': 'id', 'name': 'ID', 'type': 'integer', 'db_column': 'id'},
    {'id': 'status', 'name': '状态', 'type': 'string', 'db_column': 'status'},
    {'id': 'code', 'name': '编号', 'type': 'string', 'db_column': 'code'},
    {'id': 'remark', 'name': '备注', 'type': 'string', 'db_column': 'remark'},
]

_DEMO_STATES = [
    {'code': 'draft', 'label': '草稿', 'category': 'initial', 'seq': 1},
    {'code': 'submitted', 'label': '已提交', 'category': 'normal', 'seq': 2},
    {'code': 'closed', 'label': '已关闭', 'category': 'terminal', 'seq': 3},
]


def _entry(target: str, expires: str = '2099-12-31') -> str:
    return ('{object: "%s", owner: platform-governance, reason: "test", '
            'expires_on: "%s", approved_by: platform-governance, '
            'decision_ref: TEST-REF}' % (target, expires))


def _write_fixture(root: Path, *, schema: dict, config_extra: str = '',
                   write_guard_source: str = '', extra_schemas: dict = None) -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / 'domain_tx_bo_governance.yaml').write_text(
        'version: 1\n'
        'state_machine:\n'
        '  legacy_edge_exemptions: []\n'
        '  legacy_rules_only_exemptions: []\n'
        + config_extra,
        encoding='utf-8')
    lines = ['version: 1']
    for index in range(1, 13):
        lines.append('DTBO-%02d: []' % index)
    (config_dir / 'domain_tx_bo_baselines.yaml').write_text(
        '\n'.join(lines) + '\n', encoding='utf-8')
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / ('%s.yaml' % schema['id'])).write_text(
        json.dumps(schema, ensure_ascii=False, indent=2), encoding='utf-8')
    for name, extra in (extra_schemas or {}).items():
        (schema_dir / ('%s.yaml' % name)).write_text(
            json.dumps(extra, ensure_ascii=False, indent=2), encoding='utf-8')
    if write_guard_source:
        path = root / 'meta' / 'core' / 'field_write_guard.py'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(write_guard_source, encoding='utf-8')


def _demo_schema(**extra) -> dict:
    schema = {
        'id': 'demo_field_policy_object',
        'name': 'Demo Field Policy Object',
        'table_name': 'demo_field_policy_objects',
        'fields': _DEMO_FIELDS,
        'states': _DEMO_STATES,
        'transitions': [
            {'action': 'submit', 'from': ['draft'], 'to': 'submitted'},
            {'action': 'close', 'from': ['submitted'], 'to': 'closed'},
        ],
    }
    schema.update(extra)
    return schema


def _report(root: Path, strict: bool = False):
    return gate.run_gate(root, checks=['DTBO-10'], strict=strict, base='')


def test_repository_dtbo10_is_consistent():
    report = gate.run_gate(ROOT, checks=['DTBO-10'], strict=True)
    assert report['ok'] is True, [
        item for item in report['issues']
        if item.get('severity') == 'ERROR'][:10]
    assert report['checks']['DTBO-10']['errors'] == 0


def test_receipt_conflict_fixture_passes_after_intent_fix():
    """mutant 反例：恢复 posted readonly 含 actual_arrival_date 必须 FAIL。"""
    receipt_path = ROOT / 'meta' / 'schemas' / 'receipt.yaml'
    raw = json.loads(json.dumps(
        __import__('meta.core.yaml_compat', fromlist=['safe_load']).safe_load(
            receipt_path.read_text(encoding='utf-8'))))
    # 正向：仓库口径无 readonly_vs_allowing 冲突
    report = gate.run_gate(ROOT, checks=['DTBO-10'], strict=True)
    conflicts = [
        item for item in report['issues']
        if item.get('kind') == 'readonly_vs_allowing']
    assert not conflicts
    # 反向 mutant：写回冲突字段并构造最小根必须报 readonly_vs_allowing
    posted = next(item for item in raw['field_policies']
                  if item['id'] == 'receipt_posted_readonly')
    posted['fields'].append('actual_arrival_date')

    with tempfile_dir() as root:
        _write_fixture(root, schema=raw)
        mutant = _report(root)
        assert mutant['ok'] is False
        kinds = {item.get('kind') for item in mutant['issues']
                 if item.get('reason') == 'field_policy_conflict'}
        assert 'readonly_vs_allowing' in kinds


def test_readonly_vs_allow_except_conflict_fails():
    schema = _demo_schema(
        field_policies=[{
            'id': 'demo_readonly', 'fields': ['code'],
            'when': {'state': ['submitted']}, 'effect': 'readonly',
        }],
        field_freezes=[{
            'id': 'demo_freeze', 'freeze_all_except': True,
            'except': ['status', 'code'],
            'when': {'state': ['submitted']}, 'effect': 'readonly',
            'rule': 'DEMO_LOCKED',
        }],
    )
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema)
        report = _report(root)
        assert report['ok'] is False
        hits = [item for item in report['issues']
                if item.get('reason') == 'field_policy_conflict'
                and item.get('kind') == 'readonly_vs_allowing']
        assert any(item.get('field') == 'code' for item in hits)


def test_restricted_set_mismatch_requires_override():
    schema = _demo_schema(
        state_field_policies={
            'submitted': {'readonly': ['code', 'remark']},
        },
        field_freezes=[{
            'id': 'demo_freeze', 'fields': ['code'],
            'when': {'state': ['submitted']}, 'effect': 'readonly',
            'rule': 'DEMO_LOCKED',
        }],
    )
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema)
        report = _report(root)
        assert report['ok'] is False
        mismatches = [item for item in report['issues']
                      if item.get('kind') == 'restricted_set_mismatch']
        assert any(item.get('field') == 'remark' for item in mismatches)
    with tempfile_dir() as root:
        override = (
            'field_policies:\n'
            '  overrides:\n'
            '    - {object: "demo_field_policy_object", field: "*", '
            'state: [submitted], allow: [field_freezes], '
            'reason: "test", owner: platform-governance, '
            'expires_on: "2099-12-31", approved_by: platform-governance, '
            'decision_ref: TEST-REF}\n')
        _write_fixture(root, schema=schema, config_extra=override)
        report = _report(root)
        assert report['ok'] is True, report['issues'][:5]
        warnings = [item for item in report['issues']
                    if item.get('severity') == 'WARN'
                    and item.get('kind') == 'restricted_set_mismatch']
        assert warnings and all(item.get('override_hit') for item in warnings)


def test_mapping_form_new_rejected_and_legacy_registration_allowed():
    mapping = {
        'code': {'editable': {'determination': [
            {'when': "'viewer' in user.roles", 'value': False}]}}
    }
    schema = _demo_schema(field_policies=mapping)
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema)
        report = _report(root)
        assert report['ok'] is False
        assert any(item.get('reason') == 'mapping_form_new'
                   for item in report['issues'])
    with tempfile_dir() as root:
        legacy = ('field_policies:\n'
                  '  legacy_mapping_objects:\n'
                  '    - %s\n' % _entry('demo_field_policy_object'))
        _write_fixture(root, schema=schema, config_extra=legacy)
        report = _report(root)
        assert report['ok'] is True, report['issues'][:5]


def test_unknown_state_rejected_and_parent_object_states_allowed():
    bad = _demo_schema(field_policies=[{
        'id': 'demo_bad_state', 'fields': ['code'],
        'when': {'state': ['ghost']}, 'effect': 'readonly',
    }])
    with tempfile_dir() as root:
        _write_fixture(root, schema=bad)
        report = _report(root)
        assert report['ok'] is False
        assert any(item.get('reason') == 'unknown_state'
                   for item in report['issues'])

    parent = _demo_schema(id='demo_parent')
    child = {
        'id': 'demo_child',
        'name': 'Demo Child',
        'table_name': 'demo_children',
        'parent_object': 'demo_parent',
        'fields': _DEMO_FIELDS,
        'field_freezes': [{
            'id': 'demo_child_freeze', 'fields': ['code'],
            'when': {'state': ['submitted']}, 'effect': 'readonly',
            'rule': 'DEMO_CHILD_LOCKED',
        }],
    }
    with tempfile_dir() as root:
        _write_fixture(root, schema=child,
                       extra_schemas={'demo_parent': parent})
        report = _report(root)
        assert report['ok'] is True, report['issues'][:5]


def test_write_guard_private_evaluator_rejected():
    schema = _demo_schema()
    private_source = (
        'from meta.core.declaration_loader import load_declaration\n'
        'def _state_matches(when, state):\n'
        '    return True\n'
        'def readonly_fields(object_type, state=None, *, include_snapshots=True):\n'
        '    doc = load_declaration(object_type) or {}\n'
        '    return set(doc.get("field_policies") or [])\n')
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema, write_guard_source=private_source)
        report = _report(root)
        assert report['ok'] is False
        reasons = {item.get('reason') for item in report['issues']}
        assert 'write_guard_private_evaluator' in reasons
    no_delegation = (
        'from meta.core.declaration_loader import load_declaration\n'
        'def readonly_fields(object_type, state=None, *, include_snapshots=True):\n'
        '    return set()\n')
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema, write_guard_source=no_delegation)
        report = _report(root)
        assert any(item.get('reason') == 'write_guard_private_evaluator'
                   for item in report['issues'])


def test_override_config_requires_approval_fields():
    schema = _demo_schema(
        state_field_policies={'submitted': {'readonly': ['code', 'remark']}},
        field_freezes=[{
            'id': 'demo_freeze', 'fields': ['code'],
            'when': {'state': ['submitted']}, 'effect': 'readonly',
            'rule': 'DEMO_LOCKED',
        }],
    )
    broken = (
        'field_policies:\n'
        '  overrides:\n'
        '    - {object: "demo_field_policy_object", field: "*", '
        'state: [submitted], allow: [field_freezes], reason: "test", '
        'owner: platform-governance, expires_on: "2099-12-31", '
        'approved_by: pending-human-review, decision_ref: TEST-REF}\n')
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema, config_extra=broken)
        report = _report(root)
        assert report['ok'] is False
        issues = [item for item in report['issues']
                  if item.get('rule_id') == 'DTBO-CONFIG']
        assert issues and issues[0].get('config_fatal') is True


def test_cli_exit_2_for_config_errors(capsys):
    """[DTBO §12.2 补遗] 未知顶层键 / 缺审批字段属于配置错误 → CLI exit 2。"""
    schema = _demo_schema()
    with tempfile_dir() as root:
        _write_fixture(root, schema=schema,
                       config_extra='bogus_section: {}\n')
        assert gate.main(['--root', str(root), '--check', 'DTBO-10']) == 2
        capsys.readouterr()
    with tempfile_dir() as root:
        broken = (
            'field_policies:\n'
            '  overrides:\n'
            '    - {object: "demo_field_policy_object", field: "*", '
            'state: [submitted], allow: [field_freezes], reason: "test", '
            'owner: platform-governance, expires_on: "2099-12-31", '
            'approved_by: pending-human-review, decision_ref: TEST-REF}\n')
        _write_fixture(root, schema=schema, config_extra=broken)
        assert gate.main(['--root', str(root), '--check', 'DTBO-10']) == 2
        capsys.readouterr()


def test_state_field_matrix_validates_field_freezes_declaration():
    """[DTBO-10 补遗] 列表形态校验覆盖 field_freezes（非法 effect 进 errors）。"""
    from meta.tools import gen_state_field_matrix as matrix_tool

    errors = []
    matrix_tool._state_policies_from_model(
        {'id': 'demo', 'fields': [{'id': 'code'}],
         'field_freezes': [{'id': 'bad_freeze', 'fields': ['code'],
                            'when': {'state': ['posted']},
                            'effect': 'no_such_effect'}]},
        'demo', 'demo.yaml', errors)
    assert errors and 'effect' in errors[0]['error']


class tempfile_dir:
    """轻量临时目录上下文（避免测试文件顶部引入额外依赖）。"""

    def __enter__(self):
        import tempfile
        self._ctx = tempfile.TemporaryDirectory()
        return Path(self._ctx.name)

    def __exit__(self, *exc):
        self._ctx.cleanup()
        return False
