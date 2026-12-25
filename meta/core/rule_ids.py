"""[B17 2026-12-16] 运行时规则 ID 单源：采集、格式/唯一性校验与发布快照守卫。

约定（spec §5）：
- 全局 ID = ``<object_id>:<kind>:<slug>``，YAML 中只写 ``slug``（``id`` 字段）；
- ``slug`` 正则 ``^[a-z][a-z0-9_]*$``（``numbering`` 的 id 是取号序列 code，
  允许大写 ``^[A-Za-z][A-Za-z0-9_]*$``，如 ``EXP_STD``）；
- ``previous_ids`` 为历史别名（重命名时写入旧 slug 或完整旧 ID），别名唯一且不得
  与任何当前 ID / 其他别名冲突，已删除 ID（快照 retired）不得再次分配；
- ``rules[].action_ref`` 必须能在声明词表内解析：标准动作 id、或
  ``<object_id|permission_namespace>:<transition_verbs>``。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from meta.core import yaml_compat as yaml

SCHEMA_DIR = Path(__file__).resolve().parents[1] / "schemas"
SNAPSHOT_FILENAME = ".rule_ids_snapshot.json"
SNAPSHOT_PATH = SCHEMA_DIR / SNAPSHOT_FILENAME

SLUG_RE = re.compile(r"^[a-z][a-z0-9_]*$")
#: numbering 的 id 是取号序列 code（如 EXP_STD），允许大写
NUMBERING_SLUG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")
RULE_ID_RE = re.compile(
    r"^(?P<object>[a-z][a-z0-9_]*):(?P<kind>[a-z_]+):(?P<slug>[a-z][a-z0-9_]*)$"
)

#: 受控 kind 枚举（spec §5 表：校验/约束/默认 分属三个 kind）
RULE_KINDS = frozenset({
    "state_transition",
    "validation",
    "constraint",
    "default",
    "deletion",
    "approval",
    "numbering",
    "state_field_policy",
    "action",
    "doc_effect",
    "validations",
    "guard",
})

#: rules[] 的 type → kind；anchor_policy 属声明性伪规则，不参与 ID 体系
RULE_TYPE_KIND = {
    "state_transition": "state_transition",
    "validation": "validation",
    "constraint": "constraint",
    "default": "default",
}
SKIP_RULE_TYPES = frozenset({"anchor_policy"})


@dataclass
class RuleIdEntry:
    """一条运行时规则的 ID 声明（缺失 id 时 slug 为空串，由 lint 报错）。"""

    label: str
    path: str
    object_id: str
    kind: str
    slug: str = ""
    previous_ids: Any = field(default_factory=list)
    action_ref: str = ""
    enabled: bool = True

    @property
    def full_id(self) -> str:
        if not self.slug:
            return ""
        return "%s:%s:%s" % (self.object_id, self.kind, self.slug)


def load_schema_docs(directory: Optional[Path] = None) -> List[Tuple[str, Dict[str, Any]]]:
    """读取 schema 文档（与 lint_metamodel._iter_raw_docs 同口径，跳过 _ 前缀）。"""
    base = Path(directory) if directory else SCHEMA_DIR
    result: List[Tuple[str, Dict[str, Any]]] = []
    for path in sorted(base.glob("*.yaml")):
        if path.name.startswith("_"):
            continue
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception as exc:  # noqa: BLE001
            result.append((path.name, {"_error": "yaml 解析失败：%s" % exc}))
            continue
        result.append((path.name, raw))
    return result


def _iter_docs(docs: Optional[Iterable]) -> Iterable[Tuple[str, Any]]:
    if docs is None:
        for label, raw in load_schema_docs():
            yield label, raw
        return
    for item in docs:
        if isinstance(item, tuple) and len(item) == 2:
            yield str(item[0]), item[1]
        else:
            yield "<memory>", item


def collect_rule_entries(docs: Optional[Iterable] = None) -> List[RuleIdEntry]:
    """收集全部运行时规则块的 ID 条目。

    ``docs`` 为 ``[(label, raw_doc)]``，缺省扫描 ``meta/schemas``。
    """
    entries: List[RuleIdEntry] = []
    for label, raw in _iter_docs(docs):
        if Path(label).name.startswith("_"):
            continue
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        object_id = str(raw.get("id") or "").strip()
        if not object_id:
            continue

        rules = raw.get("rules")
        if isinstance(rules, list):
            for index, rule in enumerate(rules):
                if not isinstance(rule, dict):
                    continue
                rule_type = str(
                    rule.get("type") or rule.get("rule_type") or "validation"
                ).strip().lower()
                if rule_type in SKIP_RULE_TYPES:
                    continue
                kind = RULE_TYPE_KIND.get(rule_type, rule_type)
                entries.append(RuleIdEntry(
                    label=label,
                    path="rules[%d]" % index,
                    object_id=object_id,
                    kind=kind,
                    slug=str(rule.get("id") or "").strip(),
                    previous_ids=rule.get("previous_ids", []),
                    action_ref=str(rule.get("action_ref") or "").strip(),
                    enabled=rule.get("enabled", True) is not False,
                ))

        actions = raw.get("actions")
        if isinstance(actions, list):
            for index, action in enumerate(actions):
                if not isinstance(action, dict):
                    continue
                entries.append(RuleIdEntry(
                    label=label,
                    path="actions[%d]" % index,
                    object_id=object_id,
                    kind="action",
                    slug=str(action.get("id") or "").strip(),
                    previous_ids=action.get("previous_ids", []),
                ))

        deletion = raw.get("deletion_policy")
        if isinstance(deletion, dict):
            entries.append(RuleIdEntry(
                label=label,
                path="deletion_policy",
                object_id=object_id,
                kind="deletion",
                slug=str(deletion.get("id") or "").strip(),
                previous_ids=deletion.get("previous_ids", []),
            ))

        approval = raw.get("approval")
        if isinstance(approval, dict) and approval and set(approval.keys()) - {"exemption"}:
            entries.append(RuleIdEntry(
                label=label,
                path="approval",
                object_id=object_id,
                kind="approval",
                slug=str(approval.get("id") or "").strip(),
                previous_ids=approval.get("previous_ids", []),
            ))

        document = raw.get("document")
        if isinstance(document, dict) and isinstance(document.get("numbering"), dict):
            numbering = document["numbering"]
            entries.append(RuleIdEntry(
                label=label,
                path="document.numbering",
                object_id=object_id,
                kind="numbering",
                slug=str(numbering.get("id") or "").strip(),
                previous_ids=numbering.get("previous_ids", []),
            ))
        numbering = raw.get("numbering")
        if isinstance(numbering, dict):
            entries.append(RuleIdEntry(
                label=label,
                path="numbering",
                object_id=object_id,
                kind="numbering",
                slug=str(numbering.get("id") or "").strip(),
                previous_ids=numbering.get("previous_ids", []),
            ))

        state_field_policies = raw.get("state_field_policies")
        if isinstance(state_field_policies, dict):
            for state_key, policy in state_field_policies.items():
                if not isinstance(policy, dict):
                    continue
                entries.append(RuleIdEntry(
                    label=label,
                    path="state_field_policies[%s]" % state_key,
                    object_id=object_id,
                    kind="state_field_policy",
                    slug=str(policy.get("id") or "").strip(),
                    previous_ids=policy.get("previous_ids", []),
                ))

        # [DTBO-10 补遗 2026-12-25] 新列表形态（field_policies / field_freezes）
        # 与旧 state_field_policies 同属状态×字段策略，纳入同一受控 kind 校验。
        for section in ("field_policies", "field_freezes"):
            items = raw.get(section)
            if not isinstance(items, list):
                continue
            for index, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                entries.append(RuleIdEntry(
                    label=label,
                    path="%s[%d]" % (section, index),
                    object_id=object_id,
                    kind="state_field_policy",
                    slug=str(item.get("id") or "").strip(),
                    previous_ids=item.get("previous_ids", []),
                ))

        doc_effect = raw.get("doc_effect")
        if isinstance(doc_effect, dict):
            entries.append(RuleIdEntry(
                label=label,
                path="doc_effect",
                object_id=object_id,
                kind="doc_effect",
                slug=str(doc_effect.get("id") or "").strip(),
                previous_ids=doc_effect.get("previous_ids", []),
            ))

        validations = raw.get("validations")
        if isinstance(validations, list):
            for index, item in enumerate(validations):
                if not isinstance(item, dict):
                    continue
                entries.append(RuleIdEntry(
                    label=label,
                    path="validations[%d]" % index,
                    object_id=object_id,
                    kind="validations",
                    slug=str(item.get("id") or "").strip(),
                    previous_ids=item.get("previous_ids", []),
                ))

        validation_guards = raw.get("validation_guards")
        if isinstance(validation_guards, list):
            for index, item in enumerate(validation_guards):
                if not isinstance(item, dict):
                    continue
                entries.append(RuleIdEntry(
                    label=label,
                    path="validation_guards[%d]" % index,
                    object_id=object_id,
                    kind="guard",
                    slug=str(item.get("id") or "").strip(),
                    previous_ids=item.get("previous_ids", []),
                ))
    return entries


def _load_action_vocabulary(directory: Optional[Path] = None
                            ) -> Tuple[Set[str], Set[str], Dict[str, str]]:
    """返回 (标准动作 id 集合, transition_verbs, permission_namespaces)。"""
    base = Path(directory) if directory else SCHEMA_DIR
    standard: Set[str] = set()
    standard_path = base / "_standard_actions.yaml"
    try:
        data = yaml.safe_load(standard_path.read_text(encoding="utf-8")) or {}
        for item in data.get("standard_actions") or []:
            if isinstance(item, dict) and item.get("id"):
                standard.add(str(item["id"]))
    except OSError:
        pass
    verbs: Set[str] = set()
    namespaces: Dict[str, str] = {}
    transition_path = base / "_transition_actions.yaml"
    try:
        data = yaml.safe_load(transition_path.read_text(encoding="utf-8")) or {}
        verbs = {str(v) for v in (data.get("transition_verbs") or [])}
        raw_ns = data.get("permission_namespaces") or {}
        if isinstance(raw_ns, dict):
            namespaces = {str(k): str(v) for k, v in raw_ns.items()}
    except OSError:
        pass
    return standard, verbs, namespaces


def _collect_declared_action_refs(docs: Iterable[Tuple[str, Any]]
                                  ) -> Dict[str, Set[str]]:
    """收集每个对象 actions[] / transitions / action_runtime 声明的动作名。"""
    declared: Dict[str, Set[str]] = {}
    for _label, raw in docs:
        if not isinstance(raw, dict) or raw.get("_error"):
            continue
        object_id = str(raw.get("id") or "").strip()
        if not object_id:
            continue
        allowed = declared.setdefault(object_id, set())
        actions = raw.get("actions")
        if isinstance(actions, list):
            for action in actions:
                if not isinstance(action, dict):
                    continue
                action_id = str(action.get("id") or "").strip()
                if action_id:
                    allowed.add(action_id)
                    allowed.add("%s:%s" % (object_id, action_id))
                permission = str(action.get("permission") or "").strip()
                if permission:
                    allowed.add(permission)
        transitions = raw.get("transitions")
        if isinstance(transitions, list):
            for transition in transitions:
                if not isinstance(transition, dict):
                    continue
                for key in ("action", "permission"):
                    value = str(transition.get(key) or "").strip()
                    if value:
                        allowed.add(value)
                        if ":" not in value:
                            allowed.add("%s:%s" % (object_id, value))
        action_runtime = raw.get("action_runtime")
        runtime_items = action_runtime if isinstance(action_runtime, list) else \
            [action_runtime] if isinstance(action_runtime, dict) else []
        for item in runtime_items:
            if not isinstance(item, dict):
                continue
            for key in ("action_ref", "action", "handler", "id"):
                value = str(item.get(key) or "").strip()
                if value:
                    allowed.add(value)
                    if ":" not in value:
                        allowed.add("%s:%s" % (object_id, value))
    return declared


def _action_ref_resolvable(action_ref: str, object_id: str,
                           standard: Set[str], verbs: Set[str],
                           namespaces: Dict[str, str],
                           declared: Dict[str, Set[str]]) -> bool:
    """[DTBO-12] action_ref 词表校验委派 state_machine_contract.action_ref_issues。"""
    if not action_ref:
        return True
    from meta.core.state_machine_contract import action_ref_issues

    issues = action_ref_issues(
        object_id, [{"action_ref": action_ref}],
        standard=sorted(standard), verbs=sorted(verbs),
        namespaces=namespaces, declared=declared)
    return not issues


def _normalize_previous_ids(entry: RuleIdEntry) -> Tuple[List[str], List[str]]:
    """返回 (合法别名完整 ID 列表, 违规说明列表)。"""
    raw = entry.previous_ids
    errors: List[str] = []
    aliases: List[str] = []
    if raw is None:
        return aliases, errors
    if not isinstance(raw, list):
        return aliases, ["previous_ids 必须是列表"]
    for alias in raw:
        if not isinstance(alias, str) or not alias.strip():
            errors.append("previous_ids 条目必须是非空字符串: %r" % (alias,))
            continue
        alias = alias.strip()
        if ":" in alias:
            match = RULE_ID_RE.match(alias)
            if not match:
                errors.append("previous_ids 别名格式非法: %r" % alias)
                continue
            if match.group("object") != entry.object_id or match.group("kind") != entry.kind:
                errors.append(
                    "previous_ids 别名必须与原规则同 object/kind: %r" % alias)
                continue
            aliases.append(alias)
        else:
            if not SLUG_RE.match(alias):
                errors.append("previous_ids slug 非法: %r" % alias)
                continue
            aliases.append("%s:%s:%s" % (entry.object_id, entry.kind, alias))
    return aliases, errors


def _snapshot_errors(entries: List[RuleIdEntry], snapshot: Any) -> List[Tuple[str, str, str]]:
    violations: List[Tuple[str, str, str]] = []
    if not isinstance(snapshot, dict):
        return [("rule_id_snapshot", "<snapshot>", "发布快照格式非法")]
    published = snapshot.get("ids")
    previous = snapshot.get("previous_ids", [])
    retired = snapshot.get("retired", [])
    if not isinstance(published, list) or not isinstance(previous, list) \
            or not isinstance(retired, list):
        return [("rule_id_snapshot", "<snapshot>",
                 "发布快照字段 ids/previous_ids/retired 必须是列表")]
    current_ids = {e.full_id for e in entries if e.full_id}
    aliases: Set[str] = set()
    for entry in entries:
        aliases.update(_normalize_previous_ids(entry)[0])
    published_set = {str(item) for item in published}
    previous_set = {str(item) for item in previous}
    retired_set = {str(item) for item in retired}

    # 已删除 ID 不得再次分配（当前 ID 或别名都不得占用）
    for rid in sorted((current_ids | aliases) & retired_set):
        violations.append((
            "rule_id_snapshot", rid,
            "ID 已被标记为 retired（已删除），不得再次分配"))
    # 快照中的已发布 ID 消失前必须登记 retired 或作为 previous_ids 别名保留
    vanished = published_set - current_ids - aliases - retired_set
    for rid in sorted(vanished):
        violations.append((
            "rule_id_snapshot", rid,
            "已发布 ID 消失但未登记到 retired / previous_ids"))
    # 别名集合需与快照 previous_ids 一致（改名必须同步快照）
    for rid in sorted(aliases - previous_set):
        violations.append((
            "rule_id_snapshot", rid,
            "previous_ids 别名未登记发布快照"))
    for rid in sorted(previous_set - aliases):
        violations.append((
            "rule_id_snapshot", rid,
            "发布快照中的 previous_ids 别名已失效"))
    return violations


def lint_rule_ids(docs: Optional[Iterable] = None, *,
                  retired: Optional[Iterable] = None,
                  snapshot: Optional[Dict[str, Any]] = None,
                  check_snapshot: Optional[bool] = None
                  ) -> Tuple[List[Tuple[str, str, str]], int]:
    """校验规则 ID 约定；返回 (violations, scanned)。

    - 缺 ID、非法 slug、kind 非受控、ID 重复、previous_ids 非法/复用、
      已删除 ID 复用、action_ref 悬空均拦截；
    - docs 缺省时自动校验发布快照一致性（``check_snapshot=True``）。
    """
    violations: List[Tuple[str, str, str]] = []
    if docs is None:
        docs_loaded: Optional[List] = load_schema_docs()
        docs_input: Optional[Iterable] = docs_loaded
        declared_docs = docs_loaded
    else:
        docs_input = list(docs)
        declared_docs = list(_iter_docs(docs_input))
    entries = collect_rule_entries(docs_input)
    if check_snapshot is None:
        check_snapshot = docs is None
    snapshot_data = snapshot
    if check_snapshot and snapshot_data is None:
        try:
            snapshot_data = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
        except OSError:
            violations.append((
                "rule_id_snapshot", "<snapshot>",
                "缺少发布快照 %s" % SNAPSHOT_FILENAME))
        except ValueError as exc:
            violations.append((
                "rule_id_snapshot", "<snapshot>",
                "发布快照解析失败: %s" % exc))

    retired_set: Set[str] = set()
    if retired is not None:
        retired_set = {str(item) for item in retired}
    elif isinstance(snapshot_data, dict) and isinstance(snapshot_data.get("retired"), list):
        retired_set = {str(item) for item in snapshot_data["retired"]}

    standard, verbs, namespaces = _load_action_vocabulary()
    declared_refs = _collect_declared_action_refs(declared_docs)

    seen: Dict[str, str] = {}
    alias_owner: Dict[str, str] = {}
    current_ids: Set[str] = set()
    alias_ids: Set[str] = set()
    all_entries = entries
    valid_entries: List[RuleIdEntry] = []

    for entry in all_entries:
        if not entry.slug:
            violations.append((entry.label, entry.path, "缺少规则 id"))
            continue
        slug_re = NUMBERING_SLUG_RE if entry.kind == "numbering" else SLUG_RE
        if not slug_re.match(entry.slug):
            violations.append((
                entry.label, entry.path,
                "规则 id slug 非法（须匹配 %s）: %r" % (slug_re.pattern, entry.slug)))
        if entry.kind not in RULE_KINDS:
            violations.append((
                entry.label, entry.path,
                "规则 kind 不在受控枚举: %r" % entry.kind))
        full_id = entry.full_id
        if full_id in seen:
            violations.append((
                entry.label, entry.path,
                "规则 ID 重复: %s（首次出现: %s）" % (full_id, seen[full_id])))
        else:
            seen[full_id] = entry.path
        current_ids.add(full_id)
        valid_entries.append(entry)

    for entry in valid_entries:
        full_id = entry.full_id
        if full_id in retired_set:
            violations.append((
                entry.label, entry.path,
                "ID 已被标记为 retired（已删除），不得再次分配: %s" % full_id))
        aliases, alias_errors = _normalize_previous_ids(entry)
        for reason in alias_errors:
            violations.append((entry.label, entry.path, reason))
        for alias in aliases:
            if alias in current_ids:
                violations.append((
                    entry.label, entry.path,
                    "previous_ids 别名与当前规则 ID 冲突: %s" % alias))
            if alias == full_id:
                violations.append((
                    entry.label, entry.path,
                    "previous_ids 别名不得等于当前 ID: %s" % alias))
            if alias in retired_set:
                violations.append((
                    entry.label, entry.path,
                    "previous_ids 不得复用已删除（retired）ID: %s" % alias))
            owner = alias_owner.get(alias)
            if owner is not None:
                if owner == full_id:
                    violations.append((
                        entry.label, entry.path,
                        "previous_ids 别名重复: %s" % alias))
                else:
                    violations.append((
                        entry.label, entry.path,
                        "previous_ids 别名已被其他规则占用: %s（%s）" % (alias, owner)))
            else:
                alias_owner[alias] = full_id
            alias_ids.add(alias)

    # action_ref 对齐校验（rules[] 的 state_transition 等携带 action_ref 的规则）
    for entry in valid_entries:
        if not entry.action_ref:
            continue
        if not _action_ref_resolvable(entry.action_ref, entry.object_id,
                                      standard, verbs, namespaces,
                                      declared_refs):
            violations.append((
                entry.label, entry.path,
                "action_ref 悬空（既非标准动作也非本对象/命名空间已登记 verb）: %r"
                % entry.action_ref))

    if check_snapshot and snapshot_data is not None:
        violations.extend(_snapshot_errors(valid_entries, snapshot_data))

    return violations, len(entries)


def build_snapshot(docs: Optional[Iterable] = None,
                   retired: Optional[Iterable[str]] = None,
                   previous_ids: Optional[Iterable[str]] = None
                   ) -> Dict[str, Any]:
    """生成发布快照（ids/previous_ids 全量排序，retired 原样保留）。"""
    entries = collect_rule_entries(docs)
    ids = sorted({e.full_id for e in entries if e.full_id})
    aliases: Set[str] = set()
    for entry in entries:
        aliases.update(_normalize_previous_ids(entry)[0])
    if previous_ids is not None:
        aliases.update(str(item) for item in previous_ids)
    return {
        "version": 1,
        "ids": ids,
        "previous_ids": sorted(aliases),
        "retired": sorted({str(item) for item in (retired or [])}),
    }


def coverage_counts(docs: Optional[Iterable] = None) -> Dict[str, int]:
    """按 kind 统计运行时规则条目数（用于实施记录/报告）。"""
    counts: Dict[str, int] = {}
    for entry in collect_rule_entries(docs):
        counts[entry.kind] = counts.get(entry.kind, 0) + 1
    return counts
