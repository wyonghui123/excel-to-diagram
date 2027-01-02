# ALLOW_RAW_SQL: MP-T9 积分过期任务测试用内存 sqlite 直查/改账本、审计、参数表验证副作用
# ALLOW_SQLITE_SYNTAX: 双后端夹具：PG 走 new_compat_conn/build_omni_conn 隔离 schema（DDL 由 compat 翻译），SQLite 走内存库
# -*- coding: utf-8 -*-
"""MP-T9 积分过期任务测试：过期/FIFO/非 active/分页/失败隔离/dry-run/迁移/API/CLI。"""
from __future__ import annotations

import importlib.util
import io
import json
import sqlite3
from contextlib import redirect_stdout
from pathlib import Path

import pytest
from flask import Flask

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.api.member_api import init_services, member_bp  # noqa: E402
from meta.migrations import v593__omni_member_metadata as v593  # noqa: E402
from meta.migrations import v597__member_points_valid_days as v597  # noqa: E402
from meta.services.auth_middleware import token_blacklist_service  # noqa: E402
from meta.services.member_account_service import MemberAccountService  # noqa: E402
from meta.services.member_growth_service import MemberGrowthService  # noqa: E402
from meta.services.token_service import TokenService  # noqa: E402
from meta.tests import test_db_support as _tds  # noqa: E402
from meta.tests.omni.omni_fixtures import build_omni_conn  # noqa: E402
from meta.tests.shared.db_schema import create_audit_logs  # noqa: E402

AUTH = {'HTTP_AUTHORIZATION': 'Bearer member-test-token'}
BASE = '/api/member'
MOMENT = '2026-06-01 00:00:00'

MEMBER_EXT_DDL = """
CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(50) NOT NULL,
    name VARCHAR(200) NOT NULL,
    party_type VARCHAR(30) NOT NULL DEFAULT 'person',
    source VARCHAR(50),
    org_id INTEGER,
    status VARCHAR(20) NOT NULL DEFAULT 'active',
    tenant_id INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS person_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    party_id INTEGER NOT NULL,
    mobile VARCHAR(50),
    email VARCHAR(200),
    tenant_id INTEGER NOT NULL DEFAULT 1,
    created_at VARCHAR(30),
    created_by VARCHAR(50),
    updated_by VARCHAR(50)
);
"""


def _build_env():
    conn, ds = build_omni_conn(shared_profile=False)
    conn.execute('DROP TABLE IF EXISTS audit_logs')
    create_audit_logs(conn)
    conn.executescript(MEMBER_EXT_DDL)
    with redirect_stdout(io.StringIO()):
        v593.migrate_conn(conn)
    columns = {row[1] for row in conn.execute(
        'PRAGMA table_info(control_parameter_defs)')}
    if 'tenant_id' not in columns:
        conn.execute(
            'ALTER TABLE control_parameter_defs '
            'ADD COLUMN tenant_id INTEGER DEFAULT 1')
    with redirect_stdout(io.StringIO()):
        v597.migrate_conn(conn)
    return conn, ds


@pytest.fixture
def env():
    conn, ds = _build_env()
    yield conn, ds, MemberAccountService(ds), MemberGrowthService(ds)
    conn.close()


def _rows(conn, sql, params=()):
    cursor = conn.execute(sql, params)
    keys = [item[0] for item in cursor.description]
    return [dict(zip(keys, row)) for row in cursor.fetchall()]


def _json_extra(row):
    value = row['extra_data']
    return json.loads(value) if isinstance(value, str) else value


def _member(ds, phone='13800138801'):
    return MemberAccountService(ds).register(
        {'phone': phone, 'name': '过期会员'}, actor='tester')


def _earn(growth, member_id, points, biz_key, expires_at=None,
          occurred_at='2025-12-01 00:00:00'):
    payload = {
        'member_id': member_id, 'change_type': 'earn',
        'points_delta': points, 'growth_delta': points,
        'biz_key': biz_key, 'source_doc_type': 'manual',
        'occurred_at': occurred_at,
    }
    if expires_at is not None:
        payload['expires_at'] = expires_at
    return growth.post_entry(payload, actor='tester')['entry']['id']


