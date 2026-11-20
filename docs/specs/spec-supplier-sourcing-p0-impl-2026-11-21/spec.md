# 供应商寻源 P0 实现规格（spec.md）

> 主规格：`docs/specs/spec-supplier-sourcing-object-model-2026-11-20.md` v1.2（唯一业务真源，本文件只做实现决策收敛）。
> 状态：待审批。审批通过后才进入编码。
> 测试唯一入口：`python d:\filework\test.py --single <file>`（禁 pytest）。

## 1. 目标与完成标准

P0 交付一条可用闭环：请购行 → 询价（RFQ/RFI）→ 邀请 → 代录报价 → 比价 → 行级授标 → 价格事实写回 + PO 草稿。

完成判据：
- 5 个对象可建、可查、可走状态；报价可修订；比价页返回矩阵；授标可拆分。
- 授标幂等：重复授标不产生重复 `rate_tables` / `rate_records` / PO。
- `sealed` 报价在 `due_at` 前对任何业务角色返回 403。
- 现有采购取价回归通过，且仅对本寻源生成的报价表生效。
- `npm run build` 通过。

## 2. 已锁定决策

1. 单一聚合根 `supplier_negotiation`，`negotiation_type ∈ rfq/rfi`；RFI→RFQ 用 `parent_negotiation_id` + `revision_no`。
2. 授标无独立表：真源在 `supplier_response_line.award_status / awarded_qty / award_reason`；谈判行完成度读取时 `SUM`。
3. 不落缓存列：`negotiation.award_status`、`response.total_amount`、`response.award_status`、`line.awarded_qty`、`line.status='awarded'` 一律不建。
4. `supplier_negotiation_supplier.invitation_status ∈ invited/declined/withdrawn`；`responded` 与 `responded_at` 为派生。
5. 有效响应 = 同谈判同供应商 `revision_no` 最大且 `status != withdrawn`（N-24）。
6. 唯一允许冗余：`supplier_negotiations.approval_status`（审批回调维护）。
7. `award_outcome ∈ po/price_only`（P0），默认 `po`。
8. 报价不注册 `doc_flow`，不消耗请购数量。
9. 写面单一入口：`meta/api/supplier_sourcing_api.py` 的 6 个端点；`supplier_negotiation` 的通用 CRUD 设为 `read_only`，任何状态/授标字段不可经 PUT 修改。
10. 价格事实写回只停用 `rate_tables.source_negotiation_id IS NOT NULL` 的本寻源旧表，人工报价表不动。

### 2.1 与主规格的一处实现修正（需审批知悉）

主规格 §9 计划用 BO YAML `actions` 的 `behavior.effects.trigger` 承载写面。实际平台该分支会 `try/except` 吞掉 handler 异常（`meta/core/action_executor.py` L3138-3145），授标失败会被当成成功。因此：

- 写面改为 `supplier_sourcing_api.py` 的显式业务端点（与 `pricing_api.py` / `sourcing_api.py` 同类模式），全部 `@login_required` + `@declare_permission`。
- YAML 仍声明 `rules`（状态迁移）供 `StateTransitionButtons` 展示与守卫；发布/关闭/评估/取消同时可由状态迁移触发，但业务校验以 API 服务层为准。
- 授标只允许 API 端点，不提供状态迁移旁路。

## 3. 数据层

### 3.1 新迁移 `meta/migrations/v325__supplier_sourcing.py`

结构：`migrate(conn)` / `verify(conn)` / `rollback(conn)`，全部幂等（先查 `sqlite_master` / `PRAGMA table_info`），逐项打印 `[NEW]/[SKIP]`。

建表（字段按主规格 §4.3-4.7；CHECK 使用主规格枚举）：

