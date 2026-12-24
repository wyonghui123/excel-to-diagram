# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: B1-4 租户隔离单测，内存库自建 parties/items/collab_identity_alias（不触碰共享库）
"""[B1-4 2026-12-23] 查重 / 外部身份 / 业务键唯一校验：租户隔离 + fail-closed。"""
import types

import pytest
from flask import Flask

from meta.api.bo import actions as bo_actions
from meta.core import collab_identity as ci
from meta.core import master_data as md
from meta.core.action_executor import ActionExecutor
from meta.core.tenant_context import tenant_scope
from meta.core.tenant_sql_guard import reset_tenant_column_cache


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cur


def _make_ds():
    from meta.tests import test_db_support as _tds

    conn = _tds.new_compat_conn('master_data_tenant.db')
    conn.executescript("""
        CREATE TABLE parties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            uid TEXT,
            code TEXT,
            name TEXT,
            tenant_id INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT,
            tenant_id INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE collab_identity_alias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alias_type TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'local',
            alias_value TEXT NOT NULL,
            alias_normalized TEXT NOT NULL,
            uid TEXT,
            object_type TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            reason TEXT,
            created_at TEXT NOT NULL,
            tenant_id INTEGER NOT NULL DEFAULT 1
        );
    """)
    reset_tenant_column_cache()
    return _DS(conn)


class _ProbeCursor:
    def fetchall(self):
        return [(0, 'tenant_id')]


class _BrokenDS:
    def query(self, sql, params=None):
        raise RuntimeError('db down')

    def execute(self, sql, params=None):
        if 'table_info' in sql or 'information_schema.columns' in sql:
            return _ProbeCursor()
        raise RuntimeError('db down')


def _group():
    return types.SimpleNamespace(field_ids=['code'], key_id='code')


def _patch_unique(monkeypatch):
    monkeypatch.setattr(md, 'resolve_unique_keys', lambda _m: [_group()])
    monkeypatch.setattr(md, 'resolve_lookup_keys', lambda _m: [])
    monkeypatch.setattr(md, 'group_db_columns', lambda _m, _g: ['code'])


def test_check_duplicates_tenant_isolation(monkeypatch):
    _patch_unique(monkeypatch)
    ds = _make_ds()
    ds.execute('INSERT INTO parties (uid, code, name, tenant_id) VALUES (?,?,?,?)',
               ['U-1', 'P1', '甲', 1])
    ds.execute('INSERT INTO parties (uid, code, name, tenant_id) VALUES (?,?,?,?)',
               ['U-2', 'P1', '乙', 2])
    ds.execute('INSERT INTO parties (uid, code, name, tenant_id) VALUES (?,?,?,?)',
               ['U-3', 'P2', '甲二', 1])
    meta = types.SimpleNamespace(table_name='parties')

    with tenant_scope(1):
        res = md.check_duplicates(meta, {'code': 'P1'}, data_source=ds)
        assert res.decision == 'block'
        assert res.hits[0].object_id == 1
        # 仅他租户存在的键 → 本租户 clear
        assert md.check_duplicates(meta, {'code': 'CROSS'}, data_source=ds).decision == 'clear'

    ds.execute('INSERT INTO parties (uid, code, name, tenant_id) VALUES (?,?,?,?)',
               ['U-4', 'P3', '乙三', 2])
    with tenant_scope(2):
        res = md.check_duplicates(meta, {'code': 'P1'}, data_source=ds)
        assert res.hits[0].object_id == 2
        # 租户 1 独有的 P2 对租户 2 不可见
        assert md.check_duplicates(meta, {'code': 'P2'}, data_source=ds).decision == 'clear'


def test_check_duplicates_fail_closed(monkeypatch):
    _patch_unique(monkeypatch)
    monkeypatch.setattr(md, '_default_data_source', lambda: None)
    meta = types.SimpleNamespace(table_name='parties')
    with pytest.raises(md.DuplicateCheckError):
        md.check_duplicates(meta, {'code': 'P1'}, data_source=None)
    with pytest.raises(md.DuplicateCheckError) as exc_info:
        md.check_duplicates(meta, {'code': 'P1'}, data_source=_BrokenDS())
    assert isinstance(exc_info.value.__cause__, RuntimeError)


