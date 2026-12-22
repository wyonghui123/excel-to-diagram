# -*- coding: utf-8 -*-
"""agent_done 聚合验收工具单测。"""
from __future__ import annotations

from meta.tools import agent_done


def test_run_all_reports_pass_and_failure(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, cwd, timeout=300):
        calls.append(list(argv))
        ok = not any('fail' in part for part in argv)
        return {'ok': ok, 'returncode': 0 if ok else 1,
                'duration_ms': 1, 'tail': [] if ok else ['boom']}

    monkeypatch.setattr(agent_done, '_run_command', fake_run)
    monkeypatch.setattr(agent_done, '_git_dirty', lambda root: [' M a.py'])
    report = agent_done.run_all(tmp_path, skip=['schema_snapshot_pg'])
    assert report['ok'] is True
    assert [item['id'] for item in report['checks']] == [
        'masterdata_registry', 'masterdata_meta_gate',
        'lint_metamodel_master_data', 'schema_snapshot_sqlite',
        'ssot_lint', 'party_merge_registry', 'legacy_registry']
    assert report['dirty_files'] == [' M a.py']
    assert all('fail' not in ' '.join(c) for c in calls)

    monkeypatch.setattr(agent_done, 'CHECKS', (
        ('broken', ['-m', 'fail.check']),))
    failed = agent_done.run_all(tmp_path)
    assert failed['ok'] is False
    assert failed['summary']['failed'] == 1


def test_agent_done_main_exit_codes(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(agent_done, 'run_all', lambda root, tests=None, skip=():
                        {'ok': True, 'root': str(root), 'checks': [], 'summary':
                         {'total': 0, 'passed': 0, 'failed': 0}, 'dirty_files': []})
    assert agent_done.main(['--root', str(tmp_path)]) == 0
    assert 'agent_done: 0/0 passed' in capsys.readouterr().out

    monkeypatch.setattr(agent_done, 'run_all', lambda root, tests=None, skip=():
                        {'ok': False, 'root': str(root), 'checks': [], 'summary':
                         {'total': 1, 'passed': 0, 'failed': 1}, 'dirty_files': []})
    assert agent_done.main(['--root', str(tmp_path)]) == 1
