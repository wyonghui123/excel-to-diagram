# -*- coding: utf-8 -*-
"""跨实例悬空引用巡检与写前阻断（S7.C / AC-20）

依据: docs/specs/spec-tenant-model-2026-11-17/spec-cross-instance-collaboration-2026-11-21.md §12.20

锁定:
  1. ``find_dangling`` 只报「形如 uid 且本地无对应行」的 ``source_doc_no``；
  2. ``has_dangling`` 单行判定与巡检结论一致；
  3. ``CollabRefGuardInterceptor`` 在真实 ``delivery`` 声明
     ``doc_flow.require_resolved_refs`` 后，对 ``transitions[].action`` 生效并给出
     ``rule=dangling_ref`` 的 400 语义，其他动作不触发。
"""

import copy
import os
import tempfile

import pytest

from meta.core import collab_ref
from meta.core.collab_ref import find_dangling, has_dangling
from meta.core.exceptions import ValidationFailedError
from meta.core.interceptors.collab_ref_guard_interceptor import (
    CollabRefGuardInterceptor,
)
from meta.core.models import registry
from meta.core.sql_adapters import SQLiteAdapter
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.integration

INSTANCE = 'SZ01'
EXISTING_UID = 'SZ01-DELI-01J8ZQ7K3M4N5P6Q7R8S9T0V1W'
MISSING_UID = 'SZ01-DELI-01J8ZQ7K3M4N5P6Q7R8S9T0V1X'

_DDL = """
CREATE TABLE deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT,
    source_doc_no TEXT
)
"""


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv('INSTANCE_CODE', INSTANCE)
    # 类型码反查缓存跨用例复用，必须按需重置
    monkeypatch.setattr(collab_ref, '_type_table_cache', None)
    yield


@pytest.fixture
def adapter():
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    path = db_file.name
    db_file.close()
    ds = _tds.new_compat_conn()
    ds.connect(path=path)
    ds.execute(_DDL)
    ds.insert('deliveries', {'uid': EXISTING_UID, 'source_doc_no': None})
    ds.insert('deliveries', {'uid': None, 'source_doc_no': EXISTING_UID})
    ds.insert('deliveries', {'uid': None, 'source_doc_no': MISSING_UID})
    ds.insert('deliveries', {'uid': None, 'source_doc_no': 'PO-1001'})
    ds.commit()
    try:
        yield ds
    finally:
        ds.disconnect()
        try:
            os.unlink(path)
        except OSError:
            pass


def test_find_dangling_lists_only_unresolved_uids(adapter):
    rows = find_dangling(adapter, table='deliveries')

    assert [(row['id'], row['source_doc_no']) for row in rows] == [
        (3, MISSING_UID)
    ]


def test_has_dangling_matches_scan(adapter):
    assert has_dangling(adapter, 'deliveries', 2) is False
    assert has_dangling(adapter, 'deliveries', 3) is True
    assert has_dangling(adapter, 'deliveries', 4) is False, '非 uid 形态不算悬空'
    assert has_dangling(adapter, 'deliveries', 999) is False


class _Context:
    """拦截器只需的最小上下文（meta_object / action / object_id / data_source）。"""

    def __init__(self, meta_object, action, object_id, data_source):
        self.meta_object = meta_object
        self.action = action
        self.object_id = object_id
        self.data_source = data_source


@pytest.fixture
def delivery_with_guard():
    """取真实 delivery 元数据，仅覆盖 doc_flow 声明。"""
    if 'delivery' not in registry._objects:
        from meta.core.yaml_loader import (
            get_yaml_schema_dir,
            register_from_directory,
        )

        schema_dir = get_yaml_schema_dir()
        if schema_dir:
            register_from_directory(schema_dir)

    real = registry._objects['delivery']
    guarded = copy.copy(real)
    guarded.doc_flow = {'require_resolved_refs': True}
    registry._objects['delivery'] = guarded
    try:
        yield real, guarded
    finally:
        registry._objects['delivery'] = real


def test_delivery_transition_is_blocked_by_dangling_ref(
        adapter, delivery_with_guard):
    _real, guarded = delivery_with_guard
    action = guarded.transitions[0].action
    interceptor = CollabRefGuardInterceptor()
    context = _Context(guarded, action, 3, adapter)

    assert interceptor.should_execute(context) is True
    with pytest.raises(ValidationFailedError) as exc:
        interceptor.before_action(context)
    assert any(detail.get('rule') == 'dangling_ref'
               for detail in exc.value.details)


def test_delivery_other_action_is_not_blocked(adapter, delivery_with_guard):
    _real, guarded = delivery_with_guard
    interceptor = CollabRefGuardInterceptor()

    assert interceptor.should_execute(
        _Context(guarded, 'crud_update', 3, adapter)) is False


def test_undeclared_delivery_is_not_blocked(adapter, delivery_with_guard):
    real, _guarded = delivery_with_guard
    assert CollabRefGuardInterceptor().should_execute(
        _Context(real, real.transitions[0].action, 3, adapter)) is False
