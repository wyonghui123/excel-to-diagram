# -*- coding: utf-8 -*-
"""M9-0c：迁移版本唯一性 / PG 覆盖口径门禁 / 模板契约测试。"""
from pathlib import Path

import pytest

from meta.core import migration_policy as policy
from meta.core import migration_runner as mr
from meta.tools import metadata_gate

pytestmark = pytest.mark.unit

MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / 'migrations'
PG_SCHEMA = Path(__file__).resolve().parents[3] / 'schemas' / 'generated_schema_pg.sql'

_FULL_CONTRACT = (
    'def requires_tables():\n    return []\n\n'
    'def prerequisites():\n    return []\n\n'
    'def migrate(db_path):\n    return True\n\n'
    'def verify(db_path):\n    return True\n\n'
    'def rollback(db_path):\n    return True\n\n'
    'def migrate_pg(data_source):\n    return True\n'
)


def test_migration_version_single_owner_reexported_by_runner():
    assert mr.migration_version is policy.migration_version
    assert mr.PG_LEGACY_MAX_VERSION == policy.PG_LEGACY_MAX_VERSION == 585
    assert policy.migration_version('v617__foo.py') == 617
    assert policy.migration_version('helper.py') is None


def test_existing_duplicate_versions_only_at_baseline():
    report = policy.duplicate_version_report(MIGRATIONS_DIR)
    assert report['ok'] is True, report['violations']
    duplicate_versions = {item['version'] for item in report['duplicates']}
    assert duplicate_versions <= set(policy.KNOWN_DUPLICATE_VERSION_COUNTS)
    assert 608 in duplicate_versions


def test_new_duplicate_version_gate_fails(tmp_path):
    (tmp_path / 'v608__a.py').write_text('', encoding='utf-8')
    (tmp_path / 'v608__b.py').write_text('', encoding='utf-8')
    # 存量 v608 双文件仍在基线内，不报 violation
    assert policy.duplicate_version_report(tmp_path)['ok'] is True

    (tmp_path / 'v617__a.py').write_text('', encoding='utf-8')
    (tmp_path / 'v617__b.py').write_text('', encoding='utf-8')
    report = policy.duplicate_version_report(tmp_path)
    assert report['ok'] is False
    assert any(item['version'] == 617 for item in report['violations'])

    # 超出存量基线文件数也要拦截
    (tmp_path / 'v608__c.py').write_text('', encoding='utf-8')
    report = policy.duplicate_version_report(tmp_path)
    assert any(item['version'] == 608 for item in report['violations'])


def test_pg_baseline_covered_evidence_exists_in_pg_schema():
    pg_sql = PG_SCHEMA.read_text(encoding='utf-8')
    assert policy.PG_BASELINE_COVERED_MIGRATIONS
    for name, meta in policy.PG_BASELINE_COVERED_MIGRATIONS.items():
        assert (MIGRATIONS_DIR / name).is_file()
        for table in meta.get('evidence_tables') or ():
            assert ('CREATE TABLE IF NOT EXISTS %s ' % table) in pg_sql, (
                name, table)
        for table, column in meta.get('evidence_columns') or ():
            assert table in pg_sql and column in pg_sql


def test_pg_compatibility_report_classifies_legacy_and_new(tmp_path):
    (tmp_path / 'v605__decision_table_tables.py').write_text(
        'def migrate(db_path):\n    return True\n', encoding='utf-8')
    (tmp_path / 'v603__finance_expense_control_metadata.py').write_text(
        'def migrate(db_path):\n    return True\n', encoding='utf-8')
    # 新迁移缺 migrate_pg → 失败
    (tmp_path / 'v617__new_missing_pg.py').write_text(
        'def migrate(db_path):\n    return True\n', encoding='utf-8')
    report = policy.pg_compatibility_report(tmp_path)
    assert report['ok'] is False
    assert any('v617__new_missing_pg.py' in item for item in report['errors'])
    assert report['migrations']['v605__decision_table_tables.py']['status'] == \
        'baseline_covered'
    assert report['migrations'][
        'v603__finance_expense_control_metadata.py']['status'] == \
        'followup_backfill'
    assert any('v617' in item for item in report['warnings'])

    (tmp_path / 'v617__new_missing_pg.py').write_text(
        _FULL_CONTRACT, encoding='utf-8')
    report = policy.pg_compatibility_report(tmp_path)
    assert report['ok'] is True