def test_duplicate_check_api_returns_503(monkeypatch):
    meta = types.SimpleNamespace(
        id='party', table_name='parties', fields=[],
        get_field=lambda fid: object() if fid == 'code' else None)

    def _boom(*_a, **_k):
        raise md.DuplicateCheckError('db down')

    monkeypatch.setattr(md, 'check_duplicates', _boom)
    monkeypatch.setattr(
        bo_actions, 'registry',
        types.SimpleNamespace(get=lambda object_type: meta))
    monkeypatch.setattr(bo_actions, '_get_data_source', lambda: None)
    view = bo_actions.duplicate_check_bo
    view = getattr(view, '__wrapped__', view)
    app = Flask(__name__)
    with app.test_request_context(
            '/api/v2/bo/party/duplicate-check', method='POST',
            json={'candidate': {'code': 'P1'}}):
        payload = view('party')
    response, status = payload if isinstance(payload, tuple) else (payload, 200)
    assert status == 503
    assert response.get_json()['error_code'] == 'DUPLICATE_CHECK_UNAVAILABLE'


def test_collab_identity_tenant_isolation_and_stamping():
    ds = _make_ds()
    with tenant_scope(1):
        ci.write_uid_alias(ds, alias_uid='alias-1', canonical_uid='canon-1',
                           object_type='party')
        assert ds.conn.execute(
            'SELECT tenant_id FROM collab_identity_alias').fetchone()[0] == 1
        assert ci.resolve_uid_alias(ds, 'alias-1') == 'canon-1'
        assert len(ci.list_uid_aliases(ds, 'canon-1')) == 1
    with tenant_scope(2):
        assert ci.resolve_uid_alias(ds, 'alias-1') is None
        assert ci.list_uid_aliases(ds, 'canon-1') == []
        assert ci.get_active_or_latest(ds, ci.ALIAS_UID, ci.LOCAL_SCOPE,
                                       ci.normalize('alias-1')) is None
        assert ci.retire_uid_alias(ds, 'alias-1') == 0
    with tenant_scope(1):
        assert ci.retire_uid_alias(ds, 'alias-1') == 1


def _item_meta():
    field = types.SimpleNamespace(
        id='code', db_column='code', name='编码',
        semantics=types.SimpleNamespace(business_key=True, virtual=False),
        storage=types.SimpleNamespace(value='db'))
    return types.SimpleNamespace(
        table_name='items', fields=[field],
        get_field=lambda fid: field if fid == 'code' else None)


def test_action_executor_business_key_tenant_scoped(monkeypatch):
    from meta.core import business_key_resolver as bkr
    monkeypatch.setattr(bkr, 'resolve_unique_keys', lambda _m: [_group()])
    ds = _make_ds()
    ds.execute('INSERT INTO items (code, tenant_id) VALUES (?, ?)', ['A-1', 1])
    executor = ActionExecutor.__new__(ActionExecutor)
    executor.ds = ds
    meta = _item_meta()
    with tenant_scope(2):
        assert executor._validate_business_key_uniqueness(meta, {'code': 'A-1'}) is None
    with tenant_scope(1):
        assert executor._validate_business_key_uniqueness(meta, {'code': 'A-1'}) is not None


def test_action_executor_uniqueness_fail_closed(monkeypatch):
    from meta.core import business_key_resolver as bkr
    monkeypatch.setattr(bkr, 'resolve_unique_keys', lambda _m: [_group()])
    executor = ActionExecutor.__new__(ActionExecutor)
    executor.ds = _BrokenDS()
    with pytest.raises(RuntimeError):
        executor._validate_business_key_uniqueness(_item_meta(), {'code': 'A-1'})
