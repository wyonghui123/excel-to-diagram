# -*- coding: utf-8 -*-
"""身份契约 W0–W4 测试：A1–A5 防漂移 + 审视/门禁 golden + loader fail-closed + grep 门禁。"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
import yaml

from meta.core import declaration_consumers
from meta.core import identity_contract as contract
from meta.core import identity_meta_model as model
from meta.core.declaration_schema import KNOWN_KEYS
from meta.tools.identity_contract import run_gate, run_review

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]

#: W2 grep 门禁：schema 声明 raw 读取模式（仅 identity_contract 可豁免）
RAW_DECLARATION_PATTERNS = (
    re.compile(r"semantics\s*\.get\(\s*['\"]business_key['\"]"),
    re.compile(r"semantics\s*\[\s*['\"]business_key['\"]\s*\]"),
    re.compile(r"get\(\s*['\"]semantics['\"]\s*\)[^\n]*business_key"),
    re.compile(r"\bsem\s*\.get\(\s*['\"]business_key['\"]"),
    re.compile(
        r"\(doc\.get\(\s*['\"]semantics['\"]\s*\)\s*or\s*\{\}\)\s*\.get\(\s*['\"]business_key['\"]"),
)
RAW_GATE_ALLOWLIST = frozenset({'meta/core/identity_contract.py'})


# ── A1–A5 防漂移 ─────────────────────────────────────────────────────────────

def test_a1_descriptor_paths_registered():
    known_paths = declaration_consumers.known_key_paths()
    bo_keys = KNOWN_KEYS['bo']
    for name, path in model.PATHS.items():
        assert path[0] in bo_keys, (name, path)
        assert ('bo.' + path[0]) in known_paths, (name, path)
        if len(path) >= 2 and path[0] in KNOWN_KEYS:
            nested = '{0}.{1}'.format(path[0], path[1])
            assert path[1] in KNOWN_KEYS[path[0]] or nested in declaration_consumers.CONSUMERS, (
                name, path)
    assert 'meta.core.identity_contract' in model.CONSUMERS


def test_a2_policy_tokens_registered_and_bound():
    policy = contract.load_policy(ROOT)
    tokens = set(model.EVIDENCE_TOKENS)
    gate = policy['gate']
    for key in ('error_tokens', 'warn_tokens'):
        assert set(gate[key]) <= tokens, key
    for waiver in policy['review']['waivers']:
        assert waiver['token'] in tokens
    assert set(model.TOKEN_EVALUATORS) == tokens
    assert all(callable(fn) for fn in model.TOKEN_EVALUATORS.values())


def test_a2_policy_unknown_version_or_token_fail_closed():
    base = contract.load_policy(ROOT)
    bad_version = dict(base)
    bad_version['version'] = 999
    with pytest.raises(contract.IdentityPolicyError):
        contract.validate_policy(bad_version)
    bad_token = dict(base)
    bad_token['gate'] = dict(base['gate'])
    bad_token['gate']['error_tokens'] = ['identity.not_registered']
    with pytest.raises(contract.IdentityPolicyError):
        contract.validate_policy(bad_token)


def test_a3_descriptor_is_pure_metadata():
    src = (ROOT / 'meta' / 'core' / 'identity_meta_model.py').read_text(encoding='utf-8')
    tree = ast.parse(src)
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split('.')[0])
    assert imported <= {'__future__', 'typing'}, imported
    for forbidden in ('open(', 'read_text', 'safe_load', 'load_policy',
                      'iter_schema_documents'):
        assert forbidden not in src, forbidden
    # token 字面量只能出现在 EVIDENCE_TOKENS 声明（禁止按 token 名写分支）
    assert len(re.findall(r"['\"]identity\.[a-z_]+['\"]", src)) == len(model.EVIDENCE_TOKENS)


def test_a4_review_tool_does_not_read_schema_yaml_directly():
    src = (ROOT / 'meta' / 'tools' / 'identity_contract.py').read_text(encoding='utf-8')
    for forbidden in ('safe_load', 'read_text', 'import yaml', 'yaml_compat',
                      'iter_schema_documents', 'open('):
        assert forbidden not in src, forbidden


def test_a5_policy_version_single_source():
    payload = yaml.safe_load((ROOT / model.POLICY_PATH).read_text(encoding='utf-8'))
    assert payload['version'] == 1
    assert model.SUPPORTED_POLICY_VERSIONS == frozenset({payload['version']})


# ── 仓库实况审视 / 门禁 ──────────────────────────────────────────────────────

@pytest.fixture(scope='module')
def repo_review():
    return run_review(ROOT)


def test_real_repo_review_baseline_numbers(repo_review):
    """[W6 收敛 2026-12-24] field-only / 镜像清零后的仓库实况审视基线。"""
    assert repo_review['policy_version'] == 1
    decl = repo_review['summary']['declarations']
    assert decl['tenant_non_view_tables'] == 546
    assert decl['canonical_declared'] == 277
    assert decl['top_only'] == 235
    assert decl['legacy_mirror'] == 0
    assert decl['field_only'] == 0
    assert decl['alt_only'] == 2
    assert decl['conflict_only'] == 0
    assert decl['no_declaration'] == 267
    assert repo_review['summary']['consistency']['gap'] == 0
    assert repo_review['baseline']['present'] is True
    assert repo_review['baseline']['issues'] == []
    assert repo_review['ratchet_issues'] == []
    assert repo_review['summary']['statuses'].get('waived', 0) == 0


def test_real_repo_gate_ok():
    result = run_gate(ROOT)
    assert result['ok'] is True, result.get('errors')
    bm6 = result['bm6']
    assert bm6['N2_identity_coverage']['consistency_gap'] == 0
    assert bm6['N3_legacy_convergence']['field_only_remaining'] == 0
    assert bm6['N3_legacy_convergence']['legacy_mirror_remaining'] == 0


def test_real_repo_legacy_baseline_has_required_metadata():
    baseline, issues = contract.load_legacy_baseline(ROOT)
    assert issues == []
    raw = baseline['raw']
    for key in ('owner', 'approved_by', 'decision_ref', 'expires_on'):
        assert isinstance(raw.get(key), str) and raw[key].strip()
    assert baseline['sections']['field_only'] == []
    assert baseline['sections']['legacy_mirror'] == []


def test_w5_rule_hit_log_identity_aligned(repo_review):
    obj = next(item for item in repo_review['objects']
               if item['object'] == 'rule_hit_log')
    assert obj['declarations']['canonical'] == ['trace_key', 'rule_id', 'rule_version']
    ddl = next(c for c in obj['checks'] if c['token'] == 'identity.ddl_backing')
    assert ddl['status'] == 'pass' and ddl.get('exact') is True


def test_w5_mdl06_exceptions_have_resolved_identity_groups(repo_review):
    from meta.masterdata.lint_rules.declarations import MDL06_EXCEPTIONS

    by_table = {item['table']: item for item in repo_review['objects']}
    for table in MDL06_EXCEPTIONS:
        obj = by_table[table]
        assert obj['declarations']['canonical'], table
        assert any(group['source'] == 'business_key'
                   for group in obj['resolver_unique_groups']), table


def test_w5_waived_objects_visible_in_review(repo_review):
    """[W6] 原 W5 两张多独立唯一键豁免对象已拆 canonical/alt，waiver 清零。"""
    by_table = {item['table']: item for item in repo_review['objects']}
    patterns = by_table['attendance_shift_patterns']
    assert patterns['declarations']['canonical'] == ['group_id', 'code']
    assert any(alt.get('fields') == ['anchor_date']
               for alt in patterns['declarations']['alternative_keys'])
    assert _check_entry(patterns, 'identity.field_legacy')['status'] == 'not_applicable'
    assert patterns['status'] == 'pass'

    payroll = by_table['payroll_result_batches']
    assert payroll['declarations']['canonical'] == ['code']
    assert any(alt.get('fields') == ['source_system', 'source_batch_no']
               for alt in payroll['declarations']['alternative_keys'])
    assert _check_entry(payroll, 'identity.field_legacy')['status'] == 'not_applicable'
    assert payroll['status'] == 'pass'
    assert repo_review['summary']['statuses'].get('waived', 0) == 0


def test_w6_no_field_level_business_key_markers_left():
    """[W6] 单一事实：所有 schema 文档字段级 business_key 镜像清零（含视图/平台表）。"""
    for _rel, doc in contract.iter_schema_documents(ROOT):
        assert contract.legacy_field_business_key(doc) == (), _rel


def test_legacy_baseline_meta_validation_blocks_gate(tmp_path):
    schemas = {'pass_canonical.yaml': _schema(
        'pass_canonical', 'pass_canonical',
        semantics={'business_key': ['code']})}
    _write_fixture(tmp_path, schemas, _DDL_GOLDEN)
    baseline_path = tmp_path / 'meta' / 'schemas' / '.identity_legacy_baseline.json'
    payload = json.loads(baseline_path.read_text(encoding='utf-8'))
    payload.pop('owner')
    payload['expires_on'] = '2000-01-01'
    baseline_path.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    _, issues = contract.load_legacy_baseline(tmp_path)
    messages = ' '.join(issue.message for issue in issues)
    assert 'owner' in messages
    assert '已过期' in messages
    result = run_gate(tmp_path)
    assert result['ok'] is False
    assert any(err.get('kind') == 'baseline_meta' for err in result['errors'])


# ── golden fixture：审视投影 / 门禁 ──────────────────────────────────────────

def _write_fixture(root: Path, schemas: dict, ddl: str, *,
                   field_only=None, legacy_mirror=None):
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    for name, data in schemas.items():
        (schema_dir / name).write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
    (schema_dir / 'generated_schema.sql').write_text(ddl, encoding='utf-8')
    payload = {
        'version': 1,
        'owner': 'test',
        'approved_by': 'test',
        'decision_ref': 'fixture',
        'expires_on': '2099-12-31',
        'sections': {
            'field_only': list(field_only or []),
            'legacy_mirror': list(legacy_mirror or []),
        },
    }
    (schema_dir / '.identity_legacy_baseline.json').write_text(
        json.dumps(payload, ensure_ascii=False), encoding='utf-8')


def _schema(oid: str, table: str, *, semantics=None, fields=None,
            category='auxiliary', extra=None, tenancy_kind='tenant') -> dict:
    data = {
        'id': oid,
        'table_name': table,
        'tenancy': tenancy_kind,
        'fields': fields or [
            {'id': 'id', 'db_column': 'id', 'type': 'integer'},
            {'id': 'code', 'db_column': 'code', 'type': 'string'},
        ],
    }
    if semantics is not None:
        data['semantics'] = semantics
    if category:
        data.setdefault('semantics', {})['category'] = category
    if extra:
        data.update(extra)
    return data


_DDL_GOLDEN = (
    'CREATE TABLE IF NOT EXISTS pass_canonical (\n'
    '  id INTEGER PRIMARY KEY,\n'
    '  tenant_id INTEGER NOT NULL,\n'
    '  code TEXT\n'
    ');\n'
    'CREATE UNIQUE INDEX uq_pass_code ON pass_canonical(tenant_id, code);\n'
)


@pytest.fixture()
def golden_root(tmp_path):
    schemas = {
        'pass_canonical.yaml': _schema(
            'pass_canonical', 'pass_canonical',
            semantics={'business_key': ['code']}),
        'mirror.yaml': _schema(
            'mirror', 'mirror', semantics={'business_key': ['code']},
            fields=[
                {'id': 'id', 'db_column': 'id', 'type': 'integer'},
                {'id': 'code', 'db_column': 'code', 'type': 'string',
                 'semantics': {'business_key': True}},
            ]),
        'field_only.yaml': _schema(
            'field_only', 'field_only',
            fields=[{'id': 'code', 'db_column': 'code', 'type': 'string',
                     'semantics': {'business_key': True}}]),
        'alt_only.yaml': _schema(
            'alt_only', 'alt_only',
            fields=[{'id': 'barcode', 'db_column': 'barcode', 'type': 'string'}],
            extra={'alternative_keys': [{'id': 'barcode_key', 'fields': ['barcode']}]}),
        'conflict_only.yaml': _schema(
            'conflict_only', 'conflict_only',
            extra={'import_export': {'conflict_key': 'code'}}),
        'bad_shape.yaml': _schema(
            'bad_shape', 'bad_shape', semantics={'business_key': True}),
        'view_table.yaml': _schema(
            'view_table', 'v_view_table', semantics={'business_key': ['code']},
            extra={'object_type': 'view'}),
    }
    _write_fixture(
        tmp_path, schemas, _DDL_GOLDEN,
        field_only=['meta/schemas/field_only.yaml'],
        legacy_mirror=['meta/schemas/mirror.yaml'])
    return tmp_path


def _checks_by_object(review):
    return {item['object']: item for item in review['objects']}


def _check_status(item, token):
    return next(c['status'] for c in item['checks'] if c['token'] == token)


def _check_entry(item, token):
    return next(c for c in item['checks'] if c['token'] == token)


def test_golden_review_projection(golden_root):
    review = run_review(golden_root)
    objects = _checks_by_object(review)
    assert review['ratchet_issues'] == []

    pass_obj = objects['pass_canonical']
    assert pass_obj['status'] == 'pass'
    assert _check_status(pass_obj, 'identity.canonical_shape') == 'pass'
    assert _check_status(pass_obj, 'identity.consistency') == 'pass'
    ddl = _check_entry(pass_obj, 'identity.ddl_backing')
    assert ddl['status'] == 'pass' and ddl.get('exact') is True
    assert pass_obj['resolver_unique_groups'][0]['source'] == 'business_key'

    mirror = objects['mirror']
    assert mirror['status'] == 'pass'
    mirror_check = _check_entry(mirror, 'identity.legacy_mirror')
    assert mirror_check['status'] == 'gap' and mirror_check.get('registered') is True
    assert _check_status(mirror, 'identity.field_legacy') == 'not_applicable'

    field_only = objects['field_only']
    assert field_only['status'] == 'pass'
    assert _check_status(field_only, 'identity.field_legacy') == 'gap'
    assert _check_status(field_only, 'identity.ddl_backing') == 'not_applicable'

    alt_only = objects['alt_only']
    assert alt_only['status'] == 'pass'
    assert _check_status(alt_only, 'identity.alt_keys') == 'pass'
    assert _check_status(alt_only, 'identity.canonical_shape') == 'not_applicable'

    conflict_only = objects['conflict_only']
    assert conflict_only['status'] == 'gap'
    assert _check_status(conflict_only, 'identity.consistency') == 'gap'
    assert _check_status(conflict_only, 'identity.conflict_excluded') == 'pass'

    bad_shape = objects['bad_shape']
    assert bad_shape['status'] == 'gap'
    assert _check_status(bad_shape, 'identity.canonical_shape') == 'gap'
    assert _check_status(bad_shape, 'identity.consistency') == 'gap'

    view = objects['view_table']
    assert view['status'] == 'not_applicable'
    assert _check_status(view, 'identity.ddl_backing') == 'not_applicable'

    decl = review['summary']['declarations']
    assert decl['tenant_non_view_tables'] == 6
    assert decl['top_only'] == 1
    assert decl['legacy_mirror'] == 1
    assert decl['field_only'] == 1
    assert decl['alt_only'] == 1
    assert decl['conflict_only'] == 1
    assert review['summary']['consistency']['gap'] == 2
    # 每个对象都带证据 token（BM-6 可引用）
    assert all(item['evidence_tokens'] for item in review['objects']
               if item['status'] != 'not_applicable')
    assert set(review['bm6']['tokens']) == set(model.EVIDENCE_TOKENS)


def test_m0_shared_document_review_keeps_shared_without_drift(tmp_path):
    """[tenant-bo M0] shared 文档 review 保留原始 shared 值，且 tenancy 无漂移。"""
    schemas = {
        'shared_cfg.yaml': _schema(
            'shared_cfg', 'shared_cfg_widgets', tenancy_kind='shared',
            semantics={'business_key': ['code']},
            extra={'tenancy_reason': '平台共享配置，无租户维度'}),
    }
    _write_fixture(tmp_path, schemas, _DDL_GOLDEN)
    review = run_review(tmp_path)
    obj = _checks_by_object(review)['shared_cfg']
    assert obj['tenancy'] == 'shared'
    assert obj['status'] == 'pass'
    tenancy_check = _check_entry(obj, 'identity.tenancy')
    assert tenancy_check['status'] == 'pass'
    assert 'tenancy=shared' in tenancy_check['detail']
    assert _check_status(obj, 'identity.consistency') == 'pass'
    assert review['summary']['consistency']['gap'] == 0


def test_golden_gate_detects_identity_gaps(golden_root):
    result = run_gate(golden_root)
    assert result['ok'] is False
    failed = {(err.get('object'), err.get('token')) for err in result['errors']
              if err.get('kind') == 'identity_gap'}
    assert ('bad_shape', 'identity.canonical_shape') in failed
    assert ('bad_shape', 'identity.consistency') in failed
    assert ('conflict_only', 'identity.consistency') in failed


def test_gate_ok_and_legacy_ratchet_blocks_new_field_only(tmp_path):
    schemas = {
        'pass_canonical.yaml': _schema(
            'pass_canonical', 'pass_canonical',
            semantics={'business_key': ['code']}),
    }
    _write_fixture(tmp_path, schemas, _DDL_GOLDEN)
    ok = run_gate(tmp_path)
    assert ok['ok'] is True, ok.get('errors')

    field_only_schema = _schema(
        'new_legacy', 'new_legacy',
        fields=[{'id': 'code', 'db_column': 'code', 'type': 'string',
                 'semantics': {'business_key': True}}])
    (tmp_path / 'meta' / 'schemas' / 'new_legacy.yaml').write_text(
        yaml.safe_dump(field_only_schema, allow_unicode=True, sort_keys=False),
        encoding='utf-8')
    blocked = run_gate(tmp_path)
    assert blocked['ok'] is False
    assert any(err.get('kind') == 'legacy_ratchet' for err in blocked['errors'])


# ── W1 loader fail-closed（4 类非法 × 全 tenancy）────────────────────────────

@pytest.mark.parametrize('tenancy', ['tenant', 'platform', 'shared', 'exempt'])
@pytest.mark.parametrize('case', ['bool', 'missing-field', 'virtual-field', 'tenant-id'])
def test_w1_loader_rejects_illegal_canonical_declaration(tmp_path, tenancy, case):
    from meta.core.identity_contract import IdentityDeclarationError
    from meta.core.yaml_loader import load_yaml_file

    semantics = {'business_key': ['code']}
    fields = [{'id': 'code', 'name': 'code', 'type': 'string', 'db_column': 'code'}]
    if case == 'bool':
        semantics = {'business_key': True}
    elif case == 'missing-field':
        semantics = {'business_key': ['nope']}
    elif case == 'virtual-field':
        semantics = {'business_key': ['shadow']}
        fields = [{'id': 'shadow', 'name': 'shadow', 'type': 'string',
                   'db_column': 'shadow', 'storage': 'virtual'}]
    elif case == 'tenant-id':
        semantics = {'business_key': ['tenant_id', 'code']}
        fields = [
            {'id': 'tenant_id', 'name': 'tenant_id', 'type': 'integer',
             'db_column': 'tenant_id'},
            {'id': 'code', 'name': 'code', 'type': 'string', 'db_column': 'code'},
        ]
    data = {
        'id': 'demo_decl', 'table_name': 'demo_decl', 'tenancy': tenancy,
        'semantics': semantics, 'fields': fields,
    }
    path = tmp_path / 'demo_decl.yaml'
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding='utf-8')
    with pytest.raises(IdentityDeclarationError):
        load_yaml_file(str(path))


def test_w1_loader_accepts_valid_canonical_and_accessor_reads_it(tmp_path):
    from meta.core.yaml_loader import load_yaml_file

    data = {
        'id': 'demo_decl_ok', 'table_name': 'demo_decl_ok', 'tenancy': 'tenant',
        'semantics': {'business_key': ['code']},
        'fields': [
            {'id': 'id', 'name': 'id', 'type': 'integer', 'db_column': 'id'},
            {'id': 'code', 'name': 'code', 'type': 'string', 'db_column': 'code'},
        ],
    }
    path = tmp_path / 'demo_decl_ok.yaml'
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False),
                    encoding='utf-8')
    obj = load_yaml_file(str(path))
    assert obj is not None
    assert contract.canonical_business_key(obj) == ('code',)


# ── W2 grep 门禁：raw schema declaration 读取 ────────────────────────────────

def _scan_raw_declaration_reads() -> list:
    hits = []
    for path in (ROOT / 'meta').rglob('*.py'):
        rel = path.relative_to(ROOT).as_posix()
        if rel.startswith('meta/tests/') or '/tests/' in rel:
            continue
        if rel in RAW_GATE_ALLOWLIST:
            continue
        text = path.read_text(encoding='utf-8')
        for lineno, line in enumerate(text.splitlines(), 1):
            if any(pattern.search(line) for pattern in RAW_DECLARATION_PATTERNS):
                hits.append((rel, lineno, line.strip()))
    return hits


def test_w2_gate_detector_is_effective():
    samples = [
        "semantics.get('business_key')",
        'semantics["business_key"]',
        "(doc.get('semantics') or {}).get('business_key')",
        "sem.get('business_key')",
    ]
    for sample in samples:
        assert any(p.search(sample) for p in RAW_DECLARATION_PATTERNS), sample


def test_w2_no_raw_schema_business_key_readers_outside_contract():
    hits = _scan_raw_declaration_reads()
    assert hits == [], hits
