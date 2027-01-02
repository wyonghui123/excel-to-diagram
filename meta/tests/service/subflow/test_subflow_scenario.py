# -*- coding: utf-8 -*-
# ALLOW_SQLITE_SYNTAX: 批223 双后端化：SQLite 专有用例已显式 PG skip，保留 SQLite 基线夹具与模式断言
"""子流程（Subflow）场景测试：模板存储 → 多步执行 → 指标统计。

覆盖的业务场景（对齐 ``bo_action_api`` 里 subflow 相关分支的用法）：

  S1 采购类动作的"多步串行"子流程：建单 → 提交，后一步用前一步的别名数据（``$po.data.id``）
  S2 条件跳过：前一步返回的结果决定后一步是否执行（``skip_if``）
  S3 单步失败：整体判失败并给出 ``SUBFLOW_STEP_FAILED``，而不是静默成功
  S4 dry-run：只出计划、绝不调用动作（审计/预览场景）
  S5 模板生命周期：命名模板落库 → 列出 → 渲染参数 → 删除
  S6 运行指标：每次执行自动进 ``SubflowMetrics``，可按 subflow/action 聚合
  S7 变量替换与条件跳过的边界：字符串内嵌替换、未知别名保守不跳过
  S8 并行步组：组内动作全部执行；组内失败也走声明好的补偿
  S9 atomic 事务：全程成功才 COMMIT，中途失败 ROLLBACK 并中断后续步骤
  S10 on_error 补偿：非 atomic 也会执行补偿；补偿自身失败只记录不上抛
  S11 超时 / 重试：瞬时失败自动恢复、重试耗尽如实报失败、超时降级为失败步
  S12 嵌套模板：展开时合并 params、透传 alias；模板缺失必须显式失败

这三个模块此前覆盖率均为 0%：只被 ``bo_action_api`` 的函数内延迟导入触达。
"""
import pytest

from meta.core.error_codes import ErrorCode
from meta.services.subflow_engine import (
    StepTimeoutError,
    _call_with_timeout,
    _timeout_handler,
    eval_skip_if,
    execute_subflow,
    resolve_jinja2,
)
from meta.services.subflow_metrics import SubflowMetrics
from meta.services.subflow_template_store import SubflowTemplateStore

pytestmark = pytest.mark.unit


class _FakeRegistry:
    """最小动作注册表：记录调用并按 action_id 返回预设结果。

    ``results`` 的值可以是 dict（恒定返回），也可以是 list（按调用次序消费，
    用尽后停在最后一项，用于重试场景）；``raises`` 用于模拟动作抛异常。
    """

    def __init__(self, results=None, raises=None):
        self.calls = []
        self._results = results or {}
        self._raises = raises or {}

    def call(self, action_id, params, context):
        self.calls.append({'action_id': action_id, 'params': params, 'context': context})
        if action_id in self._raises:
            raise self._raises[action_id]
        result = self._results.get(action_id, {'success': True, 'data': {}, 'message': 'ok'})
        if isinstance(result, list):
            seen = sum(1 for c in self.calls if c['action_id'] == action_id)
            result = result[min(seen - 1, len(result) - 1)]
        return dict(result)

    @property
    def called_actions(self):
        return [c['action_id'] for c in self.calls]


class _FakeDataSource:
    """只记录事务语句的假数据源：atomic 场景不能碰真实 meta.db。"""

    def __init__(self):
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append(sql)


def _patch_datasource(monkeypatch, factory):
    import meta.core.datasource as datasource_mod

    monkeypatch.setattr(datasource_mod, 'get_data_source', factory)


@pytest.fixture(autouse=True)
def _reset_state():
    """指标与模板缓存都是类级状态，用例间必须清空。"""
    SubflowMetrics.reset()
    SubflowTemplateStore._cache.clear()
    SubflowTemplateStore._cache_meta.clear()
    yield
    SubflowMetrics.reset()


# ────────────────────────── S4 dry-run ──────────────────────────

def test_dry_run_never_calls_registry():
    registry = _FakeRegistry()
    steps = [
        {'action_id': 'create_po', 'params': {'supplier': 'S-1'}, 'as': 'po'},
        {'action_id': 'submit_po', 'use': {'po_id': '$po.data.id'}},
    ]

    ret = execute_subflow(registry, 'purchase_flow', steps, dry_run=True)

    assert ret['success'] is True
    assert ret['code'] == ErrorCode.SUBFLOW_DRY_RUN.value
    assert ret['data']['dry_run'] is True
    assert ret['data']['total_steps'] == 2
    assert [p['action_id'] for p in ret['data']['plan']] == ['create_po', 'submit_po']
    assert ret['data']['plan'][0]['would_skip'] is False
    assert registry.calls == []  # 预览绝不产生副作用


