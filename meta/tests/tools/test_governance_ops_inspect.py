# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 构造最小 ops 库验证只读巡检/告警推送与退出码（无业务写入）
"""L23 23.18：治理运营巡检报告、告警推送复用与 CLI 退出码测试。"""
from __future__ import annotations

import json
import sqlite3

import pytest

from meta.tools import governance_ops_inspect as tool
from tools.lib import package_delivery_ops as ops

pytestmark = pytest.mark.unit


def _build_db(tmp_path):
    db_path = tmp_path / 'ops_inspect.db'
    conn = sqlite3.connect(str(db_path))
    for table in ops.BACKUP_COVERED_LEDGER_TABLES:
        cols = ['id INTEGER PRIMARY KEY'] + [
            '%s TEXT' % c for c in ops.REQUIRED_LEDGER_COLUMNS.get(table, ())]
        conn.execute('CREATE TABLE IF NOT EXISTS %s (%s)' % (
            table, ', '.join(cols)))
    conn.commit()
    conn.close()
    return db_path


def test_cli_healthy_and_alert_exit_codes(tmp_path, capsys):
    db_path = _build_db(tmp_path)
    assert tool.main(['--db', str(db_path), '--json']) == 0
    data = json.loads(capsys.readouterr().out)
    assert data['ok'] is True
    assert data['slo']['status'] == 'healthy'

    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO governance_approval_requests "
        "(change_request_id, action, status, plan_hash, expires_at) "
        "VALUES (1, 'approve', 'pending', 'h', '2000-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()
    assert tool.main(['--db', str(db_path), '--json', '--fail-on-alert']) == 1
    data = json.loads(capsys.readouterr().out)
    assert data['ok'] is False
    assert any(a['id'] == 'approval_expired' for a in data['alerts'])


def test_push_alerts_reuses_alert_monitor_and_skips_no_config(
        tmp_path, capsys, monkeypatch):
    db_path = _build_db(tmp_path)
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "INSERT INTO governance_approval_requests "
        "(change_request_id, action, status, plan_hash, expires_at) "
        "VALUES (1, 'approve', 'pending', 'h', '2000-01-01T00:00:00+00:00')")
    conn.commit()
    conn.close()
    report = tool._load_report(
        tool._build_parser().parse_args(['--db', str(db_path)]))
    ok = tool.push_alerts(report, send_im_fn=lambda title, content: (True, 'ok'))
    assert ok['attempted'] is True and ok['ok'] is True

    # 无配置：跳过推送且不视为失败
    import tools.alert_monitor as am
    monkeypatch.setattr(am, 'load_config', lambda path: {})
    skipped = tool.push_alerts(report)
    assert skipped == {'attempted': False, 'ok': True,
                       'skipped': 'no_config'}

    # 有配置：--push 走既有 send_im 并返回告警退出码
    sent = {}
    monkeypatch.setattr(am, 'load_config',
                        lambda path: {'im': {'default': 'feishu'}})

    def fake_send(im_type, cfg, title, content, at_all):
        sent['title'] = title
        sent['content'] = content
        return True, 'sent'

    monkeypatch.setattr(am, 'send_im', fake_send)
    assert tool.main([
        '--db', str(db_path), '--json', '--push', '--fail-on-alert']) == 1
    data = json.loads(capsys.readouterr().out)
    assert data['push']['attempted'] is True
    assert data['push']['ok'] is True
    assert '治理运营巡检' in sent['title']
    assert 'approval_expired' in sent['content']


# --- P2 PG 兼容（批 65）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
