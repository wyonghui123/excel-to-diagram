"""状态 × 字段冻结判定（CAP-32）。

职责:
  1. 消费 YAML `field_freezes` 声明（或调用方显式传入的声明），判定一次写入
     是否触碰了当前状态下已冻结的字段。
  2. 规则：仅当字段出现在 `data` 中且值发生变化时才拒绝（`field in data` 用于
     区分「缺键」与「显式 None」）；创建态不校验；`when` 未命中完全不触碰。
  3. 错误类 / 错误码由 `error_factory(field, rule)` 注入，本模块不定义业务错误码。

边界:
  - 纯判定，不读 DB、不写 trace、不做状态迁移。
  - `when` 匹配复用 `FieldPolicyEngine.matches`，不另起求值器。
  - 与 `field_policies`（可编辑性，存在即违规）不同：本模块是变更感知语义，
    因此声明单独放在 YAML `field_freezes`，不进入 FieldPolicyEngine。
"""

from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from meta.core.field_policy_model import (
    EFFECT_HIDDEN,
    EFFECT_READONLY,
    NormalizedFieldPolicy,
    parse_inline_field_policies,
)
from meta.services.field_policy_engine import (
    FieldPolicyEngine,
    PolicyContext,
    UserContext,
)

#: 冻结语义接受的 effect（`locked` 为规范口径，readonly / hidden 为兼容写法）。
EFFECT_LOCKED = 'locked'
FREEZE_EFFECTS = (EFFECT_HIDDEN, EFFECT_READONLY, EFFECT_LOCKED)

#: 只做 `when` 命中判定，不持有任何对象的策略集。
_ENGINE = FieldPolicyEngine()

SameFn = Callable[[str, Any, Any], bool]


class FieldFrozenError(ValueError):
    """未注入业务错误工厂时的兜底异常。"""

    def __init__(self, message: str, *, field_name: str = '', rule: str = '') -> None:
        super().__init__(message)
        self.field_name = field_name
        self.rule = rule
        self.code = rule or 'FIELD_FROZEN'
        self.details = {'field': field_name, 'rule': rule}


def select_policies(
    policies: Optional[Iterable[Any]],
    *,
    rule: Optional[str] = None,
    policy_id: Optional[str] = None,
) -> List[NormalizedFieldPolicy]:
    """把声明集合归一为条目列表，并按 `rule` / `policy_id` 过滤。"""
    entries: List[NormalizedFieldPolicy] = []
    raw: List[Any] = []
    for item in policies or ():
        if isinstance(item, NormalizedFieldPolicy):
            entries.append(item)
        elif isinstance(item, dict):
            raw.append(item)
    if raw:
        entries.extend(parse_inline_field_policies(raw, '', None))

    if rule is not None:
        entries = [e for e in entries if e.rule == rule]
    if policy_id is not None:
        entries = [e for e in entries if e.policy_id == policy_id]
    return entries


def policies_for(
    object_id: str,
    *,
    rule: Optional[str] = None,
    policy_id: Optional[str] = None,
) -> List[NormalizedFieldPolicy]:
    """读取对象 YAML 的 `field_freezes` 声明（策略唯一真源）。"""
    from meta.core.yaml_loader import get_meta_object

    meta = get_meta_object(object_id)
    if meta is None:
        return []
    return select_policies(
        getattr(meta, 'field_freezes', None), rule=rule, policy_id=policy_id)


def assert_unlocked(
    data: Optional[Dict[str, Any]],
    old: Optional[Dict[str, Any]],
    *,
    is_create: bool = False,
    policies: Optional[Iterable[Any]] = None,
    context: Optional[Union[PolicyContext, Dict[str, Any]]] = None,
    error_factory: Optional[Callable[[str, str], BaseException]] = None,
    comparator: Optional[SameFn] = None,
) -> None:
    """断言 `data` 未触碰 `old` 在 `context` 下已冻结的字段。

    Args:
        data: 本次写入的数据（只检查其中出现的键）。
        old: 当前库中的行（`None` 视为创建）。
        is_create: 创建态直接放行。
        policies: 声明集合（`NormalizedFieldPolicy` 或同结构的 dict）。
        context: `PolicyContext` 或 `{'state': ..., 'roles': [...]}`。
        error_factory: `(field, rule) -> 异常实例`，按单据既有错误码注入。
        comparator: `(field, old_value, new_value) -> 是否视为未变化`，
            默认原值 `==`；各单据可注入自己的空值 / 文本 / 数值容差口径。
    """
    if is_create or not old:
        return

    entries = select_policies(policies)
    if not entries:
        return

    ctx = _build_context(context)
    same = comparator or _raw_same
    payload = data or {}

    for entry in entries:
        if entry.effect not in FREEZE_EFFECTS:
            continue
        if not _ENGINE.matches(entry, ctx):
            continue
        if entry.freeze_all:
            # [CAP-32b 2026-12-12] 白名单语义：除 `except` 外，payload 中出现的
            # 任何已变更字段都视为违规（新增字段默认冻结，不会漏网）。
            fields = [field for field in payload
                      if field not in entry.except_fields]
        else:
            fields = [field for field in entry.fields if field in payload]
        for field in fields:
            if same(field, old.get(field), payload.get(field)):
                continue
            if error_factory is not None:
                raise error_factory(field, entry.rule)
            raise FieldFrozenError(
                '字段 {0} 在状态 {1} 下已冻结'.format(field, ctx.state),
                field_name=field, rule=entry.rule)


def _raw_same(field: str, old_value: Any, new_value: Any) -> bool:
    return old_value == new_value


def _build_context(
    context: Optional[Union[PolicyContext, Dict[str, Any]]]
) -> PolicyContext:
    if isinstance(context, PolicyContext):
        return context
    payload = dict(context or {})
    user_context = payload.get('user_context')
    if user_context is None:
        roles = payload.get('roles')
        if roles:
            user_context = UserContext(roles=list(roles))
    return PolicyContext(state=payload.get('state'), user_context=user_context)