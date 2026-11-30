# meta/services 业务服务索引

> 338 个业务服务模块按域分组。**先在「常见任务直达」找到文件，再 Read 该文件**，不要全局 grep。
> 所有文件均为 `meta/services/<name>.py`；`core/` 是引擎层，改动业务规则请优先来这里。

## 常见任务直达

| 需求 | 首选文件 |
|---|---|
| 销售订单改价 / 折扣 | `sales_order_pricing_service` · `sales_order_header_discount_service` |
| 采购订单校验 | `purchase_order_guard_service` · `purchase_contract_guard_service` |
| 库存扣减 / 过账 | `inventory_issue_service` · `inventory_posting_service` |
| 库存可用量 | `stock_availability_service` · `inventory_reservation_service` |
| 客户开票 / 收款 | `customer_invoice_service`（门面 250 行，方法见文末拆分索引） · `receipt_service`（门面 190 行，方法见文末拆分索引） |
| 供应商发票匹配 | `vendor_invoice_match_service` · `vendor_invoice_amount_service` |
| 供应商待开票台账 | `supplier_uninvoiced_service` · `supplier_uninvoiced_actions` |
| 工序委外（发料/收货/退料/冲销） | `subcontract_service` · `subcontract_pricing_service` |
| 工单关单 / 取消 | `work_order_closure_service` |
| 权限判定 | `permission_resolver` · `condition_permission_service` |
| 数据权限过滤 | `data_permission_filter` · `dimension_scope_engine` |
| 字段级脱敏 | `field_masking_service` · `field_policy_engine` |
| Excel 导入 / 导出 | `import_export_service`（门面 87 行，方法见文末拆分索引） · `async_import_service` |
| 单据编号 / 序列号 | `serial_number_service` · `document_number_service` |
| 审批任务 | `approval_task_service` · `document_approval_service` |
| 单据流转 | `doc_flow_service` · `doc_flow_action` |
| 审计追溯 | `audit_service` · `trace_service` · `change_event_dispatcher` |
| 客商主数据 | `org_service` · `party_relation_guard_service` |
| 层级 / 树查询 | `hierarchy_service` · `hierarchy_filter_service` |

## 按域清单

### 单据 / 订单（39）
`delivery_action_service` `delivery_discrepancy_confirm` `fulfillment_action_registrations` `fulfillment_order_service` `fulfillment_routing_service` `fulfillment_templates` `message_recorder` `purchase_contract_guard_service` `purchase_contract_invoice_action` `purchase_contract_price_action` `purchase_order_fulfillment_service` `purchase_order_guard_service` `requisition_contract_sourcing` `requisition_po_conversion` `sales_contract_guard_service` `sales_order_amount_service` `sales_order_expand_service` `sales_order_fulfillment_service` `sales_order_guard_service` `sales_order_header_discount_apply` `sales_order_header_discount_service` `sales_order_pricing_service` `sales_order_return_actions` `sales_quotation_actions` `sales_quotation_amount_service` `sales_quotation_conversion_service` `sales_quotation_guard_service` `sales_quotation_pricing_service` `shipment_service` `subcontract_pricing_service` `subcontract_service` `transfer_order_actions` `transfer_order_from_allocation` `transfer_order_guard_service` `transfer_order_service` `transfer_shipment_actions` `transfer_shipment_service` `work_order_execution_service` `work_order_service`

### 财务 / 往来（24）
`consignment_consumption_actions` `consignment_consumption_service` `consignment_service` `consignment_settlement_actions` `consignment_settlement_service` `currency_rate_guard_service` `customer_consignment_actions` `customer_consignment_service` `customer_invoice_actions` `customer_invoice_service`（门面 250 行，见文末拆分索引） `invoice_pricing_adapter` `payment_term_guard_service` `payment_term_schedule_service` `receipt_actions` `receipt_guard_service` `receipt_service`（门面 190 行，见文末拆分索引） `supplier_uninvoiced_actions` `supplier_uninvoiced_service` `tax_guard_service` `vendor_invoice_actions` `vendor_invoice_amount_service` `vendor_invoice_charge_allocation_service` `vendor_invoice_match_service` `vendor_payment_term_service`

