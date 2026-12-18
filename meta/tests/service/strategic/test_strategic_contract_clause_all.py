# -*- coding: utf-8 -*-
"""[v445/v446 2026-12-03] 战略合同条款域契约测试（P2）。

合并自:
  · test_strategic_contract_clause_triggers.py（条件触发规则）
  · test_strategic_contract_clause_insight.py（条款检索 / 风险看板）
  · test_strategic_contract_examples.py（示例条款数据，EXAMPLE ONLY）

覆盖:
  · 7 种条件运算符 + 字段缺失/None 不触发 + 规则文件降级；
  · search_clauses / search_snapshots 过滤分页与租户下推；
  · risk_dashboard 偏离分布 / 强制条款 / 高风险条款；
  · 示例夹具完整性、示例规则驱动、红线比对、示例库检索看板。

ALLOW_RAW_SQL: 仅示例条款夹具在内存 sqlite3 建表/插行，不触碰项目数据库。
"""

from pathlib import Path

import yaml

from meta.services.strategic_contract_clause_insight import (
    risk_dashboard,
    search_clauses,
    search_snapshots,
)
from meta.services.strategic_contract_clause_triggers import (
    evaluate,
    load_rules,
    rule_snapshot,
    triggered_clause_codes,
)
from meta.services.strategic_contract_redline import compare_versions, diff
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
import pytest

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))


def test_evaluate_supports_all_operators():
    contract = {
        'amount': 100000,
        'counterparty_type': 'supplier',
        'title': '年度框架',
    }
    rules = [
        {'id': 'r1', 'when': {'field': 'amount', 'op': '>=', 'value': 50000},
         'required_clause_codes': ['CL-A']},
        {'id': 'r2', 'when': {'field': 'amount', 'op': '>', 'value': 200000},
         'required_clause_codes': ['CL-B']},
        {'id': 'r3', 'when': {'field': 'amount', 'op': '<=', 'value': 100000},
         'required_clause_codes': ['CL-C']},
        {'id': 'r4', 'when': {'field': 'amount', 'op': '<', 'value': 100000},
         'required_clause_codes': ['CL-D']},
        {'id': 'r5',
         'when': {'field': 'counterparty_type', 'op': '==',
                  'value': 'supplier'},
         'required_clause_codes': ['CL-E']},
        {'id': 'r6',
         'when': {'field': 'counterparty_type', 'op': '!=',
                  'value': 'customer'},
         'required_clause_codes': ['CL-F']},
        {'id': 'r7',
         'when': {'field': 'counterparty_type', 'op': 'in',
                  'value': ['supplier', 'partner']},
         'required_clause_codes': ['CL-G']},
        {'id': 'r8', 'when': {'field': 'absent_field', 'op': '==',
                              'value': 'x'},
         'required_clause_codes': ['CL-H']},
        {'id': 'r9', 'when': {'field': 'amount', 'op': 'in',
                              'value': [100000]},
         'required_clause_codes': ['CL-I']},
    ]

    assert evaluate(contract, rules) == [
        'CL-A', 'CL-C', 'CL-E', 'CL-F', 'CL-G', 'CL-I']


def test_evaluate_dedupes_and_sorts_codes():
    contract = {'amount': 10}
    rules = [
        {'id': 'r1', 'when': {'field': 'amount', 'op': '>=', 'value': 0},
         'required_clause_codes': ['CL-2', 'CL-1']},
        {'id': 'r2', 'when': {'field': 'amount', 'op': '>=', 'value': 0},
         'required_clause_codes': ['CL-1']},
    ]

    assert evaluate(contract, rules) == ['CL-1', 'CL-2']


def test_evaluate_compares_bool_and_numeric_strings():
    contract = {'is_external': 1, 'amount': '1000'}
    rules = [
        {'id': 'r1', 'when': {'field': 'is_external', 'op': '==',
                              'value': True},
         'required_clause_codes': ['CL-BOOL']},
        {'id': 'r2', 'when': {'field': 'amount', 'op': '>=', 'value': 500},
         'required_clause_codes': ['CL-NUM']},
    ]

    assert evaluate(contract, rules) == ['CL-BOOL', 'CL-NUM']


def test_evaluate_skips_none_value():
    contract = {'amount': None}
    rules = [{'id': 'r1', 'when': {'field': 'amount', 'op': '!=', 'value': 0},
              'required_clause_codes': ['CL-A']}]

    assert evaluate(contract, rules) == []