def test_pg_existing_migrations_grandfathered_but_new_strict(tmp_path):
    (tmp_path / 'v616__existing.py').write_text(
        "def migrate_pg(data_source):\n"
        "    return data_source.execute('x').strftime('%Y')\n",
        encoding='utf-8')
    (tmp_path / 'v617__new.py').write_text(
        "def migrate_pg(data_source):\n"
        "    return data_source.execute('x').strftime('%Y')\n",
        encoding='utf-8')
    report = policy.pg_compatibility_report(tmp_path)
    assert report['migrations']['v616__existing.py']['status'] == \
        'existing_pg_migration'
    assert any('v617__new.py' in item and 'strftime' in item
               for item in report['errors'])
    assert report['ok'] is False


def test_pg_skipped_legacy_covers_baseline_and_followup():
    assert policy.is_pg_skipped_legacy('v100__legacy.py') is True
    assert policy.is_pg_skipped_legacy('v605__decision_table_tables.py') is True
    assert policy.is_pg_skipped_legacy(
        'v603__finance_expense_control_metadata.py') is True
    assert policy.is_pg_skipped_legacy('v616__shared_service_payment_adapter.py') is False
    assert policy.is_pg_skipped_legacy('v617__new.py') is False


def test_new_migration_contract_template_complete(tmp_path):
    template = MIGRATIONS_DIR / '_migration_template.py'
    assert policy.new_migration_contract_missing(template) == []
    assert 'migrate_pg' in policy.new_migration_contract_missing(
        MIGRATIONS_DIR / 'v605__decision_table_tables.py')
    assert policy.new_migration_contract_missing(
        tmp_path / 'no_such_migration.py') == ['file_missing']


def test_new_migration_missing_contract_functions_fails(tmp_path):
    (tmp_path / 'v617__missing_contract.py').write_text(
        'def migrate_pg(data_source):\n    return True\n', encoding='utf-8')
    report = policy.pg_compatibility_report(tmp_path)
    assert report['ok'] is False
    joined = ' '.join(report['errors'])
    for func in ('requires_tables', 'prerequisites', 'migrate', 'verify',
                 'rollback'):
        assert 'missing contract function: %s()' % func in joined


def test_metadata_gate_migration_policy_blocks_duplicate_and_contract_gap(
        tmp_path):
    dup_dir = tmp_path / 'dup'
    dup_dir.mkdir()
    (dup_dir / 'v617__a.py').write_text(_FULL_CONTRACT, encoding='utf-8')
    (dup_dir / 'v617__b.py').write_text(_FULL_CONTRACT, encoding='utf-8')
    report = metadata_gate.run_gate(
        ['migration_policy'], runner=lambda argv: {'returncode': 0},
        migrations_dir=dup_dir)
    assert report['ok'] is False
    errors = report['steps'][0]['detail']['errors']
    assert any('v617 重复版本号' in item for item in errors)

    gap_dir = tmp_path / 'gap'
    gap_dir.mkdir()
    (gap_dir / 'v617__gap.py').write_text(
        _FULL_CONTRACT.replace('def requires_tables():\n    return []\n\n', ''),
        encoding='utf-8')
    report = metadata_gate.run_gate(
        ['migration_policy'], runner=lambda argv: {'returncode': 0},
        migrations_dir=gap_dir)
    assert report['ok'] is False
    errors = report['steps'][0]['detail']['errors']
    assert any('v617__gap.py' in item
               and 'missing contract function: requires_tables()' in item
               for item in errors)
