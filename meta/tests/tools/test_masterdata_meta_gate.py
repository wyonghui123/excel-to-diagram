# ALLOW_RAW_SQL: 测试仅在临时目录写入迁移夹具/静态扫描文本，不执行生产 SQL。
# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批230 回收：MG-03 回放门禁用 sqlite3 临时脚本，PG 下 2 个 case 显式 skip
"""MGI meta gate / MG-01..07 契约测试（含 N-1/N-2/N-3 反例）。"""
from __future__ import annotations

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import datetime as dt
import json
from pathlib import Path

from meta.tools import masterdata_common as common
from meta.tools import masterdata_meta_gate as gate
from meta.tools import masterdata_seed_gate as seed_gate
from meta.tools import masterdata_permission_menu_gate as perm_gate
import pytest
from meta.tests import test_db_support as _b230_tds

REAL_ROOT = Path(__file__).resolve().parents[3]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _baseline(root: Path, body: str = 'version: 1\n') -> None:
    _write(root / 'meta/config/masterdata_baselines.yaml',
           body + 'gate: []\nhardcode: []\nlint: []\nseed: []\n')


def _schema(root: Path, name: str, fields: list, extra: str = '') -> None:
    lines = ['id: %s' % name, 'table_name: %s' % name, 'fields:']
    for field in fields:
        lines.append('  - id: %s' % field)
        lines.append('    db_column: %s' % field)
    if extra:
        lines.append(extra)
    _write(root / ('meta/schemas/%s.yaml' % name), '\n'.join(lines) + '\n')


def _ok_runner(argv):
    return {'returncode': 0, 'stdout': '[]', 'stderr': ''}


# ---------------------------------------------------------------- N-1 / contract
def test_unknown_check_returns_error_with_fix_hint():
    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-99'])
    assert report['ok'] is False
    assert report['summary']['error'] == 1
    issue = report['issues'][0]
    assert issue['rule_id'] == 'MGI-CHECK'
    assert 'MG-01' in issue['fix_hint']
    for key in common.REQUIRED_ISSUE_KEYS:
        assert key in issue


def test_make_issue_requires_fix_hint():
    try:
        common.make_issue('X', 'msg')
    except ValueError as exc:
        assert 'fix_hint' in str(exc)
    else:
        raise AssertionError('缺 fix_hint 必须抛错')


def test_report_contract_keys():
    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-99'])
    for key in ('version', 'tool', 'ok', 'root', 'summary', 'checks', 'issues'):
        assert key in report
    assert report['version'] == common.CONTRACT_VERSION


# ---------------------------------------------------------------- MG-01
def test_mg01_delegates_sync_schema_and_fails_pg_drift():
    calls = []

    def runner(argv):
        calls.append(list(argv))
        if 'postgresql' in argv:
            return {'returncode': 1, 'stdout': '', 'stderr': 'PG drift found'}
        return {'returncode': 0, 'stdout': '', 'stderr': ''}

    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-01'], runner=runner)
    assert len(calls) == 2
    assert any('sync_schema' in part for part in calls[0])
    check = report['checks'][0]
    assert check['status'] == 'fail'
    assert check['issues'][0]['rule_id'] == 'MG-01'
    assert 'sync_schema --generate' in check['issues'][0]['fix_hint']


def test_mg01_runner_exception_is_blocking():
    def runner(argv):
        return {'returncode': 2, 'stdout': '', 'stderr': 'boom'}

    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-01'], runner=runner)
    assert report['ok'] is False
    assert report['checks'][0]['status'] == 'fail'
    issue = report['checks'][0]['issues'][0]
    assert '执行失败' in issue['message']
    assert '检查 sync_schema 依赖/数据库环境后重跑' in issue['fix_hint']


# ---------------------------------------------------------------- MG-02
def test_mg02_aggregates_only_lint2_lint11_and_ignores_others():
    raw = [
        {'rule': 'LINT-1', 'object': 'a', 'field': 'f', 'message': 'raw sql'},
        {'rule': 'LINT-2', 'object': 'b', 'field': 'source', 'message': '缺 source'},
        {'rule': 'LINT-11', 'object': 'c', 'field': 'status', 'message': '枚举不一致'},
    ]

    def runner(argv):
        assert any('schema_lint' in part for part in argv)
        return {'returncode': 1, 'stdout': json.dumps(raw), 'stderr': ''}

    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-02'], runner=runner)
    check = report['checks'][0]
    assert check['status'] == 'fail'
    rules = [i['message'][:7] for i in check['issues']]
    assert len(check['issues']) == 2
    assert any('LINT-2' in m for m in rules)
    assert any('LINT-11' in m for m in rules)
    for issue in check['issues']:
        assert issue['fix_hint']
        assert issue['delegated_from'] == 'schema_lint'


