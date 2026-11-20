# -*- coding: utf-8 -*-
"""[R2 2026-11-20] 字段策略单一运行时模型（方案 C 步骤①）。

加载期把两套顶层声明归一为同一列表：
  · `state_field_policies`（状态 × 字段）→ `when_states=[state]`
  · `field_policies`（表达式/角色 × 字段）→ `when_roles` / `when_expr`

判定顺序（限制性合并）：hidden > readonly > required > 字段定义默认。
角色策略只能比状态矩阵更严格；更宽松的声明被忽略并告警
（显式 `allow_override: true` 除外，且保留原判定优先级）。

本模块只做归一与冲突校验，不复制 YAML 解析逻辑；
`yaml_loader` 与 `FieldPolicyEngine` 共用同一份实现。
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

EFFECT_HIDDEN = "hidden"
EFFECT_READONLY = "readonly"
EFFECT_REQUIRED = "required"

# 限制性合并优先级：顺序越靠前越严格。
EFFECT_ORDER = (EFFECT_HIDDEN, EFFECT_READONLY, EFFECT_REQUIRED)

SOURCE_STATE_MATRIX = "state_field_policies"
SOURCE_FIELD_POLICIES = "field_policies"

# `'viewer' in user.roles` / `"admin" in user.roles`
_ROLE_EXPR_RE = re.compile(r"""['"]([^'"]+)['"]\s+in\s+user\.roles""")


@dataclass(frozen=True)
class NormalizedFieldPolicy:
    """归一后的单条字段策略。

    `tighten=False` 表示该声明试图放松（如 `editable: value: true`），
    默认按限制性合并忽略；仅 `allow_override=True` 时生效。
    """
    fields: Tuple[str, ...]
    effect: str
    when_states: Tuple[str, ...] = ()
    when_roles: Tuple[str, ...] = ()
    when_expr: str = ""
    allow_override: bool = False
    tighten: bool = True
    source: str = ""
    rule_key: str = ""


@dataclass
class NormalizedFieldPolicySet:
    """对象的归一策略集合 + 显式声明的状态键（含空策略，用于兜底判定）。"""
    entries: List[NormalizedFieldPolicy] = field(default_factory=list)
    state_keys: Tuple[str, ...] = ()


def when_key(policy: NormalizedFieldPolicy) -> Tuple[str, ...]:
    """同一 `when` 的归一键：状态维度 / 角色维度 / 表达式维度。"""
    if policy.when_states:
        return ("state",) + tuple(policy.when_states)
    if policy.when_roles:
        return ("role",) + tuple(policy.when_roles)
    if policy.when_expr:
        return ("expr", policy.when_expr)
    return ("any",)


def describe_when(key: Tuple[str, ...]) -> str:
    """把 `when_key` 还原为可读描述（用于报错/告警）。"""
    if not key:
        return "无条件"
    kind, values = key[0], key[1:]
    if kind == "state":
        return "state={0}".format("/".join(values))
    if kind == "role":
        return "role in ({0})".format(", ".join(values))
    if kind == "expr":
        return "when={0!r}".format(values[0] if values else "")
    return "无条件"


def _read_effects(policy) -> Iterable[Tuple[str, Tuple[str, ...]]]:
    """读取单条对象（MetaStateFieldPolicy 或 dict）的 (effect, fields)。"""
    for effect in EFFECT_ORDER:
        if isinstance(policy, dict):
            raw_fields = policy.get(effect)
        else:
            raw_fields = getattr(policy, effect, None)
        fields = tuple(str(f) for f in (raw_fields or []) if f)
        if fields:
            yield effect, fields


def _iter_role_rules(spec: Dict[str, Any]) -> Iterable[Tuple[str, Dict[str, Any]]]:
    """展开 `field_policies.<field>` 的 editable/visible/required 命中项。"""
    for kind in ("editable", "visible", "required"):
        raw = spec.get(kind)
        if raw is None:
            continue
        if isinstance(raw, list):
            items = raw
        elif isinstance(raw, dict):
            items = raw.get("determination") or []
        else:
            continue
        for item in items:
            if isinstance(item, dict):
                yield kind, item


def _role_rule_effect(kind: str, value: Any) -> Optional[Tuple[str, bool]]:
    """`field_policies` 段 → (effect, tighten)；None = 无意见（不可归一）。"""
    if kind == "editable":
        return (EFFECT_READONLY, not bool(value))
    if kind == "visible":
        return (EFFECT_HIDDEN, not bool(value))
    if kind == "required":
        return (EFFECT_REQUIRED, bool(value))
    return None


def normalize_field_policies(meta_object) -> NormalizedFieldPolicySet:
    """把对象的 `state_field_policies` + `field_policies` 归一为同一列表。"""
    entries: List[NormalizedFieldPolicy] = []

    matrix = getattr(meta_object, "state_field_policies", None) or {}
    state_keys: Tuple[str, ...] = ()
    if isinstance(matrix, dict):
        state_keys = tuple(str(key) for key in matrix.keys())
        for state, policy in matrix.items():
            for effect, fields in _read_effects(policy):
                entries.append(NormalizedFieldPolicy(
                    fields=fields,
                    effect=effect,
                    when_states=(str(state),),
                    source=SOURCE_STATE_MATRIX,
                    rule_key="{0}.{1}.{2}".format(SOURCE_STATE_MATRIX, state, effect),
                ))

    declared = getattr(meta_object, "field_policies", None) or {}
    if isinstance(declared, dict):
        for field_id, spec in declared.items():
            if not isinstance(spec, dict):
                continue
            spec_override = bool(spec.get("allow_override", False))
            for kind, item in _iter_role_rules(spec):
                if item.get("default"):
                    continue
                expr = item.get("when") or item.get("when_expr")
                # 与旧 `_role_policy` 一致：无 when 的项不参与命中。
                if not expr:
                    continue
                mapped = _role_rule_effect(kind, item.get("value"))
                if mapped is None:
                    continue
                effect, tighten = mapped
                expr_text = str(expr)
                entries.append(NormalizedFieldPolicy(
                    fields=(str(field_id),),
                    effect=effect,
                    when_roles=tuple(_ROLE_EXPR_RE.findall(expr_text)),
                    when_expr=expr_text,
                    allow_override=bool(item.get("allow_override", spec_override)),
                    tighten=tighten,
                    source=SOURCE_FIELD_POLICIES,
                    rule_key="{0}.{1}.{2}.{3}".format(
                        SOURCE_FIELD_POLICIES, field_id, kind, expr_text),
                ))

    return NormalizedFieldPolicySet(entries=entries, state_keys=state_keys)


def validate_normalized_policies(
    policy_set: NormalizedFieldPolicySet,
    object_id: str = "",
    source_file: str = "",
) -> None:
    """加载期冲突校验：同一 fields + when 同时 hidden 与 required → 报错。

    同一 fields + when 同时 hidden 与 readonly → 保留 hidden（由判定顺序保证，
    此处不报错）。仅收紧型声明参与冲突判定。
    """
    where = " ({0})".format(source_file) if source_file else ""
    index: Dict[Tuple[str, Tuple[str, ...]], Dict[str, NormalizedFieldPolicy]] = {}
    for entry in policy_set.entries:
        if not entry.tighten:
            continue
        key_when = when_key(entry)
        for field_id in entry.fields:
            index.setdefault((field_id, key_when), {})[entry.effect] = entry

    for (field_id, key_when), by_effect in index.items():
        if EFFECT_HIDDEN in by_effect and EFFECT_REQUIRED in by_effect:
            raise ValueError(
                "[FP] {0}: 字段 {1!r} 在 {2} 同时声明 hidden 与 required"
                "（隐藏字段不可能必填）{3}".format(
                    object_id, field_id, describe_when(key_when), where))
        if EFFECT_HIDDEN in by_effect and EFFECT_READONLY in by_effect:
            logger.debug(
                "[FP] %s: 字段 %r 在 %s 同时声明 hidden 与 readonly，保留 hidden",
                object_id, field_id, describe_when(key_when))
