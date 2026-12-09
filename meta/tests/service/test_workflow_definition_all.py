# -*- coding: utf-8 -*-
"""后端测试套件 - 编排定义层（C1 存储 + C2 结构校验 + 环检测）

本文件由三个来源文件按序合并（分节注释标明来源）:
  - test_workflow_definition.py（定义层结构校验）
  - test_workflow_definition_cycles.py（定义期无环检测）
  - test_workflow_store.py（版本化发布 / 读取）

合并规则: 测试体与断言原样保留；仅合并 import、去重模块级常量 / 夹具 / 助手，
并为消除重名做机械重命名（cycles 前缀 _cyc_，store 前缀 _st_）。
"""

import json

import pytest

from meta.core.workflow_definition import (
    DEFAULT_WHEN,
    TRUNK_PARENT,
    WHEN_VALUES,
    DefinitionFinding,
    DefinitionReport,
    WorkflowDefinitionError,
    assert_definition,
    branch_blocks,
    incoming_edges,
    main_trunk,
    node_index,
    parent_of,
    validate_definition,
)
from meta.core.workflow_store import (
    TRIGGER_KINDS,
    WorkflowStoreError,
    get_nodes,
    get_workflow,
    latest_version,
    list_latest_workflows,
    list_versions,
    load_definition,
    publish_workflow,
)

pytestmark = pytest.mark.unit


# ═════════════════════════════════════════════════════════════════════════════
# 来源: test_workflow_definition.py
# 覆盖目标（对齐 §12 C2 / 综合缝合 §1 / Oracle STEP_NUMBER 对位）:
#   1. 主干: step_number 显式编号、唯一、为正
#   2. 单亲: parent_step_number 引用存在、不得自指
#   3. 分支块: 同块挂载点一致、块内节点必须声明挂载点
#   4. **非通用 DAG（机器断言）**: 跨分支块合并被拒（MULTI_PARENT_NOT_ALLOWED），
#      同块内合并允许 —— 这是本节的存在理由（否则只是文档口号）
#   5. 边: 端点存在、when 白名单、无自环、无重复
#   6. 视图助手: main_trunk / branch_blocks / incoming_edges / parent_of
# ═════════════════════════════════════════════════════════════════════════════


# ─────────────────────────────────────────────────────────────────────────────
# 构造助手
# ─────────────────────────────────────────────────────────────────────────────

def _node(node_id, step=None, *, parent=None, group=None,
          title="节点", executor="human", **extra):
    node = {"node_id": node_id, "title": title, "executor_type": executor}
    if step is not None:
        node["step_number"] = step
    if parent is not None:
        node["parent_step_number"] = parent
    if group is not None:
        node["group_name"] = group
    node.update(extra)
    return node


def _edge(src, dst, when=None):
    edge = {"from": src, "to": dst}
    if when is not None:
        edge["when"] = when
    return edge


def _codes(findings):
    return [f.code for f in findings]


def _trunk():
    return [_node("n1", 1), _node("n2", 2), _node("n3", 3)]


# ─────────────────────────────────────────────────────────────────────────────
# 合法定义
# ─────────────────────────────────────────────────────────────────────────────

class TestValidDefinitions:

    def test_linear_trunk_ok(self):
        """TC-WFD-001: 线性主干（n1→n2→n3）合法"""
        assert validate_definition(_trunk(), [_edge("n1", "n2"), _edge("n2", "n3")]) == []

    def test_nodes_only_ok(self):
        """TC-WFD-002: 无 edges 时仅校验节点结构"""
        assert validate_definition(_trunk()) == []

    def test_branch_block_ok(self):
        """TC-WFD-003: 分支块（同组同挂载点）合法"""
        nodes = [
            _node("n1", 1),
            _node("a1", 2, parent=1, group="g"),
            _node("a2", 3, parent=1, group="g"),
        ]
        assert validate_definition(nodes, [_edge("n1", "a1"), _edge("n1", "a2")]) == []

    def test_same_branch_merge_allowed(self):
        """TC-WFD-004: 同分支块内合并（a1→j, a2→j）合法 —— 非通用 DAG 的允许面"""
        nodes = [
            _node("n1", 1),
            _node("a1", 2, parent=1, group="g"),
            _node("a2", 3, parent=1, group="g"),
            _node("j", 4, parent=1, group="g"),
        ]
        edges = [_edge("n1", "a1"), _edge("n1", "a2"),
                 _edge("a1", "j"), _edge("a2", "j")]
        assert validate_definition(nodes, edges) == []

    def test_assert_definition_returns_node_count(self):
        """TC-WFD-005: assert_definition 通过返回节点数"""
        assert assert_definition(_trunk(), []) == 3

    def test_when_whitelist_values(self):
        """TC-WFD-006: when 白名单口径固定（与 deps[].when 同源）"""
        assert WHEN_VALUES == ("done", "failed", "skipped", "done_or_skipped")
        assert DEFAULT_WHEN == "done"

    def test_all_when_values_accepted(self):
        """TC-WFD-007: when 白名单内每个值均被接受"""
        nodes = _trunk()
        for when in WHEN_VALUES:
            assert validate_definition(nodes, [_edge("n1", "n2", when)]) == []