def test_mg02_invalid_json_is_error_not_pass():
    def runner(argv):
        return {'returncode': 0, 'stdout': 'not-json', 'stderr': ''}

    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-02'], runner=runner)
    assert report['ok'] is False
    assert report['checks'][0]['status'] == 'fail'


# ---------------------------------------------------------------- MG-05
def _binding_root(tmp_path: Path):
    root = tmp_path
    _baseline(root)
    _schema(root, 'inspection', ['ERROR', 'WARN', 'INFO'],
            extra='  - id: INFO\n    semantics:\n      readonly_always: true')
    # 上面 extra 会生成重复 INFO 字段；改用直接写完整 YAML
    _write(root / 'meta/schemas/inspection.yaml', '''
id: inspection
table_name: inspection
fields:
  - id: ERROR
    db_column: ERROR
  - id: WARN
    db_column: WARN
  - id: INFO
    db_column: INFO
    semantics:
      readonly_always: true
''')
    _write(root / 'meta/config/masterdata_service_bindings.yaml', '''
version: 1
bindings:
  - id: demo.ok
    schema: inspection
    module: meta.tools.masterdata_common
    constants:
      columns: SEVERITIES
    snapshot:
      schema: inspection
      source_object: inspection
      fields: [INFO]
      write_point: default_root
      readonly_always: true
''')
    return root


def test_mg05_binding_positive_passes(tmp_path):
    root = _binding_root(tmp_path)
    report = gate.run_meta_gate(root, checks=['MG-05'])
    check = report['checks'][0]
    assert check['status'] == 'pass', check['issues']
    assert report['ok'] is True


def test_mg05_negative_column_write_point_and_readonly(tmp_path):
    root = _binding_root(tmp_path)
    _write(root / 'meta/config/masterdata_service_bindings.yaml', '''
version: 1
bindings:
  - id: demo.bad
    schema: inspection
    module: meta.tools.masterdata_common
    constants:
      columns: NOT_EXISTS_CONST
    snapshot:
      schema: inspection
      source_object: inspection
      fields: [WARN]
      write_point: no_such_func
      readonly_always: true
''')
    report = gate.run_meta_gate(root, checks=['MG-05'])
    msgs = ' | '.join(i['message'] for i in report['checks'][0]['issues'])
    assert 'NOT_EXISTS_CONST' in msgs
    assert 'no_such_func' in msgs
    assert '未声明 readonly_always' in msgs
    assert report['ok'] is False
    for issue in report['checks'][0]['issues']:
        assert issue['fix_hint']


def test_mg05_missing_registry_and_schema_column_mismatch(tmp_path):
    root = tmp_path
    _baseline(root)
    report = gate.run_meta_gate(root, checks=['MG-05'])
    assert report['checks'][0]['status'] == 'fail'
    assert 'masterdata_service_bindings.yaml' in report['checks'][0]['issues'][0]['fix_hint']

    _schema(root, 'inspection_plan', ['id', 'code'])
    _write(root / 'meta/config/masterdata_service_bindings.yaml', '''
version: 1
bindings:
  - id: demo.col
    schema: inspection_plan
    module: meta.tools.masterdata_common
    constants:
      columns: SEVERITIES
''')
    report = gate.run_meta_gate(root, checks=['MG-05'])
    msgs = ' | '.join(i['message'] for i in report['checks'][0]['issues'])
    assert '不在 schema' in msgs


