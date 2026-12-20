# -*- coding: utf-8 -*-
"""T4: 审批通过后同事务履约（包装 approve handler + BO 拦截器）。

验收口径（tasks-hcm-self-service-portal T4）：
  ① 通过 → 人员表新序列 + 明细 applied；
  ② 非 HR 目录项不触发；
  ③ 履约失败 → 异常上抛（由决策事务回滚，任务保持待办）。
"""
# ALLOW_RAW_SQL: 本测试用隔离临时库直接建表与造数，验证履约事务与幂等。

import json
import sqlite3
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from meta.core.action_context import ActionResult, ActionContext
from meta.core.bo_action_registry import BusinessActionMeta
from meta.services.self_service_fulfill_interceptor import (
    SelfServiceFulfillInterceptor,
    fulfill_approved_request,
    hr_catalog_code,
    wrap_service_request_approve,
)

pytestmark = pytest.mark.unit

_SCHEMA = (
    """
    CREATE TABLE person_contacts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        contact_type VARCHAR(32) NOT NULL,
        value VARCHAR(512) NOT NULL,
        country_code VARCHAR(8),
        is_primary INTEGER DEFAULT 0,
        is_verified INTEGER DEFAULT 0,
        effective_start_date DATETIME NOT NULL,
        effective_end_date DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE service_catalog_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code VARCHAR(64) NOT NULL,
        name VARCHAR(200) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'active',
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE service_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_no VARCHAR(50),
        title VARCHAR(300) NOT NULL,
        status VARCHAR(16) NOT NULL DEFAULT 'draft',
        priority VARCHAR(16) DEFAULT 'medium',
        requester_org_id INTEGER NOT NULL,
        provider_org_id INTEGER NOT NULL,
        requester_party_id INTEGER,
        need_date DATETIME,
        description TEXT,
        closed_at DATETIME,
        created_at DATETIME,
        updated_at DATETIME,
        version INTEGER DEFAULT 0,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE service_request_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_id INTEGER NOT NULL,
        line_no INTEGER NOT NULL DEFAULT 1,
        line_type VARCHAR(16) DEFAULT 'service',
        catalog_item_id INTEGER,
        description TEXT,
        status VARCHAR(16) DEFAULT 'open',
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE person_change_request_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        request_line_id INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        target_object VARCHAR(32) NOT NULL,
        target_id INTEGER,
        change_action VARCHAR(16) NOT NULL,
        field_name VARCHAR(64),
        new_value TEXT,
        base_version INTEGER,
        apply_status VARCHAR(16) NOT NULL DEFAULT 'pending',
        applied_at DATETIME,
        remark TEXT,
        created_at DATETIME,
        updated_at DATETIME,
        tenant_id INTEGER NOT NULL DEFAULT 1
    )
    """,
)

_NEW_CONTACT = {
    'contact_type': 'mobile',
    'value': '13700001111',
    'is_primary': True,
}


class ConnAdapter:
    """最小数据源桩（与 T3b 一致）：query/execute/insert/update/transaction。"""

    def __init__(self, conn):
        self._conn = conn
        self._depth = 0
        self._columns = {}

    def _cols(self, table):
        if table not in self._columns:
            rows = self.execute('PRAGMA table_info("%s")' % table).fetchall()
            self._columns[table] = {row[1] for row in rows}
        return self._columns[table]

    def query(self, sql, params=None):
        cur = self._conn.execute(sql, tuple(params or ()))
        names = [item[0] for item in (cur.description or [])]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self._conn.execute(sql, tuple(params or ()))

    def insert(self, table, data):
        data = dict(data)
        if 'tenant_id' in self._cols(table) and 'tenant_id' not in data:
            data['tenant_id'] = 1
        columns = list(data)
        sql = 'INSERT INTO %s (%s) VALUES (%s)' % (
            table, ', '.join(columns), ', '.join('?' * len(columns)))
        return self._conn.execute(
            sql, [data[name] for name in columns]).lastrowid

    def update(self, table, id_value, data):
        data = dict(data)
        assignments = ', '.join('%s = ?' % name for name in data)
        self._conn.execute(
            'UPDATE %s SET %s WHERE id = ?' % (table, assignments),
            [data[name] for name in data] + [id_value])
        return True

    @contextmanager
    def transaction(self):
        top = self._depth == 0
        if top:
            self._conn.execute('BEGIN')
        name = 'sp_%d' % self._depth
        self._conn.execute('SAVEPOINT %s' % name)
        self._depth += 1
        try:
            yield self
        except Exception:
            self._depth -= 1
            self._conn.execute('ROLLBACK TO %s' % name)
            self._conn.execute('RELEASE %s' % name)
            if top:
                self._conn.rollback()
            raise
        self._depth -= 1
        self._conn.execute('RELEASE %s' % name)
        if top:
            self._conn.commit()


