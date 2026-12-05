# -*- coding: utf-8 -*-
"""[v446 2026-12-03] 战略合同域示例条款数据测试（EXAMPLE ONLY）。

数据来源: Common Paper Mutual NDA Standard Terms v1.0（CC BY 4.0）
覆盖:
  · 示例夹具完整性（唯一编码 / 必填字段 / 模板引用一致 / 来源标注）；
  · 示例触发规则驱动条款条件触发；
  · 示例正文红线比对（diff / compare_versions）；
  · 示例条款写入内存库后的条款检索与风险看板。

说明:
  · 夹具仅为测试/演示数据，不代表真实业务条款库；
  · 使用内置 sqlite3 轻量替身，不连接项目 DB。

ALLOW_RAW_SQL: 仅内存 sqlite3 夹具建表/插示例行，不触碰项目数据库。
"""

import sqlite3
from pathlib import Path

import yaml

from meta.services.strategic_contract_clause_insight import (
    risk_dashboard,
    search_clauses,
    search_snapshots,
)
from meta.services.strategic_contract_clause_triggers import evaluate, load_rules
from meta.services.strategic_contract_redline import compare_versions, diff

FIXTURE = (
    Path(__file__).resolve().parents[1]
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


def load_fixture():
    return yaml.safe_load(FIXTURE.read_text(encoding='utf-8'))


def clause_map(fixture):
    return {row['clause_code']: row for row in fixture['clauses']}


def build_example_db(fixture):
    """按示例条款建库；版本 11 相对已发布版本 10 产生 minor / major 偏离。"""
    connection = sqlite3.connect(':memory:')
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