# -*- coding: utf-8 -*-
"""[2026-12-04] CRM P0 服务层测试：线索转化 / 联系人主键唯一。

运行: python d:\\filework\\test.py --file meta/tests/service/test_crm_lead_service.py
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest  # noqa: E402

from meta.services.contact_service import (  # noqa: E402
    CODE_PRIMARY_CONFLICT,
    ContactError,
    ContactService,
)
from meta.services.crm_lead_service import (  # noqa: E402
    CODE_ALREADY_CONVERTED,
    CODE_STATE_INVALID,
    CrmLeadError,
    CrmLeadService,
)
from meta.tests.shared.crm_p0_support import (  # noqa: E402
    SqliteDS,
    insert_lead,
    new_connection,
    seed_customer,
)


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


@pytest.fixture()
def env():
    conn = new_connection()
    yield conn, SqliteDS(conn)
    conn.close()


def _row(ds, sql, params=None):
    rows = ds.query(sql, params)
    return rows[0] if rows else None


def test_convert_creates_account_contact_and_opportunity(env):
    conn, ds = env
    lead_id = insert_lead(conn)
    service = CrmLeadService(ds)

    result = service.convert_lead(
        lead_id,
        payload={'create_opportunity': True, 'opportunity_name': '首个商机'},
        actor='tester')

    assert result['already_converted'] is False
    assert result['account_id'] and result['contact_id'] and result['opportunity_id']

    lead = _row(ds, 'SELECT * FROM crm_leads WHERE id = ?', [lead_id])
    assert lead['status'] == 'converted'
    assert lead['converted_account_id'] == result['account_id']
    assert lead['converted_contact_id'] == result['contact_id']
    assert lead['converted_opportunity_id'] == result['opportunity_id']

    contact = _row(ds, 'SELECT * FROM contacts WHERE id = ?', [result['contact_id']])
    assert contact['mobile'] == '13800000000'
    assert contact['email'] == 'zhang@example.com'
    assert contact['is_primary'] == 1

    opp = _row(ds, 'SELECT * FROM crm_opportunities WHERE id = ?',
               [result['opportunity_id']])
    assert opp['account_id'] == result['account_id']
    assert opp['primary_contact_id'] == result['contact_id']
    assert opp['opp_no'].startswith('OPP-')


def test_convert_is_idempotent(env):
    conn, ds = env
    lead_id = insert_lead(conn)
    service = CrmLeadService(ds)
    first = service.convert_lead(lead_id, payload={}, actor='tester')
    count_before = _row(ds, 'SELECT COUNT(*) AS c FROM customer_accounts')['c']

    second = service.convert_lead(lead_id, payload={}, actor='tester')

    assert second['already_converted'] is True
    assert second['account_id'] == first['account_id']
    assert second['contact_id'] == first['contact_id']
    assert _row(ds, 'SELECT COUNT(*) AS c FROM customer_accounts')['c'] == count_before


def test_convert_requires_qualified(env):
    conn, ds = env
    lead_id = insert_lead(conn, status='following')
    service = CrmLeadService(ds)

    with pytest.raises(CrmLeadError) as exc:
        service.convert_lead(lead_id, payload={}, actor='tester')
    assert exc.value.code == CODE_STATE_INVALID
    lead = _row(ds, 'SELECT status FROM crm_leads WHERE id = ?', [lead_id])
    assert lead['status'] == 'following'


def test_convert_reuses_existing_account_and_contact(env):
    conn, ds = env
    _, relation_id, account_id = seed_customer(conn, name='老客户')
    lead_id = insert_lead(conn)
    service = CrmLeadService(ds)

    result = service.convert_lead(
        lead_id, payload={'account_id': account_id}, actor='tester')

    assert result['account_id'] == account_id
    accounts = ds.query('SELECT COUNT(*) AS c FROM customer_accounts')
    assert accounts[0]['c'] == 1
    contact = _row(ds, 'SELECT * FROM contacts WHERE id = ?', [result['contact_id']])
    assert contact['party_relation_id'] == relation_id


def test_convert_rejects_account_from_other_relation(env):
    conn, ds = env
    _, _, other_account = seed_customer(conn, name='另一客户')
    lead_id = insert_lead(conn)

    with pytest.raises(CrmLeadError) as exc:
        CrmLeadService(ds).convert_lead(
            lead_id, payload={'account_id': other_account, 'contact_id': 999},
            actor='tester')
    assert exc.value.code == 'CRM_LEAD_REF_INVALID'


def test_second_primary_contact_conflict(env):
    conn, ds = env
    _, relation_id, _ = seed_customer(conn, name='主联系人客户')
    service = ContactService(ds)
    service.create_contact({
        'party_relation_id': relation_id,
        'name': '第一联系人',
        'is_primary': 1,
    })
    with pytest.raises(ContactError) as exc:
        service.create_contact({
            'party_relation_id': relation_id,
            'name': '第二联系人',
            'is_primary': 1,
        })
    assert exc.value.code == CODE_PRIMARY_CONFLICT
    rows = ds.query(
        'SELECT COUNT(*) AS c FROM contacts WHERE party_relation_id = ?',
        [relation_id])
    assert rows[0]['c'] == 1


def test_convert_rolls_back_created_account_when_contact_step_fails(
        env, monkeypatch):
    """§10 ①：任一步失败全部回滚，不遗留客户/关系/联系人。"""
    conn, ds = env
    lead_id = insert_lead(conn)
    tables = ('parties', 'party_relations', 'customer_accounts', 'contacts')
    before = {name: _row(ds, 'SELECT COUNT(*) AS c FROM %s' % name)['c']
              for name in tables}

    import meta.services.contact_service as contact_module

    def _boom(self, *args, **kwargs):
        raise RuntimeError('contact step failed')

    monkeypatch.setattr(contact_module.ContactService,
                        'create_contact', _boom)
    with pytest.raises(RuntimeError):
        CrmLeadService(ds).convert_lead(lead_id)

    after = {name: _row(ds, 'SELECT COUNT(*) AS c FROM %s' % name)['c']
             for name in tables}
    assert after == before
    lead = _row(ds, 'SELECT * FROM crm_leads WHERE id = ?', [lead_id])
    assert lead['converted_account_id'] is None


def test_recycle_clears_owner_and_sets_public(env):
    """§5.2 公海回收：① owner 置空 ② pool_status=public。"""
    conn, ds = env
    lead_id = insert_lead(conn, status='following', owner_user_id=9)

    CrmLeadService(ds).recycle(lead_id, actor='tester')

    lead = _row(ds, 'SELECT * FROM crm_leads WHERE id = ?', [lead_id])
    assert lead['status'] == 'recycled'
    assert lead['pool_status'] == 'public'
    assert lead['owner_user_id'] is None


def test_assign_from_recycled_leaves_public_pool(env):
    """分配后必须离开公海，未显式指定池状态时默认 private。"""
    conn, ds = env
    lead_id = insert_lead(conn, status='recycled', pool_status='public',
                          owner_user_id=None)

    CrmLeadService(ds).assign(lead_id, actor='tester', owner_user_id=7)

    lead = _row(ds, 'SELECT * FROM crm_leads WHERE id = ?', [lead_id])
    assert lead['status'] == 'assigned'
    assert lead['owner_user_id'] == 7
    assert lead['pool_status'] == 'private'