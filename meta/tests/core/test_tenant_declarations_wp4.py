# -*- coding: utf-8 -*-
"""WP4 元数据声明完备性 lint（MDL-05/06/07）正反例测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from meta.tools.masterdata_lint import run_lint

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[3]


def _write_baseline(root: Path):
    cfg = root / 'meta' / 'config'
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / 'masterdata_baselines.yaml').write_text(
        'version: 1\n'
        f'gate: []\nhardcode: []\nlint: []\nseed: []\n',
        encoding='utf-8')


def _write_schema(root: Path, name: str, data: dict):
    _write_baseline(root)
    schema_dir = root / 'meta' / 'schemas'
    schema_dir.mkdir(parents=True, exist_ok=True)
    (schema_dir / name).write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')


def _issue_messages(report):
    return [i.get('message', '') for i in report.get('issues', [])]


def test_real_repo_mdl05_06_07_pass():
    for rule_id in ('MDL-05', 'MDL-06', 'MDL-07'):
        report = run_lint(ROOT, rule_id=rule_id)
        assert report['ok'] is True, (rule_id, _issue_messages(report))


def test_mdl05_shared_with_tenant_and_exempt_tenant(tmp_path):
    _write_schema(tmp_path, 'bad_platform.yaml', {
        'id': 'bad_platform', 'table_name': 'bad_platform', 'tenancy': 'platform',
        'tenancy_reason': 'demo',
        'master_data_profile': {'kind': 'core', 'sharing': 'tenant'},
    })
    _write_schema(tmp_path, 'bad_tenant.yaml', {
        'id': 'bad_tenant', 'table_name': 'bad_tenant', 'tenancy': 'tenant',
        'master_data_profile': {'kind': 'core', 'sharing': 'shared'},
    })
    report = run_lint(tmp_path, rule_id='MDL-05')
    assert report['ok'] is False
    messages = ' '.join(_issue_messages(report))
    assert 'bad_platform' in messages and 'bad_tenant' in messages


def _minimal_ddl(root: Path, extra_sql: str = ''):
    (root / 'meta' / 'schemas' / 'generated_schema.sql').write_text(
        'CREATE TABLE IF NOT EXISTS demo_widgets (\n'
        '  id INTEGER PRIMARY KEY,\n'
        '  tenant_id INTEGER NOT NULL DEFAULT 1,\n'
        '  code TEXT NOT NULL\n'
        ');\n' + extra_sql, encoding='utf-8')


def test_mdl06_unique_missing_tenant_id_fails_and_with_tenant_passes(tmp_path):
    _write_schema(tmp_path, 'demo_widgets.yaml', {
        'id': 'demo_widgets', 'table_name': 'demo_widgets', 'tenancy': 'tenant',
        'fields': [
            {'id': 'id', 'db_column': 'id', 'type': 'integer', 'unique': True},
            {'id': 'code', 'db_column': 'code', 'type': 'string', 'unique': True},
        ],
    })
    _minimal_ddl(tmp_path, 'CREATE UNIQUE INDEX idx_demo_code ON demo_widgets(code);\n')
    bad = run_lint(tmp_path, rule_id='MDL-06')
    assert bad['ok'] is False
    assert 'tenant_id' in ' '.join(_issue_messages(bad))

    _minimal_ddl(tmp_path, 'CREATE UNIQUE INDEX idx_demo_code ON demo_widgets(tenant_id, code);\n')
    good = run_lint(tmp_path, rule_id='MDL-06')
    assert good['ok'] is True, _issue_messages(good)


def test_mdl06_business_key_missing_tenant_unique_fails(tmp_path):
    _write_schema(tmp_path, 'demo_widgets.yaml', {
        'id': 'demo_widgets', 'table_name': 'demo_widgets', 'tenancy': 'tenant',
        'semantics': {'business_key': ['code']},
        'master_data_profile': {'kind': 'core', 'sharing': 'tenant'},
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string'}],
    })
    _minimal_ddl(tmp_path)
    report = run_lint(tmp_path, rule_id='MDL-06')
    assert report['ok'] is False
    assert 'business_key' in ' '.join(_issue_messages(report))


def test_mdl06_non_masterdata_bo_business_key_generalized(tmp_path):
    """非主数据 BO（无 master_data_profile）声明 business_key 也必须受租户内唯一约束支撑。"""
    _write_schema(tmp_path, 'demo_widgets.yaml', {
        'id': 'demo_widgets', 'table_name': 'demo_widgets', 'tenancy': 'tenant',
        'semantics': {'business_key': ['code'], 'category': 'business_document'},
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string'}],
    })
    _minimal_ddl(tmp_path, 'CREATE UNIQUE INDEX uq_demo_code ON demo_widgets(code);\n')
    bad = run_lint(tmp_path, rule_id='MDL-06')
    assert bad['ok'] is False
    assert 'business_key' in ' '.join(_issue_messages(bad))

    _minimal_ddl(tmp_path, 'CREATE UNIQUE INDEX uq_demo_code ON demo_widgets(tenant_id, code);\n')
    good = run_lint(tmp_path, rule_id='MDL-06')
    assert good['ok'] is True, _issue_messages(good)


def test_mdl06_business_key_malformed_shape_fails(tmp_path):
    """声明形状 fail-closed：business_key 为布尔/标量视为声明错误，不静默降级。"""
    _write_schema(tmp_path, 'demo_widgets.yaml', {
        'id': 'demo_widgets', 'table_name': 'demo_widgets', 'tenancy': 'tenant',
        'semantics': {'business_key': True},
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string'}],
    })
    _minimal_ddl(tmp_path)
    report = run_lint(tmp_path, rule_id='MDL-06')
    assert report['ok'] is False
    assert '形状非法' in ' '.join(_issue_messages(report))


def test_mdl06_platform_business_key_shape_and_identity_rules(tmp_path):
    """平台表同样受形状校验：布尔非法、引用不存在/virtual 字段非法、含 tenant_id 非法。"""
    _write_schema(tmp_path, 'demo_platform.yaml', {
        'id': 'demo_platform', 'table_name': 'demo_platform', 'tenancy': 'platform',
        'tenancy_reason': 'demo',
        'semantics': {'business_key': True},
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string'}],
    })
    bool_bad = run_lint(tmp_path, rule_id='MDL-06')
    assert bool_bad['ok'] is False
    assert '形状非法' in ' '.join(_issue_messages(bool_bad))

    _write_schema(tmp_path, 'demo_platform.yaml', {
        'id': 'demo_platform', 'table_name': 'demo_platform', 'tenancy': 'platform',
        'tenancy_reason': 'demo',
        'semantics': {'business_key': ['code']},
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string'}],
    })
    valid = run_lint(tmp_path, rule_id='MDL-06')
    assert valid['ok'] is True, _issue_messages(valid)

    _write_schema(tmp_path, 'demo_platform.yaml', {
        'id': 'demo_platform', 'table_name': 'demo_platform', 'tenancy': 'platform',
        'tenancy_reason': 'demo',
        'semantics': {'business_key': ['no_such_field']},
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string'}],
    })
    missing = run_lint(tmp_path, rule_id='MDL-06')
    assert missing['ok'] is False
    assert '不存在的字段' in ' '.join(_issue_messages(missing))

    _write_schema(tmp_path, 'demo_platform.yaml', {
        'id': 'demo_platform', 'table_name': 'demo_platform', 'tenancy': 'platform',
        'tenancy_reason': 'demo',
        'semantics': {'business_key': ['version_code']},
        'fields': [{'id': 'version_code', 'db_column': 'version_code', 'type': 'string',
                    'storage': 'virtual'}],
    })
    virtual = run_lint(tmp_path, rule_id='MDL-06')
    assert virtual['ok'] is False
    assert 'virtual' in ' '.join(_issue_messages(virtual))


def test_mdl06_business_key_forbids_tenant_id(tmp_path):
    """租户作用域是隐式维度，顶层 business_key 不得包含 tenant_id。"""
    _write_schema(tmp_path, 'demo_widgets.yaml', {
        'id': 'demo_widgets', 'table_name': 'demo_widgets', 'tenancy': 'tenant',
        'semantics': {'business_key': ['tenant_id', 'code']},
        'fields': [
            {'id': 'tenant_id', 'db_column': 'tenant_id', 'type': 'integer'},
            {'id': 'code', 'db_column': 'code', 'type': 'string'},
        ],
    })
    _minimal_ddl(tmp_path, 'CREATE UNIQUE INDEX uq_demo_code ON demo_widgets(tenant_id, code);\n')
    report = run_lint(tmp_path, rule_id='MDL-06')
    assert report['ok'] is False
    assert 'tenant_id' in ' '.join(_issue_messages(report))


def _write_identity_baseline(root: Path, field_only=None, legacy_mirror=None,
                             **meta_overrides):
    payload = {
        'version': 1,
        'owner': 'masterdata-governance',
        'approved_by': 'PM',
        'decision_ref': 'test',
        'expires_on': '2099-12-31',
        'sections': {
            'field_only': list(field_only or []),
            'legacy_mirror': list(legacy_mirror or []),
        },
    }
    payload.update(meta_overrides)
    bpath = root / 'meta' / 'schemas' / '.identity_legacy_baseline.json'
    bpath.parent.mkdir(parents=True, exist_ok=True)
    bpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')


def test_mdl06_legacy_baseline_ratchet(tmp_path):
    """legacy 只减不增：未登记的 field-only 失败、登记通过、基线 stale 不通过。"""
    schema = {
        'id': 'demo_widgets', 'table_name': 'demo_widgets', 'tenancy': 'tenant',
        'fields': [{'id': 'code', 'db_column': 'code', 'type': 'string',
                    'semantics': {'business_key': True}}],
    }
    _write_schema(tmp_path, 'demo_widgets.yaml', schema)
    _minimal_ddl(tmp_path, 'CREATE UNIQUE INDEX uq_demo_code ON demo_widgets(tenant_id, code);\n')

    bad = run_lint(tmp_path, rule_id='MDL-06')
    assert bad['ok'] is False
    assert 'field_only 新增 legacy 条目未登记基线' in ' '.join(_issue_messages(bad))

    _write_identity_baseline(
        tmp_path, field_only=['meta/schemas/demo_widgets.yaml'])
    ok = run_lint(tmp_path, rule_id='MDL-06')
    assert ok['ok'] is True, _issue_messages(ok)

    # 补 canonical 后变成 legacy_mirror：field_only 基线条目 stale，且镜像未登记
    schema['semantics'] = {'business_key': ['code']}
    _write_schema(tmp_path, 'demo_widgets.yaml', schema)
    stale = run_lint(tmp_path, rule_id='MDL-06')
    assert stale['ok'] is False
    messages = ' '.join(_issue_messages(stale))
    assert '基线条目已失效（stale）' in messages
    assert 'legacy_mirror 新增 legacy 条目未登记基线' in messages

    _write_identity_baseline(
        tmp_path, legacy_mirror=['meta/schemas/demo_widgets.yaml'])
    mirror_ok = run_lint(tmp_path, rule_id='MDL-06')
    assert mirror_ok['ok'] is True, _issue_messages(mirror_ok)


def test_mdl06_exceptions_are_auditable():
    """每个 MDL-06 审计例外都必须对得上真实 schema 声明，且理由非空。"""
    from meta.masterdata.lint_rules.declarations import MDL06_EXCEPTIONS

    schema_dir = ROOT / 'meta' / 'schemas'
    for table, reason in MDL06_EXCEPTIONS.items():
        assert isinstance(reason, str) and len(reason.strip()) >= 8, table
        hit = False
        for p in schema_dir.glob('*.yaml'):
            data = yaml.safe_load(p.read_text(encoding='utf-8'))
            if isinstance(data, dict) and str(data.get('table_name')) == table:
                assert (data.get('semantics') or {}).get('business_key'), (table, p.name)
                hit = True
                break
        assert hit, f'MDL06_EXCEPTIONS 引用了不存在的表: {table}'


def test_mdl07_merge_cross_classification_fails(tmp_path):
    _write_schema(tmp_path, 'tenant_src.yaml', {
        'id': 'tenant_src', 'table_name': 'tenant_src', 'tenancy': 'tenant',
        'master_data_profile': {
            'kind': 'core', 'sharing': 'tenant',
            'merge': {
                'enabled': True,
                'references': [{'table': 'platform_tgt', 'column': 'src_id'}],
            },
        },
    })
    _write_schema(tmp_path, 'platform_tgt.yaml', {
        'id': 'platform_tgt', 'table_name': 'platform_tgt', 'tenancy': 'platform',
        'tenancy_reason': 'demo',
    })
    report = run_lint(tmp_path, rule_id='MDL-07')
    assert report['ok'] is False
    assert 'platform_tgt' in ' '.join(_issue_messages(report))
