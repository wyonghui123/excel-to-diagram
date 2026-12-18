# -*- coding: utf-8 -*-
"""[v445 2026-12-03] 战略合同红线比对契约测试（P2）。

覆盖:
  · diff 的偏离级别阈值（none / minor / major）；
  · compare_versions 按 clause_code 对比上一 published 版本（新增/删除/修改）；
  · 首次发布无上一版本时全部 none；版本不存在抛 VERSION_NOT_FOUND。
"""

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services.strategic_contract_redline import compare_versions, diff


class FakeDS:
    """按 SQL 特征返回版本与快照。"""

    def __init__(self, *, versions=None, snapshots=None):
        self.versions = list(versions or [])
        self.snapshots = list(snapshots or [])

    def query(self, sql, params=None):
        text = ' '.join(sql.lower().split())
        params = list(params or [])
        if 'from contract_versions where id' in text:
            return [v for v in self.versions
                    if v['id'] == params[0] and v['contract_id'] == params[1]]
        if 'from contract_versions' in text and "status = 'published'" in text:
            return [v for v in self.versions
                    if v['contract_id'] == params[0]
                    and v['status'] == 'published'
                    and v['id'] != params[1]]
        if 'from contract_versions' in text:
            rows = [v for v in self.versions if v['contract_id'] == params[0]]
            return sorted(rows, key=lambda v: v['version_no'],
                          reverse=True)[:1]
        if 'from contract_clause_snapshots' in text:
            return [dict(s) for s in self.snapshots
                    if s['version_id'] == params[0]]
        raise AssertionError('unexpected query: ' + sql)


def make_version(version_id, version_no, status='pending', contract_id=1):
    return {'id': version_id, 'contract_id': contract_id,
            'version_no': version_no, 'status': status}


def make_snapshot(version_id, clause_code, body_text, title='条款', mandatory=1):
    return {'version_id': version_id, 'clause_code': clause_code,
            'title': title, 'body_text': body_text,
            'is_mandatory': mandatory}


def test_diff_identical_text_is_none():
    result = diff('同一段文本', '同一段文本')

    assert result['change_ratio'] == 0
    assert result['deviation_level'] == 'none'
    assert [seg['op'] for seg in result['segments']] == ['equal']


def test_diff_small_change_is_minor():
    result = diff('双方应对保密信息保密。', '双方应对保密信息保密！')

    assert 0 < result['change_ratio'] <= 0.1
    assert result['deviation_level'] == 'minor'


def test_diff_large_change_is_major():
    result = diff('双方应对保密信息保密。', '完全不同的内容')

    assert result['change_ratio'] > 0.1
    assert result['deviation_level'] == 'major'


def test_diff_empty_target_is_major():
    result = diff('有正文', '')

    assert result['change_ratio'] == 1.0
    assert result['deviation_level'] == 'major'


def test_compare_versions_reports_added_removed_changed():
    ds = FakeDS(
        versions=[make_version(10, 1, 'published'), make_version(11, 2)],
        snapshots=[
            make_snapshot(10, 'CL-001', '双方应对保密信息保密。'),
            make_snapshot(10, 'CL-002', '争议由甲方所在地法院管辖。'),
            make_snapshot(11, 'CL-001', '双方应对保密信息保密！'),
            make_snapshot(11, 'CL-003', '新增不可抗力条款。'),
        ])

    result = compare_versions(ds, 1, 11)

    assert result['previous_version_id'] == 10
    assert result['previous_version_no'] == 1
    by_code = {row['clause_code']: row for row in result['clauses']}
    assert set(by_code) == {'CL-001', 'CL-002', 'CL-003'}
    assert by_code['CL-001']['op'] == 'changed'
    assert by_code['CL-002']['op'] == 'removed'
    assert by_code['CL-002']['deviation_level'] == 'major'
    assert by_code['CL-003']['op'] == 'added'
    assert by_code['CL-003']['deviation_level'] == 'major'

    summary = result['summary']
    assert summary['changed_count'] == 1
    assert summary['removed_count'] == 1
    assert summary['added_count'] == 1
    assert summary['deviation_distribution']['major'] == 2
    assert summary['deviation_distribution']['minor'] == 1
    assert summary['max_deviation_level'] == 'major'


def test_compare_versions_without_previous_is_all_none():
    ds = FakeDS(
        versions=[make_version(11, 1)],
        snapshots=[make_snapshot(11, 'CL-001', '首次发布正文。')])

    result = compare_versions(ds, 1, 11)

    assert result['previous_version_id'] is None
    row = result['clauses'][0]
    assert row['op'] == 'unchanged'
    assert row['deviation_level'] == 'none'
    assert result['summary']['max_deviation_level'] == 'none'


def test_compare_versions_uses_latest_version_when_id_omitted():
    ds = FakeDS(
        versions=[make_version(10, 1, 'published'), make_version(11, 2)],
        snapshots=[make_snapshot(11, 'CL-001', '正文。')])

    result = compare_versions(ds, 1)

    assert result['version_id'] == 11


def test_compare_versions_unknown_version_raises():
    ds = FakeDS(versions=[make_version(11, 1)], snapshots=[])

    with pytest.raises(ContractError) as excinfo:
        compare_versions(ds, 1, 99)

    assert excinfo.value.code == ContractErrorCode.VERSION_NOT_FOUND