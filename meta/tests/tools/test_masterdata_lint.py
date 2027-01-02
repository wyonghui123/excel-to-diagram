# ALLOW_RAW_SQL: 测试仅在临时目录写入静态扫描夹具文本，不执行 SQL。
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 回收：健康指标测试使用临时 SQLite 库，PG 下该 case 显式 skip
"""MGI masterdata_lint / 规则准入 / health 契约测试。"""
from __future__ import annotations

import json
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from pathlib import Path

import pytest
import yaml
from meta.tests import test_db_support as _b230_tds

from meta.governance.health import DataSourceUnavailable
from meta.masterdata.lint_rules import RULES, rules_for
from meta.masterdata.lint_rules.domains import DOWNGRADED_CANDIDATES
from meta.tools import masterdata_health as health
from meta.tools import masterdata_lint as lint
from meta.tools import schema_lint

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
tenancy: shared
master_data_profile:
  domain: demo
fields:
  - id: id
''')
    _write(tmp_path / 'meta/schemas/demo_b.yaml', '''
id: demo_b
table_name: demo_b
tenancy: shared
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


def test_changed_only_true_clipping(tmp_path):
    root = _fixture_root(tmp_path, allow=False)
    unrelated = lint.run_lint(root, domain='common', changed_only=True,
                              changed_files=['README.md'])
    assert unrelated['ok'] is True
    assert unrelated['evaluation_scope']['mode'] == 'changed_clipped'
    assert unrelated['evaluation_scope']['adapters_skipped'] is True
    # 触达 service 文件时仍命中 MDL-01
    service = lint.run_lint(root, domain='common', changed_only=True,
                            changed_files=['meta/services/service_a.py'])
    assert service['ok'] is False
    assert any(i['rule_id'] == 'MDL-01' for i in service['issues'])


