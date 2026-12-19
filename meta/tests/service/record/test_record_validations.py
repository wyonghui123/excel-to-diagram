# -*- coding: utf-8 -*-
# ALLOW_RAW_SQL: 用例在临时库手写最小表构造 exists_in 目标行（审批策略 / 租户隔离表）。
"""[DP-05 2026-11-22] 声明式字段校验测试。"""
import os
from types import SimpleNamespace

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from meta.core.record_validations import validate_record


def _obj(*rules):
    return SimpleNamespace(validations=list(rules))


def test_no_declaration_returns_empty():
    assert validate_record(SimpleNamespace(validations=[]), {}) == []


def test_required_on_create():
    obj = _obj({'field': 'period_end', 'rule': 'required'})
    assert len(validate_record(obj, {'period_end': ''})) == 1
    assert validate_record(obj, {'period_end': '2026-11-01'}) == []


def test_required_skips_absent_field_on_update():
    obj = _obj({'field': 'period_end', 'rule': 'required'})
    assert validate_record(obj, {'note': 'x'}, mode='update') == []
    assert len(validate_record(obj, {'period_end': ''}, mode='update')) == 1


def test_required_if():
    obj = _obj({'field': 'reason', 'rule': 'required_if',
                'other_field': 'status', 'value': 'cancelled'})
    assert len(validate_record(obj, {'status': 'cancelled'})) == 1
    assert validate_record(obj, {'status': 'draft'}) == []


def test_min_max_with_other_field():
    obj = _obj(
        {'field': 'end_date', 'rule': 'min', 'other_field': 'start_date'},
        {'field': 'qty', 'rule': 'min', 'value': 0},
        {'field': 'qty', 'rule': 'max', 'value': 100},
    )
    assert len(validate_record(obj, {'end_date': '2026-01-01',
                                     'start_date': '2026-02-01'})) == 1
    assert len(validate_record(obj, {'qty': -1})) == 1
    assert len(validate_record(obj, {'qty': 101})) == 1
    assert validate_record(obj, {'qty': 50}) == []


def test_length_regex_in():
    obj = _obj(
        {'field': 'memo', 'rule': 'max_length', 'value': 3},
        {'field': 'code', 'rule': 'regex', 'value': r'^[A-Z]{2}-\d+$'},
        {'field': 'status', 'rule': 'in', 'values': ['draft', 'active']},
    )
    errors = validate_record(obj, {'memo': 'abcd', 'code': 'x1', 'status': 'bad'})
    assert len(errors) == 3
    assert validate_record(obj, {'memo': 'abc', 'code': 'AB-1', 'status': 'draft'}) == []


def test_unknown_rule_is_skipped():
    obj = _obj({'field': 'x', 'rule': 'unknown'})
    assert validate_record(obj, {'x': 1}) == []


# ---------------------------------------------------------------------------
# T02 exists_in（声明式存在性校验 + 租户隔离 + 缺失数据源 fail-closed）
# ---------------------------------------------------------------------------

def _exists_obj(**extra):
    rule = {
        'field': 'approval_policy_id', 'rule': 'exists_in',
        'table': 'approval_policies', 'value_column': 'id',
        'tenant_scoped': True, 'message': '审批策略不存在或不属于当前租户',
    }
    rule.update(extra)
    return _obj(rule)


def _exists_ds(tmp_path):
    from meta.tests import test_db_support as _tds
    ds = _tds.make_ds(tmp_path, 'exists.db')
    ds.execute(
        'CREATE TABLE approval_policies ('
        'id INTEGER PRIMARY KEY, code VARCHAR(50), status VARCHAR(16))')
    ds.execute(
        "INSERT INTO approval_policies (id, code, status) "
        "VALUES (5, 'AP-5', 'active'), (6, 'AP-6', 'inactive')")
    ds.execute(
        'CREATE TABLE tenant_scoped_rows ('
        'id INTEGER PRIMARY KEY, tenant_id INTEGER)')
    ds.execute(
        'INSERT INTO tenant_scoped_rows (id, tenant_id) VALUES (7, 2)')
    return ds


def test_exists_in_positive_and_filters(tmp_path):
    from meta.core.tenant_context import tenant_scope
    ds = _exists_ds(tmp_path)
    obj = _exists_obj(filters={'status': 'active'})
    with tenant_scope(1):
        assert validate_record(obj, {'approval_policy_id': 5}, data_source=ds) == []
        errors = validate_record(obj, {'approval_policy_id': 6}, data_source=ds)
    assert errors == ['审批策略不存在或不属于当前租户']


def test_exists_in_missing_value(tmp_path):
    from meta.core.tenant_context import tenant_scope
    ds = _exists_ds(tmp_path)
    obj = _exists_obj()
    with tenant_scope(1):
        errors = validate_record(obj, {'approval_policy_id': 999}, data_source=ds)
    assert errors == ['审批策略不存在或不属于当前租户']


def test_exists_in_cross_tenant_rejected(tmp_path):
    from meta.core.tenant_context import tenant_scope
    ds = _exists_ds(tmp_path)
    obj = _obj({
        'field': 'row_id', 'rule': 'exists_in',
        'table': 'tenant_scoped_rows', 'value_column': 'id',
        'tenant_scoped': True, 'message': '记录不存在',
    })
    with tenant_scope(1):
        assert validate_record(obj, {'row_id': 7}, data_source=ds) == ['记录不存在']
    with tenant_scope(2):
        assert validate_record(obj, {'row_id': 7}, data_source=ds) == []


def test_exists_in_without_data_source_fails_closed():
    obj = _exists_obj()
    errors = validate_record(obj, {'approval_policy_id': 5})
    assert errors == ['审批策略不存在或不属于当前租户']


def test_exists_in_skips_empty_and_absent_on_update(tmp_path):
    ds = _exists_ds(tmp_path)
    obj = _exists_obj()
    assert validate_record(obj, {'approval_policy_id': None}, data_source=ds) == []
    assert validate_record(obj, {'other': 1}, mode='update', data_source=ds) == []
