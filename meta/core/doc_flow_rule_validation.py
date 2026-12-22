# -*- coding: utf-8 -*-
"""DocFlow 规则高级校验（L25 S2）。

补齐``doc_conversion_contract.validate_rule_definition`` 未覆盖的静态/元数据检查：
  · pool 是否在 BO/doc_flow 注册表登记；
  · target_line_bo / head_fk_field / display_fields 元数据存在性；
  · lookup_ref 码表编码在平台库存在（提供 data_source 时）；
  · 源→目标字段类型兼容（文本/数值/日期/布尔/JSON/附件矩阵，禁止静默强转）；
  · 旧 `merge_key/merge_strategy` 非默认声明拒绝（S7 才有聚合语义）；
  · 相同生效规则重复检测（提供 data_source 时）。

返回错误结构统一：``{rule_id, field, code, message, severity, fix_hint}``。
不依赖 contract 内部函数（避免循环导入）；只读 schema/BO 元数据与可选平台库。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from meta.core.doc_conversion_contract import _coerce_json_value

_TYPE_FAMILIES = {
    'integer': 'number', 'int': 'number', 'number': 'number',
    'decimal': 'number', 'float': 'number', 'double': 'number', 'money': 'number',
    'text': 'text', 'string': 'text', 'char': 'text', 'varchar': 'text',
    'date': 'date', 'datetime': 'datetime', 'timestamp': 'datetime',
    'boolean': 'boolean', 'bool': 'boolean',
    'json': 'json', 'object': 'json', 'array': 'json',
    'attachment': 'attachment', 'file': 'attachment',
}

#: 直接字段映射允许的类型族方向（参照 id 归 number；文本转换需显式 transform）
TYPE_COMPATIBILITY: Dict[str, Tuple[str, ...]] = {
    'number': ('number', 'text'),
    'text': ('text',),
    'date': ('date', 'datetime', 'text'),
    'datetime': ('datetime', 'text'),
    'boolean': ('boolean', 'text'),
    'json': ('json', 'text'),
    'attachment': ('attachment',),
}


def _issue(rule: Dict[str, Any], field: str, code: str, message: str,
           *, fix_hint: str = '', severity: str = 'error') -> Dict[str, Any]:
    return {
        'rule_id': str(rule.get('rule_id') or ''),
        'field': field,
        'path': field,
        'code': code,
        'message': message,
        'severity': severity,
        'fix_hint': fix_hint or '请修正规则声明后重试',
    }


def _schema_field_meta(bo_id: str) -> Optional[Dict[str, Dict[str, Any]]]:
    if not bo_id:
        return None
    try:
        from meta.core.schema_metadata import schema_field_map
        return schema_field_map(bo_id)
    except Exception:  # noqa: BLE001 - BO 未声明由基础校验报错
        return None


def _field_type_index(fields: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, str]:
    if not fields:
        return {}
    out: Dict[str, str] = {}
    for field_id, raw in fields.items():
        raw_type = str((raw or {}).get('type') or '').strip().lower()
        family = _TYPE_FAMILIES.get(raw_type, '')
        if not family:
            continue
        out[str(field_id)] = family
        db_col = (raw or {}).get('db_column')
        if db_col:
            out[str(db_col)] = family
    return out


def _lookup_code_exists(data_source: Any, code: str,
                        tenant_id: int = 0) -> Optional[bool]:
    """码表编码是否存在（平台或租户）；表缺失/桩数据源返回 None（不阻断）。"""
    if data_source is None:
        return None
    try:
        rows = data_source.execute(
            "SELECT 1 FROM doc_flow_lookup WHERE lookup_code = ? "
            "AND tenant_id IN (0, ?) LIMIT 1",
            (str(code), int(tenant_id)),
        ).fetchall()
        return bool(rows)
    except Exception:  # noqa: BLE001 - 表缺失/测试桩
        return None


def _check_pool(rule: Dict[str, Any]) -> List[Dict[str, Any]]:
    source_bo = str(rule.get('source_bo') or '').strip()
    pool = str(rule.get('pool') or 'default').strip() or 'default'
    if not source_bo:
        return []
    try:
        from meta.core.doc_flow_registry import all_pools, get_pools
        known_pools = all_pools()
        registered = get_pools(source_bo) or ()
    except Exception:  # noqa: BLE001 - 元数据缺失不阻断基础校验
        return []
    if known_pools and pool not in known_pools:
        return [_issue(
            rule, 'pool', 'DOC_FLOW_POOL_UNKNOWN',
            'pool=%r 未在 doc_flow 池注册表登记（source_bo=%s）' % (pool, source_bo),
            fix_hint='在 BO YAML doc_flow.pools 或 doc_flow_schema 登记池常量')]
    if registered and pool not in registered:
        return [_issue(
            rule, 'pool', 'DOC_FLOW_POOL_NOT_DECLARED',
            'pool=%r 未登记到 source_bo=%s 的可用池 %r' % (pool, source_bo, tuple(registered)),
            fix_hint='改用该 source_bo 已声明的池，或先在 BO YAML 声明 doc_flow.pools')]
    return []


def _check_bo_references(rule: Dict[str, Any],
                         source_fields: Optional[Dict[str, Dict[str, Any]]],
                         target_fields: Optional[Dict[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    target_bo = str(rule.get('target_bo') or '').strip()
    target_line_bo = str(rule.get('target_line_bo') or '').strip()
    head_fk_field = str(rule.get('head_fk_field') or '').strip()
    display_fields = _coerce_json_value(rule.get('display_fields') or [], list)
    if not isinstance(display_fields, (list, tuple)):
        display_fields = []

    source_names = set()
    for field_id, raw in (source_fields or {}).items():
        source_names.add(str(field_id))
        if (raw or {}).get('db_column'):
            source_names.add(str(raw['db_column']))
    for field_name in display_fields:
        if source_names and str(field_name) not in source_names:
            issues.append(_issue(
                rule, 'display_fields', 'DOC_FLOW_DISPLAY_FIELD_MISSING',
                'display_fields=%r 不在源对象 %s 字段中' % (field_name, rule.get('source_bo')),
                fix_hint='改用源 BO 已声明字段或从 display_fields 移除'))

    line_fields = target_fields
    if target_line_bo:
        line_fields = _schema_field_meta(target_line_bo)
        if line_fields is None:
            issues.append(_issue(
                rule, 'target_line_bo', 'DOC_FLOW_TARGET_LINE_BO_UNKNOWN',
                'target_line_bo=%r 未在 meta/schemas 声明' % target_line_bo,
                fix_hint='在对应 BO YAML 声明 target_line_bo，或留空使用单表模式'))
    if head_fk_field and line_fields is not None:
        line_names = set()
        for field_id, raw in line_fields.items():
            line_names.add(str(field_id))
            if (raw or {}).get('db_column'):
                line_names.add(str(raw['db_column']))
        if head_fk_field not in line_names:
            scope = target_line_bo or target_bo
            issues.append(_issue(
                rule, 'head_fk_field', 'DOC_FLOW_HEAD_FK_FIELD_MISSING',
                'head_fk_field=%r 不在目标 BO %s 字段中' % (head_fk_field, scope),
                fix_hint='核对头行模式外键字段或留空'))
    return issues


def _check_type_compatibility(
    rule: Dict[str, Any],
    source_type_index: Dict[str, str],
    target_type_index: Dict[str, str],
) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if not source_type_index or not target_type_index:
        return issues

    def check_pair(src: str, dst: str, field: str) -> None:
        src_type = source_type_index.get(str(src))
        dst_type = target_type_index.get(str(dst))
        if not src_type or not dst_type:
            return
        allowed = TYPE_COMPATIBILITY.get(src_type)
        if allowed is not None and dst_type not in allowed:
            issues.append(_issue(
                rule, field, 'DOC_FLOW_FIELD_TYPE_INCOMPATIBLE',
                '%s 类型不兼容: 源字段 %r(%s) → 目标字段 %r(%s)'
                % (field, src, src_type, dst, dst_type),
                fix_hint='使用 transform/lookup_ref 显式转换并声明，或移除该直接映射'))

    copied_fields = _coerce_json_value(rule.get('copied_fields') or [], list)
    if isinstance(copied_fields, (list, tuple)):
        for field_name in copied_fields:
            check_pair(str(field_name), str(field_name), 'copied_fields')
    field_map = _coerce_json_value(rule.get('field_map') or {}, dict)
    if isinstance(field_map, dict):
        for src, dst in field_map.items():
            check_pair(str(src), str(dst), 'field_map')
    return issues


def _check_lookup_refs(rule: Dict[str, Any], data_source: Any,
                       tenant_id: int = 0) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    if data_source is None:
        return issues
    lookup_ref = _coerce_json_value(rule.get('lookup_ref') or {}, dict)
    if not isinstance(lookup_ref, dict):
        return issues
    for target_field, lookup_code in lookup_ref.items():
        code = str(lookup_code or '').strip()
        if not code:
            continue
        exists = _lookup_code_exists(data_source, code, tenant_id=tenant_id)
        if exists is False:
            issues.append(_issue(
                rule, 'lookup_ref', 'DOC_FLOW_LOOKUP_CODE_MISSING',
                'lookup_ref[%r] 码表 %r 在 doc_flow_lookup 不存在' % (target_field, code),
                fix_hint='先在 doc_flow_lookup 配置该码表，或改用已存在码表编码'))
    return issues


def _check_legacy_merge_fields(rule: Dict[str, Any]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    merge_key = _coerce_json_value(rule.get('merge_key') or [], list)
    if isinstance(merge_key, (list, tuple)) and len(merge_key) > 0:
        issues.append(_issue(
            rule, 'merge_key', 'DOC_FLOW_MERGE_LEGACY_UNSUPPORTED',
            'merge_key 已弃用（运行期不消费，仅保留旧默认空值兼容）',
            fix_hint='删除 merge_key，改用 split_key 分组 + aggregation 声明字段聚合'))
    merge_strategy = str(rule.get('merge_strategy') or 'sum').strip().lower()
    if merge_strategy not in ('sum',):
        issues.append(_issue(
            rule, 'merge_strategy', 'DOC_FLOW_MERGE_LEGACY_UNSUPPORTED',
            'merge_strategy=%r 已弃用（运行期不消费，非默认值不允许发布）'
            % merge_strategy,
            fix_hint='使用默认 sum（兼容读取）并改用 aggregation 声明 sum/avg/count/min/max/join'))
    return issues


def _meta_names(fields: Optional[Dict[str, Any]]) -> set:
    names = set()
    for fid, raw in (fields or {}).items():
        names.add(str(fid))
        if isinstance(raw, dict) and raw.get('db_column'):
            names.add(str(raw['db_column']))
    return names


_SELECTION_EXPR_KEYWORDS = {
    'source', 'head', 'target', 'row', 'now', 'user', 'true', 'false',
    'none', 'null', 'and', 'or', 'not', 'in', 'is', 'if', 'else', 'for',
    'like', 'startswith', 'endswith', 'len', 'str', 'int', 'float', 'abs',
    'round', 'min', 'max', 'sum', 'math',
}


def _check_selection_expr(rule: Dict[str, Any], field: str, expr: Any,
                          source_fields: Optional[Dict[str, Any]]
                          ) -> List[Dict[str, Any]]:
    import re
    issues: List[Dict[str, Any]] = []
    if expr in (None, ''):
        return issues
    if not isinstance(expr, str):
        return [_issue(rule, field, 'DOC_FLOW_EXPRESSION_INVALID',
                       '%s 必须为字符串表达式' % field)]
    try:
        from meta.core.safe_expr_evaluator import validate_expression
        invalid = validate_expression(expr)
    except Exception as exc:  # noqa: BLE001
        invalid = str(exc)
    if invalid:
        return [_issue(rule, field, 'DOC_FLOW_EXPRESSION_INVALID',
                       '%s 表达式非法: %s' % (field, invalid),
                       fix_hint='改用安全表达式语法（字段/常量/比较/逻辑）')]
    cleaned = re.sub(r"'[^']*'|\"[^\"]*\"", " ", expr)
    source_names = _meta_names(source_fields)
    unknown = []
    previous = ''
    for match in re.finditer(r'[A-Za-z_]\w*', cleaned):
        token = match.group(0)
        start = match.start()
        after = cleaned[match.end():].lstrip()
        before = cleaned[:start].rstrip()
        if after.startswith('('):
            previous = token
            continue
        if before.endswith('.'):
            root = previous
            if root in ('source', 'head') and source_names \
                    and token not in source_names and token not in unknown:
                unknown.append(token)
            previous = token
            continue
        previous = token
        if token in _SELECTION_EXPR_KEYWORDS:
            continue
        if source_names and token not in source_names and token not in unknown:
            unknown.append(token)
    if unknown:
        issues.append(_issue(
            rule, field, 'DOC_FLOW_EXPRESSION_FIELD_UNKNOWN',
            '%s 引用了源 BO 未声明字段: %r' % (field, unknown),
            fix_hint='改用源 BO 已声明字段或 remove 该过滤表达式'))
    return issues


def _check_strategy_fields(rule: Dict[str, Any],
                           source_fields: Optional[Dict[str, Any]],
                           target_fields: Optional[Dict[str, Any]],
                           line_fields: Optional[Dict[str, Any]]
                           ) -> List[Dict[str, Any]]:
    """[S7-02/03/04] 文档类型映射/选单过滤/排序/聚合/表单策略静态校验。"""
    issues: List[Dict[str, Any]] = []
    source_names = _meta_names(source_fields)
    target_names = _meta_names(target_fields)
    line_names = _meta_names(line_fields) if line_fields is not None else target_names

    # 1) 文档/行类型映射：声明值必须为字符串类型编码
    #    兼容旧规则：BO 未声明物理类型字段时保留 type_definitions 语义，不阻断发布；
    #    运行期仅在 BO 存在类型字段时执行过滤/目标默认，缺字段不静默改写值。
    for key in ('source_doc_type', 'source_line_type',
                'target_doc_type', 'target_line_type'):
        value = rule.get(key)
        if value in (None, ''):
            continue
        if not isinstance(value, str):
            issues.append(_issue(rule, key, 'DOC_FLOW_TYPE_INVALID',
                                 '%s 必须为字符串类型编码' % key))

    # 2) selection_conditions（select/append 表达式）
    selection = _coerce_json_value(rule.get('selection_conditions') or {}, dict)
    if not isinstance(selection, dict):
        selection = {}
    for mode in selection:
        if mode not in ('select', 'append'):
            issues.append(_issue(
                rule, 'selection_conditions', 'DOC_FLOW_SELECTION_INVALID',
                'selection_conditions 仅支持 select/append，实际: %r' % mode,
                fix_hint='移除未知键或改用 select/append'))
    for mode in ('select', 'append'):
        if mode in selection:
            issues.extend(_check_selection_expr(
                rule, 'selection_conditions.%s' % mode,
                selection.get(mode), source_fields))

    # 3) sort_by
    sort_by = _coerce_json_value(rule.get('sort_by') or [], list)
    if not isinstance(sort_by, (list, tuple)):
        sort_by = []
    for index, spec in enumerate(sort_by):
        path = 'sort_by[%d]' % index
        if not isinstance(spec, dict):
            issues.append(_issue(rule, path, 'DOC_FLOW_SORT_INVALID',
                                 'sort_by 项必须为 {field, direction} 对象'))
            continue
        field_name = str(spec.get('field') or '').strip()
        direction = str(spec.get('direction') or 'asc').strip().lower()
        if not field_name or (source_names and field_name not in source_names):
            issues.append(_issue(
                rule, path + '.field', 'DOC_FLOW_SORT_FIELD_MISSING',
                'sort_by 字段 %r 不在源 BO 元数据' % field_name,
                fix_hint='改用源 BO 已声明字段'))
        if direction not in ('asc', 'desc'):
            issues.append(_issue(
                rule, path + '.direction', 'DOC_FLOW_SORT_INVALID',
                'sort_by direction=%r 非法（仅 asc/desc）' % direction))

    # 4) aggregation
    aggregation = _coerce_json_value(rule.get('aggregation') or {}, dict)
    if not isinstance(aggregation, dict):
        aggregation = {}
    if aggregation:
        split_key = _coerce_json_value(rule.get('split_key') or [], list)
        if not isinstance(split_key, (list, tuple)) or not split_key:
            issues.append(_issue(
                rule, 'aggregation', 'DOC_FLOW_AGGREGATION_NEEDS_SPLIT_KEY',
                '声明 aggregation 必须同时声明 split_key 分组键',
                fix_hint='先声明 split_key，再按分组键配置 aggregation'))
        source_types = _field_type_index(source_fields)
        target_types = _field_type_index(
            line_fields if line_fields is not None else target_fields)
        for target_fid, spec in aggregation.items():
            path = 'aggregation.%s' % target_fid
            if not isinstance(spec, dict):
                issues.append(_issue(rule, path, 'DOC_FLOW_AGGREGATION_INVALID',
                                     '聚合项必须为对象 {op, source_field, separator}'))
                continue
            op = str(spec.get('op') or '').strip().lower()
            if op not in ('sum', 'avg', 'count', 'min', 'max', 'join'):
                issues.append(_issue(
                    rule, path + '.op', 'DOC_FLOW_AGGREGATION_INVALID',
                    '聚合 op=%r 非法（仅 sum/avg/count/min/max/join）' % op,
                    fix_hint='改用受支持的聚合 op'))
                continue
            if line_names and target_fid not in line_names:
                issues.append(_issue(
                    rule, path, 'DOC_FLOW_AGGREGATION_TARGET_MISSING',
                    '聚合目标字段 %r 不在目标 BO 元数据' % target_fid,
                    fix_hint='改用目标 BO 已声明字段'))
            source_field = str(spec.get('source_field') or '').strip()
            if op != 'count' and not source_field:
                issues.append(_issue(
                    rule, path + '.source_field', 'DOC_FLOW_AGGREGATION_INVALID',
                    '聚合 op=%s 必须声明 source_field' % op))
            if source_field and source_names and source_field not in source_names:
                issues.append(_issue(
                    rule, path + '.source_field', 'DOC_FLOW_AGGREGATION_SOURCE_MISSING',
                    '聚合源字段 %r 不在源 BO 元数据' % source_field,
                    fix_hint='改用源 BO 已声明字段'))
            if op == 'join' and not str(spec.get('separator') or ''):
                issues.append(_issue(
                    rule, path + '.separator', 'DOC_FLOW_AGGREGATION_INVALID',
                    'join 聚合必须声明 separator',
                    fix_hint='补充 separator（如 ","）'))
            src_family = source_types.get(source_field) if source_field else None
            dst_family = target_types.get(str(target_fid))
            if op in ('sum', 'avg') and src_family and src_family != 'number':
                issues.append(_issue(
                    rule, path + '.source_field', 'DOC_FLOW_FIELD_TYPE_INCOMPATIBLE',
                    '聚合 %s 需要数值源字段，实际 %r(%s)' % (op, source_field, src_family)))
            if op in ('sum', 'avg') and dst_family and dst_family != 'number':
                issues.append(_issue(
                    rule, path, 'DOC_FLOW_FIELD_TYPE_INCOMPATIBLE',
                    '聚合 %s 需要数值目标字段，实际 %r(%s)' % (op, target_fid, dst_family)))
            if op == 'join' and dst_family and dst_family != 'text':
                issues.append(_issue(
                    rule, path, 'DOC_FLOW_FIELD_TYPE_INCOMPATIBLE',
                    'join 目标字段必须为文本，实际 %r(%s)' % (target_fid, dst_family)))
    return issues


def _normalize_sig_value(value: Any) -> Any:
    value = _coerce_json_value(value, dict) if isinstance(value, str) else value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed
        except Exception:  # noqa: BLE001
            pass
    return value


def _rule_signature(rule: Dict[str, Any]) -> Tuple[Any, ...]:
    keys = (
        'source_bo', 'target_bo', 'pool', 'direction', 'condition',
        'field_map', 'copied_fields', 'transform', 'lookup_ref',
        'split_key', 'merge_key', 'merge_strategy',
        'target_line_bo', 'head_fk_field', 'display_fields',
        'edge_kind', 'reversal_anchor', 'idem_key_fields',
        'origin_ref_fields', 'return_base_field',
    )
    return tuple(
        json.dumps(_normalize_sig_value(rule.get(key)), ensure_ascii=False,
                   sort_keys=True, default=str)
        for key in keys
    )


def _check_duplicate_rule(rule: Dict[str, Any], data_source: Any,
                          tenant_id: int) -> List[Dict[str, Any]]:
    if data_source is None:
        return []
    rule_id = str(rule.get('rule_id') or '')
    try:
        rows = data_source.execute(
            "SELECT rule_id, source_bo, target_bo, pool, direction, condition, "
            "field_map, copied_fields, transform, lookup_ref, split_key, merge_key, "
            "merge_strategy, target_line_bo, head_fk_field, display_fields, "
            "edge_kind, reversal_anchor, idem_key_fields, origin_ref_fields, "
            "return_base_field "
            "FROM doc_flow_rule WHERE status = 'active' AND rule_id != ? "
            "AND tenant_id IN (0, ?)",
            (rule_id, int(tenant_id)),
        ).fetchall()
    except Exception:  # noqa: BLE001 - 表缺失/桩数据源（旧库缺列）
        return []
    columns = (
        'rule_id', 'source_bo', 'target_bo', 'pool', 'direction', 'condition',
        'field_map', 'copied_fields', 'transform', 'lookup_ref', 'split_key',
        'merge_key', 'merge_strategy', 'target_line_bo', 'head_fk_field',
        'display_fields', 'edge_kind', 'reversal_anchor', 'idem_key_fields',
        'origin_ref_fields', 'return_base_field',
    )
    target_sig = _rule_signature(rule)
    for raw in rows:
        row = dict(zip(columns, raw))
        if _rule_signature(row) == target_sig:
            return [_issue(
                rule, 'rule_id', 'DOC_FLOW_RULE_DUPLICATE',
                '与已生效规则 %r 声明完全重复（source/target/pool/direction/映射相同）'
                % row.get('rule_id'),
                fix_hint='删除重复规则，或调整条件/池/映射使其可区分')]
    return []


# ─────────────────────────────────────────────────────────────────────────────
# [L25 S9-2a] 逆向/红字/退货声明校验（V-RR-01..09）
# ─────────────────────────────────────────────────────────────────────────────

_S9_FIELDS = (
    'edge_kind', 'reversal_anchor', 'idem_key_fields',
    'origin_ref_fields', 'return_base_field',
)
_ORIGIN_REF_KEYS = ('doc_type', 'doc_id', 'line_id')
_REVERSAL_REQUIRED_KEYS = ('to_state', 'from_states')


def _schema_document(bo_id: str) -> Optional[Dict[str, Any]]:
    if not bo_id:
        return None
    try:
        from meta.core.schema_metadata import load_schema_document
        return load_schema_document(bo_id)
    except Exception:  # noqa: BLE001 - BO 未声明
        return None


def _check_reversal_target_metadata(rule: Dict[str, Any], edge_kind: str,
                                    target_bo: str,
                                    target_fields: Optional[Dict[str, Dict[str, Any]]],
                                    data_source: Any,
                                    tenant_id: int) -> List[Dict[str, Any]]:
    """V-RR-02/04：消费目标 BO doc_effect.reversal/type_definitions 元数据。"""
    issues: List[Dict[str, Any]] = []
    doc = _schema_document(target_bo)
    if doc is None:
        return [_issue(
            rule, 'target_bo', 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED',
            '目标 BO %s 未声明，无法解析 doc_effect.reversal 元数据' % target_bo,
            fix_hint='校验 target_bo 存在且已在 BO YAML 声明 doc_effect.reversal')]
    effect = doc.get('doc_effect')
    effect = effect if isinstance(effect, dict) else {}
    reversal = effect.get('reversal')
    if not isinstance(reversal, dict) or not reversal:
        return [_issue(
            rule, 'edge_kind', 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED',
            '目标 BO %s 的 doc_effect.reversal 未声明或为 false，不支持 %s 规则'
            % (target_bo, edge_kind),
            fix_hint='在目标 BO YAML 声明 doc_effect.reversal（to_state/from_states/faces 或 create_document）')]
    missing = [key for key in _REVERSAL_REQUIRED_KEYS
               if not reversal.get(key)]
    if missing:
        issues.append(_issue(
            rule, 'edge_kind', 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED',
            '目标 BO %s 的 doc_effect.reversal 缺少声明: %s'
            % (target_bo, ','.join(missing)),
            fix_hint='在目标 BO YAML 补齐 doc_effect.reversal.to_state/from_states'))
    faces = effect.get('faces') or []
    primitives = [
        str(face.get('primitive')) for face in faces
        if isinstance(face, dict) and face.get('primitive')
    ]
    if isinstance(effect.get('primitives'), (list, tuple)):
        primitives.extend(str(item) for item in effect['primitives'] if item)
    create_doc = reversal.get('create_document')
    ref_field = str(reversal.get('ref_field') or effect.get('ref_field')
                    or '').strip()
    if ref_field and target_fields is not None \
            and ref_field not in _meta_names(target_fields):
        issues.append(_issue(
            rule, 'edge_kind', 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED',
            'doc_effect.reversal.ref_field=%r 不在目标 BO %s 元数据'
            % (ref_field, target_bo),
            fix_hint='修正目标 BO 的 ref_field 或改用目标 BO 已声明字段'))
    if edge_kind == 'counter' and not primitives and not create_doc:
        issues.append(_issue(
            rule, 'edge_kind', 'DOC_FLOW_REVERSAL_TARGET_UNSUPPORTED',
            '目标 BO %s 未声明可执行 faces/primitives 或 create_document，无法支持 counter'
            % target_bo,
            fix_hint='在目标 BO doc_effect 声明 faces 原语或 reversal.create_document'))
    if edge_kind == 'red_ink':
        has_red_type = False
        if data_source is not None:
            try:
                rows = data_source.execute(
                    "SELECT 1 FROM type_definitions WHERE scope_bo = ? "
                    "AND status = 'active' AND reversal_type_id IS NOT NULL "
                    "AND tenant_id IN (0, ?) LIMIT 1",
                    (target_bo, int(tenant_id)),
                ).fetchall()
                has_red_type = bool(rows)
            except Exception:  # noqa: BLE001 - 表缺失/桩数据源
                has_red_type = False
        if not (create_doc or ref_field or has_red_type):
            issues.append(_issue(
                rule, 'edge_kind', 'DOC_FLOW_RED_DOC_REQUIRED',
                '目标 BO %s 缺少红字/贷项语义（doc_effect.reversal.create_document / '
                'ref_field / type_definitions.reversal_type_id）' % target_bo,
                fix_hint='为目标 BO 声明 doc_effect.reversal.create_document 或 type_definitions.reversal_type_id'))
    return issues


def _check_conflicting_rule(rule: Dict[str, Any], edge_kind: str,
                            data_source: Any, tenant_id: int
                            ) -> List[Dict[str, Any]]:
    """V-RR-06：同 source/target/pool 不得同时存在冲突语义的 normal 与 red_ink/counter。"""
    if data_source is None or not edge_kind:
        return []
    conflict_class = 'normal' if edge_kind == 'normal' else 'reverse'
    try:
        rows = data_source.execute(
            "SELECT rule_id, COALESCE(edge_kind,'normal') FROM doc_flow_rule "
            "WHERE status = 'active' AND rule_id != ? AND tenant_id IN (0, ?) "
            "AND source_bo = ? AND target_bo = ? AND COALESCE(pool,'default') = ?",
            (str(rule.get('rule_id') or ''),
             int(tenant_id),
             str(rule.get('source_bo') or ''),
             str(rule.get('target_bo') or ''),
             str(rule.get('pool') or 'default')),
        ).fetchall()
    except Exception:  # noqa: BLE001 - 表缺失/旧库缺列
        return []
    for row in rows:
        other_id = str(row[0] or '')
        other_kind = str(row[1] or 'normal')
        other_class = 'normal' if other_kind == 'normal' else 'reverse'
        if other_class != conflict_class:
            return [_issue(
                rule, 'edge_kind', 'DOC_FLOW_RULE_CONFLICT',
                '规则 %r(%s) 与已生效规则 %r(%s) 在相同 source/target/pool 语义冲突'
                % (rule.get('rule_id'), edge_kind, other_id, other_kind),
                fix_hint='改用不同 pool 或登记显式组合例外后再发布')]
    return []


def _check_s9_rule_fields(rule: Dict[str, Any], *,
                          source_fields: Optional[Dict[str, Dict[str, Any]]],
                          target_fields: Optional[Dict[str, Dict[str, Any]]],
                          data_source: Any,
                          tenant_id: int,
                          check_schema: bool) -> List[Dict[str, Any]]:
    """S9-2a：edge_kind/reversal_anchor/idem_key_fields/origin_ref_fields/
    return_base_field（V-RR-01..09）。"""
    issues: List[Dict[str, Any]] = []
    edge_kind = str(rule.get('edge_kind') or 'normal').strip().lower() or 'normal'
    anchor = str(rule.get('reversal_anchor') or 'auto').strip().lower() or 'auto'
    if edge_kind not in ('normal', 'red_ink', 'counter'):
        issues.append(_issue(
            rule, 'edge_kind', 'DOC_FLOW_RULE_INVALID',
            'edge_kind=%r 非法（仅 normal/red_ink/counter）' % rule.get('edge_kind'),
            fix_hint='改用 normal/red_ink/counter（方向仍由 direction push/pull 表达）'))
        edge_kind = 'normal'
    if anchor not in ('explicit', 'auto'):
        issues.append(_issue(
            rule, 'reversal_anchor', 'DOC_FLOW_RULE_INVALID',
            'reversal_anchor=%r 非法（仅 explicit/auto）' % rule.get('reversal_anchor'),
            fix_hint='改用 explicit（payload 提供原边）或 auto（同源行+池唯一匹配）'))
        anchor = 'auto'

    # V-RR-09 元数据闭环门禁：字段必须被登记为已消费且 schema 声明存在
    try:
        from meta.core.doc_flow_rule_fields import classify_field
        from meta.core.schema_metadata import schema_field_names
        schema_names = set(schema_field_names('doc_flow_rule'))
    except Exception:  # noqa: BLE001
        classify_field = None
        schema_names = set(_S9_FIELDS)
    for field_name in _S9_FIELDS:
        if field_name not in schema_names:
            issues.append(_issue(
                rule, field_name, 'DOC_FLOW_RULE_META_INCOMPLETE',
                '规则字段 %s 未在 doc_flow_rule.yaml 声明' % field_name,
                fix_hint='补齐 schema/存储/校验/消费者/UI 元数据闭环后再发布'))
        elif classify_field is not None \
                and classify_field(field_name).get('status') != 'consumed':
            issues.append(_issue(
                rule, field_name, 'DOC_FLOW_RULE_META_INCOMPLETE',
                '规则字段 %s 未登记运行期消费者（V-RR-09）' % field_name,
                fix_hint='在 doc_flow_rule_fields.FIELD_CONSUMERS 登记消费者'))

    # V-RR-08 单一事实结构化身份静态闭环
    try:
        from meta.core.doc_flow_schema import _build_edge_meta
        edge_cols = {str(f.db_column or f.id) for f in _build_edge_meta().fields}
    except Exception:  # noqa: BLE001
        edge_cols = set()
    if not {'edge_kind', 'reverses_edge_id', 'biz_ref_type',
            'biz_ref_id'}.issubset(edge_cols):
        issues.append(_issue(
            rule, 'edge_kind', 'DOC_FLOW_SINGLE_FACT_IDENTITY_UNSUPPORTED',
            '边表缺少结构化身份列（edge_kind/reverses_edge_id/biz_ref_*）',
            fix_hint='先执行 A2 迁移（v677）补齐边表结构化身份列'))

    origin_ref = _coerce_json_value(rule.get('origin_ref_fields') or {}, dict)
    if not isinstance(origin_ref, dict):
        origin_ref = {}
    return_base = str(rule.get('return_base_field') or '').strip()
    idem_fields = _coerce_json_value(rule.get('idem_key_fields') or [], list)
    if not isinstance(idem_fields, (list, tuple)):
        idem_fields = []

    # V-RR-01 normal 不得带逆向锚/逆向目标声明
    if edge_kind == 'normal':
        if anchor != 'auto':
            issues.append(_issue(
                rule, 'reversal_anchor', 'DOC_FLOW_RULE_INVALID',
                'edge_kind=normal 不允许声明 reversal_anchor=%r' % anchor,
                fix_hint='normal 规则保持 reversal_anchor=auto'))
    else:
        # V-RR-02/04 目标 BO doc_effect.reversal / type_definitions 元数据
        if check_schema:
            issues.extend(_check_reversal_target_metadata(
                rule, edge_kind, str(rule.get('target_bo') or ''),
                target_fields, data_source, tenant_id))
        if origin_ref or return_base:
            issues.append(_issue(
                rule, 'edge_kind', 'DOC_FLOW_RULE_INVALID',
                'edge_kind=%s 不允许声明 origin_ref_fields/return_base_field' % edge_kind,
                fix_hint='退货正向来源守卫仅适用于 edge_kind=normal 规则'))

    # V-RR-05 锚定：idem_key_fields 必须存在于源/目标 BO 元数据
    source_names = _meta_names(source_fields)
    target_names = _meta_names(target_fields)
    valid_names = source_names | target_names
    for field_name in idem_fields:
        text = str(field_name or '').strip()
        if not text:
            issues.append(_issue(
                rule, 'idem_key_fields', 'DOC_FLOW_REVERSAL_ANCHOR_MISSING',
                'idem_key_fields 不允许空项',
                fix_hint='填写源/目标 BO 已声明的字段名'))
        elif check_schema and valid_names and text not in valid_names:
            issues.append(_issue(
                rule, 'idem_key_fields', 'DOC_FLOW_REVERSAL_ANCHOR_MISSING',
                'idem_key_fields=%r 不在源/目标 BO 元数据' % text,
                fix_hint='改用源/目标 BO 已声明的字段'))
    if edge_kind != 'normal' and not str(rule.get('source_bo') or '').strip():
        issues.append(_issue(
            rule, 'reversal_anchor', 'DOC_FLOW_REVERSAL_ANCHOR_MISSING',
            '逆向规则缺少 source_bo，无法定位原边', fix_hint='声明 source_bo/pool 或 payload 提供 original_edge_id'))

    # V-RR-03 退货正向来源引用/可退基准元数据
    if edge_kind == 'normal' and (origin_ref or return_base):
        if not isinstance(origin_ref, dict) or not origin_ref:
            issues.append(_issue(
                rule, 'origin_ref_fields', 'DOC_FLOW_RETURN_SOURCE_INVALID',
                'return_base_field 需与 origin_ref_fields 搭配声明',
                fix_hint='声明 origin_ref_fields={doc_type, doc_id, line_id} 字段映射'))
        else:
            unknown = sorted(set(origin_ref) - set(_ORIGIN_REF_KEYS))
            if unknown:
                issues.append(_issue(
                    rule, 'origin_ref_fields', 'DOC_FLOW_RETURN_SOURCE_INVALID',
                    'origin_ref_fields 仅支持 doc_type/doc_id/line_id，实际多出 %r' % unknown,
                    fix_hint='移除未知键或改用 doc_type/doc_id/line_id'))
            for key in ('doc_type', 'doc_id'):
                if not str(origin_ref.get(key) or '').strip():
                    issues.append(_issue(
                        rule, 'origin_ref_fields.%s' % key, 'DOC_FLOW_RETURN_SOURCE_INVALID',
                        'origin_ref_fields 缺少必填映射 %s' % key,
                        fix_hint='补齐原单引用字段映射'))
            for key, field_name in origin_ref.items():
                name = str(field_name or '').strip()
                if not name:
                    issues.append(_issue(
                        rule, 'origin_ref_fields.%s' % key, 'DOC_FLOW_RETURN_SOURCE_INVALID',
                        'origin_ref_fields.%s 字段名为空' % key))
                elif check_schema and source_names and name not in source_names:
                    issues.append(_issue(
                        rule, 'origin_ref_fields.%s' % key, 'DOC_FLOW_RETURN_SOURCE_INVALID',
                        'origin_ref_fields.%s=%r 不在源 BO %s 元数据'
                        % (key, name, rule.get('source_bo')),
                        fix_hint='改用源 BO 已声明字段（来源引用保存在退货源单据上）'))
        if not return_base:
            issues.append(_issue(
                rule, 'return_base_field', 'DOC_FLOW_RETURN_SOURCE_INVALID',
                '声明 origin_ref_fields 时必须声明 return_base_field',
                fix_hint='声明原单行可退基准数量字段名'))
        elif check_schema and valid_names and return_base not in valid_names:
            issues.append(_issue(
                rule, 'return_base_field', 'DOC_FLOW_RETURN_SOURCE_INVALID',
                'return_base_field=%r 不在源/目标 BO 元数据' % return_base,
                fix_hint='改用源/目标 BO 已声明的数量字段'))
        elif check_schema:
            family = _field_type_index(source_fields).get(return_base) \
                or _field_type_index(target_fields).get(return_base)
            if family and family != 'number':
                issues.append(_issue(
                    rule, 'return_base_field', 'DOC_FLOW_RETURN_SOURCE_INVALID',
                    'return_base_field=%r 必须为数量类型，实际 %s' % (return_base, family),
                    fix_hint='改用数量类型字段'))

    # V-RR-06 规则冲突
    if edge_kind in ('normal', 'red_ink', 'counter'):
        issues.extend(_check_conflicting_rule(rule, edge_kind, data_source, tenant_id))
    return issues


def validate_advanced_rule(
    rule: Dict[str, Any], *,
    data_source: Any = None,
    tenant_id: Optional[int] = None,
    check_schema: bool = True,
) -> List[Dict[str, Any]]:
    """返回高级校验错误列表（空 = 通过）。"""
    issues: List[Dict[str, Any]] = []
    issues.extend(_check_pool(rule))
    source_meta = _schema_field_meta(str(rule.get('source_bo') or '')) if check_schema else None
    target_meta = _schema_field_meta(str(rule.get('target_bo') or '')) if check_schema else None
    if check_schema:
        issues.extend(_check_bo_references(rule, source_meta, target_meta))
        issues.extend(_check_type_compatibility(
            rule, _field_type_index(source_meta), _field_type_index(target_meta)))
    try:
        eff_tenant = 0 if tenant_id is None else int(tenant_id)
    except (TypeError, ValueError):
        eff_tenant = 0
    issues.extend(_check_lookup_refs(rule, data_source, tenant_id=eff_tenant))
    issues.extend(_check_legacy_merge_fields(rule))
    line_meta = None
    if check_schema and rule.get('target_line_bo'):
        line_meta = _schema_field_meta(str(rule.get('target_line_bo') or ''))
    issues.extend(_check_strategy_fields(rule, source_meta, target_meta, line_meta))
    issues.extend(_check_s9_rule_fields(
        rule, source_fields=source_meta, target_fields=target_meta,
        data_source=data_source, tenant_id=eff_tenant, check_schema=check_schema))
    issues.extend(_check_duplicate_rule(rule, data_source, eff_tenant))
    return issues