| 表 | 关键约束 |
|---|---|
| `supplier_negotiations` | `UNIQUE(negotiation_no)`；`status` 六态；`visibility_mode ∈ open/blind/sealed`；`award_outcome ∈ po/price_only` |
| `supplier_negotiation_lines` | `UNIQUE(negotiation_id, line_no)`；`status ∈ open/cancelled` |
| `supplier_negotiation_suppliers` | `UNIQUE(negotiation_id, supplier_party_id)`；`invitation_status ∈ invited/declined/withdrawn` |
| `supplier_responses` | `UNIQUE(negotiation_id, supplier_party_id, revision_no)`；`UNIQUE(response_no)`；8 态 |
| `supplier_response_lines` | `UNIQUE(response_id, negotiation_line_id)`；`award_status ∈ none/awarded/rejected` |

加列（幂等 `ALTER TABLE ... ADD COLUMN`）：
- `rate_tables.source_negotiation_id INTEGER`
- `rate_tables.supplier_party_id INTEGER`
- `rate_records.source_response_line_id INTEGER`
- `purchase_order_lines.source_quotation_line_id INTEGER`

`rate_tables.type` 枚举扩展：
- 现状 CHECK 仅 `standard/contract/promotion`，而取价引擎已使用 `quotation/quote/agreement/bpa`（`purchase_pricing_service.py` L46-47）。
- 处理：迁移内重建 `rate_tables`（关闭 FK、建新表、复制数据、重建索引），CHECK 改为 `standard/contract/promotion/quotation/quote/agreement/bpa`。
- 同时更新 `meta/schemas/rate_table.yaml` 的 `type.enum_values`。

索引：
`idx_sn_status_due(status,due_at)`、`idx_sn_requisition(requisition_id)`、`idx_sn_parent(parent_negotiation_id)`、`idx_sn_buyer(tenant_id,buyer_user_id,status)`、`idx_snl_negotiation`、`idx_snl_req_line`、`idx_sns_negotiation`、`idx_sns_supplier`、`idx_sr_negotiation`、`idx_sr_supplier`、`idx_srl_response`、`idx_srl_neg_line`、`idx_rate_tables_source_neg`、`idx_rate_tables_supplier`、`idx_rate_records_source_resp`、`idx_po_lines_source_quote`。

### 3.2 `meta/schemas/generated_schema.sql`

迁移写完后执行 `python -m meta.tools.sync_schema --generate` 重新生成并提交差异；若工具不可用，按迁移 DDL 手工同步同一段。

## 4. 元数据 YAML

新增 5 个文件（每个含 `id/name/table_name/fields/ui_view_config/generic_api_mode`）：

| 文件 | `id` | `table_name` | `generic_api_mode` |
|---|---|---|---|
| `meta/schemas/supplier_negotiation.yaml` | `supplier_negotiation` | `supplier_negotiations` | `read_only` |
| `meta/schemas/supplier_negotiation_line.yaml` | `supplier_negotiation_line` | `supplier_negotiation_lines` | `standard` |
| `meta/schemas/supplier_negotiation_supplier.yaml` | `supplier_negotiation_supplier` | `supplier_negotiation_suppliers` | `standard` |
| `meta/schemas/supplier_response.yaml` | `supplier_response` | `supplier_responses` | `standard` |
| `meta/schemas/supplier_response_line.yaml` | `supplier_response_line` | `supplier_response_lines` | `standard` |

`supplier_negotiation.yaml` 的 `rules`（供状态守卫与按钮）：
- `publish_negotiation`: draft → published，`side_effects: [{type: set_field, target: published_at, value: "NOW()"}]`
- `close_negotiation`: published → closed，`closed_at = NOW()`
- `start_evaluation`: closed → evaluating
- `cancel_negotiation`: draft/published/closed/evaluating → cancelled
- `award_negotiation`: evaluating → awarded，`awarded_at = NOW()`，`ui_hints.hidden: true`（授标只经 API）

