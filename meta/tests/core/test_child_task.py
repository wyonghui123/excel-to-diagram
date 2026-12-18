# -*- coding: utf-8 -*-
"""CAP-35 子任务派生幂等测试（U-H4）。

覆盖：`latest` 取最新（含终态）/ `non_terminal` 只复用未到终态 /
`state_filter` 为空 = 任意状态 / `line_key` JSON 集合相交 /
factory 缺失时只复用 / 重放不新增 / 非法参数 / 不提交事务。
"""

import tempfile
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

from meta.core.child_task import ensure_task
from meta.core.task_kind_profile import TaskKindProfileError
from meta.core.tenant_context import tenant_scope
from meta.tests import test_db_support as _tds
from meta.tests.shared.mocks import MemDataSource
from meta.tests.test_db_support import _AdapterCompatConnection


@pytest.fixture(autouse=True)
def _tenant_ctx():
    with tenant_scope(1):
        yield

_DDL = (
    'CREATE TABLE tasks ('
    ' id TEXT PRIMARY KEY, title TEXT, type TEXT, status TEXT,'
    ' doc_ref TEXT, doc_ref_type TEXT, doc_ref_id TEXT,'
    ' line_refs TEXT, created_at TEXT, updated_at TEXT)'
)

_KEY = {'type': 'approval', 'doc_ref_type': 'work_order', 'doc_ref_id': '1'}


def _ds():
    tmpdir = tempfile.mkdtemp(prefix='child_task_')
    conn = _AdapterCompatConnection(_tds.make_ds(Path(tmpdir), 'child_task.db'))
    conn.executescript(_DDL)
    return MemDataSource(conn)


def _seed(ds, task_id, *, status='waiting_approval',
          created_at='2026-12-01 10:00:00', **extra):
    row = {'id': task_id, 'status': status, 'type': 'approval',
           'doc_ref_type': 'work_order', 'doc_ref_id': '1',
           'created_at': created_at}
    row.update(extra)
    ds.insert('tasks', row)


def _count(ds):
    return ds.query('SELECT COUNT(*) AS n FROM tasks')[0]['n']


def _factory(title='新建'):
    return lambda: {'title': title, 'type': 'approval', 'status': 'pending',
                    'created_at': '2026-12-01 12:00:00'}


def test_latest_取任意状态最新():
    ds = _ds()
    _seed(ds, 'old-done', status='done', created_at='2026-12-01 09:00:00')
    _seed(ds, 'new-open', status='waiting_approval')

    task_id, created = ensure_task(ds, key=_KEY, factory=_factory(),
                                   state_filter=(), reuse='latest')

    assert (task_id, created) == ('new-open', False)
    assert _count(ds) == 2


def test_latest_全部终态仍复用最新():
    """审批重提口径：state_filter 为空时已终态任务同样复用（不新建）。"""
    ds = _ds()
    _seed(ds, 'rejected', status='failed', created_at='2026-12-01 09:00:00')
    _seed(ds, 'approved', status='done')

    task_id, created = ensure_task(ds, key=_KEY, factory=_factory(),
                                   state_filter=(), reuse='latest')

    assert (task_id, created) == ('approved', False)


def test_latest_命中允许状态时新建():
    ds = _ds()
    _seed(ds, 'approved', status='done')

    task_id, created = ensure_task(ds, key=_KEY, factory=_factory(),
                                   reuse='latest')

    assert created is True
    assert task_id not in ('approved', '')
    assert _count(ds) == 2


def test_non_terminal_跳过终态取未终态():
    ds = _ds()
    _seed(ds, 'older-open', status='pending', created_at='2026-12-01 09:00:00')
    _seed(ds, 'newer-done', status='done')

    task_id, created = ensure_task(ds, key=_KEY, factory=_factory(),
                                   reuse='non_terminal')

    assert (task_id, created) == ('older-open', False)


@pytest.mark.parametrize('status', ['done', 'cancelled', 'failed', 'skipped', 'dead'])
def test_non_terminal_五态均视为终态(status):
    ds = _ds()
    _seed(ds, 'terminal', status=status)

    task_id, created = ensure_task(ds, key=_KEY, factory=_factory(),
                                   reuse='non_terminal')

    assert created is True
    assert task_id != 'terminal'


def test_non_terminal_未命中时新建并补_id():
    ds = _ds()

    task_id, created = ensure_task(ds, key=_KEY, factory=_factory('整改任务'),
                                   reuse='non_terminal')

    assert created is True
    assert len(task_id) == 32
    row = ds.query('SELECT * FROM tasks WHERE id = ?', [task_id])[0]
    assert row['title'] == '整改任务'
    assert row['status'] == 'pending'


