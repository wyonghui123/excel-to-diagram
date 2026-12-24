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
    assert 'waivers' not in policy['review']
    exceptions_cfg = policy['review']['exceptions']
    assert exceptions_cfg['file'] == 'meta/config/identity_exceptions.yaml'
    assert set(exceptions_cfg['required_meta']) == {
        'reason', 'owner', 'decision_ref', 'expires_on'}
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
    assert payload['version'] == 2
    assert model.SUPPORTED_POLICY_VERSIONS == frozenset({payload['version']})


# ── 仓库实况审视 / 门禁 ──────────────────────────────────────────────────────

@pytest.fixture(scope='module')
def repo_review():
    return run_review(ROOT)


def test_real_repo_review_baseline_numbers(repo_review):
    """[W6 收敛 + tenant-bo M1] 仓库实况审视基线（租户口径不变 + 非租户 N4）。"""
    assert repo_review['policy_version'] == 2
    decl = repo_review['summary']['declarations']
    assert decl['tenant_non_view_tables'] == 546
    assert decl['canonical_declared'] == 271
    assert decl['top_only'] == 256
    assert decl['legacy_mirror'] == 0
    assert decl['field_only'] == 0
    assert decl['alt_only'] == 7
    assert decl['conflict_only'] == 0
    assert decl['no_declaration'] == 267
    assert repo_review['summary']['consistency']['gap'] == 0
    assert repo_review['baseline']['present'] is True
    assert repo_review['baseline']['issues'] == []
    assert repo_review['ratchet_issues'] == []
    assert repo_review['non_tenant_ratchet_issues'] == []
    exceptions = repo_review['summary']['exceptions']
    assert exceptions['issues'] == 0
    assert exceptions['active'] == 0
    assert repo_review['summary']['statuses'].get('waived', 0) == 0


def test_real_repo_gate_ok():
    result = run_gate(ROOT)
    assert result['ok'] is True, result.get('errors')
    bm6 = result['bm6']
    assert bm6['N2_identity_coverage']['consistency_gap'] == 0
    assert bm6['N3_legacy_convergence']['field_only_remaining'] == 0
    assert bm6['N3_legacy_convergence']['legacy_mirror_remaining'] == 0
    n4 = bm6['N4_platform_identity']
    assert n4['non_view_tables_reviewed'] == 601
    assert n4['view_aliases_reviewed'] == 3
    assert n4['view_alias_without_base'] == 0
    assert n4['view_alias_baseline'] == 0
    assert n4['no_declaration']['count'] == 0
    assert n4['no_declaration']['total_without_identity'] == 0
    assert n4['no_declaration']['waived_by_exception'] == 0
    assert n4['no_declaration']['baseline'] == 0
    assert n4['consistency_gap'] == 0
    assert n4['ddl_backing_gap'] == 0
    assert len(n4['active_exceptions']) == 0
    assert n4['exception_issues'] == 0
    assert n4['by_tenancy']['tenant']['non_view_tables'] == 546
    assert n4['by_tenancy']['platform']['non_view_tables'] == 25
    assert n4['by_tenancy']['exempt']['non_view_tables'] == 29
    assert n4['by_tenancy']['shared']['non_view_tables'] == 1
    assert n4['meta_config_not_applicable'] == 2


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
    assert repo_review['summary']['exceptions']['active'] == 0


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
    'CREATE TABLE IF NOT EXISTS mirror (\n'
    '  id INTEGER PRIMARY KEY,\n'
    '  tenant_id INTEGER NOT NULL,\n'
    '  code TEXT\n'
    ');\n'
    'CREATE UNIQUE INDEX uq_mirror_code ON mirror(tenant_id, code);\n'
    'CREATE TABLE IF NOT EXISTS shared_cfg_widgets (\n'
    '  id INTEGER PRIMARY KEY,\n'
    '  code TEXT\n'
    ');\n'
    'CREATE UNIQUE INDEX uq_shared_cfg_code ON shared_cfg_widgets(code);\n'
    'CREATE TABLE IF NOT EXISTS alt_only (\n'
    '  id INTEGER PRIMARY KEY,\n'
    '  tenant_id INTEGER NOT NULL,\n'
    '  barcode TEXT\n'
    ');\n'
    'CREATE UNIQUE INDEX uq_alt_only_barcode ON alt_only(tenant_id, barcode);\n'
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


