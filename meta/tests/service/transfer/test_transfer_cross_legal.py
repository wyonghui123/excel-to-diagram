# -*- coding: utf-8 -*-
"""M2 跨法人调动验收：旧雇佣结束 + 新雇佣继承 + 投影 + 事件。"""
import unittest

import pytest

from meta.services import employee_lifecycle_service as lifecycle
from meta.tests.factories import _hcm_helpers as hcm


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


class TestTransferCrossLegal(unittest.TestCase):
    def setUp(self):
        self.conn = hcm.connect()
        hcm.create_lifecycle_schema(self.conn, with_tenant=True)
        hcm.seed_lifecycle_base(self.conn)
        hcm.add_org_position(
            self.conn, org_unit_id=20, position_id=200, legal_entity_id=2)
        self.addCleanup(hcm.close, self.conn)
        self.hire_result = lifecycle.hire(
            self.conn, person_id=1001, org_unit_id=10, position_id=100,
            effective_date='2026-01-01', actor='hr')

    def test_transfer_cross_legal(self):
        result = lifecycle.transfer(
            self.conn, person_id=1001, to_org_unit_id=20,
            to_position_id=200, effective_date='2026-06-01',
            to_legal_entity_id=2, actor='hr')

        self.assertEqual(result['transfer_type'], 'cross_legal')
        self.assertNotEqual(result['employment_id'],
                            self.hire_result['employment_id'])

        old_emp = self.conn.execute(
            'SELECT status, service_end_date FROM employment WHERE id = ?',
            (self.hire_result['employment_id'],)).fetchone()
        self.assertEqual(old_emp, ('ended', '2026-05-31'))

        new_emp = self.conn.execute(
            'SELECT status, legal_entity_id, service_start_date'
            ' FROM employment WHERE id = ?',
            (result['employment_id'],)).fetchone()
        self.assertEqual(new_emp, ('active', 2, '2026-01-01'))

        old_assignment = self.conn.execute(
            'SELECT status, effective_end_date FROM assignment WHERE id = ?',
            (self.hire_result['assignment_id'],)).fetchone()
        self.assertEqual(old_assignment, ('ended', '2026-05-31'))

        new_assignment = self.conn.execute(
            'SELECT status, employment_id FROM assignment WHERE id = ?',
            (result['new_assignment_id'],)).fetchone()
        self.assertEqual(new_assignment, ('active', result['employment_id']))

        employee = self.conn.execute(
            'SELECT org_id FROM employees WHERE id = ?',
            (self.hire_result['employee_id'],)).fetchone()
        # [OD-P1] employees.org_id 跟随主雇佣法人雇主（跨法人后为 2）
        self.assertEqual(employee[0], 2)

        events = {row[0] for row in self.conn.execute(
            'SELECT event_name FROM event_outbox').fetchall()}
        self.assertIn('employee.transferred', events)
        self.assertIn('employment.ended', events)


if __name__ == '__main__':
    unittest.main()