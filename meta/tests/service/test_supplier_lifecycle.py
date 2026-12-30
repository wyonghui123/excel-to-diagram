# -*- coding: utf-8 -*-
"""供应商生命周期 P0 测试（Spec 2026-12-05-supplier-lifecycle-spec.md）。

覆盖：
  ① P46 写保护拦截器：阶段/审计/status 只能经动作修改、customer 禁止阶段、
     新建不得直落终端阶段、黑名单关系不得挂档案；
  ② SupplierLifecycleService 七动作：迁移合法性、status 投影、原因必填、
     审计字段落库、黑名单 party 级级联；
  ③ 双状态轴隔离：status 轴（activate/deactivate）与 lifecycle_stage 轴
     （qualify 等）互不串轴；
  ④ action_runtime 声明加载：七条动作均可被运行期解析。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date, timedelta  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest

from meta.core.exceptions import ValidationFailedError
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.services.supplier_lifecycle_guard_interceptor import (
    ERROR_RELATION_INVALID,
    ERROR_STAGE_INVALID,
    ERROR_WRITE_FORBIDDEN,
    SupplierLifecycleGuardInterceptor,
)
from meta.services.supplier_lifecycle_service import (
    ERROR_HAS_OPEN_COMMITMENTS,
    ERROR_REASON_REQUIRED,
    ERROR_RELATION_NOT_FOUND,
    ERROR_TEMPORARY_VALIDITY_INVALID,
    ERROR_TRANSITION_INVALID,
    ERROR_VENDOR_ONLY,
    SupplierLifecycleError,
    SupplierLifecycleService,
)
from meta.tests.shared import crm_p0_support


# ── 通用桩 ──

class _MetaObject:
    def __init__(self, object_id):
        self.id = object_id


class _QueryStub:
    """只实现拦截器用到的 query：按 relation_id 返回关系行。"""

    def __init__(self, rows=None):
        self.rows = rows or {}

    def query(self, sql, params=None):
        key = (params or [None])[0]
        return self.rows.get(key, [])

    def execute(self, sql, params=None):
        stub = self

        class _Cursor:
            description = []

            def fetchall(self):
                return []

            def fetchone(self):
                return None

        return _Cursor()


def _context(object_id, action, params, old_data=None, rows=None):
    return SimpleNamespace(
        action=action,
        meta_object=_MetaObject(object_id),
        params=params,
        old_data=old_data or {},
        data_source=_QueryStub(rows),
    )


def _guard_error(context):
    interceptor = SupplierLifecycleGuardInterceptor()
    assert interceptor.should_execute(context)
    with pytest.raises(ValidationFailedError) as error:
        interceptor.before_action(context)
    return error.value.details[0]


# ── ① 写保护拦截器 ──

def test_customer_relation_rejects_stage():
    context = _context('party_relation', 'crud_create',
                       {'party1_id': 1, 'party2_id': 2, 'role': 'customer',
                        'lifecycle_stage': 'qualified'})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_STAGE_INVALID
    assert detail['field_name'] == 'lifecycle_stage'


def test_customer_relation_without_stage_allowed():
    context = _context('party_relation', 'crud_create',
                       {'party1_id': 1, 'party2_id': 2, 'role': 'customer'})
    SupplierLifecycleGuardInterceptor().before_action(context)


def test_vendor_direct_stage_update_rejected():
    context = _context('party_relation', 'crud_update',
                       {'id': 1, 'lifecycle_stage': 'suspended'},
                       old_data={'role': 'vendor', 'lifecycle_stage': 'qualified'})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_WRITE_FORBIDDEN
    assert detail['field_name'] == 'lifecycle_stage'


def test_vendor_direct_status_update_rejected():
    context = _context('party_relation', 'crud_update',
                       {'id': 1, 'status': 'inactive'},
                       old_data={'role': 'vendor', 'status': 'active',
                                 'lifecycle_stage': 'qualified'})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_WRITE_FORBIDDEN
    assert detail['field_name'] == 'status'


def test_vendor_business_field_update_allowed():
    context = _context('party_relation', 'crud_update',
                       {'id': 1, 'le_org_id': 20},
                       old_data={'role': 'vendor', 'lifecycle_stage': 'qualified'})
    SupplierLifecycleGuardInterceptor().before_action(context)


def test_vendor_create_cannot_start_blacklisted():
    context = _context('party_relation', 'crud_create',
                       {'party1_id': 1, 'party2_id': 2, 'role': 'vendor',
                        'lifecycle_stage': 'blacklisted'})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_STAGE_INVALID
    assert 'blacklisted' in detail['message']


def test_vendor_create_registered_allowed():
    context = _context('party_relation', 'crud_create',
                       {'party1_id': 1, 'party2_id': 2, 'role': 'vendor',
                        'lifecycle_stage': 'registered'})
    SupplierLifecycleGuardInterceptor().before_action(context)


def test_vendor_account_rejects_blacklisted_relation():
    context = _context('vendor_account', 'crud_create', {'relation_id': 9},
                       rows={9: [{'role': 'vendor',
                                  'lifecycle_stage': 'blacklisted'}]})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_RELATION_INVALID
    assert detail['field_name'] == 'relation_id'


def test_vendor_account_rejects_non_vendor_relation():
    context = _context('vendor_account', 'crud_create', {'relation_id': 9},
                       rows={9: [{'role': 'customer',
                                  'lifecycle_stage': None}]})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_RELATION_INVALID


def test_vendor_account_suspended_warn_allowed():
    """warn 灰度（默认）：suspended 关系仍可挂载档案。"""
    context = _context('vendor_account', 'crud_create', {'relation_id': 9},
                       rows={9: [{'role': 'vendor',
                                  'lifecycle_stage': 'suspended'}]})
    SupplierLifecycleGuardInterceptor().before_action(context)


def test_vendor_account_suspended_enforce_rejected(monkeypatch):
    import meta.services.supplier_gate_service as gate

    monkeypatch.setattr(gate, 'enforcement_level',
                        lambda ds, object_type=None: 'enforce')
    context = _context('vendor_account', 'crud_create', {'relation_id': 9},
                       rows={9: [{'role': 'vendor',
                                  'lifecycle_stage': 'suspended'}]})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_RELATION_INVALID


def test_vendor_account_allows_qualified_relation():
    context = _context('vendor_account', 'crud_create', {'relation_id': 9},
                       rows={9: [{'role': 'vendor',
                                  'lifecycle_stage': 'qualified'}]})
    SupplierLifecycleGuardInterceptor().before_action(context)


def test_unrelated_object_not_guarded():
    context = _context('customer_account', 'crud_update',
                       {'id': 1, 'name': 'x'})
    assert not SupplierLifecycleGuardInterceptor().should_execute(context)


# ── ② 七动作服务 ──

@pytest.fixture(autouse=True)
def _tenant_context():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _insert_party(conn, name):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        ('SUP-%s' % name, name))
    return cursor.lastrowid


def _insert_relation(conn, party2_id, stage='registered', role='vendor',
                     status='inactive', party1_id=1,
                     valid_from=None, valid_to=None):
    cursor = conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, status, lifecycle_stage, "
        "temporary_valid_from, temporary_valid_to) "
        "VALUES (?, ?, ?, 'external', ?, ?, ?, ?)",
        (party1_id, party2_id, role, status, stage, valid_from, valid_to))
    return cursor.lastrowid


def _validity_of(ds, relation_id):
    return ds.query(
        'SELECT temporary_valid_from, temporary_valid_to '
        'FROM party_relations WHERE id = ?', [relation_id])[0]


def _stage_of(ds, relation_id):
    return ds.query(
        'SELECT lifecycle_stage, status, lifecycle_changed_by, '
        'lifecycle_reason, lifecycle_reason_code '
        'FROM party_relations WHERE id = ?', [relation_id])[0]


def test_approve_registration_projects_inactive(env):
    conn, ds = env
    party = _insert_party(conn, '甲')
    relation = _insert_relation(conn, party, stage='registered')
    result = SupplierLifecycleService(ds).approve_registration(
        relation, actor='tester', reason_code='registration_submitted')
    assert result['from_stage'] == 'registered'
    assert result['to_stage'] == 'prospective'
    assert result['status'] == 'inactive'
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'prospective'
    assert row['status'] == 'inactive'
    assert row['lifecycle_changed_by'] == 'tester'
    assert row['lifecycle_reason_code'] == 'registration_submitted'


def test_qualify_projects_active(env):
    conn, ds = env
    party = _insert_party(conn, '乙')
    relation = _insert_relation(conn, party, stage='prospective')
    result = SupplierLifecycleService(ds).qualify(relation, actor='tester')
    assert result['to_stage'] == 'qualified'
    assert result['status'] == 'active'
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'qualified'
    assert row['status'] == 'active'


def test_suspend_requires_reason(env):
    conn, ds = env
    party = _insert_party(conn, '丙')
    relation = _insert_relation(conn, party, stage='qualified',
                                status='active')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).suspend(relation, actor='tester')
    assert error.value.code == ERROR_REASON_REQUIRED
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'qualified'


def test_suspend_stores_reason_and_projects_inactive(env):
    conn, ds = env
    party = _insert_party(conn, '丁')
    relation = _insert_relation(conn, party, stage='qualified',
                                status='active')
    result = SupplierLifecycleService(ds).suspend(
        relation, actor='tester', reason='资质过期',
        reason_code='manual_suspend')
    assert result['to_stage'] == 'suspended'
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'suspended'
    assert row['status'] == 'inactive'
    assert row['lifecycle_reason'] == '资质过期'
    assert row['lifecycle_reason_code'] == 'manual_suspend'


def _insert_open_po(conn, party_id, status='confirmed'):
    conn.execute(
        'INSERT INTO purchase_orders (order_no, order_date, status, '
        'supplier_party_id, org_id, purchase_org_id, currency_id) '
        "VALUES (?, '2026-12-05', ?, ?, 1, 1, 1)",
        ('PO-%s' % status, status, party_id))


def _insert_contract(conn, party_id, status='active'):
    conn.execute(
        'INSERT INTO purchase_contracts (contract_no, supplier_party_id, '
        'purchase_org_id, org_id, document_type_id, contract_date, '
        'effective_from, effective_to, currency_id, status) '
        "VALUES (?, ?, 1, 1, 1, '2026-12-05', '2026-12-05', '2027-12-05', 1, ?)",
        ('PC-%s' % status, party_id, status))


def _commitment_env(env):
    from meta.tests.shared import schema_subset

    conn, ds = env
    schema_subset.create_tables(conn, ['purchase_orders', 'purchase_contracts'])
    return conn, ds


def test_suspend_rejected_with_open_po(env):
    conn, ds = _commitment_env(env)
    party = _insert_party(conn, '子')
    relation = _insert_relation(conn, party, stage='qualified', status='active')
    _insert_open_po(conn, party, status='confirmed')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).suspend(
            relation, actor='tester', reason='资质过期')
    assert error.value.code == ERROR_HAS_OPEN_COMMITMENTS
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'qualified'


def test_suspend_rejected_with_active_contract(env):
    conn, ds = _commitment_env(env)
    party = _insert_party(conn, '丑')
    relation = _insert_relation(conn, party, stage='qualified', status='active')
    _insert_contract(conn, party)
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).suspend(
            relation, actor='tester', reason='资质过期')
    assert error.value.code == ERROR_HAS_OPEN_COMMITMENTS


def test_suspend_force_bypasses_open_commitments(env):
    conn, ds = _commitment_env(env)
    party = _insert_party(conn, '寅')
    relation = _insert_relation(conn, party, stage='qualified', status='active')
    _insert_open_po(conn, party, status='submitted')
    result = SupplierLifecycleService(ds).suspend(
        relation, actor='tester', reason='强制暂停', force=True)
    assert result['to_stage'] == 'suspended'
    assert result['forced'] is True


def test_suspend_allowed_when_commitments_closed(env):
    conn, ds = _commitment_env(env)
    party = _insert_party(conn, '卯')
    relation = _insert_relation(conn, party, stage='qualified', status='active')
    _insert_open_po(conn, party, status='closed')
    _insert_contract(conn, party, status='terminated')
    SupplierLifecycleService(ds).suspend(
        relation, actor='tester', reason='业务调整')
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'suspended'


def test_resume_projects_active(env):
    conn, ds = env
    party = _insert_party(conn, '戊')
    relation = _insert_relation(conn, party, stage='suspended')
    SupplierLifecycleService(ds).resume(relation, actor='tester')
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'qualified'
    assert row['status'] == 'active'


def test_exit_from_registered_allowed(env):
    conn, ds = env
    party = _insert_party(conn, '己')
    relation = _insert_relation(conn, party, stage='registered')
    result = SupplierLifecycleService(ds).exit(
        relation, actor='tester', reason='不再合作',
        reason_code='manual_exit')
    assert result['to_stage'] == 'exited'
    assert _stage_of(ds, relation)['status'] == 'inactive'


def test_reapply_returns_to_registered(env):
    conn, ds = env
    party = _insert_party(conn, '庚')
    relation = _insert_relation(conn, party, stage='exited')
    SupplierLifecycleService(ds).reapply(
        relation, actor='tester', reason='重新评估',
        reason_code='manual_reapply')
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'registered'


def test_invalid_transition_rejected(env):
    conn, ds = env
    party = _insert_party(conn, '辛')
    relation = _insert_relation(conn, party, stage='registered')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).suspend(
            relation, actor='tester', reason='x')
    assert error.value.code == ERROR_TRANSITION_INVALID
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'registered'


def test_customer_relation_rejected_by_service(env):
    conn, ds = env
    party = _insert_party(conn, '壬')
    relation = _insert_relation(conn, party, stage='registered',
                                role='customer')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).qualify(relation, actor='tester')
    assert error.value.code == ERROR_VENDOR_ONLY


def test_missing_relation_rejected(env):
    _, ds = env
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).qualify(999999, actor='tester')
    assert error.value.code == ERROR_RELATION_NOT_FOUND


def test_blacklist_cascades_to_same_party(env):
    conn, ds = env
    party = _insert_party(conn, '癸')
    other_party = _insert_party(conn, '子')
    target = _insert_relation(conn, party, stage='qualified',
                              status='active', party1_id=1)
    sibling = _insert_relation(conn, party, stage='registered',
                               party1_id=2)
    exited_sibling = _insert_relation(conn, party, stage='exited',
                                      party1_id=3)
    unrelated = _insert_relation(conn, other_party, stage='qualified',
                                 status='active', party1_id=1)
    customer = _insert_relation(conn, party, stage=None, role='customer',
                                status='active', party1_id=4)

    result = SupplierLifecycleService(ds).blacklist(
        target, actor='tester', reason='重大质量事故',
        reason_code='manual_blacklist')

    assert result['affected_count'] == 2
    assert _stage_of(ds, target)['lifecycle_stage'] == 'blacklisted'
    assert _stage_of(ds, sibling)['lifecycle_stage'] == 'blacklisted'
    assert _stage_of(ds, exited_sibling)['lifecycle_stage'] == 'exited'
    assert _stage_of(ds, unrelated)['lifecycle_stage'] == 'qualified'
    assert _stage_of(ds, customer)['lifecycle_stage'] is None


# ── ②b 临时供应商有效期（FR-P2-03）──

def _future(days):
    return (date.today() + timedelta(days=days)).strftime('%Y-%m-%d')


def test_grant_temporary_projects_active_and_stores_validity(env):
    conn, ds = env
    party = _insert_party(conn, '临甲')
    relation = _insert_relation(conn, party, stage='prospective')
    result = SupplierLifecycleService(ds).grant_temporary(
        relation, valid_from=_future(0), valid_to=_future(30),
        actor='tester', reason='小批量试单',
        reason_code='manual_grant_temporary')
    assert result['to_stage'] == 'temporary'
    assert result['status'] == 'active'
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'temporary'
    assert row['status'] == 'active'
    validity = _validity_of(ds, relation)
    assert validity['temporary_valid_from'] == _future(0)
    assert validity['temporary_valid_to'] == _future(30)


def test_grant_temporary_requires_valid_to(env):
    conn, ds = env
    party = _insert_party(conn, '临乙')
    relation = _insert_relation(conn, party, stage='prospective')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).grant_temporary(
            relation, actor='tester', reason='试单')
    assert error.value.code == ERROR_TEMPORARY_VALIDITY_INVALID
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'prospective'


def test_grant_temporary_rejects_past_valid_to(env):
    conn, ds = env
    party = _insert_party(conn, '临丙')
    relation = _insert_relation(conn, party, stage='prospective')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).grant_temporary(
            relation, valid_to=_future(-1), actor='tester', reason='试单')
    assert error.value.code == ERROR_TEMPORARY_VALIDITY_INVALID


def test_grant_temporary_rejects_from_after_to(env):
    conn, ds = env
    party = _insert_party(conn, '临丁')
    relation = _insert_relation(conn, party, stage='prospective')
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).grant_temporary(
            relation, valid_from=_future(10), valid_to=_future(5),
            actor='tester', reason='试单')
    assert error.value.code == ERROR_TEMPORARY_VALIDITY_INVALID


def test_renew_temporary_extends_expiry(env):
    conn, ds = env
    party = _insert_party(conn, '临戊')
    relation = _insert_relation(conn, party, stage='temporary', status='active',
                                valid_from=_future(0), valid_to=_future(10))
    result = SupplierLifecycleService(ds).renew_temporary(
        relation, valid_to=_future(40), actor='tester', reason='延长试单期')
    assert result['to_stage'] == 'temporary'
    validity = _validity_of(ds, relation)
    assert validity['temporary_valid_to'] == _future(40)
    assert validity['temporary_valid_from'] == _future(0)


def test_renew_temporary_rejects_non_extension(env):
    conn, ds = env
    party = _insert_party(conn, '临己')
    relation = _insert_relation(conn, party, stage='temporary', status='active',
                                valid_from=_future(0), valid_to=_future(30))
    with pytest.raises(SupplierLifecycleError) as error:
        SupplierLifecycleService(ds).renew_temporary(
            relation, valid_to=_future(10), actor='tester', reason='续期')
    assert error.value.code == ERROR_TEMPORARY_VALIDITY_INVALID
    assert _validity_of(ds, relation)['temporary_valid_to'] == _future(30)


def test_revoke_temporary_clears_validity(env):
    conn, ds = env
    party = _insert_party(conn, '临庚')
    relation = _insert_relation(conn, party, stage='temporary', status='active',
                                valid_from=_future(0), valid_to=_future(10))
    result = SupplierLifecycleService(ds).revoke_temporary(
        relation, actor='tester', reason='提前结束试单',
        reason_code='manual_revoke_temporary')
    assert result['to_stage'] == 'prospective'
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'prospective'
    assert row['status'] == 'inactive'
    validity = _validity_of(ds, relation)
    assert validity['temporary_valid_from'] is None
    assert validity['temporary_valid_to'] is None


def test_expire_temporary_rolls_back_to_prospective(env):
    conn, ds = env
    party = _insert_party(conn, '临辛')
    relation = _insert_relation(conn, party, stage='temporary', status='active',
                                valid_from=_future(-10), valid_to=_future(-1))
    service = SupplierLifecycleService(ds)
    assert service.expire_temporary_relations() == 1
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'prospective'
    assert row['status'] == 'inactive'
    assert row['lifecycle_reason_code'] == 'temporary_expired'
    validity = _validity_of(ds, relation)
    assert validity['temporary_valid_to'] is None
    # 幂等：再跑一次无待处理行
    assert service.expire_temporary_relations() == 0


def test_expiring_temporary_lists_upcoming(env):
    conn, ds = env
    party = _insert_party(conn, '临壬')
    _insert_relation(conn, party, stage='temporary', status='active',
                     valid_from=_future(0), valid_to=_future(3))
    rows = SupplierLifecycleService(ds).expiring_temporary_relations(
        warn_days=7)
    assert [row['temporary_valid_to'] for row in rows] == [_future(3)]


def test_resume_temporary_keeps_stage_when_valid(env):
    conn, ds = env
    party = _insert_party(conn, '临癸')
    relation = _insert_relation(conn, party, stage='suspended',
                                valid_from=_future(0), valid_to=_future(20))
    SupplierLifecycleService(ds).resume(relation, actor='tester')
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'temporary'
    assert row['status'] == 'active'


def test_resume_temporary_goes_prospective_when_expired(env):
    conn, ds = env
    party = _insert_party(conn, '临子')
    relation = _insert_relation(conn, party, stage='suspended',
                                valid_from=_future(-30), valid_to=_future(-1))
    SupplierLifecycleService(ds).resume(relation, actor='tester')
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'prospective'
    assert row['status'] == 'inactive'


def test_suspend_temporary_keeps_validity(env):
    conn, ds = env
    party = _insert_party(conn, '临丑')
    relation = _insert_relation(conn, party, stage='temporary', status='active',
                                valid_from=_future(0), valid_to=_future(20))
    SupplierLifecycleService(ds).suspend(
        relation, actor='tester', reason='临时暂停')
    validity = _validity_of(ds, relation)
    assert validity['temporary_valid_to'] == _future(20)


def test_qualify_from_temporary_clears_validity(env):
    conn, ds = env
    party = _insert_party(conn, '临寅')
    relation = _insert_relation(conn, party, stage='temporary', status='active',
                                valid_from=_future(0), valid_to=_future(20))
    result = SupplierLifecycleService(ds).qualify(relation, actor='tester')
    assert result['to_stage'] == 'qualified'
    validity = _validity_of(ds, relation)
    assert validity['temporary_valid_from'] is None
    assert validity['temporary_valid_to'] is None


def test_guard_rejects_direct_validity_update():
    context = _context('party_relation', 'crud_update',
                       {'id': 1, 'temporary_valid_to': '2027-01-01'},
                       old_data={'role': 'vendor',
                                 'lifecycle_stage': 'temporary'})
    detail = _guard_error(context)
    assert detail['rule'] == ERROR_WRITE_FORBIDDEN
    assert detail['field_name'] == 'temporary_valid_to'


# ── ③ 双状态轴隔离 ──

def test_status_axis_does_not_match_lifecycle_action(env):
    _, ds = env
    service = TransitionService(ds, 'party_relation', 'party_relations')
    with pytest.raises(TransitionConflict):
        service.resolve('qualify', 'prospective')
    assert service.resolve('activate', 'inactive') is not None


def test_lifecycle_axis_does_not_match_status_action(env):
    _, ds = env
    service = TransitionService(ds, 'party_relation', 'party_relations',
                                status_column='lifecycle_stage',
                                updated_at_column=None)
    with pytest.raises(TransitionConflict):
        service.resolve('activate', 'inactive')
    assert service.resolve('qualify', 'prospective') is not None


# ── ④ action_runtime 声明加载 ──

def test_action_runtime_declarations_loaded():
    from meta.core.action_runtime_loader import load_declarations

    declared = {item.action_ref: item for item in load_declarations()
                if item.action_ref.startswith('party_relation.')}
    expected = {
        'party_relation.approve_registration',
        'party_relation.qualify',
        'party_relation.suspend',
        'party_relation.resume',
        'party_relation.blacklist',
        'party_relation.exit',
        'party_relation.reapply',
    }
    assert expected.issubset(set(declared))
    for ref in expected:
        item = declared[ref]
        assert item.is_service
        spec = item.service_spec()
        assert spec['service'] == (
            'meta.services.supplier_lifecycle_service:SupplierLifecycleService')
        assert spec['method'] == ref.split('.', 1)[1]
        arg_map = spec['arg_map']
        assert arg_map.get('relation_id') == '{id}'
        assert arg_map.get('actor') == '{actor}'
    for ref in ('party_relation.suspend', 'party_relation.blacklist',
                'party_relation.exit', 'party_relation.reapply'):
        assert declared[ref].service_spec()['arg_map'].get('reason') == '{params.reason}'


def _runtime_handler(action_ref):
    from meta.core.action_runtime_loader import load_declarations
    from meta.core.service_action import make_handler

    declaration = {item.action_ref: item
                   for item in load_declarations()}[action_ref]
    return make_handler(declaration.object_type, declaration.action_ref,
                        declaration.service_spec())


def test_runtime_action_executes_qualify(env, monkeypatch):
    conn, ds = env
    party = _insert_party(conn, '卯')
    relation = _insert_relation(conn, party, stage='prospective')

    from meta.core import action_audit
    monkeypatch.setattr(action_audit, 'resolve_action_data_source',
                        lambda: ds)

    result = _runtime_handler('party_relation.qualify')(
        {'id': relation, 'actor': 'tester'}, None)
    assert result['success'] is True
    assert result['data']['to_stage'] == 'qualified'
    row = _stage_of(ds, relation)
    assert row['lifecycle_stage'] == 'qualified'
    assert row['status'] == 'active'


def test_runtime_action_surfaces_reason_required(env, monkeypatch):
    conn, ds = env
    party = _insert_party(conn, '辰')
    relation = _insert_relation(conn, party, stage='qualified',
                                status='active')

    from meta.core import action_audit
    monkeypatch.setattr(action_audit, 'resolve_action_data_source',
                        lambda: ds)

    result = _runtime_handler('party_relation.suspend')(
        {'id': relation, 'actor': 'tester'}, None)
    assert result['success'] is False
    assert result['code'] == ERROR_REASON_REQUIRED
    assert _stage_of(ds, relation)['lifecycle_stage'] == 'qualified'