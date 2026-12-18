# -*- coding: utf-8 -*-
"""质量闸门与放行授权单测（T8 / W3）。

覆盖 spec §17.13.5-b/c 与 §17.11.3：
  · 领料 / 消耗 / 发货要求 unrestricted（QUALITY_HOLD）
  · 调拨 / 盘点 / 报废 FREE_PASS
  · 状态变更转可用：accepted 检验 or override 授权（403 / 400 / 200）
"""

import sqlite3

import pytest

pytestmark = pytest.mark.unit

from meta.services import quality_gate_service as gate
from meta.services.quality_decision import QualityError
from meta.tests.shared.quality_fixtures import (
    QUALITY_TABLES,
    insert_inspection,
    seed_quality_fixture,
    set_batch_quality_status,
)
from meta.tests.shared.schema_subset import create_tables
from meta.tests import test_db_support as _tds


@pytest.fixture(autouse=True)
def _p2_tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield


@pytest.fixture()
def conn():
    connection = _tds.new_compat_conn()
    create_tables(connection, QUALITY_TABLES)
    seed_quality_fixture(connection)
    connection.commit()
    yield connection
    connection.close()


# ── 状态读取 ────────────────────────────────────────────────────────

def test_quality_status_of_reads_batch_and_serial(conn):
    assert gate.quality_status_of(conn, batch_id=1) == 'unrestricted'
    assert gate.quality_status_of(conn, serial_id=1) == 'unrestricted'


def test_quality_status_of_missing_raises_not_found(conn):
    with pytest.raises(QualityError) as exc:
        gate.quality_status_of(conn, batch_id=999)
    assert exc.value.code == 'QUALITY_NOT_FOUND'


# ── 出库 / 投料 / 发货闸门 ──────────────────────────────────────────

@pytest.mark.parametrize('action', ['issue', 'consume', 'ship'])
def test_releasable_actions_allow_unrestricted(conn, action):
    gate.assert_quality_releasable(conn, action=action, batch_id=1)


@pytest.mark.parametrize('status', ['inspection', 'blocked'])
@pytest.mark.parametrize('action', ['issue', 'consume', 'ship'])
def test_releasable_actions_block_non_unrestricted(conn, status, action):
    set_batch_quality_status(conn, status)
    with pytest.raises(QualityError) as exc:
        gate.assert_quality_releasable(conn, action=action, batch_id=1)
    assert exc.value.code == 'QUALITY_HOLD'
    assert exc.value.status == 409
    assert exc.value.details['quality_status'] == status


@pytest.mark.parametrize('action', sorted(gate.FREE_PASS))
@pytest.mark.parametrize('status', ['inspection', 'blocked'])
def test_free_pass_actions_ignore_quality_status(conn, status, action):
    set_batch_quality_status(conn, status)
    gate.assert_quality_releasable(conn, action=action, batch_id=1)


# ── 状态变更转可用授权 ──────────────────────────────────────────────

def test_transfer_to_unrestricted_without_evidence_rejected(conn):
    set_batch_quality_status(conn, 'inspection')
    with pytest.raises(QualityError) as exc:
        gate.assert_status_transfer_allowed(
            conn, 'inspection', 'unrestricted', batch_id=1)
    assert exc.value.code == 'QUALITY_OVERRIDE_FORBIDDEN'
    assert exc.value.status == 403


def test_transfer_override_requires_reason(conn):
    with pytest.raises(QualityError) as exc:
        gate.assert_status_transfer_allowed(
            conn, 'blocked', 'unrestricted', reason='短', batch_id=1,
            has_override=True)
    assert exc.value.code == 'QUALITY_OVERRIDE_REASON_REQUIRED'
    assert exc.value.status == 400


def test_transfer_override_with_reason_allowed(conn):
    evidence = gate.assert_status_transfer_allowed(
        conn, 'blocked', 'unrestricted', reason='MRB 让步放行',
        batch_id=1, has_override=True)
    assert evidence == 'override'


def test_transfer_allowed_by_accepted_inspection(conn):
    insert_inspection(conn, status='accepted', batch_id=1)
    evidence = gate.assert_status_transfer_allowed(
        conn, 'inspection', 'unrestricted', batch_id=1)
    assert evidence == 'accepted_inspection'


def test_transfer_allowed_by_accepted_serial_inspection(conn):
    insert_inspection(conn, inspection_no='QIN-202611-900002', status='accepted',
                      batch_id=None, serial_id=1)
    assert gate.has_accepted_inspection(conn, serial_id=1) is True
    assert gate.has_accepted_inspection(conn, batch_id=1) is False


def test_transfer_to_tighter_status_needs_no_release(conn):
    assert gate.assert_status_transfer_allowed(
        conn, 'unrestricted', 'inspection', batch_id=1) == 'no_release_needed'
    assert gate.assert_status_transfer_allowed(
        conn, 'unrestricted', 'blocked', batch_id=1) == 'no_release_needed'


def test_transfer_invalid_status_rejected(conn):
    with pytest.raises(QualityError) as exc:
        gate.assert_status_transfer_allowed(
            conn, 'inspection', 'unknown', batch_id=1)
    assert exc.value.code == 'QUALITY_STATE_INVALID'
