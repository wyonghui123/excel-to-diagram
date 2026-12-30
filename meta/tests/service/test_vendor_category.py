# -*- coding: utf-8 -*-
"""供应商品类授权服务与写保护拦截器（VC-R01~VC-R15 / LINK-R01~R06）。"""
# ALLOW_RAW_SQL: 测试夹具直插供应商关系 / 生命周期状态，模拟存量数据。

from datetime import date, timedelta
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


from meta.core.exceptions import ValidationFailedError
from meta.services.supplier_category_service import SupplierCategoryService
from meta.services.supplier_lifecycle_service import SupplierLifecycleService
from meta.services.vendor_category_guard_interceptor import (
    VendorCategoryGuardInterceptor,
)
from meta.services.vendor_category_service import (
    ERROR_APPROVAL_FORBIDDEN,
    ERROR_DUPLICATE,
    ERROR_EXPIRED,
    ERROR_INVALID_TRANSITION,
    ERROR_IN_USE,
    ERROR_PREFERRED_DUPLICATE,
    ERROR_PROTECTED_FIELD,
    ERROR_REASON_REQUIRED,
    ERROR_SUPPLIER_CATEGORY_INACTIVE,
    ERROR_TEMPORARY_FORBIDDEN,
    ERROR_VALIDITY_INVALID,
    ERROR_VENDOR_ONLY,
    ERROR_VENDOR_STAGE_INVALID,
    REASON_SUPPLIER_CATEGORY_CONTRACT_REQUIRED,
    REASON_SUPPLIER_CATEGORY_INACTIVE,
    REASON_SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN,
    REASON_VENDOR_CATEGORY_EXPIRED,
    REASON_VENDOR_CATEGORY_NOT_APPROVED,
    REASON_VENDOR_STAGE_INVALID,
    VendorCategoryError,
    VendorCategoryService,
)
from meta.tests.shared import crm_p0_support
from meta.tests.shared.schema_subset import create_tables

TODAY = date.today()
PAST = (TODAY - timedelta(days=10)).isoformat()
FUTURE = (TODAY + timedelta(days=30)).isoformat()
EARLIER = (TODAY - timedelta(days=20)).isoformat()
LATER = (TODAY + timedelta(days=60)).isoformat()


def _new_env():
    conn = crm_p0_support.new_connection()
    create_tables(conn, ['supplier_categories', 'vendor_categories'], backend='sqlite')
    return conn, crm_p0_support.SqliteDS(conn)


@pytest.fixture()
def env():
    conn, ds = _new_env()
    yield conn, ds
    conn.close()


def _ctx(ds, action, params, old=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id='vendor_category'),
        action=action,
        params=params,
        data_source=ds,
        old_data=old or {},
        object_id=params.get('id'),
    )


def _category(ds, code='CAT-A', **overrides):
    data = {
        'code': code,
        'name': '品类%s' % code,
        'category_type': 'direct',
        'is_contract_required': 0,
        'is_temporary_vendor_allowed': 1,
    }
    data.update(overrides)
    return SupplierCategoryService(ds).create(data)


def _vendor(conn, code='V1', stage='qualified', le_org_id=10,
            temp_from=None, temp_to=None):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        (code, '供应商%s' % code))
    party_id = cursor.lastrowid
    cursor = conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, status, lifecycle_stage, "
        " le_org_id, temporary_valid_from, temporary_valid_to) "
        "VALUES (1, ?, 'vendor', 'external', 'active', ?, ?, ?, ?)",
        (party_id, stage, le_org_id, temp_from, temp_to))
    return party_id, cursor.lastrowid


def _customer_relation(conn):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES ('CUS-X', '客户X', 'organization', 'active', 'customer')")
    party_id = cursor.lastrowid
    cursor = conn.execute(
        "INSERT INTO party_relations "
        "(party1_id, party2_id, role, internal_mark, status, lifecycle_stage) "
        "VALUES (1, ?, 'customer', 'external', 'active', 'qualified')",
        (party_id,))
    return cursor.lastrowid


# ---------------------------------------------------------------- 创建校验
def test_create_pending_with_defaults(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)

    row = VendorCategoryService(ds).create({
        'vendor_relation_id': relation_id,
        'supplier_category_id': category['id'],
    })
    assert row['status'] == 'pending'
    assert row['source'] == 'manual'
    assert row['is_preferred'] == 0
    assert row['valid_from'] == TODAY.isoformat()
    assert row['valid_to'] is None
    assert row['approved_by'] is None


