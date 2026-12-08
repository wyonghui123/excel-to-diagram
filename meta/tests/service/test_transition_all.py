# -*- coding: utf-8 -*-
"""状态迁移引擎测试合集（无 pytestmark，与来源一致）。

合并来源（测试体原样保留）：
- meta/tests/service/test_transition_conformance.py（4 tests）
  一致性用例生成器（transition_conformance）
- meta/tests/service/test_transition_service.py（6 tests）
  TransitionService：CAS + 状态事件统一投递
- meta/tests/service/test_transition_variants.py（15 tests）
  状态机变体（applies_when）与运行期接线（TransitionService / apply_state / conformance）
- meta/tests/service/test_state_transition_preconditions.py（12 tests）
  state_transition 前置条件（spec §7.2 B1-B8）：判据（表 / 外键 / condition / message）
  全部来自 deletion_policy.restrict_on，测试只构造声明，不在引擎侧写业务分支；
  引擎按 preconditions 枚举值分派，测试用 reference_restrict 这一个值。

重名处理：service 的 BO_ID → SVC_BO_ID，TRANSITIONS → SVC_TRANSITIONS。
"""

import os
import sys

# conftest 的 raw SQL 门禁会整文件跳过（建表/播种需要 DDL+DML）；
# 按仓库既有惯例在导入期打开 escape hatch。
os.environ.setdefault('ALLOW_RAW_SQL', '1')

import pytest

from meta.core import bo_status_event
from meta.core import transition_engine as engine
from meta.core.action_executor import ActionExecutor
from meta.core.event_outbox import EventContractRegistry
from meta.core.models import (
    MetaObject, MetaField, MetaAction, MetaStateTransition, FieldType, ActionType,
)
from meta.core.rule_executor import RuleContext, RuleEngine, StateTransitionExecutor
from meta.core.sql_adapters import SQLiteAdapter
from meta.core.state_action import apply_state
from meta.core.table_name_validator import register_table_name
from meta.core.transition_engine import Transition
from meta.core.transition_service import TransitionConflict, TransitionService
from meta.core.yaml_loader import (
    DeletionPolicy, RestrictRule, parse_deletion_policy, parse_state_transition,
)
from meta.services.deletion_service import DeletionService
from meta.tests.shared import transition_event_fixtures as fixtures
from meta.tools import transition_conformance
from meta.tools import transition_conformance as conformance

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
sys.path.insert(0, PROJECT_ROOT)


# ===== 来源：test_transition_conformance.py =====

BO_ID = 'demo'
TRANSITIONS = (
    Transition(object_type=BO_ID, action='submit', from_states=('draft',),
               to_state='submitted'),
    Transition(object_type=BO_ID, action='approve', from_states=('submitted',),
               to_state='approved'),
)
STATUS_VALUES = ['draft', 'submitted', 'approved']


def test_build_cases_generates_success_and_reject():
    cases = conformance.build_cases(BO_ID, TRANSITIONS, STATUS_VALUES)

    assert len(cases['success']) == 2
    # 3 态 × 2 动作 = 6 组合，声明了 2 条边
    assert len(cases['reject']) == 4


def test_declared_edges_all_pass():
    result = conformance.run_object(BO_ID, TRANSITIONS, STATUS_VALUES)

    assert result['failures'] == []
    assert result['success_cases'] == 2
    assert result['reject_cases'] == 4


def test_undeclared_edge_is_detected():
    illegal = (Transition(object_type=BO_ID, action='submit',
                          from_states=('approved',), to_state='draft'),)

    result = conformance.run_object(BO_ID, illegal, ['draft', 'approved'])

    # approved --submit--> 未声明，非边用例必须全部被拒绝
    assert result['reject_cases'] >= 1


def test_gate_is_seeded_so_declared_edge_passes():
    gated = (Transition(object_type=BO_ID, action='post',
                        from_states=('draft',), to_state='posted',
                        gate=({'field': 'code', 'op': 'eq', 'value': 'D1'},)),)

    result = conformance.run_object(BO_ID, gated, ['draft', 'posted'])

    assert result['failures'] == []