# ---------------------------------------------------------------- MG-06
def test_mg06_readonly_field_in_editable_form(tmp_path):
    root = tmp_path
    _baseline(root)
    _write(root / 'meta/schemas/demo.yaml', '''
id: demo
table_name: demo
fields:
  - id: status
    semantics:
      readonly_always: true
  - id: name
ui_view_config:
  form:
    sections:
      - columns:
          - field: status
          - field: name
''')
    report = gate.run_meta_gate(root, checks=['MG-06'], runner=_ok_runner)
    check = report['checks'][0]
    assert check['status'] == 'fail'
    assert 'status' in check['issues'][0]['message']
    assert check['issues'][0]['fix_hint']

    _write(root / 'meta/schemas/demo.yaml', '''
id: demo
table_name: demo
fields:
  - id: status
    semantics:
      readonly_always: true
ui_view_config:
  form:
    sections:
      - columns:
          - field: status
            readonly: true
''')
    report = gate.run_meta_gate(root, checks=['MG-06'], runner=_ok_runner)
    assert report['checks'][0]['status'] == 'pass'


# ---------------------------------------------------------------- MG-07
def test_mg07_hardcode_rules_and_baseline(tmp_path):
    root = tmp_path
    _baseline(root)
    _write(root / 'meta/services/bad_service.py', '''
AQL_TABLE = ((0.65, 1.5, 2.5), (1.0, 2.5, 4.0), (0.65, 1.0, 1.5))
DEFAULT = 'full,fixed,percentage'
CODE = f"CAL-{datetime.strftime(d, '%Y%m')}"
''')
    report = gate.run_meta_gate(root, checks=['MG-07'])
    check = report['checks'][0]
    rule_ids = {i['rule_id'] for i in check['issues']}
    assert {'HD-01', 'HD-02', 'HD-04'} <= rule_ids
    assert check['status'] == 'fail'
    for issue in check['issues']:
        assert issue['fix_hint']

    # 基线命中 → 不计新违规（只减不增），但 stale 给出 WARN
    _write(root / 'meta/config/masterdata_baselines.yaml', '''
version: 1
gate: []
hardcode:
  - key: "HD-01|meta/services/bad_service.py|AQL_TABLE"
    owner: t
    reason: legacy
    expires_on: "2099-01-01"
    approved_by: "test-approver"
    decision_ref: "DEC-TEST-001"
  - key: "HD-02|meta/services/bad_service.py|bad_service"
    owner: t
    reason: legacy
    expires_on: "2099-01-01"
    approved_by: "test-approver"
    decision_ref: "DEC-TEST-002"
  - key: "HD-04|meta/services/bad_service.py|bad_service"
    owner: t
    reason: legacy
    expires_on: "2099-01-01"
    approved_by: "test-approver"
    decision_ref: "DEC-TEST-003"
lint: []
seed: []
''')
    report = gate.run_meta_gate(root, checks=['MG-07'])
    check = report['checks'][0]
    assert check['status'] == 'pass'
    assert all(i['baseline_hit'] for i in check['issues'])
    assert report['summary']['baseline'] == 3


def test_baseline_expired_or_missing_fields_are_errors(tmp_path):
    root = tmp_path
    _write(root / 'meta/config/masterdata_baselines.yaml', '''
version: 1
gate:
  - key: "k1"
    owner: ""
    reason: ""
    expires_on: "2020-01-01"
hardcode: []
lint: []
seed: []
''')
    issues = common.baseline_meta_issues(
        common.load_baselines(root), today=dt.date(2026, 12, 21))
    messages = ' | '.join(i['message'] for i in issues)
    assert '缺 owner' in messages
    assert '已过期' in messages
    assert all(i['fix_hint'] for i in issues)


# ---------------------------------------------------------------- MG-03
def _seed_root(tmp_path: Path, manifest_text: str = '', yaml_text: str = ''):
    root = tmp_path
    _baseline(root)
    _schema(root, 'demo_seed', ['id', 'code'])
    if manifest_text:
        _write(root / 'meta/migrations/v900__demo_seed.py', '''
SEED_MANIFEST = %s

def migrate(db_path, skip_backup=False):
    return True

def rollback(db_path):
    return True
''' % manifest_text)
    elif yaml_text:
        _write(root / 'meta/migrations/v900__demo_seed.py',
               'def migrate(db_path, skip_backup=False):\n    return True\n'
               'def rollback(db_path):\n    return True\n')
    if yaml_text:
        _write(root / 'meta/seeds/demo.yaml', yaml_text)
    return root


def test_mg03_manifest_valid_and_replay_skipped(tmp_path):
    root = _seed_root(tmp_path,
                      manifest_text="{'seed_id': 'demo', 'table': 'demo_seed', "
                                    "'natural_key': ['code'], 'row_count': 2}")
    report = seed_gate.run_seed_gate(root)
    assert report['ok'] is True
    ids = [c['id'] for c in report['checks']]
    assert 'MG-03' in ids and 'MG-03-replay' in ids
    replay = [c for c in report['checks'] if c['id'] == 'MG-03-replay'][0]
    assert replay['status'] == 'skipped' and replay['reason']


