# -*- coding: utf-8 -*-
"""出站统一校验（MDM-P1 FR-5 / AC-MDM-15）。

覆盖：
1. required / unique 规则单记录求值与 schema 必填；
2. 只读（无写入、业务行不变）；
3. dispatcher 集成：不通过 → 零投递行 + disputed 证据 + 原事件 failed；
4. 重复派发不重复留证；异常事件自身不再校验（防递归）；
5. 无 force / skip / bypass 绕过入口。
"""

import inspect
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
sys.path.insert(0, PROJECT_ROOT)

from meta.core import outbound_validation
from meta.core.data_quality import DqRule
from meta.core.event_names import MDM_OUTBOUND_VALIDATION_FAILED
from meta.core.models import FieldStorage, FieldType, MetaField, MetaObject
from meta.core.outbound_validation import validate_outbound
from meta.services import change_event_dispatcher as dispatcher_module
from meta.services.change_event_dispatcher import (
    STATUS_REASON_OUTBOUND_VALIDATION,
    ChangeEventDispatcher,
)


# ─── 测试元数据 ─────────────────────────────────────────────────────────

def _field(field_id, field_type=FieldType.STRING, required=False):
    return MetaField(
        id=field_id, name=field_id, field_type=field_type,
        db_column=field_id, storage=FieldStorage.STORED,
        required=required,
    )


PARTY = MetaObject(
    id='party', name='party', table_name='parties',
    fields=[_field('id', FieldType.INTEGER), _field('name'), _field('code')],
)

_PARTY_REQUIRED = MetaObject(
    id='party', name='party', table_name='parties',
    fields=[_field('id', FieldType.INTEGER), _field('name'),
            _field('code', required=True)],
)


class _FakeDS:
    """最小数据源：只支持 find / query / insert / update。"""

    def __init__(self, records=None, counts=None):
        self.tables = {'parties': [dict(row) for row in (records or [])]}
        self.counts = counts or {}
        self.inserts = []
        self.updates = []
        self._next_id = 1000

    def find(self, table, filters=None, limit=None, order_by=None):
        rows = [dict(row) for row in self.tables.get(table, [])]
        for key, value in (filters or {}).items():
            rows = [row for row in rows if row.get(key) == value]
        return rows[:limit] if limit else rows

    def query(self, sql, params=()):
        assert sql.lstrip().upper().startswith('SELECT'), sql
        for token, rows in self.counts.items():
            if token in sql:
                return rows
        return []

    def insert(self, table, data):
        self.inserts.append((table, dict(data)))
        if table == 'change_events':
            self._next_id += 1
            row = dict(data)
            row['id'] = self._next_id
            self.tables.setdefault(table, []).append(row)
            return row['id']
        return self._next_id

    def update(self, table, row_id, data):
        self.updates.append((table, row_id, dict(data)))
        return True


def _resolver(object_type):
    if object_type == 'party':
        return _PARTY_REQUIRED
    return None


def _dq_rule(check, field='name', severity='error', params=None):
    return DqRule(
        id='r_{0}'.format(check), object='party', severity=severity,
        check=check, field=field, params=params or {},
        db_column=field, source_file='test.yaml',
    )


def _event(**overrides):
    event = {
        'id': 101, 'object_type': 'party', 'object_id': 7,
        'event_type': 'party.updated', 'uid': 'INST0001-party-7',
    }
    event.update(overrides)
    return event


# ─── 单记录校验 ─────────────────────────────────────────────────────────

def test_required_rule_blocks_empty_value():
    ds = _FakeDS(records=[{'id': 7, 'name': '', 'code': 'C1'}])
    result = validate_outbound(
        ds, _event(), rules=[_dq_rule('required')], registry_get=_resolver)
    assert result.ok is False
    assert [v.rule_id for v in result.violations] == ['r_required']
    assert result.violations[0].source == 'dq'


def test_valid_record_passes():
    ds = _FakeDS(records=[{'id': 7, 'name': '供应商甲', 'code': 'C1'}])
    result = validate_outbound(
        ds, _event(), rules=[_dq_rule('required')], registry_get=_resolver)
    assert result.ok is True
    assert result.violations == []


def test_unique_rule_blocks_duplicate():
    rule = _dq_rule('unique', field='code')
    duplicate_ds = _FakeDS(
        records=[{'id': 7, 'name': '甲', 'code': 'C1'}],
        counts={'FROM parties': [{'n': 1}]},
    )
    blocked = validate_outbound(
        duplicate_ds, _event(), rules=[rule], registry_get=_resolver)
    assert blocked.ok is False
    assert [v.rule_id for v in blocked.violations] == ['r_unique']

    clean_ds = _FakeDS(
        records=[{'id': 7, 'name': '甲', 'code': 'C1'}],
        counts={'FROM parties': [{'n': 0}]},
    )
    assert validate_outbound(
        clean_ds, _event(), rules=[rule], registry_get=_resolver).ok is True


