# -*- coding: utf-8 -*-
"""外派三形态端到端（short_term / long_term / localization）用例。

覆盖 §11.1「三种形态各跑通一条完整流程」：发布派遣包 → 回国预警 →
完结外派 → 编制恢复口径。真实运行于内存 SQLite，不改 ``global_assignment``
原始编制口径字段。
"""
import json
import sqlite3

import pytest

from meta.services import assignment_package_service as package_svc
from meta.services import employee_mobility_service as mobility_svc
from meta.tests.factories import hcm_p1_mobility_fixture as fx
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit

EVENT_NAME = 'global_assignment.completed'

#: 形态 → (编制口径, 回国后是否释放东道编制)
FORMS = [
    ('short_term', 'home_only', False),
    ('long_term', 'host_only', True),
    ('localization', 'split', True),
]


class _DS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cursor = self.conn.execute(sql, params or [])
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, params or [])


@pytest.fixture()
def env():
    conn = _tds.new_compat_conn()
    fx.create_schema(conn)
    fx.create_outbox(conn)
    conn.commit()
    yield conn, _DS(conn)
    conn.close()


def _package_rows(conn, assignment_id):
    cursor = conn.execute(
        'SELECT * FROM assignment_packages WHERE global_assignment_id = ? '
        'ORDER BY component_code', [assignment_id])
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


@pytest.mark.parametrize('assignment_type,treatment,release_host', FORMS)
def test_form_full_flow(env, assignment_type, treatment, release_host):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(
        conn,
        assignment_type=assignment_type,
        headcount_treatment=treatment,
        status='active',
        start_date='2025-06-01',
        expected_end_date='2026-12-10')
    fx.seed_repatriation_plan(
        conn, global_assignment_id=assignment_id,
        planned_return_date='2026-12-05')
    conn.commit()

    # ① 发布派遣包：住房 + 艰苦津贴，东道承担 60% / 本国 40%（单行 shared）
    published = package_svc.publish_package(
        ds, assignment_id,
        components=[
            {'component_code': 'housing', 'amount': 3000,
             'currency_code': 'SGD', 'frequency': 'monthly',
             'effective_start': '2025-06-01', 'effective_end': '2026-12-31'},
            {'component_code': 'hardship', 'amount': 800,
             'currency_code': 'SGD', 'frequency': 'monthly',
             'effective_start': '2025-06-01'},
        ],
        cost_allocations=[{'cost_bearer': 'shared', 'host_share_pct': 60,
                           'settlement_currency': 'SGD'}],
        actor='hr')
    assert published['created'] == 2
    assert len(_package_rows(conn, assignment_id)) == 2

    # ② 回国预警：进入窗口的 active 外派置 pending_return
    warned = mobility_svc.mark_pending_return(
        ds, tenant_id=1, as_of='2026-11-20', lead_days=30)
    assert assignment_id in warned['assignment_ids']
    assert fx.get_global_assignment(conn, assignment_id)['status'] == \
        'pending_return'

    # ③ 完结：编制恢复口径随事件输出，原字段不被覆盖
    completed = mobility_svc.complete_global_assignment(
        ds, assignment_id, as_of='2026-12-06', actor='hr')
    assert completed['completed'] is True
    assert completed['headcount_restore']['release_host'] is release_host

    assignment = fx.get_global_assignment(conn, assignment_id)
    assert assignment['status'] == 'completed'
    assert assignment['actual_end_date'] == '2026-12-06'
    assert assignment['headcount_treatment'] == treatment

    # 派遣包与分摊在完结后保留（成本归属不随状态清空）
    assert len(_package_rows(conn, assignment_id)) == 2

    events = fx.fetch_outbox(conn, EVENT_NAME)
    assert len(events) == 1
    payload = json.loads(events[0]['payload'])
    assert payload['assignment_id'] == assignment_id
    assert payload['headcount_treatment'] == treatment
    assert payload['headcount_restore']['release_host'] is release_host