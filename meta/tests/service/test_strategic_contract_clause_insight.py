# -*- coding: utf-8 -*-
"""[v445 2026-12-03] 战略合同条款级检索 / 风险看板契约测试（P2）。

覆盖:
  · search_clauses 关键字 + 状态过滤与分页参数；
  · search_snapshots 联表字段（合同编号）与合同/偏离级别过滤；
  · risk_dashboard 汇总偏离分布、强制条款偏离、高风险条款与 major 合同数；
  · tenant_id 过滤下推到 SQL。
"""

from meta.services.strategic_contract_clause_insight import (
    risk_dashboard,
    search_clauses,
    search_snapshots,
)


class FakeDS:
    def __init__(self):
        self.queries = []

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

    result = search_clauses(ds, limit=9999, offset=-3)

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