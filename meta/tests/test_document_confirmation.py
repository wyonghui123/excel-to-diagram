# -*- coding: utf-8 -*-
"""[A 2026-11-24] 确认骨架：顺序、事务、幂等与失败语义。"""
import pytest

pytestmark = pytest.mark.unit

from meta.core.document_confirmation import (
    Confirmation,
    ConfirmationStateError,
)


class _Transaction:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        self.log.append('begin')
        return self

    def __exit__(self, exc_type, exc, tb):
        self.log.append('rollback' if exc_type else 'commit')
        return False


class _DataSource:
    def __init__(self):
        self.log = []

    def transaction(self):
        return _Transaction(self.log)


def _confirm(ds, **overrides):
    params = {
        'record_id': 1,
        'to_status': 'posted',
        'load': lambda: {'id': 1, 'status': 'draft'},
    }
    params.update(overrides)
    return Confirmation(ds, params.pop('record_id'), params.pop('to_status'),
                        params.pop('load'), **params)


def test_replay_short_circuits_without_transaction():
    ds = _DataSource()
    seen = []

    outcome = _confirm(
        ds,
        load=lambda: {'id': 1, 'status': 'posted'},
        replay=lambda row: {'already': True},
        work=lambda row, ctx: seen.append('work'),
    ).run()

    assert outcome.replayed is True
    assert outcome.payload == {'already': True}
    assert ds.log == []
    assert seen == []


def test_missing_replay_raises_state_error():
    with pytest.raises(ConfirmationStateError):
        _confirm(_DataSource(), load=lambda: {'id': 1, 'status': 'posted'}).run()


def test_from_status_gate_uses_error_factory():
    class _Boom(Exception):
        pass

    with pytest.raises(_Boom) as caught:
        _confirm(
            _DataSource(),
            load=lambda: {'id': 1, 'status': 'cancelled'},
            from_status=('draft',),
            error=lambda message, current: _Boom('{0}|{1}'.format(message, current)),
        ).run()

    assert 'cancelled' in str(caught.value)


def test_hooks_run_in_declared_order():
    ds = _DataSource()
    order = []

    outcome = _confirm(
        ds,
        precheck=lambda row: order.append('precheck') or {'ctx': 1},
        work=lambda row, ctx: order.append('work') or {'result': ctx},
        apply_status=lambda row, ctx: order.append('status'),
        after_write=lambda row, result: order.append('after_write'),
        after_commit=lambda row, result: order.append('after_commit'),
    ).run()

    assert order == ['precheck', 'work', 'status', 'after_write', 'after_commit']
    assert ds.log == ['begin', 'commit']
    assert outcome.work == {'result': {'ctx': 1}}


def test_failure_rolls_back_and_skips_after_commit():
    ds = _DataSource()
    seen = []

    def _fail(row, context):
        raise RuntimeError('boom')

    with pytest.raises(RuntimeError):
        _confirm(ds, work=_fail,
                 after_commit=lambda row, result: seen.append('after')).run()

    assert ds.log == ['begin', 'rollback']
    assert seen == []


def test_after_write_runs_before_commit():
    ds = _DataSource()
    seen = []

    _confirm(ds, after_write=lambda row, result: seen.append('write')).run()

    assert ds.log == ['begin', 'commit']
    assert seen == ['write']
