# -*- coding: utf-8 -*-
"""MGI masterdata_confirmations（MG-08）契约测试。"""
from __future__ import annotations

import datetime as dt
import importlib.util
from pathlib import Path

from meta.tools import masterdata_confirmations as conf

REAL_ROOT = Path(__file__).resolve().parents[3]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _item(**overrides):
    base = {
        'id': 'MDC-901', 'domain': 'quality', 'topic': 't', 'question': 'q?',
        'default_policy': 'off', 'owner': 'owner', 'backup_owner': 'backup',
        'due_date': '2099-01-01', 'blocking_gate': 'before enable', 'status': 'open',
        'last_reviewed': '2026-12-21',
    }
    base.update(overrides)
    return base


def _simple_yaml(root: Path, items):
    import json
    lines = ['version: 1', 'items:']
    for item in items:
        first = True
        for key, value in item.items():
            prefix = '  - ' if first else '    '
            lines.append('%s%s: %s' % (prefix, key, json.dumps(value, ensure_ascii=False)))
            first = False
    _write(root / 'docs/masterdata/open-confirmations.yaml', '\n'.join(lines) + '\n')


def test_missing_ledger_is_error(tmp_path):
    report = conf.run_confirmations(tmp_path)
    assert report['ok'] is False
    assert any('缺少待确认台账' in i['message'] for i in report['issues'])
    assert all(i['fix_hint'] for i in report['issues'])


def test_confirmed_requires_decision_ref_and_recertify(tmp_path):
    _simple_yaml(tmp_path, [_item(status='confirmed', recertify_on='')])
    report = conf.run_confirmations(tmp_path, today=dt.date(2026, 12, 21))
    msgs = ' | '.join(i['message'] for i in report['issues'])
    assert 'decision_ref' in msgs
    assert 'recertify_on' in msgs
    assert report['ok'] is False


def test_overdue_open_warn_then_error_in_strict(tmp_path):
    _simple_yaml(tmp_path, [_item(due_date='2020-01-01')])
    report = conf.run_confirmations(tmp_path, today=dt.date(2026, 12, 21))
    assert report['ok'] is True
    assert any(i['severity'] == 'WARN' and '已过期' in i['message'] for i in report['issues'])
    strict = conf.run_confirmations(
        tmp_path, today=dt.date(2026, 12, 21), strict_overdue=True)
    assert strict['ok'] is False


def test_placeholder_owner_warn_by_default_error_when_enforced(tmp_path):
    _simple_yaml(tmp_path, [_item(owner='待任命')])
    report = conf.run_confirmations(tmp_path, today=dt.date(2026, 12, 21))
    assert report['ok'] is True
    assert any(i['severity'] == 'WARN' and '占位' in i['message'] for i in report['issues'])
    strict = conf.run_confirmations(
        tmp_path, today=dt.date(2026, 12, 21), enforce_placeholders=True)
    assert strict['ok'] is False


def test_open_flag_enabled_is_error_unless_confirmed(tmp_path):
    _write(tmp_path / 'meta/migrations/v900__flag.py', '''
PARAM_DEFS = (('demo.flag', '名称', 'bool', 'true', '说明'),)
def migrate(db_path, skip_backup=False):
    return True
def rollback(db_path):
    return True
''')
    _simple_yaml(tmp_path, [_item(linked_flag_or_param='demo.flag')])
    report = conf.run_confirmations(tmp_path, today=dt.date(2026, 12, 21))
    assert report['ok'] is False
    msg = ' | '.join(i['message'] for i in report['issues'])
    assert 'demo.flag' in msg and '默认值已启用' in msg
    assert any('approver' in i['fix_hint'] or 'confirmed' in i['fix_hint']
               for i in report['issues'])

    _simple_yaml(tmp_path, [_item(
        linked_flag_or_param='demo.flag', status='confirmed',
        decision_ref='human approved', recertify_on='param change')])
    report = conf.run_confirmations(tmp_path, today=dt.date(2026, 12, 21))
    assert report['ok'] is True, report['issues']


def test_unresolvable_linked_param_is_error(tmp_path):
    _simple_yaml(tmp_path, [_item(linked_flag_or_param='no.such.param')])
    report = conf.run_confirmations(tmp_path, today=dt.date(2026, 12, 21))
    assert report['ok'] is False
    assert '无法在迁移中解析' in ' | '.join(i['message'] for i in report['issues'])


def test_view_generation_and_drift_detection(tmp_path):
    _simple_yaml(tmp_path, [_item()])
    assert conf.main(['--root', str(tmp_path), '--generate']) == 0
    report = conf.run_confirmations(tmp_path, check_view=True, today=dt.date(2026, 12, 21))
    assert report['ok'] is True, report['issues']
    view = tmp_path / 'docs/masterdata/open-confirmations.md'
    view.write_text(view.read_text(encoding='utf-8') + '\n手改\n', encoding='utf-8')
    report = conf.run_confirmations(tmp_path, check_view=True, today=dt.date(2026, 12, 21))
    assert report['ok'] is False
    assert '派生视图' in ' | '.join(i['message'] for i in report['issues'])


def test_real_repo_ledger_passes_check_with_view():
    report = conf.run_confirmations(REAL_ROOT, check_view=True)
    errors = [i for i in report['issues'] if i.get('severity') == 'ERROR']
    assert errors == [], [(i['rule_id'], i['message']) for i in errors]


def test_review_report_classifies_and_flags_not_run(tmp_path):
    script = REAL_ROOT / 'scripts' / 'masterdata_review_report.py'
    spec = importlib.util.spec_from_file_location('mgi_review_report', script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    changed = ['meta/schemas/inspection.yaml',
               'meta/migrations/v648__quality_sampling_plan_permissions.py',
               'meta/services/quality_inspection_service.py']

    def runner(argv):
        text = ' '.join(argv)
        out_path = Path(argv[-1])
        if 'masterdata_meta_gate' in text:
            out_path.write_text('{"ok": true, "summary": {"error": 0}, "issues": []}',
                                encoding='utf-8')
            return {'returncode': 0, 'stdout': '', 'stderr': ''}
        if 'masterdata_lint' in text:
            out_path.write_text('{"ok": false, "summary": {"error": 1}, "issues": ['
                                '{"rule_id": "MDL-01", "severity": "ERROR", '
                                '"file": "meta/services/x.py", "message": "bad", '
                                '"fix_hint": "fix it"}]}', encoding='utf-8')
            return {'returncode': 1, 'stdout': '', 'stderr': ''}
        return {'returncode': 2, 'stdout': '', 'stderr': 'not run'}

    report = module.build_report(REAL_ROOT, changed=changed, runner=runner)
    assert report['touched_objects']['schemas'] == ['inspection']
    assert report['touched_objects']['migrations']
    assert any('MG-05' in f or 'MG-01' in f or 'MG-08' in f or '字段' in f
               for f in report['review_focus'])
    gates = report['gate_results']
    assert gates['masterdata_meta_gate']['status'] == 'PASS'
    assert gates['masterdata_lint']['status'] == 'FAIL'
    assert gates['masterdata_confirmations']['status'] == 'NOT_RUN'
    assert report['ok'] is False
    handoff = report['handoff']
    assert handoff['fail_or_not_run']
    assert handoff['touched_objects']['services']
    assert handoff['open_confirmations']
    assert handoff['pending_questions']
    assert 'open_confirmations' in [k for k in handoff.keys()]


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
