# -*- coding: utf-8 -*-
"""[v443 2026-12-03] 战略合同定时作业契约测试（§8.9 / AC-12）。

覆盖:
  · run_expiry：只处理已过期 published 合同、updated_at_column=None、
    单合同失败记 SC_EXPIRY_STATE_INVALID 不影响整批；
  · run_reminders：按 renewal_remind_days 过滤、产出 days_left、无触达渠道；
  · run_auto_renew：auto_renew=true 才续约、成功/失败分流、不自动发布。
"""

from datetime import date

import pytest

from meta.core.contract_errors import ContractError, ContractErrorCode
from meta.jobs import strategic_contract_jobs as jobs


class FakeDS:
    def __init__(self, *, expiry=None, reminders=None, renew=None):
        self.expiry = list(expiry or [])
        self.reminders = list(reminders or [])
        self.renew = list(renew or [])
        self.queries = []

    def query(self, sql, params=None):
        text = ' '.join(sql.lower().split())
        self.queries.append((text, list(params or [])))
        if 't.is_auto_renew = 1' in text:
            return list(self.renew)
        if 't.renewal_remind_days' in text:
            return list(self.reminders)
        if 'from contracts where status in' in text:
            return list(self.expiry)
        raise AssertionError('unexpected query: ' + sql)


def test_run_expiry_expires_due_contracts(monkeypatch):
    ds = FakeDS(expiry=[{'id': 1, 'contract_no': 'SC-001',
                         'status': 'published', 'effective_to': '2026-11-30'}])
    calls = []
    monkeypatch.setattr(
        jobs, 'apply_state',
        lambda *a, **k: calls.append((a, k)))

    result = jobs.run_expiry(date(2026, 12, 3), data_source=ds)

    assert result['expired'] == [{'contract_id': 1, 'contract_no': 'SC-001'}]
    assert result['failed'] == []
    assert calls[0][0] == (ds, 'contract', 'contracts', 'expire', 1)
    assert calls[0][1]['updated_at_column'] is None
    assert calls[0][1]['record']['contract_no'] == 'SC-001'
    assert ds.queries[0][1] == ['2026-12-03']
    assert "'published', 'on_hold'" in ds.queries[0][0]


def test_run_expiry_records_failure_without_aborting(monkeypatch):
    ds = FakeDS(expiry=[{'id': 1, 'contract_no': 'SC-001'},
                        {'id': 2, 'contract_no': 'SC-002'}])

    def fake_apply_state(ds_, object_type, table, action, record_id,
                         record=None, updated_at_column=None):
        if record_id == 1:
            raise ContractError(ContractErrorCode.EXPIRY_STATE_INVALID,
                                '状态已变更')

    monkeypatch.setattr(jobs, 'apply_state', fake_apply_state)

    result = jobs.run_expiry(date(2026, 12, 3), data_source=ds)

    assert result['expired'] == [{'contract_id': 2,
                                  'contract_no': 'SC-002'}]
    assert result['failed'][0]['contract_id'] == 1
    assert result['failed'][0]['code'] == 'SC_EXPIRY_STATE_INVALID'


def test_run_reminders_filters_by_remind_days():
    ds = FakeDS(reminders=[
        {'id': 1, 'contract_no': 'SC-001', 'effective_to': '2026-12-10',
         'owner_id': 9, 'renewal_remind_days': 60},
        {'id': 2, 'contract_no': 'SC-002', 'effective_to': '2027-06-30',
         'owner_id': 9, 'renewal_remind_days': 30},
    ])

    result = jobs.run_reminders(date(2026, 12, 3), data_source=ds)

    assert result['reminders'] == [{
        'contract_id': 1, 'contract_no': 'SC-001',
        'effective_to': '2026-12-10', 'days_left': 7,
        'remind_days': 60, 'owner_id': 9,
    }]
    assert ds.queries[0][1] == ['2026-12-03']


def test_run_reminders_returns_empty_when_none_due():
    ds = FakeDS(reminders=[
        {'id': 2, 'contract_no': 'SC-002', 'effective_to': '2027-06-30',
         'owner_id': 9, 'renewal_remind_days': 30},
    ])
    result = jobs.run_reminders(date(2026, 12, 3), data_source=ds)
    assert result['reminders'] == []


def test_run_auto_renew_generates_drafts(monkeypatch):
    ds = FakeDS(renew=[{'id': 1, 'contract_no': 'SC-001'},
                       {'id': 2, 'contract_no': 'SC-002'}])
    calls = []

    class FakeActions:
        def __init__(self, data_source):
            assert data_source is ds

        def renew(self, contract_id):
            calls.append(contract_id)
            if contract_id == 2:
                raise ContractError(ContractErrorCode.RENEWAL_STATE_INVALID,
                                    '不可续约')
            return {'old_contract_id': contract_id, 'new_contract_id': 101,
                    'contract_no': 'SC-101', 'status': 'renewed'}

    monkeypatch.setattr(jobs, 'StrategicContractActions', FakeActions)

    result = jobs.run_auto_renew(date(2026, 12, 3), data_source=ds)

    assert [c['old_contract_id'] for c in result['renewed']] == [1]
    assert result['failed'][0]['contract_id'] == 2
    assert result['failed'][0]['code'] == 'SC_RENEWAL_STATE_INVALID'
    assert calls == [1, 2]
    assert ds.queries[0][1] == ['2026-12-03']


