"""作业层任务看板（task-board）只读聚合视图测试。

覆盖:
- 管理员全量返回移动类任务 + 物理事实快照 + 显示字段
- task_kind / status 筛选
- 边界：task_kind 为空的任务不进看板
- 非管理员行级可见性收敛（executor_assignee / created_by / 候选）
"""
import os
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.api.task_board_api import task_board_list
from meta.tests.inventory_test_doubles import ORG_ID
from meta.tests.shared.schema_subset import create_tables
from meta.tests.shared.work_execution_fixtures import (
    TASK_ID, build_work_execution_db, add_plain_task,
)


@pytest.fixture()
def db():
    conn = build_work_execution_db(planned=10.0)
    # task-board 联查需要 waves / task_groups / handling_units（可为空表）
    create_tables(conn, ['waves', 'task_groups', 'handling_units'])
    conn.commit()
    yield conn


def _admin():
    return {'user_id': 'u-admin', 'permissions': ['*']}


def _user(uid='u-1'):
    return {'user_id': uid, 'permissions': []}


class TestTaskBoard:
    def test_管理员全量返回移动类任务与物理事实快照(self, db):
        payload, code = task_board_list(user=_admin(), data_source=db)
        assert code == 200
        assert payload['success'] is True
        items = payload['data']['items']
        assert payload['data']['total'] == 1
        row = items[0]
        assert row['task_id'] == TASK_ID
        assert row['task_kind'] == 'wms_pick'
        # 物理事实快照（W-06 计划值，不参与对账）
        assert row['qty_planned'] == 10.0
        assert row['from_location_code'] is not None
        assert row['to_location_code'] == 'LOC9'
        assert row['item_code'] is not None
        assert row['stock_status'] == 'unrestricted'

    def test_task_kind筛选命中与未命中(self, db):
        hit, _ = task_board_list(user=_admin(), data_source=db, task_kind='wms_pick')
        assert hit['data']['total'] == 1
        miss, _ = task_board_list(user=_admin(), data_source=db, task_kind='wms_count')
        assert miss['data']['total'] == 0

    def test_status筛选(self, db):
        hit, _ = task_board_list(user=_admin(), data_source=db, status='ready')
        assert hit['data']['total'] == 1
        miss, _ = task_board_list(user=_admin(), data_source=db, status='done')
        assert miss['data']['total'] == 0

    def test_边界_task_kind为空不进看板(self, db):
        add_plain_task(db)
        payload, _ = task_board_list(user=_admin(), data_source=db)
        # 只有原 wms_pick 一条；plain task（task_kind 空）被排除
        assert payload['data']['total'] == 1
        assert all(i['task_kind'] for i in payload['data']['items'])

    def test_非管理员按行级可见性收敛(self, db):
        # build_work_execution_db 的任务无 assignee / created_by / 候选，
        # 非执行人 u-1 应不可见（fail-closed）
        payload, _ = task_board_list(user=_user('u-1'), data_source=db)
        assert payload['data']['total'] == 0

    def test_非管理员执行人可见(self, db):
        db.execute('UPDATE tasks SET executor_assignee = ? WHERE id = ?',
                   ['u-1', TASK_ID])
        db.commit()
        payload, _ = task_board_list(user=_user('u-1'), data_source=db)
        assert payload['data']['total'] == 1
        assert payload['data']['items'][0]['task_id'] == TASK_ID
