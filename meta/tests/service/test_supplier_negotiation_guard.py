# -*- coding: utf-8 -*-
"""询价单守卫拦截器测试（spec §17.3.1）。

覆盖：通用创建拦截、非 draft 写拒绝、受保护字段回退、子对象父单状态校验。
"""
from types import SimpleNamespace

import pytest

from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.supplier_negotiation_guard_interceptor import (
    SupplierNegotiationGuardInterceptor,
)
from meta.services.supplier_negotiation_service import (
    create_negotiation,
    publish,
)
from meta.tests.service.test_supplier_sourcing import (
    DUE_FUTURE,
    STAMP,
    SUPPLIER_A,
    SUPPLIER_B,
    build_db,
)

PAYLOAD = {
    'title': '液压件年度询价',
    'negotiation_type': 'rfq',
    'purchase_org_id': 1,
    'buyer_user_id': 1,
    'currency_id': 1,
    'due_at': DUE_FUTURE,
    'visibility_mode': 'sealed',
    'lines': [
        {'description': '液压泵', 'uom_id': 3, 'qty': 10},
        {'description': '密封圈', 'uom_id': 3, 'qty': 5},
    ],
    'supplier_ids': [SUPPLIER_A, SUPPLIER_B],
}


def _context(ds, object_id, action, params=None, old_data=None, record_id=None):
    return SimpleNamespace(
        meta_object=SimpleNamespace(id=object_id),
        action=action,
        params=dict(params or {}),
        old_data=old_data,
        object_id=record_id,
        data_source=ds,
    )


def _create(ds):
    return create_negotiation(ds, PAYLOAD, user_id='tester', now=STAMP)


def test_generic_header_create_is_blocked(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_create.db')
    interceptor = SupplierNegotiationGuardInterceptor()
    context = _context(ds, 'supplier_negotiation', 'crud_create', {})

    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(context)

    assert exc.value.details[0]['rule'] == 'create_via_action'


def test_header_update_rejected_after_publish(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_published.db')
    created = _create(ds)
    publish(ds, created['negotiation_id'], user_id='tester', now=STAMP)
    row = ds.query('SELECT * FROM supplier_negotiations WHERE id = ?',
                   [created['negotiation_id']])[0]
    interceptor = SupplierNegotiationGuardInterceptor()
    context = _context(ds, 'supplier_negotiation', 'crud_update',
                       {'title': '改标题'}, old_data=dict(row),
                       record_id=created['negotiation_id'])

    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(context)

    assert exc.value.details[0]['rule'] == 'not_draft'


def test_draft_header_update_restores_protected_fields(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_protected.db')
    created = _create(ds)
    row = ds.query('SELECT * FROM supplier_negotiations WHERE id = ?',
                   [created['negotiation_id']])[0]
    interceptor = SupplierNegotiationGuardInterceptor()
    context = _context(
        ds, 'supplier_negotiation', 'crud_update',
        {'title': '新标题', 'status': 'published', 'revision_no': 9},
        old_data=dict(row), record_id=created['negotiation_id'])

    interceptor.before_action(context)

    assert context.params['title'] == '新标题'
    assert context.params['status'] == 'draft'
    assert context.params['revision_no'] == 1


def test_line_write_requires_draft_parent(tmp_path):
    _conn, ds = build_db(tmp_path, 'guard_line.db')
    created = _create(ds)
    interceptor = SupplierNegotiationGuardInterceptor()

    # draft：允许新增行
    draft_ctx = _context(ds, 'supplier_negotiation_line', 'crud_create',
                         {'negotiation_id': created['negotiation_id'],
                          'description': '新增行', 'uom_id': 3, 'qty': 1})
    interceptor.before_action(draft_ctx)

    # 发布后：拒绝新增行
    publish(ds, created['negotiation_id'], user_id='tester', now=STAMP)
    published_ctx = _context(ds, 'supplier_negotiation_line', 'crud_create',
                             {'negotiation_id': created['negotiation_id'],
                              'description': '迟到行', 'uom_id': 3, 'qty': 1})
    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(published_ctx)

    assert exc.value.details[0]['rule'] == 'parent_not_draft'