def test_expire_due_batches_and_rerun_idempotent(env):
    conn, ds, _accounts, growth = env
    member = _member(ds, '13800138801')
    due_id = _earn(growth, member['id'], 80, 'exp:due', '2026-01-01 00:00:00')
    _earn(growth, member['id'], 50, 'exp:future', '2027-01-01 00:00:00')
    _earn(growth, member['id'], 20, 'exp:none')

    result = MemberGrowthService(ds).expire_points(MOMENT, actor=1)
    assert result['expired_count'] == 1
    assert result['total_points_expired'] == pytest.approx(80.0)
    assert result['failed'] == []
    assert result['skipped_inactive'] == 0
    assert result['scanned'] == 1
    assert result['finished'] is True
    assert result['dry_run'] is False
    assert result['last_cursor'] == due_id

    expire_rows = _rows(conn, "SELECT * FROM member_growth_ledgers "
                        "WHERE change_type = 'expire'")
    assert len(expire_rows) == 1
    row = expire_rows[0]
    assert row['biz_key'] == 'expire:%d' % due_id
    assert row['source_doc_type'] == 'expire_job'
    assert row['source_doc_id'] == due_id
    assert row['points_delta'] == pytest.approx(-80.0)
    assert row['growth_delta'] == pytest.approx(0.0)

    account = _rows(conn, 'SELECT points_balance, growth_total '
                    'FROM member_accounts WHERE id = ?', (member['id'],))[0]
    assert account['points_balance'] == pytest.approx(70.0)
    assert account['growth_total'] == pytest.approx(150.0)

    audits = _rows(conn, "SELECT * FROM audit_logs WHERE action = "
                   "'omni.member.points_expire_run'")
    assert len(audits) == 1
    assert audits[0]['object_type'] == 'member_growth_ledger'
    assert audits[0]['object_id'] == 0
    extra = _json_extra(audits[0])
    assert extra['scanned'] == 1
    assert extra['expired'] == 1
    assert extra['points'] == pytest.approx(80.0)
    assert extra['skipped_inactive'] == 0
    assert extra['failed'] == []
    assert extra['last_cursor'] == due_id
    assert extra['dry_run'] is False
    assert extra['cursor_finished'] is True

    rerun = MemberGrowthService(ds).expire_points(MOMENT, actor=1)
    assert rerun['expired_count'] == 0
    assert rerun['total_points_expired'] == pytest.approx(0.0)
    assert rerun['entries'] == []
    assert len(_rows(conn, "SELECT * FROM member_growth_ledgers "
                     "WHERE change_type = 'expire'")) == 1


def test_expire_respects_fifo_partial_consumption(env):
    conn, ds, _accounts, growth = env
    member = _member(ds, '13800138802')
    member_id = member['id']
    old_id = _earn(growth, member_id, 100, 'fifo:old',
                   '2026-01-01 00:00:00')
    new_id = _earn(growth, member_id, 50, 'fifo:new',
                   '2026-01-02 00:00:00')
    growth.post_entry({
        'member_id': member_id, 'change_type': 'redeem',
        'points_delta': -70, 'growth_delta': 0,
        'biz_key': 'fifo:redeem', 'source_doc_type': 'manual',
    }, actor='tester')

    result = MemberGrowthService(ds).expire_points(MOMENT, actor=1)
    assert result['expired_count'] == 2
    assert result['total_points_expired'] == pytest.approx(80.0)
    by_origin = {
        row['source_doc_id']: row['points_delta']
        for row in _rows(conn, "SELECT * FROM member_growth_ledgers "
                          "WHERE change_type = 'expire'")
    }
    assert by_origin[old_id] == pytest.approx(-30.0)
    assert by_origin[new_id] == pytest.approx(-50.0)
    account = _rows(conn, 'SELECT points_balance FROM member_accounts '
                    'WHERE id = ?', (member_id,))[0]
    assert account['points_balance'] == pytest.approx(0.0)