# ── M1：非租户 identity contract 审视/门禁 fixture 用例 ──────────────────────

def _write_exceptions(root: Path, entries: list) -> None:
    config_dir = root / 'meta' / 'config'
    config_dir.mkdir(parents=True, exist_ok=True)
    payload = {'version': 1, 'exceptions': list(entries)}
    (config_dir / 'identity_exceptions.yaml').write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding='utf-8')


def _exc_entry(**overrides):
    entry = {
        'rule': 'identity.ddl_backing',
        'tenancy': 'platform',
        'object': 'perm_gap',
        'reason': 'fixture exception',
        'owner': 'test',
        'decision_ref': 'fixture',
        'expires_on': '2099-12-31',
    }
    entry.update(overrides)
    return entry


def _m1_schema(oid: str, table: str, tenancy: str, canonical=None, **extra):
    data = _schema(
        oid, table, tenancy_kind=tenancy,
        semantics={'business_key': list(canonical)} if canonical else None,
        extra={'tenancy_reason': 'fixture ' + tenancy})
    data.update(extra or {})
    return data


def _create_table_sql(table: str, body: str) -> str:
    return 'CREATE TABLE IF NOT EXISTS {0} (\n  {1}\n);\n'.format(table, body)


def test_m1_platform_gap_fails_then_registered_exception_passes(tmp_path):
    schemas = {'perm_gap.yaml': _m1_schema('perm_gap', 'perm_gap', 'platform', ['code'])}
    ddl = _create_table_sql('perm_gap', 'id INTEGER PRIMARY KEY,\n  code TEXT')
    _write_fixture(tmp_path, schemas, ddl)
    failed = run_gate(tmp_path)
    assert failed['ok'] is False
    gap = [err for err in failed['errors']
           if err.get('kind') == 'identity_gap' and err.get('token') == 'identity.ddl_backing']
    assert gap and gap[0]['object'] == 'perm_gap'

    _write_exceptions(tmp_path, [_exc_entry()])
    passed = run_gate(tmp_path)
    assert passed['ok'] is True, passed.get('errors')
    review = run_review(tmp_path)
    obj = _checks_by_object(review)['perm_gap']
    assert obj['status'] == 'waived'
    check = _check_entry(obj, 'identity.ddl_backing')
    assert check['status'] == 'waived'
    assert '[waived:' in check['detail']
    assert review['summary']['exceptions']['active'] == 1


def test_m1_platform_superset_unregistered_fails(tmp_path):
    schemas = {'perm_super.yaml': _m1_schema('perm_super', 'perm_super', 'platform', ['code'])}
    ddl = _create_table_sql('perm_super', 'id INTEGER PRIMARY KEY,\n  version_id INTEGER,\n  code TEXT')
    ddl += 'CREATE UNIQUE INDEX uq_perm_super ON perm_super(version_id, code);\n'
    _write_fixture(tmp_path, schemas, ddl)
    result = run_gate(tmp_path)
    assert result['ok'] is False
    gap = [err for err in result['errors']
           if err.get('kind') == 'identity_gap' and err.get('token') == 'identity.ddl_backing']
    assert gap and 'exact' in gap[0]['message']


def test_m1_exempt_tenant_prefix_passes(tmp_path):
    schemas = {'ex_prefix.yaml': _m1_schema('ex_prefix', 'ex_prefix', 'exempt', ['code'])}
    ddl = _create_table_sql('ex_prefix', 'id INTEGER PRIMARY KEY,\n  tenant_id INTEGER,\n  code TEXT')
    ddl += 'CREATE UNIQUE INDEX uq_ex_prefix ON ex_prefix(tenant_id, code);\n'
    _write_fixture(tmp_path, schemas, ddl)
    result = run_gate(tmp_path)
    assert result['ok'] is True, result.get('errors')
    obj = _checks_by_object(run_review(tmp_path))['ex_prefix']
    check = _check_entry(obj, 'identity.ddl_backing')
    assert check['status'] == 'pass'
    assert check.get('tenant_scoped_unique') is True
    assert check.get('exact') is False


