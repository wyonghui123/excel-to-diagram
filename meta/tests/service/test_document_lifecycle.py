# -*- coding: utf-8 -*-
"""[C3 2026-11-21] DocumentLifecycleService：9 步管线各 1 用例（含钩子缺省）。"""
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.unit

from contextlib import contextmanager

from meta.core.document_lifecycle import (
    STEP_AUDIT,
    STEP_GUARD,
    STEP_LOAD,
    STEP_POST,
    STEP_VALIDATE,
    DocumentLifecycleService,
    LifecycleHooks,
)
from meta.core.models import (
    MetaDocumentProfile, MetaObject, RuleType, registry)

BO = 'lifecycle_demo'
LINE_BO = 'lifecycle_demo_line'


class _FakeDS:
    """只实现 9 步用到的 3 个方法（find_by_id / find / update）。"""

    def __init__(self, header=None, lines=None):
        self.header = header
        self.lines = lines or []
        self.updates = []

    def find_by_id(self, table, id_value):
        return dict(self.header) if self.header else None

    def find(self, table_name, filters=None, **kwargs):
        return [dict(row) for row in self.lines]

    def update(self, table_name, id_value, data):
        self.updates.append((table_name, id_value, dict(data)))
        return True


class _FakePosting:
    def __init__(self):
        self.calls = []

    def post(self, entries, source, **kwargs):
        self.calls.append((entries, source))
        return {'created': len(entries)}


class _FakeAudit:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def log(self, **kwargs):
        if self.fail:
            raise RuntimeError('audit down')
        self.calls.append(kwargs)
        return True


class _EmptyEngine:
    """声明式校验替身：返回空报告（避免真实引擎依赖 YAML 规则）。"""

    def execute_rules(self, *args, **kwargs):
        return SimpleNamespace(results=[])


class _StateRule:
    """鸭子类型状态迁移规则（state_machine_guard 只按属性读取）。"""

    rule_type = RuleType.STATE_TRANSITION
    state_field = 'status'
    from_states = ['draft']
    to_state = 'posted'


@pytest.fixture()
def demo_object():
    header_obj = MetaObject(
        id=BO, name=BO, table_name='lifecycle_demo',
        document_profile=MetaDocumentProfile(
            number_field='demo_no',
            state_field='status',
            posting_state='posted',
            line_object=LINE_BO,
            line_parent_field='demo_id',
            line_sequence_field='line_no',
            snapshot_fields=['demo_no'],
        ))
    line_obj = MetaObject(id=LINE_BO, name=LINE_BO,
                          table_name='lifecycle_demo_line')
    registry.register(header_obj)
    registry.register(line_obj)
    try:
        yield header_obj
    finally:
        registry.unregister(BO)
        registry.unregister(LINE_BO)


def _header(**overrides):
    header = {'id': 1, 'demo_no': 'D0001', 'status': 'draft'}
    header.update(overrides)
    return header


def _lines():
    return [
        {'id': 11, 'demo_id': 1, 'line_no': 2, 'item_id': 201, 'qty': 3},
        {'id': 12, 'demo_id': 1, 'line_no': 1, 'item_id': 202, 'qty': 5},
    ]


def _service(ds, **kwargs):
    kwargs.setdefault('rule_engine', _EmptyEngine())
    return DocumentLifecycleService(ds, **kwargs)


def test_load_returns_header_and_sorted_lines(demo_object):
    ds = _FakeDS(header=_header(), lines=_lines())
    result = _service(ds).confirm(BO, 1, actor='u1')
    assert result.success is True
    assert result.step == STEP_AUDIT
    assert [line['line_no'] for line in result.lines] == [1, 2]


def test_load_missing_header_stops_at_load(demo_object):
    result = _service(_FakeDS()).confirm(BO, 999)
    assert result.success is False
    assert result.step == STEP_LOAD
    assert result.error_code == 'LOAD_NOT_FOUND'


def test_validate_hook_error_blocks(demo_object):
    def validate(header, lines):
        return [{'level': 'ERROR', 'message': '行数量必须大于 0'}]

    result = _service(_FakeDS(header=_header(), lines=_lines())) \
        .confirm(BO, 1, hooks=LifecycleHooks(validate=validate))
    assert result.success is False
    assert result.step == STEP_VALIDATE
    assert result.error_code == 'VALIDATION_FAILED'


def test_guard_rejects_illegal_transition(demo_object):
    demo_object.rules = [_StateRule()]
    ds = _FakeDS(header=_header(status='confirmed'), lines=_lines())
    result = _service(ds).confirm(BO, 1)
    assert result.success is False
    assert result.step == STEP_GUARD
    assert result.error_code == 'GUARD_REJECTED'


def test_compute_hook_writes_header(demo_object):
    def compute(header, lines):
        header['total_qty'] = sum(float(line['qty']) for line in lines)

    ds = _FakeDS(header=_header(), lines=_lines())
    result = _service(ds).confirm(
        BO, 1, hooks=LifecycleHooks(compute=compute))
    assert result.success is True
    assert result.header['total_qty'] == 8.0


