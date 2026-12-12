# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同运营下发服务契约测试（§8.3 / §8.9）。

覆盖:
  · 仅已发布合同可下发；allow_release=false 跳过；无运营合同跳过；
  · S-05：published 但未生效/已过生效期拒绝下发（日期缺失放行）；
  · 按 strategic_contract_id 反查 + 显式 targets 两种入口；
  · 写回 strategic_contract_id、幂等 upsert contract_links；
  · 单目标失败记 failed 且 handler 回 SC_LINK_SYNC_FAILED；
  · retry 重试与异常回执。
"""

import types

import pytest

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.services.strategic_contract_link import (
    ContractLinkService,
    link_retry_handler,
    link_sync_handler,
)


class FakeDS:
    def __init__(self, *, contract=None, contract_type=None,
                 sales_contracts=None, purchase_contracts=None,
                 links=None):
        self.contract = contract
        self.contract_type = contract_type
        self.sales_contracts = list(sales_contracts or [])
        self.purchase_contracts = list(purchase_contracts or [])
        self.links = list(links or [])
        self.updates = []

    def query(self, sql, params=None):
        text = ' '.join(sql.lower().split())
        params = list(params or [])
        if 'from contracts where id' in text:
            row = self.contract
            return [row] if row and row.get('id') == params[0] else []
        if 'from contract_types where id' in text:
            row = self.contract_type
            return [row] if row and row.get('id') == params[0] else []
        if 'from contract_links where id' in text:
            return [r for r in self.links if r['id'] == params[0]]
        if 'from contract_links where contract_id' in text:
            return [r for r in self.links
                    if r['contract_id'] == params[0]
                    and r['target_bo'] == params[1]
                    and r['target_id'] == params[2]]
        for bo, rows in (('sales_contracts', self.sales_contracts),
                         ('purchase_contracts', self.purchase_contracts)):
            if 'select id from {0} where strategic_contract_id'.format(bo) in text:
                return [{'id': r['id']} for r in rows
                        if r.get('strategic_contract_id') == params[0]]
            if 'from {0} where id'.format(bo) in text:
                return [r for r in rows if r['id'] == params[0]]
        raise AssertionError('unexpected query: ' + sql)

    def update(self, table_name, id_value, data):
        self.updates.append((table_name, id_value, dict(data)))
        if table_name == 'contract_links':
            for row in self.links:
                if row['id'] == id_value:
                    row.update(data)
        for rows in (self.sales_contracts, self.purchase_contracts):
            for row in rows:
                if row['id'] == id_value:
                    row.update(data)
        return True


class FakeFramework:
    def __init__(self):
        self.creates = []

    def execute(self, object_type, action, data):
        assert object_type == 'contract_link'
        assert action == 'crud_create'
        self.creates.append(dict(data))
        return types.SimpleNamespace(
            success=True, message='', data={'id': 900 + len(self.creates)})


@pytest.fixture
def framework():
    return FakeFramework()


def make_contract(**overrides):
    data = {
        'id': 1,
        'status': 'published',
        'contract_type_id': 10,
        'current_version_id': 11,
    }
    data.update(overrides)
    return data


def make_type(**overrides):
    data = {'id': 10, 'is_allow_release': 1}
    data.update(overrides)
    return data


def make_link(**overrides):
    data = {
        'id': 71,
        'contract_id': 1,
        'target_bo': 'sales_contract',
        'target_id': 501,
        'sync_status': 'failed',
        'sync_attempts': 1,
        'synced_version_id': None,
    }
    data.update(overrides)
    return data


def test_sync_discovers_linked_operational_contract(framework):
    ds = FakeDS(
        contract=make_contract(), contract_type=make_type(),
        sales_contracts=[{'id': 501, 'strategic_contract_id': 1}])
    result = ContractLinkService(ds, framework).sync(1)

    assert result['skipped'] is False
    assert result['synced'] == [
        {'target_bo': 'sales_contract', 'target_id': 501, 'link_id': 901}]
    assert framework.creates[0]['sync_status'] == 'synced'
    assert framework.creates[0]['synced_version_id'] == 11
    assert framework.creates[0]['link_role'] == 'execution'
    assert not any(table == 'sales_contracts' for table, _, _ in ds.updates)


def test_sync_explicit_target_writes_back_strategic_contract_id(framework):
    ds = FakeDS(
        contract=make_contract(), contract_type=make_type(),
        purchase_contracts=[{'id': 601, 'strategic_contract_id': None}])
    result = ContractLinkService(ds, framework).sync(
        1, targets=[{'target_bo': 'purchase_contract', 'target_id': 601}])

    assert result['synced'][0]['link_id'] == 901
    assert ('purchase_contracts', 601,
            {'strategic_contract_id': 1}) in ds.updates
    assert framework.creates[0]['target_bo'] == 'purchase_contract'


def test_sync_skips_when_allow_release_disabled(framework):
    ds = FakeDS(contract=make_contract(),
                contract_type=make_type(is_allow_release=0),
                sales_contracts=[{'id': 501, 'strategic_contract_id': 1}])
    result = ContractLinkService(ds, framework).sync(1)

    assert result['skipped'] is True
    assert result['reason'] == 'allow_release_disabled'
    assert framework.creates == []


def test_sync_skips_when_no_operational_contract(framework):
    ds = FakeDS(contract=make_contract(), contract_type=make_type())
    result = ContractLinkService(ds, framework).sync(1)

    assert result['skipped'] is True
    assert result['reason'] == 'no_operational_contract'
    assert framework.creates == []


def test_sync_rejects_unpublished_contract(framework):
    ds = FakeDS(contract=make_contract(status='draft'),
                contract_type=make_type())
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).sync(1)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_PUBLISHED


def test_sync_rejects_contract_without_published_version(framework):
    ds = FakeDS(contract=make_contract(current_version_id=None),
                contract_type=make_type())
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).sync(1)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_PUBLISHED


def test_sync_rejects_not_yet_effective_contract(framework):
    """S-05：effective_from 未到 → 拒绝下发（published 不等于生效）。"""
    ds = FakeDS(contract=make_contract(effective_from='2099-01-01'),
                contract_type=make_type(),
                sales_contracts=[{'id': 501, 'strategic_contract_id': 1}])
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).sync(1)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_EFFECTIVE
    assert exc.value.details['effective_from'] == '2099-01-01'
    assert framework.creates == []


def test_sync_rejects_expired_contract(framework):
    """S-05：effective_to 已过（到期作业尚未扫描）→ 拒绝下发。"""
    ds = FakeDS(contract=make_contract(effective_to='2000-01-01'),
                contract_type=make_type(),
                sales_contracts=[{'id': 501, 'strategic_contract_id': 1}])
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).sync(1)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_EFFECTIVE
    assert exc.value.details['effective_to'] == '2000-01-01'
    assert framework.creates == []


def test_sync_allows_contract_inside_effective_window(framework):
    ds = FakeDS(contract=make_contract(effective_from='2000-01-01',
                                       effective_to='2099-12-31'),
                contract_type=make_type(),
                sales_contracts=[{'id': 501, 'strategic_contract_id': 1}])
    result = ContractLinkService(ds, framework).sync(1)
    assert result['synced'][0]['target_id'] == 501


def test_retry_rejects_expired_contract(framework):
    ds = FakeDS(contract=make_contract(effective_to='2000-01-01'),
                contract_type=make_type(),
                links=[make_link()])
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).retry(71)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_EFFECTIVE


def test_sync_missing_target_records_failed_link(framework):
    ds = FakeDS(contract=make_contract(), contract_type=make_type())
    result = ContractLinkService(ds, framework).sync(
        1, targets=[{'target_bo': 'sales_contract', 'target_id': 999}])

    assert result['failed'][0]['link_id'] == 901
    assert framework.creates[0]['sync_status'] == 'failed'
    assert framework.creates[0]['sync_error']
    assert result['synced'] == []


def test_sync_rejects_target_linked_to_other_contract(framework):
    ds = FakeDS(
        contract=make_contract(), contract_type=make_type(),
        sales_contracts=[{'id': 501, 'strategic_contract_id': 2}])
    result = ContractLinkService(ds, framework).sync(
        1, targets=[{'target_bo': 'sales_contract', 'target_id': 501}])

    assert result['failed'][0]['target_id'] == 501
    assert '其他战略合同' in result['failed'][0]['error']
    assert framework.creates[0]['sync_status'] == 'failed'


def test_sync_updates_existing_link_instead_of_creating(framework):
    ds = FakeDS(
        contract=make_contract(), contract_type=make_type(),
        sales_contracts=[{'id': 501, 'strategic_contract_id': 1}],
        links=[make_link()])
    result = ContractLinkService(ds, framework).sync(1)

    assert framework.creates == []
    assert result['synced'][0]['link_id'] == 71
    assert ('contract_links', 71, {
        'sync_status': 'synced', 'sync_error': None, 'sync_attempts': 2,
        'synced_version_id': 11,
        'last_synced_at': ds.links[0]['last_synced_at'],
    }) == ds.updates[0]


def test_retry_resyncs_failed_link(framework):
    ds = FakeDS(
        contract=make_contract(), contract_type=make_type(),
        sales_contracts=[{'id': 501, 'strategic_contract_id': 1}],
        links=[make_link()])
    result = ContractLinkService(ds, framework).retry(71)

    assert result['sync_status'] == 'synced'
    assert result['synced_version_id'] == 11
    assert ds.links[0]['sync_status'] == 'synced'


def test_retry_missing_link_raises(framework):
    ds = FakeDS(contract=make_contract(), contract_type=make_type())
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).retry(404)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_FOUND


def test_retry_unpublished_contract_raises(framework):
    ds = FakeDS(
        contract=make_contract(status='terminated'), contract_type=make_type(),
        links=[make_link()])
    with pytest.raises(ContractError) as exc:
        ContractLinkService(ds, framework).retry(71)
    assert exc.value.code == ContractErrorCode.CONTRACT_NOT_PUBLISHED


def test_sync_handler_requires_contract_id():
    receipt = link_sync_handler({})
    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.ACTION_ERROR


def test_sync_handler_reports_partial_failure(monkeypatch):
    service = ContractLinkService()
    monkeypatch.setattr(
        service, 'sync',
        lambda *a, **k: {'skipped': False, 'failed': [{'link_id': 71}],
                         'synced': []})
    monkeypatch.setattr(
        'meta.services.strategic_contract_link.ContractLinkService',
        lambda: service)

    receipt = link_sync_handler({'contract_id': 1})
    assert receipt['success'] is False
    assert receipt['code'] == ContractErrorCode.LINK_SYNC_FAILED
    assert receipt['data']['failed'][0]['link_id'] == 71


def test_sync_handler_requires_contract_id_only():
    assert link_retry_handler({})['code'] == ContractErrorCode.ACTION_ERROR


def test_retry_handler_wraps_result(monkeypatch):
    service = ContractLinkService()
    monkeypatch.setattr(
        service, 'retry',
        lambda link_id: {'link_id': link_id, 'sync_status': 'synced'})
    monkeypatch.setattr(
        'meta.services.strategic_contract_link.ContractLinkService',
        lambda: service)

    receipt = link_retry_handler({'link_id': 71})
    assert receipt['success'] is True
    assert receipt['data']['link_id'] == 71