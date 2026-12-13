# -*- coding: utf-8 -*-
"""CAP-06：守卫基类 `ServiceGuard` / `DomainGuardError`。

覆盖：
  1. 错误语义（message / field_name / rule / status_code / details / ValueError 谱系）
  2. 读写原语 `_one` / `_all` / `_execute` 的委托与空值归一
  3. `_load_type` 的表名守卫与主键空值
  4. `fail()` 抛出具名守卫错误
  5. 第一批迁移的 7 个守卫：继承关系与错误类语义不变
"""

import os

import pytest

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.service_guard_base import DomainGuardError, ServiceGuard
from meta.services.payment_term_guard_service import (
    PaymentTermGuardError,
    PaymentTermGuardService,
)
from meta.services.purchase_contract_guard_service import (
    PurchaseContractGuardError,
    PurchaseContractGuardService,
)
from meta.services.purchase_order_guard_service import (
    PurchaseOrderGuardError,
    PurchaseOrderGuardService,
)
from meta.services.sales_order_guard_service import (
    SalesOrderGuardError,
    SalesOrderGuardService,
)
from meta.services.sales_quotation_guard_service import (
    SalesQuotationGuardError,
    SalesQuotationGuardService,
)
from meta.services.tax_guard_service import TaxGuardError, TaxGuardService
from meta.services.transfer_order_guard_service import TransferOrderGuardService
from meta.services.transfer_order_service import TransferOrderError


class _FakeDS:
    """最小 DataSource 桩：记录调用，按脚本返回。"""

    def __init__(self, rows=None, rowcount=1):
        self.rows = rows if rows is not None else []
        self.rowcount = rowcount
        self.calls = []

    def query(self, sql, params=None):
        self.calls.append(('query', sql, params))
        return list(self.rows)

    def execute(self, sql, params=None):
        self.calls.append(('execute', sql, params))
        return self.rowcount


class _TypedGuard(ServiceGuard):
    object_type = 'demo'
    type_table = 'demo_types'


class _NamedGuard(ServiceGuard):
    error_class = PaymentTermGuardError


# ---------------------------------------------------------------- 错误语义

def test_domain_guard_error_defaults():
    err = DomainGuardError('不允许写入')
    assert isinstance(err, ValueError)
    assert str(err) == '不允许写入'
    assert err.message == '不允许写入'
    assert err.field_name == ''
    assert err.rule == 'GUARD_VIOLATION'
    assert err.status_code == 422
    # [P4 信封] BoDomainError 统一把 details 归一为空 dict，避免 None/{} 双形态
    assert err.details == {}


def test_domain_guard_error_explicit_fields():
    err = DomainGuardError(
        '状态已终结', field_name='status', rule='TO_TERMINAL_IMMUTABLE',
        status_code=409, details={'row_id': 7})
    assert err.field_name == 'status'
    assert err.rule == 'TO_TERMINAL_IMMUTABLE'
    assert err.status_code == 409
    assert err.details == {'row_id': 7}


def test_named_error_keeps_rule_and_status():
    """具名守卫错误保留显式 rule，未传时回落到基类默认 rule。"""
    explicit = PaymentTermGuardError('合计超 100', field_name='percentage',
                                     rule='PT_SUM_OVER_100')
    assert explicit.rule == 'PT_SUM_OVER_100'
    assert explicit.status_code == 422
    assert PaymentTermGuardError('x').rule == 'GUARD_VIOLATION'


def test_sales_quotation_error_keeps_quote_id_and_to_dict():
    err = SalesQuotationGuardError('报价已接受', field_name='status',
                                   rule='SQ_ERR_STATUS', quote_id=12)
    assert err.rule == 'SQ_ERR_STATUS'
    assert err.quote_id == 12
    assert err.to_dict() == {
        'message': '报价已接受',
        'field_name': 'status',
        'rule': 'SQ_ERR_STATUS',
        'quote_id': 12,
    }


# ---------------------------------------------------------------- 读写原语

def test_one_returns_first_row_or_none():
    ds = _FakeDS(rows=[{'id': 1}, {'id': 2}])
    guard = ServiceGuard(ds)
    assert guard._one('SELECT * FROM t WHERE id = ?', [1]) == {'id': 1}
    assert guard._all('SELECT * FROM t') == [{'id': 1}, {'id': 2}]
    assert _FakeDS(rows=None).query('SELECT 1') == []


def test_one_and_all_on_empty_dataset():
    guard = ServiceGuard(_FakeDS(rows=[]))
    assert guard._one('SELECT * FROM t') is None
    assert guard._all('SELECT * FROM t') == []


def test_execute_returns_rowcount_and_normalizes_params():
    ds = _FakeDS(rowcount=3)
    guard = ServiceGuard(ds)
    assert guard._execute('UPDATE t SET a = ?', [1]) == 3
    assert ds.calls[-1] == ('execute', 'UPDATE t SET a = ?', [1])
    guard._execute('DELETE FROM t')
    assert ds.calls[-1] == ('execute', 'DELETE FROM t', [])


def test_load_type_requires_type_table():
    guard = ServiceGuard(_FakeDS())
    with pytest.raises(NotImplementedError):
        guard._load_type(1)


def test_load_type_reads_declared_table():
    ds = _FakeDS(rows=[{'id': 5, 'code': 'STD'}])
    guard = _TypedGuard(ds)
    assert guard._load_type(5) == {'id': 5, 'code': 'STD'}
    assert ds.calls[-1] == ('query', 'SELECT * FROM demo_types WHERE id = ?', [5])
    assert guard._load_type(None) is None
    assert guard._load_type('') is None


def test_fail_raises_error_class():
    guard = _NamedGuard(_FakeDS())
    with pytest.raises(PaymentTermGuardError) as excinfo:
        guard.fail('拒绝', field_name='status', rule='PT_DEMO')
    assert excinfo.value.field_name == 'status'
    assert excinfo.value.rule == 'PT_DEMO'


# ---------------------------------------------------------------- 存量迁移

@pytest.mark.parametrize('service_cls,error_cls,object_type', [
    (SalesOrderGuardService, SalesOrderGuardError, 'sales_order'),
    (PurchaseOrderGuardService, PurchaseOrderGuardError, 'purchase_order'),
    (SalesQuotationGuardService, SalesQuotationGuardError, 'sales_quotation'),
    (PurchaseContractGuardService, PurchaseContractGuardError, 'purchase_contract'),
    (TransferOrderGuardService, TransferOrderError, 'transfer_order'),
    (TaxGuardService, TaxGuardError, 'tax'),
    (PaymentTermGuardService, PaymentTermGuardError, 'payment_term'),
])
def test_guards_share_base_contract(service_cls, error_cls, object_type):
    assert issubclass(service_cls, ServiceGuard)
    assert issubclass(error_cls, DomainGuardError)
    assert issubclass(error_cls, ValueError)
    assert service_cls.object_type == object_type
    assert service_cls.error_class is error_cls


def test_guards_construct_with_data_source_only():
    """基类 __init__ 只接收 data_source，存量守卫实例化语义不变。"""
    ds = _FakeDS()
    for service_cls in (SalesOrderGuardService, PurchaseOrderGuardService,
                        TransferOrderGuardService, TaxGuardService,
                        PaymentTermGuardService):
        assert service_cls(ds).ds is ds
    assert SalesQuotationGuardService(ds).ds is ds
    assert PurchaseContractGuardService(ds).ds is ds