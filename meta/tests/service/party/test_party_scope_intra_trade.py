# -*- coding: utf-8 -*-
"""party_scope_service intra_trade 受控放行解析测试

依据: docs/specs/spec-platform-layering-execution-kernel-2026-12-01.md FR-007
      docs/superpowers/specs/2026-10-04-f1-governance-domain-design.md §6 / §9.2

Spec FR-007 验收三用例：
  1. 缺功能码 → 门禁拒绝（不解析、不审计）
  2. 有功能码但单据组织域不可见 → 门禁拒绝（不解析、不审计）
  3. 两者具备 → 按 `party_id` 直读 `source=org` 记录并返回详情（审计留痕）
"""

import pytest

from meta.services.org_scope_service import OrgScopeService
from meta.services.party_scope_service import (
    IntraTradeGateError,
    PartyScopeService,
)

pytestmark = pytest.mark.unit

_ORG_PARTY = {
    'id': 42,
    'code': 'ORG-001',
    'name': '内部组织A',
    'party_type': 'organization',
    'source': 'org',
    'org_id': 9,
}


class _FakeDataSource:
    """最小 DataSource 桩：只提供 detail 直读与审计写入所需的两个方法。"""

    def __init__(self, party=None):
        self.party = party
        self.find_calls = []
        self.inserts = []

    def find_by_id(self, table_name, id_value):
        self.find_calls.append((table_name, id_value))
        return self.party

    def insert(self, table_name, data):
        self.inserts.append((table_name, data))
        return len(self.inserts)


def _service(*, has_key=True, visible=True, party=None):
    ds = _FakeDataSource(party)

    class _Svc(PartyScopeService):
        def _has_function_key(self, user_id):
            return has_key

        def _context_visible(self, user_id, target_org_id, *, function_type=None):
            return visible

    return _Svc(ds), ds


# ---------- 验收三用例 ----------

def test_missing_function_key_denied():
    """缺功能码 → 拒绝，且不读 party、不写审计。"""
    svc, ds = _service(has_key=False, party=_ORG_PARTY)

    with pytest.raises(IntraTradeGateError):
        svc.resolve_party_for_intra_trade(
            42, user_id=7, doc_context={'org_id': 9})

    assert ds.find_calls == []
    assert ds.inserts == []


def test_org_not_visible_denied():
    """有功能码但单据组织域不可见 → 拒绝，且不读 party、不写审计。"""
    svc, ds = _service(has_key=True, visible=False, party=_ORG_PARTY)

    with pytest.raises(IntraTradeGateError):
        svc.resolve_party_for_intra_trade(
            42, user_id=7, doc_context={'org_id': 9})

    assert ds.find_calls == []
    assert ds.inserts == []


def test_both_gates_pass_returns_org_party_detail():
    """双门禁通过 → 直读 `source=org` 记录并返回 detail，同时审计留痕。"""
    svc, ds = _service(party=_ORG_PARTY)

    result = svc.resolve_party_for_intra_trade(
        42, user_id=7,
        doc_context={'org_id': 9, 'function_type': 'warehouse'})

    assert result == {
        'party_id': 42,
        'code': 'ORG-001',
        'name': '内部组织A',
        'party_type': 'organization',
        'source': 'org',
        'org_id': 9,
    }
    assert ds.find_calls == [('parties', 42)]
    assert len(ds.inserts) == 1
    table, data = ds.inserts[0]
    assert table == 'audit_logs'
    assert data['action'] == 'intra_trade_resolve'
    assert data['object_id'] == 42


# ---------- 解析体边界 ----------

def test_missing_party_raises_lookup_error_without_audit():
    svc, ds = _service(party=None)

    with pytest.raises(LookupError):
        svc.resolve_party_for_intra_trade(
            42, user_id=7, doc_context={'org_id': 9})

    assert ds.find_calls == [('parties', 42)]
    assert ds.inserts == []


def test_non_org_party_rejected_without_audit():
    svc, ds = _service(party={**_ORG_PARTY, 'source': 'customer'})

    with pytest.raises(LookupError):
        svc.resolve_party_for_intra_trade(
            42, user_id=7, doc_context={'org_id': 9})

    assert ds.inserts == []


# ---------- 门禁二复用 OrgScopeService ----------

def test_context_visible_uses_function_scoped_orgs(monkeypatch):
    calls = {}

    def _fake(self, user_id, function_type=None, is_admin=False):
        calls['args'] = (user_id, function_type)
        return {9}

    monkeypatch.setattr(
        OrgScopeService, 'visible_org_ids_for_function', _fake)
    svc = PartyScopeService(_FakeDataSource())

    assert svc._context_visible(7, 9, function_type='warehouse') is True
    assert svc._context_visible(7, 10, function_type='warehouse') is False
    assert calls['args'] == (7, 'warehouse')
    assert svc._context_visible(7, None) is False


def test_context_visible_treats_none_as_unrestricted(monkeypatch):
    monkeypatch.setattr(
        OrgScopeService, 'visible_org_ids_for_function',
        lambda self, user_id, function_type=None, is_admin=False: None)
    svc = PartyScopeService(_FakeDataSource())

    assert svc._context_visible(7, 9) is True


def test_context_visible_fail_closed_on_error(monkeypatch):
    def _boom(self, user_id, function_type=None, is_admin=False):
        raise RuntimeError('db down')

    monkeypatch.setattr(
        OrgScopeService, 'visible_org_ids_for_function', _boom)
    svc = PartyScopeService(_FakeDataSource())

    assert svc._context_visible(7, 9) is False