# ─────────────────────────────────────────────────────────────────────────────
# 节点结构 findings
# ─────────────────────────────────────────────────────────────────────────────

class TestNodeFindings:

    def test_nodes_not_list(self):
        """TC-WFD-010: nodes 非数组"""
        assert _codes(validate_definition("nope")) == ["NODES_NOT_LIST"]

    def test_nodes_empty(self):
        """TC-WFD-011: nodes 为空"""
        assert _codes(validate_definition([])) == ["NODES_EMPTY"]

    def test_node_not_object(self):
        """TC-WFD-012: 节点非对象"""
        findings = validate_definition([_node("n1", 1), "bad"])
        assert "NODE_NOT_OBJECT" in _codes(findings)

    def test_node_id_missing(self):
        """TC-WFD-013: 缺 node_id"""
        findings = validate_definition([{"title": "t", "executor_type": "human",
                                         "step_number": 1}])
        assert _codes(findings) == ["NODE_ID_MISSING"]

    def test_node_id_duplicate(self):
        """TC-WFD-014: node_id 重复"""
        findings = validate_definition([_node("n1", 1), _node("n1", 2)])
        assert _codes(findings) == ["NODE_ID_DUPLICATE"]

    def test_required_key_missing(self):
        """TC-WFD-015: 必填键（title / executor_type）缺失"""
        findings = validate_definition([_node("n1", 1, title="")])
        assert _codes(findings) == ["NODE_KEY_MISSING"]

    def test_trunk_requires_step_number(self):
        """TC-WFD-016: 主干节点必须显式提供 step_number"""
        findings = validate_definition([_node("n1")])
        assert _codes(findings) == ["STEP_NUMBER_INVALID"]

    def test_step_number_must_be_positive(self):
        """TC-WFD-017: step_number 必须 ≥1"""
        findings = validate_definition([_node("n1", 0)])
        assert _codes(findings) == ["STEP_NUMBER_INVALID"]

    def test_step_number_duplicate(self):
        """TC-WFD-018: step_number 重复"""
        findings = validate_definition([_node("n1", 1), _node("n2", 1)])
        assert _codes(findings) == ["STEP_NUMBER_DUPLICATE"]

    def test_parent_self_reference(self):
        """TC-WFD-019: parent_step_number 指向自身"""
        findings = validate_definition([_node("n1", 2, parent=2, group="g")])
        assert _codes(findings) == ["PARENT_SELF_REFERENCE"]

    def test_group_requires_parent(self):
        """TC-WFD-020: 分支块节点必须声明挂载点"""
        findings = validate_definition([_node("n1", 2, group="g")])
        assert _codes(findings) == ["GROUP_PARENT_REQUIRED"]

    def test_parent_not_found(self):
        """TC-WFD-021: parent_step_number 不在主干节点中"""
        findings = validate_definition([_node("n1", 2, parent=9, group="g")])
        assert _codes(findings) == ["PARENT_NOT_FOUND"]

    def test_group_mount_conflict(self):
        """TC-WFD-022: 同组挂载点不一致"""
        nodes = [
            _node("n1", 1), _node("n2", 2),
            _node("a1", 3, parent=1, group="g"),
            _node("a2", 4, parent=2, group="g"),
        ]
        assert _codes(validate_definition(nodes)) == ["GROUP_MOUNT_CONFLICT"]