### 权限 / 身份（36）
`attribute_scope_service` `auth_middleware` `auth_provider` `condition_permission_service` `confirmation_token_service` `data_permission_filter` `data_permission_generator` `data_permission_service` `dim_scope_relationship_includer` `dimension_scope_engine` `management_dimension_engine` `menu_auto_generator` `menu_permission_service` `permission_audit_service` `permission_bundle_service` `permission_cache` `permission_config_loader` `permission_dimension_engine` `permission_migration` `permission_resolver` `permission_service` `permission_set_consistency_audit` `permission_set_service` `permission_sync_service` `token_blacklist_service` `token_service` `token_version_service` `user_authenticate` `user_change_password` `user_get_current` `user_group_service` `user_logout` `user_reset_password` `user_update_profile` `write_scope_auditor` `write_scope_mode`

### 流程 / 规则（31）
`action_audit` `action_handlers` `action_policy` `billing_plan_actions` `bo_action_registrations` `case_action_policy` `condition_evaluator` `config_rule_guard_service` `configuration_guard_service` `doc_flow_action` `doc_flow_service` `document_type_guard_service` `internal_iso_actions` `item_structure_guard_service` `item_structure_rule_engine` `master_data_merge_actions` `notification_rule_service` `revision_guard` `row_action_availability` `rule_catalog_service` `rule_config_publish_service` `rule_hold_service` `rule_simulate_service` `sales_config_guard_service` `state_rule_meta` `subflow_engine` `subflow_metrics` `type_definition_guard_service` `ui_action_availability` `uom_conversion_guard_service` `visibility_condition_mapper`

### 工单 / 执行（22）
`approval_task_service` `asset_task_service` `batch_attribute_value_service` `batch_delete` `batch_selection_policy_service` `batch_selection_service` `batch_service` `case_hold_bridge` `case_remediation_task` `draft_batch_save` `notification_task_bridge` `project_task_guard` `related_tasks_service` `task_dependency_service` `task_group_service` `task_participation` `task_stage` `transport_execution_service` `work_definition_sequence_service` `work_definition_service` `work_execution_service` `work_order_closure_service`

### 资产 / 库存（20）
`allocation_apply` `allocation_service` `asset_card_handlers` `asset_lifecycle_actions` `asset_lifecycle_service` `inventory_adjustment_service` `inventory_aging_service` `inventory_count_actions` `inventory_count_service` `inventory_document_sequence` `inventory_guard_service` `inventory_issue_actions` `inventory_issue_from_allocation` `inventory_issue_service` `inventory_posting_service` `inventory_reservation_service` `stock_availability_service` `stock_segment_service` `variant_item_materialize_service` `wave_allocation_service`

### 客商主数据（19）
`customer_sales_org_guard_service` `customer_sales_org_service` `org_admin_scope_service` `org_context_resolver` `org_function_service` `org_party_mirror_service` `org_scope_service` `org_service` `party_address_service` `party_relation_guard_service` `party_scope_service` `salesperson_service` `supplier_award_service` `supplier_compare_service` `supplier_negotiation_action` `supplier_negotiation_service` `supplier_response_service` `supplier_sourcing_import_service` `territory_guard_service`

### 元模型 / 配置（20）
`attribute_impact_service` `attribute_lint_service` `attribute_promotion_service` `attribute_value_service` `config_driven_hierarchy_filter` `configuration_match_service` `configuration_price_service` `enum_type_crud` `field_masking_service` `field_policy_engine` `field_policy_validation` `hierarchy_filter_service` `hierarchy_path_service` `hierarchy_service` `hierarchy_validation_service` `item_structure_config_service` `meta_impact_service` `preview_service` `project_overview_service` `view_config_service`

### 审计 / 日志（21）
`activity_timeline_service` `amount_trace_service` `async_audit_writer` `audit_hash_chain` `audit_interceptor` `audit_retry` `audit_retry_worker` `audit_service` `change_event_archive` `change_event_dispatcher` `change_event_worker` `change_notification_service` `change_request_decision` `change_request_service` `demand_trace_service` `engineering_change_service` `log_filter_service` `structured_logger` `trace_graph_service` `trace_link_service` `trace_service`

