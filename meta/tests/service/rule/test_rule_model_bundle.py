# -*- coding: utf-8 -*-
"""M7b 规则模型 bundle 导出/校验/导入契约测试。"""
import json

import pytest

from meta.core.rule_model_bundle import (
    bundle_hash,
    canonical_serialize,
    export_bundle,
    import_bundle,
    validate_bundle,
)
from meta.migrations import (
    v605__decision_table_tables as v605,
    v606__decision_definition_tables as v606,
    v607__decision_previous_ids as v607,
)
from meta.services.rule_config_publish_service import RuleConfigPublishService

pytestmark = pytest.mark.integration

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


def _make_service(tmp_path, name='bundle.db'):
    from meta.core import db_backends as _p2_db
    from meta.tests import test_db_support as _tds
    from meta.tests.shared.db_schema import create_audit_logs
    from meta.tests.shared.schema_subset import create_tables

    conn = _tds.new_compat_conn(name, tmp_path=tmp_path)
    create_tables(conn, [t for t in _MAIN_TABLES if t != 'audit_logs'])
    create_audit_logs(conn)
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
    conn.commit()
    ds = _tds.CompatSchemaDS(conn)
    return ds, RuleConfigPublishService(data_source=ds)


def _table_payload(threshold=100):
    return {
        'code': 'bundle_limit_table',
        'name': 'Bundle 限额校验',
        'object_id': 'contract_obligation',
        'decision_type': 'validation',
        'hit_policy': 'first',
        'version': 'v1',
        'previous_ids': [],
        'entries': [{
            'seq': 1,
            'condition': {'field': 'amount', 'op': '>=', 'value': threshold},
            'output': {
                'severity': 'error',
                'message': '超过限额',
                'disposition': 'block',
                'code': 'LIMIT',
            },
        }],
    }


def _definition_payload():
    return {
        'key': 'bundle.limit_check',
        'name': 'Bundle 限额命名决策',
        'source_kind': 'decision_table',
        'source_table_code': 'bundle_limit_table',
        'previous_ids': [],
        'dependencies': [],
    }


def test_bundle_roundtrip_import_writes_draft_only_and_is_idempotent(tmp_path):
    ds1, svc1 = _make_service(tmp_path, 'src.db')
    svc1.save_draft('decision_table', _table_payload())
    svc1.save_draft('decision_definition', _definition_payload())

    bundle = export_bundle(ds1)
    assert bundle['kind'] == 'rule_model_bundle'
    assert bundle['bundle_version'] == 1
    assert [item['code'] for item in bundle['tables']] == [
        'bundle_limit_table']
    table = bundle['tables'][0]
    assert 'id' not in table and 'status' not in table and 'tenant_id' not in table
    assert 'id' not in table['entries'][0]
    assert [item['key'] for item in bundle['definitions']] == [
        'bundle.limit_check']
    assert 'id' not in bundle['definitions'][0]

    report = validate_bundle(bundle)
    assert report['errors'] == []
    assert report['warnings'] == []
    digest = bundle_hash(bundle)
    assert digest == bundle_hash(json.loads(json.dumps(bundle, sort_keys=True)))
    assert canonical_serialize(bundle) == canonical_serialize(
        json.loads(json.dumps(bundle, sort_keys=True)))

    ds2, svc2 = _make_service(tmp_path, 'dst.db')
    result = import_bundle(svc2, bundle, user_name='tester')
    assert result['status'] == 'ok'
    assert result['bundle_hash'] == digest
    assert [item['action'] for item in result['tables']] == ['created']
    assert [item['action'] for item in result['definitions']] == ['created']
    assert svc2._active_rows('decision_table', {'code': 'bundle_limit_table'}) == []
    assert svc2._active_rows('decision_definition', {'key': 'bundle.limit_check'}) == []
    assert svc2._find_draft('decision_table', {'code': 'bundle_limit_table'})
    assert svc2._find_draft('decision_definition', {'key': 'bundle.limit_check'})

    # 缺失条目不删除现有配置；再次导入全部 unchanged
    bundle_again = import_bundle(svc2, bundle, user_name='tester')
    assert bundle_again['status'] == 'ok'
    assert all(item['action'] == 'unchanged'
               for item in bundle_again['tables'] + bundle_again['definitions'])
    exported2 = export_bundle(ds2)
    assert bundle_hash(exported2) == digest


