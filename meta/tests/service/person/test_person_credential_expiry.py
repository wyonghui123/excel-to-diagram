# -*- coding: utf-8 -*-
"""P0-1 人员证件到期扫描测试。

覆盖（spec §3.1 / §5.1 / §7.2）：
- 过期置 ``expired`` 并发布 ``person.identification_expired``；
- 90/60/30 天阈值各提醒一次（``person.identification_expiring``）；
- 无到期日 / revoked / lost 不参与判定；
- 同阈值重复执行幂等（dedupe_key）；
- 多租户扫描互不干扰。

种子 DML 集中于 ``meta/tests/factories/person_credential_fixture.py``。
"""
import json
import unittest

from meta.core.event_names import (
    PERSON_IDENTIFICATION_EXPIRED,
    PERSON_IDENTIFICATION_EXPIRING,
    is_known_event,
)
from meta.jobs.person_credential_jobs import run_expire
from meta.services.person_credential_service import (
    expire_due_identifications,
)
from meta.tests.factories.person_credential_fixture import (
    create_outbox,
    create_schema,
    fetch_identifications,
    seed_identification,
)
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path
import pytest

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
AS_OF = '2026-12-06'


class _DS:
    """最小数据源适配器（sqlite3 内存库）。"""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        cursor = self.conn.execute(sql, list(params or ()))
        self.conn.commit()
        return cursor

    def find(self, table, filters=None, order_by=None):
        sql = 'SELECT * FROM %s' % table
        params = []
        if filters:
            clauses = []
            for key, value in filters.items():
                clauses.append('%s = ?' % key)
                params.append(value)
            sql += ' WHERE ' + ' AND '.join(clauses)
        if order_by:
            sql += ' ORDER BY ' + order_by
        cursor = self.conn.execute(sql, params)
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def update(self, table, id_value, data):
        assignments = ', '.join('%s = ?' % key for key in data)
        self.conn.execute(
            'UPDATE %s SET %s WHERE id = ?' % (table, assignments),
            list(data.values()) + [id_value])
        self.conn.commit()
        return True


def _events(conn):
    cursor = conn.execute(
        'SELECT event_name, entity_id, payload FROM event_outbox '
        'ORDER BY created_at, rowid')
    return [
        {'event_name': row[0], 'entity_id': row[1],
         'payload': json.loads(row[2])}
        for row in cursor.fetchall()
    ]


