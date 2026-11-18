# Tasks — 规则中心 UI 逻辑下沉与通用化

- [x] T1 后端筛选下沉
  - `meta/services/rule_catalog_service.py`：新增 `_dimension_value` + `list_rules` 6 个筛选参数
  - 验收：`source_bo / target_bo / document_type / line_type / item_group / scope_bo` 精确过滤生效

- [x] T2 API 透传 + 权限
  - `meta/api/rule_center_api.py`：`GET /rules` 加 `@require_permission('rule_center:read')`，透传 6 个 query
  - 验收：admin 调用 200；未授权 403；筛选参数到达 service

- [x] T3 详情 `available_actions`
  - `rule_catalog_service.get_rule()` + `_available_actions()`
  - 验收：可配置项无草稿 → `publish=false, reasons.publish='no_draft'`；有 PUBLISH 历史 → `rollback=true`；非可配置项全部 false

- [x] T4 通知 descriptor 字段
  - `_bo_yaml_descriptors` detail 增加 `event_name / condition_summary / channels / recipients / recipient_kinds / dedupe`
  - `rule_center_view.yaml` 通知页签列 + 中文名
  - 验收：`GET /rules?sources=notification` 行内可见上述字段

- [x] T5 枚举单真源
  - 新建 `meta/core/notification_contract.py`
  - 改造 `change_event_dispatcher / notification_rule_evaluator / rule_declaration_validator`
  - `get_view_config` 注入 `notification_options`
  - 验收：通知 4 个测试文件全绿；`view-config` 含 5 事件 / 5 渠道 / 收件人 / 去重标签

- [x] T6 前端去硬编码
  - `RuleCenterPage.vue`：服务端分页筛选、`available_actions`、`tab.p2`、`total`
  - 验收：分页切页不重置；筛选由后端返回；按钮可用性随详情变化

- [x] T7 回归
  - `test.py --file`：`test_rule_center_api.py`、`test_rule_center_view_contract.py`、`test_notification_rule_evaluator.py`、`test_notification_rule_delivery.py`
  - 前端构建/现有单测通过
