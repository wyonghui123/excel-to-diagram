# ALLOW_SQLITE_SYNTAX: 批225 双后端化：SQLite 专有夹具/用例已显式 PG skip，保留 SQLite 基线路径
# ALLOW_RAW_SQL: 本文件直查/直写审计表与清理上下文表构造夹具，属服务级集成测试
# -*- coding: utf-8 -*-
"""PII 访问审计保留清理测试（子规格 D-PII-07 §7.3）。

覆盖:
  · v466 迁移 verify / rollback（回滚恢复无条件 DELETE 触发器）；
  · 无清理占位行时 DELETE 仍被触发器拒绝；
  · 单次删除硬上限 1000 行（跨租户合计）；
  · 默认 3 年保留期边界与可配置保留期；
  · 清理动作写 `action=query / purpose_code=retention_purge` 审计；
  · 多租户按租户隔离清理；
  · 写清理审计失败时整体回滚（fail-closed）；
  · 维护作业 handler 返回 TaskResult。
"""
import sqlite3
from datetime import datetime, timedelta

import pytest

from meta.core.sql_adapters import SQLiteAdapter
from meta.migrations.v466__access_audit_retention import (
    migrate as migrate_v466,
    verify as verify_v466,
    rollback as rollback_v466,
)
from meta.services.audit_retention_service import (
    DEFAULT_RETENTION_DAYS,
    MAX_BATCH_SIZE,
    purge_expired,
)

pytestmark = pytest.mark.unit

#: 固定“当前时刻”，让保留期边界可复现（与审计行真实写入时间解耦）
NOW = datetime(2026, 6, 1, 12, 0, 0)


def _prepare_retention_schema(path):
    """v464 + v466 迁移链（模板只跑一次）。"""
    sqlite3.connect(str(path)).close()
    from meta.migrations.v464__access_audit_log import migrate as migrate_v464

    assert migrate_v464(str(path)) is True
    assert migrate_v466(str(path)) is True


@pytest.fixture(scope="module")
def _retention_db_template(tmp_path_factory):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='审计保留迁移/清理用例以 sqlite3 文件库验证触发器与迁移脚本，PG profile 禁止 sqlite3')
    path = tmp_path_factory.mktemp("audit_retention_tpl") / 'retention.db'
    _prepare_retention_schema(path)
    return path


@pytest.fixture()
def db_path(tmp_path, _retention_db_template):
    """独立迁移后库副本（用例间完全隔离）。"""
    dest = tmp_path / 'retention.db'
    src = sqlite3.connect(str(_retention_db_template))
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return dest


@pytest.fixture()
def ds(db_path):
    adapter = SQLiteAdapter()
    adapter.connect(path=str(db_path))
    yield adapter
    adapter.disconnect()


def _seed(ds, created_at, tenant_id=1, action='pii_reveal'):
    return ds.insert('access_audit_logs', {
        'tenant_id': tenant_id,
        'user_id': 7,
        'user_name': 'tester',
        'action': action,
        'object_type': 'person_bank_account',
        'object_id': 100,
        'field_name': 'account_no',
        'purpose_code': 'payroll_processing',
        'reason': 'fixture',
        'result': 'success',
        'created_at': created_at,
    })


def _seed_many(ds, count, created_at, tenant_id=1):
    ds.batch_insert('access_audit_logs', [{
        'tenant_id': tenant_id,
        'user_id': 7,
        'user_name': 'tester',
        'action': 'pii_reveal',
        'object_type': 'person_bank_account',
        'object_id': 100,
        'field_name': 'account_no',
        'purpose_code': 'payroll_processing',
        'reason': 'fixture',
        'result': 'success',
        'created_at': created_at,
    } for _ in range(count)])


def _reveal_count(ds):
    rows = ds.query(
        "SELECT COUNT(*) AS n FROM access_audit_logs WHERE action = 'pii_reveal'")
    return int(rows[0]['n'])


def _purge_audits(ds):
    return ds.query(
        "SELECT * FROM access_audit_logs "
        "WHERE action = 'query' AND purpose_code = 'retention_purge' "
        "ORDER BY id")


# ── 迁移 ──────────────────────────────────────────────────────────────

def test_migration_verify(db_path):
    assert verify_v466(str(db_path))['ok'] is True


def test_migration_rollback_restores_unconditional_guard(db_path):
    assert rollback_v466(str(db_path)) is True
    assert verify_v466(str(db_path))['ok'] is False

    conn = sqlite3.connect(str(db_path))
    try:
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name='audit_purge_ctx'").fetchone()
        assert exists is None
        conn.execute(
            "INSERT INTO access_audit_logs "
            "(tenant_id, user_name, action, object_type, purpose_code, "
            " result, created_at) "
            "VALUES (1, 'x', 'pii_reveal', 'person_bank_account', "
            "'payroll_processing', 'success', '2020-01-01T00:00:00')")
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute('DELETE FROM access_audit_logs')
    finally:
        conn.close()


# ── 删除闸门 ──────────────────────────────────────────────────────────

def test_delete_rejected_without_purge_ctx(ds):
    _seed(ds, (NOW - timedelta(days=2000)).isoformat())
    with pytest.raises(Exception, match='append-only'):
        ds.execute('DELETE FROM access_audit_logs')
    assert _reveal_count(ds) == 1