def test_expire_skips_inactive_members(env):
    conn, ds, _accounts, growth = env
    active = _member(ds, '13800138803')
    frozen = _member(ds, '13800138804')
    _earn(growth, active['id'], 60, 'inactive:active', '2026-01-01 00:00:00')
    _earn(growth, frozen['id'], 40, 'inactive:frozen', '2026-01-01 00:00:00')
    conn.execute("UPDATE member_accounts SET status = 'frozen' WHERE id = ?",
                 (frozen['id'],))

    result = MemberGrowthService(ds).expire_points(MOMENT, actor=1)
    assert result['scanned'] == 2
    assert result['skipped_inactive'] == 1
    assert result['expired_count'] == 1
    assert result['total_points_expired'] == pytest.approx(60.0)
    expire_rows = _rows(conn, "SELECT * FROM member_growth_ledgers "
                        "WHERE change_type = 'expire'")
    assert len(expire_rows) == 1
    assert expire_rows[0]['member_id'] == active['id']
    audit = _rows(conn, "SELECT * FROM audit_logs WHERE action = "
                  "'omni.member.points_expire_run'")[0]
    assert _json_extra(audit)['skipped_inactive'] == 1


def test_expire_batch_paging_and_cursor_continuation(env):
    conn, ds, _accounts, growth = env
    ids = []
    for index in range(3):
        member = _member(ds, '1380013881%d' % index)
        ids.append(_earn(growth, member['id'], 10, 'page:%d' % index,
                         '2026-01-01 00:00:00'))
    service = MemberGrowthService(ds)

    page1 = service.expire_points(MOMENT, actor=1,
                                  batch_size=1, max_expire=1)
    assert page1['expired_count'] == 1
    assert page1['finished'] is False
    assert page1['last_cursor'] == ids[0]

    page2 = service.expire_points(MOMENT, actor=1, batch_size=1,
                                  max_expire=1, cursor=ids[0])
    assert page2['expired_count'] == 1
    assert page2['finished'] is False
    assert page2['last_cursor'] == ids[1]

    page3 = service.expire_points(MOMENT, actor=1, batch_size=10,
                                  cursor=ids[1])
    assert page3['expired_count'] == 1
    assert page3['finished'] is True
    assert page3['last_cursor'] == ids[2]

    expire_rows = _rows(conn, "SELECT * FROM member_growth_ledgers "
                        "WHERE change_type = 'expire'")
    assert len(expire_rows) == 3
    assert sorted(row['source_doc_id'] for row in expire_rows) == ids


def test_expire_isolates_single_entry_failure(env, monkeypatch):
    conn, ds, _accounts, growth = env
    first_member = _member(ds, '13800138820')
    second_member = _member(ds, '13800138821')
    first_id = _earn(growth, first_member['id'], 40, 'fail:first',
                     '2026-01-01 00:00:00')
    second_id = _earn(growth, second_member['id'], 30, 'fail:second',
                      '2026-01-01 00:00:00')
    original = MemberGrowthService._refresh_member

    def flaky(self, member, actor=None, downgrade_allowed=False):
        if int(member.get('id')) == first_member['id']:
            raise RuntimeError('boom')
        return original(self, member, actor=actor,
                        downgrade_allowed=downgrade_allowed)

    monkeypatch.setattr(MemberGrowthService, '_refresh_member', flaky)
    first = MemberGrowthService(ds).expire_points(MOMENT, actor=1)
    assert first['expired_count'] == 1
    assert first['total_points_expired'] == pytest.approx(30.0)
    assert len(first['failed']) == 1
    assert first['failed'][0]['origin_id'] == first_id
    assert 'RuntimeError' in first['failed'][0]['error']
    expire_rows = _rows(conn, "SELECT * FROM member_growth_ledgers "
                        "WHERE change_type = 'expire'")
    assert len(expire_rows) == 1
    assert expire_rows[0]['source_doc_id'] == second_id

    monkeypatch.setattr(MemberGrowthService, '_refresh_member', original)
    retry = MemberGrowthService(ds).expire_points(MOMENT, actor=1)
    assert retry['failed'] == []
    assert retry['expired_count'] == 1
    assert retry['total_points_expired'] == pytest.approx(40.0)
    assert len(_rows(conn, "SELECT * FROM member_growth_ledgers "
                     "WHERE change_type = 'expire'")) == 2


