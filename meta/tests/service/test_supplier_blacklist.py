# -*- coding: utf-8 -*-
"""供应商黑名单 P1 测试（FR-P1-06 / FR-P1-07）。

覆盖：
  ① ensure_active：登记 / 幂等 / 范围校验（group、legal_entity）；
  ② active_records：生效窗口、法人范围、party 级；
  ③ release / expire：记录解除 + 关系级联 blacklisted → exited（不回 qualified）；
  ④ 生命周期 blacklist 动作落黑名单事实；
  ⑤ 承诺闸门识别 party 级黑名单（不强依赖关系阶段）。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402

from meta.services.supplier_blacklist_service import (  # noqa: E402
    ERROR_NOT_ACTIVE,
    ERROR_SCOPE_INVALID,
    STATUS_ACTIVE,
    STATUS_EXPIRED,
    STATUS_RELEASED,
    SupplierBlacklistError,
    SupplierBlacklistService,
)
from meta.services.supplier_gate_service import (  # noqa: E402
    SupplierGateError,
    SupplierGateService,
)
from meta.services.supplier_lifecycle_service import (  # noqa: E402
    SupplierLifecycleService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

TODAY = date(2026, 12, 5)
PARTY = 601


@pytest.fixture(autouse=True)
def _tenant_context():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, ['supplier_blacklists'], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _party(conn, name):
    cursor = conn.execute(
        "INSERT INTO parties (code, name, party_type, status, source) "
        "VALUES (?, ?, 'organization', 'active', 'vendor')",
        ('SUP-B-%s' % name, name))
    return cursor.lastrowid


def _relation(conn, party2_id, stage='blacklisted', status='inactive',
              le_org_id=None):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, '
        ' lifecycle_stage, le_org_id) '
        "VALUES (1, ?, 'vendor', 'external', ?, ?, ?)",
        (party2_id, status, stage, le_org_id))
    return cursor.lastrowid


def _stage_of(ds, relation_id):
    return ds.query(
        'SELECT lifecycle_stage FROM party_relations WHERE id = ?',
        [relation_id])[0]['lifecycle_stage']


def _blacklist_row(ds, blacklist_id):
    return ds.query(
        'SELECT status, released_by, release_reason FROM supplier_blacklists '
        'WHERE id = ?', [blacklist_id])[0]


# ── ① ensure_active ──

def test_ensure_active_creates_record(env):
    conn, ds = env
    party = _party(conn, '甲')
    service = SupplierBlacklistService(ds)

    blacklist_id = service.ensure_active(
        party, reason='重大质量事故', reason_code='quality', actor='tester')
    assert blacklist_id
    assert service.is_blacklisted(party, today=TODAY) is True
    records = service.active_records(party, today=TODAY)
    assert records[0]['status'] == STATUS_ACTIVE
    assert records[0]['reason_code'] == 'quality'


def test_ensure_active_is_idempotent(env):
    conn, ds = env
    party = _party(conn, '乙')
    service = SupplierBlacklistService(ds)

    first = service.ensure_active(party, reason='原因一', actor='tester')
    second = service.ensure_active(party, reason='原因二', actor='tester')
    assert first == second
    count = ds.query(
        'SELECT COUNT(*) AS cnt FROM supplier_blacklists')[0]['cnt']
    assert count == 1


def test_ensure_active_invalid_scope(env):
    conn, ds = env
    party = _party(conn, '丙')
    with pytest.raises(SupplierBlacklistError) as error:
        SupplierBlacklistService(ds).ensure_active(
            party, scope='global', reason='x')
    assert error.value.code == ERROR_SCOPE_INVALID


def test_ensure_active_legal_entity_requires_org(env):
    conn, ds = env
    party = _party(conn, '丁')
    with pytest.raises(SupplierBlacklistError) as error:
        SupplierBlacklistService(ds).ensure_active(
            party, scope='legal_entity', reason='x')
    assert error.value.code == ERROR_SCOPE_INVALID
    assert error.value.field_name == 'le_org_id'


# ── ② active_records ──

def test_active_records_respect_effective_window(env):
    conn, ds = env
    future_party = _party(conn, '戊')
    past_party = _party(conn, '己')
    service = SupplierBlacklistService(ds)

    service.ensure_active(future_party, reason='未来生效',
                          effective_from='2026-12-10')
    service.ensure_active(past_party, reason='已到期',
                          effective_to='2026-12-01')

    assert service.is_blacklisted(future_party, today=TODAY) is False
    assert service.is_blacklisted(past_party, today=TODAY) is False


def test_legal_entity_scope(env):
    conn, ds = env
    party = _party(conn, '庚')
    service = SupplierBlacklistService(ds)
    service.ensure_active(party, scope='legal_entity', le_org_id=10,
                          reason='指定法人')

    assert service.is_blacklisted(party, le_org_id=10, today=TODAY) is True
    assert service.is_blacklisted(party, le_org_id=20, today=TODAY) is False
    # 不传法人时只看 group 范围
    assert service.is_blacklisted(party, today=TODAY) is False


def test_group_scope_covers_all_legal_entities(env):
    conn, ds = env
    party = _party(conn, '辛')
    service = SupplierBlacklistService(ds)
    service.ensure_active(party, scope='group', reason='集团拉黑')

    assert service.is_blacklisted(party, le_org_id=10, today=TODAY) is True
    assert service.is_blacklisted(party, le_org_id=20, today=TODAY) is True


# ── ③ release / expire 级联 ──

def test_release_marks_released_and_cascades_exit(env):
    conn, ds = env
    party = _party(conn, '壬')
    relation = _relation(conn, party, stage='blacklisted')
    service = SupplierBlacklistService(ds)
    blacklist_id = service.ensure_active(party, relation_id=relation,
                                         reason='质量事故')

    result = service.release(blacklist_id, actor='tester', reason='整改完成')
    assert result['status'] == STATUS_RELEASED
    assert relation in result['exited_relation_ids']
    assert _blacklist_row(ds, blacklist_id)['status'] == STATUS_RELEASED
    assert _stage_of(ds, relation) == 'exited'


def test_release_rejects_non_active(env):
    conn, ds = env
    party = _party(conn, '癸')
    service = SupplierBlacklistService(ds)
    blacklist_id = service.ensure_active(party, reason='质量事故')
    service.release(blacklist_id, actor='tester', reason='整改完成')

    with pytest.raises(SupplierBlacklistError) as error:
        service.release(blacklist_id, actor='tester', reason='重复解除')
    assert error.value.code == ERROR_NOT_ACTIVE


def test_expire_marks_expired_and_cascades_exit(env):
    conn, ds = env
    party = _party(conn, '子')
    relation = _relation(conn, party, stage='blacklisted')
    service = SupplierBlacklistService(ds)
    blacklist_id = service.ensure_active(
        party, relation_id=relation, reason='期限拉黑',
        effective_to='2026-12-01')

    result = service.expire(today=TODAY)
    assert blacklist_id in result['expired_ids']
    assert relation in result['exited_relation_ids']
    assert _blacklist_row(ds, blacklist_id)['status'] == STATUS_EXPIRED
    assert _stage_of(ds, relation) == 'exited'


def test_release_does_not_restore_qualified(env):
    """解除黑名单只到 exited，不自动回 qualified。"""
    conn, ds = env
    party = _party(conn, '丑')
    relation = _relation(conn, party, stage='blacklisted')
    service = SupplierBlacklistService(ds)
    blacklist_id = service.ensure_active(party, relation_id=relation,
                                         reason='质量事故')
    service.release(blacklist_id, actor='tester', reason='整改完成')
    assert _stage_of(ds, relation) != 'qualified'


# ── ④ 生命周期 blacklist 落事实 ──

def test_lifecycle_blacklist_writes_fact(env):
    conn, ds = env
    party = _party(conn, '寅')
    relation = _relation(conn, party, stage='qualified', status='active')

    result = SupplierLifecycleService(ds).blacklist(
        relation, actor='tester', reason='重大质量事故',
        reason_code='quality')
    assert result['to_stage'] == 'blacklisted'

    records = SupplierBlacklistService(ds).active_records(party, today=TODAY)
    assert len(records) == 1
    assert records[0]['reason_code'] == 'quality'
    assert _stage_of(ds, relation) == 'blacklisted'


# ── ⑤ 承诺闸门识别 party 级黑名单 ──

def _use_enforce(monkeypatch):
    import meta.core.control_parameter_service as cps

    class Stub:
        def __init__(self, ds=None):
            self.ds = ds

        def resolve(self, code, dims):
            return 'enforce'

    monkeypatch.setattr(cps, 'ControlParameterResolver', Stub)


def test_gate_rejects_blacklisted_even_if_stage_qualified(env, monkeypatch):
    conn, ds = env
    party = _party(conn, '卯')
    _relation(conn, party, stage='qualified', status='active')
    SupplierBlacklistService(ds).ensure_active(
        party, scope='group', reason='集团拉黑')
    _use_enforce(monkeypatch)

    with pytest.raises(SupplierGateError) as error:
        SupplierGateService(ds).check_can_commit(party_id=party)
    assert error.value.code == 'SUPPLIER_BLACKLISTED'