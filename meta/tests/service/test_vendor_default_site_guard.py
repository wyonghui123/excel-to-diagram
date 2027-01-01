# -*- coding: utf-8 -*-
"""SASS B3 供应商默认委外地点守卫与读路径测试（D-SS-3）。

覆盖：
  1. vendor_default_site_valid 守卫：空值通过、合法通过、4 类拒绝（地点不存在/非站点/他供应商/未绑定）；
  2. find_invalid_default_sites 只读巡检逐类原因码；
  3. subcontract 新建/变更阻断（OS_ISSUE_LOCATION_INVALID）与既有单据只读告警（不抛异常）；
  4. SS-06：v711 视图与 VendorSiteService.effective_status 边界日期逐档一致。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date, timedelta  # noqa: E402

import pytest  # noqa: E402

from meta.core.guard_registry import GUARDS, GuardContext  # noqa: E402
from meta.migrations import v711__vendor_site_effective_view as v711  # noqa: E402
from meta.migrations import v712__vendor_site_backfill as v712  # noqa: E402
from meta.services.subcontract_service import (  # noqa: E402
    SubcontractError,
    SubcontractService,
)
from meta.services.vendor_site_service import VendorSiteService  # noqa: E402
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402
from meta.tests.shared import subcontract_fixtures as F  # noqa: E402

TODAY = date.today()


@pytest.fixture(autouse=True)
def _p2_relax_tenant_guard(monkeypatch):
    # 夹具表无 tenant_id，PG 模式放开严格租户守卫并注入默认租户上下文
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, [
        'vendor_sites', 'locations', 'party_relations', 'vendor_accounts'])
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, name, ptype='organization'):
    cursor = conn.execute(
        'INSERT INTO parties (code, name, party_type, status, source) '
        "VALUES (?, ?, ?, 'active', 'vendor')",
        ('SUP-VDS-%s' % name, name, ptype))
    return cursor.lastrowid


def _relation(conn, party2_id):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) '
        "VALUES (1, ?, 'vendor', 'external', 'active', 'qualified')",
        (party2_id,))
    return cursor.lastrowid


def _location(conn, party_id, location_type='supplier_site', code='VDS-001'):
    cursor = conn.execute(
        'INSERT INTO locations (code, name, location_type, party_id) '
        'VALUES (?, ?, ?, ?)', (code, code, location_type, party_id))
    return cursor.lastrowid


def _site(conn, relation_id, location_id, status='active',
          valid_from='2026-01-01', valid_to=None):
    cursor = conn.execute(
        'INSERT INTO vendor_sites '
        '(party_relation_id, location_id, valid_from, valid_to, status) '
        'VALUES (?, ?, ?, ?, ?)',
        (relation_id, location_id, valid_from, valid_to, status))
    return cursor.lastrowid


def _account(conn, relation_id, pointer, name='账户'):
    cursor = conn.execute(
        'INSERT INTO vendor_accounts '
        '(relation_id, name, default_outsourcing_location_id) '
        'VALUES (?, ?, ?)', (relation_id, name, pointer))
    return cursor.lastrowid


def _guard(ds, params, old_data=None, action='crud_create', row_id=None):
    return GUARDS['vendor_default_site_valid'](
        GuardContext(object_id='vendor_account', action=action,
                     params=params, old_data=old_data or {},
                     data_source=ds, row_id=row_id))


def _valid_world(conn):
    supplier = _party(conn, '供1')
    relation = _relation(conn, supplier)
    location = _location(conn, supplier, code='VDS-OK')
    site = _site(conn, relation, location)
    return supplier, relation, location, site


# ── 1. 守卫 ──

def test_guard_passes_blank_pointer(env):
    _conn, ds = env
    assert _guard(ds, {'relation_id': 1}).ok is True
    assert _guard(ds, {}).ok is True


def test_guard_passes_valid_default_site(env):
    conn, ds = env
    _supplier, relation, location, _site_id = _valid_world(conn)
    result = _guard(ds, {
        'relation_id': relation,
        'default_outsourcing_location_id': location,
    })
    assert result.ok is True


def test_guard_passes_on_partial_update_with_old_data(env):
    conn, ds = env
    _supplier, relation, location, _site_id = _valid_world(conn)
    result = _guard(
        ds, {'default_outsourcing_location_id': location},
        old_data={'relation_id': relation}, action='crud_update', row_id=1)
    assert result.ok is True


def test_guard_rejects_non_supplier_site_location(env):
    conn, ds = env
    supplier, relation, _location_id, _site_id = _valid_world(conn)
    warehouse = _location(conn, supplier, location_type='warehouse',
                          code='VDS-WH')
    _site(conn, relation, warehouse)
    result = _guard(ds, {
        'relation_id': relation,
        'default_outsourcing_location_id': warehouse,
    })
    assert result.ok is False
    assert result.field_name == 'default_outsourcing_location_id'


def test_guard_rejects_other_supplier_location(env):
    conn, ds = env
    supplier, relation, _location_id, _site_id = _valid_world(conn)
    other = _party(conn, '供2')
    other_location = _location(conn, other, code='VDS-OTHER')
    _site(conn, relation, other_location)
    result = _guard(ds, {
        'relation_id': relation,
        'default_outsourcing_location_id': other_location,
    })
    assert result.ok is False
    assert result.field_name == 'default_outsourcing_location_id'


def test_guard_rejects_unbound_location(env):
    conn, ds = env
    supplier, relation, _location_id, _site_id = _valid_world(conn)
    unbound = _location(conn, supplier, code='VDS-NOBIND')
    result = _guard(ds, {
        'relation_id': relation,
        'default_outsourcing_location_id': unbound,
    })
    assert result.ok is False
    assert result.field_name == 'default_outsourcing_location_id'


def test_guard_rejects_missing_location(env):
    conn, ds = env
    _supplier, relation, _location_id, _site_id = _valid_world(conn)
    result = _guard(ds, {
        'relation_id': relation,
        'default_outsourcing_location_id': 999999,
    })
    assert result.ok is False
    assert result.field_name == 'default_outsourcing_location_id'


# ── 2. 存量只读巡检 ──

def test_find_invalid_default_sites_reports_reasons(env):
    conn, ds = env
    svc = VendorSiteService(ds)
    ok_party, ok_relation, ok_location, _ = _valid_world(conn)
    ok_account = _account(conn, ok_relation, ok_location, '合法')

    sup_b = _party(conn, '供B')
    rel_b = _relation(conn, sup_b)
    loc_b = _location(conn, sup_b, code='VDS-B')
    _site(conn, rel_b, loc_b, status='inactive')
    acc_b = _account(conn, rel_b, loc_b, '绑定停用')

    sup_c = _party(conn, '供C')
    rel_c = _relation(conn, sup_c)
    loc_c = _location(conn, sup_c, code='VDS-C')
    acc_c = _account(conn, rel_c, loc_c, '未绑定')

    sup_d = _party(conn, '供D')
    rel_d = _relation(conn, sup_d)
    loc_d = _location(conn, sup_d, location_type='warehouse', code='VDS-D')
    _site(conn, rel_d, loc_d, status='active')
    acc_d = _account(conn, rel_d, loc_d, '非站点')

    sup_e = _party(conn, '供E')
    rel_e = _relation(conn, sup_e)
    loc_e = _location(conn, sup_b, code='VDS-E')
    _site(conn, rel_e, loc_e, status='active')
    acc_e = _account(conn, rel_e, loc_e, '他供应商')

    sup_f = _party(conn, '供F')
    rel_f = _relation(conn, sup_f)
    acc_f = _account(conn, rel_f, 999999, '地点缺失')

    rows = {row['account_id']: row for row in svc.find_invalid_default_sites()}
    assert ok_account not in rows
    assert rows[acc_b]['reason_code'] == 'vendor_site_not_effective'
    assert rows[acc_c]['reason_code'] == 'vendor_site_binding_missing'
    assert rows[acc_d]['reason_code'] == 'location_not_supplier_site'
    assert rows[acc_e]['reason_code'] == 'location_party_mismatch'
    assert rows[acc_f]['reason_code'] == 'location_not_found'
    for row in rows.values():
        assert row['relation_id'] and row['pointer'] is not None
        assert row['reason']


# ── 3. subcontract 读路径 ──

def test_subcontract_blocks_new_issue_and_warns_legacy_read():
    from meta.core.tenant_context import tenant_scope

    conn, ds = F.build()
    with tenant_scope(1):
        try:
            svc = SubcontractService(ds)
            assert svc.default_location_warning(F.SUPPLIER_ID) is None
            status = svc.default_location_status(F.OPERATION_ID)
            assert status['default_location_warning'] is None
            assert status['location_id'] == F.SUPPLIER_LOCATION_ID

            # 模拟存量违规：绑定已过期（守卫只管写入期结构合法性，不重复校验生效期）
            conn.execute(
                "UPDATE vendor_sites SET valid_to = '2020-01-01' "
                'WHERE party_relation_id = ?', (F.RELATION_ID,))
            conn.commit()

            # 既有单据只读查询不阻断，返回只读告警字段
            status = svc.default_location_status(F.OPERATION_ID)
            assert status['default_location_warning']
            assert '未生效' in status['default_location_warning']
            assert status['location_id'] is None

            # 新建发料被阻断
            with pytest.raises(SubcontractError) as error:
                svc.issue_materials(F.OPERATION_ID, [{
                    'component_id': F.COMPONENT_ID, 'qty': 1}])
            assert error.value.rule == 'OS_ISSUE_LOCATION_INVALID'
        finally:
            conn.close()


# ── 4. SS-06 视图 vs 服务边界日期一致 ──

def test_view_and_service_effective_status_boundaries_match(env):
    conn, ds = env
    yesterday = (TODAY - timedelta(days=1)).isoformat()
    tomorrow = (TODAY + timedelta(days=1)).isoformat()
    today_text = TODAY.isoformat()
    cases = [
        ('inactive', '2020-01-01', None, 'inactive'),
        ('active', tomorrow, None, 'scheduled'),
        ('active', '2020-01-01', yesterday, 'expired'),
        ('active', today_text, today_text, 'active'),
        ('active', '2020-01-01', None, 'active'),
    ]
    for index, (status, valid_from, valid_to, _expected) in enumerate(cases):
        _site(conn, index + 1, 9000 + index, status=status,
              valid_from=valid_from, valid_to=valid_to)
    v711.migrate_conn(conn)
    conn.commit()

    service = VendorSiteService(ds)
    view_rows = conn.execute(
        'SELECT id, effective_status FROM v_vendor_site_effective '
        'ORDER BY id').fetchall()
    site_rows = conn.execute(
        'SELECT * FROM vendor_sites ORDER BY id').fetchall()
    expected = [service.effective_status(dict(row), on_date=TODAY)
                for row in site_rows]
    assert [row['effective_status'] for row in view_rows] == expected
    assert [row['effective_status'] for row in view_rows] == [
        case[3] for case in cases]


# ── 5. v712 回填后数据全通过且幂等 ──

def test_v712_backfill_all_valid_and_idempotent(env):
    conn, ds = env
    supplier = _party(conn, '回填')
    relation = _relation(conn, supplier)
    location = _location(conn, supplier, code='VDS-V712')
    _account(conn, relation, location, name='回填账户')
    conn.commit()

    v712.migrate_conn(conn)
    conn.commit()
    rows = conn.execute(
        'SELECT party_relation_id, location_id FROM vendor_sites '
        'WHERE party_relation_id = ?', (relation,)).fetchall()
    assert len(rows) == 1
    assert rows[0]['location_id'] == location
    assert VendorSiteService(ds).find_invalid_default_sites() == []

    v712.migrate_conn(conn)
    conn.commit()
    count = conn.execute(
        'SELECT COUNT(*) FROM vendor_sites WHERE party_relation_id = ?',
        (relation,)).fetchone()[0]
    assert count == 1