# ─────────────────────────────────────────────────────────────────────────────
# 边 findings
# ─────────────────────────────────────────────────────────────────────────────

class TestEdgeFindings:

    def test_edge_not_object(self):
        """TC-WFD-030: 边非对象"""
        assert "EDGE_NOT_OBJECT" in _codes(validate_definition(_trunk(), ["x"]))

    def test_edge_endpoint_missing(self):
        """TC-WFD-031: 边缺端点"""
        findings = validate_definition(_trunk(), [{"from": "n1"}])
        assert _codes(findings) == ["EDGE_ENDPOINT_MISSING"]

    def test_edge_node_unknown(self):
        """TC-WFD-032: 边端点不是已知 node_id"""
        findings = validate_definition(_trunk(), [_edge("n1", "n9")])
        assert _codes(findings) == ["EDGE_NODE_UNKNOWN"]

    def test_edge_when_invalid(self):
        """TC-WFD-033: when 不在白名单内"""
        findings = validate_definition(_trunk(), [_edge("n1", "n2", "bogus")])
        assert _codes(findings) == ["EDGE_WHEN_INVALID"]

    def test_edge_self_loop(self):
        """TC-WFD-034: 边自环"""
        findings = validate_definition(_trunk(), [_edge("n1", "n1")])
        assert _codes(findings) == ["EDGE_SELF_LOOP"]

    def test_edge_duplicate(self):
        """TC-WFD-035: 重复边"""
        findings = validate_definition(_trunk(), [_edge("n1", "n2"), _edge("n1", "n2")])
        assert _codes(findings) == ["EDGE_DUPLICATE"]


# ─────────────────────────────────────────────────────────────────────────────
# 非通用 DAG 断言（核心）
# ─────────────────────────────────────────────────────────────────────────────

class TestNonDagAssertion:
    """『非通用 DAG』必须可机器判定，不能只是文档口号。"""

    def test_cross_branch_merge_rejected(self):
        """TC-WFD-040: 跨分支块合并被拒（g1 的 a1 与 g2 的 b1 同时汇入 j）"""
        nodes = [
            _node("n1", 1),
            _node("a1", 2, parent=1, group="g1"),
            _node("b1", 3, parent=1, group="g2"),
            _node("j", 4, parent=1, group="g1"),
        ]
        findings = validate_definition(nodes, [_edge("a1", "j"), _edge("b1", "j")])
        assert _codes(findings) == ["MULTI_PARENT_NOT_ALLOWED"]

    def test_trunk_multi_parent_rejected(self):
        """TC-WFD-041: 两个主干节点汇入同一节点也被拒（n:1 合并非本模型语义）"""
        findings = validate_definition(
            _trunk(), [_edge("n1", "n3"), _edge("n2", "n3")])
        assert _codes(findings) == ["MULTI_PARENT_NOT_ALLOWED"]

    def test_same_branch_multi_parent_allowed(self):
        """TC-WFD-042: 同分支块内多入边允许（对照 TC-WFD-004）"""
        nodes = [
            _node("n1", 1),
            _node("a1", 2, parent=1, group="g"),
            _node("a2", 3, parent=1, group="g"),
            _node("j", 4, parent=1, group="g"),
        ]
        findings = validate_definition(nodes, [_edge("a1", "j"), _edge("a2", "j")])
        assert findings == []

    def test_assert_definition_raises_with_findings(self):
        """TC-WFD-043: 断言失败抛错并携带全部 findings"""
        nodes = [
            _node("n1", 1),
            _node("a1", 2, parent=1, group="g1"),
            _node("b1", 3, parent=1, group="g2"),
            _node("j", 4, parent=1, group="g1"),
        ]
        with pytest.raises(WorkflowDefinitionError) as exc:
            assert_definition(nodes, [_edge("a1", "j"), _edge("b1", "j")])
        assert [f.code for f in exc.value.findings] == ["MULTI_PARENT_NOT_ALLOWED"]


# ─────────────────────────────────────────────────────────────────────────────
# 视图助手
# ─────────────────────────────────────────────────────────────────────────────

