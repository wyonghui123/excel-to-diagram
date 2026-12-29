# -*- coding: utf-8 -*-
"""[C1 2026-11-21] 声明面「已知键白名单 + 未知键校验」。

背景（spec-platform-modeling-capability-2026-11-21 §2.3）：
  解析器只消费它认识的键，写错的键会被静默忽略——对象照常加载，能力整体消失，
  且没有任何报错。真实事故：
    · `document.posting_states`（复数）→ 过账锁 / 禁删 / 快照只读全部不生效；
    · `states` 写成 `id/name/sequence` → 三个状态被丢弃，状态机空转；
    · `allow_reserve` / `document.numbering.fallback` → 无人读。

本模块是「键 → 允许集合」的唯一写点：
  · `KNOWN_KEYS` 与解析器（yaml_loader）同批次维护；
  · 未知键报 `ERROR`，并用 difflib 给出最接近的正确键；
  · 存量问题走基线（`meta/schemas/.declaration_baseline.json`）降级为 `WARN`，
    基线外的新问题才阻断（`METADATA_CONTRACT=enforce` 时抛 `DeclarationError`）。

默认 `warn`：加载期告警、不阻断，便于存量渐进收敛；新对象目录可直接开 `enforce`。
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

ERROR = 'ERROR'
WARN = 'WARN'

#: [B1-0c 2026-12-23] 有效期端点语义取值白名单（temporal_semantics 顶层声明）
TEMPORAL_SEMANTICS_VALUES = frozenset({'half_open', 'as_of_latest'})

#: 存量问题基线（指纹列表）；只允许缩小，不允许扩大。
BASELINE_PATH = Path(__file__).resolve().parents[1] / 'schemas' / '.declaration_baseline.json'

#: 对象定义（顶层有 id:）允许的键。
#: 依据：parse_meta_object 实际读取的键 + 有外部消费者的标注键。
_BO_KEYS = frozenset({
    # 标识 / 展示
    "id", "name", "description", "table_name", "object_type", "display_name_field",
    "bo_category", "bo_sub_category", "skip_generic_api", "skip_auto_menu",
    "is_view", "view_definition", "virtual_config", "view_config", "base_objects",
    "base_object", "base_table",
    "persistent", "persistence", "resource", "write_anchor", "parent_object", "parent",
    # 结构
    "fields", "relations", "indexes", "actions", "ui_actions", "rules", "queries",
    "functions", "includes", "aspects", "aliases", "nested", "list",
    "semantics", "ui_badge", "ui_view_config", "ui_view_configs",
    # 关联 / 层级 / 维度
    "associations", "hierarchy", "hierarchies", "hierarchy_paths",
    "hierarchy_scopes", "context", "cascade_select",
    "dimensions", "dimension_bindings", "dimension_object_mappings",
    "dimension_priority", "api_mappings",
    "combination_policy", "category_config", "analytical_model",
    # 删除 / 审计 / 权限 / 导入导出
    "deletability", "addability", "deletion_policy", "audit", "audit_levels",
    "authorization", "security", "import_export", "routes",
    # [keys SSOT 2026-11-20] 替代键声明（身份语义单一来源）
    "alternative_keys",
    # [FieldSet 2026-11-20] 命名的非渲染字段子集（导出/导入模板/打印候选）
    "field_sets",
    "soft_delete", "soft_delete_field", "soft_delete_value",
    "soft_delete_undelete_value",
    # 编号 / 状态机 / 修订 / 单据六件套 / 行级策略
    "key_template", "states", "state_field_policies", "requires_state_machine",
    # [T2 2026-11-19] 交付里程碑链 + 迁移表（delivery_state_machine 消费）
    "milestones", "transitions",
    # [B1 2026-12-15] 行对象状态迁移由抬头持有（business_document_line 禁止 transitions）
    "line_transitions",
    "revision_policy", "document", "doc_effect",
    "field_policies", "metrics",
    # [CAP-32 2026-12-01] 状态×字段冻结声明（field_freeze 消费）
    "field_freezes",
    # 组织口径 / 取号 / 审批 / 来源策略 / 任务运行
    "org_scope", "numbering", "approval", "line_source_policy",
    "generic_api_mode", "module", "extra_entity_tables", "tenancy",
    # [租户 P1] shared 表豁免理由：tools/gen_tenant_tables.py 读取并校验
    "tenancy_reason",
    # [S2 2026-11-21] 跨实例可交换声明（yaml_loader → MetaObject.exchangeable；
    # tools/validate_exchangeable.py 消费）
    "exchangeable",
    "dimension_profiles",
    # [M1-04 2026-11-16] 附件目标声明式白名单（D-PC-10）
    "attachment",
    # [HCM P1 T13 2026-12-12] 打印模板挂载声明（print_capability 消费）：
    # `enabled` + `extra_variables`（只读展示命名空间，如 cert.*）
    "print_templates",
    # [FR-003 阶段 A] 种子声明（类型/编号等初始数据，由种子生成器消费）
    "seeds",
    # [DP-02 2026-11-22] 默认值推导声明（defaults_resolver 消费）
    "defaults",
    # [DP-04 2026-11-22] 计算字段声明（computed_fields 消费）
    "computed",
    # [DP-05 2026-11-22] 字段校验声明（record_validations 消费）
    "validations",
    # [MDM 2026-11-22] 字段主控与合成顺序声明（master_data.resolve_field_conflicts 消费）
    "mastered_by",
    # [C2 2026-11-21] doc_flow 池声明（doc_flow_registry 消费；TP-08 接线）
    "doc_flow",
    # [C7 加固 2026-11-21] 本文件自定义冲销档位（parse_document_profile 并入
    # 平台档位后校验 document.reversal_profile，避免自定义档位被误杀）
    "reversal_profiles",
    # [C5 2026-11-21] 对象级守卫声明（declarative_guard_interceptor 消费）
    "guards",
    # [DTBO-09 M5 2026-12-25] 业务不变量守卫登记（rule_ids / rule_catalog / DTBO-09 消费）
    "validation_guards",
    # [P2-M1 2026-11-22] 动作运行期声明（action_runtime_loader 消费；
    # 与 actions[] 分离：actions[] 驱动前端按钮，action_runtime 只服务注册表）
    "action_runtime",
    # [P4-5a 2026-11-23] 状态动作行版本（concurrency_policy 消费）
    "concurrency",
    # [SSC 2026-12-18] 域共享中心适配声明（shared_service_adapter 消费）
    "shared_service",
    # [EM-P0-1 2026-12-18] 主数据治理画像（只读治理元数据，不改写能力语义）
    "master_data_profile",
    # [ITEM-LOC 2026-12-23] 有界上下文（如 platform_product_line）
    "bounded_context",
    # [OMC-M0 2026-12-22] 对象级生命周期 / 废弃声明（元数据规范 §12）
    "lifecycle", "deprecated", "deprecated_since", "deprecated_message",
    # [SSOT-G1 2026-12-22] 通用元数据键：退场登记 / parity / 写手归属
    "legacy_registry", "parity_registry", "write_owners",
    # [MTD 2026-12-23] 系统对象声明（derived_view / system_reference）
    "system_object",
    # [B1-0c 2026-12-23] 有效期端点语义声明（half_open | as_of_latest）；
    # masterdata_registry.temporal_semantics_of 读取，解析器据此断言
    "temporal_semantics",
})

#: [OMC-M0 2026-12-22] 字段/关系语义角色枚举（SSOT-P1 语义引用目录）
SEMANTIC_ROLES = frozenset({
    "employer_legal_entity", "home_org_unit", "security_org",
    "manager_projection", "assignee", "legacy_compat", "none",
    # [SSOT-G2 2026-12-22] 身份/角色域通用语义标签（同一键在不同语义轴复用）
    "org_mirror", "legal_entity_scope", "party_anchor",
    "party_relation_party1", "party_relation_party2", "account_relation",
    "merge_redirect", "sso_principal", "cost_center_ref",
    "external_worker_ref",
    # [ORG-ALIGN-P0-2 2026-12-23] 组织关系对齐语义角色
    "org_scope", "position_reporting_projection",
})
#: [OMC-M0 2026-12-22] 对象生命周期状态枚举
LIFECYCLE_STATUSES = frozenset({
    "active", "dual_read", "legacy_readonly", "frozen", "retired",
})
#: [OMC-M0 2026-12-22] 字段派生来源模式
PROJECTION_MODES = frozenset({"projection", "snapshot"})
#: [SSOT-G1 2026-12-22] 退场登记模式（legacy_registry / legacy_fields / legacy_tables）
LEGACY_MODES = frozenset({
    "legacy_only", "dual_read", "new_default", "read_only_projection",
})
#: [SSOT-G1 2026-12-22] parity 检查严重级别
PARITY_SEVERITIES = frozenset({"error", "warn"})
#: [MTD 2026-12-23] 系统对象角色 / 视图切片约束键
SYSTEM_OBJECT_ROLES = frozenset({"derived_view", "system_reference"})
SYSTEM_OBJECT_CONSTRAINT_KEYS = frozenset({"field", "value", "values"})
#: [MTD 2026-12-23] 字段只读快照失效策略（D-MTD-08）
SNAPSHOT_INVALIDATION_VALUES = frozenset({"read_through", "on_write", "ttl"})
#: [DTBO-09 M5 2026-12-25] validation_guards 声明项取值与 handler 形态
VALIDATION_GUARD_TYPES = frozenset({"guard_rule"})
VALIDATION_GUARD_SEVERITIES = frozenset({"error", "warn"})
VALIDATION_GUARD_HANDLER_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
    r":[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
#: [DTBO-14 2026-12-26] conservation_chain 注记取值（仅注记，不参与执行）
CONSERVATION_CHAIN_OPS = frozenset({">=", "=="})
CONSERVATION_CHAIN_SCOPES = frozenset({"line", "header"})
CONSERVATION_CHAIN_SEGMENT_RE = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$")
#: [MTD 2026-12-23] 字段级声明键命名空间（CONSUMERS 以 field.<key> 登记；
#: 字段完整键集由 metadata_model_lint.FIELD_MODEL_KEYS 管辖，此处只登记有消费者的键）
FIELD_SCOPE_KEYS = frozenset({
    "deprecated", "deprecated_since", "deprecated_message", "semantic_role",
    "relation_exempt_reason", "relation_exempt_owner", "relation_exempt_expiry",
    "reference_profile", "allowed_when",
})

#: 各声明块允许的键。kind 命名与 parse_* 函数一一对应。
KNOWN_KEYS: Dict[str, frozenset] = {
    'bo': _BO_KEYS,
    # parse_document_profile（yaml_loader.py）
    'document': frozenset({
        "number_field", "business_date_field", "state_field", "posting_state",
        "document_type_field", "line_object", "line_parent_field",
        "line_sequence_field", "reversal_profile", "snapshot_fields", "numbering",
        # [S6 2026-11-21] 版本字段（默认 version）
        "version_field",
        # [P6-B4 2026-12-12] 行序号步长（LineItems / line_sequence 消费）
        "line_sequence",
        # [EX-01 2026-12-18] 唯一可编辑态声明（DocumentStateService.assert_editable）
        "editable_states",
    }),
    # document.line_sequence：行序号步长（step 缺省 1；不引入零填充）
    'document.line_sequence': frozenset({"step"}),
    # [B7 2026-12-15] 取号声明嵌套键（document.numbering / 顶层 numbering 共用）
    'document.numbering': frozenset({
        "enabled", "code", "name", "pattern", "no_field", "date_field",
        "fallback_sequence_code", "scope_bo", "type_table", "type_field",
        "fields", "start_value", "on_exhaust",
        # [B17 2026-12-16] 运行时规则 ID 与重命名别名
        "id", "previous_ids",
    }),
    'numbering': frozenset({
        "enabled", "code", "name", "pattern", "no_field", "date_field",
        "fallback_sequence_code", "scope_bo", "type_table", "type_field",
        "fields", "start_value", "on_exhaust",
        "id", "previous_ids",
    }),
    # [B7 2026-12-15] 删除策略（deletion_policy 消费）
    'deletion_policy': frozenset({
        "mode", "restrict_on", "cascade_delete", "id", "previous_ids",
    }),
    # [B7 2026-12-15] 审批对象注册（approval_meta_loader 消费）
    # [DTBO-07 M3 2026-12-25] submit/withdraw/exemption 由 approval_handlers_factory 消费
    'approval': frozenset({
        "table", "amount_fields", "title_field", "app_id", "id_key",
        "title_prefix", "approve_permission", "context_object",
        "decision_actions", "remediation_task", "id", "previous_ids",
        "submit", "withdraw", "exemption",
    }),
    # [B7 2026-12-15] 字段/对象 PII 声明（parse_semantics → pii_targets / masking）
    'semantics.pii': frozenset({
        "level", "mask", "revealable", "reveal_permission", "encrypted",
        "hash_of", "hash_normalizer", "last4_column", "plain_field",
        "conditional_on",
    }),
    'deletion_policy.target': frozenset({
        "table", "foreign_key", "field", "on_delete", "message", "condition",
    }),
    # [P4-5a 2026-11-23] 状态动作并发策略（concurrency_policy 消费）
    'concurrency': frozenset({"field", "strategy", "required"}),
    # [P4-5b 2026-11-23] 审计声明（yaml_loader.parse_audit_config 消费）
    # 注：`strategy` / `fields` / `description` 是旧式简写（现有 7 个对象使用），
    # 解析器当前不消费；登记它们只为拦住*新增*的拼写错误，后续批次收敛。
    'audit': frozenset({
        "enabled", "retention_months", "create", "update", "delete",
        "associate", "dissociate", "actions", "history",
        "strategy", "fields", "description",
    }),
    # 单个动作的审计配置（create/update/delete/associate/dissociate/actions.*）
    'audit.action': frozenset({"enabled", "fields", "exclude", "log_message"}),
    'audit.history': frozenset({"excluded_child_object_types"}),
    # states: 列表项（parse_meta_object L3851-3861）
    'state_item': frozenset({
        "code", "label", "category", "seq", "is_system_locked", "guards",
    }),
    # [C5 2026-11-21] 守卫项：name 必填；when/actions 选作用域；params 透传实现
    # [SASS B3 2026-12-29] fields: 守卫作用字段（yaml_loader._parse_guard_items 消费）
    'guard_item': frozenset({"name", "when", "params", "actions", "fields"}),
    # [DTBO-09 M5 2026-12-25] 业务不变量登记项（yaml_loader.parse_validation_guards 消费）
    'validation_guard_item': frozenset({
        "id", "type", "handler", "trigger", "severity", "message", "previous_ids",
        "conservation_chain",
    }),
    # [DTBO-14 2026-12-26] 数量守恒链注记（仅注记，不参与执行）
    'conservation_chain': frozenset({"chain", "op", "scope", "handler_ref"}),
    # [MD-IDR 2026-12-22] 关系契约元数据（身份/角色 SSOT v1.1）
    'relation_item': frozenset({
        "id", "name", "type", "target", "target_object", "source_field",
        "target_field", "cardinality", "description", "semantics",
        "cascade_delete", "ownership", "display_format", "note",
        "ui_hints", "on_delete", "on_delete_message",
        "enforcement", "role_constraint", "target_constraint",
        "merge_policy", "merge_exempt_reason", "discriminator",
        # [MTD 2026-12-23] 关系引用性质（evidence_snapshot）
        "reference_kind",
    }),
    'relation_constraint': frozenset({"field", "value", "values"}),
    # [ORG-ALIGN-P0-1 2026-12-23] 多态关系判别器
    'relation_discriminator': frozenset({"field", "value"}),
    # [MD-IDR 2026-12-22] 字段只读快照来源声明
    # [MTD 2026-12-23] 增加失效策略 invalidation / ttl_seconds（D-MTD-08）
    'field_snapshot': frozenset({
        "object", "field", "via", "sync", "invalidation", "ttl_seconds",
    }),
    # [MTD 2026-12-23] 系统对象声明（只读性由 resolver 派生，不落 readonly）
    'system_object': frozenset({
        "role", "derived_from", "constraint", "owner", "write_owner", "reason",
    }),
    'system_object.constraint': SYSTEM_OBJECT_CONSTRAINT_KEYS,
    # [MTD 2026-12-23] 字段级声明键命名空间（CONSUMERS field.<key> 对应）
    'field': FIELD_SCOPE_KEYS,
    # [MTD 2026-12-23] 状态迁移变体子键（CONSUMERS bo.transitions.applies_when 对应）
    'bo.transitions': frozenset({"applies_when"}),
    # [OMC-M0 2026-12-22] 字段运行期派生投影来源声明
    'field_projection': frozenset({
        "canonical_object", "canonical_field", "writer", "mode", "as_of",
        # [ORG-ALIGN-P0-5] 结构化投影过滤（$self.<field> / $policy.<path>）
        "canonical_filter",
    }),
    # [OMC-M0 2026-12-22] 对象级生命周期声明
    'object_lifecycle': frozenset({
        "status", "replacement", "removal_gate", "owner",
    }),
    # [SSOT-G1 2026-12-22] 对象级通用元数据键：退场登记 / parity / 写手归属
    'legacy_registry': frozenset({
        "object", "field", "table", "column", "fields", "canonical", "mode",
        "removal_gate", "owner", "note",
    }),
    'parity_registry': frozenset({
        "name", "kind", "query", "sql", "owner", "threshold",
        "severity", "description",
    }),
    'write_owners': frozenset({
        "table", "fields", "group", "owner", "entrypoints",
        "allowed_entrypoints", "readonly", "reason",
    }),
    # seed_declaration.load_declarations + seed_generator
    'seeds': frozenset({
        "bo", "types", "numbering", "permissions", "control_parameters",
        "doc_flow", "menus",
        # [DP-01A 2026-11-22] 审批策略声明（TP-27）：policy/condition/step
        "approval",
    }),
    # [SSC 2026-12-18] 域共享中心 Adapter 声明（spec-shared-service-center §8.2）
    'shared_service': frozenset({
        "enabled", "request_mode", "source_object_type", "catalog_item_code",
        "requester_org_field", "provider_org_field", "catalog_item_field",
        "title_field", "open_on", "close_on", "action_permission",
        "route_decision_table", "related_snapshot_fields", "redacted_fields",
    }),
    # 默认值推导项：[DP-02 2026-11-22] defaults_resolver.apply_defaults
    # group = 场景分组（守卫按 group 取默认值）；value = 静态默认值（仅创建期）
    'defaults.item': frozenset({
        "field", "from", "triggers", "only_if_empty", "update", "group", "value",
    }),
    # 计算字段项：[DP-04 2026-11-22] computed_fields.apply_computed
    'computed.item': frozenset({
        "field", "from", "aggregate", "source_field", "scale", "filter",
    }),
    # 计算字段过滤项：[§23.13 2026-11-29] 单表 AND 谓词（computed_fields.filter_sql）
    'computed.filter': frozenset({
        "field", "op", "value",
    }),
    # 字段校验项：[DP-05 2026-11-22] record_validations.validate_record
    'validations.item': frozenset({
        "field", "rule", "value", "values", "other_field", "message",
        "id", "previous_ids",
        # [T02 2026-12-19] exists_in 存在性校验参数
        "table", "value_column", "tenant_scoped", "filters",
    }),
    # [EM-P0-1 2026-12-18] 主数据治理画像块（与 bo_capabilities 能力类型正交）
    # [B1-0b 2026-12-23] 新增 merge 块：合并能力与引用迁移声明
    'master_data_profile': frozenset({
        "kind", "domain", "owner", "sharing", "change_fields", "merge",
    }),
    # [ITEM-LOC 2026-12-23] 字段多态引用 profile（单点约束形状在 location_domain.yaml）
    'reference_profile': frozenset({"profile", "when"}),
    # 字段条件（allowed_when / reference_profile.when 共用）
    'field_condition': frozenset({"field", "value", "values", "exists"}),
    # [B1-0b 2026-12-23] 合并能力与引用迁移声明（master_data_merge._merge_profile 消费）
    'master_data_profile.merge': frozenset({
        "enabled", "references", "person_references",
        "person_conflict_keys", "forbidden_direct_tables",
    }),
    # 引用迁移条目：table/column 必填；role 选填（party_relations.role 匹配）
    'master_data_profile.merge.reference': frozenset({"table", "column", "role"}),
    # 人员合并冲突键条目：table/keys/reason
    'master_data_profile.merge.conflict_key': frozenset({"table", "keys", "reason"}),
    # 字段主控项：[MDM 2026-11-22] master_data.resolve_field_conflicts
    # 注：data_quality 不进本白名单——其真源是 meta/quality/rules/*.yaml（独立 loader），
    # 写在对象顶层应视为未知键，避免出现第二份 DQ 声明位置。
    'mastered_by.item': frozenset({
        "field", "source", "compose", "on_conflict",
    }),
    # [MTD 2026-12-23] 容器命名空间（CONSUMERS 以 mastered_by / mastered_by.item 登记）
    'mastered_by': frozenset({"item"}),
    # seed_generator._insert_type 实际写入的列
    'seeds.type_item': frozenset({
        "level", "code", "name", "default_type", "status",
        "document_category", "line_category", "is_default",
        # [DP-01A 2026-11-22] TP-24/28/32 引入的类型声明键
        "document_role", "direction", "numbering",
        "description", "delivery_relevant",
    }),
    # 逆向声明（doc_effect_validator / reversal_orchestrator / reversal_profiles）
    'doc_effect': frozenset({
        "posting", "faces", "projections", "reversal", "reversal_waiver",
        "reversal_profile", "id", "previous_ids",
    }),
    # [C4 2026-11-21] 正向过账面：primitives（原语 + 字段映射）/ faces（原语名简写）
    'doc_effect.posting': frozenset({
        "event_key", "direction_field", "primitives", "faces",
    }),
    'doc_effect.posting_item': frozenset({"name", "args"}),
    'doc_effect.faces_item': frozenset({
        "id", "primitive", "args", "on_missing", "enabled_when",
    }),
    'doc_effect.reversal': frozenset({
        "from_states", "to_state", "idempotent_states", "order",
        "create_document", "write_audit_fields",
        # [DTBO-05] 档位字段（唯一真源；plan 分派与 execute 共用读取器）
        "mode", "commitment", "close_guard", "reason_required", "edges",
    }),
    # [DTBO-05] 委派对象（reversal: false）的档位元数据声明块
    'doc_effect.reversal_profile': frozenset({
        "mode", "commitment", "close_guard", "reason_required", "edges",
    }),
    'doc_effect.reversal_edge': frozenset({"rule_id", "source_bo"}),
    # [C2] 声明式 doc_flow 池（TP-08 起由 doc_flow_registry 汇总）。
    # 只放行当前有消费者的字段；source_field/qty_field/note 等原语在 TP-08
    # 真正接入后再加入，避免先声明一堆无人读的键。
    # [S7 2026-11-21] require_resolved_refs：写前守卫要求 source_doc_no
    # 指向的本地 uid 必须存在（默认 false，见 collab_ref_guard）
    'doc_flow': frozenset({"pools", "require_resolved_refs"}),
    'doc_flow.pool_item': frozenset({"pool"}),
    # parse_ui_view_config（yaml_loader.py L1704-1749）
    'ui_view_config': frozenset({
        "version", "variants", "list", "detail", "form", "filter",
        "change_notification", "child_sections", "hub", "report",
        "skip_auto_menu", "showChangeHistory", "menu", "object_types", "ui_actions",
        "tabs", "kpi",
        # [EX-05 2026-12-18] 页面组件唯一声明（component/route_name；path/name/menu 来自 seeds.menus）
        "route",
        # [M2 2026-11-30] 通用分析看板声明（见 AnalyticsBoard 组件）
        "analytics_board",
        # [N3a 2026-12-14] 角色默认变体索引；消费方 yaml_loader.parse_ui_view_config
        "variant_access",
    }),
    # [M2 2026-11-30] 分析看板声明键；kpis/default_measures 引用
    #   analytical_model.fact.measures[].id，default_dimensions 引用 dimensions[].id。
    'ui_view_config.analytics_board': frozenset({
        "title", "default_dimensions", "default_measures", "kpis",
        "chart", "export_filename",
    }),
}


@dataclass(frozen=True)
class DeclarationIssue:
    """一条声明问题（未知键 / 形态错误）。"""

    level: str
    path: str           # 'document.posting_states'
    message: str
    key: str = ''
    suggestion: str = ''
    source: str = ''
    line: int = 0

    def fingerprint(self) -> str:
        """基线指纹：文件 + 路径 + 键；不含行号，避免改注释就失配。"""
        return '|'.join((self.source, self.path, self.key))

    def to_dict(self) -> Dict[str, Any]:
        return {
            'level': self.level,
            'path': self.path,
            'key': self.key,
            'message': self.message,
            'suggestion': self.suggestion,
            'source': self.source,
            'line': self.line,
        }


class DeclarationError(ValueError):
    """enforce 模式下存在基线外未知键。"""

    def __init__(self, issues: Sequence[DeclarationIssue]):
        self.issues = tuple(issues)
        lines = [
            "[DECLARATION] {0}: {1}（建议 {2}）".format(
                item.source, item.message, item.suggestion or '—')
            for item in self.issues
        ]
        super().__init__(
            '声明面存在 {0} 个未知键：\n{1}'.format(len(self.issues), '\n'.join(lines)))


def enforcement_mode() -> str:
    """`enforce` 抛错 / 其他值（默认 warn）只告警。"""
    return os.environ.get('METADATA_CONTRACT', 'warn').strip().lower()


def validate_keys(kind: str, payload: Any, *, source: str = '',
                  prefix: str = '') -> List[DeclarationIssue]:
    """校验一个声明块的键集合；未知键返回 ERROR 级问题。"""
    allowed = KNOWN_KEYS.get(kind)
    if allowed is None or not isinstance(payload, Mapping):
        return []
    issues: List[DeclarationIssue] = []
    for raw_key in payload.keys():
        key = str(raw_key)
        if key in allowed:
            continue
        candidates = difflib.get_close_matches(key, sorted(allowed), n=1, cutoff=0.6)
        suggestion = candidates[0] if candidates else ''
        path = '{0}.{1}'.format(prefix, key) if prefix else key
        issues.append(DeclarationIssue(
            level=ERROR,
            path=path,
            message='未知声明键 {0!r}（该键不会被任何解析器消费）'.format(key),
            key=key,
            suggestion=suggestion,
            source=source,
        ))
    return issues


def normalize_alternative_predicate(raw: Any) -> Tuple[Optional[Dict[str, Any]], str]:
    """归一化 alternative_keys[].predicate 声明（声明式谓词，禁裸 SQL）。

    支持两种形态（二选一）：
      · ``{field, is_null: true|false}`` → ``IS NULL`` / ``IS NOT NULL``；
      · ``{field, equals: value}`` → ``field = 'value'`` / ``field = 1``（M5 存量 partial unique 收敛）。
    返回 ``(predicate, error)``；空声明返回 ``(None, '')``。
    """
    if raw in (None, ''):
        return None, ''
    if not isinstance(raw, Mapping):
        return None, 'predicate 必须是映射 {field, is_null} 或 {field, equals}'
    unknown = sorted(set(raw) - {'field', 'is_null', 'equals'})
    if unknown:
        return None, 'predicate 含未声明键: {0}（仅允许 field/is_null/equals）'.format(
            ','.join(unknown))
    field = raw.get('field')
    if not isinstance(field, str) or not field.strip():
        return None, 'predicate.field 必须是非空字段 id'
    has_is_null = 'is_null' in raw
    has_equals = 'equals' in raw
    if has_is_null and has_equals:
        return None, 'predicate 不能同时声明 is_null 与 equals'
    if not has_is_null and not has_equals:
        return None, 'predicate 必须声明 is_null 或 equals'
    if has_is_null:
        is_null = raw.get('is_null')
        if not isinstance(is_null, bool):
            return None, 'predicate.is_null 必须是布尔值'
        return {'field': field.strip(), 'is_null': is_null}, ''
    equals = raw.get('equals')
    if isinstance(equals, bool) or not isinstance(equals, (str, int)):
        return None, 'predicate.equals 必须是字符串或整数'
    if isinstance(equals, str) and not equals.strip():
        return None, 'predicate.equals 不能为空字符串'
    return {'field': field.strip(), 'equals': equals}, ''


def validate_view_base_declaration(data: Mapping, source: str = ''
                                   ) -> List[DeclarationIssue]:
    """[tenant-bo M2] 视图别名 base_object/base_table 声明形状校验。"""
    issues: List[DeclarationIssue] = []
    base_object = data.get('base_object')
    base_table = data.get('base_table')
    if base_object is not None and (
            not isinstance(base_object, str) or not base_object.strip()):
        issues.append(DeclarationIssue(
            level=ERROR, path='base_object',
            message='base_object 必须是非空对象 id', key='base_object', source=source))
    if base_table is not None and (
            not isinstance(base_table, str) or not base_table.strip()):
        issues.append(DeclarationIssue(
            level=ERROR, path='base_table',
            message='base_table 必须是非空表名', key='base_table', source=source))
    if isinstance(base_object, str) and base_object.strip() and isinstance(
            base_table, str) and base_table.strip():
        issues.append(DeclarationIssue(
            level=ERROR, path='base_object',
            message='base_object 与 base_table 不能同时声明（二选一）',
            key='base_object', source=source))
    if isinstance(base_table, str) and base_table.strip():
        description = data.get('description')
        if not isinstance(description, str) or not description.strip():
            issues.append(DeclarationIssue(
                level=ERROR, path='base_table',
                message='base_table 纯表视图必须填写 description 作为 reason',
                key='base_table', source=source))
    return issues


def validate_alternative_key_predicates(data: Mapping, source: str = ''
                                        ) -> List[DeclarationIssue]:
    """[tenant-bo M2] alternative_keys[].predicate 形状与字段存在性校验。"""
    issues: List[DeclarationIssue] = []
    raw = data.get('alternative_keys')
    if not isinstance(raw, list):
        return issues
    fields = {}
    for field in data.get('fields') or []:
        if isinstance(field, Mapping) and field.get('id'):
            fields[str(field.get('id'))] = field
        elif isinstance(field, str):
            fields[field] = None
    for index, item in enumerate(raw):
        if not isinstance(item, Mapping) or 'predicate' not in item:
            continue
        predicate, error = normalize_alternative_predicate(item.get('predicate'))
        if error:
            issues.append(DeclarationIssue(
                level=ERROR, path='alternative_keys[{0}].predicate'.format(index),
                message=error, key='predicate', source=source))
            continue
        if predicate and predicate['field'] not in fields:
            issues.append(DeclarationIssue(
                level=ERROR, path='alternative_keys[{0}].predicate.field'.format(index),
                message='predicate 引用不存在的字段: {0}'.format(predicate['field']),
                key='predicate', source=source))
    return issues


#: 审计动作块的 fields 取值（parse_audit_action_config 只认这三种语义）
AUDIT_FIELD_MODES = frozenset({'all', 'changed_only', 'business_only'})


def _validate_audit_shapes(audit: Mapping, source: str) -> List[DeclarationIssue]:
    """[P4-5b] 审计块取值形态：retention 范围、fields 枚举、exclude 形状。"""
    issues: List[DeclarationIssue] = []

    def _error(path: str, message: str, key: str = '') -> None:
        issues.append(DeclarationIssue(
            level=ERROR, path=path, message=message, key=key,
            suggestion='', source=source))

    months = audit.get('retention_months')
    if months not in (None, ''):
        try:
            value = int(months)
        except (TypeError, ValueError):
            value = -1
        if not 1 <= value <= 60:
            _error('audit.retention_months',
                   'audit.retention_months 必须是 1–60 的整数（实际 {0!r}）'.format(months),
                   'retention_months')

    for name in ('create', 'update', 'delete', 'associate', 'dissociate'):
        config = audit.get(name)
        if not isinstance(config, Mapping):
            continue
        mode = config.get('fields')
        if mode not in (None, '') and str(mode) not in AUDIT_FIELD_MODES:
            _error('audit.{0}.fields'.format(name),
                   'audit.{0}.fields 取值必须是 {1}（实际 {2!r}）'.format(
                       name, '/'.join(sorted(AUDIT_FIELD_MODES)), mode),
                   'fields')
        exclude = config.get('exclude')
        if exclude not in (None, '') and not isinstance(exclude, list):
            _error('audit.{0}.exclude'.format(name),
                   'audit.{0}.exclude 必须是字段列表'.format(name), 'exclude')
    for name, config in _as_dict(audit.get('actions')).items():
        if not isinstance(config, Mapping):
            continue
        mode = config.get('fields')
        if mode not in (None, '') and str(mode) not in AUDIT_FIELD_MODES:
            _error('audit.actions.{0}.fields'.format(name),
                   'audit.actions.{0}.fields 取值必须是 {1}'.format(
                       name, '/'.join(sorted(AUDIT_FIELD_MODES))),
                   'fields')
    return issues


#: 分析看板 chart 允许值（与 AnalyticsBoard.vue 的渲染分支一致）
ANALYTICS_CHART_TYPES = frozenset({'bar', 'line', 'none'})
#: 维度过滤算子白名单（与 analytical_engine.SUPPORTED_FILTER_OPS 同口径）
ANALYTICS_FILTER_OPS = frozenset({'eq', 'in', 'gte', 'lte', 'contains'})
_RUNTIME_TOKEN = re.compile(r'@([a-z_][a-z0-9_]*)')
_RUNTIME_NAME = re.compile(r'^[a-z_][a-z0-9_]*$')
#: 看板 KPI 卡上限 / 默认维度上限（与 analytics_guard.MAX_DIMENSIONS 同口径）
ANALYTICS_MAX_KPIS = 4
ANALYTICS_MAX_DEFAULT_DIMENSIONS = 3


def _analytical_ids(model: Mapping, section: str) -> set:
    """读取 analytical_model 下 measures/dimensions 的声明 id 集合。"""
    ids = set()
    for item in _as_list(model.get(section)):
        if isinstance(item, Mapping) and item.get('id'):
            ids.add(str(item.get('id')))
    return ids


def _validate_analytics_board(board: Any, model: Mapping,
                              source: str, prefix: str
                              ) -> List[DeclarationIssue]:
    """分析看板声明的取值与交叉引用校验。

    引用口径（Spec §5.3）：`kpis` / `default_measures` 必须是
    `analytical_model.fact.measures[].id`；`default_dimensions` 必须是
    `dimensions[].id` 且不超过 3 个。同时校验维度层级的 `parent_dimension`
    必须指向已声明维度（层级断裂会让下钻/上卷静默错位）。
    """
    issues: List[DeclarationIssue] = []

    def _error(path: str, message: str, key: str = '') -> None:
        issues.append(DeclarationIssue(
            level=ERROR, path=path, message=message, key=key,
            suggestion='', source=source))

    if not isinstance(board, Mapping):
        if board not in (None, ''):
            _error(prefix, 'analytics_board 必须是对象')
        return issues

    measure_ids = _analytical_ids(model, 'measures')
    dimension_ids = _analytical_ids(model, 'dimensions')
    fact = _as_dict(model.get('fact'))
    measure_ids |= _analytical_ids(fact, 'measures')

    title = board.get('title')
    if title not in (None, '') and not isinstance(title, str):
        _error(prefix + '.title', 'analytics_board.title 必须是字符串', 'title')

    export_filename = board.get('export_filename')
    if export_filename not in (None, '') and not isinstance(export_filename, str):
        _error(prefix + '.export_filename',
               'analytics_board.export_filename 必须是字符串', 'export_filename')

    chart = board.get('chart')
    if chart not in (None, '') and str(chart) not in ANALYTICS_CHART_TYPES:
        _error(prefix + '.chart',
               'analytics_board.chart 取值必须是 {0}（实际 {1!r}）'.format(
                   '/'.join(sorted(ANALYTICS_CHART_TYPES)), chart), 'chart')

    dimensions = board.get('default_dimensions')
    if dimensions not in (None, ''):
        if not isinstance(dimensions, list):
            _error(prefix + '.default_dimensions',
                   'analytics_board.default_dimensions 必须是数组',
                   'default_dimensions')
        else:
            if len(dimensions) > ANALYTICS_MAX_DEFAULT_DIMENSIONS:
                _error(prefix + '.default_dimensions',
                       '默认维度最多 {0} 个（实际 {1}）'.format(
                           ANALYTICS_MAX_DEFAULT_DIMENSIONS, len(dimensions)),
                       'default_dimensions')
            unknown = [d for d in dimensions if str(d) not in dimension_ids]
            if unknown and dimension_ids:
                _error(prefix + '.default_dimensions',
                       '存在未声明的默认维度: {0}'.format(unknown),
                       'default_dimensions')

    for key, maximum in (('default_measures', None), ('kpis', ANALYTICS_MAX_KPIS)):
        values = board.get(key)
        if values in (None, ''):
            continue
        if not isinstance(values, list):
            _error('{0}.{1}'.format(prefix, key),
                   'analytics_board.{0} 必须是数组'.format(key), key)
            continue
        if maximum is not None and len(values) > maximum:
            _error('{0}.{1}'.format(prefix, key),
                   'analytics_board.{0} 最多 {1} 个（实际 {2}）'.format(
                       key, maximum, len(values)), key)
        unknown = [m for m in values if str(m) not in measure_ids]
        if unknown and measure_ids:
            _error('{0}.{1}'.format(prefix, key),
                   '存在未声明的度量: {0}'.format(unknown), key)

    for item in _as_list(model.get('dimensions')):
        if not isinstance(item, Mapping):
            continue
        parent = item.get('parent_dimension')
        if parent in (None, ''):
            continue
        if str(parent) not in dimension_ids:
            _error('analytical_model.dimensions',
                   '维度 {0!r} 的 parent_dimension {1!r} 未声明'.format(
                       item.get('id'), parent), 'parent_dimension')
    return issues


def _validate_analytical_model(model: Any, source: str
                               ) -> List[DeclarationIssue]:
    """分析模型过滤契约校验（Spec §6.2，M3-T0）。

    - `dimensions[].filter_ops` 必须是白名单子集且非空；
    - `search_columns` / `runtime_params` 必须是字符串数组；
    - 维度表达式里的 `@name` 必须在 `runtime_params` 中声明（防拼写漂移）。
    """
    issues: List[DeclarationIssue] = []
    if not isinstance(model, Mapping) or not model:
        return issues

    def _error(path: str, message: str, key: str = '') -> None:
        issues.append(DeclarationIssue(
            level=ERROR, path=path, message=message, key=key,
            suggestion='', source=source))

    runtime_params: List[str] = []
    for index, name in enumerate(_as_list(model.get('runtime_params'))):
        if not isinstance(name, str) or not _RUNTIME_NAME.match(name):
            _error('analytical_model.runtime_params[{0}]'.format(index),
                   'runtime_params 只能声明标识符名称（实际 {0!r}）'.format(name),
                   'runtime_params')
            continue
        if name in runtime_params:
            _error('analytical_model.runtime_params[{0}]'.format(index),
                   'runtime_params 存在重复项 {0!r}'.format(name), 'runtime_params')
        runtime_params.append(name)
    declared_runtime = set(runtime_params)

    def _check_tokens(fragment: Any, path: str, key: str) -> None:
        if not isinstance(fragment, str):
            return
        for match in _RUNTIME_TOKEN.finditer(fragment):
            if match.group(1) not in declared_runtime:
                _error(path, '表达式引用未声明的运行期参数 @{0}'.format(
                    match.group(1)), key)

    for index, column in enumerate(_as_list(model.get('search_columns'))):
        if not isinstance(column, str) or not column.strip():
            _error('analytical_model.search_columns[{0}]'.format(index),
                   'search_columns 只能包含非空字符串', 'search_columns')
            continue
        _check_tokens(column, 'analytical_model.search_columns[{0}]'.format(index),
                      'search_columns')

    for index, item in enumerate(_as_list(model.get('dimensions'))):
        if not isinstance(item, Mapping):
            continue
        path = 'analytical_model.dimensions[{0}]'.format(index)
        ops = item.get('filter_ops')
        if ops is not None:
            if not isinstance(ops, list) or not ops:
                _error(path + '.filter_ops', 'filter_ops 必须是非空数组', 'filter_ops')
            else:
                unknown = [str(op) for op in ops
                           if str(op) not in ANALYTICS_FILTER_OPS]
                if unknown:
                    _error(path + '.filter_ops',
                           '未知过滤算子 {0}（允许 {1}）'.format(
                               unknown, '/'.join(sorted(ANALYTICS_FILTER_OPS))),
                           'filter_ops')
                if len({str(op) for op in ops}) != len(ops):
                    _error(path + '.filter_ops', 'filter_ops 存在重复项', 'filter_ops')
        _check_tokens(item.get('field'), path + '.field', 'filter_ops')
    return issues


def validate_master_data_profile_merge(profile: Any, source: str
                                       ) -> List[DeclarationIssue]:
    """[B1-0b 2026-12-23] master_data_profile.merge 声明校验（形态 + 交叉约束）。"""
    issues: List[DeclarationIssue] = []
    if not isinstance(profile, Mapping):
        return issues
    merge = profile.get('merge')
    if merge is None:
        return issues
    if not isinstance(merge, Mapping):
        issues.append(DeclarationIssue(
            level=ERROR, path='master_data_profile.merge',
            message='master_data_profile.merge 必须是映射',
            key='merge', source=source))
        return issues

    issues.extend(validate_keys('master_data_profile.merge', merge,
                                source=source,
                                prefix='master_data_profile.merge'))

    def _err(path: str, message: str, key: str = '') -> None:
        issues.append(DeclarationIssue(
            level=ERROR, path=path, message=message, key=key, source=source))

    enabled = merge.get('enabled', False)
    if not isinstance(enabled, bool):
        _err('master_data_profile.merge.enabled', 'merge.enabled 必须是布尔值', 'enabled')

    references = merge.get('references')
    person_refs = merge.get('person_references')
    person_ref_tables: set = set()
    if references is not None and not isinstance(references, list):
        _err('master_data_profile.merge.references', 'merge.references 必须是数组', 'references')
        references = None
    for index, item in enumerate(references or ()):
        prefix = 'master_data_profile.merge.references[{0}]'.format(index)
        issues.extend(validate_keys('master_data_profile.merge.reference', item,
                                    source=source, prefix=prefix))
        if isinstance(item, Mapping):
            if not isinstance(item.get('table'), str) or not item.get('table', '').strip():
                _err(prefix + '.table', 'merge.references[].table 必须是非空字符串', 'table')
            if not isinstance(item.get('column'), str) or not item.get('column', '').strip():
                _err(prefix + '.column', 'merge.references[].column 必须是非空字符串', 'column')
            if item.get('role') not in (None, '') and (
                    not isinstance(item.get('role'), str) or not item.get('role').strip()):
                _err(prefix + '.role', 'merge.references[].role 必须是非空字符串', 'role')

    if person_refs is not None and not isinstance(person_refs, list):
        _err('master_data_profile.merge.person_references',
             'merge.person_references 必须是数组', 'person_references')
        person_refs = None
    for index, item in enumerate(person_refs or ()):
        prefix = 'master_data_profile.merge.person_references[{0}]'.format(index)
        issues.extend(validate_keys('master_data_profile.merge.reference', item,
                                    source=source, prefix=prefix))
        if isinstance(item, Mapping):
            table = item.get('table')
            if not isinstance(table, str) or not table.strip():
                _err(prefix + '.table', 'merge.person_references[].table 必须是非空字符串', 'table')
            else:
                person_ref_tables.add(table)
            if not isinstance(item.get('column'), str) or not item.get('column', '').strip():
                _err(prefix + '.column', 'merge.person_references[].column 必须是非空字符串', 'column')

    conflict_keys = merge.get('person_conflict_keys')
    if conflict_keys is not None and not isinstance(conflict_keys, list):
        _err('master_data_profile.merge.person_conflict_keys',
             'merge.person_conflict_keys 必须是数组', 'person_conflict_keys')
        conflict_keys = None
    for index, item in enumerate(conflict_keys or ()):
        prefix = 'master_data_profile.merge.person_conflict_keys[{0}]'.format(index)
        issues.extend(validate_keys('master_data_profile.merge.conflict_key', item,
                                    source=source, prefix=prefix))
        if not isinstance(item, Mapping):
            continue
        table = item.get('table')
        if not isinstance(table, str) or not table.strip():
            _err(prefix + '.table', 'person_conflict_keys[].table 必须是非空字符串', 'table')
        elif table not in person_ref_tables:
            _err(prefix + '.table',
                 'person_conflict_keys[].table {0!r} 未出现在 person_references'.format(table),
                 'table')
        keys = item.get('keys')
        if not isinstance(keys, list) or not keys:
            _err(prefix + '.keys', 'person_conflict_keys[].keys 必须是非空数组', 'keys')
        if not isinstance(item.get('reason'), str) or not item.get('reason', '').strip():
            _err(prefix + '.reason', 'person_conflict_keys[].reason 必须是非空字符串', 'reason')

    forbidden = merge.get('forbidden_direct_tables')
    if forbidden is not None:
        if not isinstance(forbidden, list) or any(
                not isinstance(t, str) or not t.strip() for t in forbidden):
            _err('master_data_profile.merge.forbidden_direct_tables',
                 'merge.forbidden_direct_tables 必须是非空字符串数组',
                 'forbidden_direct_tables')

    if enabled is True and not references:
        _err('master_data_profile.merge.references',
             'merge.enabled=true 时 references 必须非空', 'references')
    if enabled is False and references:
        _err('master_data_profile.merge.references',
             'merge.enabled=false 时不得声明 references（死配置）', 'references')
    return issues


def _validate_validation_guards(data: Mapping, source: str) -> List[DeclarationIssue]:
    """[DTBO-09 M5] validation_guards 顶层列表与条目字段形态校验。"""
    issues: List[DeclarationIssue] = []
    raw = data.get('validation_guards')
    if raw is None:
        return issues
    if not isinstance(raw, list):
        issues.append(DeclarationIssue(
            level=ERROR, path='validation_guards',
            message='validation_guards 必须是列表',
            key='validation_guards', source=source))
        return issues
    from meta.core import state_machine_contract as _smc
    object_id = str(data.get('id') or '')
    for index, item in enumerate(raw):
        prefix = 'validation_guards[{0}]'.format(index)
        issues.extend(validate_keys(
            'validation_guard_item', item, source=source, prefix=prefix))
        if not isinstance(item, Mapping):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix,
                message='validation_guards 条目必须是映射',
                key='validation_guards', source=source))
            continue
        guard_id = item.get('id')
        if not isinstance(guard_id, str) or not guard_id.strip():
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.id',
                message='validation_guards.id 必须是非空字符串',
                key='id', source=source))
        guard_type = item.get('type')
        if guard_type not in VALIDATION_GUARD_TYPES:
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.type',
                message='validation_guards.type 非法: {0!r}（允许 {1}）'.format(
                    guard_type, '/'.join(sorted(VALIDATION_GUARD_TYPES))),
                key='type', source=source))
        handler = item.get('handler')
        if not isinstance(handler, str) or not VALIDATION_GUARD_HANDLER_RE.match(
                handler.strip()):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.handler',
                message='validation_guards.handler 必须形如 module:callable'
                        '（允许 Class.method），实际 {0!r}'.format(handler),
                key='handler', source=source))
        severity = item.get('severity')
        if severity not in VALIDATION_GUARD_SEVERITIES:
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.severity',
                message='validation_guards.severity 非法: {0!r}（允许 {1}）'.format(
                    severity, '/'.join(sorted(VALIDATION_GUARD_SEVERITIES))),
                key='severity', source=source))
        message = item.get('message')
        if not isinstance(message, str) or not message.strip():
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.message',
                message='validation_guards.message 必须是非空字符串',
                key='message', source=source))
        for trigger_issue in _smc.validate_trigger_list(
                item.get('trigger'), object_id=object_id, path=prefix):
            issues.append(DeclarationIssue(
                level=ERROR, path=trigger_issue.field,
                message='[{0}] {1}'.format(
                    trigger_issue.reason, trigger_issue.message),
                key='trigger', source=source))
        if 'conservation_chain' in item:
            issues.extend(_validate_conservation_chain(
                item.get('conservation_chain'), source, prefix + '.conservation_chain'))
    return issues


def _validate_conservation_chain(block: Any, source: str,
                                 prefix: str) -> List[DeclarationIssue]:
    """[DTBO-14] conservation_chain 注记形态校验（跨对象解析由 domain_tx_bo_gate 负责）。"""
    if not isinstance(block, Mapping):
        return [DeclarationIssue(
            level=ERROR, path=prefix,
            message='conservation_chain 必须是映射（chain/op/scope/handler_ref）',
            key='conservation_chain', source=source)]
    issues = list(validate_keys(
        'conservation_chain', block, source=source, prefix=prefix))
    chain = block.get('chain')
    if not isinstance(chain, list) or not (2 <= len(chain) <= 4):
        issues.append(DeclarationIssue(
            level=ERROR, path=prefix + '.chain',
            message='conservation_chain.chain 必须是 2–4 段 bo.field 列表',
            key='chain', source=source))
    else:
        normalized = [str(seg).strip() for seg in chain]
        if any(not CONSERVATION_CHAIN_SEGMENT_RE.match(seg) for seg in normalized):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.chain',
                message='conservation_chain.chain 每段必须形如 bo.field',
                key='chain', source=source))
        elif len(set(normalized)) != len(normalized):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.chain',
                message='conservation_chain.chain 不得含重复段',
                key='chain', source=source))
    op = block.get('op')
    if op not in CONSERVATION_CHAIN_OPS:
        issues.append(DeclarationIssue(
            level=ERROR, path=prefix + '.op',
            message='conservation_chain.op 非法: {0!r}（允许 {1}）'.format(
                op, '/'.join(sorted(CONSERVATION_CHAIN_OPS))),
            key='op', source=source))
    scope = block.get('scope')
    if scope not in CONSERVATION_CHAIN_SCOPES:
        issues.append(DeclarationIssue(
            level=ERROR, path=prefix + '.scope',
            message='conservation_chain.scope 非法: {0!r}（允许 {1}）'.format(
                scope, '/'.join(sorted(CONSERVATION_CHAIN_SCOPES))),
            key='scope', source=source))
    handler_ref = block.get('handler_ref')
    if not isinstance(handler_ref, str) or not VALIDATION_GUARD_HANDLER_RE.match(
            handler_ref.strip()):
        issues.append(DeclarationIssue(
            level=ERROR, path=prefix + '.handler_ref',
            message='conservation_chain.handler_ref 必须形如 module:callable，'
                    '实际 {0!r}'.format(handler_ref),
            key='handler_ref', source=source))
    return issues


def validate_declaration(data: Any, source: str = '') -> List[DeclarationIssue]:
    """校验一个对象定义 YAML 的顶层及所有已知嵌套块。

    非对象定义（无顶层 `id:`）直接跳过——配置字典的顶层就是业务键。
    """
    if not isinstance(data, Mapping) or 'id' not in data:
        return []

    issues = validate_keys('bo', data, source=source)

    # [EM-P0-1 2026-12-18] 主数据治理画像：必须是映射 + 仅允许 5 个已知子键
    profile = data.get('master_data_profile')
    if profile is not None and not isinstance(profile, Mapping):
        issues.append(DeclarationIssue(
            level=ERROR, path='master_data_profile',
            message='master_data_profile 必须是映射',
            key='master_data_profile', source=source))
    else:
        issues.extend(validate_keys('master_data_profile', profile,
                                    source=source, prefix='master_data_profile'))
        issues.extend(validate_master_data_profile_merge(profile, source))

    # [B1-0c 2026-12-23] 有效期端点语义：half_open | as_of_latest
    temporal = data.get('temporal_semantics')
    if temporal not in (None, ''):
        if not isinstance(temporal, str) or temporal not in TEMPORAL_SEMANTICS_VALUES:
            issues.append(DeclarationIssue(
                level=ERROR, path='temporal_semantics',
                message='temporal_semantics 取值必须是 {0}（实际 {1!r}）'.format(
                    '/'.join(sorted(TEMPORAL_SEMANTICS_VALUES)), temporal),
                key='temporal_semantics', source=source))

    # [tenant-bo M2] 视图别名基对象 / partial unique predicate 声明校验
    issues.extend(validate_view_base_declaration(data, source))
    issues.extend(validate_alternative_key_predicates(data, source))

    # [MTD 2026-12-23] 系统对象声明：键白名单 + 角色/形态校验
    system_object = data.get('system_object')
    if system_object is not None and not isinstance(system_object, Mapping):
        issues.append(DeclarationIssue(
            level=ERROR, path='system_object',
            message='system_object 必须是映射', key='system_object', source=source))
    elif isinstance(system_object, Mapping):
        issues.extend(validate_keys(
            'system_object', system_object, source=source, prefix='system_object'))
        role = system_object.get('role')
        if role not in SYSTEM_OBJECT_ROLES:
            issues.append(DeclarationIssue(
                level=ERROR, path='system_object.role',
                message='system_object.role 非法: {0!r}（允许 derived_view/system_reference）'.format(role),
                key='role', source=source))
        derived_from = system_object.get('derived_from')
        if role == 'derived_view' and (
                not isinstance(derived_from, str) or not derived_from.strip()):
            issues.append(DeclarationIssue(
                level=ERROR, path='system_object.derived_from',
                message='role=derived_view 必须声明非空 derived_from',
                key='derived_from', source=source))
        elif derived_from is not None and (
                not isinstance(derived_from, str) or not derived_from.strip()):
            issues.append(DeclarationIssue(
                level=ERROR, path='system_object.derived_from',
                message='derived_from 必须是非空字符串',
                key='derived_from', source=source))
        for key in ('owner', 'reason'):
            value = system_object.get(key)
            if not isinstance(value, str) or not value.strip():
                issues.append(DeclarationIssue(
                    level=ERROR, path='system_object.{0}'.format(key),
                    message='system_object.{0} 必须是非空字符串'.format(key),
                    key=key, source=source))
        reason = system_object.get('reason')
        if isinstance(reason, str) and reason.strip() and len(reason.strip()) < 8:
            issues.append(DeclarationIssue(
                level=ERROR, path='system_object.reason',
                message='system_object.reason 必须为可读理由（去空白≥8 字符）',
                key='reason', source=source))
        write_owner = system_object.get('write_owner')
        if write_owner is not None and (
                not isinstance(write_owner, str) or not write_owner.strip()):
            issues.append(DeclarationIssue(
                level=ERROR, path='system_object.write_owner',
                message='system_object.write_owner 必须是非空字符串',
                key='write_owner', source=source))
        constraint = system_object.get('constraint')
        if constraint is not None:
            if not isinstance(constraint, Mapping):
                issues.append(DeclarationIssue(
                    level=ERROR, path='system_object.constraint',
                    message='system_object.constraint 必须是映射 {field, value|values}',
                    key='constraint', source=source))
            else:
                issues.extend(validate_keys(
                    'system_object.constraint', constraint, source=source,
                    prefix='system_object.constraint'))
                c_field = constraint.get('field')
                if not isinstance(c_field, str) or not c_field.strip():
                    issues.append(DeclarationIssue(
                        level=ERROR, path='system_object.constraint.field',
                        message='constraint.field 必须是非空字符串',
                        key='field', source=source))
                if 'value' not in constraint and 'values' not in constraint:
                    issues.append(DeclarationIssue(
                        level=ERROR, path='system_object.constraint',
                        message='constraint 必须声明 value 或 values',
                        key='constraint', source=source))

    # [DP-06 2026-11-22] API 动作声明契约（id 唯一、crud 的 method/path）
    from meta.core.api_action_contract import check_actions
    for path, message in check_actions(_as_list(data.get('actions'))):
        issues.append(DeclarationIssue(
            level=ERROR, path=path, message=message, key='actions',
            suggestion='', source=source))

    document = data.get('document')
    issues.extend(validate_keys('document', document, source=source,
                                prefix='document'))
    if isinstance(document, Mapping) and isinstance(document.get('numbering'), Mapping):
        issues.extend(validate_keys(
            'document.numbering', document.get('numbering'), source=source,
            prefix='document.numbering'))
    if isinstance(data.get('numbering'), Mapping):
        issues.extend(validate_keys(
            'numbering', data.get('numbering'), source=source,
            prefix='numbering'))

    # [B7 2026-12-15] 嵌套声明校验：语义/PII 枚举与未知键、删除策略、审批块
    issues.extend(_validate_semantics_blocks(data, source))
    deletion_policy = data.get('deletion_policy')
    issues.extend(validate_keys('deletion_policy', deletion_policy,
                                source=source, prefix='deletion_policy'))
    if isinstance(deletion_policy, Mapping):
        mode = deletion_policy.get('mode')
        if mode not in (None, '', 'restrict', 'cascade'):
            issues.append(DeclarationIssue(
                level=ERROR, path='deletion_policy.mode',
                message='deletion_policy.mode 非法: {0!r}（允许 restrict/cascade）'.format(mode),
                key='mode', source=source))
        for list_key in ('restrict_on', 'cascade_delete'):
            raw_items = deletion_policy.get(list_key)
            if raw_items is None:
                continue
            if not isinstance(raw_items, list):
                issues.append(DeclarationIssue(
                    level=ERROR, path='deletion_policy.{0}'.format(list_key),
                    message='{0} 必须是数组'.format(list_key),
                    key=list_key, source=source))
                continue
            for index, target in enumerate(raw_items):
                issues.extend(validate_keys(
                    'deletion_policy.target', target, source=source,
                    prefix='deletion_policy.{0}[{1}]'.format(list_key, index)))
    issues.extend(validate_keys('approval', data.get('approval'),
                                source=source, prefix='approval'))

    # [P4-5a 2026-11-23] 状态动作并发策略
    issues.extend(validate_keys('concurrency', data.get('concurrency'),
                                source=source, prefix='concurrency'))

    # [SSC 2026-12-18] 域共享中心 Adapter _profile 声明
    issues.extend(validate_keys('shared_service', data.get('shared_service'),
                                source=source, prefix='shared_service'))

    # [P4-5b 2026-11-23] 审计声明（动作块 + history）
    audit = data.get('audit')
    issues.extend(validate_keys('audit', audit, source=source, prefix='audit'))
    if isinstance(audit, Mapping):
        for name in ('create', 'update', 'delete', 'associate', 'dissociate'):
            issues.extend(validate_keys(
                'audit.action', audit.get(name), source=source,
                prefix='audit.{0}'.format(name)))
        for name, config in _as_dict(audit.get('actions')).items():
            issues.extend(validate_keys(
                'audit.action', config, source=source,
                prefix='audit.actions.{0}'.format(name)))
        issues.extend(validate_keys(
            'audit.history', audit.get('history'), source=source,
            prefix='audit.history'))
        issues.extend(_validate_audit_shapes(audit, source))

    for index, item in enumerate(_as_list(data.get('states'))):
        issues.extend(validate_keys(
            'state_item', item, source=source, prefix='states[{0}]'.format(index)))
        if isinstance(item, Mapping):
            for guard_index, guard in enumerate(_as_list(item.get('guards'))):
                issues.extend(validate_keys(
                    'guard_item', guard, source=source,
                    prefix='states[{0}].guards[{1}]'.format(index, guard_index)))

    # [DTBO-12] states / transitions 结构与成员校验统一委派 state_machine_contract
    from meta.core.state_machine_contract import STRUCTURAL_REASONS, validate as _validate_state_machine

    _sm_paths = {issue.path for issue in issues}
    for sm_issue in _validate_state_machine(str(data.get('id') or ''), data, strict=False):
        if sm_issue.severity != 'error' or sm_issue.reason not in STRUCTURAL_REASONS:
            continue
        path = sm_issue.field
        if path == 'rules' or path.startswith('rules['):
            continue  # rules 结构由既有规则校验覆盖，避免重复报错
        if path.startswith('states[') and any(
                item_path.startswith(path + '.') for item_path in _sm_paths):
            continue  # 未知键已定位到具体字段时，不重复报缺失 code
        issues.append(DeclarationIssue(
            level=ERROR, path=path, message=sm_issue.message,
            key=path.rsplit('.', 1)[-1], source=source))

    # [C5 2026-11-21] 对象级守卫声明
    for index, item in enumerate(_as_list(data.get('guards'))):
        issues.extend(validate_keys(
            'guard_item', item, source=source, prefix='guards[{0}]'.format(index)))
    # [DTBO-09 M5 2026-12-25] 业务不变量守卫登记（declarative registry）
    issues.extend(_validate_validation_guards(data, source))

    # [MD-IDR 2026-12-22] 关系契约元数据（enforcement/role_constraint/target_constraint/merge_policy）
    for index, item in enumerate(_as_list(data.get('relations'))):
        issues.extend(validate_keys(
            'relation_item', item, source=source,
            prefix='relations[{0}]'.format(index)))
        if isinstance(item, Mapping):
            for nested in ('role_constraint', 'target_constraint'):
                raw = item.get(nested)
                if raw is not None and not isinstance(raw, Mapping):
                    issues.append(DeclarationIssue(
                        level=ERROR,
                        path='relations[{0}].{1}'.format(index, nested),
                        message='{0} 必须是映射'.format(nested),
                        key=nested, source=source))
                else:
                    issues.extend(validate_keys(
                        'relation_constraint', raw, source=source,
                        prefix='relations[{0}].{1}'.format(index, nested)))
            # [ORG-ALIGN-P0-1] discriminator 结构键校验
            discriminator = item.get('discriminator')
            if discriminator is not None and not isinstance(discriminator, Mapping):
                issues.append(DeclarationIssue(
                    level=ERROR,
                    path='relations[{0}].discriminator'.format(index),
                    message='discriminator 必须是映射', key='discriminator',
                    source=source))
            else:
                issues.extend(validate_keys(
                    'relation_discriminator', discriminator, source=source,
                    prefix='relations[{0}].discriminator'.format(index)))

    # [REL-C 2026-12-23] 关系声明 local 校验（单一实现 relation_contract）
    from meta.core import relation_contract as _relation_contract
    for item in _relation_contract.validate_relation_local(
            data, str(data.get('id') or '')):
        if str(item.get('severity') or 'error').lower() != 'error':
            continue
        issues.append(DeclarationIssue(
            level=ERROR,
            path='relations[{0}]'.format(item.get('relation') or ''),
            message='[{0}] {1}'.format(item.get('code'), item.get('message')),
            key='relations', source=source))

    # [MD-IDR 2026-12-22] 字段只读快照来源声明
    for index, field in enumerate(_as_list(data.get('fields'))):
        if not isinstance(field, Mapping) or 'snapshot_source' not in field:
            continue
        snapshot = field.get('snapshot_source')
        if not isinstance(snapshot, Mapping):
            issues.append(DeclarationIssue(
                level=ERROR,
                path='fields[{0}].snapshot_source'.format(field.get('id') or index),
                message='snapshot_source 必须是映射',
                key='snapshot_source', source=source))
            continue
        issues.extend(validate_keys(
            'field_snapshot', snapshot, source=source,
            prefix='fields[{0}].snapshot_source'.format(field.get('id') or index)))
        # [MTD 2026-12-23] 失效策略与 TTL 校验（D-MTD-08）
        invalidation = snapshot.get('invalidation')
        if invalidation is not None and invalidation not in SNAPSHOT_INVALIDATION_VALUES:
            issues.append(DeclarationIssue(
                level=ERROR,
                path='fields[{0}].snapshot_source.invalidation'.format(field.get('id') or index),
                message='snapshot_source.invalidation 非法: {0!r}（允许 read_through/on_write/ttl）'.format(
                    invalidation),
                key='invalidation', source=source))
        ttl_seconds = snapshot.get('ttl_seconds')
        if ttl_seconds is not None and (
                not isinstance(ttl_seconds, int) or isinstance(ttl_seconds, bool)
                or ttl_seconds <= 0):
            issues.append(DeclarationIssue(
                level=ERROR,
                path='fields[{0}].snapshot_source.ttl_seconds'.format(field.get('id') or index),
                message='snapshot_source.ttl_seconds 必须是正整数',
                key='ttl_seconds', source=source))
        if invalidation == 'ttl' and ttl_seconds is None:
            issues.append(DeclarationIssue(
                level=ERROR,
                path='fields[{0}].snapshot_source.ttl_seconds'.format(field.get('id') or index),
                message='invalidation=ttl 必须声明 ttl_seconds',
                key='ttl_seconds', source=source))

    # [OMC-M0 2026-12-22] 字段级 deprecated/projection_source/semantic_role 与对象 lifecycle
    for index, field in enumerate(_as_list(data.get('fields'))):
        if not isinstance(field, Mapping):
            continue
        fid = field.get('id') or index
        if 'deprecated' in field and not isinstance(field.get('deprecated'), bool):
            issues.append(DeclarationIssue(
                level=ERROR, path='fields[{0}].deprecated'.format(fid),
                message='deprecated 必须是布尔值',
                key='deprecated', source=source))
        role = field.get('semantic_role')
        if role is not None and role not in SEMANTIC_ROLES:
            issues.append(DeclarationIssue(
                level=ERROR, path='fields[{0}].semantic_role'.format(fid),
                message='semantic_role 非法: {0!r}'.format(role),
                key='semantic_role', source=source))
        if 'projection_source' not in field:
            continue
        projection = field.get('projection_source')
        if not isinstance(projection, Mapping):
            issues.append(DeclarationIssue(
                level=ERROR, path='fields[{0}].projection_source'.format(fid),
                message='projection_source 必须是映射',
                key='projection_source', source=source))
            continue
        issues.extend(validate_keys(
            'field_projection', projection, source=source,
            prefix='fields[{0}].projection_source'.format(fid)))
        canonical_filter = projection.get('canonical_filter')
        if canonical_filter is not None and not isinstance(canonical_filter, Mapping):
            issues.append(DeclarationIssue(
                level=ERROR, path='fields[{0}].projection_source.canonical_filter'.format(fid),
                message='projection_source.canonical_filter 必须是映射',
                key='canonical_filter', source=source))
        elif isinstance(canonical_filter, Mapping):
            for fkey, fvalue in canonical_filter.items():
                if not isinstance(fkey, str) or not fkey.strip():
                    issues.append(DeclarationIssue(
                        level=ERROR, path='fields[{0}].projection_source.canonical_filter'.format(fid),
                        message='canonical_filter 键必须是非空字段名', key='canonical_filter',
                        source=source))
                if not isinstance(fvalue, str) or not fvalue.strip():
                    issues.append(DeclarationIssue(
                        level=ERROR, path='fields[{0}].projection_source.canonical_filter.{1}'.format(fid, fkey),
                        message='canonical_filter 值必须是字符串（支持 $self.<field> / $policy.<path>）',
                        key='canonical_filter', source=source))
        mode = projection.get('mode')
        if mode is not None and mode not in PROJECTION_MODES:
            issues.append(DeclarationIssue(
                level=ERROR, path='fields[{0}].projection_source.mode'.format(fid),
                message='projection_source.mode 非法: {0!r}'.format(mode),
                key='mode', source=source))

    # [ITEM-LOC 2026-12-23] 字段级多态引用 profile / 条件允许（元模型契约单点声明）
    for field in (data.get('fields') or []):
        if not isinstance(field, Mapping):
            continue
        fid = str(field.get('id') or '')
        if 'reference_profile' in field:
            ref = field.get('reference_profile')
            if isinstance(ref, str):
                if not ref.strip():
                    issues.append(DeclarationIssue(
                        level=ERROR, path='fields[{0}].reference_profile'.format(fid),
                        message='reference_profile 不能为空字符串',
                        key='reference_profile', source=source))
            elif isinstance(ref, Mapping):
                issues.extend(validate_keys(
                    'reference_profile', ref, source=source,
                    prefix='fields[{0}].reference_profile'.format(fid)))
                if not isinstance(ref.get('profile'), str) or not ref.get('profile', '').strip():
                    issues.append(DeclarationIssue(
                        level=ERROR, path='fields[{0}].reference_profile.profile'.format(fid),
                        message='reference_profile.profile 必须是非空字符串',
                        key='profile', source=source))
                if 'when' in ref:
                    when = ref.get('when')
                    if not isinstance(when, Mapping):
                        issues.append(DeclarationIssue(
                            level=ERROR, path='fields[{0}].reference_profile.when'.format(fid),
                            message='reference_profile.when 必须是映射',
                            key='when', source=source))
                    else:
                        issues.extend(validate_keys(
                            'field_condition', when, source=source,
                            prefix='fields[{0}].reference_profile.when'.format(fid)))
            else:
                issues.append(DeclarationIssue(
                    level=ERROR, path='fields[{0}].reference_profile'.format(fid),
                    message='reference_profile 必须是字符串或 {profile, when} 映射',
                    key='reference_profile', source=source))
        if 'allowed_when' in field:
            allowed = field.get('allowed_when')
            if not isinstance(allowed, Mapping):
                issues.append(DeclarationIssue(
                    level=ERROR, path='fields[{0}].allowed_when'.format(fid),
                    message='allowed_when 必须是映射',
                    key='allowed_when', source=source))
            else:
                issues.extend(validate_keys(
                    'field_condition', allowed, source=source,
                    prefix='fields[{0}].allowed_when'.format(fid)))

    bounded_context = data.get('bounded_context')
    if bounded_context is not None and (
            not isinstance(bounded_context, str) or not bounded_context.strip()):
        issues.append(DeclarationIssue(
            level=ERROR, path='bounded_context',
            message='bounded_context 必须是非空字符串',
            key='bounded_context', source=source))

    lifecycle = data.get('lifecycle')
    if lifecycle is not None:
        if not isinstance(lifecycle, Mapping):
            issues.append(DeclarationIssue(
                level=ERROR, path='lifecycle', message='lifecycle 必须是映射',
                key='lifecycle', source=source))
        else:
            issues.extend(validate_keys(
                'object_lifecycle', lifecycle, source=source, prefix='lifecycle'))
            status = lifecycle.get('status')
            if status is not None and status not in LIFECYCLE_STATUSES:
                issues.append(DeclarationIssue(
                    level=ERROR, path='lifecycle.status',
                    message='lifecycle.status 非法: {0!r}'.format(status),
                    key='status', source=source))
    if 'deprecated' in data and not isinstance(data.get('deprecated'), bool):
        issues.append(DeclarationIssue(
            level=ERROR, path='deprecated', message='deprecated 必须是布尔值',
            key='deprecated', source=source))

    # [SSOT-G1 2026-12-22] 对象级通用元数据键：legacy_registry / parity_registry / write_owners
    for block_key, kind, label in (
        ('legacy_registry', 'legacy_registry', '退场登记'),
        ('parity_registry', 'parity_registry', 'parity 检查'),
        ('write_owners', 'write_owners', '写手归属'),
    ):
        if block_key not in data:
            continue
        block = data.get(block_key)
        if not isinstance(block, list):
            issues.append(DeclarationIssue(
                level=ERROR, path=block_key,
                message='{0} 必须是列表'.format(block_key),
                key=block_key, source=source))
            continue
        for index, item in enumerate(block):
            path = '{0}[{1}]'.format(block_key, index)
            if not isinstance(item, Mapping):
                issues.append(DeclarationIssue(
                    level=ERROR, path=path,
                    message='{0}{1} 必须是映射'.format(block_key, label),
                    key=block_key, source=source))
                continue
            issues.extend(validate_keys(
                kind, item, source=source, prefix=path))
            if block_key == 'legacy_registry':
                mode = item.get('mode')
                if mode is not None and mode not in LEGACY_MODES:
                    issues.append(DeclarationIssue(
                        level=ERROR, path=path + '.mode',
                        message='legacy_registry.mode 非法: {0!r}'.format(mode),
                        key='mode', source=source))
            elif block_key == 'parity_registry':
                severity = item.get('severity')
                if severity is not None and severity not in PARITY_SEVERITIES:
                    issues.append(DeclarationIssue(
                        level=ERROR, path=path + '.severity',
                        message='parity_registry.severity 非法: {0!r}'.format(severity),
                        key='severity', source=source))
            else:
                readonly = item.get('readonly')
                if readonly is not None and not isinstance(readonly, bool):
                    issues.append(DeclarationIssue(
                        level=ERROR, path=path + '.readonly',
                        message='write_owners.readonly 必须是布尔值',
                        key='readonly', source=source))

    seeds = data.get('seeds')
    issues.extend(validate_keys('seeds', seeds, source=source, prefix='seeds'))
    if isinstance(seeds, Mapping):
        for index, item in enumerate(_as_list(seeds.get('types'))):
            issues.extend(validate_keys(
                'seeds.type_item', item, source=source,
                prefix='seeds.types[{0}]'.format(index)))

    # [DP-02 2026-11-22] 默认值推导声明
    for index, item in enumerate(_as_list(data.get('defaults'))):
        issues.extend(validate_keys(
            'defaults.item', item, source=source,
            prefix='defaults[{0}]'.format(index)))

    # [DP-04 2026-11-22] 计算字段声明
    for index, item in enumerate(_as_list(data.get('computed'))):
        issues.extend(validate_keys(
            'computed.item', item, source=source,
            prefix='computed[{0}]'.format(index)))
        # [§23.13 2026-11-29] filter 支持单个映射或列表，逐项校验键集
        raw_filter = item.get('filter') if isinstance(item, Mapping) else None
        raw_filters = [raw_filter] if isinstance(raw_filter, Mapping) \
            else _as_list(raw_filter)
        for f_index, f_item in enumerate(raw_filters):
            issues.extend(validate_keys(
                'computed.filter', f_item, source=source,
                prefix='computed[{0}].filter[{1}]'.format(index, f_index)))

    # [DP-05 2026-11-22] 字段校验声明
    for index, item in enumerate(_as_list(data.get('validations'))):
        issues.extend(validate_keys(
            'validations.item', item, source=source,
            prefix='validations[{0}]'.format(index)))

    # [MDM 2026-11-22] 字段主控声明：字段 / 来源 / 合成顺序 / 冲突动作
    for index, item in enumerate(_as_list(data.get('mastered_by'))):
        issues.extend(validate_keys(
            'mastered_by.item', item, source=source,
            prefix='mastered_by[{0}]'.format(index)))

    doc_effect = data.get('doc_effect')
    issues.extend(validate_keys('doc_effect', doc_effect, source=source,
                                prefix='doc_effect'))
    if isinstance(doc_effect, Mapping):
        posting = doc_effect.get('posting')
        issues.extend(validate_keys('doc_effect.posting', posting,
                                    source=source, prefix='doc_effect.posting'))
        if isinstance(posting, Mapping):
            for index, item in enumerate(_as_list(posting.get('primitives'))):
                issues.extend(validate_keys(
                    'doc_effect.posting_item', item, source=source,
                    prefix='doc_effect.posting.primitives[{0}]'.format(index)))
        for index, item in enumerate(_as_list(doc_effect.get('faces'))):
            issues.extend(validate_keys(
                'doc_effect.faces_item', item, source=source,
                prefix='doc_effect.faces[{0}]'.format(index)))
        issues.extend(validate_keys('doc_effect.reversal', doc_effect.get('reversal'),
                                    source=source, prefix='doc_effect.reversal'))
        profile_block = doc_effect.get('reversal_profile')
        issues.extend(validate_keys('doc_effect.reversal_profile', profile_block,
                                    source=source,
                                    prefix='doc_effect.reversal_profile'))
        for block_name, block in (('reversal', doc_effect.get('reversal')),
                                  ('reversal_profile', profile_block)):
            if not isinstance(block, Mapping):
                continue
            for index, item in enumerate(_as_list(block.get('edges'))):
                issues.extend(validate_keys(
                    'doc_effect.reversal_edge', item, source=source,
                    prefix='doc_effect.{0}.edges[{1}]'.format(block_name, index)))

    doc_flow = data.get('doc_flow')
    issues.extend(validate_keys('doc_flow', doc_flow, source=source,
                                prefix='doc_flow'))
    if isinstance(doc_flow, Mapping):
        for index, item in enumerate(_as_list(doc_flow.get('pools'))):
            issues.extend(validate_keys(
                'doc_flow.pool_item', item, source=source,
                prefix='doc_flow.pools[{0}]'.format(index)))

    ui_config = data.get('ui_view_config')
    issues.extend(validate_keys('ui_view_config', ui_config, source=source,
                                prefix='ui_view_config'))
    for name, config in _as_dict(data.get('ui_view_configs')).items():
        issues.extend(validate_keys(
            'ui_view_config', config, source=source,
            prefix='ui_view_configs.{0}'.format(name)))

    # [M2 2026-11-30] 分析看板：键白名单之外还要校验取值与模型交叉引用。
    model = _as_dict(data.get('analytical_model'))
    if isinstance(ui_config, Mapping) and 'analytics_board' in ui_config:
        issues.extend(_validate_analytics_board(
            ui_config.get('analytics_board'), model, source,
            'ui_view_config.analytics_board'))
    for name, config in _as_dict(data.get('ui_view_configs')).items():
        if isinstance(config, Mapping) and 'analytics_board' in config:
            issues.extend(_validate_analytics_board(
                config.get('analytics_board'), model, source,
                'ui_view_configs.{0}.analytics_board'.format(name)))
    issues.extend(_validate_analytical_model(model, source))
    return issues


_PII_LEVELS = frozenset({'L1', 'L2', 'L3', 'L4'})
_PII_MASKS = frozenset({'auto', 'redacted', 'phone', 'email', 'name', 'last4'})


def _validate_semantics_blocks(data: Mapping[str, Any], source: str
                               ) -> List[DeclarationIssue]:
    """[B7 2026-12-15] semantics 嵌套校验：禁止未消费 sensitive 键，校验 pii 枚举/键。"""
    issues: List[DeclarationIssue] = []

    def _check(semantics: Any, prefix: str) -> None:
        if not isinstance(semantics, Mapping):
            return
        if 'sensitive' in semantics:
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.sensitive',
                message='semantics.sensitive 未被解析器消费，请改用 semantics.pii / sensitivity',
                key='sensitive', suggestion='pii', source=source))
        pii = semantics.get('pii')
        if pii in (None, ''):
            return
        if not isinstance(pii, Mapping):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.pii',
                message='semantics.pii 必须是映射', key='pii', source=source))
            return
        issues.extend(validate_keys(
            'semantics.pii', pii, source=source, prefix=prefix + '.pii'))
        level = pii.get('level')
        if level not in (None, '') and str(level) not in _PII_LEVELS:
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.pii.level',
                message='semantics.pii.level 非法: {0!r}（允许 L1/L2/L3/L4）'.format(level),
                key='level', source=source))
        mask = pii.get('mask')
        if mask not in (None, '') and str(mask) not in _PII_MASKS:
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.pii.mask',
                message='semantics.pii.mask 非法: {0!r}（允许 {1}）'.format(
                    mask, '/'.join(sorted(_PII_MASKS))),
                key='mask', source=source))
        revealable = pii.get('revealable')
        if revealable not in (None, True, False):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.pii.revealable',
                message='semantics.pii.revealable 必须是布尔值', key='revealable',
                source=source))
        code = pii.get('reveal_permission')
        if code not in (None, '') and not isinstance(code, str):
            issues.append(DeclarationIssue(
                level=ERROR, path=prefix + '.pii.reveal_permission',
                message='semantics.pii.reveal_permission 必须是字符串',
                key='reveal_permission', source=source))

    _check(data.get('semantics'), 'semantics')
    for index, field in enumerate(_as_list(data.get('fields'))):
        if isinstance(field, Mapping):
            field_id = field.get('id') or index
            _check(field.get('semantics'), 'fields[{0}].semantics'.format(field_id))
    return issues


def apply_baseline(issues: Iterable[DeclarationIssue],
                   baseline: Optional[Iterable[str]] = None
                   ) -> Tuple[List[DeclarationIssue], List[DeclarationIssue]]:
    """把命中基线的 ERROR 降级为 WARN。

    返回 `(remaining_errors, downgraded_warnings)`。基线为空时原样返回。
    """
    known = set(baseline if baseline is not None else load_baseline())
    remaining: List[DeclarationIssue] = []
    downgraded: List[DeclarationIssue] = []
    for issue in issues:
        if issue.level == ERROR and issue.fingerprint() in known:
            downgraded.append(DeclarationIssue(
                level=WARN, path=issue.path, message=issue.message, key=issue.key,
                suggestion=issue.suggestion, source=issue.source, line=issue.line))
        else:
            remaining.append(issue)
    return remaining, downgraded


def emit_issues(issues: Iterable[DeclarationIssue], *, source: str = '') -> None:
    """统一的出口：基线内降级 WARN；基线外按 `METADATA_CONTRACT` 告警或抛错。"""
    issues = list(issues)
    if not issues:
        return
    new_errors, baselined = apply_baseline(issues)
    for item in baselined:
        logger.warning("[DECLARATION] %s: %s（基线内，暂不阻断）",
                       source or item.source, item.message)
    if not new_errors:
        return
    if enforcement_mode() == 'enforce':
        raise DeclarationError(new_errors)
    for item in new_errors:
        logger.warning(
            "[C1] %s: %s%s", source or item.source, item.message,
            "（建议 {0}）".format(item.suggestion) if item.suggestion else '')


def load_baseline(path: Optional[Path] = None) -> List[str]:
    """读取基线指纹；文件缺失/损坏时返回空列表（不阻断加载）。"""
    target = Path(path) if path else BASELINE_PATH
    try:
        data = json.loads(target.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 - 基线只是豁免清单，读不到按空处理
        return []
    if isinstance(data, list):
        return [str(item) for item in data]
    if isinstance(data, Mapping):
        fingerprints = data.get('fingerprints')
        if isinstance(fingerprints, list):
            return [str(item) for item in fingerprints]
    return []


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, Mapping) else {}
