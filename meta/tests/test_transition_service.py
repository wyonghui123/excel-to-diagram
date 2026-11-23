# -*- coding: utf-8 -*-
"""[P3-3 2026-11-23] TransitionService 单元测试：CAS + 状态事件统一投递。"""
import pytest

from meta.core import bo_status_event
from meta.core.event_outbox import EventContractRegistry
from meta.core.transition_engine import Transition
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.tests.shared import transition_event_fixtures as fixtures

BO_ID = 'demo'
TABLE = fixtures.DEMO_TABLE
TRANSITIONS = (Transition(object_type=BO_ID, action='submit',
                          from_states=('draft',), to_state='submitted'),)


class _Decl:
    """最小 events.publish 声明（与 app.yaml 解析结果同形）。"""

    name = 'bo.status_changed'
    entity = BO_ID
    trigger = 'after_update'
    condition = ''
    payload = ('status', 'code')
    state_field = 'status'


@pytest.fixture()
def conn(monkeypatch):
    # 测试库没有 YAML 注册表，放行 demo 表名（生产路径仍由校验器兜底）
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    connection = fixtures.new_connection()
    yield connection
    connection.close()


def _registry():
    registry = EventContractRegistry()
    registry.register_publish('demo_app', _Decl())
    return registry


class _CustomDecl:
    """自定义业务事件（非 bo.status_changed）：条件命中才投递。"""

    name = 'demo_submitted'
    entity = BO_ID
    trigger = 'after_update'
    condition = "status == 'submitted'"
    payload = ('code',)
    state_field = 'status'


def _custom_registry(condition="status == 'submitted'"):
    decl = type('Decl', (_CustomDecl,), {'condition': condition})
    registry = EventContractRegistry()
    registry.register_publish('demo_app', decl())
    return registry


def _service(connection):
    return TransitionService(connection, BO_ID, TABLE, transitions=TRANSITIONS)


def test_apply_updates_status_and_emits_contract_event(conn, monkeypatch):
    monkeypatch.setattr(bo_status_event, '_contract_registry', _registry)
    monkeypatch.setattr(bo_status_event, '_app_id_for', lambda bo_id: 'demo_app')

    result = _service(conn).apply('submit', 1, from_state='draft')

    assert result['to_state'] == 'submitted'
    assert fixtures.status_of(conn) == 'submitted'
    rows = fixtures.outbox_rows(conn)
    assert len(rows) == 1
    event_name, source_app, entity, entity_id, payload = rows[0]
    assert event_name == 'bo.status_changed'
    assert (source_app, entity, entity_id) == ('demo_app', BO_ID, 1)
    assert '"from_status": "draft"' in payload
    assert '"to_status": "submitted"' in payload
    assert '"code": "D1"' in payload


def test_apply_without_contract_skips_event(conn, monkeypatch):
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)

    _service(conn).apply('submit', 1, from_state='draft')

    assert fixtures.status_of(conn) == 'submitted'
    assert fixtures.outbox_count(conn) == 0


def test_apply_cas_conflict_raises_and_emits_nothing(conn, monkeypatch):
    monkeypatch.setattr(bo_status_event, '_contract_registry', _registry)
    monkeypatch.setattr(bo_status_event, '_app_id_for', lambda bo_id: 'demo_app')

    with pytest.raises(TransitionConflict):
        _service(conn).apply('submit', 1, from_state='counting')

    assert fixtures.status_of(conn) == 'draft'
    assert fixtures.outbox_count(conn) == 0


def test_unmatched_action_rejected_before_write(conn):
    with pytest.raises(TransitionConflict):
        _service(conn).apply('approve', 1, from_state='draft')

    assert fixtures.status_of(conn) == 'draft'


def test_apply_emits_custom_contract_event_when_condition_matches(conn, monkeypatch):
    monkeypatch.setattr(bo_status_event, '_contract_registry', _custom_registry)
    monkeypatch.setattr(bo_status_event, '_app_id_for', lambda bo_id: 'demo_app')

    _service(conn).apply('submit', 1, from_state='draft')

    rows = fixtures.outbox_rows(conn)
    assert len(rows) == 1
    event_name, _source_app, _entity, entity_id, payload = rows[0]
    assert event_name == 'demo_submitted'
    assert entity_id == 1
    assert '"code": "D1"' in payload


def test_custom_contract_event_skipped_when_condition_false(conn, monkeypatch):
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        lambda: _custom_registry("status == 'closed'"))
    monkeypatch.setattr(bo_status_event, '_app_id_for', lambda bo_id: 'demo_app')

    _service(conn).apply('submit', 1, from_state='draft')

    assert fixtures.status_of(conn) == 'submitted'
    assert fixtures.outbox_count(conn) == 0
