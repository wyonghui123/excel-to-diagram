# -*- coding: utf-8 -*-
"""下游承诺闸门测试（FR-P0-04~06 / 11）。

覆盖：
  · qualified 放行；suspended / blacklisted / exited 拒绝码；
  · 默认灰度 warn（无参数定义时）→ 仅告警；enforce → 硬拒绝；
  · 按对象覆盖（supplier.lifecycle.enforcement.<object_type>）；
  · 结算类豁免；黑名单 party 级；无主体跳过；账户关系损坏报关系无效。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date, timedelta  # noqa: E402

import pytest


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)


from meta.services.supplier_gate_service import (
    ERROR_RELATION_INVALID,
    ERROR_TEMPORARY_CONTRACT_FORBIDDEN,
    ERROR_TEMPORARY_EXPIRED,
    SupplierGateError,
    SupplierGateService,
)
from meta.tests.shared import crm_p0_support, schema_subset

PARTY_SUPPLIER = 501
PARTY_OTHER = 502
ORG_SELF = 1


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, ['vendor_accounts'], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _relation(conn, party2_id=PARTY_SUPPLIER, stage='qualified',
              status='active', le_org_id=None, party1_id=ORG_SELF,
              valid_to=None):
    cursor = conn.execute(
        'INSERT INTO party_relations '
        '(party1_id, party2_id, role, internal_mark, status, '
        ' lifecycle_stage, le_org_id, temporary_valid_to) '
        "VALUES (?, ?, 'vendor', 'external', ?, ?, ?, ?)",
        (party1_id, party2_id, status, stage, le_org_id, valid_to))
    return cursor.lastrowid


def _future(days=30):
    return (date.today() + timedelta(days=days)).isoformat()


class _EnforceResolver:
    """控制参数桩：指定 code 返回 enforce，其余返回 None。"""

    code = 'supplier.lifecycle.enforcement'

    def __init__(self, ds=None):
        self.ds = ds

    def resolve(self, code, dims):
        return 'enforce' if code == self.code else None


def _use_enforce(monkeypatch, code='supplier.lifecycle.enforcement'):
    import meta.core.control_parameter_service as cps

    class Stub(_EnforceResolver):
        pass

    Stub.code = code
    monkeypatch.setattr(cps, 'ControlParameterResolver', Stub)


def _gate(ds):
    return SupplierGateService(ds)


# ---------------------------------------------------------------------------
# 阶段判定
# ---------------------------------------------------------------------------

def test_qualified_allowed(env):
    conn, ds = env
    _relation(conn, stage='qualified')
    result = _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER)
    assert result['allowed'] is True
    assert result['stage'] == 'qualified'
    assert result['level'] == 'warn'


def test_suspended_enforce_raises(env, monkeypatch):
    conn, ds = env
    _relation(conn, stage='suspended', status='inactive')
    _use_enforce(monkeypatch)
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER)
    assert exc.value.code == 'SUPPLIER_SUSPENDED'
    assert exc.value.stage == 'suspended'


def test_exited_enforce_raises(env, monkeypatch):
    conn, ds = env
    _relation(conn, stage='exited', status='inactive')
    _use_enforce(monkeypatch)
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER)
    assert exc.value.code == 'SUPPLIER_EXITED'


def test_registered_enforce_raises_not_qualified(env, monkeypatch):
    conn, ds = env
    _relation(conn, stage='registered')
    _use_enforce(monkeypatch)
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER)
    assert exc.value.code == 'SUPPLIER_NOT_QUALIFIED'


def test_blacklisted_is_party_level(env, monkeypatch):
    conn, ds = env
    _relation(conn, stage='blacklisted', status='inactive', le_org_id=10)
    _relation(conn, stage='qualified', le_org_id=20)
    _use_enforce(monkeypatch)
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER)
    assert exc.value.code == 'SUPPLIER_BLACKLISTED'


# ---------------------------------------------------------------------------
# 临时供应商（FR-P2-03）
# ---------------------------------------------------------------------------

def test_temporary_in_validity_allowed(env):
    conn, ds = env
    _relation(conn, stage='temporary', valid_to=_future())
    result = _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                        object_type='purchase_order')
    assert result['allowed'] is True
    assert result['stage'] == 'temporary'


def test_temporary_expired_rejected_even_in_warn(env):
    """到期/缺有效期属数据完整性问题，不受灰度级别影响（硬失败）。"""
    conn, ds = env
    _relation(conn, stage='temporary', valid_to='2026-01-01')
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                   object_type='purchase_order')
    assert exc.value.code == ERROR_TEMPORARY_EXPIRED
    assert exc.value.stage == 'temporary'


def test_temporary_missing_validity_rejected(env):
    conn, ds = env
    _relation(conn, stage='temporary', valid_to=None)
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                   object_type='purchase_order')
    assert exc.value.code == ERROR_TEMPORARY_EXPIRED


def test_temporary_contract_forbidden_by_default(env):
    conn, ds = env
    _relation(conn, stage='temporary', valid_to=_future())
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                   object_type='purchase_contract')
    assert exc.value.code == ERROR_TEMPORARY_CONTRACT_FORBIDDEN


def test_temporary_award_to_contract_forbidden(env):
    conn, ds = env
    _relation(conn, stage='temporary', valid_to=_future())
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                   object_type='supplier_award')
    assert exc.value.code == ERROR_TEMPORARY_CONTRACT_FORBIDDEN


def test_temporary_contract_allowed_by_parameter(env, monkeypatch):
    """控制参数 supplier.temporary.allow_contract=true 时放开合同类。"""
    conn, ds = env
    _relation(conn, stage='temporary', valid_to=_future())

    import meta.core.control_parameter_service as cps

    class Stub:
        def __init__(self, ds=None):
            pass

        def resolve(self, code, dims):
            return ('true' if code == 'supplier.temporary.allow_contract'
                    else None)

    monkeypatch.setattr(cps, 'ControlParameterResolver', Stub)
    result = _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                        object_type='purchase_contract')
    assert result['allowed'] is True
    assert result['stage'] == 'temporary'


# ---------------------------------------------------------------------------
# 灰度
# ---------------------------------------------------------------------------

def test_default_warn_returns_warning(env):
    """无参数定义时默认 warn：放行但携带告警。"""
    conn, ds = env
    _relation(conn, stage='suspended', status='inactive')
    result = _gate(ds).check_can_commit(
        party_id=PARTY_SUPPLIER, object_type='purchase_order',
        document_no='PO-1')
    assert result['allowed'] is True
    assert result['level'] == 'warn'
    assert result['warning_code'] == 'SUPPLIER_SUSPENDED'
    assert 'PO-1' in result['warning']


def test_object_override_enforce_only_that_object(env, monkeypatch):
    conn, ds = env
    _relation(conn, stage='registered')
    _use_enforce(
        monkeypatch,
        code='supplier.lifecycle.enforcement.purchase_contract')
    with pytest.raises(SupplierGateError):
        _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                   object_type='purchase_contract')
    result = _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER,
                                        object_type='purchase_order')
    assert result['allowed'] is True
    assert result['level'] == 'warn'


# ---------------------------------------------------------------------------
# 豁免 / 主体解析
# ---------------------------------------------------------------------------

def test_settlement_object_exempt(env, monkeypatch):
    conn, ds = env
    _use_enforce(monkeypatch)
    result = _gate(ds).check_can_commit(
        party_id=PARTY_SUPPLIER, object_type='vendor_invoice')
    assert result['allowed'] is True
    assert result['exempt'] is True


def test_no_supplier_subject_skipped(env):
    """无供应商主体时不做生命周期判定（由调用方必填校验兜底）。"""
    conn, ds = env
    result = _gate(ds).check_can_commit(object_type='purchase_order')
    assert result['allowed'] is True
    assert result['skipped'] is True


def test_account_without_relation_raises(env):
    conn, ds = env
    with pytest.raises(SupplierGateError) as exc:
        _gate(ds).check_can_commit(account_id=9999)
    assert exc.value.code == ERROR_RELATION_INVALID


def test_account_resolution(env, monkeypatch):
    conn, ds = env
    relation_id = _relation(conn, stage='qualified')
    cursor = conn.execute(
        'INSERT INTO vendor_accounts (relation_id, name, tenant_id) '
        "VALUES (?, '供应商账户', 1)", (relation_id,))
    account_id = cursor.lastrowid
    result = _gate(ds).check_can_commit(account_id=account_id)
    assert result['allowed'] is True
    assert result['party_id'] == PARTY_SUPPLIER


def test_unrelated_vendor_not_checked(env, monkeypatch):
    """只按传入供应商过滤，其他供应商的状态不影响判定。"""
    conn, ds = env
    _relation(conn, party2_id=PARTY_OTHER, stage='exited', status='inactive')
    result = _gate(ds).check_can_commit(party_id=PARTY_SUPPLIER)
    assert result['allowed'] is True
    assert result['stage'] is None