# ===== 来源：test_transition_service.py =====

SVC_BO_ID = 'demo'
TABLE = fixtures.DEMO_TABLE
SVC_TRANSITIONS = (Transition(object_type=SVC_BO_ID, action='submit',
                              from_states=('draft',), to_state='submitted'),)


class _Decl:
    """最小 events.publish 声明（与 app.yaml 解析结果同形）。"""

    name = 'bo.status_changed'
    entity = SVC_BO_ID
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
    entity = SVC_BO_ID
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
    return TransitionService(connection, SVC_BO_ID, TABLE, transitions=SVC_TRANSITIONS)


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
    assert (source_app, entity, entity_id) == ('demo_app', SVC_BO_ID, 1)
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


# ===== 来源：test_transition_variants.py =====

def _write(path, text):
    path.write_text(text, encoding='utf-8')
    return path


def _document(transitions):
    """构造一个带判别字段的 business_document 声明。"""
    return '\n'.join([
        'id: demo',
        'semantics:',
        '  category: business_document',
        'document:',
        '  document_type_field: order_type',
        'fields:',
        '  - id: order_type',
        '    type: string',
        '  - id: status',
        '    type: string',
        '    enum_values:',
        '      - value: draft',
        '      - value: submitted',
        '      - value: submitted_for_review',
        'transitions:',
        transitions,
    ])


VARIANTS = """
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: order_type, op: eq, value: standard}]
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""


def test_variants_select_by_record(tmp_path):
    """spec §12.3.5-1：standard / service 分别命中对应变体。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']

    standard = engine.select_transition(
        'demo', 'draft', 'submit', {'order_type': 'standard'}, transitions)
    service = engine.select_transition(
        'demo', 'draft', 'submit', {'order_type': 'service'}, transitions)

    assert standard.to_state == 'submitted'
    assert service.to_state == 'submitted_for_review'


def test_missing_record_raises_context_missing(tmp_path):
    """spec §12.3.5-2：需要谓词但未提供记录 → E_TRANSITION_CONTEXT_MISSING。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']

    with pytest.raises(TransitionConflict) as captured:
        engine.select_transition('demo', 'draft', 'submit', None, transitions)

    assert captured.value.code == engine.CODE_TRANSITION_CONTEXT_MISSING


def test_predicate_miss_returns_none(tmp_path):
    """spec §12.3.5-3：谓词全不命中 → 无候选（调用方按「不允许」拒绝）。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']

    assert engine.select_transition(
        'demo', 'draft', 'submit', {'order_type': 'legacy'}, transitions) is None


def test_overlapping_values_raise_on_load(tmp_path):
    """spec §12.3.5-4：同一 (from, action) 谓词取值重叠 → 加载期报错。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: order_type, op: in, value: [standard, service]}]
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""))
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert '重叠' in str(captured.value)


def test_default_edge_mixed_with_variant_raises(tmp_path):
    """spec §12.3.5-5：默认边与谓词边混用 → 加载期报错。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
  - action: submit
    from: [draft]
    to: submitted_for_review
    applies_when: [{field: order_type, op: eq, value: service}]
"""))
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert '混用' in str(captured.value)


def test_non_document_category_rejected(tmp_path):
    """规则 5：仅 business_document 可用 applies_when。"""
    text = _document(VARIANTS).replace(
        '  category: business_document', '  category: core_entity')
    _write(tmp_path / 'demo.yaml', text)
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert 'business_document' in str(captured.value)


def test_predicate_on_non_discriminator_rejected(tmp_path):
    """规则 1：谓词字段必须是 document.document_type_field。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
    applies_when: [{field: status, op: eq, value: draft}]
