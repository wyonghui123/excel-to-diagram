# -*- coding: utf-8 -*-
"""资质复审任务生成（HCM 资质合规 P0-2 §3.2 / §5.2）。

覆盖：
1. 已过期 + 法定资质 → block 任务，持有状态置 expired；
2. 30 天窗口内 + 续期规则 → renew 任务，持有状态置 expiring；
3. 90 天窗口内无续期规则 → remind 任务；
4. 90 天窗口外 / 无到期日 → 不建任务、不改状态；
5. 幂等：同持有同任务类型已有在途任务 → 跳过；
6. revoked / suspended → 不参与扫描。
"""

import os
import sys

import pytest


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core.table_name_validator import register_table_name
from meta.services.qualification_recertification_service import (
    generate_recertification_tasks,
)


@pytest.fixture
def ds(tmp_path):
    from meta.tests import test_db_support as _tds
    adapter = _tds.new_compat_conn()
    _create_tables(adapter)
    return adapter


def _create_tables(ds):
    ds.execute("""CREATE TABLE IF NOT EXISTS qualification_defs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1,
        code TEXT,
        name TEXT,
        is_legally_required INTEGER DEFAULT 0,
        renewal_rule TEXT)""")
    ds.execute("""CREATE TABLE IF NOT EXISTS qualification_holdings (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1,
        person_id INTEGER,
        qualification_code TEXT,
        status TEXT,
        issue_date TEXT,
        expiry_date TEXT,
        next_review_date TEXT,
        created_at TEXT,
        updated_at TEXT)""")
    ds.execute("""CREATE TABLE IF NOT EXISTS recertification_tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tenant_id INTEGER DEFAULT 1,
        holding_id INTEGER,
        due_date TEXT,
        task_type TEXT,
        status TEXT,
        created_by TEXT,
        created_at TEXT,
        updated_at TEXT)""")
    for table in ('qualification_defs', 'qualification_holdings',
                  'recertification_tasks'):
        register_table_name(table)


def _seed_def(ds, code, legally_required=0, renewal_rule=None):
    ds.insert('qualification_defs', {
        'tenant_id': 1, 'code': code, 'name': code,
        'is_legally_required': legally_required, 'renewal_rule': renewal_rule,
    })


def _seed_holding(ds, code, expiry_date=None, next_review_date=None,
                  status='valid', holding_id=None):
    row = {
        'tenant_id': 1, 'person_id': 100, 'qualification_code': code,
        'status': status, 'expiry_date': expiry_date,
        'next_review_date': next_review_date,
    }
    if holding_id is not None:
        row['id'] = holding_id
    ds.insert('qualification_holdings', row)


def _tasks(ds):
    return ds.query(
        'SELECT * FROM recertification_tasks ORDER BY id ASC')


def _status(ds, holding_id):
    return ds.query(
        'SELECT status FROM qualification_holdings WHERE id = ?',
        [holding_id])[0]['status']


def test_expired_legally_required_creates_block(ds):
    _seed_def(ds, 'forklift_license', legally_required=1)
    _seed_holding(ds, 'forklift_license', expiry_date='2026-01-31',
                  holding_id=1)

    result = generate_recertification_tasks(
        ds, as_of='2026-12-07')

    assert result['created'] == 1
    assert result['status_updated'] == 1
    tasks = _tasks(ds)
    assert [(t['holding_id'], t['task_type'], t['status']) for t in tasks] == [
        (1, 'block', 'open')]
    assert tasks[0]['due_date'] == '2026-01-31'
    assert tasks[0]['created_by'] == 'system'
    assert _status(ds, 1) == 'expired'


def test_expiring_within_remind_window_creates_renew(ds):
    _seed_def(ds, 'electrician_cert', renewal_rule='exam')
    _seed_holding(ds, 'electrician_cert', expiry_date='2026-12-31',
                  holding_id=2)

    result = generate_recertification_tasks(
        ds, as_of='2026-12-07', remind_days=30)

    assert result['created'] == 1
    assert _tasks(ds)[0]['task_type'] == 'renew'
    assert _status(ds, 2) == 'expiring'


def test_within_expiring_window_without_renewal_rule_creates_remind(ds):
    _seed_def(ds, 'safety_training')
    _seed_holding(ds, 'safety_training', expiry_date='2027-02-01',
                  holding_id=3)  # 距 2026-12-07 为 56 天，落在 90 天窗口

    result = generate_recertification_tasks(ds, as_of='2026-12-07')

    assert result['created'] == 1
    assert _tasks(ds)[0]['task_type'] == 'remind'
    assert _status(ds, 3) == 'expiring'


def test_outside_expiring_window_does_nothing(ds):
    _seed_def(ds, 'safety_training')
    _seed_holding(ds, 'safety_training', expiry_date='2027-06-30',
                  holding_id=4)

    result = generate_recertification_tasks(ds, as_of='2026-12-07')

    assert result['created'] == 0
    assert result['status_updated'] == 0
    assert _tasks(ds) == []
    assert _status(ds, 4) == 'valid'


def test_next_review_date_used_when_expiry_missing(ds):
    _seed_def(ds, 'annual_review')
    _seed_holding(ds, 'annual_review', next_review_date='2026-12-20',
                  holding_id=5)

    result = generate_recertification_tasks(ds, as_of='2026-12-07')

    assert result['created'] == 1
    assert _tasks(ds)[0]['due_date'] == '2026-12-20'


def test_generation_is_idempotent(ds):
    _seed_def(ds, 'electrician_cert', renewal_rule='exam')
    _seed_holding(ds, 'electrician_cert', expiry_date='2026-12-31',
                  holding_id=6)

    first = generate_recertification_tasks(ds, as_of='2026-12-07')
    second = generate_recertification_tasks(ds, as_of='2026-12-07')

    assert first['created'] == 1
    assert second['created'] == 0
    assert second['skipped'] == 1
    assert len(_tasks(ds)) == 1


def test_revoked_and_suspended_are_not_scanned(ds):
    _seed_def(ds, 'forklift_license', legally_required=1)
    _seed_holding(ds, 'forklift_license', expiry_date='2026-01-31',
                  status='revoked', holding_id=7)
    _seed_holding(ds, 'forklift_license', expiry_date='2026-01-31',
                  status='suspended', holding_id=8)

    result = generate_recertification_tasks(ds, as_of='2026-12-07')

    assert result['scanned'] == 0
    assert _tasks(ds) == []
    assert _status(ds, 7) == 'revoked'
    assert _status(ds, 8) == 'suspended'


def test_holding_without_due_date_is_ignored(ds):
    _seed_def(ds, 'unbounded_qualification')
    _seed_holding(ds, 'unbounded_qualification', holding_id=9)

    result = generate_recertification_tasks(ds, as_of='2026-12-07')

    assert result['scanned'] == 1
    assert result['created'] == 0
    assert _tasks(ds) == []