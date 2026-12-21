# ALLOW_RAW_SQL: 测试仅在临时目录写入静态扫描夹具文本，不执行 SQL。
# -*- coding: utf-8 -*-
"""MGI masterdata_lint / 规则准入 / health 契约测试。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from pathlib import Path

from meta.masterdata.lint_rules import RULES, rules_for
from meta.masterdata.lint_rules.domains import DOWNGRADED_CANDIDATES
from meta.tools import masterdata_health as health
from meta.tools import masterdata_lint as lint

REAL_ROOT = Path(__file__).resolve().parents[3]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _fixture_root(tmp_path: Path, allow: bool = False) -> Path:
    _write(tmp_path / 'meta/config/masterdata_baselines.yaml',
           'version: 1\ngate: []\nhardcode: []\nlint: []\nseed: []\n')
    _write(tmp_path / 'meta/schemas/demo_a.yaml', '''
id: demo_a
table_name: demo_a
master_data_profile:
  domain: demo
fields:
  - id: id
''')
    _write(tmp_path / 'meta/schemas/demo_b.yaml', '''
id: demo_b
table_name: demo_b
master_data_profile:
  domain: demo
fields:
  - id: id
''')
    _write(tmp_path / 'meta/services/service_a.py',
           'SQL = "UPDATE demo_b SET id = 1 WHERE id = 2"\n')
    allow_line = '    allow_write_tables: [demo_b]\n' if allow else ''
    _write(tmp_path / 'meta/config/masterdata_service_bindings.yaml', '''
version: 1
bindings:
  - id: demo.a
    schema: demo_a
    module: meta.services.service_a
%s''' % allow_line)
    return tmp_path


def test_mdl01_flags_cross_domain_write(tmp_path):
    root = _fixture_root(tmp_path, allow=False)
    report = lint.run_lint(root, domain='common')
    assert report['ok'] is False
    check = [c for c in report['checks'] if c['id'] == 'MDL-01'][0]
    assert check['status'] == 'fail'
    issue = check['issues'][0]
    assert issue['rule_id'] == 'MDL-01'
    assert 'demo_b' in issue['message']
    assert issue['fix_hint']


def test_mdl01_allow_write_tables_exemption(tmp_path):
    root = _fixture_root(tmp_path, allow=True)
    report = lint.run_lint(root, domain='common')
    assert report['ok'] is True


def test_rule_registry_admission():
    ids = {r.rule_id for r in RULES}
    assert 'MDL-01' in ids
    # §5.5：领域启发式候选不得注册为核心 ERROR 静态规则
    for rule in RULES:
        if rule.domain in ('quality', 'asset', 'production', 'scm'):
            raise AssertionError('领域规则未过准入却已注册: %s' % rule.rule_id)
    assert 'QL-01' in DOWNGRADED_CANDIDATES
    assert rules_for(rule_id='NOPE') == []


def test_lint_issue_contract_has_fix_hint(tmp_path):
    root = _fixture_root(tmp_path, allow=False)
    report = lint.run_lint(root, domain='common')
    for issue in report['issues']:
        assert issue['fix_hint']
        assert 'baseline_key' in issue


def test_health_missing_db_is_skipped_not_fake_pass(tmp_path):
    report = health.collect_health(tmp_path / 'missing.db', domain='all')
    assert report['tool'] == 'masterdata_health'
    assert report['ok'] is False
    for domain in health.DOMAINS:
        assert report['domains'][domain]['status'] == 'skipped'
        assert report['domains'][domain]['reason']


def test_health_strict_cli_returns_nonzero_on_skipped(tmp_path):
    rc = health.main(['--db', str(tmp_path / 'missing.db'), '--json', '--strict'])
    assert rc == 1


def test_real_repo_common_lint_passes():
    report = lint.run_lint(REAL_ROOT, domain='common')
    errors = [i for i in report['issues']
              if i.get('severity') == 'ERROR' and not i.get('baseline_hit')]
    assert errors == [], [(i['rule_id'], i['message']) for i in errors[:5]]