"""))
    with pytest.raises(engine.TransitionError) as captured:
        engine.load_transitions(tmp_path)
    assert '判别字段' in str(captured.value)


def test_ambiguous_runtime_raises(tmp_path):
    """运行期兜底：手工构造重叠声明 → E_TRANSITION_AMBIGUOUS。"""
    transitions = [
        engine.Transition(
            object_type='demo', action='submit', from_states=('draft',),
            to_state='submitted',
            applies_when=({'field': 'order_type', 'op': 'in',
                           'value': ['standard', 'service']},)),
        engine.Transition(
            object_type='demo', action='submit', from_states=('draft',),
            to_state='submitted_for_review',
            applies_when=({'field': 'order_type', 'op': 'eq',
                           'value': 'service'},)),
    ]
    with pytest.raises(TransitionConflict) as captured:
        engine.select_transition(
            'demo', 'draft', 'submit', {'order_type': 'service'}, transitions)
    assert captured.value.code == engine.CODE_TRANSITION_AMBIGUOUS


def test_predicate_fields_collects_discriminator(tmp_path):
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']
    assert engine.predicate_fields('demo', transitions) == ('order_type',)


def test_duplicate_default_edge_still_raises(tmp_path):
    """无变体时重复声明仍按原行为报错。"""
    _write(tmp_path / 'demo.yaml', _document("""
  - action: submit
    from: [draft]
    to: submitted
  - action: submit
    from: [draft]
    to: approved
"""))
    with pytest.raises(engine.TransitionError):
        engine.load_transitions(tmp_path)


def test_real_schema_dir_still_loads():
    """回归：真实声明目录不含 applies_when，加载行为不变。"""
    declared = engine.load_transitions()
    assert declared
    assert engine.predicate_fields('delivery', declared.get('delivery')) == ()


# ── [P4-5c-2] 运行期接线：TransitionService / apply_state / conformance ──


def test_service_resolve_requires_record_for_variants(tmp_path):
    """spec §12.3.5-2：服务层同样必须提供记录上下文。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']
    service = TransitionService(None, 'demo', 'demo', transitions=tuple(transitions))

    with pytest.raises(TransitionConflict) as captured:
        service.resolve('submit', 'draft')
    assert captured.value.code == engine.CODE_TRANSITION_CONTEXT_MISSING

    edge = service.resolve('submit', 'draft', record={'order_type': 'service'})
    assert edge.to_state == 'submitted_for_review'


def test_apply_state_dry_run_uses_variant(tmp_path):
    """spec §12.3.5-6：dry_run 返回所选变体的目标状态。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']
    connection = fixtures.new_variant_connection('service')
    try:
        plan = apply_state(connection, 'demo', fixtures.VARIANT_TABLE,
                           'submit', 1, dry_run=True, transitions=transitions)
        assert plan['to_state'] == 'submitted_for_review'
        assert fixtures.variant_status_of(connection) == 'draft'
    finally:
        connection.close()


def test_apply_state_writes_variant_target(tmp_path, monkeypatch):
    """spec §12.3.5-7：端到端按 order_type 写入对应目标状态。"""
    monkeypatch.setattr('meta.core.table_name_validator.validate_table_name',
                        lambda name: name)
    monkeypatch.setattr(bo_status_event, '_contract_registry',
                        EventContractRegistry)
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    transitions = engine.load_transitions(tmp_path)['demo']
    connection = fixtures.new_variant_connection('service')
    try:
        result = apply_state(connection, 'demo', fixtures.VARIANT_TABLE,
                             'submit', 1, transitions=transitions)
        assert result['to_state'] == 'submitted_for_review'
        assert fixtures.variant_status_of(connection) == 'submitted_for_review'
    finally:
        connection.close()


def test_conformance_generates_cases_per_variant(tmp_path):
    """spec §12.3.5-8：每个变体生成一条成功边，非边仍被拒绝。"""
    _write(tmp_path / 'demo.yaml', _document(VARIANTS))
    summary = transition_conformance.run_all(['demo'], schema_dir=tmp_path)

    assert summary['failed_objects'] == 0
    assert summary['success_cases'] == 2
    assert summary['reject_cases'] >= 1


# ===== 来源：test_state_transition_preconditions.py =====

ITEM_ID = 42


# ---- Fixtures（module 级：连接池 + 表共享，避免跨连接 schema 不可见）----

@pytest.fixture(scope='module')
def ds(tmp_path_factory):
    data_source = SQLiteAdapter()
    db_path = tmp_path_factory.mktemp("test_state_preconditions") / "test.db"
    data_source.connect(path=str(db_path))

    data_source.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            object_type TEXT NOT NULL,
            object_id INTEGER,
            action TEXT NOT NULL,
            field_name TEXT,
            old_value TEXT,
            new_value TEXT,
            user_id INTEGER,
            user_name TEXT,
            ip_address TEXT,
            user_agent TEXT,
            created_at TEXT,
            extra_data TEXT,
            trace_id TEXT,
            transaction_id TEXT,
            status TEXT,
            retry_count INTEGER DEFAULT 0,
            agent_id TEXT,
            agent_session_id TEXT,
            tool_call_id TEXT,
            agent_reasoning TEXT
        )
    """)

    data_source.execute("""
        CREATE TABLE IF NOT EXISTS pc_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            status TEXT
        )
    """)

    # 无条件引用表：任何行都算命中
    data_source.execute("""
        CREATE TABLE IF NOT EXISTS pc_uom (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL
        )
    """)

    # 带业务状态列的引用表：condition 需要生效
    data_source.execute("""
        CREATE TABLE IF NOT EXISTS pc_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            status TEXT NOT NULL
        )
    """)

    register_table_name("pc_items")
    register_table_name("pc_uom")
    register_table_name("pc_lines")

    yield data_source
    data_source.disconnect()


