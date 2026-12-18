# -*- coding: utf-8 -*-
"""M2 离职 / 离场编排验收：结束任职与雇佣 + 投影移除 + 阻断任务旅程。"""
import unittest

import pytest

from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestTerminateOffboarding(unittest.TestCase):
    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_lifecycle_schema(self.conn, with_tenant=True)
        hcm.seed_lifecycle_base(self.conn)
        self.addCleanup(hcm.close, self.conn)
        self.hire_result = lifecycle.hire(
            self.conn, person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-01-01', actor='hr')

    def test_terminate_offboarding(self):
        result = lifecycle.terminate(
            self.conn, person_id=1001, last_working_date='2026-09-30',
            termination_type='resignation', reason_code='personal',
            actor='hr')

        self.assertEqual(result['employment_id'],
                         self.hire_result['employment_id'])
        self.assertEqual(result['ended_assignment_ids'],
                         [self.hire_result['assignment_id']])
        self.assertIsNotNone(result['journey_id'])

        assignment = self.conn.execute(
            'SELECT status, effective_end_date FROM assignment WHERE id = ?',
            (self.hire_result['assignment_id'],)).fetchone()
        self.assertEqual(assignment, ('ended', '2026-09-30'))

        employment = self.conn.execute(
            'SELECT status, service_end_date FROM employment WHERE id = ?',
            (result['employment_id'],)).fetchone()
        self.assertEqual(employment, ('ended', '2026-09-30'))

        employee = self.conn.execute(
            'SELECT status, termination_date FROM employees WHERE id = ?',
            (result['employee_id'],)).fetchone()
        self.assertEqual(employee, ('terminated', '2026-09-30'))

        members = self.conn.execute(
            'SELECT COUNT(*) FROM org_members WHERE user_id = 9001').fetchone()
        self.assertEqual(members[0], 0)

        journey = self.conn.execute(
            'SELECT id, journey_type FROM journeys WHERE id = ?',
            (result['journey_id'],)).fetchone()
        self.assertEqual(journey[1], 'offboarding')

        blocking = self.conn.execute(
            'SELECT task_code FROM journey_tasks WHERE journey_id = ?'
            ' AND is_blocking = 1 ORDER BY task_code', (journey[0],)).fetchall()
        self.assertEqual([row[0] for row in blocking],
                         ['access_revoke', 'asset_return'])

        names = {row[0] for row in self.conn.execute(
            'SELECT event_name FROM event_outbox').fetchall()}
        self.assertIn('employee.terminated', names)
        self.assertIn('employment.ended', names)
        self.assertIn('assignment.ended', names)


if __name__ == '__main__':
    unittest.main()