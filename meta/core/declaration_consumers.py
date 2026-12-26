# -*- coding: utf-8 -*-
"""[C1 2026-11-21] 声明键 → 消费者登记表。

目的：防止「新增一个 YAML 键，但没有任何代码读它」——这类键永远不会生效，
却让人误以为能力已声明。`declaration_schema.KNOWN_KEYS` 里的每个键都必须能
在这里找到消费者，否则测试失败。

查找顺序：`<kind>.<key>` → `<kind>.*` → `<kind>`。
`DOCUMENTATION_ONLY` 是显式豁免的「仅用于评审/审计注释」键；
`PLANNED` 是已登记但消费方尚未落地的键（实施期结束后必须清空）。
"""
from __future__ import annotations

import logging
from typing import Dict, List, Tuple

from meta.core.declaration_schema import KNOWN_KEYS

logger = logging.getLogger(__name__)

#: 仅作人类可读说明、无运行期消费者的键（显式豁免，不允许匿名存在）。
DOCUMENTATION_ONLY = frozenset({
    'doc_effect.reversal_waiver',
})

#: 已登记、消费方在后续批次落地的键；实施完成后必须移出本集合。
PLANNED: Dict[str, str] = {}

CONSUMERS: Dict[str, Tuple[str, ...]] = {
    # ── 对象顶层 ──────────────────────────────────────────────────────
    'bo': ('meta.core.yaml_loader.parse_meta_object',),
    # [tenant-bo M1] 视图别名基对象/基表声明（identity_contract 校验绑定）
    'bo.base_object': ('meta.core.identity_contract.view_base_binding',),
    'bo.base_table': ('meta.core.identity_contract.view_base_binding',),
    # [DP-06 2026-11-22] API 动作声明契约（id 唯一、crud 的 method/path）
    'bo.actions': ('meta.core.api_action_contract.check_actions',),
    # [P2-M1 2026-11-22] 动作运行期声明（handler / 治理 / schema → 注册表）
    'bo.action_runtime': ('meta.core.action_runtime_loader.load_declarations',),
    # [P3-2 2026-11-23] 状态迁移声明（from + action → to → 引擎索引）
    'bo.transitions': ('meta.core.transition_engine.load_transitions',),
    # [P4-5c 2026-11-23] 状态机变体：同 (from, action) 多声明按判别字段选边
    'bo.transitions.applies_when': (
        'meta.core.transition_engine.select_transition',
    ),
    'bo.doc_flow': (
        'meta.core.doc_flow_registry.build',
    ),

    # ── document（单据六件套）─────────────────────────────────────────
    # [C1 加固 2026-11-21] 子键显式登记：只靠 `document` 兜底等于「解析即消费」，
    # 写错或无人读的键看不出来。以下 4 个键逐个指向真实调用点。
    'document.number_field': (
        'meta.services.document_number_service.resolve_document_numbering',
        'meta.services.print_template_service.default_template_source',
    ),
    'document.business_date_field': (
        'meta.services.document_number_service.resolve_document_numbering',
    ),
    'document.state_field': (
        'meta.core.action_executor._document_posting_entry',
        'meta.core.ui_view_derivation._status_block',
    ),  # [MD-META-02] 清理失效符号 meta.services.action_executor._enters_posting_state
    # 仅存量工具（过账锁定字段矩阵）读取；运行期尚无类型派生实现（A5 缺口留档）。
    'document.document_type_field': (
        'meta.tools.gen_state_field_matrix',
    ),
    'document': ('meta.core.yaml_loader.parse_document_profile',),
    'document.posting_state': (
        'meta.services.document_invariants.readonly_fields',
    ),
    'document.snapshot_fields': ('meta.services.document_invariants.readonly_fields',),
    'document.numbering': (
        'meta.services.document_number_service.resolve_document_numbering',),
    'document.line_object': ('meta.core.yaml_loader.validate_document_profiles',),
    'document.line_parent_field': ('meta.core.yaml_loader.validate_document_profiles',),
    'document.line_sequence_field': ('meta.core.yaml_loader.validate_document_profiles',),
    'document.reversal_profile': ('meta.core.reversal_orchestrator.resolve_profile',),
    # [P6-B4 2026-12-12] 行序号步长：LineItems 读声明 + line_sequence 单一入口
    'document.line_sequence': (
        'meta.core.line_items.LineItems.__init__',
        'meta.core.line_sequence.next_line_no',
    ),

    # ── [B7 2026-12-15] 取号/删除策略/审批/PII 嵌套声明 ──────────────
    'numbering': (
        'meta.services.document_number_service._read_numbering',
    ),
    'deletion_policy': (
        'meta.core.interceptors.cascade_interceptor',
        'meta.core.reference_restrict_checker',
    ),
    'deletion_policy.target': (
        'meta.core.interceptors.cascade_interceptor',
        'meta.core.reference_restrict_checker',
    ),
    'approval': ('meta.core.approval_meta_loader.get_approval_meta',),
    'semantics.pii': (
        'meta.core.yaml_loader.parse_semantics',
        'meta.core.pii_targets.get_targets',
        'meta.services.field_masking_service.mask_record',
    ),

    # ── concurrency（[P4-5a] 状态动作行版本）─────────────────────────
    'concurrency': ('meta.core.concurrency_policy.get_policy',),
    'concurrency.field': ('meta.core.concurrency_policy.get_policy',),
    'concurrency.strategy': ('meta.core.concurrency_policy.get_policy',),
    'concurrency.required': ('meta.core.concurrency_policy.get_policy',),

    # ── [SSC 2026-12-18] 通用共享服务中心域 Adapter 声明 ───────────────
    'shared_service': ('meta.services.shared_service_common.get_shared_service_profile',),

    # ── audit（[P4-5b] 审计声明）────────────────────────────────────
    'audit': ('meta.core.yaml_loader.parse_audit_config',),
    'audit.action': ('meta.core.yaml_loader.parse_audit_action_config',),
    'audit.history': ('meta.core.yaml_loader.parse_audit_config',),

    # ── states 列表项 ────────────────────────────────────────────────
    'state_item': ('meta.core.yaml_loader.parse_meta_object',),
    'guard_item': (
        'meta.core.yaml_loader._parse_guard_items',
        'meta.core.guard_registry',
        'meta.core.interceptors.declarative_guard_interceptor',
    ),
    # ── [DTBO-09 M5 2026-12-25] validation_guards（业务不变量登记）──────
    'bo.validation_guards': (
        'meta.core.yaml_loader.parse_validation_guards',
        'meta.core.rule_ids.collect_rule_entries',
    ),
    'validation_guard_item': (
        'meta.core.yaml_loader.parse_validation_guards',
    ),
    'validation_guard_item.id': (
        'meta.core.rule_ids.collect_rule_entries',
    ),
    'validation_guard_item.previous_ids': (
        'meta.core.rule_ids.collect_rule_entries',
    ),
    'validation_guard_item.handler': (
        'meta.tools.domain_tx_bo_gate._check_dtbo09',
    ),
    # ── [DTBO-14 2026-12-26] 数量守恒链注记（仅注记，不参与执行）────────
    'conservation_chain.chain': (
        'meta.core.declaration_schema._validate_conservation_chain',
        'meta.tools.domain_tx_bo_gate._check_dtbo14',
    ),
    'conservation_chain.op': (
        'meta.core.declaration_schema._validate_conservation_chain',
        'meta.tools.domain_tx_bo_gate._check_dtbo14',
    ),
    'conservation_chain.scope': (
        'meta.core.declaration_schema._validate_conservation_chain',
        'meta.tools.domain_tx_bo_gate._check_dtbo14',
    ),
    'conservation_chain.handler_ref': (
        'meta.core.declaration_schema._validate_conservation_chain',
        'meta.tools.domain_tx_bo_gate._check_dtbo14',
    ),
    'relation_item': (
        'meta.core.yaml_loader.parse_relation',
        'meta.core.schema_generator.SchemaGenerator._generate_foreign_key',
        'meta.tools.masterdata_relation_lint.lint_relations',
    ),
    'relation_item.enforcement': (
        'meta.core.yaml_loader.parse_relation',
        'meta.core.schema_generator.SchemaGenerator._generate_foreign_key',
        'meta.core.guard_registry.relation_target_exists',
        'meta.tools.masterdata_relation_lint.lint_relations',
    ),
    'relation_item.role_constraint': (
        'meta.core.guard_registry.relation_target_exists',
        'meta.tools.masterdata_relation_lint.lint_relations',
    ),
    'relation_item.target_constraint': (
        'meta.tools.masterdata_relation_lint.lint_relations',
    ),
    # [ORG-ALIGN-P0-1] 多态关系判别器（解析 + 契约校验 + 守卫）
    'relation_item.discriminator': (
        'meta.core.yaml_loader.parse_relation',
        'meta.core.relation_contract.validate_relation_local',
        'meta.core.guard_registry.relation_target_exists',
    ),
    'relation_discriminator': (
        'meta.core.relation_contract.validate_relation_local',
        'meta.core.guard_registry.relation_target_exists',
    ),
    'relation_item.merge_policy': (
        'meta.core.yaml_loader.parse_relation',
        'meta.tools.masterdata_relation_lint.lint_relations',
    ),
    # [MTD 2026-12-23] 关系引用性质（evidence_snapshot 结构约束单点在 relation_contract）
    'relation_item.reference_kind': (
        'meta.core.yaml_loader.parse_relation',
        'meta.core.relation_contract.validate_relation_local',
    ),
    'relation_item.merge_exempt_reason': (
        'meta.tools.masterdata_relation_lint.lint_relations',
    ),
    'relation_constraint': (
        'meta.tools.masterdata_relation_lint.lint_relations',
        'meta.core.guard_registry.relation_target_exists',
    ),
    'field_snapshot': (
        'meta.core.yaml_loader.parse_field',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.masterdata_relation_lint.lint_identity_contracts',
        'meta.services.masterdata_snapshot_service.load_snapshot_specs',
    ),
    # [MTD 2026-12-23] 字段只读快照失效策略与 TTL（D-MTD-08）
    'field_snapshot.invalidation': (
        'meta.core.yaml_loader.parse_snapshot_source',
        'meta.core.declaration_schema.validate_declaration',
        'meta.services.masterdata_snapshot_service.resolve_invalidation',
    ),
    'field_snapshot.ttl_seconds': (
        'meta.core.yaml_loader.parse_snapshot_source',
        'meta.core.declaration_schema.validate_declaration',
        'meta.services.masterdata_snapshot_service.MasterdataSnapshotService',
    ),
    # [OMC-M0 2026-12-22] 字段派生投影来源 + 对象生命周期 / 废弃声明
    'field_projection': (
        'meta.core.yaml_loader.parse_field',
        'meta.core.declaration_schema.validate_declaration',
    ),
    # [ORG-ALIGN-P0-5] 投影过滤条件（lint / 守卫 / parity 共用）
    'field_projection.canonical_filter': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.org_relation_contract.validate_org_relations',
    ),
    'object_lifecycle': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    'bo.lifecycle': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    'bo.deprecated': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    'bo.deprecated_since': (
        'meta.core.yaml_loader.parse_meta_object',
    ),
    'bo.deprecated_message': (
        'meta.core.yaml_loader.parse_meta_object',
    ),
    # [SSOT-G1 2026-12-22] 通用元数据键：退场登记 / parity / 写手归属
    'bo.legacy_registry': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.legacy_registry.collect_registry',
    ),
    'bo.parity_registry': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    'bo.write_owners': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    'legacy_registry': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.legacy_registry.collect_registry',
    ),
    'parity_registry': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    'write_owners': (
        'meta.core.yaml_loader.parse_meta_object',
        'meta.core.declaration_schema.validate_declaration',
    ),
    # [OMC-M2 2026-12-22] 字段级废弃/语义标签：解析 + 声明校验 + UI 语义拦截
    'field.deprecated': (
        'meta.core.yaml_loader.parse_field',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.validate_ui_view_config.validate_org_ui_semantics',
    ),
    'field.deprecated_since': (
        'meta.core.yaml_loader.parse_field',
    ),
    'field.deprecated_message': (
        'meta.core.yaml_loader.parse_field',
    ),
    'field.semantic_role': (
        'meta.core.yaml_loader.parse_field',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.validate_ui_view_config.validate_org_ui_semantics',
    ),
    # [REL-C 2026-12-23] 字段级引用豁免理由及治理元数据（唯一校验/台账入口）
    'field.relation_exempt_reason': (
        'meta.core.relation_contract.validate_relation_local',
        'meta.core.relation_contract.analyze_reference_coverage',
    ),
    'field.relation_exempt_owner': (
        'meta.core.relation_contract.validate_relation_local',
        'meta.core.exemption_registry.validate_registry',
    ),
    'field.relation_exempt_expiry': (
        'meta.core.relation_contract.validate_relation_local',
        'meta.core.exemption_registry.validate_registry',
    ),
    # [ITEM-LOC 2026-12-23] 字段多态位置引用 profile / 条件允许 / 条件形状
    'field.reference_profile': (
        'meta.core.yaml_loader.parse_field',
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.resolve_ref',
        'meta.core.item_location_contract.validate_item_location',
    ),
    'field.allowed_when': (
        'meta.core.yaml_loader.parse_field',
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.guard_registry.field_allowed_when',
        'meta.core.interceptors.declarative_guard_interceptor',
    ),
    'reference_profile.profile': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.normalize_ref',
        'meta.core.location_domain.resolve_ref',
    ),
    'reference_profile.when': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.match_condition',
        'meta.core.item_location_contract.validate_item_location',
    ),
    'field_condition.field': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.match_condition',
    ),
    'field_condition.value': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.match_condition',
    ),
    'field_condition.values': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.match_condition',
    ),
    'field_condition.exists': (
        'meta.core.declaration_schema.validate_declaration',
        'meta.core.location_domain.match_condition',
    ),

    # ── seeds（种子声明）─────────────────────────────────────────────
    'seeds': ('meta.core.seed_declaration.load_declarations',),
    'seeds.type_item': (
        'meta.core.seed_declaration.load_declarations',
        'meta.core.seed_generator.render_migration',
    ),
    'seeds.menus': (
        'meta.core.seed_declaration.load_declarations',
        'meta.core.seed_declaration.check_declaration',
    ),

    # ── defaults（默认值推导，DP-02）────────────────────────────────
    'bo.defaults': ('meta.core.defaults_resolver.apply_defaults',),
    'defaults.item': ('meta.core.defaults_resolver.apply_defaults',),

    # ── computed（计算字段，DP-04）──────────────────────────────────
    # [§23.8 改造 1] `from` 对象引用在加载期解析；解析失败 fail-closed。
    'bo.computed': (
        'meta.core.computed_fields.apply_computed',
        'meta.core.computed_fields.resolve_computed_sources',
    ),
    'computed.item': (
        'meta.core.computed_fields.apply_computed',
        'meta.core.computed_fields.resolve_computed_sources',
    ),
    # [§23.13 2026-11-29] 单表 AND 谓词：解析校验 → Python 过滤 / SQL 下推
    'computed.filter': (
        'meta.core.computed_fields.resolve_computed_filters',
        'meta.core.computed_fields.filter_sql',
    ),

    # ── validations（字段校验，DP-05）───────────────────────────────
    'bo.validations': ('meta.core.record_validations.validate_record',),
    'validations.item': ('meta.core.record_validations.validate_record',),

    # ── doc_effect（逆向声明）────────────────────────────────────────
    'doc_effect': (
        'meta.core.doc_effect_validator',
        'meta.core.reversal_orchestrator',
    ),
    'doc_effect.posting': (
        'meta.core.doc_effect_validator._validate_placeholders',
        'meta.core.reversal_orchestrator',
        'meta.core.posting_primitives.build_entries',
    ),
    'doc_effect.posting_item': (
        'meta.core.posting_primitives.build_entries',
        'meta.core.declaration_refs.validate_local',
    ),
    'doc_effect.faces_item': (
        'meta.services.reversal_primitives.PRIMITIVES',
        'meta.core.reversal_orchestrator',
    ),
    'doc_effect.reversal': (
        'meta.core.reversal_contract.get_all_profiles',
        'meta.core.reversal_contract.reversal_declaration',
        'meta.core.reversal_orchestrator',
    ),
    # [DTBO-05 2026-12-24] 委派对象档位元数据 + 档位边锚点条目
    'doc_effect.reversal_profile': (
        'meta.core.reversal_contract.get_all_profiles',
    ),
    'doc_effect.reversal_edge': (
        'meta.core.reversal_contract.validate_profile_fields',
    ),

    # [C2 2026-11-21 / TP-08] 池声明由 registry 汇总注册；加载期不再反查
    'doc_flow': (
        'meta.core.doc_flow_registry.build',
    ),
    'doc_flow.pool_item': (
        'meta.core.doc_flow_registry.build',
    ),

    # ── mastered_by（字段主控 / 合成顺序，MDM-P0）─────────────────────
    'bo.mastered_by': ('meta.core.master_data.resolve_field_conflicts',),
    'mastered_by': ('meta.core.master_data.resolve_field_conflicts',),
    'mastered_by.item': ('meta.core.master_data.resolve_field_conflicts',),

    # ── [EM-P0-1 2026-12-18] master_data_profile（治理画像）──────────
    'master_data_profile': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.masterdata_registry.validate_registry',
    ),
    'master_data_profile.kind': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.masterdata_registry.collect_registry',
    ),
    'master_data_profile.domain': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.masterdata_registry.collect_registry',
    ),
    'master_data_profile.owner': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.masterdata_registry.collect_registry',
    ),
    'master_data_profile.sharing': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.masterdata_registry.collect_registry',
    ),
    'master_data_profile.change_fields': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.masterdata_registry.masterdata_change_fields',
        'meta.services.master_data_change_service.MASTER_DATA_KEY_FIELDS',
    ),
    # [B1-0b 2026-12-23] 合并能力与引用迁移声明（声明驱动，替代硬编码常量）
    'master_data_profile.merge': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.master_data_merge._merge_profile',
    ),
    'master_data_profile.merge.reference': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.master_data_merge._merge_profile',
    ),
    'master_data_profile.merge.conflict_key': (
        'meta.core.yaml_loader.parse_master_data_profile',
        'meta.core.master_data_merge._merge_profile',
    ),
    # [B1-0c 2026-12-23] 有效期端点语义声明（half_open | as_of_latest）
    'bo.temporal_semantics': (
        'meta.core.yaml_loader.parse_temporal_semantics',
        'meta.core.masterdata_registry.temporal_semantics_of',
        'meta.core.currency_convert.resolve_rate_detail',
        'meta.core.tax_rate_resolver.resolve_tax_rate',
    ),

    # ── [MTD 2026-12-23] system_object（系统对象声明，D-MTD-02）────────
    'system_object': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.role': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.derived_from': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.constraint': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.constraint.field': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.constraint.value': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.constraint.values': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.owner': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.write_owner': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),
    'system_object.reason': (
        'meta.core.yaml_loader.parse_system_object',
        'meta.core.declaration_schema.validate_declaration',
        'meta.tools.metadata_model_lint.run_lint',
    ),

    # ── ui_view_config ──────────────────────────────────────────────
    'ui_view_config': (
        'meta.core.yaml_loader.parse_ui_view_config',
        'meta.core.bo_framework',
    ),
    # [M2 2026-11-30] 通用分析看板：解析期透传 + 加载期交叉引用校验；
    #   运行期由前端 AnalyticsBoard 组件消费（/stats/model/<bo> 提供 id 全集）。
    'ui_view_config.analytics_board': (
        'meta.core.yaml_loader.parse_ui_view_config',
        'meta.core.declaration_schema._validate_analytics_board',
    ),

    # ── [B17 2026-12-16] 运行时规则 ID / 历史别名 ─────────────────────
    'document.numbering.id': ('meta.core.rule_ids.collect_rule_entries',),
    'document.numbering.previous_ids': ('meta.core.rule_ids.collect_rule_entries',),
    'numbering.id': ('meta.core.rule_ids.collect_rule_entries',),
    'numbering.previous_ids': ('meta.core.rule_ids.collect_rule_entries',),
    'deletion_policy.id': ('meta.core.rule_ids.collect_rule_entries',),
    'deletion_policy.previous_ids': ('meta.core.rule_ids.collect_rule_entries',),
    'approval.id': ('meta.core.rule_ids.collect_rule_entries',),
    'approval.previous_ids': ('meta.core.rule_ids.collect_rule_entries',),
    'validations.item.id': ('meta.core.rule_ids.collect_rule_entries',),
    'validations.item.previous_ids': ('meta.core.rule_ids.collect_rule_entries',),
    'doc_effect.id': ('meta.core.rule_ids.collect_rule_entries',),
    'doc_effect.previous_ids': ('meta.core.rule_ids.collect_rule_entries',),
}