@pytest.fixture(autouse=True)
def clean_refs(ds):
    """每个用例前清空引用表，避免用例间相互污染"""
    ds.execute("DELETE FROM pc_uom")
    ds.execute("DELETE FROM pc_lines")
    ds.execute("DELETE FROM pc_items")
    ds.execute("INSERT INTO pc_items (id, name, status) VALUES (?, '物料-42', 'active')", [ITEM_ID])
    yield


# ---- Helpers ----

def _make_item_obj(policy=None):
    """构造物料对象（ENTITY），可选挂 deletion_policy"""
    obj = MetaObject(
        id="precond_items",
        name="物料（前置条件测试）",
        table_name="pc_items",
        fields=[
            MetaField(id="id", name="ID", field_type=FieldType.INTEGER, db_column="id", required=True),
            MetaField(id="name", name="名称", field_type=FieldType.STRING, db_column="name"),
            MetaField(id="status", name="状态", field_type=FieldType.STRING, db_column="status"),
            # 转换成功时引擎会附带写入 status_entered_at；用它判定「是否真的走了写入分支」
            MetaField(id="status_entered_at", name="状态进入时间",
                      field_type=FieldType.DATETIME, db_column="status_entered_at"),
        ],
        actions=[
            MetaAction(id="crud_delete", name="删除", action_type=ActionType.CRUD, method="DELETE", path=""),
        ],
    )
    if policy is not None:
        obj.deletion_policy = policy
    return obj


def _make_policy(*rules):
    return DeletionPolicy(restrict_on=list(rules))


def _make_deactivate_rule(preconditions=("reference_restrict",), rule_id="deactivate_item"):
    return MetaStateTransition(
        id=rule_id,
        name="停用物料",
        state_field="status",
        from_states=["active", "frozen"],
        to_state="inactive",
        preconditions=list(preconditions),
    )


def _make_context(obj, data, original_data=None):
    return RuleContext(
        meta_object=obj,
        data=dict(data),
        original_data=dict(original_data) if original_data is not None else None,
        data_source=None,  # 由调用方注入 ds
    )


def _execute_deactivate(ds, obj, rule, data=None, original_data=None):
    """走真实执行入口：StateTransitionExecutor.execute(rule, context)"""
    ctx = _make_context(
        obj,
        data if data is not None else {"id": ITEM_ID, "status": "inactive"},
        original_data if original_data is not None else {"id": ITEM_ID, "status": "active"},
    )
    ctx.data_source = ds
    return StateTransitionExecutor().execute(rule, ctx), ctx


