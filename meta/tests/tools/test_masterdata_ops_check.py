# -*- coding: utf-8 -*-
"""MGI MG-5 运维 preflight/postcheck 编排测试（N-5/N-6）。"""
from __future__ import annotations

import json
from pathlib import Path

from meta.tools import masterdata_ops_check as ops


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _ok_runner(argv):
    return {'returncode': 0, 'stdout': '', 'stderr': ''}


def test_preflight_reuses_gates_and_blocks_when_drift_runner_fails(tmp_path):
    _write(tmp_path / 'meta/config/masterdata_baselines.yaml',
           'version: 1\ngate: []\nhardcode: []\nlint: []\nseed: []\n')
    _write(tmp_path / 'docs/masterdata/open-confirmations.yaml', '''
version: 1
items:
  - id: MDC-901
    domain: quality
    topic: t
    question: q
    default_policy: off
    owner: alice
    backup_owner: bob
    due_date: "2099-01-01"
    blocking_gate: before enable
    status: open
    last_reviewed: "2026-12-21"
''')
    _write(tmp_path / 'meta/tools/validate_ui_view_config.py', '')
    from meta.tools import masterdata_confirmations as conf
    assert conf.main(['--root', str(tmp_path), '--generate']) == 0
    report = ops.run_ops_check(tmp_path, phase='preflight', runner=_ok_runner)
    assert report['ok'] is True, report['issues']
    ids = [c['id'] for c in report['checks']]
    assert ids == ['OPS-PRE-1', 'OPS-PRE-2', 'OPS-PRE-3']

    def fail_runner(argv):
        joined = ' '.join(argv)
        if 'sync_schema' in joined:
            return {'returncode': 1, 'stdout': '', 'stderr': 'drift'}
        if 'migration_policy' in joined:
            return {'returncode': 1, 'stdout': '', 'stderr': 'migration fail'}
        return {'returncode': 0, 'stdout': '', 'stderr': ''}

    report = ops.run_ops_check(tmp_path, phase='preflight', runner=fail_runner)
    assert report['ok'] is False
    messages = ' | '.join(i['message'] for i in report['issues'])
    assert '迁移策略/回滚就绪检查失败' in messages
    assert '快照漂移' in messages


def test_ops_cli_invalid_phase_exit_nonzero():
    import pytest
    with pytest.raises(SystemExit) as exc:
        ops.main(['--phase', 'nope'])
    assert exc.value.code == 2