### 导入导出（14）
`async_import_service` `audit_export` `excel_design_system` `import_export_service`（门面 87 行，方法见文末拆分索引） `import_export_types` `import_staging_service` `notification_template_service` `print_capability` `print_renderer` `print_repository` `print_service` `print_template_service` `subflow_template_store` `wave_template_service`

### 查询 / 检索（8）
`assoc_query_service` `association_service` `filter_service` `function_subscription_list` `list_service` `query_models` `query_service` `subscription_filter_service`

### 编号 / 序列（2）
`document_number_service` `serial_number_service`

### 通用 / 其他（82）
其余为通用能力与低频服务（如 `attachment_service` `notification_inbox_service` `webhook_service` `i18n_service` `cache_monitor` `rate_limiter` `revision_service` 等），完整清单：

```
address_derive_service amount_recalc_service approval_policy_admin_service attachment_service
attachment_storage billing_plan_service bo_pick_service business_key_service cache_monitor
cascade_service case_intake case_overdue_scanner case_service chain_owner_resolver
commitment_handlers commitment_policies commitment_service compliance_reporter computation_service
consistency_service control_parameter_service date_format_service default_resolvers deletion_service
demand_entry_service display_name_service document_approval_decision document_approval_service
document_invariants document_profile_service employee_service external_rate_source_stub
function_aggregate function_value_help_resolve handling_unit_service i18n_service index_generator
integration_connection_service integration_credential_service internal_iso_match_service
internal_iso_pairing_service internal_iso_return_service internal_trade_policy item_structure_explode_service
item_structure_select_service labor_service line_type_service manage_service notification_inbox_service
object_identity_service object_ref_resolver object_relations_service operation_status_projection
owner_transfer_service pricing_determination_service pricing_service process_instruction_service
production_reporting_service project_structure_baseline_service purchase_pricing_service
quality_case_executors quality_decision quality_gate_service quality_inspection_service quality_rollup
rate_limiter resource_inheritance_engine resource_matching_service reverse_consumption reverse_policy_service
revision_service row_markers_service sourcing_service stage_indicator_service status_reducers
subscription_create transport_appointment_service transport_dims uom_quantity_service webhook_service websocket_manager work_order_dims
```

## 使用提示

- 本索引只覆盖 `services/`；引擎机制在 `meta/core/`，路由在 `meta/api/`。
- 文件内若出现 `_service` 后缀，即为可直接调用的业务服务类/函数集合，通常入口函数在文件末尾或 `class *Service`。
- 修改某业务前，先 `grep` 该域关键词收窄到 3 个以内文件，再逐个 Read。

## 通用能力 SSOT（2026-11-28）

> 时间串 / 空值 / 数值、行读写骨架、控制参数读取、表名解析不再各 service 自写一份。

| 位置 | 能力 | 唯一入口 |
|---|---|---|
| `meta/core/coercion.py` | 时间串 / 空值判定 / 数值转换 | `now_str` `today_str` `is_blank` `as_float` |
| `meta/core/repository_support.py` | 行读写骨架（core 不定义业务异常） | `require_row` `load_children` `column_exists` |
| `meta/core/parameter_reader.py` | 控制参数读取（懒加载 + 缺失回退） | `read_parameter` |
| `meta/core/metadata_resolver.py` | 实体名 → 表名（YAML 未声明时回退） | `MetadataResolver.table_name` |
| `meta/core/task_event_schema.py` | 任务事件账唯一写入口 | `record_task_event` |


## import_export_service 拆分索引（P1-③，2026-11-28）

> 门面 `import_export_service.py` 仅 87 行：模块常量、`FieldSetUnknownError`、22 个 Mixin 继承、`__init__`。
> 120 个方法全部分布在 `meta/services/import_export/` 下。**改哪个能力就直接读对应文件，不要读门面。**
> 对外契约（`__all__`）：`ImportExportService` `FieldSetUnknownError` `ImportExportConfig` `ExportResult` `ImportPreview` `ImportResult` `get_type_order` `PARENT_FK_COMMENT` `READONLY_SYSTEM_COMMENT` `_make_header_comment`，均可继续从 `import_export_service` 导入。