def test_load_rules_skips_invalid_rules(tmp_path):
    rule_file = tmp_path / 'rules.yaml'
    rule_file.write_text(
        'version: 1\n'
        'rules:\n'
        '  - id: bad-when\n'
        '    required_clause_codes: [CL-X]\n'
        '  - id: bad-op\n'
        '    when: {field: amount, op: "~", value: 1}\n'
        '    required_clause_codes: [CL-X]\n'
        '  - id: no-codes\n'
        '    when: {field: amount, op: ">=", value: 1}\n'
        '    required_clause_codes: []\n'
        '  - id: ok\n'
        '    when: {field: amount, op: ">=", value: 1}\n'
        '    required_clause_codes: [CL-OK]\n',
        encoding='utf-8')

    rules = load_rules(rule_file)

    assert [rule['id'] for rule in rules] == ['ok']


def test_load_rules_missing_file_returns_empty(tmp_path):
    assert load_rules(tmp_path / 'missing.yaml') == []


def test_default_seed_has_no_rules():
    """默认种子只声明结构，不编造条款编码。"""
    conn = _p2_mem_conn()
    try:
        assert load_rules(ds=conn) == []
    finally:
        conn.close()


def test_triggered_clause_codes_uses_given_rules():
    contract = {'amount': 10}
    rules = [{'id': 'r1', 'when': {'field': 'amount', 'op': '>', 'value': 5},
              'required_clause_codes': ['CL-A']}]

    assert triggered_clause_codes(contract, rules) == ['CL-A']


def test_rule_snapshot_records_explicit_rules():
    contract = {'tenant_id': 3, 'contract_type_id': 7, 'amount': 10}
    rules = [{'id': 'r1', 'rule_key': 'KR-1', 'source_layer': 'tenant',
              'version': 'v2', 'when': {'field': 'amount', 'op': '>',
                                        'value': 5},
              'required_clause_codes': ['CL-A']}]

    snapshot = rule_snapshot(contract, rules)

    assert snapshot['snapshot_version'] == 1
    assert snapshot['tenant_id'] == 3
    assert snapshot['contract_type_id'] == 7
    assert snapshot['no_hit_policy'] == 'allow'
    assert snapshot['required_clause_codes'] == ['CL-A']
    assert snapshot['rules'][0]['rule_key'] == 'KR-1'
    assert snapshot['rules'][0]['version'] == 'v2'
    assert snapshot['rules'][0]['matched'] is True


def test_rule_snapshot_degrades_to_empty_when_no_rules():
    contract = {'tenant_id': 3}

    snapshot = rule_snapshot(contract, [])

    assert snapshot['snapshot_version'] == 1
    assert snapshot['rules'] == []
    assert snapshot['required_clause_codes'] == []


# ------------------------------------------------- 条款级检索 / 风险看板（insight）


class FakeDS:
    def __init__(self):
        self.queries = []

    def execute(self, sql, params=None):
        # tenant_sql_guard.has_tenant_column 用 PRAGMA 探针；桩库声明带 tenant_id。
        class _Cursor:
            def fetchall(self):
                return [(0, 'id', 'INTEGER', 0, None, 0),
                        (1, 'tenant_id', 'INTEGER', 0, None, 0)]
        return _Cursor()

    def query(self, sql, params=None):
        self.queries.append((sql, list(params or [])))
        text = ' '.join(sql.lower().split())
        if 'count(distinct v.contract_id)' in text:
            return [{'cnt': 2}]
        if 'group by deviation_level' in text:
            return [
                {'deviation_level': 'none', 'cnt': 3, 'mandatory_cnt': 1},
                {'deviation_level': 'minor', 'cnt': 2, 'mandatory_cnt': 1},
                {'deviation_level': 'major', 'cnt': 1, 'mandatory_cnt': 1},
            ]
        if 'group by clause_code' in text:
            return [{'clause_code': 'CL-001', 'cnt': 3, 'major_cnt': 2}]
        if 'count(*) as cnt from contract_clauses' in text:
            return [{'cnt': 5}]
        if 'from contract_clauses' in text:
            return [{'id': 1, 'clause_code': 'CL-001', 'title': '保密',
                     'category_code': 'legal', 'version_no': 2,
                     'status': 'active', 'is_mandatory': 1,
                     'effective_from': '2026-01-01', 'effective_to': None}]
        if 'from contract_clause_snapshots s' in text:
            return [{'id': 9, 'version_id': 11, 'clause_code': 'CL-001',
                     'title': '保密', 'body_text': '正文',
                     'is_mandatory': 1, 'deviation_level': 'major',
                     'text_hash': 'a' * 64, 'accepted_by': None,
                     'accepted_at': None, 'version_no': 2,
                     'contract_id': 1, 'contract_no': 'SC-0001',
                     'contract_title': '年度框架'}]
        raise AssertionError('unexpected query: ' + sql)

    def last_sql(self):
        return self.queries[-1][0]

    def last_params(self):
        return self.queries[-1][1]


