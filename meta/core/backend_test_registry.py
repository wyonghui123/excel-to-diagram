# -*- coding: utf-8 -*-
"""测试集成清单与后端就绪/跳过登记（WP2.1 自 db_backends.py 迁出）。

依据: docs/specs/spec-tenant-pg-rls-2026-12-16/spec.md §3.11.5.3 WP2.1

职责:
- TEST_READY_FILES / PG_READY_TEST_FILES / ready_test_files；
- SQLITE_ONLY_TESTS / sqlite_only_test_reason；
- SQLITE_ONLY_SCAFFOLDS / sqlite_only_scaffold_reason；
- SQLITE_ONLY_PATTERNS / sqlite_only_pattern_hits。

边界:
- 本模块只承载测试清单数据与纯查询函数，不 import 任何 PG 专有模块或测试包；
- 后续由 WP4 manifest 生成物替代（removal_phase: Phase 4）。
"""

from __future__ import annotations

import re
from types import MappingProxyType
from typing import Any, Dict, Mapping, Optional, Tuple

from meta.core.backend_contracts import (
    BACKEND_PG,
    BACKEND_SQLITE,
    normalize_backend_name,
)

__all__ = [
    'TEST_READY_FILES',
    'PG_READY_TEST_FILES',
    'ready_test_files',
    'SQLITE_ONLY_TESTS',
    'sqlite_only_test_reason',
    'SQLITE_ONLY_SCAFFOLDS',
    'sqlite_only_scaffold_reason',
    'SQLITE_ONLY_PATTERNS',
    'sqlite_only_pattern_hits',
]

TEST_READY_FILES: Mapping[str, Tuple[str, ...]] = MappingProxyType({
    BACKEND_PG: (
        'meta/tests/_yaml_driver/test_yaml_driven_constraints.py',
        'meta/tests/api/test_action_api.py',
        'meta/tests/api/test_action_evaluate_batch.py',
        'meta/tests/api/test_agent_api.py',
        'meta/tests/api/test_alternative_key_lookup_api.py',
        'meta/tests/api/test_api_action_contract.py',
        'meta/tests/api/test_api_smoke_tests.py',
        'meta/tests/api/test_audit_api_contract.py',
        'meta/tests/api/test_audit_api_endpoints.py',
        'meta/tests/api/test_audit_management_api.py',
        'meta/tests/api/test_auth_api_granular.py',
        'meta/tests/api/test_auth_api_optimized.py',
        'meta/tests/api/test_bo_action_api_openapi.py',
        'meta/tests/api/test_bo_api_openapi.py',
        'meta/tests/api/test_bo_framework_display_name_api.py',
        'meta/tests/api/test_bo_list_available_actions.py',
        'meta/tests/api/test_bo_validate_api.py',
        'meta/tests/api/test_collab_all.py',
        'meta/tests/api/test_configuration_api.py',
        'meta/tests/api/test_data_permission_api.py',
        'meta/tests/api/test_doc_flow_api.py',
        'meta/tests/api/test_duplicate_check_api.py',
        'meta/tests/api/test_equipment_runtime_api.py',
        'meta/tests/api/test_expense_metadata_contract.py',
        'meta/tests/api/test_export_import_api.py',
        'meta/tests/api/test_field_policies_api.py',
        'meta/tests/api/test_generic_api_mode.py',
        'meta/tests/api/test_helpdesk_metadata_contract.py',
        'meta/tests/api/test_hu_seal_api.py',
        'meta/tests/api/test_integration_api.py',
        'meta/tests/api/test_integration_options_api.py',
        'meta/tests/api/test_inventory_atp_api.py',
        'meta/tests/api/test_item_barcode_api.py',
        'meta/tests/api/test_item_style_api.py',
        'meta/tests/api/test_lint_ui_config.py',
        'meta/tests/api/test_m8_api.py',
        'meta/tests/api/test_management_dimension_api.py',
        'meta/tests/api/test_meta_enum_all.py',
        'meta/tests/api/test_meta_utility_routes_api.py',
        'meta/tests/api/test_object_meta_all.py',
        'meta/tests/api/test_owner_transfer_api.py',
        'meta/tests/api/test_permission_dimension_api.py',
        'meta/tests/api/test_permission_rule_all.py',
        'meta/tests/api/test_pricing_api.py',
        'meta/tests/api/test_print_api.py',
        'meta/tests/api/test_quality_inspection_api.py',
        'meta/tests/api/test_rebate_api.py',
        'meta/tests/api/test_retail_api.py',
        'meta/tests/api/test_retail_api_contract.py',
        'meta/tests/api/test_retail_day_close_api.py',
        'meta/tests/api/test_retail_member_lookup_api.py',
        'meta/tests/api/test_retail_prices_api.py',
        'meta/tests/api/test_retail_return_api.py',
        'meta/tests/api/test_revision_api.py',
        'meta/tests/api/test_rule_hold_api.py',
        'meta/tests/api/test_scheduler_api.py',
        'meta/tests/api/test_self_help_api.py',
        'meta/tests/api/test_sourcing_api.py',
        'meta/tests/api/test_state_api_and_formula.py',
        'meta/tests/api/test_stats_api.py',
        'meta/tests/api/test_task_api.py',
        'meta/tests/api/test_task_decision_api.py',
        'meta/tests/api/test_ui_helpdesk_contracts.py',
        'meta/tests/api/test_ui_meta_all.py',
        'meta/tests/api/test_ui_meta_list_views.py',
        'meta/tests/api/test_ui_meta_unit_all.py',
        'meta/tests/api/test_value_help_api.py',
        'meta/tests/api/test_workflow_api.py',
        'meta/tests/architecture/test_case_executor_registry.py',
        'meta/tests/architecture/test_declaration_nested_validation.py',
        'meta/tests/architecture/test_domain_ratchet_guard.py',
        'meta/tests/architecture/test_frontend_layering_guard.py',
        'meta/tests/architecture/test_generic_layer_boundary.py',
        'meta/tests/architecture/test_hcm_menu_coverage.py',
        'meta/tests/architecture/test_layer_write_boundaries.py',
        'meta/tests/architecture/test_numbering_declarations.py',
        'meta/tests/architecture/test_permission_single_source.py',
        'meta/tests/architecture/test_pii_metadata_guard.py',
        'meta/tests/architecture/test_rule_data_config_audit_paths_d5.py',
        'meta/tests/architecture/test_rule_data_config_guards.py',
        'meta/tests/architecture/test_rule_test_matrix_guards.py',
        'meta/tests/architecture/test_self_service_contract.py',
        'meta/tests/architecture/test_serial_number_lazy_tables.py',
        'meta/tests/architecture/test_task_kind_governance.py',
        'meta/tests/architecture/test_tenant_config_layering_guards.py',
        'meta/tests/architecture/test_ui_view_config_schema.py',
        'meta/tests/auth/test_token_service.py',
        'meta/tests/bo/test_formula_bo.py',
        'meta/tests/core/test_aggregate_projection.py',
        'meta/tests/core/test_analytics_query_builder.py',
        'meta/tests/core/test_approval_flow.py',
        'meta/tests/core/test_approval_request_flow.py',
        'meta/tests/core/test_asset_rule_params.py',
        'meta/tests/core/test_association_engine_dispatch.py',
        'meta/tests/core/test_association_engine_sql.py',
        'meta/tests/core/test_association_expander.py',
        'meta/tests/core/test_async_interceptor_engine.py',
        'meta/tests/core/test_batch_runner.py',
        'meta/tests/core/test_change_event_emitter.py',
        'meta/tests/core/test_child_task.py',
        'meta/tests/core/test_derived_rollup.py',
        'meta/tests/core/test_descendant_subquery.py',
        'meta/tests/core/test_dimension_mapping_position.py',
        'meta/tests/core/test_doc_flow_mapping_hooks.py',
        'meta/tests/core/test_doc_transform.py',
        'meta/tests/core/test_event_outbox_emit.py',
        'meta/tests/core/test_field_freeze.py',
        'meta/tests/core/test_fulfillment_qty_materializer.py',
        'meta/tests/core/test_fulfillment_reconcile.py',
        'meta/tests/core/test_json_contract.py',
        'meta/tests/core/test_menu_bo_linker.py',
        'meta/tests/core/test_orphan_tx_detector.py',
        'meta/tests/core/test_outbound_pipeline.py',
        'meta/tests/core/test_permission_grant_resolver.py',
        'meta/tests/core/test_posting_stage.py',
        'meta/tests/core/test_qty_counter.py',
        'meta/tests/core/test_query_plan_cache.py',
        'meta/tests/core/test_reversal_profiles.py',
        'meta/tests/core/test_rule_dispatcher.py',
        'meta/tests/core/test_service_executor.py',
        'meta/tests/core/test_settlement_summary.py',
        'meta/tests/core/test_sql_paging.py',
        'meta/tests/core/test_sql_predicates.py',
        'meta/tests/core/test_sql_slow_query_logger.py',
        'meta/tests/core/test_task_kind_profile.py',
        'meta/tests/core/test_tolerance.py',
        'meta/tests/core/test_upsert_children.py',
        'meta/tests/core/test_work_calendar.py',
        'meta/tests/declaration/test_action_declaration.py',
        'meta/tests/declaration/test_audit_declaration.py',
        'meta/tests/declaration/test_b5_seed_closure.py',
        'meta/tests/declaration/test_declaration_consumers.py',
        'meta/tests/declaration/test_declaration_gate.py',
        'meta/tests/declaration/test_declaration_gate_approval.py',
        'meta/tests/declaration/test_declaration_gate_secret_scan.py',
        'meta/tests/declaration/test_declaration_loader.py',
        'meta/tests/declaration/test_declaration_references.py',
        'meta/tests/declaration/test_declaration_set.py',
        'meta/tests/declaration/test_doc_effect_declarations.py',
        'meta/tests/declaration/test_migration_rollback_declaration.py',
        'meta/tests/declaration/test_rule_declaration_wiring.py',
        'meta/tests/declaration/test_supplier_lifecycle_declarations.py',
        'meta/tests/declaration/test_transition_declarations.py',
        'meta/tests/declaration/test_work_order_detail_actions.py',
        'meta/tests/e2e/test_retail_full_flow_e2e.py',
        'meta/tests/ecommerce/test_channel_inventory_sync.py',
        'meta/tests/ecommerce/test_channel_rule_service.py',
        'meta/tests/ecommerce/test_ecommerce_after_sale_service.py',
        'meta/tests/ecommerce/test_ecommerce_api.py',
        'meta/tests/ecommerce/test_ecommerce_c4_t3.py',
        'meta/tests/ecommerce/test_ecommerce_channel_metadata_contract.py',
        'meta/tests/ecommerce/test_ecommerce_delivery_restriction.py',
        'meta/tests/ecommerce/test_ecommerce_p2_api.py',
        'meta/tests/ecommerce/test_ecommerce_services.py',
        'meta/tests/ecommerce/test_ecommerce_settlement_metadata_contract.py',
        'meta/tests/ecommerce/test_ecommerce_settlement_service.py',
        'meta/tests/ecommerce/test_ecommerce_ssot_guard.py',
        'meta/tests/factories/tests/test_factories_phase1.py',
        'meta/tests/generated/test_rule_matrix_top_domains.py',
        'meta/tests/import_export/test_export_filename_v320.py',
        'meta/tests/import_export/test_import_template.py',
        'meta/tests/integration/test_benefit_p0_flow.py',
        'meta/tests/integration/test_integration_scenarios.py',
        'meta/tests/interceptors/test_cascade_interceptor_detailed.py',
        'meta/tests/interceptors/test_persistence_interceptor_detailed.py',
        'meta/tests/interceptors/test_validation_interceptors.py',
        'meta/tests/m8/test_m81_valuehelp.py',
        'meta/tests/m8/test_m82_nested_dsl.py',
        'meta/tests/m8/test_m83_aggregate.py',
        'meta/tests/m8/test_m84_reverse_expand.py',
        'meta/tests/m8/test_m85_etag.py',
        'meta/tests/m8/test_m86_custom_order.py',
        'meta/tests/m8/test_m8_e2e.py',
        'meta/tests/metadata/test_metadata_validators.py',
        'meta/tests/omni/test_omni_after_sale_extensions.py',
        'meta/tests/omni/test_omni_agent_intake.py',
        'meta/tests/omni/test_omni_atp_service.py',
        'meta/tests/omni/test_omni_e2e_regression.py',
        'meta/tests/omni/test_omni_member_api.py',
        'meta/tests/omni/test_omni_member_attribution_service.py',
        'meta/tests/omni/test_omni_member_consent_service.py',
        'meta/tests/omni/test_omni_member_growth_service.py',
        'meta/tests/omni/test_omni_member_m1_metadata_contract.py',
        'meta/tests/omni/test_omni_member_metadata_contract.py',
        'meta/tests/omni/test_omni_member_resolve_api.py',
        'meta/tests/omni/test_omni_member_resolve_service.py',
        'meta/tests/omni/test_omni_member_service.py',
        'meta/tests/omni/test_omni_order_flow_service.py',
        'meta/tests/omni/test_omni_order_rule_service.py',
        'meta/tests/omni/test_omni_pickup_service.py',
        'meta/tests/omni/test_omni_policy_metadata_contract.py',
        'meta/tests/omni/test_omni_policy_service.py',
        'meta/tests/omni/test_omni_profile_api.py',
        'meta/tests/omni/test_omni_promise_service.py',
        'meta/tests/omni/test_omni_read_model_api.py',
        'meta/tests/omni/test_omni_read_model_service.py',
        'meta/tests/omni/test_omni_read_model_views.py',
        'meta/tests/omni/test_omni_routing_dry_run.py',
        'meta/tests/omni/test_omni_routing_service.py',
        'meta/tests/omni/test_omni_rule_engine.py',
        'meta/tests/omni/test_omni_rule_management.py',
        'meta/tests/omni/test_omni_rule_type_contract.py',
        'meta/tests/omni/test_omni_ssot_guard.py',
        'meta/tests/omni/test_omni_validate_rule.py',
        'meta/tests/permission/test_phase14_cache_rebac.py',
        'meta/tests/permission_matrix/test_annotation_permission.py',
        'meta/tests/post_v2_1/audit_help/test_audit_translation.py',
        'meta/tests/post_v2_1/audit_help/test_audit_tx_trace_v2_1.py',
        'meta/tests/post_v2_1/audit_help/test_debug_hooks_v4.py',
        'meta/tests/post_v2_1/audit_help/test_help_drawer_iframe.py',
        'meta/tests/post_v2_1/audit_help/test_help_drawer_shortcut.py',
        'meta/tests/post_v2_1/audit_help/test_help_user_menu.py',
        'meta/tests/post_v2_1/audit_help/test_owner_chain_v2_1.py',
        'meta/tests/post_v2_1/cascade/test_cascade_bug_v013.py',
        'meta/tests/post_v2_1/cascade/test_cascade_bug_v014.py',
        'meta/tests/post_v2_1/cascade/test_cascade_e2e.py',
        'meta/tests/post_v2_1/frontend/test_frontend_bug_v015_detail.py',
        'meta/tests/post_v2_1/frontend/test_frontend_bug_v015_list.py',
        'meta/tests/post_v2_1/import_export/test_annotation_cascade_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_cascade_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_export_column_order_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_export_filename_v3_24.py',
        'meta/tests/post_v2_1/import_export/test_export_operation_mode_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_export_owner_id_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_import_deep_delete_order.py',
        'meta/tests/post_v2_1/import_export/test_import_force_cascade_v2_1.py',
        'meta/tests/post_v2_1/import_export/test_import_force_override_v2_1.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_browser_bug_v015.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_async.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_audit.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_force.py',
        'meta/tests/post_v2_1/integration/test_e2e_v2_1_integration_rbac.py',
        'meta/tests/post_v2_1/permission/test_h15_2_child_object_types.py',
        'meta/tests/post_v2_1/permission/test_h15_2_graceful_export.py',
        'meta/tests/post_v2_1/permission/test_h15_2_selectedmulti_initial.py',
        'meta/tests/post_v2_1/permission/test_h15_3_global_button_perm.py',
        'meta/tests/post_v2_1/permission/test_h15_3_import_rbac.py',
        'meta/tests/post_v2_1/permission/test_thread_local_user_h15_2.py',
        'meta/tests/post_v2_1/permission/test_write_scope_denied_v2_1.py',
        'meta/tests/post_v2_1/permission/test_write_scope_v2_1_5.py',
        'meta/tests/post_v2_1/permission/test_write_scope_v2_1_6_9.py',
        'meta/tests/service/2026/test_2026_08_28_org_function_service.py',
        'meta/tests/service/absence/test_absence_accrual_service.py',
        'meta/tests/service/absence/test_absence_batch_ops_service.py',
        'meta/tests/service/absence/test_absence_calc_service.py',
        'meta/tests/service/absence/test_absence_eligibility_service.py',
        'meta/tests/service/absence/test_absence_reason_reference.py',
        'meta/tests/service/action/test_action_dispatcher.py',
        'meta/tests/service/action/test_action_executor_validation_integration.py',
        'meta/tests/service/action/test_action_kernel.py',
        'meta/tests/service/action/test_action_metamodel.py',
        'meta/tests/service/action/test_action_models.py',
        'meta/tests/service/action/test_action_policy.py',
        'meta/tests/service/action/test_action_policy_fields.py',
        'meta/tests/service/activity/test_activity_due_reminder.py',
        'meta/tests/service/activity/test_activity_log.py',
        'meta/tests/service/activity/test_activity_timeline_service.py',
        'meta/tests/service/actor/test_actor_directory.py',
        'meta/tests/service/aggregate/test_aggregate_manager.py',
        'meta/tests/service/aggregate/test_aggregate_redundancy.py',
        'meta/tests/service/aggregate/test_aggregate_refresh_integration.py',
        'meta/tests/service/alert/test_alert_service.py',
        'meta/tests/service/alert/test_alert_service_bridge.py',
        'meta/tests/service/allocation/test_allocation_allocate.py',
        'meta/tests/service/allocation/test_allocation_by_rule.py',
        'meta/tests/service/allocation/test_allocation_plan.py',
        'meta/tests/service/amount/test_amount_kernel_golden.py',
        'meta/tests/service/amount/test_amount_trace.py',
        'meta/tests/service/analytics/test_analytics_aggregation.py',
        'meta/tests/service/analytics/test_analytics_p0_adaptation.py',
        'meta/tests/service/analytics/test_analytics_p1_adaptation.py',
        'meta/tests/service/app/test_app_dependency.py',
        'meta/tests/service/app/test_app_loader.py',
        'meta/tests/service/app/test_app_package.py',
        'meta/tests/service/app/test_app_registry.py',
        'meta/tests/service/approval/test_approval_condition_mode.py',
        'meta/tests/service/approval/test_approval_flow_all.py',
        'meta/tests/service/architecture/test_architecture_preview_optimization.py',
        'meta/tests/service/aspect/test_aspect_resolution.py',
        'meta/tests/service/asset/test_asset_card_handlers.py',
        'meta/tests/service/asset/test_asset_spec_contract.py',
        'meta/tests/service/assignment/test_assignment_package_service.py',
        'meta/tests/service/association/test_association_interceptor.py',
        'meta/tests/service/association/test_association_multi_hop.py',
        'meta/tests/service/association/test_association_service.py',
        'meta/tests/service/async/test_async_audit_writer.py',
        'meta/tests/service/async/test_async_audit_writer_comprehensive.py',
        'meta/tests/service/attendance/test_attendance_approval_service.py',
        'meta/tests/service/attendance/test_attendance_comp_time_service.py',
        'meta/tests/service/attendance/test_attendance_daily_result_calculator.py',
        'meta/tests/service/attendance/test_attendance_exception_appeal.py',
        'meta/tests/service/attendance/test_attendance_group_service.py',
        'meta/tests/service/attendance/test_attendance_makeup_service.py',
        'meta/tests/service/attendance/test_attendance_overtime_service.py',
        'meta/tests/service/attendance/test_attendance_payroll_export_service.py',
        'meta/tests/service/attendance/test_attendance_period_summary_service.py',
        'meta/tests/service/attendance/test_attendance_punch_service.py',
        'meta/tests/service/attendance/test_attendance_schedule_generator.py',
        'meta/tests/service/attendance/test_attendance_shift_swap_service.py',
        'meta/tests/service/attribute/test_attribute_dictionary.py',
        'meta/tests/service/attribute/test_attribute_promotion.py',
        'meta/tests/service/attribute/test_attribute_provider.py',
        'meta/tests/service/attribute/test_attribute_type_spec_contracts.py',
        'meta/tests/service/audit/test_audit_category_level.py',
        'meta/tests/service/audit/test_audit_compliance.py',
        'meta/tests/service/audit/test_audit_contracts.py',
        'meta/tests/service/audit/test_audit_integration.py',
        'meta/tests/service/audit/test_audit_interceptor_comprehensive.py',
        'meta/tests/service/audit/test_audit_interceptor_unified.py',
        'meta/tests/service/audit/test_audit_labels.py',
        'meta/tests/service/audit/test_audit_log_create_batch.py',
        'meta/tests/service/audit/test_audit_masking.py',
        'meta/tests/service/audit/test_audit_p1_p2_fix.py',
        'meta/tests/service/audit/test_audit_retry_worker_obs_g.py',
        'meta/tests/service/audit/test_audit_v1_permission_h1.py',
        'meta/tests/service/audit/test_rule_config_active_change_audit_d5.py',
        'meta/tests/service/auth/test_auth_helpers_eng.py',
        'meta/tests/service/auth/test_auth_middleware.py',
        'meta/tests/service/backfill/test_backfill_employment_assignment.py',
        'meta/tests/service/batch/test_batch_attribute_values.py',
        'meta/tests/service/batch/test_batch_eligibility_ssot.py',
        'meta/tests/service/batch/test_batch_guard_interceptor.py',
        'meta/tests/service/batch/test_batch_trace.py',
        'meta/tests/service/behavior/test_behavior_control.py',
        'meta/tests/service/benefit/test_benefit_contribution_service.py',
        'meta/tests/service/benefit/test_benefit_eligibility_service.py',
        'meta/tests/service/benefit/test_benefit_enrollment_service.py',
        'meta/tests/service/benefit/test_benefit_plan_service.py',
        'meta/tests/service/benefit/test_benefit_rate_service.py',
        'meta/tests/service/billing/test_billing_plan_service.py',
        'meta/tests/service/billing/test_billing_plan_trigger.py',
        'meta/tests/service/bo/test_bo_action_contract.py',
        'meta/tests/service/bo/test_bo_action_governance.py',
        'meta/tests/service/bo/test_bo_capabilities.py',
        'meta/tests/service/bo/test_bo_categories.py',
        'meta/tests/service/bo/test_bo_completeness.py',
        'meta/tests/service/bo/test_bo_framework_display_name.py',
        'meta/tests/service/bo/test_bo_status_event.py',
        'meta/tests/service/bo/test_bo_status_interceptor.py',
        'meta/tests/service/bom/test_bom_scenario_data.py',
        'meta/tests/service/boundary/test_boundary_conditions.py',
        'meta/tests/service/bug/test_bug_v008_fk_sections.py',
        'meta/tests/service/business/test_business_key_service.py',
        'meta/tests/service/cache/test_cache_monitor.py',
        'meta/tests/service/capability/test_capability_layer_lint.py',
        'meta/tests/service/cascade/test_cascade_service.py',
        'meta/tests/service/case/test_case_actions.py',
        'meta/tests/service/case/test_case_approval.py',
        'meta/tests/service/case/test_case_delivery_discrepancy.py',
        'meta/tests/service/case/test_case_kernel.py',
        'meta/tests/service/case/test_case_overdue.py',
        'meta/tests/service/case/test_case_p1_ui.py',
        'meta/tests/service/case/test_case_remediation_task.py',
        'meta/tests/service/case/test_case_service_grc.py',
        'meta/tests/service/case/test_case_ui_contracts.py',
        'meta/tests/service/case/test_helpdesk_service.py',
        'meta/tests/service/case/test_kb_article.py',
        'meta/tests/service/change/test_change_event_dispatch_all.py',
        'meta/tests/service/change/test_change_notification_config.py',
        'meta/tests/service/change/test_change_request_apply.py',
        'meta/tests/service/change/test_change_request_cancel.py',
        'meta/tests/service/change/test_change_request_decision.py',
        'meta/tests/service/change/test_change_request_schema.py',
        'meta/tests/service/cleanup/test_cleanup_integrity.py',
        'meta/tests/service/collab/test_collab_dangling.py',
        'meta/tests/service/collab/test_collab_policy.py',
        'meta/tests/service/collaboration/test_collaboration_port.py',
        'meta/tests/service/commitment/test_commitment_service.py',
        'meta/tests/service/compliance/test_compliance_record_service.py',
        'meta/tests/service/computation/test_computation_aggregation.py',
        'meta/tests/service/computation/test_computation_by_semantics.py',
        'meta/tests/service/computed/test_computed_fields.py',
        'meta/tests/service/computed/test_computed_subqueries_matrix.py',
        'meta/tests/service/concurrency/test_concurrency_policy.py',
        'meta/tests/service/concurrency/test_concurrency_safety.py',
        'meta/tests/service/condition/test_condition_permission_service.py',
        'meta/tests/service/config/test_config_integration.py',
        'meta/tests/service/config/test_config_rule.py',
        'meta/tests/service/configuration/test_configuration_match.py',
        'meta/tests/service/configuration/test_configuration_materialize_inert.py',
        'meta/tests/service/configuration/test_configuration_price.py',
        'meta/tests/service/consignment/test_consignment_advice_export.py',
        'meta/tests/service/consignment/test_consignment_consumption.py',
        'meta/tests/service/consignment/test_consignment_guards.py',
        'meta/tests/service/consignment/test_consignment_receipt_identity.py',
        'meta/tests/service/consignment/test_consignment_settlement_match.py',
        'meta/tests/service/consistency/test_consistency_guard.py',
        'meta/tests/service/constraint/test_constraint_validation_interceptor.py',
        'meta/tests/service/container/test_container_rules.py',
        'meta/tests/service/context/test_context_injection_ratchet.py',
        'meta/tests/service/control/test_control_parameter_tenant.py',
        'meta/tests/service/core/test_core_models.py',
        'meta/tests/service/core/test_core_services_contracts.py',
        'meta/tests/service/cpq/test_cpq_guards.py',
        'meta/tests/service/cross/test_cross_domain_relation_perm.py',
        'meta/tests/service/currency/test_currency.py',
        'meta/tests/service/currency/test_currency_convert.py',
        'meta/tests/service/currency/test_currency_rate_guard.py',
        'meta/tests/service/customer/test_customer_consignment_actions_registered.py',
        'meta/tests/service/customer/test_customer_consignment_balance.py',
        'meta/tests/service/customer/test_customer_consignment_consumption.py',
        'meta/tests/service/customer/test_customer_consignment_guard.py',
        'meta/tests/service/customer/test_customer_consignment_invoice_flow.py',
        'meta/tests/service/customer/test_customer_invoice_actions_all.py',
        'meta/tests/service/customer/test_customer_invoice_amount_schedule_all.py',
        'meta/tests/service/customer/test_customer_invoice_billing.py',
        'meta/tests/service/customer/test_customer_invoice_declaration_all.py',
        'meta/tests/service/customer/test_customer_invoice_guard.py',
        'meta/tests/service/customer/test_customer_invoice_lineage.py',
        'meta/tests/service/customer/test_customer_invoice_lines.py',
        'meta/tests/service/customer/test_customer_invoice_posting.py',
        'meta/tests/service/customer/test_customer_sales_org.py',
        'meta/tests/service/data/test_data_permission_interceptor.py',
        'meta/tests/service/data/test_data_permission_or_of_and_v1230.py',
        'meta/tests/service/data/test_data_permission_service.py',
        'meta/tests/service/data/test_data_quality.py',
        'meta/tests/service/data/test_data_scope_dimension_activation.py',
        'meta/tests/service/date/test_date_format_service.py',
        'meta/tests/service/db/test_db_path.py',
        'meta/tests/service/decision/test_decision_effect.py',
        'meta/tests/service/declarative/test_declarative_config.py',
        'meta/tests/service/declarative/test_declarative_guard.py',
        'meta/tests/service/declarative/test_declarative_write_paths.py',
        'meta/tests/service/default/test_default_rule_integration.py',
        'meta/tests/service/deletion/test_deletion_blocked_audit.py',
        'meta/tests/service/deletion/test_deletion_policy_restrict_on.py',
        'meta/tests/service/deletion/test_deletion_service.py',
        'meta/tests/service/delivery/test_delivery_action_service.py',
        'meta/tests/service/delivery/test_delivery_change.py',
        'meta/tests/service/delivery/test_delivery_lifecycle.py',
        'meta/tests/service/delivery/test_delivery_slot_service.py',
        'meta/tests/service/delivery/test_delivery_transit.py',
        'meta/tests/service/delivery/test_delivery_watermark.py',
        'meta/tests/service/demand/test_demand_allocation_schema.py',
        'meta/tests/service/demand/test_demand_trace_service.py',
        'meta/tests/service/deployment/test_deployment_units.py',
        'meta/tests/service/derivation/test_derivation.py',
        'meta/tests/service/detail/test_detail_derivation_samples.py',
        'meta/tests/service/dev/test_dev_login_prod.py',
        'meta/tests/service/device/test_device_event_ingest_service.py',
        'meta/tests/service/device/test_device_signal_mapping_service.py',
        'meta/tests/service/dim/test_dim_scope_bizkey.py',
        'meta/tests/service/dim/test_dim_scope_conflict.py',
        'meta/tests/service/dimension/test_dimension_scope_and_visibility_v105.py',
        'meta/tests/service/display/test_display_name_service.py',
        'meta/tests/service/doc_flow/test_doc_flow_compensation_adapter.py',
        'meta/tests/service/doc_flow/test_doc_flow_edges_all.py',
        'meta/tests/service/doc_flow/test_doc_flow_m5_acceptance.py',
        'meta/tests/service/doc_flow/test_doc_flow_registry_all.py',
        'meta/tests/service/doc_flow/test_doc_flow_service.py',
        'meta/tests/service/doc_flow/test_doc_flow_shared_helper.py',
        'meta/tests/service/doc_flow/test_doc_flow_trace.py',
        'meta/tests/service/document/test_document_lifecycle_all.py',
        'meta/tests/service/document/test_document_service_all.py',
        'meta/tests/service/effects/test_effects_loader.py',
        'meta/tests/service/employee/test_employee_compliance_service.py',
        'meta/tests/service/employee/test_employee_mobility_service.py',
        'meta/tests/service/employee/test_employee_service.py',
        'meta/tests/service/enrichment/test_enrichment_fk_display_format.py',
        'meta/tests/service/enum/test_enum_protection_interceptor.py',
        'meta/tests/service/enum/test_enum_protection_matrix.py',
        'meta/tests/service/equipment/test_equipment_group_runtime_service.py',
        'meta/tests/service/equipment/test_equipment_kind_compat.py',
        'meta/tests/service/equipment/test_equipment_runtime_service.py',
        'meta/tests/service/equipment/test_equipment_status_service.py',
        'meta/tests/service/error/test_error_contract.py',
        'meta/tests/service/excel/test_excel_design_system.py',
        'meta/tests/service/excel/test_excel_format.py',
        'meta/tests/service/exchangeable/test_exchangeable_declaration.py',
        'meta/tests/service/external/test_external_document_number.py',
        'meta/tests/service/external/test_external_worker_account.py',
        'meta/tests/service/external/test_external_worker_classification_service.py',
        'meta/tests/service/external/test_external_worker_settlement.py',
        'meta/tests/service/f1/test_f1_governance_contracts.py',
        'meta/tests/service/f1/test_f1_party_relation_display_target.py',
        'meta/tests/service/f1/test_f1_party_view_facets.py',
        'meta/tests/service/f2/test_f2_party_code_key_template.py',
        'meta/tests/service/f2/test_f2_party_relation.py',
        'meta/tests/service/f4/test_f4_address_library.py',
        'meta/tests/service/f4/test_f4_region_dictionary.py',
        'meta/tests/service/feature/test_feature_flags_eng.py',
        'meta/tests/service/field/test_field_history.py',
        'meta/tests/service/field/test_field_masking.py',
        'meta/tests/service/field/test_field_metadata_yaml.py',
        'meta/tests/service/field/test_field_policy_interceptor.py',
        'meta/tests/service/field/test_field_policy_role.py',
        'meta/tests/service/field/test_field_set.py',
        'meta/tests/service/filter/test_filter_field_semantics.py',
        'meta/tests/service/filter/test_filter_service.py',
        'meta/tests/service/fk/test_fk_detail_target_bo.py',
        'meta/tests/service/formula/test_formula_all.py',
        'meta/tests/service/friendly/test_friendly_condition.py',
        'meta/tests/service/fulfillment/test_fulfillment_action_declarations.py',
        'meta/tests/service/fulfillment/test_fulfillment_actions.py',
        'meta/tests/service/fulfillment/test_fulfillment_orchestration.py',
        'meta/tests/service/fulfillment/test_fulfillment_order_line_service.py',
        'meta/tests/service/fulfillment/test_fulfillment_routing.py',
        'meta/tests/service/fulfillment/test_fulfillment_sourcing.py',
        'meta/tests/service/generic/test_generic_action.py',
        'meta/tests/service/gig/test_gig_opportunity_service.py',
        'meta/tests/service/graphql/test_graphql_poc.py',
        'meta/tests/service/graphql/test_graphql_sdl_consistency.py',
        'meta/tests/service/grayscale/test_grayscale_rollout_p12.py',
        'meta/tests/service/guard/test_org_scope_single_source.py',
        'meta/tests/service/hcm/test_hcm_downstream_contracts.py',
        'meta/tests/service/headcount/test_headcount_check_service.py',
        'meta/tests/service/hierarchy/test_hierarchy_path_service.py',
        'meta/tests/service/hire/test_hire_flow.py',
        'meta/tests/service/holiday/test_holiday_calendar_service.py',
        'meta/tests/service/hu/test_hu_cross_org_serial.py',
        'meta/tests/service/hu/test_hu_events_all.py',
        'meta/tests/service/hu/test_hu_gates_all.py',
        'meta/tests/service/hu/test_hu_hardening_all.py',
        'meta/tests/service/hu/test_hu_links_posting_all.py',
        'meta/tests/service/hu/test_hu_reservation_all.py',
        'meta/tests/service/hu/test_hu_ship_align_all.py',
        'meta/tests/service/i18n/test_i18n_service.py',
        'meta/tests/service/import/test_import_barcode_resolution.py',
        'meta/tests/service/import/test_import_export_n1_optimization.py',
        'meta/tests/service/instance/test_instance_display_name_20261013.py',
        'meta/tests/service/integration/test_integration_connection_peer.py',
        'meta/tests/service/integration/test_integration_connection_policy.py',
        'meta/tests/service/integration/test_integration_connection_security_fields.py',
        'meta/tests/service/integration/test_integration_delivery_stats.py',
        'meta/tests/service/integration/test_integration_metadata_consistency.py',
        'meta/tests/service/integration/test_integration_route.py',
        'meta/tests/service/integration/test_integration_route_evaluator.py',
        'meta/tests/service/integration/test_integration_route_loader.py',
        'meta/tests/service/integration/test_integration_route_trace.py',
        'meta/tests/service/interceptors/test_interceptors_unit.py',
        'meta/tests/service/internal/test_internal_iso_all.py',
        'meta/tests/service/internal/test_internal_trade_ssot.py',
        'meta/tests/service/inventory/test_inventory_atp.py',
        'meta/tests/service/inventory/test_inventory_count_service.py',
        'meta/tests/service/inventory/test_inventory_count_variance_task.py',
        'meta/tests/service/inventory/test_inventory_counting_freeze.py',
        'meta/tests/service/inventory/test_inventory_inv2_invariants.py',
        'meta/tests/service/inventory/test_inventory_posting.py',
        'meta/tests/service/inventory/test_inventory_receipt_bridge.py',
        'meta/tests/service/inventory/test_inventory_segment_posting.py',
        'meta/tests/service/inventory/test_inventory_transfer_bridge.py',
        'meta/tests/service/invoice/test_invoice_pricing_adapter.py',
        'meta/tests/service/is/test_is_admin_v1.py',
        'meta/tests/service/item/test_item_group_attribute_service.py',
        'meta/tests/service/item/test_item_listing_service.py',
        'meta/tests/service/item/test_item_master_data_migrations.py',
        'meta/tests/service/item/test_item_master_guard.py',
        'meta/tests/service/item/test_item_sales_uom.py',
        'meta/tests/service/item/test_item_structure.py',
        'meta/tests/service/item/test_item_structure_config.py',
        'meta/tests/service/item/test_item_style_service.py',
        'meta/tests/service/items/test_items_default_rules.py',
        'meta/tests/service/job/test_job_dispatch_all.py',
        'meta/tests/service/journey/test_journey_service.py',
        'meta/tests/service/key/test_key_template_user_editable_v1_1.py',
        'meta/tests/service/labor/test_labor_costing_p1b.py',
        'meta/tests/service/leaf/test_leaf_domain_issue.py',
        'meta/tests/service/lifecycle/test_lifecycle_schema_contracts.py',
        'meta/tests/service/line/test_line_guard.py',
        'meta/tests/service/line/test_line_items.py',
        'meta/tests/service/location/test_location_resolver.py',
        'meta/tests/service/location/test_location_site_wiring.py',
        'meta/tests/service/lock/test_lock_interceptor.py',
        'meta/tests/service/log/test_log_filter_service.py',
        'meta/tests/service/log/test_log_interceptor_all.py',
        'meta/tests/service/log/test_log_model_all.py',
        'meta/tests/service/log/test_log_security_interceptor.py',
        'meta/tests/service/lookup/test_lookup_sequence_validator.py',
        'meta/tests/service/maintenance/test_maintenance_scheduler.py',
        'meta/tests/service/master/test_master_data.py',
        'meta/tests/service/master/test_master_data_change_events.py',
        'meta/tests/service/master/test_master_data_contracts.py',
        'meta/tests/service/master/test_master_data_merge.py',
        'meta/tests/service/membership/test_membership_reconcile.py',
        'meta/tests/service/membership/test_membership_source_switch.py',
        'meta/tests/service/menu/test_menu_eligibility.py',
        'meta/tests/service/menu/test_menu_visibility_h2_h3.py',
        'meta/tests/service/message/test_message_catalog.py',
        'meta/tests/service/message/test_message_contract_adoption.py',
        'meta/tests/service/meta/test_meta_constraint_wiring.py',
        'meta/tests/service/meta/test_meta_fingerprint.py',
        'meta/tests/service/meta/test_meta_impact_service.py',
        'meta/tests/service/meta/test_meta_repository.py',
        'meta/tests/service/metadata/test_metadata_contract.py',
        'meta/tests/service/metrics/test_metrics_store_eng.py',
        'meta/tests/service/migration/test_migration_policy.py',
        'meta/tests/service/migration/test_migration_providers.py',
        'meta/tests/service/mobility/test_mobility_forms_e2e.py',
        'meta/tests/service/mto/test_mto_completion_shadow_p05.py',
        'meta/tests/service/mto/test_mto_consignment_flow.py',
        'meta/tests/service/mto/test_mto_fulfillment_p0.py',
        'meta/tests/service/mto/test_mto_fulfillment_p2d.py',
        'meta/tests/service/n/test_n_plus_one_optimization.py',
        'meta/tests/service/navigation/test_navigation.py',
        'meta/tests/service/nested/test_nested_where_dsl_eng.py',
        'meta/tests/service/new/test_new_bo.py',
        'meta/tests/service/notification/test_notification_reconcile.py',
        'meta/tests/service/notification/test_notification_security.py',
        'meta/tests/service/notification/test_notification_subscription_test.py',
        'meta/tests/service/notification/test_notification_task_bridge.py',
        'meta/tests/service/number/test_number_sequence.py',
        'meta/tests/service/object/test_object_identity_all.py',
        'meta/tests/service/operation/test_operation_log_interceptor.py',
        'meta/tests/service/optimistic/test_optimistic_update.py',
        'meta/tests/service/org/test_org_admin_guard_interceptor.py',
        'meta/tests/service/org/test_org_admin_scope_service.py',
        'meta/tests/service/org/test_org_hierarchy_closure.py',
        'meta/tests/service/org/test_org_party_mirror.py',
        'meta/tests/service/org/test_org_unit_security_org_mapping.py',
        'meta/tests/service/outbound/test_outbound_validation.py',
        'meta/tests/service/outsourcing/test_outsourcing_guard.py',
        'meta/tests/service/owner/test_owner_auto_permission_interceptor.py',
        'meta/tests/service/owner/test_owner_field_protection_v109.py',
        'meta/tests/service/owner/test_owner_scenarios_comprehensive.py',
        'meta/tests/service/owner/test_owner_unification_p2.py',
        'meta/tests/service/p0/test_p0_meta_enhancement.py',
        'meta/tests/service/package/test_customizing_package_contract.py',
        'meta/tests/service/package/test_extension_package_contract.py',
        'meta/tests/service/package/test_upgrade_preview_contract.py',
        'meta/tests/service/package/test_virtual_extension_distribution.py',
        'meta/tests/service/parametrized/test_parametrized_crud.py',
        'meta/tests/service/party/test_party_account.py',
        'meta/tests/service/party/test_party_account_consistency.py',
        'meta/tests/service/party/test_party_address.py',
        'meta/tests/service/party/test_party_module_gate.py',
        'meta/tests/service/party/test_party_relation_role_dict.py',
        'meta/tests/service/party/test_party_scope_intra_trade.py',
        'meta/tests/service/payment/test_payment_term_guard.py',
        'meta/tests/service/payment/test_payment_term_schedule.py',
        'meta/tests/service/payroll/test_payroll_export_profile_service.py',
        'meta/tests/service/payroll/test_payroll_item_service.py',
        'meta/tests/service/payroll/test_payroll_period_service.py',
        'meta/tests/service/payroll/test_payroll_profile_service.py',
        'meta/tests/service/payroll/test_payroll_result_service.py',
        'meta/tests/service/performance/test_performance_score.py',
        'meta/tests/service/permission/test_permission_code_guard.py',
        'meta/tests/service/permission/test_permission_coverage.py',
        'meta/tests/service/permission/test_permission_resolver_shadow.py',
        'meta/tests/service/permission/test_permission_service_all.py',
        'meta/tests/service/permission/test_permission_set.py',
        'meta/tests/service/permission/test_permission_set_delete_cascade_v061.py',
        'meta/tests/service/permission/test_permission_spec_eng.py',
        'meta/tests/service/permission/test_permission_sync_coverage.py',
        'meta/tests/service/permission/test_permission_v101.py',
        'meta/tests/service/person/test_person_credential_expiry.py',
        'meta/tests/service/person/test_person_merge_event.py',
        'meta/tests/service/person/test_person_profile.py',
        'meta/tests/service/phase3/test_phase3_final_verification.py',
        'meta/tests/service/phase3/test_phase3_integration.py',
        'meta/tests/service/pickup/test_pickup_service.py',
        'meta/tests/service/piece/test_piece_rate_service.py',
        'meta/tests/service/pii/test_pii_schema_declarations.py',
        'meta/tests/service/pii/test_pii_targets.py',
        'meta/tests/service/policy/test_policy_snapshot_schema.py',
        'meta/tests/service/position/test_position_master_data.py',
        'meta/tests/service/position/test_position_permission_binding.py',
        'meta/tests/service/position/test_position_permission_set_schema.py',
        'meta/tests/service/position/test_position_scope_readonly.py',
        'meta/tests/service/posting/test_posting_primitives.py',
        'meta/tests/service/preview/test_preview_contracts.py',
        'meta/tests/service/pricing/test_rule_config_semantic_guard_d4.py',
        'meta/tests/service/print/test_print_renderer.py',
        'meta/tests/service/print/test_print_service.py',
        'meta/tests/service/probation/test_probation_confirm.py',
        'meta/tests/service/process/test_process_instance_service.py',
        'meta/tests/service/pseudo/test_pseudo_variables.py',
        'meta/tests/service/purchase/test_purchase_contract_guard.py',
        'meta/tests/service/purchase/test_purchase_contract_invoice.py',
        'meta/tests/service/purchase/test_purchase_contract_price_break.py',
        'meta/tests/service/purchase/test_purchase_contract_schedule.py',
        'meta/tests/service/purchase/test_purchase_order_all.py',
        'meta/tests/service/purchase/test_purchase_pricing_service.py',
        'meta/tests/service/purchase/test_purchase_return_all.py',
        'meta/tests/service/qualification/test_qualification_recertification_service.py',
        'meta/tests/service/quality/test_quality_decision.py',
        'meta/tests/service/quality/test_quality_gate.py',
        'meta/tests/service/quality/test_quality_inspection_service.py',
        'meta/tests/service/query/test_assoc_query_service.py',
        'meta/tests/service/query/test_query_allow_list_eng.py',
        'meta/tests/service/query/test_query_interceptor.py',
        'meta/tests/service/query/test_query_service.py',
        'meta/tests/service/query/test_query_service_or_of_and_v1230.py',
        'meta/tests/service/query/test_query_spec.py',
        'meta/tests/service/rebate/test_rebate_accrual_service.py',
        'meta/tests/service/rebate/test_rebate_contract_service.py',
        'meta/tests/service/rebate/test_rebate_report_service.py',
        'meta/tests/service/rebate/test_rebate_volume_service.py',
        'meta/tests/service/receipt/test_receipt_allocation.py',
        'meta/tests/service/receipt/test_receipt_line_redundancy.py',
        'meta/tests/service/receipt/test_receipt_quality_hook.py',
        'meta/tests/service/receipt/test_receipt_reversal_serial.py',
        'meta/tests/service/receipt/test_receipt_schema.py',
        'meta/tests/service/receipt/test_receipt_service.py',
        'meta/tests/service/receipt/test_receipt_unordered.py',
        'meta/tests/service/record/test_record_validations.py',
        'meta/tests/service/record/test_validation_rule_execution.py',
        'meta/tests/service/recruiting/test_candidate_service.py',
        'meta/tests/service/recruiting/test_interview_service.py',
        'meta/tests/service/recruiting/test_job_application_service.py',
        'meta/tests/service/recruiting/test_offer_accept_to_hire.py',
        'meta/tests/service/recruiting/test_offer_revision.py',
        'meta/tests/service/recruiting/test_recruiting_approval.py',
        'meta/tests/service/recruiting/test_recruiting_demo_seed.py',
        'meta/tests/service/recruiting/test_recruiting_events.py',
        'meta/tests/service/recruiting/test_recruiting_reports.py',
        'meta/tests/service/recruiting/test_recruiting_retention.py',
        'meta/tests/service/recruiting/test_recruiting_schema_contracts.py',
        'meta/tests/service/recruiting/test_requisition_service.py',
        'meta/tests/service/recursive/test_recursive_operators.py',
        'meta/tests/service/redundancy/test_redundancy_registry.py',
        'meta/tests/service/redundancy/test_redundancy_registry_enum.py',
        'meta/tests/service/ref/test_ref_graph.py',
        'meta/tests/service/relation/test_relation_authorization.py',
        'meta/tests/service/relation/test_relation_endpoints.py',
        'meta/tests/service/relation/test_relation_metamodel.py',
        'meta/tests/service/relationship/test_relationship_scope_type.py',
        'meta/tests/service/require/test_require_permission_decorator.py',
        'meta/tests/service/requisition/test_requisition_contract_sourcing.py',
        'meta/tests/service/requisition/test_requisition_po_conversion.py',
        'meta/tests/service/resource/test_resource_inheritance_p5.py',
        'meta/tests/service/resource/test_resource_matching_service.py',
        'meta/tests/service/retail/test_promotion_evaluator.py',
        'meta/tests/service/retail/test_promotion_service.py',
        'meta/tests/service/retail/test_retail_audit.py',
        'meta/tests/service/retail/test_retail_availability.py',
        'meta/tests/service/retail/test_retail_day_close_guards.py',
        'meta/tests/service/retail/test_retail_declarations.py',
        'meta/tests/service/retail/test_retail_enum_consistency.py',
        'meta/tests/service/retail/test_retail_guards.py',
        'meta/tests/service/retail/test_retail_offline_policy.py',
        'meta/tests/service/retail/test_retail_offline_transaction.py',
        'meta/tests/service/retail/test_retail_return_approval.py',
        'meta/tests/service/retail/test_retail_return_guards.py',
        'meta/tests/service/retail/test_retail_return_service.py',
        'meta/tests/service/retail/test_retail_store_receipt.py',
        'meta/tests/service/retail/test_retail_store_services.py',
        'meta/tests/service/retail/test_retail_transaction_service.py',
        'meta/tests/service/retail/test_store_clearance_service.py',
        'meta/tests/service/retail/test_store_day_close_service.py',
        'meta/tests/service/retail/test_store_price.py',
        'meta/tests/service/reversal/test_reversal_orchestrator.py',
        'meta/tests/service/reversal/test_reversal_platform.py',
        'meta/tests/service/revision/test_revision_guard.py',
        'meta/tests/service/revision/test_revision_line_policy.py',
        'meta/tests/service/revision/test_revision_no_state_transition.py',
        'meta/tests/service/revision/test_revision_policy_load.py',
        'meta/tests/service/revision/test_revision_service.py',
        'meta/tests/service/rollup/test_rollup.py',
        'meta/tests/service/rule/test_decision_runtime.py',
        'meta/tests/service/rule/test_decision_table.py',
        'meta/tests/service/rule/test_master_data_seed_contract.py',
        'meta/tests/service/rule/test_rule_chain.py',
        'meta/tests/service/rule/test_rule_condition_ast.py',
        'meta/tests/service/rule/test_rule_core_all.py',
        'meta/tests/service/rule/test_rule_decisions.py',
        'meta/tests/service/rule/test_rule_dry_run.py',
        'meta/tests/service/rule/test_rule_explain_simulation_coverage.py',
        'meta/tests/service/rule/test_rule_extension_governance.py',
        'meta/tests/service/rule/test_rule_fact_catalog.py',
        'meta/tests/service/rule/test_rule_hold_service.py',
        'meta/tests/service/rule/test_rule_layered_phase0_guards.py',
        'meta/tests/service/rule/test_rule_m10a_extensions.py',
        'meta/tests/service/rule/test_rule_m10b0_field_policy_contract.py',
        'meta/tests/service/rule/test_rule_m9_bundle_contracts.py',
        'meta/tests/service/rule/test_rule_m9a_context.py',
        'meta/tests/service/rule/test_rule_m9c0_package_owner.py',
        'meta/tests/service/rule/test_rule_m9d_control_parameter_convergence.py',
        'meta/tests/service/rule/test_rule_metadata_m9_audit.py',
        'meta/tests/service/rule/test_rule_metadata_single_source.py',
        'meta/tests/service/rule/test_rule_metrics.py',
        'meta/tests/service/rule/test_rule_mode.py',
        'meta/tests/service/rule/test_rule_model_audit.py',
        'meta/tests/service/rule/test_rule_model_contract.py',
        'meta/tests/service/rule/test_rule_overlap_check.py',
        'meta/tests/service/rule/test_rule_predicate.py',
        'meta/tests/service/rule/test_rule_scenario_policy_fields.py',
        'meta/tests/service/rule/test_rule_scenarios_registry.py',
        'meta/tests/service/rule/test_rule_trace_all.py',
        'meta/tests/service/rule/test_schema_metadata_helpers.py',
        'meta/tests/service/runtime/test_runtime_services_contracts.py',
        'meta/tests/service/sales/test_sales_config_guard.py',
        'meta/tests/service/sales/test_sales_contract_guard.py',
        'meta/tests/service/sales/test_sales_order_amount.py',
        'meta/tests/service/sales/test_sales_order_defaults.py',
        'meta/tests/service/sales/test_sales_order_fulfillment_status.py',
        'meta/tests/service/sales/test_sales_order_guard_line.py',
        'meta/tests/service/sales/test_sales_order_guard_reference.py',
        'meta/tests/service/sales/test_sales_order_guard_write.py',
        'meta/tests/service/sales/test_sales_order_header_discount.py',
        'meta/tests/service/sales/test_sales_order_pricing_wire.py',
        'meta/tests/service/sales/test_sales_order_refund_contract.py',
        'meta/tests/service/sales/test_sales_order_schedule_all.py',
        'meta/tests/service/sales/test_sales_quotation_pricing.py',
        'meta/tests/service/sales/test_sales_return_order.py',
        'meta/tests/service/sales/test_sales_return_receipt.py',
        'meta/tests/service/sales/test_salesperson.py',
        'meta/tests/service/scaffold/test_scaffold_bo.py',
        'meta/tests/service/schedule/test_schedule_generator.py',
        'meta/tests/service/schema/test_schema_enum_consistency.py',
        'meta/tests/service/schema/test_schema_subset_helper.py',
        'meta/tests/service/secondment/test_secondment.py',
        'meta/tests/service/security/test_security_authorization.py',
        'meta/tests/service/security/test_security_log_interceptor.py',
        'meta/tests/service/security/test_security_pentest.py',
        'meta/tests/service/serial/test_serial_completion_genealogy.py',
        'meta/tests/service/serial/test_serial_return_flow.py',
        'meta/tests/service/serial/test_serial_ship_gate.py',
        'meta/tests/service/serial/test_serial_ship_inv_tx_link.py',
        'meta/tests/service/serial/test_serial_tracking_posting.py',
        'meta/tests/service/serial/test_serial_transfer_posting.py',
        'meta/tests/service/service/test_service_acceptance.py',
        'meta/tests/service/service/test_service_action.py',
        'meta/tests/service/service/test_service_coverage.py',
        'meta/tests/service/service/test_service_domain_contracts.py',
        'meta/tests/service/service/test_service_guard_base.py',
        'meta/tests/service/service/test_service_progress_payment.py',
        'meta/tests/service/service/test_service_style_guard.py',
        'meta/tests/service/service/test_services_integration.py',
        'meta/tests/service/shipment/test_shipment_guard_interceptor.py',
        'meta/tests/service/shipment/test_shipment_reverse.py',
        'meta/tests/service/shipment/test_shipment_service.py',
        'meta/tests/service/shipment/test_shipment_short_ship.py',
        'meta/tests/service/shipment/test_shipment_single_fact.py',
        'meta/tests/service/signature/test_signature_profile.py',
        'meta/tests/service/signature/test_signature_target_strategic_contract.py',
        'meta/tests/service/signature/test_signature_ui_meta.py',
        'meta/tests/service/skill/test_skill_evidence_service.py',
        'meta/tests/service/skill/test_skill_governance_service.py',
        'meta/tests/service/skill/test_skill_holding_adapter.py',
        'meta/tests/service/skill/test_skill_service.py',
        'meta/tests/service/sla/test_sla_ladder.py',
        'meta/tests/service/spec22/test_spec22_state_transition_action_pool.py',
        'meta/tests/service/sql/test_backend_manifests.py',
        'meta/tests/service/sql/test_db_backends_contract.py',
        'meta/tests/service/sql/test_db_ssot_guard.py',
        'meta/tests/service/sql/test_dialect_compat_matrix.py',
        'meta/tests/service/sql/test_pg_adapter_dialect.py',
        'meta/tests/service/sql/test_sql_adapters_filters.py',
        'meta/tests/service/sql/test_sql_config.py',
        'meta/tests/service/sql/test_test_db_support.py',
        'meta/tests/service/standard/test_standard_action_loader.py',
        'meta/tests/service/startup/test_startup_checks.py',
        'meta/tests/service/state/test_state_adoption_verification.py',
        'meta/tests/service/state/test_state_field_policy_all.py',
        'meta/tests/service/state/test_state_transition_all.py',
        'meta/tests/service/stock/test_stock_availability.py',
        'meta/tests/service/stocking/test_stocking_type_policy_p1a.py',
        'meta/tests/service/storage/test_storage_filtering.py',
        'meta/tests/service/strategic/test_strategic_contract_actions.py',
        'meta/tests/service/strategic/test_strategic_contract_clause_all.py',
        'meta/tests/service/strategic/test_strategic_contract_jobs.py',
        'meta/tests/service/strategic/test_strategic_contract_link.py',
        'meta/tests/service/strategic/test_strategic_contract_obligation.py',
        'meta/tests/service/strategic/test_strategic_contract_publish.py',
        'meta/tests/service/strategic/test_strategic_contract_redline.py',
        'meta/tests/service/strategic/test_strategic_contract_revision.py',
        'meta/tests/service/strategic/test_strategic_contract_signature.py',
        'meta/tests/service/structured/test_structured_logger.py',
        'meta/tests/service/subcontract/test_subcontract_cancel_guard.py',
        'meta/tests/service/subcontract/test_subcontract_operation.py',
        'meta/tests/service/subcontract/test_subcontract_ops_all.py',
        'meta/tests/service/subcontract/test_subcontract_receipt_quality.py',
        'meta/tests/service/subscription/test_subscription_filter_service.py',
        'meta/tests/service/sync/test_sync_schema_drift_allowlist.py',
        'meta/tests/service/sync/test_sync_schema_hash.py',
        'meta/tests/service/task/test_task_assignment_all.py',
        'meta/tests/service/task/test_task_async_guard_all.py',
        'meta/tests/service/task/test_task_lifecycle_all.py',
        'meta/tests/service/task/test_task_menu_entry_convergence.py',
        'meta/tests/service/task/test_task_release.py',
        'meta/tests/service/task/test_task_yaml_parity.py',
        'meta/tests/service/tenant/test_tenant_config_masterdata_boundary.py',
        'meta/tests/service/tenant/test_tenant_core_all.py',
        'meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py',
        'meta/tests/service/tenant/test_tenant_isolation.py',
        'meta/tests/service/tenant/test_tenant_paths_all.py',
        'meta/tests/service/terminate/test_terminate_offboarding.py',
        'meta/tests/service/territory/test_territory.py',
        'meta/tests/service/test_dim_scope_relationship_includer.py',
        'meta/tests/service/test_view_meta.py',
        'meta/tests/service/time/test_time_entry.py',
        'meta/tests/service/token/test_token_version_service.py',
        'meta/tests/service/trace/test_trace_division.py',
        'meta/tests/service/trace/test_trace_id_eng.py',
        'meta/tests/service/transfer/test_transfer_cross_legal.py',
        'meta/tests/service/transfer/test_transfer_order_from_allocation.py',
        'meta/tests/service/transfer/test_transfer_order_guard.py',
        'meta/tests/service/transfer/test_transfer_order_receipt_bridge.py',
        'meta/tests/service/transfer/test_transfer_order_service.py',
        'meta/tests/service/transfer/test_transfer_order_tbd.py',
        'meta/tests/service/transfer/test_transfer_same_legal.py',
        'meta/tests/service/transfer/test_transfer_ship_reversal.py',
        'meta/tests/service/transition/test_transition_all.py',
        'meta/tests/service/ui/test_ui_actions.py',
        'meta/tests/service/ui/test_ui_config_enhanced.py',
        'meta/tests/service/ui/test_ui_detail_derivation.py',
        'meta/tests/service/ui/test_ui_panels_p11.py',
        'meta/tests/service/uid/test_uid_identity.py',
        'meta/tests/service/uid/test_uid_schema_generation.py',
        'meta/tests/service/unified/test_unified_meta_model.py',
        'meta/tests/service/uom/test_uom_conversion_guard.py',
        'meta/tests/service/v007/test_v007_40_no_truncate_default.py',
        'meta/tests/service/v007/test_v007_42_read_retry.py',
        'meta/tests/service/v10/test_v10_verify.py',
        'meta/tests/service/validation/test_validation_message_registry.py',
        'meta/tests/service/validation/test_validation_messages_eng.py',
        'meta/tests/service/value/test_value_help_pick_by_code.py',
        'meta/tests/service/value/test_value_help_validation.py',
        'meta/tests/service/value/test_value_help_write_all.py',
        'meta/tests/service/variant/test_variant_item_materialize_service.py',
        'meta/tests/service/vendor/test_vendor_invoice_amount.py',
        'meta/tests/service/version/test_version_cascade_delete.py',
        'meta/tests/service/version/test_version_context_interceptor.py',
        'meta/tests/service/view/test_view_config.py',
        'meta/tests/service/view/test_view_object_readonly_guard.py',
        'meta/tests/service/visibility/test_visibility_condition_mapper.py',
        'meta/tests/service/wave/test_wave_template_service.py',
        'meta/tests/service/webhook/test_webhook_service.py',
        'meta/tests/service/websocket/test_websocket_manager.py',
        'meta/tests/service/wildcard/test_wildcard_support_p1.py',
        'meta/tests/service/wms/test_wms_masterdata_guards.py',
        'meta/tests/service/work_order/test_work_order_assignment_contract.py',
        'meta/tests/service/work_order/test_work_order_completion_tolerance.py',
        'meta/tests/service/work_order/test_work_order_component_issue_posting.py',
        'meta/tests/service/work_order/test_work_order_coverage_p1c.py',
        'meta/tests/service/work_order/test_work_order_creation_all.py',
        'meta/tests/service/work_order/test_work_order_release_guards_all.py',
        'meta/tests/service/work_order/test_work_order_rework.py',
        'meta/tests/service/workflow/test_workflow_definition_all.py',
        'meta/tests/service/workflow/test_workflow_schedule_scheduler.py',
        'meta/tests/service/workflow/test_workflow_trigger_all.py',
        'meta/tests/service/write/test_write_scope_interceptor.py',
        'meta/tests/service/write/test_write_scope_perm_all.py',
        'meta/tests/service/yaml/test_yaml_loader.py',
        'meta/tests/service/yaml/test_yaml_single_source_of_truth.py',
        'meta/tests/services/test_action_policy_batch.py',
        'meta/tests/services/test_attendance_recalc_exception.py',
        'meta/tests/services/test_hu_exception_retry_worker.py',
        'meta/tests/services/test_return_disposition_guard.py',
        'meta/tests/services/test_reversal_unique_indexes.py',
        'meta/tests/services/test_rule_catalog_governance.py',
        'meta/tests/services/test_sales_order_return_idempotency.py',
        'meta/tests/services/test_transport_fulfillment_alignment.py',
        'meta/tests/services/test_user_services.py',
        'meta/tests/services/test_vendor_invoice_match.py',
        'meta/tests/services/test_vendor_invoice_posting_policy.py',
        'meta/tests/services/test_view_config_visibility.py',
        'meta/tests/test_api_v2_consumer_scenarios.py',
        'meta/tests/test_code_size_ratchet.py',
        'meta/tests/test_frontend_convention_guard.py',
        'meta/tests/test_masterdata_wms.py',
        'meta/tests/test_mes_masterdata.py',
        'meta/tests/test_page_type_contract.py',
        'meta/tests/test_performance.py',
        'meta/tests/test_pricing_kernel_contract.py',
        'meta/tests/test_ssot_adoption_ratchet.py',
        'meta/tests/test_ssot_convention_ratchet.py',
        'meta/tests/test_transport_p1.py',
        'meta/tests/test_work_order_execution_bridge.py',
        'meta/tests/unit/test_action_executor.py',
        'meta/tests/unit/test_action_executor_error_translation.py',
        'meta/tests/unit/test_analytical_engine.py',
        'meta/tests/unit/test_analytical_engine_v2.py',
        'meta/tests/unit/test_analytical_filters.py',
        'meta/tests/unit/test_app_builder.py',
        'meta/tests/unit/test_association_engine.py',
        'meta/tests/unit/test_association_validators.py',
        'meta/tests/unit/test_billing_readiness.py',
        'meta/tests/unit/test_calc_procedure_executor.py',
        'meta/tests/unit/test_case_executors.py',
        'meta/tests/unit/test_chain_owner_resolver.py',
        'meta/tests/unit/test_computation_service_unit.py',
        'meta/tests/unit/test_condition_evaluator.py',
        'meta/tests/unit/test_condition_evaluator_eng.py',
        'meta/tests/unit/test_control_parameter_resolver.py',
        'meta/tests/unit/test_cron_parser.py',
        'meta/tests/unit/test_cron_parser_eng.py',
        'meta/tests/unit/test_default_rule_unit.py',
        'meta/tests/unit/test_defaults_resolver.py',
        'meta/tests/unit/test_dimension_scope_engine.py',
        'meta/tests/unit/test_document_primitives.py',
        'meta/tests/unit/test_enrichment_engine.py',
        'meta/tests/unit/test_enrichment_engine_cache.py',
        'meta/tests/unit/test_enrichment_engine_enum.py',
        'meta/tests/unit/test_enum_color_single_source.py',
        'meta/tests/unit/test_field_policy_single_source.py',
        'meta/tests/unit/test_hook_registry.py',
        'meta/tests/unit/test_interceptor_contract.py',
        'meta/tests/unit/test_job_executor_registry.py',
        'meta/tests/unit/test_key_template_engine.py',
        'meta/tests/unit/test_line_matcher.py',
        'meta/tests/unit/test_log_interceptors.py',
        'meta/tests/unit/test_lookup_resolver.py',
        'meta/tests/unit/test_maintenance_case_executors.py',
        'meta/tests/unit/test_metadata_driven_validator.py',
        'meta/tests/unit/test_metadata_resolver.py',
        'meta/tests/unit/test_notification_rule_evaluator.py',
        'meta/tests/unit/test_org_context_resolver.py',
        'meta/tests/unit/test_pg_ops_offline.py',
        'meta/tests/unit/test_pii_crypto.py',
        'meta/tests/unit/test_pii_field_guard.py',
        'meta/tests/unit/test_query_builder.py',
        'meta/tests/unit/test_query_service_computed_unit.py',
        'meta/tests/unit/test_rate_record_match.py',
        'meta/tests/unit/test_rounding_unification.py',
        'meta/tests/unit/test_rule_constraint_evaluator.py',
        'meta/tests/unit/test_rule_engine.py',
        'meta/tests/unit/test_rule_provider_unit.py',
        'meta/tests/unit/test_runtime_resolver_v101.py',
        'meta/tests/unit/test_safe_expr_evaluator.py',
        'meta/tests/unit/test_sales_line_type_resolver.py',
        'meta/tests/unit/test_schema_generator.py',
        'meta/tests/unit/test_scope_evaluator_eng.py',
        'meta/tests/unit/test_sourcing_resolver.py',
        'meta/tests/unit/test_table_name_validator.py',
        'meta/tests/unit/test_task_assignee_resolver.py',
        'meta/tests/unit/test_task_executor_adapter.py',
        'meta/tests/unit/test_transition_engine.py',
        'meta/tests/unit/test_version_visibility_unit.py',
        'meta/tests/unit/test_workflow_engine.py',
        # service/tenant（首批业务目录：4 条历史 sqlite-only 用例 + 1 个 sqlite-only 文件已按 D-3 登记）
        # service/sql（后端契约与方言/配置单元测试）
        # service/external（单据编号校验，已改走后端无关测试库）
        # service 其他子目录（纯逻辑/契约/静态护栏测试，无 SQLite/HTTP 夹具）
        # services（顶层 services 套件，无 SQLite 直连）
        # m8（查询 DSL / 聚合 / 值帮助 / ETag，无 SQLite 直连）
        # unit（纯逻辑/假数据源单测，无 SQLite 直连；4 个假数据源用例补 tenant_scope）
        # declaration（静态声明/文档护栏，无 SQLite 依赖）
        # architecture（静态护栏/契约，无 SQLite 依赖）
        # post_v2_1（audit_help / cascade / frontend / import_export / integration / permission）
        # core（纯逻辑/SQL 生成/静态护栏单测，无 SQLite 直连）
        # 根目录（静态护栏/契约与纯逻辑测试，无 SQLite 直连）
        # api（无 SQLite/HTTP 夹具的契约与纯逻辑单测）
        # 其他小目录（纯逻辑/契约测试，无 SQLite/HTTP 夹具）
        # soft-hardless 候选批（无硬性 SQLite/HTTP 迹象，试跑后保留通过项）
        # other-bucket 大批量试跑通过（无硬性 SQLite/HTTP 关键词）
        # other-bucket 补测通过
        # P2 第十四批 codemod 批量转换通过
        # P2 第十五批 codemod 批量转换通过
        # P2 第十六批 接近通过文件修复
        # P2 第十七批 codemod 批量转换通过
        # P2 第十八批 共享夹具 DDL 兼容
        # P2 第十九批 近通过文件定向修复
        # P2 第二十批 剩余近通过候选
        # P2 第二十一批 剩余含方言语句候选
        # P2 第二十二批 纯逻辑软文件
        # P2 第二十三批 剩余纯逻辑软文件
        # P2 第二十四批 剩余纯逻辑软文件
        # P2 第二十五批 软文件批量
        # P2 第二十六批 软文件批量
        # P2 第二十七批 memory_template_conn 迁移
        # P2 第二十八批 库存/单据夹具迁移
        # P2 第二十九批 大批量软文件
        # P2 第三十批 hu/transfer 共享夹具迁移
        # P2 第三十一批 共享测试替身迁移 + 布尔/租户/JSONB 兼容
        # P2 第三十二批 直接构造 SQLiteAdapter 的测试夹具迁移 new_compat_conn
        # P2 第三十三批 直接构造 SQLiteAdapter 的测试夹具迁移 new_compat_conn
        # P2 第三十四批 大批量迁移 SQLiteAdapter/:memory: 夹具至 new_compat_conn
        # P2 第三十五批 批量迁移 sqlite3.connect/适配器夹具至 new_compat_conn
        # P2 第三十六批 模板复制型夹具改 new_compat_conn 直接建表
        # P2 第三十七批 get_data_source 夹具改 new_compat_conn
        # P2 第三十八批 模板复制型夹具 PG 兼容 + get_data_source/task JSONB 适配
        # P2 第三十九批 get_data_source 重试（共享兼容增强后复核）
        # P2 第四十批 夹具批量迁移（PRAGMA/JSONB/conn）
        # P2 第五十二批 会话级持久 seed + 平台数据源/事务修复
        'meta/tests/api/test_annotation_api.py',
        'meta/tests/api/test_api_v2_association_endpoints.py',
        'meta/tests/api/test_bo_api.py',
        'meta/tests/api/test_bo_api_value_help_guard.py',
        'meta/tests/api/test_case_message_visibility.py',
        'meta/tests/api/test_diagnostics_api.py',
        'meta/tests/api/test_extended_apis.py',
        'meta/tests/api/test_key_template_user_editable_v1_1.py',
        'meta/tests/api/test_notification_api.py',
        'meta/tests/api/test_org_api.py',
        'meta/tests/api/test_overlap_api.py',
        'meta/tests/api/test_permission_set_menu_audit.py',
        'meta/tests/api/test_relation_api.py',
        'meta/tests/api/test_rule_package_delivery_api.py',
        'meta/tests/core/test_core_utilities.py',
        'meta/tests/query/test_query_filters.py',
        'meta/tests/service/condition/test_condition_tree_architecture.py',
        'meta/tests/service/description/test_description_search_filter.py',
        'meta/tests/service/excel/test_excel_field_control_visual.py',
        'meta/tests/service/export/test_export_column_fixes.py',
        'meta/tests/service/item/test_item_purchase_uom.py',
        'meta/tests/service/rule/test_rule_center_view_contract.py',
        # P2 第五十三批 双绿纳入（14）
        'meta/tests/api/test_enum_all.py',
        'meta/tests/api/test_job_admin_api.py',
        'meta/tests/api/test_supplier_uninvoiced_api.py',
        'meta/tests/service/attribute/test_attribute_layered_origin.py',
        'meta/tests/service/benefit/test_benefit_self_service.py',
        'meta/tests/service/edge/test_edge_cases.py',
        'meta/tests/service/labor/test_labor_queries.py',
        'meta/tests/service/match/test_match_mode_resolution.py',
        'meta/tests/service/receipt/test_receipt_reversal.py',
        'meta/tests/service/supplier/test_supplier_uninvoiced_ledger_all.py',
        'meta/tests/service/vendor/test_vendor_invoice_charge_all.py',
        'meta/tests/service/vendor/test_vendor_invoice_guard.py',
        'meta/tests/service/vendor/test_vendor_invoice_match_all.py',
        'meta/tests/service/vendor/test_vendor_invoice_reversal_platform.py',
        # P2 第五十四批 双绿纳入（8）
        'meta/tests/service/prohibition/test_prohibition.py',
        'meta/tests/service/secure/test_secure_by_default.py',
        'meta/tests/service/p3/test_p3_p4_integration.py',
        'meta/tests/service/sales/test_sales_quotation_conversion.py',
        'meta/tests/service/sales/test_sales_order_fulfillment_orchestration.py',
        'meta/tests/unit/test_sales_order_pricing.py',
        'meta/tests/service/pricing/test_pricing_service.py',
        'meta/tests/service/self/test_self_service_fulfill.py',
        # P2 第五十五批 双绿纳入（3）
        'meta/tests/declaration/test_declaration_gate_full.py',
        'meta/tests/core/test_release_train_contract.py',
        'meta/tests/architecture/test_domain_rule_id_guards.py',
        # P2 第五十六批 双绿纳入（3）
        'meta/tests/test_import_export_export_api.py',
        'meta/tests/test_import_export_import_api.py',
        'meta/tests/service/transaction/test_transaction_consistency.py',
        # P2 第五十七批 双绿纳入（7）
        'meta/tests/declaration/test_warranty_hint_declaration.py',
        'meta/tests/api/test_extension_package_install_api.py',
        'meta/tests/api/test_equipment_warranty_api.py',
        'meta/tests/service/asset/test_equipment_bom_service.py',
        'meta/tests/service/equipment/test_equipment_warranty_service.py',
        'meta/tests/service/rule/test_rule_m10c_where_used_rule_sets.py',
        'meta/tests/service/sorting/test_sorting_object_relationship.py',
        # P2 第五十八批 双绿纳入（4）
        'meta/tests/_consolidated/test_p1_unit_domains.py',
        'meta/tests/_consolidated/test_p2_enhancements.py',
        'meta/tests/_consolidated/test_p1_api_domains.py',
        'meta/tests/api/test_query_filter_all.py',
        # P2 第五十九批 双绿纳入（21）
        'meta/tests/api/test_api.py',
        'meta/tests/service/association/test_association_crud_operations.py',
        'meta/tests/service/batch/test_batch_navigation.py',
        'meta/tests/service/bo/test_bo_framework.py',
        'meta/tests/service/change/test_change_notification_service.py',
        'meta/tests/service/customer_credit/test_check.py',
        'meta/tests/service/customer_credit/test_exposure.py',
        'meta/tests/service/customer_credit/test_release.py',
        'meta/tests/service/expense/test_expense_ex01_state_source.py',
        'meta/tests/service/expense/test_expense_ex03_audit_contract.py',
        'meta/tests/service/expense/test_expense_ex06_ai_tool_governance.py',
        'meta/tests/service/expense/test_expense_ex07_projection_invariants.py',
        'meta/tests/service/expense/test_expense_p1_services.py',
        'meta/tests/service/expense/test_expense_services.py',
        'meta/tests/service/expense/test_platformization_p0.py',
        'meta/tests/service/expense/test_platformization_p2.py',
        'meta/tests/service/shared_service/test_ssc_phase0.py',
        'meta/tests/service/shared_service/test_ssc_phase1_expense.py',
        'meta/tests/service/shared_service/test_ssc_phase2a_payment.py',
        'meta/tests/service/shared_service/test_ssc_phase2b_quality.py',
        'meta/tests/service/vendor/test_vendor_invoice_schedule.py',
        # P2 第六十批 双绿纳入（20）
        'meta/tests/api/test_bo_api_granular.py',
        'meta/tests/api/test_db_admin_api.py',
        'meta/tests/api/test_expense_api.py',
        'meta/tests/api/test_governance_api.py',
        'meta/tests/api/test_master_data_seed_api.py',
        'meta/tests/api/test_schema_api.py',
        'meta/tests/core/test_governance_contracts.py',
        'meta/tests/core/test_governance_projection.py',
        'meta/tests/e2e/test_delete_validation_e2e_regression.py',
        'meta/tests/service/expense/test_expense_ex04_finding_boundary.py',
        'meta/tests/service/governance/test_approval_policy_service.py',
        'meta/tests/service/governance/test_fleet_rollout_service.py',
        'meta/tests/service/grir/test_grir_accrual_service.py',
        'meta/tests/service/quality/test_quality_supplier_qualification.py',
        'meta/tests/service/quality/test_sampling_policy.py',
        'meta/tests/service/recruiting/test_offer_service.py',
        'meta/tests/service/rule/test_rule_m9b_alias_runtime.py',
        'meta/tests/service/rule/test_rule_m9b_custom_fields.py',
        'meta/tests/service/subflow/test_subflow_scenario.py',
        'meta/tests/service/vendor/test_vendor_invoice_adjustment.py',
        # P2 第六十一批 双绿纳入（20）
        'meta/tests/api/test_key_template_api.py',
        'meta/tests/api/test_manage_api.py',
        'meta/tests/api/test_menu_permission_api.py',
        'meta/tests/api/test_permission_bundle_api.py',
        'meta/tests/api/test_permission_set_all.py',
        'meta/tests/api/test_permission_sync_audit_all.py',
        'meta/tests/api/test_role_permission_apis.py',
        'meta/tests/api/test_v2_api_permissions.py',
        'meta/tests/core/test_migration_declaration_chain.py',
        'meta/tests/import_export/test_export_pagination_and_options.py',
        'meta/tests/service/governance/test_feature_flag_targeting.py',
        'meta/tests/service/inventory/test_inventory_adjustment_service.py',
        'meta/tests/service/package/test_release_flag_runtime.py',
        'meta/tests/service/reservation/test_reservation_single_writer.py',
        'meta/tests/service/sales/test_sales_return_lifecycle.py',
        'meta/tests/service/serial/test_serial_adjustment_count_posting.py',
        'meta/tests/service/sorting/test_sorting_computed_api.py',
        'meta/tests/service/structured/test_structured_logger_integration.py',
        'meta/tests/service/task/test_task_group_service.py',
        'meta/tests/unit/test_runtime_view_config_engine.py',
        # P2 第六十二批 双绿纳入（20）
        'meta/tests/service/computed/test_computed_field_robustness.py',
        'meta/tests/service/field/test_field_controls.py',
        'meta/tests/api/test_date_format_api.py',
        'meta/tests/service/sorting/test_sorting_computed_fields.py',
        'meta/tests/api/test_rule_ops_api.py',
        'meta/tests/api/test_rule_custom_field_api.py',
        'meta/tests/service/app/test_app_startup_contracts.py',
        'meta/tests/service/permission/test_permission_set_v1_cleanup.py',
        'meta/tests/service/role/test_role_v1_cleanup.py',
        'meta/tests/api/test_user_management_all.py',
        'meta/tests/unit/test_menu_auto_generator.py',
        'meta/tests/service/annotation/test_annotation_metadata_driven.py',
        'meta/tests/api/test_org_api_extended.py',
        'meta/tests/api/test_intent_api.py',
        'meta/tests/unit/test_data_permission_generator.py',
        'meta/tests/service/membership/test_membership_projection.py',
        'meta/tests/service/task/test_task_inbox_all.py',
        'meta/tests/service/pricing/test_pricing_condition_guards.py',
        'meta/tests/service/quality/test_quality_case_action_sync.py',
        'meta/tests/service/hcm/test_hcm_core_enums.py',
        # P2 第六十三批 双绿纳入（14）
        'meta/tests/api/test_skill_metadata_contract.py',
        'meta/tests/service/2026/test_2026_08_28_backend_dual_track.py',
        'meta/tests/service/attachment/test_attachment_metadata_ssot.py',
        'meta/tests/service/attachment/test_attachment_tenant_scope.py',
        'meta/tests/service/bo/test_bo_message_recording.py',
        'meta/tests/service/delivery/test_delivery_discrepancy_config.py',
        'meta/tests/service/notification/test_notification_p2_guards.py',
        'meta/tests/service/schema/test_drift_and_table_naming.py',
        'meta/tests/service/sourcing/test_sourcing_permission_normalization.py',
        'meta/tests/service/sourcing/test_sourcing_rule_seeds.py',
        'meta/tests/service/v007/test_v007_42_heartbeat.py',
        'meta/tests/service/work_order/test_work_order_operation_trace.py',
        'meta/tests/unit/test_l18_meta_policy.py',
        'meta/tests/service/signature/test_signature_model.py',
        # P2 第六十四批 双绿纳入（18）
        'meta/tests/_consolidated/test_p1_custom_domains.py',
        'meta/tests/service/dimension/test_dimension_aware_filtering.py',
        'meta/tests/service/serial/test_serial_write_ssot.py',
        'meta/tests/service/work/test_work_definition_sequence_schema.py',
        'meta/tests/service/assignment/test_assignment_permission_grant.py',
        'meta/tests/service/inventory/test_inventory_segment_migration.py',
        'meta/tests/api/test_skill_api.py',
        'meta/tests/service/signature/test_signature_target_writeback.py',
        'meta/tests/service/signature/test_signature_create_entry.py',
        'meta/tests/service/interceptor/test_interceptor_phase2_hook.py',
        'meta/tests/core/test_fulfillment_source_profile.py',
        'meta/tests/service/archive/test_archive_change_events.py',
        'meta/tests/service/audit/test_audit_platform_routing.py',
        'meta/tests/service/item/test_item_barcode_service.py',
        'meta/tests/service/real/test_real_data_scenario.py',
        'meta/tests/service/fulfillment/test_shipment_advice.py',
        'meta/tests/service/fulfillment/test_orchestration_ssot_guards.py',
        'meta/tests/service/fulfillment/test_step_hold_dispatch.py',
        # P2 第六十五批 双绿纳入（19）
        'meta/tests/architecture/test_flag_consumer_guard.py',
        'meta/tests/tools/test_agent_knowledge.py',
        'meta/tests/core/test_effect_adapter_registry.py',
        'meta/tests/core/test_evidence_contract.py',
        'meta/tests/test_org_domain_ssot_guards.py',
        'meta/tests/unit/test_governance_observability.py',
        'meta/tests/service/employment/test_employment_assignment_model.py',
        'meta/tests/test_masterdata_enterprise_mdm.py',
        'meta/tests/test_org_domain_adjustment_metadata.py',
        'meta/tests/test_org_domain_metadata.py',
        'meta/tests/test_org_domain_role_position_metadata.py',
        'meta/tests/tools/test_masterdata_confirmations.py',
        'meta/tests/service/org/test_org_domain_permission_regression.py',
        'meta/tests/service/self/test_self_service_document_registry.py',
        'meta/tests/service/signature/test_signature_api_list.py',
        'meta/tests/service/signature/test_signature_events_api.py',
        'meta/tests/test_org_domain_permissions.py',
        'meta/tests/tools/test_governance_ops_inspect.py',
        'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py',
        # P2 第六十六批 双绿纳入（13）
        'meta/tests/api/test_governance_flag_api.py',
        'meta/tests/tools/test_masterdata_ops_check.py',
        'meta/tests/test_masterdata_enterprise_boundaries.py',
        'meta/tests/api/test_meta_api.py',
        'meta/tests/core/test_effect_contract.py',
        'meta/tests/api/test_supplier_compare_api.py',
        'meta/tests/api/test_rf_telemetry_api.py',
        'meta/tests/omni/test_omni_task_kind_extension.py',
        'meta/tests/service/menu/test_menu_seed_fields.py',
        'meta/tests/service/self/test_self_service_seed.py',
        'meta/tests/service/signature/test_signature_expiry_job.py',
        'meta/tests/test_masterdata_enterprise_validation.py',
        'meta/tests/tools/test_quality_gate_seed.py',
        # P2 第六十七批 双绿纳入（20）
        'meta/tests/migrations/test_v640__feature_flag_targeting_rules.py',
        'meta/tests/migrations/test_v667__agent_governance_tables.py',
        'meta/tests/migrations/test_v631_feature_flag_overrides.py',
        'meta/tests/migrations/test_v666__package_registry_tables.py',
        'meta/tests/migrations/test_v351_collab_identity_alias.py',
        'meta/tests/migrations/test_v605_v606_decision_tables.py',
        'meta/tests/migrations/test_v352_seed_mdm_permissions.py',
        'meta/tests/migrations/test_v671__execution_ref_and_receipts.py',
        'meta/tests/migrations/test_v567_retail_promotion_approval.py',
        'meta/tests/migrations/test_v637__fleet_rollout_tables.py',
        'meta/tests/migrations/test_v629_seed_deployments.py',
        'meta/tests/migrations/test_v547_benefit_action_permissions.py',
        'meta/tests/migrations/test_v634__approval_policy_tables.py',
        'meta/tests/migrations/test_v531_hcm_piece_rate_warning.py',
        'meta/tests/migrations/test_v630_extension_package_installations.py',
        'meta/tests/migrations/test_task_kind_profile_mobile_migration.py',
        'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py',
        'meta/tests/migrations/test_v503_auto_menu_duplicate.py',
        'meta/tests/integration/test_migration_v295_fulfillment_closed.py',
        'meta/tests/migrations/test_vendor_account_match_mode_column.py',
        # P2 第六十八批 双绿纳入（20）
        'meta/tests/migrations/test_v577_retail_member_index.py',
        'meta/tests/migrations/test_wms_count_mobile_migration.py',
        'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py',
        'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py',
        'meta/tests/migrations/test_v530_hcm_piece_rate_retro_of_id.py',
        'meta/tests/migrations/test_wms_service_visit_offline_migration.py',
        'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py',
        'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py',
        'meta/tests/migrations/test_v502_hcm_menu_cleanup.py',
        'meta/tests/migrations/test_v563_hcm_recruiting_types.py',
        'meta/tests/migrations/test_v559_schema_lint_enum_seed.py',
        'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py',
        'meta/tests/migrations/test_asset_operation_kind_migration.py',
        'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py',
        'meta/tests/unit/test_pii_access_audit_migration.py',
        'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py',
        'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py',
        'meta/tests/migrations/test_v537_hcm_payroll_item.py',
        'meta/tests/migrations/test_document_extraction_migration.py',
        'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py',
        # P2 第六十九批 双绿纳入（100）
        'meta/tests/migrations/test_v571_hr_helpdesk_jobs.py',
        'meta/tests/migrations/test_v562_hcm_recruiting_jobs.py',
        'meta/tests/migrations/test_hcm_accrual_job_definitions_migration.py',
        'meta/tests/migrations/test_v534_hcm_social_insurance_city.py',
        'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py',
        'meta/tests/migrations/test_v527_hcm_piece_ot_premium_item_code.py',
        'meta/tests/migrations/test_v542_hcm_piece_retro_item_code.py',
        'meta/tests/migrations/test_v568_retail_transactions.py',
        'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py',
        'meta/tests/migrations/test_v497_hcm_attendance_punch_origin.py',
        'meta/tests/migrations/test_v565_store_inventory_works.py',
        'meta/tests/migrations/test_v526_hcm_piece_rate_metadata_base.py',
        'meta/tests/migrations/test_supplier_uninvoiced_ledger_menu.py',
        'meta/tests/service/sourcing/test_sourcing_permission_retirement.py',
        'meta/tests/migrations/test_v495_fulfillment_source_fields.py',
        'meta/tests/migrations/test_v604_finance_expense_p1.py',
        'meta/tests/migrations/test_v538_hcm_payroll_period.py',
        'meta/tests/migrations/test_v598_retail_offline.py',
        'meta/tests/service/edge/test_edge_offline_queue.py',
        'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py',
        'meta/tests/migrations/test_v501_hcm_menu.py',
        'meta/tests/migrations/test_equipment_runtime_p1_migration.py',
        'meta/tests/migrations/test_v603_finance_expense_control.py',
        'meta/tests/migrations/test_v494_hcm_time_sync.py',
        'meta/tests/migrations/test_grir_accrual_run_v413.py',
        'meta/tests/migrations/test_v633__change_control_tables.py',
        'meta/tests/migrations/test_v546_benefit_menu.py',
        'meta/tests/service/confirmation/test_confirmation_token.py',
        'meta/tests/tools/test_trigger_gates.py',
        'meta/tests/migrations/test_v576_retail_return_inventory_align.py',
        'meta/tests/migrations/test_v623_hcm_labor_master_data_p1.py',
        'meta/tests/tools/test_masterdata_lint.py',
        'meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py',
        'meta/tests/migrations/test_v493_service_progress_payment.py',
        'meta/tests/migrations/test_v570_store_day_close.py',
        'meta/tests/migrations/test_v566_pricing_promotion.py',
        'meta/tests/service/seeds/test_seeds_consignment.py',
        'meta/tests/migrations/test_v599_hcm_skills_metadata.py',
        'meta/tests/service/v007/test_v007_41_l0_write_in_tx.py',
        'meta/tests/service/consignment/test_consignment_migration.py',
        'meta/tests/migrations/test_v625_scm_sales_master_data_p1.py',
        'meta/tests/service/v103/test_v103_calendar_momp.py',
        'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py',
        'meta/tests/service/archive/test_archive_audit_logs.py',
        'meta/tests/migrations/test_v558_hcm_recruiting.py',
        'meta/tests/service/transfer/test_transfer_order_schema.py',
        'meta/tests/service/org/test_org_member_schema_migration.py',
        'meta/tests/service/security/test_security_member_exception.py',
        'meta/tests/service/db/test_db_integrity_check.py',
        'meta/tests/service/hu/test_hu_momp.py',
        'meta/tests/service/dimension/test_dimension_tree_endpoint.py',
        'meta/tests/service/purchase/test_purchase_contract_doc_flow.py',
        'meta/tests/service/resource/test_resource_availability_schema.py',
        'meta/tests/migrations/test_sales_uninvoiced_view_v420.py',
        'meta/tests/service/skill/test_skill_resource_backfill.py',
        'meta/tests/service/resource/test_resource_domain_migration.py',
        'meta/tests/migrations/test_v415_device_integration.py',
        'meta/tests/migrations/test_v548_hcm_payroll_result.py',
        'meta/tests/test_org_domain_hierarchy_metadata.py',
        'meta/tests/migrations/test_v545_hcm_benefits_p0.py',
        'meta/tests/migrations/test_v622_hcm_labor_master_data_p0.py',
        'meta/tests/service/resource/test_resource_availability_migration.py',
        'meta/tests/service/org/test_org_domain_typing.py',
        'meta/tests/tools/test_gate_readiness.py',
        'meta/tests/migrations/test_v575_retail_returns.py',
        'meta/tests/service/employee/test_employee_migration.py',
        'meta/tests/service/intent/test_intent_scope_adapter.py',
        'meta/tests/service/shipment/test_shipment_issue_doc_flow.py',
        'meta/tests/test_concurrent_operations.py',
        'meta/tests/test_org_domain_config.py',
        'meta/tests/service/resource/test_resource_domain_p2b_migration.py',
        'meta/tests/service/v007/test_v007_52_materialization_ssot.py',
        'meta/tests/service/strategic/test_strategic_contract_migrations.py',
        'meta/tests/service/rule/test_rule_m10c_rule_ops.py',
        'meta/tests/service/inventory/test_inventory_adjustment_schema.py',
        'meta/tests/service/permission/test_permission_migration_p3.py',
        'meta/tests/service/project/test_project_labor_view.py',
        'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py',
        'meta/tests/service/package/test_master_data_seed_service.py',
        'meta/tests/service/v007/test_v007_41_safe_connect.py',
        'meta/tests/service/audit/test_audit_fk_batch_query_v361.py',
        'meta/tests/service/pricing/test_pricing_p2_schemas.py',
        'meta/tests/service/permission/test_permission_cache_perf.py',
        'meta/tests/service/v007/test_v007_51_materialized_updated_at.py',
        'meta/tests/unit/test_business_key_resolver.py',
        'meta/tests/test_employee_schema.py',
        'meta/tests/service/v007/test_v007_50_audit_union_view.py',
        'meta/tests/service/project/test_project_structure_baseline.py',
        'meta/tests/service/org/test_org_domain_legal_entity.py',
        'meta/tests/service/doc_flow/test_doc_conversion_contract.py',
        'meta/tests/service/production/test_production_version_schema.py',
        'meta/tests/test_mes_masterdata_followup.py',
        'meta/tests/service/governance/test_effect_execution_service.py',
        'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py',
        'meta/tests/service/pricing/test_pricing_seed.py',
        'meta/tests/service/project/test_project_g15_guards.py',
        'meta/tests/service/migration/test_migration_runtime_all.py',
        'meta/tests/tools/test_masterdata_meta_gate.py',
        'meta/tests/service/project/test_project_p15.py',
        'meta/tests/service/batches/test_batches.py',
        # P2 第七十批 双绿纳入（30）
        'meta/tests/test_org_management_multiview_contract.py',
        'meta/tests/service/project/test_project_p2b1.py',
        'meta/tests/service/work/test_work_definition_sequence_graph.py',
        'meta/tests/service/signature/test_signature_sign_page.py',
        'meta/tests/service/permission/test_permission_unified_semantic.py',
        'meta/tests/service/fulfillment/test_fulfillment_orchestration_metadata.py',
        'meta/tests/service/permission/test_permission_system_comparator.py',
        'meta/tests/service/change/test_change_notification_integration.py',
        'meta/tests/omni/test_omni_cs_case_metadata.py',
        'meta/tests/service/fulfillment/test_orchestration_change.py',
        'meta/tests/service/inventory/test_inventory_aging.py',
        'meta/tests/service/message/test_message_center_retry.py',
        'meta/tests/service/schema/test_schema_single_source.py',
        'meta/tests/service/purchase/test_supplier_item_info.py',
        'meta/tests/service/rule/test_rule_m9a_variant_resolution.py',
        'meta/tests/service/auth/test_auth_permission.py',
        'meta/tests/service/pricing/test_pricing_determination_service.py',
        'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py',
        'meta/tests/service/write/test_write_scope_phase2_hook.py',
        'meta/tests/omni/test_cs_actions.py',
        'meta/tests/architecture/test_quality_permission_menu_single_source.py',
        'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py',
        'meta/tests/service/audit/test_audit_handlers_comprehensive.py',
        'meta/tests/service/permission/test_permission_migration_p44.py',
        'meta/tests/service/f4/test_f4_calendar.py',
        'meta/tests/service/effective/test_effective_intents.py',
        'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py',
        'meta/tests/service/platform/test_platform_common_all.py',
        'meta/tests/service/job/test_job_ledger_all.py',
        'meta/tests/api/test_unified_permission_api.py',
        # P2 第七十一批 双绿纳入（30）
        'meta/tests/service/doc_flow/test_doc_flow_rule_metadata_guard.py',
        'meta/tests/service/doc_flow/test_doc_flow_rule_validation.py',
        'meta/tests/service/doc_flow/test_doc_flow_rule_seed.py',
        'meta/tests/service/signature/test_signature_ui_actions.py',
        'meta/tests/service/pii/test_pii_backfill.py',
        'meta/tests/service/signature/test_signature_document_preview.py',
        'meta/tests/service/per/test_per_app_migration_runner_probe.py',
        'meta/tests/api/test_public_verify_api.py',
        'meta/tests/service/message/test_message_occurrences.py',
        'meta/tests/service/signature/test_signature_callback.py',
        'meta/tests/service/transaction/test_transaction_advanced.py',
        'meta/tests/service/integration/test_integration_route_delivery.py',
        'meta/tests/service/multi/test_multi_db_isolation.py',
        'meta/tests/service/change/test_change_event_interceptor.py',
        'meta/tests/service/transaction/test_transaction_basic.py',
        'meta/tests/service/signature/test_signature_poll.py',
        'meta/tests/api/test_access_audit_api.py',
        'meta/tests/service/signature/test_signature_draft_import.py',
        'meta/tests/unit/test_doc_flow_action_executor.py',
        'meta/tests/service/signature/test_signature_fail_action.py',
        'meta/tests/service/contract/test_contract_clause_rule_service.py',
        'meta/tests/service/audit/test_audit_retention.py',
        'meta/tests/service/message/test_message_center_inbox.py',
        'meta/tests/service/pricing/test_pricing_chain_contracts.py',
        'meta/tests/service/collab/test_collab_hold.py',
        'meta/tests/service/object/test_object_owd.py',
        'meta/tests/service/single/test_single_point_trace.py',
        'meta/tests/service/app/test_app_installer.py',
        'meta/tests/service/attachment/test_attachment.py',
        'meta/tests/service/datasource/test_datasource_cache.py',
        # P2 第七十二批 双绿纳入（30）
        'meta/tests/service/billing/test_billing_due_list.py',
        'meta/tests/api/test_doc_flow_workbench_api.py',
        'meta/tests/service/ac008/test_ac008_cartesion.py',
        'meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py',
        'meta/tests/service/import/test_import_with_parent_resolution.py',
        'meta/tests/service/signature/test_signature_evidence.py',
        'meta/tests/service/pricing/test_pricing_customer_group_key.py',
        'meta/tests/unit/test_bo_action_executor.py',
        'meta/tests/service/task/test_task_scheduler.py',
        'meta/tests/service/pricing/test_pricing_discount.py',
        'meta/tests/service/sales/test_sales_order_exchange_rate_conversion.py',
        'meta/tests/service/merge/test_merge_manual_intents.py',
        'meta/tests/service/key/test_key_template_all.py',
        'meta/tests/api/test_audit_api.py',
        'meta/tests/service/migration/test_migration_framework_all.py',
        'meta/tests/service/foreign/test_foreign_key_resolution.py',
        'meta/tests/service/menu/test_menu_reverse_derivation.py',
        'meta/tests/bo/test_hierarchy_bo.py',
        'meta/tests/service/object/test_object_adaptation_role.py',
        'meta/tests/service/notification/test_notification_rule_all.py',
        'meta/tests/service/phase2/test_phase2_integration.py',
        'meta/tests/service/type/test_type_definition_tenant.py',
        'meta/tests/service/governance/test_change_control_service.py',
        'meta/tests/service/org/test_org_hierarchy_service.py',
        'meta/tests/service/batch/test_batch_selection_policy.py',
        'meta/tests/service/queryservice/test_queryservice_dataperm.py',
        'meta/tests/service/derivation/test_derivation_pipeline.py',
        'meta/tests/service/wave1/test_wave1_master_data_schema.py',
        'meta/tests/service/serial/test_serial_number_all.py',
        'meta/tests/service/collab/test_collab_receiver.py',
        # P2 第七十三批 双绿纳入（30）
        'meta/tests/api/test_doc_flow_metrics_api.py',
        'meta/tests/api/test_org_structure_api.py',
        'meta/tests/auth/test_auth_services.py',
        'meta/tests/service/annotation/test_annotation_import.py',
        'meta/tests/service/audit/test_audit_change_set.py',
        'meta/tests/service/audit/test_audit_hash_chain.py',
        'meta/tests/service/audit/test_audit_log_3bugs_fix.py',
        'meta/tests/service/audit/test_audit_logger.py',
        'meta/tests/service/audit/test_audit_service_comprehensive.py',
        'meta/tests/service/connection/test_connection_pool.py',
        'meta/tests/service/doc_flow/test_doc_flow_identity_append.py',
        'meta/tests/service/doc_flow/test_doc_flow_metrics.py',
        'meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py',
        'meta/tests/service/doc_flow/test_doc_flow_rule_s9_fields.py',
        'meta/tests/service/doc_flow/test_doc_flow_runtime_hooks.py',
        'meta/tests/service/doc_flow/test_doc_flow_s9_b1_b3.py',
        'meta/tests/service/doc_flow/test_doc_flow_strategies.py',
        'meta/tests/service/expense/test_expense_ex02_approval_flow.py',
        'meta/tests/service/expense/test_expense_ex08_verification_governance.py',
        'meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py',
        'meta/tests/service/ops/test_ops_server.py',
        'meta/tests/service/party/test_party_address_migration.py',
        'meta/tests/service/rule/test_rule_model_bundle.py',
        'meta/tests/service/sales/test_sales_master_migration.py',
        'meta/tests/service/seeds/test_quality_master_seed.py',
        'meta/tests/omni/test_cs_workbench.py',
        'meta/tests/service/territory/test_territory_account_assignment.py',
        'meta/tests/service/type/test_type_definition.py',
        'meta/tests/service/v/test_v_audit_split_double.py',
        'meta/tests/unit/test_derivation_executor.py',
        # P2 第七十四批 双绿纳入（6）
        'meta/tests/service/doc_flow/test_doc_flow_cross_boundary_guard.py',
        'meta/tests/service/hcm/test_position_hierarchy.py',
        'meta/tests/service/org/test_org_adjustment.py',
        'meta/tests/service/org/test_org_domain_action_wiring.py',
        'meta/tests/service/org/test_org_role_assignment.py',
        'meta/tests/service/work_order/test_work_order_service.py',
        # P2 第七十五批 双绿纳入（2）
        'meta/tests/api/test_database_api.py',
        'meta/tests/api/test_allocation_api.py',
        # P2 第七十六批 双绿纳入（4）
        'meta/tests/test_masterdata_enterprise_gates.py',
        'meta/tests/test_masterdata_enterprise_registry.py',
        'meta/tests/core/test_masterdata_declarations_b1.py',
        'meta/tests/service/security/test_security_improvements.py',
        # P2 第七十七批 双绿纳入（2）
        'meta/tests/_consolidated/test_p0_other_domains.py',
        'meta/tests/service/doc_flow/test_doc_flow_s9_write_paths.py',
        # P2 第八十三批 双绿纳入（2）
        'meta/tests/core/test_tenant_declarations_wp4.py',
        'meta/tests/service/tenant/test_tenant_classification_single_source.py',
        # P2 第八十四批 双绿纳入（2）
        'meta/tests/omni/test_omni_cancel_rules.py',
        'meta/tests/service/tenant/test_tenant_guard_strict.py',
        # P2 第八十五批 双绿纳入（16）
        'meta/tests/tools/test_transaction_baseline_review.py',
        'meta/tests/tools/test_agent_done.py',
        'meta/tests/tools/test_transaction_service_bindings.py',
        'meta/tests/tools/test_governance_naming_boundaries.py',
        'meta/tests/declaration/test_service_transition_parity.py',
        'meta/tests/service/expense/test_expense_ex05_metadata_bindings.py',
        'meta/tests/tools/test_transaction_config.py',
        'meta/tests/tools/test_masterdata_onboard.py',
        'meta/tests/service/menu/test_menu_platform_ops_jobs.py',
        'meta/tests/service/expense/test_expense_ssot_contract.py',
        'meta/tests/declaration/test_ssot_g2_identity_replay.py',
        'meta/tests/declaration/test_ssot_g1_metadata_keys.py',
        'meta/tests/tools/test_transaction_lint.py',
        'meta/tests/declaration/test_masterdata_target_p0.py',
        'meta/tests/architecture/test_rule_governance_guards.py',
        'meta/tests/architecture/test_rule_execution_guards.py',
        # P2 第八十六批 双绿纳入（4）
        'meta/tests/declaration/test_masterdata_target_contract.py',
        'meta/tests/ecommerce/test_ecommerce_p1_gate.py',
        'meta/tests/core/test_fx_resolver_ssot.py',
        'meta/tests/core/test_tax_rate_resolver_ssot.py',
        # P2 第八十七批 试跑
        'meta/tests/service/performance/test_performance_competency_gap.py',
        'meta/tests/api/test_performance_metadata_contract.py',
        'meta/tests/core/test_masterdata_guards_b1.py',
        'meta/tests/service/tenant/test_tenant_bo_isolation_matrix.py',
        'meta/tests/service/tenant/test_tenant_numbering_docflow_isolation.py',
        'meta/tests/core/test_master_data_tenant_isolation.py',
        # P2 第八十八批 纳入（2）
        'meta/tests/service/transport/test_transport_rule_model.py',
        'meta/tests/service/inventory/test_inventory_reservation_service.py',
        # P2 第八十九批 纳入（13）
        'meta/tests/service/measurement/test_measurement_reverse.py',
        'meta/tests/service/non/test_non_move_execution.py',
        'meta/tests/service/pack/test_pack_spec_execution.py',
        'meta/tests/service/task/test_task_exception_case.py',
        'meta/tests/service/task/test_task_query_board_all.py',
        'meta/tests/service/transport/test_transport_execution.py',
        'meta/tests/service/wave/test_wave_allocation_service.py',
        'meta/tests/service/wms/test_wms_dg_storage.py',
        'meta/tests/service/wms/test_wms_mobile_api.py',
        'meta/tests/service/work/test_masterdata_wiring.py',
        'meta/tests/service/work/test_work_execution_d_series.py',
        'meta/tests/service/work/test_work_execution_service.py',
        'meta/tests/api/test_wms_task_confirm_api.py',
        # P2 第九十批 纳入（11）
        'meta/tests/core/test_tenancy_policy_contract.py',
        'meta/tests/service/report/test_report_view_config.py',
        'meta/tests/test_utils.py',
        'meta/tests/service/user/test_user_scenario_exact.py',
        'meta/tests/tools/test_governance_core.py',
        'meta/tests/service/customer_credit/test_metadata_contract.py',
        'meta/tests/declaration/test_relation_contract.py',
        'meta/tests/declaration/test_metadata_model_lint.py',
        'meta/tests/tools/test_transaction_meta_gate.py',
        'meta/tests/service/diagnose/test_diagnose_domain_list.py',
        'meta/tests/service/bo/test_bo_transaction_lock.py',
        # P2 第九十一批 纳入（4）
        'meta/tests/core/test_identity_contract.py',
        'meta/tests/service/detail/test_detail_and_batch.py',
        'meta/tests/declaration/test_item_location_alignment.py',
        'meta/tests/service/quality/test_equipment_calibration.py',
        # P2 第九十二批 纳入（2）
        'meta/tests/service/quality/test_sampling_plan_aql.py',
        'meta/tests/test_import_export_structure_api.py',
        # P2 第九十三批 纳入（8）
        'meta/tests/ecommerce/test_channel_waybill_service.py',
        'meta/tests/service/tenant/test_tenant_isolation_matrix.py',
        'meta/tests/declaration/test_relation_contract_enforcement.py',
        'meta/tests/service/task/test_task_event_schema_all.py',
        'meta/tests/service/quality/test_quality_master_enablement.py',
        'meta/tests/service/scheduled/test_scheduled_task_handlers.py',
        'meta/tests/service/task/test_task_ledger_migrate_all.py',
        'meta/tests/service/sales/test_sales_order_line_all.py',
        # P2 第九十四批 纳入（11）
        'meta/tests/service/tenant/test_enrichment_engine_tenant.py',
        'meta/tests/declaration/test_state_machine_contract.py',
        'meta/tests/declaration/test_state_machine_single_source.py',
        'meta/tests/declaration/test_org_scope_declarations.py',
        'meta/tests/service/asset/test_asset_warranty_retire_hint.py',
        'meta/tests/architecture/test_state_transition_parity.py',
        'meta/tests/declaration/test_ssot_lint.py',
        'meta/tests/declaration/test_org_relation_alignment.py',
        'meta/tests/service/tenant/test_tenant_blindspots.py',
        'meta/tests/service/migration/test_migration_data_adapter.py',
        'meta/tests/service/import/test_import_behavior_lock.py',
        # P2 第九十五批 纳入（11）
        'meta/tests/service/doc_flow/test_doc_flow_reconcile.py',
        'meta/tests/service/doc_flow/test_doc_flow_workbench_contract.py',
        'meta/tests/declaration/test_doc_flow_rules_catalog.py',
        'meta/tests/service/contract/test_contract_clause_rule_config.py',
        'meta/tests/service/freight/test_doc_flow_pilot_freight_parity.py',
        'meta/tests/service/service/test_service_invoice_p2c.py',
        'meta/tests/integration/test_sales_quotation_flow.py',
        'meta/tests/service/freight/test_freight_order_p2b.py',
        'meta/tests/service/mto/test_mto_fulfillment_entrypoints_p2f.py',
        'meta/tests/service/platform/test_platform_common_app_build.py',
        'meta/tests/service/sales/test_sales_quotation_controls_all.py',
        # P2 第九十六批 纳入（11）
        'meta/tests/tools/test_transaction_core_flow_drill.py',
        'meta/tests/tools/test_transaction_health.py',
        'meta/tests/tools/test_transaction_health_collectors.py',
        'meta/tests/service/pricing/test_pricing_chain_seed.py',
        'meta/tests/service/test_masterdata_snapshot_contract.py',
        'meta/tests/test_optimizer.py',
        'meta/tests/unit/test_engineering_change.py',
        'meta/tests/service/governance/test_agent_governance_service.py',
        'meta/tests/service/division/test_division_master.py',
        'meta/tests/service/quality/test_equipment_calibration_gate.py',
        'meta/tests/service/org/test_org_dimension_contracts.py',
        # P2 第九十七批 纳入（11）
        'meta/tests/service/doc_flow/test_doc_flow_form_services.py',
        'meta/tests/declaration/test_approval_handlers_factory.py',
        'meta/tests/declaration/test_validation_guards_registry.py',
        'meta/tests/declaration/test_state_catalog_and_codes.py',
        'meta/tests/service/rule/test_rule_m9a_variant.py',
        'meta/tests/api/test_rule_center_crud.py',
        'meta/tests/service/change/test_change_request_service.py',
        'meta/tests/service/asset/test_asset_lifecycle_service.py',
        'meta/tests/service/audit/test_audit_parent_object_and_extract.py',
        'meta/tests/ecommerce/test_channel_order_change_service.py',
        'meta/tests/service/user/test_user_create_must_change_password_regression.py',
        # P2 第九十八批（12）
        'meta/tests/architecture/test_schema_lint_enum_truth.py',
        'meta/tests/architecture/test_event_write_entry_guard.py',
        'meta/tests/unit/test_event_contract.py',
        'meta/tests/architecture/test_ptom_gate.py',
        'meta/tests/architecture/test_approval_projection_guard.py',
        'meta/tests/architecture/test_object_contract_guard.py',
        'meta/tests/declaration/test_field_policy_consistency.py',
        'meta/tests/core/test_field_policy_engine_parity.py',
        'meta/tests/integration/test_schema_migration_drift.py',
        'meta/tests/service/extraction/test_extraction_draft.py',
        'meta/tests/service/extraction/test_extraction_core_all.py',
        'meta/tests/service/extraction/test_extraction_pipeline_all.py',
        # P2 第九十九批 （11）
        'meta/tests/architecture/test_ptom_object_boundary_guard.py',
        'meta/tests/unit/test_task_kind_group_type_check.py',
        'meta/tests/unit/test_child_task_lineage.py',
        'meta/tests/service/rebate/test_rebate_settlement_service.py',
        'meta/tests/service/org/test_org_service_all.py',
        'meta/tests/service/task/test_task_sla_hold_all.py',
        'meta/tests/service/routing/test_routing_p4b.py',
        'meta/tests/service/doc_flow/test_doc_flow_batch_cancel_all.py',
        'meta/tests/service/product/test_product_version_user_role_export_import.py',
        'meta/tests/service/doc_flow/test_doc_flow_reversal_all.py',
        'meta/tests/api/test_self_service_api.py',
        # P2 第一百批（12）
        'meta/tests/migrations/test_rebate_disable_unimplemented_fulfillment_options.py',
        'meta/tests/migrations/test_hcm_gray_menu_activation_migration.py',
        'meta/tests/migrations/test_platform_exception_retry_params_migration.py',
        'meta/tests/migrations/test_v560_store_foundation.py',
        'meta/tests/migrations/test_hcm_gray_menu_repair_migration.py',
        'meta/tests/migrations/test_hcm_absence_accrual_jobs_migration.py',
        'meta/tests/migrations/test_rebate_accrual_calendar_migration.py',
        'meta/tests/migrations/test_v684_v685_reverse_migration.py',
        'meta/tests/migrations/test_supplier_uninvoiced_view_v412.py',
        'meta/tests/migrations/test_v693_task_kind_cleanup.py',
        'meta/tests/service/rule/test_decision_config_publish.py',
        'meta/tests/declaration/test_confirmation_delegation.py',
        # P2 第一百零一批（13）
        'meta/tests/migrations/test_migration_idempotency_matrix.py',
        'meta/tests/migrations/test_billing_plan_migration_v478.py',
        'meta/tests/service/print/test_print_template_all.py',
        'meta/tests/service/work/test_mes_execution_followup.py',
        'meta/tests/service/inventory/test_inventory_issue_service.py',
        'meta/tests/service/sales/test_sales_order_header_snapshot.py',
        'meta/tests/test_masterdata_wms_followup.py',
        'meta/tests/service/migration/test_migration_v23x_all.py',
        'meta/tests/service/migration/test_migration_v243_v248_all.py',
        'meta/tests/service/migration/test_migration_v300s_all.py',
        'meta/tests/service/project/test_project_p1.py',
        'meta/tests/service/doc_flow/test_doc_flow.py',
        'meta/tests/api/test_rule_simulate_api.py',
        # P2 第一百零二批（2026-12-25）：SQLite 直连套件整文件登记（4 文件）。
        # 根因：sqlite3.connect / get_data_source('sqlite') / PRAGMA / app 全量
        # init_services 直连副本库，无法在 PG 后端运行；明细见 SQLITE_ONLY_TESTS。
        'meta/tests/service/bo/test_bo_audit_log_enrich.py',
        'meta/tests/service/automation/test_automation_task_service.py',
        'meta/tests/service/app/test_app_table_name_collision_probe.py',
        'meta/tests/migrations/test_e2e_real_archive.py',
        # P2 第一百零三批（2026-12-26）：SQLite 直连套件整文件登记（11 文件）。
        # 根因：sqlite3.connect / get_data_source('sqlite') / copy_sqlite_file 模板库
        # 直连 SQLite 副本库，无法在 PG 后端运行；明细见 SQLITE_ONLY_TESTS。
        'meta/tests/api/test_pii_reveal_all.py',
        'meta/tests/api/test_rule_center_api.py',
        'meta/tests/e2e/test_e2e_tree_to_list.py',
        'meta/tests/omni/test_omni_after_sale_p0.py',
        'meta/tests/performance/test_concurrent_load.py',
        'meta/tests/performance/test_index_effectiveness.py',
        'meta/tests/service/enrichment/test_enrichment_and_search.py',
        'meta/tests/service/expense/test_platformization_p1.py',
        'meta/tests/service/party/test_party_group_wiring.py',
        'meta/tests/service/party/test_party_status_wiring.py',
        'meta/tests/service/request/test_request_data_source_binding.py',
        # P2 第一百零四批（2026-12-26）：SQLite 直连套件整文件登记（7 文件）。
        # 根因：sqlite3.connect / 临时 .db 文件 + api 模块 SQLite 内部建表 / 迁移
        # migrate(db_path) 直连 SQLite 副本库，无法在 PG 后端运行；明细见 SQLITE_ONLY_TESTS。
        'meta/tests/migrations/test_supplier_uninvoiced_open_line_view.py',
        'meta/tests/migrations/test_supplier_uninvoiced_view.py',
        'meta/tests/e2e/test_browser_e2e.py',
        'meta/tests/e2e/test_filter_e2e.py',
        'meta/tests/e2e/test_write_scope_e2e.py',
        'meta/tests/service/employee/test_employee_self_service_service.py',
        'meta/tests/test_tm_masterdata_followup.py',
        # P2 第一百零五批（2026-12-26）：SQLite 直连迁移/告警服务套件整文件登记（3 文件）。
        # 根因：sqlite3.connect 直连 tmp_path 临时库 + 迁移 migrate(db_path) / AlertEventService
        # 手写 SQLite fixture 表，无法在 PG 后端运行；明细见 SQLITE_ONLY_TESTS。
        'meta/tests/migrations/test_v694_alert_event_metadata.py',
        'meta/tests/migrations/test_v695_journey_template_and_alert_backfill.py',
        'meta/tests/migrations/test_v696_task_kind_channel_alert_retire.py',
        'meta/tests/migrations/test_v697_retire_alert_event_legacy_task_id.py',
        'meta/tests/service/alert/test_alert_event_service.py',
        # P2 第一百零六批（2026-12-26）：双后端可跑的静态守卫/桥接套件整文件登记（3 文件）。
        # 根因：纯静态扫描（AST/YAML/常量）或纯内存逻辑，不依赖 SQLite 方言；SQLite 基线 19P
        # 且 PG 终验通过（非 SQLITE_ONLY）。
        'meta/tests/architecture/test_task_derivation_guard.py',
        'meta/tests/service/alert/test_alert_metadata_guard.py',
        'meta/tests/service/journey/test_journey_bridge.py',
        # P2 第一百零七批（2026-12-26）：sqlite_pattern 池 SQLite 基线全绿候选整文件登记（1 文件）。
        # 根因：omni_fixtures.build_omni_conn 手写 SQLite DDL（AUTOINCREMENT 建表）在内存库
        # 验证售后服务流程；SQLite 基线 9P，PG 下显式 skip（明细见 SQLITE_ONLY_TESTS）。
        'meta/tests/omni/test_omni_after_sale_service.py',
        # P2 第一百零八批（2026-12-26）：plain 超时专项（17 文件）提高 TEST_STALL_TIMEOUT 单跑复判，
        # SQLite 基线 + PG 终验双绿候选整文件登记（1 文件；plain 静态守卫，无 DB 依赖）。
        # 另 4 个 SQLite 全绿文件当时 PG 终验失败（audit_logs.cascade_root_id 缺列 /
        # integer=boolean / 语句超时），已在批 109 修复并登记（见下）。
        'meta/tests/architecture/test_journey_metadata_guard.py',
        # P2 第一百零九批（2026-12-27）：批 108 遗留 4 文件 PG 侧基础设施修复后双绿登记。
        # PG 侧修复：测试 PG 运行表补 audit_logs 链列 + object_id/parent_object_id/user_id
        # 放宽 TEXT（pg_test_provider._ensure_pg_runtime_tables）；布尔比较改写正则补左边界
        # （sql_adapters._rewrite_pg_bool_compare）；print_repository JSONB variables_json
        # 归一 JSON 文本；clone_seed 克隆窗口放开 statement_timeout（_clone_admin_cursor）。
        'meta/tests/service/governance/test_governance_authorization.py',
        'meta/tests/service/governance/test_package_registry_service.py',
        'meta/tests/service/package/test_extension_package_install_runtime.py',
        'meta/tests/service/print/test_payslip_print.py',
        # P2 第一百一十批（2026-12-27）：sqlite_pattern 池超时 6 文件长超时复判。
        # 仅 health_apps_visibility 的 SQLite 基线全绿（6P）；该文件属 SQLite 文件路径契约
        # （sqlite3 backup + create_app(db_path=SQLite 文件) + runtime_apps.json 落盘），
        # PG 下显式 skip（明细见 SQLITE_ONLY_TESTS）。其余 5 文件 SQLite 基线红，未登记
        # （归因见 §11 批 110）。
        'meta/tests/service/health/test_health_apps_visibility_20260925.py',
        # PLM effectivity（2026-12-29）：解析器/API 纯内存 fake DS 可双后端跑（2 文件）；
        # v713 迁移测试（原 v698 重号改号）直连 SQLite 临时库，登记在 PG 列表但由 SQLITE_ONLY_TESTS 显式 skip。
        'meta/tests/unit/test_item_structure_effectivity_resolver.py',
        'meta/tests/api/test_item_structure_effectivity_api.py',
        'meta/tests/migrations/test_v713_add_item_structure_line_effectivity.py',
        # [P2 批 111] 批 109 SQLite 修复后待 PG 终验的 4 文件：recruiting 3 文件 PG 全绿
        # （chain_e2e 日期断言按 [:10] 归一 + PG 参考种子补 control_parameter_defs）；
        # vendor 文件直接调 SQLite 文件级迁移函数，PG 下显式 skip（见 SQLITE_ONLY_TESTS）。
        'meta/tests/service/recruiting/test_recruiting_chain_e2e.py',
        'meta/tests/service/recruiting/test_recruiting_headcount_integration.py',
        'meta/tests/service/recruiting/test_recruiting_ui_contracts.py',
        'meta/tests/service/vendor/test_vendor_invoice_freight_match_p2e.py',
        # [P2 批 112] 未归池小文件筛查（SQLite 基线全绿 + PG 终验全绿）10 文件；
        # menu_reachability 直连 SQLite meta/architecture.db（sqlite3），PG 下显式 skip
        # （见 SQLITE_ONLY_TESTS）。
        'meta/tests/declaration/test_field_policy_container_equivalence.py',
        'meta/tests/declaration/test_guard_containers_report.py',
        'meta/tests/declaration/test_status_write_ratchet.py',
        'meta/tests/declaration/test_default_rules_ratchet.py',
        'meta/tests/declaration/test_conservation_chain_annotation.py',
        'meta/tests/declaration/test_platform_action_gate.py',
        'meta/tests/declaration/test_platform_actions.py',
        'meta/tests/unit/test_status_write_guard.py',
        'meta/tests/unit/test_default_rule_pseudo_source.py',
        'meta/tests/unit/test_default_rule_trigger_mount.py',
        'meta/tests/service/menu/test_menu_reachability.py',
        'meta/tests/core/test_schema_projection.py',
        # [AIE-03 2026-12-27] consistency_gate 纯函数单测（无 DB 依赖）。
        'meta/tests/tools/test_consistency_gate.py',
        # [CRM P0 2026-12-27] rebate 单据守卫纯桩单测（无 DB 依赖）。
        'meta/tests/service/test_rebate_guard_interceptors.py',
        # [P2 批 116] 待办池复判（SQLite 基线修复转绿；整文件 SQLite 专有夹具，
        # 同步登记 SQLITE_ONLY_TESTS，PG 侧 skipped）。
        'meta/tests/api/test_device_ingest_api.py',
        'meta/tests/api/test_pii_export_api.py',
        'meta/tests/omni/test_omni_member_pos_member_ref.py',
        # [P2 批 117] 待办池复判（种子/类型域玩具表补 tenant_id / stage_no 等新列后转绿）。
        'meta/tests/service/seed/test_seed_approval.py',
        'meta/tests/service/seed/test_seed_audit.py',
        'meta/tests/service/type/test_type_seed_fields.py',
        'meta/tests/unit/test_seed_generator.py',
        # [P2 批 118] 待办池复判（collab 数据源桩补 _insert_returning_clause 钩子 + 迁移契约合并文件）。
        'meta/tests/service/collab/test_collab_source_uid.py',
        'meta/tests/service/migration/test_migrations_contracts.py',
        # [P2 批 119] 待办池复判（toy DDL 补新列 / 契约漂移修订 / 状态派生合成夹具等测试侧修复后双绿）。
        'meta/tests/service/fulfillment/test_fulfillment_templates.py',
        'meta/tests/service/quality/test_inspection_plan_binding.py',
        'meta/tests/tools/test_transaction_ops_check.py',
        'meta/tests/tools/test_transaction_review_report.py',
        'meta/tests/service/supplier/test_supplier_negotiation_all.py',
        'meta/tests/service/action/test_action_registration_ratchet.py',
        'meta/tests/service/test_activity_service.py',
        'meta/tests/service/test_crm_lead_service.py',
        'meta/tests/service/status/test_status_derivation.py',
        'meta/tests/service/test_crm_opportunity_service.py',
        'meta/tests/service/sales/test_sales_quotation_schema.py',
        'meta/tests/declaration/test_metadata_lifecycle_contract.py',
        # [SASS B0 2026-12-29] 元数据治理门禁（4 道声明规则）
        'meta/tests/declaration/test_metadata_governance.py',
        # [SASS B2 2026-12-29] 自然人联系方式单一真源（D-SS-2）
        'meta/tests/service/test_person_contact_single_source.py',
        # [SASS B3 2026-12-29] 供应商默认委外地点守卫与读路径（D-SS-3）
        'meta/tests/service/test_vendor_default_site_guard.py',
        # [SASS B4 2026-12-29] 评估域接线验收（SS-05 / D-SS-4）
        'meta/tests/service/test_evaluation_wiring.py',
        'meta/tests/service/customer/test_customer_consignment_schema.py',
        # [P2 批 120] 待办池复判（test_app_db_routing 测试侧修复：平台库回落桩
        # 改打到 `meta.core.datasource.get_platform_data_source`，原模块级
        # `_data_source` 已被 `resolve_data_source` 取代后不再参与解析）。
        'meta/tests/service/app/test_app_db_routing.py',
        'meta/tests/api/test_crm_lead_convert_api.py',
        'meta/tests/service/demand/test_demand_trace_graph.py',
        'meta/tests/service/sales/test_sales_order_expand.py',
        # [P2 批 122] 待办池复判（玩具 doc_flow_rule 夹具补新增必填字段 + 屏蔽行断言改为列值判定，SQLite 19P + PG 19P 双绿）。
        'meta/tests/service/package/test_rule_package_delivery_service.py',
        # [P2 批 123] 复盘收尾：大分支合入新增测试登记（4 个无 SQLite 依赖直接双后端可跑；
        # retail WP5 经 _AdapterCompatConnection 翻译 DDL 双后端可跑；
        # pricing WP3 为整文件 SQLite 专有，此处登记以在 PG 下显式 skip）。
        'meta/tests/service/pricing/test_pricing_amount_wp3.py',
        'meta/tests/service/retail/test_retail_amount_wp5.py',
        'meta/tests/service/sql/test_backend_plugin_contract.py',
        'meta/tests/service/sql/test_db_ops_facade.py',
        'meta/tests/service/sql/test_fake_backend_smoke.py',
        'meta/tests/unit/test_amount_types.py',
    ),

    BACKEND_SQLITE: (),
})
# 兼容别名（历史调用方/契约测试使用）
PG_READY_TEST_FILES: Tuple[str, ...] = TEST_READY_FILES[BACKEND_PG]


def ready_test_files(backend: Any) -> Tuple[str, ...]:
    """返回指定后端的就绪测试白名单；未登记后端返回空集（闸门显式 unsupported）。"""
    return TEST_READY_FILES.get(normalize_backend_name(backend), ())


# [多后端 P0-6 / D-3] sqlite-only 用例登记表：非 SQLite 后端下由 conftest 显式 skip
#（打印汇总 + skip reason，禁止静默跳过）。每项必须有 reason / removal_phase。
SQLITE_ONLY_TESTS: Tuple[Dict[str, str], ...] = (
    {
        'test': ('meta/tests/service/tenant/test_tenant_isolation.py'
                 '::test_permission_cache_manager_isolates_tenants'),
        'reason': 'PermissionCacheManager 内部用 sqlite3 :memory: 实现缓存（生产代码 SQLite 依赖）',
        'removal_phase': 'P2/M3：缓存存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py'
                 '::test_job_run_store_cross_tenant_isolated'),
        'reason': '用例自建 sqlite3 :memory: 表验证 JobRunStore（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py'
                 '::test_fulfillment_qty_materializer_cross_tenant_isolated'),
        'reason': '用例自建临时 .db 文件验证 FulfillmentQtyMaterializer（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/tenant/test_tenant_cross_tenant_boundary.py'
                 '::test_status_projection_cross_tenant_isolated'),
        'reason': '用例自建临时 .db 文件验证 status_projection（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/tenant/test_tenant_paths_all.py',
        'reason': '整文件验证 SQLiteAdapter / 原生 sqlite3 连接与 PRAGMA 探针的租户查询路径（含缓存键按库路径语义）',
        'removal_phase': 'P2/M3：按 make_ds/当前后端适配器重写查询路径与缓存探针后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/post_v2_1/audit_help/test_audit_translation.py',
        'reason': '整文件直连 meta/architecture.db（sqlite3）校验审计翻译（SQLite 专有独立库）',
        'removal_phase': 'P2/M3：改为平台 ds 查询或登记 SQLite 兼容桥后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/post_v2_1/audit_help/test_audit_tx_trace_v2_1.py',
        'reason': '整文件直连 meta/architecture.db（sqlite3 + PRAGMA table_info）校验审计事务轨迹',
        'removal_phase': 'P2/M3：改为平台 ds 查询后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/post_v2_1/audit_help/test_owner_chain_v2_1.py',
        'reason': '整文件直连 meta/architecture.db（sqlite3）校验 owner_chain',
        'removal_phase': 'P2/M3：改为平台 ds 查询后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_pii_metadata_guard.py',
        'reason': '整文件在内存 sqlite3 自建权限表并校验 sync_all 派生权限码（SQLite 专有测试写法）',
        'removal_phase': 'P2/M3：改走 make_ds/provider schema 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_tenant_config_layering_guards.py',
        'reason': '整文件在内存 sqlite3 自建租户配置表跑种子（SQLite 专有测试写法）',
        'removal_phase': 'P2/M3：改走 make_ds/db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/services/test_return_disposition_guard.py',
        'reason': '整文件依赖 memory_template_conn（sqlite 模板库复制夹具，已登记 SQLITE_ONLY_SCAFFOLDS）',
        'removal_phase': 'P2/M3：memory_template_conn 改 provider 种子/克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/services/test_vendor_invoice_match.py',
        'reason': '整文件依赖 _vendor_invoice_helpers.make_env（直接构造 SQLiteAdapter，已登记 SQLITE_ONLY_SCAFFOLDS）',
        'removal_phase': 'P2/M3：_vendor_invoice_helpers 改 db/make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/services/test_vendor_invoice_posting_policy.py',
        'reason': '整文件依赖 _vendor_invoice_helpers.make_env（直接构造 SQLiteAdapter，已登记 SQLITE_ONLY_SCAFFOLDS）',
        'removal_phase': 'P2/M3：_vendor_invoice_helpers 改 db/make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/services/test_transport_fulfillment_alignment.py',
        'reason': '整文件在内存 sqlite3 自建 v508 视图/写穿透触发器并用 PRAGMA 校验索引（SQLite 触发器方言）',
        'removal_phase': 'P2/M3：v508 视图/触发器 PG 等价实现或改由迁移装载后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/services/test_reversal_unique_indexes.py',
        'reason': '整文件调用 v505.migrate/verify(db_path)（迁移实现直连 sqlite3 + PRAGMA index_list/index_info/table_info）',
        'removal_phase': 'P2/M3：v505 迁移支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_association_engine.py',
        'reason': '整文件依赖 conftest::db_connection 手写 SQLite DDL 建 7 张关联表并分页查询（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：db_connection 依赖迁移到 make_ds/provider 后再评估移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_document_primitives.py::test_seal_provider_defaults_to_none',
        'reason': 'get_seal_provider(None) 触发 ControlParameterResolver 懒取 SQLite 平台库（get_data_source(\'sqlite\')）',
        'removal_phase': 'P2/M3：ControlParameterResolver(None) 后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/runtime/test_runtime_services_contracts.py'
                 '::TestTokenBlacklistService::test_add_and_check_blacklist'),
        'reason': 'TokenBlacklistService 生产实现经 safe_connect 直连 sqlite 文件（meta/token_blacklist.db）',
        'removal_phase': 'P2/M3：token 黑名单存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/runtime/test_runtime_services_contracts.py'
                 '::TestTokenBlacklistService::test_token_not_in_blacklist'),
        'reason': 'TokenBlacklistService 生产实现经 safe_connect 直连 sqlite 文件（meta/token_blacklist.db）',
        'removal_phase': 'P2/M3：token 黑名单存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/runtime/test_runtime_services_contracts.py'
                 '::TestTokenBlacklistService::test_expired_token_not_blacklisted'),
        'reason': 'TokenBlacklistService 生产实现经 safe_connect 直连 sqlite 文件（meta/token_blacklist.db）',
        'removal_phase': 'P2/M3：token 黑名单存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/hu/test_hu_events_all.py'
                 '::test_migration_is_idempotent_and_backfills_duplicates'),
        'reason': '用例自建 SQLite 文件并调用 conn.backup / v421.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/hu/test_hu_links_posting_all.py'
                 '::test_migration_migrate_verify_backfill_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v216.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_edges_all.py'
                 '::test_v215_migration_registers_six_rules_and_is_idempotent'),
        'reason': '用例自建 SQLite 文件并调用 v215.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_edges_all.py'
                 '::test_attach_edge_writes_once_and_degrades_without_rule'),
        'reason': '用例直接 sqlite3.connect(\':memory:\') 建规则表（SQLite 专有测试写法）',
        'removal_phase': 'P2/M3：改走 make_ds/db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_edges_all.py'
                 '::test_migration_upserts_two_transfer_rules'),
        'reason': '用例自建 SQLite 文件并调用 v231.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/location/test_location_resolver.py'
                 '::test_scene_kind_seeds_cover_five'),
        'reason': '用例调用 build_profile_db_file + v425.migrate/verify(db_path)（SQLite 专有文件迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_switches_page_type'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_rerun_is_idempotent'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_missing_menus_table_fails'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_menu_row_missing_skips'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/data/test_data_scope_dimension_activation.py'
                 '::TestMigrationV135::test_rollback_restores_object_list'),
        'reason': '用例自建 SQLite 文件并调用 v135.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/f1/test_f1_party_view_facets.py'
                 '::TestSamplingRealSchema::test_schema_objects_created'),
        'reason': 'fixture facets_env 走 get_data_source + _snapshot_db 直连 SQLite 文件（PG profile 禁止回退）',
        'removal_phase': 'P2/M3：facets_env 改为后端无关 seed 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/f1/test_f1_party_view_facets.py'
                 '::TestSamplingRealSchema::test_partial_unique_index_ddl'),
        'reason': 'fixture facets_env 走 get_data_source + _snapshot_db 直连 SQLite 文件（PG profile 禁止回退）',
        'removal_phase': 'P2/M3：facets_env 改为后端无关 seed 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/permission/test_permission_set.py'
                 '::TestP13T4UIPermissionSetAPI::test_api_list_permission_sets'),
        'reason': '用例经 create_app() 走 API 栈，PG 测试命名空间需先绑定用例数据源（计划 D-2）',
        'removal_phase': 'P2/M3：create_app 测试绑定改造后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave/test_wave_allocation_service.py'
                 '::test_invalid_allocation_mode_rejected_by_db_check'),
        'reason': '断言 SQLite schema 快照的 allocation_mode CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/non/test_non_move_execution.py'
                 '::test_acceptance_results_mirror_db_check'),
        'reason': '断言 SQLite schema 快照的 commission_result CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work/test_work_execution_service.py'
                 '::test_unknown_kind_rejected_by_enum'),
        'reason': '断言 SQLite schema 快照的 task_kind CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/position/test_position_master_data.py'
                 '::test_job_family_code_unique_and_status_enum'),
        'reason': '断言 SQLite schema 快照的 status CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/position/test_position_master_data.py'
                 '::test_position_defaults_and_enum_checks'),
        'reason': '断言 SQLite schema 快照的 hiring_status CHECK 约束；PG 快照以 VARCHAR 表达枚举，无 CHECK',
        'removal_phase': 'P2/M3：PG 快照补 CHECK 或用例按后端断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_runtime_resolver_v101.py'
                 '::TestRuntimeResolverUpward::test_T2_version_direct'),
        'reason': '生产 RuntimeDimensionResolver._get_role_dim_scopes 经 safe_connect 直连 meta/architecture.db（SQLite 文件）',
        'removal_phase': 'P2/M3：架构维度作用域存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_runtime_resolver_v101.py'
                 '::TestRuntimeResolverUpward::test_T3_subdomain_from_version'),
        'reason': '生产 RuntimeDimensionResolver._get_role_dim_scopes 经 safe_connect 直连 meta/architecture.db（SQLite 文件）',
        'removal_phase': 'P2/M3：架构维度作用域存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/billing/test_billing_due_list.py',
        'reason': '用例断言 billing_due_list CLI/只读工具直连 SQLite 文件（FileNotFoundError 依赖真实文件）',
        'removal_phase': 'P2/M3：billing_due_list 工具支持后端无关只读源后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/stocking/test_stocking_type_policy_p1a.py'
                 '::test_migration_v519_idempotent_and_backfills_transit'),
        'reason': '用例自建 SQLite 文件并调用 v519.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/labor/test_labor_costing_p1b.py'
                 '::test_migration_v521_adds_columns_and_rebuilds_view'),
        'reason': '用例自建 SQLite 文件并调用 v521.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_coverage_p1c.py'
                 '::test_migration_v522_adds_columns_backfills_and_verifies'),
        'reason': '用例自建 SQLite 文件并调用 v522.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_declared_edges_all_pass'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_undeclared_edge_is_detected'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_gate_is_seeded_so_declared_edge_passes'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transition/test_transition_all.py'
                 '::test_conformance_generates_cases_per_variant'),
        'reason': 'meta.tools.transition_conformance._open_table 使用 sqlite3 :memory: 构造判定表（纯内存测试替身）',
        'removal_phase': 'P2/M3：transition_conformance 改用后端无关内存连接后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_sales_uninvoiced_view_v420.py',
        'reason': '用例围绕 v420.migrate/verify(db_path) 的 SQLite 文件迁移与视图校验',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attribute/test_attribute_promotion.py'
                 '::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件并调用 v232.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_omni_rule_engine.py'
                 '::test_v588_seed_idempotent_verify_rollback_and_rules_valid'),
        'reason': '用例自建 SQLite 文件并调用 v588.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_hold_service.py'
                 '::test_v231_installs_table_and_partial_indexes'),
        'reason': '用例直查 sqlite_master 校验 holds 表与部分索引 DDL（SQLite 专有 schema 查询）',
        'removal_phase': 'P2/M3：改走 _migration_schema 后端无关探测后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_hold_service.py'
                 '::test_active_query_uses_partial_index_not_scan'),
        'reason': '用例使用 EXPLAIN QUERY PLAN 校验 SQLite 部分索引命中计划',
        'removal_phase': 'P2/M3：改走后端无关执行计划断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_omni_member_m1_metadata_contract.py'
                 '::test_migration_idempotent_verify_trigger_and_unique_index'),
        'reason': '用例自建 SQLite 文件并调用 v595.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_omni_policy_metadata_contract.py'
                 '::test_migration_idempotent_verify_trigger_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v596.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_omni_rule_type_contract.py'
                 '::test_v594_rebuild_preserves_rows_indexes_triggers'),
        'reason': '用例自建 SQLite 文件并调用 v594.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_omni_member_metadata_contract.py'
                 '::test_migration_idempotent_verify_trigger_partial_index_and_seeds'),
        'reason': '用例自建 SQLite 文件并调用 v593.migrate/verify(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_omni_member_metadata_contract.py'
                 '::test_capability_matrix_defaults_unsupported'),
        'reason': '用例自建 SQLite 文件并调用 v593.migrate(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/ecommerce/test_ecommerce_channel_metadata_contract.py'
                 '::test_migration_idempotent_triggers_verify_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v587.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/ecommerce/test_ecommerce_settlement_metadata_contract.py'
                 '::test_migration_idempotent_triggers_verify_and_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v592.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/approval/test_approval_condition_mode.py'
                 '::test_v608_migration_adds_default_all_and_rolls_back'),
        'reason': '用例自建 SQLite 文件并调用 v608.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/quality/test_sampling_policy.py'
                 '::test_v638_seed_idempotent_verify_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v638.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/quality/test_sampling_policy.py'
                 '::test_v639_ddl_extend_idempotent_verify_rollback'),
        'reason': '用例自建 SQLite 文件并调用 v639.migrate/verify/rollback(db_path)（SQLite 专有迁移入口）',
        'removal_phase': 'P2/M3：迁移入口支持当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/subflow/test_subflow_scenario.py'
                 '::test_template_store_lifecycle'),
        'reason': '用例 monkeypatch _get_db_path 指向临时 SQLite 文件，SubflowTemplateStore 走 safe_connect sqlite3 直连',
        'removal_phase': 'P2/M3：SubflowTemplateStore 改数据源注入后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_db_admin_api.py'
                 '::TestDBAdminAPI::test_db_backup_creates_file'),
        'reason': 'db.backup 端点对 SQLite 数据文件执行文件级备份（sqlite3 直连），PG 后端无文件级备份语义',
        'removal_phase': 'P2/M3：db_admin_api 备份/恢复实现 PG 分支后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_db_admin_api.py'
                 '::TestDBAdminAPI::test_db_recover_dry_run'),
        'reason': 'db.recover 端点对 SQLite 备份文件做 dry_run 校验（sqlite3 直连），PG 后端无文件级恢复语义',
        'removal_phase': 'P2/M3：db_admin_api 备份/恢复实现 PG 分支后移除',
        'owner': 'test-infra',
    },
    # P2 第六十一批 sqlite-only 登记（11）
    {
        'test': ('meta/tests/api/test_menu_permission_api.py'
                 '::TestMenuPermissionAPI::test_create_then_update_then_delete_menu'),
        'reason': '菜单权限 CRUD 依赖 SQLite base_test 菜单种子（PG 种子未初始化 menus/menu_permissions）',
        'removal_phase': 'P2/M3：菜单种子纳入 PG 会话种子对齐后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_adjustment_count_posting.py'
                 '::test_status_transfer_changes_quality_only'),
        'reason': '用例以字符串 source_line_id（1:out）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_partial_restock_and_scrap'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_is_idempotent_per_event_key'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_return_to_customer_is_net_zero_and_counted'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_return_lifecycle.py'
                 '::test_post_repair_moves_to_blocked'),
        'reason': '用例以字符串 source_line_id（201:1）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_group_service.py'
                 '::test_close_does_not_complete_tasks'),
        'reason': '用例建视图引用不存在的 waves 表（SQLite 延迟解析容忍、PG 严格校验）',
        'removal_phase': 'P2/M3：用例视图改引用真实表后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_adjustment_service.py'
                 '::test_status_transfer_posts_pair_and_keeps_batch_quality_status'),
        'reason': '用例以字符串 source_line_id（1:out）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_adjustment_service.py'
                 '::test_status_transfer_from_blocked_bucket_allows_blocked_batch'),
        'reason': '用例以字符串 source_line_id（1:out）写入 PG INTEGER 列（SQLite 动态类型容忍）',
        'removal_phase': 'P2/M3：schema 类型漂移收敛或改用整型标识后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/structured/test_structured_logger_integration.py'
                 '::test_structured_logger_log_business'),
        'reason': '用例触发生产 audit_hash.py 直连 meta/architecture.db（sqlite3），PG profile 禁止驱动守卫拦截',
        'removal_phase': 'P2/M3：audit_hash 改走当前后端数据源后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/reservation/test_reservation_single_writer.py'
                 '::test_closed_reservation_allows_qty_fix_but_stays_closed'),
        'reason': 'inventory_reservations PG CHECK 约束未含 closed 状态（SQLite 无该约束）',
        'removal_phase': 'P2/M3：reservation 状态枚举与 CHECK 约束对齐后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_v2_api_permissions.py'
                 '::TestV2APIPermissions::test_09_permission_role_association'),
        'reason': '关联列表端点返回目标实体字段而非 target_id（SQLite 下该用例因角色创建失败未进入关联分支）',
        'removal_phase': 'P2/M3：关联列表响应契约统一为含 target_id 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/import_export/test_export_pagination_and_options.py'
                 '::TestExportPagination::test_current_page_export_respects_page_size'),
        'reason': '用例断言导出 ≤2 行依赖 SQLite base_test 仅 1 条 domain（PG 种子 5 条 domain）',
        'removal_phase': 'P2/M3：用例改为自建数据或按实际种子行数断言后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/import_export/test_export_pagination_and_options.py'
                 '::TestEnumDropdownFix::test_relationship_export_has_enum_dropdown'),
        'reason': 'PG 会话种子下 relationship.relation_type 导出列未生成 enum 下拉（元数据枚举来源差异）',
        'removal_phase': 'P2/M3：枚举下拉元数据来源后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/import_export/test_export_pagination_and_options.py'
                 '::TestEnumDropdownFix::test_relationship_template_has_enum_dropdown'),
        'reason': 'PG 会话种子下 relationship.relation_type 导入模板列未生成 enum 下拉（元数据枚举来源差异）',
        'removal_phase': 'P2/M3：枚举下拉元数据来源后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_condition_guards.py'
                 '::TestRateTypeLimitsMigration::test_migrate_is_idempotent_and_verifiable'),
        'reason': 'v303 迁移用例自建 SQLite 文件并调用 sqlite3.connect / PRAGMA（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/quality/test_quality_case_action_sync.py'
                 '::test_v642_repairs_drift_and_is_idempotent'),
        'reason': 'v642 迁移用例以 sqlite3.connect 建临时 .db 文件验证（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/hcm/test_hcm_core_enums.py'
                 '::test_migrate_seeds_idempotently'),
        'reason': 'v475 枚举迁移用例以 sqlite3.connect 建临时 .db 文件验证（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/hcm/test_hcm_core_enums.py'
                 '::test_rollback_removes_only_own_enums'),
        'reason': 'v475 枚举迁移回滚用例以 sqlite3.connect 建临时 .db 文件验证（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：迁移用例改走后端无关适配器或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    # P2 第六十三批 sqlite-only 用例级登记（37）
    {
        'test': ('meta/tests/unit/test_l18_meta_policy.py'
                 '::test_ddl_authority_uses_guarded_sync_only'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/schema/test_drift_and_table_naming.py'
                 '::test_comparator_ignores_generator_injected_system_columns'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/delivery/test_delivery_discrepancy_config.py'
                 '::test_verify_requires_variance_reason'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/delivery/test_delivery_discrepancy_config.py'
                 '::test_migrate_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_permission_normalization.py'
                 '::test_migrate_normalizes_menus_and_keeps_double_segment'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_permission_normalization.py'
                 '::test_verify_fails_before_normalization'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_record_result_messages_writes_occurrence'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_same_transaction_is_deduped'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_record_failure_is_fail_open'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/bo/test_bo_message_recording.py'
                 '::test_success_result_is_not_recorded'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_init'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_start_stop'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_runs_quick_check'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v007/test_v007_42_heartbeat.py'
                 '::TestDBHeartbeat::test_heartbeat_disabled'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment_tenant_scope.py'
                 '::test_upload_writes_tenant_storage_key_and_row'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment_tenant_scope.py'
                 '::test_cross_tenant_read_is_invisible'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment_metadata_ssot.py'
                 '::test_t_ssot_2_migrated_db_matches_enum'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_p2_guards.py'
                 '::TestV290Migration::test_dedupe_and_indexes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_p2_guards.py'
                 '::TestV290Migration::test_idempotent_and_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_p2_guards.py'
                 '::TestV290Migration::test_skip_when_tables_missing'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_operation_trace.py'
                 '::TestDefinitionTraceMigration::test_migration_adds_columns_and_indexes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_operation_trace.py'
                 '::TestDefinitionTraceMigration::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work_order/test_work_order_operation_trace.py'
                 '::TestDefinitionTraceMigration::test_rollback_drops_indexes_keeps_columns'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_skill_metadata_contract.py'
                 '::test_new_tables_aligned_across_yaml_migration_and_generated'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_skill_metadata_contract.py'
                 '::test_v599_verify_on_temporary_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_new_tables_exist'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_old_tables_deprecated'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_permission_set_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_org_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_user_permission_set_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/2026/test_2026_08_28_backend_dual_track.py'
                 '::TestSchemaRename::test_org_functions_row_count'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_rule_seeds.py'
                 '::test_migration_idempotent_and_gate_clean[sourcing_rule-path0]'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sourcing/test_sourcing_rule_seeds.py'
                 '::test_migration_idempotent_and_gate_clean[sourcing_mode_policy-path1]'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_model.py'
                 '::test_datasource_can_read_generated_tables'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_model.py'
                 '::test_migration_creates_all_tables_and_indexes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_model.py'
                 '::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_migration_applies'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_backfill_owned_and_zero_sentinels'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_segment_schema_seeds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_migration_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_verify_passes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_rollback_refuses_non_owned'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/inventory/test_inventory_segment_migration.py'
                 '::test_rollback_cleans_when_all_owned'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestValueHelpValidation::test_value_help_validation_pass_valid_value'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_health_endpoint'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_db_status'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    # P2 第六十四批 sqlite-only 用例级登记（131）
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_audit_logs'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/_consolidated/test_p1_custom_domains.py'
                 '::TestOpsServer::test_ops_security_dashboard'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_completed_writes_signed_attachment'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_writeback_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_not_supported_skips_without_fake_attachment'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_target_writeback.py'
                 '::test_original_attachment_bytes_unchanged'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_self_declare_evidence_submit_and_admin_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_admin_adjust_level_and_reject_flow'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_permission_denied_without_verify_permission'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_skill_api.py'
                 '::test_self_skill_withdraw_and_duplicate_error'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_flag_off_uses_legacy_path'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_flag_on_calls_hook'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_returns_true_skips_legacy'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_returns_false_falls_back_to_legacy'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_with_intent_injects_condition'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_with_no_intent_allows_all'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_hook_exception_falls_back_safely'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/interceptor/test_interceptor_phase2_hook.py'
                 '::TestInterceptorFeatureFlagHook::test_admin_skips_hook'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_ambiguous_profiles'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_channel_not_allowed'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_csv_channels_fallback'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_disabled_profile_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_invalid_channel_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_missing_profile_is_fail_closed'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_resolve_by_explicit_key'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestResolveProfile::test_resolve_by_type_and_channel'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_bad_basis_flagged'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_clean_rows_pass'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_inbound_with_ship_flagged'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSelfCheck::test_missing_table'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSeedMigration::test_migrate_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSeedMigration::test_rollback_removes_seeds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestSeedMigration::test_seed_and_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestEnumMigration::test_migrate_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestEnumMigration::test_register_and_verify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/core/test_fulfillment_source_profile.py'
                 '::TestEnumMigration::test_rollback_removes_enums'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_create_or_get_is_idempotent_and_normalizes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_create_or_get_conflict_returns_existing'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_create_or_get_skips_create_event_for_production_path'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_restore_to_stores_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_rebuild_projection_repairs_tampered_projection'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_verify_projection_reports_diff'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_insert_txn_same_anchor_is_idempotent'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_write_ssot.py'
                 '::test_v419_migration_dedups_and_rolls_back'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work/test_work_definition_sequence_schema.py'
                 '::TestTable::test_dangling_definition_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/work/test_work_definition_sequence_schema.py'
                 '::TestTable::test_operation_without_sequence_allowed'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/assignment/test_assignment_permission_grant.py'
                 '::test_migration_seeds_permission_codes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/assignment/test_assignment_permission_grant.py'
                 '::test_migration_rollback_removes_codes'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_scenes_expose_business_object_and_defaults'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_list_requests_filters_by_business_object_id'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_documents_must_be_linked_to_business_object'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_create_entry.py'
                 '::test_signed_availability_and_variant_download'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_archives_only_expired'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_dry_run_does_not_modify'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_copy_failure_keeps_source_rows'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_legacy_archive_table_gets_missing_columns'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_batch_over_500_archives_all'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_archives_also_cleans_inbox_and_deliveries'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/archive/test_archive_change_events.py'
                 '::TestArchiveChangeEvents::test_archive_action_logged_to_audit'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/real/test_real_data_scenario.py'
                 '::TestRealDataScenario::test_select_parent_plus_leaf_domain'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/real/test_real_data_scenario.py'
                 '::TestRealDataScenario::test_only_leaf_domain_selected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/real/test_real_data_scenario.py'
                 '::TestRealDataScenario::test_all_domains_including_leaves'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_create_syncs_derived_column_and_audits'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_primary_barcode_wins_over_earlier_global_code'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_store_barcode_resolves_only_in_its_store'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_conflicting_store_and_global_codes_are_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_plu_resolves_with_quantity_left_to_pos'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_unknown_barcode_returns_none'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_duplicate_global_barcode_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_second_primary_barcode_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_uom_must_exist_in_item_conversions'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_location_must_be_store'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_plu_rejected_for_service_item'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_derived_column_payload_is_stripped'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_deactivate_primary_clears_derived_column'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_delete_recomputes_derived_column'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_update_barcode_value_resyncs_derived'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_update_primary_flag_resyncs_derived'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_update_status_inactive_resyncs_and_stops_resolving'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_store_plu_resolves_in_store_only'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_global_plu_resolves_in_any_store'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_other_store_code_is_not_visible'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_resolve_prefers_barcode_uom'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_resolve_falls_back_to_sales_uom'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/item/test_item_barcode_service.py'
                 '::test_derived_column_matches_global_resolution'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_routing_off_returns_business_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_routing_on_returns_platform_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_get_platform_data_source_ignores_binding'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestResolveAuditDataSource::test_platform_ds_falls_back_to_meta_db_path'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_audit_logger_uses_business_ds_when_routing_off'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_audit_logger_uses_platform_ds_when_routing_on'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_explicit_audit_data_source_wins'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditConsumerWiring::test_manage_service_audit_ds_follows_platform'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditWriteEndToEnd::test_audit_write_lands_in_platform_not_app'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditWriteEndToEnd::test_routing_off_writes_into_business_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditDerivedReadRouting::test_routing_on_reads_platform_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditDerivedReadRouting::test_routing_off_reads_business_db'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAuditDerivedReadRouting::test_routing_on_without_audit_tables_falls_back_to_created_at'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAssociationAuditRouting::test_association_engine_audit_uses_platform_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_platform_routing.py'
                 '::TestAssociationAuditRouting::test_query_audit_logs_reads_platform_ds'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_writes_event_only'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_rejected_before_ship'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_requires_at_least_one_field'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_idempotent_by_advice_no'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_without_advice_no_is_new_fact'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_expected_at_uses_declared_hours'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_steps_without_declaration_have_no_advice_fields'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_received_closes_overdue'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_shipment_advice.py'
                 '::test_advice_overdue_does_not_feed_jeopardy'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_generic_hold_endpoint_defaults_to_record'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_orchestration_hold_lands_stop_mode_and_yaml_change_is_inert'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_apply_change_reads_snapshot_not_task_meta'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_replan_supersedes_old_run_without_touching_snapshot'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_orchestration_ssot_guards.py'
                 '::test_publish_gate_uses_yaml_action_set'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_pending_task_not_promoted_until_release'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_ready_task_rejects_claim'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_in_progress_task_suspended_and_released_back'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_terminal_task_only_records_event'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_compensating_task_rejects_hold'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_unknown_hold_code_rejected'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_step_hold_dispatch.py'
                 '::test_progress_exposes_holds_detail'),
        'reason': '用例自建 SQLite 文件/连接（sqlite3 直连或 SQLiteAdapter）验证迁移/夹具，PG profile 驱动守卫拦截；SQLite 下正常执行',
        'removal_phase': 'P2/M3：用例夹具改走后端无关数据源或拆入 sqlite-only 套件后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employment/test_employment_assignment_model.py::test_assignment_type_enum_and_secondary_coexistence',
        'reason': '用例断言 sqlite3.IntegrityError 异常语义（PG 抛 psycopg2 异常类型，测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：异常断言改为后端无关（捕获适配器异常基类）后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employment/test_employment_assignment_model.py::test_probation_extension_creates_new_effective_version',
        'reason': '用例断言 sqlite3.IntegrityError 异常语义（PG 抛 psycopg2 异常类型，测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：异常断言改为后端无关（捕获适配器异常基类）后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_fallback_uses_mixed_template',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_service_route_hits_service_template',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_start_run_is_idempotent_for_definition_versions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_routing_start_run.py::test_stock_route_starts_run_with_line_refs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_permission_regression.py::OrgDomainPermissionRegressionTest::test_security_cutover_permission_scope_snapshot_zero_diff',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_configure_person_document_registry_wires_real_adapter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_cross_tenant_lookup_by_verify_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_expired_and_revoked_status_mapping',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_unknown_code_returns_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_document_registry.py::test_valid_code_returns_whitelist_from_person_documents',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_business_object_type_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_multi_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_pagination_and_total',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_q_combined_with_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_q_matches_subject_or_request_no',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_scene_and_origin',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_single_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_api_list.py::test_tenant_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_events_api.py::test_events_ordered_with_payload',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_events_api.py::test_events_request_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_events_api.py::test_events_tenant_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_org_domain_permissions.py::OrgDomainPermissionBoundaryTest::test_only_security_purpose_can_grant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_org_domain_permissions.py::OrgDomainPermissionBoundaryTest::test_scope_delegates_to_new_hierarchy_when_security_new',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_org_domain_permissions.py::OrgDomainPermissionBoundaryTest::test_security_switch_fail_closed_when_hierarchy_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_governance_ops_inspect.py::test_cli_healthy_and_alert_exit_codes',
        'reason': '用例自建 sqlite3 连接/SQLiteAdapter 夹具（测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_governance_ops_inspect.py::test_push_alerts_reuses_alert_monitor_and_skips_no_config',
        'reason': '用例自建 sqlite3 连接/SQLiteAdapter 夹具（测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_blind_mode_masks_supplier_name_after_due',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_converts_currency_and_marks_best',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_converts_uom_to_negotiation_unit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_missing_fx_rate_returns_422',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_comparison_uom_conversion_missing_returns_422',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_effective_responses_exclude_old_revision',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_expired_response_excluded_from_comparison',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_open_mode_returns_comparison_matrix',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_supplier_compare_api.py::test_sealed_before_due_returns_403',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_duplicate_event_id_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_oversized_body_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_requires_login',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_sensitive_props_are_stripped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rf_telemetry_api.py::test_unknown_event_type_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_task_kind_extension.py::test_v590_rebuilds_task_kind_check_and_keeps_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_seed_fields.py::test_menu_fields_written_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_seed_fields.py::test_missing_required_permission_reports_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_seed_fields.py::test_required_any_permission_list_is_dumped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_manual_edit_is_not_overwritten',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_migrate_requires_catalog_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_qualification_renewal_is_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_seed_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_seed_scoped_by_tenant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_seed_writes_three_catalog_items',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/self/test_self_service_seed.py::test_verify_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_expiry_handler_reports_success_and_failed_tenants',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_run_expire_converges_all_tenants_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_run_expire_isolates_tenant_failure',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_run_expire_skips_not_due_and_terminal',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_expiry_job.py::test_status_poll_handler_no_longer_expires',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_check_duplicates_blocks_strong_and_advisory_warn_weak',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_hard_key_duplicate_is_rejected_by_shared_validator',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_import_path_routes_through_same_manage_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_inventory_balance_is_fact_not_master_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_masterdata_enterprise_validation.py::MasterDataValidationTest::test_valid_row_passes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_quality_gate_seed.py::test_confirmed_apply_missing_tables_then_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_quality_gate_seed.py::test_template_dry_run_valid_and_apply_requires_confirmed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v351_collab_identity_alias.py::test_migrate_and_verify_are_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v640__feature_flag_targeting_rules.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v640__feature_flag_targeting_rules.py::test_unique_flag_priority_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v605_v606_decision_tables.py::test_v605_v606_migrate_idempotent_verify_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v605_v606_decision_tables.py::test_v607_previous_ids_migrate_idempotent_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v352_seed_mdm_permissions.py::test_migrate_seeds_all_codes_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v352_seed_mdm_permissions.py::test_verify_fails_when_code_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v352_seed_mdm_permissions.py::test_migrate_skips_when_permissions_table_absent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v667__agent_governance_tables.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v667__agent_governance_tables.py::test_unique_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v671__execution_ref_and_receipts.py::test_v671_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v631_feature_flag_overrides.py::test_migrate_creates_table_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v631_feature_flag_overrides.py::test_rollback_removes_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v666__package_registry_tables.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v666__package_registry_tables.py::test_unique_version_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_migrate_seeds_two_permission_codes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_verify_fails_without_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_rollback_removes_unbound_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v567_retail_promotion_approval.py::test_migrate_skips_missing_permission_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_account_match_mode_column.py::test_migrate_adds_column_and_seeds_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_account_match_mode_column.py::test_migrate_without_enum_tables_still_adds_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_account_match_mode_column.py::test_rollback_removes_column_and_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v637__fleet_rollout_tables.py::test_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v637__fleet_rollout_tables.py::test_unique_constraints_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v629_seed_deployments.py::test_migrate_creates_table_indexes_and_permissions_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v629_seed_deployments.py::test_migrate_without_permissions_table_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_权限码登记齐备',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_缺表跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_权限码缺失不通过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v547_benefit_action_permissions.py::test_回滚撤销权限码',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v634__approval_policy_tables.py::test_migrate_creates_tables_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v634__approval_policy_tables.py::test_rollback_removes_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v531_hcm_piece_rate_warning.py::test_建表_幂等_并落预警行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v531_hcm_piece_rate_warning.py::test_回滚删除表且可重放',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v630_extension_package_installations.py::test_migrate_creates_table_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v630_extension_package_installations.py::test_rollback_removes_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_task_kind_profile_mobile_migration.py::test_加列并按kind写入seed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_task_kind_profile_mobile_migration.py::test_重复执行幂等且终态一致',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_migrate_retires_duplicate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_migrate_skips_when_keeper_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_migrate_skips_when_ancestor_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v504_auto_menu_duplicate_p2.py::test_downgrade_restores',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_retires_only_duplicate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_keeps_auto_menu_when_keeper_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_downgrade_restores',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v503_auto_menu_duplicate.py::test_migrate_skips_without_menus_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/integration/test_migration_v295_fulfillment_closed.py::test_rebuild_preserves_alter_added_column_and_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/integration/test_migration_v295_fulfillment_closed.py::test_rebuild_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v577_retail_member_index.py::test_migrate_creates_member_index_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_放开盘点手持执行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_回滚恢复禁用',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_count_mobile_migration.py::test_profile缺失时不改数据',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_播种枚举与验证',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_保留存量枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v498_hcm_attendance_request_enums.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_补两列并可空',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_缺表时迁移与校验均跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v540_hcm_payroll_input_line_snapshot.py::test_回滚',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v530_hcm_piece_rate_retro_of_id.py::test_加列_幂等_并保留存量行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v530_hcm_piece_rate_retro_of_id.py::test_回滚移除列且保留数据与唯一约束',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_仅上门服务允许离线',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_回滚归零',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_visit_offline_migration.py::test_service_result异常时前置断言失败',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_放开验收与服务手持执行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_回滚恢复禁用',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_wms_service_acceptance_mobile_migration.py::test_profile缺失时不改数据',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py::test_rename_keeps_data_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py::test_merge_when_both_columns_exist',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v305_purchase_return_origin_delivery.py::test_rollback_restores_old_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_retires_menu_and_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_skips_when_target_entry_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_migrate_skips_without_menus_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v502_hcm_menu_cleanup.py::test_downgrade_restores_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_seeds_four_header_types_and_links_sequences',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_missing_sequence_raises',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_downgrade_removes_new_types',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v563_hcm_recruiting_types.py::test_verify_detects_wrong_sequence',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v559_schema_lint_enum_seed.py::test_播种新枚举与追加值',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v559_schema_lint_enum_seed.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v559_schema_lint_enum_seed.py::test_回滚恢复迁移前',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_migrate_adds_columns_and_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_disposition_check_rejects_unknown_value',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_migrate_without_enum_tables_still_adds_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_invoice_exception_disposition_migration.py::test_rollback_removes_columns_and_enum',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_asset_operation_kind_migration.py::test_注册枚举与seed并回填存量资产任务',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_asset_operation_kind_migration.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_asset_operation_kind_migration.py::test_回滚恢复原状',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_建表补列并建索引',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_重放幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_回滚删表且保留请求列',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v533_hcm_absence_reason_dictionary.py::test_请求表缺失时只建字典表',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_permissions_seeded',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_last4_columns_added',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_audit_is_append_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_grant_token_unique',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_pii_access_audit_migration.py::test_rollback_keeps_audit_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_建表索引与补列',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_目标系统与文件格式枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_默认列映射种子且只在DTO白名单内',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_回滚',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v539_hcm_payroll_export_profile.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_建表与索引落地',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_薪资频率枚举播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_月计薪天数参数播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_关闭动作权限播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_回滚删除表与种子',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v536_hcm_employee_payroll_profile.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_建表与索引落地',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_种子13条与calc_type分类',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_枚举播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_回滚删除表与种子',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v537_hcm_payroll_item.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_migrate_creates_tables_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_numeric_columns_are_real',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_dedup_partial_unique_only_blocks_active_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_field_unique_key_includes_line_no',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_document_extraction_migration.py::test_downgrade_drops_tables_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_migrate_adds_columns_and_backfills',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_migrate_repairs_drifted_snapshot',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_migrate_missing_tables_skips',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v628_attribute_dictionary_stable_refs.py::test_rollback_keeps_snapshot_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v571_hr_helpdesk_jobs.py::test_seeds_disabled_helpdesk_sla_job',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v571_hr_helpdesk_jobs.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v571_hr_helpdesk_jobs.py::test_migrate_keeps_ops_enabled_state',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v571_hr_helpdesk_jobs.py::test_verify_detects_enabled_trigger',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v562_hcm_recruiting_jobs.py::test_seeds_three_disabled_recruiting_jobs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v562_hcm_recruiting_jobs.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v562_hcm_recruiting_jobs.py::test_migrate_keeps_ops_enabled_state',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v562_hcm_recruiting_jobs.py::test_verify_detects_enabled_trigger',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_accrual_job_definitions_migration.py::test_migrate_seeds_disabled_jobs_and_triggers',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_accrual_job_definitions_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_accrual_job_definitions_migration.py::test_migrate_keeps_existing_job_state',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_accrual_job_definitions_migration.py::test_verify_detects_enabled_trigger',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_建表并建索引',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_重放幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_回滚删表',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_表缺失时verify跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_同code同生效日重复被拒',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_年度调参插新行不覆盖历史',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v534_hcm_social_insurance_city.py::test_同code跨租户互不影响',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py::test_adds_columns_with_defaults_keeping_existing_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py::test_seeds_tenure_and_rounding_enums',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py::test_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py::test_verify_detects_missing_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py::test_verify_detects_missing_enum_value',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_tenure_and_rounding_migration.py::test_missing_tables_are_skipped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v527_hcm_piece_ot_premium_item_code.py::test_放开CHECK且保留存量行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v527_hcm_piece_ot_premium_item_code.py::test_索引重建',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v527_hcm_piece_ot_premium_item_code.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v527_hcm_piece_ot_premium_item_code.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v542_hcm_piece_retro_item_code.py::test_放开CHECK且保留存量行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v542_hcm_piece_retro_item_code.py::test_索引重建',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v542_hcm_piece_retro_item_code.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v542_hcm_piece_retro_item_code.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v568_retail_transactions.py::test_migrate_creates_four_tables_with_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v568_retail_transactions.py::test_migrate_seeds_eight_locked_enums',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v568_retail_transactions.py::test_migrate_seeds_three_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v568_retail_transactions.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v568_retail_transactions.py::test_rollback_removes_tables_and_seeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py::test_normalizes_disabled_and_keeps_active',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py::test_rebuilds_comp_time_unique_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py::test_batch_rows_of_many_employees_do_not_collide',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py::test_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py::test_verify_detects_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_ledger_key_and_job_status_migration.py::test_duplicate_gate_fails_loud',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v497_hcm_attendance_punch_origin.py::test_迁移加列与唯一索引',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v497_hcm_attendance_punch_origin.py::test_溯源键唯一且允许多个空值',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v497_hcm_attendance_punch_origin.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v497_hcm_attendance_punch_origin.py::test_回滚删列与索引',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v497_hcm_attendance_punch_origin.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v565_store_inventory_works.py::test_migrate_creates_table_columns_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v565_store_inventory_works.py::test_migrate_adds_transfer_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v565_store_inventory_works.py::test_migrate_seeds_permissions_and_params',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v565_store_inventory_works.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v565_store_inventory_works.py::test_rollback_removes_table_and_seed_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v526_hcm_piece_rate_metadata_base.py::test_播种枚举与参数',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v526_hcm_piece_rate_metadata_base.py::test_domain_CHECK_放宽且保留存量行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v526_hcm_piece_rate_metadata_base.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v526_hcm_piece_rate_metadata_base.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_ledger_menu.py::test_migrate_seeds_permission_menu_and_admin_grant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_ledger_menu.py::test_migrate_without_parent_menu_falls_back_to_top_level',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_ledger_menu.py::test_migrate_without_permission_tables_still_creates_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_ledger_menu.py::test_rollback_retires_menu_and_grants',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sourcing/test_sourcing_permission_retirement.py::test_retire_removes_legacy_and_keeps_single',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sourcing/test_sourcing_permission_retirement.py::test_retire_remaps_role_grant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sourcing/test_sourcing_permission_retirement.py::test_retire_rewrites_permission_bundle_text',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v495_fulfillment_source_fields.py::test_migrate_adds_header_and_line_columns_and_verify_passes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v495_fulfillment_source_fields.py::test_migrate_backfills_header_and_line_sources',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v495_fulfillment_source_fields.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v495_fulfillment_source_fields.py::test_duplicate_source_keys_degrade_unique_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v495_fulfillment_source_fields.py::test_rollback_drops_indexes_but_keeps_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v604_finance_expense_p1.py::test_migrate_verify_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v604_finance_expense_p1.py::test_rollback_on_empty_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v604_finance_expense_p1.py::test_rollback_refuses_when_business_data_exists',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_建表与索引落地',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_唯一周期编码按租户',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_周期状态枚举播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_动作权限码播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_回滚删除表与枚举权限',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v538_hcm_payroll_period.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v598_retail_offline.py::test_migrate_adds_columns_index_and_params',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v598_retail_offline.py::test_default_values_for_existing_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v598_retail_offline.py::test_migrate_is_idempotent_and_aligns_param_definition',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v598_retail_offline.py::test_rollback_restores_shape',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v598_retail_offline.py::test_migrate_skips_when_target_tables_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_enqueue_dedupes_by_task_and_token',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_same_token_different_task_creates_new_item',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_missing_task_or_token_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_pending_preserves_enqueue_order',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_replay_in_order_and_marks_replayed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_replay_twice_does_not_repost',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_crash_before_ack_replays_without_double_posting',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_payload_round_trips',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_conflict_stops_and_records_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_conflict_can_continue_when_configured',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/edge/test_edge_offline_queue.py::test_on_conflict_callback_receives_item_and_exception',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py::test_建表加列播种枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py::test_存量行按INPUT回填',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py::test_price_origin_CHECK列级约束',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py::test_回滚删除新增对象并保留存量数据',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v528_hcm_piece_rate_rule.py::test_未迁移时verify失败',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pii/test_pii_backfill.py::TestMigration::test_v468_creates_state_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v501_hcm_menu.py::test_migrate_creates_groups_and_entries',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v501_hcm_menu.py::test_migrate_retires_half_baked_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v501_hcm_menu.py::test_migrate_seeds_read_permissions_and_menu_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v501_hcm_menu.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v501_hcm_menu.py::test_downgrade_restores_retired_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_equipment_runtime_p1_migration.py::test_migrate_creates_table_and_seeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_equipment_runtime_p1_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_equipment_runtime_p1_migration.py::test_rollback_removes_seeds_and_empty_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v603_finance_expense_control.py::test_migrate_verify_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v603_finance_expense_control.py::test_rollback_on_empty_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v603_finance_expense_control.py::test_rollback_refuses_when_business_data_exists',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v494_hcm_time_sync.py::test_迁移加列索引与枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v494_hcm_time_sync.py::test_origin_key_非空唯一且允许多个空值',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v494_hcm_time_sync.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v494_hcm_time_sync.py::test_回滚删列索引与枚举',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v494_hcm_time_sync.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_grir_accrual_run_v413.py::test_migrate_creates_tables_and_unique_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_grir_accrual_run_v413.py::test_migrate_seeds_permission_menu_and_admin_grant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_grir_accrual_run_v413.py::test_migrate_without_parent_menu_falls_back_to_top_level',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_grir_accrual_run_v413.py::test_rollback_drops_tables_and_retires_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v633__change_control_tables.py::test_migrate_creates_tables_indexes_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v633__change_control_tables.py::test_permissions_and_release_approver_role_seeded',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v633__change_control_tables.py::test_rollback_removes_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_菜单树两层且上架',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_菜单权限绑定',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_权限码登记齐备',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_孤儿菜单权限不通过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_配置对象出现菜单行不通过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v546_benefit_menu.py::test_回滚撤销菜单与权限码',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_issue_then_consume',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_consumed_token_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_missing_token_requires_confirmation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_wrong_user_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_wrong_target_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_params_digest_binding',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_expired_token_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_unused_quota',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_purge_expired_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/confirmation/test_confirmation_token.py::test_release_restores_token',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_trigger_gates.py::test_declaration_passes_repo_config',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_trigger_gates.py::test_registered_only_vs_triggered_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_trigger_gates.py::test_thresholds_trigger_but_never_auto_implement',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_trigger_gates.py::test_record_evidence_and_config_errors',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v576_retail_return_inventory_align.py::test_migrate_adds_columns_and_rebuilds_views',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v576_retail_return_inventory_align.py::test_receipts_view_projects_retail_return_and_is_readonly',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v623_hcm_labor_master_data_p1.py::test_migrate_verify_tables_columns_enums',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v623_hcm_labor_master_data_p1.py::test_menus_permissions_grants_and_idempotency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v623_hcm_labor_master_data_p1.py::test_rollback_removes_objects',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_masterdata_lint.py::test_health_collectors_real_metrics',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py::test_rename_roles_to_permission_sets',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py::test_data_preserved_after_rename',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py::test_rename_user_groups_to_orgs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py::test_org_functions_table_created',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/2026/test_2026_08_28_schema_rename_migration.py::test_down_migration_reversible',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v493_service_progress_payment.py::test_迁移加列并放宽_promised_qty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v493_service_progress_payment.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v493_service_progress_payment.py::test_回滚恢复_非空与删列',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v493_service_progress_payment.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_open_line_view.py::test_yaml_definition_matches_migration_and_declaration_is_clean',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v570_store_day_close.py::test_migrate_creates_tables_views_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v570_store_day_close.py::test_migrate_seeds_two_locked_enums',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v570_store_day_close.py::test_migrate_seeds_permissions_and_parameter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v570_store_day_close.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v570_store_day_close.py::test_rollback_removes_tables_views_and_seeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v566_pricing_promotion.py::test_migrate_creates_five_tables_with_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v566_pricing_promotion.py::test_migrate_seeds_seven_enums',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v566_pricing_promotion.py::test_migrate_seeds_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v566_pricing_promotion.py::test_migrate_seeds_store_price_metamodel',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v566_pricing_promotion.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v566_pricing_promotion.py::test_rollback_removes_tables_and_seed_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/seeds/test_seeds_consignment.py::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/seeds/test_seeds_consignment.py::test_menu_seed_missing_reports_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/seeds/test_seeds_consignment.py::test_menu_auto_generator_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v599_hcm_skills_metadata.py::test_migrate_verify_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v599_hcm_skills_metadata.py::test_rollback_refuses_when_new_table_non_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v599_hcm_skills_metadata.py::test_rollback_cleans_metadata_when_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_l0_write_in_tx.py::TestSafeConnectWriteInTx::test_intent_grant_requires_outer_tx',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_l0_write_in_tx.py::TestSafeConnectWriteInTx::test_intent_grant_atomic_with_force_no_tx_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_l0_write_in_tx.py::TestNoSilentPartialCommit::test_silent_partial_commit_blocked_by_guard',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_l0_write_in_tx.py::TestSafeConnectWriteWithExplicitTx::test_explicit_outer_tx_allows_write',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/consignment/test_consignment_migration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/consignment/test_consignment_migration.py::test_vendor_invoice_line_column_and_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/consignment/test_consignment_migration.py::test_po_consign_type_is_consignment_category',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/consignment/test_consignment_migration.py::test_v324_fills_missing_action_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/contract/test_contract_clause_rule_config.py::test_migration_creates_table_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/contract/test_contract_clause_rule_config.py::test_partial_unique_and_tenant_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/contract/test_contract_clause_rule_config.py::test_seed_import_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_master_migration.py::TestMigration::test_fresh_creates_indexes_menu_and_permissions[v127_salesperson]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_master_migration.py::TestMigration::test_missing_tables_fails[v127_salesperson]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_master_migration.py::TestMigration::test_missing_tables_fails[v132_territory]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v625_scm_sales_master_data_p1.py::test_migrate_verify_table_columns_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v625_scm_sales_master_data_p1.py::test_menus_permissions_grants_and_idempotency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v625_scm_sales_master_data_p1.py::test_rate_table_supplier_backfill_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v625_scm_sales_master_data_p1.py::test_rollback_removes_objects',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestUpgrade::test_calendar_list_becomes_hub_with_calendar_day',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestUpgrade::test_retired_menu_and_permission_rows_removed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestUpgrade::test_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestVerify::test_verify_passes_after_migrate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestVerify::test_verify_fails_on_missing_permission_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestVerify::test_verify_fails_when_retired_menu_still_present',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v103/test_v103_calendar_momp.py::TestDowngrade::test_downgrade_restores_object_list',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_backfills_grants_and_splits_use_by_fefo',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_backfills_reverse_keeping_negative_quantity',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_backfills_expire_to_nearest_expiring_batch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_backfill_keeps_pooled_remainder_for_overdraft',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_verify_detects_missing_column_and_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_verify_detects_orphan_batch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_rollback_restores_old_unique_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_ledger_batch_migration.py::test_missing_tables_are_skipped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/archive/test_archive_audit_logs.py::TestArchiveAuditLogs::test_archive_old_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/archive/test_archive_audit_logs.py::TestArchiveAuditLogs::test_dry_run_does_not_modify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/archive/test_archive_audit_logs.py::TestArchiveAuditLogs::test_no_old_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/archive/test_archive_audit_logs.py::TestArchiveAuditLogs::test_records_without_retention_until_not_archived',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/archive/test_archive_audit_logs.py::TestArchiveAuditLogs::test_copy_failure_keeps_source_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/archive/test_archive_audit_logs.py::TestArchiveAuditLogs::test_batch_over_500_archives_all',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v558_hcm_recruiting.py::test_建表与索引与种子齐备',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v558_hcm_recruiting.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v558_hcm_recruiting.py::test_migrate_conn_内存库可重复调用',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v558_hcm_recruiting.py::test_rollback全清',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v558_hcm_recruiting.py::test_verify_缺种子时报错',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/transfer/test_transfer_order_schema.py::test_migration_seeds_header_and_line_types',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/transfer/test_transfer_order_schema.py::test_migration_line_unique_constraint',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_member_schema_migration.py::test_migration_backfills_legacy_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_member_schema_migration.py::test_migration_switches_unique_index_to_source',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_member_schema_migration.py::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_member_schema_migration.py::test_rollback_fully_removes_new_columns_and_restores_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_member_schema_migration.py::test_rollback_then_migrate_again',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_member_schema_migration.py::test_rollback_refuses_on_multi_source_duplicates',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/security/test_security_member_exception.py::test_migration_seeds_permission_codes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/security/test_security_member_exception.py::test_migration_rollback_removes_codes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_no_residual_bak_passes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_residual_bak_table_cleaned',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_no_other_tables_touched',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_empty_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_preserves_indexes_and_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/db/test_db_integrity_check.py::TestPreflightDBIntegrityCheck::test_only_drops_bak_tables_with_underscore_prefix',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/report/test_report_view_config.py::TestReportMenuMigration::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/report/test_report_view_config.py::TestRebateReportMenuMigration::test_migrate_idempotent_and_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hu/test_hu_momp.py::test_migrate_to_momp_and_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hu/test_hu_momp.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hu/test_hu_momp.py::test_menu_permissions_synced_to_eight_codes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hu/test_hu_momp.py::test_menu_missing_is_skipped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hu/test_hu_momp.py::test_verify_rejects_missing_permission_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hu/test_hu_momp.py::test_downgrade_restores_object_list',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_returns_flat_array_with_parent_id',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_levels_chain_correct',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_search_returns_matched_with_parent_chain',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_dim_only_returns_levels_up_to_target',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_version_id_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_response_includes_hierarchy_meta',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_hierarchy_meta_levels_have_display_name_and_icon',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/dimension/test_dimension_tree_endpoint.py::TestDimensionTreeEndpoint::test_each_node_carries_metadata',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/purchase/test_purchase_contract_doc_flow.py::test_v289_rule_columns_values_and_idempotency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/purchase/test_purchase_contract_doc_flow.py::test_v289_skips_when_rule_table_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/purchase/test_purchase_contract_doc_flow.py::test_v288_seeds_and_idempotency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/purchase/test_purchase_contract_doc_flow.py::test_v288_skips_when_tables_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_performance_metadata_contract.py::test_yaml_migration_generated_schema_aligned',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_availability_schema.py::TestTable::test_dangling_resource_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/skill/test_skill_resource_backfill.py::test_backfill_mapping_idempotency_and_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/skill/test_skill_resource_backfill.py::test_backfill_rollback_keeps_source',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_migration.py::test_fresh_creates_tables_indexes_enums_permissions_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_migration.py::test_operations_columns_renamed_and_added',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_migration.py::test_rerun_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_migration.py::test_rollback_drops_tables_and_menus_keeps_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v415_device_integration.py::test_migrate_creates_tables_and_seeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v415_device_integration.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v415_device_integration.py::test_rollback_removes_seeds_keeps_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_三表与索引落地',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_批次唯一键按租户',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_工资条按批次员工唯一',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_状态枚举播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_动作权限码播种',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_回滚删除三表与枚举权限',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v548_hcm_payroll_result.py::test_快照建表时_verify_跳过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_org_domain_hierarchy_metadata.py::OrgHierarchyMetadataTest::test_migration_v629_seeds_action_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_建14张福利表并verify通过',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_每张表索引齐备',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_17组枚举齐备',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_工资项编码字典扩4值',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_item_code扩到17值且存量行保留',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_is_pre_tax默认0',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_福利工资项种子四项口径',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_重复执行幂等',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v545_hcm_benefits_p0.py::test_回滚再迁移',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_retention.py::test_migration_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_retention.py::test_migration_rollback_restores_unconditional_guard',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v622_hcm_labor_master_data_p0.py::test_migrate_verify_and_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v622_hcm_labor_master_data_p0.py::test_menus_and_permissions_and_admin_grants',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v622_hcm_labor_master_data_p0.py::test_demo_tenant_seed_and_idempotency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v622_hcm_labor_master_data_p0.py::test_demo_seed_skips_without_prerequisites',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_availability_migration.py::test_fresh_creates_table_indexes_enums_permissions_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_availability_migration.py::test_menu_fields_and_ordering',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_availability_migration.py::test_permission_codes_two_segment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_availability_migration.py::test_rerun_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_availability_migration.py::test_rollback_drops_table_menu_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_classify_derives_org_type_and_handles_projection',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_hcm_only_kind_rejected_for_org_entity',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_invalid_org_kind_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_invalid_org_subtype_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_missing_org_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_org_type_mismatch_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_set_legal_entity_toggle',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationServiceTest::test_sync_org_type_projection',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgFunctionServiceDelegationTest::test_add_legal_entity_delegates_to_classification',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgFunctionServiceDelegationTest::test_add_other_function_keeps_classification',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgFunctionServiceDelegationTest::test_remove_legal_entity_downgrades_classification',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationGuardTest::test_create_strips_classification_and_delegates_to_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_typing.py::OrgClassificationGuardTest::test_update_kind_only_infers_valid_subtype',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_hash_chain.py::test_insert_degrades_on_legacy_schema',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_hash_chain.py::test_verify_and_backfill_reject_legacy_schema',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_purchase_order_schedule_branch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_purchase_order_schedule_consumed_by_billing_pool',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_receipt_line_concession_does_not_reduce_base',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_receipt_line_return_to_supplier_reduces_base',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_receipt_line_scrap_reduces_base',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_multiple_source_items_do_not_amplify_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py::test_consignment_branch_and_null_price',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_gate_readiness.py::test_preflight_blocks_on_missing_data_and_human_signoff',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_gate_readiness.py::test_preflight_ready_with_data_mapping_and_signoff',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_gate_readiness.py::test_enable_canary_business_verify_rollback_drill',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_migrate_creates_tables_views_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_alter_tables_and_rebuild_preserves_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_payment_direction_triggers',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_migrate_seeds_four_locked_enums',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_migrate_seeds_permissions_and_params',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v575_retail_returns.py::test_rollback_restores_shape',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_migration.py::test_fresh_creates_tables_indexes_enums_permissions_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_migration.py::test_menu_fields_and_ordering',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_migration.py::test_permission_codes_two_segment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_migration.py::test_rerun_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_migration.py::test_partial_unique_indexes_enforced',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_migration.py::test_rollback_drops_tables_menu_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_no_intent_returns_none',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_empty_include_means_all',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_include_in_clause',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_exclude_becomes_not_clause',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_multiple_roles_or_merged',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_role_with_no_intent_skipped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_check_record_allowed_no_intent_falls_back',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_check_record_allowed_default_deny',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_check_record_allowed_empty_include',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_check_record_allowed_owner_runtime_variable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_check_record_allowed_exclude_denies',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/intent/test_intent_scope_adapter.py::TestIntentScopeAdapter::test_check_record_allowed_any_role_allows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/shipment/test_shipment_issue_doc_flow.py::test_v214_migration_creates_rule_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_chain_contracts.py::test_manual_override_hit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_chain_contracts.py::test_manual_override_missing_returns_none',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_chain_contracts.py::test_manual_override_out_of_window_returns_none',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_chain_contracts.py::test_manual_override_no_row_returns_none',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/collab/test_collab_hold.py::test_migration_v345_is_idempotent_and_verified',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/object/test_object_owd.py::TestLoadObjectOwd::test_load_owd_returns_dict',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/object/test_object_owd.py::TestLoadObjectOwd::test_load_owd_includes_all_bos',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/object/test_object_owd.py::TestLoadObjectOwd::test_load_owd_private_for_product',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/object/test_object_owd.py::TestLoadObjectOwd::test_load_owd_public_read_for_enum_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/object/test_object_owd.py::TestLoadObjectOwd::test_load_owd_public_read_write_for_enum_value',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/object/test_object_owd.py::TestLoadObjectOwd::test_load_owd_table_not_exists_returns_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/auth/test_auth_services.py::TestTokenBlacklistService::test_singleton_pattern',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/auth/test_auth_services.py::TestTokenBlacklistService::test_is_blacklisted_true',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/auth/test_auth_services.py::TestTokenBlacklistService::test_is_blacklisted_false',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/auth/test_auth_services.py::TestTokenBlacklistService::test_add_and_check_blacklisted',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/auth/test_auth_services.py::TestTokenBlacklistService::test_expired_tokens_auto_cleanup',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/auth/test_auth_services.py::TestTokenBlacklistService::test_reset_singleton',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_org_domain_config.py::OrgDomainEnumSeedTest::test_datasource_enum_provider_matches_seed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_org_domain_config.py::OrgDomainEnumSeedTest::test_migrate_idempotent_verify_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_p2b_migration.py::test_fresh_creates_tables_indexes_enums_permissions_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_p2b_migration.py::test_menu_codes_paths_and_ordering',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_p2b_migration.py::test_permission_codes_two_segment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_p2b_migration.py::test_rerun_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/resource/test_resource_domain_p2b_migration.py::test_rollback_drops_tables_menus_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_52_materialization_ssot.py::TestV00752MaterializationSSOT::test_get_updated_at_materialized',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_52_materialization_ssot.py::TestV00752MaterializationSSOT::test_get_updated_at_materialized_null',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_52_materialization_ssot.py::TestV00752MaterializationSSOT::test_get_updated_at_audit_derived',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/strategic/test_strategic_contract_migrations.py::test_v438_creates_tables_indexes_and_partial_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/strategic/test_strategic_contract_migrations.py::test_v439_adds_links_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/strategic/test_strategic_contract_migrations.py::test_v440_seeds_enums_and_contract_types',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/strategic/test_strategic_contract_migrations.py::test_v441_configures_sequence_permissions_and_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/strategic/test_strategic_contract_migrations.py::test_v443_adds_out_of_sync_enum_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/strategic/test_strategic_contract_migrations.py::test_v444_renames_boolean_columns_to_is_prefix',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_20_migration_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/inventory/test_inventory_adjustment_schema.py::test_v203_migrate_verify_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestDataPermissionRulesDDL::test_table_has_required_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateRoleDimensionScopes::test_migrate_all_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateRoleDimensionScopes::test_migrated_rows_have_rule_type_dimension',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateRoleDimensionScopes::test_migrated_rows_have_correct_dimension_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateRoleDimensionScopes::test_migrated_rows_have_scope_mode_preserved',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateRoleDimensionScopes::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateRoleDimensionScopes::test_migrate_without_target_table_raises',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigratePermissionRules::test_migrate_all_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigratePermissionRules::test_migrated_rows_have_rule_type_condition',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigratePermissionRules::test_migrated_rows_have_correct_condition',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigratePermissionRules::test_migrate_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigratePermissionRules::test_migrate_preserves_is_denied',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateAll::test_migrate_all_returns_summary',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p3.py::TestMigrateAll::test_migrate_all_total_rows_in_new_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestLaborViewsAggregation::test_empty_db_creates_queryable_views',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestLaborViewsAggregation::test_task_level_numbers',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestLaborViewsAggregation::test_project_level_numbers_and_work_order_only_entry',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestLaborViewsAggregation::test_task_and_operation_entry_counted_once',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestLaborViewsAggregation::test_resource_daily_numbers',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestLaborViewsAggregation::test_resource_daily_equals_project_totals',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestMigration::test_migrate_creates_table_indexes_permissions_menu_views',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestMigration::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_labor_view.py::TestMigration::test_rollback_drops_views_table_menu_keeps_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py::test_migrate_creates_tables_columns_and_seeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py::test_check_constraints_extended',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py::test_verify_rejects_config_drift',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py::test_rollback_clears_everything',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v569_hr_helpdesk_metadata.py::test_rollback_refuses_when_cases_reference_hr_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForRead::test_default_params',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForRead::test_contextmanager_closes_on_exit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForRead::test_contextmanager_closes_on_exception',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForWrite::test_no_outer_tx_raises',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForWrite::test_force_no_tx_bypasses_check',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForWrite::test_in_outer_tx_succeeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectForWrite::test_enforce_disabled_via_env',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectCompat::test_mode_read',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectCompat::test_mode_write_force_no_tx',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectCompat::test_mode_auto_defaults_to_read',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_41_safe_connect.py::TestSafeConnectIntegration::test_full_read_workflow',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_customer_group_key.py::TestMigrationIdempotency::test_two_runs_are_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/territory/test_territory_account_assignment.py::TestTable::test_dangling_customer_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/territory/test_territory_account_assignment.py::TestTable::test_dangling_territory_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/territory/test_territory_account_assignment.py::TestMigration::test_creates_indexes_and_renames_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/territory/test_territory_account_assignment.py::TestMigration::test_missing_table_terminates',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_relationship_9_fks_batched_by_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_same_table_fks_share_one_batch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_empty_data_returns_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_no_fk_fields_returns_as_is',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_invalid_table_name_passthrough',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_partial_match_some_fks_miss',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_already_structured_json_passthrough',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_batch_fallback_on_table_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestFkBatchQuery::test_dict_passthrough',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestBatchQuerySemanticsEquivalent::test_single_fk_still_works',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestBatchQuerySemanticsEquivalent::test_target_key_extracted',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_fk_batch_query_v361.py::TestBatchQuerySemanticsEquivalent::test_unicode_chinese_in_display',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_p2_schemas.py::TestForeignKeyEnforcement::test_dangling_reference_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_p2_schemas.py::TestForeignKeyEnforcement::test_nullable_reference_allows_null',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_p2_schemas.py::TestForeignKeyEnforcement::test_valid_reference_accepted',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_p2_schemas.py::TestForeignKeyEnforcement::test_dangling_calendar_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_p2_schemas.py::TestForeignKeyEnforcement::test_cumulative_usage_rate_record_fk_enforced',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestStepLookupBinding::test_price_step_ignores_discount_record',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestStepLookupBinding::test_discount_reduces_net',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestStepLookupBinding::test_surcharge_stacks_after_discount',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestStepLookupBinding::test_no_adjustment_records_keeps_net',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestStepLookupBinding::test_rate_type_without_sequence_injects_zero',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestDetailReplay::test_detail_carries_step_rate_type_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestDetailReplay::test_detail_carries_step_lookup_amount',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_discount.py::TestDetailReplay::test_detail_hit_ids_belong_to_own_rate_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T3L3GlobalCache::test_l3_cache_uses_sqlite_memory',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T3L3GlobalCache::test_l3_cache_shared_across_roles',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T3L3GlobalCache::test_l3_cache_persists_in_memory',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T4CacheInvalidation::test_permission_cache_manager_invalidate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T5Performance::test_perf_full_stack_qps_improvement',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T5Acceptance::test_all_cache_components_integrated',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T5Acceptance::test_l1_l2_l3_cascade_hit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_cache_perf.py::TestP8T5Acceptance::test_l1_clear_falls_back_to_l2',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_51_materialized_updated_at.py::TestV00751MaterializedColumns::test_migration_adds_columns_and_backfills',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_51_materialized_updated_at.py::TestV00751MaterializedColumns::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_51_materialized_updated_at.py::TestV00751MaterializedColumns::test_batch_refresh_updates_materialized_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_51_materialized_updated_at.py::TestV00751MaterializedColumns::test_enrich_skips_query_when_materialized',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_51_materialized_updated_at.py::TestV00751MaterializedColumns::test_enum_enrich_skips_query_when_materialized',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_business_key_resolver.py::TestMigrationV318::test_duplicates_abort_without_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_business_key_resolver.py::TestMigrationV318::test_clean_db_creates_index_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_business_key_resolver.py::TestMigrationV318::test_check_is_read_only_and_detects_duplicates',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_business_key_resolver.py::TestMigrationV318::test_check_passes_on_clean_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_employee_schema.py::TestTable::test_dangling_person_profile_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_employee_schema.py::TestTable::test_dangling_shift_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_view_returns_hot_table_data_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_view_unions_hot_and_archive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_view_where_id_matches_archive_integer_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_view_query_plan_uses_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_audit_derived_fields_falls_back_when_view_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/v007/test_v007_50_audit_union_view.py::TestV00750AuditUnionView::test_view_supports_archived_object_recovery',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestLoadRoleMenus::test_load_role_menus_returns_authorized',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestLoadRoleMenus::test_load_role_menus_empty_for_no_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestLoadRoleMenus::test_load_role_menus_table_not_exists_returns_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveMenusFromDimensions::test_derive_menus_from_sub_domain_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveMenusFromDimensions::test_derive_menus_from_product_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveMenusFromDimensions::test_derive_menus_excludes_inactive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveIntentsFromMenus::test_derive_intents_from_product_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveIntentsFromMenus::test_derive_intents_source_is_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveIntentsFromMenus::test_derive_intents_data_scope_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveIntentsFromMenus::test_derive_intents_multi_bo_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestDeriveIntentsFromMenus::test_derive_intents_dedup',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestSuggestMenusForIntents::test_suggest_menus_for_sub_domain_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/menu/test_menu_reverse_derivation.py::TestSuggestMenusForIntents::test_suggest_excludes_already_authorized',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_hash_is_independent_of_line_order',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_hash_normalizes_decimal_trailing_zeros',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_hash_normalizes_boolean_as_one_zero',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_hash_ignores_line_id_and_timestamps',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_hash_changes_when_header_changes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_active_version_switch_reports_drift',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_pinned_structure_content_change_reports_drift',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_structure_missing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_structure_id_must_belong_to_same_key',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_unknown_structure_id_is_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_engineered_project_is_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_missing_active_structure_is_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_same_key_upserts_single_row',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_refresh_moves_drift_back_to_ok',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_structure_baseline.py::test_migration_is_idempotent_and_verifies',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_legal_entity.py::OrgClassificationMigrationTest::test_backfill_rules_and_parity',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_legal_entity.py::OrgClassificationMigrationTest::test_migrate_conn_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_legal_entity.py::OrgClassificationMigrationTest::test_unknown_org_type_conflict_no_silent_default',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_legal_entity.py::OrgClassificationMigrationTest::test_verify_rejects_illegal_projection_and_org_unit_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_legal_entity.py::EmployeeOrgProjectionMigrationTest::test_backfill_and_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_legal_entity.py::PartyMirrorPolicyTest::test_mirror_service_uses_kind_canonical_with_legacy_fallback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_change_set.py::TestMigrationV148::test_t10_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/bo/test_hierarchy_bo.py::TestHierarchyService::test_build_tree_full',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/bo/test_hierarchy_bo.py::TestHierarchyService::test_build_tree_subtree',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/bo/test_hierarchy_bo.py::TestHierarchyService::test_build_tree_with_version',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/bo/test_hierarchy_bo.py::TestHierarchyService::test_build_tree_empty_data',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_conversion_contract.py::TestContractValidation::test_type_constraints_resolve_tenant_types',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_conversion_contract.py::TestTenantOverrideAndPublish::test_publish_tenant_override_resolution',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_conversion_contract.py::TestTenantOverrideAndPublish::test_publish_rejects_invalid_rule_and_writes_nothing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_conversion_contract.py::TestMigrationV621::test_migrate_rebuild_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/production/test_production_version_schema.py::TestTable::test_dangling_item_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/production/test_production_version_schema.py::TestMigration::test_migrate_and_verify',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/production/test_production_version_schema.py::TestMigration::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/production/test_production_version_schema.py::TestMigration::test_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_mes_masterdata_followup.py::test_guard_equipment_life_consistency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_mes_masterdata_followup.py::test_guard_inspection_plan_line_same_definition',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_mes_masterdata_followup.py::test_v620_equipment_migration_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_mes_masterdata_followup.py::test_v621_work_order_operation_migration_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_mes_masterdata_followup.py::test_v622_inspection_plan_line_migration_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_submit_accept_cancel',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_submit_rejects_illegal_source_state',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_transition_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_reject_requires_reason_and_persists_it',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_withdraw_blocks_approved_and_cancels_pending_tasks',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_approve_keeps_submitted_and_marks_approved',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_approval_reject_marks_rejected_with_comment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_approval_requires_pending',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_approval_requires_submitted_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_v301_adds_reject_reason_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_reject_line_sets_cancelled_and_reason',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_reject_line_requires_reason',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_reject_line_blocked_for_accepted_quote',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_reject_line_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_expire_stale_dry_run_then_execute',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_margin_preview_reads_cost_and_skips_text_lines',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_accept_validate_does_not_change_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_lifecycle_all.py::test_accept_validate_rejects_illegal_state',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_generate_then_check_has_no_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_second_run_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_rerun_preserves_customer_edits_on_template_tenant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_rerun_restores_template_defaults_despite_customer_tenant_same_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_references_are_resolved_to_ids',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_publish_state_and_pinned_date',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_check_on_empty_db_reports_declared_rows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_rate_record_reference_integrity',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_seed.py::test_inventory_layers',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a1_engineered_project_requires_project_task',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a2_task_must_belong_to_same_project',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a3_task_must_be_executable_activity',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a3_in_progress_activity_is_accepted',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a4_task_requires_project',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a5_released_work_order_locks_project_scope',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a6_purchase_ownership_is_carried_by_demand_allocation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a7_referenced_task_cannot_be_deleted_or_cancelled',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_v207_project_task_index_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_g15_guards.py::test_a10_standard_project_is_not_subject_to_g4',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_plan_is_read_only_and_lists_missing_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_verify_fails_on_drift_then_passes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_simulate_not_allowed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_apply_reports_executed_migrations',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_apply_cancel_short_circuits',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_rollback_only_latest',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_rollback_without_history',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_seeded_job_definition',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_plan_then_verify_persisted_to_task_runs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_runtime_all.py::test_v300_marks_failed_as_superseded_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_masterdata_wiring.py::test_guard_declares_consistent_metadata_and_blocks_low_skill',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_masterdata_wiring.py::test_guard_blocks_equipment_calibration_and_life_exceeded',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_masterdata_wiring.py::test_guard_blocks_availability_gap_and_downtime_overlap',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_masterdata_wiring.py::test_guard_update_skips_status_only_and_excludes_self',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_masterdata_wiring.py::test_guard_short_circuits_missing_required_fields',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestChildrenOfInAdapter::test_children_of_generates_subquery',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestDataScopeBoundaries::test_null_data_scope',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestDataScopeBoundaries::test_empty_json_data_scope',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestDataScopeBoundaries::test_adapter_skips_invalid_json',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestMultiRoleExcludeSemantics::test_role_a_exclude_does_not_block_role_b',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestMultiRoleExcludeSemantics::test_check_record_allowed_deny_takes_priority',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestStaleIntentStillUsable::test_stale_intent_still_returned_by_dao',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestStaleIntentStillUsable::test_stale_intent_used_by_adapter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/phase2/test_phase2_integration.py::TestStaleIntentStillUsable::test_clear_stale_restores_normal_state',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_masterdata_meta_gate.py::test_mg03_replay_idempotent_and_row_count_pass',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_masterdata_meta_gate.py::test_mg03_replay_row_count_mismatch_and_non_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v165_freezes_pending_and_running',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v165_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v165_rollback_restores_pending',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v165_verify_passes_when_table_retired',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_projection_errors_return_exit_2',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v166_refuses_drop_when_rows_remain',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v166_is_idempotent_when_tables_absent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v166_rollback_recreates_empty_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/type/test_type_definition_tenant.py::TestMigrationV620::test_migrate_backfill_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestProjectTaskDemand::test_source_demand_id_required',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestProjectTaskDemand::test_missing_task_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestProjectTaskDemand::test_project_mismatch_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestProjectTaskDemand::test_project_inherited_from_task',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestProjectTaskDemand::test_same_project_accepted',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestMigration::test_migrations_create_tables_indexes_permissions_menu',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestMigration::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestMigration::test_migrate_skips_meta_tables_when_absent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p15.py::TestMigration::test_rollback_drops_tables_keeps_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_v196_migrate_verify_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_v196_indexes_and_menu_real',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_batch_unique_and_check_constraints_real',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_v196_rollback_drops_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_valid_batch_passes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_batch_no_required',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_batch_item_and_org_required',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_qty_must_be_positive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_uom_required_and_same_group',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_enum_values_converged',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_blocked_cannot_close',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_inspection_cannot_close',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_expiry_must_not_precede_produced',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_potency_range',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_parent_self_reference_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_parent_missing_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_parent_cycle_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_parent_depth_capped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_required_batch_attribute_missing_on_update',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_required_batch_attribute_by_item_group',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batches/test_batches.py::test_create_skips_required_attribute_check',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestMigration::test_migrate_adds_column_and_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestMigration::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestMigration::test_verify_fails_before_migrate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestMigration::test_migrate_skips_missing_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestMigration::test_rollback_drops_index_keeps_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestSlaMilestoneProjectAnchor::test_migration_adds_column_and_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestSlaMilestoneProjectAnchor::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestSlaMilestoneProjectAnchor::test_rollback_drops_index_keeps_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestShipmentProjectAnchor::test_migration_adds_column_and_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestShipmentProjectAnchor::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestShipmentProjectAnchor::test_rollback_drops_index_keeps_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestConfigurationProjectAnchor::test_migration_adds_column_and_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestConfigurationProjectAnchor::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestConfigurationProjectAnchor::test_rollback_drops_index_keeps_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestFulfillmentOrderProjectAnchor::test_migration_adds_column_and_index',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestFulfillmentOrderProjectAnchor::test_migration_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p2b1.py::TestFulfillmentOrderProjectAnchor::test_rollback_drops_index_keeps_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_v199_migrate_verify_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_v199_columns_indexes_enums_menu_real',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_v199_rollback_reverts',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_row_rules_g2_g3_g4_g7_priority',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_std_duplicate_rejected_on_write',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_branch_and_return_must_exist_in_std',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_alternative_priority_unique_per_branch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_non_std_requires_operations',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_graph_flags_duplicate_and_boundary_operation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_graph_flags_boundary_operation_on_other_sequence',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_graph_flags_cycle',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_graph_warns_multiple_std_and_lot_coverage',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_graph_lot_covered_has_no_warning',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_operation_boundary_seq_cannot_change',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_operation_in_non_std_cannot_take_boundary_seq',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_expand_alternative_replaces_interval',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_expand_falls_back_when_lot_out_of_range',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_expand_parallel_side_by_side',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_work_definition_sequence_graph.py::test_expand_without_lot_uses_first_alternative',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_submit_issues_token_hash_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_sign_view_exposes_no_contact',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_sign_action_completes_request',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_decline_action',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_action_mismatch_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_invalid_token',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_expired_token',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_token_reused_after_signed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_sign_view_includes_ui_context',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_sign_view_exposes_actions_from_backend',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_sign_actions_disabled_after_peer_declines',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_sequential_second_signer_waits',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_parallel_same_seq_not_blocked',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_cancel_cascades_skip',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_expire_due_requests',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_detail_lazily_expires',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_hosted_capability_without_resolver_falls_back',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_submit_freezes_attachment_hash',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_submit_backfills_hash_from_attachment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_submit_rejects_hash_mismatch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_submit_rejects_missing_or_cross_tenant_attachment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_fail_request_cascades_skip',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_decline_notifies_target_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_fail_notifies_target_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_sign_page.py::test_expire_notifies_target_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_create',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_read',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_update',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_delete',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_list',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_export',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_import',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_approve',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_search',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_assign',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_revoke',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_standard_action_manage',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_illegal_action_unknown',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestValidateActionCode::test_illegal_action_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestCreatePermissionUnified::test_create_with_valid_action_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestCreatePermissionUnified::test_create_with_invalid_action_code_raises',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestCreatePermissionUnified::test_create_with_all_standard_actions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestCheckPermissionUnified::test_admin_has_create_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestCheckPermissionUnified::test_user_without_role_lacks_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestBackwardCompatibility::test_permission_code_format',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestBackwardCompatibility::test_get_user_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_unified_semantic.py::TestBackwardCompatibility::test_has_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_orchestration_metadata.py::test_step_metadata_published_to_task_templates_meta',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_orchestration_metadata.py::test_rule_check_skipped_when_table_absent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_orchestration_metadata.py::test_v541_renames_key_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_orchestration_metadata.py::test_v541_rollback_restores_legacy_key',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareSingle::test_both_allow',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareSingle::test_both_deny',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareSingle::test_mismatch_new_allow_old_deny',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareSingle::test_no_config_both_allow',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareBatch::test_batch_statistics',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareBatch::test_batch_with_mismatch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareBatch::test_batch_empty_cases',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestReportGeneration::test_report_to_dict',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestReportGeneration::test_report_json_serializable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestReportGeneration::test_mismatched_case_contains_details',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareRole::test_compare_role_intents',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestCompareRole::test_compare_role_no_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestRuntimeVariableReplacement::test_user_id_variable_replaced',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_system_comparator.py::TestRuntimeVariableReplacement::test_user_id_variable_mismatch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_create_publishes_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_update_publishes_event_with_changes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_update_no_tracked_changes_no_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_delete_publishes_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_create_failure_no_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_update_missing_record_no_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_delete_failure_no_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationIntegration::test_audit_log_id_association',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationDisabled::test_create_without_notification_config',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationDisabled::test_update_without_notification_config',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestChangeNotificationDisabled::test_delete_without_notification_config',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestEventPublishFailureHandling::test_create_succeeds_even_when_event_publish_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestEventPublishFailureHandling::test_update_succeeds_even_when_event_publish_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_notification_integration.py::TestEventPublishFailureHandling::test_delete_succeeds_even_when_event_publish_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_cs_case_metadata.py::test_migration_rebuilds_checks_and_seeds_idempotently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_cs_case_metadata.py::test_cs_type_open_reply_resolve_close_csat',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_cs_case_metadata.py::test_close_code_dictionary_extensible_without_code_change',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_cs_case_metadata.py::test_omni_after_sale_case_resolve_with_new_close_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_change_rejected_when_order_closed_or_cancelled',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_update_change_holds_then_compensates_fifo',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_change_without_declared_step_is_idempotent_noop',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_change_declaration_reads_snapshot_not_task_meta',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_compensating_task_refuses_change_hold',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_cancel_change_compensates_lifo_and_cancels_open_tasks',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_rejected_compensation_keeps_change_hold',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_replan_supersedes_old_run_and_progress_reports_replaced',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_change_rechecks_order_status_after_hold',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_released_hold_reactivates_suspended_task',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_applied_change_emits_audit_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/fulfillment/test_orchestration_change.py::test_rejected_change_emits_rejected_event',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/inventory/test_inventory_aging.py::test_t1_migration_adds_nullable_column_and_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/inventory/test_inventory_aging.py::test_t18_migration_rejects_old_sqlite',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/inventory/test_inventory_aging.py::test_backfill_script_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_no_subscriber_marks_delivered_with_reason[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_partial_delivery_marks_delivered_partial[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_all_failed_marks_failed_and_schedules_backoff[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_manual_retry_only_resets_failed_part[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_manual_retry_attempts_monotonic[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_auto_retry_due_deliveries[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::TestRetryAPI::test_admin_retry_then_debounced',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::TestRetryAPI::test_non_owner_forbidden',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::TestRetryAPI::test_retry_all_permission_allowed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::TestRetryAPI::test_missing_event_404',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_publish_idempotency_key_dedupes_events[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_permanent_error_marks_dead[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_exhausted_attempts_marks_dead[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_aged_delivery_is_expired_by_retry_due[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_manual_retry_accepts_dead[0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_retry.py::test_v291_migration_is_idempotent_and_verified',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_generated_ddl_matches_itself',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_drift_detects_missing_column_type_and_check',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_v256_rebuild_preserves_data_and_enforces_check',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_v256_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_v256_keeps_dependent_views_and_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_v257_aligns_type_check_and_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_v257_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_apply_adds_missing_column_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/schema/test_schema_single_source.py::test_apply_aligns_type_and_check_in_one_rebuild',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/purchase/test_supplier_item_info.py::TestGenericBOCrud::test_create_read_update_delete',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/purchase/test_supplier_item_info.py::TestGenericBOCrud::test_create_missing_required_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_resolve_variant_ranking_window_cache_and_tenant_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_ambiguous_tie_flag_and_invalid_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_variant_target_unavailable_fail_closed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_decision_table_route_simulate_explain_and_context_facts',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_decision_definition_service_route_and_explain',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_trace_records_variant_hit_and_candidates',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant_resolution.py::test_dry_run_context_snapshot_and_snapshot_variant_resolution',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveScoring::test_org_specific_beats_wildcard',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveScoring::test_type_specific_beats_wildcard',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveScoring::test_seq_breaks_tie',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveScoring::test_id_breaks_tie_when_seq_equal',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveScoring::test_no_active_rule',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveScoring::test_validity_window_is_end_exclusive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveCurrency::test_rule_currency_mismatch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveCurrency::test_rule_currency_is_case_insensitive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveRateTable::test_pinned_table_must_be_approved',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveRateTable::test_pinned_table_currency_must_match',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveRateTable::test_pinned_table_org_scope',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveRateTable::test_auto_table_prefers_org_specific',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveRateTable::test_auto_table_requires_currency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveRateTable::test_auto_table_needs_approved_candidate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestPreferredRateTable::test_preferred_table_wins_over_pinned',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestPreferredRateTable::test_preferred_wins_over_auto_candidate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestPreferredRateTable::test_preferred_draft_falls_back_to_pinned',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestPreferredRateTable::test_preferred_currency_mismatch_falls_back',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestPreferredRateTable::test_preferred_out_of_scope_falls_back',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestPreferredRateTable::test_missing_preferred_falls_back',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveCodes::test_procedure_and_sequence_codes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestResolveCodes::test_sequence_code_none_when_not_declared',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_zero_qty_fails_without_calling_pricing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_missing_item_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_no_rule_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_no_candidates_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_dry_run_without_hit_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_success_derives_unit_price_from_amount',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_persist_true_writes_result_id',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestDetermineLine::test_pricing_exception_degrades_to_failed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestSlotKeys::test_two_slot_sequence_builds_customer_slot_first',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestSlotKeys::test_empty_customer_skips_first_slot',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_determination_service.py::TestSlotKeys::test_single_slot_sequence_ignores_customer',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_plural_fallback_versions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_plural_fallback_sub_domains',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_relationship_prefix_target',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_relationship_prefix_source',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_singular_still_works',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_unregistered_table_falls_back_silently',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_non_fk_field_passthrough',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestFkStructuringFixR018::test_values_in_data_returns_structured_for_fk',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestAuditLogIntegrationR018::test_create_service_module_writes_structured_fk',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestAuditLogIntegrationR018::test_create_with_no_data_keeps_record_fallback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestRenderValueHelper::test_render_value_dict_to_json',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestSystemFieldsFilterR018::test_create_permission_set_filters_system_fields',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestSystemFieldsFilterR018::test_update_filters_system_fields',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestSystemFieldsFilterR018::test_version_id_fk_not_filtered_as_redundant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestSystemFieldsFilterR018::test_version_name_redundant_filtered',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestExtraDataUtf8R018::test_extra_data_chinese_stored_as_utf8',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_log_fk_structuring_r018.py::TestExtraDataUtf8R018::test_extra_data_chinese_readable_after_round_trip',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_flag_off_uses_legacy_path',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_flag_on_calls_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_returns_true_skips_legacy',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_returns_false_falls_back_to_legacy',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_exception_falls_back_safely',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_admin_skips_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_no_user_info_skips_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_wildcard_permission_skips_hook',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_allows_when_intent_matches',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_denies_when_intent_not_matches',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_no_intent_falls_back_to_legacy',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_action_name_mapping_create',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_action_name_mapping_delete',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_multiple_targets_all_must_pass',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_any_target_denies_raises',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_empty_include_allows_all',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/write/test_write_scope_phase2_hook.py::TestWriteScopePhase2Hook::test_hook_exclude_denies',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_unknown_action_and_permission_denied',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_reply_and_claim_delegate_and_write_ledger',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_evidence_action_delegates_case_evidence',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_refund_adjust_always_requires_approval_and_is_blocked_until_approved',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_manual_refund_rejected_cannot_execute',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_refund_request_threshold_uses_parameter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_api_action_and_ledger',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_api_approval_state_machine',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_compensate_action_threshold_and_delegate',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_actions.py::test_helpdesk_action_whitelist_and_close_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_permissions_and_default_set_grants',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_quality_menus_upserted_and_old_menus_removed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_v632_rerun_idempotent_and_case_no_bound',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_v635_enum_seed_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_v644_calibration_permissions_and_menus',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_v648_aql_sampling_plan_permissions_menu_param',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/architecture/test_quality_permission_menu_single_source.py::test_v641_override_permission_and_params_seed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestViewContent::test_only_legal_entity_org_visible',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestViewContent::test_narrower_than_base_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestViewContent::test_selected_columns_resolvable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestViewContent::test_base_table_unaffected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestMirrorParity::test_view_set_equals_function_judgement',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestDisplayFallback::test_org_id_outside_view_still_resolvable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestDisplayFallback::test_resolve_hit_inside_view',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f1/test_f1_le_org_legal_entity_view.py::TestCandidateStatusFilter::test_inactive_excluded_from_candidates_but_resolvable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_handlers_comprehensive.py::TestAuditHandlersWithRealDatabase::test_archive_handler_real_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_handlers_comprehensive.py::TestAuditHandlersWithRealDatabase::test_cleanup_handler_real_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_handlers_comprehensive.py::TestAuditHandlersWithRealDatabase::test_retry_handler_real_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationRollback::test_down_removes_migrated_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationRollback::test_down_preserves_manual_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationRollback::test_down_clears_migration_record',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationRollback::test_down_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_null_dimension_values',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_all_scope_mode_with_null_values',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_malformed_json_dimension_values',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_empty_condition_text',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_null_condition_text',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_missing_resource_type_skipped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_empty_old_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationEdgeCases::test_missing_old_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationToDerivationE2E::test_migrated_rules_can_be_derived',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationToDerivationE2E::test_migrated_data_scope_correctness',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationVersionRecording::test_migration_version_recorded',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationVersionRecording::test_migration_version_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationIdempotentCleanup::test_down_then_up_equals_first_migration',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationIdempotentCleanup::test_double_up_duplicates_records',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/permission/test_permission_migration_p44.py::TestMigrationIdempotentCleanup::test_recommended_workflow_down_then_up',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestInheritance::test_parent_is_baseline_calendar',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestInheritance::test_mask_is_override_not_merge',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_both_tables_created',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_date_column_is_datetime',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_no_updated_at_physical_column',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_calendar_day_audit_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_unique_index_created',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_code_unique_index_created',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_duplicate_code_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestBuild::test_day_mask_defaults_applied',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestCalendarDay::test_unique_constraint_same_date_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestCalendarDay::test_same_date_different_calendar_allowed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestCalendarDay::test_crud_roundtrip',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestCalendarDay::test_no_record_means_standard',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/f4/test_f4_calendar.py::TestCalendarDay::test_date_range_query',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentDAO::test_upsert_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentDAO::test_upsert_overwrite',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentDAO::test_get_intents_for_bo_action',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentDAO::test_mark_stale',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentDAO::test_clear_stale',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentDAO::test_delete_for_role',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_owner_grants_admin',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_exclude_denies_even_if_include_allows',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_include_allows_matching_record',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_include_denies_non_matching_record',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_empty_include_means_all',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_no_intent_allows_all',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_owner_overrides_exclude',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_runtime_variable_in_include',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestEffectiveIntentChecker::test_action_independent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/effective/test_effective_intents.py::TestDerivationMode::test_static_mode_stores_explicit_values',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_v612_permissions_and_role_sets_idempotent_and_rollback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_bulk_actions_per_case_receipts',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_bulk_actions_http',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_export_requires_permission_and_audits',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_knowledge_recommendation_follows_category_and_visibility',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_knowledge_feedback_lands_in_table',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_knowledge_feedback_http',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_detail_pii_reveal_requires_permission_and_audits',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_batch_route_alias',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_sidebar_meta_options_and_lists',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_p1_bulk_export_knowledge.py::test_evidence_attachment_upload_permission_and_scope',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_outbox_backoff_dead_and_replay',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_outbox_replay_dead_range_by_dead_at',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_outbox_replay_dead_range_limit_and_validation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_outbox_backoff_disabled_retries_immediately',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_outbox_dedupe_key_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_outbox_stats_delivered_24h',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_notification_templates_seed_and_render',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_notification_template_channel_skip',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_all.py::test_migration_v230_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_v246_installs_tables_indexes_and_seeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_v246_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_create_run_is_idempotent_by_run_key',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_create_run_unknown_job_returns_none',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_create_run_snapshots_params',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_claim_only_once',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_start_requires_claim_owner',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_renew_lease_only_owner',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_finish_success',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_finish_failure_schedules_retry_then_dead',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_manual_retry_reopens_dead_run',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_cancel_blocks_claim_and_finish',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_reclaim_expired_moves_to_retrying_once',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_reclaim_expired_dead_when_attempts_exhausted',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_advance_trigger_is_optimistic',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_pending_runs_filters_by_schedule',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_list_runs_filters_and_validates',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_v246_migrate_and_verify_on_file_db',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_update_job_applies_whitelist_with_readback',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_trigger_crud_roundtrip',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_complete_once_trigger_matches_next_run_at',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_list_runs_filters_by_source_and_trigger_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_overview_by_job_aggregates_trigger_and_run',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_update_progress_requires_active_run_and_throttles',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_update_result_only_while_active',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_job_context_report_progress_and_cancel',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_run_to_task_status_projection',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_export_executor_writes_result_and_progress',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_export_executor_failure_returns_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/job/test_job_ledger_all.py::test_export_executor_requires_object_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_create_rule',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_list_rules_by_role',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_list_all_rules',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_get_single_rule',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_get_nonexistent_rule_returns_404',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_update_rule',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_delete_rule',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionRulesV2Crud::test_create_rule_validates_required_fields',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestEffectiveIntentsCrud::test_list_intents_by_role',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestEffectiveIntentsCrud::test_list_intents_filter_by_bo',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestEffectiveIntentsCrud::test_update_intent_data_scope',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestEffectiveIntentsCrud::test_delete_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestDerivationTrigger::test_trigger_derivation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestDerivationTrigger::test_derive_empty_role',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestSqlPreview::test_sql_preview_with_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestSqlPreview::test_sql_preview_no_intent_returns_default_deny',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestSqlPreview::test_sql_preview_with_user_id_variable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestCompletenessCheck::test_completeness_green',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestCompletenessCheck::test_completeness_red_no_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestCompletenessCheck::test_completeness_yellow_stale',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestRoleDiff::test_role_diff',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestRoleDiff::test_role_diff_identical',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionSimulate::test_simulate_allow',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionSimulate::test_simulate_deny_no_intent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionSimulate::test_simulate_deny_exclude',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_unified_permission_api.py::TestPermissionSimulate::test_simulate_missing_params_returns_400',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_trigger_gates.py::test_l25_s8_doc_flow_evaluation_gates_registered',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_seed.py'
                 '::test_seed_check_apply_idempotent_and_sync_drift'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_seed.py'
                 '::test_seed_cli_json_exit_codes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_action_meta_has_display_fields'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_active_with_remind_capability'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_active_without_remind_capability'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_ui_actions.py::test_admin_gets_rebuild',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_draft_offers_submit_and_cancel'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_external_can_download_ready_evidence'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_external_has_no_platform_actions'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_ui_actions.py::test_inject_actions_batch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_pending_bundle_is_ignored'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_pending_offers_cancel_only'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_ready_bundle_appended_after_evidence'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_terminal_offers_evidence[completed]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_terminal_offers_evidence[declined]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_terminal_offers_evidence[expired]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_ui_actions.py'
                 '::test_terminal_offers_evidence[failed]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestBackfill::test_already_encrypted_rows_are_skipped'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestBackfill::test_batch_pagination_processes_all_rows'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestBackfill::test_dry_run_does_not_write'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestBackfill::test_encrypts_and_derives_hash_and_last4'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestBackfill::test_idempotent_second_run'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestBackfill::test_missing_table_is_skipped'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pii/test_pii_backfill.py'
                 '::TestReadGuard::test_missing_state_table_is_not_running'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pii/test_pii_backfill.py::TestReadGuard::test_state_transitions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_document_preview.py'
                 '::test_get_document_missing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_document_preview.py'
                 '::test_get_document_tenant_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_document_preview.py'
                 '::test_sign_token_allows_own_document'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_document_preview.py'
                 '::test_sign_token_rejects_foreign_document'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_document_preview.py'
                 '::test_signed_attachment_preferred_and_inline'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/per/test_per_app_migration_runner_probe.py'
                 '::TestPerAppMigrationRunner::test_idempotent_second_run_skipped'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/per/test_per_app_migration_runner_probe.py'
                 '::TestPerAppMigrationRunner::test_nothing_lands_in_platform_db'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/per/test_per_app_migration_runner_probe.py'
                 '::TestPerAppMigrationRunner::test_runner_uses_passed_dir_not_default_meta_dir'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/per/test_per_app_migration_runner_probe.py'
                 '::TestPerAppMigrationRunner::test_sql_migration_content_really_applied'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/per/test_per_app_migration_runner_probe.py'
                 '::TestPerAppMigrationRunner::test_state_is_per_db_no_global_coupling'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/per/test_per_app_migration_runner_probe.py'
                 '::TestPerAppMigrationRunner::test_version_table_and_lock_land_in_app_db'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_public_verify_api.py::test_expired_record_returns_expired',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_public_verify_api.py'
                 '::test_malformed_code_returns_invalid_without_lookup'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_public_verify_api.py'
                 '::test_repeated_misses_trigger_429_with_retry_after'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_public_verify_api.py'
                 '::test_revoked_or_draft_status_returns_invalid'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_public_verify_api.py::test_success_clears_failure_counter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_public_verify_api.py::test_unassembled_registry_returns_503',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_public_verify_api.py::test_unknown_code_returns_404_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_public_verify_api.py::test_valid_code_returns_whitelist_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_public_verify_api.py::test_voided_status_returns_expired',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_acknowledge_is_independent_from_read_at'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_batch_info_persisted_with_short_expiry'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_error_message_persisted_and_rendered'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_event_status_projection_uses_max_delivered_at'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_info_message_not_persisted_by_default'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_message_source_delivery_is_idempotent_and_lands_in_inbox'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_occurrences.py'
                 '::test_same_transaction_same_message_deduped'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_callback.py'
                 '::test_callback_idempotent_and_completes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_callback.py'
                 '::test_duplicate_idempotency_key_returns_same_request'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_callback.py::test_event_hash_chain',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_callback.py'
                 '::test_external_origin_cannot_submit'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_callback.py'
                 '::test_invalid_signature_writes_nothing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_callback.py'
                 '::test_parallel_active_request_on_same_document_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_callback.py'
                 '::test_rebuild_recovers_status'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestAllOrNone::test_all_or_none_false_partial_success'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestAllOrNone::test_all_or_none_true_all_success'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestAllOrNone::test_all_or_none_true_rollback_on_failure'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestOptimisticLock::test_update_with_version_conflict'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestOptimisticLock::test_update_with_version_conflict_rolls_back_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestOptimisticLock::test_update_with_version_in_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestOptimisticLock::test_update_with_version_success'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestOptimisticLock::test_update_without_version_backward_compat'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestOptimisticLock::test_version_increments_on_each_update'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestWALCheckpoint::test_auto_checkpoint_after_commits'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestWALCheckpoint::test_checkpoint_executes_without_error'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_advanced.py'
                 '::TestWALCheckpoint::test_checkpoint_method_exists'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/integration/test_integration_route_delivery.py'
                 '::test_rule_hit_creates_system_delivery'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/integration/test_integration_route_delivery.py'
                 '::test_subscription_on_rule_connection_is_duplicate_suppressed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestPerDatabaseInstances::test_different_paths_yield_different_instances'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestPerDatabaseInstances::test_instances_listing_reflects_both_databases'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestPerDatabaseInstances::test_same_path_reuses_single_instance'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestPerDatabaseWriteQueues::test_each_database_has_its_own_write_queue'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestPerDatabaseWriteQueues::test_stopping_one_queue_leaves_the_other_running'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestPerDatabaseWriteQueues::test_write_threads_are_independent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestShutdownOrchestration::test_primary_already_in_cache_is_not_double_processed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestShutdownOrchestration::test_repeated_stop_is_noop'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestShutdownOrchestration::test_shutdown_covers_every_database'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestShutdownOrchestration::test_shutdown_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/multi/test_multi_db_isolation.py'
                 '::TestWriteIsolation::test_writes_land_only_in_their_own_database'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/change/test_change_event_interceptor.py'
                 '::TestChangeEventInterceptor::test_create_publishes_canonical_event'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/change/test_change_event_interceptor.py'
                 '::TestChangeEventInterceptor::test_delete_falls_back_to_old_data'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/change/test_change_event_interceptor.py'
                 '::TestChangeEventInterceptor::test_publish_failure_is_fail_open'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/change/test_change_event_interceptor.py'
                 '::TestChangeEventInterceptor::test_should_execute_false_for_read_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/change/test_change_event_interceptor.py'
                 '::TestChangeEventInterceptor::test_should_execute_short_circuits_without_config'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/change/test_change_event_interceptor.py'
                 '::TestChangeEventInterceptor::test_update_uses_post_write_row'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_batch_insert_no_auto_commit_in_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_begin_transaction_enters_explicit_mode'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_commit_exits_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_delete_auto_commit_outside_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_delete_no_auto_commit_in_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_double_begin_transaction_is_noop'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_foreign_keys_enabled'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_in_transaction_property'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_insert_auto_commit_outside_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_insert_no_auto_commit_in_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_rollback_exits_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_savepoint_create_and_rollback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_savepoint_nested'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_transaction_context_manager_commit'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_transaction_context_manager_rollback_on_exception'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_update_auto_commit_outside_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/transaction/test_transaction_basic.py'
                 '::TestTransactionBasic::test_update_no_auto_commit_in_transaction'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_poll.py::test_external_import_not_polled',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/signature/test_signature_poll.py::test_handler_polls_pending',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_poll.py'
                 '::test_poll_applies_events_and_dedupes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_poll.py'
                 '::test_poll_pending_scans_and_remind'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_poll.py'
                 '::test_poll_skips_fresh_and_unsupported'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestAuth::test_unauthenticated',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestAuth::test_without_permission',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_date_only_is_inclusive',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_filters_and_field_mapping',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_invalid_pagination[params0]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_invalid_pagination[params1]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_invalid_pagination[params2]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_invalid_pagination[params3]',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_invalid_result_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_invalid_user_id_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestQuery::test_pagination',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_access_audit_api.py'
                 '::TestQuery::test_success_metadata_only_and_tenant_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_access_audit_api.py'
                 '::TestQueryAudit::test_query_itself_is_audited'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestRange::test_from_after_to',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestRange::test_invalid_format',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestRange::test_required',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_access_audit_api.py::TestRange::test_span_over_31_days',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_draft_import.py'
                 '::test_api_import_and_patch'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_draft_import.py'
                 '::test_api_rebuild_admin_only'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_draft_import.py'
                 '::test_import_completed_marks_tasks_and_documents'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_draft_import.py'
                 '::test_import_external_states_events_and_guard'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_draft_import.py'
                 '::test_update_draft_fields_and_replace_children'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_draft_import.py'
                 '::test_update_draft_rejects_non_draft_and_external'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestDeriveHandler::test_replayed_entries_are_passed_through'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestDeriveHandler::test_service_error_is_returned_as_failure'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestDeriveHandler::test_source_id_list_creates'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_cancel_reverses_once_and_replays'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_compensate_appends_reversal_edge'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_none_mode_skips'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_partial_creates_counter_edge'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_partial_requires_ref_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_unknown_mode_returns_failure'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_doc_flow_action_executor.py'
                 '::TestReverseHandler::test_update_creates_red_ink_edge'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_allowed_actions_follow_can_fail'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_api_reason_required'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_api_requires_permission'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_cross_tenant_is_404'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_records_reason_event_and_skips_tasks'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_rejects_draft_and_terminal'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_rejects_external_request'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_fail_action.py'
                 '::test_fail_requires_reason_and_writes_nothing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_cache_invalidated_after_write'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_contract_type_filter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_effective_period_filter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_ordering_priority_then_rule_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_platform_rule_inherited'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_rules_for_contract_derives_context'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_tenant_addition_and_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_tenant_disable_suppresses_platform'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_tenant_override_wins'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/contract/test_contract_clause_rule_service.py'
                 '::test_trigger_parity_with_legacy_rules'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_audit_failure_rolls_back_deletes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_batch_size_cannot_exceed_hard_cap'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_retention.py::test_delete_allowed_with_purge_ctx',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_delete_rejected_without_purge_ctx'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_maintenance_handler_returns_summary'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_purge_all_tenants_respects_global_cap'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_retention.py::test_purge_scoped_to_single_tenant',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_retention.py::test_purge_writes_retention_audit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_retention_boundary_default_three_years'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_retention.py::test_retention_days_configurable',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_retention.py'
                 '::test_single_run_capped_at_1000_rows'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::TestInboxAPI::test_get_inbox'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::TestInboxAPI::test_get_unread_count'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/message/test_message_center_inbox.py::TestInboxAPI::test_read_all',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::TestInboxAPI::test_read_item'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::TestInboxAPI::test_read_missing_item_404'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::test_cannot_operate_other_users_inbox[0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::test_dismiss_excluded_from_unread_but_kept_in_all[0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::test_dispatch_twice_is_idempotent[0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::test_in_app_delivery_creates_inbox_row[0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::test_inbox_text_uses_metadata_labels[0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/message/test_message_center_inbox.py'
                 '::test_read_flags_and_unread_count[0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_chain_contracts.py'
                 '::TestScaleChain::test_boundary_qty_belongs_to_upper_tier'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_chain_contracts.py'
                 '::TestScaleChain::test_failed_path_exposes_empty_scales'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_chain_contracts.py'
                 '::TestScaleChain::test_large_qty_hits_second_tier'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_chain_contracts.py'
                 '::TestScaleChain::test_no_scale_still_prices_and_scales_empty'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_chain_contracts.py'
                 '::TestScaleChain::test_small_qty_hits_first_tier'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_hold.py'
                 '::test_discard_is_terminal_and_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_hold.py'
                 '::test_expire_writes_one_exception_event'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_hold.py'
                 '::test_hold_same_message_different_payload_conflicts'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_hold.py'
                 '::test_hold_stores_without_business_write'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_hold.py'
                 '::test_replay_persists_and_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_owd.py'
                 '::TestDeriveWithOwd::test_derive_applies_owd_for_unconfigured_bo'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_owd.py'
                 '::TestDeriveWithOwd::test_derive_private_bo_no_owd_intent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/single/test_single_point_trace.py'
                 '::TestOperationStatusProjection::test_携带其它字段时状态仍不变'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/single/test_single_point_trace.py'
                 '::TestOperationStatusProjection::test_通用更新不能手工推进状态'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/single/test_single_point_trace.py'
                 '::TestSinglePointTrace::test_一次迁移只产生一条事件与一条_worklog'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/single/test_single_point_trace.py'
                 '::TestSinglePointTrace::test_事件与_worklog_一一对应'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/single/test_single_point_trace.py'
                 '::TestSinglePointTrace::test_任务迁移重算工序状态投影'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestEnsureTable::test_bo_ids_roundtrip_as_json'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestEnsureTable::test_ensure_table_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestInstall::test_force_install_backs_up_and_upgrades'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestInstall::test_install_extracts_app_dir'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestInstall::test_install_twice_without_force_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestInstall::test_install_writes_registry'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestInstall::test_list_installed_sorted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestMigrationV090::test_downgrade_drops_table'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestMigrationV090::test_migrate_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestMigrationV090::test_migrate_then_verify'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestUninstall::test_uninstall_keeps_unrelated_menus'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestUninstall::test_uninstall_purge_files'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestUninstall::test_uninstall_removes_menus_and_registry'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestUninstall::test_uninstall_unknown_app_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/app/test_app_installer.py'
                 '::TestUninstall::test_uninstall_works_after_dir_deleted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_01_upload_and_link',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_02_sha256_dedupe',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_03_duplicate_link',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment.py'
                 '::test_tc_at_07_target_delete_invalidates_link'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_10_too_large_no_residue',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment.py'
                 '::test_tc_at_12_path_traversal_filename'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_14_missing_file_410',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/attachment/test_attachment.py'
                 '::test_tc_at_21_target_delete_keeps_link_row'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/attachment/test_attachment.py::test_tc_at_23_uuid_task_target',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestBoundedCache::test_evicts_idle_sources_over_cap'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestBoundedCache::test_recently_used_sources_are_kept'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestClearCache::test_clear_cache_disconnects_all'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestDataSourceLeakDetection::test_data_source_leak_error_raised_in_strict_mode'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestDataSourceLeakDetection::test_data_source_leak_warning_logged_not_raised_in_normal_mode'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestDataSourceLeakDetection::test_list_data_source_instances'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestDisconnectEvicts::test_disconnect_evicts_from_cache'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestGetDataSourceCache::test_100_calls_create_only_one_instance'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestGetDataSourceCache::test_cache_stats_hits_misses'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestGetDataSourceCache::test_different_db_path_returns_different_instance'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestGetDataSourceCache::test_same_db_path_returns_same_instance'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestMultiAppDataSourceScale::test_multi_app_after_grace_period_no_raise_in_normal_mode'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestMultiAppDataSourceScale::test_multi_app_after_grace_period_raises_in_strict_mode'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestMultiAppDataSourceScale::test_multi_app_within_grace_period_no_raise'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestPerformance::test_cached_call_is_fast'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/datasource/test_datasource_cache.py'
                 '::TestPoolInitCountMetric::test_pool_init_count_metric_reported'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # P2 第七十二批 sqlite-only 用例级登记（254）
    {
        'test': ('meta/tests/service/ac008/test_ac008_cartesion.py'
                 '::TestCartesionAC008::test_ac008_1_domain_all_sub_domain_specific_keeps_explicit'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/ac008/test_ac008_cartesion.py'
                 '::TestCartesionAC008::test_ac008_2_only_domain_all_inherits_chain'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/ac008/test_ac008_cartesion.py'
                 '::TestCartesionAC008::test_ac008_3_only_sub_domain_specific_unchanged'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/ac008/test_ac008_cartesion.py'
                 '::TestCartesionAC008::test_ac008_4_domain_specific_sub_domain_specific_inherit_0'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py'
                 '::test_schema_metadata_matches_lookup_store_columns'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py'
                 '::test_lookup_tenant_override_and_inactive_shield'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py'
                 '::test_hooks_lookup_map_uses_tenant_override_and_cache_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py'
                 '::test_derive_row_data_uses_tenant_override_and_reports_missing_lookup'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_lookup_metadata.py'
                 '::test_v672_migration_rebuilds_key_and_rolls_back'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/import/test_import_with_parent_resolution.py'
                 '::test_01_create_with_parent_code'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/import/test_import_with_parent_resolution.py'
                 '::test_02_update_with_parent_code'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/import/test_import_with_parent_resolution.py'
                 '::test_03_resolve_with_version_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/import/test_import_with_parent_resolution.py'
                 '::test_04_resolve_multiple_levels'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/import/test_import_with_parent_resolution.py'
                 '::test_05_parent_not_found_error'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_generates_ready_bundle_and_verifies'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_verify_detects_tampered_events'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_rejects_non_terminal_request'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_missing_signed_and_provider_evidence_marked'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_failure_records_failed_bundle'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_api_generates_and_downloads_bundle'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/signature/test_signature_evidence.py'
                 '::test_api_evidence_failure_and_download_conflict'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_customer_group_key.py'
                 '::TestCustomerGroupKey::test_group_price_hits_over_item_price'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_customer_group_key.py'
                 '::TestCustomerGroupKey::test_customer_without_group_falls_back'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_customer_group_key.py'
                 '::TestCustomerGroupKey::test_missing_relation_yields_item_price'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_customer_group_key.py'
                 '::TestCustomerGroupKey::test_earlier_org_slot_wins_over_group_slot'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_customer_group_key.py'
                 '::TestCustomerGroupKey::test_scale_and_group_do_not_interfere'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_010_同步完成回写outputs与事件账'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_011_异步补全保持in_progress'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_012_needs_review转waiting_approval'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_013_success_false归位failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_014_handler抛异常归位failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_015_前置条件未满足归位failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_016_未知action归位failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestThreeStates::test_TC_B2_017_needs_review未配置审核人归位failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_bo_action_executor.py::TestIdempotency::test_TC_B2_030_重放不重复执行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_bo_action_executor.py::TestIdempotency::test_TC_B2_031_幂等键口径',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_bo_action_executor.py::TestIdempotency::test_TC_B2_032_异步重放不再开单',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_bo_action_executor.py::TestEntryGuards::test_TC_B2_040_任务不存在',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestEntryGuards::test_TC_B2_041_executor类型不符'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestEntryGuards::test_TC_B2_042_缺少action_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_bo_action_executor.py::TestEntryGuards::test_TC_B2_043_状态不可执行',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/unit/test_bo_action_executor.py'
                 '::TestEntryGuards::test_TC_B2_044_验收守卫fail_closed并回滚'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerInit::test_init_scheduler'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerInit::test_register_handler'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerInit::test_register_queue'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerLifecycle::test_start_scheduler'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerLifecycle::test_stop_scheduler'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerLifecycle::test_get_status'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerLifecycle::test_reload'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/task/test_task_scheduler.py'
                 '::TestTaskSchedulerFailureRetry::test_execution_record_created'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_discount.py'
                 '::TestDeterminationAdjustments::test_trace_carries_adjustment_amounts'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_discount.py'
                 '::TestDeterminationAdjustments::test_unit_price_derived_from_adjusted_net'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_discount.py'
                 '::TestDeterminationAdjustments::test_no_adjustment_reports_zero_amounts'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_discount.py'
                 '::TestDeterminationAdjustments::test_negative_net_fails_with_reason'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/pricing/test_pricing_discount.py'
                 '::TestDeterminationAdjustments::test_negative_net_is_not_persisted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_order_exchange_rate_conversion.py'
                 '::TestDetermineLineConversion::test_cross_currency_divides_by_rate_and_traces'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_order_exchange_rate_conversion.py'
                 '::TestDetermineLineConversion::test_rounding_two_decimals_half_up'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_order_exchange_rate_conversion.py'
                 '::TestDetermineLineConversion::test_missing_rate_fails_currency_mismatch'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_order_exchange_rate_conversion.py'
                 '::TestDetermineLineConversion::test_same_currency_zero_regression'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/merge/test_merge_manual_intents.py'
                 '::TestMergeManualIntentsEndToEnd::test_derive_includes_manual_grant'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/merge/test_merge_manual_intents.py'
                 '::TestMergeManualIntentsEndToEnd::test_derive_applies_manual_deny'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_priority_value'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_should_execute_create_with_kt'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_should_execute_update_with_kt'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_should_execute_delete_with_kt'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_should_execute_create_no_kt'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_generates_code_when_empty'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_skips_when_code_provided'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_does_not_generate_on_update'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_no_kt_config'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_kt_disabled'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_auto_suggest_off'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_no_code_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_after_action_does_nothing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestKeyTemplateInterceptor::test_before_action_increments_sequence'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_resolve_source_code_from_business_objects'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_resolve_target_code_from_business_objects'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_resolve_both_source_and_target'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_relationship_code_ends_with_sequence'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_relationship_sequence_increments_per_pair'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_relationship_priority_value_unchanged'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_relationship_skips_when_code_provided'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/key/test_key_template_all.py'
                 '::TestRelationshipKeyTemplate::test_relationship_skips_when_bo_id_invalid'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_audit_api.py::TestAuditCompensation::test_get_failed_audit_logs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_audit_api.py::TestAuditCompensation::test_retry_failed_record',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_audit_api.py'
                 '::TestAuditCompensation::test_non_failed_not_retryable'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_audit_api.py'
                 '::TestAuditCompensation::test_failed_logs_have_error_message'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_audit_api.py'
                 '::TestAuditCompensation::test_retry_count_initial_value'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_audit_api.py::TestAuditLogV2::test_audit_service_v2_fields',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_audit_api.py'
                 '::TestAuditUnified::test_audit_update_only_records_changed_fields'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_audit_api.py'
                 '::TestAuditUnified::test_audit_update_with_null_values'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_audit_api.py'
                 '::TestAuditUnified::test_audit_create_all_fields_recorded'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_framework_all.py::test_plan_is_read_only',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_plan_rejects_missing_dependency'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_apply_without_compare_is_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_repeat_apply_same_version_is_noop'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_partial_failure_keeps_no_applied_row'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_verify_detects_target_drift'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_rollback_restores_backup_directory'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/migration/test_migration_framework_all.py'
                 '::test_failed_install_restores_backup_and_removes_partial'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/foreign/test_foreign_key_resolution.py'
                 '::test_01_resolve_parent_by_business_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/foreign/test_foreign_key_resolution.py'
                 '::test_02_resolve_parent_not_found'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/foreign/test_foreign_key_resolution.py'
                 '::test_03_resolve_with_version_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/foreign/test_foreign_key_resolution.py'
                 '::test_04_resolve_multiple_levels'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/foreign/test_foreign_key_resolution.py'
                 '::test_05_resolve_with_existing_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/menu/test_menu_reverse_derivation.py'
                 '::TestDeriveWithMenus::test_derive_returns_derived_menus'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/menu/test_menu_reverse_derivation.py'
                 '::TestDeriveWithMenus::test_derive_returns_reverse_suggestions'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/menu/test_menu_reverse_derivation.py'
                 '::TestDeriveWithMenus::test_derive_menu_intents_added_to_effective'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/bo/test_hierarchy_bo.py'
                 '::TestSetCurrentAction::test_set_current_action_execution'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_create_role_basic'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_create_role_with_description'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_create_role_duplicate_code'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_read_role_by_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_read_role_with_computed_fields'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_update_role_basic'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_update_role_description'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_update_role_code_forbidden'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_delete_role_basic'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_delete_role_with_user_association'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_list_role_pagination'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_list_role_with_filter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_list_role_with_sorting'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_list_role_with_search'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/object/test_object_adaptation_role.py'
                 '::TestRoleCRUD::test_role_detail_yaml_config'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_rule_all.py'
                 '::test_v283_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_rule_all.py'
                 '::test_rule_recipient_gets_delivery_and_inbox'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_rule_all.py'
                 '::test_rule_recipient_delivery_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/notification/test_notification_rule_all.py'
                 '::test_rule_recipient_redelivers_without_subscription'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/phase2/test_phase2_integration.py'
                 '::TestPipelineToAdapterIntegration::test_pipeline_output_is_usable_by_adapter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/phase2/test_phase2_integration.py'
                 '::TestPipelineToAdapterIntegration::test_pipeline_write_level_derives_update_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition_tenant.py'
                 '::TestSchemaTenantFace::test_generated_ddl_has_tenant_keys'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition_tenant.py'
                 '::TestTenantTemplateCopy::test_promote_and_copy_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition_tenant.py'
                 '::TestTenantTemplateCopy::test_copy_rejects_platform_target'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition_tenant.py'
                 '::TestTenantTemplateCopy::test_normalize_rebinds_cross_tenant_refs'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition_tenant.py'
                 '::TestGuardAndResolverTenant::test_line_type_resolver_filters_by_tenant'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyMigrationTest::test_migrate_backfill_parity_idempotent_rollback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyMigrationTest::test_verify_detects_closure_drift_and_overlap'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_default_hierarchy_unique_and_grantable_guard'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_draft_validation_errors'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_future_version_does_not_project_legacy_parent_early'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_management_and_security_cutover_projection'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_parity_report_detects_parent_drift'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_publish_order_and_overlap_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_publish_switches_version_and_rebuilds_closure'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/org/test_org_hierarchy_service.py'
                 '::HierarchyServiceWriteTest::test_readonly_write_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_policy_table_and_indexes_real'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_policy_valid_and_canonical'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_policy_scope_must_exist'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_policy_active_priority_unique'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batch/test_batch_selection_policy.py::test_policy_rule_whitelist',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_scope_order_item_over_group_and_org'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_same_scope_priority_and_zero_result_falls_through'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_first_hit_stops_evaluation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_no_policy_raises_and_audits_failure'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_all_policies_zero_raises_no_match'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_default_predicate_excludes_blocked_inspection_closed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_allow_blocked_opens_blocked_and_inspection_but_not_closed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_grade_sort_puts_nulls_last'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_qty_uom_pass_through_does_not_filter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/batch/test_batch_selection_policy.py::test_success_audit_payload',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_zero_stock_batch_excluded'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_fefo_order_and_allocate_split'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_shelf_life_days_excludes_near_expiry'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_single_batch_shortage_raises'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_allocate_shortage_raises'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_mrsl_warn_keeps_near_expiry_and_enqueues'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_mrsl_block_excludes_near_expiry'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_mrsl_off_when_threshold_zero'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/batch/test_batch_selection_policy.py'
                 '::test_mrsl_ignored_when_flag_off'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_simple_rule_derives_intents'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_write_level_includes_create_update'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_admin_level_includes_delete'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_exclude_conditions_become_data_scope_exclude'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_data_scope_include_from_conditions'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_empty_include_means_all'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_derivation_result_returns_summary'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_multiple_rules_same_bo_merges'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_stale_marking_after_derive'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestPermissionDerivationPipeline::test_no_rules_produces_no_intents'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestCartesianProductInPipeline::test_cartesion_preserved_in_pipeline'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_migration_runs_without_error'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_dim_scope_include_converted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_dim_scope_all_converted_to_empty_include'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_dim_scope_exclude_converted_to_exclude_conditions'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_perm_rule_include_converted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_perm_rule_denied_converted_to_exclude'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_perm_rule_with_and_combination'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/derivation/test_derivation_pipeline.py'
                 '::TestDataMigrationToV2::test_migration_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[customer_sales_orgs-payload0]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[party_addresses-payload1]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[salespersons-payload2]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[customer_salesperson_assignments-payload3]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[territories-payload4]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[territories-payload5]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/wave1/test_wave1_master_data_schema.py'
                 '::test_dangling_fk_rejected[salesperson_territory_assignments-payload6]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_migrate_creates_model_enums_permissions_and_menus'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_migrate_backfills_only_single_qty_and_skips_duplicates'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/serial/test_serial_number_all.py::test_migrate_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_rollback_removes_model_and_keep_item_columns_zeroed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_create_serial_writes_create_event'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_create_serial_rejects_duplicate_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_create_serial_rejects_untracked_item'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_validate_line_serials_requires_exact_count'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_validate_line_serials_rejects_duplicates_in_line'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_validate_line_serials_out_requires_in_store'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_validate_line_serials_untracked_item_must_be_empty'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_status_follows_whitelist'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_status_rejects_illegal_jump'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/serial/test_serial_number_all.py::test_scrapped_is_terminal',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_reverse_serial_event_rolls_back_status_without_deleting_link'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_trace_serial_returns_timeline_and_documents_across_orgs'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_quality_status_only_touches_quality_axis'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_quality_status_rejects_unknown_value_and_scrapped'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_quality_status_release_requires_override'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_quality_status_override_requires_reason'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_change_quality_status_release_with_accepted_inspection'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_return_serial_moves_issued_to_returned_then_in_stores'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/serial/test_serial_number_all.py'
                 '::test_issue_created_shipment_creates_serials_on_register'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_created_upserts_by_uid_with_connection_tenant'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_replay_is_idempotent_and_writes_nothing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_update_skips_immutable_fields'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/collab/test_collab_receiver.py::test_unknown_field_is_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/collab/test_collab_receiver.py::test_child_collection_is_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_state_changed_action_is_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_uid_type_code_must_match_object'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/collab/test_collab_receiver.py::test_missing_tenant_is_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_inbound_create_writes_doc_version'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_stale_version_is_disputed_and_not_written'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_same_version_with_changes_is_conflict'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_local_update_bumps_version_once'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_newer_version_is_accepted_and_persisted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_create_syncs_lines_with_local_parent_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/collab/test_collab_receiver.py::test_replay_lines_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_updated_line_is_matched_by_line_no'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_line_without_key_is_rejected_before_header_write'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_duplicate_line_key_is_disputed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_build_document_includes_ordered_lines'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/collab/test_collab_receiver.py::test_policy_reject_writes_nothing',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_policy_overwrite_false_disputes_existing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_policy_lines_require_rejects_missing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_policy_lines_forbid_rejects_present'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/collab/test_collab_receiver.py'
                 '::test_exception_event_written_once_per_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },

    # P2 第七十三批 sqlite-only 用例级登记（239）
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_cross_tenant_isolation_404_and_empty',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_entity_versions_history',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_hierarchy_defs_empty_cleanly',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_hierarchy_tree_and_scope_resolve_new_source'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_hierarchy_versions_purpose_resolves_default'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_hierarchy_versions_requires_hierarchy_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_legacy_management_tree_uses_org_unit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_legacy_other_purpose_returns_empty_with_reason'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_legacy_security_tree_and_as_of_not_supported'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_list_employees_with_scope_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_list_org_units_and_scope_filter',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_list_orgs_historical_overlays_version_snapshot'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_list_orgs_with_primary_manager_and_scope_filter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_list_positions_with_scope_filter_and_headcount'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_list_roles_and_adjustments_with_as_of',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_list_roles_include_history_and_status_filter'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_org_summary',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_org_units_tree_historical_hides_manager_projection'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_readonly_facade_requires_permission_403'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_runtime_config_reflects_enforced_flag',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_org_structure_api.py'
                 '::test_scope_resolve_legacy_security_descendants'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_org_structure_api.py::test_scope_resolve_position_view',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/auth/test_auth_services.py'
                 '::TestTokenBlacklistService::test_add_to_blacklist'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/auth/test_auth_services.py'
                 '::TestTokenBlacklistService::test_token_hashed_not_stored_plaintext'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationBusinessKeyMatching::test_find_with_partial_fields_returns_none'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationBusinessKeyMatching::test_find_without_id_returns_none'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationImportIntegration::test_delete_annotation_by_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationImportIntegration::test_different_category_is_different_record'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationImportIntegration::test_upsert_insert_new_annotation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationImportIntegration::test_upsert_update_existing_annotation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/annotation/test_annotation_import.py'
                 '::TestAnnotationImportMeta::test_annotation_lookup_key_is_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_change_set.py'
                 '::TestAuditServicePersist::test_t6_reason_code_persisted'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_change_set.py'
                 '::TestChangeSet::test_t8_generated_and_shared'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_change_set.py'
                 '::TestUpdatePolicy::test_t5_missing_reason_blocked'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_change_set.py'
                 '::TestUpdatePolicy::test_t6_reason_code_accepted_and_logged'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_change_set.py'
                 '::TestUpdatePolicy::test_t7_non_required_field_not_forced'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_change_set.py'
                 '::TestUpdatePolicy::test_t9_audit_false_excluded'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_async_queue_flush_chains_rows_and_tamper_detected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_backfill_fills_legacy_null_rows'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_backfill_mixed_null_then_chained_keeps_boundary_continuous'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_backfill_skips_gap_after_chained_rows'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_compute_row_hash_is_stable_across_type_affinity'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_insert_after_rollback_keeps_chain_valid'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_insert_chained_record_builds_continuous_chain'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_tamper_is_detected_on_exact_row'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_hash_chain.py'
                 '::test_two_data_sources_alternate_chain_isolated'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_log_3bugs_fix.py'
                 '::TestGetObjectDisplayNullFallback::test_display_name_null_should_fallback_to_username'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_log_3bugs_fix.py'
                 '::TestGetObjectDisplayNullFallback::test_display_name_present_still_uses_username'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_log_3bugs_fix.py'
                 '::TestStructuredLoggerAuditFieldExpansion::test_associate_with_field_name_still_uses_field_name_branch'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_log_3bugs_fix.py'
                 '::TestStructuredLoggerAuditFieldExpansion::test_create_with_dict_new_data_should_expand_fields'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_log_3bugs_fix.py'
                 '::TestStructuredLoggerAuditFieldExpansion::test_update_with_dict_old_new_data_should_show_diff'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_logger.py'
                 '::TestAuditCompensation::test_failed_logs_have_retry_info'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_logger.py'
                 '::TestAuditCompensation::test_get_failed_audit_logs'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceCategoryStatistics::test_get_category_statistics'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceChangeSummary::test_get_change_summary'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceChangeSummary::test_get_change_summary_by_object_type'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceFailedLogs::test_get_failed_audit_logs'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceFailedLogs::test_retry_failed_record_not_failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceFailedLogs::test_retry_failed_record_not_found'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceFailedLogs::test_retry_failed_record_success'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceInit::test_init_with_data_source'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_associate_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_create_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_delete_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_dissociate_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_update_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_with_agent_context'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_with_field_name_directly'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_with_log_category_and_level'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_with_parent_object'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceLog::test_log_with_trace_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceObjectHistory::test_get_object_history_basic'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceObjectHistory::test_get_object_history_with_children'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceQuery::test_query_all'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceQuery::test_query_by_action'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceQuery::test_query_by_log_category'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceQuery::test_query_by_object_type'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceQuery::test_query_by_user_id'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceQuery::test_query_with_pagination'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/audit/test_audit_service_comprehensive.py'
                 '::TestAuditServiceUserActivities::test_get_user_activities'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionLifecycle::test_connection_cleanup_on_shutdown'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionLifecycle::test_connection_not_released_on_exception'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_acquire_release_reader'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_concurrent_reads'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_health_check'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_max_readers_limit'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_pool_initialize_and_shutdown'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_pool_stats'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPool::test_reader_context_manager'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionPoolExhaustion::test_pool_exhaustion_and_recovery'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionRecovery::test_connection_recovery_under_load'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionRecovery::test_invalid_connection_replaced'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestConnectionRecovery::test_is_valid_detects_closed_connection'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestHighConcurrencyStress::test_concurrent_read_stress'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestHighConcurrencyStress::test_mixed_read_write_stress'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_basic_crud'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_batch_insert'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_concurrent_read_write'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_find_with_filters'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_health_check'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_insert_and_find'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_pool_stats'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_savepoint'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_transaction_commit'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_transaction_rollback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_update_with_version'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestSQLiteAdapterPoolMode::test_write_queue_stats'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestThreadLocalStorage::test_different_threads_different_connections'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestThreadLocalStorage::test_thread_connection_persists_across_calls'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestThreadLocalStorage::test_thread_local_connection_reuse'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestWriteQueue::test_concurrent_writes_serialized'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/connection/test_connection_pool.py'
                 '::TestWriteQueue::test_submit_and_wait'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_append_counter_guards_and_structured_anchor'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_append_red_ink_structured_no_legacy_prefix_and_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_append_requires_identity_columns_fail_closed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_append_reversal_partial_and_full_then_undo_red'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_schema_ensure_creates_identity_columns_and_indexes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_v677_migration_upgrade_idempotent_and_rollback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_v679_rebuilds_consumed_view_with_edge_kind_sign'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_metric_envelopes_and_legacy_compat'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_metric_pool_and_tenant_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_metrics_batch_single_sql_and_zero_writes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_metrics_returned_returnable_basis_unresolved'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_metrics_strict_over_basis_and_request_errors'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_returnable_preview_zero_write_basis_unresolved'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_reversal_preview_rejects_ambiguous_anchor'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_reversal_preview_tiers_zero_write_and_downstream_block'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_service_tenant_authorization_and_cross_tenant_reject'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_deprecate_and_tenant_isolation'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_draft_does_not_affect_effective_and_publish_updates'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_lookup_admin_audit_and_tenant_fallback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_publish_conflict_409_and_update_draft'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_publish_invalid_rule_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_rollback_creates_new_version_and_restores_old_snapshot'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_s7_base_metadata_copy_draft_xml_and_stale'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_service_permission_denied_with_user_context'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_v673_migration_backfills_baseline_and_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_admin_service.py'
                 '::test_v674_permission_seed_and_verify'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_rule_s9_fields.py'
                 '::test_v678_migration_upgrade_idempotent_and_rollback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_s9_b1_b3.py'
                 '::test_explain_plans_hit_metric_and_identity_indexes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/expense/test_expense_ex02_approval_flow.py'
                 '::test_configured_policy_uses_resolver_not_manager_fallback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/expense/test_expense_ex02_approval_flow.py'
                 '::test_sync_projects_stage_action_routing_sla_and_verify'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/expense/test_expense_ex08_verification_governance.py'
                 '::test_control_parameters_declared_and_synced'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_default_rule_backfills_when_nothing_matches'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_describe_order_flags_dirty_run_reference'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_describe_order_tracks_started_state'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_engine_failure_returns_start_failed'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_matched_rule_receipt_carries_rule_id_and_priority'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_missing_channel_defaults_and_no_rules_rejects_start'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_multi_line_merge_uses_max_severity_and_promoted_lines'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_order_without_lines_uses_header_only'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_for_unstarted_and_dirty_order'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_jeopardy_tiers_follow_yaml_thresholds[1500-medium]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_jeopardy_tiers_follow_yaml_thresholds[2000-high]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_jeopardy_tiers_follow_yaml_thresholds[600-low]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_marks_complete_when_completion_step_done'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_reads_expected_status_and_does_not_consume_change'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_progress_reports_steps_and_lead_times'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_rebuild_link_restores_binding_from_idempotency_key'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_rebuild_link_without_run_raises'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_repeated_start_is_replayed_without_new_run'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_republished_lead_time_changes_plan_and_expected_finish'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_start_for_order_binds_run_and_derives_meta'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_start_on_missing_order_raises_not_found'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_unsupported_merge_policy_is_rejected'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/fulfillment/test_fulfillment_orchestration_wiring.py'
                 '::test_v543_migration_aligns_anchor_column_type'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_audit_failed',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_audit_query',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_auth_required',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_db_migrations',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_db_status',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_db_table_detail',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_db_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_fault_isolation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_health_no_auth',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_no_business_dependency',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_security_dashboard',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/ops/test_ops_server.py::test_trace_id_propagation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/party/test_party_address_migration.py'
                 '::test_duplicate_defaults_block_index'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/party/test_party_address_migration.py'
                 '::test_duplicate_triples_block_index'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/party/test_party_address_migration.py::test_fresh_creates_indexes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/party/test_party_address_migration.py::test_missing_table_fails',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/party/test_party_address_migration.py::test_rerun_is_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/party/test_party_address_migration.py'
                 '::test_rollback_drops_indexes_only'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_model_bundle.py'
                 '::test_bundle_active_not_modified_and_changed_import_creates_draft'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_model_bundle.py'
                 '::test_bundle_cli_export_validate_and_import_dry_run'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_model_bundle.py'
                 '::test_bundle_roundtrip_import_writes_draft_only_and_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/rule/test_rule_model_bundle.py'
                 '::test_bundle_validate_rejects_bad_payload_and_import_zero_write'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_duplicate_assignments_block_indexes[v127_salesperson]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_duplicate_assignments_block_indexes[v132_territory]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_duplicate_primary_blocks_indexes[v127_salesperson]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_duplicate_primary_blocks_indexes[v132_territory]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_fresh_creates_indexes_menu_and_permissions[v132_territory]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_rerun_is_idempotent[v127_salesperson]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_rerun_is_idempotent[v132_territory]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_rollback_drops_menu_and_indexes_keeps_permissions[v127_salesperson]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/sales/test_sales_master_migration.py'
                 '::TestMigration::test_rollback_drops_menu_and_indexes_keeps_permissions[v132_territory]'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/seeds/test_quality_master_seed.py'
                 '::test_cli_refuses_main_db_without_allow_main'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/seeds/test_quality_master_seed.py'
                 '::test_missing_prerequisites_error_without_creating_data'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/seeds/test_quality_master_seed.py'
                 '::test_reset_recreates_and_verify_passes'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/seeds/test_quality_master_seed.py'
                 '::test_seed_creates_all_and_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/seeds/test_quality_master_seed.py'
                 '::test_verify_passes_then_cleanup_fails_and_resets'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/territory/test_territory_account_assignment.py'
                 '::TestMigration::test_duplicate_triple_blocks_unique_index'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/territory/test_territory_account_assignment.py'
                 '::TestMigration::test_rerun_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/territory/test_territory_account_assignment.py'
                 '::TestMigration::test_rollback_drops_indexes_and_reverts_menu'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestMigration::test_child_insert_works_after_migration'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestMigration::test_migrate_maps_ids_and_is_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestNamingMigration::test_rename_columns_and_idempotent'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestObjectNamingMigration::test_rename_table_and_drop_legacy_views'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/type/test_type_definition.py::TestPhysicalSchema::test_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestPhysicalSchema::test_same_code_allowed_across_levels'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestPhysicalSchema::test_unique_index_enforced'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/type/test_type_definition.py'
                 '::TestPhysicalSchema::test_views_slice_by_level'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_archive_table_missing'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_archive_wins_when_archive_newer'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_chunked_in_list'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_empty_in_list'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_filters_non_update_actions'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_hot_fails_returns_empty_for_upstream_fallback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_hot_wins_when_hot_newer'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_only_archive_table'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/v/test_v_audit_split_double.py'
                 '::TestBatchReadAuditDerivedSplitDouble::test_only_hot_table'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_derivation_executor.py::test_derive_batch',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_derivation_executor.py::test_derive_field_no_audit_logs',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_derivation_executor.py::test_derive_user_name_create_action',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_derivation_executor.py::test_derive_user_name_update_action',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },    {
        'test': 'meta/tests/omni/test_cs_workbench.py::test_api_list_and_detail_contract',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_cs_workbench.py'
                 '::test_api_requires_permission_and_applies_shop_scope'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_workbench.py::test_breach_derivations_and_terminal_cases',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_workbench.py::test_default_sort_nulls_last_and_priority',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_workbench.py::test_detail_sidebars_masked_and_scoped',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_cs_workbench.py::test_filters_keyword_scope_and_pagination',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_cs_workbench.py'
                 '::test_migration_v611_seeds_idempotent_and_rollback'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/omni/test_cs_workbench.py'
                 '::test_projection_has_no_physical_table_and_is_readonly'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_preview_reversal_allows_red_original_and_isolates_tenant'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_preview_downstream_block_force_allows_plan'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_identity_append.py'
                 '::test_v680_consumed_view_excludes_non_quantity_edges'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_collab_edge_excluded_from_all_quantity_metrics'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/doc_flow/test_doc_flow_metrics.py'
                 '::test_reversal_preview_rejects_non_quantity_and_unknown_kind_edges'),
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # P2 第七十四批 sqlite-only 用例级登记（48）
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyBackfillTest::test_migration_backfills_edges_and_verifies',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyBackfillTest::test_rollback_drops_tables_but_keeps_legacy_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyManagerTest::test_inactive_assignment_snapshot_does_not_affect_derivation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyManagerTest::test_manager_conflict_returns_empty_not_row_order',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyManagerTest::test_manager_derived_from_parent_position_active_primary',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyManagerTest::test_no_assignment_and_no_edge_statuses',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyManagerTest::test_no_primary_and_single_active_uses_it',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyWriteTest::test_change_reports_to_same_date_merges_single_edge',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyWriteTest::test_matrix_edge_does_not_touch_org_tree_or_reports_to_projection',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyWriteTest::test_set_reports_to_projects_and_closes_half_open_interval',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/hcm/test_position_hierarchy.py::PositionHierarchyWriteTest::test_single_parent_overlap_self_and_cycle_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_apply_due_job_writes_versions_half_open_and_idempotent',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_as_of_unknown_org_raises_version_not_found',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_compensation_creates_new_draft_and_restores_as_of',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_failed_item_rolls_back_whole_adjustment_and_retry_succeeds',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_not_effective_blocks_publish',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_org_unit_adjustment_updates_projection_and_version',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentApplyTest::test_reconciliation_report_exposes_direct_write_deviation',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentLifecycleTest::test_cancel_and_locked_after_cancel',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentLifecycleTest::test_full_lifecycle_and_state_guards',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentLifecycleTest::test_read_only_switch_blocks_writes',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentLifecycleTest::test_submit_requires_items_and_valid_items',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentMigrationTest::test_migration_creates_tables_versions_and_permissions',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentMigrationTest::test_migration_idempotent_and_rollback_preserves_current_tables',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentValidationTest::test_create_then_reference_with_parent_code',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentValidationTest::test_invalid_payload_rejected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentValidationTest::test_legal_entity_reference_consistency_for_org_unit',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentValidationTest::test_move_parent_cycle_and_self_detected',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentValidationTest::test_reject_duplicate_and_mutually_exclusive_items',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentValidationTest::test_scope_rejects_mismatched_entity',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentWizardCreateTest::test_create_draft_with_items_rejects_bad_item',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentWizardCreateTest::test_create_draft_with_items_rejects_non_list_items',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_adjustment.py::OrgAdjustmentWizardCreateTest::test_create_draft_with_items_saves_header_and_items',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_action_wiring.py::OrgHierarchyActionWiringTest::test_hierarchy_def_actions_dispatch_to_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_action_wiring.py::OrgHierarchyActionWiringTest::test_hierarchy_version_actions_dispatch_to_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_action_wiring.py::OrgRoleActionWiringTest::test_role_assignment_actions_dispatch_to_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_domain_action_wiring.py::PositionHierarchyActionWiringTest::test_position_edge_actions_dispatch_to_service',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgAdjustmentManagerRefSourceTest::test_clearing_manager_requires_ending_role_assignment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgAdjustmentManagerRefSourceTest::test_manager_ref_must_match_primary_role_assignment',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleBackfillTest::test_migration_backfills_legacy_managers_and_keeps_projection',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleBackfillTest::test_rollback_keeps_legacy_columns',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleWriteTest::test_interval_overlap_and_inactive_reactivation_conflict',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleWriteTest::test_manager_requires_primary_and_projection_assignee_type',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleWriteTest::test_org_unit_manager_projects_manager_employee_id',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleWriteTest::test_primary_manager_projects_and_replacement_updates_projection',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleWriteTest::test_role_and_assignee_type_closed_sets',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgRoleWriteTest::test_role_assignment_does_not_touch_position_edges',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_role_assignment.py::OrgSecurityMappingHelperTest::test_mapping_helper_and_missing_mapping_error',
        'reason': '用例夹具自建 sqlite3 连接/SQLiteAdapter（setup/teardown 阶段，测试写法 SQLite 专有），PG 模式守卫拒绝',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_database_api.py::TestDatabaseAPI::test_vacuum_force_mode',
        'reason': '端点执行 SQLite PRAGMA incremental_vacuum（PG 不支持 PRAGMA），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_database_api.py::TestDatabaseAPI::test_analyze_admin_runs',
        'reason': 'PG 整库 ANALYZE 超 statement_timeout(15s)，端点未按方言限定分析范围（SQLite 语义用例）',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_database_api.py::TestDatabaseAPI::test_integrity_check_admin',
        'reason': '端点执行 SQLite PRAGMA integrity_check（PG 不支持 PRAGMA），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_database_api.py::TestDatabaseAPI::test_wal_checkpoint_valid_modes',
        'reason': '端点依赖 SQLite WAL checkpoint（PostgreSQLAdapter 无 checkpoint 能力），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_database_api.py::TestDatabaseAPI::test_reindex_admin',
        'reason': '端点按表执行 SQLite REINDEX <table>（PG 语法/语义不同），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/_consolidated/test_p0_other_domains.py::TestDatabaseAPI::test_post_operations[vacuum]',
        'reason': '端点执行 SQLite VACUUM/PRAGMA 运维语句（PG 语法/语义不同），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/_consolidated/test_p0_other_domains.py::TestDatabaseAPI::test_post_operations[analyze]',
        'reason': '端点执行 SQLite ANALYZE 运维语句（PG 语法/语义不同），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/_consolidated/test_p0_other_domains.py::TestDatabaseAPI::test_post_operations[integrity_check]',
        'reason': '端点执行 SQLite PRAGMA integrity_check（PG 不支持 PRAGMA），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/_consolidated/test_p0_other_domains.py::TestDatabaseAPI::test_post_operations[reindex]',
        'reason': '端点执行 SQLite REINDEX 运维语句（PG 语法/语义不同），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/_consolidated/test_p0_other_domains.py::TestDatabaseAPI::test_post_operations[wal_checkpoint]',
        'reason': '端点依赖 SQLite WAL checkpoint（PostgreSQLAdapter 无 checkpoint 能力），属 SQLite 专属运维端点',
        'removal_phase': 'P2/M4：database_api 运维端点按方言分流后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/security/test_security_improvements.py'
                 '::test_token_blacklist_basic'),
        'reason': '用例自建临时 .db 文件经 TOKEN_BLACKLIST_DB 驱动 TokenBlacklistService（生产代码 SQLite 文件依赖）',
        'removal_phase': 'P2/M3：TokenBlacklistService 存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/security/test_security_improvements.py'
                 '::test_token_blacklist_expired_cleanup'),
        'reason': '用例自建临时 .db 文件经 TOKEN_BLACKLIST_DB 驱动 TokenBlacklistService（生产代码 SQLite 文件依赖）',
        'removal_phase': 'P2/M3：TokenBlacklistService 存储后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/declaration/test_masterdata_target_contract.py'
                 '::test_v682_migration_maps_and_writes_migration_map'),
        'reason': '用例自建临时 legacy.db 驱动 v682 旧库迁移（迁移脚本 SQLite 文件专有）',
        'removal_phase': 'P2/M3：v682 迁移脚本改走 provider 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/api/test_performance_metadata_contract.py'
                 '::test_v596_verify_passes'),
        'reason': '用例调用 v596.verify(db.path) 校验 SQLite 迁移库文件（迁移脚本路径依赖）',
        'removal_phase': 'P2/M3：v596 verify 改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/tools/test_governance_core.py'
                 '::test_sqlite_readonly_datasource_rejects_writes'),
        'reason': 'SqliteReadOnlyDataSource 只读数据源契约（自建 sqlite3 文件，PG 模式禁止 sqlite3 连接）',
        'removal_phase': 'P2/M3：governance 只读数据源改走后端 provider 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/customer_credit/test_metadata_contract.py'
                 '::test_migration_seeds_align_and_rollback'),
        'reason': '用例调用 v617.migrate/rollback(Path) 及 sqlite3 直连校验迁移库文件（迁移脚本 SQLite 路径专有）',
        'removal_phase': 'P2/M3：v617 迁移脚本改走 provider 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/declaration/test_item_location_alignment.py'
                 '::test_audit_executor_is_readonly_parameterized_and_rejects_non_select'),
        'reason': '用例自建 sqlite3 文件驱动 ilc.execute_audit/_query 验证只读语义（PG 模式禁止 sqlite3 连接）',
        'removal_phase': 'P2/M3：ilc 审计执行器改走后端无关 provider 后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/quality/test_equipment_calibration.py'
                 '::test_v643_migration_idempotent_verify_rollback'),
        'reason': '用例以临时 .db 文件调用 v643.migrate/rollback（迁移脚本 SQLite 文件路径专有）',
        'removal_phase': 'P2/M3：v643 迁移脚本改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': ('meta/tests/service/quality/test_sampling_plan_aql.py'
                 '::test_v647_migrate_columns_enum_seed_idempotent_rollback'),
        'reason': '用例以临时 .db 文件调用 v647.migrate/rollback（迁移脚本 SQLite 文件路径专有）',
        'removal_phase': 'P2/M3：v647 迁移脚本改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/tenant/test_tenant_isolation_matrix.py::test_external_identity_business_key_unique_per_tenant',
        'reason': '用例断言 sqlite3.IntegrityError 异常语义（PG 抛 psycopg2.errors.UniqueViolation，测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：异常断言改为后端无关约定后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_event_schema_all.py::TestV384ConfirmAnchorMigration::test_migration_dedupes_and_is_idempotent',
        'reason': '用例以临时 .db 文件调用 v384.migrate/verify（迁移脚本 SQLite 文件路径专有，且直连 sqlite3）',
        'removal_phase': 'P2/M3：v384 迁移用例改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/quality/test_quality_master_enablement.py::test_scenario4_receipt_trigger_mode_resolution',
        'reason': '用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），SQLite 专有场景',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/quality/test_quality_master_enablement.py::test_scenario6_permission_matrix_after_v635',
        'reason': '用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），SQLite 专有场景',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/quality/test_quality_master_enablement.py::test_scenario11_number_engine_concurrency_and_exhaust',
        'reason': '用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），SQLite 专有场景',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/quality/test_quality_master_enablement.py::test_scenario13_case_severity_wiring_and_v636_enum_binding',
        'reason': '用例以临时 .db 文件直连 sqlite3 并调用遗留迁移/种子（SQLite 文件路径契约），SQLite 专有场景',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/scheduled/test_scheduled_task_handlers.py::TestDBAnalyzeHandler::test_execute_with_real_sqlite_db',
        'reason': '用例显式针对真实 SQLite 库文件（tmp .db / 直连 sqlite3）执行 DB 诊断类定时任务，SQLite 文件专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/scheduled/test_scheduled_task_handlers.py::TestDBVacuumHandler::test_execute_with_real_sqlite_db',
        'reason': '用例显式针对真实 SQLite 库文件（tmp .db / 直连 sqlite3）执行 DB 诊断类定时任务，SQLite 文件专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/scheduled/test_scheduled_task_handlers.py::TestDBIntegrityCheckHandler::test_execute_with_real_sqlite_db',
        'reason': '用例显式针对真实 SQLite 库文件（tmp .db / 直连 sqlite3）执行 DB 诊断类定时任务，SQLite 文件专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/scheduled/test_scheduled_task_handlers.py::TestDBCheckpointHandler::test_execute_with_real_sqlite_db',
        'reason': '用例显式针对真实 SQLite 库文件（tmp .db / 直连 sqlite3）执行 DB 诊断类定时任务，SQLite 文件专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/scheduled/test_scheduled_task_handlers.py::TestAuditFailureRetryHandler::test_execute_with_real_db',
        'reason': '用例显式针对真实 SQLite 库文件（tmp .db / 直连 sqlite3）执行 DB 诊断类定时任务，SQLite 文件专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/scheduled/test_scheduled_task_handlers.py::TestAuditLogCleanupHandler::test_execute_with_real_db',
        'reason': '用例显式针对真实 SQLite 库文件（tmp .db / 直连 sqlite3）执行 DB 诊断类定时任务，SQLite 文件专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_projection_copies_both_sources',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_projection_is_idempotent',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_projection_dry_run_does_not_write',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_projection_strict_exit_code',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_projection_handles_missing_source_tables',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_v166_drops_tables_after_projection',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_TC_B3CLI_002_干净库退出0',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_ledger_migrate_all.py::test_TC_B3CLI_003_strict有发现退出1',
        'reason': '用例调用任务台账投影/迁移工具（入参为 SQLite 文件路径 str(app_db)/str(plat_db)），SQLite 文件契约专有',
        'removal_phase': 'P2/M3：遗留迁移/工具提供后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_order_line_all.py::TestMigration::test_migrate_adds_columns_and_is_idempotent',
        'reason': '用例以临时 .db 文件调用遗留迁移 v143 的 migrate/verify（SQLite 文件路径契约），SQLite 文件专有',
        'removal_phase': 'P2/M3：v143 迁移用例改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_order_line_all.py::TestMigration::test_non_positive_values_reported_not_blocked',
        'reason': '用例以临时 .db 文件调用遗留迁移 v143 的 migrate/verify（SQLite 文件路径契约），SQLite 文件专有',
        'removal_phase': 'P2/M3：v143 迁移用例改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_order_line_all.py::TestMigration::test_rollback_keeps_columns',
        'reason': '用例以临时 .db 文件调用遗留迁移 v143 的 migrate/verify（SQLite 文件路径契约），SQLite 文件专有',
        'removal_phase': 'P2/M3：v143 迁移用例改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_order_line_all.py::TestMigration::test_missing_table_returns_false',
        'reason': '用例以临时 .db 文件调用遗留迁移 v143 的 migrate/verify（SQLite 文件路径契约），SQLite 文件专有',
        'removal_phase': 'P2/M3：v143 迁移用例改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/declaration/test_org_relation_alignment.py::test_parity_executor_metadata_driven_and_threshold',
        'reason': 'org_relation_contract.execute_parity 以 sqlite3 直连 db_path 文件执行 parity SQL（生产 lint 路径 SQLite 专有）',
        'removal_phase': 'P2/M3：execute_parity 改为经当前后端数据源执行后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/declaration/test_ssot_lint.py',
        'reason': 'ssot_lint 执行期以 sqlite3 只读直连 meta/architecture.db 读取审计数据（生产 lint 路径 SQLite 专有）',
        'removal_phase': 'P2/M3：ssot_lint 改经当前后端数据源读取后移除',
        'owner': 'test-infra',
    },
    # P2 第九十五批：SQLite 文件/直连夹具专有（PG 下由 conftest 显式 skip）
    {
        'test': 'meta/tests/service/doc_flow/test_doc_flow_reconcile.py',
        'reason': '整文件用 copy_sqlite_file/copy_sqlite_template 构造 SQLite 模板库验证对账（SQLite 文件夹具专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/contract/test_contract_clause_rule_config.py',
        'reason': '用例 sqlite3 直连临时 .db 建表并以 get_data_source(\'sqlite\') 构造服务（SQLite 专有）',
        'removal_phase': 'P2/M3：改用 db fixture / 当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/freight/test_doc_flow_pilot_freight_parity.py',
        'reason': '模块夹具 _snapshot_db(platform_migrated_seed, sqlite 路径) 并直连 SQLite 库（SQLite 种子文件专有）',
        'removal_phase': 'P2/M3：夹具改走 make_seed/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/service/test_service_invoice_p2c.py',
        'reason': '模块夹具 _snapshot_db(platform_migrated_seed, sqlite 路径) 并直连 SQLite 库（SQLite 种子文件专有）',
        'removal_phase': 'P2/M3：夹具改走 make_seed/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/integration/test_sales_quotation_flow.py',
        'reason': '模块夹具 _snapshot_db(platform_migrated_seed, sqlite 路径) 并直连 SQLite 库（SQLite 种子文件专有）',
        'removal_phase': 'P2/M3：夹具改走 make_seed/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/freight/test_freight_order_p2b.py',
        'reason': '模块夹具 _snapshot_db(platform_migrated_seed, sqlite 路径) 并直连 SQLite 库（SQLite 种子文件专有）',
        'removal_phase': 'P2/M3：夹具改走 make_seed/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/mto/test_mto_fulfillment_entrypoints_p2f.py',
        'reason': '模块夹具 _snapshot_db(platform_migrated_seed, sqlite 路径) 并直连 SQLite 库（SQLite 种子文件专有）',
        'removal_phase': 'P2/M3：夹具改走 make_seed/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/platform/test_platform_common_app_build.py',
        'reason': '模块夹具 _snapshot_db(platform_migrated_seed, sqlite 路径) 并直连 SQLite 库（SQLite 种子文件专有）',
        'removal_phase': 'P2/M3：夹具改走 make_seed/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_quotation_controls_all.py',
        'reason': '用例自建 sqlite3 :memory:/app.db 并以 get_data_source(\'sqlite\') 构造服务（SQLite 专有）',
        'removal_phase': 'P2/M3：改用 db fixture / 当前后端适配器后移除',
        'owner': 'test-infra',
    },
    # P2 第九十六批：SQLite 文件/直连夹具专有（PG 下由 conftest 显式 skip）
    {
        'test': 'meta/tests/tools/test_transaction_core_flow_drill.py',
        'reason': '工具用例以 sqlite3 直连临时 .db 文件构造演练库并校验隔离/健康（SQLite 文件路径契约专有）',
        'removal_phase': 'P2/M3：工具支持后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_transaction_health.py',
        'reason': '工具用例以 sqlite3 直连临时 .db 文件构造健康巡检库（SQLite 文件路径契约专有）',
        'removal_phase': 'P2/M3：工具支持后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_transaction_health_collectors.py',
        'reason': '工具用例以 sqlite3 直连临时 .db 文件验证采集器（SQLite 文件路径契约专有）',
        'removal_phase': 'P2/M3：工具支持后端无关入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_engineering_change.py',
        'reason': '整文件以 sqlite3 直连临时 .db 构造工程变更/迁移演练库并校验 DDL（SQLite 文件专有）',
        'removal_phase': 'P2/M3：夹具改走 db fixture / 当前后端适配器后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/pricing/test_pricing_chain_seed.py',
        'reason': '夹具 clone_schema 以 sqlite3 直连 seed.db 构造价格链种子库并 get_data_source(\'sqlite\')（SQLite 专有）',
        'removal_phase': 'P2/M3：夹具改走 make_ds/当前后端克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestMigration::test_first_run_seeds_backfills_and_verifies',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库并校验遗留迁移（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestMigration::test_second_run_is_all_skip',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库并校验遗留迁移（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestMigration::test_rollback_keeps_table_and_data',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库并校验遗留迁移回滚（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestMigration::test_legacy_order_values_readable',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库并校验遗留值可读（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestValueHelp::test_search_returns_active_only',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库校验值帮助（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestValueHelp::test_valid_code_resolves_and_writes_to_order',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库校验值帮助（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/division/test_division_master.py::TestValueHelp::test_inactive_and_unknown_not_in_candidates',
        'reason': '用例以 copy_sqlite_file 构造组织主数据模板库校验值帮助（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/quality/test_equipment_calibration_gate.py::test_v646_params_seed_idempotent_verify_rollback',
        'reason': '用例以临时 .db 路径调用遗留迁移 v646 的 migrate/verify/rollback（SQLite 文件路径契约专有）',
        'removal_phase': 'P2/M3：v646 迁移用例改走后端无关迁移入口后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_dimension_contracts.py::TestMigrationIdempotency::test_two_runs_are_idempotent',
        'reason': '用例以 copy_sqlite_file 构造组织维度模板库并校验迁移幂等（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_dimension_contracts.py::TestOrgDimensionKey::test_global_table_two_orgs_get_own_price',
        'reason': '用例以 copy_sqlite_file 构造组织维度模板库校验全局表按 org 隔离（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_dimension_contracts.py::TestOrgDimensionKey::test_org_owned_tables_select_own_table',
        'reason': '用例以 copy_sqlite_file 构造组织维度模板库校验组织自有表路由（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_dimension_contracts.py::TestOrgDimensionKey::test_legacy_item_key_same_price_with_or_without_org',
        'reason': '用例以 copy_sqlite_file 构造组织维度模板库校验遗留 item 键价格（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_dimension_contracts.py::TestOrgDimensionKey::test_no_org_skips_org_slot_and_does_not_hit_org_record',
        'reason': '用例以 copy_sqlite_file 构造组织维度模板库校验无 org 路径（SQLite 文件专有）',
        'removal_phase': 'P2/M3：模板库夹具改走后端无关种子克隆后移除',
        'owner': 'test-infra',
    },
    # P2 第九十七批：SQLite 文件/直连夹具专有（PG 下由 conftest 显式 skip）
    {
        'test': 'meta/tests/service/rule/test_rule_m9a_variant.py',
        'reason': "用例以 sqlite3 直连临时 .db + get_data_source('sqlite') 构造变体服务（SQLite 文件专有）",
        'removal_phase': 'P2/M3：改用 db fixture / 后端无关数据源后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rule_center_crud.py',
        'reason': "用例以 sqlite3 直连临时库复制主库 DDL 并 get_data_source('sqlite') 构造发布服务（SQLite 文件专有）",
        'removal_phase': 'P2/M3：改用 db fixture / 后端无关数据源后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/change/test_change_request_service.py',
        'reason': '用例夹具以 sqlite3 直连模板库 + SQLiteAdapter() 构造变更请求服务（SQLite 文件专有）',
        'removal_phase': 'P2/M3：夹具改走后端无关 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/asset/test_asset_lifecycle_service.py',
        'reason': '用例夹具以 sqlite3 直连临时库执行 SQLite DDL 模板构造资产服务（SQLite 文件专有）',
        'removal_phase': 'P2/M3：夹具改走后端无关 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/audit/test_audit_parent_object_and_extract.py',
        'reason': "用例硬编码 get_data_source('sqlite') 并以裸 SQL 往应用库插入/清理审计日志（SQLite 文件专有）",
        'removal_phase': 'P2/M3：改用 db fixture（后端无关）后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_flow_form_services.py::test_v676_migration_verify_and_idempotent',
        'reason': '用例对平台种子做 SQLite 快照后执行 v676 migrate/verify/rollback（SQLite 文件路径契约专有）',
        'removal_phase': 'P2/M3：迁移验证改走后端无关临时 schema 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/user/test_user_create_must_change_password_regression.py::TestValidateUpdateRejectsNonEditable::test_validate_update_must_change_password_change_rejected',
        'reason': "用例 helper 以 PRAGMA table_info/datetime('now')/last_insert_rowid() 裸 SQL 建用户（SQLite 方言专有）",
        'removal_phase': 'P2/M3：helper 改用 bo 服务/后端无关建用户后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/user/test_user_create_must_change_password_regression.py::TestValidateUpdateRejectsNonEditable::test_validate_update_editable_field_change_allowed',
        'reason': "用例 helper 以 PRAGMA table_info/datetime('now')/last_insert_rowid() 裸 SQL 建用户（SQLite 方言专有）",
        'removal_phase': 'P2/M3：helper 改用 bo 服务/后端无关建用户后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/user/test_user_create_must_change_password_regression.py::TestValidateUpdateRejectsNonEditable::test_validate_update_mixed_editable_and_non_editable_rejected',
        'reason': "用例 helper 以 PRAGMA table_info/datetime('now')/last_insert_rowid() 裸 SQL 建用户（SQLite 方言专有）",
        'removal_phase': 'P2/M3：helper 改用 bo 服务/后端无关建用户后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/integration/test_schema_migration_drift.py',
        'reason': "用例对 platform_migrated_seed 做 SQLite 快照并以 get_data_source('sqlite') 直连临时库比对迁移漂移（SQLite 专有写法）",
        'removal_phase': 'P2/M3：改为后端无关 compare_schema 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/extraction/test_extraction_draft.py',
        'reason': "模块 fixture 以 sqlite3 直连 + executescript 建模板库并跑 v269/v430 SQLite 迁移，copy_sqlite_template 复制后用 get_data_source('sqlite') 直连",
        'removal_phase': 'P2/M3：模板改走 make_ds/后端无关 DDL 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/extraction/test_extraction_core_all.py',
        'reason': "模块模板库以 sqlite3.connect 直连建库 + copy_sqlite_file 复制，fixture 返回 get_data_source('sqlite') 直连数据源",
        'removal_phase': 'P2/M3：模板改走 make_ds/后端无关 DDL 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/extraction/test_extraction_pipeline_all.py',
        'reason': "fixture 以 sqlite3 直连建模板库 + copy_sqlite_file 复制，并用 get_data_source('sqlite') 直连数据源",
        'removal_phase': 'P2/M3：模板改走 make_ds/后端无关 DDL 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_task_kind_group_type_check.py',
        'reason': '测试内硬编码 get_data_source(sqlite, database=临时文件) 构造数据源，PG 运行时守卫禁止 SQLiteAdapter',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_child_task_lineage.py',
        'reason': '测试内硬编码 get_data_source(sqlite, database=临时文件) 构造数据源，PG 运行时守卫禁止 SQLiteAdapter',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rebate/test_rebate_settlement_service.py',
        'reason': 'fixture 以 sqlite3.connect(:memory:) + 手写 DDL + MemDataSource 构造内存库',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/org/test_org_service_all.py',
        'reason': 'module fixture 以 sqlite3.connect 直连 + copy_sqlite_file 复制 SQLite 模板库',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/task/test_task_sla_hold_all.py',
        'reason': 'module fixture 经 copy_sqlite_template 构建 SQLite 模板并多处 get_data_source(sqlite) 直连临时库',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/routing/test_routing_p4b.py',
        'reason': '多处 sqlite3.connect(:memory:)/临时迁移文件直连并手写 SQLite 迁移验证',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': "meta/tests/service/doc_flow/test_doc_flow_batch_cancel_all.py",
        'reason': '双 SQLite 数据源 + copy_sqlite_file 复制业务/平台模板库，get_data_source(sqlite) 直连',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': "meta/tests/service/product/test_product_version_user_role_export_import.py",
        'reason': '全部用例经 get_data_source(sqlite, database=get_test_db_path()) 硬编码 SQLite 快照库',
        'removal_phase': 'P2/M3：适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_flow_reversal_all.py',
        'reason': '双 SQLite 数据源 + copy_sqlite_file 复制业务/平台模板库，get_data_source(sqlite) 直连临时库',
        'removal_phase': 'P2/M3：模板改走 make_ds/后端无关 DDL 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_self_service_api.py',
        'reason': 'module 模板库 sqlite3 直连建表种数据 + 每用例 copyfile + SQLiteAdapter/PRAGMA 直连',
        'removal_phase': 'P2/M3：模板改走 make_ds/后端无关 DDL 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_rebate_disable_unimplemented_fulfillment_options.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证迁移禁用未实现履约选项的 migrate/verify/rollback（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_gray_menu_activation_migration.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 HCM 灰度菜单激活迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_platform_exception_retry_params_migration.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证平台异常重试参数迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v560_store_foundation.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 v560 门店基础表迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_gray_menu_repair_migration.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 HCM 灰度菜单修复迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_hcm_absence_accrual_jobs_migration.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 HCM 缺勤计提任务迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_rebate_accrual_calendar_migration.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证返利计提日历迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v684_v685_reverse_migration.py',
        'reason': '整文件以 sqlite3.connect(:memory:) 验证 v684/v685 反向迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view_v412.py',
        'reason': '整文件经 _vendor_invoice_helpers 构建 SQLite 临时库 + 直连迁移脚本验证 v412 视图口径/回滚',
        'removal_phase': 'P2/M3：_vendor_invoice_helpers 后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v693_task_kind_cleanup.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 v693 task_kind 清理迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/rule/test_decision_config_publish.py',
        'reason': '整文件以临时 SQLite 文件 + PRAGMA 建库验证决策配置草稿/发布流程',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_migration_idempotency_matrix.py',
        'reason': '整文件以 sqlite3.connect 直连临时库对 v494/v547/v548 等迁移做幂等矩阵验证（SQLite 专有 DDL/PRAGMA 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_billing_plan_migration_v478.py',
        'reason': '整文件以 sqlite3.connect + schema_subset.create_tables 构建 SQLite 临时库验证 v478 计费计划迁移（SQLite 专有 DDL 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/print/test_print_template_all.py',
        'reason': "整文件经 copy_sqlite_file 复制打印模板库并 get_data_source('sqlite') 直连验证打印模板渲染（SQLite 文件模板夹具）",
        'removal_phase': 'P2/M3：模板库/provider 后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/work/test_mes_execution_followup.py',
        'reason': "整文件以 sqlite3.connect(':memory:') 手写 MES 报工/入库/发运链路 DDL 验证履约跟进（SQLite 专有内存库夹具）",
        'removal_phase': 'P2/M3：改用 make_ds + 后端无关 DDL 子集后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/inventory/test_inventory_issue_service.py',
        'reason': '整文件以 sqlite3.connect 直连临时库并配合模板库验证领料出库资产卡/回滚（SQLite 文件模板夹具）',
        'removal_phase': 'P2/M3：改用 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/sales/test_sales_order_header_snapshot.py',
        'reason': '整文件以 sqlite3.connect + copy_sqlite_file 模板库验证销售订单头快照/区域/联系人逻辑（SQLite 文件模板夹具）',
        'removal_phase': 'P2/M3：模板库/provider 后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_masterdata_wms_followup.py',
        'reason': "整文件以 sqlite3.connect(':memory:')/临时文件手写 WMS 主数据跟进链路 DDL（SQLite 专有内存库夹具）",
        'removal_phase': 'P2/M3：改用 make_ds + 后端无关 DDL 子集后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_v23x_all.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 v23x 系列迁移（SQLite 专有 DDL/PRAGMA 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_v243_v248_all.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 v243-v248 系列迁移（SQLite 专有 DDL/PRAGMA 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migration_v300s_all.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证 v300s 系列迁移（SQLite 专有 DDL/PRAGMA 语义）',
        'removal_phase': 'P2/M3：迁移用例改走 make_ds/current_backend 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/project/test_project_p1.py',
        'reason': '整文件以 sqlite3.connect + copy_sqlite_file 模板库验证项目 P1 总览/菜单/类型种子迁移（SQLite 文件模板夹具）',
        'removal_phase': 'P2/M3：模板库/provider 后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/doc_flow/test_doc_flow.py',
        'reason': "整文件以 get_data_source('sqlite') 构建 biz/platform 双临时库并对 doc_flow_edges 执行 PRAGMA 断言（SQLite 专有连接与 PRAGMA）",
        'removal_phase': 'P2/M3：改用 db fixture / 后端无关 DDL 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rule_simulate_api.py',
        'reason': "整文件以 sqlite3.connect 直连元数据库/临时库 + get_data_source('sqlite') 验证规则模拟 API（SQLite 专有直连夹具）",
        'removal_phase': 'P2/M3：改用 app_client + 后端无关数据源后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百零二批（2026-12-25）：SQLite 直连套件整文件登记（4 条）----
    {
        'test': 'meta/tests/service/bo/test_bo_audit_log_enrich.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证 BO 审计日志富化（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/automation/test_automation_task_service.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证自动化任务服务（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/app/test_app_table_name_collision_probe.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证应用表名冲突探测（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_e2e_real_archive.py',
        'reason': "整文件以 copy_sqlite_file 复制 main 架构库验证真实归档 E2E（SQLite 文件模板夹具）",
        'removal_phase': 'P2/M3：模板库/provider 后端无关化后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百零三批（2026-12-26）：SQLite 直连套件整文件登记（11 条）----
    {
        'test': 'meta/tests/api/test_pii_reveal_all.py',
        'reason': '整文件以 sqlite3.connect 直连 PII 明文揭示库验证揭示审批/解密全链路（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_rule_center_api.py',
        'reason': "整文件以 get_data_source('sqlite') / sqlite3.connect 直连副本库验证规则中心 API（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 app_client + 后端无关数据源后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/e2e/test_e2e_tree_to_list.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证树形到列表 E2E 链路（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_after_sale_p0.py',
        'reason': "整文件以 sqlite3.connect(':memory:') 手写 DDL 验证全渠道售后 P0 链路（测试写法 SQLite 专有）",
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/performance/test_concurrent_load.py',
        'reason': "整文件以 copy_sqlite_file 复制模板库 + get_data_source('sqlite') 做并发读压测（SQLite 文件模板夹具）",
        'removal_phase': 'P2/M3：模板库/provider 并发压测后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/performance/test_index_effectiveness.py',
        'reason': "整文件以 copy_sqlite_file 复制模板库 + get_data_source('sqlite') 对比索引命中效果（SQLite 文件模板夹具）",
        'removal_phase': 'P2/M3：模板库/provider 索引基准后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/enrichment/test_enrichment_and_search.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证数据富化与检索服务（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/expense/test_platformization_p1.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证费用平台化 P1 链路（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/party/test_party_group_wiring.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证往来方集团字段接线（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/party/test_party_status_wiring.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证往来方状态字段接线（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/request/test_request_data_source_binding.py',
        'reason': "整文件以 get_data_source('sqlite') 副本库验证请求-数据源绑定服务（SQLite 专有数据源夹具）",
        'removal_phase': 'P2/M3：改用 db fixture 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百零四批（2026-12-26）：SQLite 直连套件整文件登记（7 条）----
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_open_line_view.py',
        'reason': '整文件以迁移函数 migrate(db_path) / verify(db_path) 直连临时 SQLite 文件验证未开票明细视图（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_supplier_uninvoiced_view.py',
        'reason': '整文件以迁移函数 migrate(db_path) / verify(db_path) 直连临时 SQLite 文件验证未开票视图迁移（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/e2e/test_browser_e2e.py',
        'reason': '整文件以 tempfile .db + filter_variant_api._init_table/_execute_query SQLite 内部建表验证筛选变体链路（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：filter_variant_api 数据访问后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/e2e/test_filter_e2e.py',
        'reason': '整文件以 tempfile .db + filter_variant_api._init_table/_execute_query SQLite 内部建表验证筛选 E2E 链路（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：filter_variant_api 数据访问后端无关化后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/e2e/test_write_scope_e2e.py',
        'reason': '整文件以 sqlite3.connect 直连临时库验证写作用域 E2E 链路（测试写法 SQLite 专有）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/employee/test_employee_self_service_service.py',
        'reason': "整文件以 sqlite3.connect + get_data_source('sqlite') 直连副本库验证员工自助服务全链路（测试写法 SQLite 专有）",
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/test_tm_masterdata_followup.py',
        'reason': "整文件以 sqlite3.connect + shared.schema_subset 手写 SQLite 夹具库验证主数据后续链路（SQLite 专有夹具）",
        'removal_phase': 'P2/M3：改走 db fixture / schema provider 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百零五批（2026-12-26）：SQLite 直连迁移/告警服务套件整文件登记（3 条）----
    {
        'test': 'meta/tests/migrations/test_v694_alert_event_metadata.py',
        'reason': '整文件以 sqlite3.connect 直连 tmp_path 临时库 + 迁移函数 migrate(db_path)/verify(db_path) 验证 v694 告警元数据迁移（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v695_journey_template_and_alert_backfill.py',
        'reason': '整文件以 sqlite3.connect 直连 tmp_path 临时库手写 tasks 基线表 + 迁移函数 migrate(db_path)/verify(db_path) 验证 v695 回填迁移（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v696_task_kind_channel_alert_retire.py',
        'reason': '整文件以 sqlite3.connect 直连 tmp_path 临时库手写 tasks / task_kind_profiles / enum_values 基线表 + 迁移函数 migrate/rollback/verify 验证 v696 退役迁移（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v697_retire_alert_event_legacy_task_id.py',
        'reason': '整文件以 sqlite3.connect 直连 tmp_path 临时库（v694 建表）验证 v697 回链列归档 + DROP COLUMN + rollback/verify（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v713_add_item_structure_line_effectivity.py',
        'reason': '整文件以 sqlite3.connect 直连 tmp_path 临时库手写 DDL/种子验证 v713 effectivity 子表建表/幂等/rollback（SQLite 专有迁移夹具）',
        'removal_phase': 'P2/M3：迁移验证改走 provider 双后端后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/alert/test_alert_event_service.py',
        'reason': '整文件以 sqlite3.connect + alert_event_fixture 手写 SQLite 表结构验证 AlertEventService（SQLite 专有夹具；? 占位符直查）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百零七批（2026-12-26）：sqlite_pattern 池 SQLite 基线全绿候选整文件登记（1 条）----
    {
        'test': 'meta/tests/omni/test_omni_after_sale_service.py',
        'reason': '整文件以 omni_fixtures.build_omni_conn 手写 SQLite DDL（AUTOINCREMENT 建表）验证售后服务流程（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十批（2026-12-27）：sqlite_pattern 池超时 6 文件复判，SQLite 基线全绿 + SQLite 文件路径契约（1 条）----
    {
        'test': 'meta/tests/service/health/test_health_apps_visibility_20260925.py',
        'reason': '整文件以 sqlite3 backup 复制平台库为 SQLite 文件 + create_app(db_path=SQLite 文件) 验证 runtime_apps.json 落盘与启用应用可见性；PG 无文件库路径（PG 终验 4E：Path(platform_migrated_seed) 为 dict）',
        'removal_phase': 'P4：文件路径类用例改写为后端无关（create_app 走数据源句柄）后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十一批（2026-12-27）：SQLite 文件级迁移函数契约（1 条）----
    {
        'test': 'meta/tests/service/vendor/test_vendor_invoice_freight_match_p2e.py',
        'reason': '用例直接调用 SQLite 文件级迁移函数 v524.migrate/v529.migrate/verify(str(db_file))（sqlite3 连接 + sqlite_master/PRAGMA），PG 无文件库路径（PG 终验 5E：v524.migrate 返回 False）',
        'removal_phase': 'P4：v524/v529 迁移函数改为数据源无关（接受 SQLDataSource）后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十二批（2026-12-27）：MP-T9 积分过期任务整文件登记（1 条）----
    {
        'test': 'meta/tests/omni/test_member_expire_job.py',
        'reason': '整文件以 omni_fixtures.build_omni_conn 手写 SQLite DDL + sqlite3 直连/PRAGMA 校验过期账本与审计副作用（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十三批（2026-12-27）：MP-T1/T2 POS 会员积分接线整文件登记（1 条）----
    {
        'test': 'meta/tests/omni/test_member_growth_wiring.py',
        'reason': '整文件以 sqlite3.connect(":memory:") 手写零售/会员表结构校验 POS 成交与退货冲正积分接线（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十二批（2026-12-27，PG 适配）：未归池小文件筛查，SQLite 基线全绿但整文件直连 SQLite meta 库（1 条）----
    {
        'test': 'meta/tests/service/menu/test_menu_reachability.py',
        'reason': '整文件以 sqlite3.connect(get_meta_db_path()) 直连 SQLite meta/architecture.db 读取 menus 表校验菜单分层/可达性（SQLite 专有库文件；PG 终验 3F：读到的本地库为陈旧快照，与当前 schema/菜单声明不一致）',
        'removal_phase': 'P2/M3：菜单守卫改为经 db fixture / 数据源读取 menus 后移除',
        'owner': 'test-infra',
    },
    # ---- CRM P0 移植（2026-12-27）：整文件以 sqlite3 :memory: 自建最小表结构验证（4 条）----
    {
        'test': 'meta/tests/api/test_crm_permissions.py',
        'reason': '整文件以 sqlite3.connect(":memory:") 自建 users/employee_data_scopes 表验证 CRM 数据权限条件模板（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_crm_p0_metadata.py',
        'reason': '整文件以 sqlite3.connect(":memory:") 自建 contacts 表验证唯一索引/外键约束（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_crm_p0_migrations.py',
        'reason': '整文件直连临时 SQLite 库验证 v704 联系人回填迁移 migrate/verify（迁移函数仅接受 sqlite 文件路径）',
        'removal_phase': 'P2/M3：迁移函数改为数据源无关后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_crm_chain_guards.py',
        'reason': '整文件经 crm_p0_support 以 sqlite3.connect(":memory:") 自建表验证 CRM 上下游与金额链守卫（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：crm_p0_support 改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- 绩效评估引擎移植（2026-12-27）：整文件 SQLite 临时库（1 条）----
    {
        'test': 'meta/tests/service/test_evaluation_services.py',
        'reason': '整文件复制 SQLite schema 快照并以 sqlite3.connect 直连 + SQLiteAdapter 验证评估域六类服务（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / PG 适配后移除',
        'owner': 'test-infra',
    },
    # ---- 供应商品类授权移植（2026-12-27）：整文件 SQLite 临时库（16 条）----
    {
        'test': 'meta/tests/migrations/test_v708_supplier_category_and_asl.py',
        'reason': '整文件以 sqlite3 直连临时库验证 v708 品类/授权表迁移 migrate/verify/rollback（迁移函数仅接受 sqlite 文件路径）',
        'removal_phase': 'P2/M3：迁移测试改走 db fixture / PG 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_v709_party_relation_temporary_validity.py',
        'reason': '整文件以 sqlite3 直连临时库验证 v709 临时有效期迁移 migrate/verify/rollback（迁移函数仅接受 sqlite 文件路径）',
        'removal_phase': 'P2/M3：迁移测试改走 db fixture / PG 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_blacklist.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商黑名单服务（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_category.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证采购品类树服务（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_category_gate.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证品类提交闸门（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_category_gate_rollout.py',
        'reason': '整文件以 sqlite3.connect 临时库验证闸门灰度工具（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_category_jobs.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证品类到期作业（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_category_launch_import.py',
        'reason': '整文件以 sqlite3.connect 临时库验证品类上线导入脚本（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_exit.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商退出服务（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_gate.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商承诺闸门（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_lifecycle.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商生命周期状态机（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_lifecycle_backfill.py',
        'reason': '整文件以 sqlite3.connect 临时库验证 v707 生命周期回填迁移（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_lifecycle_jobs.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商生命周期到期作业（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_vendor_site.py',
        'reason': '整文件以 sqlite3 内存库自建表验证供应商地点绑定/生效状态/闸门（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/migrations/test_vendor_site_migrations.py',
        'reason': '整文件以 sqlite3 临时库验证 v711/v712 供应商地点迁移（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_onboarding.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商准入单服务（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_qualification.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商资质证书服务（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_supplier_segmentation.py',
        'reason': '整文件以 sqlite3.connect 临时库验证供应商分级只读投影（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_vendor_category.py',
        'reason': '整文件以 sqlite3.connect 临时库自建表验证供应商品类授权服务与生命周期联动（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十六批（2026-12-27，待办池复判）：SQLite 基线修复后转绿，整文件 SQLite 专有夹具（3 条）----
    {
        'test': 'meta/tests/api/test_device_ingest_api.py',
        'reason': '整文件以 get_data_source("sqlite", database=tmp_path) 自建 DDL/种子验证设备事件接入端点（SQLite 专有夹具；PG 终验 13E：禁止 SQLiteAdapter 回退）',
        'removal_phase': 'P2/M3：夹具改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_pii_export_api.py',
        'reason': '整文件以 sqlite3.connect(tmp .db) + SQLiteAdapter 自建 pii_export 表验证 L3 导出审批/水印/一次性下载（SQLite 专有夹具；PG 终验 36E：禁止 SQLiteAdapter 回退 + 禁止驱动直连）',
        'removal_phase': 'P2/M3：夹具改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/omni/test_omni_member_pos_member_ref.py',
        'reason': '整文件以 sqlite3.connect(":memory:") + v568 迁移表 DDL + MemDataSource 验证 POS 会员 ref 校验/自动绑定（SQLite 专有夹具；PG 终验 12E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十七批（2026-12-28，待办池复判）：种子/类型域玩具表补新列后转绿，整文件 SQLite 专有夹具（4 条）----
    {
        'test': 'meta/tests/service/seed/test_seed_approval.py',
        'reason': '整文件以 sqlite3.connect 临时库 + 玩具 DDL（approval_policies/conditions/steps）验证审批种子幂等与 check_declaration（SQLite 专有夹具；PG 终验 3F+3E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/seed/test_seed_audit.py',
        'reason': '整文件以 sqlite3.connect 临时库 + 玩具 DDL 验证 audit_capabilities/render_audit 只读能力矩阵（SQLite 专有夹具；PG 终验 3E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/type/test_type_seed_fields.py',
        'reason': '整文件以 sqlite3.connect 临时库 + 玩具 type_definitions DDL 验证类型种子字段投影（SQLite 专有夹具；PG 终验 2E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/unit/test_seed_generator.py',
        'reason': '整文件以 sqlite3.connect 临时库验证 seed_generator 生成迁移/幂等/更新模式（SQLite 专有夹具；PG 终验 7E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十八批（2026-12-28，待办池复判）：collab 桩补钩子 + 迁移契约合并文件，整文件 SQLite 专有夹具（2 条）----
    {
        'test': 'meta/tests/service/collab/test_collab_source_uid.py',
        'reason': '整文件以 sqlite3.connect(:memory:) + _StubDataSource 桩验证 source_uid 归一/写入盖章（SQLite 专有夹具；PG 终验按 SQLITE_ONLY 整文件 skipped）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/migration/test_migrations_contracts.py',
        'reason': '整文件以 sqlite3.connect 临时库重放 migration 并断言 sqlite_master/索引约束（SQLite 专有夹具；PG 终验按 SQLITE_ONLY 整文件 skipped）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百一十九批（2026-12-28，待办池复判）：整文件 SQLite 专有夹具（8 条）----
    {
        'test': 'meta/tests/service/fulfillment/test_fulfillment_templates.py',
        'reason': '整文件经 get_data_source("sqlite", database=tmp) 创建 SQLite 适配器验证履约模板发布/幂等（SQLite 专有夹具；PG 终验 E：pg profile 禁止 SQLiteAdapter）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/quality/test_inspection_plan_binding.py',
        'reason': '整文件以 sqlite3.connect(:memory:) + 玩具表验证质检计划行绑定 resolver（SQLite 专有夹具；PG 终验 6E+6F：禁止驱动直连 + 方言语法差异）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_transaction_ops_check.py',
        'reason': '整文件以 sqlite3.connect 临时库 + 玩具 schema 验证 preflight/postcheck 门禁（SQLite 专有夹具；PG 终验 2E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/tools/test_transaction_review_report.py',
        'reason': '整文件以 sqlite3.connect 临时库 + 玩具 schema 验证 handoff 聚合报告（SQLite 专有夹具；PG 终验 1E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/supplier/test_supplier_negotiation_all.py',
        'reason': '整文件复用 test_supplier_sourcing_all 的 sqlite3 模板库夹具验证谈判迁移/守卫（SQLite 专有夹具；PG 终验 5E+4F：禁止驱动直连 + type_definitions 无 tenant_id）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_activity_service.py',
        'reason': '整文件以 crm_p0_support.new_connection（sqlite3 :memory: + shared.schema_subset）验证 CRM 活动服务（SQLite 专有夹具；PG 终验 E：禁止驱动直连 + PG schema 生成物缺 CRM 表）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_crm_lead_service.py',
        'reason': '整文件以 crm_p0_support.new_connection（sqlite3 :memory: + shared.schema_subset）验证线索转化服务（SQLite 专有夹具；PG 终验 E：禁止驱动直连 + PG schema 生成物缺 CRM 表）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_vendor_default_site_guard.py',
        'reason': '整文件以 crm_p0_support.new_connection / subcontract_fixtures（sqlite3 :memory: + shared.schema_subset）验证默认地点守卫、v711 视图边界与委外读路径（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_evaluation_wiring.py',
        'reason': '整文件复制 SQLite schema 快照并以 sqlite3.connect 直连 + SQLiteAdapter 验证评估菜单/action_runtime/通用动作路径/非法 object_type/绩效消费（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / PG 适配后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_person_contact_single_source.py',
        'reason': '整文件以 crm_p0_support.new_connection（sqlite3 :memory: + shared.schema_subset）验证自然人联系方式单一真源与 v715 回填迁移（SQLite 专有夹具）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/test_crm_opportunity_service.py',
        'reason': '整文件以 crm_p0_support.new_connection（sqlite3 :memory: + shared.schema_subset）验证商机服务（SQLite 专有夹具；PG 终验 E：禁止驱动直连 + PG schema 生成物缺 CRM 表）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百二十批（2026-12-28，PG 适配）：待办池复判，SQLite 基线全绿但整文件开 SQLite app 库（1 条）----
    {
        'test': 'meta/tests/service/app/test_app_db_routing.py',
        'reason': '整文件经 open_app_data_source 打开 SQLite app 库（test_temp 文件）验证 app 库路由开关/回落语义（app 库按设计为 SQLite；PG 终验 9F：pg profile 禁止 SQLiteAdapter）',
        'removal_phase': 'P2/M3：app 库路由用例改为经 db fixture / PG 侧 app schema 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/api/test_crm_lead_convert_api.py',
        'reason': '整文件以 crm_p0_support.new_connection（sqlite3 :memory: + shared.schema_subset）验证线索转化 API（SQLite 专有夹具；PG 终验 E：禁止驱动直连 + PG schema 生成物缺 CRM 表）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'test': 'meta/tests/service/demand/test_demand_trace_graph.py',
        'reason': '整文件以 sqlite3.connect(":memory:") 自建 doc_flow_edges / demand_trace 视图夹具验证追溯图服务与视图降级（SQLite 专有夹具；PG 终验 8E：pg profile 禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
    # ---- P2 第一百二十三批（2026-12-29，复盘收尾）：大分支合入新增测试登记 ----
    {
        'test': 'meta/tests/service/pricing/test_pricing_amount_wp3.py',
        'reason': '整文件以 sqlite3.connect 自建文件库 + SQLiteAdapter + SQLite 专有 DDL（AUTOINCREMENT）验证定价确定服务（测试写法 SQLite 专有；PG 终验 E：禁止驱动直连）',
        'removal_phase': 'P2/M3：改走 db fixture / make_ds 后移除',
        'owner': 'test-infra',
    },
)


def sqlite_only_test_reason(nodeid: str) -> Optional[str]:
    """命中 sqlite-only 登记表时返回原因，否则 None。

    - `file.py::test_fn` 条目：按 nodeid 路径后缀匹配；
    - 仅 `file.py` 条目（文件级）：匹配该文件下所有用例 nodeid。
    """
    normalized = str(nodeid or '').replace('\\', '/')
    for entry in SQLITE_ONLY_TESTS:
        target = entry['test']
        if '::' in target:
            if normalized.endswith(target):
                return entry['reason']
        elif normalized == target or normalized.startswith(target + '::'):
            return entry['reason']
    return None


# [多后端 P1-3~P1-10 / D-3] sqlite-only 测试脚手架登记表：旧夹具/工厂/helper 的非 SQLite
# 后端行为 = 显式拒绝运行（raise RuntimeError，消息附 reason/removal_phase），禁止静默
# 回落到 SQLite 造成假绿。逐函数 ds 化属 P2/M3 批量写法改造，完成后移除登记。
SQLITE_ONLY_SCAFFOLDS: Tuple[Dict[str, str], ...] = (
    {
        'target': 'meta.tests.conftest::db_session',
        'kind': 'fixture',
        'reason': 'session 级裸 sqlite3 连接（TEST_DB_PATH）+ WAL PRAGMA',
        'removal_phase': 'P2/M3：改 worker 级 provider ds 或删除使用方后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.conftest::db_connection',
        'kind': 'fixture',
        'reason': '临时 .db 文件 + 手写 SQLite DDL（7 张表）',
        'removal_phase': 'P2/M3：改 schema_subset/TestDatabase 兼容连接后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.fixtures::db_session',
        'kind': 'fixture',
        'reason': '裸 sqlite3.connect(TEST_DB_PATH) 只读连接',
        'removal_phase': 'P2/M3：改 provider 只读 ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.fixtures::db_isolated',
        'kind': 'fixture',
        'reason': '独立临时 .db + 手写 SQLite DDL（_create_test_schema）',
        'removal_phase': 'P2/M3：改用 db / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._hcm_helpers::connect',
        'kind': 'factory',
        'reason': '裸 sqlite3.connect(:memory:) + 手写 SQLite DDL',
        'removal_phase': 'P2/M3：接受 SQLDataSource / provider 连接后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._permission_grant_helpers::connect',
        'kind': 'factory',
        'reason': '裸 sqlite3.connect(:memory:) 权限授予测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._customer_invoice_helpers::build_memory',
        'kind': 'factory',
        'reason': '内存 sqlite3 库 + SQLite DDL 开票测试脚手架',
        'removal_phase': 'P2/M3：接受 ds/provider 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._vendor_invoice_helpers::make_env',
        'kind': 'factory',
        'reason': '直接构造 SQLiteAdapter + 模板库复制',
        'removal_phase': 'P2/M3：改用 db / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.import_export_helpers::_first_existing_version_id',
        'kind': 'helper',
        'reason': "get_data_source('sqlite') 固定 SQLite 测试库",
        'removal_phase': 'P2/M3：改用 make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._billing_plan_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory: + 手写 SQLite DDL 计费计划测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._dimension_scope_engine_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory: + 手写 SQLite DDL 维度范围测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._position_permission_set_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory: 职位权限集测试库',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.factories._location_resolver_helpers',
        'kind': 'factory',
        'reason': 'sqlite3 :memory:/文件库地点解析测试脚手架',
        'removal_phase': 'P2/M3：接受 SQLDataSource 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.quality_fixtures',
        'kind': 'fixture-helper',
        'reason': 'e2e_connection 裸 sqlite3 连接 + PRAGMA 补列',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.subcontract_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: + 手写 DDL/MemDataSource 委外测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.work_order_cost_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: + 手写 DDL 工单成本测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.transition_event_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: 状态迁移事件测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
        'owner': 'test-infra',
    },
    {
        'target': 'meta.tests.shared.meta_repository_fixtures',
        'kind': 'fixture-helper',
        'reason': 'sqlite3 :memory: MetaRepository 测试夹具',
        'removal_phase': 'P2/M3：改走 db / make_ds 后移除',
        'owner': 'test-infra',
    },
)


def sqlite_only_scaffold_reason(target: str) -> Optional[str]:
    """命中 sqlite-only 脚手架登记表时返回原因，否则 None。

    精确匹配 `module::func`，或按模块级条目（target 为模块路径）匹配整个模块。
    """
    module = str(target or '').split('::', 1)[0]
    for entry in SQLITE_ONLY_SCAFFOLDS:
        if entry['target'] == target or entry['target'] == module:
            return entry['reason']
    return None


# [P1-7] SQLite 专有测试写法禁止模式表（lint 规则真源，按后端可扩展）。
# 每项: id / regex（编译期逐行匹配）/ reason。
SQLITE_ONLY_PATTERNS: Tuple[Dict[str, str], ...] = (
    {
        'id': 'sqlite3-driver',
        'regex': r'\bsqlite3\.connect\s*\(',
        'reason': '禁止 sqlite3 直连（非 SQLite 后端不可运行）',
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
    {
        'id': 'sqlite-adapter',
        'regex': r'\bSQLiteAdapter\s*\(',
        'reason': '禁止直接构造 SQLiteAdapter（改用 make_ds / db fixture）',
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
    {
        'id': 'get-data-source-sqlite',
        'regex': r"""get_data_source\(\s*['"]sqlite['"]""",
        'reason': "禁止 get_data_source('sqlite')（改用 make_ds / provider）",
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
    {
        'id': 'pragma',
        'regex': r'\bPRAGMA\s+\w+',
        'reason': 'PRAGMA 为 SQLite 专有元指令',
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
    {
        'id': 'sqlite-master',
        'regex': r'\bsqlite_(?:master|schema)\b',
        'reason': 'sqlite_master/sqlite_schema 为 SQLite 专有元表（PG 仅兼容视图，strict 目标应改 introspection）',
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
    {
        'id': 'autoincrement',
        'regex': r'\bAUTOINCREMENT\b',
        'reason': 'AUTOINCREMENT 为 SQLite 专有语法（PG 用 IDENTITY）',
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
    {
        'id': 'sqlite-now',
        'regex': r"\bdatetime\(\s*'now'\s*\)",
        'reason': "datetime('now') 为 SQLite 专有时间函数",
        'owner': 'test-infra',
        'removal_phase': 'Phase 5（SQLite 退役后移除）',
    },
)

_SQLITE_ONLY_PATTERN_RE = tuple(
    (p['id'], re.compile(p['regex']), p['reason']) for p in SQLITE_ONLY_PATTERNS
)


def sqlite_only_pattern_hits(text: str) -> Tuple[str, ...]:
    """返回文本命中的 SQLite 专有模式 id（按登记顺序去重）；用于 lint 增量门禁。"""
    if not text:
        return ()
    hits = []
    for pattern_id, pattern_re, _reason in _SQLITE_ONLY_PATTERN_RE:
        if pattern_re.search(text) and pattern_id not in hits:
            hits.append(pattern_id)
    return tuple(hits)
