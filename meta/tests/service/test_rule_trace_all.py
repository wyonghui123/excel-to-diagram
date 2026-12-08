# -*- coding: utf-8 -*-
"""规则判定轨迹（rule_traces）合并测试

依据: docs/specs/plan-asset-rule-model-wiring-2026-11-22.md 批次 7
      docs/specs/plan-asset-rule-model-hardening-2026-11-28.md §7.6 / §7.7
      docs/specs/spec-2026-11-09 FR-005 / FR-008 / FR-013

合并自:
  - meta/tests/service/test_rule_trace.py
  - meta/tests/service/test_rule_trace_doc_flow_nodes.py
  - meta/tests/service/test_rule_trace_inputs_snapshot.py
  - meta/tests/service/test_rule_trace_sourcing.py

覆盖:
  1. allow / block 判定落行、写入失败 fail-open、守卫接线与 RULE_TRACE_MODE 开关；
  2. RULES 登记完整性与 rule_keys / severity 映射契约；
  3. doc_flow trace 节点组增量契约（FR-013）；
  4. trace 输入快照 inputs={factors, fields, attrs, relations}（FR-008）；
  5. sourcing 场景三段 explain → scope / filter / select 形状映射（FR-005）。
"""

import os

os.environ.setdefault('ALLOW_RAW_SQL', '1')

import time

import meta.core.rule_provider as provider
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
from meta.core.rule_trace_service import RuleTraceService, _inputs_of
from meta.services.sourcing_service import SourcingResolver
from meta.services.work_order_service import (
    CONTROL_PARAM_BUDGET_CONTROL_MODE,
    CONTROL_PARAM_BUDGET_OVERRUN_TOLERANCE,
    WorkOrderError,
    WorkOrderService,
)
from meta.tests.factories._raw_sql_bridge import insert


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


# ----------------------------------------------------------------------
# 合并自 test_rule_trace_doc_flow_nodes.py
# ----------------------------------------------------------------------
DOC_FLOW_RULES = [
    {
        'rule_id': 'so_schedule_to_shipment_line',
        'source_bo': 'sales_order_schedule',
        'target_bo': 'shipment_line',
        'pool': 'unshipped_qty',
        'status': 'active',
    },
    {
        'rule_id': 'so_to_shipment',
        'source_bo': 'sales_order',
        'target_bo': 'shipment',
        'pool': 'unshipped_qty',
        'status': 'active',
    },
]

SCHEDULE_ONLY = [DOC_FLOW_RULES[0]]


def _trace(monkeypatch, rules, object_type):
    monkeypatch.setattr(provider, 'list_doc_flow_rules',
                        lambda data_source: list(rules))
    # _doc_flow 会幂等兜底建表/加列；本用例只验证节点组契约，不需要真实数据源。
    monkeypatch.setattr(provider, 'ensure_doc_flow_rule_table',
                        lambda data_source: None)
    return RuleTraceService()._doc_flow(
        object_type, object(), time.perf_counter())


def test_header_trace_adds_node_group(monkeypatch):
    node = _trace(monkeypatch, DOC_FLOW_RULES, 'sales_order')

    assert node['decision'] == 'declared'
    assert [rule['rule_id'] for rule in node['detail']['rules']] == [
        'so_to_shipment']

    group = node['detail']['node_group']
    assert group['group_id'] == 'sales_order'
    assert group['node_role'] == 'header'
    assert [item['bo'] for item in group['nodes']] == [
        'sales_order', 'sales_order_line', 'sales_order_schedule']
    assert group['outbound'][0]['target_group'] == 'shipment'


def test_header_without_direct_rule_keeps_decision(monkeypatch):
    node = _trace(monkeypatch, SCHEDULE_ONLY, 'sales_order')

    assert node['decision'] == 'not_declared'
    assert node['detail']['rules'] == []
    assert node['detail']['node_group']['group_id'] == 'sales_order'


def test_schedule_trace_keeps_rules_and_adds_group(monkeypatch):
    node = _trace(monkeypatch, DOC_FLOW_RULES, 'sales_order_schedule')

    assert node['decision'] == 'declared'
    assert [rule['rule_id'] for rule in node['detail']['rules']] == [
        'so_schedule_to_shipment_line']
    assert node['detail']['node_group']['node_role'] == 'schedule'


