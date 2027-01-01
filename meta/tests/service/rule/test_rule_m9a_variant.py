# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 临时 SQLite 夹具直插冲突/缺失行以验证迁移往返与审计发现。
"""M9a-2：决策变体 schema/迁移/发布回滚/bundle v2/审计契约测试。"""
from pathlib import Path

import pytest

from meta.core import migration_policy as policy
from meta.core import rule_customization as rc
from meta.core import schema_metadata as sm
from meta.core.rule_model_bundle import (
    bundle_section_item_fields,
    export_bundle,
    import_bundle,
    validate_bundle,
)
from meta.core.rule_targets import RULE_TARGETS
from meta.migrations import (
    v605__decision_table_tables as v605,
    v606__decision_definition_tables as v606,
    v607__decision_previous_ids as v607,
    v618__decision_variant_table as v618,
)
from meta.services.rule_config_publish_service import (
    RuleConfigError,
    RuleConfigPublishService,
)
from meta.tools import rule_model_audit as audit

pytestmark = pytest.mark.integration

_MIGRATIONS_DIR = Path(__file__).resolve().parents[3] / 'migrations'
_MAIN_TABLES = ('audit_logs', 'orgs', 'enum_types', 'number_sequences')


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


def _make_service(tmp_path, name='variant.db'):
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables

    conn = _tds.new_compat_conn(name, tmp_path=tmp_path)
    create_tables(conn, [t for t in _MAIN_TABLES if t != 'audit_logs'])
    create_audit_logs(conn)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        conn.execute(
            'ALTER TABLE audit_logs ALTER COLUMN object_id TYPE TEXT')
    for ddl in v605.TABLE_DDL.values():
        conn.execute(ddl)
    for sql in v605.INDEX_SQLS:
        conn.execute(sql)
    for ddl in v606.TABLE_DDL.values():
        conn.execute(ddl)
    for sql in v606.INDEX_SQLS:
        conn.execute(sql)
    for table in v607.TABLES:
        conn.execute('ALTER TABLE %s ADD COLUMN %s %s' % (
            table, v607.COLUMN_NAME, v607.COLUMN_DDL))
    for ddl in v618.TABLE_DDL.values():
        conn.execute(ddl)
    for sql in v618.INDEX_SQLS:
        conn.execute(sql)
    conn.commit()
    ds = _tds.CompatSchemaDS(conn)
    return ds, RuleConfigPublishService(data_source=ds)


def _table_payload(code):
    return {
        'code': code,
        'name': '变体目标表',
        'object_id': 'contract_obligation',
        'decision_type': 'validation',
        'hit_policy': 'first',
        'version': 'v1',
        'entries': [{
            'seq': 1,
            'condition': {'field': 'amount', 'op': '>=', 'value': 100},
            'output': {
                'severity': 'error',
                'message': '超过限额',
                'disposition': 'block',
                'code': 'LIMIT',
            },
        }],
    }


def _definition_payload(key, table_code):
    return {
        'key': key,
        'name': '命名决策',
        'source_kind': 'decision_table',
        'source_table_code': table_code,
        'version': 'v1',
        'dependencies': [],
    }


def _seed_table(svc, code):
    svc.save_draft('decision_table', _table_payload(code))
    svc.publish('decision_table', {'code': code})


def _variant_payload(code='variant_org', **overrides):
    payload = {
        'code': code,
        'name': '组织定制',
        'target_type': 'decision_table',
        'base_key': 'base_table',
        'variant_key': 'variant_table',
        'scope_org_id': '10',
        'priority': 0,
        'version': 'v1',
    }
    payload.update(overrides)
    return payload


# ── schema / owner 契约 ────────────────────────────────────────────────

def test_decision_variant_schema_derives_from_customization_owner():
    fields = sm.schema_field_map('decision_variant')
    assert set(fields) == {
        'id', 'code', 'name', 'target_type', 'base_key', 'variant_key',
        'scope_org_id', 'scope_document_type', 'scope_role_code', 'priority',
        'effective_from', 'effective_to', 'status', 'version', 'previous_ids',
    }
    assert sm.schema_enum_values('decision_variant', 'target_type') == ()
    assert sm.schema_enum_values('decision_variant', 'status') == ()
    for spec in rc.AXIS_SPECS:
        field = fields[spec.scope_column]
        assert field['type'] == spec.data_type
        assert field['max_length'] == spec.max_length
        assert field.get('nullable') is True
    assert fields['priority']['type'] == 'integer'
    assert fields['priority'].get('default') == 0
    assert fields['effective_from']['type'] == 'datetime'
    assert fields['effective_to']['type'] == 'datetime'

    spec = RULE_TARGETS['decision_variant']
    assert spec['schema'] == 'decision_variant'
    assert spec['natural_key'] == 'code'
    assert spec['value_fields'] == sm.business_value_fields(
        'decision_variant', natural_key='code')
    assert {rc.scope_column_for(axis) for axis in rc.CUSTOMIZATION_AXES} <= set(
        spec['value_fields'])
    assert bundle_section_item_fields('variants') == (
        tuple(spec['key_fields']) + tuple(spec['value_fields']))


