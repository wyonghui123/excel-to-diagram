# -*- coding: utf-8 -*-
"""[CD-3 2026-12-19] doc_conversion（单据流/转单规则）契约 owner。

职责（spec-rule-model-evolution §15.15.4 / §15.5.3 CD-3）:
  · 方向词表（push 下推 / pull 拉单）、合并策略词表与配置校验；
  · 源/目标 BO、单据类型/行类型约束（校验 type_definitions 当前租户有效行）、
    字段映射/公式/分拆/合并/过滤条件的声明期校验（复用既有表达式 owner
    ``safe_expr_evaluator.validate_expression`` 与 ``rule_predicate``，禁止第二套 AST/脚本）；
  · hook 引用解析到 ``rule_extensions`` 对应 kind 注册项（doc_flow_check_hook /
    doc_flow_map_hook / doc_flow_create_hook，兼容旧 doc_flow_hook），拒绝任意字符串；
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


#: 转单方向 owner 词表（下推/拉单）
DIRECTIONS: Tuple[str, ...] = ('push', 'pull')

#: [L25 S9-2a] 规则边类型 owner 词表（D7；不改既有 direction push/pull）
EDGE_KINDS: Tuple[str, ...] = ('normal', 'red_ink', 'counter')

#: [L25 S9-2a] 红字/部分冲销锚定策略 owner 词表
REVERSAL_ANCHORS: Tuple[str, ...] = ('explicit', 'auto')

#: edge_kind → 派生流向唯一 owner = meta/config/doc_flow_metrics.yaml
#: （flow_direction_by_edge_kind；此处不再保留第二份字面量映射，读取统一走
#: doc_flow_metrics.load_metric_config / doc_flow_projection）

#: 合并数量聚合策略 owner 词表
MERGE_STRATEGIES: Tuple[str, ...] = ('sum', 'first', 'last', 'max', 'min', 'count')

#: 平台默认规则租户（平台默认 = 0，租户覆盖 > 0）
PLATFORM_RULE_TENANT_ID = 0

#: 单据流 hook 注册与执行 owner（L25 S5）；本契约只做发布期校验接线
from meta.core.doc_flow_runtime_hooks import (  # noqa: E402
    BUILTIN_HOOK_IDS as DOC_FLOW_HOOK_IDS,
    FIELD_STAGE as _HOOK_FIELD_STAGE,
    STAGE_KIND as _HOOK_STAGE_KIND,
    ensure_builtin_hooks,
    is_registered_hook,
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
      8. check_hook/map_hook/create_hook 须解析到 rule_extensions 对应 kind
         注册项（doc_flow_check_hook / doc_flow_map_hook / doc_flow_create_hook，
         兼容旧 kind doc_flow_hook），否则 DOC_FLOW_HOOK_UNAVAILABLE。
    """
    errors: List[Dict[str, Any]] = []

    def add(code: str, field: str, message: str) -> None:
        errors.append({
            'code': code,
            'rule_id': str(rule.get('rule_id') or ''),
            'field': field,
            'path': field,
            'message': message,
            'severity': 'error',
            'fix_hint': '请修正规则声明后重试',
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

    # [L25 S5] hook 引用必须解析到 rule_extensions 对应 kind 的注册项（fail-closed）
    ensure_builtin_hooks()
    for hook_field in ('check_hook', 'map_hook', 'create_hook'):
        hook_id = str(rule.get(hook_field) or '').strip()
        if not hook_id:
            continue
        stage = _HOOK_FIELD_STAGE[hook_field]
        if not is_registered_hook(hook_id, stage=stage):
            add('DOC_FLOW_HOOK_UNAVAILABLE', hook_field,
                '%s=%r 未在 rule_extensions 以 kind=%s 注册（或已禁用/与阶段不匹配）'
                % (hook_field, hook_id, _HOOK_STAGE_KIND[stage]))

    # L25 S2：高级校验（pool/BO 引用/类型兼容/lookup 存在/旧 merge 字段/重复规则）
    from meta.core.doc_flow_rule_validation import validate_advanced_rule
    errors.extend(validate_advanced_rule(
        rule, data_source=data_source, tenant_id=tenant_id,
        check_schema=check_schema))

    # [L25 S7-05] 有序表单服务静态校验（未知服务/坏参数/越权字段/顺序/表达式）
    from meta.core.doc_flow_form_services import validate_form_services
    target_meta = None
    if check_schema:
        try:
            from meta.core.schema_metadata import schema_field_map
            target_meta = schema_field_map(target_bo)
        except Exception:  # noqa: BLE001 - BO 未声明由基础校验报错
            target_meta = None
    errors.extend(validate_form_services(rule, target_fields=target_meta))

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


# ─────────────────────────────────────────────────────────────────────────────
# 声明目录 / 快照规范化（L25 S1；单一真源来自 meta/config/doc_flow_rules/*.yaml）
# ─────────────────────────────────────────────────────────────────────────────

#: 规则声明字段默认值（与 doc_flow_rule_store 的 upsert 默认口径一致）
RULE_DECLARATION_DEFAULTS: Dict[str, Any] = {
    'rule_id': '',
    'source_bo': '',
    'target_bo': '',
    'source_qty_field': 'quantity',
    'target_qty_field': '',
    'pool': 'default',
    'direction': 'push',
    'source_doc_type': '',
    'target_doc_type': '',
    'source_line_type': '',
    'target_line_type': '',
    'check_hook': '',
    'map_hook': '',
    'create_hook': '',
    'field_map': {},
    'copied_fields': [],
    'condition': '',
    'transform': {},
    'lookup_ref': {},
    'split_key': [],
    'merge_key': [],
    'merge_strategy': 'sum',
    'target_line_bo': '',
    'head_fk_field': '',
    'display_fields': [],
    'selection_conditions': {},
    'sort_by': [],
    'aggregation': {},
    'form_services': [],
    'base_version': '',
    'base_hash': '',
    'edge_kind': 'normal',
    'reversal_anchor': 'auto',
    'idem_key_fields': [],
    'origin_ref_fields': {},
    'return_base_field': '',
}

#: 规则声明字段（用于快照/哈希/seed 对比；不含 status/时间戳/tenant_id）
RULE_DECLARATION_FIELDS: Tuple[str, ...] = tuple(RULE_DECLARATION_DEFAULTS)

_JSON_DICT_DECL_FIELDS = (
    'field_map', 'transform', 'lookup_ref', 'selection_conditions',
    'aggregation', 'origin_ref_fields',
)
_JSON_LIST_DECL_FIELDS = (
    'copied_fields', 'split_key', 'merge_key', 'display_fields', 'sort_by',
    'form_services', 'idem_key_fields',
)
_NON_EMPTY_STRING_DEFAULTS = (
    'source_qty_field', 'pool', 'direction', 'merge_strategy',
    'edge_kind', 'reversal_anchor',
)

DEFAULT_RULE_CATALOG_DIR = 'meta/config/doc_flow_rules'


def normalize_rule_declaration(rule: Dict[str, Any]) -> Dict[str, Any]:
    """把规则声明归一化为完整字段字典（默认值/JSON 形状与 store 对齐）。"""
    normalized: Dict[str, Any] = {}
    for field, default in RULE_DECLARATION_DEFAULTS.items():
        value = rule.get(field)
        if field in _JSON_DICT_DECL_FIELDS:
            if value is None or value == '':
                value = {}
            value = _coerce_json_value(value, dict)
            normalized[field] = value if isinstance(value, dict) else value
            continue
        if field in _JSON_LIST_DECL_FIELDS:
            if value is None or value == '':
                value = []
            value = _coerce_json_value(value, list)
            normalized[field] = list(value) if isinstance(value, (list, tuple)) else value
            continue
        if field in _NON_EMPTY_STRING_DEFAULTS:
            text = str(value or '').strip()
            normalized[field] = text or default
            continue
        if value is None:
            value = '' if default == '' else default
        normalized[field] = value
    return normalized


def rule_content_hash(rule: Dict[str, Any]) -> str:
    """规范化规则声明的内容哈希（含 rule_id；不含运行态 status/时间戳）。"""
    import hashlib

    normalized = normalize_rule_declaration(rule)
    text = json.dumps(normalized, ensure_ascii=False, sort_keys=True,
                      separators=(',', ':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _catalog_root() -> Any:
    from pathlib import Path
    return Path(__file__).resolve().parents[2] / DEFAULT_RULE_CATALOG_DIR


def load_declared_rule_catalog(catalog_path: Any = None) -> List[Dict[str, Any]]:
    """加载声明式规则目录（目录下 *.yaml 或单文件）并做契约校验。

    - 返回规范化规则列表（rule_id 唯一，顺序稳定按文件名/列表顺序）；
    - 目录缺失/空、字段非法、重复 rule_id 均抛 DocConversionConfigError。
    """
    import yaml
    from pathlib import Path

    root = Path(catalog_path) if catalog_path else _catalog_root()
    if root.is_dir():
        files = sorted(
            p for p in root.glob('*.yaml')
            if p.is_file() and not p.name.startswith('_')
        )
        if not files:
            raise DocConversionConfigError(
                'DOC_FLOW_CATALOG_EMPTY',
                '规则声明目录为空: %s' % root)
    elif root.is_file():
        files = [root]
    else:
        raise DocConversionConfigError(
            'DOC_FLOW_CATALOG_MISSING', '规则声明路径不存在: %s' % root)

    parsed: List[Tuple[Path, Dict[str, Any]]] = []
    seen_ids = set()
    for file_path in files:
        try:
            raw = yaml.safe_load(file_path.read_text(encoding='utf-8'))
        except Exception as exc:  # noqa: BLE001 - 统一转配置错误
            raise DocConversionConfigError(
                'DOC_FLOW_CATALOG_INVALID',
                '%s 解析失败: %s' % (file_path, exc))
        if not isinstance(raw, dict):
            raise DocConversionConfigError(
                'DOC_FLOW_CATALOG_INVALID',
                '%s 顶层必须是对象（含 version/rules）' % file_path)
        version = raw.get('version', 1)
        if version != 1:
            raise DocConversionConfigError(
                'DOC_FLOW_CATALOG_INVALID',
                '%s version 必须为 1（实际 %r）' % (file_path, version))
        file_rules = raw.get('rules')
        if not isinstance(file_rules, list):
            raise DocConversionConfigError(
                'DOC_FLOW_CATALOG_INVALID',
                '%s rules 必须是列表' % file_path)
        for index, item in enumerate(file_rules):
            if not isinstance(item, dict):
                raise DocConversionConfigError(
                    'DOC_FLOW_CATALOG_INVALID',
                    '%s rules[%d] 必须是对象' % (file_path, index))
            normalized = normalize_rule_declaration(item)
            rule_id = str(normalized.get('rule_id') or '')
            if rule_id in seen_ids:
                raise DocConversionConfigError(
                    'DOC_FLOW_CATALOG_DUPLICATE_RULE',
                    '规则声明重复 rule_id=%r（%s）' % (rule_id, file_path),
                    rule_id=rule_id)
            seen_ids.add(rule_id)
            parsed.append((file_path, normalized))

    rules: List[Dict[str, Any]] = []
    for file_path, normalized in parsed:
        rule_id = str(normalized.get('rule_id') or '')
        errors = validate_rule_definition(normalized, check_schema=True)
        if errors:
            first = errors[0]
            raise DocConversionConfigError(
                first['code'], '%s: %s' % (file_path, first['message']),
                rule_id=rule_id, field=first.get('field'))
        rules.append(normalized)
    return rules
