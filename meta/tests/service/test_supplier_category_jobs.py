# -*- coding: utf-8 -*-
"""供应商品类授权到期作业（JOB-R01~R04）。

覆盖：
  ① approved / suspended 且 valid_to 已过 → 置 expired；
  ② 临期窗口（默认 30 天）产出 expiring 明细，状态不变；
  ③ 重复执行幂等（第二次 expired 为空）；
  ④ 单行失败只记 failed，不阻断其余行；
  ⑤ 作业已注册 DEFAULT_JOBS，handler 返回成功信封。
"""
import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

from datetime import date  # noqa: E402

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _relax_tenant_guard(monkeypatch):
    monkeypatch.delenv('TENANT_GUARD_STRICT', raising=False)
    monkeypatch.delenv('TENANT_REQUIRE_CONTEXT', raising=False)

from meta.jobs import supplier_category_jobs as jobs  # noqa: E402
from meta.services.vendor_category_service import (  # noqa: E402
    ERROR_INVALID_TRANSITION,
    VendorCategoryError,
    VendorCategoryService,
)
from meta.tests.shared import crm_p0_support, schema_subset  # noqa: E402

TODAY = date(2026, 12, 5)


@pytest.fixture()
def env():
    conn = crm_p0_support.new_connection()
    schema_subset.create_tables(conn, ['supplier_categories', 'vendor_categories'], backend='sqlite')
    yield conn, crm_p0_support.SqliteDS(conn)
    conn.close()


def _asl(conn, relation_id, category_id, status='approved',
         valid_from='2026-01-01', valid_to='2026-12-01'):
    cursor = conn.execute(
        'INSERT INTO vendor_categories '
        '(vendor_relation_id, supplier_category_id, status, valid_from, valid_to) '
        'VALUES (?, ?, ?, ?, ?)',
        (relation_id, category_id, status, valid_from, valid_to))
    return cursor.lastrowid


def _status(ds, asl_id):
    return ds.query('SELECT status FROM vendor_categories WHERE id = ?',
                    [asl_id])[0]['status']


# ── ① 过期收敛（approved + suspended）──

def test_expiry_marks_approved_and_suspended(env):
    conn, ds = env
    approved_id = _asl(conn, 1, 1, 'approved', valid_to='2026-12-01')
    suspended_id = _asl(conn, 2, 2, 'suspended', valid_to='2026-11-30')

    result = jobs.run_vendor_category_expiry(TODAY, data_source=ds)

    assert sorted(result['expired']) == sorted([approved_id, suspended_id])
    assert result['failed'] == []
    assert _status(ds, approved_id) == 'expired'
    assert _status(ds, suspended_id) == 'expired'


# ── ② 临期清单 ──

def test_expiring_window_lists_without_changing_status(env):
    conn, ds = env
    boundary_id = _asl(conn, 1, 1, 'approved', valid_to='2027-01-04')  # 30 天
    soon_id = _asl(conn, 2, 2, 'approved', valid_to='2026-12-15')      # 10 天
    later_id = _asl(conn, 3, 3, 'approved', valid_to='2027-06-01')     # 超窗口

    result = jobs.run_vendor_category_expiry(TODAY, data_source=ds)

    assert result['expired'] == []
    listed = {item['asl_id']: item for item in result['expiring']}
    assert sorted(listed) == sorted([boundary_id, soon_id])
    assert listed[boundary_id]['days_left'] == 30
    assert listed[soon_id]['days_left'] == 10
    assert later_id not in listed
    assert _status(ds, soon_id) == 'approved'


# ── ③ 幂等 ──

def test_expiry_is_idempotent(env):
    conn, ds = env
    asl_id = _asl(conn, 1, 1, 'approved', valid_to='2026-12-01')

    first = jobs.run_vendor_category_expiry(TODAY, data_source=ds)
    second = jobs.run_vendor_category_expiry(TODAY, data_source=ds)

    assert first['expired'] == [asl_id]
    assert second['expired'] == []
    assert _status(ds, asl_id) == 'expired'


# ── ④ 单行失败不阻断 ──

def test_row_failure_recorded_without_blocking_others(env, monkeypatch):
    conn, ds = env
    ok_id = _asl(conn, 1, 1, 'approved', valid_to='2026-12-01')
    bad_id = _asl(conn, 2, 2, 'approved', valid_to='2026-12-02')

    class _FlakyService(VendorCategoryService):
        def expire(self, category_id, **kwargs):
            if int(category_id) == bad_id:
                raise VendorCategoryError(
                    ERROR_INVALID_TRANSITION, '模拟迁移失败')
            return super().expire(category_id, **kwargs)

    monkeypatch.setattr(jobs, 'VendorCategoryService', _FlakyService)

    result = jobs.run_vendor_category_expiry(TODAY, data_source=ds)

    assert result['expired'] == [ok_id]
    assert result['failed'] == [{'asl_id': bad_id, 'error': '模拟迁移失败'}]
    assert _status(ds, ok_id) == 'expired'
    assert _status(ds, bad_id) == 'approved'


# ── ⑤ 调度注册 + handler ──

@pytest.mark.unit
def test_supplier_category_job_registered_in_maintenance_scheduler():
    from meta.core.maintenance_scheduler import DEFAULT_JOBS

    by_code = {job['code']: job for job in DEFAULT_JOBS}
    job = by_code['supplier_category_expiry']
    assert job['handler'] == 'supplier_category_expiry'
    assert job['schedule'] == '40 5 * * *'
    assert job['trigger_mode'] == 'cron'
    assert job['enabled'] is True


def test_expiry_handler_returns_success_envelope(env):
    conn, ds = env
    asl_id = _asl(conn, 1, 1, 'approved', valid_to='2026-12-01')
    from meta.handlers.supplier_category_handlers import (
        SupplierCategoryExpiryHandler,
    )

    result = SupplierCategoryExpiryHandler(ds).execute(
        {'as_of': TODAY.isoformat()}, {})

    assert result.success is True
    assert result.data['run_date'] == TODAY.isoformat()
    assert result.data['expired'] == [asl_id]