def test_empty_steps_is_business_error():
    ret = execute_subflow(_FakeRegistry(), 'empty_flow', [])

    assert ret['success'] is False
    assert ret['code'] == ErrorCode.SUBFLOW_EMPTY.value
    assert 'steps 不能为空' in ret['message']


# ──────────────────── S1 串行执行 + 别名传参 ────────────────────

def test_sequential_steps_resolve_alias_and_report_progress():
    registry = _FakeRegistry({'create_po': {'success': True, 'data': {'id': 42}, 'message': 'created'}})
    steps = [
        {'action_id': 'create_po', 'params': {'supplier': 'S-1'}, 'as': 'po'},
        {'action_id': 'submit_po', 'use': {'po_id': '$po.data.id'}},
    ]
    events = []

    ret = execute_subflow(registry, 'purchase_flow', steps,
                          progress_callback=lambda event, data: events.append((event, data)))

    assert ret['success'] is True
    assert ret['data']['succeeded'] == 2
    assert ret['data']['failed'] == 0
    assert registry.called_actions == ['create_po', 'submit_po']
    # 别名解析：$po.data.id 必须拿到 42（整串匹配时保持原类型，不做字符串化）
    assert registry.calls[1]['params']['po_id'] == 42
    # SSE 进度：start → step_start/step_complete ×2 → complete
    assert [e for e, _ in events] == [
        'start', 'step_start', 'step_complete', 'step_start', 'step_complete', 'complete']
    assert events[-1][1]['succeeded'] == 2


# ──────────────────────── S2 条件跳过 ────────────────────────

def test_skip_if_uses_previous_step_data():
    registry = _FakeRegistry({
        'check_stock': {'success': True, 'data': {'id': 7, 'skip_submit': True}, 'message': 'shortage'},
    })
    steps = [
        {'action_id': 'check_stock', 'as': 'stock', 'params': {}},
        {'action_id': 'submit_po', 'skip_if': '$stock.data.skip_submit'},
    ]

    ret = execute_subflow(registry, 'stock_check_flow', steps)

    assert ret['success'] is True
    assert ret['data']['succeeded'] == 1
    assert ret['data']['skipped'] == 1
    assert registry.called_actions == ['check_stock']  # 被跳过的那步没有调用


# ──────────────────────── S3 单步失败 ────────────────────────

def test_failed_step_marks_flow_failed():
    registry = _FakeRegistry({'submit_po': {'success': False, 'data': None, 'message': '供应商已冻结'}})
    steps = [
        {'action_id': 'create_po'},
        {'action_id': 'submit_po'},
    ]

    ret = execute_subflow(registry, 'purchase_flow', steps)

    assert ret['success'] is False
    assert ret['code'] == ErrorCode.SUBFLOW_STEP_FAILED.value
    assert ret['data']['failed'] == 1
    assert ret['data']['succeeded'] == 1
    assert ret['data']['steps'][1]['message'] == '供应商已冻结'


# ──────────────────────── S6 运行指标 ────────────────────────

def test_metrics_aggregate_by_subflow_and_action():
    ok_registry = _FakeRegistry()
    fail_registry = _FakeRegistry({'submit_po': {'success': False, 'data': None, 'message': 'boom'}})

    execute_subflow(ok_registry, 'purchase_flow', [{'action_id': 'create_po'}, {'action_id': 'submit_po'}])
    execute_subflow(fail_registry, 'purchase_flow', [{'action_id': 'create_po'}, {'action_id': 'submit_po'}])

    summary = SubflowMetrics.get_summary()
    assert summary['total_executions'] == 2
    assert summary['total_steps'] == 4
    assert summary['unique_subflows'] == 1
    assert 0 < summary['failure_rate'] < 1

    by_action = SubflowMetrics.get_by_action()
    assert set(by_action) == {'create_po', 'submit_po'}

    recent = SubflowMetrics.get_recent(limit=5)
    assert len(recent) == 2
    # get_recent 最新在前
    assert recent[0]['name'] == 'purchase_flow'
    assert recent[0]['failed'] == 1
    assert recent[-1]['failed'] == 0


