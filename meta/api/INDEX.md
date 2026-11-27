# meta/api/INDEX.md

> 后端 HTTP 层索引：102 个模块。找接口先看这里，不要全仓 grep —— 「权限」全仓命中 1650 个文件，api 层只占 68 个。
> api 层只做参数解析 / 鉴权 / 响应封装，业务逻辑在 [../services/INDEX.md](../services/INDEX.md)。

## 常见任务直达

| 我要… | 看这里 |
|---|---|
| 改 BO 的 CRUD / 通用动作 | `bo_api.py`（4601 行，按 `offset/limit` 读）、`bo_action_api.py` |
| 改元模型定义 / 菜单 / 配置 | `meta_api.py`、`meta_enum_api.py`、`schema_api.py`、`configuration_api.py` |
| 权限判定 / 授权入口 | `unified_permission_api.py`、`permission_api.py`、`permission_dimension_api.py` |
| 角色 / 菜单 / 用户 | `role_api.py`、`role_menu_api.py`、`menu_permission_api.py`、`user_api.py` |
| 登录 / 会话 | `auth_api.py` |
| 枚举维护 | `enum_api.py`（1120 行）、`meta_enum_api.py` |
| 导入导出 | `export_import_api.py`（1280 行）→ 业务在 `services/import_export_service.py` |
| 审计日志查询 | `audit_api.py`（1753 行）、`audit_operation_api.py` |
| 任务 / 工单 | `task_*.py`（7 个）、`work_order_api.py` |
| 数据库 / 运维 / 诊断 | `database_api.py`、`db_admin_api.py`、`diagnostics_api.py`、`ops_api.py` |
| 新写一个 API | 复制 `API_TEMPLATE.py` |

## 内部基础设施（下划线前缀，业务里不要重新实现）

`_response_contract.py`（统一响应） · `_problem_details.py`（错误体） · `_audit_helper.py`（审计写入） · `_messages.py` · `_deprecation.py` · `_dual_route.py` · `decorators.py`

## 按域分组

**元模型 / BO（14）**
`meta_api.py` 1532 · `meta_enum_api.py` · `meta_utility_routes_api.py` · `bo_api.py` 4601 · `bo_action_api.py` 813 · `bo_api_preview.py` · `schema_api.py` · `enum_api.py` 1120 · `object_identity_api.py` · `key_template_api.py` · `configuration_api.py` · `filter_variant_api.py` · `management_dimension_api.py` · `special_routes_api.py` 810

**权限 / 身份 / 组织（21）**
`permission_api.py` · `permission_audit_api.py` · `permission_bundle_api.py` · `permission_dimension_api.py` 2590 · `permission_rule_api.py` · `permission_set_api.py` · `permission_set_dimension_scope_api.py` 718 · `permission_set_menu_api.py` 836 · `permission_sync_api.py` · `unified_permission_api.py` · `data_permission_api.py` · `role_api.py` · `role_dimension_scope_api.py` · `role_menu_api.py` 790 · `menu_permission_api.py` 518 · `user_api.py` 969 · `auth_api.py` · `org_api.py` · `org_function_api.py` · `owner_transfer_api.py` · `agent_api.py`

**单据 / 业务（20）**
`sales_order_expand_api.py` · `sales_order_pricing_api.py` · `pricing_api.py` · `allocation_api.py` · `sourcing_api.py` · `supplier_sourcing_api.py` · `consignment_settlement_api.py` · `customer_consignment_api.py` · `inventory_aging_api.py` · `handling_unit_api.py` · `wms_mobile_api.py` · `wms_task_confirm_api.py` · `quality_inspection_api.py` · `engineering_change_api.py` · `work_order_api.py` · `doc_flow_api.py` · `amount_trace_api.py` · `association_api.py` · `overlap_api.py` · `rule_hold_api.py`

**任务 / 流程（12）**
`task_api.py` · `task_assign_api.py` · `task_board_api.py` · `task_decision_api.py` · `task_delegation_api.py` · `task_inbox_api.py` 599 · `task_participation_api.py` · `workflow_api.py` · `rule_center_api.py` · `approval_policy_api.py` · `intent_api.py` · `scheduler_api.py`

**导入导出 / 查询 / 统计 / 审计（8）**
`export_import_api.py` 1280 · `query_api.py` · `stats_api.py` · `project_overview_api.py` · `metrics_api.py` · `audit_api.py` 1753 · `audit_management_api.py` · `audit_operation_api.py`

**系统 / 运维 / 集成（12）**
`database_api.py` · `db_admin_api.py` · `diagnostics_api.py` · `debug_api.py` · `ops_api.py` · `integration_api.py` · `integration_module_api.py` 854 · `m8_api.py` · `notification_api.py` 892 · `print_api.py` 739 · `attachment_api.py` · `annotation_routes_api.py`

**其他（7）**
`job_admin_api.py` 1039 · `manage_api.py` 1609 · `value_help_api.py` · `labor_api.py` · `test_api.py`（测试端点，无需认证） · `__init__.py` · `API_TEMPLATE.py`

## 使用提示

- 只有 `bo_api.py` / `permission_dimension_api.py` / `audit_api.py` 等少数文件超过 1000 行，其余多数 < 400 行；定位优先看文件名而不是搜内容。
- 改接口必须同步检查 `src/api/` 前端调用方（前端 792 个文件中「权限」命中 104 个）。
