# -*- coding: utf-8 -*-
"""M0：履约编排模板声明化（YAML 单一真源）—— 等价性 / 加载期校验 / 步骤元数据

依据: docs/specs/spec-fulfillment-orchestration-wiring-2026-12-12.md
        §8-V6（golden 等价）/ §9.1（本文件的 6 个用例）/ §6.3（六条加载期校验）/ §12-2（key 归一）

覆盖目标:
  1. **V6 golden 等价**：`registry()` 产出的节点/边/名称与迁移前 Python 常量逐字段相等
     （golden 数据为迁移前 `fulfillment_templates.py` 的静态结构原文；唯一允许的增量是
     节点 `meta` 里新增的 `planning` / `change` 两键，见 §6.1）
  2. 步骤元数据落库：`task_templates.meta` 里有 `planning.lead_time_minutes` /
     `planning.expected_status` / `change.on_cancel_action`
  3. 声明非法 → `ORCHESTRATION_TEMPLATE_INVALID` 拒载（9 种坏声明）
  4. 路由规则表引用未声明的 `workflow_key` → `ensure_templates` 抛错（D3：规则只能引用）
  5. registry 按文件指纹缓存：文件变更后重载，返回值为深拷贝不影响缓存
  6. `v541` 归一迁移：旧 key 清零、可重复执行、可回滚
"""

# ALLOW_SQLITE_SYNTAX: 编排表/v541 路由规则临时表 DDL 经 new_compat_conn 翻译，双后端已验证。
# ALLOW_RAW_SQL: 测试自建最小临时表并播种路由规则行。
import copy
import json
import os

import pytest
import yaml

from meta.core.task_schema import ensure_task_tables
from meta.migrations import v541__rename_wf_fulfill_mixed as v541
from meta.tests.test_db_support import new_compat_conn
from meta.services.fulfillment_templates import (
    SCHEMA_DIR,
    SCHEMA_FILE,
    OrchestrationTemplateError,
    TEMPLATES,
    WORKFLOW_KEYS,
    WORKFLOW_MIXED,
    WORKFLOW_MTO,
    WORKFLOW_SERVICE,
    WORKFLOW_STOCK,
    ensure_templates,
    load_orchestration,
    registry,
    validate_rule_references,
)
from meta.tests.factories._raw_sql_bridge import insert

pytestmark = pytest.mark.unit

STEP_META_KEYS = ("planning", "change", "hold_codes", "followup")