def test_metrics_empty_summary_is_zeroed():
    summary = SubflowMetrics.get_summary()

    assert summary['total_executions'] == 0
    assert summary['avg_duration_ms'] == 0
    assert summary['failure_rate'] == 0


# ──────────────────── S5 模板生命周期 ────────────────────

def test_template_store_lifecycle(tmp_path, monkeypatch):
    from meta.tests import test_db_support as _tds
    if _tds.current_backend() != 'sqlite':
        pytest.skip(reason='SubflowTemplateStore 经 safe_connect 直连临时 SQLite 文件，PG profile 禁止 sqlite3 驱动')
    db_path = tmp_path / 'meta.db'
    monkeypatch.setattr(SubflowTemplateStore, '_get_db_path', staticmethod(lambda: str(db_path)))

    steps = [
        {'action_id': 'create_po', 'params': {'supplier': '{{supplier}}'}},
        {'action_id': 'submit_po'},
    ]

    saved = SubflowTemplateStore.set('po_flow', steps, description='采购下单')
    assert saved['success'] is True

    # 回读：步骤原样返回
    assert SubflowTemplateStore.get('po_flow') == steps

    listed = SubflowTemplateStore.list_templates()
    assert {'name': 'po_flow', 'description': '采购下单', 'step_count': 2} == {
        'name': listed[0]['name'],
        'description': listed[0]['description'],
        'step_count': listed[0]['step_count'],
    }

    # 占位符渲染（{{param}} 语法）
    rendered = SubflowTemplateStore.render_template('po_flow', {'supplier': 'S-001'})
    assert rendered[0]['params']['supplier'] == 'S-001'
    assert rendered[1]['action_id'] == 'submit_po'

    assert SubflowTemplateStore.delete('po_flow')['success'] is True
    assert SubflowTemplateStore.get('po_flow') is None
    assert 'po_flow' not in [t['name'] for t in SubflowTemplateStore.list_templates()]

    # 二次删除：幂等失败而不是抛异常
    again = SubflowTemplateStore.delete('po_flow')
    assert again['success'] is False
    assert '不存在' in again['message']


def test_render_unknown_template_returns_empty():
    assert SubflowTemplateStore.render_template('not_exists', {}) == []


# ─────────────── S7 变量替换 / 条件跳过的边界 ───────────────

def test_alias_interpolates_inside_strings_and_containers():
    registry = _FakeRegistry(
        {'create_po': {'success': True, 'data': {'id': 42, 'sn': 'PO-1'}, 'message': 'ok'}})
    steps = [
        {'action_id': 'create_po', 'as': 'po'},
        {'action_id': 'submit_po', 'params': {
            'note': 'from $po.data.sn',
            'ids': ['$po.data.id'],
            'meta': {'ref': '$po.data.sn'},
        }},
    ]

    ret = execute_subflow(registry, 'purchase_flow', steps, context={'tenant': 'T1'})

    assert ret['success'] is True
    params = registry.calls[1]['params']
    assert params['note'] == 'from PO-1'  # 字符串内嵌替换
    assert params['ids'] == [42]          # 列表递归 + 整串匹配保留原类型
    assert params['meta'] == {'ref': 'PO-1'}
    assert registry.calls[0]['context']['tenant'] == 'T1'  # context 透传给每一步


def test_skip_if_string_compare_and_unknown_alias():
    registry = _FakeRegistry(
        {'check_stock': {'success': True, 'data': {'status': 'SHORTAGE'}, 'message': 'ok'}})
    steps = [
        {'action_id': 'check_stock', 'as': 'stock'},
        {'action_id': 'submit_po', 'skip_if': '$stock.data.status == "SHORTAGE"'},
        {'action_id': 'notify_buyer', 'skip_if': '$ghost.data.flag'},
    ]

    ret = execute_subflow(registry, 'stock_check_flow', steps)

    assert ret['data']['skipped'] == 1
    assert 'submit_po' not in registry.called_actions
    # 引用不存在的别名 → 保守不跳过（宁可多跑一步，也不能静默丢掉动作）
    assert 'notify_buyer' in registry.called_actions


# ──────────────────── S8 并行步组 ────────────────────