def test_unmodeled_object_has_no_node_group(monkeypatch):
    node = _trace(monkeypatch, DOC_FLOW_RULES, 'inventory_transaction')

    assert node['decision'] == 'not_declared'
    assert 'node_group' not in node['detail']


# ----------------------------------------------------------------------
# 合并自 test_rule_trace_inputs_snapshot.py
# ----------------------------------------------------------------------
def _default_node():
    return {
        'scenario': 'default',
        'decision': 'applied',
        'kind': 'hit',
        'factors': {
            'target_field': 'payment_terms',
            'value': 'NT30',
            'logs': [
                {'rule_id': 'd1', 'inputs': {
                    'fields': [
                        {'path': 'order_type', 'value': 'ZOR', 'source': 'data'},
                    ],
                    'attrs': [
                        {'path': 'attrs.color', 'code': 'color', 'value': 'red',
                         'source': 'value', 'definition_version': 3},
                    ],
                    'relations': [],
                }},
                {'rule_id': 'd2', 'inputs': {
                    'fields': [
                        {'path': 'order_type', 'value': 'ZOR', 'source': 'data'},
                    ],
                    'attrs': [],
                    'relations': [
                        {'path': 'self.customer', 'value': {'id': 9}},
                    ],
                }},
            ],
        },
        'detail': {'rules': []},
    }


class TestInputsOf:
    def test_default_aggregates_and_dedupes(self):
        inputs = _inputs_of(_default_node())

        assert inputs['factors'] == {}
        assert [item['path'] for item in inputs['fields']] == ['order_type']
        assert [item['path'] for item in inputs['attrs']] == ['attrs.color']
        assert inputs['attrs'][0]['definition_version'] == 3
        assert [item['path'] for item in inputs['relations']] == ['self.customer']

    def test_factors_limited_to_scenario_axes(self):
        node = {
            'scenario': 'control_parameter',
            'factors': {
                'org_id': 1, 'document_type_id': 2, 'line_type_id': 3,
                'item_group_id': 4, 'noise': 'x',
            },
        }
        inputs = _inputs_of(node)
        assert inputs['factors'] == {
            'org_id': 1, 'document_type_id': 2,
            'line_type_id': 3, 'item_group_id': 4,
        }
        assert inputs['fields'] == []

    def test_sourcing_axes(self):
        node = {
            'scenario': 'sourcing',
            'factors': {
                'dest_org_id': 1, 'item_id': 100,
                'usage': 'fulfillment', 'eval_date': '2026-10-24',
            },
        }
        assert _inputs_of(node)['factors'] == {
            'dest_org_id': 1, 'item_id': 100,
            'usage': 'fulfillment', 'eval_date': '2026-10-24',
        }

    def test_unknown_scenario_factors_empty(self):
        node = {'scenario': 'approval', 'factors': {'x': 1}}
        assert _inputs_of(node)['factors'] == {}


class TestDecoratedNode:
    def test_inputs_added_without_changing_old_fields(self):
        node = _default_node()
        decorated = RuleTraceService._decorate_steps('tr-1', [node])[0]

        assert decorated['inputs']['attrs'][0]['path'] == 'attrs.color'
        # 旧字段原样保留
        assert decorated['factors'] is node['factors']
        assert decorated['kind'] == 'hit'
        assert decorated['stage'] == 'before_save'
        assert decorated['seq'] == 1


# ----------------------------------------------------------------------
# 合并自 test_rule_trace_sourcing.py
# ----------------------------------------------------------------------
DAY = '2026-10-24'

