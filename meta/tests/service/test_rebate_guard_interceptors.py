# -*- coding: utf-8 -*-
"""[REBATE 2026-12-05] 返利单据守卫测试：posted 只读 + 控制字段动作独占。"""
from types import SimpleNamespace

import pytest

from meta.core.exceptions import ValidationFailedError
from meta.services.rebate_guard_interceptors import (
    RebateDocumentGuardInterceptor,
)


class _MetaObject:
    def __init__(self, object_id):
        self.id = object_id


class _StubDataSource:
    def __init__(self, rows=None):
        self.rows = rows or {}

    def find_by_id(self, table, key):
        return self.rows.get(table, {}).get(key)


def _context(object_id, action, params, old_data=None, rows=None):
    return SimpleNamespace(
        action=action,
        meta_object=_MetaObject(object_id),
        params=params,
        old_data=old_data or {},
        data_source=_StubDataSource(rows),
    )


def _guard_error(context):
    interceptor = RebateDocumentGuardInterceptor()
    assert interceptor.should_execute(context)
    with pytest.raises(ValidationFailedError) as error:
        interceptor.before_action(context)
    return error.value.details[0]


def test_posted_settlement_rejects_update():
    context = _context('rebate_settlement', 'crud_update',
                       {'id': 1, 'amount': 10},
                       old_data={'status': 'posted'})
    detail = _guard_error(context)
    assert detail['rule'] == 'REBATE_DOC_LOCKED'


def test_posted_accrual_rejects_delete():
    context = _context('rebate_accrual', 'crud_delete', {'id': 2},
                       old_data={'status': 'posted'})
    detail = _guard_error(context)
    assert detail['rule'] == 'REBATE_DOC_LOCKED'


def test_delete_without_old_data_fetches_row():
    rows = {'rebate_settlement': {3: {'id': 3, 'status': 'closed'}}}
    context = _context('rebate_settlement', 'crud_delete', {'id': 3},
                       rows=rows)
    detail = _guard_error(context)
    assert detail['rule'] == 'REBATE_DOC_LOCKED'


def test_approval_status_is_action_only():
    context = _context('rebate_settlement', 'crud_update',
                       {'id': 4, 'approval_status': 'approved'},
                       old_data={'status': 'calculated'})
    detail = _guard_error(context)
    assert detail['rule'] == 'REBATE_ACTION_ONLY_FIELD'
    assert detail['field_name'] == 'approval_status'


def test_business_field_update_on_calculated_is_allowed():
    context = _context('rebate_settlement', 'crud_update',
                       {'id': 5, 'remark': 'x'},
                       old_data={'status': 'calculated'})
    RebateDocumentGuardInterceptor().before_action(context)


def test_unrelated_object_is_not_guarded():
    context = _context('crm_opportunity', 'crud_update', {'id': 6, 'status': 'won'},
                       old_data={'status': 'won'})
    assert not RebateDocumentGuardInterceptor().should_execute(context)