# -*- coding: utf-8 -*-
"""[P3-2 2026-11-23] 状态迁移声明引擎单元测试（纯文件解析，无 DB）。"""
import pytest

from meta.core import transition_engine as engine


def _write(path, text):
    path.write_text(text, encoding='utf-8')
    return path


def test_loads_single_file(tmp_path):
    _write(tmp_path / 'a.yaml', """
id: demo
transitions:
  - action: submit
    from: [draft]
    to: submitted
""")
    result = engine.load_transitions(tmp_path)
    assert list(result) == ['demo']
    transition = result['demo'][0]
    assert transition.action == 'submit'
    assert transition.from_states == ('draft',)
    assert transition.to_state == 'submitted'


def test_skips_file_without_transitions(tmp_path):
    _write(tmp_path / 'b.yaml', 'id: plain\nname: 普通对象\n')
    assert engine.load_transitions(tmp_path) == {}


def test_unknown_key_raises(tmp_path):
    _write(tmp_path / 'c.yaml', """
id: demo
transitions:
  - action: submit
    from: [draft]
    to: submitted
    guard_typo: true
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_missing_action_raises(tmp_path):
    _write(tmp_path / 'd.yaml', """
id: demo
transitions:
  - from: [draft]
    to: submitted
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_empty_from_raises(tmp_path):
    _write(tmp_path / 'e.yaml', """
id: demo
transitions:
  - action: submit
    from: []
    to: submitted
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_duplicate_from_action_raises(tmp_path):
    _write(tmp_path / 'f.yaml', """
id: demo
transitions:
  - action: submit
    from: [draft]
    to: submitted
  - action: submit
    from: [draft]
    to: approved
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_same_action_from_different_states_is_legal(tmp_path):
    _write(tmp_path / 'g.yaml', """
id: demo
transitions:
  - action: cancel
    from: [draft, submitted]
    to: cancelled
""")
    transitions = engine.load_transitions(tmp_path)['demo']
    assert engine.find_transition('demo', 'draft', 'cancel', transitions).to_state == 'cancelled'
    assert engine.find_transition('demo', 'submitted', 'cancel', transitions).to_state == 'cancelled'


def test_find_transition_returns_none_for_unknown_edge():
    transitions = [engine.Transition(
        object_type='demo', action='post', from_states=('draft',), to_state='posted')]
    assert engine.find_transition('demo', 'posted', 'post', transitions) is None


def test_find_transition_loads_from_dir(tmp_path):
    _write(tmp_path / 'h.yaml', """
id: demo
transitions:
  - action: post
    from: [draft]
    to: posted
""")
    assert engine.find_transition('demo', 'draft', 'post', schema_dir=tmp_path).to_state == 'posted'


def test_validate_schema_flags_unknown_state():
    transitions = [engine.Transition(
        object_type='demo', action='submit', from_states=('draft',),
        to_state='ghost', source='demo[0]')]
    problems = engine.validate_schema('demo', transitions, ['draft', 'submitted'])
    assert problems and 'ghost' in problems[0]


def test_real_schema_delivery_edges_load():
    """真实 schema 目录必须能被引擎无损加载（delivery 是首个声明 transitions 的对象）。"""
    result = engine.load_transitions()
    assert 'delivery' in result
    edge = engine.find_transition('delivery', 'draft', 'release', result['delivery'])
    assert edge is not None and edge.to_state == 'released'


# ── [D14-08 2026-12-15] registry.reload 必须使 transition 签名/解析缓存失效 ──

_DEMO_SCHEMA_TMPL = """
id: demo
name: 演示对象
fields:
  - id: id
    type: integer
    primary_key: true
  - id: status
    type: string
transitions:
  - action: {action}
    from: [draft]
    to: {to_state}
"""


def _fresh_registry():
    """绕过单例构造一个独立 MetaRegistry，避免污染全局 registry 状态。"""
    import threading

    from meta.core.models import MetaRegistry

    instance = object.__new__(MetaRegistry)
    instance._schema_dir = ''
    instance._instance_lock = threading.Lock()
    instance._objects = {}
    instance._initialized = False
    instance._version = ''
    instance._rule_chain_cache = {}
    instance._ui_config_cache = {}
    return instance


def test_registry_reload_clears_transition_cache(tmp_path, monkeypatch):
    """同进程改 schema YAML → registry.reload → load_transitions 立即反映变化。"""
    from meta.core import app_registry

    monkeypatch.setattr(app_registry, 'reapply_app_schemas', lambda: None)
    engine.clear_transition_cache()
    monkeypatch.setattr(engine, 'SCHEMA_DIR', tmp_path)

    schema = tmp_path / 'demo.yaml'
    _write(schema, _DEMO_SCHEMA_TMPL.format(action='submit', to_state='submitted'))
    first = engine.load_transitions()
    assert [t.action for t in first['demo']] == ['submit']
    # 预热仓库固定目录签名缓存（首次 load_transitions() 已缓存）

    _write(schema, _DEMO_SCHEMA_TMPL.format(action='approve', to_state='approved'))
    _fresh_registry().reload(str(tmp_path))

    second = engine.load_transitions()
    assert [t.action for t in second['demo']] == ['approve']
    assert [t.to_state for t in second['demo']] == ['approved']


# ── [P2 2026-12-10] applies_to：通道/来源过滤 ──


def test_applies_to_channels_filters_by_context(tmp_path):
    _write(tmp_path / 'i.yaml', """
id: demo
transitions:
  - action: complete
    from: [packed]
    to: fulfilled
    applies_to:
      channels: [pickup, acceptance]
      source_types: [sales_order]
""")
    transitions = engine.load_transitions(tmp_path)['demo']
    assert engine.select_transition(
        'demo', 'packed', 'complete',
        {'execution_channel': 'pickup', 'source_object_type': 'sales_order'},
        transitions) is not None
    # 发运通道不允许 complete
    assert engine.select_transition(
        'demo', 'packed', 'complete',
        {'execution_channel': 'ship', 'source_object_type': 'sales_order'},
        transitions) is None
    # 来源类型缺失时 fail-closed
    assert engine.select_transition(
        'demo', 'packed', 'complete', {'execution_channel': 'pickup'},
        transitions) is None


def test_applies_to_requires_record_context():
    from meta.core.transition_service import TransitionConflict
    transitions = [engine.Transition(
        object_type='demo', action='complete', from_states=('packed',),
        to_state='fulfilled', applies_to_channels=('pickup',))]
    with pytest.raises(TransitionConflict) as captured:
        engine.select_transition('demo', 'packed', 'complete', None, transitions)
    assert captured.value.code == 'E_TRANSITION_CONTEXT_MISSING'


def test_applies_to_unknown_key_raises(tmp_path):
    _write(tmp_path / 'j.yaml', """
id: demo
transitions:
  - action: complete
    from: [packed]
    to: fulfilled
    applies_to:
      channel: [pickup]
""")
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


# ── [P3-2b] TransitionService：guard → CAS → effect（假数据源，无 DB） ──

class _Cursor:
    def __init__(self, rowcount):
        self.rowcount = rowcount


class _FakeDataSource:
    def __init__(self, rowcount=1):
        self.rowcount = rowcount
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, list(params)))
        return _Cursor(self.rowcount)