# ─────────────────────────────────────────────────────────────────────────────
# golden：迁移前静态结构（逐字取自旧 `fulfillment_templates.py`）
#   行格式: (node_id, step_number, title, description, type, executor_type,
#            executor_config, legacy_meta)
# ─────────────────────────────────────────────────────────────────────────────
LEGACY_STEPS = {
    WORKFLOW_STOCK: [
        ("pick", 1, "拣货", None, "task", "system",
         {"action_id": "shipment.pick", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("ship", 2, "发货", None, "task", "system",
         {"action_id": "shipment.ship", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("deliver", 3, "签收", None, "task", "system",
         {"action_id": "shipment.deliver", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("exception", 4, "发运异常处置", "承运商改派 / 重试决策", "task", "human",
         None, None),
    ],
    WORKFLOW_MTO: [
        ("produce", 1, "生产完工确认", "生产负责人确认工单完工", "task", "human",
         None, None),
        ("pick", 2, "拣货", None, "task", "system",
         {"action_id": "shipment.pick", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("ship", 3, "发货", None, "task", "system",
         {"action_id": "shipment.ship", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("deliver", 4, "签收", None, "task", "system",
         {"action_id": "shipment.deliver", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("exception", 5, "发运异常处置", "承运商改派 / 重试决策", "task", "human",
         None, None),
        ("produce_exception", 6, "生产异常处置",
         "未完工 / 缺料 / 入库不足的补救决策", "task", "human", None, None),
    ],
    WORKFLOW_SERVICE: [
        ("dispatch", 1, "服务派工", None, "task", "system",
         {"action_id": "work_order.dispatch", "target_object": "work_orders"},
         {"target_object": "work_orders"}),
        ("onsite", 2, "上门服务", None, "task", "human", None, None),
        ("confirm", 3, "服务确认", None, "approval", "human",
         {"decision_actions": {"approve": "work_order.confirm",
                               "reject": "work_order.rework"}}, None),
        ("close", 4, "工单关闭", None, "task", "system",
         {"action_id": "work_order.close", "target_object": "work_orders"},
         {"target_object": "work_orders"}),
    ],
    WORKFLOW_MIXED: [
        ("ship", 1, "发货", None, "task", "system",
         {"action_id": "shipment.ship", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("deliver", 2, "签收", None, "task", "system",
         {"action_id": "shipment.deliver", "target_object": "shipments"},
         {"target_object": "shipments"}),
        ("install", 3, "上门安装", None, "task", "system",
         {"action_id": "work_order.install", "target_object": "work_orders"},
         {"target_object": "work_orders"}),
        ("accept", 4, "客户验收", None, "approval", "human",
         {"decision_actions": {"approve": "work_order.close",
                               "reject": "work_order.rework"}}, None),
    ],
}

LEGACY_HEADERS = {
    WORKFLOW_STOCK: ("履约编排 - 备货出库", "拣货 → 发货 → 签收（发运失败转异常处置）"),
    WORKFLOW_MTO: ("履约编排 - 按单生产",
                   "生产完工 → 拣货 → 发货 → 签收（发运失败转异常处置）"),
    WORKFLOW_SERVICE: ("履约编排 - 现场服务", "派工 → 上门 → 服务确认 → 工单关闭"),
    WORKFLOW_MIXED: ("履约编排 - 发货安装混合", "发货 → 签收 → 上门安装 → 客户验收"),
}

LEGACY_EDGES = {
    WORKFLOW_STOCK: [
        {"from": "pick", "to": "ship", "when": "done"},
        {"from": "ship", "to": "deliver", "when": "done"},
        {"from": "ship", "to": "exception", "when": "failed"},
    ],
    WORKFLOW_MTO: [
        {"from": "produce", "to": "pick", "when": "done"},
        {"from": "pick", "to": "ship", "when": "done"},
        {"from": "ship", "to": "deliver", "when": "done"},
        {"from": "produce", "to": "produce_exception", "when": "failed"},
        {"from": "ship", "to": "exception", "when": "failed"},
    ],
    WORKFLOW_SERVICE: [
        {"from": "dispatch", "to": "onsite", "when": "done"},
        {"from": "onsite", "to": "confirm", "when": "done"},
        {"from": "confirm", "to": "close", "when": "done"},
    ],
    WORKFLOW_MIXED: [
        {"from": "ship", "to": "deliver", "when": "done"},
        {"from": "deliver", "to": "install", "when": "done"},
        {"from": "install", "to": "accept", "when": "done"},
    ],
}


def _legacy_node(row):
    node_id, step_number, title, description, node_type, executor, config, meta = row
    node = {
        "node_id": node_id,
        "step_number": step_number,
        "title": title,
        "description": description,
        "type": node_type,
        "executor_type": executor,
        "assign_policy": "direct" if executor == "system" else "claim",
    }
    if executor == "system":
        node["executor_assignee"] = "system"
    node["executor_config"] = config
    if meta:
        node["meta"] = meta
    return node


def _strip_step_meta(node):
    """去掉 M0 新增的 planning / change，得到「迁移前形态」的节点。"""
    view = {key: copy.deepcopy(value) for key, value in node.items() if key != "meta"}
    meta = {key: value for key, value in (node.get("meta") or {}).items()
            if key not in STEP_META_KEYS}
    if meta:
        view["meta"] = meta
    return view


# ─────────────────────────────────────────────────────────────────────────────
# 用例 1：V6 golden 等价
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("workflow_key", [WORKFLOW_STOCK, WORKFLOW_MTO,
                                          WORKFLOW_SERVICE, WORKFLOW_MIXED])
def test_registry_matches_legacy_golden(workflow_key):
    spec = registry()[workflow_key]

    name, description = LEGACY_HEADERS[workflow_key]
    assert spec["name"] == name
    assert spec["description"] == description

    expected_nodes = [_legacy_node(row) for row in LEGACY_STEPS[workflow_key]]
    assert [_strip_step_meta(node) for node in spec["nodes"]] == expected_nodes
    assert spec["edges"] == LEGACY_EDGES[workflow_key]


def test_registry_keys_are_single_source():
    assert set(TEMPLATES) == set(WORKFLOW_KEYS)
    assert set(WORKFLOW_KEYS) == {
        WORKFLOW_STOCK, WORKFLOW_MTO, WORKFLOW_SERVICE, WORKFLOW_MIXED}
    assert WORKFLOW_MIXED == "wf-fulfill-mixed"  # §12-2 归一后的唯一拼写


# ─────────────────────────────────────────────────────────────────────────────
# 用例 2：步骤元数据落 task_templates.meta
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture()
def ds(tmp_path):
    from meta.services.fulfillment_action_registrations import register_fulfillment_actions

    register_fulfillment_actions()  # publish_workflow 校验节点 action_id 已注册（E14）
    source = new_compat_conn("m0_orchestration.db", tmp_path=tmp_path)
    try:
        with source.transaction():
            ensure_task_tables(source)
        yield source
    finally:
        source.close()


def _published_meta(ds, workflow_key, node_id):
    workflow_id = ds.execute(
        "SELECT id FROM workflows WHERE workflow_key = ? AND version = 1",
        (workflow_key,)).fetchone()[0]
    row = ds.execute(
        "SELECT meta FROM task_templates WHERE workflow_id = ? AND node_id = ?",
        (workflow_id, node_id)).fetchone()
    return json.loads(row[0]) if row[0] else {}


def test_step_metadata_published_to_task_templates_meta(ds):
    ensure_templates(ds)

    plan = _published_meta(ds, WORKFLOW_STOCK, "pick")
    assert plan["target_object"] == "shipments"
    assert plan["planning"] == {
        "lead_time_minutes": 120, "expected_status": "staged", "completion_step": "pick"}
    assert plan["change"] == {
        "on_update_action": "shipment.pick", "on_cancel_action": "shipment.reverse",
        "delta_keys": ["qty", "item_id"]}

    # 人工节点没有 executor_config，但同样带 planning（异常分支也要计入进度分母）
    exception_meta = _published_meta(ds, WORKFLOW_STOCK, "exception")
    assert exception_meta["planning"]["completion_step"] == "exception"
    assert "change" not in exception_meta

    # 服务模板的决策节点：decision_actions 与 planning 同时落库
    confirm_meta = _published_meta(ds, WORKFLOW_SERVICE, "confirm")
    assert confirm_meta["planning"]["expected_status"] == "Resolved"


# ─────────────────────────────────────────────────────────────────────────────
# 用例 3：坏声明拒载（§6.3 六条校验）
# ─────────────────────────────────────────────────────────────────────────────

def _declaration():
    with SCHEMA_FILE.open("r", encoding="utf-8") as handle:
        return copy.deepcopy(yaml.safe_load(handle))


def _first_system_step(workflow):
    return next(step for step in workflow["steps"] if step["executor"] == "system")


def _dup_step_key(data):
    first = data["workflows"][WORKFLOW_STOCK]["steps"][0]
    data["workflows"][WORKFLOW_STOCK]["steps"].append(copy.deepcopy(first))


def _branch_endpoint(data):
    data["workflows"][WORKFLOW_STOCK]["branches"][0]["to"] = "nope"


def _branch_when(data):
    data["workflows"][WORKFLOW_STOCK]["branches"][0]["when"] = "timeout"


def _completion_step(data):
    data["workflows"][WORKFLOW_STOCK]["steps"][0]["planning"]["completion_step"] = "nope"


def _expected_status(data):
    data["workflows"][WORKFLOW_STOCK]["steps"][0]["planning"]["expected_status"] = "bogus"


def _severity_missing(data):
    data["severity"].pop(WORKFLOW_SERVICE)


def _key_prefix(data):
    workflows = data["workflows"]
    workflows["wf-other-service"] = workflows.pop(WORKFLOW_SERVICE)


def _system_without_action(data):
    _first_system_step(data["workflows"][WORKFLOW_STOCK]).pop("action_id")


def _workflow_missing(data):
    workflows = data["workflows"]
    workflows.pop(WORKFLOW_SERVICE)
    data["severity"].pop(WORKFLOW_SERVICE)


BAD_DECLARATIONS = [
    ("duplicate-step-key", _dup_step_key),
    ("branch-endpoint", _branch_endpoint),
    ("branch-when", _branch_when),
    ("completion-step", _completion_step),
    ("expected-status", _expected_status),
    ("severity-missing", _severity_missing),
    ("key-prefix", _key_prefix),
    ("system-without-action", _system_without_action),
    ("workflow-missing", _workflow_missing),
]


@pytest.mark.parametrize("case,mutate", BAD_DECLARATIONS,
                         ids=[case for case, _mutate in BAD_DECLARATIONS])
def test_invalid_declaration_is_rejected(tmp_path, case, mutate):
    data = _declaration()
    mutate(data)
    bad_file = tmp_path / ("bad_%s.yaml" % case)
    with bad_file.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, allow_unicode=True)

    with pytest.raises(OrchestrationTemplateError) as excinfo:
        load_orchestration(bad_file, schema_dir=SCHEMA_DIR)
    assert excinfo.value.code == "ORCHESTRATION_TEMPLATE_INVALID"


def test_unknown_target_schema_only_warns(tmp_path):
    """D5：读不到对端状态枚举只 warn —— 新对象 schema 未落地不应阻断启动。"""
    empty_dir = tmp_path / "schemas"
    empty_dir.mkdir()
    data = load_orchestration(SCHEMA_FILE, schema_dir=empty_dir)
    assert WORKFLOW_STOCK in data["workflows"]


# ─────────────────────────────────────────────────────────────────────────────
# 用例 4：规则表只能引用已声明 key（§6.3-6 / D3）
# ─────────────────────────────────────────────────────────────────────────────

class _StubDS:
    def __init__(self, keys):
        self.keys = keys

    def execute(self, sql, params=None):
        """供租户列探针使用：桩表带 tenant_id 列。"""
        class _Cursor:
            def fetchall(self):
                return [(0, "tenant_id", "INTEGER")]
        return _Cursor()

    def query(self, sql, params=None):
        return [{"workflow_key": key} for key in self.keys]


def test_rules_must_reference_declared_keys():
    validate_rule_references(_StubDS([WORKFLOW_STOCK, WORKFLOW_MIXED]))

    with pytest.raises(OrchestrationTemplateError):
        validate_rule_references(_StubDS([WORKFLOW_STOCK, "wf-fulfilled-mixed"]))


def test_rule_check_skipped_when_table_absent(ds):
    """规则表未建时跳过（路由层自己会抛 DEFAULT_ROUTING_MISS），不误伤模板发布。"""
    assert ensure_templates(ds)


# ─────────────────────────────────────────────────────────────────────────────
# 用例 5：registry 缓存（文件指纹失效 + 深拷贝隔离）
# ─────────────────────────────────────────────────────────────────────────────

def test_registry_cache_reloads_on_file_change_and_is_isolated(tmp_path):
    target = tmp_path / "orchestration.yaml"
    with SCHEMA_FILE.open("r", encoding="utf-8") as handle:
        original = handle.read()
    target.write_text(original, encoding="utf-8")

    first = registry(target, schema_dir=SCHEMA_DIR)
    assert first[WORKFLOW_STOCK]["name"] == "履约编排 - 备货出库"

    # 返回深拷贝：调用方改结果不影响缓存
    first[WORKFLOW_STOCK]["name"] = "被调用方改坏的名字"
    assert registry(target, schema_dir=SCHEMA_DIR)[WORKFLOW_STOCK]["name"] == "履约编排 - 备货出库"

    # 文件变化（同时推进 mtime）后应重载
    target.write_text(original.replace(
        "履约编排 - 备货出库", "履约编排 - 备货出库V2"), encoding="utf-8")
    stamp = os.stat(target).st_mtime_ns + 10 ** 9
    os.utime(target, ns=(stamp, stamp))
    assert registry(target, schema_dir=SCHEMA_DIR)[WORKFLOW_STOCK]["name"] == "履约编排 - 备货出库V2"


# ─────────────────────────────────────────────────────────────────────────────
# 用例 6：v541 归一迁移（幂等 + 可回滚）
# ─────────────────────────────────────────────────────────────────────────────

RULES_DDL = """
CREATE TABLE IF NOT EXISTS fulfillment_routing_rules (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    priority     INTEGER NOT NULL DEFAULT 100,
    workflow_key TEXT NOT NULL
)
"""


def _rule_keys(conn, key):
    return conn.execute(
        "SELECT COUNT(*) FROM fulfillment_routing_rules WHERE workflow_key = ?",
        (key,)).fetchone()[0]


@pytest.fixture()
def rules_db(tmp_path):
    conn = new_compat_conn("v541.db", tmp_path=tmp_path)
    try:
        conn.execute(RULES_DDL)
        insert(conn, "fulfillment_routing_rules",
               rows=[{"priority": 10, "workflow_key": WORKFLOW_STOCK},
                     {"priority": 100, "workflow_key": "wf-fulfilled-mixed"}])
        conn.commit()
        yield conn
    finally:
        conn.close()


def test_v541_renames_key_idempotently(rules_db):
    assert v541.migrate_conn(rules_db) is True
    rules_db.commit()
    assert _rule_keys(rules_db, "wf-fulfilled-mixed") == 0
    assert _rule_keys(rules_db, WORKFLOW_MIXED) == 1
    assert _rule_keys(rules_db, WORKFLOW_STOCK) == 1  # 其它规则不受影响
    assert v541.verify_conn(rules_db) is True

    assert v541.migrate_conn(rules_db) is True  # 二次执行幂等
    rules_db.commit()
    assert _rule_keys(rules_db, WORKFLOW_MIXED) == 1


def test_v541_rollback_restores_legacy_key(rules_db):
    assert v541.migrate_conn(rules_db) is True
    rules_db.commit()
    assert v541.rollback_conn(rules_db) is True
    rules_db.commit()
    assert _rule_keys(rules_db, "wf-fulfilled-mixed") == 1
    assert _rule_keys(rules_db, WORKFLOW_MIXED) == 0
    assert v541.verify_conn(rules_db) is False

# --- P2 PG 兼容（批 70）: 会话级种子克隆 PG 数据源 + 默认租户上下文 ---
import pytest as _p2_pytest


@_p2_pytest.fixture(scope='session', autouse=True)
def _p2_bind_pg_seed_session(request, tmp_path_factory):
    from meta.core import db_backends as _p2_db
    if _p2_db.resolve_test_backend() != _p2_db.BACKEND_PG:
        yield
        return
    from meta.tests import test_db_support as _p2_tds
    seed = request.getfixturevalue('platform_migrated_seed')
    _p2_tds.bind_session_env(seed, tmp_path_factory.mktemp('seed'))
    from meta.core.tenant_context import tenant_scope
    try:
        with tenant_scope(1):
            yield
    finally:
        _p2_tds.release_session_env()
