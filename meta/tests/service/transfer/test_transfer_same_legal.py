# -*- coding: utf-8 -*-
"""M2 同法人调动验收：结束旧主职 + 新主职 + 投影切换 + 事件。"""
import unittest

import pytest

from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestTransferSameLegal(unittest.TestCase):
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

    def test_transfer_same_legal(self):
        result = lifecycle.transfer(
            self.conn, person_id=1001, to_org_unit_id=20,
            to_position_id=200, effective_date='2026-06-01', actor='hr')

        self.assertEqual(result['transfer_type'], 'same_legal')
        self.assertEqual(result['employment_id'],
                         self.hire_result['employment_id'])
        self.assertIsNotNone(result['journey_id'])

        old = self.conn.execute(
            'SELECT status, effective_end_date FROM assignment WHERE id = ?',
            (self.hire_result['assignment_id'],)).fetchone()
        self.assertEqual(old[0], 'ended')
        self.assertEqual(old[1], '2026-05-31')

        new = self.conn.execute(
            'SELECT status, is_primary, source, org_unit_id'
            ' FROM assignment WHERE id = ?',
            (result['new_assignment_id'],)).fetchone()
        self.assertEqual(new, ('active', 1, 'transfer', 20))

        employee = self.conn.execute(
            'SELECT org_id FROM employees WHERE id = ?',
            (self.hire_result['employee_id'],)).fetchone()
        # [OD-P1] employees.org_id 为主雇佣法人雇主投影（同法人仍为 1，不再写安全组织）
        self.assertEqual(employee[0], 1)

        members = self.conn.execute(
            'SELECT org_id FROM org_members WHERE user_id = 9001').fetchall()
        self.assertEqual(members, [(20,)])

        events = {row[0] for row in self.conn.execute(
            'SELECT event_name FROM event_outbox').fetchall()}
        self.assertIn('employee.transferred', events)
        self.assertIn('assignment.ended', events)
        self.assertIn('assignment.created', events)


if __name__ == '__main__':
    unittest.main()