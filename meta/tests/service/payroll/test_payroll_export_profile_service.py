# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 服务测试在内存库建表（复用迁移 DDL）并手写方案行。
"""[B1-T5] 薪资导出方案服务：列映射校验（白名单 = DTO 键集合）/ 渲染舍入 / 方案读取门禁。

依据: docs/specs/spec-hcm-payroll-b1-2026-12-12.md §2.5 / §3
  · 白名单由报文 DTO 键集合派生，新增字段不许手写清单
  · 必含 employee_no + item_code + quantity|amount
  · 数量 / 金额按方案小数位 ROUND_HALF_UP 舍入，只在渲染层生效
"""

import json
import sqlite3

import pytest

from meta.migrations import v539__hcm_payroll_export_profile as v539
from meta.services import payroll_export_profile_service as svc
from meta.services.attendance_payroll_export_service import LINE_DTO_KEYS
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))

PAYLOAD = {
    'header': {'batch_id': 7, 'version': 1, 'currency': 'CNY'},
    'lines': [
        {'employee_id': 9001, 'employee_no': 'E9001', 'employee_name': '张三',
         'item_code': 'ATT_WORK_MINUTES', 'quantity': 480.0, 'unit': 'MINUTE',
         'amount': 1234.565, 'source_type': 'PERIOD_SUMMARY', 'source_id': 7},
        {'employee_id': 9002, 'employee_no': 'E9002', 'employee_name': '李四',
         'item_code': 'LATE_DEDUCTION', 'quantity': None, 'unit': 'AMOUNT',
         'amount': 20.0, 'source_type': 'MANUAL', 'source_id': None},
    ],
}


@pytest.fixture
def conn():
    connection = _p2_mem_conn()
    connection.row_factory = sqlite3.Row
    connection.execute(v539.TABLE_SQL)
    for sql in v539.INDEX_SQLS:
        connection.execute(sql)
    try:
        yield connection
    finally:
        connection.close()


def _mapping(*pairs):
    return json.dumps([{'target_column': t, 'source_field': s} for t, s in pairs],
                      ensure_ascii=False)


def _add_profile(conn, mapping, *, tenant_id=1, status='active', q=4, a=2):
    cur = conn.execute(
        'INSERT INTO payroll_export_profiles (code, name, target_system, file_format, '
        'column_mapping_json, quantity_decimal_places, amount_decimal_places, status, '
        'tenant_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ('TEST_%s' % tenant_id, '测试方案', 'GENERIC_CSV', 'CSV', mapping, q, a,
         status, tenant_id))
    return cur.lastrowid


# ----------------------------------------------------------------------
# 白名单同源
# ----------------------------------------------------------------------
def test_白名单与报文键集合同源():
    assert svc.allowed_source_fields() == frozenset(LINE_DTO_KEYS)


# ----------------------------------------------------------------------
# validate_mapping
# ----------------------------------------------------------------------
def test_合法映射通过():
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('Amount', 'amount'))
    entries = svc.validate_mapping(mapping)
    assert [e['target_column'] for e in entries] == ['EmployeeNo', 'ItemCode', 'Amount']


def test_未知源字段被拒():
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('X', 'tax_amount'))
    with pytest.raises(ValueError, match=svc.CODE_FIELD_UNKNOWN):
        svc.validate_mapping(mapping)


def test_缺必含字段被拒():
    with pytest.raises(ValueError, match=svc.CODE_FIELD_REQUIRED):
        svc.validate_mapping(_mapping(('ItemCode', 'item_code'), ('Amount', 'amount')))
    with pytest.raises(ValueError, match=svc.CODE_FIELD_REQUIRED):
        svc.validate_mapping(_mapping(('EmployeeNo', 'employee_no'),
                                      ('ItemCode', 'item_code')))


