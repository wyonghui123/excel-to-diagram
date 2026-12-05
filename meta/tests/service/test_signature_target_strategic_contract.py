# -*- coding: utf-8 -*-
"""战略合同签署目标适配器测试（spec §8.2 / targets 注册表契约）。"""

from meta.services.signature import targets
from meta.services.signature.targets.strategic_contract import (
    StrategicContractTarget,
    TABLE,
    VERSION_TABLE,
)


class FakeDS:
    def __init__(self, contract=None, versions=None, has_table=True):
        self.contract = contract
        self.versions = versions or []
        self.has_table = has_table
        self.updates = []

    def table_exists(self, name):
        return self.has_table and name == TABLE

    def find_by_id(self, table, row_id):
        if table == TABLE and self.contract and self.contract.get('id') == row_id:
            return self.contract
        return None

    def find(self, table, filters=None, *, order_by=None, limit=None):
        assert table == VERSION_TABLE
        filters = filters or {}
        rows = [v for v in self.versions
                if all(v.get(k) == val for k, val in filters.items())]
        rows.sort(key=lambda v: v.get('version_no', 0), reverse=True)
        return rows[:limit] if limit else rows

    def update(self, table, row_id, data):
        self.updates.append((table, row_id, data))
        return 1


def make_contract(**overrides):
    contract = {'id': 1, 'tenant_id': 7, 'status': 'pending',
                'is_signature_required': 1}
    contract.update(overrides)
    return contract


def test_target_is_registered():
    assert targets.get_target('contract') is not None
    assert 'contract' in targets.available()


def test_can_start_allows_pending_signature_contract():
    ds = FakeDS(contract=make_contract())
    assert StrategicContractTarget().can_start(ds, 1, tenant_id=7) is True


def test_can_start_rejects_other_tenant():
    ds = FakeDS(contract=make_contract())
    assert StrategicContractTarget().can_start(ds, 1, tenant_id=8) is False


def test_can_start_rejects_published_and_disabled():
    published = FakeDS(contract=make_contract(status='published'))
    disabled = FakeDS(contract=make_contract(is_signature_required=0))
    target = StrategicContractTarget()
    assert target.can_start(published, 1, tenant_id=7) is False
    assert target.can_start(disabled, 1, tenant_id=7) is False


def test_can_start_tolerates_missing_table():
    ds = FakeDS(contract=None, has_table=False)
    assert StrategicContractTarget().can_start(ds, 1, tenant_id=7) is True


def test_on_completed_stamps_pending_version():
    ds = FakeDS(versions=[
        {'id': 10, 'contract_id': 1, 'status': 'published', 'version_no': 1},
        {'id': 11, 'contract_id': 1, 'status': 'pending', 'version_no': 2},
    ])
    StrategicContractTarget().on_completed(ds, 1, {'id': 31}, tenant_id=7)

    assert len(ds.updates) == 1
    table, row_id, data = ds.updates[0]
    assert table == VERSION_TABLE
    assert row_id == 11
    assert data['signed_at']


def test_on_completed_without_pending_version_is_noop():
    ds = FakeDS(versions=[
        {'id': 10, 'contract_id': 1, 'status': 'published', 'version_no': 1},
    ])
    StrategicContractTarget().on_completed(ds, 1, {'id': 31}, tenant_id=7)
    assert ds.updates == []


def test_on_cancelled_is_noop():
    ds = FakeDS(versions=[
        {'id': 11, 'contract_id': 1, 'status': 'pending', 'version_no': 2},
    ])
    StrategicContractTarget().on_cancelled(ds, 1, {'id': 31}, tenant_id=7)
    assert ds.updates == []