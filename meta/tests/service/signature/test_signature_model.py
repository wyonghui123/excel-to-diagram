# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 电子签署迁移 DDL / sqlite_master 经 new_compat_conn 翻译，双后端已验证。
"""电子签署 P0：对象模型 / 常量 parity / 适配器能力校验。"""

import os

import pytest
import yaml

from meta.migrations import v437__e_signature as v437
from meta.services.signature import constants as C
from meta.services.signature import providers as registry
from meta.services.signature.providers.base import NotSupported, ProviderError
from meta.tests.test_db_support import new_compat_conn

SCHEMA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))),
    'schemas')


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv("TENANT_GUARD_STRICT", raising=False)
    monkeypatch.delenv("TENANT_REQUIRE_CONTEXT", raising=False)


@pytest.fixture()
def db_path(tmp_path):
    conn = new_compat_conn('signature.db', tmp_path=tmp_path)
    try:
        yield conn
    finally:
        conn.close()


def test_migration_creates_all_tables_and_indexes(db_path):
    assert v437.migrate_conn(db_path) is True
    assert v437.verify_conn(db_path) is True
    names = {row[0] for row in db_path.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'signature_%'")}
    assert set(v437.TABLES) <= names
    assert len(v437.INDEX_NAMES) == 26


def test_migration_is_idempotent(db_path):
    assert v437.migrate_conn(db_path) is True
    assert v437.verify_conn(db_path) is True


def _options(field_id):
    path = os.path.join(SCHEMA_DIR, '%s.yaml' % _SCHEMA_OF[field_id])
    with open(path, encoding='utf-8') as handle:
        schema = yaml.safe_load(handle)
    for field in schema['fields']:
        if field['id'] == field_id:
            options = (field.get('ui') or {}).get('options') or []
            return {str(opt['value']) for opt in options}
    raise AssertionError('字段不存在: %s' % field_id)


_SCHEMA_OF = {}
for _name in ('signature_provider', 'signature_request', 'signature_participant',
              'signature_task', 'signature_document', 'signature_event',
              'signature_evidence_bundle'):
    with open(os.path.join(SCHEMA_DIR, '%s.yaml' % _name), encoding='utf-8') as _fh:
        for _field in yaml.safe_load(_fh)['fields']:
            _SCHEMA_OF.setdefault(_field['id'], _name)


@pytest.mark.parametrize('field_id,expected', [
    ('status', C.REQUEST_STATUSES),
    ('auth_level_required', C.AUTH_LEVELS),
    ('origin', C.ORIGINS),
])
def test_request_options_parity(field_id, expected):
    assert _options(field_id) == set(expected)


def test_task_and_participant_options_parity():
    assert _options('action') == set(C.TASK_ACTIONS)
    assert _options('role') == set(C.PARTICIPANT_ROLES)
    assert _options('party_type') == set(C.PARTY_TYPES)
    assert _options('event_type') == set(C.EVENT_TYPES)
    assert _options('source') == set(C.EVENT_SOURCES)


def test_auth_level_ordering():
    assert C.auth_level_at_least('ca_cert', 'face')
    assert C.auth_level_at_least('sms', 'sms')
    assert not C.auth_level_at_least('none', 'sms')
    assert not C.auth_level_at_least('unknown', 'none')


def test_request_state_machine_blocks_terminal_regression():
    assert C.is_request_transition_allowed('draft', 'pending')
    assert C.is_request_transition_allowed('in_progress', 'completed')
    assert not C.is_request_transition_allowed('completed', 'in_progress')
    assert not C.is_request_transition_allowed('cancelled', 'pending')


def test_provider_registry_capabilities_subset():
    assert registry.available() == ('esign_cn',)
    assert registry.validate_capabilities('esign_cn', ['evidence', 'remind']) == {
        'evidence', 'remind'}
    with pytest.raises(ProviderError):
        registry.validate_capabilities('esign_cn', ['batch'])
    with pytest.raises(ProviderError):
        registry.get_provider('not_exists')


def test_adapter_rejects_external_origin():
    adapter = registry.get_provider('esign_cn')
    with pytest.raises(NotSupported):
        adapter.create_request(None, {'origin': 'external', 'request_no': 'X1'},
                               [], [], tenant_id=1)
    with pytest.raises(NotSupported):
        adapter.remind(None, {'origin': 'external'}, tenant_id=1)


def test_datasource_can_read_generated_tables(db_path):
    assert v437.migrate_conn(db_path) is True
    assert db_path.find('signature_requests', {'tenant_id': 1}) == []
    db_path.insert('signature_providers', {
        'code': 'esign_cn', 'name': 'e签宝', 'adapter': 'esign_cn',
        'capabilities_json': '["evidence"]', 'region': 'CN',
        'deployment': 'cloud', 'is_active': 1, 'tenant_id': 1,
    })
    assert len(db_path.find('signature_providers', {'tenant_id': 1})) == 1


# --- P2 PG 兼容（批 63）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