def test_parallel_group_runs_all_steps_before_serial_tail():
    registry = _FakeRegistry()
    steps = [
        {'action_id': 'lock_stock', 'parallel': True, 'as': 'lock_a'},
        {'action_id': 'reserve_capacity', 'parallel': True, 'as': 'lock_b'},
        {'action_id': 'notify_buyer'},
    ]

    ret = execute_subflow(registry, 'parallel_flow', steps)

    assert ret['success'] is True
    assert ret['data']['succeeded'] == 3
    assert set(registry.called_actions) == {'lock_stock', 'reserve_capacity', 'notify_buyer'}
    # 引擎先跑串行步，再跑并行组
    assert registry.called_actions[0] == 'notify_buyer'


def test_parallel_group_failure_triggers_declared_compensation():
    registry = _FakeRegistry({'lock_stock': {'success': False, 'data': None, 'message': '库存不足'}})
    steps = [
        {'action_id': 'lock_stock', 'parallel': True,
         'on_error': {'action_id': 'release_stock', 'params': {'reason': 'lock_failed'}}},
        {'action_id': 'reserve_capacity', 'parallel': True},
    ]

    ret = execute_subflow(registry, 'parallel_flow', steps)

    assert ret['success'] is False
    assert 'release_stock' in registry.called_actions
    comp = [s for s in ret['data']['steps'] if s.get('step_index') == 'compensation']
    assert len(comp) == 1
    assert comp[0]['action_id'] == 'release_stock'
    assert comp[0]['success'] is True


# ──────────────────── S9 atomic 事务 ────────────────────

def test_atomic_rollback_when_step_fails(monkeypatch):
    ds = _FakeDataSource()
    _patch_datasource(monkeypatch, lambda *a, **k: ds)
    registry = _FakeRegistry({'submit_po': {'success': False, 'data': None, 'message': '供应商已冻结'}})
    steps = [
        {'action_id': 'create_po'},
        {'action_id': 'submit_po'},
        {'action_id': 'notify_buyer'},
    ]

    ret = execute_subflow(registry, 'purchase_flow', steps, atomic=True)

    assert ds.statements[0] == 'BEGIN IMMEDIATE TRANSACTION'
    assert ds.statements[-1] == 'ROLLBACK'
    assert ret['success'] is False
    assert ret['code'] == ErrorCode.SUBFLOW_ATOMIC_FAILED.value
    # 失败即中断：后续步骤不再执行，避免脏数据继续写入
    assert 'notify_buyer' not in registry.called_actions


def test_atomic_commit_when_all_steps_succeed(monkeypatch):
    ds = _FakeDataSource()
    _patch_datasource(monkeypatch, lambda *a, **k: ds)
    steps = [{'action_id': 'create_po'}, {'action_id': 'submit_po'}]

    ret = execute_subflow(_FakeRegistry(), 'purchase_flow', steps, atomic=True)

    assert ret['success'] is True
    assert ds.statements == ['BEGIN IMMEDIATE TRANSACTION', 'COMMIT']