def test_schema_required_violation():
    ds = _FakeDS(records=[{'id': 7, 'name': '甲', 'code': ''}])
    result = validate_outbound(ds, _event(), rules=[], registry_get=_resolver)
    assert result.ok is False
    assert [v.source for v in result.violations] == ['schema']
    assert result.violations[0].field == 'code'


def test_validation_is_read_only():
    records = [{'id': 7, 'name': '甲', 'code': 'C1'}]
    ds = _FakeDS(records=records)
    before = json.dumps(ds.tables, sort_keys=True, ensure_ascii=False)
    validate_outbound(
        ds, _event(), rules=[_dq_rule('required')], registry_get=_resolver)
    after = json.dumps(ds.tables, sort_keys=True, ensure_ascii=False)
    assert before == after
    assert ds.inserts == [] and ds.updates == []


def test_no_bypass_parameter():
    parameters = set(inspect.signature(validate_outbound).parameters)
    assert not parameters & {'force', 'skip', 'bypass', 'ignore'}


def test_exception_event_has_display_label():
    """UI 注册：异常事件必须有展示名（与 collab.inbound_exception 同口径）。"""
    from meta.core.change_event_types import EVENT_TYPE_LABELS

    assert MDM_OUTBOUND_VALIDATION_FAILED in EVENT_TYPE_LABELS


# ─── dispatcher 集成 ───────────────────────────────────────────────────

def _patch_validator(monkeypatch, rules):
    def _validate(ds, event, **_kwargs):
        return outbound_validation.validate_outbound(
            ds, event, rules=rules, registry_get=_resolver)

    monkeypatch.setattr(dispatcher_module, 'validate_outbound', _validate)


def _patch_publish(monkeypatch):
    from meta.services.change_notification_service import ChangeNotificationService

    def _publish(self, request):
        self.ds.insert('change_events', {
            'object_type': request.object_type,
            'object_id': request.object_id,
            'event_type': request.event_type,
            'payload': json.dumps(request.payload, ensure_ascii=False),
            'channels': json.dumps(request.channels),
            'status': 'pending',
        })
        return None

    monkeypatch.setattr(ChangeNotificationService, 'publish_event', _publish)


def _dispute_rows(ds):
    return [
        row for row in ds.tables.get('change_events', [])
        if row.get('event_type') == MDM_OUTBOUND_VALIDATION_FAILED
    ]


def test_dispatch_blocks_and_leaves_evidence(monkeypatch):
    ds = _FakeDS(records=[{'id': 7, 'name': '', 'code': 'C1'}])
    _patch_validator(monkeypatch, [_dq_rule('required')])
    _patch_publish(monkeypatch)

    stats = ChangeEventDispatcher(ds).dispatch(101, _event())

    assert stats == {'matched': 0, 'delivered': 0, 'failed': 0, 'skipped': 0}
    assert [t for t, _ in ds.inserts if t == 'notification_deliveries'] == []
    assert ('change_events', 101, {
        'status': 'failed',
        'status_reason': STATUS_REASON_OUTBOUND_VALIDATION,
    }) in ds.updates

    disputes = _dispute_rows(ds)
    assert len(disputes) == 1
    payload = json.loads(disputes[0]['payload'])
    assert payload['business_state'] == 'disputed'
    assert payload['source_event_id'] == 101
    assert payload['violations']


def test_repeated_dispatch_keeps_single_evidence(monkeypatch):
    ds = _FakeDS(records=[{'id': 7, 'name': '', 'code': 'C1'}])
    _patch_validator(monkeypatch, [_dq_rule('required')])
    _patch_publish(monkeypatch)

    dispatcher = ChangeEventDispatcher(ds)
    dispatcher.dispatch(101, _event())
    dispatcher.dispatch(101, _event())

    assert len(_dispute_rows(ds)) == 1


def test_exception_event_skips_validation(monkeypatch):
    def _boom(ds, event, **_kwargs):
        raise AssertionError('异常事件不应再次校验')

    monkeypatch.setattr(dispatcher_module, 'validate_outbound', _boom)
    ds = _FakeDS()
    event = _event(event_type=MDM_OUTBOUND_VALIDATION_FAILED)

    stats = ChangeEventDispatcher(ds).dispatch(101, event)
    assert stats['matched'] == 0
    assert ds.inserts == []