def test_m1_shared_uses_platform_strict_rule(tmp_path):
    schemas = {'sh_cfg.yaml': _m1_schema('sh_cfg', 'sh_cfg', 'shared', ['code'])}
    ddl = _create_table_sql('sh_cfg', 'id INTEGER PRIMARY KEY,\n  tenant_id INTEGER,\n  code TEXT')
    ddl += 'CREATE UNIQUE INDEX uq_sh_cfg ON sh_cfg(tenant_id, code);\n'
    _write_fixture(tmp_path, schemas, ddl)
    failed = run_gate(tmp_path)
    assert failed['ok'] is False

    exact_ddl = _create_table_sql('sh_cfg', 'id INTEGER PRIMARY KEY,\n  code TEXT')
    exact_ddl += 'CREATE UNIQUE INDEX uq_sh_cfg_exact ON sh_cfg(code);\n'
    (tmp_path / 'meta' / 'schemas' / 'generated_schema.sql').write_text(
        exact_ddl, encoding='utf-8')
    passed = run_gate(tmp_path)
    assert passed['ok'] is True, passed.get('errors')


@pytest.mark.parametrize('case,needle', [
    ('expired', '已过期'),
    ('missing_owner', 'owner'),
    ('missing_decision_ref', 'decision_ref'),
    ('unknown_object', '对象不存在'),
    ('already_pass', '无需豁免'),
    ('unknown_rule', '未知 rule'),
    ('unknown_tenancy', '未知 tenancy'),
])
def test_m1_exception_metadata_and_staleness_fail_closed(tmp_path, case, needle):
    schemas = {
        'pass_canonical.yaml': _schema(
            'pass_canonical', 'pass_canonical',
            semantics={'business_key': ['code']}),
        'perm_gap.yaml': _m1_schema('perm_gap', 'perm_gap', 'platform', ['code']),
    }
    ddl = _DDL_GOLDEN + _create_table_sql('perm_gap', 'id INTEGER PRIMARY KEY,\n  code TEXT')
    _write_fixture(tmp_path, schemas, ddl)

    entry = _exc_entry()
    if case == 'expired':
        entry['expires_on'] = '2000-01-01'
    elif case == 'missing_owner':
        entry.pop('owner')
    elif case == 'missing_decision_ref':
        entry.pop('decision_ref')
    elif case == 'unknown_object':
        entry['object'] = 'ghost_object'
    elif case == 'already_pass':
        entry['tenancy'] = 'tenant'
        entry['object'] = 'pass_canonical'
    elif case == 'unknown_rule':
        entry['rule'] = 'identity.not_registered'
    elif case == 'unknown_tenancy':
        entry['tenancy'] = 'bogus'
    _write_exceptions(tmp_path, [entry])

    result = run_gate(tmp_path)
    assert result['ok'] is False
    messages = ' '.join(err.get('message', '') for err in result['errors']
                        if err.get('kind') == 'exception_meta')
    assert needle in messages, result.get('errors')


def test_m1_b3_policy_contains_no_object_ids():
    """B3：对象级例外只能来自 identity_exceptions.yaml，policy 不写对象 id。"""
    policy_text = (ROOT / model.POLICY_PATH).read_text(encoding='utf-8')
    for object_id in ('reason_code', 'permission_resource', 'permission_bundle',
                      'stock_segment_stocking_policy'):
        assert object_id not in policy_text, object_id
    exceptions_path = contract.identity_exceptions_path(ROOT)
    assert exceptions_path.is_file()
    entries, issues = contract.load_identity_exceptions(ROOT)
    assert issues == []
    assert entries == []


