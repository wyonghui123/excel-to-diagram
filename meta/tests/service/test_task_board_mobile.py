# -*- coding: utf-8 -*-
"""P3-B2：task-board 的 RF 扩展（scope / sort / 已确认量批量回填）。

口径对照（v387 起，与 `claim_task` / 异常状态机一致）：
  pool = status='ready' AND assign_policy='claim' AND is_candidate(actor)
  mine = (status IN ('claimed','in_progress')
          OR (status='ready' AND assign_policy='direct')) AND executor_assignee=actor
  exceptions = 存在未处置异常（status IN ('open','pending_review','escalated')），
               与 tasks.status 解耦

测试入口（唯一）::

    python d:\\filework\\test.py --file meta/tests/service/test_task_board_mobile.py
"""
import pytest

from meta.api.task_board_api import task_board_list
from meta.tests.inventory_test_doubles import MemDS
from meta.tests.shared.schema_subset import create_tables
from meta.tests.shared.work_execution_fixtures import (
    TASK_ID, add_manual_review_exception, build_work_execution_db,
    drop_task_kind_profiles, set_profile_mobile, set_task_assignee,
    set_task_kind, set_task_policy,
)

pytestmark = pytest.mark.unit

USER = {'user_id': 'tester', 'permissions': []}


def _setup():
    conn = build_work_execution_db(planned=10.0)
    create_tables(conn, ['waves', 'task_groups', 'handling_units'])
    conn.commit()
    return conn, MemDS(conn)


def _items(payload):
    assert payload['success'] is True
    return payload['data']['items']


