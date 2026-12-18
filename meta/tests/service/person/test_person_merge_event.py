# -*- coding: utf-8 -*-
"""P0-4 MergePerson 事件测试（C8：状态变更只写事件）。

仅校验合并后的事件发布辅助函数；合并引用迁移由
``test_master_data_merge.py`` 覆盖。
"""
import json
import unittest

from meta.core.event_names import PERSON_MERGED, is_known_event
from meta.core.master_data_merge import _emit_person_merged
from meta.tests.factories.person_credential_fixture import create_outbox
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        cursor = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cursor


PLAN = {
    'source_id': 101,
    'target_id': 202,
    'source_uid': 'uid-src-101',
    'target_uid': 'uid-dst-202',
}


class PersonMergeEventTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        self.ds = _DS(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_skips_when_outbox_absent(self):
        self.assertFalse(
            _emit_person_merged(self.ds, PLAN, 101, 'tester', 'duplicate'))

    def test_emits_person_merged_event(self):
        create_outbox(self.conn)

        self.assertTrue(
            _emit_person_merged(self.ds, PLAN, 101, 'tester', 'duplicate'))

        cursor = self.conn.execute(
            'SELECT event_name, entity, entity_id, payload, dedupe_key '
            'FROM event_outbox')
        rows = cursor.fetchall()
        self.assertEqual(len(rows), 1)
        event_name, entity, entity_id, payload, dedupe_key = rows[0]
        self.assertEqual(event_name, PERSON_MERGED)
        self.assertEqual(entity, 'party')
        self.assertEqual(entity_id, 101)
        self.assertTrue(dedupe_key)
        data = json.loads(payload)
        self.assertEqual(data['source_party_id'], 101)
        self.assertEqual(data['target_party_id'], 202)
        self.assertEqual(data['source_uid'], 'uid-src-101')
        self.assertEqual(data['target_uid'], 'uid-dst-202')
        self.assertEqual(data['reason'], 'duplicate')

    def test_duplicate_emit_is_idempotent(self):
        create_outbox(self.conn)

        _emit_person_merged(self.ds, PLAN, 101, 'tester', 'duplicate')
        _emit_person_merged(self.ds, PLAN, 101, 'tester', 'duplicate')

        count = self.conn.execute(
            'SELECT COUNT(*) FROM event_outbox').fetchone()[0]
        self.assertEqual(count, 1)

    def test_event_name_registered(self):
        self.assertTrue(is_known_event(PERSON_MERGED))


if __name__ == '__main__':
    unittest.main()