def test_search_clauses_filters_and_paginates():
    ds = FakeDS()

    result = search_clauses(ds, keyword='保密', status='active',
                            limit=10, offset=5)

    assert result['count'] == 1
    assert result['limit'] == 10
    assert result['offset'] == 5
    assert result['items'][0]['clause_code'] == 'CL-001'
    sql = ds.last_sql()
    assert 'clause_code LIKE ?' in sql
    assert 'status = ?' in sql
    assert ds.last_params() == ['%保密%', '%保密%', '%保密%', 'active', 10, 5]


def test_search_clauses_without_filters_has_no_where():
    ds = FakeDS()

    search_clauses(ds)

    assert ' WHERE ' not in ds.last_sql()
    assert ds.last_params() == [50, 0]


def test_search_clauses_clamps_pagination():
    ds = FakeDS()

    result = search_clauses(ds, limit=501, offset=-3)

    assert result['limit'] == 500
    assert result['offset'] == 0


def test_search_snapshots_joins_contract_fields():
    ds = FakeDS()

    result = search_snapshots(ds, keyword='保密', contract_id=1,
                              deviation_level='major', limit=20, offset=0)

    item = result['items'][0]
    assert item['contract_no'] == 'SC-0001'
    assert item['contract_title'] == '年度框架'
    assert item['deviation_level'] == 'major'
    sql = ds.last_sql().lower()
    assert 'join contract_versions v' in sql
    assert 'join contracts c' in sql
    assert 'v.contract_id = ?' in sql
    assert 's.deviation_level = ?' in sql
    assert ds.last_params() == [
        '%保密%', '%保密%', '%保密%', 1, 'major', 20, 0]


def test_risk_dashboard_aggregates_metrics():
    ds = FakeDS()

    result = risk_dashboard(ds)

    assert result['clause_count'] == 5
    assert result['snapshot_count'] == 6
    assert result['deviation_distribution'] == {
        'none': 3, 'minor': 2, 'major': 1}
    assert result['mandatory_with_deviation'] == 2
    assert result['top_risky_clauses'] == [
        {'clause_code': 'CL-001', 'deviation_count': 3, 'major_count': 2}]
    assert result['contracts_with_major'] == 2


def test_risk_dashboard_pushes_tenant_filter():
    ds = FakeDS()

    risk_dashboard(ds, tenant_id=42)

    sqls = [sql for sql, _ in ds.queries]
    assert any('tenant_id = ?' in sql for sql in sqls)
    assert any('s.tenant_id = ?' in sql for sql in sqls)
    assert all(42 in params for _, params in ds.queries)


# ------------------------------------------------- 示例条款数据（EXAMPLE ONLY）

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / 'fixtures' / 'strategic_contract_clause_examples.yaml')

REQUIRED_CLAUSE_FIELDS = (
    'clause_code', 'title', 'category_code', 'body_text')


class SqliteDS:
    """把 sqlite3 连接包装成服务使用的只读数据源。"""

    def __init__(self, connection):
        self._connection = connection

    def query(self, sql, params=None):
        cursor = self._connection.execute(sql, list(params or []))
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        # 租户列探针（has_tenant_column）走 execute + fetchall，直接透传连接。
        return self._connection.execute(sql, list(params or []))


def load_fixture():
    return yaml.safe_load(FIXTURE.read_text(encoding='utf-8'))


def clause_map(fixture):
    return {row['clause_code']: row for row in fixture['clauses']}