class TestViews:

    def test_parent_of_normalizes(self):
        """TC-WFD-050: parent_of 归一（空/0/非法 → 主干 0；字符串数字 → int）"""
        assert parent_of({}) == TRUNK_PARENT
        assert parent_of({"parent_step_number": ""}) == TRUNK_PARENT
        assert parent_of({"parent_step_number": 0}) == TRUNK_PARENT
        assert parent_of({"parent_step_number": "abc"}) == TRUNK_PARENT
        assert parent_of({"parent_step_number": "3"}) == 3
        assert parent_of({"parent_step_number": 3}) == 3

    def test_main_trunk_sorted(self):
        """TC-WFD-051: main_trunk 仅取无父节点并按 step_number 升序"""
        nodes = [_node("n3", 3), _node("n1", 1), _node("a", 2, parent=1, group="g")]
        assert [n["node_id"] for n in main_trunk(nodes)] == ["n1", "n3"]

    def test_branch_blocks_grouping(self):
        """TC-WFD-052: branch_blocks 按 group_name 归集"""
        nodes = [_node("a1", 2, parent=1, group="g"), _node("b1", 3, parent=1, group="h")]
        assert branch_blocks(nodes) == {"g": ["a1"], "h": ["b1"]}

    def test_incoming_edges_default_when_and_grouping(self):
        """TC-WFD-053: incoming_edges 按目标归并，when 缺省补 done"""
        nodes = _trunk()
        result = incoming_edges(nodes, [_edge("n1", "n2"), _edge("n2", "n3", "skipped")])
        assert result["n1"] == []
        assert result["n2"] == [{"from": "n1", "when": "done"}]
        assert result["n3"] == [{"from": "n2", "when": "skipped"}]

    def test_node_index(self):
        """TC-WFD-054: node_index 由 node_id 建索引"""
        index = node_index(_trunk())
        assert set(index) == {"n1", "n2", "n3"}
        assert index["n2"]["step_number"] == 2

    def test_report_shape(self):
        """TC-WFD-055: DefinitionReport OK 判定与序列化"""
        assert DefinitionReport().ok is True
        report = DefinitionReport([DefinitionFinding("X", "细节")])
        assert report.ok is False
        assert report.codes() == ["X"]
        assert report.to_dict() == {"ok": False,
                                    "findings": [{"code": "X", "detail": "细节"}]}


# ═════════════════════════════════════════════════════════════════════════════
# 来源: test_workflow_definition_cycles.py
# G1 定义期无环检测（T4b.1）— meta.core.workflow_definition._validate_cycles
#
# 覆盖目标:
#   1. 三节点 / 四节点有向环 → CYCLE_DETECTED（detail 含完整环路）
#   2. 合法主干链 / 分支块扇出 + 同块合并 → 零误报
#   3. 自环只报 EDGE_SELF_LOOP，不重复报 CYCLE_DETECTED
#   4. 两个独立环各报一次
#   5. assert_definition 遇到环抛 WorkflowDefinitionError
# ═════════════════════════════════════════════════════════════════════════════


def _cyc_node(node_id, step=None, *, parent=None, group=None, executor="human"):
    node = {"node_id": node_id, "title": "节点", "executor_type": executor}
    if step is not None:
        node["step_number"] = step
    if parent is not None:
        node["parent_step_number"] = parent
    if group is not None:
        node["group_name"] = group
    return node


def _cyc_edge(src, dst, when=None):
    edge = {"from": src, "to": dst}
    if when is not None:
        edge["when"] = when
    return edge


def _cyc_codes(findings):
    return [f.code for f in findings]


def _cyc_trunk():
    return [_cyc_node("n1", 1), _cyc_node("n2", 2), _cyc_node("n3", 3)]


def test_three_node_cycle_detected():
    findings = validate_definition(
        _cyc_trunk(), [_cyc_edge("n1", "n2"), _cyc_edge("n2", "n3"), _cyc_edge("n3", "n1")])
    assert _cyc_codes(findings) == ["CYCLE_DETECTED"]
    assert "n1 → n2 → n3 → n1" in findings[0].detail


def test_four_node_cycle_detected():
    nodes = [_cyc_node("a", 1), _cyc_node("b", 2), _cyc_node("c", 3), _cyc_node("d", 4)]
    findings = validate_definition(
        nodes, [_cyc_edge("a", "b"), _cyc_edge("b", "c"), _cyc_edge("c", "d"), _cyc_edge("d", "a")])
    assert _cyc_codes(findings) == ["CYCLE_DETECTED"]
    assert "a → b → c → d → a" in findings[0].detail


