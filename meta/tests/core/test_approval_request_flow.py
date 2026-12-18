# -*- coding: utf-8 -*-
"""核心：审批请求生命周期（CAS）单测。

覆盖：正常推进 + 业务回写 / 幂等 / 不存在 / 非法状态 / 禁止态 /
并发落空后重读 / 自定义结果主键。

种子 DML 走 `factories._raw_sql_bridge`（测试正文禁裸 SQL，见 conftest 守卫）。
"""

import pytest

from meta.core.approval_request_flow import apply
from meta.tests import test_db_support as _tds
from meta.tests.factories._raw_sql_bridge import insert, update
from meta.tests.test_db_support import _AdapterCompatConnection

TABLE = 'demo_requests'
NOT_FOUND = 'DEMO_REQUEST_NOT_FOUND'
INVALID = 'DEMO_REQUEST_STATE_INVALID'


@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn(tmp_path):
    connection = _AdapterCompatConnection(_tds.make_ds(tmp_path, 'approval_flow.db'))
    connection.execute(
        'CREATE TABLE {0} ('
        ' id INTEGER PRIMARY KEY, tenant_id INTEGER NOT NULL, '
        ' status TEXT NOT NULL, note TEXT, updated_at TEXT)'.format(TABLE))
    yield connection
    connection.close()


def _seed(conn, status='DRAFT', tenant_id=1, request_id=1):
    insert(conn, TABLE, id=request_id, tenant_id=tenant_id, status=status,
           note=None, updated_at='2026-01-01 00:00:00')


def _status(conn, request_id=1):
    return conn.execute(
        'SELECT status FROM {0} WHERE id=?'.format(TABLE), (request_id,)
    ).fetchone()[0]


def test_apply_advances_status_and_merges_callbacks(conn):
    _seed(conn)
    seen = []

    def _on_success(conn_, previous):
        seen.append(previous)
        return {'echo': previous}

    result = apply(
        conn, TABLE, 1, 1, ('DRAFT',), 'SUBMITTED',
        extra_set=('note=?',), extra_params=('first-submit',),
        on_success=_on_success,
        not_found_code=NOT_FOUND, invalid_state_code=INVALID)

    assert result == {
        'request_id': 1,
        'new_status': 'SUBMITTED',
        'already_applied': False,
        'echo': 'DRAFT',
    }
    assert seen == ['DRAFT']
    assert _status(conn) == 'SUBMITTED'
    note = conn.execute('SELECT note FROM {0} WHERE id=1'.format(TABLE)).fetchone()[0]
    assert note == 'first-submit'


def test_apply_is_idempotent_and_skips_business_callback(conn):
    _seed(conn, status='APPROVED')
    calls = []

    result = apply(
        conn, TABLE, 1, 1, ('SUBMITTED',), 'APPROVED',
        on_success=lambda _c, _p: calls.append('success') or {},
        on_already_applied=lambda _c: {'recalculated': False},
        not_found_code=NOT_FOUND, invalid_state_code=INVALID)

    assert result['already_applied'] is True
    assert result['recalculated'] is False
    assert result['new_status'] == 'APPROVED'
    assert calls == []


def test_apply_reports_not_found_across_tenants(conn):
    _seed(conn, tenant_id=2)
    with pytest.raises(ValueError) as exc:
        apply(conn, TABLE, 1, 1, ('DRAFT',), 'SUBMITTED',
              not_found_code=NOT_FOUND)
    assert str(exc.value) == NOT_FOUND


def test_apply_rejects_invalid_source_status(conn):
    _seed(conn, status='CANCELLED')
    with pytest.raises(ValueError) as exc:
        apply(conn, TABLE, 1, 1, ('DRAFT',), 'SUBMITTED',
              not_found_code=NOT_FOUND, invalid_state_code=INVALID)
    assert str(exc.value) == '{0}: CANCELLED'.format(INVALID)
    assert _status(conn) == 'CANCELLED'


def test_apply_honours_forbidden_status_before_generic_invalid(conn):
    _seed(conn, status='APPROVED')
    with pytest.raises(ValueError) as exc:
        apply(conn, TABLE, 1, 1, ('SUBMITTED',), 'CANCELLED',
              forbidden={'APPROVED': 'DEMO_CANCEL_FORBIDDEN: 已通过不可取消'},
              not_found_code=NOT_FOUND, invalid_state_code=INVALID)
    assert str(exc.value) == 'DEMO_CANCEL_FORBIDDEN: 已通过不可取消'
    assert _status(conn) == 'APPROVED'


class _RacingConn:
    """模拟并发：CAS 前把状态推进到目标值，使本次 UPDATE 落空。"""

    def __init__(self, inner, target):
        self._inner = inner
        self._target = target

    def execute(self, sql, params=()):
        if sql.startswith('UPDATE'):
            update(self._inner, TABLE, {'id': 1}, status=self._target)
        return self._inner.execute(sql, params)


def test_apply_reloads_when_cas_loses_race(conn):
    _seed(conn)
    raced = _RacingConn(conn, 'SUBMITTED')
    calls = []

    result = apply(
        raced, TABLE, 1, 1, ('DRAFT',), 'SUBMITTED',
        on_success=lambda _c, _p: calls.append('success') or {},
        on_already_applied=lambda _inner: {'recovered': True},
        not_found_code=NOT_FOUND, invalid_state_code=INVALID)

    assert result['already_applied'] is True
    assert result['recovered'] is True
    assert calls == []
    assert _status(conn) == 'SUBMITTED'


def test_apply_supports_custom_id_field(conn):
    _seed(conn)
    result = apply(conn, TABLE, 1, 1, ('DRAFT',), 'SUBMITTED',
                   id_field='appeal_id',
                   not_found_code=NOT_FOUND, invalid_state_code=INVALID)
    assert result['appeal_id'] == 1
    assert 'request_id' not in result


def test_apply_returns_callbacks_none_safely(conn):
    _seed(conn, status='SUBMITTED')
    # 目标状态已达成且未声明辅助回读：结果保持最小三键
    result = apply(conn, TABLE, 1, 1, ('SUBMITTED',), 'SUBMITTED',
                   not_found_code=NOT_FOUND, invalid_state_code=INVALID)
    assert result == {
        'request_id': 1,
        'new_status': 'SUBMITTED',
        'already_applied': True,
    }