# -*- coding: utf-8 -*-
"""租户契约（P0：只定义分类，不改变任何运行时行为）

依据: docs/specs/spec-tenant-model-2026-11-17/spec.md §3.2 / §11.1
约定:
- tenant_id = 0 表示平台层（不可登录），业务租户从 1 开始；1 固定为 self 本企业。
- 三类集合互斥且覆盖 generated_schema.sql 全部表；新增表未分类时由
  meta/tests/test_tenant_classification.py 直接失败。
"""

from __future__ import annotations

from meta.core.tenant_tables_generated import (
    SCHEMA_EXEMPT_TABLES,
    SCHEMA_SHARED_TABLES,
    SCHEMA_TENANT_TABLES,
)

PLATFORM_TENANT_ID = 0
DEFAULT_TENANT_ID = 1
TENANT_TYPES = ("platform", "self", "customer")

# 平台层：元数据定义、权限"定义"、菜单、枚举、全局标准字典、测试残留表。不含业务数据。
PLATFORM_TABLES = frozenset({
    "business_objects",
    "data_permission_rules",
    "domains",
    "enum_types",
    "enum_values",
    # 全局标准字典：所有租户共享同一份，平台初始化脚本维护，不参与行级租户过滤
    "incoterms",  # Incoterms 2020 封闭标准集
    "regions",  # ISO 3166-1 + GB/T 2260 行政区划
    "reason_codes",  # 原因码全局字典（设备/质量/仓储等共享，无 tenant_id）
    "key_schemas",
    "menu_permissions",
    "menus",
    "permission_bundles",
    "permission_rules",
    "permission_set_data_permissions",
    "permission_set_dimension_scopes",
    "permission_set_permissions",
    "permission_sets",
    "permissions",
    # [SCM P0 2026-12-19] v179 历史表无 tenant_id（spec-scm-sales-master-data D1：
    # YAML 不声明 tenancy、保持现状）；平台层优先剔除，租户化列入 P2（§5 第 7 条）。
    "purchase_pricing_determinations",
    "relationships",
    "service_modules",
    "sub_domains",
    "tenants",
    "test_objects",
    "test_table",
    # CD-2：type_definitions 已租户化（tenant_id + 复合唯一键），不再属于平台表
    "versions",
})

# 例外：4 张属性表沿用原有 tenant_id 语义（0=平台共享定义 / N=租户私有），
# item_attribute_values 无 tenant_id（按 org 隔离），迁移与拦截器均不得改写。
EXEMPT_TABLES = frozenset({
    "attribute_definitions",
    "attribute_scopes",
    "batch_attribute_values",
    "item_attribute_values",
    "party_attribute_values",
})

# 平台运维总览视图：跨租户审计检索，仅管理员入口，不做租户行级过滤。
# 与 EXEMPT_TABLES 分开，避免稀释「属性表豁免」的语义。
PLATFORM_VIEWS = frozenset({"v_audit_all"})