def _insert_uom_line(ds, status=None):
    ds.execute("INSERT INTO pc_uom (item_id) VALUES (?)", [ITEM_ID])


def _insert_pc_line(ds, status):
    ds.execute("INSERT INTO pc_lines (item_id, status) VALUES (?, ?)", [ITEM_ID, status])


UOM_RULE_MSG = "该物料被计量单位引用，请先清理"
LINE_RULE_MSG = "该物料被未完成的销售订单行引用，请先处理订单后再停用"
LINE_RULE_CONDITION = "status NOT IN ('closed', 'cancelled')"


# ---- B0: 声明解析（yaml → dataclass）----

class TestPreconditionDeclarations:
    """preconditions 与 restrict_on.condition 必须能被 YAML 解析器读出"""

    def test_parse_state_transition_reads_preconditions(self):
        rule = parse_state_transition({
            "id": "deactivate_item",
            "name": "停用物料",
            "state_field": "status",
            "from_states": ["active"],
            "to_state": "inactive",
            "preconditions": ["reference_restrict"],
        })
        assert rule.preconditions == ["reference_restrict"]

    def test_parse_state_transition_defaults_to_empty(self):
        rule = parse_state_transition({
            "id": "activate_item",
            "name": "启用物料",
            "state_field": "status",
            "from_states": ["inactive"],
            "to_state": "active",
        })
        assert rule.preconditions == []

    def test_parse_deletion_policy_reads_condition(self):
        policy = parse_deletion_policy({
            "deletion_policy": {
                "restrict_on": [{
                    "table": "pc_lines",
                    "foreign_key": "item_id",
                    "message": LINE_RULE_MSG,
                    "condition": LINE_RULE_CONDITION,
                }],
            },
        })
        assert len(policy.restrict_on) == 1
        rule = policy.restrict_on[0]
        assert isinstance(rule, RestrictRule)
        assert rule.condition == LINE_RULE_CONDITION


# ---- B1-B7: 状态转换前置检查 ----

