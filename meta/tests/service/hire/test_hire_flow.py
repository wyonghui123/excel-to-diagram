# -*- coding: utf-8 -*-
"""M2 入职（hire）验收：主数据落账 + 编制校验 + 投影 + 事件 + 旅程。"""
import unittest

import pytest

from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestHireFlow(unittest.TestCase):
    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_lifecycle_schema(self.conn, with_tenant=True)
        hcm.seed_lifecycle_base(self.conn)
        self.addCleanup(hcm.close, self.conn)

    def _hire(self, **overrides):
        params = dict(
            person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-12-01', actor='hr')
        params.update(overrides)
        return lifecycle.hire(self.conn, **params)

    def test_hire_happy_path(self):
        result = self._hire()

        self.assertIsNotNone(result['employee_id'])
        self.assertIsNotNone(result['employment_id'])
        self.assertIsNotNone(result['assignment_id'])
        self.assertIsNotNone(result['probation_id'])
        self.assertIsNotNone(result['journey_id'])
        self.assertFalse(result['idempotent'])

        assignment = self.conn.execute(
            'SELECT status, source, probation_status, org_unit_id'
            ' FROM assignment WHERE id = ?',
            (result['assignment_id'],)).fetchone()
        self.assertEqual(assignment[0], 'active')
        self.assertEqual(assignment[1], 'hire')
        self.assertEqual(assignment[2], 'pending')
        self.assertEqual(assignment[3], 10)

        probation = self.conn.execute(
            'SELECT outcome, review_date FROM probation WHERE id = ?',
            (result['probation_id'],)).fetchone()
        self.assertEqual(probation[0], 'pending')
        self.assertEqual(probation[1], '2027-03-01')

        employee = self.conn.execute(
            'SELECT status, org_id, user_id FROM employees WHERE id = ?',
            (result['employee_id'],)).fetchone()
        self.assertEqual(employee[0], 'active')
        # [OD-P1] employees.org_id 为主雇佣法人雇主投影（seed org_unit legal_entity_id=1）
        self.assertEqual(employee[1], 1)
        self.assertEqual(employee[2], 9001)

        members = self.conn.execute(
            'SELECT user_id, org_id FROM org_members').fetchall()
        self.assertEqual(members, [(9001, 10)])

        events = {row[0] for row in self.conn.execute(
            'SELECT event_name FROM event_outbox').fetchall()}
        self.assertIn('employee.hired', events)
        self.assertIn('assignment.created', events)

        journey = self.conn.execute(
            'SELECT journey_type FROM journeys WHERE id = ?',
            (result['journey_id'],)).fetchone()
        self.assertEqual(journey[0], 'onboarding')

    def test_hire_idempotent_replay(self):
        first = self._hire(request_id='hire-req-1')
        second = self._hire(request_id='hire-req-1')

        self.assertTrue(second['idempotent'])
        self.assertEqual(first['assignment_id'], second['assignment_id'])
        count = self.conn.execute(
            'SELECT COUNT(*) FROM employees').fetchone()[0]
        self.assertEqual(count, 1)

    def test_hire_blocked_by_headcount(self):
        hcm.update_row(self.conn, 'position', {'headcount_limit': 0},
                       {'id': 100})
        with self.assertRaises(lifecycle.LifecycleError) as ctx:
            self._hire()
        self.assertEqual(ctx.exception.code, 'headcount_exceeded')
        self.assertEqual(
            self.conn.execute('SELECT COUNT(*) FROM employees').fetchone()[0],
            0)


if __name__ == '__main__':
    unittest.main()