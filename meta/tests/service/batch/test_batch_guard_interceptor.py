# -*- coding: utf-8 -*-
"""批次守卫拦截器回写测试（spec-batch-domain FR-07 / T11）。

只验证拦截器契约：`validate_batch` 的归一化结果回写 context.params，
以及校验失败仍转 ValidationFailedError。
"""

import types

import os
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.exceptions import ValidationFailedError
from meta.services.batch_guard_interceptor import BatchGuardInterceptor
from meta.tests.shared.mocks import MemDataSource

DDL = """
CREATE TABLE items (id INTEGER PRIMARY KEY, code TEXT, base_uom INTEGER,
                   item_group_id INTEGER);
CREATE TABLE uoms (id INTEGER PRIMARY KEY, code TEXT, uom_group_id INTEGER);
CREATE TABLE orgs (id INTEGER PRIMARY KEY, code TEXT);
"""


def _db():
    conn = _p2_mem_conn()
    conn.executescript(DDL)
    conn.execute("INSERT INTO items (id, code, base_uom) VALUES (11, 'FG', 3)")
    conn.execute("INSERT INTO uoms (id, code, uom_group_id) VALUES (3, 'EA', 1)")
    conn.execute("INSERT INTO orgs (id, code) VALUES (1, 'ORG1')")
    conn.commit()
    return conn


def _context(conn, params, action='crud_create', old=None):
    return types.SimpleNamespace(
        meta_object=types.SimpleNamespace(id='batch'),
        action=action,
        params=params,
        old_data=old,
        data_source=MemDataSource(conn),
    )


def test_before_action_writes_back_normalized_defaults():
    """创建请求缺省 status/quality_status/source，回写后与落库口径一致。"""
    conn = _db()
    params = {'batch_no': 'B001', 'item_id': 11, 'org_id': 1,
              'qty': 5, 'qty_uom_id': 3}
    context = _context(conn, params)
    interceptor = BatchGuardInterceptor()

    assert interceptor.should_execute(context)
    interceptor.before_action(context)

    assert context.params['status'] == 'planned'
    assert context.params['quality_status'] == 'unrestricted'
    assert context.params['source'] == 'manual'
    assert float(context.params['qty']) == 5.0
    assert int(context.params['qty_uom_id']) == 3


def test_before_action_keeps_explicit_values():
    conn = _db()
    params = {'batch_no': 'B002', 'item_id': 11, 'org_id': 1,
              'qty': 2, 'qty_uom_id': 3,
              'status': 'in_process', 'quality_status': 'inspection',
              'source': 'purchase', 'expiry_date': '2027-01-01'}
    context = _context(conn, params)

    BatchGuardInterceptor().before_action(context)

    assert context.params['status'] == 'in_process'
    assert context.params['quality_status'] == 'inspection'
    assert context.params['source'] == 'purchase'
    assert context.params['expiry_date'] == '2027-01-01'


def test_before_action_rejects_invalid_enum():
    conn = _db()
    context = _context(conn, {'batch_no': 'B003', 'item_id': 11, 'org_id': 1,
                              'qty': 1, 'qty_uom_id': 3,
                              'status': 'unknown'})

    with pytest.raises(ValidationFailedError):
        BatchGuardInterceptor().before_action(context)