def test_service_cas_then_effects():
    from meta.core.transition_service import TransitionService
    transitions = [engine.Transition(
        object_type='demo', action='post', from_states=('draft',), to_state='posted')]
    ds = _FakeDataSource(rowcount=1)
    ran = []
    result = TransitionService(ds, 'demo', 'demo_table', transitions=transitions).apply(
        'post', 7, from_state='draft', effects=[lambda: ran.append('effect')])

    sql, params = ds.calls[0]
    assert 'SET status = ?' in sql and 'WHERE id = ? AND status = ?' in sql
    assert params[0] == 'posted' and params[2:] == [7, 'draft']
    assert result['to_state'] == 'posted'
    assert ran == ['effect']


def test_service_rejects_undeclared_edge():
    from meta.core.transition_service import TransitionConflict, TransitionService
    transitions = [engine.Transition(
        object_type='demo', action='post', from_states=('draft',), to_state='posted')]
    ds = _FakeDataSource()
    with pytest.raises(TransitionConflict) as captured:
        TransitionService(ds, 'demo', 'demo_table', transitions=transitions).apply(
            'post', 1, from_state='posted')
    assert captured.value.code == 'E_TRANSITION_NOT_ALLOWED'
    assert ds.calls == []


def test_service_cas_conflict_does_not_run_effects():
    from meta.core.transition_service import TransitionConflict, TransitionService
    transitions = [engine.Transition(
        object_type='demo', action='post', from_states=('draft',), to_state='posted')]
    ds = _FakeDataSource(rowcount=0)
    ran = []
    with pytest.raises(TransitionConflict) as captured:
        TransitionService(ds, 'demo', 'demo_table', transitions=transitions).apply(
            'post', 1, from_state='draft', effects=[lambda: ran.append('effect')])
    assert captured.value.code == 'E_STATE_CONFLICT'
    assert ran == []


def test_service_fail_closed_without_declaration():
    """[DTBO §13.20.1 M-E2 2026-12-27] 未声明 transitions 的对象默认拒绝（原 fail-open 取消）。"""
    from meta.core.transition_service import TransitionConflict, TransitionService
    ds = _FakeDataSource()
    with pytest.raises(TransitionConflict) as captured:
        TransitionService(ds, 'demo', 'demo_table', transitions=[]).apply(
            'submit', 3, from_state='draft', to_state='submitted')
    assert captured.value.code == 'E_TRANSITION_NOT_ALLOWED'
    assert ds.calls == []


def test_service_fail_open_only_for_governance_allowlisted_object():
    """迁移期白名单对象（无 schema 代码内状态机）保留 fail-open，仅做 CAS。"""
    from meta.core.transition_service import TransitionService
    ds = _FakeDataSource()
    TransitionService(ds, 'attribute_promotion', 'attribute_promotions').apply(
        'to_status', 3, from_state='draft', to_state='column_created')
    assert ds.calls[0][1][0] == 'column_created'


def test_service_extra_sets_are_written_with_status():
    from meta.core.transition_service import TransitionService
    transitions = [engine.Transition(
        object_type='demo', action='post', from_states=('draft',), to_state='posted')]
    ds = _FakeDataSource()
    TransitionService(ds, 'demo', 'demo_table', transitions=transitions).apply(
        'post', 1, from_state='draft', extra_sets={'posted_by': 'alice'})
    sql, params = ds.calls[0]
    assert 'posted_by = ?' in sql and 'alice' in params


def test_service_reads_real_inventory_adjustment_declaration():
    from meta.core.transition_service import TransitionConflict, TransitionService
    service = TransitionService(None, 'inventory_adjustment', 'inventory_adjustments')
    edge = service.resolve('release', 'draft')
    assert edge is not None and edge.to_state == 'released'
    with pytest.raises(TransitionConflict):
        service.resolve('release', 'released')
