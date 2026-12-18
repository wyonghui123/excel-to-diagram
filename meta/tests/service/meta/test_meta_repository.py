# -*- coding: utf-8 -*-
"""[P4-1 2026-11-23] MetaRepository 用例（spec-bo-generalization-p4 §5 G3）。"""
import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.meta_repository import MetaRepository, MetaRepositoryError
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache
from meta.tests.shared import meta_repository_fixtures as fixtures

TENANT = 7


@pytest.fixture()
def conn():
    reset_tenant_column_cache(fixtures.TABLE)
    connection = fixtures.new_connection()
    yield connection
    connection.close()
    reset_tenant_column_cache(fixtures.TABLE)


@pytest.fixture()
def repo(conn):
    return MetaRepository(conn, 'delivery')


def test_table_and_columns_resolved_from_yaml(repo):
    assert repo.table == fixtures.TABLE
    assert repo.column('delivery_no') == 'delivery_no'
    assert 'status' in repo.columns()
    with pytest.raises(MetaRepositoryError) as excinfo:
        repo.column('not_declared')
    assert excinfo.value.code == 'META_COLUMN_UNDECLARED'


def test_insert_injects_tenant_and_normalizes_keys(repo, conn):
    with tenant_scope(TENANT):
        new_id = repo.insert({'delivery_no': 'D-NEW', 'status': 'draft'})

    assert new_id > 0
    row = fixtures.row_of(conn, new_id)
    assert row['tenant_id'] == TENANT
    assert row['delivery_no'] == 'D-NEW'


def test_insert_rejects_undeclared_column(repo):
    with pytest.raises(MetaRepositoryError) as excinfo:
        repo.insert({'delivery_no': 'D-X', 'ghost_column': 1})
    assert excinfo.value.code == 'META_COLUMN_UNDECLARED'
    assert excinfo.value.field_name == 'ghost_column'


def test_fetch_applies_tenant_scope(repo):
    with tenant_scope(TENANT):
        assert repo.fetch(1)['delivery_no'] == 'D-OWN'
        assert repo.fetch(2) is None


def test_update_allowed_only_declared(repo, conn):
    with tenant_scope(TENANT):
        assert repo.update_allowed(1, {'status': 'arrived'}) is True
        with pytest.raises(MetaRepositoryError):
            repo.update_allowed(1, {'ghost_column': 'x'})

    assert fixtures.row_of(conn, 1)['status'] == 'arrived'


def test_query_appends_tenant_filter(repo):
    with tenant_scope(TENANT):
        rows = repo.query(order_by='id')
    assert [row['id'] for row in rows] == [1]


def test_query_supports_offset(repo):
    with tenant_scope(TENANT):
        assert repo.query(order_by='id', limit=1, offset=1) == []


# ── [P4-5b-3] 审计写入 ────────────────────────────────────────────


class _Recorder:
    calls = []

    def __init__(self, data_source):
        self.data_source = data_source

    def log(self, object_type, object_id, action, **kwargs):
        _Recorder.calls.append((object_type, object_id, action, kwargs))
        return True


@pytest.fixture()
def audit_recorder(monkeypatch):
    _Recorder.calls = []
    monkeypatch.setattr('meta.services.audit_service.AuditService', _Recorder)
    monkeypatch.setattr('meta.core.datasource.resolve_audit_data_source',
                        lambda data_source: data_source)
    return _Recorder


def test_update_allowed_writes_field_audit(repo, audit_recorder):
    with tenant_scope(TENANT):
        repo.update_allowed(1, {'status': 'arrived'})

    captured = {call[3]['field_name']: (call[3]['old_value'], call[3]['new_value'])
                for call in audit_recorder.calls}
    assert captured == {'status': ('draft', 'arrived')}
    assert {call[2] for call in audit_recorder.calls} == {'crud_update'}


def test_insert_writes_create_audit(repo, audit_recorder):
    with tenant_scope(TENANT):
        repo.insert({'delivery_no': 'D-AUD', 'status': 'draft'})

    names = {call[3]['field_name'] for call in audit_recorder.calls}
    assert {'delivery_no', 'status'} <= names
    assert {call[2] for call in audit_recorder.calls} == {'crud_create'}


def test_audit_false_skips_writes(repo, audit_recorder):
    with tenant_scope(TENANT):
        repo.update_allowed(1, {'status': 'arrived'}, audit=False)
    assert audit_recorder.calls == []


# ── [G-E] 基础能力：now / transaction / batch_insert ──────────────


def test_now_uses_platform_timestamp_format():
    stamp = MetaRepository.now()
    assert len(stamp) == 19
    assert stamp[4] == '-' and stamp[10] == ' ' and stamp[13] == ':'


def test_transaction_rolls_back_on_exception(repo):
    with tenant_scope(TENANT):
        with pytest.raises(RuntimeError):
            with repo.transaction():
                repo.insert({'delivery_no': 'D-RB', 'status': 'draft'},
                            audit=False)
                raise RuntimeError('boom')
        assert repo.query('delivery_no = ?', ['D-RB']) == []


def test_batch_insert_returns_ids_in_order(repo, conn):
    with tenant_scope(TENANT):
        ids = repo.batch_insert([
            {'delivery_no': 'D-B1', 'status': 'draft'},
            {'delivery_no': 'D-B2', 'status': 'draft'},
        ], audit=False)
    assert len(ids) == 2 and ids[0] < ids[1]
    assert [fixtures.row_of(conn, item)['delivery_no'] for item in ids] == [
        'D-B1', 'D-B2']


def test_batch_insert_empty_returns_empty(repo):
    assert repo.batch_insert([]) == []

