# -*- coding: utf-8 -*-
"""子流程（Subflow）场景测试：模板存储 → 多步执行 → 指标统计。

覆盖的业务场景（对齐 ``bo_action_api`` 里 subflow 相关分支的用法）：

  S1 采购类动作的"多步串行"子流程：建单 → 提交，后一步用前一步的别名数据（``$po.data.id``）
  S2 条件跳过：前一步返回的结果决定后一步是否执行（``skip_if``）
  S3 单步失败：整体判失败并给出 ``SUBFLOW_STEP_FAILED``，而不是静默成功
  S4 dry-run：只出计划、绝不调用动作（审计/预览场景）
  S5 模板生命周期：命名模板落库 → 列出 → 渲染参数 → 删除
  S6 运行指标：每次执行自动进 ``SubflowMetrics``，可按 subflow/action 聚合

这三个模块此前覆盖率均为 0%：只被 ``bo_action_api`` 的函数内延迟导入触达。
"""
import pytest

from meta.core.error_codes import ErrorCode
from meta.services.subflow_engine import execute_subflow
from meta.services.subflow_metrics import SubflowMetrics
from meta.services.subflow_template_store import SubflowTemplateStore

pytestmark = pytest.mark.unit


class _FakeRegistry:
    """最小动作注册表：记录调用并按 action_id 返回预设结果。"""

    def __init__(self, results=None):
        self.calls = []
        self._results = results or {}

    def call(self, action_id, params, context):
        self.calls.append({'action_id': action_id, 'params': params, 'context': context})
        result = self._results.get(action_id, {'success': True, 'data': {}, 'message': 'ok'})
        return dict(result)

    @property
    def called_actions(self):
        return [c['action_id'] for c in self.calls]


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
