# -*- coding: utf-8 -*-
"""B2 派工包服务测试（§6.2 / EX-09 / EX-24 / S1 / AC-08）。

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_task_group_service.py
"""
import pytest

from meta.services.task_group_service import TaskGroupError, TaskGroupService
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.shared.work_execution_fixtures import (
    GROUP_ID, OTHER_ORG_WORK_AREA_ID, WORK_AREA_ID, add_group_task,
    add_progress_views, build_task_group_db)


def _setup(status='draft', group_type='pick_batch'):
    conn = build_task_group_db(status=status, group_type=group_type)
    return conn, TaskGroupService(MemDS(conn))


def test_release_sets_status_and_released_at():
    """1. draft → released，并写 released_at。"""
    conn, service = _setup()
    group = service.release(GROUP_ID, 'tester')
    assert group['status'] == 'released'
    assert group['released_at']


def test_release_from_released_rejected():
    """2. 已发布不能重复发布。"""
    conn, service = _setup(status='released')
    with pytest.raises(TaskGroupError) as error:
        service.release(GROUP_ID)
    assert error.value.code == 'TASK_GROUP_STATUS_INVALID'


def test_assign_does_not_copy_executor_to_tasks():
    """3. W-09：组执行人是默认值，创建/派工时都不复制到任务。"""
    conn, service = _setup()
    add_group_task(conn, 't-a', status='ready')
    service.release(GROUP_ID)
    group = service.assign(GROUP_ID, {
        'executor_type': 'user', 'executor_assignee': '张三'})
    assert group['status'] == 'assigned'
    assert group['executor_assignee'] == '张三'
    task_assignee = conn.execute(
        "SELECT executor_assignee FROM tasks WHERE id = 't-a'").fetchone()[0]
    assert task_assignee is None


def test_resolve_executor_prefers_task():
    """4. EX-09：任务执行人覆盖组执行人。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    service.assign(GROUP_ID, {'executor_assignee': '张三'})
    resolved = service.resolve_executor(GROUP_ID, {'executor_assignee': '李四'})
    assert resolved == {'executor_type': None, 'executor_assignee': '李四',
                        'source': 'task'}


def test_resolve_executor_falls_back_to_group():
    """5. 任务执行人为空时读组默认值。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    service.assign(GROUP_ID, {'executor_type': 'team',
                              'executor_assignee': '拣货组'})
    resolved = service.resolve_executor(GROUP_ID, {'executor_assignee': None})
    assert resolved == {'executor_type': 'team', 'executor_assignee': '拣货组',
                        'source': 'group'}


def test_start_requires_assigned():
    """6. 仅 assigned 可 start。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    with pytest.raises(TaskGroupError):
        service.start(GROUP_ID)
    service.assign(GROUP_ID, {'executor_assignee': '张三'})
    assert service.start(GROUP_ID)['status'] == 'in_progress'


def test_close_does_not_complete_tasks():
    """7. close 只关闭派工，任务状态与进度读时聚合不变（AC-08）。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    service.assign(GROUP_ID, {'executor_assignee': '张三'})
    service.start(GROUP_ID)
    add_group_task(conn, 't-done', status='done')
    add_group_task(conn, 't-ready', status='ready')
    add_progress_views(conn)

    group = service.close(GROUP_ID)
    assert group['status'] == 'closed'
    assert group['closed_at']
    statuses = dict(conn.execute(
        'SELECT id, status FROM tasks').fetchall())
    assert statuses == {'t-done': 'done', 't-ready': 'ready'}
    progress = service.progress(GROUP_ID)
    assert progress['task_total'] == 2
    assert progress['task_done'] == 1
    assert progress['task_open'] == 1
    assert progress['progress_pct'] == pytest.approx(50.0)


def test_cancel_from_in_progress():
    """8. 执行中可取消。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    service.assign(GROUP_ID, {'executor_assignee': '张三'})
    service.start(GROUP_ID)
    assert service.cancel(GROUP_ID)['status'] == 'cancelled'


def test_cancel_from_closed_rejected():
    """9. 终态不可取消。"""
    conn, service = _setup(status='closed')
    with pytest.raises(TaskGroupError) as error:
        service.cancel(GROUP_ID)
    assert error.value.code == 'TASK_GROUP_STATUS_INVALID'


def test_assign_work_area_cross_org_rejected():
    """10. EX-24：作业区必须属于组组织。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    with pytest.raises(TaskGroupError) as error:
        service.assign(GROUP_ID, {'work_area_id': OTHER_ORG_WORK_AREA_ID})
    assert error.value.code == 'TASK_GROUP_WORK_AREA_CROSS_ORG'


def test_assign_work_area_same_org_accepted():
    """11. 同组织作业区可作为派工队列。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    group = service.assign(GROUP_ID, {'work_area_id': WORK_AREA_ID})
    assert group['work_area_id'] == WORK_AREA_ID


def test_transport_group_rejects_executor_resource():
    """12. S1：transport_trip 组不写车辆/司机资源。"""
    conn, service = _setup(group_type='transport_trip')
    service.release(GROUP_ID)
    with pytest.raises(TaskGroupError) as error:
        service.assign(GROUP_ID, {'executor_resource_id': 501})
    assert error.value.code == 'TASK_GROUP_RESOURCE_NOT_ALLOWED'


def test_non_transport_group_accepts_executor_resource():
    """13. 非运输批次可写 executor_resource_id。"""
    conn, service = _setup(group_type='load_batch')
    service.release(GROUP_ID)
    group = service.assign(GROUP_ID, {'executor_resource_id': 501})
    assert group['executor_resource_id'] == 501


def test_assign_invalid_executor_type_rejected():
    """14. 执行人类型受控枚举。"""
    conn, service = _setup()
    service.release(GROUP_ID)
    with pytest.raises(TaskGroupError) as error:
        service.assign(GROUP_ID, {'executor_type': 'robot'})
    assert error.value.code == 'TASK_GROUP_EXECUTOR_TYPE_INVALID'


def test_progress_falls_back_without_view():
    """15. 无视图时直接聚合（旧库兼容）。"""
    conn, service = _setup()
    add_group_task(conn, 't-1', status='done')
    add_group_task(conn, 't-2', status='in_progress')
    add_group_task(conn, 't-3', status='failed')
    progress = service.progress(GROUP_ID)
    assert (progress['task_total'], progress['task_done'],
            progress['task_open'], progress['task_failed']) == (3, 1, 1, 1)

# --- P2 PG 兼容（批 61）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