class PersonCredentialExpiryTest(unittest.TestCase):
    def setUp(self):
        self.conn = _p2_mem_conn()
        create_schema(self.conn)
        create_outbox(self.conn)
        self.ds = _DS(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_expired_and_expiring_thresholds(self):
        expired_id = seed_identification(
            self.conn, tenant_id=1, expiry_date='2026-12-01')
        d30 = seed_identification(
            self.conn, tenant_id=1, expiry_date='2027-01-05')
        d60 = seed_identification(
            self.conn, tenant_id=1, expiry_date='2027-02-04')
        d90 = seed_identification(
            self.conn, tenant_id=1, expiry_date='2027-03-06')
        no_expiry = seed_identification(
            self.conn, tenant_id=1, id_type='national_id', expiry_date=None)
        revoked = seed_identification(
            self.conn, tenant_id=1, status='revoked',
            expiry_date='2026-01-01')

        result = expire_due_identifications(
            self.ds, tenant_id=1, as_of=AS_OF)

        self.assertEqual(result['scanned'], 4)
        self.assertEqual(result['expired'], 1)
        self.assertEqual(result['expiring'], 3)
        self.assertEqual(result['expired_ids'], [expired_id])

        rows = {row['id']: row for row in fetch_identifications(self.conn, 1)}
        self.assertEqual(rows[expired_id]['status'], 'expired')
        for row_id in (d30, d60, d90):
            self.assertEqual(rows[row_id]['status'], 'active')
        self.assertEqual(rows[no_expiry]['status'], 'active')
        self.assertEqual(rows[revoked]['status'], 'revoked')

        events = _events(self.conn)
        by_name = {}
        for event in events:
            by_name.setdefault(event['event_name'], []).append(event)
        self.assertEqual(
            len(by_name[PERSON_IDENTIFICATION_EXPIRED]), 1)
        self.assertEqual(
            len(by_name[PERSON_IDENTIFICATION_EXPIRING]), 3)

        expired_event = by_name[PERSON_IDENTIFICATION_EXPIRED][0]
        self.assertEqual(expired_event['entity_id'], expired_id)
        self.assertEqual(expired_event['payload']['days_left'], -5)
        self.assertEqual(expired_event['payload']['expiry_date'],
                         '2026-12-01')
        days = sorted(event['payload']['days_left']
                      for event in by_name[PERSON_IDENTIFICATION_EXPIRING])
        self.assertEqual(days, [30, 60, 90])

    def test_repeat_run_is_idempotent(self):
        seed_identification(
            self.conn, tenant_id=1, expiry_date='2026-12-01')
        seed_identification(
            self.conn, tenant_id=1, expiry_date='2027-01-05')

        expire_due_identifications(self.ds, tenant_id=1, as_of=AS_OF)
        first = len(_events(self.conn))
        expire_due_identifications(self.ds, tenant_id=1, as_of=AS_OF)
        second = len(_events(self.conn))

        self.assertEqual(first, 2)
        self.assertEqual(second, first)

    def test_threshold_crossing_emits_each_once(self):
        seed_identification(
            self.conn, tenant_id=1, expiry_date='2027-03-06')

        expire_due_identifications(
            self.ds, tenant_id=1, as_of='2026-12-05')  # 91 天：不提醒
        self.assertEqual(_events(self.conn), [])

        expire_due_identifications(
            self.ds, tenant_id=1, as_of='2026-12-06')  # 90 天
        expire_due_identifications(
            self.ds, tenant_id=1, as_of='2027-01-05')  # 60 天
        expire_due_identifications(
            self.ds, tenant_id=1, as_of='2027-02-04')  # 30 天
        expire_due_identifications(
            self.ds, tenant_id=1, as_of='2027-02-04')  # 重复执行

        events = _events(self.conn)
        self.assertEqual(len(events), 3)
        self.assertTrue(all(
            event['event_name'] == PERSON_IDENTIFICATION_EXPIRING
            for event in events))
        self.assertEqual(
            sorted(event['payload']['days_left'] for event in events),
            [30, 60, 90])

    def test_tenant_isolation(self):
        seed_identification(
            self.conn, tenant_id=1, expiry_date='2026-12-01')
        other = seed_identification(
            self.conn, tenant_id=2, expiry_date='2026-12-01')

        result = expire_due_identifications(
            self.ds, tenant_id=1, as_of=AS_OF)

        self.assertEqual(result['scanned'], 1)
        tenant2 = {row['id']: row
                   for row in fetch_identifications(self.conn, 2)}
        self.assertEqual(tenant2[other]['status'], 'active')
        events = _events(self.conn)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]['payload']['person_id'], 1001)

    def test_job_scans_all_tenants(self):
        seed_identification(
            self.conn, tenant_id=1, expiry_date='2026-12-01')
        seed_identification(
            self.conn, tenant_id=2, person_id=2002,
            expiry_date='2027-01-05')

        summary = run_expire(self.ds, as_of=AS_OF)

        self.assertEqual(summary['tenants'], 2)
        self.assertEqual(summary['scanned'], 2)
        self.assertEqual(summary['expired'], 1)
        self.assertEqual(summary['expiring'], 1)
        self.assertEqual(summary['failed_tenants'], [])
        self.assertEqual(len(_events(self.conn)), 2)

    def test_event_names_registered(self):
        self.assertTrue(is_known_event(PERSON_IDENTIFICATION_EXPIRED))
        self.assertTrue(is_known_event(PERSON_IDENTIFICATION_EXPIRING))


if __name__ == '__main__':
    unittest.main()

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
