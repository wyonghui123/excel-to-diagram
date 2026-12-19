# -*- coding: utf-8 -*-
"""[CD-3 2026-12-19] doc_conversion（单据流/转单规则）契约 owner。

职责（spec-rule-model-evolution §15.15.4 / §15.5.3 CD-3）:
  · 方向词表（push 下推 / pull 拉单）、合并策略词表与配置校验；
  · 源/目标 BO、单据类型/行类型约束（校验 type_definitions 当前租户有效行）、
    字段映射/公式/分拆/合并/过滤条件的声明期校验（复用既有表达式 owner
    ``safe_expr_evaluator.validate_expression`` 与 ``rule_predicate``，禁止第二套 AST/脚本）；
  · hook 引用解析到 ``rule_extensions`` 注册项（kind=doc_flow_hook），拒绝任意字符串；
  · 发布/租户覆盖：平台默认（tenant_id=0）+ 租户覆盖（tenant_id>0），
    经 store 幂等 upsert；租户覆盖发布前必须通过校验（无效配置阶段拒绝）。

边界:
  · 不建平行 ``doc_type_copy_control`` 表；Copy Control 归一为本契约 + doc_flow_rule；
  · 不把 doc_conversion 注册进 ``rule_decisions.DECISION_TYPES`` 或
    ``rule_targets.RULE_TARGETS``（它属于配置规则而非决策动作/规则发布目标）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from meta.core.rule_extensions import DEFAULT_EXTENSION_REGISTRY, RuleExtensionError

#: 转单方向 owner 词表（下推/拉单）
DIRECTIONS: Tuple[str, ...] = ('push', 'pull')

#: 合并数量聚合策略 owner 词表
MERGE_STRATEGIES: Tuple[str, ...] = ('sum', 'first', 'last', 'max', 'min', 'count')

#: 平台默认规则租户（平台默认 = 0，租户覆盖 > 0）
PLATFORM_RULE_TENANT_ID = 0

#: 单据流 hook 注册项（kind=doc_flow_hook）；规则 hook 列只能引用这些已注册 ID
DOC_FLOW_HOOK_IDS: Tuple[str, ...] = (
    'doc_flow.hook.check',
    'doc_flow.hook.map',
    'doc_flow.hook.create',
)

_BUILTIN_HOOK_SPECS: Tuple[Dict[str, Any], ...] = (
    {
        'extension_id': 'doc_flow.hook.check',
        'kind': 'doc_flow_hook',
        'version': '1.0.0',
        'owner': 'doc_flow_mapping_hooks',
        'capabilities': ('check',),
        'contract': {'hook': 'check', 'stage': 'pre_derive',
                     'purpose': '转单派生前置校验钩子'},
    },
    {
        'extension_id': 'doc_flow.hook.map',
        'kind': 'doc_flow_hook',
        'version': '1.0.0',
        'owner': 'doc_flow_mapping_hooks',
        'capabilities': ('map',),
        'contract': {'hook': 'map', 'stage': 'mapping',
                     'purpose': '转单字段映射钩子'},
    },
    {
        'extension_id': 'doc_flow.hook.create',
        'kind': 'doc_flow_hook',
        'version': '1.0.0',
        'owner': 'doc_flow_mapping_hooks',
        'capabilities': ('create',),
        'contract': {'hook': 'create', 'stage': 'post_create',
                     'purpose': '转单创建后置钩子'},
    },
)

#: 规则的可选约束字段（空 = 不限）
_TYPE_CONSTRAINT_FIELDS = (
    'source_doc_type', 'target_doc_type', 'source_line_type', 'target_line_type',
)


class DocConversionConfigError(ValueError):
    """转单规则配置错误（code + rule_id + field + message）。"""

    def __init__(self, code: str, message: str, *,
                 rule_id: Optional[str] = None,
                 field: Optional[str] = None):
        self.code = code
        self.rule_id = rule_id or ''
        self.field = field or ''
        super().__init__('[%s] %s: %s' % (code, self.rule_id or '-', message))


def ensure_builtin_hooks() -> None:
    """幂等注册内置单据流 hook 到 rule_extensions（启动/校验前调用）。"""
    for raw in _BUILTIN_HOOK_SPECS:
        if DEFAULT_EXTENSION_REGISTRY.get(raw['extension_id']) is None:
            DEFAULT_EXTENSION_REGISTRY.register(raw)


def is_registered_hook(hook_id: Any) -> bool:
    """hook 标识是否解析到 rule_extensions 已启用的 doc_flow_hook 注册项。"""
    ensure_builtin_hooks()
    text = str(hook_id or '').strip()
    if not text:
        return True  # 空 = 未使用 hook
    spec = DEFAULT_EXTENSION_REGISTRY.get(text)
    return bool(spec is not None and spec.kind == 'doc_flow_hook' and spec.enabled)


def _coerce_json_value(value: Any, expected_type: type) -> Any:
    """声明来源可能是 store 形态的 JSON 字符串（迁移常量）→ 归一为对象/数组。"""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return expected_type()
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            return value
        if isinstance(parsed, expected_type):
            return parsed
    return value


def _bo_field_names(bo_id: str) -> Optional[Tuple[str, ...]]:
    """从 meta/schemas YAML 取 BO 字段（字段 id 与 db_column 合集）。"""
    from meta.core.schema_metadata import schema_field_map
    try:
        fields = schema_field_map(bo_id)
    except Exception:  # noqa: BLE001 - BO 未声明
        return None
    names = set()
    for field_id, raw in fields.items():
        names.add(str(field_id))
        db_col = raw.get('db_column')
        if db_col:
            names.add(str(db_col))
    return tuple(sorted(names))


def _resolve_type_ok(data_source: Any, tenant_id: int, scope_bo: str,
                     level: str, code: str) -> bool:
    """类型约束是否落在租户有效 type_definitions（tenant_id=当前 或 平台模板 0）。"""
    if data_source is None:
        return True
    try:
        rows = data_source.execute(
            "SELECT 1 FROM type_definitions WHERE code = ? AND scope_bo = ? "
            "AND level = ? AND status = 'active' AND tenant_id IN (?, ?) LIMIT 1",
            (code, scope_bo, level, int(tenant_id), PLATFORM_RULE_TENANT_ID),
        ).fetchall()
        return bool(rows)
    except Exception:  # noqa: BLE001 - 表/列缺失或桩数据源时不阻断静态校验
        return True


def validate_rule_definition(rule: Dict[str, Any], *,
                             data_source: Any = None,
                             tenant_id: Optional[int] = None,
                             check_schema: bool = True) -> List[Dict[str, Any]]:
    """校验一条 doc_conversion 规则；返回错误列表（空 = 合法）。

    校验项:
      1. rule_id / source_bo / target_bo 必填；
      2. direction ∈ DIRECTIONS；merge_strategy ∈ MERGE_STRATEGIES；
      3. 源/目标 BO 在 meta/schemas 存在（check_schema=True）；
      4. source_qty_field 在源 BO；target/field_map/copied_fields/transform/
         lookup_ref/merge_key 目标字段在目标 BO 或源 BO 存在；
      5. condition / transform 表达式通过 safe_expr_evaluator 静态校验；
      6. split_key / merge_key 字段存在；split 与 merge 字段为列表；
      7. 类型约束（source_doc_type/target_doc_type/source_line_type/target_line_type）
         在 type_definitions 当前租户有效（提供 data_source 时校验）；
      8. check_hook/map_hook/create_hook 须解析到 rule_extensions 注册项。
    """
    errors: List[Dict[str, Any]] = []

    def add(code: str, field: str, message: str) -> None:
        errors.append({
            'code': code,
            'rule_id': str(rule.get('rule_id') or ''),
            'field': field,
            'message': message,
        })

    rule_id = str(rule.get('rule_id') or '').strip()
    source_bo = str(rule.get('source_bo') or '').strip()
    target_bo = str(rule.get('target_bo') or '').strip()
    if not rule_id:
        add('DOC_CONVERSION_RULE_ID_REQUIRED', 'rule_id', 'rule_id 必填')
    if not source_bo:
        add('DOC_CONVERSION_SOURCE_REQUIRED', 'source_bo', 'source_bo 必填')
    if not target_bo:
        add('DOC_CONVERSION_TARGET_REQUIRED', 'target_bo', 'target_bo 必填')

    direction = str(rule.get('direction') or 'push').strip().lower()
    if direction not in DIRECTIONS:
        add('DOC_CONVERSION_DIRECTION_INVALID', 'direction',
            'direction=%r 不在 %r' % (rule.get('direction'), DIRECTIONS))

    merge_strategy = str(rule.get('merge_strategy') or 'sum').strip().lower()
    if merge_strategy not in MERGE_STRATEGIES:
        add('DOC_CONVERSION_MERGE_STRATEGY_INVALID', 'merge_strategy',
            'merge_strategy=%r 不在 %r' % (rule.get('merge_strategy'), MERGE_STRATEGIES))

    source_fields = _bo_field_names(source_bo) if (check_schema and source_bo) else None
    target_fields = _bo_field_names(target_bo) if (check_schema and target_bo) else None
    if check_schema and source_bo and source_fields is None:
        add('DOC_CONVERSION_SOURCE_BO_UNKNOWN', 'source_bo',
            'source_bo=%r 未在 meta/schemas 声明' % source_bo)
    if check_schema and target_bo and target_fields is None:
        add('DOC_CONVERSION_TARGET_BO_UNKNOWN', 'target_bo',
            'target_bo=%r 未在 meta/schemas 声明' % target_bo)

    source_qty_field = str(rule.get('source_qty_field') or 'quantity')
    if source_fields is not None and source_qty_field not in source_fields:
        add('DOC_CONVERSION_QTY_FIELD_MISSING', 'source_qty_field',
            'source_qty_field=%r 不在 %s' % (source_qty_field, source_bo))

    target_qty_field = str(rule.get('target_qty_field') or '')
    if target_qty_field and target_fields is not None \
            and target_qty_field not in target_fields:
        add('DOC_CONVERSION_TARGET_QTY_FIELD_MISSING', 'target_qty_field',
            'target_qty_field=%r 不在 %s' % (target_qty_field, target_bo))

    field_map = _coerce_json_value(rule.get('field_map') or {}, dict)
    if not isinstance(field_map, dict):
        add('DOC_CONVERSION_FIELD_MAP_INVALID', 'field_map', 'field_map 必须为对象')
        field_map = {}
    for src_field, dst_field in field_map.items():
        if source_fields is not None and str(src_field) not in source_fields:
            add('DOC_CONVERSION_FIELD_MAP_SOURCE_MISSING', 'field_map',
                'field_map 源字段 %r 不在 %s' % (src_field, source_bo))
        if target_fields is not None and str(dst_field) not in target_fields:
            add('DOC_CONVERSION_FIELD_MAP_TARGET_MISSING', 'field_map',
                'field_map 目标字段 %r 不在 %s' % (dst_field, target_bo))

    copied_fields = _coerce_json_value(rule.get('copied_fields') or [], list)
    if not isinstance(copied_fields, (list, tuple)):
        add('DOC_CONVERSION_COPIED_FIELDS_INVALID', 'copied_fields',
            'copied_fields 必须为数组')
        copied_fields = []
    for field_name in copied_fields:
        if source_fields is not None and str(field_name) not in source_fields:
            add('DOC_CONVERSION_COPIED_SOURCE_MISSING', 'copied_fields',
                'copied_fields=%r 不在 %s' % (field_name, source_bo))
        if target_fields is not None and str(field_name) not in target_fields:
            add('DOC_CONVERSION_COPIED_TARGET_MISSING', 'copied_fields',
                'copied_fields=%r 不在 %s' % (field_name, target_bo))

    # 复用既有表达式 owner 做静态校验（禁止第二套 AST/脚本）
    from meta.core.safe_expr_evaluator import validate_expression
    condition = str(rule.get('condition') or '').strip()
    if condition:
        invalid = validate_expression(condition)
        if invalid:
            add('DOC_CONVERSION_CONDITION_INVALID', 'condition', invalid)

    transform = _coerce_json_value(rule.get('transform') or {}, dict)
    if not isinstance(transform, dict):
        add('DOC_CONVERSION_TRANSFORM_INVALID', 'transform', 'transform 必须为对象')
        transform = {}
    for target_field, expression in transform.items():
        if target_fields is not None and str(target_field) not in target_fields:
            add('DOC_CONVERSION_TRANSFORM_TARGET_MISSING', 'transform',
                'transform 目标字段 %r 不在 %s' % (target_field, target_bo))
        invalid = validate_expression(str(expression or ''))
        if invalid:
            add('DOC_CONVERSION_TRANSFORM_EXPRESSION_INVALID', 'transform',
                '%s: %s' % (target_field, invalid))

    lookup_ref = _coerce_json_value(rule.get('lookup_ref') or {}, dict)
    if not isinstance(lookup_ref, dict):
        add('DOC_CONVERSION_LOOKUP_REF_INVALID', 'lookup_ref', 'lookup_ref 必须为对象')
        lookup_ref = {}
    for target_field, lookup_code in lookup_ref.items():
        if target_fields is not None and str(target_field) not in target_fields:
            add('DOC_CONVERSION_LOOKUP_TARGET_MISSING', 'lookup_ref',
                'lookup_ref 目标字段 %r 不在 %s' % (target_field, target_bo))
        if not str(lookup_code or '').strip():
            add('DOC_CONVERSION_LOOKUP_CODE_REQUIRED', 'lookup_ref',
                'lookup_ref[%r] 缺少码表编码' % target_field)

    split_key = _coerce_json_value(rule.get('split_key') or [], list)
    if not isinstance(split_key, (list, tuple)):
        add('DOC_CONVERSION_SPLIT_KEY_INVALID', 'split_key', 'split_key 必须为数组')
        split_key = []
    for field_name in split_key:
        if source_fields is not None and str(field_name) not in source_fields:
            add('DOC_CONVERSION_SPLIT_FIELD_MISSING', 'split_key',
                'split_key=%r 不在 %s' % (field_name, source_bo))

    merge_key = _coerce_json_value(rule.get('merge_key') or [], list)
    if not isinstance(merge_key, (list, tuple)):
        add('DOC_CONVERSION_MERGE_KEY_INVALID', 'merge_key', 'merge_key 必须为数组')
        merge_key = []
    for field_name in merge_key:
        if source_fields is not None and str(field_name) not in source_fields:
            add('DOC_CONVERSION_MERGE_FIELD_MISSING', 'merge_key',
                'merge_key=%r 不在 %s' % (field_name, source_bo))

    # 类型约束：校验 type_definitions 当前租户有效行（type 属租户字典）
    eff_tenant = PLATFORM_RULE_TENANT_ID if tenant_id is None else int(tenant_id)
    type_checks = (
        ('source_doc_type', source_bo, 'header'),
        ('target_doc_type', target_bo, 'header'),
        ('source_line_type', source_bo, 'line'),
        ('target_line_type', target_bo, 'line'),
    )
    for field_name, scope_bo, level in type_checks:
        code = str(rule.get(field_name) or '').strip()
        if not code:
            continue
        if not _resolve_type_ok(data_source, eff_tenant, scope_bo, level, code):
            add('DOC_CONVERSION_TYPE_NOT_FOUND', field_name,
                '%s=%r 不在租户 %d 的 type_definitions(%s/%s) 有效行'
                % (field_name, code, eff_tenant, scope_bo, level))

    # hook 引用必须解析到 rule_extensions 注册项（拒绝任意字符串）
    ensure_builtin_hooks()
    for hook_field in ('check_hook', 'map_hook', 'create_hook'):
        hook_id = str(rule.get(hook_field) or '').strip()
        if hook_id and not is_registered_hook(hook_id):
            add('DOC_CONVERSION_HOOK_UNKNOWN', hook_field,
                '%s=%r 未解析到 rule_extensions 注册项（doc_flow_hook）'
                % (hook_field, hook_id))

    return errors


def assert_valid_rule(rule: Dict[str, Any], *, data_source: Any = None,
                      tenant_id: Optional[int] = None,
                      check_schema: bool = True) -> None:
    """校验并在存在错误时抛 ``DocConversionConfigError``（fail-closed）。"""
    errors = validate_rule_definition(
        rule, data_source=data_source, tenant_id=tenant_id,
        check_schema=check_schema)
    if errors:
        first = errors[0]
        raise DocConversionConfigError(
            first['code'], first['message'],
            rule_id=first.get('rule_id'), field=first.get('field'))


def publish_rule(data_source, rule: Dict[str, Any], *,
                 tenant_id: Optional[int] = None,
                 allow_invalid_schema: bool = False) -> Dict[str, Any]:
    """校验并发布规则（平台默认 tenant_id=0；租户覆盖传 tenant_id>0）。

    无效配置阶段拒绝（抛 DocConversionConfigError）；通过后走 store 幂等 upsert，
    更新仅覆盖声明字段且不覆盖运行态 status。
    """
    from meta.core import doc_flow_rule_store as store
    eff_tenant = PLATFORM_RULE_TENANT_ID if tenant_id is None else int(tenant_id)
    payload = dict(rule)
    payload['tenant_id'] = eff_tenant
    assert_valid_rule(payload, data_source=data_source, tenant_id=eff_tenant,
                      check_schema=not allow_invalid_schema)
    store.upsert_rules(data_source, [payload])
    return payload


def resolve_rule(data_source, rule_id: str,
                 tenant_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """生效规则解析：租户覆盖优先，缺失回退平台默认（tenant_id=0）。"""
    from meta.core import doc_flow_rule_store as store
    return store.get_rule(data_source, rule_id, tenant_id=tenant_id)


def list_effective_rules(data_source, status: Optional[str] = None,
                         tenant_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """列出某租户生效规则（平台默认 + 租户覆盖去重）。"""
    from meta.core import doc_flow_rule_store as store
    return store.list_rules(data_source, status=status, tenant_id=tenant_id)