详情 `ui_view_config.detail.tabs`：
- `fields`（基本信息）
- `stage_indicator`：`props: {stages: [...]}`（内联阶段，需小改 `stage_indicator_service.py`，见 §6）
- `bid_comparison`：`type: custom`，`order: 60`
- `history`：`type: activity_timeline`，`props.sources: [audit_logs, task_events]`

列表 `ui_view_config.list`：
- `queues`: `my_open`（buyer_user_id=$current_user，status in draft/published/closed/evaluating）、`due_soon`（due_at ≤ now+3d）、`overdue`（due_at < now 且 status=published）、`to_award`（status=evaluating）
- `markers`: `overdue`、`evaluating`、`awarded`、`cancelled`
- `rowClassName` 由 markers 驱动（复用 MetaListPage K10e）

## 5. 种子（写在 v325 迁移内，模板对齐 `v298__sales_quotation_seed.py`）

- `type_definitions`：头 `SN_RFQ`（询价）/`SN_RFI`（信息征询），scope_bo=`supplier_negotiation`；行 `SNL_GOODS`/`SNL_SERVICE`。RFQ 默认类型绑定 `SNL_GOODS`。
- `number_sequences`：`RFQ` 模式 `RFQ-{DATE:yyyymm}-{SEQ:5}`、`RFI` 模式 `RFI-{DATE:yyyymm}-{SEQ:5}`，`date_field=created_at`；分别绑定两个头类型。
- `permissions`：`supplier_negotiation:create|read|update|delete|publish|award`；`supplier_response:create|read|update`。
- `approval_policies`：`SN_AWARD`，`scope_bo=supplier_negotiation`、`trigger_action=award`、`priority=100`、`status=active`、无条件行=全量必审。若审批引擎要求至少一条条件，则补 `field_id=<award_outcome 字段 id>`、`operator=is_not_empty`；以实现时引擎实际行为为准，并在测试中断言。
- `control_parameter_defs`：`supplier_sourcing.award_outcome_default='po'`（text）、`supplier_sourcing.allow_late_response_default='false'`（bool）、`supplier_sourcing.sealed_visibility_default='sealed'`（text），domain=`procurement`，target_bo=`supplier_negotiation`。
- `menus`：父菜单 `procurement`；`supplier-sourcing`，`/supplier-negotiations`，`page_type=object_list`，`primary_object_type=supplier_negotiation`，`bo_bindings` 含 create/read/update/delete/list，`required_permissions` 对应上述读/写码。
- 不新增角色、不新增任务/审计/附件/导入/调度表。

## 6. 服务层（4 个文件）

统一约定：
- 自定义异常 `SupplierSourcingError(code, message, status_code=422, extra=None)`，沿用 `SourcingError` 形态。
- 读用 `ds.query`；写用 `ds.execute` 并在 `ds.transaction()`（有则用）内完成；每次写后调用 `_write_audit(...)` 写 `audit_logs`（含 `extra_data` JSON）。
- 不用 `BOFramework.update` 写状态，避免 `supplier_negotiation` 只读档位与权限拦截器冲突；状态合法性由服务显式校验。

### 6.1 `meta/services/supplier_negotiation_service.py`
- `_load(ds, negotiation_id) -> dict`（不存在抛 404 `NEGOTIATION_NOT_FOUND`）
- `publish(ds, negotiation_id, *, user_id=None, now=None) -> dict`：校验 `draft`、`due_at` 非空、≥1 行、≥1 受邀供应商；写 `status='published'`、`published_at`。
- `close(ds, negotiation_id, *, user_id=None, now=None) -> dict`：`published → closed`，写 `closed_at`。
- `start_evaluation(ds, negotiation_id, *, user_id=None, response_ids=None) -> dict`：`closed → evaluating`；可选把指定响应置 `shortlisted`。
- `cancel(ds, negotiation_id, *, user_id=None, reason='') -> dict`：允许 `draft/published/closed/evaluating`；头 `cancelled`，行全 `cancelled`；审计写 reason。
- `convert_to_rfq(ds, negotiation_id, *, user_id=None) -> dict`：复制头/行，`parent_negotiation_id=源 id`、`revision_no=源+1`、`status=draft`、重新取号；返回新 id。
- `effective_responses(ds, negotiation_id) -> list[dict]`：N-24。
- `line_awarded_qty(ds, negotiation_id) -> dict[int, float]`：`SUM(awarded_qty)` where `award_status='awarded'`。