def test_atomic_begin_failure_returns_error_without_running_steps(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError('database is locked')

    _patch_datasource(monkeypatch, _boom)
    registry = _FakeRegistry()

    ret = execute_subflow(registry, 'purchase_flow', [{'action_id': 'create_po'}], atomic=True)

    assert ret['success'] is False
    assert '事务启动失败' in ret['message']
    assert registry.calls == []


# ──────────────────── S10 on_error 补偿 ────────────────────

def test_on_error_compensation_runs_without_atomic():
    registry = _FakeRegistry({'create_po': {'success': False, 'data': None, 'message': '单号重复'}})
    steps = [{'action_id': 'create_po',
              'on_error': {'action_id': 'cancel_po', 'params': {'reason': 'rollback'}}}]

    ret = execute_subflow(registry, 'purchase_flow', steps)

    assert registry.called_actions == ['create_po', 'cancel_po']
    assert registry.calls[1]['params'] == {'reason': 'rollback'}
    comp = [s for s in ret['data']['steps'] if s.get('step_index') == 'compensation']
    assert comp and comp[0]['success'] is True
    assert ret['success'] is False


def test_on_error_failure_is_recorded_not_raised():
    registry = _FakeRegistry(
        {'create_po': {'success': False, 'data': None, 'message': '单号重复'}},
        raises={'cancel_po': RuntimeError('compensation service down')})

    ret = execute_subflow(registry, 'purchase_flow', [
        {'action_id': 'create_po', 'on_error': {'action_id': 'cancel_po'}},
    ])

    comp = [s for s in ret['data']['steps'] if s.get('step_index') == 'compensation']
    assert len(comp) == 1
    assert comp[0]['success'] is False
    assert '补偿失败' in comp[0]['message']
    assert ret['success'] is False


# ──────────────────── S11 超时 / 重试 ────────────────────

@pytest.mark.parametrize('backoff', ['constant', 'linear', 'exponential'])
def test_retry_recovers_after_transient_failure(backoff):
    registry = _FakeRegistry({'submit_po': [
        {'success': False, 'data': None, 'message': 'database is locked'},
        {'success': True, 'data': {'id': 9}, 'message': 'ok'},
    ]})
    steps = [{'action_id': 'submit_po',
              'retry': {'max_attempts': 3, 'backoff': backoff, 'delay': 0}}]

    ret = execute_subflow(registry, 'retry_flow', steps)

    assert ret['success'] is True
    assert len(registry.calls) == 2
    assert ret['data']['steps'][0]['data'] == {'id': 9}


def test_retry_exhausted_reports_failure():
    registry = _FakeRegistry({'submit_po': {'success': False, 'data': None, 'message': 'boom'}})

    ret = execute_subflow(registry, 'retry_flow',
                          [{'action_id': 'submit_po', 'retry': {'max_attempts': 2, 'delay': 0}}])

    assert ret['success'] is False
    assert len(registry.calls) == 2
    assert ret['code'] == ErrorCode.SUBFLOW_STEP_FAILED.value


def test_retry_swallows_exception_and_returns_message():
    registry = _FakeRegistry(raises={'submit_po': RuntimeError('gateway timeout')})

    ret = execute_subflow(registry, 'retry_flow',
                          [{'action_id': 'submit_po', 'retry': {'max_attempts': 2, 'delay': 0}}])

    assert ret['success'] is False
    assert len(registry.calls) == 2
    assert 'gateway timeout' in ret['data']['steps'][0]['message']


def test_timeout_seconds_runs_step():
    registry = _FakeRegistry()

    ret = execute_subflow(registry, 'slow_flow',
                          [{'action_id': 'rebuild_index', 'timeout_seconds': 30}])

    assert ret['success'] is True
    assert registry.called_actions == ['rebuild_index']


def test_step_timeout_becomes_failed_step(monkeypatch):
    def _raise_timeout(func, args, kwargs, timeout_seconds):
        raise StepTimeoutError('Step execution exceeded timeout')

    monkeypatch.setattr('meta.services.subflow_engine._call_with_timeout', _raise_timeout)
    registry = _FakeRegistry()

    ret = execute_subflow(registry, 'slow_flow',
                          [{'action_id': 'rebuild_index', 'timeout_seconds': 30}])

    assert ret['success'] is False
    assert '步骤超时' in ret['data']['steps'][0]['message']


def test_unexpected_exception_becomes_failed_step():
    registry = _FakeRegistry(raises={'create_po': RuntimeError('disk I/O error')})

    ret = execute_subflow(registry, 'purchase_flow', [{'action_id': 'create_po'}])

    assert ret['success'] is False
    assert '执行异常' in ret['data']['steps'][0]['message']


# ──────────────────── S12 嵌套模板展开 ────────────────────

def test_nested_template_expands_with_params_and_alias():
    registry = _FakeRegistry({'create_po': {'success': True, 'data': {'id': 88}, 'message': 'ok'}})
    templates = {'po_tpl': [{'action_id': 'create_po', 'params': {'supplier': 'S-1'}}]}
    steps = [
        {'subflow': 'po_tpl', 'params': {'note': 'urgent'}, 'as': 'po'},
        {'action_id': 'submit_po', 'use': {'po_id': '$po.data.id'}},
    ]

    ret = execute_subflow(registry, 'nested_flow', steps, templates=templates)

    assert ret['success'] is True
    assert registry.calls[0]['action_id'] == 'create_po'
    assert registry.calls[0]['params'] == {'supplier': 'S-1', 'note': 'urgent'}
    # 引用处声明的 alias 透传到展开后的子步骤，后续串行步仍可引用
    assert registry.calls[1]['params']['po_id'] == 88


def test_missing_nested_template_fails_loudly():
    registry = _FakeRegistry()

    ret = execute_subflow(registry, 'nested_flow', [{'subflow': 'not_exists'}], templates={})

    assert ret['success'] is False
    assert ret['code'] == ErrorCode.SUBFLOW_STEP_FAILED.value
    assert '不存在' in ret['data']['steps'][0]['message']
    assert registry.calls == []


# ──────────────── S13 dry-run 副作用预测 ────────────────

def test_dry_run_predicts_side_effects_per_action():
    steps = [
        {'action_id': 'create_po'},
        {'action_id': 'batch_update_price'},
        {'action_id': 'delete_draft'},
        {'action_id': 'export_audit_log'},
        {'action_id': 'query_po'},
        {'action_id': 'custom_thing'},
        {'action_id': None},
    ]

    ret = execute_subflow(_FakeRegistry(), 'preview_flow', steps, dry_run=True)

    plan = ret['data']['plan']
    assert plan[0]['side_effects'] == ['INSERT']
    assert plan[1]['side_effects'] == ['UPDATE', 'BATCH_WRITE']
    assert plan[2]['side_effects'] == ['DELETE']
    assert plan[3]['side_effects'] == ['AUDIT_LOG']
    assert plan[4]['side_effects'] == ['READ_ONLY']  # 只读动作不应被标成写
    assert plan[5]['side_effects'] == ['UNKNOWN']
    assert plan[6]['side_effects'] == []


# ────────────── S14 编排层异常兜底 ──────────────

def test_orchestration_exception_rolls_back(monkeypatch):
    ds = _FakeDataSource()
    _patch_datasource(monkeypatch, lambda *a, **k: ds)

    def _boom(*args, **kwargs):
        raise RuntimeError('orchestrator crashed')

    monkeypatch.setattr('meta.services.subflow_engine._execute_single_step', _boom)

    ret = execute_subflow(_FakeRegistry(), 'purchase_flow', [{'action_id': 'create_po'}], atomic=True)

    assert ret['success'] is False
    assert 'orchestrator crashed' in ret['message']
    assert ds.statements[-1] == 'ROLLBACK'


def test_progress_callback_failure_does_not_break_execution():
    def _bad_callback(event, data):
        raise RuntimeError('sse client gone')

    ret = execute_subflow(_FakeRegistry(), 'purchase_flow',
                          [{'action_id': 'create_po'}], progress_callback=_bad_callback)

    assert ret['success'] is True
    assert ret['data']['succeeded'] == 1


def test_step_without_action_id_is_failed_not_skipped():
    ret = execute_subflow(_FakeRegistry(), 'bad_flow', [{'params': {}}])

    assert ret['success'] is False
    assert 'action_id' in ret['data']['steps'][0]['message']


# ─────────── S15 变量引用 / 条件表达式的兜底语义 ───────────

def test_resolve_jinja2_keeps_unresolvable_placeholders():
    data = {'po': {'data': {'id': 7, 'sn': 'PO-7'}}}

    assert resolve_jinja2('PO-$po.data.sn', data) == 'PO-PO-7'
    assert resolve_jinja2('$po.data.sn / $ghost.x', data) == 'PO-7 / $ghost.x'   # 未知别名原样保留
    assert resolve_jinja2('$po.data.missing', data) == '$po.data.missing'        # key 不存在
    assert resolve_jinja2('$po.data.sn.tail', data) == '$po.data.sn.tail'        # 标量节点不再下钻
    assert resolve_jinja2('$po', data) == data['po']                             # 整串引用保留原对象
    assert resolve_jinja2(7, data) == 7                                          # 非字符串原样返回


def test_eval_skip_if_defaults_to_not_skip():
    data = {'flag': {'on': True}, 'status': {'value': 'NEW'}}

    assert eval_skip_if('', data) is False
    assert eval_skip_if('$bad syntax(', data) is False   # 表达式非法 → 保守不跳过
    assert eval_skip_if('$flag.on', data) is True        # 布尔整串引用
    assert eval_skip_if('$status.value == "NEW"', data) is True


def test_call_with_timeout_without_budget_calls_directly():
    assert _call_with_timeout(lambda: 'ok', (), {}, 0) == 'ok'

    with pytest.raises(StepTimeoutError):
        _timeout_handler(None, None)




# --- P2 PG 兼容（批 60）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    seed = request.getfixturevalue('platform_migrated_seed')
    from meta.tests import test_db_support as _p2_tds
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