def test_m1_view_base_binding_validation(tmp_path):
    base = _m1_schema('perm_base', 'perm_shared_table', 'platform', ['code'])
    view_ok = _m1_schema(
        'perm_view_ok', 'perm_shared_table', 'platform',
        is_view=True, base_object='perm_base')
    ddl = _create_table_sql('perm_shared_table', 'id INTEGER PRIMARY KEY,\n  code TEXT')
    ddl += 'CREATE UNIQUE INDEX uq_perm_shared_code ON perm_shared_table(code);\n'
    _write_fixture(tmp_path, {'perm_base.yaml': base, 'perm_view_ok.yaml': view_ok}, ddl)
    review = run_review(tmp_path)
    obj = _checks_by_object(review)['perm_view_ok']
    assert obj['status'] == 'not_applicable'
    assert _check_entry(obj, 'identity.tenancy')['status'] == 'pass'
    assert 'base_object=perm_base' in _check_entry(obj, 'identity.tenancy')['detail']
    assert review['bm6']['N4_platform_identity']['view_alias_without_base'] == 0

    view_bad = dict(view_ok)
    view_bad['id'] = 'perm_view_bad'
    view_bad['base_object'] = 'ghost_base'
    (tmp_path / 'meta' / 'schemas' / 'perm_view_bad.yaml').write_text(
        yaml.safe_dump(view_bad, allow_unicode=True, sort_keys=False), encoding='utf-8')
    review_bad = run_review(tmp_path)
    bad = _checks_by_object(review_bad)['perm_view_bad']
    assert _check_entry(bad, 'identity.tenancy')['status'] == 'gap'
    assert '不存在' in _check_entry(bad, 'identity.tenancy')['detail']
    assert review_bad['bm6']['N4_platform_identity']['view_alias_without_base'] == 1


# ── M2：平台/豁免身份声明补齐 + 元数据扩展（base_object / predicate）─────────

def test_m2_superset_canonical_aligned_and_m1_exceptions_removed(repo_review):
    expected = {
        'business_object': ['version_id', 'code'],
        'domain': ['version_id', 'code'],
        'service_module': ['version_id', 'code'],
        'sub_domain': ['version_id', 'code'],
        'reason_code': ['scope', 'code'],
    }
    by_obj = _checks_by_object(repo_review)
    exceptions, issues = contract.load_identity_exceptions(ROOT)
    assert issues == []
    registered = {entry['object'] for entry in exceptions}
    for oid, canonical in expected.items():
        obj = by_obj[oid]
        assert obj['declarations']['canonical'] == canonical, oid
        assert obj['status'] == 'pass', oid
        assert oid not in registered, oid
        check = _check_entry(obj, 'identity.ddl_backing')
        assert check['status'] == 'pass' and check.get('exact') is True, (oid, check)


def test_m2_no_declaration_zero_and_no_identity_exceptions(repo_review):
    """[residue 2026-12-24] 非租户无自然键对象已收敛为声明式 identity_binding / canonical。"""
    n4 = repo_review['bm6']['N4_platform_identity']
    assert n4['no_declaration']['count'] == 0
    assert n4['no_declaration']['total_without_identity'] == 0
    assert n4['no_declaration']['baseline'] == 0
    assert n4['no_declaration']['waived_objects'] == []
    by_obj = _checks_by_object(repo_review)
    rule = by_obj['permission_rule']
    assert rule['status'] == 'pass'
    assert rule['declarations']['identity_binding'] == 'none'
    assert _check_entry(rule, 'identity.ddl_backing')['status'] == 'not_applicable'
    test_table = by_obj['test_table']
    assert test_table['status'] == 'pass'
    assert _check_entry(test_table, 'identity.canonical_declared')['status'] == 'not_applicable'
    for oid, canonical in {
        'permission_set_data_permission': ['permission_set_id', 'resource_type', 'resource_id'],
        'permission_set_dimension_scope': ['permission_set_id', 'dimension_code'],
    }.items():
        obj = by_obj[oid]
        assert obj['declarations']['canonical'] == canonical, oid
        assert obj['status'] == 'pass', oid
    for oid, canonical in {
        'permission': ['code'],
        'permission_bundle': ['bundle_code'],
        'menu_permission': ['menu_code'],
        'permission_set_permission': ['permission_set_id', 'permission_id'],
    }.items():
        obj = by_obj[oid]
        assert obj['declarations']['canonical'] == canonical, oid
        assert obj['status'] == 'pass', oid


def test_m2_item_attribute_partial_unique_predicate(repo_review):
    obj = _checks_by_object(repo_review)['item_attribute_value']
    alt_keys = obj['declarations']['alternative_keys']
    assert [item['predicate'] for item in alt_keys] == [
        {'field': 'org_id', 'is_null': True},
        {'field': 'org_id', 'is_null': False},
    ]
    assert obj['declarations']['canonical'] == []
    assert _check_status(obj, 'identity.consistency') == 'pass'
    ddl = _check_entry(obj, 'identity.ddl_backing')
    assert ddl['status'] == 'pass'
    assert 'predicate=org_id is null' in ddl['detail']


