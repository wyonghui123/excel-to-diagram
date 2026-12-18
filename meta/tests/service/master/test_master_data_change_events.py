# -*- coding: utf-8 -*-
"""FR-006 主数据关键字段变更事件测试。

覆盖：
- ``changed_key_fields`` 只挑关键字段；
- ``publish_masterdata_changed`` 载荷五键、``entity:id:version`` 幂等键、零变化零写入；
- ``pending_distribution`` 按 org 过滤、游标重放、键去重；
- ``MasterDataChangeInterceptor`` 端到端发布。

事件写入复用 ``change_events``（不引入消息中间件）。
"""

import json
import unittest
from types import SimpleNamespace

from meta.core.action_context import ActionContext
from meta.services.master_data_change_interceptor import (
    MasterDataChangeInterceptor,
)
from meta.services.master_data_change_service import (
    MASTERDATA_CHANGED_EVENT,
    changed_key_fields,
    pending_distribution,
    publish_masterdata_changed,
)
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path
import pytest

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))


class _DS:
    """最小数据源适配器：query / execute / insert / find。"""

    def __init__(self, conn):
        self.conn = conn

    def _columns(self, table):
        return [row[1] for row in
                self.conn.execute('PRAGMA table_info(%s)' % table)]

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cur

    def insert(self, table, record):
        from meta.tests.factories import _raw_sql_bridge as bridge
        cols = set(self._columns(table))
        data = {k: v for k, v in record.items() if k in cols}
        cur = bridge.insert(self, table, **data)
        return cur.lastrowid

    def find(self, table, filters=None, order_by=None, limit=None):
        sql = 'SELECT * FROM {0}'.format(table)
        params = []
        if filters:
            sql += ' WHERE ' + ' AND '.join('%s = ?' % k for k in filters)
            params = list(filters.values())
        if order_by:
            sql += ' ORDER BY ' + order_by
        if limit:
            sql += ' LIMIT %d' % int(limit)
        cur = self.conn.execute(sql, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


class MasterDataChangeEventTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        self.conn.executescript(
            """
            CREATE TABLE change_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT NOT NULL,
                object_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                changed_fields TEXT,
                old_values TEXT,
                new_values TEXT,
                payload TEXT,
                channels TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                idempotency_key TEXT,
                retry_count INTEGER DEFAULT 0,
                created_at TEXT,
                delivered_at TEXT,
                audit_log_id INTEGER,
                retention_until TEXT
            );
            """
        )
        self.ds = _DS(self.conn)

    def tearDown(self):
        self.conn.close()

    def _rows(self, event_type=MASTERDATA_CHANGED_EVENT):
        return self.ds.query(
            'SELECT * FROM change_events WHERE event_type = ? ORDER BY id',
            [event_type])

    # ── 关键字段识别 ────────────────────────────────────────────────────
    def test_changed_key_fields_detects_subset(self):
        old = {'name': 'A', 'status': 'active', 'remark': 'x'}
        new = {'name': 'B', 'status': 'active', 'remark': 'y'}
        self.assertEqual(changed_key_fields('party', old, new), ['name'])

    def test_changed_key_fields_ignores_non_key_fields(self):
        old = {'remark': 'x'}
        new = {'remark': 'y'}
        self.assertEqual(changed_key_fields('party', old, new), [])

    # ── 发布 ────────────────────────────────────────────────────────────
    def test_publish_skips_when_no_fields(self):
        self.assertFalse(publish_masterdata_changed(
            self.ds, 'party', 1, 'v1', []))
        self.assertEqual(self._rows(), [])

    def test_publish_writes_payload_and_key(self):
        published = publish_masterdata_changed(
            self.ds, 'party', 1, 'v1', ['name'], org_id=3)
        self.assertTrue(published)

        rows = self._rows()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['object_type'], 'party')
        self.assertEqual(row['object_id'], 1)
        self.assertEqual(row['idempotency_key'], 'party:1:v1')

        payload = json.loads(row['payload'])
        self.assertEqual(payload['entity'], 'party')
        self.assertEqual(payload['id'], 1)
        self.assertEqual(payload['version'], 'v1')
        self.assertEqual(payload['changed_fields'], ['name'])
        self.assertEqual(payload['org_id'], 3)

    def test_publish_is_idempotent(self):
        publish_masterdata_changed(self.ds, 'party', 1, 'v1', ['name'])
        publish_masterdata_changed(self.ds, 'party', 1, 'v1', ['name'])
        self.assertEqual(len(self._rows()), 1)

    # ── 待分发游标 ──────────────────────────────────────────────────────
    def test_pending_distribution_filters_by_org(self):
        publish_masterdata_changed(self.ds, 'party', 1, 'v1', ['name'],
                                   org_id=1)
        publish_masterdata_changed(self.ds, 'party', 2, 'v1', ['name'],
                                   org_id=2)

        page = pending_distribution(self.ds, org_id=1)
        self.assertEqual(page['count'], 1)
        self.assertEqual(page['items'][0]['id'], 1)
        self.assertEqual(page['items'][0]['key'], 'party:1:v1')

    def test_pending_distribution_replay_returns_same_batch(self):
        publish_masterdata_changed(self.ds, 'party', 1, 'v1', ['name'],
                                   org_id=1)
        first = pending_distribution(self.ds, org_id=1)
        replay = pending_distribution(self.ds, org_id=1)
        self.assertEqual(
            [i['key'] for i in first['items']],
            [i['key'] for i in replay['items']])

    def test_pending_distribution_cursor_advances(self):
        publish_masterdata_changed(self.ds, 'party', 1, 'v1', ['name'],
                                   org_id=1)
        publish_masterdata_changed(self.ds, 'party', 2, 'v1', ['name'],
                                   org_id=1)

        page1 = pending_distribution(self.ds, org_id=1, limit=1)
        self.assertEqual(page1['count'], 1)
        self.assertEqual(page1['next_cursor'], 'party:1:v1')

        page2 = pending_distribution(
            self.ds, org_id=1, after_key=page1['next_cursor'])
        self.assertEqual(page2['count'], 1)
        self.assertEqual(page2['items'][0]['key'], 'party:2:v1')

        page3 = pending_distribution(
            self.ds, org_id=1, after_key=page2['next_cursor'])
        self.assertEqual(page3['count'], 0)


class MasterDataChangeInterceptorTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        self.conn.executescript(
            """
            CREATE TABLE change_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                object_type TEXT NOT NULL,
                object_id INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                changed_fields TEXT,
                old_values TEXT,
                new_values TEXT,
                payload TEXT,
                channels TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                idempotency_key TEXT,
                retry_count INTEGER DEFAULT 0,
                created_at TEXT,
                delivered_at TEXT,
                audit_log_id INTEGER,
                retention_until TEXT
            );
            """
        )
        self.ds = _DS(self.conn)

    def tearDown(self):
        self.conn.close()

    def _ctx(self, action='crud_update', object_id='party', params=None,
             old_data=None, new_data=None):
        return ActionContext(
            meta_object=SimpleNamespace(id=object_id),
            action=action,
            params=params or {'id': 1},
            data_source=self.ds,
            old_data=old_data,
            new_data=new_data,
        )

    def _rows(self):
        return self.ds.query(
            'SELECT * FROM change_events WHERE event_type = ?',
            [MASTERDATA_CHANGED_EVENT])

    def test_should_execute_scope(self):
        interceptor = MasterDataChangeInterceptor()
        self.assertTrue(interceptor.should_execute(self._ctx()))
        self.assertFalse(interceptor.should_execute(
            self._ctx(object_id='unknown_object')))
        self.assertFalse(interceptor.should_execute(
            self._ctx(action='crud_query')))

    def test_after_action_publishes_event(self):
        ctx = self._ctx(
            old_data={'id': 1, 'name': 'A', 'status': 'active',
                      'org_id': 2},
            new_data={'id': 1, 'name': 'B', 'status': 'active',
                      'org_id': 2, 'updated_at': '2026-12-01T10:00:00'},
        )
        MasterDataChangeInterceptor().after_action(ctx)

        rows = self._rows()
        self.assertEqual(len(rows), 1)
        payload = json.loads(rows[0]['payload'])
        self.assertEqual(payload['entity'], 'party')
        self.assertEqual(payload['version'], '2026-12-01T10:00:00')
        self.assertEqual(payload['changed_fields'], ['name'])
        self.assertEqual(payload['org_id'], 2)

    def test_after_action_skips_without_key_field_change(self):
        ctx = self._ctx(
            old_data={'id': 1, 'name': 'A', 'status': 'active'},
            new_data={'id': 1, 'name': 'A', 'status': 'active'},
        )
        MasterDataChangeInterceptor().after_action(ctx)
        self.assertEqual(self._rows(), [])


if __name__ == '__main__':
    unittest.main()

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