def test_结构与重复目标列被拒():
    with pytest.raises(ValueError, match=svc.CODE_MAPPING_INVALID):
        svc.validate_mapping('')
    with pytest.raises(ValueError, match=svc.CODE_MAPPING_INVALID):
        svc.validate_mapping('{not json')
    with pytest.raises(ValueError, match=svc.CODE_MAPPING_INVALID):
        svc.validate_mapping(json.dumps({'columns': []}))
    duplicated = _mapping(('EmployeeNo', 'employee_no'), ('EmployeeNo', 'item_code'),
                          ('Amount', 'amount'))
    with pytest.raises(ValueError, match=svc.CODE_MAPPING_INVALID):
        svc.validate_mapping(duplicated)


def test_接受dict与list两种形态():
    entries = [{'target_column': 'EmployeeNo', 'source_field': 'employee_no'},
               {'target_column': 'ItemCode', 'source_field': 'item_code'},
               {'target_column': 'Qty', 'source_field': 'quantity'}]
    assert svc.validate_mapping(entries) == entries
    assert svc.validate_mapping({'columns': entries}) == entries


# ----------------------------------------------------------------------
# render_payload
# ----------------------------------------------------------------------
def test_渲染按方案舍入并保留表头():
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('Qty', 'quantity'), ('Amount', 'amount'))
    profile = {'_mapping': svc.validate_mapping(mapping),
               'quantity_decimal_places': 2, 'amount_decimal_places': 2}
    rendered = svc.render_payload(PAYLOAD, profile)

    assert rendered['header'] == PAYLOAD['header']
    assert rendered['lines'][0] == {
        'EmployeeNo': 'E9001', 'ItemCode': 'ATT_WORK_MINUTES',
        'Qty': 480.0, 'Amount': 1234.57,  # 1234.565 → ROUND_HALF_UP
    }
    assert rendered['lines'][1]['Qty'] is None
    assert rendered['lines'][1]['Amount'] == 20.0


def test_数量四位与缺省字段为空():
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('Qty', 'quantity'), ('Missing', 'source_id'))
    profile = {'_mapping': svc.validate_mapping(mapping),
               'quantity_decimal_places': 4, 'amount_decimal_places': 2}
    rendered = svc.render_payload(PAYLOAD, profile)
    assert rendered['lines'][0]['Qty'] == 480.0
    assert rendered['lines'][0]['Missing'] == 7
    assert rendered['lines'][1]['Missing'] is None


def test_渲染不改变原始报文():
    profile = {'_mapping': svc.validate_mapping(
        _mapping(('Amount', 'amount'), ('EmployeeNo', 'employee_no'),
                 ('ItemCode', 'item_code'))),
        'quantity_decimal_places': 0, 'amount_decimal_places': 0}
    svc.render_payload(PAYLOAD, profile)
    assert PAYLOAD['lines'][0]['amount'] == 1234.565


# ----------------------------------------------------------------------
# load_profile / get_profile
# ----------------------------------------------------------------------
def test_读取启用方案并校验映射(conn):
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('Amount', 'amount'))
    profile_id = _add_profile(conn, mapping)
    profile = svc.load_profile(conn, 1, profile_id)
    assert profile['code'] == 'TEST_1'
    assert profile['_mapping'][0]['target_column'] == 'EmployeeNo'


def test_停用或不存在方案被拒(conn):
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('Amount', 'amount'))
    inactive_id = _add_profile(conn, mapping, status='inactive')
    with pytest.raises(ValueError, match='PAYROLL_EXPORT_PROFILE_NOT_FOUND'):
        svc.load_profile(conn, 1, inactive_id)
    with pytest.raises(ValueError, match='PAYROLL_EXPORT_PROFILE_NOT_FOUND'):
        svc.load_profile(conn, 1, 9999)


def test_方案读取租户隔离(conn):
    mapping = _mapping(('EmployeeNo', 'employee_no'), ('ItemCode', 'item_code'),
                       ('Amount', 'amount'))
    other = _add_profile(conn, mapping, tenant_id=2)
    assert svc.get_profile(conn, 1, other) is None

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