def test_bundle_active_not_modified_and_changed_import_creates_draft(tmp_path):
    ds, svc = _make_service(tmp_path)
    svc.save_draft('decision_table', _table_payload())
    svc.publish('decision_table', {'code': 'bundle_limit_table'})
    active_before = svc._active_rows(
        'decision_table', {'code': 'bundle_limit_table'})[0]

    bundle = export_bundle(ds)
    changed = json.loads(json.dumps(bundle))
    changed['tables'][0]['entries'][0]['output']['message'] = '新消息'
    result = import_bundle(svc, changed, user_name='tester')
    assert result['status'] == 'ok'
    table_result = result['tables'][0]
    assert table_result['action'] == 'updated'
    active_after = svc._active_rows(
        'decision_table', {'code': 'bundle_limit_table'})[0]
    assert active_after['id'] == active_before['id']
    assert active_after['status'] == 'active'
    draft = svc._find_draft('decision_table', {'code': 'bundle_limit_table'})
    assert draft and draft['id'] != active_before['id']
    loaded = svc._load('decision_table', draft['id'])
    assert '新消息' in json.dumps(loaded['entries'], ensure_ascii=False)


def test_bundle_structure_uses_stable_error_codes():
    report = validate_bundle({
        'bundle_version': 99,
        'kind': 'wrong',
        'tables': [],
        'definitions': [],
        'unknown': 1,
    })
    joined = '\n'.join(report['errors'])
    assert '[RULE_MODEL_BUNDLE_UNSUPPORTED_VERSION]' in joined
    assert '[RULE_MODEL_BUNDLE_INVALID]' in joined


def test_bundle_cli_export_validate_and_import_dry_run(tmp_path, monkeypatch):
    from meta.core import db_backends as _p2_db
    from meta.tools import rule_model_bundle as cli
    from meta.tools.rule_model_bundle import main

    ds1, svc1 = _make_service(tmp_path, 'cli_src.db')
    svc1.save_draft('decision_table', _table_payload())
    out = tmp_path / 'bundle.json'
    ds2, svc2 = _make_service(tmp_path, 'cli_dst.db')
    if _p2_db.resolve_test_backend() == _p2_db.BACKEND_PG:
        # PG 无文件路径真源：按 --ds 路径映射回用例级 PG 数据源
        import os
        mapping = {os.path.normpath(str(tmp_path / 'cli_src.db')): ds1,
                   os.path.normpath(str(tmp_path / 'cli_dst.db')): ds2}
        monkeypatch.setattr(
            cli, '_data_source',
            lambda ds_path=None: mapping[os.path.normpath(str(ds_path))])
    assert main(['export', '--ds', str(tmp_path / 'cli_src.db'),
                 '--out', str(out)]) == 0
    assert out.exists()
    assert main(['validate', '--bundle', str(out)]) == 0

    assert main(['import', '--bundle', str(out),
                 '--ds', str(tmp_path / 'cli_dst.db')]) == 0
    assert not svc2._find_draft(
        'decision_table', {'code': 'bundle_limit_table'})
    assert main(['import', '--bundle', str(out),
                 '--ds', str(tmp_path / 'cli_dst.db'),
                 '--write-draft']) == 0
    assert svc2._find_draft('decision_table', {'code': 'bundle_limit_table'})


def test_bundle_validate_rejects_bad_payload_and_import_zero_write(tmp_path):
    ds, svc = _make_service(tmp_path)
    bad = {
        'bundle_version': 1,
        'kind': 'rule_model_bundle',
        'tables': [{
            'code': 'bad_table',
            'name': 'Bad',
            'object_id': 'contract_obligation',
            'decision_type': 'validation',
            'hit_policy': 'first',
            'entries': [{
                'seq': 1,
                'condition': {'field': 'amount', 'op': 'bad_op', 'value': 1},
                'output': {
                    'severity': 'error', 'message': 'x',
                    'disposition': 'block', 'code': 'X',
                },
            }],
        }],
        'definitions': [{
            'key': 'bundle.bad',
            'name': 'Bad',
            'source_kind': 'decision_table',
            'source_table_code': 'bad_table',
            'dependencies': [{'seq': 1, 'depends_on_key': 'missing.key'}],
        }],
    }
    report = validate_bundle(bad)
    assert report['errors']
    result = import_bundle(svc, bad)
    assert result['status'] == 'invalid'
    assert result['errors']
    assert not svc._active_rows('decision_table', {'code': 'bad_table'})
    assert not svc._find_draft('decision_table', {'code': 'bad_table'})

# --- P2 PG 兼容（批 73）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
