# -*- coding: utf-8 -*-
"""[R2 2026-11-20] 字段策略单一运行时模型（方案 C 步骤①）。

加载期把两套顶层声明归一为同一列表：
  · `state_field_policies`（状态 × 字段）→ `when_states=[state]`
  · `field_policies`（表达式/角色 × 字段，映射形态）→ `when_roles` / `when_expr`
  · `field_policies` 列表形态（统一语法 + `when` 维度）→ `source='inline'`
    （R2b 2026-11-21；由 `parse_inline_field_policies` 解析并校验）

判定顺序（限制性合并）：hidden > readonly > required > 字段定义默认。
角色策略只能比状态矩阵更严格；更宽松的声明被忽略并告警
（显式 `allow_override: true` 除外，且保留原判定优先级）。

本模块只做归一与冲突校验，不复制 YAML 解析逻辑；
`yaml_loader` 与 `FieldPolicyEngine` 共用同一份实现。
"""

import logging
import re
from dataclasses import dataclass, field, replace
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

EFFECT_HIDDEN = "hidden"
EFFECT_READONLY = "readonly"
EFFECT_REQUIRED = "required"

# 限制性合并优先级：顺序越靠前越严格。
EFFECT_ORDER = (EFFECT_HIDDEN, EFFECT_READONLY, EFFECT_REQUIRED)

SOURCE_STATE_MATRIX = "state_field_policies"
SOURCE_FIELD_POLICIES = "field_policies"
# [R2b 2026-11-21] `field_policies` 列表形态（统一语法 + `when` 维度）的来源标记。
SOURCE_INLINE = "inline"
# [DTBO-10 2026-12-25] 状态×字段冻结声明（变更感知语义，独立于 field_policies）。
SOURCE_FIELD_FREEZES = "field_freezes"

# 列表形态单条策略允许的键；`when` 只接受 state / role / always 三个维度。
# [CAP-32 2026-12-01] `rule` 为状态×字段冻结的错误码声明键（由 field_freeze 注入错误）。
_INLINE_KEYS = ("id", "field", "fields", "when", "effect", "allow_override",
                "rule", "freeze_all_except", "except")
_INLINE_WHEN_KEYS = ("state", "role", "always")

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
    # [CAP-32 2026-12-01] 冻结声明的错误码与策略 id（`field_freezes` 专用）。
    rule: str = ""
    policy_id: str = ""
    # [CAP-32b 2026-12-12] 白名单语义：`freeze_all_except=True` 表示「除
    # `except_fields` 外其余字段全冻结」，`fields` 为空元组。
    freeze_all: bool = False
    except_fields: Tuple[str, ...] = ()
    # [DTBO-10 2026-12-25] 声明所属机制：state_field_policies / field_policies / field_freezes。
    source_mechanism: str = ""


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


def _text_list(raw: Any, label: str, where: str, suffix: str) -> Tuple[str, ...]:
    """`when.state` / `when.role` 归一为字符串元组（字符串或列表均可）。"""
    if raw is None:
        return ()
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, (list, tuple)):
        values = list(raw)
    else:
        raise ValueError(
            "{0} 的 {1} 必须是字符串或字符串列表{2}".format(where, label, suffix))
    result = tuple(str(value) for value in values if str(value))
    if not result:
        raise ValueError("{0} 的 {1} 不能为空{2}".format(where, label, suffix))
    return result