def test_expire_dry_run_previews_without_writing(env):
    conn, ds, _accounts, growth = env
    member = _member(ds, '13800138830')
    due_id = _earn(growth, member['id'], 25, 'dry:due',
                   '2026-01-01 00:00:00')
    _earn(growth, member['id'], 15, 'dry:future', '2027-01-01 00:00:00')

    result = MemberGrowthService(ds).expire_points(
        MOMENT, actor=1, dry_run=True)
    assert result['dry_run'] is True
    assert result['expired_count'] == 1
    assert result['total_points_expired'] == pytest.approx(25.0)
    assert result['entries'] == [{
        'origin_ledger_id': due_id, 'member_id': member['id'],
        'points': 25.0, 'dry_run': True,
    }]
    assert _rows(conn, "SELECT * FROM member_growth_ledgers "
                 "WHERE change_type = 'expire'") == []
    assert _rows(conn, "SELECT * FROM audit_logs WHERE action = "
                 "'omni.member.points_expire_run'") == []
    account = _rows(conn, 'SELECT points_balance FROM member_accounts '
                    'WHERE id = ?', (member['id'],))[0]
    assert account['points_balance'] == pytest.approx(40.0)


def test_v597_migration_verify_and_rollback(tmp_path):
    conn = _tds.new_compat_conn('v597.db', tmp_path=tmp_path)
    try:
        conn.executescript("""
        CREATE TABLE control_parameter_defs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT,
            domain TEXT, value_type TEXT, default_value TEXT, description TEXT,
            status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1,
            created_at TEXT
        );
        CREATE TABLE control_parameter_values (
            id INTEGER PRIMARY KEY AUTOINCREMENT, control_parameter_id INTEGER,
            org_id INTEGER, specificity_rank INTEGER DEFAULT 100, value TEXT,
            status TEXT DEFAULT 'active', tenant_id INTEGER DEFAULT 1
        );
        """)
        conn.commit()
        assert v597.verify_conn(conn) is False
        with redirect_stdout(io.StringIO()):
            v597.migrate_conn(conn)
        conn.commit()
        assert v597.verify_conn(conn) is True
        found = [tuple(row) for row in conn.execute(
            'SELECT domain, value_type, default_value, status, tenant_id '
            'FROM control_parameter_defs WHERE code = ?',
            ('member.points_valid_days',)).fetchall()]
        assert found == [('sales', 'int', '0', 'active', 1)]
        with redirect_stdout(io.StringIO()):
            v597.migrate_conn(conn)
        conn.commit()
        assert conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs WHERE code = ?',
            ('member.points_valid_days',)).fetchone()[0] == 1
        with redirect_stdout(io.StringIO()):
            assert v597.rollback_conn(conn) is True
        assert conn.execute(
            'SELECT COUNT(*) FROM control_parameter_defs').fetchone()[0] == 0
        assert v597.verify_conn(conn) is False
    finally:
        conn.close()


@pytest.fixture
def api(monkeypatch):
    conn, ds = _build_env()
    state = {
        'user': {
            'user_id': 1, 'id': 1, 'username': '1',
            'permissions': ['*'], 'token_version': 0,
        }
    }
    monkeypatch.setattr(
        TokenService, 'verify_token',
        staticmethod(lambda token: dict(state['user'])))
    monkeypatch.setattr(
        token_blacklist_service, 'is_blacklisted', lambda token: False)
    app = Flask(__name__)
    app.config.update(TESTING=True)
    init_services(ds)
    app.register_blueprint(member_bp)
    http = app.test_client()
    http.environ_base.update(AUTH)
    return http, conn, ds, state


def test_expire_api_permission_dry_run_and_execute(api):
    http, conn, ds, state = api
    member = _member(ds, '13800138840')
    due_id = _earn(MemberGrowthService(ds), member['id'], 30, 'api:due',
                   '2026-01-01 00:00:00')

    state['user']['permissions'] = ['member_growth_ledger:read']
    denied = http.post('%s/points/expire' % BASE, json={'moment': MOMENT})
    assert denied.status_code == 403

    state['user']['permissions'] = ['*']
    preview = http.post('%s/points/expire' % BASE,
                        json={'moment': MOMENT, 'dry_run': 'true'})
    assert preview.status_code == 200
    preview_data = preview.get_json()['data']
    assert preview_data['dry_run'] is True
    assert preview_data['expired_count'] == 1
    assert preview_data['total_points_expired'] == pytest.approx(30.0)
    assert preview_data['entries'][0]['origin_ledger_id'] == due_id
    assert _rows(conn, "SELECT * FROM member_growth_ledgers "
                 "WHERE change_type = 'expire'") == []
    assert _rows(conn, "SELECT * FROM audit_logs WHERE action = "
                 "'omni.member.points_expire_run'") == []

    executed = http.post('%s/points/expire' % BASE, json={'moment': MOMENT})
    assert executed.status_code == 200
    data = executed.get_json()['data']
    assert data['dry_run'] is False
    assert data['expired_count'] == 1
    assert data['entries'][0]['biz_key'] == 'expire:%d' % due_id
    expire_rows = _rows(conn, "SELECT * FROM member_growth_ledgers "
                        "WHERE change_type = 'expire'")
    assert len(expire_rows) == 1
    assert len(_rows(conn, "SELECT * FROM audit_logs WHERE action = "
                      "'omni.member.points_expire_run'")) == 1