# 其余全部业务/身份/平台能力运行表：P1 迁移统一加 tenant_id 并回填 1。
LEGACY_TENANT_TABLES = frozenset({
    "addresses",
    "adjustments",
    "allocation_results",
    "allocation_rules",
    "annotations",
    "app_deployments",
    "approval_policies",
    "approval_policy_conditions",
    "approval_policy_steps",
    "attachment_extraction_fields",
    "attachment_extractions",
    "attachment_links",
    "attachments",
    "audit_logs",
    "batch_selection_policies",
    "batches",
    "calc_details",
    "calc_procedure_steps",
    "calc_procedures",
    "calc_results",
    "calendar_days",
    "calendar_shifts",
    "calendars",
    "case_actions",
    "case_lines",
    "case_links",
    "case_types",
    "cases",
    "change_events",
    "change_request_lines",
    "change_requests",
    "change_subscriptions",
    "config_rule_terms",
    "config_rules",
    "configuration_components",
    "configuration_values",
    "configurations",
    "control_parameter_defs",
    "control_parameter_values",
    "cumulative_usages",
    "currencies",
    "currency_rates",
    "customer_accounts",
    "customer_invoice_lines",
    "customer_invoice_schedules",
    "customer_invoices",
    "customer_sales_orgs",
    "customer_salesperson_assignments",
    "data_permissions",
    "deliveries",
    "delivery_lines",
    "demand_allocations",
    "demand_trace_links",
    "divisions",
    "document_hu_links",
    "document_serial_links",
    "employee_data_scopes",
    "employee_shift_assignments",
    "employees",
    "engineering_change_lines",
    "engineering_changes",
    "exclusion_groups",
    "external_rate_sources",
    "factor_catalogs",
    "filter_variants",
    "fulfillment_orders",
    "fulfillment_routing_rules",
    "group_data_permissions",
    "handling_unit_items",
    "handling_units",
    "holds",
    "hu_transactions",
    "import_staging_rows",
    "integration_connection",
    "inventory_adjustment_lines",
    "inventory_adjustments",
    "inventory_balances",
    "inventory_count_lines",
    "inventory_counts",
    "inventory_reservations",
    "inventory_transactions",
    "item_groups",
    "item_structure_attributes",
    "item_structure_lines",
    "item_structures",
    "item_uom_conversions",
    "item_xrefs",
    "items",
    "line_type_assignments",
    "locations",
    "lookup_sequences",
    "message_occurrences",
    "migration_profiles",
    "notification_deliveries",
    "number_sequences",
    "operation_resource_requirements",
    "org_data_permissions",
    "org_members",
    "orgs",
    "parties",
    "party_addresses",
    "party_groups",
    "party_relations",
    "party_tax_registrations",
    "payment_term_lines",
    "payment_terms",
    "person_profiles",
    "pricing_determinations",
    "pricing_periods",
    "print_bindings",
    "print_runs",
    "print_templates",
    "process_instructions",
    "production_versions",
    "products",
    "project_structure_baselines",
    "project_task_dependencies",
    "project_tasks",
    "projects",
    "purchase_contract_lines",
    "purchase_contract_schedules",
    "purchase_contracts",
    "purchase_order_lines",
    "purchase_order_schedules",
    "purchase_orders",
    "rate_records",
    "rate_tables",
    "rate_types",
    "receipt_lines",
    "receipts",
    "requisition_lines",
    "requisitions",
    "resource_assignments",
    "resource_availabilities",
    "resource_capabilities",
    "resource_capacities",
    "resource_group_members",
    "resource_groups",
    "resource_rates",
    "resource_territory_assignments",
    "resources",
    "sales_contract_lines",
    "sales_contract_schedules",
    "sales_contracts",
    "sales_order_lines",
    "sales_order_schedules",
    "sales_orders",
    "sales_quotation_conversions",
    "sales_quotation_lines",
    "sales_quotations",
    "salesperson_territory_assignments",
    "salespersons",
    "serial_numbers",
    "serial_transactions",
    "service_catalog_items",
    "service_events",
    "service_request_lines",
    "service_requests",
    "shifts",
    "shipment_lines",
    "shipments",
    "skills",
    "sla_coverage_rules",
    "sla_coverages",
    "sla_milestones",
    "sourcing_mode_policies",
    "sourcing_rule_assignments",
    "sourcing_rule_lines",
    "sourcing_rules",
    "task_events",
    "task_runs",
    "task_templates",
    "task_worklogs",
    "tasks",
    "tax_classifications",
    "tax_codes",
    "tax_rates",
    "territories",
    "territory_account_assignments",
    "time_entries",
    "transfer_order_lines",
    "transfer_orders",
    "transfer_shipment_lines",
    "transfer_shipments",
    "uom_conversions",
    "uom_groups",
    "uoms",
    "usage_groups",
    "users",
    "vendor_accounts",
    "vendor_invoice_lines",
    "vendor_invoice_schedules",
    "vendor_invoices",
    "work_definition_operation_outputs",
    "work_definition_operations",
    "work_definition_sequences",
    "work_definitions",
    "work_order_components",
    "work_order_operations",
    "work_orders",
    "workflow_runs",
    "workflows",
})

# B2：schema 声明为真源（tools/gen_tenant_tables.py 生成），手工清单只作历史存量，取并集不丢表。
# 平台表优先于默认归类，保证三个集合仍然互斥。
EXEMPT_TABLES = (EXEMPT_TABLES | SCHEMA_EXEMPT_TABLES) - PLATFORM_TABLES
TENANT_SCOPED_TABLES = (
    (LEGACY_TENANT_TABLES | SCHEMA_TENANT_TABLES)
    - PLATFORM_TABLES - EXEMPT_TABLES - PLATFORM_VIEWS
)

ALL_TABLES = (
    PLATFORM_TABLES | EXEMPT_TABLES | PLATFORM_VIEWS
    | SCHEMA_SHARED_TABLES | TENANT_SCOPED_TABLES
)


def is_tenant_scoped(table: str) -> bool:
    """该表是否参与行级租户隔离（**反向默认**：未登记的表按租户表处理）。

    平台层、EXEMPT 表与 schema 声明 ``tenancy: shared`` 的表返回 False；其余一律 True，由调用方再用
    ``has_tenant_column`` 探针确认表上确有 ``tenant_id`` 列。
    这样新 BO 即使忘了登记，也不会默认变成跨租户可见。
    """
    if not table:
        return False
    return (
        table not in PLATFORM_TABLES
        and table not in EXEMPT_TABLES
        and table not in PLATFORM_VIEWS
        and table not in SCHEMA_SHARED_TABLES
    )


def resolve_tenant_db(tenant_id: int) -> str:
    """租户库文件解析（P0 恒返回主库，为 Silo 部署预留）。

    本期 Pool 模式：所有租户共用主库，由查询层强制 tenant_id 谓词。
    """
    if tenant_id is None:
        raise ValueError("tenant_id 不能为空")
    from meta.core.sql_config import DatabaseConfig

    return DatabaseConfig.from_env().db_path or "meta/architecture.db"