| Mixin 文件（`meta/services/import_export/`） | 类 | 方法 |
|---|---|---|
| `lookup_mixin.py` | `ImportLookupMixin` | `_get_business_key_fields` `_find_existing_record` `_find_by_conflict_values` `_find_by_unique_index` `_force_cascade_delete` `_get_table_name_for_object` `_delete_record` `_update_record` `_upsert_record` `_record_exists` `_find_by_id` `_find_by_key` `_find_by_composite_key` `_read_meta_sheet` `_resolve_version_id` |
| `sheet_writer_mixin.py` | `SheetWriterMixin` | `_classify_field` `_write_child_sheet` `_apply_classification_fill` `_build_bo_display_maps` `_write_meta_sheet_header` `_write_tenant_header_row` `_write_meta_sheet_operations` `_finalize_meta_sheet` `_create_operation_mode_dv` `_build_enum_dv_values` |
| `export_headers_mixin.py` | `ExportHeadersMixin` | `_get_export_headers_with_editable` `_build_parent_fk_columns` `_query_parent_fk_value_maps` `_get_export_headers` `_is_field_editable` `_build_default_exclude_fields` `_object_has_field` `_should_export_field` `_get_hierarchy_field_names` `_get_parent_key_headers` `_header_to_field_id` |
| `export_hierarchy_mixin.py` | `ExportHierarchyMixin` | `_compute_list_computed_fields_for_export` `_compute_hierarchy_scope_for_export` `_ensure_hierarchy_scope_computed` `_get_cascade_object_types` `_get_parent_object_types` `_get_child_object_types` `_sort_by_hierarchy` `_enrich_export_filters` |
| `export_association_mixin.py` | `ExportAssociationMixin` | `_query_association_with_hierarchy_filters` `_query_association_by_id` `_query_association_by_level` `_find_filter_level_config` `_query_association_by_version` `_is_association_type` `_ensure_association_types_in_order` `_get_export_limit` `_build_type_labels` `_build_full_data_sheets` `_get_association_bound_types` |
| `hierarchy_enrichment_mixin.py` | `HierarchyEnrichmentMixin` | `_inject_hierarchy_info` `_get_table_columns_set` `_build_enrichment_cache` `_build_hierarchy_join_sql` `_enrich_annotation_target` `_build_hierarchy_path` |
| `import_sheet_mixin.py` | `ImportSheetMixin` | `_parse_enum_display_to_code` `_parse_bo_cell_value` `_resolve_bo_lookup` `_get_enum_value_info` `_preload_references` `_find_from_index` `_import_sheet` |
| `import_validation_mixin.py` | `ImportValidationMixin` | `_sheet_name_to_object_type` `_validate_sheets` `_validate_enum_value` |
| `import_cascade_mixin.py` | `ImportCascadeMixin` | `import_cascade` |
| `import_record_prep_mixin.py` | `ImportRecordPrepMixin` | `_get_key_template_user_editable` `_get_key_template_info` `_localize_key_template_pattern` `_auto_generate_code_from_key_template` `_filter_import_record` `_is_business_key` |
| `permission_filter_mixin.py` | `PermissionFilterMixin` | `_build_permission_filter` `_dim_scope_conds_to_sql` |
| `export_query_mixin.py` | `ExportQueryMixin` | `_query_with_hierarchy` `_normalize_scalar_id` `_get_product_version_info` `_get_product_version_codes` `_collect_child_object_types` `_query_child_object` |
| `annotation_query_mixin.py` | `AnnotationQueryMixin` | `_query_annotations_impl` `_query_annotations` `_get_parent_record` |
| `export_entity_enrich_mixin.py` | `ExportEntityEnrichMixin` | `_add_hierarchy_fields` `_add_hierarchy_ids` `_add_hierarchy_names` `_enrich_relationship_record` `_enrich_association_record` `_get_bo_by_id` `_get_entity_with_hierarchy` |
| `import_value_convert_mixin.py` | `ImportValueConvertMixin` | `_get_enum_value_map_from_value_help` `_get_enum_type_id_from_value_help` `_get_bo_display_map_from_value_help` `_convert_value` |
| `import_row_kernel_mixin.py` | `ImportRowKernelMixin` | `import_rows` |
| `import_field_map_mixin.py` | `ImportFieldMapMixin` | `_auto_map_fields` |
| `export_template_mixin.py` | `ExportTemplateMixin` | `export_template` |
| `export_selected_types_mixin.py` | `ExportSelectedTypesMixin` | `export_selected_types` |
| `export_cascade_mixin.py` | `ExportCascadeMixin` | `export_cascade` |
| `export_support_mixin.py` | `ExportSupportMixin` | `export_to_excel` `_resolve_field_set` `_is_all_sheets_all_delete` `_build_export_filename` `_resolve_cascade_prefix` `_resolve_object_names` `_get_value_help` `_iter_parent_chain` `_parse_operation_mode_from_label` `_query_direct_fk_child` |
| `service_support_mixin.py` | `ServiceSupportMixin` | `_get_current_trace_id` `_record_import_error_messages` `import_from_excel` `_get_import_config` `_extract_record_id` |