def test_mg03_manifest_rows_forbidden_and_natural_key_checked(tmp_path):
    root = _seed_root(tmp_path,
                      manifest_text="{'seed_id': 'demo', 'table': 'demo_seed', "
                                    "'natural_key': ['nope'], 'row_count': 1, 'rows': []}")
    report = seed_gate.run_seed_gate(root)
    check = [c for c in report['checks'] if c['id'] == 'MG-03'][0]
    msgs = ' | '.join(i['message'] for i in check['issues'])
    assert 'rows' in msgs and 'natural_key' in msgs
    assert report['ok'] is False


def test_mg03_yaml_declared_and_legacy_warn(tmp_path):
    root = tmp_path
    _baseline(root)
    _schema(root, 'demo_seed', ['id', 'code'])
    _write(root / 'meta/migrations/v900__demo_seed.py',
           'def migrate(db_path, skip_backup=False):\n    return True\n'
           'def rollback(db_path):\n    return True\n')
    _write(root / 'meta/seeds/legacy.yaml', 'domain: demo\nrecords: []\n')
    report = seed_gate.run_seed_gate(root)
    check = [c for c in report['checks'] if c['id'] == 'MG-03'][0]
    assert check['status'] == 'pass'
    assert any(i['severity'] == 'WARN' and '未纳管' in i['message'] for i in check['issues'])

    _write(root / 'meta/seeds/demo.yaml', '''
seed_id: demo
migration: v900__demo_seed.py
table: demo_seed
natural_key: [code]
rows:
  - code: A
  - bad_col: B
''')
    report = seed_gate.run_seed_gate(root)
    check = [c for c in report['checks'] if c['id'] == 'MG-03'][0]
    msgs = ' | '.join(i['message'] for i in check['issues'])
    assert 'bad_col' in msgs


# ---------------------------------------------------------------- MG-04
def _perm_root(tmp_path: Path):
    root = tmp_path
    _baseline(root)
    _write(root / 'meta/schemas/demo_md.yaml', '''
id: demo_md
table_name: demo_md
master_data_profile:
  domain: demo
authorization:
  permissions:
    read: ["demo_md:read"]
fields:
  - id: id
''')
    _write(root / 'meta/migrations/v900__demo_perm.py', '''
PERMISSIONS = (('demo_md:read', '查看'),)
MENUS = ({'menu_code': 'demo-menu', 'required_permissions': ['demo_md:read']},)
VIEWER_GRANTS = ('demo_md:read',)
def migrate(db_path, skip_backup=False):
    return True
def rollback(db_path):
    return True
''')
    _write(root / 'meta/scripts/init_menu_permissions.py',
           "MIGRATION_OWNED_MENUS = ('demo-menu',)\n")
    return root


def test_mg04_positive_and_missing_menu_retention(tmp_path):
    root = _perm_root(tmp_path)
    report = perm_gate.run_permission_menu_gate(root)
    check = report['checks'][0]
    assert check['status'] == 'pass', check['issues']

    _write(root / 'meta/scripts/init_menu_permissions.py',
           "MIGRATION_OWNED_MENUS = ()\n")
    report = perm_gate.run_permission_menu_gate(root)
    check = report['checks'][0]
    assert check['status'] == 'fail'
    msgs = ' | '.join(i['message'] for i in check['issues'])
    assert 'demo-menu' in msgs and '保留名单' in msgs


def test_mg04_non_masterdata_object_not_forced(tmp_path):
    root = tmp_path
    _baseline(root)
    _write(root / 'meta/schemas/plain_bo.yaml', '''
id: plain_bo
table_name: plain_bo
authorization:
  permissions:
    read: ["plain_bo:read"]
fields:
  - id: id
''')
    report = perm_gate.run_permission_menu_gate(root)
    assert report['checks'][0]['status'] == 'pass'