def test_create_rejects_duplicate_and_customer(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    svc.create({'vendor_relation_id': relation_id,
                'supplier_category_id': category['id']})

    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': category['id']})
    assert error.value.code == ERROR_DUPLICATE

    relation_id = _customer_relation(conn)
    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': category['id']})
    assert error.value.code == ERROR_VENDOR_ONLY


def test_create_validates_stage_and_category(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn, stage='registered')
    svc = VendorCategoryService(ds)

    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': category['id']})
    assert error.value.code == ERROR_VENDOR_STAGE_INVALID

    _, relation_id = _vendor(conn, code='V2')
    SupplierCategoryService(ds).deactivate(category['id'])
    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': category['id']})
    assert error.value.code == ERROR_SUPPLIER_CATEGORY_INACTIVE


def test_temporary_window_and_policy(env):
    conn, ds = env
    svc = VendorCategoryService(ds)

    blocked = _category(ds, code='CAT-T0', is_temporary_vendor_allowed=0)
    _, relation_id = _vendor(conn, code='VT0', stage='temporary',
                             temp_from=TODAY.isoformat(), temp_to=FUTURE)
    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': blocked['id']})
    assert error.value.code == ERROR_TEMPORARY_FORBIDDEN

    allowed = _category(ds, code='CAT-T1')
    _, relation_id = _vendor(
        conn, code='VT1', stage='temporary',
        temp_from=TODAY.isoformat(),
        temp_to=(TODAY + timedelta(days=5)).isoformat())
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': allowed['id']})
    # 未填失效日时镜像临时期上限，避免长期授权
    assert row['valid_to'] == (TODAY + timedelta(days=5)).isoformat()

    allowed2 = _category(ds, code='CAT-T2')
    _, relation_id = _vendor(
        conn, code='VT2', stage='temporary',
        temp_from=TODAY.isoformat(),
        temp_to=(TODAY + timedelta(days=5)).isoformat())
    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': allowed2['id'],
                    'valid_from': EARLIER})
    assert error.value.code == ERROR_VALIDITY_INVALID

    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': allowed2['id'],
                    'valid_to': LATER})
    assert error.value.code == ERROR_VALIDITY_INVALID


def test_inverted_validity_rejected(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)

    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_id,
                    'supplier_category_id': category['id'],
                    'valid_from': FUTURE, 'valid_to': PAST})
    assert error.value.code == ERROR_VALIDITY_INVALID


# ---------------------------------------------------------------- 状态流转
def test_approve_sets_approver_and_clears_reason(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})

    with pytest.raises(VendorCategoryError) as error:
        svc.approve(row['id'])
    assert error.value.code == ERROR_APPROVAL_FORBIDDEN

    svc.reject(row['id'], '资料不全')
    svc.reapply(row['id'])
    approved = svc.approve(row['id'], actor=7)
    assert approved['status'] == 'approved'
    assert approved['approved_by'] == 7
    assert approved['approved_at']
    assert approved['status_reason'] is None

    with pytest.raises(VendorCategoryError) as error:
        svc.approve(row['id'], actor=7)
    assert error.value.code == ERROR_APPROVAL_FORBIDDEN


def test_approve_rejects_expired_validity(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({
        'vendor_relation_id': relation_id,
        'supplier_category_id': category['id'],
        'valid_from': EARLIER, 'valid_to': PAST,
    })
    with pytest.raises(VendorCategoryError) as error:
        svc.approve(row['id'], actor=7)
    assert error.value.code == ERROR_EXPIRED


def test_reject_suspend_resume_revoke_reapply(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})

    with pytest.raises(VendorCategoryError) as error:
        svc.reject(row['id'], '')
    assert error.value.code == ERROR_REASON_REQUIRED
    rejected = svc.reject(row['id'], '资质过期')
    assert rejected['status'] == 'rejected'
    assert rejected['status_reason'] == '资质过期'

    svc.reapply(row['id'])
    svc.approve(row['id'], actor=7)

    with pytest.raises(VendorCategoryError) as error:
        svc.suspend(row['id'], '')
    assert error.value.code == ERROR_REASON_REQUIRED
    suspended = svc.suspend(row['id'], '年度复审')
    assert suspended['status'] == 'suspended'
    resumed = svc.resume(row['id'])
    assert resumed['status'] == 'approved'
    assert resumed['status_reason'] is None

    with pytest.raises(VendorCategoryError) as error:
        svc.revoke(row['id'], '')
    assert error.value.code == ERROR_REASON_REQUIRED
    revoked = svc.revoke(row['id'], '合作终止')
    assert revoked['status'] == 'revoked'

    with pytest.raises(VendorCategoryError) as error:
        svc.resume(row['id'])
    assert error.value.code == ERROR_INVALID_TRANSITION

    assert svc.reapply(row['id'])['status'] == 'pending'