def test_run_auto_renew_swallows_unexpected_errors(monkeypatch):
    ds = FakeDS(renew=[{'id': 1}])

    class BoomActions:
        def __init__(self, data_source):
            pass

        def renew(self, contract_id):
            raise RuntimeError('boom')

    monkeypatch.setattr(jobs, 'StrategicContractActions', BoomActions)

    result = jobs.run_auto_renew(date(2026, 12, 3), data_source=ds)
    assert result['renewed'] == []
    assert result['failed'][0]['code'] == 'SC_RENEWAL_FAILED'


# ---------------------------------------------------------------- handlers

from meta.handlers.strategic_contract_handlers import (  # noqa: E402
    ContractAutoRenewHandler,
    ContractExpiryHandler,
    ContractObligationOverdueHandler,
    ContractRenewalReminderHandler,
)


def test_run_obligation_overdue_delegates_to_service(monkeypatch):
    ds = object()
    seen = {}

    class FakeObligationService:
        def __init__(self, data_source=None):
            seen['ds'] = data_source

        def run_overdue(self, now):
            seen['now'] = now
            return {'run_date': str(now), 'scanned': 1, 'changed': 1,
                    'obligations': [{'obligation_id': 5, 'contract_id': 1}],
                    'failed': []}

    monkeypatch.setattr(
        'meta.services.strategic_contract_obligation.'
        'ContractObligationService', FakeObligationService)

    result = jobs.run_obligation_overdue(date(2026, 12, 3), data_source=ds)

    assert seen == {'ds': ds, 'now': date(2026, 12, 3)}
    assert result['changed'] == 1
    assert result['obligations'] == [{'obligation_id': 5, 'contract_id': 1}]


def test_obligation_overdue_handler_dispatch(monkeypatch):
    monkeypatch.setattr(jobs, 'run_obligation_overdue',
                        lambda as_of, data_source=None: {'changed': 0})
    result = ContractObligationOverdueHandler().execute(
        {'as_of': '2026-12-03'}, {'data_source': object()})
    assert result.success is True
    assert result.data == {'changed': 0}


def test_expiry_handler_invokes_job_with_as_of(monkeypatch):
    seen = {}

    def fake(as_of, data_source=None):
        seen['as_of'] = as_of
        seen['ds'] = data_source
        return {'expired': [], 'failed': []}

    monkeypatch.setattr(jobs, 'run_expiry', fake)
    ds = object()
    result = ContractExpiryHandler().execute({'as_of': '2026-12-03'},
                                             {'data_source': ds})

    assert result.success is True
    assert seen == {'as_of': '2026-12-03', 'ds': ds}
    assert result.data == {'expired': [], 'failed': []}


def test_reminder_and_auto_renew_handlers_dispatch(monkeypatch):
    monkeypatch.setattr(jobs, 'run_reminders',
                        lambda as_of, data_source=None: {'reminders': []})
    monkeypatch.setattr(jobs, 'run_auto_renew',
                        lambda as_of, data_source=None: {'renewed': []})
    ctx = {'data_source': object()}

    assert ContractRenewalReminderHandler().execute({}, ctx).data == {
        'reminders': []}
    assert ContractAutoRenewHandler().execute({}, ctx).data == {'renewed': []}


def test_handler_requires_data_source():
    result = ContractExpiryHandler().execute({}, {})
    assert result.success is False
    assert 'data_source' in result.error


def test_handler_converts_batch_exception(monkeypatch):
    def boom(as_of, data_source=None):
        raise RuntimeError('boom')

    monkeypatch.setattr(jobs, 'run_auto_renew', boom)
    result = ContractAutoRenewHandler().execute({}, {'data_source': object()})

    assert result.success is False
    assert result.error == 'boom'


def test_strategic_contract_jobs_registered_in_scheduler():
    from meta.core.maintenance_scheduler import DEFAULT_JOBS

    by_code = {job['code']: job for job in DEFAULT_JOBS}
    for code, cron in (('contract_expiry', '20 2 * * *'),
                       ('contract_renewal_reminder', '30 2 * * *'),
                       ('contract_auto_renew', '40 2 * * *'),
                       ('contract_obligation_overdue', '50 2 * * *')):
        assert by_code[code]['handler'] == code
        assert by_code[code]['schedule'] == cron
        assert by_code[code]['enabled'] is True
        assert by_code[code]['trigger_mode'] == 'cron'