### 6.2 `meta/services/supplier_response_service.py`
- `submit_response(ds, negotiation_id, payload, *, user_id=None, now=None) -> dict`
  - 校验谈判允许报价（`published/closed/evaluating`）、供应商在受邀名单、行属于谈判、`due_at` 后是否允许迟到、报价行数量与价格。
  - `revision_no = COALESCE(MAX(revision_no),0)+1`（同谈判同供应商）。
  - 写头 + 行；返回 `{response_id, response_no, revision_no}`。
- `withdraw_response(ds, response_id, *, user_id=None) -> dict`：仅 `submitted/shortlisted`；置 `withdrawn`。
- `effective_responses(ds, negotiation_id)`、`effective_response_for_supplier(ds, negotiation_id, supplier_party_id)`。

### 6.3 `meta/services/supplier_compare_service.py`
- `build_comparison(ds, negotiation_id, *, user_id=None, now=None) -> dict`
  - 密封可见性：`visibility_mode=='sealed'` 且 `now < due_at` 且状态未授标 → 抛 403 `SEALED_BEFORE_DUE`（买方同样不可见）。`blind` 同 sealed 前置，截止后隐藏供应商名（P0 返回 `supplier_name='***'`）。
  - 只取有效响应（N-24）。
  - 输出结构：
    `{negotiation:{id,negotiation_no,title,status,due_at,visibility_mode,award_outcome,currency}, responses:[{id,supplier_party_id,supplier_name,status,revision_no}], lines:[{negotiation_line_id,line_no,description,qty,uom, offers:[{response_id,response_line_id,supplier_party_id,supplier_name,unit_price,currency,moq,lead_time_days,valid_to,award_status,awarded_qty,price_break}]}], summary:{line_count,response_count,awarded_qty_total}}`

### 6.4 `meta/services/supplier_award_service.py`
- `award(ds, negotiation_id, awards, *, user_id=None, award_outcome=None, reason='', approval_task_id=None, now=None) -> dict`
  - 前置：谈判 `evaluating`；`awards` 非空；`award_outcome` ∈ `po/price_only` 且与头一致（未传取头值）。
  - 逐行校验：响应行属于本谈判、响应未撤回、`awarded_qty>0`；`allow_over_award=0` 时同一谈判行累计授标 ≤ `line.qty`。
  - 写响应行 `award_status='awarded'`、`awarded_qty`、`award_reason`；响应头按完成度置 `awarded/partially_awarded/lost`；谈判置 `awarded` + `awarded_at`。
  - 逐行写 `audit_logs`（`object_type='supplier_response_line'`，`action='award'`，`extra_data={awarded_qty, reason, approval_task_id, negotiation_id}`）。
  - 调 `project_price_facts(...)`；`award_outcome=='po'` 时调 `create_po_drafts(...)`。
- `project_price_facts(ds, negotiation, awarded_rows, *, user_id) -> int|null`
  - 幂等定位 `rate_tables`：`source_negotiation_id + supplier_party_id`；无则建（`type='quotation'`、`scope_bo='purchase_order'`、`status='approved'`、`currency`）。
  - 删除该表下 `source_response_line_id IN (...)` 的旧 `rate_records` 后重插：`code='SN-{neg_no}-{line_no}'`、`keys=json({'item_id':...})`（无 item 用 `{'description':...}`）、`rate=unit_price`、`rate_qty=1`、`currency`、`qty_from/qty_to`（取 `price_break` 阶梯，无则空）、`source_response_line_id`。
  - `key_schema_id` / `rate_type_id`：查 `key_schemas`、`rate_types(rate_class='price')` 首个 id；缺失时用 0 并写 warning 审计，不阻断。