**入口方法**：导出 `export_selected_types`（主）/ `export_template` / `export_cascade` / `export_to_excel`（已废弃）；导入 `import_from_excel`（主）/ `import_cascade` / `import_rows`。

## customer_invoice_service 拆分索引（P1-③，2026-11-28）

> 门面 `customer_invoice_service.py` 仅 250 行：常量/helper 再导出、12 个 Mixin 继承、`__init__`。
> 117 个方法全部在 `meta/services/customer_invoice/` 下（`constants.py` / `common.py` + 12 个 Mixin）。**改哪个能力就直接读对应文件，不要读门面。**
> 对外契约（`__all__`）：`CustomerInvoiceService` `CustomerInvoiceError` + 全部表名/状态/来源常量 + 模块级 helper（`_now` `_today` `_to_decimal` `_round` `_round_float` `_blank` `_date_text` `_line_source_kind` `_check_line_source_policy` `expected_lineage_edges` `lineage_violations` `_atomic`），均可继续从 `customer_invoice_service` 导入。

| Mixin 文件（`meta/services/customer_invoice/`） | 类 | 方法 |
|---|---|---|
| `creation_mixin.py` | `InvoiceCreationMixin` | `create_from_shipment` `create_manual` `create_debit_memo` `create_credit_from_invoice` `create_credit_from_return_shipment` `create_credit_on_account` |
| `consumption_mixin.py` | `ConsumptionSourceMixin` | `create_from_consumption` `_require_consumption` `_load_consumption_lines` `_available_consumption_qty` `_consumed_consumption_qty` `_build_line_from_consumption_line` |
| `schedule_mixin.py` | `ScheduleSourceMixin` | `create_from_schedule` `create_from_service_confirmation` `list_due_schedules` `_schedule_period_amount` `_require_service_schedule` `_service_schedule_amount` `_build_line_from_service_schedule` `_build_line_from_schedule` `_apply_schedule_billed`（另含类属性 `_DUE_SCHEDULE_SELECT`） |
| `input_mixin.py` | `InvoiceInputMixin` | `prepare_header` `validate_line_write` `_assert_credit_line_locked` `_assert_plan_identity_locked` `_apply_price_override` |
| `lifecycle_mixin.py` | `InvoiceLifecycleMixin` | `recalc` `load` `find_reversal` `submit` `cancel` `post` `reverse` `create_red_document` `release_billed_for_invoice` `cancel_schedules_for_invoice` `write_doc_flow_for_invoice` `recompute_billing_for_invoice` `_assert_reversible` `_allocate_number` |
| `billing_mixin.py` | `InvoiceBillingMixin` | `_generate_schedules` `_build_periods` `_allocate_amounts` `_apply_billed` `recompute_order_billing` `_plan_line_billing_status` `_recompute_orders_for_lines` `_write_doc_flow_edges` `_emit_accounting_event_hook` |
| `guard_mixin.py` | `InvoiceGuardMixin` | `_assert_header_totals` `_assert_lines_available` `_assert_shipment_billable` `_assert_relevance` `_assert_no_active_allocation` |
| `line_build_mixin.py` | `InvoiceLineBuildMixin` | `_build_line_from_shipment_line` `_build_line_from_order_line` `_build_manual_line` `_resolve_line_type` `_apply_line_type_rules` |
| `amount_mixin.py` | `InvoiceAmountMixin` | `_currency_decimals` `_tax_rounding_mode` `_source_net` `_rebuild_net` `_finalize_line` `_order_line_basis` `_normalize_credit_requests` `_assert_credit_quota` `_negate_line` `_build_on_account_line` `_build_debit_line` |
| `persistence_mixin.py` | `InvoicePersistenceMixin` | `_insert_header` `_line_source_policy` `_assert_line_source_policy` `_insert_lines` `_insert_schedule` `_recalc_impl` `_apply_status` `_write_status` `_db_value` |
| `lookup_mixin.py` | `InvoiceLookupMixin` | `_require_header` `_load_invoice_lines` `_load_shipment_lines` `_require_shipment` `_require_shipment_line` `_shipment_document_category` `_require_return_shipment` `_load_return_lines` `_assert_return_lines_not_credited` `_require_order` `_load_order` `_require_order_line` `_load_order_line` `_load_source_schedule` `_require_billing_schedule` `_require_billable_order` `_load_payment_term` `_load_payment_term_lines` `_find_red_invoice` `_default_type_id` `_default_type_by_role` `_resolve_document_meta` `_available_shipment_qty` `_uses_arrival_basis` `_received_qty_available` `_available_order_qty` `_header_snapshot_from_order` `_pick` `_is_red` `_table_exists` |
| `credit_mixin.py` | `InvoiceCreditMixin` | `_invoiced_qty_for_order_line` `_returned_qty_for_order_line` `_load_creditable_invoice_lines` `_creditable_candidates` `_credited_qty_by_line` `_credited_totals_by_line` `_build_return_credit_line` |

