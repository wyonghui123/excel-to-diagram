# -*- coding: utf-8 -*-
"""M2 试用期确认验收：passed / extended 结论 + 任职状态回写 + 事件。"""
import unittest

import pytest

from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestProbationConfirm(unittest.TestCase):
    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_lifecycle_schema(self.conn, with_tenant=True)
        hcm.seed_lifecycle_base(self.conn)
        self.addCleanup(hcm.close, self.conn)
        self.hire_result = lifecycle.hire(
            self.conn, person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-01-01', actor='hr')

    def test_confirm_passed(self):
        result = lifecycle.confirm_probation(
            self.conn, assignment_id=self.hire_result['assignment_id'],
            outcome='passed', review_date='2026-04-01', actor='hr')

        self.assertEqual(result['outcome'], 'passed')
        probation = self.conn.execute(
            'SELECT outcome, end_date, extended_count FROM probation'
            ' WHERE id = ?', (result['probation_id'],)).fetchone()
        self.assertEqual(probation, ('passed', '2026-04-01', 0))

        status = self.conn.execute(
            'SELECT probation_status FROM assignment WHERE id = ?',
            (self.hire_result['assignment_id'],)).fetchone()
        self.assertEqual(status[0], 'passed')

        names = {row[0] for row in self.conn.execute(
            'SELECT event_name FROM event_outbox').fetchall()}
        self.assertIn('employee.probation_confirmed', names)

    def test_confirm_extended_increments_count(self):
        result = lifecycle.confirm_probation(
            self.conn, assignment_id=self.hire_result['assignment_id'],
            outcome='extended', review_date='2026-04-01', actor='hr')

        self.assertEqual(result['extended_count'], 1)
        probation = self.conn.execute(
            'SELECT outcome, end_date, extended_count FROM probation'
            ' WHERE id = ?', (result['probation_id'],)).fetchone()
        self.assertEqual(probation, ('extended', None, 1))

        status = self.conn.execute(
            'SELECT probation_status FROM assignment WHERE id = ?',
            (self.hire_result['assignment_id'],)).fetchone()
        self.assertEqual(status[0], 'extended')


if __name__ == '__main__':
    unittest.main()