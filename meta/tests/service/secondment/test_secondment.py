# -*- coding: utf-8 -*-
"""M2 借调验收：原主职保留 + 非主职借调任职（带结束日期）。"""
import unittest

import pytest

from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestSecondment(unittest.TestCase):
    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_lifecycle_schema(self.conn, with_tenant=True)
        hcm.seed_lifecycle_base(self.conn)
        hcm.add_org_position(
            self.conn, org_unit_id=20, position_id=200, legal_entity_id=1)
        self.addCleanup(hcm.close, self.conn)
        self.hire_result = lifecycle.hire(
            self.conn, person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-01-01', actor='hr')

    def test_secondment_keeps_primary(self):
        result = lifecycle.transfer(
            self.conn, person_id=1001, to_org_unit_id=20,
            to_position_id=200, effective_date='2026-06-01',
            secondment_end_date='2026-12-31', actor='hr')

        self.assertEqual(result['transfer_type'], 'secondment')

        primary = self.conn.execute(
            'SELECT status, is_primary FROM assignment WHERE id = ?',
            (self.hire_result['assignment_id'],)).fetchone()
        self.assertEqual(primary, ('active', 1))

        secondment = self.conn.execute(
            'SELECT assignment_type, is_primary, status, effective_end_date'
            ' FROM assignment WHERE id = ?',
            (result['new_assignment_id'],)).fetchone()
        self.assertEqual(secondment, ('secondment', 0, 'active', '2026-12-31'))

        employee = self.conn.execute(
            'SELECT org_id FROM employees WHERE id = ?',
            (self.hire_result['employee_id'],)).fetchone()
        # [OD-P1] employees.org_id 跟随主雇佣法人雇主（seed legal_entity_id=1）
        self.assertEqual(employee[0], 1)

        members = self.conn.execute(
            'SELECT org_id FROM org_members WHERE user_id = 9001').fetchall()
        self.assertEqual(members, [(10,)])

        names = {row[0] for row in self.conn.execute(
            'SELECT event_name FROM event_outbox').fetchall()}
        self.assertIn('employee.transferred', names)
        self.assertIn('assignment.created', names)


if __name__ == '__main__':
    unittest.main()