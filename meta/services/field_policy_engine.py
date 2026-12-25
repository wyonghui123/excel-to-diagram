# -*- coding: utf-8 -*-
"""
字段策略引擎

提供字段级别的访问控制策略评估能力，包括：
1. 字段可编辑性策略
2. 字段可见性策略
3. 字段必填性策略

支持基于用户上下文、对象上下文和行数据的动态策略评估。
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, List

# [S7.2 2026-11-06] 修既有缺陷：_evaluate_expression 一直在用 safe_evaluate 但从未 import，
# NameError 被 except Exception 吞掉 → 所有 when_expr 恒为 False。
from meta.core.safe_expr_evaluator import safe_evaluate
# [R2 2026-11-20] 两套字段策略声明的单一运行时模型（归一 + 限制性合并 + 冲突校验）。
from meta.core.field_policy_model import (
    EFFECT_HIDDEN,
    EFFECT_ORDER,
    EFFECT_READONLY,
    EFFECT_REQUIRED,
    SOURCE_INLINE,
    SOURCE_STATE_MATRIX,
    NormalizedFieldPolicy,
    NormalizedFieldPolicySet,
    normalize_field_policies,
    validate_normalized_policies,
)

logger = logging.getLogger(__name__)

# `meta_object` 首次归一前的哨兵，保证懒重建只做一次。
_UNSET = object()


@dataclass
class ObjectContext:
    """对象上下文"""
    mutability: Optional[str] = None
    object_type: Optional[str] = None


@dataclass
class UserContext:
    """用户上下文"""
    roles: List[str] = field(default_factory=list)
    permissions: List[str] = field(default_factory=list)


@dataclass
class PolicyContext:
    """策略评估上下文"""
    row: Optional[Dict[str, Any]] = None
    object_context: Optional[ObjectContext] = None
    user_context: Optional[UserContext] = None
    action: str = 'read'
    # [S1 2026-11-06] 当前对象状态值（取自 state_field）；用于状态×字段矩阵求值。
    state: Optional[str] = None


@dataclass
class PolicyRule:
    """策略规则"""
    when_expr: Optional[str] = None
    value: Any = None
    default: bool = False


@dataclass
class EditablePolicy:
    """可编辑策略"""
    determination: List[PolicyRule] = field(default_factory=list)
    default: bool = True


@dataclass
class VisiblePolicy:
    """可见性策略"""
    determination: List[PolicyRule] = field(default_factory=list)
    default: bool = True


@dataclass
class RequiredPolicy:
    """必填性策略"""
    determination: List[PolicyRule] = field(default_factory=list)
    default: bool = False


@dataclass
class FieldPolicy:
    """字段策略声明"""
    editable: Optional[EditablePolicy] = None
    visible: Optional[VisiblePolicy] = None
    required: Optional[RequiredPolicy] = None


class FieldPolicyEngine:
    """字段策略引擎"""

    def __init__(self, meta_object=None, data_source=None):
        self.meta_object = meta_object
        self.data_source = data_source
        self._field_policies: Dict[str, FieldPolicy] = {}
        # [S7.2 2026-11-06] YAML `field_policies:` 声明的对象级策略（含角色 when_expr）；
        # [R2 2026-11-20] 与 `state_field_policies` 在加载期归一为同一运行时模型，
        # 判定改为限制性合并（hidden > readonly > required > 字段定义默认）。
        self._policy_meta = _UNSET
        self._policy_set: NormalizedFieldPolicySet = NormalizedFieldPolicySet()
        self._policies_by_field: Dict[str, List[NormalizedFieldPolicy]] = {}
        self._warned_rules: set = set()
        self._ensure_policies()

    def _ensure_policies(self) -> NormalizedFieldPolicySet:
        """归一两套声明；`meta_object` 被替换时重建（保持原有惰性语义）。"""
        meta = self.meta_object
        if meta is not self._policy_meta:
            policy_set = normalize_field_policies(meta)
            validate_normalized_policies(policy_set, getattr(meta, 'id', '') or '')
            by_field: Dict[str, List[NormalizedFieldPolicy]] = {}
            for entry in policy_set.entries:
                for field_id in entry.fields:
                    by_field.setdefault(field_id, []).append(entry)
            self._policy_meta = meta
            self._policy_set = policy_set
            self._policies_by_field = by_field
        return self._policy_set

    def _policies_for(self, field_id: str) -> List[NormalizedFieldPolicy]:
        self._ensure_policies()
        return self._policies_by_field.get(field_id, [])

    def _entry_matches(
        self,
        entry: NormalizedFieldPolicy,
        context: Optional[PolicyContext]
    ) -> bool:
        """条目是否命中当前上下文：状态维度看 state，角色/表达式维度求值 when_expr。

        [R2b 2026-11-21] 列表形态（source='inline'）只有 `when.state` / `when.role`
        两个维度：state 走 `when_states` 命中；role 无表达式，直接比对 roles。
        先判 when_expr 再判 when_roles，保持旧映射形态的表达式语义不变。
        """
        if entry.when_states:
            # [DTBO-10 2026-12-25] `when.state: all` 为状态通配符（与写守卫/冻结同口径）。
            if 'all' in entry.when_states:
                return True
            return bool(context and context.state
                        and context.state in entry.when_states)
        if entry.when_expr:
            return self._evaluate_rule(PolicyRule(when_expr=entry.when_expr), context)
        if entry.when_roles:
            roles = getattr(getattr(context, "user_context", None), "roles", None)
            return bool(set(entry.when_roles) & set(roles or ()))
        return True

    # [CAP-32 2026-12-01] 公开单条命中判定：`field_freeze` 复用同一 `when` 求值，
    # 避免出现第二套状态/角色匹配口径。
    def matches(
        self,
        entry: NormalizedFieldPolicy,
        context: Optional[PolicyContext]
    ) -> bool:
        return self._entry_matches(entry, context)

    def _resolve_effects(
        self,
        field_id: str,
        context: Optional[PolicyContext]
    ):
        """[R2] 限制性合并：返回 (生效 effect 集合, allow_override 放松集合)。

        更宽松的声明（value: true）默认忽略并告警（同一规则只告警一次）；
        仅在 allow_override: true 时进入放松集合，保留原判定优先级。
        """
        effects = set()
        overrides = set()
        ignored: List[NormalizedFieldPolicy] = []
        for entry in self._policies_for(field_id):
            if not self._entry_matches(entry, context):
                continue
            if entry.tighten:
                effects.add(entry.effect)
            elif entry.allow_override:
                overrides.add(entry.effect)
            else:
                ignored.append(entry)
        for entry in ignored:
            if entry.effect not in effects or entry.effect in overrides:
                continue
            key = (entry.rule_key, field_id)
            if key in self._warned_rules:
                continue
            self._warned_rules.add(key)
            logger.warning(
                "[R2] 字段 %s.%s: 角色策略 %r 试图放松 %s 声明，已按限制性合并忽略"
                "（业务确需放开请显式声明 allow_override: true）",
                getattr(self.meta_object, 'id', '') or '', field_id,
                entry.when_expr, entry.effect,
            )
        return effects, overrides

    def _effective_effect(
        self,
        field_id: str,
        context: Optional[PolicyContext]
    ) -> Optional[str]:
        """返回限制性合并后的唯一生效策略：hidden / readonly / required / None。"""
        effects, overrides = self._resolve_effects(field_id, context)
        for effect in EFFECT_ORDER:
            if effect in effects and effect not in overrides:
                return effect
        return None

    def _relaxed_by_override(
        self,
        field_id: str,
        effect: str,
        context: Optional[PolicyContext]
    ) -> bool:
        """是否存在命中的显式 allow_override 放松声明。"""
        for entry in self._policies_for(field_id):
            if entry.tighten or not entry.allow_override or entry.effect != effect:
                continue
            if self._entry_matches(entry, context):
                return True
        return False

    def _is_system_field(self, field_id: str) -> bool:
        """检查是否是系统字段（声明见 shared_properties.yaml#system_fields）"""
        from meta.core.system_field_loader import get_system_fields

        return field_id.lower() in get_system_fields()
    
    def _get_field(self, field_id: str):
        """获取字段定义"""
        if not self.meta_object:
            return None
        for field in getattr(self.meta_object, 'fields', []):
            if field.id == field_id:
                return field
        return None
    
    def _is_immutable(self, field) -> bool:
        """检查字段是否标记为 immutable"""
        if not field:
            return False
        semantics = getattr(field, 'semantics', None)
        if not semantics:
            return False
        if isinstance(semantics, dict):
            return semantics.get('immutable', False)
        return getattr(semantics, 'immutable', False)

    def _is_readonly_always(self, field) -> bool:
        """[T4 2026-12-04] 检查字段是否声明 readonly_always（新建与更新都只读）。

        与 action_executor 写入路径保持一致：readonly_always 字段由系统/上下文注入，
        不接受用户输入，因此优先级高于 ui.editable 与 immutable。
        """
        if not field:
            return False
        semantics = getattr(field, 'semantics', None)
        if not semantics:
            return False
        if isinstance(semantics, dict):
            return bool(semantics.get('readonly_always', False))
        return bool(getattr(semantics, 'readonly_always', False))
    
    def _state_policy(self, field_id: str, context: Optional[PolicyContext]) -> Optional[str]:
        """[S1] 返回状态矩阵对该字段的强制策略：hidden / readonly / required；否则 None。

        优先级：hidden > readonly > required（hidden 与 readonly 都禁止写入，
        hidden 更强；required 只在字段可写时才有意义）。
        [R2 2026-11-20] 状态维度从归一模型读取（`state_field_policies` 归一为
        `when_states=[state]` 条目），不再二次解析 YAML。
        """
        if not context or not context.state or not self.meta_object:
            return None
        policy_set = self._ensure_policies()
        if context.state in policy_set.state_keys:
            effects = {
                entry.effect for entry in self._policies_for(field_id)
                if entry.source in (SOURCE_STATE_MATRIX, SOURCE_INLINE)
                and entry.tighten
                and ('all' in entry.when_states
                     or context.state in entry.when_states)
            }
            for kind in EFFECT_ORDER:
                if kind in effects:
                    return kind
            return None
        # [S7.4 2026-11-06] 未显式声明时，由 document_profile 推导过账只读兜底。
        try:
            from meta.services.document_invariants import derive_default_state_policy
            derived = derive_default_state_policy(
                getattr(self.meta_object, 'id', '') or '').get(context.state) or {}
        except Exception:
            derived = {}
        if field_id in (derived.get('readonly') or []):
            return 'readonly'
        return None

    def is_field_editable(
        self,
        field_id: str,
        context: Optional[PolicyContext] = None
    ) -> bool:
        """
        判断字段是否可编辑
        
        判断优先级（[T4 2026-12-04] 限制性合并，不再短路）：
        1. 系统字段 → 不可编辑
        2. 状态/角色策略 hidden / readonly → 不可编辑（allow_override 除外）
        3. 语义 readonly_always → 不可编辑（新建与更新都只读，优先于 ui.editable）
        4. 语义 immutable → 创建时可编辑，更新时不可编辑
        5. 计算字段（computed）→ 不可编辑
        6. ui.editable 显式 false → 不可编辑（true 不再短路后续限制）
        7. 动态策略规则 → 按规则评估
        8. mutability 逻辑 → 根据对象类型评估
        9. 字段定义兜底 → 默认可编辑

        Args:
            field_id: 字段标识
            context: 策略评估上下文

        Returns:
            bool: 字段是否可编辑
        """
        if self._is_system_field(field_id):
            return False

        # [R2 2026-11-20] 限制性合并：hidden > readonly > required。
        # 角色策略不再短路：只能比状态矩阵更严格，放松声明被忽略（allow_override 除外）。
        effect = self._effective_effect(field_id, context)
        if effect in (EFFECT_HIDDEN, EFFECT_READONLY):
            return False
        # 显式 allow_override 的放松声明保留原优先级（角色策略仍在字段定义之前生效）。
        if self._relaxed_by_override(field_id, EFFECT_READONLY, context):
            return True
        # [S7.4] 状态矩阵未显式声明时，document_profile 推导的过账只读仍是硬约束；
        # R2 归一改写只看了显式矩阵，漏掉该兜底会误判过账后字段可编辑。
        if self._state_policy(field_id, context) in (EFFECT_HIDDEN, EFFECT_READONLY):
            return False

        field_def = self._get_field(field_id)
        if self._is_readonly_always(field_def):
            return False
        if self._is_immutable(field_def):
            if context and context.action == 'create':
                return True
            return False
        if field_def and getattr(field_def, 'computed', False):
            return False

        if field_def:
            ui = getattr(field_def, 'ui', None)
            # [T4] 仅显式 false 生效；ui.editable=true 不能突破 readonly_always / immutable / mutability。
            if ui and getattr(ui, 'editable', None) is False:
                return False
        
        if field_id in self._field_policies:
            policy = self._field_policies[field_id]
            if policy.editable:
                return self._evaluate_editable_policy(policy.editable, context)
        
        if context and context.object_context:
            return self._evaluate_mutability(field_def, context)
        
        if field_def:
            return self._is_field_editable_by_definition(field_def)
        
        return True
    
    def is_field_visible(
        self,
        field_id: str,
        context: Optional[PolicyContext] = None
    ) -> bool:
        """判断字段是否可见"""
        if self._is_system_field(field_id):
            return False

        # [R2 2026-11-20] 限制性合并：hidden 优先；角色策略只能收紧。
        effect = self._effective_effect(field_id, context)
        if effect == EFFECT_HIDDEN:
            return False
        if self._relaxed_by_override(field_id, EFFECT_HIDDEN, context):
            return True

        # [T4 2026-12-04] ui 层显式隐藏也由后端统一判定，前端不再本地兜底。
        field_def = self._get_field(field_id)
        if field_def:
            ui = getattr(field_def, 'ui', None)
            if ui and (getattr(ui, 'visible', True) is False or getattr(ui, 'hidden', False)):
                return False

        if field_id in self._field_policies:
            policy = self._field_policies[field_id]
            if policy.visible:
                return self._evaluate_visible_policy(policy.visible, context)
        
        return True
    
    def is_field_required(
        self,
        field_id: str,
        context: Optional[PolicyContext] = None
    ) -> bool:
        """判断字段是否必填"""
        # [R2 2026-11-20] 限制性合并：hidden > readonly > required > 字段定义默认。
        # readonly 与未命中一样，继续走运行时注册策略 / 字段定义默认（保持旧兜底顺序）。
        effect = self._effective_effect(field_id, context)
        if effect == EFFECT_REQUIRED:
            return True
        if effect == EFFECT_HIDDEN:
            return False
        if self._relaxed_by_override(field_id, EFFECT_REQUIRED, context):
            return False

        if field_id in self._field_policies:
            policy = self._field_policies[field_id]
            if policy.required:
                return self._evaluate_required_policy(policy.required, context)
        
        field_def = self._get_field(field_id)
        if field_def:
            return self._is_field_required_by_definition(field_def)
        
        return False
    
    def _is_field_editable_by_definition(self, field) -> bool:
        """根据字段定义判断是否可编辑"""
        if getattr(field, 'computed', False):
            return False
        semantics = getattr(field, 'semantics', None)
        if not semantics:
            return True
        if isinstance(semantics, dict):
            if semantics.get('readonly_always'):
                return False
            if semantics.get('readonly'):
                return False
            if semantics.get('immutable'):
                return False

        if getattr(semantics, 'readonly_always', False):
            return False
        return not getattr(semantics, 'readonly', False) and not getattr(semantics, 'immutable', False)

    def _is_field_required_by_definition(self, field) -> bool:
        """根据字段定义判断是否必填

        [T4 2026-12-04] 覆盖三层声明：字段顶层 required、ui 层、constraints 层；
        前端不再本地回退推断必填。
        """
        if getattr(field, 'required', False):
            return True
        ui = getattr(field, 'ui', None)
        if ui and getattr(ui, 'required', False):
            return True
        constraints = getattr(field, 'constraints', None)
        if constraints:
            if isinstance(constraints, dict):
                if constraints.get('required', False):
                    return True
            elif getattr(constraints, 'required', False):
                return True
            # [DECORATIVE] [NEW] v1.2 / FR-4.3: 条件必填 → 保守策略返回 True（UI 显示星号）
            if self._has_conditional_required(constraints):
                return True
        return False

    @staticmethod
    def _has_conditional_required(constraints) -> bool:
        """[DECORATIVE] [NEW] v1.2 / FR-4.3: 检查 constraints 是否声明了 conditional_required

        保守策略：只要有 conditional_required 规则就返回 True，UI 显示星号。
        实际校验由后端 ConstraintEngine 兜底。
        """
        if isinstance(constraints, list):
            return any(
                isinstance(c, dict) and c.get('type') == 'conditional_required'
                for c in constraints
            )
        if isinstance(constraints, dict):
            return constraints.get('type') == 'conditional_required'
        return False
    
    def _evaluate_editable_policy(
        self,
        policy: EditablePolicy,
        context: Optional[PolicyContext]
    ) -> bool:
        """评估可编辑策略"""
        if not policy.determination:
            return policy.default
        
        for rule in policy.determination:
            if rule.default:
                continue
            if self._evaluate_rule(rule, context):
                return rule.value
        
        default_rule = next((r for r in policy.determination if r.default), None)
        return default_rule.value if default_rule else policy.default
    
    def _evaluate_visible_policy(
        self,
        policy: VisiblePolicy,
        context: Optional[PolicyContext]
    ) -> bool:
        """评估可见性策略"""
        if not policy.determination:
            return policy.default
        
        for rule in policy.determination:
            if rule.default:
                continue
            if self._evaluate_rule(rule, context):
                return rule.value
        
        default_rule = next((r for r in policy.determination if r.default), None)
        return default_rule.value if default_rule else policy.default
    
    def _evaluate_required_policy(
        self,
        policy: RequiredPolicy,
        context: Optional[PolicyContext]
    ) -> bool:
        """评估必填性策略"""
        if not policy.determination:
            return policy.default
        
        for rule in policy.determination:
            if rule.default:
                continue
            if self._evaluate_rule(rule, context):
                return rule.value
        
        default_rule = next((r for r in policy.determination if r.default), None)
        return default_rule.value if default_rule else policy.default
    
    def _evaluate_rule(
        self,
        rule: PolicyRule,
        context: Optional[PolicyContext]
    ) -> bool:
        """评估单条策略规则"""
        if not rule.when_expr:
            return True
        
        try:
            return self._evaluate_expression(rule.when_expr, context)
        except Exception:
            return False
    
    def _evaluate_expression(
        self,
        expr: str,
        context: Optional[PolicyContext]
    ) -> bool:
        """评估条件表达式"""
        if not context:
            return False
        
        try:
            local_vars = {
                'row': context.row or {},
                'object': context.object_context,
                'user': context.user_context,
                'action': context.action
            }
            
            result = safe_evaluate(expr, local_vars)
            return bool(result)
        except Exception:
            return False
    
    def register_field_policy(self, field_id: str, policy: FieldPolicy):
        """注册字段策略"""
        self._field_policies[field_id] = policy
    
    def get_field_policy(self, field_id: str) -> Optional[FieldPolicy]:
        """获取字段策略"""
        return self._field_policies.get(field_id)
    
    def clear_policies(self):
        """清除所有已注册的策略"""
        self._field_policies.clear()
    
    def determine_editable(
        self,
        field_id: str,
        context: Optional[PolicyContext] = None
    ) -> bool:
        """
        判定字段是否可编辑（兼容性别名）
        
        这是 is_field_editable 的别名，提供与规范一致的 API。
        
        判断优先级：
        1. 系统字段 → 不可编辑
        2. immutable 语义 → 创建时可编辑，更新时不可编辑
        3. ui.editable 显式配置 → 使用配置值
        4. 动态策略规则 → 按规则评估
        5. mutability 逻辑 → 根据对象类型评估
        6. 默认值 → 可编辑
        
        Args:
            field_id: 字段标识
            context: 策略评估上下文
            
        Returns:
            bool: 字段是否可编辑
        """
        return self.is_field_editable(field_id, context)
    
    def determine_visible(
        self,
        field_id: str,
        context: Optional[PolicyContext] = None
    ) -> bool:
        """
        判定字段是否可见（兼容性别名）
        
        Args:
            field_id: 字段标识
            context: 策略评估上下文
            
        Returns:
            bool: 字段是否可见
        """
        return self.is_field_visible(field_id, context)
    
    def determine_required(
        self,
        field_id: str,
        context: Optional[PolicyContext] = None
    ) -> bool:
        """
        判定字段是否必填（兼容性别名）
        
        Args:
            field_id: 字段标识
            context: 策略评估上下文
            
        Returns:
            bool: 字段是否必填
        """
        return self.is_field_required(field_id, context)
    
    def _evaluate_mutability(self, field, context: PolicyContext) -> bool:
        """
        评估 mutability determination
        
        mutability 控制对象级别的新增和修改权限：
        - locked: 完全锁定，所有字段不可编辑
        - fullEditable: 完全可编辑，所有字段可编辑
        - extensible: 可扩展，非系统字段可编辑
        
        Args:
            field: 字段定义对象
            context: 策略评估上下文
            
        Returns:
            bool: 字段是否可编辑
        """
        if not context or not context.object_context:
            return True
        
        mutability = context.object_context.mutability
        if not mutability:
            return True
        
        if mutability == 'locked':
            return False
        elif mutability == 'fullEditable':
            return True
        elif mutability == 'extensible':
            is_system = getattr(field, 'is_system', None)
            if is_system is None and field:
                row = context.row or {}
                is_system = row.get('is_system', False)
            return not is_system
        
        return True
    
    def is_row_editable(self, context: PolicyContext) -> bool:
        """
        判断整行是否可编辑
        
        基于 mutability 和 action 判断整行的编辑权限。
        
        Args:
            context: 策略评估上下文
            
        Returns:
            bool: 行是否可编辑
        """
        if not context or not context.object_context:
            return True
        
        mutability = context.object_context.mutability
        action = context.action
        
        if mutability == 'locked':
            return False
        
        if mutability == 'fullEditable':
            return True
        
        if mutability == 'extensible':
            if action == 'create':
                return True
            row = context.row or {}
            return not row.get('is_system', False)
        
        return True
    
    def get_editable_fields(
        self,
        field_ids: List[str],
        context: Optional[PolicyContext] = None
    ) -> List[str]:
        """
        获取可编辑的字段列表
        
        Args:
            field_ids: 字段标识列表
            context: 策略评估上下文
            
        Returns:
            List[str]: 可编辑的字段标识列表
        """
        return [
            fid for fid in field_ids
            if self.determine_editable(fid, context)
        ]
    
    def get_readonly_fields(
        self,
        field_ids: List[str],
        context: Optional[PolicyContext] = None
    ) -> List[str]:
        """
        获取只读的字段列表
        
        Args:
            field_ids: 字段标识列表
            context: 策略评估上下文
            
        Returns:
            List[str]: 只读的字段标识列表
        """
        return [
            fid for fid in field_ids
            if not self.determine_editable(fid, context)
        ]