def parse_inline_field_policies(
    raw: Any,
    object_id: str = "",
    field_ids: Any = None,
    source_file: str = "",
    legacy_fields: Optional[Dict[str, str]] = None,
    *,
    source_mechanism: str = SOURCE_FIELD_POLICIES,
) -> List[NormalizedFieldPolicy]:
    """[R2b 2026-11-21] 解析 `field_policies` 的列表形态（统一语法 + `when` 维度）。

    单条允许的键：`id` / `field` / `fields` / `when` / `effect` / `allow_override`
    （`field_freezes` 另可用 `freeze_all_except` + `except` 表达白名单语义）；
    `when` 只接受 `state` / `role`，且至少含其一。加载期 fail-fast：
      · `effect` 必须属于 hidden / readonly / required；
      · 字段必须属于对象（`field_ids` 为空时跳过该检查）；
      · 同一字段不得同时被列表形态与旧 `state_field_policies` 约束
        （`legacy_fields` 给出旧声明位置，避免隐式优先级）。

    列表形态的 effect 本来就是收紧语义（不存在“放松”写法），故 `tighten=True`。
    """
    suffix = "（文件: {0}）".format(source_file) if source_file else ""
    if not isinstance(raw, (list, tuple)):
        raise ValueError(
            "[R2] {0}: field_policies 列表形态必须是列表{1}".format(
                object_id, suffix))

    valid_fields = {str(fid) for fid in (field_ids or ())}
    legacy = dict(legacy_fields or {})
    entries: List[NormalizedFieldPolicy] = []

    for index, item in enumerate(raw):
        where = "[R2] {0}: field_policies[{1}]".format(object_id, index)
        if not isinstance(item, dict):
            raise ValueError("{0} 必须是映射{1}".format(where, suffix))

        unknown = sorted(str(key) for key in item if str(key) not in _INLINE_KEYS)
        if unknown:
            raise ValueError(
                "{0} 含未知键 {1}（允许 {2}）{3}".format(
                    where, unknown, list(_INLINE_KEYS), suffix))

        # [CAP-32b 2026-12-12] 白名单语义（`freeze_all_except`）：
        # 「已过账 / 已确认后仅允许改备注类字段」这类守卫不适合把整张表的字段
        # 逐个抄进 `fields`（新增字段会静默漏冻结），改为声明例外清单。
        freeze_all = bool(item.get("freeze_all_except", False))
        raw_except = item.get("except")
        except_fields: Tuple[str, ...] = ()
        if freeze_all:
            if item.get("fields") is not None or item.get("field") is not None:
                raise ValueError(
                    "{0} 不得同时声明 fields 与 freeze_all_except（语义互斥）{1}".format(
                        where, suffix))
            if raw_except is None:
                raise ValueError(
                    "{0} 使用 freeze_all_except 时必须声明 except（可为空列表）{1}".format(
                        where, suffix))
            if isinstance(raw_except, str):
                raw_except = [raw_except]
            if not isinstance(raw_except, (list, tuple)):
                raise ValueError("{0} 的 except 必须是字段列表{1}".format(where, suffix))
            except_fields = tuple(str(fid) for fid in raw_except if str(fid))
            missing = [fid for fid in except_fields
                       if valid_fields and fid not in valid_fields]
            if missing:
                raise ValueError(
                    "{0} 的 except 引用了不存在的字段 {1}{2}".format(
                        where, missing, suffix))
            fields: Tuple[str, ...] = ()
        else:
            if raw_except is not None:
                raise ValueError(
                    "{0} 的 except 只能与 freeze_all_except 同用{1}".format(where, suffix))
            raw_fields = item.get("fields")
            if raw_fields is None:
                raw_fields = item.get("field")
            if isinstance(raw_fields, str):
                raw_fields = [raw_fields]
            if not isinstance(raw_fields, (list, tuple)) or not raw_fields:
                raise ValueError("{0} 缺少 field/fields{1}".format(where, suffix))
            fields = tuple(str(fid) for fid in raw_fields if str(fid))
            if not fields:
                raise ValueError("{0} 的 field/fields 不能为空{1}".format(where, suffix))

        effect = str(item.get("effect") or "")
        if effect not in EFFECT_ORDER:
            raise ValueError(
                "{0} 的 effect={1!r} 非法（只允许 {2}）{3}".format(
                    where, item.get("effect"), list(EFFECT_ORDER), suffix))

        when = item.get("when")
        if not isinstance(when, dict):
            raise ValueError(
                "{0} 缺少 when 映射（需至少含 state 或 role）{1}".format(where, suffix))
        unknown_when = sorted(
            str(key) for key in when if str(key) not in _INLINE_WHEN_KEYS)
        if unknown_when:
            raise ValueError(
                "{0}.when 含未知键 {1}（允许 {2}）{3}".format(
                    where, unknown_when, list(_INLINE_WHEN_KEYS), suffix))
        when_states = _text_list(when.get("state"), "when.state", where, suffix)
        when_roles = _text_list(when.get("role"), "when.role", where, suffix)
        # [CAP-32] `always: true` 表示与状态/角色无关（如行级身份字段恒冻结）。
        when_always = bool(when.get("always", False))
        if when_always and (when_states or when_roles):
            raise ValueError(
                "{0} 的 when.always 不得与 state / role 混用{1}".format(where, suffix))
        if not when_states and not when_roles and not when_always:
            raise ValueError(
                "{0} 的 when 必须至少含 state / role / always 之一{1}".format(where, suffix))

        missing = [fid for fid in fields if valid_fields and fid not in valid_fields]
        if missing:
            raise ValueError(
                "{0} 引用了不存在的字段 {1}{2}".format(where, missing, suffix))

        overlap = [fid for fid in fields if fid in legacy]
        if overlap:
            raise ValueError(
                "{0} 的字段 {1} 同时被 state_field_policies（{2}）约束；"
                "同一字段不得同时使用新旧字段策略写法（避免隐式优先级）{3}".format(
                    where, overlap, legacy[overlap[0]], suffix))

        entries.append(NormalizedFieldPolicy(
            fields=fields,
            effect=effect,
            when_states=when_states,
            when_roles=when_roles,
            allow_override=bool(item.get("allow_override", False)),
            source=SOURCE_INLINE,
            rule_key="{0}.{1}.{2}".format(
                SOURCE_INLINE, item.get("id") or index, effect),
            rule=str(item.get("rule") or ""),
            policy_id=str(item.get("id") or ""),
            freeze_all=freeze_all,
            except_fields=except_fields,
            source_mechanism=source_mechanism,
        ))

    return entries