def _load_cli_module():
    path = Path(__file__).resolve().parents[3] / 'scripts' / \
        'member_expire_points.py'
    spec = importlib.util.spec_from_file_location(
        'member_expire_points_cli', str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cli_run_json_success(monkeypatch, capsys):
    cli = _load_cli_module()
    captured = {}

    class FakeService:
        def __init__(self, ds):
            captured['ds'] = ds

        def expire_points(self, moment, **kwargs):
            captured['moment'] = moment
            captured['kwargs'] = kwargs
            return {
                'success': True, 'expired_count': 1,
                'total_points_expired': 10.0, 'entries': [],
                'scanned': 1, 'skipped_inactive': 0, 'failed': [],
                'last_cursor': 5, 'dry_run': True, 'finished': True,
            }

    import meta.services.member_growth_service as growth_module
    monkeypatch.setattr(growth_module, 'MemberGrowthService', FakeService)
    monkeypatch.setattr(cli, '_build_ds', lambda: 'fake-ds')

    code = cli.run(['--moment', MOMENT, '--batch-size', '50',
                    '--max-expire', '2', '--dry-run', '--cursor', '7',
                    '--actor', 'tester', '--json'])
    assert code == 0
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload['expired_count'] == 1
    assert payload['dry_run'] is True
    assert captured['ds'] == 'fake-ds'
    assert captured['moment'] == MOMENT
    assert captured['kwargs'] == {
        'actor': 'tester', 'batch_size': 50, 'max_expire': 2,
        'dry_run': True, 'cursor': '7',
    }


def test_cli_run_plain_summary(monkeypatch, capsys):
    cli = _load_cli_module()

    class FakeService:
        def __init__(self, ds):
            pass

        def expire_points(self, moment, **kwargs):
            return {'scanned': 3, 'expired_count': 2,
                    'total_points_expired': 70.0, 'skipped_inactive': 1,
                    'failed': [], 'finished': True, 'dry_run': False}

    import meta.services.member_growth_service as growth_module
    monkeypatch.setattr(growth_module, 'MemberGrowthService', FakeService)
    monkeypatch.setattr(cli, '_build_ds', lambda: 'ds')
    code = cli.run([])
    assert code == 0
    out = capsys.readouterr().out.strip()
    assert 'expired=2' in out
    assert 'failed=0' in out


def test_cli_run_returns_nonzero_when_failed(monkeypatch, capsys):
    cli = _load_cli_module()

    class FakeService:
        def __init__(self, ds):
            pass

        def expire_points(self, moment, **kwargs):
            return {'scanned': 1, 'expired_count': 0,
                    'total_points_expired': 0.0, 'skipped_inactive': 0,
                    'failed': [{'origin_id': 9, 'error': 'RuntimeError: x'}],
                    'finished': True, 'dry_run': False}

    import meta.services.member_growth_service as growth_module
    monkeypatch.setattr(growth_module, 'MemberGrowthService', FakeService)
    monkeypatch.setattr(cli, '_build_ds', lambda: 'ds')
    code = cli.run(['--json'])
    assert code == 1
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload['failed'][0]['origin_id'] == 9


def test_cli_run_reports_exception(monkeypatch, capsys):
    cli = _load_cli_module()

    class BoomService:
        def __init__(self, ds):
            pass

        def expire_points(self, moment, **kwargs):
            raise RuntimeError('db down')

    import meta.services.member_growth_service as growth_module
    monkeypatch.setattr(growth_module, 'MemberGrowthService', BoomService)
    monkeypatch.setattr(cli, '_build_ds', lambda: 'ds')
    code = cli.run(['--json'])
    assert code == 1
    payload = json.loads(capsys.readouterr().out.strip())
    assert payload['success'] is False
    assert 'RuntimeError' in payload['error']