def test_residue_identity_binding_declaration_validation():
    """[residue] service/none 绑定必须带 reason，且不得同时声明 canonical（fail-closed）。"""
    base = {
        'id': 'service_bound', 'table_name': 'service_bound',
        'fields': [
            {'id': 'id', 'db_column': 'id', 'type': 'integer'},
            {'id': 'code', 'db_column': 'code', 'type': 'string'},
        ],
        'semantics': {'category': 'core_entity', 'identity_binding': 'service'},
    }
    issues = contract.validate_canonical_declaration(base)
    assert issues and any('identity_binding_reason' in item.message for item in issues)
    base['semantics']['identity_binding_reason'] = '服务层维护唯一性'
    assert contract.validate_canonical_declaration(base) == []
    base['semantics']['identity_binding'] = 'magic'
    assert contract.validate_canonical_declaration(base)
    base['semantics']['identity_binding'] = 'none'
    base['semantics']['business_key'] = ['code']
    issues = contract.validate_canonical_declaration(base)
    assert issues and any('不得同时声明' in item.message for item in issues)


def test_m2_partial_predicate_requires_ddl_where_match(tmp_path):
    schema = _m1_schema('partial_x', 'partial_x', 'exempt')
    schema['fields'] = [
        {'id': 'id', 'db_column': 'id', 'type': 'integer'},
        {'id': 'item_id', 'db_column': 'item_id', 'type': 'integer'},
        {'id': 'attr_code', 'db_column': 'attr_code', 'type': 'string'},
        {'id': 'org_id', 'db_column': 'org_id', 'type': 'integer'},
    ]
    schema['alternative_keys'] = [{
        'id': 'l0_scope', 'fields': ['item_id', 'attr_code'], 'unique': True,
        'predicate': {'field': 'org_id', 'is_null': True},
    }]
    ddl = _create_table_sql(
        'partial_x', 'id INTEGER PRIMARY KEY,\n  item_id INTEGER,\n  '
        'attr_code TEXT,\n  org_id INTEGER')
    ddl += ('CREATE UNIQUE INDEX uq_partial_x ON partial_x(item_id, attr_code) '
            'WHERE org_id IS NULL;\n')
    _write_fixture(tmp_path, {'partial_x.yaml': schema}, ddl)
    ok = run_gate(tmp_path)
    assert ok['ok'] is True, ok.get('errors')

    (tmp_path / 'meta' / 'schemas' / 'generated_schema.sql').write_text(
        ddl.replace(' WHERE org_id IS NULL', ''), encoding='utf-8')
    bad = run_gate(tmp_path)
    assert bad['ok'] is False
    assert any(err.get('token') == 'identity.ddl_backing' for err in bad['errors'])


def test_m2_view_aliases_bound_and_meta_configs_explicit(repo_review):
    by_obj = _checks_by_object(repo_review)
    for oid in ('permission_resource', 'permission_resource_inheritance',
                'permission_set_dimension_scopes'):
        obj = by_obj[oid]
        assert obj['status'] == 'not_applicable', oid
        assert obj['applicability']['reason'] == 'view_alias', oid
        assert _check_entry(obj, 'identity.tenancy')['status'] == 'pass', oid
    for oid in ('hierarchies', 'dimension_object_mapping'):
        obj = by_obj[oid]
        assert obj['tenancy'] == 'platform', oid
        assert obj['object_kind'] == 'meta_config', oid
        assert obj['status'] == 'not_applicable', oid
        assert obj['applicability']['reason'] == 'meta_config', oid
        check = _check_entry(obj, 'identity.ddl_backing')
        assert check['status'] == 'not_applicable'
    n4 = repo_review['bm6']['N4_platform_identity']
    assert n4['view_alias_without_base'] == 0
    assert n4['meta_config_not_applicable'] == 2