def test_linear_dag_is_clean():
    findings = validate_definition(
        _cyc_trunk(), [_cyc_edge("n1", "n2"), _cyc_edge("n2", "n3")])
    assert findings == []


def test_branch_fan_out_and_same_block_merge_is_clean():
    nodes = [_cyc_node("n1", 1), _cyc_node("b1", parent=1, group="g"),
             _cyc_node("b2", parent=1, group="g"), _cyc_node("n2", 2)]
    edges = [_cyc_edge("n1", "b1"), _cyc_edge("n1", "b2"),
             _cyc_edge("b1", "n2"), _cyc_edge("b2", "n2")]
    assert validate_definition(nodes, edges) == []


def test_self_loop_reported_once_as_edge_self_loop():
    findings = validate_definition(_cyc_trunk(), [_cyc_edge("n1", "n1")])
    assert _cyc_codes(findings) == ["EDGE_SELF_LOOP"]


def test_two_independent_cycles_each_reported():
    nodes = [_cyc_node("a", 1), _cyc_node("b", 2), _cyc_node("c", 3), _cyc_node("d", 4)]
    edges = [_cyc_edge("a", "b"), _cyc_edge("b", "a"), _cyc_edge("c", "d"), _cyc_edge("d", "c")]
    findings = validate_definition(nodes, edges)
    assert _cyc_codes(findings) == ["CYCLE_DETECTED", "CYCLE_DETECTED"]
    assert "a → b → a" in findings[0].detail
    assert "c → d → c" in findings[1].detail


def test_assert_definition_raises_on_cycle():
    with pytest.raises(WorkflowDefinitionError) as exc:
        assert_definition(_cyc_trunk(), [_cyc_edge("n1", "n2"), _cyc_edge("n2", "n1")])
    assert "CYCLE_DETECTED" in str(exc.value)


# ═════════════════════════════════════════════════════════════════════════════
# 来源: test_workflow_store.py
# 后端测试套件 - [C1] 编排定义层存储（版本化发布 / 读取）
#
# 测试 meta.core.workflow_store 模块
#
# 覆盖目标（对齐 §12 C1 / §7.4 Workflow 模型）:
#   1. 版本化发布: v1 → v2 递增，版本号由 store 分配（调用方不传）
#   2. **只增不改**: 旧版本行保持原样（在途 Run 快照不受影响的前提）
#   3. 幂等发布: 内容逐字段等价 → 返回既有版本、published=False、不产生空版本行
#   4. 定义期闸门: 非法定义（C2 findings）不落任何版本行
#   5. 读取: 版本序列 / 指定版本 / 完整定义（含节点与边）/ 节点排序
#   6. 默认值落库: type/priority/assign_policy/claim_timeout_seconds
#
# 注: 本节不含 raw 写 SQL —— 全走 public API，可被 conftest raw-SQL 门控放行。
# ═════════════════════════════════════════════════════════════════════════════


def _prepare_workflow_store_schema(source):
    """定义层两表（workflows / task_templates）及其依赖的任务表（模板只建一次）。"""
    from meta.core.task_schema import ensure_task_tables

    ensure_task_tables(source)


@pytest.fixture(scope="module")
def _workflow_store_db_template(tmp_path_factory):
    from meta.tests.shared.db_schema import build_sqlite_template
    return build_sqlite_template(
        tmp_path_factory, "workflow_definition_tpl", _prepare_workflow_store_schema)


@pytest.fixture()
def ds(tmp_path, _workflow_store_db_template):
    """独立临时平台库（复制模板，用例间仍完全隔离）。"""
    from meta.tests.shared.db_schema import copy_sqlite_template
    return copy_sqlite_template(
        _workflow_store_db_template, tmp_path / "c1_store.db")


def _st_node(node_id, step=None, *, parent=None, group=None,
             title="节点", executor="human", **extra):
    node = {"node_id": node_id, "title": title, "executor_type": executor}
    if step is not None:
        node["step_number"] = step
    if parent is not None:
        node["parent_step_number"] = parent
    if group is not None:
        node["group_name"] = group
    node.update(extra)
    return node


def _trunk_v1():
    return [_st_node("n1", 1, title="受理"), _st_node("n2", 2, title="审批")]


def _nodes_by_id(nodes):
    return {n["node_id"]: n for n in nodes}