class StubRegistry:
    """只提供 get 的注册表桩，避免污染全局单例。"""

    def __init__(self, meta):
        self._meta = meta

    def get(self, action_id):
        return self._meta if action_id == 'service_request.approve' else None


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from meta.core.models import registry
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    from meta.services import attachment_storage

    if not registry._initialized:
        register_from_directory(get_yaml_schema_dir())

    from meta.tests import test_db_support as _tds
    conn = _tds.new_compat_conn('fulfill.db')
    for ddl in _SCHEMA:
        conn.execute(ddl)
    conn.commit()
    monkeypatch.setenv('ATTACHMENT_STORAGE_ROOT', str(tmp_path / 'uploads'))
    attachment_storage.reset()
    ds = ConnAdapter(conn)
    yield ds, conn
    conn.close()


def _seed_request(conn, *, code='HR_PROFILE_CHANGE', status='approved',
                  change=None):
    conn.execute(
        'INSERT INTO service_catalog_items (code, name) VALUES (?, ?)',
        (code, '目录项'))
    catalog_id = conn.execute(
        'SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        """
        INSERT INTO service_requests (
            request_no, title, status, requester_org_id, provider_org_id,
            requester_party_id, version
        ) VALUES (?, ?, ?, 7, 9, 101, 0)
        """,
        ('SR0001', '自助申请', status))
    request_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        """
        INSERT INTO service_request_lines (
            request_id, line_no, catalog_item_id, status
        ) VALUES (?, 1, ?, 'open')
        """,
        (request_id, catalog_id))
    line_id = conn.execute('SELECT last_insert_rowid()').fetchone()[0]
    conn.execute(
        """
        INSERT INTO person_change_request_lines (
            request_line_id, seq, target_object, change_action, new_value
        ) VALUES (?, 1, 'person_contact', 'create', ?)
        """,
        (line_id, json.dumps(change or _NEW_CONTACT, ensure_ascii=False)))
    conn.commit()
    return request_id


def _status(conn, request_id):
    return conn.execute(
        'SELECT status FROM service_requests WHERE id = ?',
        (request_id,)).fetchone()[0]


def _contacts(conn):
    return conn.execute(
        'SELECT person_id, contact_type, value FROM person_contacts'
    ).fetchall()


def _details(conn):
    return conn.execute(
        'SELECT apply_status FROM person_change_request_lines').fetchall()


def _approve_meta():
    return BusinessActionMeta(
        action_id='service_request.approve',
        handler=lambda params, context=None: {
            'success': True, 'data': {'new_status': 'approved'}},
        object_type='service_request')


def _ds_patch(monkeypatch, ds):
    monkeypatch.setattr(
        'meta.core.action_audit.resolve_action_data_source', lambda: ds)


# --------------------------------------------------------------- 包装 approve

def test_wrap_approve_fulfills_in_same_transaction(env, monkeypatch):
    ds, conn = env
    _ds_patch(monkeypatch, ds)
    request_id = _seed_request(conn)
    meta = _approve_meta()
    assert wrap_service_request_approve(StubRegistry(meta)) is True

    with ds.transaction():
        result = meta.handler({'id': request_id})

    assert result['data']['new_status'] == 'completed'
    assert _status(conn, request_id) == 'completed'
    assert _contacts(conn) == [(101, 'mobile', '13700001111')]
    assert _details(conn) == [('applied',)]


def test_wrap_approve_skips_non_hr_catalog(env, monkeypatch):
    ds, conn = env
    _ds_patch(monkeypatch, ds)
    request_id = _seed_request(conn, code='IT_EQUIPMENT')
    meta = _approve_meta()
    assert wrap_service_request_approve(StubRegistry(meta)) is True

    with ds.transaction():
        result = meta.handler({'id': request_id})

    assert result['data']['new_status'] == 'approved'
    assert _status(conn, request_id) == 'approved'
    assert _contacts(conn) == []
    assert _details(conn) == [('pending',)]


def test_wrap_approve_is_idempotent(env):
    ds, conn = env
    meta = _approve_meta()
    registry = StubRegistry(meta)
    assert wrap_service_request_approve(registry) is True
    assert wrap_service_request_approve(registry) is False


def test_wrap_approve_propagates_failure_and_rolls_back(env, monkeypatch):
    ds, conn = env
    _ds_patch(monkeypatch, ds)
    request_id = _seed_request(conn)

    def boom(*args, **kwargs):
        ds.insert('person_contacts', {
            'person_id': 101, 'contact_type': 'mobile', 'value': '1',
            'effective_start_date': '2026-12-09'})
        raise RuntimeError('fulfill failed')

    monkeypatch.setattr(
        'meta.services.employee_self_service_service.fulfill_request', boom)
    meta = _approve_meta()
    assert wrap_service_request_approve(StubRegistry(meta)) is True

    with pytest.raises(RuntimeError):
        with ds.transaction():
            meta.handler({'id': request_id})

    # SAVEPOINT 回滚 = decision_effect 事务回滚：无残留、状态不变
    assert _contacts(conn) == []
    assert _status(conn, request_id) == 'approved'
    assert _details(conn) == [('pending',)]


def test_wrap_approve_skips_dry_run(env, monkeypatch):
    ds, conn = env
    _ds_patch(monkeypatch, ds)
    request_id = _seed_request(conn)
    meta = BusinessActionMeta(
        action_id='service_request.approve',
        handler=lambda params, context=None: {
            'success': True, 'data': {'new_status': 'approved',
                                      'dry_run': True}},
        object_type='service_request')
    assert wrap_service_request_approve(StubRegistry(meta)) is True

    result = meta.handler({'id': request_id})

    assert result['data']['new_status'] == 'approved'
    assert _status(conn, request_id) == 'approved'
    assert _contacts(conn) == []


# --------------------------------------------------------------- 辅助函数

def test_hr_catalog_code_and_fulfill_skip_non_hr(env):
    ds, conn = env
    request_id = _seed_request(conn, code='IT_EQUIPMENT')
    assert hr_catalog_code(ds, request_id) is None
    assert fulfill_approved_request(ds, request_id) is None


# --------------------------------------------------------------- 拦截器

def _context(ds, request_id, *, params=None, old_status='submitted',
             success=True, action='crud_update', object_id='service_request'):
    return ActionContext(
        meta_object=SimpleNamespace(id=object_id),
        action=action,
        params=params if params is not None else {
            'id': request_id, 'status': 'approved'},
        data_source=ds,
        old_data={'id': request_id, 'status': old_status},
        result=ActionResult(success=success),
    )


def test_interceptor_after_action_fulfills(env):
    ds, conn = env
    request_id = _seed_request(conn)
    interceptor = SelfServiceFulfillInterceptor()
    context = _context(ds, request_id)

    assert interceptor.should_execute(context) is True
    interceptor.after_action(context)

    assert _status(conn, request_id) == 'completed'
    assert _contacts(conn) == [(101, 'mobile', '13700001111')]
    assert _details(conn) == [('applied',)]


def test_interceptor_after_action_is_idempotent(env):
    ds, conn = env
    request_id = _seed_request(conn)
    interceptor = SelfServiceFulfillInterceptor()

    interceptor.after_action(_context(ds, request_id))
    interceptor.after_action(_context(ds, request_id))

    assert len(_contacts(conn)) == 1
    assert _status(conn, request_id) == 'completed'


def test_interceptor_skips_when_status_not_approved(env):
    ds, conn = env
    request_id = _seed_request(conn, status='submitted')

    SelfServiceFulfillInterceptor().after_action(
        _context(ds, request_id, params={'id': request_id,
                                         'status': 'submitted'}))

    assert _status(conn, request_id) == 'submitted'
    assert _contacts(conn) == []


def test_interceptor_skips_when_old_status_already_approved(env):
    ds, conn = env
    request_id = _seed_request(conn)

    SelfServiceFulfillInterceptor().after_action(
        _context(ds, request_id, old_status='approved'))

    assert _status(conn, request_id) == 'approved'
    assert _contacts(conn) == []


def test_interceptor_skips_when_result_failed(env):
    ds, conn = env
    request_id = _seed_request(conn)

    SelfServiceFulfillInterceptor().after_action(
        _context(ds, request_id, success=False))

    assert _status(conn, request_id) == 'approved'
    assert _contacts(conn) == []


def test_interceptor_should_execute_scope(env):
    ds, conn = env
    interceptor = SelfServiceFulfillInterceptor()

    assert interceptor.should_execute(
        _context(ds, 1, object_id='service_request')) is True
    assert interceptor.should_execute(
        _context(ds, 1, object_id='purchase_order')) is False
    assert interceptor.should_execute(
        _context(ds, 1, action='crud_create')) is False
    assert interceptor.priority == 53


# --- P2 PG 兼容（批 54）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        # SQLite 后端保持基线行为（不预建种子、不切租户上下文）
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