def build_example_db(fixture):
    """按示例条款建库；版本 11 相对已发布版本 10 产生 minor / major 偏离。"""
    connection = _p2_mem_conn()
    connection.executescript(
        """
        CREATE TABLE contracts (
            id INTEGER PRIMARY KEY, contract_no TEXT, title TEXT);
        CREATE TABLE contract_versions (
            id INTEGER PRIMARY KEY, contract_id INTEGER,
            version_no INTEGER, status TEXT);
        CREATE TABLE contract_clauses (
            id INTEGER PRIMARY KEY, clause_code TEXT, title TEXT,
            category_code TEXT, version_no INTEGER, status TEXT,
            is_mandatory INTEGER, effective_from TEXT, effective_to TEXT,
            body_text TEXT, tenant_id INTEGER);
        CREATE TABLE contract_clause_snapshots (
            id INTEGER PRIMARY KEY, version_id INTEGER, clause_code TEXT,
            title TEXT, body_text TEXT, is_mandatory INTEGER,
            deviation_level TEXT, text_hash TEXT, accepted_by INTEGER,
            accepted_at TEXT, tenant_id INTEGER);
        """
    )
    connection.execute(
        'INSERT INTO contracts (id, contract_no, title) VALUES (?, ?, ?)',
        (1, 'SC-EXAMPLE-0001', '示例互保保密协议'))
    connection.execute(
        'INSERT INTO contract_versions (id, contract_id, version_no, status) '
        'VALUES (?, ?, ?, ?)', (10, 1, 1, 'published'))
    connection.execute(
        'INSERT INTO contract_versions (id, contract_id, version_no, status) '
        'VALUES (?, ?, ?, ?)', (11, 1, 2, 'pending'))

    base = clause_map(fixture)
    # 版本 2 的正文调整：CL-NDA-003 大幅改写（major）、CL-NDA-004 数字微调
    # （minor）、CL-NDA-008 删除（major），其余保持原样。
    targets = {code: row['body_text'] for code, row in base.items()}
    targets['CL-NDA-003'] = '本条已删除，双方另行约定保密义务。'
    targets['CL-NDA-004'] = base['CL-NDA-004']['body_text'].replace(
        '三十（30）日', '三十一（31）日')
    targets.pop('CL-NDA-008')

    snapshot_id = 1000
    for code, row in base.items():
        connection.execute(
            'INSERT INTO contract_clauses (clause_code, title, category_code, '
            'version_no, status, is_mandatory, effective_from, effective_to, '
            'body_text, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (code, row['title'], row['category_code'], row['version_no'],
             row['status'], row['is_mandatory'], '2026-01-01', None,
             row['body_text'], 1))

        snapshot_id += 1
        connection.execute(
            'INSERT INTO contract_clause_snapshots (id, version_id, '
            'clause_code, title, body_text, is_mandatory, deviation_level, '
            'text_hash, accepted_by, accepted_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (snapshot_id, 10, code, row['title'], row['body_text'],
             row['is_mandatory'], 'none', 'a' * 64, None, None, 1))

        if code not in targets:
            continue
        level = diff(row['body_text'], targets[code])['deviation_level']
        snapshot_id += 1
        connection.execute(
            'INSERT INTO contract_clause_snapshots (id, version_id, '
            'clause_code, title, body_text, is_mandatory, deviation_level, '
            'text_hash, accepted_by, accepted_at, tenant_id) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (snapshot_id, 11, code, row['title'], targets[code],
             row['is_mandatory'], level, 'b' * 64, None, None, 1))

    connection.commit()

    # 第二个租户的最小数据集，用于验证条检索 / 快照 / 看板的租户隔离。
    connection.execute(
        'INSERT INTO contracts (id, contract_no, title) VALUES (?, ?, ?)',
        (2, 'SC-EXAMPLE-0002', '租户二示例合同'))
    connection.execute(
        'INSERT INTO contract_versions (id, contract_id, version_no, status) '
        'VALUES (?, ?, ?, ?)', (20, 2, 1, 'published'))
    connection.execute(
        'INSERT INTO contract_clauses (clause_code, title, category_code, '
        'version_no, status, is_mandatory, effective_from, effective_to, '
        'body_text, tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ('CL-NDA-T2', '示例隔离条款', 'legal', 1, 'active', 0,
         '2026-01-01', None, '仅用于跨租户隔离测试。', 2))
    connection.execute(
        'INSERT INTO contract_clause_snapshots (id, version_id, clause_code, '
        'title, body_text, is_mandatory, deviation_level, text_hash, '
        'accepted_by, accepted_at, tenant_id) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (2000, 20, 'CL-NDA-T2', '示例隔离条款', '仅用于跨租户隔离测试。',
         0, 'major', 'c' * 64, None, None, 2))
    connection.commit()
    return SqliteDS(connection), targets


def test_example_fixture_is_complete_and_attributed():
    fixture = load_fixture()
    metadata = fixture['metadata']

    assert metadata['example_only'] is True
    assert metadata['source_url'].startswith('https://commonpaper.com/')
    assert metadata['license'] == 'CC BY 4.0'

    clauses = fixture['clauses']
    assert len(clauses) >= 8
    codes = [row['clause_code'] for row in clauses]
    assert len(codes) == len(set(codes)), '条款编码必须唯一'
    for row in clauses:
        for field in REQUIRED_CLAUSE_FIELDS:
            assert str(row.get(field) or '').strip(), (
                '%s 缺少必填字段 %s' % (row.get('clause_code'), field))
        assert len(row['body_text'].strip()) >= 20
        assert row['status'] == 'active'
        assert row['version_no'] >= 1

    template = fixture['template']
    assert template['template_code']
    assert set(template['clause_codes']) <= set(codes), '模板引用了未定义条款'