def test_expire_and_delete_rules(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)

    approved = svc.create({'vendor_relation_id': relation_id,
                           'supplier_category_id': category['id']})
    svc.approve(approved['id'], actor=7)
    with pytest.raises(VendorCategoryError) as error:
        svc.delete(approved['id'])
    assert error.value.code == ERROR_IN_USE

    expired = svc.expire(approved['id'])
    assert expired['status'] == 'expired'

    pending = svc.create({'vendor_relation_id': relation_id,
                          'supplier_category_id': _category(
                              ds, code='CAT-B')['id']})
    assert svc.delete(pending['id']) is True


# ---------------------------------------------------------------- 授权判定
def test_is_authorized_matrix(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})
    svc.approve(row['id'], actor=7)

    allowed = svc.is_authorized(relation_id, category['id'])
    assert allowed['decision'] == 'allow'
    assert allowed['asl_id'] == row['id']

    expired = svc.is_authorized(relation_id, category['id'], on_date=PAST)
    assert expired['decision'] == 'deny'
    assert expired['reason'] == REASON_VENDOR_CATEGORY_EXPIRED

    svc.suspend(row['id'], '暂停')
    denied = svc.is_authorized(relation_id, category['id'])
    assert denied['reason'] == REASON_VENDOR_CATEGORY_NOT_APPROVED

    # 供应商阶段失效
    ds.execute(
        "UPDATE party_relations SET lifecycle_stage = 'registered' WHERE id = ?",
        [relation_id])
    denied = svc.is_authorized(relation_id, category['id'])
    assert denied['reason'] == REASON_VENDOR_STAGE_INVALID

    # 品类停用
    _, relation2 = _vendor(conn, code='V3')
    category2 = _category(ds, code='CAT-C')
    row2 = svc.create({'vendor_relation_id': relation2,
                       'supplier_category_id': category2['id']})
    svc.approve(row2['id'], actor=7)
    SupplierCategoryService(ds).deactivate(category2['id'])
    denied = svc.is_authorized(relation2, category2['id'])
    assert denied['reason'] == REASON_SUPPLIER_CATEGORY_INACTIVE


def test_is_authorized_contract_policies(env):
    conn, ds = env
    svc = VendorCategoryService(ds)

    contract_cat = _category(ds, code='CAT-K', is_contract_required=1)
    _, relation_id = _vendor(conn, code='VK')
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': contract_cat['id']})
    svc.approve(row['id'], actor=7)

    denied = svc.is_authorized(relation_id, contract_cat['id'],
                               context={'has_contract': False})
    assert denied['reason'] == REASON_SUPPLIER_CATEGORY_CONTRACT_REQUIRED
    assert svc.is_authorized(
        relation_id, contract_cat['id'],
        context={'has_contract': True})['decision'] == 'allow'

    temp_cat = _category(ds, code='CAT-TP')
    _, temp_relation = _vendor(
        conn, code='VTP', stage='temporary', temp_from=TODAY.isoformat(),
        temp_to=FUTURE)
    temp_row = svc.create({'vendor_relation_id': temp_relation,
                           'supplier_category_id': temp_cat['id']})
    svc.approve(temp_row['id'], actor=7)
    denied = svc.is_authorized(temp_relation, temp_cat['id'],
                               context={'has_contract': True})
    assert denied['reason'] == REASON_SUPPLIER_TEMPORARY_CONTRACT_FORBIDDEN


def test_preferred_unique_within_legal_entity(env):
    conn, ds = env
    category = _category(ds)
    svc = VendorCategoryService(ds)
    _, relation_a = _vendor(conn, code='VA', le_org_id=10)
    _, relation_b = _vendor(conn, code='VB', le_org_id=10)
    _, relation_c = _vendor(conn, code='VC', le_org_id=11)

    svc.create({'vendor_relation_id': relation_a,
                'supplier_category_id': category['id'],
                'is_preferred': 1})
    with pytest.raises(VendorCategoryError) as error:
        svc.create({'vendor_relation_id': relation_b,
                    'supplier_category_id': category['id'],
                    'is_preferred': 1})
    assert error.value.code == ERROR_PREFERRED_DUPLICATE

    # 不同法人可各自设置首选
    svc.create({'vendor_relation_id': relation_c,
                'supplier_category_id': category['id'],
                'is_preferred': 1})

    row_b = svc.create({'vendor_relation_id': relation_b,
                        'supplier_category_id': category['id']})
    with pytest.raises(VendorCategoryError) as error:
        svc.update(row_b['id'], {'is_preferred': 1})
    assert error.value.code == ERROR_PREFERRED_DUPLICATE