# 最小 DDL（列名与 meta/schemas/*.yaml 的 db_column 一致）
DDL = [
    "CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " item_group_id INTEGER)",
    "CREATE TABLE item_groups (id INTEGER PRIMARY KEY AUTOINCREMENT)",
    "CREATE TABLE orgs (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " parent_id INTEGER, status TEXT)",
    "CREATE TABLE org_functions (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " org_id INTEGER, function_type TEXT, is_primary INTEGER DEFAULT 0,"
    " effective_from TEXT, effective_to TEXT)",
    "CREATE TABLE locations (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " org_id INTEGER)",
    "CREATE TABLE party_relations (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " party1_id INTEGER, party2_id INTEGER, role TEXT, status TEXT)",
    "CREATE TABLE sourcing_rules (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " code TEXT, name TEXT, rule_usage TEXT, effectivity_start TEXT,"
    " effectivity_end TEXT, status TEXT, description TEXT,"
    " created_at TEXT, updated_at TEXT)",
    "CREATE TABLE sourcing_rule_lines (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " rule_id INTEGER, seq INTEGER, source_type TEXT, source_org_id INTEGER,"
    " source_location_id INTEGER, supplier_party_id INTEGER, rank INTEGER,"
    " allocation_pct REAL, blocked INTEGER DEFAULT 0,"
    " fixed INTEGER DEFAULT 0, effectivity_start TEXT, effectivity_end TEXT,"
    " note TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE sourcing_rule_assignments (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " rule_id INTEGER, scope_type TEXT, scope_ref_id INTEGER,"
    " dest_org_id INTEGER, dest_location_id INTEGER,"
    " specificity_rank INTEGER, seq INTEGER, effectivity_start TEXT,"
    " effectivity_end TEXT, status TEXT, created_at TEXT, updated_at TEXT)",
    "CREATE TABLE sourcing_mode_policies (id INTEGER PRIMARY KEY AUTOINCREMENT,"
    " item_group_id INTEGER, item_id INTEGER, org_id INTEGER, mode TEXT,"
    " status TEXT, created_at TEXT, updated_at TEXT)",
]


@pytest.fixture()
def ds(tmp_path):
    from meta.core.sql_adapters import SQLiteAdapter

    adapter = SQLiteAdapter()
    adapter.connect(path=str(tmp_path / 'trace_sourcing.db'))
    for ddl in DDL:
        adapter.execute(ddl)
    yield adapter
    adapter.disconnect()


# ----------------------------------------------------------------------
# 造数助手
# ----------------------------------------------------------------------
def _base(ds, item_id=100, group_id=7):
    insert(ds, 'items', id=item_id, item_group_id=group_id)
    insert(ds, 'orgs', id=1, status='active')
    insert(ds, 'orgs', id=91, status='active')
    insert(ds, 'org_functions', org_id=91, function_type='inventory',
           is_primary=0, effective_from='2000-01-01', effective_to=None)


def _rule(ds, code, usage='all'):
    return insert(ds, 'sourcing_rules', code=code, name=code,
                  rule_usage=usage, effectivity_start='2020-01-01',
                  effectivity_end=None, status='active').lastrowid


def _assign(ds, rule_id, ref_id=100, rank=10):
    return insert(ds, 'sourcing_rule_assignments', rule_id=rule_id,
                  scope_type='item', scope_ref_id=ref_id, dest_org_id=1,
                  dest_location_id=None, specificity_rank=rank, seq=1,
                  effectivity_start='2020-01-01', effectivity_end=None,
                  status='active').lastrowid


def _line(ds, rule_id, seq=1, source_org_id=91, blocked=0):
    return insert(ds, 'sourcing_rule_lines', rule_id=rule_id, seq=seq,
                  source_type='internal_org', source_org_id=source_org_id,
                  source_location_id=None, supplier_party_id=None,
                  rank=1, allocation_pct=100, blocked=blocked, fixed=0,
                  effectivity_start='2020-01-01',
                  effectivity_end=None).lastrowid


def _data(**extra):
    data = {
        'item_id': 100, 'dest_org_id': 1,
        'usage': 'fulfillment', 'eval_date': DAY,
    }
    data.update(extra)
    return data


def _build(ds, data=None, dims=None):
    return RuleTraceService().build(
        'sales_order',
        data=data if data is not None else _data(),
        dims=dims,
        scenarios=['sourcing'],
        data_source=ds,
    )


def _stages(result):
    return {node['stage']: node for node in result['scenarios']}