**入口方法**：建单 `create_from_shipment` / `create_from_consumption` / `create_from_schedule` / `create_from_service_confirmation` / `create_manual` / `create_debit_memo` / `create_credit_*`；流转 `submit` / `post` / `cancel` / `reverse` / `create_red_document` / `recalc`；只读 `load` / `find_reversal` / `list_due_schedules`。

## receipt_service 拆分索引（P1-④，2026-11-28）

> 门面 `receipt_service.py` 仅 190 行：常量/helper 再导出、14 个 Mixin 继承、`__init__`。
> 138 个方法全部在 `meta/services/receipt/` 下（`constants.py` / `common.py` + 14 个 Mixin）。**改哪个能力就直接读对应文件，不要读门面。**
> 对外契约（`__all__`）：`ReceiptService` `ReceiptError` + 全部表名/状态/来源/单据类别常量 + 模块级 helper（`_table_name` `_header_table` `_line_table` `_write_header_table` `_write_line_table` `_schedule_table` `_order_table` `_order_line_table` `_allocation_table` `_type_table` `_location_table` `_party_relation_table` `_param_table` `_param_value_table` `_org_table` `_org_function_table` `_now` `_blank` `_truthy` `_dec` `_q4`），均可继续从 `receipt_service` 导入。

| Mixin 文件（`meta/services/receipt/`） | 类 | 方法 |
|---|---|---|
| `access_mixin.py` | `ReceiptAccessMixin` | `lines` `ds` `_scoped_query` `platform_ds` |
| `lookup_mixin.py` | `ReceiptLookupMixin` | `_load_order` `_load_order_line` `_order_category` `_assert_category_consistency` `_load_transfer_order` `_load_work_order` `_load_transfer_line` `_transfer_open_lines` `_load_schedule` `_load_schedule_context` `_require_header` `_load_lines` `_require_line` `_blocking_invoice_lines` `_blocking_invoice_nos` |
| `prepare_mixin.py` | `ReceiptPrepareMixin` | `prepare_header` `prepare_reverse_header` `prepare_reverse_delivery_header` `prepare_transfer_header` `prepare_work_order_header` `prepare_unordered_header` `_resolve_reverse_contract` `_delivery_doc_type` `_resolve_delivery_contract` `_reverse_contract_disabled` `_sales_return_receipt_mode` `_reason_required` |
| `header_meta_mixin.py` | `ReceiptHeaderMetaMixin` | `_require_document_type` `_header_type` `standard_header_type` `_red_header_type` `allocate_reversal_no` `_legal_entity_of` `_apply_header_defaults` `_declared_header_defaults` `_inventory_org_from_purchase` |
| `reverse_prepare_mixin.py` | `ReceiptReversePrepareMixin` | `_load_reverse_shipment` `_load_shipment_line` `_load_sales_order` `_reverse_received_qty` `_has_return_in_txn` `_validate_reverse_line` `_normalized_reverse_payload` `_load_delivery` `_load_delivery_line` `_reverse_consumed_qty` `_validate_reverse_delivery_line` `_normalized_reverse_delivery_payload` `_assert_single_source` |
| `creation_mixin.py` | `ReceiptCreationMixin` | `allocate_receipt_no` `create_receipt` `create_from_transfer_order` `_write_transfer_edges` `create_from_work_order` `_delivery_fields` `_insert_header` `_insert_line` `_normalized_payload` `_normalized_transfer_payload` `_normalized_work_order_payload` `_normalized_unordered_payload`（另含类属性 `_HEADER_WRITE_MAP`） |
| `posting_mixin.py` | `ReceiptPostingMixin` | `post` `_post_reverse_receipt` `_post_reverse_delivery` `_run_contract_projections` `_post_transfer_order` `_post_work_order` `_post_unordered` `_posted` `_dispatch_receipt_posted` `_work_order_completed_qty` `_mark_lines_posted` `_mark_header_posted` |
| `inventory_posting_mixin.py` | `ReceiptInventoryPostingMixin` | `_service_item_ids` `_post_transit_arrival` `_post_receipt_inventory` `_receipt_posting_declaration` `_write_receipt_inbound_edges` `_line_project_scope` `_apply_schedule_receipt` `_apply_schedule_reversal` `recompute_schedule_returned` |
| `cancel_reverse_mixin.py` | `ReceiptCancelReverseMixin` | `cancel` `reverse` `_map_reversal_error` `create_reversal_document` `_create_purchase_reversal_document` `_post_red_receipt` `_mark_original_lines_reversed` `apply_schedule_reversal` `_create_transfer_reversal_document` `_create_direct_reversal_document` `_reversal_exists` |
| `quality_mixin.py` | `ReceiptQualityMixin` | `_quality_tables_ready` `_resolve_inspection_required` `_create_quality_inspections` |
| `serial_mixin.py` | `ReceiptSerialMixin` | `_resolve_serial_id` `_resolve_batch_id` `_item_serial_flags` `_has_serial_tracked` `_validate_serial_tracking` `_register_receipt_serials` `_serial_ready` `_hu_ready` `_register_receipt_hus` `_precheck_transfer_receipt_serials` `_register_transfer_receipt_serials` `_precheck_work_order_serials` `_register_completion_serials` `_serial_infra_ready` `_precheck_receipt_return_serials` `_register_receipt_return_serials` |
| `line_mixin.py` | `ReceiptLineMixin` | `validate_new_line` `update_line` `assert_deletable` `assert_line_deletable` `_validate_line` `_validate_transfer_line` `_validate_work_order_line` `_validate_unordered_line` `_unordered_enabled` `_assert_item_unordered_allowed` `_assert_location_active` `_require_vendor` `_tolerance_ratio` |
| `inventory_guard_mixin.py` | `ReceiptInventoryGuardMixin` | `_inventory_guard` `_validate_inventory_org` `_validate_location_org` |
| `allocation_mixin.py` | `ReceiptAllocationMixin` | `_write_allocations` `_write_reversal_allocations` `_po_allocations` `_received_net_by_demand` `_insert_allocation` |

**入口方法**：建单 `create_receipt` / `create_from_transfer_order` / `create_from_work_order`；流转 `post` / `cancel` / `reverse` / `create_reversal_document`；行维护 `validate_new_line` / `update_line` / `assert_deletable`。