def test_variant_pure_validation_conflict_and_cache_generation():
    valid = _variant_payload()
    assert rc.validate_variant_payload(valid) == []

    bad_type = rc.validate_variant_payload(
        dict(valid, target_type='no_such'))
    assert any(code == rc.RULE_VARIANT_TYPE_INVALID for code, _ in bad_type)

    wildcard = rc.validate_variant_payload(
        dict(valid, scope_org_id=None, scope_document_type=None,
             scope_role_code=None))
    assert any(code == rc.RULE_VARIANT_SCOPE_INVALID for code, _ in wildcard)

    self_ref = rc.validate_variant_payload(
        dict(valid, variant_key='base_table'))
    assert any(code == rc.RULE_VARIANT_SCOPE_INVALID for code, _ in self_ref)

    window = rc.validate_variant_payload(dict(
        valid, effective_from='2026-02-01T00:00:00',
        effective_to='2026-01-01T00:00:00'))
    assert any(code == rc.RULE_VARIANT_SCOPE_INVALID for code, _ in window)

    a = dict(valid, effective_from='2026-01-01T00:00:00',
             effective_to='2026-02-01T00:00:00')
    b = dict(valid, effective_from='2026-01-15T00:00:00',
             effective_to='2026-03-01T00:00:00')
    assert rc.variants_conflict(a, b) is True
    assert rc.variants_conflict(a, dict(b, priority=1)) is False
    assert rc.variants_conflict(
        a, dict(b, scope_org_id='20')) is False
    assert rc.variants_conflict(
        a, dict(b, effective_from='2026-02-01T00:00:00',
                effective_to='2026-03-01T00:00:00')) is False
    assert rc.effective_windows_overlap(
        None, None, '2026-01-01T00:00:00', None) is True

    before = rc.customization_cache_generation()
    rc.invalidate_customization_cache()
    assert rc.customization_cache_generation() == before + 1


# ── 迁移契约 / 往返 ────────────────────────────────────────────────────

def test_v618_migration_contract_and_roundtrip(tmp_path):
    migration_path = _MIGRATIONS_DIR / 'v618__decision_variant_table.py'
    assert policy.migration_version(migration_path.name) == 618
    assert policy.new_migration_contract_missing(migration_path) == []
    from meta.core.migration_runner import check_pg_migration_compatibility
    assert check_pg_migration_compatibility(str(migration_path)) == []

    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('variant_migration.db', tmp_path=tmp_path)
    assert v618.prerequisites() == []
    assert v618.requires_tables() == []
    assert v618.migrate_conn(conn) is True
    assert v618.migrate_conn(conn) is True
    assert v618.verify_conn(conn) is True

    conn.execute(
        "INSERT INTO decision_variants (code, name, target_type, "
        "base_key, variant_key, priority, status) VALUES "
        "('v1', 'V1', 'decision_table', 'base', 'alt', 0, 'active')")
    conn.commit()
    assert v618.rollback_conn(conn) is False

    conn.execute('DELETE FROM decision_variants')
    conn.commit()
    assert v618.rollback_conn(conn) is True
    assert v618.verify_conn(conn) is False
    assert v618.migrate_conn(conn) is True
    assert v618.verify_conn(conn) is True


# ── 发布 / 回滚 / 审计 / 校验 ─────────────────────────────────────────