# ----------------------------------------------------------------------
# FR-005：命中
# ----------------------------------------------------------------------
class TestSourcingTraceHit:
    def test_hit_maps_three_stages(self, ds):
        _base(ds)
        rule_id = _rule(ds, 'SRC-001')
        line_id = _line(ds, rule_id)
        _assign(ds, rule_id)

        result = _build(ds)
        nodes = result['scenarios']

        assert [node['stage'] for node in nodes] == ['scope', 'filter', 'select']
        assert [node['kind'] for node in nodes] == ['hit', 'hit', 'hit']
        assert {node['scenario'] for node in nodes} == {'sourcing'}
        assert all(node['rule_id'] == 'sourcing:SRC-001' for node in nodes)
        assert nodes[2]['decision'] == 'hit'
        assert nodes[2]['detail']['line_id'] == line_id
        assert nodes[2]['detail']['source_org_id'] == 91
        assert nodes[2]['detail']['supply_mode'] is None
        assert result['kind_counts']['hit'] == 3

    def test_consistent_with_direct_resolve(self, ds):
        _base(ds)
        rule_id = _rule(ds, 'SRC-001')
        _line(ds, rule_id)
        _assign(ds, rule_id)

        result = _build(ds)
        select = _stages(result)['select']
        direct = SourcingResolver(ds).resolve({
            'item_id': 100, 'dest_org_id': 1,
            'usage': 'fulfillment', 'date': DAY,
        })

        assert select['detail']['line_id'] == direct['line_id']
        assert select['detail']['source_org_id'] == direct['source_org_id']
        assert select['detail']['specificity_rank'] == direct['specificity_rank']
        assert select['rule_id'] == 'sourcing:%s' % direct['rule_code']

    def test_factor_snapshot_uses_sourcing_axes(self, ds):
        _base(ds)
        rule_id = _rule(ds, 'SRC-001')
        _line(ds, rule_id)
        _assign(ds, rule_id)

        result = _build(ds, data=_data(dest_location_id=5))
        select = _stages(result)['select']
        assert select['factors'] == {
            'dest_org_id': 1, 'item_id': 100,
            'usage': 'fulfillment', 'eval_date': DAY,
        }
        # 库位不是因子轴（spec FR-004），只作为可选输入使用
        assert 'dest_location_id' not in select['factors']


# ----------------------------------------------------------------------
# FR-005：未命中与淘汰原因
# ----------------------------------------------------------------------
class TestSourcingTraceMiss:
    def test_no_assignment_is_scope_miss(self, ds):
        _base(ds)

        result = _build(ds)
        nodes = _stages(result)

        assert nodes['scope']['decision'] == 'not_matched'
        assert nodes['scope']['kind'] == 'miss'
        assert nodes['scope']['skip_reason'] == 'scope_mismatch'
        assert nodes['filter']['kind'] == 'skip'
        assert nodes['select']['kind'] == 'skip'

    def test_all_lines_blocked_reports_blocked(self, ds):
        _base(ds)
        rule_id = _rule(ds, 'SRC-001')
        _line(ds, rule_id, blocked=1)
        _assign(ds, rule_id)

        result = _build(ds)
        nodes = _stages(result)

        assert nodes['scope']['kind'] == 'hit'
        assert nodes['filter']['kind'] == 'miss'
        assert nodes['filter']['skip_reason'] == 'blocked'
        assert nodes['filter']['detail']['raw_reason'] == 'blocked'
        assert nodes['select']['kind'] == 'skip'

    def test_missing_input_does_not_touch_resolver(self, ds):
        result = _build(ds, data={'org_id': 1})
        nodes = _stages(result)

        assert [node['kind'] for node in result['scenarios']] == [
            'skip', 'skip', 'skip']
        assert nodes['scope']['skip_reason'] == 'invalid_input'

    def test_invalid_usage_reports_invalid_input(self, ds):
        _base(ds)

        result = _build(ds, data=_data(usage='bogus'))
        nodes = _stages(result)

        assert nodes['scope']['kind'] == 'skip'
        assert nodes['scope']['skip_reason'] == 'invalid_input'