- `create_po_drafts(ds, negotiation, awarded_rows, *, user_id) -> list[int]`
  - 按 `supplier_party_id` 分组，每组一张 PO：`status='draft'`、`order_date=today`、`supplier_party_id`、`org_id=purchase_org_id`、`purchase_org_id`、`currency_id`、`payment_term_id`、`incoterm_code`；`order_no` 走 `NumberSequenceEngine.allocate`（序列 `PO` 已存在）。
  - 行：`description`、`item_id`、`qty=awarded_qty`、`uom_id`、`unit_price`、`net_amount=qty*unit_price`、`price_source='quotation'`、`source_quotation_line_id=response_line_id`。
  - 返回 PO id 列表；重复授标先按 `source_quotation_line_id` 查重，存在则跳过。

## 7. API 层

新增 `meta/api/supplier_sourcing_api.py`（Flask Blueprint，`url_prefix='/api/v2/supplier-sourcing'`）：

| 方法 | 路径 | 权限 | 服务 |
|---|---|---|---|
| GET | `/negotiations/<int:id>/comparison` | `supplier_negotiation:read` | `build_comparison` |
| POST | `/negotiations/<int:id>/publish` | `supplier_negotiation:publish` | `publish` |
| POST | `/negotiations/<int:id>/close` | `supplier_negotiation:update` | `close` |
| POST | `/negotiations/<int:id>/evaluation/start` | `supplier_negotiation:update` | `start_evaluation` |
| POST | `/negotiations/<int:id>/award` | `supplier_negotiation:award` | `award` |
| POST | `/negotiations/<int:id>/cancel` | `supplier_negotiation:update` | `cancel` |
| POST | `/negotiations/<int:id>/convert-to-rfq` | `supplier_negotiation:create` | `convert_to_rfq` |
| POST | `/negotiations/<int:id>/responses` | `supplier_response:create` | `submit_response` |
| POST | `/responses/<int:id>/withdraw` | `supplier_response:update` | `withdraw_response` |

- 错误统一 `error_response(message, code=e.code, status=e.status_code)`。
- 注册：`meta/server.py` 在 `sourcing_bp` 之后 `from meta.api.supplier_sourcing_api import supplier_sourcing_bp; app.register_blueprint(supplier_sourcing_bp)`；若 `app_builder` 另有登记表，同址补齐（实现时 grep 确认）。

## 8. 前端

### 8.1 `src/components/common/ObjectPage/BidComparison.vue`
- Props：`negotiationId`（必填）、`negotiation`（可选，父传入可省一次请求）。
- 数据：`GET /supplier-sourcing/negotiations/{id}/comparison`。
- 渲染：
  - 顶部状态条（状态/截止/可见性/授标结果）与操作按钮：发布、关闭、开始评估、授标、取消、转 RFQ（按 status + 权限码显示）。
  - 行级矩阵表：每行一个谈判行；列 = 有效响应；单元格显示单价/币种/MOQ/交期/有效期/阶梯价；授标列显示 `awarded_qty`。
  - 底部汇总（响应数/已授标行数/总授标量）。
- 失败：403 sealed → 空态「密封报价截止后可见」；其他错误 `ElMessage.error`。
- Emits：`refresh`、`award`（透传选中行给父/自身打开 AwardDialog）、`updated`。

### 8.2 `src/components/common/ObjectPage/AwardDialog.vue`
- Props：`visible`、`negotiationId`、`comparison`、`mode`（`partial` 默认）。
- 表单：每个谈判行可勾选一个或多个响应行，填写 `awarded_qty`（默认剩余量）、`award_reason`；`allow_over_award=0` 时前端限制总量。
- 提交：`POST /negotiations/{id}/award`，body `{awards:[{response_line_id,awarded_qty,award_reason}], award_outcome?, reason?}`。
- 成功：`ElMessage.success`，emit `success` 并关闭；失败展示后端 message。

