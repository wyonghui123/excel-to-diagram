# -*- coding: utf-8 -*-
"""派遣包发布与成本分摊校验（HCM §3.3 / §16 / SS6 / DQ5）单元测试。"""
import sqlite3

import pytest

from meta.services import assignment_package_service as svc
from meta.tests.factories import hcm_p1_mobility_fixture as fx
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

pytestmark = pytest.mark.unit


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
    conn.commit()
    yield conn, _DS(conn)
    conn.close()


def _component(code='housing', amount=2000, **overrides):
    data = {
        'component_code': code,
        'amount': amount,
        'currency_code': 'USD',
        'frequency': 'monthly',
        'effective_start': '2026-01-01',
    }
    data.update(overrides)
    return data


def _rows(conn, table, assignment_id):
    cursor = conn.execute(
        'SELECT * FROM %s WHERE global_assignment_id = ? ORDER BY id' % table,
        [assignment_id])
    columns = [desc[0] for desc in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def test_publish_creates_components_and_allocation(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='draft')
    conn.commit()

    result = svc.publish_package(
        ds, assignment_id,
        components=[_component('housing', 2000), _component('cola', 500)],
        cost_allocations=[{'cost_bearer': 'shared', 'host_share_pct': 40,
                           'settlement_currency': 'SGD'}],
        actor='hr')

    assert result['created'] == 2
    assert result['updated'] == 0
    assert result['allocations'] == 1
    assert result['host_share_total'] == 40.0

    packages = _rows(conn, 'assignment_packages', assignment_id)
    assert [row['component_code'] for row in packages] == ['housing', 'cola']
    assert packages[0]['amount'] == 2000
    assert packages[0]['currency_code'] == 'USD'

    allocations = _rows(conn, 'cost_allocations', assignment_id)
    assert len(allocations) == 1
    assert allocations[0]['cost_bearer'] == 'shared'
    assert allocations[0]['host_share_pct'] == 40
    assert allocations[0]['settlement_currency'] == 'SGD'


def test_republish_updates_in_place(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='active')
    conn.commit()

    svc.publish_package(ds, assignment_id,
                        components=[_component('housing', 2000)])
    result = svc.publish_package(ds, assignment_id,
                                 components=[_component('housing', 2500)])

    assert result['created'] == 0
    assert result['updated'] == 1
    packages = _rows(conn, 'assignment_packages', assignment_id)
    assert len(packages) == 1
    assert packages[0]['amount'] == 2500


def test_multi_row_share_not_100_rejected(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='active')
    conn.commit()

    with pytest.raises(svc.PackageError) as excinfo:
        svc.publish_package(
            ds, assignment_id,
            components=[_component()],
            cost_allocations=[
                {'cost_bearer': 'shared', 'host_share_pct': 60},
                {'cost_bearer': 'shared', 'host_share_pct': 30},
            ])

    assert excinfo.value.code == 'cost_share_not_100'
    # 校验先于写入：失败时不得落任何派遣包行
    assert _rows(conn, 'assignment_packages', assignment_id) == []
    assert _rows(conn, 'cost_allocations', assignment_id) == []


def test_multi_row_share_100_accepted(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='active')
    conn.commit()

    result = svc.publish_package(
        ds, assignment_id,
        components=[_component()],
        cost_allocations=[
            {'cost_bearer': 'shared', 'host_share_pct': 60},
            {'cost_bearer': 'shared', 'host_share_pct': 40},
        ])

    assert result['allocations'] == 2
    assert result['host_share_total'] == 100.0


def test_home_bearer_with_nonzero_share_rejected(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='active')
    conn.commit()

    with pytest.raises(svc.PackageError) as excinfo:
        svc.publish_package(
            ds, assignment_id,
            components=[_component()],
            cost_allocations=[{'cost_bearer': 'home', 'host_share_pct': 50}])

    assert excinfo.value.code == 'cost_allocation_invalid'


def test_unknown_component_rejected(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='active')
    conn.commit()

    with pytest.raises(svc.PackageError) as excinfo:
        svc.publish_package(ds, assignment_id,
                            components=[_component('car_purchase')])

    assert excinfo.value.code == 'package_component_invalid'


def test_completed_assignment_not_publishable(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='completed')
    conn.commit()

    with pytest.raises(svc.PackageError) as excinfo:
        svc.publish_package(ds, assignment_id, components=[_component()])

    assert excinfo.value.code == 'assignment_not_publishable'


def test_assignment_not_found(env):
    conn, ds = env

    with pytest.raises(svc.PackageError) as excinfo:
        svc.publish_package(ds, 9999, components=[_component()])

    assert excinfo.value.code == 'assignment_not_found'


def test_empty_allocations_clears_existing(env):
    conn, ds = env
    assignment_id = fx.seed_global_assignment(conn, status='active')
    conn.commit()

    svc.publish_package(ds, assignment_id, components=[_component()],
                        cost_allocations=[{'cost_bearer': 'shared',
                                           'host_share_pct': 40}])
    assert len(_rows(conn, 'cost_allocations', assignment_id)) == 1

    result = svc.publish_package(ds, assignment_id,
                                 components=[_component()],
                                 cost_allocations=[])
    assert result['allocations'] == 0
    assert _rows(conn, 'cost_allocations', assignment_id) == []