# ─────────────────────────────────────────────────────────────────────────────
# 发布
# ─────────────────────────────────────────────────────────────────────────────

class TestPublish:

    def test_first_publish_is_v1(self, ds):
        """TC-WFS-001: 首次发布为 v1，published=True，节点数正确"""
        result = publish_workflow(ds, workflow_key="wf-a", name="流程A",
                                  nodes=_trunk_v1())
        assert result["version"] == 1
        assert result["published"] is True
        assert result["node_count"] == 2
        assert result["workflow_key"] == "wf-a"
        assert result["workflow_id"]

    def test_second_changed_publish_bumps_version(self, ds):
        """TC-WFS-002: 内容变更 → v2，旧版本仍存在"""
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1())
        changed = [_st_node("n1", 1, title="受理改"), _st_node("n2", 2, title="审批")]
        result = publish_workflow(ds, workflow_key="wf-a", name="流程A",
                                  nodes=changed)
        assert result["version"] == 2
        assert result["published"] is True
        assert [v["version"] for v in list_versions(ds, "wf-a")] == [1, 2]

    def test_old_version_row_untouched(self, ds):
        """TC-WFS-003: 只增不改 —— v1 行与 v1 节点内容在发布 v2 后逐字段不变"""
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1())
        v1 = get_workflow(ds, "wf-a", 1)
        v1_nodes = _nodes_by_id(get_nodes(ds, v1["id"], 1))

        publish_workflow(ds, workflow_key="wf-a", name="流程A改名",
                         nodes=[_st_node("n1", 1, title="受理改"), _st_node("n2", 2)])

        assert get_workflow(ds, "wf-a", 1)["name"] == "流程A"
        assert _nodes_by_id(get_nodes(ds, v1["id"], 1))["n1"]["title"] == "受理"

    def test_idempotent_publish_same_content(self, ds):
        """TC-WFS-004: 内容等价 → published=False，不新增版本行"""
        first = publish_workflow(ds, workflow_key="wf-a", name="流程A",
                                 nodes=_trunk_v1())
        again = publish_workflow(ds, workflow_key="wf-a", name="流程A",
                                 nodes=_trunk_v1())
        assert again["published"] is False
        assert again["version"] == first["version"]
        assert again["workflow_id"] == first["workflow_id"]
        assert latest_version(ds, "wf-a") == 1
        assert len(list_versions(ds, "wf-a")) == 1

    def test_idempotent_when_only_edges_change(self, ds):
        """TC-WFS-005: 节点相同但边不同 → 视为新版本（边属内容）"""
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1(),
                         edges=[])
        result = publish_workflow(ds, workflow_key="wf-a", name="流程A",
                                  nodes=_trunk_v1(),
                                  edges=[{"from": "n1", "to": "n2"}])
        assert result["version"] == 2
        assert result["published"] is True

    def test_invalid_definition_rejected_without_version_row(self, ds):
        """TC-WFS-006: 跨分支块合并（非法定义）→ 抛错且不落版本行"""
        illegal = [
            _st_node("n1", 1),
            _st_node("a1", 2, parent=1, group="g1"),
            _st_node("b1", 3, parent=1, group="g2"),
            _st_node("j", 4, parent=1, group="g1"),
        ]
        edges = [{"from": "a1", "to": "j"}, {"from": "b1", "to": "j"}]
        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ds, workflow_key="wf-a", name="流程A",
                             nodes=illegal, edges=edges)
        assert [f.code for f in exc.value.findings] == ["MULTI_PARENT_NOT_ALLOWED"]
        assert latest_version(ds, "wf-a") == 0

    def test_blank_key_rejected(self, ds):
        """TC-WFS-007: workflow_key 为空 → WorkflowStoreError"""
        with pytest.raises(WorkflowStoreError):
            publish_workflow(ds, workflow_key="  ", name="流程A", nodes=_trunk_v1())

    def test_blank_name_rejected(self, ds):
        """TC-WFS-008: name 为空 → WorkflowStoreError"""
        with pytest.raises(WorkflowStoreError):
            publish_workflow(ds, workflow_key="wf-a", name="", nodes=_trunk_v1())

    def test_bad_trigger_kind_rejected(self, ds):
        """TC-WFS-009: trigger_kind 不在值域 → WorkflowStoreError"""
        assert TRIGGER_KINDS == ("manual", "schedule", "event", "api")
        with pytest.raises(WorkflowStoreError):
            publish_workflow(ds, workflow_key="wf-a", name="流程A",
                             nodes=_trunk_v1(), trigger_kind="bogus")

    def test_all_trigger_kinds_accepted(self, ds):
        """TC-WFS-010: 值域内每种 trigger_kind 均可发布（event/schedule 需合法 trigger_expr）"""
        exprs = {
            "event": json.dumps({"event": "outbound_completed"}),
            "schedule": json.dumps({"cron": "0 3 * * *"}),
        }
        for kind in TRIGGER_KINDS:
            result = publish_workflow(ds, workflow_key=f"wf-{kind}",
                                      name=f"流程{kind}", nodes=_trunk_v1(),
                                      trigger_kind=kind, trigger_expr=exprs.get(kind, ""))
            assert result["published"] is True

    def test_event_trigger_without_expr_rejected(self, ds):
        """TC-WFS-011: kind=event 缺 trigger_expr → 定义期拒绝且不落版本行"""
        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ds, workflow_key="wf-e", name="流程E",
                             nodes=_trunk_v1(), trigger_kind="event")
        assert exc.value.findings[0].code == "TRIGGER_EXPR_MISSING"
        assert latest_version(ds, "wf-e") == 0

    def test_event_trigger_bad_json_rejected(self, ds):
        """TC-WFS-012: kind=event 的 trigger_expr 非 JSON / 缺 event 名 → 拒绝"""
        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ds, workflow_key="wf-e", name="流程E",
                             nodes=_trunk_v1(), trigger_kind="event",
                             trigger_expr="not-json")
        assert exc.value.findings[0].code == "TRIGGER_EXPR_NOT_JSON"

        with pytest.raises(WorkflowDefinitionError) as exc2:
            publish_workflow(ds, workflow_key="wf-e", name="流程E",
                             nodes=_trunk_v1(), trigger_kind="event",
                             trigger_expr=json.dumps({"when": "x == 1"}))
        assert exc2.value.findings[0].code == "TRIGGER_EVENT_NAME_MISSING"
        assert latest_version(ds, "wf-e") == 0

    def test_event_trigger_bad_condition_rejected(self, ds):
        """TC-WFS-013: when 含非白名单表达式 → 定义期拒绝（不发明表达式语言）"""
        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ds, workflow_key="wf-e", name="流程E",
                             nodes=_trunk_v1(), trigger_kind="event",
                             trigger_expr=json.dumps(
                                 {"event": "e", "when": "__import__('os')"}))
        assert exc.value.findings[0].code == "TRIGGER_WHEN_INVALID"

    def test_non_event_kind_needs_no_expr(self, ds):
        """TC-WFS-014: manual / api 不要求 trigger_expr"""
        for kind in ("manual", "api"):
            result = publish_workflow(ds, workflow_key=f"wf-{kind}",
                                      name=f"流程{kind}", nodes=_trunk_v1(),
                                      trigger_kind=kind)
            assert result["published"] is True

    def test_schedule_trigger_without_expr_rejected(self, ds):
        """TC-WFS-015: kind=schedule 缺 trigger_expr → 定义期拒绝且不落版本行"""
        with pytest.raises(WorkflowDefinitionError) as exc:
            publish_workflow(ds, workflow_key="wf-s", name="流程S",
                             nodes=_trunk_v1(), trigger_kind="schedule")
        assert exc.value.findings[0].code == "TRIGGER_EXPR_MISSING"
        assert latest_version(ds, "wf-s") == 0