class TestStateTransitionPreconditions:

    def test_b1_unfinished_reference_blocks_deactivate(self, ds):
        """B1: 存在 status='confirmed' 的订单行 → 拒绝，消息来自 restrict_on.message"""
        _insert_pc_line(ds, "confirmed")
        obj = _make_item_obj(_make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        ))
        result, ctx = _execute_deactivate(ds, obj, _make_deactivate_rule())

        assert result.success is False, f"应被拒绝，实际 message={result.message}"
        assert result.message == LINE_RULE_MSG, f"消息必须来自声明，实际: {result.message}"
        # 拒绝时不得进入写入分支（status_entered_at 仅在 set_field_value(status) 之后写）
        assert "status_entered_at" not in ctx.data, "被拒绝时不应写状态"

    def test_b2_all_closed_references_pass(self, ds):
        """B2: 引用行全部 closed → 通过（condition 生效）"""
        _insert_pc_line(ds, "closed")
        _insert_pc_line(ds, "closed")
        obj = _make_item_obj(_make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        ))
        result, ctx = _execute_deactivate(ds, obj, _make_deactivate_rule())

        assert result.success is True, f"closed 行不应阻止停用，实际: {result.message}"
        assert ctx.data["status"] == "inactive"
        assert "status_entered_at" in ctx.data

    def test_b3_no_reference_passes(self, ds):
        """B3: 无任何引用 → 通过"""
        obj = _make_item_obj(_make_policy(
            RestrictRule(table="pc_uom", foreign_key="item_id", message=UOM_RULE_MSG),
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        ))
        result, _ = _execute_deactivate(ds, obj, _make_deactivate_rule())

        assert result.success is True, f"无引用时应通过，实际: {result.message}"

    def test_b4_plain_update_skips_precondition(self, ds):
        """B4: 普通 update（data 无 status）→ Case 0 短路，不做引用检查"""
        _insert_pc_line(ds, "confirmed")  # 有引用也不该触发检查
        obj = _make_item_obj(_make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        ))
        result, ctx = _execute_deactivate(
            ds, obj, _make_deactivate_rule(),
            data={"id": ITEM_ID, "name": "改名"},
            original_data={"id": ITEM_ID, "status": "active", "name": "旧名"},
        )

        assert result.success is True, f"普通 update 应短路，实际: {result.message}"
        assert "not in update data" in result.message
        assert "status" not in ctx.data, "普通 update 不应写状态"

    def test_b5_empty_restrict_on_passes(self, ds):
        """B5: restrict_on 为空 → 通过（空集安全）"""
        _insert_pc_line(ds, "confirmed")  # 存在引用，但声明为空 ⇒ 不检查
        obj = _make_item_obj(_make_policy())
        result, _ = _execute_deactivate(ds, obj, _make_deactivate_rule())

        assert result.success is True, f"空 restrict_on 应放行，实际: {result.message}"

    def test_b6_two_paths_reach_same_conclusion(self, ds):
        """B6: ActionExecutor 与 DeletionService 判定结论一致（单一实现）"""
        _insert_pc_line(ds, "confirmed")
        policy = _make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        )
        obj = _make_item_obj(policy)
        executor = ActionExecutor(ds, RuleEngine(ds), audit_enabled=False)

        action_errors = executor._check_deletion_policy_restrict(obj, ITEM_ID)
        service_details = DeletionService(ds, None).check_restrict_rules(
            "precond_items", ITEM_ID, policy)

        assert bool(action_errors) is True, "ActionExecutor 路径应判定违规"
        assert bool(service_details) is True, "DeletionService 路径应判定违规"
        assert action_errors[0] == service_details[0]["message"], (
            f"两条路径消息必须一致: {action_errors} vs {service_details}"
        )

        # 全 closed 时两条路径都必须放行
        ds.execute("DELETE FROM pc_lines")
        _insert_pc_line(ds, "closed")
        assert executor._check_deletion_policy_restrict(obj, ITEM_ID) == []
        assert DeletionService(ds, None).check_restrict_rules("precond_items", ITEM_ID, policy) == []

    def test_b7_without_condition_closed_also_blocks(self, ds):
        """B7: 无 condition 时 closed 行也拦；有条件时放行（片段确实拼进 WHERE）"""
        _insert_pc_line(ds, "closed")

        # 无 condition：任何引用行都命中
        obj_without = _make_item_obj(_make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id", message=LINE_RULE_MSG),
        ))
        blocked, _ = _execute_deactivate(ds, obj_without, _make_deactivate_rule())
        assert blocked.success is False, (
            f"无 condition 时 closed 行也应拦截，实际: {blocked.message}"
        )
        assert blocked.message == LINE_RULE_MSG

        # 同数据 + condition：放行
        obj_with = _make_item_obj(_make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        ))
        passed, _ = _execute_deactivate(ds, obj_with, _make_deactivate_rule())
        assert passed.success is True, (
            f"有 condition 时 closed 行应放行，实际: {passed.message}"
        )

    def test_b8_no_preconditions_means_no_check(self, ds):
        """B8: 未声明 preconditions 的转换不做引用检查（即使有引用/有策略）"""
        _insert_pc_line(ds, "confirmed")
        obj = _make_item_obj(_make_policy(
            RestrictRule(table="pc_lines", foreign_key="item_id",
                         message=LINE_RULE_MSG, condition=LINE_RULE_CONDITION),
        ))
        result, ctx = _execute_deactivate(
            ds, obj, _make_deactivate_rule(preconditions=()))

        assert result.success is True, f"未声明 preconditions 应放行，实际: {result.message}"
        assert ctx.data["status"] == "inactive"

    def test_b8b_object_without_policy_passes(self, ds):
        """B8 补充：对象无 deletion_policy 时，即使声明了 preconditions 也放行"""
        _insert_pc_line(ds, "confirmed")
        obj = _make_item_obj(policy=None)  # 不挂 deletion_policy
        result, ctx = _execute_deactivate(ds, obj, _make_deactivate_rule())

        assert result.success is True, f"无 deletion_policy 应放行，实际: {result.message}"
        assert ctx.data["status"] == "inactive"