def test_delete_allowed_with_purge_ctx(ds):
    _seed(ds, (NOW - timedelta(days=2000)).isoformat())
    ds.begin_transaction()
    try:
        ds.execute("INSERT OR REPLACE INTO audit_purge_ctx (id, opened_at) "
                   "VALUES (1, ?)", [NOW.isoformat()])
        ds.execute('DELETE FROM access_audit_logs')
        ds.execute('DELETE FROM audit_purge_ctx WHERE id = 1')
        ds.commit()
    except Exception:
        ds.rollback()
        raise
    assert _reveal_count(ds) == 0


# ── 保留期与批量上限 ──────────────────────────────────────────────────

def test_retention_boundary_default_three_years(ds):
    old = (NOW - timedelta(days=DEFAULT_RETENTION_DAYS + 1)).isoformat()
    fresh = (NOW - timedelta(days=DEFAULT_RETENTION_DAYS - 1)).isoformat()
    _seed(ds, old)
    _seed(ds, fresh)

    summary = purge_expired(ds, now=NOW)
    assert summary['deleted'] == 1
    assert summary['retention_days'] == DEFAULT_RETENTION_DAYS
    assert _reveal_count(ds) == 1


def test_retention_days_configurable(ds):
    _seed(ds, (NOW - timedelta(days=45)).isoformat())

    first = purge_expired(ds, now=NOW)
    assert first['deleted'] == 0

    second = purge_expired(ds, now=NOW, retention_days=30)
    assert second['deleted'] == 1
    assert second['retention_days'] == 30
    assert _reveal_count(ds) == 0


def test_single_run_capped_at_1000_rows(ds):
    _seed_many(ds, 1200, (NOW - timedelta(days=2000)).isoformat())

    summary = purge_expired(ds, now=NOW)
    assert summary['deleted'] == MAX_BATCH_SIZE == 1000
    assert _reveal_count(ds) == 200

    # 第二批清掉剩余 200 行
    second = purge_expired(ds, now=NOW)
    assert second['deleted'] == 200
    assert _reveal_count(ds) == 0


def test_batch_size_cannot_exceed_hard_cap(ds):
    _seed_many(ds, 1200, (NOW - timedelta(days=2000)).isoformat())

    summary = purge_expired(ds, now=NOW, batch_size=5000)
    assert summary['deleted'] == MAX_BATCH_SIZE
    assert _reveal_count(ds) == 200


# ── 清理审计 ──────────────────────────────────────────────────────────

def test_purge_writes_retention_audit(ds):
    _seed_many(ds, 3, (NOW - timedelta(days=2000)).isoformat())

    summary = purge_expired(ds, now=NOW)
    assert summary['deleted'] == 3

    audits = _purge_audits(ds)
    assert len(audits) == 1
    row = audits[0]
    assert row['tenant_id'] == 1
    assert row['user_id'] is None
    assert row['user_name'] == 'system'
    assert row['object_type'] == 'access_audit'
    assert row['result'] == 'success'
    assert row['reason'].startswith('deleted=3;')
    assert 'cutoff=%s' % summary['cutoff'] in row['reason']
    assert 'retention_days=%d' % DEFAULT_RETENTION_DAYS in row['reason']


# ── 多租户 ────────────────────────────────────────────────────────────

def test_purge_scoped_to_single_tenant(ds):
    old = (NOW - timedelta(days=2000)).isoformat()
    _seed_many(ds, 3, old, tenant_id=1)
    _seed_many(ds, 2, old, tenant_id=2)

    summary = purge_expired(ds, tenant_id=1, now=NOW)
    assert summary['deleted'] == 3
    assert summary['tenants'] == [{'tenant_id': 1, 'deleted': 3}]

    rows = ds.query(
        "SELECT tenant_id, COUNT(*) AS n FROM access_audit_logs "
        "WHERE action = 'pii_reveal' GROUP BY tenant_id ORDER BY tenant_id")
    assert [(r['tenant_id'], r['n']) for r in rows] == [(2, 2)]


def test_purge_all_tenants_respects_global_cap(ds):
    old = (NOW - timedelta(days=2000)).isoformat()
    _seed_many(ds, 700, old, tenant_id=1)
    _seed_many(ds, 700, old, tenant_id=2)

    summary = purge_expired(ds, now=NOW)
    assert summary['deleted'] == MAX_BATCH_SIZE
    assert len(summary['tenants']) == 2
    assert sum(item['deleted'] for item in summary['tenants']) == MAX_BATCH_SIZE
    assert _reveal_count(ds) == 400


# ── fail-closed ───────────────────────────────────────────────────────

def test_audit_failure_rolls_back_deletes(ds, monkeypatch):
    _seed_many(ds, 3, (NOW - timedelta(days=2000)).isoformat())

    def _boom(*args, **kwargs):
        raise RuntimeError('audit write failed')

    monkeypatch.setattr(
        'meta.services.audit_retention_service.write_audit', _boom)

    with pytest.raises(RuntimeError, match='audit write failed'):
        purge_expired(ds, now=NOW)

    assert _reveal_count(ds) == 3
    ctx = ds.query('SELECT COUNT(*) AS n FROM audit_purge_ctx')
    assert int(ctx[0]['n']) == 0


# ── 维护作业 ──────────────────────────────────────────────────────────

def test_maintenance_handler_returns_summary(ds):
    from meta.handlers.audit_handlers import PiiAuditRetentionHandler

    _seed(ds, (NOW - timedelta(days=2000)).isoformat())
    result = PiiAuditRetentionHandler().execute(
        {}, {'data_source': ds, 'handler_config': {'batch_size': 1000}})

    assert result.success is True
    assert result.data['deleted'] == 1

# --- P2 PG 兼容（批 71）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