def test_m2_declaration_schema_validates_predicate_and_view_base():
    from meta.core.declaration_schema import (
        validate_alternative_key_predicates,
        validate_view_base_declaration,
    )

    fields = [{'id': 'item_id'}, {'id': 'org_id'}]
    bad_cases = [
        ('missing-field', {'fields': ['item_id'], 'unique': True,
                           'predicate': {'field': 'nope', 'is_null': True}}),
        ('not-bool', {'fields': ['item_id'], 'unique': True,
                      'predicate': {'field': 'org_id', 'is_null': 'yes'}}),
        ('sql-leak', {'fields': ['item_id'], 'unique': True,
                      'predicate': {'field': 'org_id', 'sql': 'org_id IS NULL'}}),
        ('both-kinds', {'fields': ['item_id'], 'unique': True,
                        'predicate': {'field': 'org_id', 'is_null': True,
                                      'equals': 1}}),
        ('bool-equals', {'fields': ['item_id'], 'unique': True,
                         'predicate': {'field': 'org_id', 'equals': True}}),
    ]
    for _name, key in bad_cases:
        issues = validate_alternative_key_predicates(
            {'fields': fields, 'alternative_keys': [key]})
        assert issues, _name
    ok_issues = validate_alternative_key_predicates(
        {'fields': fields, 'alternative_keys': [{
            'fields': ['item_id'], 'unique': True,
            'predicate': {'field': 'org_id', 'is_null': True}}]})
    assert ok_issues == []
    eq_issues = validate_alternative_key_predicates(
        {'fields': fields, 'alternative_keys': [{
            'fields': ['item_id'], 'unique': True,
            'predicate': {'field': 'org_id', 'equals': 'active'}}]})
    assert eq_issues == []

    base_issues = validate_view_base_declaration(
        {'description': 'alias', 'base_object': 'base_x', 'base_table': 'base_x'})
    assert base_issues
    assert validate_view_base_declaration(
        {'description': 'alias', 'base_table': 'data_permission_rules'}) == []
    assert validate_view_base_declaration({'base_table': 'data_permission_rules'})
    assert validate_view_base_declaration(
        {'description': 'alias', 'base_object': 'base_x'}) == []
    assert validate_view_base_declaration({'base_object': ''})


# ── M3：unique/conflict 去双声明 ─────────────────────────────────────────────

def test_m3_repo_conflict_key_duplicates_removed(repo_review):
    declared = [
        item for item in repo_review['objects']
        if item['declarations'].get('conflict_key')]
    assert declared == []
    gaps = [
        item['object'] for item in repo_review['objects']
        if any(c['token'] == 'identity.conflict_duplicate' and c['status'] == 'gap'
               for c in item['checks'])]
    assert gaps == []
    assert repo_review['summary']['token_statuses'].get(
        'identity.conflict_duplicate', {}).get('gap', 0) == 0


def test_m3_conflict_key_equal_to_canonical_fails_gate(tmp_path):
    dup = _schema(
        'ck_dup', 'ck_dup', semantics={'business_key': ['code']},
        extra={'import_export': {'conflict_key': 'code'}})
    ddl = _create_table_sql('ck_dup', 'id INTEGER PRIMARY KEY,\n  tenant_id INTEGER,\n  code TEXT')
    ddl += 'CREATE UNIQUE INDEX uq_ck_dup ON ck_dup(tenant_id, code);\n'
    _write_fixture(tmp_path, {'ck_dup.yaml': dup}, ddl)
    result = run_gate(tmp_path)
    assert result['ok'] is False
    errs = [err for err in result['errors']
            if err.get('token') == 'identity.conflict_duplicate']
    assert errs and errs[0]['object'] == 'ck_dup'
    assert '完全重复' in errs[0]['message']


def test_m3_conflict_key_distinct_is_allowed(tmp_path):
    distinct = _schema(
        'ck_ok', 'ck_ok', semantics={'business_key': ['code']},
        extra={'import_export': {'conflict_key': 'legacy_code'}})
    fields = list(distinct['fields']) + [
        {'id': 'legacy_code', 'db_column': 'legacy_code', 'type': 'string'}]
    distinct['fields'] = fields
    ddl = _create_table_sql(
        'ck_ok', 'id INTEGER PRIMARY KEY,\n  tenant_id INTEGER,\n  code TEXT,\n  legacy_code TEXT')
    ddl += 'CREATE UNIQUE INDEX uq_ck_ok ON ck_ok(tenant_id, code);\n'
    _write_fixture(tmp_path, {'ck_ok.yaml': distinct}, ddl)
    result = run_gate(tmp_path)
    assert result['ok'] is True, result.get('errors')