# ---------------------------------------------------------------- MG-03 replay
def _replay_root(tmp_path: Path, body: str, manifest: str):
    root = tmp_path
    _baseline(root)
    _schema(root, 'demo_seed', ['id', 'code'])
    _write(root / 'meta/migrations/v900__demo_seed.py', '''
import sqlite3
SEED_MANIFEST = %s

def migrate(db_path, skip_backup=False):
%s

def rollback(db_path):
    return True
''' % (manifest, body))
    return root


def test_mg03_replay_idempotent_and_row_count_pass(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: MG-03 回放门禁直接建 SQLite 库，PG 下显式 skip')
    root = _replay_root(tmp_path, '''
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE IF NOT EXISTS demo_seed (id INTEGER PRIMARY KEY, code TEXT UNIQUE)')
    conn.execute('INSERT OR IGNORE INTO demo_seed (code) VALUES (?)', ('A',))
    conn.execute('INSERT OR IGNORE INTO demo_seed (code) VALUES (?)', ('B',))
    conn.commit()
    conn.close()
    return True''',
                                "{'seed_id': 'demo', 'table': 'demo_seed', "
                                "'natural_key': ['code'], 'row_count': 2}")
    report = seed_gate.run_seed_gate(root, replay=True)
    assert report['ok'] is True, report['issues']
    replay = [c for c in report['checks'] if c['id'] == 'MG-03-replay'][0]
    assert replay['status'] == 'pass'
    assert '1 个回放目标通过' in replay['reason']


def test_mg03_replay_uses_declared_prereq_schema(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: MG-03 回放门禁直接建 SQLite 库，PG 下显式 skip')
    root = tmp_path
    _baseline(root)
    _schema(root, 'demo_seed', ['id', 'code'])
    _write(root / 'meta/migrations/v901__demo_prereq_seed.py', '''
import sqlite3
SEED_MANIFEST = {'seed_id': 'demo_prereq', 'table': 'demo_seed',
                 'natural_key': ['code'], 'row_count': 1}
REPLAY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS demo_seed (id INTEGER PRIMARY KEY, code TEXT UNIQUE)
"""

def migrate(db_path, skip_backup=False):
    conn = sqlite3.connect(db_path)
    conn.execute('INSERT OR IGNORE INTO demo_seed (code) VALUES (?)', ('A',))
    conn.commit()
    conn.close()
    return True

def rollback(db_path):
    return True
''')
    report = seed_gate.run_seed_gate(root, replay=True)
    assert report['ok'] is True, report['issues']
    replay = [c for c in report['checks'] if c['id'] == 'MG-03-replay'][0]
    assert replay['status'] == 'pass'
    assert '1 个回放目标通过' in replay['reason']


def test_mg03_replay_row_count_mismatch_and_non_idempotent(tmp_path):
    if _b230_tds.current_backend() != 'sqlite':
        pytest.skip('批230: MG-03 回放门禁直接建 SQLite 库，PG 下显式 skip')
    root = _replay_root(tmp_path, '''
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE IF NOT EXISTS demo_seed (id INTEGER PRIMARY KEY, code TEXT)')
    conn.execute('INSERT INTO demo_seed (code) VALUES (?)', ('A',))
    conn.commit()
    conn.close()
    return True''',
                                "{'seed_id': 'demo', 'table': 'demo_seed', "
                                "'natural_key': ['code'], 'row_count': 2}")
    report = seed_gate.run_seed_gate(root, replay=True)
    assert report['ok'] is False
    replay = [c for c in report['checks'] if c['id'] == 'MG-03-replay'][0]
    msgs = ' | '.join(i['message'] for i in replay['issues'])
    assert 'row_count=2' in msgs
    assert '不幂等' in msgs
    for issue in replay['issues']:
        assert issue['fix_hint']


# ---------------------------------------------------------------- real repo
def test_real_repo_mg01_to_mg07_pass():
    # MG-03/04/07 以外依赖外部进程的检查用最小 runner 隔离；真实仓库必须零 ERROR
    def runner(argv):
        joined = ' '.join(argv)
        if 'schema_lint' in joined:
            return {'returncode': 0, 'stdout': '[]', 'stderr': ''}
        if 'validate_ui_view_config' in joined:
            return {'returncode': 0, 'stdout': '', 'stderr': ''}
        return {'returncode': 0, 'stdout': '', 'stderr': ''}

    report = gate.run_meta_gate(REAL_ROOT, checks=['MG-03', 'MG-04', 'MG-05', 'MG-06', 'MG-07'],
                                runner=runner)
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