def test_example_trigger_rules_require_matching_clauses():
    fixture = load_fixture()

    rules = evaluate(
        {'is_cross_border': True, 'amount': 500000},
        load_rules(FIXTURE))
    assert rules == ['CL-NDA-005']

    rules = evaluate(
        {'is_cross_border': False, 'amount': 2000000},
        load_rules(FIXTURE))
    assert rules == ['CL-NDA-009']

    rules = evaluate(
        {'is_cross_border': True, 'amount': 2000000},
        load_rules(FIXTURE))
    assert rules == ['CL-NDA-005', 'CL-NDA-009']


def test_example_clause_texts_produce_expected_redline_levels():
    base = clause_map(load_fixture())

    minor = diff(base['CL-NDA-004']['body_text'],
                 base['CL-NDA-004']['body_text'].replace(
                     '三十（30）日', '三十一（31）日'))
    assert minor['deviation_level'] == 'minor'

    major = diff(base['CL-NDA-003']['body_text'], '本条已删除，双方另行约定。')
    assert major['deviation_level'] == 'major'

    unchanged = diff(base['CL-NDA-001']['body_text'],
                     base['CL-NDA-001']['body_text'])
    assert unchanged['deviation_level'] == 'none'


def test_example_versions_compare_by_clause_code():
    ds, _targets = build_example_db(load_fixture())

    result = compare_versions(ds, 1, 11)

    assert result['previous_version_id'] == 10
    by_code = {row['clause_code']: row for row in result['clauses']}
    assert by_code['CL-NDA-003']['op'] == 'changed'
    assert by_code['CL-NDA-003']['deviation_level'] == 'major'
    assert by_code['CL-NDA-004']['deviation_level'] == 'minor'
    assert by_code['CL-NDA-008']['op'] == 'removed'
    assert by_code['CL-NDA-008']['deviation_level'] == 'major'
    assert by_code['CL-NDA-001']['deviation_level'] == 'none'

    summary = result['summary']
    assert summary['clause_count'] == 10
    assert summary['added_count'] == 0
    assert summary['removed_count'] == 1
    assert summary['deviation_distribution']['major'] == 2
    assert summary['max_deviation_level'] == 'major'


def test_example_clauses_feed_search_and_risk_dashboard():
    ds, _targets = build_example_db(load_fixture())

    found = search_clauses(ds, keyword='保密', status='active', limit=50)
    assert found['count'] >= 5

    # 被删除的 CL-NDA-008 只体现在 compare_versions，不产生目标版本快照行。
    risky = search_snapshots(ds, contract_id=1, deviation_level='major')
    assert risky['count'] == 1
    assert {row['clause_code'] for row in risky['items']} == {'CL-NDA-003'}
    assert all(row['contract_no'] == 'SC-EXAMPLE-0001'
               for row in risky['items'])

    dashboard = risk_dashboard(ds, tenant_id=1)
    assert dashboard['clause_count'] == 10
    assert dashboard['snapshot_count'] == 19
    assert dashboard['deviation_distribution'] == {
        'none': 17, 'minor': 1, 'major': 1}
    assert dashboard['mandatory_with_deviation'] == 2
    assert dashboard['contracts_with_major'] == 1
    top_codes = {row['clause_code'] for row in dashboard['top_risky_clauses']}
    assert top_codes == {'CL-NDA-003', 'CL-NDA-004'}


def test_example_clause_search_isolates_tenants():
    ds, _targets = build_example_db(load_fixture())

    tenant2_clauses = search_clauses(ds, keyword='隔离', tenant_id=2)
    assert tenant2_clauses['count'] == 1
    assert tenant2_clauses['items'][0]['clause_code'] == 'CL-NDA-T2'
    assert search_clauses(ds, keyword='隔离', tenant_id=1)['count'] == 0

    tenant2_snapshots = search_snapshots(ds, tenant_id=2)
    assert tenant2_snapshots['count'] == 1
    assert tenant2_snapshots['items'][0]['contract_no'] == 'SC-EXAMPLE-0002'
    assert search_snapshots(
        ds, tenant_id=1, deviation_level='major')['count'] == 1

    dashboard = risk_dashboard(ds, tenant_id=2)
    assert dashboard['clause_count'] == 1
    assert dashboard['snapshot_count'] == 1
    assert dashboard['deviation_distribution']['major'] == 1
    assert dashboard['contracts_with_major'] == 1

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