def consumers_for(kind: str, key: str) -> Tuple[str, ...]:
    """按 `kind.key` → `kind.*` → `kind` 顺序取消费者。"""
    for candidate in ('{0}.{1}'.format(kind, key), '{0}.*'.format(kind), kind):
        if candidate in CONSUMERS:
            return CONSUMERS[candidate]
    return ()


def known_key_paths() -> set:
    """KNOWN_KEYS 展开后的全部合法路径（kind + kind.key）。"""
    paths = set()
    for kind, keys in KNOWN_KEYS.items():
        paths.add(kind)
        for key in keys:
            paths.add('{0}.{1}'.format(kind, key))
    return paths


def orphan_consumer_keys() -> List[str]:
    """[D-MTD-21 2026-12-23] CONSUMERS 引用的键必须落在 KNOWN_KEYS（含嵌套键）内。

    双向完备的另一半：白名单键必须有消费者（``unconsumed_keys``），
    消费者登记表也不得出现白名单外的「幽灵键」。
    """
    known = known_key_paths()
    return sorted(key for key in CONSUMERS if key not in known)


def unconsumed_keys() -> Dict[str, str]:
    """返回「白名单里有、但没有消费者」的键 → 原因。"""
    result: Dict[str, str] = {}
    for kind, keys in KNOWN_KEYS.items():
        for key in keys:
            path = '{0}.{1}'.format(kind, key)
            if path in DOCUMENTATION_ONLY:
                continue
            if consumers_for(kind, key):
                continue
            result[path] = PLANNED.get(path, '未登记消费者')
    return result


_warned = False


def warn_unconsumed() -> None:
    """启动期提示一次：计划内键 DEBUG，未登记键 WARNING。"""
    global _warned
    if _warned:
        return
    _warned = True
    for path, reason in sorted(unconsumed_keys().items()):
        if path in PLANNED:
            logger.debug("[C1] 声明键 %s 暂无消费者（%s）", path, reason)
        else:
            logger.warning("[C1] 声明键 %s 无消费者且未登记（%s）", path, reason)