# ── M5：UniqueConstraintPlan 统一规划（只读投影 + 平台先行）──────────────

def test_m5_repo_unique_plan_tokens_and_parity(repo_review):
    by_obj = _checks_by_object(repo_review)
    item = by_obj['item_attribute_value']
    plan_check = _check_entry(item, 'identity.unique_plan')
    assert plan_check['status'] == 'pass'
    assert plan_check['parity_gap_count'] == 0
    dup = _check_entry(item, 'identity.duplicate_uniqueness')
    assert dup['status'] == 'pass'
    assert dup.get('duplicate_uniqueness') == 0
    n5 = repo_review['bm6']['N5_unique_plan']
    assert n5['parity_gap'] == 0
    assert n5['duplicate_uniqueness_gap'] == 0
    assert n5['duplicate_uniqueness_total'] == 0
    assert n5['planned_constraints'] > 0
    assert n5['hint_landing'] > 0
    # 平台 superset 对齐后 plan 精确匹配 DDL
    for oid in ('business_object', 'domain', 'reason_code'):
        check = _check_entry(by_obj[oid], 'identity.unique_plan')
        assert check['status'] == 'pass', oid
        assert check['parity_gap_count'] == 0, oid


def test_m5_unique_plan_audit_and_platform_first():
    from meta.core import unique_constraint_plan as plan_mod

    result = plan_mod.audit(ROOT)
    assert result['parity_gap_count'] == 0, result['parity_gaps'][:3]
    assert result['duplicate_uniqueness_unbaselined'] == 0
    assert result['baseline_issues'] == []
    assert result['exception_issues'] == []
    assert result['conflicts_baselined'] == []
    first = result['platform_first']
    states = [entry['tenancy'] for entry in first]
    if 'tenant' in states:
        first_tenant = states.index('tenant')
        assert all(state == 'tenant' for state in states[first_tenant:])
        assert any(state == 'platform' for state in states[:first_tenant])
    assert result['by_tenancy']['platform']['constraints'] > 0
    assert result['by_tenancy']['platform']['conflicts'] == 0


def test_m5_partial_index_without_declared_predicate_conflict(tmp_path):
    """显式唯一索引带 WHERE 而 canonical 无 predicate：plan parity/duplicate 双 fail-closed。"""
    doc = _schema(
        'uq_partial_legacy', 'uq_partial_legacy',
        semantics={'business_key': ['code']},
        fields=[
            {'id': 'id', 'db_column': 'id', 'type': 'integer'},
            {'id': 'code', 'db_column': 'code', 'type': 'string'},
            {'id': 'status', 'db_column': 'status', 'type': 'string'},
        ],
        extra={'indexes': [{
            'name': 'uq_partial_legacy_code', 'fields': ['code'],
            'unique': True, 'condition': "status = 'active'"}]})
    ddl = _create_table_sql(
        'uq_partial_legacy',
        'id INTEGER PRIMARY KEY,\n  tenant_id INTEGER NOT NULL,\n  code TEXT,\n  status TEXT')
    ddl += ('CREATE UNIQUE INDEX uq_partial_legacy_code ON uq_partial_legacy'
            '(tenant_id, code) WHERE status = \'active\';\n')
    _write_fixture(tmp_path, {'uq_partial_legacy.yaml': doc}, ddl)
    result = run_gate(tmp_path)
    assert result['ok'] is False
    tokens = {err.get('token') for err in result['errors'] if err.get('kind') == 'identity_gap'}
    assert 'identity.duplicate_uniqueness' in tokens
    assert 'identity.unique_plan' in tokens


def test_m5_schema_generator_consumes_plan():
    src = (ROOT / 'meta' / 'core' / 'schema_generator.py').read_text(encoding='utf-8')
    assert 'build_unique_plan' in src
    assert '_business_group_suppressed' not in src
    assert 'resolve_index_keys' not in src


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