def normalize_field_policies(
    meta_object,
    *,
    include_field_freezes: bool = False,
) -> NormalizedFieldPolicySet:
    """把对象的 `state_field_policies` + `field_policies`（+ 可选 `field_freezes`）归一为同一列表。

    [DTBO-10 2026-12-25] 同时接受原始声明映射（如 `load_declaration()` 返回的 dict）：
    唯一归一入口，`field_write_guard` / 门禁 / 生成物都投影自这里，不新增第二解析器。
    原始映射无切面字段，列表形态的字段白名单校验交由加载期（`yaml_loader`）。
    """
    entries: List[NormalizedFieldPolicy] = []
    raw = meta_object if isinstance(meta_object, dict) else None
    if raw is not None:
        object_id = str(raw.get("id") or "")
        matrix = raw.get("state_field_policies") or {}
        declared = raw.get("field_policies")
        known_fields = None
    else:
        object_id = getattr(meta_object, "id", "") or ""
        matrix = getattr(meta_object, "state_field_policies", None) or {}
        declared = getattr(meta_object, "field_policies", None)
        known_fields = [getattr(f, "id", "") for f in
                        (getattr(meta_object, "fields", None) or [])]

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
                    source_mechanism=SOURCE_STATE_MATRIX,
                ))

    if isinstance(declared, list):
        # [R2b 2026-11-21] 列表形态（统一语法）：直接复用加载期同一解析/校验实现。
        inline_entries = parse_inline_field_policies(
            declared,
            object_id,
            known_fields,
            source_mechanism=SOURCE_FIELD_POLICIES,
        )
        entries.extend(inline_entries)
        # [DTBO §13.20.2 / P5 2026-12-27] 与 MetaObject 路径对齐：列表形态的
        # `when.state` 并入 state_keys，保证状态维度兜底判定不丢失。
        for entry in inline_entries:
            if entry.when_states:
                state_keys = state_keys + tuple(
                    state for state in entry.when_states if state not in state_keys)
    elif isinstance(declared, dict):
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
                    source_mechanism=SOURCE_FIELD_POLICIES,
                ))

    if raw is None:
        # [R2b 2026-11-21] 列表形态由 yaml_loader 解析后挂在 `inline_field_policies`；
        # 归一集合必须包含它们，并把这些状态并入 `state_keys`（供状态维度兜底判定）。
        for entry in getattr(meta_object, "inline_field_policies", None) or []:
            if not entry.source_mechanism:
                entry = replace(entry, source_mechanism=(
                    SOURCE_STATE_MATRIX if entry.source == SOURCE_STATE_MATRIX
                    else SOURCE_FIELD_POLICIES))
            entries.append(entry)
            if entry.when_states:
                state_keys = state_keys + tuple(
                    state for state in entry.when_states if state not in state_keys)

    if include_field_freezes:
        if raw is not None:
            freezes = raw.get("field_freezes")
            if isinstance(freezes, list) and freezes:
                entries.extend(parse_inline_field_policies(
                    freezes, object_id, None,
                    source_mechanism=SOURCE_FIELD_FREEZES))
        else:
            freezes = getattr(meta_object, "field_freezes", None) or []
            raw_items = []
            for item in freezes:
                if isinstance(item, NormalizedFieldPolicy):
                    entries.append(
                        item if item.source_mechanism == SOURCE_FIELD_FREEZES
                        else replace(item, source_mechanism=SOURCE_FIELD_FREEZES))
                elif isinstance(item, dict):
                    raw_items.append(item)
            if raw_items:
                entries.extend(parse_inline_field_policies(
                    raw_items, object_id, known_fields,
                    source_mechanism=SOURCE_FIELD_FREEZES))

    return NormalizedFieldPolicySet(entries=entries, state_keys=state_keys)


def expand_fields(
    entry: NormalizedFieldPolicy,
    all_fields: Iterable[str],
) -> Tuple[str, ...]:
    """条目的受限字段集合：`freeze_all_except` 展开为「对象全部字段 - except 白名单」。"""
    if entry.freeze_all:
        excepted = set(entry.except_fields)
        return tuple(str(field_id) for field_id in all_fields
                     if str(field_id) not in excepted)
    return tuple(entry.fields)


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
