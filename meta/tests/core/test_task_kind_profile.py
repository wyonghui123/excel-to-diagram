# -*- coding: utf-8 -*-
"""L0 任务类型配置测试（M2 FR-004 / FR-005）。

覆盖：来源类型解析、缺表/空参放行、未知/停用拒绝、空 allowed 放行、
非法来源拒绝、``project_task`` 需求类语义、``EXECUTION_KERNEL_V2`` 回滚。
"""
import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core import task_kind_profile as profile_mod
from meta.core.feature_flags import set_flag
from meta.core.task_kind_profile import (
    TaskKindProfileError,
    assert_doc_ref_allowed,
    is_demand_task_kind,
    parse_allowed_doc_ref_types,
)
from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield

_DDL = (
    'CREATE TABLE task_kind_profiles ('
    ' id INTEGER PRIMARY KEY, tenant_id INTEGER, kind TEXT,'
    ' is_enabled INTEGER, allowed_doc_ref_types TEXT,'
    ' is_warehouse_task_required INTEGER, transaction_profile TEXT)'
)


def _ds(rows=(), ddl=_DDL):
    tmpdir = tempfile.mkdtemp(prefix='task_kind_')
    conn = _AdapterCompatConnection(_tds.make_ds(Path(tmpdir), 'task_kind.db'))
    if ddl:
        conn.executescript(ddl)
    ds = MemDataSource(conn)
    for row in rows:
        ds.insert('task_kind_profiles', row)
    return ds


def _profile(kind='wms_putaway', allowed='receipt_line,delivery', enabled=1):
    return {'tenant_id': 1, 'kind': kind, 'is_enabled': enabled,
            'allowed_doc_ref_types': allowed,
            'is_warehouse_task_required': 0,
            'transaction_profile': 'none'}


def test_parse_supports_string_and_sequence():
    assert parse_allowed_doc_ref_types(
        {'allowed_doc_ref_types': 'a, b ,c'}) == {'a', 'b', 'c'}
    assert parse_allowed_doc_ref_types(
        {'allowed_doc_ref_types': ['a', ' ', 'b']}) == {'a', 'b'}
    assert parse_allowed_doc_ref_types(
        {'allowed_doc_ref_types': ('a',)}) == {'a'}
    assert parse_allowed_doc_ref_types(
        {'allowed_doc_ref_types': None}) == set()
    assert parse_allowed_doc_ref_types(None) == set()


def test_missing_table_is_permissive():
    ds = _ds(ddl=None)
    assert assert_doc_ref_allowed(ds, 'wms_putaway', 'sales_order') is True


def test_blank_arguments_pass():
    ds = _ds([_profile()])
    assert assert_doc_ref_allowed(ds, '', 'sales_order') is True
    assert assert_doc_ref_allowed(ds, 'wms_putaway', None) is True
    assert assert_doc_ref_allowed(ds, 'wms_putaway', '') is True


def test_unknown_kind_rejected():
    ds = _ds([_profile()])
    with pytest.raises(TaskKindProfileError) as exc:
        assert_doc_ref_allowed(ds, 'no_such_kind', 'receipt_line')
    assert exc.value.code == 'TASK_KIND_UNKNOWN'


def test_disabled_kind_rejected():
    ds = _ds([_profile(enabled=0)])
    with pytest.raises(TaskKindProfileError) as exc:
        assert_doc_ref_allowed(ds, 'wms_putaway', 'receipt_line')
    assert exc.value.code == 'TASK_KIND_DISABLED'


def test_empty_allowed_list_passes():
    ds = _ds([_profile(allowed='')])
    assert assert_doc_ref_allowed(ds, 'wms_putaway', 'sales_order') is True


def test_not_allowed_lists_sorted_allowed():
    ds = _ds([_profile()])
    with pytest.raises(TaskKindProfileError) as exc:
        assert_doc_ref_allowed(ds, 'wms_putaway', 'sales_order')
    assert exc.value.code == 'DOC_REF_TYPE_NOT_ALLOWED'
    assert exc.value.details['allowed'] == ['delivery', 'receipt_line']


def test_project_task_rejected_for_execution_kind():
    ds = _ds([_profile(allowed='project_task,receipt_line')])
    with pytest.raises(TaskKindProfileError) as exc:
        assert_doc_ref_allowed(ds, 'wms_putaway', 'project_task')
    assert exc.value.code == 'DOC_REF_TYPE_NOT_ALLOWED'
    assert exc.value.details['reason'] == 'project_task_requires_demand_kind'


def test_project_task_rejected_even_when_allowed_empty():
    ds = _ds([_profile(allowed='')])
    with pytest.raises(TaskKindProfileError):
        assert_doc_ref_allowed(ds, 'wms_putaway', 'project_task')


def test_project_task_allowed_for_demand_kind(monkeypatch):
    monkeypatch.setattr(profile_mod, 'DEMAND_TASK_KINDS',
                        frozenset({'demand_review'}))
    ds = _ds([_profile(kind='demand_review', allowed='project_task')])
    assert is_demand_task_kind('demand_review') is True
    assert assert_doc_ref_allowed(ds, 'demand_review', 'project_task') is True


def test_rollback_switch_bypasses_validation():
    ds = _ds([_profile()])
    set_flag('EXECUTION_KERNEL_V2', False)
    try:
        assert assert_doc_ref_allowed(ds, 'wms_putaway', 'sales_order') is True
    finally:
        set_flag('EXECUTION_KERNEL_V2', True)