### 8.3 详情页接入 `src/views/ObjectDetailPage.vue`
- 在 `DetailPage` 内新增（仅 `objectType === 'supplier_negotiation'`）：
  - `<template #section-bid_comparison><BidComparison :negotiation-id="Number(id)" @refresh="handleRefresh" /></template>`
- 不新建独立路由页面；`/detail/supplier_negotiation/<id>` 即可用。

### 8.4 列表
- 仅 YAML 配置（queues/markers/stage/activity），不改 MetaListPage 代码。

## 9. 取价引擎改造

`meta/services/purchase_pricing_service.py::_scoped_tables`：
- SELECT 增加 `supplier_party_id`。
- 过滤：当 `order.get('supplier_party_id')` 非空时，仅保留 `supplier_party_id` 为空或等于订单供应商的表；订单无供应商时不过滤。
- 不改变既有优先级与 `status='approved'` 口径。
- 新增单测：同 code 两张表（一张无供应商、一张其他供应商）→ 只命中无供应商表；供应商匹配表可命中。

## 10. `stage_indicator` 小改

`meta/services/stage_indicator_service.py`：
- `describe_stages` 优先读 `cfg['stages']`（内联列表），存在则直接 `_parse_stages`，不再要求 `stages_source`。
- 保持现有 `stages_source` 行为不变；新增单测覆盖内联分支。

## 11. 测试与验证

新增：
- `meta/tests/test_supplier_sourcing.py`：迁移表/列/索引；publish 校验；close/cancel；convert_to_rfq；响应修订与 N-24。
- `meta/tests/test_supplier_compare_api.py`：sealed 403、open 矩阵、有效响应过滤、API 字段契约。
- `meta/tests/test_supplier_award.py`：拆分授标；超量拒绝；rate_tables/rate_records 写入与幂等；PO 草稿 + `source_quotation_line_id`；`price_only` 不建 PO；audit `extra_data`。

回归：
- `meta/tests/test_purchase_pricing_service.py`（新供应商过滤 + 原有用例）。
- `meta/tests/test_stage_indicator.py`（若不存在则在 `test_supplier_sourcing.py` 内覆盖内联分支）。

执行顺序（每步必须看到通过输出）：
1. `python d:\filework\test.py --single meta/tests/test_supplier_sourcing.py`
2. `python d:\filework\test.py --single meta/tests/test_supplier_compare_api.py`
3. `python d:\filework\test.py --single meta/tests/test_supplier_award.py`
4. `python d:\filework\test.py --single meta/tests/test_purchase_pricing_service.py`
5. `npm run build`（前端）
6. 迁移幂等：连续执行两次迁移，第二次全部 `[SKIP]`。

## 12. 非目标（P0 不做）

供应商门户、反向拍卖、两阶段信封、资质域、Award 优化器、BPA 对象、多轮 BAFO、合同产出（`award_outcome='contract'`）、CSV 导入 UI（先保留接口能力，不做页面）。

## 13. 风险与回滚

| 风险 | 处置 |
|---|---|
| `rate_tables` 重建丢索引/视图 | 迁移内保存并重建 index/view SQL；回滚保留数据 |
| `rate_records.key_schema_id/rate_type_id` 无种子 | 取首个可用 id，缺失用 0 + warning，不阻断 |
| 审批策略无条件是否触发 | 测试断言；不触发则补 `is_not_empty` 条件 |
| 前端矩阵列过多 | 横向滚动 + 固定首列 |
| 回滚 | `rollback` 删 5 表与新增列/索引；`rate_tables` 重建回原枚举；不动既有业务数据 |

## 14. 审批门

本规格需要用户明确批准后才开始编码。批准词示例：「批准，按 spec.md 执行」。
未获批准前不创建迁移、YAML、服务、API、前端组件或测试文件。
