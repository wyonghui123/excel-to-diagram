# -*- coding: utf-8 -*-
"""单据生命周期合并测试：9 步确认管线 / 确认骨架 / 审批委托接线。

合并覆盖三块（原三个文件已由本文件取代）：
  ① DocumentLifecycleService 9 步管线（加载 / 校验 / 状态守卫 / 计算 / 过账 /
     迁移 / 边 / 快照 / 审计 + 钩子缺省）；
  ② Confirmation 确认骨架（顺序 / 事务 / 幂等 / 失败语义）；
  ③ 审批委托接线（委托不改写 executor_candidates，建单不写第二份委托事实）。
"""

import json
import os
from contextlib import contextmanager
from types import SimpleNamespace
from meta.tests import test_db_support as _tds
from meta.tests.test_db_support import _AdapterCompatConnection
import tempfile
from pathlib import Path

def _p2_mem_conn():
    return _AdapterCompatConnection(
        _tds.make_ds(Path(tempfile.mkdtemp(prefix='p2_')), 'mem.db'))
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.document_confirmation import (
    Confirmation,
    ConfirmationStateError,
)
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
from meta.services.approval_task_service import ApprovalTaskService

# ===========================================================================
# ① DocumentLifecycleService：9 步管线各 1 用例（含钩子缺省）
# ===========================================================================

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

    def post_entries(self, entries, source, **kwargs):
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


def test_guard_rejects_illegal_transition(demo_object, monkeypatch):
    # 迁移边唯一来源 = 统一状态图（DTBO-01/02）：桩状态机经 get_state_machine 提供
    machine = SimpleNamespace(state_field='status', rules=[_StateRule()])
    monkeypatch.setattr(
        'meta.core.state_machine_loader.get_state_machine',
        lambda object_id, state_field='status': machine
        if object_id == BO and state_field == 'status' else None)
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


# ===========================================================================
# ② 确认骨架：顺序、事务、幂等与失败语义
# ===========================================================================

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


# ===========================================================================
# ③ 审批委托接线（on-behalf 口径：建单不写第二份委托事实）
# ===========================================================================

_SCHEMA = """
CREATE TABLE purchase_orders (
    id INTEGER PRIMARY KEY, order_no TEXT, org_id INTEGER, document_type_id INTEGER,
    status TEXT, approval_status TEXT, gross_amount REAL, net_amount REAL
);
CREATE TABLE tasks (
    id TEXT PRIMARY KEY, code TEXT UNIQUE, title TEXT NOT NULL, type TEXT NOT NULL,
    status TEXT NOT NULL, priority TEXT, app_id TEXT, executor_type TEXT NOT NULL,
    assign_policy TEXT, executor_candidates TEXT, executor_config TEXT,
    inputs TEXT, doc_ref TEXT, doc_ref_type TEXT, doc_ref_id TEXT,
    created_by TEXT, created_at TEXT, attempt INTEGER
);
CREATE TABLE task_delegations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delegator TEXT NOT NULL, delegate TEXT NOT NULL,
    scope_type TEXT NOT NULL DEFAULT 'any', scope_value TEXT,
    effective_from TEXT, effective_to TEXT,
    status TEXT NOT NULL DEFAULT 'active', reason TEXT,
    created_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE users (username TEXT PRIMARY KEY, status TEXT);
"""


class _MemDS:
    def __init__(self, conn):
        self.conn = conn

    def query(self, sql, params=None):
        cur = self.conn.execute(sql, list(params or []))
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def execute(self, sql, params=None):
        return self.conn.execute(sql, list(params or []))


@pytest.fixture
def conn():
    connection = _p2_mem_conn()
    connection.executescript(_SCHEMA)
    yield connection
    connection.close()


@pytest.fixture
def ds(conn):
    return _MemDS(conn)


def _insert_order(conn, order_id=1):
    conn.execute(
        'INSERT INTO purchase_orders (id, order_no, org_id, document_type_id, '
        'status, approval_status, gross_amount) '
        "VALUES (?, 'PO-202611-000001', 1, 1, 'draft', 'not_required', 12000.0)",
        [order_id])


def _insert_delegation(conn, delegation_id=1, delegator='manager', delegate='alice',
                       scope_type='any', scope_value=None,
                       effective_from=None, effective_to=None, status='active'):
    conn.execute(
        'INSERT INTO task_delegations (id, delegator, delegate, scope_type, '
        'scope_value, effective_from, effective_to, status) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        [delegation_id, delegator, delegate, scope_type, scope_value,
         effective_from, effective_to, status])


def _snapshot(approver='manager', stage_no=1, step_no=1):
    return {
        'policy_code': 'PO_AMOUNT',
        'steps': [{
            'step_no': step_no,
            'stage_no': stage_no,
            'approver_type': 'user',
            'approver_ref': approver,
            'approve_mode': 'any',
            'action_type': 'approve',
        }],
    }


def _created_task(ds, task_id):
    return ds.query('SELECT * FROM tasks WHERE id = ?', [task_id])[0]


def test_active_delegation_does_not_rewrite_candidates(conn, ds):
    """有效委托不参与建单取人：候选池仍是策略解析出的原审批人。"""
    _insert_order(conn)
    _insert_delegation(conn)
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']
    assert 'delegation' not in json.loads(row['executor_config'])


def test_expired_delegation_has_no_effect_on_candidates(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, effective_to='2020-01-01')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']


def test_scope_mismatch_has_no_effect_on_candidates(conn, ds):
    _insert_order(conn)
    _insert_delegation(conn, scope_type='doc_ref_type', scope_value='sales_order')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']


def test_missing_delegation_table_does_not_block_creation(conn, ds):
    """委托表缺失（未迁移）是 fail-open：建单照常，候选池不变。"""
    _insert_order(conn)
    conn.execute('DROP TABLE task_delegations')
    task_id = ApprovalTaskService(ds).create_task(
        'purchase_order', 1, policy_snapshot=_snapshot(), actor='tester')

    row = _created_task(ds, task_id)
    assert json.loads(row['executor_candidates']) == ['manager']

@pytest.fixture(autouse=True)
def _tenant_ctx():
    from meta.core.tenant_context import tenant_scope
    with tenant_scope(1):
        yield