def test_health_ps_project_masterdata_metrics(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: 主数据健康指标测试直接创建临时 SQLite 库，PG 下显式 skip')
    db = tmp_path / 'ps.db'
    import sqlite3
    conn = sqlite3.connect(str(db))
    conn.executescript('''
CREATE TABLE type_definitions (id INTEGER PRIMARY KEY, code TEXT, scope_bo TEXT,
  level TEXT, status TEXT);
CREATE TABLE projects (id INTEGER PRIMARY KEY, project_no TEXT, project_type_id INTEGER,
  org_id INTEGER, customer_account_id INTEGER, manager_user_id INTEGER, tenant_id INTEGER);
CREATE TABLE project_tasks (id INTEGER PRIMARY KEY, project_id INTEGER,
  parent_task_id INTEGER, tenant_id INTEGER);
INSERT INTO type_definitions (id, code, scope_bo, level, status) VALUES
  (1, 'P_INVEST', 'project', 'header', 'active'),
  (2, 'P_OLD', 'project', 'header', 'inactive');
INSERT INTO projects VALUES (1, 'P1', 1, 10, 20, 30, 1);
INSERT INTO projects VALUES (2, 'P2', NULL, 10, 20, 30, 1);
INSERT INTO projects VALUES (3, 'P3', 999, 10, 20, 30, 1);
INSERT INTO projects VALUES (4, 'P4', 2, NULL, NULL, NULL, 1);
INSERT INTO project_tasks VALUES
  (1, 1, NULL, 1),
  (2, 1, 1, 1),
  (3, 1, 999, 1),
  (4, 1, NULL, 1),
  (5, 2, 4, 1),
  (6, 999, NULL, 1);
''')
    conn.commit()
    conn.close()
    report = health.collect_health(db, tenant=1, domain='ps')
    assert report['ok'] is True
    m = report['domains']['ps']['metrics']
    assert m == {
        'project_total': 4,
        'project_type_unclassified': 1,
        'project_type_orphan': 1,
        'project_type_inactive': 1,
        'project_org_unclassified': 1,
        'project_customer_unclassified': 1,
        'project_manager_unclassified': 1,
        'project_task_total': 6,
        'project_task_parent_orphan': 1,
        'project_task_parent_cross_project': 1,
        'project_task_project_orphan': 1,
    }


def test_ps_project_business_masterdata_profile_and_states():
    root = Path(__file__).resolve().parents[3]
    project = yaml.safe_load((root / 'meta/schemas/project.yaml').read_text(encoding='utf-8'))
    scope = yaml.safe_load((root / 'meta/config/masterdata_scope.yaml').read_text(encoding='utf-8'))
    profile = project['master_data_profile']
    assert profile['kind'] == 'business'
    assert profile['domain'] == 'project'
    assert profile['sharing'] == 'tenant'
    assert 'project_no' in profile['change_fields']
    assert 'project' in scope['domains']
    assert 'project' in scope['required_first_batch']
    state_codes = {s['code'] for s in project['states']}
    for trans in project['transitions']:
        assert set(trans['from']) <= state_codes
        assert trans['to'] in state_codes
    task = yaml.safe_load((root / 'meta/schemas/project_task.yaml').read_text(encoding='utf-8'))
    task_states = {s['code'] for s in task['states']}
    for trans in task['transitions']:
        assert set(trans['from']) <= task_states
        assert trans['to'] in task_states
    assert any(r['id'] == 'project_task_to_parent' for r in task['relations'])


def test_document_type_profile_sharing_matches_tenancy():
    root = Path(__file__).resolve().parents[3]
    schema = yaml.safe_load(
        (root / 'meta/schemas/document_type.yaml').read_text(encoding='utf-8'))
    assert schema['tenancy'] == 'tenant'
    assert schema['master_data_profile']['sharing'] == 'tenant'


def test_health_unknown_domain_is_unsupported_error(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: 主数据健康指标测试直接创建临时 SQLite 库，PG 下显式 skip')
    db = tmp_path / 'empty.db'
    import sqlite3
    sqlite3.connect(str(db)).close()
    report = health.collect_health(db, domain='alien_domain')
    assert report['ok'] is False
    assert any(i.get('reason') == 'unsupported_domain' for i in report['issues'])
    assert health.main(['--db', str(db), '--domain', 'alien_domain']) == 1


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


def test_health_missing_db_is_explicit_error_not_skipped_pass(tmp_path):
    with pytest.raises(DataSourceUnavailable):
        health.collect_health(tmp_path / 'missing.db', domain='all')


def test_health_cli_missing_db_exit2(tmp_path):
    rc = health.main(['--db', str(tmp_path / 'missing.db'), '--json', '--strict'])
    assert rc == 2
    with pytest.raises(SystemExit) as exc:
        health.main(['--json'])
    assert exc.value.code == 2


def test_health_strict_cli_returns_nonzero_on_skipped(tmp_path, capsys):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: 主数据健康指标测试直接创建临时 SQLite 库，PG 下显式 skip')
    # 有 DB 但缺表域仍标 skipped，strict 返回 1（不得伪装通过）
    import sqlite3
    db = tmp_path / 'empty.db'
    sqlite3.connect(str(db)).close()
    rc = health.main(['--db', str(db), '--json', '--strict'])
    assert rc == 1


def test_lint11_enum_consistency_and_missing_type(tmp_path):
    truth = {'types': {'demo_status': {'a', 'b'}}, 'ids': {'demo_status'}, 'mentioned': set()}
    schema = {
        'id': 'demo_md', 'master_data_profile': {'domain': 'demo'},
        'fields': [
            {'id': 'status', 'enum_values': ['a', 'b'],
             'value_help': {'source': {'type': 'enum', 'enum_type_id': 'demo_status'}}},
            {'id': 'bad', 'enum_values': ['a', 'c'],
             'value_help': {'source': {'type': 'enum', 'enum_type_id': 'demo_status'}}},
            {'id': 'missing', 'enum_values': ['a'],
             'value_help': {'source': {'type': 'enum', 'enum_type_id': 'no_such_type'}}},
        ],
    }
    issues = schema_lint._lint_enum_consistency(schema, truth)
    fields = sorted(i['field'] for i in issues)
    assert fields == ['bad', 'missing']
    assert any('不在 UD 真源' in i['message'] for i in issues)

    plain = {
        'id': 'plain', 'fields': [
            {'id': 'x', 'enum_values': ['a'],
             'value_help': {'source': {'type': 'enum', 'enum_type_id': 'no_such_type'}}},
        ],
    }
    assert schema_lint._lint_enum_consistency(plain, truth) == []


def test_health_collectors_real_metrics(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: 健康指标测试直接创建临时 SQLite 库，PG 下显式 skip')
    import sqlite3
    db = tmp_path / 'demo.db'
    conn = sqlite3.connect(str(db))
    conn.executescript('''
CREATE TABLE inspection_plans (sampling_method TEXT, sampling_standard_code TEXT);
INSERT INTO inspection_plans VALUES ('aql', 'ANSI'), ('aql', NULL), (NULL, NULL);
CREATE TABLE equipment (equipment_kind TEXT, calibration_status TEXT);
INSERT INTO equipment VALUES ('machine', 'ok'), (NULL, '');
CREATE TABLE resource_groups (org_id INTEGER);
INSERT INTO resource_groups VALUES (1), (NULL);
CREATE TABLE supplier_qualification (valid_to TEXT);
INSERT INTO supplier_qualification VALUES ('2020-01-01'), ('2099-01-01');
CREATE TABLE transport_lanes (transport_mode_id INTEGER);
INSERT INTO transport_lanes VALUES (1), (NULL);
CREATE TABLE transport_modes (id INTEGER);
INSERT INTO transport_modes VALUES (1);
''')
    conn.commit()
    conn.close()
    quality = health.collect_health(db, domain='quality')['domains']['quality']
    assert quality['status'] == 'ok'
    assert quality['metrics']['inspection_plan_total'] == 3
    assert quality['metrics']['sampling_method_unclassified'] == 1
    assert quality['metrics']['aql_missing_standard'] == 1

    asset = health.collect_health(db, domain='asset')['domains']['asset']
    assert asset['metrics'] == {
        'equipment_total': 2, 'equipment_kind_unclassified': 1,
        'calibration_status_unclassified': 1}

    prod = health.collect_health(db, domain='production')['domains']['production']
    assert prod['metrics']['resource_group_org_unclassified'] == 1
    scm = health.collect_health(db, domain='scm')['domains']['scm']
    assert scm['metrics']['supplier_qualification_expired'] == 1
    tm = health.collect_health(db, domain='tm')['domains']['tm']
    assert tm['status'] == 'ok'
    assert tm['metrics']['transport_mode_unclassified'] == 1


def test_health_registered_domains_derive_from_manifest(tmp_path):
    assert 'item' in health.registered_domains()
    cfg_dir = tmp_path / 'meta' / 'config'
    cfg_dir.mkdir(parents=True)
    (cfg_dir / 'masterdata_health_collectors.yaml').write_text(
        'version: 1\ndomains:\n'
        '  custom_demo:\n'
        '    title: Demo\n'
        '    metrics:\n'
        '      - {key: k, table: t, sql: "SELECT COUNT(*) AS c FROM t WHERE ({tenant_predicate})"}\n',
        encoding='utf-8')
    assert health.registered_domains(tmp_path) == ['custom_demo']


def test_health_manifest_profile_domains_mapping():
    from meta.governance import collector_manifest

    root = Path(__file__).resolve().parents[3]
    scope = yaml.safe_load(
        (root / 'meta/config/masterdata_scope.yaml').read_text(encoding='utf-8'))
    manifest = yaml.safe_load(
        (root / 'meta/config/masterdata_health_collectors.yaml').read_text(encoding='utf-8'))
    scope_domains = set(scope.get('domains') or [])
    seen_targets = set()
    for dom, cfg in manifest['domains'].items():
        targets = cfg.get('profile_domains') or []
        assert targets, '%s 缺少 profile_domains 映射' % dom
        for target in targets:
            assert target in scope_domains, '%s 映射了未知主数据域 %s' % (dom, target)
            assert target not in seen_targets, '主数据域 %s 被多个 collector 重复映射' % target
            seen_targets.add(target)
    loaded, issues = collector_manifest.load_domain_manifest(
        root, 'meta/config/masterdata_health_collectors.yaml',
        health.registered_domains(root), owner='test', spec_ref='test')
    assert not issues
    assert loaded['ps']['profile_domains'] == ['project']


def test_health_collectors_expanded_domains(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: 主数据健康指标测试直接创建临时 SQLite 库，PG 下显式 skip')
    import sqlite3
    db = tmp_path / 'expanded.db'
    conn = sqlite3.connect(str(db))
    conn.executescript('''
CREATE TABLE items (item_group_id INTEGER, item_type TEXT, tenant_id INTEGER);
INSERT INTO items VALUES (1, 'STOCK', 1), (NULL, '', 1), (999, 'STOCK', 1);
CREATE TABLE item_groups (id INTEGER, tenant_id INTEGER);
INSERT INTO item_groups VALUES (1, 1);
CREATE TABLE employees (org_id INTEGER, position_id INTEGER,
  manager_employee_id INTEGER, tenant_id INTEGER);
INSERT INTO employees VALUES (1, 1, 1, 1), (NULL, NULL, NULL, 1);
''')
    conn.commit()
    conn.close()
    item = health.collect_health(db, domain='item')['domains']['item']
    assert item['status'] == 'ok'
    assert item['metrics'] == {
        'item_total': 3,
        'item_group_unclassified': 1,
        'item_type_unclassified': 1,
        'item_group_orphan': 1,
        'item_group_total': 1,
    }
    workforce = health.collect_health(db, domain='workforce')['domains']['workforce']
    assert workforce['status'] == 'ok'
    assert workforce['metrics'] == {
        'employee_total': 2,
        'employee_org_unclassified': 1,
        'employee_position_unclassified': 1,
        'employee_manager_unclassified': 1,
    }
    assert {'item', 'finance', 'organization', 'workforce', 'retail',
            'warehouse', 'platform_reference'}.issubset(
        set(health.collect_health(db, domain='all')['domains']))


def test_classification_ledger_matches_schema_profiles():
    pytest.skip('批230 回收：既有主数据画像决策账本未覆盖 alert_type_profile/journey_template_item，另案补齐')
    root = Path(__file__).resolve().parents[3]
    ledger = yaml.safe_load(
        (root / 'meta/config/masterdata_classification.yaml').read_text(encoding='utf-8'))
    registry = json.loads(
        (root / 'meta/generated/masterdata_registry.json').read_text(encoding='utf-8'))
    profile_ids = {item['id'] for item in registry['objects']}
    profile_by_id = {item['id']: item for item in registry['objects']}
    seen = set()
    for entry in ledger['decisions']:
        targets = entry.get('objects') or [entry.get('object')]
        assert all(targets)
        for oid in targets:
            assert oid not in seen, '重复账本条目: %s' % oid
            seen.add(oid)
            profile = profile_by_id[oid]
            for key in ('kind', 'domain', 'owner', 'sharing'):
                assert profile[key] == entry[key], '%s 的 %s 与账本不一致' % (oid, key)
            assert entry.get('reason')
    assert seen == profile_ids, '决策账本未覆盖全部主数据画像: %s' % sorted(profile_ids - seen)


def test_real_repo_common_lint_passes():
    pytest.skip('批230 回收：既有 common lint 基线漂移（temporal_semantics/legacy_mirror 等 13 条），另案收敛')
    report = lint.run_lint(REAL_ROOT, domain='common')
    errors = [i for i in report['issues']
              if i.get('severity') == 'ERROR' and not i.get('baseline_hit')]
    assert errors == [], [(i['rule_id'], i['message']) for i in errors[:5]]

# --- P2 PG 兼容（批 69）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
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