def test_variant_publish_validation_conflict_rollback_and_audit(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table')
    _seed_table(svc, 'variant_table')

    with pytest.raises(RuleConfigError) as error:
        svc.save_draft('decision_variant', _variant_payload(
            target_type='unknown'))
    assert rc.RULE_VARIANT_TYPE_INVALID in str(error.value)

    with pytest.raises(RuleConfigError) as error:
        svc.save_draft('decision_variant', _variant_payload(
            scope_org_id=None))
    assert rc.RULE_VARIANT_SCOPE_INVALID in str(error.value)

    with pytest.raises(RuleConfigError) as error:
        svc.save_draft('decision_variant', _variant_payload(
            variant_key='missing_table'))
    assert rc.RULE_VARIANT_TARGET_UNAVAILABLE in str(error.value)

    with pytest.raises(RuleConfigError) as error:
        svc.save_draft('decision_variant', _variant_payload(
            code='variant_self_alias', previous_ids=['variant_self_alias']))
    assert 'RULE_KEY_PREVIOUS_INVALID' in str(error.value)
    with pytest.raises(RuleConfigError) as error:
        svc.save_draft('decision_variant', _variant_payload(
            code='variant_bad_alias', previous_ids=['variant_missing']))
    assert 'RULE_KEY_PREVIOUS_UNKNOWN' in str(error.value)

    before = rc.customization_cache_generation()
    draft = svc.save_draft('decision_variant', _variant_payload())
    assert draft['status'] == 'draft'
    assert draft['rule_key'] == 'variant_org'
    assert draft['row']['priority'] == 0
    assert draft['row']['scope_org_id'] == '10'
    assert draft['row']['scope_role_code'] is None
    assert rc.customization_cache_generation() > before

    published = svc.publish('decision_variant', {'code': 'variant_org'})
    assert published['status'] == 'active'
    assert published['row']['status'] == 'active'
    assert svc._active_rows('decision_variant', {'code': 'variant_org'})

    history = svc.history('decision_variant',
                          'decision_variant:variant_org')
    assert any(item['action'] == 'PUBLISH'
               and (item.get('after') or {}).get('code') == 'variant_org'
               for item in history['items'])

    # 同作用域/生效期/priority 的 active 冲突阻断
    with pytest.raises(RuleConfigError) as error:
        svc.save_draft('decision_variant', _variant_payload(
            code='variant_dup'))
    assert rc.RULE_VARIANT_SCOPE_CONFLICT in str(error.value)

    # 同作用域但 priority 不同允许
    svc.save_draft('decision_variant', _variant_payload(
        code='variant_hi', priority=5))
    svc.publish('decision_variant', {'code': 'variant_hi'})

    # 发布 v2 后回滚到 v1
    svc.save_draft('decision_variant', _variant_payload(
        version='v2', scope_org_id='20'))
    v2 = svc.publish('decision_variant', {'code': 'variant_org'})
    assert v2['row']['version'] == 'v2'
    rolled = svc.rollback('decision_variant', {
        'rule_key': 'decision_variant:variant_org'})
    assert rolled['status'] == 'active'
    assert rolled['restored'] == 1
    assert rolled['row']['version'] == 'v1'
    assert rolled['row']['scope_org_id'] == '10'

    # 审计：合法 active 变体无 finding
    assert audit.audit_decision_variants(data_source=ds) == []


def test_variant_publish_requires_active_target_and_definition_target(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table')
    _seed_table(svc, 'variant_table')

    # 仅 draft 目标：草稿允许保存，发布要求目标 active
    svc.save_draft('decision_table', _table_payload('draft_table'))
    svc.save_draft('decision_variant', _variant_payload(
        code='variant_draft_target', variant_key='draft_table'))
    with pytest.raises(RuleConfigError) as error:
        svc.publish('decision_variant', {'code': 'variant_draft_target'})
    assert rc.RULE_VARIANT_TARGET_UNAVAILABLE in str(error.value)

    # 命名决策目标
    svc.save_draft('decision_definition', _definition_payload(
        'dec.base', 'base_table'))
    svc.publish('decision_definition', {'key': 'dec.base'})
    svc.save_draft('decision_definition', _definition_payload(
        'dec.alt', 'variant_table'))
    svc.publish('decision_definition', {'key': 'dec.alt'})
    svc.save_draft('decision_variant', _variant_payload(
        code='variant_def', target_type='decision_definition',
        base_key='dec.base', variant_key='dec.alt', scope_role_code='clerk'))
    published = svc.publish('decision_variant', {'code': 'variant_def'})
    assert published['status'] == 'active'
    assert published['row']['target_type'] == 'decision_definition'


def test_variant_audit_detects_invalid_conflict_and_missing_target(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table')
    _seed_table(svc, 'variant_table')
    svc.save_draft('decision_variant', _variant_payload())
    svc.publish('decision_variant', {'code': 'variant_org'})
    assert audit.audit_decision_variants(data_source=ds) == []

    columns = ('code', 'name', 'target_type', 'base_key', 'variant_key',
               'scope_org_id', 'priority', 'status')
    svc._scoped_execute(
        "INSERT INTO decision_variants (%s) VALUES (?,?,?,?,?,?,?,?)"
        % ', '.join(columns),
        ('dup_scope', '重复作用域', 'decision_table', 'base_table',
         'variant_table', '10', 0, 'active'))
    svc._scoped_execute(
        "INSERT INTO decision_variants (%s) VALUES (?,?,?,?,?,?,?,?)"
        % ', '.join(columns),
        ('bad_scope', '全通配', 'decision_table', 'base_table',
         'variant_table', None, 0, 'active'))
    svc._scoped_execute(
        "INSERT INTO decision_variants (%s) VALUES (?,?,?,?,?,?,?,?)"
        % ', '.join(columns),
        ('orphan', '目标缺失', 'decision_table', 'base_table',
         'missing_table', None, 0, 'draft'))
    svc._scoped_execute(
        'UPDATE decision_variants SET scope_document_type = ? WHERE code = ?',
        (None, 'orphan'))
    svc._scoped_execute(
        'UPDATE decision_variants SET scope_role_code = ? WHERE code = ?',
        ('approver', 'orphan'))

    findings = audit.audit_decision_variants(data_source=ds)
    codes = {item['code'] for item in findings}
    assert rc.RULE_VARIANT_SCOPE_CONFLICT in codes
    assert rc.RULE_VARIANT_SCOPE_INVALID in codes
    assert rc.RULE_VARIANT_TARGET_UNAVAILABLE in codes


# ── bundle v2 variants ─────────────────────────────────────────────────

def test_bundle_v2_variants_export_validate_import_draft_roundtrip(tmp_path):
    ds1, svc1 = _make_service(tmp_path, 'src.db')
    _seed_table(svc1, 'base_table')
    _seed_table(svc1, 'variant_table')
    svc1.save_draft('decision_variant', _variant_payload(
        code='variant_b', scope_role_code='buyer'))
    svc1.save_draft('decision_variant', _variant_payload(
        code='variant_a', scope_org_id='10'))

    bundle = export_bundle(ds1, bundle_version=2)
    assert bundle['bundle_version'] == 2
    assert [item['code'] for item in bundle['variants']] == [
        'variant_a', 'variant_b']
    for item in bundle['variants']:
        assert 'id' not in item and 'status' not in item
        assert 'tenant_id' not in item
    report = validate_bundle(bundle)
    assert report['errors'] == []

    ds2, svc2 = _make_service(tmp_path, 'dst.db')
    result = import_bundle(svc2, bundle, user_name='tester')
    assert result['status'] == 'ok'
    assert [item['action'] for item in result['variants']] == [
        'created', 'created']
    assert svc2._active_rows('decision_variant', {'code': 'variant_a'}) == []
    assert svc2._find_draft('decision_variant', {'code': 'variant_a'})
    assert svc2._find_draft('decision_variant', {'code': 'variant_b'})

    again = import_bundle(svc2, bundle, user_name='tester')
    assert again['status'] == 'ok'
    assert [item['action'] for item in again['variants']] == [
        'unchanged', 'unchanged']


def test_bundle_v2_variants_validation_errors(tmp_path):
    ds, svc = _make_service(tmp_path)
    _seed_table(svc, 'base_table')
    _seed_table(svc, 'variant_table')
    base_bundle = {
        'bundle_version': 2,
        'kind': 'rule_model_bundle',
        'tables': [],
        'definitions': [],
    }
    unknown = validate_bundle(dict(base_bundle, variants=[{
        'code': 'v1', 'name': 'V1', 'target_type': 'decision_table',
        'base_key': 'base_table', 'variant_key': 'variant_table',
        'scope_org_id': '10', 'no_such': 1}]))
    assert any('含未知字段' in item for item in unknown['errors'])

    missing_target = validate_bundle(dict(base_bundle, variants=[{
        'code': 'v1', 'name': 'V1', 'target_type': 'decision_table',
        'base_key': 'base_table', 'variant_key': 'missing_table',
        'scope_org_id': '10'}]))
    assert any(rc.RULE_VARIANT_TARGET_UNAVAILABLE in item
               for item in missing_target['errors'])

    conflict = validate_bundle(dict(base_bundle, variants=[
        {
            'code': 'v1', 'name': 'V1', 'target_type': 'decision_table',
            'base_key': 'base_table', 'variant_key': 'variant_table',
            'scope_org_id': '10', 'priority': 0,
        },
        {
            'code': 'v2', 'name': 'V2', 'target_type': 'decision_table',
            'base_key': 'base_table', 'variant_key': 'variant_table',
            'scope_org_id': '10', 'priority': 0,
        },
    ]))
    assert any(rc.RULE_VARIANT_SCOPE_CONFLICT in item
               for item in conflict['errors'])