# ---------------------------------------------------------------- 生命周期联动
def test_cascade_suspend_blacklist_and_no_auto_resume(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})
    svc.approve(row['id'], actor=7)

    lifecycle = SupplierLifecycleService(ds)
    lifecycle.suspend(relation_id, reason='合规检查')
    assert svc.get(row['id'])['status'] == 'suspended'

    lifecycle.resume(relation_id)
    # LINK-R03：恢复供应商不自动恢复 ASL
    assert svc.get(row['id'])['status'] == 'suspended'

    lifecycle.blacklist(relation_id, reason='严重违约')
    assert svc.get(row['id'])['status'] == 'revoked'


def test_cascade_temporary_to_qualified_resets_validity(env):
    conn, ds = env
    category = _category(ds, code='CAT-TMP')
    window_to = (TODAY + timedelta(days=5)).isoformat()
    _, relation_id = _vendor(conn, code='VTQ', stage='temporary',
                             temp_from=TODAY.isoformat(), temp_to=window_to)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id'],
                      'source': 'temporary_grant'})
    assert row['valid_to'] == window_to
    svc.approve(row['id'], actor=7)

    SupplierLifecycleService(ds).qualify(
        relation_id, reason='临时期考核通过', reason_code='onboarding')
    updated = svc.get(row['id'])
    assert updated['status'] == 'approved'
    assert updated['valid_to'] is None


def test_cascade_temporary_to_prospective_expires(env):
    conn, ds = env
    category = _category(ds, code='CAT-TMP2')
    window_to = (TODAY + timedelta(days=5)).isoformat()
    _, relation_id = _vendor(conn, code='VTP2', stage='temporary',
                             temp_from=TODAY.isoformat(), temp_to=window_to)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id'],
                      'source': 'temporary_grant'})
    svc.approve(row['id'], actor=7)

    SupplierLifecycleService(ds).revoke_temporary(relation_id, reason='临时期结束')
    assert svc.get(row['id'])['status'] == 'expired'


def test_sync_stage_mismatches_backfills(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})
    svc.approve(row['id'], actor=7)
    ds.execute(
        "UPDATE party_relations SET lifecycle_stage = 'suspended' WHERE id = ?",
        [relation_id])

    counts = svc.sync_stage_mismatches()
    assert counts['suspended'] == 1
    assert svc.get(row['id'])['status'] == 'suspended'


# ---------------------------------------------------------------- 写保护
def test_guard_blocks_protected_and_invalid_create(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})
    guard = VendorCategoryGuardInterceptor()

    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(
            ds, 'crud_create',
            {'vendor_relation_id': relation_id,
             'supplier_category_id': category['id'],
             'status': 'approved'}))
    assert error.value.details[0]['rule'] == ERROR_PROTECTED_FIELD

    _, relation2 = _vendor(conn, code='V9', stage='registered')
    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(
            ds, 'crud_create',
            {'vendor_relation_id': relation2,
             'supplier_category_id': _category(ds, code='CAT-D')['id']}))
    assert error.value.details[0]['rule'] == ERROR_VENDOR_STAGE_INVALID

    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(
            ds, 'crud_update',
            {'id': row['id'], 'status': 'approved'}, old=row))
    assert error.value.details[0]['rule'] == ERROR_PROTECTED_FIELD

    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(
            ds, 'crud_update',
            {'id': row['id'], 'valid_to': FUTURE}, old=row))
    assert error.value.details[0]['rule'] == ERROR_PROTECTED_FIELD

    svc.approve(row['id'], actor=7)
    with pytest.raises(ValidationFailedError) as error:
        guard.before_action(_ctx(ds, 'crud_delete', {'id': row['id']}))
    assert error.value.details[0]['rule'] == ERROR_IN_USE


def test_guard_allows_non_protected_update(env):
    conn, ds = env
    category = _category(ds)
    _, relation_id = _vendor(conn)
    svc = VendorCategoryService(ds)
    row = svc.create({'vendor_relation_id': relation_id,
                      'supplier_category_id': category['id']})
    guard = VendorCategoryGuardInterceptor()
    guard.before_action(_ctx(
        ds, 'crud_update',
        {'id': row['id'], 'remark': '备注', 'status': 'pending'}, old=row))