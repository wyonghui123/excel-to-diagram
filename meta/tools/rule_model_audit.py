# -*- coding: utf-8 -*-
"""规则模型审计工具（spec-rule-model-evolution §9.7 / FR-007 / M6）。

检查项（可单独 --checks 选择）:
  - fact_catalog      对象事实目录覆盖 + 算子白名单同源
  - capabilities      场景/载体解释与模拟能力登记闭合
  - explain_decision  RuleDecision 类型解释覆盖（统一信封）
  - overlap           hit_policy=unique 规则的疑似重叠审计（rule_overlap_check）
  - decision_runtime  命名决策定义图（缺 key / 停用 / 环）
  - frontend_operators 前端算子白名单未复制（仅保留元数据驱动的展示层）
  - metadata_consistency 单一事实/元数据 owner 一致性（§14 M8）
  - decision_variants  决策变体结构/目标可用性/active 冲突审计（§15.1 / M9a-2）
  - layered_delivery   分层交付边界守卫（AI-L1：层清单唯一 / 禁入目标 / 禁入字面量）
  - doc_ssot           分层交付文档 SSOT 防漂移守卫（AI-L10）
  - metadata_driven    元数据模型驱动守卫（AI-L11：目标字段来自 schema / 已知债务登记）
  - extension_governance 扩展治理守卫（AI-L5：禁止动态求值/脚本载荷与兼容矩阵登记）

用法:
  python -m meta.tools.rule_model_audit --json report.json --strict

退出码: 存在 error 返回 1；仅 warning 且 --strict 时返回 1。
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _finding(check: str, level: str, code: str, message: str,
             **extra: Any) -> Dict[str, Any]:
    item = {'check': check, 'level': level, 'code': code, 'message': message}
    item.update(extra)
    return item


def _load_registry() -> None:
    from meta.core.models import registry
    if registry.all():
        return
    from meta.core.yaml_loader import get_yaml_schema_dir, register_from_directory
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        register_from_directory(get_yaml_schema_dir())


def audit_fact_catalog() -> List[Dict[str, Any]]:
    from meta.core.models import registry
    from meta.core.rule_fact_catalog import (
        allowed_operators,
        object_facts,
        operators_payload,
    )

    findings: List[Dict[str, Any]] = []
    canonical = set(allowed_operators())
    if sorted(canonical) != sorted(set(operators_payload()['allowed_operators'])):
        findings.append(_finding(
            'fact_catalog', 'error', 'FACT_OPERATORS_DIVERGE',
            'operators payload 与 rule_predicate 算子白名单不一致'))
    objects = [obj for obj in registry.all()
               if str(getattr(obj, 'id', '') or '')]
    if not objects:
        findings.append(_finding(
            'fact_catalog', 'error', 'FACT_NO_OBJECTS', '模型注册表为空'))
        return findings
    from meta.core import rule_customization as rc
    from meta.core.rule_predicate import operators_for_field_type

    expected_context = [item['field_id'] for item in rc.context_fact_specs()]
    checked_context = False
    for obj in objects:
        object_id = str(getattr(obj, 'id', ''))
        catalog = object_facts(object_id) or {}
        facts = catalog.get('facts') or []
        if not facts:
            findings.append(_finding(
                'fact_catalog', 'warning', 'FACT_EMPTY_OBJECT',
                '对象没有可引用事实', object_type=object_id))
            continue
        for fact in facts:
            if fact['source'] == 'decision':
                continue
            extra = set(fact.get('allowed_operators') or []) - canonical
            if extra:
                findings.append(_finding(
                    'fact_catalog', 'error', 'FACT_OPERATOR_UNKNOWN',
                    '事实 %s 使用了未声明算子: %s' % (
                        fact.get('field_id'), sorted(extra)),
                    object_type=object_id))
        if not checked_context:
            checked_context = True
            context_items = [item for item in facts
                             if item.get('source') == 'context']
            actual_context = [item.get('field_id') for item in context_items]
            if actual_context != expected_context:
                findings.append(_finding(
                    'fact_catalog', 'error', 'FACT_CONTEXT_DIVERGE',
                    'fact catalog context 事实未由 context_fact_specs() 派生'))
            for item in context_items:
                expected_ops = list(operators_for_field_type(
                    item.get('data_type')))
                if list(item.get('allowed_operators') or []) != expected_ops:
                    findings.append(_finding(
                        'fact_catalog', 'error',
                        'FACT_CONTEXT_OPERATORS_DIVERGE',
                        'context 事实 %s 算子未由 field_type 派生'
                        % item.get('field_id')))
    return findings


def audit_capabilities() -> List[Dict[str, Any]]:
    from meta.core.rule_scenarios import (
        SCENARIOS,
        SOURCES,
        source_capabilities,
        validate_registry,
    )

    findings: List[Dict[str, Any]] = []
    try:
        validate_registry()
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'capabilities', 'error', 'SCENARIO_REGISTRY_INVALID', str(exc)))
        return findings
    capabilities = source_capabilities()
    if set(capabilities) != set(SOURCES):
        findings.append(_finding(
            'capabilities', 'error', 'CAPABILITY_SOURCE_MISSING',
            '来源能力矩阵与 SOURCES 不一致'))
    for spec in SCENARIOS:
        if spec.instrumented and not (spec.stage or spec.stage_map):
            findings.append(_finding(
                'capabilities', 'error', 'SCENARIO_STAGE_MISSING',
                '场景缺少 stage', scenario=spec.scenario))
        if not spec.explain_supported and not spec.explain_reason:
            findings.append(_finding(
                'capabilities', 'error', 'SCENARIO_REASON_MISSING',
                '场景缺少 explain unsupported 原因', scenario=spec.scenario))
        if not spec.simulate_supported and not spec.simulate_reason:
            findings.append(_finding(
                'capabilities', 'error', 'SCENARIO_REASON_MISSING',
                '场景缺少 simulate unsupported 原因', scenario=spec.scenario))
    for source, cap in capabilities.items():
        for dimension in ('explain', 'simulate'):
            status = cap.get(dimension + '_status')
            reason = cap.get(dimension + '_reason')
            if status not in ('supported', 'unsupported'):
                findings.append(_finding(
                    'capabilities', 'error', 'CAPABILITY_STATUS_INVALID',
                    '来源 %s 能力状态非法: %r' % (source, status)))
            elif status == 'unsupported' and not str(reason or '').strip():
                findings.append(_finding(
                    'capabilities', 'error', 'CAPABILITY_REASON_MISSING',
                    '来源 %s %s 缺少原因' % (source, dimension)))
    return findings


def audit_explain_decision() -> List[Dict[str, Any]]:
    from meta.core.rule_decisions import (
        ApprovalRequirement,
        AssignmentDecision,
        DECISION_TYPES,
        DefaultDecision,
        IntegrationRouteDecision,
        StateGuardDecision,
        ValidationDecision,
        ValidationFinding,
    )
    from meta.core.rule_explainer import explain_decision

    findings: List[Dict[str, Any]] = []
    samples = {
        'validation': ValidationDecision(
            (ValidationFinding('AUDIT', 'error', 'audit'),)),
        'approval': ApprovalRequirement(required=False),
        'assignment': AssignmentDecision(assignee='audit'),
        'default': DefaultDecision(field='audit', value=1),
        'state_guard': StateGuardDecision(
            allowed=True, from_state='a', to_state='b'),
        'integration_route': IntegrationRouteDecision(decision='route'),
    }
    expected_keys = {
        'ok', 'scenario', 'decision', 'rule_id', 'source', 'reason',
        'factors', 'elapsed_ms',
    }
    for decision_type in sorted(DECISION_TYPES):
        sample = samples.get(decision_type)
        if sample is None:
            findings.append(_finding(
                'explain_decision', 'error', 'DECISION_SAMPLE_MISSING',
                '缺少 %s 的 explain 样例' % decision_type))
            continue
        try:
            result = explain_decision(decision_type, sample)
        except Exception as exc:  # noqa: BLE001
            findings.append(_finding(
                'explain_decision', 'error', 'EXPLAIN_FAILED',
                '%s 解释失败: %s' % (decision_type, exc)))
            continue
        if set(result) != expected_keys:
            findings.append(_finding(
                'explain_decision', 'error', 'EXPLAIN_ENVELOPE_INVALID',
                '%s 信封字段不一致: %s' % (decision_type, sorted(result))))
    return findings


def collect_overlaps() -> List[Dict[str, Any]]:
    """收集 hit_policy=unique 规则的 exact/suspect/unknown 重叠（供 findings/artifacts）。"""
    from meta.core.models import registry
    from meta.core.rule_hit_policy import normalize_hit_policy
    from meta.core.rule_overlap_allowlist import bo_rule_pair_key
    from meta.core.rule_overlap_check import (
        LEVEL_EXACT,
        LEVEL_SUSPECT,
        LEVEL_UNKNOWN,
        find_overlaps,
    )

    overlaps: List[Dict[str, Any]] = []
    for meta_object in registry.all():
        object_id = str(getattr(meta_object, 'id', '') or '')
        unique_rules = [
            rule for rule in (getattr(meta_object, 'rules', None) or [])
            if normalize_hit_policy(getattr(rule, 'hit_policy', '')) == 'unique'
        ]
        if len(unique_rules) < 2:
            continue
        for report in find_overlaps(
                unique_rules,
                levels=(LEVEL_EXACT, LEVEL_SUSPECT, LEVEL_UNKNOWN)):
            overlaps.append({
                'rule_key': report['rule_key'],
                'table_code': '',
                'pair': [report['rule_key'], report['other_rule_key']],
                'pair_key': bo_rule_pair_key(
                    object_id, report['rule_key'],
                    report['other_rule_key']),
                'level': report['level'],
                'reason': report['reason'],
                'object_type': object_id,
            })
    return overlaps


def _audit_decision_table_overlaps() -> List[Dict[str, Any]]:
    """扫描 DB 中 unique 决策表的重叠 finding（无 DB/无表时安全跳过）。"""
    import re

    from meta.core.decision_table_compiler import validate_table
    from meta.core.rule_hit_policy import (
        RULE_OVERLAP,
        RULE_OVERLAP_ALLOWLIST_INVALID,
        RULE_OVERLAP_CONFLICT,
        RULE_OVERLAP_UNKNOWN,
        RULE_OVERLAP_WAIVED,
        RULE_OVERLAP_WAIVER_EXPIRED,
        normalize_hit_policy,
    )

    findings: List[Dict[str, Any]] = []
    known_codes = {
        RULE_OVERLAP, RULE_OVERLAP_CONFLICT, RULE_OVERLAP_UNKNOWN,
        RULE_OVERLAP_WAIVED, RULE_OVERLAP_WAIVER_EXPIRED,
        RULE_OVERLAP_ALLOWLIST_INVALID,
    }
    try:
        from meta.core.datasource import get_platform_data_source
        from meta.services.decision_table_service import DecisionTableService

        ds = get_platform_data_source()
        service = DecisionTableService(data_source=ds)
        rows = list(service.list_tables(status='active')) + list(
            service.list_tables(status='draft'))
        seen_codes = set()
        for row in rows:
            code = str(row.get('code') or '')
            status = str(row.get('status') or '')
            if not code or code in seen_codes:
                continue
            detail = service.get_table(code, status=status)
            if not detail:
                continue
            table = detail.get('table') or row
            if normalize_hit_policy(table.get('hit_policy')) != 'unique':
                continue
            seen_codes.add(code)
            report = validate_table(table, detail.get('entries') or [])
            for level, messages in (
                    ('error', report.get('errors') or []),
                    ('warning', report.get('warnings') or [])):
                for message in messages:
                    match = re.search(r'\[(RULE_OVERLAP\w*)\]', message)
                    if not match or match.group(1) not in known_codes:
                        continue
                    findings.append(_finding(
                        'overlap', level, match.group(1), message,
                        table_code=code, status=status))
    except Exception:  # noqa: BLE001
        return findings
    return findings


def audit_overlap() -> List[Dict[str, Any]]:
    from meta.core.rule_hit_policy import (
        RULE_OVERLAP,
        RULE_OVERLAP_CONFLICT,
        RULE_OVERLAP_UNKNOWN,
        RULE_OVERLAP_WAIVED,
        RULE_OVERLAP_WAIVER_EXPIRED,
        resolve_overlap_mode,
    )
    from meta.core.rule_overlap_allowlist import (
        OverlapAllowlistError,
        allowlist_verdict,
        load_overlap_allowlist,
    )
    from meta.core.rule_overlap_check import (
        LEVEL_EXACT,
        LEVEL_SUSPECT,
        LEVEL_UNKNOWN,
    )

    mode = resolve_overlap_mode(domain='declaration')
    findings: List[Dict[str, Any]] = []
    try:
        allowlist = load_overlap_allowlist()
    except OverlapAllowlistError as exc:
        findings.append(_finding(
            'overlap', 'error', 'RULE_OVERLAP_ALLOWLIST_INVALID',
            'overlap allowlist 非法: %s' % exc))
        allowlist = {}
    for item in collect_overlaps():
        level = item['level']
        pair_label = '%s 与 %s' % (item['rule_key'], item['pair'][1])
        if level == LEVEL_EXACT:
            findings.append(_finding(
                'overlap', 'error', RULE_OVERLAP,
                '%s: %s' % (pair_label, item['reason']),
                object_type=item['object_type'], level_detail=level))
            continue
        verdict = allowlist_verdict(
            item.get('pair_key', ''), level, allowlist)
        status = verdict.get('status')
        if status == 'waived':
            entry = verdict.get('entry') or {}
            findings.append(_finding(
                'overlap', 'warning', RULE_OVERLAP_WAIVED,
                '%s: %s（豁免至 %s，owner=%s）'
                % (pair_label, item['reason'], entry.get('expires_on'),
                   entry.get('owner')),
                object_type=item['object_type'], level_detail=level))
            continue
        if status == 'expired':
            entry = verdict.get('entry') or {}
            findings.append(_finding(
                'overlap', 'error', RULE_OVERLAP_WAIVER_EXPIRED,
                '%s: %s（豁免已过期 %s，owner=%s）'
                % (pair_label, item['reason'], entry.get('expires_on'),
                   entry.get('owner')),
                object_type=item['object_type'], level_detail=level))
            continue
        if level == LEVEL_SUSPECT:
            findings.append(_finding(
                'overlap', 'error', RULE_OVERLAP_CONFLICT,
                '%s: %s' % (pair_label, item['reason']),
                object_type=item['object_type'], level_detail=level))
        elif level == LEVEL_UNKNOWN:
            findings.append(_finding(
                'overlap', 'error' if mode == 'strict' else 'warning',
                RULE_OVERLAP_UNKNOWN,
                '%s: %s' % (pair_label, item['reason']),
                object_type=item['object_type'], level_detail=level))
    findings.extend(_audit_decision_table_overlaps())
    return findings


def audit_decision_runtime() -> List[Dict[str, Any]]:
    from meta.core.decision_runtime import (
        DecisionRuntimeError,
        default_meta_data_source,
        validate_definition_graph,
    )
    from meta.core.tenant_sql_guard import tenant_scoped_query

    findings: List[Dict[str, Any]] = []
    try:
        ds = default_meta_data_source()
        definitions = tenant_scoped_query(
            ds, 'SELECT * FROM decision_definitions ORDER BY key ASC, id DESC',
            ()) or []
        if not definitions:
            return findings
        deps = tenant_scoped_query(
            ds,
            'SELECT decision_id, depends_on_key, seq FROM decision_dependencies '
            'ORDER BY decision_id ASC, seq ASC, id ASC', ()) or []
        id_to_key = {}
        for row in definitions:
            if row.get('status') == 'active' or row.get('key') not in id_to_key:
                id_to_key[row.get('id')] = row.get('key')
        dep_rows = []
        for row in deps:
            owner = id_to_key.get(row.get('decision_id'))
            if owner:
                dep_rows.append({
                    'decision_key': owner,
                    'depends_on_key': row.get('depends_on_key'),
                    'seq': row.get('seq'),
                })
        validate_definition_graph(definitions, dep_rows)
    except DecisionRuntimeError as exc:
        findings.append(_finding(
            'decision_runtime', 'error', exc.code, exc.message))
    except Exception as exc:  # noqa: BLE001 - 未迁移 / 无 DB 时跳过
        findings.append(_finding(
            'decision_runtime', 'info', 'RUNTIME_AUDIT_SKIPPED', str(exc)))
    return findings


def audit_frontend_operators() -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    operators_ts = (
        _PROJECT_ROOT / 'src' / 'composables' / 'conditionRule' /
        'operators.ts')
    approval_js = (
        _PROJECT_ROOT / 'src' / 'views' / 'RuleCenter' /
        'approvalPolicyConditions.js')
    if not operators_ts.exists():
        findings.append(_finding(
            'frontend_operators', 'info', 'FRONTEND_NOT_FOUND',
            '未找到前端算子模块: %s' % operators_ts))
        return findings
    text = operators_ts.read_text(encoding='utf-8')
    if 'baseOperatorOptions' in text:
        findings.append(_finding(
            'frontend_operators', 'warning', 'FRONTEND_WHITELIST_COPY',
            'operators.ts 仍包含本地字段类型算子白名单 baseOperatorOptions'))
    if 'GENERATED_OPERATOR_CATALOG' not in text or \
            'setOperatorCatalog' not in text:
        findings.append(_finding(
            'frontend_operators', 'warning', 'FRONTEND_CATALOG_NOT_WIRED',
            'operators.ts 未接入后端生成的算子 catalog / 运行期刷新'))
    if approval_js.exists():
        approval_text = approval_js.read_text(encoding='utf-8')
        if 'OP_ALIASES = {' in approval_text:
            findings.append(_finding(
                'frontend_operators', 'warning', 'FRONTEND_ALIAS_DUPLICATE',
                'approvalPolicyConditions.js 仍在本地复制 OP_ALIASES 白名单'))
        if "conditionRule/operators" not in approval_text:
            findings.append(_finding(
                'frontend_operators', 'warning', 'FRONTEND_NOT_CONVERGED',
                'approvalPolicyConditions.js 未复用 conditionRule/operators'))
    return findings


def audit_metadata_consistency() -> List[Dict[str, Any]]:
    """单一事实/元数据 owner 一致性（spec-rule-model §14 / M8d）。"""
    findings: List[Dict[str, Any]] = []
    try:
        from meta.core import rule_predicate as rp
        from meta.core import rule_fact_catalog as rfc
        from meta.core.condition_parser import (
            allowed_operators_for,
            validate_operator,
        )
        from meta.core.rule_targets import RULE_TARGETS
        from meta.core.schema_metadata import business_value_fields
        from meta.core.rule_decisions import (
            DECISION_TABLE_DECISION_TYPES,
            DECISION_TABLE_OUTPUT_SEVERITIES,
        )
        from meta.core.decision_table_compiler import (
            MVP_DECISION_TYPES,
            VALIDATION_OUTPUT_SEVERITIES,
        )
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_consistency', 'error', 'METADATA_IMPORT_FAILED', str(exc)))
        return findings

    expected_catalog = rp.operator_catalog()
    if rfc.operator_catalog() != expected_catalog:
        findings.append(_finding(
            'metadata_consistency', 'error', 'OPERATOR_CATALOG_DIVERGE',
            'rule_fact_catalog.operator_catalog 与 rule_predicate owner 不一致'))
    payload = rfc.operators_payload()
    expected_field_matrix = rp.field_type_operators_map()
    if payload.get('field_type_operators') != {
            key: expected_field_matrix.get(key)
            for key in expected_field_matrix}:
        findings.append(_finding(
            'metadata_consistency', 'error', 'OPERATOR_FIELD_MATRIX_DIVERGE',
            'operators_payload.field_type_operators 与 owner 不一致'))
    for field_type in sorted(expected_field_matrix):
        if allowed_operators_for(field_type) != list(
                rp.operators_for_field_type(field_type)):
            findings.append(_finding(
                'metadata_consistency', 'error', 'OPERATOR_PARSER_DIVERGE',
                'condition_parser 字段类型算子矩阵与 owner 不一致: %s'
                % field_type))
            break
    if validate_operator('number', 'like'):
        findings.append(_finding(
            'metadata_consistency', 'error', 'OPERATOR_PARSER_DIVERGE',
            'condition_parser.validate_operator 未拒绝 number/like'))
    if not validate_operator('text', 'NOT LIKE'):
        findings.append(_finding(
            'metadata_consistency', 'error', 'OPERATOR_PARSER_DIVERGE',
            'condition_parser 未保留NOT LIKE存量兼容'))

    if tuple(MVP_DECISION_TYPES) != tuple(DECISION_TABLE_DECISION_TYPES) or \
            tuple(VALIDATION_OUTPUT_SEVERITIES) != tuple(
                DECISION_TABLE_OUTPUT_SEVERITIES):
        findings.append(_finding(
            'metadata_consistency', 'error', 'DECISION_TABLE_VOCAB_DIVERGE',
            '决策表输出类型/严重级与 rule_decisions owner 不一致'))

    for target, schema, natural_key in (
            ('decision_table', 'decision_table', 'code'),
            ('decision_definition', 'decision_definition', 'key'),
            ('decision_variant', 'decision_variant', 'code')):
        expected = business_value_fields(schema, natural_key=natural_key)
        if tuple(RULE_TARGETS.get(target, {}).get('value_fields') or ()) != expected:
            findings.append(_finding(
                'metadata_consistency', 'error', 'RULE_TARGET_FIELDS_DIVERGE',
                '%s value_fields 未由 schema 元数据派生' % target))

    _audit_m9_owner_contracts(findings)

    operators_ts = (
        _PROJECT_ROOT / 'src' / 'composables' / 'conditionRule' /
        'operatorCatalog.generated.ts')
    if operators_ts.exists():
        try:
            from meta.tools.gen_operator_catalog import render
            if operators_ts.read_text(encoding='utf-8') != render():
                findings.append(_finding(
                    'metadata_consistency', 'error',
                    'FRONTEND_OPERATOR_CATALOG_STALE',
                    'operatorCatalog.generated.ts 与 rule_predicate owner 不同步'))
        except Exception as exc:  # noqa: BLE001
            findings.append(_finding(
                'metadata_consistency', 'warning',
                'FRONTEND_OPERATOR_CATALOG_CHECK_FAILED', str(exc)))
    return findings


def _audit_m9_owner_contracts(findings: List[Dict[str, Any]]) -> None:
    """M9/M10 owner 契约守卫：BUNDLE_SPECS / 自定义字段 / 包 / 定制轴（§15.0.1）。"""
    try:
        from meta.core import rule_customization as rc
        from meta.core import rule_custom_fields as rcf
        from meta.core import rule_extensions as rext
        from meta.core import rule_field_policy_contract as rfpc
        from meta.core import rule_model_bundle as rmb
        from meta.core import rule_package as rp
        from meta.core import schema_metadata as sm
        from meta.core.rule_targets import RULE_TARGETS
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_consistency', 'error', 'METADATA_IMPORT_FAILED',
            'M9 owner 导入失败: %s' % exc))
        return

    # 1) BUNDLE_SPECS 与 owner 字段派生一致（快照 vs 实时）
    v1 = rmb.BUNDLE_SPECS.get(1) or {}
    v2 = rmb.BUNDLE_SPECS.get(2) or {}
    if tuple(v1.get('top_fields') or ()) != tuple(rmb.BUNDLE_V1_TOP_FIELDS):
        findings.append(_finding(
            'metadata_consistency', 'error', 'BUNDLE_SPECS_DIVERGE',
            'BUNDLE_SPECS[1].top_fields 与 v1 顶层字段不一致'))
    if tuple(v2.get('top_fields') or ()) != tuple(
            tuple(rmb.BUNDLE_V1_TOP_FIELDS) + tuple(rmb.BUNDLE_V2_EXTRA_FIELDS)):
        findings.append(_finding(
            'metadata_consistency', 'error', 'BUNDLE_SPECS_DIVERGE',
            'BUNDLE_SPECS[2].top_fields 与 v1+v2 扩展字段不一致'))
    sections = {spec.field: spec for spec in (v2.get('sections') or ())}
    custom_spec = sections.get('required_custom_fields')
    if custom_spec is None or tuple(custom_spec.item_fields or ()) != tuple(
            rcf.BUNDLE_REQUIRED_FIELDS):
        findings.append(_finding(
            'metadata_consistency', 'error', 'BUNDLE_SPECS_DIVERGE',
            'BUNDLE_SPECS required_custom_fields 未由 CustomFieldSpec 派生'))
    package_spec = sections.get('package')
    if package_spec is None or tuple(package_spec.item_fields or ()) != tuple(
            rp.PACKAGE_MANIFEST_FIELDS):
        findings.append(_finding(
            'metadata_consistency', 'error', 'BUNDLE_SPECS_DIVERGE',
            'BUNDLE_SPECS package 未由 PACKAGE_MANIFEST_FIELDS 派生'))
    variant_spec = sections.get('variants')
    try:
        live_variant_fields = rmb.bundle_section_item_fields('variants')
    except ValueError:
        live_variant_fields = None
    if variant_spec is None:
        findings.append(_finding(
            'metadata_consistency', 'error', 'BUNDLE_SPECS_DIVERGE',
            'BUNDLE_SPECS 缺少 variants 段声明'))
    elif variant_spec.item_fields != live_variant_fields:
        findings.append(_finding(
            'metadata_consistency', 'error', 'BUNDLE_SPECS_DIVERGE',
            'BUNDLE_SPECS variants 字段与 RULE_TARGETS[decision_variant] 不一致'))

    # 2) 自定义字段契约派生
    if not set(rcf.BUNDLE_REQUIRED_FIELDS) <= set(rcf.CUSTOM_FIELD_FIELDS):
        findings.append(_finding(
            'metadata_consistency', 'error', 'CUSTOM_FIELD_CONTRACT_DIVERGE',
            'BUNDLE_REQUIRED_FIELDS 不是 CustomFieldSpec 字段子集'))

    # 3) 定制轴 owner 派生与唯一性
    axes = tuple(spec.axis for spec in rc.AXIS_SPECS)
    if tuple(rc.CUSTOMIZATION_AXES) != axes:
        findings.append(_finding(
            'metadata_consistency', 'error', 'CUSTOMIZATION_AXIS_DIVERGE',
            'CUSTOMIZATION_AXES 未由 AXIS_SPECS 派生'))
    if len(set(axes)) != len(axes):
        findings.append(_finding(
            'metadata_consistency', 'error', 'CUSTOMIZATION_AXIS_DIVERGE',
            'AXIS_SPECS 存在重复轴'))
    columns = tuple(spec.scope_column for spec in rc.AXIS_SPECS)
    if len(set(columns)) != len(columns):
        findings.append(_finding(
            'metadata_consistency', 'error', 'CUSTOMIZATION_AXIS_DIVERGE',
            'AXIS_SPECS 存在重复 scope_column'))
    expected_order = tuple(
        spec.axis for spec in sorted(
            rc.AXIS_SPECS, key=lambda item: (-item.specificity_rank, item.axis)))
    if tuple(rc.SPECIFICITY_ORDER) != expected_order:
        findings.append(_finding(
            'metadata_consistency', 'error', 'CUSTOMIZATION_AXIS_DIVERGE',
            'SPECIFICITY_ORDER 与 AXIS_SPECS rank 排序不一致'))
    context_facts = {item['field_id'] for item in rc.context_fact_specs()}
    expected_facts = {spec.context_fact for spec in rc.AXIS_SPECS} | {
        'context.effective_at'}
    if context_facts != expected_facts:
        findings.append(_finding(
            'metadata_consistency', 'error', 'CUSTOMIZATION_AXIS_DIVERGE',
            'context_fact_specs 与 AXIS_SPECS 派生集合不一致'))

    # 4) 包 owner 词表自洽
    if not set(rp.PACKAGE_LAYERS) or not set(rp.PACKAGE_STATUSES):
        findings.append(_finding(
            'metadata_consistency', 'error', 'RULE_PACKAGE_OWNER_INVALID',
            'PACKAGE_LAYERS/PACKAGE_STATUSES 不能为空'))
    if not set(rp.PACKAGE_REQUIRES_FIELDS) <= set(rp.PACKAGE_MANIFEST_FIELDS) | {
            'version_constraint'}:
        findings.append(_finding(
            'metadata_consistency', 'error', 'RULE_PACKAGE_OWNER_INVALID',
            'PACKAGE_REQUIRES_FIELDS 未由 PACKAGE_MANIFEST_FIELDS 派生'))
    unknown_package_targets = [
        target for target in rp.PACKAGE_COMPONENT_TARGETS
        if target not in RULE_TARGETS]
    if unknown_package_targets:
        findings.append(_finding(
            'metadata_consistency', 'error', 'PACKAGE_TARGET_DIVERGE',
            'PACKAGE_COMPONENT_TARGETS 含未知 RULE_TARGETS 目标: %s'
            % ','.join(unknown_package_targets)))

    # 4b) M9/M10 owner 错误码契约（唯一 / 大写蛇形 / 归属前缀）
    owner_code_sets = (
        ('rule_custom_fields', rcf.RULE_CUSTOM_FIELD_ERROR_CODES,
         ('RULE_CUSTOM_FIELD_',)),
        ('rule_customization', rc.RULE_CUSTOMIZATION_ERROR_CODES,
         ('RULE_CUSTOMIZATION_', 'RULE_VARIANT_')),
        ('rule_package', rp.RULE_PACKAGE_ERROR_CODES, ('RULE_PACKAGE_',)),
        ('rule_model_bundle', rmb.RULE_MODEL_BUNDLE_ERROR_CODES,
         ('RULE_MODEL_BUNDLE_',)),
        ('rule_extensions', rext.EXTENSION_ERROR_CODES, ('RULE_EXTENSION_',)),
        ('rule_field_policy_contract', rfpc.FIELD_POLICY_ERROR_CODES,
         ('RULE_FIELD_POLICY_',)),
    )
    for owner_name, codes, prefixes in owner_code_sets:
        values = tuple(codes or ())
        if not values or len(set(values)) != len(values):
            findings.append(_finding(
                'metadata_consistency', 'error', 'OWNER_ERROR_CODES_DIVERGE',
                '%s 错误码集合为空或存在重复' % owner_name))
        for code in values:
            text = str(code or '')
            if (not text.isupper() or text.replace('_', '').isalnum() is False
                    or not text.startswith(prefixes)):
                findings.append(_finding(
                    'metadata_consistency', 'error', 'OWNER_ERROR_CODES_DIVERGE',
                    '%s 错误码格式/前缀非法: %r' % (owner_name, code)))

    # 5) M9 新 schema（若已落地）：owner 动态枚举不得写第二份 enum_values
    for schema_name, field_ids in (
            ('decision_variant', ('target_type', 'status')),
            ('rule_custom_field', ('status',)),
            ('rule_package', ('layer', 'status')),
            ('rule_package_component', ('target',))):
        try:
            field_map = sm.schema_field_map(schema_name)
        except FileNotFoundError:
            continue
        for field_id in field_ids:
            if field_id in field_map and sm.schema_enum_values(
                    schema_name, field_id):
                findings.append(_finding(
                    'metadata_consistency', 'error', 'SCHEMA_DYNAMIC_ENUM_COPIED',
                    '%s.%s 不得在 schema 写 owner 动态枚举 enum_values'
                    % (schema_name, field_id)))
        if schema_name == 'rule_package':
            missing_manifest = [
                name for name in rp.PACKAGE_MANIFEST_FIELDS
                if name not in field_map]
            if missing_manifest:
                findings.append(_finding(
                    'metadata_consistency', 'error',
                    'PACKAGE_SCHEMA_FIELD_DIVERGE',
                    'rule_package schema 缺少 PACKAGE_MANIFEST_FIELDS: %s'
                    % ','.join(missing_manifest)))
        if schema_name == 'rule_custom_field':
            db_columns = {
                str(item.get('db_column') or fid)
                for fid, item in field_map.items()}
            missing_custom = [
                name for name in rcf.CUSTOM_FIELD_FIELDS
                if name not in db_columns]
            if missing_custom:
                findings.append(_finding(
                    'metadata_consistency', 'error',
                    'CUSTOM_FIELD_SCHEMA_DIVERGE',
                    'rule_custom_field schema 缺少 CustomFieldSpec 字段: %s'
                    % ','.join(missing_custom)))
        if schema_name == 'decision_variant':
            scope_columns = {
                spec.scope_column for spec in rc.AXIS_SPECS}
            schema_scope_columns = {
                name for name in field_map if name.startswith('scope_')}
            if schema_scope_columns != scope_columns:
                findings.append(_finding(
                    'metadata_consistency', 'error',
                    'VARIANT_SCOPE_COLUMNS_DIVERGE',
                    'decision_variant scope_* 列与 AXIS_SPECS 不一致'))
            for spec in rc.AXIS_SPECS:
                item = field_map.get(spec.scope_column)
                if item is None:
                    continue
                if (str(item.get('type') or 'string') != spec.data_type
                        or int(item.get('max_length') or 0)
                        != int(spec.max_length)):
                    findings.append(_finding(
                        'metadata_consistency', 'error',
                        'VARIANT_SCOPE_COLUMNS_DIVERGE',
                        'decision_variant.%s 类型/长度与 AXIS_SPECS 不一致'
                        % spec.scope_column))

    # 5b) decision_meta.customization 契约（前端唯一来源；owner + schema 派生）
    try:
        meta = rc.customization_decision_meta()
        variant_labels = sm.schema_field_labels('decision_variant')
        expected_axes = [
            {
                'axis': spec.axis,
                'id': spec.axis,
                'scope_column': spec.scope_column,
                'context_fact': spec.context_fact,
                'data_type': spec.data_type,
                'specificity_rank': spec.specificity_rank,
                'label_key': spec.label_key,
                'label': variant_labels.get(spec.scope_column, spec.axis),
            }
            for spec in rc.AXIS_SPECS
        ]
        expected_dims = []
        for sort_index, spec in enumerate(rc.PARAMETER_DIM_SPECS):
            field_meta = sm.schema_field_meta(
                'control_parameter_value', spec.dim) or {}
            expected_dims.append({
                'dim': spec.dim,
                'context_attr': spec.context_attr,
                'label': field_meta.get('label') or spec.dim,
                'data_type': field_meta.get('type') or 'string',
                'nullable': bool(field_meta.get('nullable', True)),
                'max_length': field_meta.get('max_length'),
                'sort': sort_index,
            })
        expected_meta = {
            'axes': expected_axes,
            'specificity_order': list(rc.SPECIFICITY_ORDER),
            'target_types': list(rc.VARIANT_TARGET_TYPES),
            'context_facts': [
                spec['field_id'] for spec in rc.context_fact_specs()],
            'effective_at_fact': 'context.effective_at',
            'fields': variant_labels,
            'entry_fields': sm.schema_field_labels('decision_table_entry'),
            'dependency_fields': sm.schema_field_labels('decision_dependency'),
            'candidate_fields': list(rc.VARIANT_CANDIDATE_FIELDS),
            'parameter_dims': expected_dims,
        }
        for key, expected_value in expected_meta.items():
            if meta.get(key) != expected_value:
                findings.append(_finding(
                    'metadata_consistency', 'error', 'DECISION_META_DIVERGE',
                    'decision_meta.customization.%s 与 owner/schema 不一致'
                    % key))
        hits = _frontend_metadata_hardcode_hits(
            _PROJECT_ROOT,
            tuple(spec.scope_column for spec in rc.AXIS_SPECS))
        if hits:
            findings.append(_finding(
                'metadata_consistency', 'error',
                'FRONTEND_METADATA_HARDCODE',
                '前端生产代码硬编码轴列，应由 decision_meta 驱动: %s'
                % ','.join('%s:%s' % item for item in hits[:5])))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_consistency', 'error', 'DECISION_META_CHECK_FAILED',
            str(exc)))

    # 5c) M10a 受控扩展 owner 契约（无第二词表/第二动作矩阵）
    try:
        from meta.core import rule_extensions as rext
        from meta.core import rule_fact_catalog as rfc
        # [CD-3 2026-12-19] doc_flow_hook 是单据流声明式规则 hook 的受控扩展 kind
        # [L25 S5] 细分为 check/map/create 三类明确 kind（兼容旧 doc_flow_hook）
        expected_kinds = (
            'fact_provider', 'metric', 'action_handler', 'doc_flow_hook',
            'doc_flow_check_hook', 'doc_flow_map_hook', 'doc_flow_create_hook')
        if tuple(rext.EXTENSION_KINDS) != expected_kinds:
            findings.append(_finding(
                'metadata_consistency', 'error', 'EXTENSION_OWNER_DIVERGE',
                'EXTENSION_KINDS 与 owner 词表不一致: %r'
                % (tuple(rext.EXTENSION_KINDS),)))
        expected_codes = {
            'RULE_EXTENSION_UNKNOWN', 'RULE_EXTENSION_KIND_INVALID',
            'RULE_EXTENSION_CONTRACT_INVALID', 'RULE_EXTENSION_DISABLED',
            'RULE_EXTENSION_TENANT_DENIED', 'RULE_EXTENSION_ERROR',
            'RULE_EXTENSION_INCOMPATIBLE',
        }
        if set(rext.EXTENSION_ERROR_CODES) != expected_codes:
            findings.append(_finding(
                'metadata_consistency', 'error', 'EXTENSION_OWNER_DIVERGE',
                'EXTENSION_ERROR_CODES 与 owner 错误码不一致'))
        if not set(rfc.EXTENSIBLE_FACT_SOURCES) <= set(rfc.FACT_SOURCE_IDS):
            findings.append(_finding(
                'metadata_consistency', 'error', 'EXTENSION_OWNER_DIVERGE',
                'EXTENSIBLE_FACT_SOURCES 必须来自 FACT_SOURCE_IDS'))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_consistency', 'error',
            'EXTENSION_OWNER_CHECK_FAILED', str(exc)))

    # 5d) M10c 运营 CSV 列契约（必须由 decision_table_entry schema 派生）
    try:
        from meta.core.schema_metadata import schema_field_map
        from meta.services import rule_ops_service as rops
        schema_columns = {
            str((meta or {}).get('db_column') or field_id)
            for field_id, meta in schema_field_map('decision_table_entry').items()
        }
        try:
            columns = [item['column'] for item in rops.csv_columns()]
        except Exception as exc:  # noqa: BLE001
            findings.append(_finding(
                'metadata_consistency', 'error', 'RULE_OPS_CSV_CONTRACT_DIVERGE',
                'rule_ops CSV 列无法从 decision_table_entry schema 派生: %s'
                % exc))
        else:
            if (columns != list(rops.ENTRY_CSV_COLUMNS)
                    or not set(columns) <= schema_columns):
                findings.append(_finding(
                    'metadata_consistency', 'error', 'RULE_OPS_CSV_CONTRACT_DIVERGE',
                    'rule_ops CSV 列必须来自 decision_table_entry schema: %r'
                    % (columns,)))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_consistency', 'error',
            'RULE_OPS_CSV_CONTRACT_CHECK_FAILED', str(exc)))

    # 6) M9d 控制参数 owner 契约（维度 / 值类型 / 布尔字面量 / 无新宽表）
    try:
        from meta.core import rule_keys as rk
        from meta.core.control_parameter_service import (
            CONTROL_PARAMETER_TRUE_LITERALS,
            CONTROL_PARAMETER_VALUE_TYPES,
        )
        param_dims = tuple(spec.dim for spec in rc.PARAMETER_DIM_SPECS)
        if param_dims != tuple(rk.CONTROL_PARAMETER_DIM_FIELDS):
            findings.append(_finding(
                'metadata_consistency', 'error',
                'CONTROL_PARAMETER_DIM_DIVERGE',
                'PARAMETER_DIM_SPECS 与 rule_keys.CONTROL_PARAMETER_DIM_FIELDS '
                '不一致'))
        for spec in rc.PARAMETER_DIM_SPECS:
            if spec.dim == 'document_type_id' and spec.context_attr != 'document_type':
                findings.append(_finding(
                    'metadata_consistency', 'error',
                    'CONTROL_PARAMETER_DIM_DIVERGE',
                    'document_type_id 必须适配上下文属性 document_type'))
        schema_value_types = sm.schema_enum_values(
            'control_parameter_def', 'value_type')
        if tuple(CONTROL_PARAMETER_VALUE_TYPES) != tuple(schema_value_types):
            findings.append(_finding(
                'metadata_consistency', 'error',
                'CONTROL_PARAMETER_VALUE_TYPE_DIVERGE',
                'CONTROL_PARAMETER_VALUE_TYPES 与 control_parameter_def '
                'value_type 枚举不一致'))
        schema_dim_names = set(sm.schema_field_names('control_parameter_value'))
        missing_dims = [dim for dim in param_dims if dim not in schema_dim_names]
        if missing_dims:
            findings.append(_finding(
                'metadata_consistency', 'error',
                'CONTROL_PARAMETER_DIM_SCHEMA_DIVERGE',
                'control_parameter_value 缺少维度列: %s' % ','.join(missing_dims)))
        sales_guard_path = (
            _PROJECT_ROOT / 'meta' / 'services' / 'sales_config_guard_service.py')
        if sales_guard_path.exists():
            sales_src = sales_guard_path.read_text(encoding='utf-8')
            for literal in CONTROL_PARAMETER_TRUE_LITERALS:
                pattern = r"frozenset\(\{[^}]*['\"]%s['\"]" % re.escape(literal)
                if re.search(pattern, sales_src):
                    findings.append(_finding(
                        'metadata_consistency', 'error',
                        'CONTROL_PARAMETER_LITERAL_DUPLICATE',
                        '布尔字面量 owner 只能位于 control_parameter_service'))
                    break
        for schema_path in sorted(sm.SCHEMA_DIR.glob('*.yaml')):
            stem = schema_path.stem
            raw_doc = sm.load_schema_document(stem) or {}
            table_name = str(raw_doc.get('table_name') or raw_doc.get('table') or '')
            if 'customiz' in stem.lower() or 'customiz' in table_name.lower():
                findings.append(_finding(
                    'metadata_consistency', 'error',
                    'NEW_CUSTOMIZING_WIDE_TABLE',
                    '禁止新增 customizing 宽表 schema: %s' % schema_path.name))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_consistency', 'error',
            'CONTROL_PARAMETER_CONTRACT_CHECK_FAILED', str(exc)))


def _frontend_metadata_hardcode_hits(
        project_root: Path,
        scope_columns: tuple) -> List[tuple]:
    """扫描前端生产文件是否手写 AXIS_SPECS 的 scope 列名（测试文件除外）。"""
    rel_paths = (
        Path('src') / 'views' / 'RuleCenter' / 'DecisionConfigEditor.vue',
        Path('src') / 'views' / 'RuleCenter' / 'decisionConfig.js',
        Path('src') / 'views' / 'RuleCenterPage.vue',
    )
    hits: List[tuple] = []
    for rel in rel_paths:
        path = project_root / rel
        if not path.exists():
            continue
        text = path.read_text(encoding='utf-8')
        for column in scope_columns:
            if re.search(r'\b%s\b' % re.escape(str(column)), text):
                hits.append((str(rel).replace('\\', '/'), column))
    return hits


def audit_decision_variants(
        data_source=None) -> List[Dict[str, Any]]:
    """决策变体结构/目标可用性/active 冲突审计（§15.1.2 / §15.1.3）。"""
    from meta.core import rule_customization as rc
    from meta.core.rule_targets import RULE_TARGETS
    from meta.core.tenant_sql_guard import tenant_scoped_query

    findings: List[Dict[str, Any]] = []
    try:
        if data_source is None:
            from meta.core.decision_runtime import default_meta_data_source
            data_source = default_meta_data_source()
        rows = tenant_scoped_query(
            data_source,
            'SELECT * FROM decision_variants ORDER BY code ASC, id DESC',
            ()) or []
    except Exception:  # noqa: BLE001 - 未迁移/无表时跳过
        return findings
    if not rows:
        return findings

    for row in rows:
        code = str(row.get('code') or '')
        status = str(row.get('status') or '')
        for error_code, message in rc.validate_variant_payload(row):
            findings.append(_finding(
                'decision_variants', 'error', error_code,
                '变体 %s: %s' % (code, message),
                object_type='decision_variant', variant_code=code))
        target_type = str(row.get('target_type') or '')
        if target_type not in rc.VARIANT_TARGET_TYPES:
            continue
        spec = RULE_TARGETS.get(target_type) or {}
        table = spec.get('table')
        column = spec.get('natural_key')
        if not table or not column:
            continue
        for role in ('base_key', 'variant_key'):
            target_key = str(row.get(role) or '').strip()
            if not target_key:
                continue
            try:
                target_rows = tenant_scoped_query(
                    data_source,
                    'SELECT status FROM %s WHERE %s = ?' % (table, column),
                    (target_key,)) or []
            except Exception:  # noqa: BLE001
                target_rows = []
            statuses = [str(item.get('status') or '') for item in target_rows]
            if status == 'active':
                available = 'active' in statuses
            else:
                available = any(
                    item in ('active', 'draft') for item in statuses)
            if not available:
                findings.append(_finding(
                    'decision_variants', 'error',
                    rc.RULE_VARIANT_TARGET_UNAVAILABLE,
                    '变体 %s 的 %s 目标不可用: %s'
                    % (code, role, target_key),
                    object_type='decision_variant', variant_code=code))

    active_rows = [
        row for row in rows if str(row.get('status') or '') == 'active']
    for index, first in enumerate(active_rows):
        for second in active_rows[index + 1:]:
            if rc.variants_conflict(first, second):
                findings.append(_finding(
                    'decision_variants', 'error',
                    rc.RULE_VARIANT_SCOPE_CONFLICT,
                    'active 变体 %s 与 %s 作用域/生效期/优先级冲突'
                    % (first.get('code'), second.get('code')),
                    object_type='decision_variant'))
            if rc.variants_ambiguous(first, second):
                findings.append(_finding(
                    'decision_variants', 'error',
                    rc.RULE_VARIANT_AMBIGUOUS,
                    'active 变体 %s 与 %s 同分歧义'
                    % (first.get('code'), second.get('code')),
                    object_type='decision_variant'))
    return findings


_DIRECT_CP_SQL_PATTERN = re.compile(
    r'(?is)\b(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^;\n]{0,300}?'
    r'control_parameter_values|'
    r'control_parameter_values[^;\n]{0,300}?\b(?:WHERE|SET|VALUES)\b')

#: 允许仍包含 control_parameter_values SQL 的 owner / 只读载体（M9d-4c）
_CONTROL_PARAMETER_SQL_WHITELIST = frozenset({
    'control_parameter_service.py',
    'rule_config_semantic_guard.py',
    'rule_catalog_service.py',
    'rule_config_publish_service.py',
})


def audit_control_parameter_direct_sql(
        root: Path | str | None = None) -> List[Dict[str, Any]]:
    """扫描生产代码中直接查询 control_parameter_values 的新增点（M9d-4c）。"""
    base_root = Path(root) if root is not None else _PROJECT_ROOT
    findings: List[Dict[str, Any]] = []
    for folder in ('meta/services', 'meta/core', 'meta/api'):
        directory = base_root / folder
        if not directory.exists():
            continue
        for path in sorted(directory.rglob('*.py')):
            rel_parts = path.relative_to(base_root).parts
            if any(part in ('migrations', 'tests', 'scripts')
                   for part in rel_parts):
                continue
            if path.name in _CONTROL_PARAMETER_SQL_WHITELIST:
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except OSError:
                continue
            if _DIRECT_CP_SQL_PATTERN.search(text):
                findings.append(_finding(
                    'customizing', 'error', 'CONTROL_PARAMETER_DIRECT_SQL',
                    '生产代码直查 control_parameter_values（必须走 parameter_reader / '
                    'resolver / 合法 owner）: %s' % path.relative_to(base_root).as_posix(),
                    file=path.relative_to(base_root).as_posix()))
    return findings


def audit_customizing_convergence(
        data_source=None) -> List[Dict[str, Any]]:
    """M9d 存量 customizing 收敛只读审计（§15.10.3 / §15.12.3）。"""
    from meta.core.control_parameter_service import CONTROL_PARAMETER_VALUE_TYPES
    from meta.core.rule_keys import (
        control_parameter_scope_key,
        normalize_control_parameter_rank,
    )

    findings: List[Dict[str, Any]] = []
    findings.extend(audit_control_parameter_direct_sql())

    defs = vals = None
    try:
        if data_source is None:
            from meta.core.decision_runtime import default_meta_data_source
            data_source = default_meta_data_source()
        if data_source is not None:
            try:
                defs = list(data_source.query(
                    'SELECT * FROM control_parameter_defs', []) or [])
            except Exception:  # noqa: BLE001 - 无表跳过
                defs = None
            try:
                vals = list(data_source.query(
                    'SELECT * FROM control_parameter_values', []) or [])
            except Exception:  # noqa: BLE001 - 无表跳过
                vals = None
    except Exception:  # noqa: BLE001 - 无数据源跳过 DB 部分
        defs = vals = None

    if defs is not None:
        for row in defs:
            value_type = str(row.get('value_type') or 'string').strip().lower()
            if value_type not in CONTROL_PARAMETER_VALUE_TYPES:
                findings.append(_finding(
                    'customizing', 'error', 'CONTROL_PARAMETER_VALUE_TYPE_INVALID',
                    '参数定义 id=%s 的 value_type 非法: %r'
                    % (row.get('id'), row.get('value_type'))))
    if vals is not None:
        defs_by_id = {str(row.get('id')): row for row in (defs or [])}
        groups: Dict[Any, List[Dict[str, Any]]] = {}
        for row in vals:
            status = str(row.get('status') or 'active').strip().lower()
            if status != 'active':
                continue
            row_id = row.get('id')
            try:
                normalize_control_parameter_rank(row.get('specificity_rank'))
            except ValueError as exc:
                findings.append(_finding(
                    'customizing', 'error', 'CONTROL_PARAMETER_RANK_INVALID',
                    '参数取值 id=%s 的 specificity_rank 非法: %s'
                    % (row_id, exc)))
            scope = control_parameter_scope_key(row)
            tenant = row.get('tenant_id')
            if tenant is None:
                tenant = 1
            key = (str(tenant), str(row.get('control_parameter_id')), scope)
            groups.setdefault(key, []).append(row)
            if defs is not None:
                definition = defs_by_id.get(str(row.get('control_parameter_id')))
                if definition is None:
                    findings.append(_finding(
                        'customizing', 'error', 'CONTROL_PARAMETER_REF_MISSING',
                        '参数取值 id=%s 引用的参数定义不存在' % row_id))
                elif str(definition.get('status') or 'active').strip().lower() \
                        != 'active':
                    findings.append(_finding(
                        'customizing', 'error', 'CONTROL_PARAMETER_REF_INACTIVE',
                        '参数取值 id=%s 引用的参数定义非 active' % row_id))
                else:
                    def_tenant = definition.get('tenant_id')
                    if def_tenant is not None and str(def_tenant) != str(tenant):
                        findings.append(_finding(
                            'customizing', 'error',
                            'CONTROL_PARAMETER_CROSS_TENANT_REF',
                            '参数取值 id=%s 租户 %s 引用了租户 %s 的参数定义'
                            % (row_id, tenant, def_tenant)))
        for key, rows in sorted(groups.items(), key=lambda item: item[0]):
            if len(rows) > 1:
                findings.append(_finding(
                    'customizing', 'error',
                    'CONTROL_PARAMETER_SCOPE_DUPLICATE',
                    '同租户同参数同作用域存在多条 active 取值: %s' % (key,),
                    value_ids=[row.get('id') for row in rows]))

    # billing_pricing_mode 新旧语义报告 / 切换门禁（M9d-4b）
    try:
        from meta.services import invoice_pricing_adapter as ipa
        if data_source is None:
            from meta.core.decision_runtime import default_meta_data_source
            data_source = default_meta_data_source()
        report = ipa.billing_pricing_mode_semantic_report(data_source)
        diff_count = len(report.get('differences') or [])
        if report.get('switch_approved'):
            if diff_count:
                findings.append(_finding(
                    'customizing', 'error',
                    'BILLING_PRICING_MODE_SWITCH_UNSAFE',
                    'billing_pricing_mode 已切换 canonical 但存在 %d 个语义差异上下文'
                    % diff_count,
                    differences=report.get('differences')))
            adapter_src = Path(ipa.__file__).read_text(encoding='utf-8')
            if 'def _legacy_value' in adapter_src:
                findings.append(_finding(
                    'customizing', 'error',
                    'BILLING_PRICING_MODE_LEGACY_RETAINED',
                    'billing_pricing_mode 已切换 canonical 但仍保留旧排序评分函数'))
        else:
            findings.append(_finding(
                'customizing', 'info',
                'BILLING_PRICING_MODE_SWITCH_PENDING',
                'billing_pricing_mode 仍使用 legacy 语义（待审计通过后切换）；'
                '差异上下文数=%d' % diff_count,
                safe_to_switch=bool(report.get('safe_to_switch')),
                difference_count=diff_count))
    except Exception:  # noqa: BLE001 - 适配器不可用时跳过
        pass
    return findings


_LAYERED_SPEC_REL = (
    'docs/specs/spec-layered-config-delivery-ai-coding-2026-12-19.md')
_LAYERED_ADR_REL = (
    'docs/adr/ADR-0004-layered-config-delivery-change-mode.md')
_DOC_SSOT_CONSUMERS = (
    'docs/adr/ADR-0003-customizing-transport-and-doc-conversion-boundary.md',
    _LAYERED_ADR_REL,
    'docs/specs/spec-rule-model-evolution-2026-12-18.md',
    'docs/TODO_LONGTERM.md',
)
_REQUIRED_METADATA_SCHEMAS = (
    'attribute_definition',
    'attribute_scope',
    'item_group_attributes',
    'type_definition',
    'decision_table_entry',
)
_APPROVAL_ENV_TOKENS = (
    'APPROVED_DEPLOY',
    'APPROVED_ROLLBACK',
    'APPROVED_MIGRATION',
)


def _iter_scan_python_files(root: Path, dirs: Tuple[str, ...]) -> List[Path]:
    files: List[Path] = []
    for rel_dir in dirs:
        base = root / rel_dir
        if not base.exists():
            continue
        for path in sorted(base.rglob('*.py')):
            parts = set(path.parts)
            if '__pycache__' in parts or 'tests' in parts:
                continue
            files.append(path)
    return files


def _non_docstring_string_constants(text: str) -> List[str]:
    """提取源码中的字符串常量（排除模块/类/函数 docstring）。"""
    tree = ast.parse(text)
    docstring_nodes = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, 'body', None) or []
            if (body and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                docstring_nodes.add(id(body[0].value))
    values: List[str] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstring_nodes):
            values.append(node.value)
    return values


def audit_layered_delivery(
        project_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """AI-L1 分层交付边界守卫（spec-layered-config-delivery §7 / §13）。"""
    from meta.core import layered_delivery_contract as contract
    from meta.core import rule_package as rp
    from meta.core.rule_targets import RULE_TARGETS

    findings: List[Dict[str, Any]] = []
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT

    expected_layers = ('L0', 'L1', 'L2', 'L3', 'L4', 'L5')
    if tuple(contract.DELIVERY_LAYERS) != expected_layers:
        findings.append(_finding(
            'layered_delivery', 'error', 'LAYER_OWNER_DIVERGE',
            'DELIVERY_LAYERS 必须为 L0-L5 单一 owner 声明: %r'
            % (tuple(contract.DELIVERY_LAYERS),)))

    for rel in (_LAYERED_SPEC_REL, _LAYERED_ADR_REL):
        if not (root / rel).exists():
            findings.append(_finding(
                'layered_delivery', 'error', 'LAYERED_ADR_MISSING',
                '分层交付文档缺失: %s' % rel))

    layer_assign_re = re.compile(
        r'^\s*(DELIVERY_LAYERS|DELIVERY_LAYER_CODES|LAYER_CODES)\s*[:=]',
        re.M)
    for path in _iter_scan_python_files(
            root, ('meta/core', 'meta/services', 'meta/tools')):
        rel = path.relative_to(root).as_posix()
        if rel == contract.LAYER_LIST_OWNER:
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except Exception:  # noqa: BLE001
            continue
        if layer_assign_re.search(text):
            findings.append(_finding(
                'layered_delivery', 'error', 'LAYER_LIST_DUPLICATED',
                '层清单只允许在 %s 声明，禁止第二份: %s'
                % (contract.LAYER_LIST_OWNER, rel), file=rel))

    forbidden = set(contract.RULE_PACKAGE_FORBIDDEN_TARGETS)
    for target, spec in sorted(RULE_TARGETS.items()):
        candidates = {
            str(target),
            str((spec or {}).get('source') or ''),
            str((spec or {}).get('table') or ''),
        }
        hit = sorted(candidates & forbidden)
        if hit:
            findings.append(_finding(
                'layered_delivery', 'error', 'CONFIG_PACKAGE_FORBIDDEN_TARGET',
                'RULE_TARGETS 目标 %s 不得承载配置包禁入对象: %s'
                % (target, ','.join(hit)), target=target))

    for target in tuple(rp.PACKAGE_COMPONENT_TARGETS or ()):
        if str(target) in forbidden:
            findings.append(_finding(
                'layered_delivery', 'error',
                'CONFIG_PACKAGE_FORBIDDEN_COMPONENT',
                'Rule Package component 目标不得包含配置包禁入对象: %s'
                % target, target=target))

    forbidden_tables = tuple(contract.CONFIG_PACKAGE_FORBIDDEN_TABLES or ())
    for path in _iter_scan_python_files(
            root, ('meta/core', 'meta/services', 'meta/api')):
        if not path.match(contract.CONFIG_PACKAGE_MODULE_PATTERN):
            continue
        rel = path.relative_to(root).as_posix()
        try:
            text = path.read_text(encoding='utf-8')
            constants = _non_docstring_string_constants(text)
        except Exception:  # noqa: BLE001
            continue
        hits = sorted({
            table for table in forbidden_tables
            if any(re.search(r'(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])'
                             % re.escape(table), value)
                   for value in constants)
        })
        if hits:
            findings.append(_finding(
                'layered_delivery', 'error',
                'CONFIG_PACKAGE_FORBIDDEN_LITERAL',
                '配置包模块不得引用禁入表: %s' % ','.join(hits),
                file=rel, tables=hits))

    # AI-L8 发布列车契约 owner：文件存在且词表只允许在 owner 声明
    release_owner_rel = 'meta/core/release_train_contract.py'
    if not (root / release_owner_rel).exists():
        findings.append(_finding(
            'layered_delivery', 'error', 'RELEASE_TRAIN_OWNER_MISSING',
            '发布列车契约 owner 缺失: %s' % release_owner_rel,
            file=release_owner_rel))
    else:
        release_vocab_re = re.compile(
            r'^\s*(MIGRATION_PHASES|RELEASE_MIGRATION_PHASES|'
            r'RELEASE_FEATURE_FLAGS|FEATURE_FLAG_STATES)\s*[:=]', re.M)
        for path in _iter_scan_python_files(
                root, ('meta/core', 'meta/services', 'meta/tools')):
            rel = path.relative_to(root).as_posix()
            if rel == release_owner_rel:
                continue
            try:
                text = path.read_text(encoding='utf-8')
            except Exception:  # noqa: BLE001
                continue
            if release_vocab_re.search(text):
                findings.append(_finding(
                    'layered_delivery', 'error', 'RELEASE_TRAIN_VOCAB_DUPLICATED',
                    '发布列车词表只允许在 %s 声明，禁止第二份: %s'
                    % (release_owner_rel, rel), file=rel))
    return findings


def _markdown_section(text: str, heading: str) -> str:
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.strip().startswith(heading):
            start = index + 1
            break
    if start is None:
        return ''
    collected: List[str] = []
    for line in lines[start:]:
        if line.startswith('### ') or line.startswith('## '):
            break
        collected.append(line)
    return '\n'.join(collected)


def _parse_doc_component_kinds(text: str) -> List[str]:
    section = _markdown_section(text, '### 3.2')
    kinds: List[str] = []
    for line in section.splitlines():
        match = re.match(r'^\|\s*`([a-z][a-z0-9_]*)`\s*\|', line)
        if match:
            kinds.append(match.group(1))
    return kinds


def _parse_doc_predicted_dispositions(text: str) -> List[str]:
    section = _markdown_section(text, '### 6.1')
    for line in section.splitlines():
        values = re.findall(r'`([a-z_]+)`（', line)
        if len(values) >= 2:
            return values
    return []


def _distinct_token_count(line: str, tokens: Tuple[str, ...]) -> int:
    return sum(
        1 for token in tokens
        if re.search(r'(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])'
                     % re.escape(token), line))


def audit_doc_ssot(
        project_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """AI-L10 文档/代码 SSOT 防漂移守卫（spec-layered-config-delivery §12）。"""
    findings: List[Dict[str, Any]] = []
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT
    spec_path = root / _LAYERED_SPEC_REL
    if not spec_path.exists():
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_SPEC_MISSING',
            '分层交付文档 SSOT 缺失: %s' % _LAYERED_SPEC_REL))
        return findings
    spec_text = spec_path.read_text(encoding='utf-8')
    kinds = tuple(_parse_doc_component_kinds(spec_text))
    dispositions = tuple(_parse_doc_predicted_dispositions(spec_text))
    if not kinds or not dispositions:
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_SPEC_PARSE_FAILED',
            '无法从 spec 解析 component 清单或 predicted_disposition 枚举',
            component_kind_count=len(kinds),
            disposition_count=len(dispositions)))
        return findings

    from meta.core import layered_delivery_contract as contract
    try:
        from meta.core import customizing_package as cp
        owner_kinds = tuple(cp.COMPONENT_KINDS)
        if owner_kinds != kinds:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_COMPONENT_OWNER_DIVERGE',
                'component registry owner 与 spec §3.2 不一致: owner=%r spec=%r'
                % (owner_kinds, kinds),
                file=contract.COMPONENT_REGISTRY_OWNER))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_COMPONENT_OWNER_MISSING',
            'component registry owner 不可用: %s' % exc,
            file=contract.COMPONENT_REGISTRY_OWNER))
    try:
        from meta.core import upgrade_preview_contract as preview
        owner_dispositions = tuple(preview.PREDICTED_DISPOSITIONS)
        if owner_dispositions != dispositions:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_DISPOSITION_OWNER_DIVERGE',
                'predicted_disposition owner 与 spec §6.1 不一致: owner=%r spec=%r'
                % (owner_dispositions, dispositions),
                file=contract.UPGRADE_PREVIEW_OWNER))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_DISPOSITION_OWNER_MISSING',
            'upgrade preview owner 不可用: %s' % exc,
            file=contract.UPGRADE_PREVIEW_OWNER))
    try:
        from meta.core import extension_package_contract as extension
        extension_vocab = {
            'package_type': tuple(extension.EXTENSION_PACKAGE_TYPES),
            'upgrade_mode': tuple(extension.UPGRADE_MODES),
            'delivery_mode': tuple(extension.DELIVERY_MODES),
            'artifact_kind': tuple(extension.ARTIFACT_KINDS),
        }
        missing_in_spec = []
        for name, values in extension_vocab.items():
            if not values or len(set(values)) != len(values):
                findings.append(_finding(
                    'doc_ssot', 'error', 'SSOT_EXTENSION_OWNER_INVALID',
                    'extension package owner 词表非法: %s=%r'
                    % (name, values),
                    file=contract.EXTENSION_PACKAGE_OWNER))
                continue
            for value in values:
                if value not in spec_text:
                    missing_in_spec.append('%s=%s' % (name, value))
        if missing_in_spec:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_EXTENSION_OWNER_DIVERGE',
                'extension package owner 枚举未在 spec 声明: %s'
                % ','.join(missing_in_spec),
                file=contract.EXTENSION_PACKAGE_OWNER))
        if 'extension_package_contract.py' not in spec_text:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_EXTENSION_OWNER_MISSING',
                'spec 未引用扩展包契约代码 owner extension_package_contract.py'))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_EXTENSION_OWNER_MISSING',
            'extension package owner 不可用: %s' % exc,
            file=contract.EXTENSION_PACKAGE_OWNER))

    kind_threshold = max(4, len(kinds) - 2)
    disposition_threshold = max(3, len(dispositions) - 2)
    bullet_kind_re = re.compile(
        r'^\s*[-*]\s*`?(%s)`?\s*[：:]?'
        % '|'.join(re.escape(kind) for kind in kinds))
    for rel in _DOC_SSOT_CONSUMERS:
        path = root / rel
        if not path.exists():
            continue
        lines = path.read_text(encoding='utf-8').splitlines()
        bullet_kinds = set()
        for line_no, line in enumerate(lines, start=1):
            kind_count = _distinct_token_count(line, kinds)
            if kind_count >= kind_threshold:
                findings.append(_finding(
                    'doc_ssot', 'error', 'SSOT_COMPONENT_LIST_DUPLICATED',
                    '消费文档不得复制完整 component 清单（见 spec §3.2）: %s:%d'
                    % (rel, line_no), file=rel, line=line_no,
                    kind_count=kind_count))
            if _distinct_token_count(line, dispositions) >= disposition_threshold:
                findings.append(_finding(
                    'doc_ssot', 'error', 'SSOT_DISPOSITION_DUPLICATED',
                    '消费文档不得复制 predicted_disposition 枚举（见 spec §6.1）: %s:%d'
                    % (rel, line_no), file=rel, line=line_no))
            if _distinct_token_count(line, _APPROVAL_ENV_TOKENS) >= 3:
                findings.append(_finding(
                    'doc_ssot', 'error', 'SSOT_APPROVAL_LIST_DUPLICATED',
                    '消费文档不得复制审批环境变量清单（见 release_gate.py）: %s:%d'
                    % (rel, line_no), file=rel, line=line_no))
            bullet = bullet_kind_re.match(line)
            if bullet:
                bullet_kinds.add(bullet.group(1))
        if len(bullet_kinds) >= max(4, len(kinds) - 2):
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_COMPONENT_LIST_DUPLICATED',
                '消费文档不得复制 component 封闭集合列表: %s' % rel, file=rel))

    # AI-L8 发布列车契约：spec 必须声明 owner 引用与迁移阶段/feature flag 词表
    try:
        from meta.core import release_train_contract as rt
        if not (root / rt.RELEASE_TRAIN_OWNER).exists():
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_RELEASE_TRAIN_OWNER_MISSING',
                '发布列车契约 owner 缺失: %s' % rt.RELEASE_TRAIN_OWNER,
                file=rt.RELEASE_TRAIN_OWNER))
        if 'release_train_contract.py' not in spec_text:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_RELEASE_TRAIN_OWNER_MISSING',
                'spec 未引用发布列车契约代码 owner release_train_contract.py'))
        missing_tokens: List[str] = []
        for token in (
                tuple(rt.MIGRATION_PHASES)
                + tuple(rt.RELEASE_FEATURE_FLAGS)
                + (rt.FEATURE_FLAG_TABLE,)):
            if token not in spec_text:
                missing_tokens.append(token)
        if missing_tokens:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_RELEASE_TRAIN_OWNER_DIVERGE',
                '发布列车 owner 词表未在 spec 声明: %s'
                % ','.join(missing_tokens),
                file=rt.RELEASE_TRAIN_OWNER))
        frame_schema = root / 'meta' / 'schemas' / (
            rt.FEATURE_FLAG_TABLE + '.yaml')
        if not frame_schema.exists():
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_RELEASE_TRAIN_SCHEMA_MISSING',
                'feature flag 覆盖表元数据缺失: %s' % frame_schema.name,
                file=rt.RELEASE_TRAIN_OWNER))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_RELEASE_TRAIN_OWNER_MISSING',
            '发布列车契约 owner 不可用: %s' % exc,
            file='meta/core/release_train_contract.py'))

    release_gate = root / 'tools' / 'lib' / 'release_gate.py'
    if not release_gate.exists():
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_APPROVAL_OWNER_MISSING',
            '审批门禁 owner 缺失: tools/lib/release_gate.py'))
    elif 'release_gate.py' not in spec_text:
        findings.append(_finding(
            'doc_ssot', 'error', 'SSOT_APPROVAL_OWNER_MISSING',
            'spec 未引用审批门禁代码 owner release_gate.py'))

    for path in _iter_scan_python_files(
            root, ('meta/core', 'meta/services', 'meta/tools', 'meta/api')):
        rel = path.relative_to(root).as_posix()
        if rel == contract.COMPONENT_REGISTRY_OWNER:
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except Exception:  # noqa: BLE001
            continue
        if sum(1 for kind in kinds if kind in text) < kind_threshold:
            continue
        try:
            constants = _non_docstring_string_constants(text)
        except Exception:  # noqa: BLE001
            continue
        present = {value for value in constants if value in kinds}
        if len(present) >= kind_threshold:
            findings.append(_finding(
                'doc_ssot', 'error', 'SSOT_CODE_COMPONENT_LIST_DUPLICATED',
                '生产代码不得另建第二份 component 清单（等待 CD-4 owner registry）: %s'
                % rel, file=rel))
    return findings


@lru_cache(maxsize=8)
def _schema_by_table_for(needed_tables: Tuple[str, ...]) -> Dict[str, str]:
    """按需用原文表格名定位 schema 文件名，避免为全部 schema 做 YAML 解析。"""
    from meta.core import schema_metadata as sm
    mapping: Dict[str, str] = {}
    if not needed_tables:
        return mapping
    patterns = {
        table: re.compile(r'^table_name:\s*%s\s*$' % re.escape(table), re.M)
        for table in needed_tables
    }
    for path in sorted(sm.SCHEMA_DIR.glob('*.yaml')):
        try:
            text = path.read_text(encoding='utf-8')
        except Exception:  # noqa: BLE001
            continue
        for table, pattern in patterns.items():
            if table not in mapping and pattern.search(text):
                mapping[table] = path.stem
        if len(mapping) == len(patterns):
            break
    return mapping


def audit_metadata_driven(
        project_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """AI-L11 元数据模型驱动守卫（spec-layered-config-delivery §13）。"""
    from meta.core import layered_delivery_contract as contract
    from meta.core import schema_metadata as sm
    from meta.core import rule_package as rp
    from meta.core.rule_targets import RULE_TARGETS

    findings: List[Dict[str, Any]] = []
    needed_tables = tuple(sorted({
        str(spec.get('table') or '')
        for spec in RULE_TARGETS.values()
        if isinstance(spec, dict) and spec.get('table')
        and not spec.get('schema')
    } - {''}))
    table_map = _schema_by_table_for(needed_tables)

    for schema_name in _REQUIRED_METADATA_SCHEMAS:
        if not (sm.SCHEMA_DIR / f'{schema_name}.yaml').exists():
            findings.append(_finding(
                'metadata_driven', 'error', 'METADATA_SCHEMA_MISSING',
                '分层交付依赖的 schema 元数据缺失: %s' % schema_name,
                schema=schema_name))

    for target, spec in sorted(RULE_TARGETS.items()):
        if not isinstance(spec, dict):
            continue
        schema_name = str(spec.get('schema') or table_map.get(
            str(spec.get('table') or '')) or '')
        if not schema_name:
            findings.append(_finding(
                'metadata_driven', 'error', 'METADATA_TARGET_SCHEMA_MISSING',
                'RULE_TARGETS 目标 %s 无 schema 元数据来源（table=%s）'
                % (target, spec.get('table')), target=target))
            continue
        try:
            field_map = sm.schema_field_map(schema_name)
        except Exception as exc:  # noqa: BLE001
            findings.append(_finding(
                'metadata_driven', 'error', 'METADATA_SCHEMA_LOAD_FAILED',
                'schema 元数据加载失败 %s: %s' % (schema_name, exc),
                target=target, schema=schema_name))
            continue
        allowed = set(field_map)
        allowed.update(
            str((meta or {}).get('db_column') or field_id)
            for field_id, meta in field_map.items())
        referenced: List[str] = []
        for key in ('key_fields', 'value_fields', 'required'):
            referenced.extend(str(item) for item in (spec.get(key) or ()))
        unknown = sorted({item for item in referenced if item not in allowed})
        if unknown:
            findings.append(_finding(
                'metadata_driven', 'error',
                'METADATA_RULE_TARGET_FIELD_UNKNOWN',
                'RULE_TARGETS 目标 %s 引用了 schema %s 不存在的字段: %s'
                % (target, schema_name, ','.join(unknown)),
                target=target, schema=schema_name, fields=unknown))
        derived = sm.derive_rule_target_fields(schema_name)
        legacy_schema_targets = (
            'control_parameter_value', 'line_type_assignment',
            'contract_clause_rule',
        )
        if derived is None and target in legacy_schema_targets:
            findings.append(_finding(
                'metadata_driven', 'error',
                'METADATA_RULE_TARGET_NOT_DERIVED',
                'RULE_TARGETS 目标 %s 缺少 schema semantics.rule_target 声明'
                % target, target=target, schema=schema_name))
        elif derived is not None:
            for key in ('key_fields', 'value_fields', 'required'):
                if tuple(spec.get(key) or ()) != derived[key]:
                    findings.append(_finding(
                        'metadata_driven', 'error',
                        'METADATA_RULE_TARGET_NOT_DERIVED',
                        'RULE_TARGETS 目标 %s.%s 未由 schema 元数据派生'
                        % (target, key),
                        target=target, schema=schema_name, key=key))

    if 'doc_flow_rule' in set(rp.PACKAGE_COMPONENT_TARGETS or ()):
        findings.append(_finding(
            'metadata_driven', 'error', 'METADATA_TARGET_SCHEMA_MISSING',
            'doc_flow_rule 不得进入 rule_model 包目标', target='doc_flow_rule'))

    try:
        from meta.core import customizing_package as cp
        registry = cp.component_registry()
        fresh = cp.build_component_registry()
        for kind in cp.COMPONENT_KINDS:
            current_entry = registry.get(kind) or {}
            fresh_entry = fresh.get(kind) or {}
            if (current_entry.get('export_fields')
                    != fresh_entry.get('export_fields')):
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_COMPONENT_EXPORT_DRIFT',
                    'component %s 导出字段与 schema 元数据派生不一致' % kind,
                    component=kind))
            for schema_name, entity in (
                    current_entry.get('entities') or {}).items():
                expected = cp.derive_export_fields(schema_name)
                if tuple(entity.get('export_fields') or ()) != expected:
                    findings.append(_finding(
                        'metadata_driven', 'error',
                        'METADATA_COMPONENT_EXPORT_DRIFT',
                        'component %s/%s export_fields 未由 schema 元数据派生'
                        % (kind, schema_name),
                        component=kind, schema=schema_name))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_driven', 'error',
            'METADATA_COMPONENT_REGISTRY_FAILED',
            'component registry 元数据校验失败: %s' % exc))

    for schema_name, task in sorted(contract.KNOWN_METADATA_DEBT.items()):
        path = sm.SCHEMA_DIR / f'{schema_name}.yaml'
        if not path.exists():
            findings.append(_finding(
                'metadata_driven', 'info', 'METADATA_SCHEMA_DEBT',
                '%s 尚未迁入 meta/schemas（已知债务，由 %s 处理）'
                % (schema_name, task), schema=schema_name, task=task))
        elif 'tenant_id' not in sm.schema_field_names(schema_name):
            findings.append(_finding(
                'metadata_driven', 'error', 'METADATA_DEBT_UNRESOLVED',
                '%s 已迁入 schema 但缺少 tenant_id（%s）' % (schema_name, task),
                schema=schema_name, task=task))

    findings.extend(_audit_cd6c_metadata_guards(project_root))
    return findings


def _audit_cd6c_metadata_guards(
        project_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """CD-6c：属性 provenance/账本契约/组件适配器的 SSOT 漂移守卫。"""
    from meta.core import schema_metadata as sm

    findings: List[Dict[str, Any]] = []
    # 1) attribute_origin owner ↔ 三张属性 schema
    try:
        from meta.core import attribute_origin as ao
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_driven', 'error', 'METADATA_PROVENANCE_OWNER_FAILED',
            'attribute_origin owner 导入失败: %s' % exc))
        ao = None
    if ao is not None:
        for schema_name in ('attribute_definition', 'attribute_scope',
                            'item_group_attributes'):
            if not (sm.SCHEMA_DIR / f'{schema_name}.yaml').exists():
                continue
            try:
                doc = sm.load_schema_document(schema_name)
                field_map = sm.schema_field_map(schema_name)
            except Exception as exc:  # noqa: BLE001
                findings.append(_finding(
                    'metadata_driven', 'error', 'METADATA_SCHEMA_LOAD_FAILED',
                    'schema 元数据加载失败 %s: %s' % (schema_name, exc),
                    schema=schema_name))
                continue
            for field_id in ao.PROVENANCE_FIELDS:
                if field_id not in field_map:
                    findings.append(_finding(
                        'metadata_driven', 'error',
                        'METADATA_PROVENANCE_FIELD_MISSING',
                        '%s 缺少 provenance 字段 %s（owner: attribute_origin）'
                        % (schema_name, field_id),
                        schema=schema_name, field=field_id))
            from meta.core.identity_contract import canonical_business_key
            business_key = canonical_business_key(doc)
            for key in ('origin', 'source_package_code'):
                if key not in business_key:
                    findings.append(_finding(
                        'metadata_driven', 'error',
                        'METADATA_PROVENANCE_KEY_MISSING',
                        '%s 业务键缺少 provenance 维度 %s'
                        % (schema_name, key),
                        schema=schema_name, key=key))
            unique_indexes = [
                idx for idx in (doc.get('indexes') or [])
                if isinstance(idx, dict) and idx.get('unique')]
            if not any(
                    {'origin', 'source_package_code'}
                    <= set(idx.get('fields') or ())
                    for idx in unique_indexes):
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_PROVENANCE_KEY_MISSING',
                    '%s 唯一索引未覆盖 origin/source_package_code'
                    % schema_name, schema=schema_name))
            if sm.schema_enum_values(schema_name, 'origin'):
                findings.append(_finding(
                    'metadata_driven', 'error', 'METADATA_OWNER_ENUM_DUPLICATED',
                    '%s.origin 不得写 enum_values（枚举 owner: attribute_origin）'
                    % schema_name, schema=schema_name, field='origin'))

    # 2) package_delivery_contract owner ↔ package_deployments schema
    try:
        from tools.lib import package_delivery_contract as pdc
        from meta.core import schema_generator as sg
        schema_name = 'package_deployments'
        if not (sm.SCHEMA_DIR / f'{schema_name}.yaml').exists():
            findings.append(_finding(
                'metadata_driven', 'error', 'METADATA_SCHEMA_MISSING',
                '分层交付依赖的 schema 元数据缺失: %s' % schema_name,
                schema=schema_name))
        else:
            field_map = sm.schema_field_map(schema_name)
            missing = [
                field for field in pdc.PACKAGE_LEDGER_REQUIRED_FIELDS
                if field not in field_map]
            if missing:
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_PACKAGE_LEDGER_DRIFT',
                    'package_deployments 缺少账本契约必填字段: %s'
                    % ','.join(missing), schema=schema_name))
            for owner_field in ('status', 'package_type'):
                if sm.schema_enum_values(schema_name, owner_field):
                    findings.append(_finding(
                        'metadata_driven', 'error',
                        'METADATA_OWNER_ENUM_DUPLICATED',
                        '%s.%s 不得写 enum_values（词表 owner: '
                        'package_delivery_contract）'
                        % (schema_name, owner_field),
                        schema=schema_name, field=owner_field))
            default_status = sm.schema_field_defaults(schema_name).get('status')
            if default_status and str(default_status) not in \
                    pdc.PACKAGE_LEDGER_STATUSES:
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_PACKAGE_LEDGER_DRIFT',
                    'package_deployments.status 默认值 %r 不在 owner 状态集合'
                    % default_status, schema=schema_name))
        if pdc.PACKAGE_LEDGER_TABLE not in getattr(
                sg, 'RUNTIME_MANAGED_TABLES', frozenset()):
            findings.append(_finding(
                'metadata_driven', 'error',
                'METADATA_RUNTIME_TABLE_UNREGISTERED',
                '%s 未登记 RUNTIME_MANAGED_TABLES'
                % pdc.PACKAGE_LEDGER_TABLE))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_driven', 'error',
            'METADATA_PACKAGE_LEDGER_OWNER_FAILED',
            'package_delivery_contract owner 校验失败: %s' % exc))

    # 2b) AI-L6r/AI-L8 运行期表 owner ↔ schema 漂移守卫
    try:
        from meta.core import extension_package_contract as epc
        from meta.core import release_train_contract as rtc
        from meta.core import schema_generator as sg

        runtime_schemas = (
            {
                'schema': epc.INSTALLATION_TABLE,
                'fields': epc.INSTALLATION_FIELDS,
                'states': epc.INSTALLATION_STATUSES,
                'default_field': 'status',
                'enum_guard_fields': ('status', 'package_type'),
                'business_key': ('tenant_id',) + tuple(
                    epc.INSTALLATION_KEY_FIELDS),
                'owner': 'extension_package_contract',
            },
            {
                'schema': rtc.FEATURE_FLAG_TABLE,
                'fields': rtc.FEATURE_FLAG_FIELDS,
                'states': rtc.FEATURE_FLAG_STATES,
                'default_field': 'state',
                'enum_guard_fields': ('state',),
                'business_key': ('flag_name',),
                'owner': 'release_train_contract',
            },
        )
        for spec in runtime_schemas:
            schema_name = spec['schema']
            if not (sm.SCHEMA_DIR / (schema_name + '.yaml')).exists():
                findings.append(_finding(
                    'metadata_driven', 'error', 'METADATA_SCHEMA_MISSING',
                    '运行期 schema 元数据缺失: %s' % schema_name,
                    schema=schema_name))
                continue
            field_map = sm.schema_field_map(schema_name)
            missing = [
                field for field in spec['fields'] if field not in field_map]
            if missing:
                findings.append(_finding(
                    'metadata_driven', 'error', 'METADATA_RUNTIME_TABLE_DRIFT',
                    '%s 缺少 owner(%s) 声明字段: %s'
                    % (schema_name, spec['owner'], ','.join(missing)),
                    schema=schema_name))
            for owner_field in spec['enum_guard_fields']:
                if sm.schema_enum_values(schema_name, owner_field):
                    findings.append(_finding(
                        'metadata_driven', 'error', 'METADATA_OWNER_ENUM_DUPLICATED',
                        '%s.%s 不得写 enum_values（词表 owner: %s）'
                        % (schema_name, owner_field, spec['owner']),
                        schema=schema_name, field=owner_field))
            default_val = sm.schema_field_defaults(schema_name).get(
                spec['default_field'])
            if default_val is not None and str(default_val) not in spec['states']:
                findings.append(_finding(
                    'metadata_driven', 'error', 'METADATA_RUNTIME_TABLE_DRIFT',
                    '%s.%s 默认值 %r 不在 owner(%s) 状态集合'
                    % (schema_name, spec['default_field'], default_val,
                       spec['owner']),
                    schema=schema_name, field=spec['default_field']))
            doc = sm.load_schema_document(schema_name)
            from meta.core.identity_contract import canonical_business_key
            business_key = set(canonical_business_key(doc))
            missing_key = [
                key for key in spec['business_key'] if key not in business_key]
            if missing_key:
                findings.append(_finding(
                    'metadata_driven', 'error', 'METADATA_RUNTIME_TABLE_DRIFT',
                    '%s 业务键缺少维度 %s（owner: %s）'
                    % (schema_name, ','.join(missing_key), spec['owner']),
                    schema=schema_name))
            if schema_name not in getattr(
                    sg, 'RUNTIME_MANAGED_TABLES', frozenset()):
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_RUNTIME_TABLE_UNREGISTERED',
                    '%s 未登记 RUNTIME_MANAGED_TABLES' % schema_name,
                    schema=schema_name))
        for flag_name, definition in rtc.RELEASE_FEATURE_FLAGS.items():
            if definition.get('default') is not False:
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_RELEASE_FLAG_DEFAULT_NOT_CLOSED',
                    'feature flag %s 默认值必须关闭（fail-closed）'
                    % flag_name, flag=flag_name))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_driven', 'error', 'METADATA_RUNTIME_TABLE_OWNER_FAILED',
            '运行期表 owner 元数据守卫失败: %s' % exc))

    # 3) component kinds ↔ 运行时适配器方法/字段派生守卫
    try:
        from meta.core import customizing_package as cp
        root = Path(project_root) if project_root is not None else _PROJECT_ROOT
        service_path = (
            root / 'meta' / 'services' / 'rule_package_delivery_service.py')
        if not service_path.exists():
            findings.append(_finding(
                'metadata_driven', 'error',
                'METADATA_COMPONENT_ADAPTER_MISSING',
                '包交付服务源码缺失: %s' % service_path))
        else:
            source = service_path.read_text(encoding='utf-8')
            tree = ast.parse(source)
            methods: Dict[str, Any] = {}
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and \
                        node.name == 'RulePackageDeliveryService':
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef,
                                             ast.AsyncFunctionDef)):
                            methods[item.name] = item
            fields_by_kind: Dict[str, set] = {}
            for kind in cp.COMPONENT_KINDS:
                try:
                    spec = cp.component_spec(kind) or {}
                except Exception:  # noqa: BLE001
                    spec = {}
                field_set = set()
                for ent in (spec.get('entities') or {}).values():
                    field_set.update(ent.get('export_fields') or ())
                    field_set.update(ent.get('key_fields') or ())
                fields_by_kind[kind] = field_set
            for kind in cp.COMPONENT_KINDS:
                method_name = '_apply_%s_row' % kind
                method = methods.get(method_name)
                if method is None:
                    findings.append(_finding(
                        'metadata_driven', 'error',
                        'METADATA_COMPONENT_ADAPTER_MISSING',
                        'component %s 缺少运行时适配器方法 %s'
                        % (kind, method_name), component=kind))
                    continue
                field_set = fields_by_kind.get(kind) or set()
                for node in ast.walk(method):
                    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
                        continue
                    values = [
                        elt.value for elt in node.elts
                        if isinstance(elt, ast.Constant)
                        and isinstance(elt.value, str)]
                    if len(values) >= 2 and len(values) == len(node.elts) \
                            and field_set \
                            and all(value in field_set for value in values):
                        findings.append(_finding(
                            'metadata_driven', 'error',
                            'METADATA_ADAPTER_FIELDS_HARDCODED',
                            'component %s 适配器硬编码字段清单: %s'
                            % (kind, values),
                            component=kind, line=getattr(node, 'lineno', None)))
                        break
            helper = methods.get('_attribute_export_fields')
            helper_src = ast.get_source_segment(source, helper) \
                if helper is not None else ''
            if not helper_src or 'component_spec' not in helper_src \
                    or 'export_fields' not in helper_src:
                findings.append(_finding(
                    'metadata_driven', 'error',
                    'METADATA_ADAPTER_FIELDS_HARDCODED',
                    '属性适配器缺少 _attribute_export_fields 派生 helper'))
            else:
                for name in ('_apply_attribute_definition_row',
                             '_apply_attribute_scope_row',
                             '_apply_item_group_attribute_row'):
                    node = methods.get(name)
                    seg = ast.get_source_segment(source, node) \
                        if node is not None else ''
                    if not seg or '_attribute_export_fields' not in seg:
                        findings.append(_finding(
                            'metadata_driven', 'error',
                            'METADATA_ADAPTER_FIELDS_HARDCODED',
                            '%s 未通过 _attribute_export_fields 派生字段'
                            % name))
    except Exception as exc:  # noqa: BLE001
        findings.append(_finding(
            'metadata_driven', 'error',
            'METADATA_COMPONENT_ADAPTER_CHECK_FAILED',
            'component 适配器元数据守卫失败: %s' % exc))
    return findings


def audit_extension_governance(
        project_root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """AI-L5 扩展治理守卫：禁止动态求值/脚本载荷，校验兼容矩阵登记。"""
    from meta.core import rule_extensions as rex

    findings: List[Dict[str, Any]] = []
    root = Path(project_root) if project_root is not None else _PROJECT_ROOT
    target = root / 'meta' / 'core' / 'rule_extensions.py'
    if not target.exists():
        return [_finding(
            'extension_governance', 'error', 'EXTENSION_OWNER_MISSING',
            '扩展治理 owner 缺失: meta/core/rule_extensions.py')]
    try:
        tree = ast.parse(target.read_text(encoding='utf-8'))
    except Exception as exc:  # noqa: BLE001
        return [_finding(
            'extension_governance', 'error', 'EXTENSION_OWNER_UNREADABLE',
            '扩展治理 owner 无法解析: %s' % exc)]
    forbidden_calls = {'eval', 'exec', 'compile', '__import__'}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name) and func.id in forbidden_calls:
            name = func.id
        elif isinstance(func, ast.Attribute) and func.attr in {'eval', 'exec'}:
            name = func.attr
        else:
            continue
        findings.append(_finding(
            'extension_governance', 'error',
            'EXTENSION_SCRIPT_EVAL_FORBIDDEN',
            '扩展注册表禁止动态求值/执行调用: %s (line %d)'
            % (name, node.lineno), line=node.lineno))
    if not getattr(rex, 'HOOK_CONTRACT_VERSIONS', None):
        findings.append(_finding(
            'extension_governance', 'error',
            'EXTENSION_COMPAT_MATRIX_MISSING',
            '扩展 hook 版本兼容矩阵未登记（HOOK_CONTRACT_VERSIONS）'))
    if not getattr(rex, 'SCRIPT_PAYLOAD_KEYS', None):
        findings.append(_finding(
            'extension_governance', 'error', 'EXTENSION_SCRIPT_GUARD_MISSING',
            '扩展脚本载荷拒绝集合未登记（SCRIPT_PAYLOAD_KEYS）'))
    return findings


_CHECKS = {
    'fact_catalog': audit_fact_catalog,
    'capabilities': audit_capabilities,
    'explain_decision': audit_explain_decision,
    'overlap': audit_overlap,
    'decision_runtime': audit_decision_runtime,
    'frontend_operators': audit_frontend_operators,
    'metadata_consistency': audit_metadata_consistency,
    'decision_variants': audit_decision_variants,
    'customizing': audit_customizing_convergence,
    'layered_delivery': audit_layered_delivery,
    'doc_ssot': audit_doc_ssot,
    'metadata_driven': audit_metadata_driven,
    'extension_governance': audit_extension_governance,
}


def _capability_matrix_artifact() -> List[Dict[str, Any]]:
    from meta.core.rule_scenarios import SCENARIOS, source_capabilities

    matrix: List[Dict[str, Any]] = []
    for spec in SCENARIOS:
        matrix.append({
            'kind': 'scenario',
            'name': spec.scenario,
            'instrumented': bool(spec.instrumented),
            'explain': bool(spec.explain_supported),
            'simulate': bool(spec.simulate_supported),
            'reason': spec.explain_reason or spec.simulate_reason or '',
        })
    for source, cap in sorted(source_capabilities().items()):
        matrix.append({
            'kind': 'source',
            'name': source,
            'instrumented': bool(cap.get('instrumented')),
            'explain': cap.get('explain_status') == 'supported',
            'simulate': cap.get('simulate_status') == 'supported',
            'reason': cap.get('explain_reason') or cap.get('simulate_reason') or '',
        })
    return matrix


def _decision_table_vectors() -> List[Dict[str, Any]]:
    """为 active 决策表生成行级边界向量（输入 → hit/miss）；无表返回 []。"""
    vectors: List[Dict[str, Any]] = []
    try:
        from meta.core.datasource import get_platform_data_source
        from meta.core.decision_table_compiler import evaluate_table
        from meta.services.decision_table_service import DecisionTableService

        ds = get_platform_data_source()
        service = DecisionTableService(data_source=ds)
        for row in service.list_tables(status='active'):
            code = str(row.get('code') or '')
            if not code:
                continue
            try:
                compiled = service.get_compiled(code)
            except Exception:  # noqa: BLE001
                continue
            for entry in compiled.get('entries') or []:
                if not entry.get('is_enabled', True):
                    continue
                condition = entry.get('condition') or {}
                if not isinstance(condition, dict) or not condition.get('field'):
                    continue
                field_id = condition.get('field')
                op = condition.get('op')
                value = condition.get('value')
                probes = [value]
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    if op in ('ge', 'le'):
                        probes = [value, value - 1]
                    elif op in ('gt', 'lt'):
                        probes = [value, value + 1]
                for probe in probes:
                    record = {str(field_id): probe}
                    try:
                        result = evaluate_table(compiled, record)
                        hit = any(
                            candidate.get('seq') == entry.get('seq')
                            and candidate.get('hit')
                            for candidate in result.get('candidates') or [])
                        expected = 'hit' if hit else 'miss'
                    except Exception as exc:  # noqa: BLE001
                        expected = 'error:%s' % getattr(exc, 'code', 'evaluation')
                    vectors.append({
                        'table_code': code,
                        'entry_seq': entry.get('seq'),
                        'input': record,
                        'expected': expected,
                        'condition_json': entry.get('condition_json'),
                        'output_json': entry.get('output_json'),
                    })
    except Exception:  # noqa: BLE001 - 旧库 / 未迁移时无向量
        return []
    return vectors


def _counts_artifact() -> Dict[str, Any]:
    from meta.core.models import registry
    from meta.core.rule_scenarios import SOURCES
    from meta.services.rule_catalog_service import _ADAPTERS

    objects = [obj for obj in registry.all()]
    rules = [rule for obj in objects for rule in (getattr(obj, 'rules', None) or [])]
    missing_governance = sum(
        1 for rule in rules
        if not str(getattr(rule, 'hit_policy', '') or '').strip())
    return {
        'objects': len(objects),
        'rules': len(rules),
        'missing_governance_fields': missing_governance,
        'unmapped_carriers': sorted(
            source for source in SOURCES if source not in _ADAPTERS),
    }


def run_audit(checks: List[str]) -> Dict[str, Any]:
    _load_registry()
    selected = checks or list(_CHECKS)
    findings: List[Dict[str, Any]] = []
    for name in selected:
        func = _CHECKS.get(name)
        if func is None:
            findings.append(_finding(
                'audit', 'error', 'CHECK_UNKNOWN', '未知检查项: %s' % name))
            continue
        findings.extend(func())
    errors = [item for item in findings if item.get('level') == 'error']
    warnings = [item for item in findings if item.get('level') == 'warning']
    return {
        'ok': not errors,
        'checks': selected,
        'findings': findings,
        'summary': {
            'error_count': len(errors),
            'warning_count': len(warnings),
            'info_count': len(findings) - len(errors) - len(warnings),
        },
        # spec §9.6 建议 JSON 结构（证据字段，不自动改配置）
        'overlaps': collect_overlaps(),
        'capability_matrix': _capability_matrix_artifact(),
        'decision_table_vectors': _decision_table_vectors(),
        'counts': _counts_artifact(),
    }


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='规则模型审计工具')
    parser.add_argument('--checks', default='',
                        help='逗号分隔检查项；省略=全部')
    parser.add_argument('--out', default='',
                        help='JSON 报告输出路径')
    parser.add_argument('--json', default='',
                        help='同 --out（JSON 报告路径）')
    parser.add_argument('--strict', action='store_true',
                        help='warning 也视为失败')
    args = parser.parse_args(argv)

    checks = [item.strip() for item in args.checks.split(',') if item.strip()]
    report = run_audit(checks)
    text = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)
    out_path = args.out or args.json
    if out_path:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    else:
        print(text)
    if not report['ok']:
        return 1
    if args.strict and report['summary']['warning_count'] > 0:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
