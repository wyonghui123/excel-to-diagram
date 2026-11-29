# -*- coding: utf-8 -*-
"""规则判定轨迹（rule_traces）测试

依据: docs/specs/plan-asset-rule-model-wiring-2026-11-22.md 批次 7
      docs/specs/plan-asset-rule-model-hardening-2026-11-28.md §7.6 / §7.7

覆盖:
  1. allow 判定落一行；
  2. block 判定落一行（含违规码）；
  3. 写入失败 fail-open（不抛、不阻断业务）；
  4. 守卫接线：阻断时轨迹落行且错误 details 带 trace_id；
  5. RULE_TRACE_MODE 开关（off / block_only）；
  6. RULES 登记完整性（WO_* / ST_* 全覆盖，CASE_* 仅关闭门禁码）。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

pytestmark = pytest.mark.unit

from meta.core.asset_rule_codes import (
    WO_OVER_BUDGET,
    WO_OVER_BUDGET_APPROVAL_REQUIRED,
    RULES,
)
from meta.core.rule_keys import control_parameter_key, split_key, state_machine_key
from meta.core.rule_scenarios import SOURCES
from meta.core.rule_trace import (
    decision_for,
    trace_blocked,
    trace_code,
    trace_rule,
)
from meta.services.work_order_service import (
    CONTROL_PARAM_BUDGET_CONTROL_MODE,
    CONTROL_PARAM_BUDGET_OVERRUN_TOLERANCE,
    WorkOrderError,
    WorkOrderService,
)


class _FakeDS:
    """最小数据源：只记录 insert，验证 payload。"""

    def __init__(self, fail: bool = False):
        self.rows = []
        self.fail = fail

    def insert(self, table, data):
        if self.fail:
            raise RuntimeError('insert boom')
        self.rows.append((table, dict(data)))
        return len(self.rows)


def test_trace_rule_writes_allow_row():
    ds = _FakeDS()
    trace_rule(ds, trace_id='t-allow', rule_key='state_machine:work_order_operation',
               object_type='work_order', object_id=7, decision='allow',
               inputs={'pending_count': 0})

    assert len(ds.rows) == 1
    table, payload = ds.rows[0]
    assert table == 'rule_traces'
    assert payload['trace_id'] == 't-allow'
    assert payload['decision'] == 'allow'
    assert payload['object_id'] == 7
    assert payload['inputs_json'] == '{"pending_count": 0}'
    assert payload['created_at']


def test_trace_rule_writes_block_row():
    ds = _FakeDS()
    trace_rule(ds, trace_id='t-block', rule_key='state_machine:case.close',
               object_type='case', object_id=3, decision='block',
               violation_code='CASE_CLOSE_OPEN_WORK_ORDER',
               message='存在未完成工单', actor='tester')

    _, payload = ds.rows[0]
    assert payload['decision'] == 'block'
    assert payload['violation_code'] == 'CASE_CLOSE_OPEN_WORK_ORDER'
    assert payload['actor'] == 'tester'
    assert payload['message'] == '存在未完成工单'


def test_trace_rule_fail_open_when_insert_raises():
    ds = _FakeDS(fail=True)
    # 不抛异常即通过；返回 None 表示未落行
    assert trace_rule(ds, trace_id='t-fail', rule_key='state_machine:case.close',
                      decision='block') is None


def test_guard_block_writes_trace_and_error_has_trace_id():
    ds = _FakeDS()
    svc = object.__new__(WorkOrderService)
    svc.ds = ds

    def _param(code, default=None, dims=None):
        if code == CONTROL_PARAM_BUDGET_CONTROL_MODE:
            return 'block'
        if code == CONTROL_PARAM_BUDGET_OVERRUN_TOLERANCE:
            return 0.0
        return default

    svc._rule_parameter_with_dims = _param
    svc._budget_limit = lambda work_order_id, amount: (
        100.0, 150.0, 'work_order', {'budget_override_task_id': None})
    svc._task_status = lambda task_id=None: None
    svc._ensure_budget_task = lambda work_order_id, actor=None: 'T-BUDGET'

    with pytest.raises(WorkOrderError) as info:
        svc._assert_budget(1, 10.0, 'tester', trace_id='trace-guard-1')

    assert info.value.details['trace_id'] == 'trace-guard-1'
    _, payload = ds.rows[-1]
    assert payload['trace_id'] == 'trace-guard-1'
    assert payload['decision'] == 'block'
    assert payload['violation_code'] == WO_OVER_BUDGET_APPROVAL_REQUIRED
    assert payload['rule_key'] == control_parameter_key(
        CONTROL_PARAM_BUDGET_CONTROL_MODE)


def test_trace_mode_off_skips_write(monkeypatch):
    monkeypatch.setenv('RULE_TRACE_MODE', 'off')
    ds = _FakeDS()
    assert trace_rule(ds, trace_id='t-off', rule_key='state_machine:work_order',
                      decision='block') is None
    assert ds.rows == []


def test_trace_mode_block_only_skips_non_block(monkeypatch):
    monkeypatch.setenv('RULE_TRACE_MODE', 'block_only')
    ds = _FakeDS()
    assert trace_rule(ds, trace_id='t-a', rule_key='state_machine:work_order',
                      decision='allow') is None
    trace_rule(ds, trace_id='t-b', rule_key='state_machine:work_order',
               decision='block')
    assert len(ds.rows) == 1
    assert ds.rows[0][1]['decision'] == 'block'


def test_trace_mode_invalid_falls_back_to_full(monkeypatch):
    monkeypatch.setenv('RULE_TRACE_MODE', 'nonsense')
    ds = _FakeDS()
    trace_rule(ds, trace_id='t-f', rule_key='state_machine:work_order',
               decision='allow')
    assert len(ds.rows) == 1


def _module_codes():
    """模块内「名称 == 值」的全大写字符串常量（规则码 / 字典类型码）。"""
    import meta.core.asset_rule_codes as mod
    return {name: value for name, value in vars(mod).items()
            if name.isupper() and isinstance(value, str) and value == name}


def test_all_work_order_and_state_codes_registered():
    codes = {value for name, value in _module_codes().items()
             if name.startswith(('WO_', 'ST_', 'PRODUCTION_'))}
    missing = sorted(codes - set(RULES))
    assert not missing, '未登记的规则码: %s' % missing


def test_case_rules_limited_to_close_gates():
    """CASE_* 只允许关闭/迁移门禁码进 RULES，其余保持错误响应码语义。"""
    expected = {
        'CASE_CLOSE_OPEN_WORK_ORDER', 'CASE_EVIDENCE_REQUIRED',
        'CASE_CLOSE_CODE_REQUIRED', 'CASE_TRANSITION_INVALID',
        'CASE_VERIFICATION_REQUIRED',
    }
    assert {code for code in RULES if code.startswith('CASE_')} == expected


def test_rules_entries_complete():
    for code, meta in RULES.items():
        assert meta.get('rule_key'), code
        parsed = split_key(meta['rule_key'])
        assert parsed is not None, (code, meta['rule_key'])
        assert parsed[0] in SOURCES, (code, parsed[0])
        assert meta.get('severity') in ('block', 'warn', 'info'), code
        assert meta.get('message'), code


def test_rules_keys_go_through_rule_keys_helpers():
    """S1：RULES 的规则键必须由 rule_keys 生成，不得出现字面量前缀。"""
    import inspect

    import meta.core.asset_rule_codes as mod

    assert state_machine_key('work_order.close') == 'state_machine:work_order.close'
    assert split_key(state_machine_key('work_order.close')) == (
        'state_machine', 'work_order.close')
    source = inspect.getsource(mod)
    assert "'state_machine:" not in source
    assert "'control_parameter:" not in source


def test_decision_for_maps_severity_tiers():
    """S2：severity 三档 → decision 值域的唯一映射。"""
    assert decision_for('block') == 'block'
    assert decision_for('warn') == 'override'
    assert decision_for('info') == 'allow'
    with pytest.raises(ValueError):
        decision_for('fatal')


def test_trace_code_uses_rules_and_maps_warn_to_override():
    ds = _FakeDS()
    trace_code(ds, code=WO_OVER_BUDGET, trace_id='t-warn', object_id=9,
               inputs={'amount': 120})

    _, payload = ds.rows[0]
    assert payload['rule_key'] == RULES[WO_OVER_BUDGET]['rule_key']
    assert payload['decision'] == 'override'
    assert payload['violation_code'] == WO_OVER_BUDGET
    assert payload['message'] == RULES[WO_OVER_BUDGET]['message']
    assert payload['trace_id'] == 't-warn'


def test_trace_code_rejects_unregistered_code():
    with pytest.raises(KeyError):
        trace_code(_FakeDS(), code='NOT_A_RULE', trace_id='t-x')


def test_rules_keys_are_module_constants():
    """禁止在 RULES 里写裸字符串键（新增必须先登记常量）。"""
    known = set(_module_codes().values())
    assert set(RULES) <= known


def test_trace_blocked_skips_unregistered_code():
    """U1 契约：未登记规则码静默跳过——不写行、不抛错。"""
    ds = _FakeDS()
    assert trace_blocked(ds, code='NOT_A_RULE', trace_id='t-x') is None
    assert ds.rows == []


def test_trace_blocked_writes_block_row_with_parameter():
    """U1 契约：block 补写透传参数/输入，decision 恒为 block。"""
    ds = _FakeDS()
    trace_blocked(ds, code=WO_OVER_BUDGET, trace_id='t-blk',
                  object_type='work_order', object_id=7,
                  parameter_code='budget_control_mode',
                  parameter_value='block', inputs={'amount': 120})

    table, payload = ds.rows[0]
    assert table == 'rule_traces'
    assert payload['decision'] == 'block'
    assert payload['parameter_code'] == 'budget_control_mode'
    assert payload['parameter_value'] == 'block'
    assert payload['object_id'] == 7