class TestScope:
    def test_pool要求候选池命中(self):
        conn, ds = _setup()
        set_task_policy(conn, TASK_ID, 'claim', ['tester'])
        items = _items(task_board_list(user=USER, data_source=ds, scope='pool')[0])
        assert [i['task_id'] for i in items] == [TASK_ID]

    def test_pool排除非候选(self):
        conn, ds = _setup()
        set_task_policy(conn, TASK_ID, 'claim', ['someone-else'])
        items = _items(task_board_list(user=USER, data_source=ds, scope='pool')[0])
        assert items == []

    def test_pool排除direct派工(self):
        conn, ds = _setup()
        set_task_policy(conn, TASK_ID, 'direct', ['tester'])
        items = _items(task_board_list(user=USER, data_source=ds, scope='pool')[0])
        assert items == []

    def test_mine按领取人与活跃状态(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester', status='in_progress')
        items = _items(task_board_list(user=USER, data_source=ds, scope='mine')[0])
        assert [i['task_id'] for i in items] == [TASK_ID]

    def test_mine排除他人任务(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'other-user', status='claimed')
        items = _items(task_board_list(user=USER, data_source=ds, scope='mine')[0])
        assert items == []

    def test_mine包含direct待执行任务(self):
        conn, ds = _setup()
        # direct 指派给本人且仍为 ready（未领取）→ 也要进「我的」
        set_task_assignee(conn, TASK_ID, 'tester', status='ready')
        set_task_policy(conn, TASK_ID, 'direct', ['tester'])
        items = _items(task_board_list(
            user=USER, data_source=ds, scope='mine')[0])
        assert [i['task_id'] for i in items] == [TASK_ID]

    def test_exceptions按未处置异常反查(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester', status='blocked')
        # 仅 blocked、无未处置异常行 → 不进异常 Tab
        assert _items(task_board_list(
            user=USER, data_source=ds, scope='exceptions')[0]) == []
        add_manual_review_exception(conn, TASK_ID)
        items = _items(task_board_list(
            user=USER, data_source=ds, scope='exceptions')[0])
        assert [i['task_id'] for i in items] == [TASK_ID]

    def test_exceptions与任务状态解耦(self):
        conn, ds = _setup()
        # 任务非 blocked（ready）但存在待审核异常 → 仍进异常 Tab（v387 口径）
        set_task_assignee(conn, TASK_ID, 'tester', status='ready')
        add_manual_review_exception(conn, TASK_ID)
        items = _items(task_board_list(
            user=USER, data_source=ds, scope='exceptions')[0])
        assert [i['task_id'] for i in items] == [TASK_ID]

    def test_无scope保持全量(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        items = _items(task_board_list(user=USER, data_source=ds)[0])
        assert len(items) == 1


class TestTaskKindsWhitelist:
    def test_白名单内保留_白名单外过滤(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        hit = _items(task_board_list(
            user=USER, data_source=ds, task_kinds=['wms_pick'])[0])
        assert [i['task_id'] for i in hit] == [TASK_ID]
        miss = _items(task_board_list(
            user=USER, data_source=ds, task_kinds=['wms_replenish'])[0])
        assert miss == []

    def test_与task_kind同时存在取交集(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        hit = _items(task_board_list(
            user=USER, data_source=ds, task_kind='wms_pick',
            task_kinds=['wms_pick', 'wms_move'])[0])
        assert len(hit) == 1
        miss = _items(task_board_list(
            user=USER, data_source=ds, task_kind='wms_move',
            task_kinds=['wms_pick'])[0])
        assert miss == []

    def test_白名单排除非移动类任务(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        set_task_kind(conn, 'wms_replenish', TASK_ID)
        assert _items(task_board_list(
            user=USER, data_source=ds, task_kinds=['wms_pick'])[0]) == []


class TestMobileProfileFilter:
    """P0-1：mobile=1 由 task_kind_profiles.mobile_enabled 唯一决定。"""

    def test_只返回准入kind(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        set_profile_mobile(conn, 'wms_pick', True)
        hit = _items(task_board_list(
            user=USER, data_source=ds, mobile=True)[0])
        assert [i['task_id'] for i in hit] == [TASK_ID]

        set_profile_mobile(conn, 'wms_pick', False, profile='none', offline=False)
        miss = _items(task_board_list(
            user=USER, data_source=ds, mobile=True)[0])
        assert miss == []

    def test_与旧白名单取交集(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        set_profile_mobile(conn, 'wms_pick', True)
        hit = _items(task_board_list(
            user=USER, data_source=ds, mobile=True,
            task_kinds=['wms_pick', 'wms_move'])[0])
        assert len(hit) == 1
        miss = _items(task_board_list(
            user=USER, data_source=ds, mobile=True,
            task_kinds=['wms_move'])[0])
        assert miss == []

    def test_与task_kind同时存在为AND(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        set_profile_mobile(conn, 'wms_pick', True)
        hit = _items(task_board_list(
            user=USER, data_source=ds, mobile=True,
            task_kind='wms_pick')[0])
        assert len(hit) == 1
        miss = _items(task_board_list(
            user=USER, data_source=ds, mobile=True,
            task_kind='wms_move')[0])
        assert miss == []

    def test_profile表缺失时fail_closed(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        drop_task_kind_profiles(conn)
        assert _items(task_board_list(
            user=USER, data_source=ds, mobile=True)[0]) == []


class TestSortAndFields:
    def test_非法sort回落priority(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        payload, code = task_board_list(
            user=USER, data_source=ds, sort='not-a-sort')
        assert code == 200
        assert len(_items(payload)) == 1

    def test_追加字段与已确认量回填(self):
        conn, ds = _setup()
        set_task_assignee(conn, TASK_ID, 'tester')
        row = _items(task_board_list(user=USER, data_source=ds)[0])[0]
        assert row['assign_policy'] == 'direct'   # 默认值
        assert row['priority'] is None or isinstance(row['priority'], str)
        # 未确认 → 0 / 剩余 = 计划量
        assert row['qty_confirmed'] == 0.0
        assert row['qty_remaining'] == 10.0
        # 精简库无 barcode 列 / 无 uoms 行 → 降级 None 而非 500
        assert 'item_barcode' in row and 'uom_code' in row
