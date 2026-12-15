# -*- coding: utf-8 -*-
"""履约编排模板 loader —— 声明真源在 `meta/schemas/fulfillment_orchestration.yaml`

依据:
  docs/specs/spec-fulfillment-orchestration-wiring-2026-12-12.md
    §4-F1/F2（模板真源唯一）/ §5.2（读路径）/ §6.1-§6.3（结构与加载期校验）/ §13-M0

口径:
  · **本模块不持有步骤常量**。四个模板的名称、步骤、分支、步骤元数据（planning / change）
    全部来自 YAML；`workflows` / `task_templates` 只是 `publish_workflow` 生成的只读快照。
  · 加载期做 §6.3 的六条校验：key 唯一、边端点存在、completion_step 存在、
    expected_status ∈ 目标对象 schema 枚举（读不到只 warn）、severity 覆盖全部 workflow、
    路由规则表的 workflow_key ⊆ registry（第 6 条需要 data_source，在 ensure_templates 入口执行）。
  · 另有 P1-A 的 `holds:` 校验：目标 step 必须存在（`*` 仅限 system 保留码）、
    `stop_in_progress` 必须 bool、`change_in_progress` 必须声明 system: true。
  · `expected_status` 只引用对端 schema 的状态枚举（D5），不在编排侧复制词表。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import yaml

from meta.core.tenant_sql_guard import tenant_scoped_query
from meta.core.workflow_store import publish_workflow

SCHEMA_FILE = (Path(__file__).resolve().parents[1]
               / "schemas" / "fulfillment_orchestration.yaml")
SCHEMA_DIR = SCHEMA_FILE.parent

# 键清单的唯一真源是 YAML；下列常量只为既有调用方保留（加载期做交叉校验，防漂移）
WORKFLOW_STOCK = "wf-fulfill-stock"
WORKFLOW_MTO = "wf-fulfill-mto"
WORKFLOW_SERVICE = "wf-fulfill-service"
WORKFLOW_MIXED = "wf-fulfill-mixed"

_DECLARED_KEYS = (WORKFLOW_STOCK, WORKFLOW_MTO, WORKFLOW_SERVICE, WORKFLOW_MIXED)

#: §6.3 统一错误码：加载期校验失败即拒绝启动
ERROR_CODE = "ORCHESTRATION_TEMPLATE_INVALID"

_WORKFLOW_EDGE_WHENS = ("done", "failed")


class OrchestrationTemplateError(ValueError):
    """模板声明非法（§6.3 六条校验任一失败）。"""

    code = ERROR_CODE

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__("%s: %s" % (ERROR_CODE, detail))


# ─────────────────────────────────────────────────────────────────────────────
# 读取 + 校验（L1 → registry）
# ─────────────────────────────────────────────────────────────────────────────

def _read_declaration(path: Optional[Path] = None) -> Dict[str, Any]:
    target = Path(path) if path else SCHEMA_FILE
    try:
        with target.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except FileNotFoundError:
        raise OrchestrationTemplateError("声明文件不存在: %s" % target)
    except yaml.YAMLError as exc:
        raise OrchestrationTemplateError("YAML 解析失败 %s: %s" % (target, exc))
    if not isinstance(data, dict):
        raise OrchestrationTemplateError("声明文件根节点必须是映射: %s" % target)
    return data


def _schema_state_values(object_name: str, schema_dir: Path) -> Optional[Set[str]]:
    """读对端对象 schema 的状态枚举（D5：只引用不复制）。

    返回 None 表示「读不到」——调用方只 warn，不阻断（例如新对象 schema 尚未落地）。
    """
    names = [object_name]
    if object_name.endswith("s"):
        names.append(object_name[:-1])
    for name in names:
        file_path = schema_dir / ("%s.yaml" % name)
        if not file_path.exists():
            continue
        try:
            with file_path.open("r", encoding="utf-8") as handle:
                spec = yaml.safe_load(handle)
        except yaml.YAMLError:
            return None
        fields = (spec or {}).get("fields") or []
        for field in fields:
            if isinstance(field, dict) and field.get("id") == "status":
                values = field.get("enum_values") or []
                return {str(item.get("value")) for item in values
                        if isinstance(item, dict) and item.get("value") is not None}
        return None
    return None


def _validate_declaration(data: Dict[str, Any], schema_dir: Path) -> List[str]:
    """§6.3 的校验 1-5；返回 warn 列表（校验失败直接抛错）。"""
    warnings: List[str] = []
    workflows = data.get("workflows")
    if not isinstance(workflows, dict) or not workflows:
        raise OrchestrationTemplateError("workflows 段缺失或为空")

    severity = data.get("severity")
    if not isinstance(severity, dict):
        raise OrchestrationTemplateError("severity 段缺失（多行聚合与归一都需要它）")
    missing_severity = sorted(set(workflows) - set(severity))
    extra_severity = sorted(set(severity) - set(workflows))
    if missing_severity or extra_severity:
        raise OrchestrationTemplateError(
            "severity 与 workflows 键不一致: 缺 %s / 多 %s"
            % (missing_severity, extra_severity))

    all_step_keys: Set[str] = set()
    for workflow_key, workflow in workflows.items():
        if not str(workflow_key).startswith("wf-fulfill-"):
            raise OrchestrationTemplateError(
                "workflow_key 命名非法（须 wf-fulfill- 前缀）: %s" % workflow_key)
        steps = (workflow or {}).get("steps")
        if not isinstance(steps, list) or not steps:
            raise OrchestrationTemplateError("%s: steps 缺失或为空" % workflow_key)
        all_step_keys.update(
            {str(step.get("key")) for step in steps if isinstance(step, dict)})

        # 校验 1：同 workflow 内 steps[].key 唯一
        keys = [step.get("key") for step in steps if isinstance(step, dict)]
        if len(keys) != len(steps):
            raise OrchestrationTemplateError("%s: steps 每项必须是映射" % workflow_key)
        if any(not key for key in keys):
            raise OrchestrationTemplateError("%s: 存在空 step key" % workflow_key)
        duplicated = sorted({key for key in keys if keys.count(key) > 1})
        if duplicated:
            raise OrchestrationTemplateError(
                "%s: step key 重复 %s" % (workflow_key, duplicated))
        key_set = set(keys)

        # 校验 2：branches[].from/.to 必须存在于 steps，when 限定取值
        for branch in (workflow.get("branches") or []):
            if not isinstance(branch, dict):
                raise OrchestrationTemplateError(
                    "%s: branches 每项必须是映射" % workflow_key)
            for side in ("from", "to"):
                if branch.get(side) not in key_set:
                    raise OrchestrationTemplateError(
                        "%s: branch %s 端点 %r 不在 steps 中"
                        % (workflow_key, side, branch.get(side)))
            if branch.get("when") not in _WORKFLOW_EDGE_WHENS:
                raise OrchestrationTemplateError(
                    "%s: branch %s→%s 的 when=%r 非法（仅 %s）"
                    % (workflow_key, branch.get("from"), branch.get("to"),
                       branch.get("when"), list(_WORKFLOW_EDGE_WHENS)))

        for step in steps:
            if step.get("executor") not in ("system", "human"):
                raise OrchestrationTemplateError(
                    "%s/%s: executor 必须是 system 或 human"
                    % (workflow_key, step.get("key")))
            if step.get("executor") == "system":
                for required in ("action_id", "target_object"):
                    if not step.get(required):
                        raise OrchestrationTemplateError(
                            "%s/%s: system 步骤缺 %s"
                            % (workflow_key, step.get("key"), required))

            planning = step.get("planning") or {}
            if planning:
                lead_time = planning.get("lead_time_minutes")
                if not isinstance(lead_time, int) or lead_time <= 0:
                    raise OrchestrationTemplateError(
                        "%s/%s: planning.lead_time_minutes 必须是正整数"
                        % (workflow_key, step.get("key")))
                # 校验 3：completion_step 必须存在于 steps
                if planning.get("completion_step") not in key_set:
                    raise OrchestrationTemplateError(
                        "%s/%s: planning.completion_step=%r 不在 steps 中"
                        % (workflow_key, step.get("key"),
                           planning.get("completion_step")))
                # 校验 4：expected_status ∈ 目标对象 schema 状态枚举（读不到只 warn）
                expected = planning.get("expected_status")
                if expected is not None:
                    target = step.get("target_object")
                    if not target:
                        # 人工节点不声明 target_object（见 golden：不得给 human 节点加 meta），
                        # 无从读枚举 → 只 warn，与「schema 未落地」同一处置口径
                        warnings.append(
                            "%s/%s: 未声明 target_object，expected_status=%r 未校验"
                            % (workflow_key, step.get("key"), expected))
                        continue
                    values = _schema_state_values(str(target), schema_dir)
                    if values is None:
                        warnings.append(
                            "%s/%s: 读不到 %s 的状态枚举，expected_status=%r 未校验"
                            % (workflow_key, step.get("key"), target, expected))
                    elif str(expected) not in values:
                        raise OrchestrationTemplateError(
                            "%s/%s: expected_status=%r 不在 %s 的状态枚举中（%s）"
                            % (workflow_key, step.get("key"), expected, target,
                               sorted(values)))

            # 校验 4b（P1-C / D24）：followup 是回执时限的唯一声明源，形状必须可派生
            followup = step.get("followup")
            if followup is not None:
                if not isinstance(followup, dict):
                    raise OrchestrationTemplateError(
                        "%s/%s: followup 必须是映射（expect_advice_within_hours）"
                        % (workflow_key, step.get("key")))
                hours = followup.get("expect_advice_within_hours")
                if hours is not None and (
                        isinstance(hours, bool)
                        or not isinstance(hours, (int, float))
                        or hours <= 0):
                    raise OrchestrationTemplateError(
                        "%s/%s: followup.expect_advice_within_hours=%r 必须是正数"
                        % (workflow_key, step.get("key"), hours))

            # 校验 4c（P1-4 / D21）：change 是变更分支的唯一声明源，形状必须可消费
            change = step.get("change")
            if change is not None:
                if not isinstance(change, dict):
                    raise OrchestrationTemplateError(
                        "%s/%s: change 必须是映射（on_update_action / on_cancel_action / "
                        "delta_keys）" % (workflow_key, step.get("key")))
                for action_field in ("on_update_action", "on_cancel_action"):
                    action_id = change.get(action_field)
                    if action_id is not None and (
                            not isinstance(action_id, str) or not action_id.strip()):
                        raise OrchestrationTemplateError(
                            "%s/%s: change.%s=%r 必须是非空字符串"
                            % (workflow_key, step.get("key"), action_field, action_id))
                delta_keys = change.get("delta_keys")
                if delta_keys is not None and (
                        not isinstance(delta_keys, list)
                        or not all(isinstance(key, str) and key.strip()
                                   for key in delta_keys)):
                    raise OrchestrationTemplateError(
                        "%s/%s: change.delta_keys 必须是非空字符串列表"
                        % (workflow_key, step.get("key")))

    # 校验 7（P1-A）：顶层 holds 声明 —— hold 码 → 目标 step / 生效方式
    holds = data.get("holds")
    if holds is not None:
        if not isinstance(holds, dict):
            raise OrchestrationTemplateError(
                "holds 必须是映射（hold 码 → {step, label, stop_in_progress}）")
        for code, decl in holds.items():
            if not isinstance(decl, dict):
                raise OrchestrationTemplateError(
                    "holds.%s 必须是映射（step / label / stop_in_progress）" % code)
            target_step = decl.get("step")
            if target_step == "*":
                # 通配目标只允许系统保留码（如 change_in_progress：作用于当前处理步）
                if not decl.get("system"):
                    raise OrchestrationTemplateError(
                        "holds.%s: step='*' 只允许 system: true 的保留码" % code)
            elif target_step not in all_step_keys:
                raise OrchestrationTemplateError(
                    "holds.%s: step=%r 不在任何 workflow 的 steps 中"
                    % (code, target_step))
            if "stop_in_progress" in decl and not isinstance(
                    decl.get("stop_in_progress"), bool):
                raise OrchestrationTemplateError(
                    "holds.%s: stop_in_progress 必须是 bool" % code)
            if code == "change_in_progress" and not decl.get("system"):
                raise OrchestrationTemplateError(
                    "holds.change_in_progress 是变更窗口保留码，必须声明 system: true")

    # 校验 5（代码侧键清单）：常量与 YAML 不得漂移
    if set(_DECLARED_KEYS) != set(workflows):
        raise OrchestrationTemplateError(
            "代码常量与 YAML workflow key 不一致: 常量 %s / YAML %s"
            % (sorted(_DECLARED_KEYS), sorted(workflows)))
    return warnings


def load_orchestration(path: Optional[Path] = None,
                       *, schema_dir: Optional[Path] = None) -> Dict[str, Any]:
    """读声明 + 校验 1-5，返回原始声明（未构建节点/边）。"""
    data = _read_declaration(path)
    target_dir = Path(schema_dir) if schema_dir else (
        Path(path).parent if path else SCHEMA_DIR)
    for warning in _validate_declaration(data, target_dir):
        print("[orchestration] WARN %s" % warning)
    return data


# ─────────────────────────────────────────────────────────────────────────────
# 声明 → publish_workflow 入参（L2 快照的结构）
# ─────────────────────────────────────────────────────────────────────────────

def _holds_by_step(holds: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """顶层 `holds` → `{step_key: {hold_code: 声明}}`；`step: '*'` 同时落到每个步骤。"""
    by_step: Dict[str, Dict[str, Any]] = {}
    for code, decl in (holds or {}).items():
        if not isinstance(decl, dict):
            continue
        normalized = {
            "label": str(decl.get("label") or code),
            "stop_in_progress": bool(decl.get("stop_in_progress", True)),
            "system": bool(decl.get("system", False)),
        }
        for target in (["*"] if decl.get("step") == "*" else [decl.get("step")]):
            if not target:
                continue
            by_step.setdefault(str(target), {})[str(code)] = normalized
    return by_step


def _build_node(workflow_key: str, step: Dict[str, Any], step_number: int,
                holds: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    executor = step["executor"]
    node: Dict[str, Any] = {
        "node_id": step["key"],
        "step_number": step_number,
        "title": step.get("title") or step["key"],
        "description": step.get("description") or None,
        "type": step.get("type") or "task",
        "executor_type": executor,
    }
    if executor == "system":
        node["assign_policy"] = "direct"
        node["executor_assignee"] = "system"
        node["executor_config"] = {
            "action_id": step["action_id"],
            "target_object": step["target_object"],
        }
    else:
        node["assign_policy"] = "claim"
        decision_actions = step.get("decision_actions")
        node["executor_config"] = (
            {"decision_actions": dict(decision_actions)} if decision_actions else None)

    # 步骤元数据落 task_templates.meta（D4：零迁移，经 workflow_store L144 透传）
    meta: Dict[str, Any] = {}
    if step.get("target_object"):
        meta["target_object"] = step["target_object"]
    if step.get("planning"):
        meta["planning"] = dict(step["planning"])
    if step.get("change"):
        meta["change"] = dict(step["change"])
    if step.get("followup"):
        # D24：回执时限的唯一声明源（运行时按 `ship 完成时间 + N` 派生 expected）
        meta["followup"] = dict(step["followup"])
    if holds:
        # 只盖章 hold 码（行为快照）；label 属展示，走 planning_config 的声明值
        meta["hold_codes"] = sorted(str(code) for code in holds)
    if meta:
        node["meta"] = meta
    return node


def _build_edges(steps: List[Dict[str, Any]],
                 branches: Iterable[Dict[str, Any]]) -> List[Dict[str, str]]:
    """主线 = 未被任何分支引用的步骤（按声明顺序）；分支边追加在主线之后。"""
    branch_list = list(branches or [])
    if any(branch.get("when") != "failed" for branch in branch_list):
        raise OrchestrationTemplateError("M0 只支持 when=failed 的分支")
    off_chain = {branch["to"] for branch in branch_list}
    chain = [step["key"] for step in steps if step["key"] not in off_chain]
    edges = [{"from": src, "to": dst, "when": "done"}
             for src, dst in zip(chain, chain[1:])]
    edges.extend({"from": branch["from"], "to": branch["to"], "when": branch["when"]}
                 for branch in branch_list)
    return edges


_CACHE: Dict[Tuple[str, int, int], Dict[str, Dict[str, Any]]] = {}


def registry(path: Optional[Path] = None,
             *, schema_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """`workflow_key → spec` 的运行时唯一查询口（带文件指纹缓存）。"""
    target = Path(path) if path else SCHEMA_FILE
    stat = target.stat()
    cache_key = (str(target), stat.st_mtime_ns, stat.st_size)
    cached = _CACHE.get(cache_key)
    if cached is not None:
        return copy.deepcopy(cached)

    data = load_orchestration(target, schema_dir=schema_dir)
    severity = data["severity"]
    meta_kv = {"source": target.name, "version": data.get("version")}
    holds_by_step = _holds_by_step(data.get("holds"))
    built: Dict[str, Dict[str, Any]] = {}
    for workflow_key, workflow in data["workflows"].items():
        steps = workflow["steps"]
        nodes = []
        for index, step in enumerate(steps):
            step_holds = dict(holds_by_step.get("*") or {})
            step_holds.update(holds_by_step.get(str(step.get("key"))) or {})
            nodes.append(_build_node(workflow_key, step, index + 1, step_holds))
        built[workflow_key] = {
            "workflow_key": workflow_key,
            "name": workflow.get("name") or workflow_key,
            "description": workflow.get("description") or "",
            "owner": workflow.get("owner") or "",
            "nodes": nodes,
            "edges": _build_edges(steps, workflow.get("branches")),
            "steps": copy.deepcopy(steps),
            "severity": severity[workflow_key],
            "meta_kv": dict(meta_kv),
        }
    _CACHE[cache_key] = built
    return copy.deepcopy(built)


_CONFIG_CACHE: Dict[Tuple[str, int, int], Dict[str, Any]] = {}


def planning_config(path: Optional[Path] = None,
                    *, schema_dir: Optional[Path] = None) -> Dict[str, Any]:
    """多行聚合 / 属性降级 / 风险档所需的声明（带文件指纹缓存）。

    只返回**声明值**（`merge_policy` / `channel_defaults` / `jeopardy` / `severity` /
    `holds`），不做任何业务推导 —— 口径归 `FulfillmentOrchestrationService`（F5）。
    """
    target = Path(path) if path else SCHEMA_FILE
    stat = target.stat()
    cache_key = (str(target), stat.st_mtime_ns, stat.st_size)
    cached = _CONFIG_CACHE.get(cache_key)
    if cached is None:
        data = load_orchestration(target, schema_dir=schema_dir)
        cached = {
            "version": data.get("version"),
            "merge_policy": data.get("merge_policy"),
            "severity": dict(data.get("severity") or {}),
            "channel_defaults": {
                str(key): dict(value or {})
                for key, value in (data.get("channel_defaults") or {}).items()
            },
            "jeopardy": dict(data.get("jeopardy") or {}),
            "holds": {
                str(code): {
                    "step": decl.get("step"),
                    "label": str(decl.get("label") or code),
                    "stop_in_progress": bool(decl.get("stop_in_progress", True)),
                    "system": bool(decl.get("system", False)),
                }
                for code, decl in (data.get("holds") or {}).items()
                if isinstance(decl, dict)
            },
        }
        _CONFIG_CACHE[cache_key] = cached
    return copy.deepcopy(cached)


#: 既有调用方的兼容视图：`{workflow_key: {name / description / owner / nodes / edges / ...}}`
TEMPLATES: Dict[str, Dict[str, Any]] = registry()
WORKFLOW_KEYS: Tuple[str, ...] = tuple(TEMPLATES)


def _rule_keys(data_source) -> Optional[Set[str]]:
    """读路由规则表引用到的 workflow_key；表未就绪返回 None（跳过校验 6）。"""
    try:
        rows = tenant_scoped_query(
            data_source,
            "SELECT DISTINCT workflow_key FROM fulfillment_routing_rules")
    except Exception:  # 规则表未建 / 连接不可用 → 交由路由层自己抛 DEFAULT_ROUTING_MISS
        return None
    keys: Set[str] = set()
    for row in rows or []:
        try:
            keys.add(str(row["workflow_key"]))
        except (TypeError, KeyError, IndexError):
            keys.add(str(row[0]))
    return keys


def validate_rule_references(data_source,
                             registry_map: Optional[Dict[str, Dict[str, Any]]] = None,
                             ) -> None:
    """校验 6：规则表只能引用 registry 里已有的 workflow_key（D3）。"""
    known = set(registry_map if registry_map is not None else TEMPLATES)
    referenced = _rule_keys(data_source)
    if referenced is None:
        return
    unknown = sorted(referenced - known)
    if unknown:
        raise OrchestrationTemplateError(
            "路由规则引用未声明的 workflow_key: %s（已知 %s）"
            % (unknown, sorted(known)))


def ensure_templates(data_source, *, created_by: str = "system",
                     ) -> Dict[str, Dict[str, Any]]:
    """幂等发布 4 个履约模板。

    - 发布前执行校验 6（规则表的 key 引用必须落在声明清单内）
    - 内容与最新版等价 → `publish_workflow` 返回 `published=False`（SKIP）
    - 内容变更 → 发布新版本；在途 Run 的 `definition_snapshot` 不受影响
    """
    validate_rule_references(data_source)
    results: Dict[str, Dict[str, Any]] = {}
    for workflow_key in WORKFLOW_KEYS:
        spec = TEMPLATES[workflow_key]
        results[workflow_key] = publish_workflow(
            data_source,
            workflow_key=workflow_key,
            name=spec["name"],
            nodes=spec["nodes"],
            edges=spec["edges"],
            description=spec.get("description") or "",
            owner=spec.get("owner") or "",
            trigger_kind="manual",
            meta_kv=spec.get("meta_kv") or {"source": SCHEMA_FILE.name},
            created_by=created_by,
        )
    return results