def test_line_key_按_JSON_集合相交匹配():
    ds = _ds()
    _seed(ds, 'task-31', doc_ref='work_order:21', line_refs='["31"]')
    _seed(ds, 'task-32', doc_ref='work_order:21', line_refs='["32"]',
          created_at='2026-12-01 11:00:00')

    hit, _ = ensure_task(
        ds,
        key={'doc_ref': 'work_order:21', 'line_refs': [31]},
        factory=_factory(), state_filter=(), reuse='latest',
        line_key='line_refs')
    other, _ = ensure_task(
        ds,
        key={'doc_ref': 'work_order:21', 'line_refs': [32]},
        factory=_factory(), state_filter=(), reuse='latest',
        line_key='line_refs')

    assert (hit, other) == ('task-31', 'task-32')
    assert _count(ds) == 2


def test_重放不新增且_factory_只调用一次():
    ds = _ds()
    calls = []

    def factory():
        calls.append(1)
        return {'title': '只建一次', 'status': 'pending'}

    first, created_first = ensure_task(ds, key=_KEY, factory=factory,
                                       reuse='non_terminal')
    second, created_second = ensure_task(ds, key=_KEY, factory=factory,
                                         reuse='non_terminal')

    assert created_first is True and created_second is False
    assert (first, second) == (first, first)
    assert len(calls) == 1
    assert _count(ds) == 1


def test_factory_为空时只复用不新建():
    ds = _ds()

    task_id, created = ensure_task(ds, key=_KEY, factory=None,
                                   state_filter=(), reuse='latest')

    assert (task_id, created) == ('', False)
    assert _count(ds) == 0


def test_非法参数被拒():
    ds = _ds()
    with pytest.raises(ValueError):
        ensure_task(ds, key=_KEY, factory=_factory(), reuse='nearest')
    with pytest.raises(ValueError):
        ensure_task(ds, key={}, factory=_factory())
    with pytest.raises(ValueError):
        ensure_task(ds, key=_KEY, factory=_factory(), line_key='line_refs')


def test_不提交事务():
    ds = _ds()
    ds.conn.begin_transaction()
    try:
        ensure_task(ds, key=_KEY, factory=_factory(), reuse='non_terminal')
        assert ds.in_transaction is True
    finally:
        ds.conn.commit()
    assert _count(ds) == 1


# ----------------------------------------------------------------------
# FR-004：可选 task_kind 在插入前校验 doc_ref_type
# ----------------------------------------------------------------------
_PROFILE_DDL = (
    'CREATE TABLE task_kind_profiles ('
    ' id INTEGER PRIMARY KEY, tenant_id INTEGER, kind TEXT,'
    ' is_enabled INTEGER, allowed_doc_ref_types TEXT,'
    ' is_warehouse_task_required INTEGER, transaction_profile TEXT)'
)


def _ds_with_profile():
    tmpdir = tempfile.mkdtemp(prefix='child_task_profile_')
    conn = _AdapterCompatConnection(_tds.make_ds(Path(tmpdir), 'child_task_profile.db'))
    conn.executescript(_DDL + ';\n' + _PROFILE_DDL)
    ds = MemDataSource(conn)
    ds.insert('task_kind_profiles', {
        'tenant_id': 1, 'kind': 'wms_putaway', 'is_enabled': 1,
        'allowed_doc_ref_types': 'receipt_line',
        'is_warehouse_task_required': 0, 'transaction_profile': 'none'})
    return ds


def _doc_ref_factory(ref_type):
    return lambda: {'title': '来源校验', 'type': 'story', 'status': 'pending',
                    'doc_ref_type': ref_type,
                    'created_at': '2026-12-03 12:00:00'}


def test_task_kind_校验拦截非法来源():
    ds = _ds_with_profile()
    key = {'type': 'story', 'doc_ref_type': 'sales_order', 'doc_ref_id': '9'}
    with pytest.raises(TaskKindProfileError) as exc:
        ensure_task(ds, key=key, factory=_doc_ref_factory('sales_order'),
                    task_kind='wms_putaway')
    assert exc.value.code == 'DOC_REF_TYPE_NOT_ALLOWED'
    assert _count(ds) == 0


def test_不传_task_kind_保持存量行为():
    ds = _ds_with_profile()
    key = {'type': 'story', 'doc_ref_type': 'sales_order', 'doc_ref_id': '9'}
    task_id, created = ensure_task(ds, key=key,
                                   factory=_doc_ref_factory('sales_order'))
    assert created is True and task_id
    assert _count(ds) == 1