def test_post_declared_primitive_creates_entries(demo_object):
    demo_object.doc_effect = {
        'posting': {'event_key': 'lifecycle_demo:{id}:post',
                    'primitives': [{'name': 'inventory_in'}]}}
    posting = _FakePosting()
    ds = _FakeDS(header=_header(), lines=_lines())

    def posting_params(header, lines):
        return {'transaction_type': 'RCV_TO', 'direction': 'in',
                'transaction_date': '2026-11-21', 'org_id': 1,
                'location_id': 2, 'remark': '生命周期确认'}

    result = _service(ds, posting_service=posting).confirm(
        BO, 1, hooks=LifecycleHooks(posting_params=posting_params))
    assert result.success is True
    assert len(result.entries) == 2
    assert posting.calls[0][1]['source_event_key'] == 'lifecycle_demo:1:post'
    assert result.posting['created'] == 2


def test_post_unknown_primitive_stops_at_post(demo_object):
    demo_object.doc_effect = {
        'posting': {'primitives': [{'name': 'no_such_primitive'}]}}
    result = _service(_FakeDS(header=_header(), lines=_lines())) \
        .confirm(BO, 1)
    assert result.success is False
    assert result.step == STEP_POST
    assert result.error_code == 'POSTING_DECLARATION_ERROR'


def test_transition_persists_state_and_computed_fields(demo_object):
    ds = _FakeDS(header=_header(total_qty=0), lines=_lines())

    def compute(header, lines):
        header['total_qty'] = 8

    result = _service(ds).confirm(
        BO, 1, hooks=LifecycleHooks(compute=compute))
    assert result.success is True
    assert ds.updates == [('lifecycle_demo', 1,
                           {'total_qty': 8, 'status': 'posted'})]
    assert result.step == STEP_AUDIT


def test_edges_resolve_pools_and_qty_basis(demo_object, monkeypatch):
    from meta.core import doc_flow_registry
    monkeypatch.setattr(doc_flow_registry, 'get_pools',
                        lambda bo: ('billing',))
    ds = _FakeDS(header=_header(), lines=_lines())
    result = _service(ds).confirm(
        BO, 1, hooks=LifecycleHooks(qty_basis=lambda line: line['qty'] * 2))
    assert result.pools == ['billing']
    assert result.quantities == [10.0, 6.0]


def test_snapshot_freezes_declared_fields(demo_object):
    ds = _FakeDS(header=_header(), lines=_lines())
    result = _service(ds).confirm(BO, 1)
    assert result.success is True
    assert result.snapshot == {'demo_no': 'D0001'}


def test_audit_written_and_failure_stops(demo_object):
    audit = _FakeAudit()
    ok = _service(_FakeDS(header=_header(), lines=_lines()),
                  audit_service=audit).confirm(BO, 1, actor='u9')
    assert ok.success is True
    assert ok.audit_written is True
    assert audit.calls[0]['action'] == 'confirm'

    result = _service(_FakeDS(header=_header(), lines=_lines()),
                      audit_service=_FakeAudit(fail=True)).confirm(BO, 1)
    assert result.success is False
    assert result.step == STEP_AUDIT
    assert result.error_code == 'AUDIT_FAILED'


def test_hooks_are_optional(demo_object):
    """钩子全缺省时仍走完 9 步（无 posting / 无过渡字段也成功）。"""
    ds = _FakeDS(header=_header(), lines=_lines())
    result = _service(ds, posting_service=_FakePosting()).confirm(BO, 1)
    assert result.success is True
    assert result.step == STEP_AUDIT


class _DomainError(Exception):
    """领域异常：携带 rule 错误码，验证管线透传。"""

    def __init__(self, message, rule=''):
        super().__init__(message)
        self.message = message
        self.rule = rule


def test_post_hook_runs_and_returns_payload(demo_object):
    """[TP-13] 第 5 钩子 post 优先于声明式 posting，参数合并 actor。"""
    calls = []

    def post(header, lines, params):
        calls.append(dict(params))
        return {'lines': [{'line_no': line['line_no']} for line in lines]}

    ds = _FakeDS(header=_header(), lines=_lines())
    result = _service(ds).confirm(
        BO, 1, actor='u7',
        hooks=LifecycleHooks(posting_params=lambda h, l: {'org_id': 1},
                             post=post))
    assert result.success is True
    assert calls == [{'actor': 'u7', 'org_id': 1}]
    assert result.posting == {'lines': [{'line_no': 1}, {'line_no': 2}]}
    assert result.entries == []


def test_post_hook_failure_rolls_back_via_transaction(demo_object):
    """[TP-13] post 抛错 → 管线事务回滚、错误码透传、原始异常保留。"""
    committed = []
    rolled_back = []

    class _TxDS(_FakeDS):
        @contextmanager
        def transaction(self):
            try:
                yield self
            except Exception:
                rolled_back.append(True)
                raise
            else:
                committed.append(True)

    def post(header, lines, params):
        raise _DomainError('库存不足', rule='DEMO_STOCK')

    ds = _TxDS(header=_header(), lines=_lines())
    result = _service(ds).confirm(BO, 1, hooks=LifecycleHooks(post=post))
    assert result.success is False
    assert result.step == STEP_POST
    assert result.error_code == 'DEMO_STOCK'
    assert isinstance(result.cause, _DomainError)
    assert rolled_back == [True]
    assert committed == []
    assert ds.updates == []
