# -*- coding: utf-8 -*-
"""供应商地点 P2-04 测试（FR-P2-04 / Spec §4.6）。

覆盖：
  ① effective_status 读时派生（inactive / scheduled / active / expired）；
  ② activate / deactivate 动作（状态机）；
  ③ 绑定守卫：location_type、主体一致、生效期、唯一键；
  ④ 承诺闸门 check_site_can_commit（warn / enforce / 不存在）；
  ⑤ 默认 site 解析（真源 vendor_accounts.default_outsourcing_location_id）。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


from meta.core.guard_registry import GUARDS, GuardContext  # noqa: E402
from meta.services.supplier_gate_service import (  # noqa: E402
    SupplierGateError,
    SupplierGateService,
)
from meta.services.vendor_site_service import (  # noqa: E402
    ERROR_SITE_NOT_FOUND,
    ERROR_TRANSITION_INVALID,
    VendorSiteError,
    VendorSiteService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

TODAY = date(2026, 12, 5)
PARTY = 701


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(
        conn, ['vendor_sites', 'locations', 'party_relations',
               'vendor_accounts'], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, name):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        ('SUP-VS-%s' % name, name))
    return cursor.lastrowid


def _relation(conn, party2_id, role='vendor'):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) '
        "VALUES (1, ?, ?, 'external', 'active', 'qualified')",
        (party2_id, role))
    return cursor.lastrowid


def _location(conn, party_id, location_type='supplier_site', code='VS-001'):
    cursor = conn.execute(
        'INSERT INTO locations (code, name, location_type, party_id) '
        'VALUES (?, ?, ?, ?)',
        (code, code, location_type, party_id))
    return cursor.lastrowid


def _site(conn, relation_id, location_id, valid_from='2026-01-01',
          valid_to=None, status='active'):
    cursor = conn.execute(
        'INSERT INTO vendor_sites '
        '(party_relation_id, location_id, valid_from, valid_to, status) '
        'VALUES (?, ?, ?, ?, ?)',
        (relation_id, location_id, valid_from, valid_to, status))
    return cursor.lastrowid


# ── ① effective_status ──

@pytest.mark.parametrize('record,expected', [
    ({'status': 'inactive', 'valid_from': '2026-01-01', 'valid_to': None},
     'inactive'),
    ({'status': 'active', 'valid_from': '2026-12-10', 'valid_to': None},
     'scheduled'),
    ({'status': 'active', 'valid_from': '2026-01-01', 'valid_to': None},
     'active'),
    ({'status': 'active', 'valid_from': '2026-01-01',
      'valid_to': '2026-12-01'}, 'expired'),
    ({'status': 'active', 'valid_from': '2026-12-05',
      'valid_to': '2026-12-05'}, 'active'),
])
def test_effective_status(record, expected):
    assert VendorSiteService.effective_status(record, on_date=TODAY) == expected


# ── ② activate / deactivate ──

def test_activate_and_deactivate(env):
    conn, ds = env
    party = _party(conn, '甲')
    relation = _relation(conn, party)
    location = _location(conn, party)
    site_id = _site(conn, relation, location, status='inactive')
    service = VendorSiteService(ds)

    result = service.activate(site_id, actor='tester')
    assert result['status'] == 'active'
    assert service.get_effective_status(site_id, on_date=TODAY) == 'active'

    result = service.deactivate(site_id, actor='tester')
    assert result['status'] == 'inactive'
    assert service.get_effective_status(site_id, on_date=TODAY) == 'inactive'


def test_activate_rejects_invalid_transition(env):
    conn, ds = env
    party = _party(conn, '乙')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-002')
    site_id = _site(conn, relation, location, status='active')

    with pytest.raises(VendorSiteError) as error:
        VendorSiteService(ds).activate(site_id, actor='tester')
    assert error.value.code == ERROR_TRANSITION_INVALID


def test_activate_missing_site(env):
    conn, ds = env
    with pytest.raises(VendorSiteError) as error:
        VendorSiteService(ds).activate(999999, actor='tester')
    assert error.value.code == 'VENDOR_SITE_NOT_FOUND'


# ── ③ 绑定守卫 ──

def _guard(params, ds, row_id=None, action='crud_create'):
    return GUARDS['vendor_site_binding_valid'](
        GuardContext(object_id='vendor_site', action=action,
                     params=params, data_source=ds, row_id=row_id))


def test_guard_rejects_non_supplier_site(env):
    conn, ds = env
    party = _party(conn, '丙')
    relation = _relation(conn, party)
    location = _location(conn, party, location_type='warehouse', code='WH-1')

    result = _guard({'party_relation_id': relation, 'location_id': location,
                     'valid_from': '2026-01-01'}, ds)
    assert result.ok is False
    assert result.field_name == 'location_id'


def test_guard_rejects_party_mismatch(env):
    conn, ds = env
    party = _party(conn, '丁')
    other = _party(conn, '戊')
    relation = _relation(conn, party)
    location = _location(conn, other, code='VS-003')

    result = _guard({'party_relation_id': relation, 'location_id': location,
                     'valid_from': '2026-01-01'}, ds)
    assert result.ok is False
    assert result.field_name == 'location_id'


def test_guard_rejects_invalid_period(env):
    conn, ds = env
    party = _party(conn, '己')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-004')

    result = _guard({'party_relation_id': relation, 'location_id': location,
                     'valid_from': '2026-12-10', 'valid_to': '2026-12-01'}, ds)
    assert result.ok is False
    assert result.field_name == 'valid_to'


def test_guard_rejects_duplicate_binding(env):
    conn, ds = env
    party = _party(conn, '庚')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-005')
    _site(conn, relation, location)

    result = _guard({'party_relation_id': relation, 'location_id': location,
                     'valid_from': '2026-01-01'}, ds)
    assert result.ok is False
    assert result.field_name == 'location_id'


def test_guard_passes_valid_binding(env):
    conn, ds = env
    party = _party(conn, '辛')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-006')

    result = _guard({'party_relation_id': relation, 'location_id': location,
                     'valid_from': '2026-01-01'}, ds)
    assert result.ok is True


# ── ④ 承诺闸门 ──

def _use_enforce(monkeypatch):
    import meta.core.control_parameter_service as cps

    class Stub:
        def __init__(self, ds=None):
            self.ds = ds

        def resolve(self, code, dims):
            return 'enforce'

    monkeypatch.setattr(cps, 'ControlParameterResolver', Stub)


def test_gate_skips_blank_site(env):
    conn, ds = env
    result = SupplierGateService(ds).check_site_can_commit(None)
    assert result['allowed'] is True and result['skipped'] is True


def test_gate_rejects_missing_site(env):
    conn, ds = env
    with pytest.raises(SupplierGateError) as error:
        SupplierGateService(ds).check_site_can_commit(999999)
    assert error.value.code == ERROR_SITE_NOT_FOUND


def test_gate_enforce_rejects_inactive_site(env, monkeypatch):
    conn, ds = env
    party = _party(conn, '壬')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-007')
    site_id = _site(conn, relation, location, status='inactive')
    _use_enforce(monkeypatch)

    with pytest.raises(SupplierGateError) as error:
        SupplierGateService(ds).check_site_can_commit(
            site_id, object_type='purchase_order')
    assert error.value.code == 'SUPPLIER_SITE_NOT_EFFECTIVE'


def test_gate_warn_allows_inactive_site(env):
    conn, ds = env
    party = _party(conn, '癸')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-008')
    site_id = _site(conn, relation, location, status='inactive')

    result = SupplierGateService(ds).check_site_can_commit(
        site_id, object_type='purchase_order')
    assert result['allowed'] is True
    assert result['effective_status'] == 'inactive'
    assert result['warning_code'] == 'SUPPLIER_SITE_NOT_EFFECTIVE'


def test_gate_allows_active_site(env):
    conn, ds = env
    party = _party(conn, '子')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-009')
    site_id = _site(conn, relation, location)

    result = SupplierGateService(ds).check_site_can_commit(site_id)
    assert result['allowed'] is True
    assert result['effective_status'] == 'active'


# ── ⑤ 默认 site 解析 ──

def test_resolve_default_site(env):
    conn, ds = env
    party = _party(conn, '丑')
    relation = _relation(conn, party)
    location = _location(conn, party, code='VS-010')
    _site(conn, relation, location)
    account = conn.execute(
        'INSERT INTO vendor_accounts '
        '(relation_id, name, default_outsourcing_location_id) '
        'VALUES (?, ?, ?)', (relation, '默认档案', location)).lastrowid

    row = VendorSiteService(ds).resolve_default_site(account_id=account)
    assert row is not None
    assert row['location_id'] == location
    assert row['effective_status'] == 'active'


def test_resolve_default_site_returns_none_without_default(env):
    conn, ds = env
    party = _party(conn, '寅')
    relation = _relation(conn, party)
    account = conn.execute(
        'INSERT INTO vendor_accounts (relation_id, name) VALUES (?, ?)',
        (relation, '无默认档案')).lastrowid

    assert VendorSiteService(ds).resolve_default_site(
        account_id=account) is None