# ─────────────────────────────────────────────────────────────────────────────
# 读取
# ─────────────────────────────────────────────────────────────────────────────

class TestRead:

    def test_latest_version_zero_when_absent(self, ds):
        """TC-WFS-020: 未发布的 key → latest_version=0，get_workflow=None"""
        assert latest_version(ds, "nope") == 0
        assert get_workflow(ds, "nope") is None

    def test_get_workflow_defaults_to_latest(self, ds):
        """TC-WFS-021: version=None 取最新版"""
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1())
        publish_workflow(ds, workflow_key="wf-a", name="流程A改名",
                         nodes=[_st_node("n1", 1, title="改")])
        assert get_workflow(ds, "wf-a")["version"] == 2
        assert get_workflow(ds, "wf-a")["name"] == "流程A改名"

    def test_nodes_sorted_by_step_number(self, ds):
        """TC-WFS-022: get_nodes 按 step_number 升序返回"""
        nodes = [_st_node("n3", 3), _st_node("n1", 1), _st_node("n2", 2)]
        result = publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=nodes)
        ordered = get_nodes(ds, result["workflow_id"], result["version"])
        assert [n["node_id"] for n in ordered] == ["n1", "n2", "n3"]

    def test_branch_node_fields_persisted(self, ds):
        """TC-WFS-023: 分支块节点的 parent_step_number / group_name 正确落库"""
        nodes = [
            _st_node("n1", 1),
            _st_node("a1", 2, parent=1, group="g"),
        ]
        result = publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=nodes)
        stored = _nodes_by_id(get_nodes(ds, result["workflow_id"], result["version"]))
        assert stored["a1"]["parent_step_number"] == 1
        assert stored["a1"]["group_name"] == "g"
        assert stored["n1"]["parent_step_number"] is None
        assert stored["n1"]["group_name"] is None

    def test_node_defaults_applied(self, ds):
        """TC-WFS-024: 未声明字段落库为默认值"""
        result = publish_workflow(ds, workflow_key="wf-a", name="流程A",
                                  nodes=[_st_node("n1", 1)])
        stored = _nodes_by_id(get_nodes(ds, result["workflow_id"], result["version"]))
        node = stored["n1"]
        assert node["type"] == "story"
        assert node["priority"] == "P2"
        assert node["assign_policy"] == "direct"
        assert node["claim_timeout_seconds"] == 300

    def test_load_definition_shape(self, ds):
        """TC-WFS-025: load_definition 返回 {workflow, nodes, edges}"""
        edges = [{"from": "n1", "to": "n2", "when": "done"}]
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1(),
                         edges=edges)
        definition = load_definition(ds, "wf-a")
        assert set(definition) == {"workflow", "nodes", "edges"}
        assert definition["workflow"]["version"] == 1
        assert [n["node_id"] for n in definition["nodes"]] == ["n1", "n2"]
        assert definition["edges"] == edges

    def test_load_definition_missing_raises(self, ds):
        """TC-WFS-026: 定义不存在 → WorkflowStoreError"""
        with pytest.raises(WorkflowStoreError):
            load_definition(ds, "nope")

    def test_workflow_json_columns_roundtrip(self, ds):
        """TC-WFS-027: sla / meta 以 JSON 往返（不是原样字符串）"""
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1(),
                         sla={"total_hours": 8}, meta_kv={"tier": "gold"})
        workflow = get_workflow(ds, "wf-a")
        assert workflow["sla"] == {"total_hours": 8}
        assert workflow["meta"] == {"tier": "gold"}

    def test_list_latest_workflows_one_row_per_key(self, ds):
        """TC-WFS-028: list_latest_workflows 每 key 只回最新版"""
        publish_workflow(ds, workflow_key="wf-a", name="流程A", nodes=_trunk_v1())
        publish_workflow(ds, workflow_key="wf-a", name="流程A改名",
                         nodes=[_st_node("n1", 1, title="改")])
        publish_workflow(ds, workflow_key="wf-b", name="流程B", nodes=_trunk_v1())

        rows = list_latest_workflows(ds)
        assert [(r["workflow_key"], r["version"]) for r in rows] == [("wf-a", 2),
                                                                    ("wf-b", 1)]
        assert rows[0]["name"] == "流程A改名"

    def test_list_latest_workflows_filter_by_trigger_kind(self, ds):
        """TC-WFS-029: 可按 trigger_kind 过滤（C3 事件触发只扫 event 类）"""
        publish_workflow(ds, workflow_key="wf-m", name="手动", nodes=_trunk_v1(),
                         trigger_kind="manual")
        publish_workflow(ds, workflow_key="wf-e", name="事件", nodes=_trunk_v1(),
                         trigger_kind="event",
                         trigger_expr=json.dumps({"event": "outbound_completed"}))
        rows = list_latest_workflows(ds, trigger_kind="event")
        assert [r["workflow_key"] for r in rows] == ["wf-e"]
        assert rows[0]["trigger_expr"] == json.dumps({"event": "outbound_completed"})