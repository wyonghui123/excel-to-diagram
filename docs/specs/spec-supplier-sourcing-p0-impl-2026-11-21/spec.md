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
- Emits：`updated`（授标/状态变更后通知父级刷新详情）。

### 8.2 `src/components/common/ObjectPage/AwardDialog.vue`
- Props：`visible`、`negotiationId`、`comparison`、`mode`（`partial` 默认）。
- 表单：每个谈判行可勾选一个或多个响应行，填写 `awarded_qty`（默认剩余量）、`award_reason`；`allow_over_award=0` 时前端限制总量。
- 提交：`POST /negotiations/{id}/award`，body `{awards:[{response_line_id,awarded_qty,award_reason}], award_outcome?, reason?}`。
- 成功：`ElMessage.success`，emit `success` + `update:visible(false)` 关闭；失败展示后端 message。

### 8.3 详情页接入 `src/views/ObjectDetailPage.vue`
- 在 `DetailPage` 内新增（仅 `objectType === 'supplier_negotiation'`）：
  - `<template #section-bid_comparison="{ data }"><BidComparison :negotiation-id="Number(id)" :negotiation="data" @updated="handleRefresh" /></template>`
- 不新建独立路由页面；`/detail/supplier_negotiation/<id>` 即可用。

### 8.4 列表
- 仅 YAML 配置（`filterFields` + `columns` + `defaultSort`），不改 MetaListPage 代码。
- 平台列表不支持 `queues`/`markers`（无对应消费逻辑），P0 用受支持的筛选器替代；真正的「我的队列 / 超期标记」需平台新增队列或指标能力。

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

## 12. 头部产品调研与界面形态取舍（2026-11-21 补充）

### 12.1 调研结论

头部采购套件均把比价与授标做成**独立专用工作台/页签**，而非终端用户可声明的通用表格：

| 产品 | 比价形态 | 拆分授标 |
|---|---|---|
| SAP Ariba | Bid Analysis 为独立页签（表格+图形、事件级/行项目级视图），由管理员开关 `Application.ACM.EnableBidAnalysisTab` 控制 | 按数量或百分比拆给多供应商；在 Bid Analysis 点 Award 自动生成 scenario |
| Oracle Fusion | Award Workbench / Award Response / Award Line 专用流程页，Award Line 横向并排该行全部响应 | 逐行录入 Award Quantity 拆分，可拆给同供应商不同备选行 |
| Coupa | 基础 Sourcing 逐行比价；CSO 为独立优化工作台，比较场景而非逐行 | split allocation：单行按数量/百分比拆多供应商 |
| JAGGAER / Ivalua / GEP | “3-bid comparison view”、Sourcing Decision Center、“side by side” | line-level split allocation、场景建模 |

关键事实：
- 唯一被产品化的通用 pivot 在**报表层**（Ariba Analytical Report 的 Pivot Layout），不在授标 UI。
- 通用化发生在**数据模型与求解器层**（award scenario / optimization），不在页面层。
- 未发现厂商把比价矩阵抽象为元数据或低代码原语。

来源：
- SAP Ariba Bid Analysis：https://support.ariba.com/item/view/197962_en
- SAP Ariba 拆分授标：https://support.ariba.com/item/view/199908_en
- Oracle Award Line 拆分授标：http://docs.oracle.com/en/cloud/saas/procurement/25c/oaprc/example-of-awarding-a-negotiation-by-splitting-negotiation-lines.html
- Coupa split allocation：https://docs.coupa.com/en/coupa-glossary/overview/s
- Coupa CSO：https://www.coupa.com/products/source-to-contract/advanced-sourcing-optimization/

### 12.2 对本实现的取舍

- **保留专用组件**：`bid_comparison` 页签 ≈ Ariba Bid Analysis；`AwardDialog` 的行级 `awarded_qty` 拆分 ≈ Oracle Award Line；授标写回价目表/PO ≈ award 产出。页签本身仍由 YAML 声明，组件是声明式扩展点内的叶子实现。
- **不新增声明式矩阵原语**：现有原语无法表达「行对象 × 列维度 × 单元格派生 + 跨行写入约束」；为单一场景引入 pivot/allocation DSL 会形成只有本平台使用的抽象。
- **抽象触发条件**：当「矩阵 + 拆量」在 ≥2 个其他对象上重复（报价对比、合同价格对比、调拨分配）时，再新增 `type: matrix` / `type: allocation` 两个通用页签原语，并将现有组件降级为配置。
- **P1 优先补 Award Scenario**（多套授标方案并存、对比、择优），对齐 Ariba Scenario Maker / Coupa CSO；这属于业务能力，不是 UI 抽象问题。

## 13. 非目标（P0 不做）

供应商门户、反向拍卖、两阶段信封、资质域、Award 优化器、BPA 对象、多轮 BAFO、合同产出（`award_outcome='contract'`）、CSV 导入 UI（先保留接口能力，不做页面）。

其中「合同产出」与「导入」的 P1 实现细化见 §16。

## 14. 风险与回滚

| 风险 | 处置 |
|---|---|
| `rate_tables` 重建丢索引/视图 | 迁移内保存并重建 index/view SQL；回滚保留数据 |
| `rate_records.key_schema_id/rate_type_id` 无种子 | 取首个可用 id，缺失用 0 + warning，不阻断 |
| 审批策略无条件是否触发 | 测试断言；不触发则补 `is_not_empty` 条件 |
| 前端矩阵列过多 | 横向滚动 + 固定首列 |
| 回滚 | `rollback` 删 5 表与新增列/索引；`rate_tables` 重建回原枚举；不动既有业务数据 |

## 15. 审批门

本规格已于 2026-11-21 获用户批准，并完成 P0 实施（提交 `cce8caac`、`280e3998`）。本节保留为流程记录：后续范围变更需重新评审后再执行。

## 16. P1 细化：合同产出与导入（2026-11-21 补充）

### 16.1 授标产出采购合同（`award_outcome='contract'`）

**可复用现状**

| 能力 | 事实 |
|---|---|
| 合同头 | `purchase_contract` / `purchase_contracts`，状态 `draft/active/closed/terminated` |
| 合同行 | `purchase_contract_line` / `purchase_contract_lines`，`contract_id` + `line_no` |
| 单据类型 | 头类型 `PC`，行类型 `PCL_STD`（物料）/ `PCL_SVC`（服务），`scope_bo='purchase_contract'` |
| 编号 | 序列 `PC`，pattern `PC-{DATE:yyyymm}-{SEQ:5}`，`date_field=contract_date` |
| 审批 | 已注册 `purchase_contract` 审批（submit → purchase_manager），并有 approve/reject BO action |

**边界决策**
- 一份合同只对应一个供应商；多供应商授标拆多份合同。
- 合同停在 `draft`，`approval_status='not_required'`，**不自动提交审批**，避免授标审批 + 合同审批双重审批。
- 不新建业务表，只加来源列与扩展枚举。
- `po` / `contract` / `price_only` 三选一，不同时产出 PO 与合同。

**迁移 v326**
1. 重建 `supplier_negotiations`（SQLite 无法修改 CHECK）：新表复制数据，`award_outcome` CHECK 扩展为 `('po','price_only','contract')`，重建全部 `idx_sn_*` 索引。
2. `ALTER TABLE purchase_contracts ADD COLUMN source_negotiation_id INTEGER`。
3. `ALTER TABLE purchase_contract_lines ADD COLUMN source_response_line_id INTEGER`。
4. 索引：`idx_pc_source_neg(source_negotiation_id)`；`UNIQUE uidx_pcl_source_resp(source_response_line_id)`（SQLite 允许多个 NULL，用于幂等）。

**服务改造**
- `AWARD_OUTCOMES` 增加 `contract`。
- 新增 `create_contract_drafts(ds, negotiation, response_rows, *, user_id) -> List[int]`：按 `supplier_party_id` 分组，逐供应商取号并插入头/行。
- 头字段映射：

| 合同列 | 来源 |
|---|---|
| `contract_no` | `NumberSequenceEngine.allocate(sequence PC, {}, {'contract_date': 授标日})` |
| `contract_title` | `negotiation.title` + 供应商名 |
| `supplier_party_id` | `response.supplier_party_id` |
| `purchase_org_id` / `org_id` | `negotiation.purchase_org_id`（`org_id` 回退同值） |
| `document_type_id` | `type_definitions` 中 `PC` |
| `contract_date` | 授标日 |
| `effective_from` / `effective_to` | `response.valid_from/to`；缺失则授标日 / 授标日 + 365 天 |
| `currency_id` | `response.currency_id` → `negotiation.currency_id` |
| `payment_term_id` / `incoterm_code` | 响应优先，回退谈判头 |
| `net_amount` / `tax_amount` / `gross_amount` | 行汇总 |
| `status` / `approval_status` / `over_release_mode` | `draft` / `not_required` / `warn` |
| `source_negotiation_id` | `negotiation.id` |

- 行字段映射：`line_no` 顺序编号；`line_type_id` 按谈判行 `line_type` 取 `PCL_STD` / `PCL_SVC`；`item_id`、`description`、`uom_id` 取谈判行（`uom_id` 优先响应行）；`contract_qty=awarded_qty`、`unit_price`、`contract_amount=qty×price`、`tax_code_id`、`line_from/to` 取响应行；`price_source='quotation'`；`source_response_line_id` 写入来源。
- 幂等：同一 `response_line` 已生成合同行时抛 `CONTRACT_ALREADY_CREATED`；同一 `(source_negotiation_id, supplier_party_id)` 已存在合同时跳过并返回已有 id。
- `award()` 按 outcome 分派：`contract` 先写价格事实，再建合同；`price_only`、`po` 行为不变。

**接口与前端**
- 接口不变：`POST /api/v1/supplier-negotiations/<id>/award`，`outcome='contract'`。
- 返回增加 `contracts: [{contract_id, contract_no, supplier_party_id}]`。
- `AwardDialog` 增加「生成采购合同」选项；成功提示展示合同号。

**测试（新增 `meta/tests/test_supplier_award_contract.py`）**
1. 两供应商授标 → 两份 `draft` 合同，行数量/单价/金额与来源列正确。
2. 重复授标幂等，不新增合同或行。
3. 类型 `PC`/`PCL_STD`/`PCL_SVC` 解析正确；缺失时返回 400 与可执行提示。
4. 合同 `approval_status='not_required'`，未产生审批任务。
5. `price_only`、`po` 均不产生合同。

**风险**
- `org_id` 与法人：谈判头只有 `purchase_org_id`，`org_id` 先回退；需要真实法人时在授标请求中补充。
- 有效期缺失：按授标日与 +365 天兜底，合同生效前需人工确认。
- 重复承诺：三选一约束必须在服务层校验，不能只靠前端。

### 16.2 导入：先开 Excel，不做 CSV

**现状事实**
- 通用导入：`POST /api/v1/import`（preview/execute）、`POST /api/v1/import/async`、`GET /api/v1/import-export/config/<object_type>`。
- 上传仅接受 `.xlsx`（`allowed_file` 拒绝其他格式）；前端 `ImportDialog` 也只接受 `.xlsx/.xls`。
- 冲突策略 `upsert | skip | replace`；对象开关为 `import_export.import_enabled`，列表按钮自动出现。
- 同步导入的 `context` 只支持 `version_id` / `product_id`，**无法注入父单据 id**。

**开放范围**

| 对象 | 导入 | 理由 |
|---|---|---|
| `supplier_negotiation_line` | 开放 | 批量维护行，业务价值高 |
| `supplier_negotiation_supplier` | 开放 | 批量邀请供应商 |
| `supplier_negotiation` 头 | 不开放 | `read_only`；应由请购转换或表单创建 |
| `supplier_response` / `supplier_response_line` | 不开放 | 会绕过密封规则、N-24 修订与代录权限 |

**元数据配置示例（行）**

```yaml
import_export:
  import_enabled: true
  export_enabled: true
  cascade_import: false
  conflict_strategy: upsert
  conflict_key: negotiation_id, line_no
```

字段级（`semantics` 内）：

```yaml
    semantics:
      parent_key: true
      import_order: 1
```

供应商对象用 `conflict_key: negotiation_id, supplier_party_id`。

**必需的内核改动（只改 YAML 不够）**
1. `import_cascade` / `_import_sheet` 支持 `context['parent_fields']`，逐行合并父键（如 `negotiation_id`），避免依赖业务键猜父单据。
2. 对象级导入守卫：目标谈判必须 `status='draft'`，否则整批拒绝（`NEGOTIATION_NOT_DRAFT`）。
3. 权限沿用 `supplier_negotiation:update`；`read_only` 头对象不开放导入端点。
4. 字段白名单：只允许 `line_no/item_code/qty/uom_code/need_date` 与 `supplier_code`；`status`、`award_status`、`awarded_qty` 禁止导入。
5. 关联解析：`item_code/uom_code/supplier_code` 在导入前置解析为 id，失败返回行级错误并整体回滚。

**后端入口（受限包装，不复用通用 context）**
- `POST /api/v1/supplier-negotiations/<id>/lines/import`
- `POST /api/v1/supplier-negotiations/<id>/suppliers/import`
- 参数：`file`、`mode=preview|execute`、`conflict_strategy`；由路由注入 `parent_fields={'negotiation_id': id}`。

**前端**
- 行/供应商页签工具栏增加「导入/模板下载」，由 `import_enabled` 驱动；预览结果展示行级错误。
- 本阶段不做 CSV 上传入口。

**测试（新增 `meta/tests/test_supplier_sourcing_import.py`）**
1. `draft` 谈判导入 2 行成功；`line_no` 冲突按 `upsert` 更新。
2. `published` 谈判导入被拒，返回 `NEGOTIATION_NOT_DRAFT`。
3. `item_code` 不存在 → 行级错误且整批回滚。
4. 响应对象配置返回 `import_enabled=false`，直接调用被拒。
5. 导入不会写入 `award_status` / `awarded_qty`。

### 16.3 CSV 延后理由与触发条件

- 当前通用内核与前端弹窗均为 Excel 专用，支持 CSV 需改全局上传白名单、解析分支与通用弹窗，影响所有对象并需全量回归。
- 现阶段 Excel 模板已覆盖内部批量维护需求。
- 触发条件：外部供应商/客户明确要求 CSV，或 ≥2 个对象需要 CSV。届时的最小改动是在 `allowed_file` 与 `_import_sheet` 增加 CSV 分支（`utf-8-sig`、逗号分隔、首行表头），复用现有预览与冲突策略。

## 17. 端到端流程打通（P1，2026-11-21 补充）

### 17.1 目标链路

```
请购(approved) ──转换──▶ 寻源单(draft) ──发布──▶ 报价 ──授标──▶ {价格事实 | 合同 | PO}
                                                    │
                                          合同(active) ◀── 请购转 PO 自动匹配
```

- 授标是**决策**，产出可配置：`po` / `contract` / `price_only`。
- 合同不直接替代 PO：合同生效后，后续需求走「请购转 PO」，由现有合同匹配逻辑消费。
- 已寻源/已转数量**从单据流边派生**，不新增冗余列；请购行覆盖率达标后关闭。
- 合同必须 `active` 才能被 PO 匹配（现有逻辑见 [requisition_contract_sourcing.py](file:///d:/filework/excel-to-diagram/meta/services/requisition_contract_sourcing.py#L153)）。

### 17.2 头部产品对标

| 主题 | 行业做法（事实） | 对本次取舍的影响 |
|---|---|---|
| 请购转寻源 | Ariba：请购可发起寻源，状态变 Sourcing Request Sent，寻源后回写价格；Oracle：寻源行挂 backing requisition，授标按行分摊，未分摊行退回；Coupa：无合同请购可自动路由寻源 | 必须做显式转换 + 行级回写，不能只留 `requisition_id` 字段 |
| 授标产出 | Oracle：可建 PO、采购协议或不建 PO，合同与 PO 分离、PO 引用有效合同；Ariba：授标可生成合同；Coupa：PO 行可挂 contract | 合同与 PO 应可共存，三选一只是“本次授标直接产出”的边界 |
| 报价有效期 | Oracle：有 Response Valid Until，但过期仍允许授标（提示而非硬拦，KB 2406279）；Ariba/Coupa 主要用事件截止时间 | 默认硬拦（可配开关），比行业更严但更安全 |
| 多币种 | Oracle：谈判币 + 响应币，按 Conversion Rate Type 折算，比价同时显示两种金额；Ariba：汇率集导入、投标币种汇率；Coupa：`reporting-price-amount` 统一口径 | 比价必须折算到谈判币并留痕 |
| 计量单位 | Oracle：数量 UOM 与定价 UOM 分离，无换算关系不能下单；Ariba：订单单位/定价单位可配置换算 | 有换算表则换算，无换算则拒绝 |
| 税 | Oracle：按税收国家/财税分类分组建 PO；Ariba：税码映射到请购/发票行；Coupa：PO 行带 `order_line_tax_detail` | 税码必须下传到合同/PO 行 |
| 撤销/重授标 | Oracle：Reopen Award，须先取消下游单据，请购行释放后可重授；Ariba/Coupa 无“一键 un-award” | 做 Reopen Award，不做自动回滚 |
| 追溯 | Oracle：Document History 串联审批/PO/变更；Ariba：Related Documents；Coupa：PO 行带 `requisition_line_id` | 用单据流边提供同一视图 |

来源：
- Ariba 请购寻源：https://support.ariba.com/item/view/200195
- Oracle 授标分摊：https://docs.oracle.com/en/cloud/saas/procurement/25b/oaprc/how-you-award-negotiations.html
- Oracle PO 与合同差异：https://docs.oracle.com/en/cloud/saas/procurement/26c/oaprc/what-s-the-difference-between-a-purchase-order-and-a-purchase-agreement.html
- Oracle 过期授标 KB：https://support.oracle.com/knowledge/Oracle%20Fusion%20Applications/2406279_1.html
- Oracle 比价与折算：https://docs.oracle.com/en/cloud/saas/procurement/25b/oaprc/how-you-analyze-and-award-an-auction-or-rfq-by-spreadsheet.html
- Oracle UOM：https://docs.oracle.com/en/cloud/saas/procurement/26b/oaprc/source-documents-and-requisitions.html
- Oracle Reopen Award：https://docs.oracle.com/en/cloud/saas/procurement/25b/oaprc/how-you-reopen-award-decision-after-negotiation-is-completed.html

**结论**：行业通行的是「请购行与寻源行建立 backing 关系并回写 + 授标产出合同/PO + 折基准币 + 单据追溯」；少见的是「强制一对一」「一键撤销授标并自动回滚下游」。本规格采纳通行做法，撤销采用 Reopen Award。

### 17.3 S0 阻断项改造

#### 17.3.1 恢复通用写面 + 拦截器（不建第二套写 API）

现状：头对象 `generic_api_mode: read_only`（写操作 404），API 无 create，BO action 也无创建。

决策：回归平台单一写面，不新增手写 create/update 路由。

- `supplier_negotiation.yaml` 改为 `generic_api_mode: full`，但必须先注册守卫拦截器再切换。
- 新增 `meta/core/interceptors/supplier_negotiation_guard_interceptor.py`（仿 `purchase_contract_guard_interceptor.py`）：
  - 仅 `draft` 允许头/行/供应商写；
  - 头字段白名单：禁 `status`、`award_outcome`、`awarded_*`、`approval_status`；
  - 行/供应商写入校验父单为 draft 且属于当前组织；
  - 发布后任何写返回 409 `NEGOTIATION_NOT_DRAFT`。
- 组合创建（头 + 行 + 供应商一次提交）注册 BO action `supplier_negotiation.create`，handler 委托 `create_negotiation`；复用 `registry.register(name, handler, governance='audit', object_type=..., permission_required=..., input_schema=..., idempotent=True)`。
- 编号统一 `DocumentNumberService.allocate_for('supplier_negotiation', payload)`，不再在服务内直接调序列引擎。
- 权限沿用已种子的 `supplier_negotiation:create/update`。
- 前端：列表「新建」走通用表单；详情基本信息在 draft 可编辑。
- 测试：draft 可改、published 写返回 409、白名单外字段被拒、组合创建原子性（任一行失败全回滚）。

#### 17.3.2 请购转寻源（BO action）

- 注册 `supplier_negotiation.create_from_requisition`：`object_type=supplier_negotiation`，`permission_required=supplier_negotiation:create`，`idempotent=False`。
- 入参：`requisition_id`、`line_ids[]`（空=全部可寻源行）、`negotiation_type`、`supplier_ids[]`、`due_at`、`visibility_mode`。
- 校验：请购 `status='approved'`；行未关闭且数量 > 0；按 `(purchase_org_id, currency_id)` 分组成单。
- 写入：复制为谈判行并回填 `requisition_line_id`（不可变来源快照）；**不再写头级 `requisition_id`**；同事务写 `REQ_TO_SOURCING` 边。
- 返回：`{negotiation_ids: [...]}`。
- REST 仅作薄适配：`POST /api/v2/requisitions/<id>/to-sourcing` 转调该 action。
- 测试：approved 可转、draft/rejected 拒绝、重复转换允许（部分寻源）、数量为 0 拒绝。

#### 17.3.3 单据流边（数量的唯一事实）

v327 种子 `doc_flow_rule`（字段与 v254 一致）：

| rule_id | source_bo | target_bo | source_qty_field | target_qty_field | pool |
|---|---|---|---|---|---|
| `REQ_TO_SOURCING` | `requisition_line` | `supplier_negotiation_line` | `qty` | `qty` | `sourcing` |
| `SOURCING_TO_PO` | `supplier_negotiation_line` | `purchase_order_line` | `awarded_qty` | `qty` | `po` |
| `SOURCING_TO_CONTRACT` | `supplier_negotiation_line` | `purchase_contract_line` | `awarded_qty` | `contract_qty` | `contract` |

- 写边统一走 `DocFlowService.derive`，不手写 `INSERT INTO doc_flow_edges`。
- 已寻源/已授标数量只从 `v_doc_flow_consumed_qty` / `v_doc_flow_consumed_amount` 读取，**不新增 `sourced_qty` 等冗余列**。
- 请购行关闭是投影：`covered >= qty` 且无 open 边时置终态，由边写入事件触发一次。
- `GET /doc-flow/trace` 展示「请购→寻源→授标→合同/PO」。
- 测试：转换后 trace 可见；部分授标覆盖率正确；全覆盖后请购行关闭；重复授标不重复计边。

#### 17.3.4 合同可消费

- 授标产出合同为 `draft`，返回 `activation_required: true` 与合同号。
- 复用合同既有审批（`purchase_contract.approve/reject` BO action）完成 `draft → active`；**生效后**才允许 PO 匹配。
- 未生效合同在授标结果与详情页标记「待生效，下游不可引用」。
- 合同产出不直接建 PO；后续需求走请购转 PO，由 `requisition_contract_sourcing` 匹配 active 合同。
- 测试：draft 合同不匹配、active 合同匹配并带出合同价、超量按 `over_release_mode` 处理。

### 17.4 S1 数据正确性

| 项 | 改造 |
|---|---|
| 多币种 | 比价折算到谈判币，输出 `price_original` + `price_base` + `fx_rate`；汇率缺失时拒绝；授标价格事实统一以谈判币写入 |
| 最优价 | 由后端 `build_comparison` 返回 `is_best` / `best_price_base` / `best_supplier_id`；删除前端 `lowestOffer()` 计算，前端只渲染 |
| 授标状态 | 只写 `supplier_response_lines.award_status/awarded_qty`；`supplier_responses.status` 与 `supplier_negotiations.status` 改为 SQL 投影，不再二次 UPDATE |
| 报价有效期 | `effective_responses` 增加 `valid_to` 未过期过滤，并排除 `expired`；授标默认拒绝过期（控制参数 `supplier_sourcing.allow_expired_award=false`） |
| 计量单位 | 响应 UOM 与谈判行不一致时，用 `item_uom_conversions` 换算；无换算关系返回 `UOM_CONVERSION_MISSING`；授标量统一按谈判 UOM 记录 |
| 税 | 授标建 PO/合同时写入 `tax_code_id`、`tax_rate_percent`，并按行重算 `net/tax/gross` |
| 价格有效期 | `rate_records` 写入 `valid_from/valid_to`（来自响应行），取价引擎已支持过期过滤 |
| 无物料行 | 无 `item_id` 的报价不写价格事实（只写审计告警），避免 `description` 键命中任意物料 |

### 17.5 S2 异常闭环

- **合同与 PO 共存**：明确写入规格——授标只产出其一，后续 PO 由请购转单产生并匹配合同。

#### 17.5.1 无中标（close / cancel）

实现文件：`meta/services/supplier_negotiation_service.py`、`meta/api/supplier_sourcing_api.py`。

- `close(ds, negotiation_id, *, user_id=None, now=None, conclusion='', reason='')`
  - 保持前置 `published → closed`；
  - **无中标判定**：`conclusion` 或 `reason` 非空即视为“无中标终态”；两者都为空时仍是普通阶段流转（`published → closed → evaluating`），不动行与边；
  - 无中标时，事务内把本谈判**未授标行**（`line_awarded_qty` 中不存在的行）置 `status='cancelled'`；
  - 逐行调用 `reverse_edges_by_target(ds, 'REQ_TO_SOURCING', 'supplier_negotiation_line', line_id, ref_id=ref_id, derived_by='supplier_negotiation_service')` 释放未消费的请购→寻源边；`ref_id='close:{negotiation_id}:{stamp}'`；
  - 审计 `action='close'`，`extra_data` 增 `conclusion`、`reason`、`released_edges`。
- `cancel(..., conclusion='', reason='')`
  - 头 + 行仍全部置 `cancelled`（沿用现状）；
  - 同样逐行 `reverse_edges_by_target` 释放 `REQ_TO_SOURCING`；`ref_id='cancel:{negotiation_id}:{stamp}'`；
  - 审计 `extra_data` 增 `conclusion`。
- API：`close` / `cancel` 请求体新增可选 `conclusion`（≤200 字符）与 `reason`，原样透传服务层；缺失按空串。

验收：关闭/取消后行状态为 `cancelled`，审计含结论与原因；边补偿失败只告警不阻断（沿用 `doc_flow_attach` 降级口径）。

#### 17.5.2 Reopen Award

实现文件：`meta/services/supplier_award_service.py`、`meta/api/supplier_sourcing_api.py`。

新增 `reopen_award(ds, negotiation_id, *, user_id=None, reason='', now=None) -> dict`：

1. 前置：`_load` 取谈判，`status == 'awarded'`，否则 409 `NEGOTIATION_NOT_AWARDED`。
2. 收集本谈判响应行：`supplier_response_lines l JOIN supplier_responses r ON r.id=l.response_id WHERE r.negotiation_id=?`。
3. 下游校验（全部只读；表缺失时按“无数据”降级，不阻断）：
   - PO：`purchase_order_lines.source_quotation_line_id IN (...)` join `purchase_orders`；状态 ∉ `draft/cancelled` → 409 `REOPEN_DOWNSTREAM_PO_ACTIVE`（extra 带 po_ids）。
   - 收货：`purchase_order_schedules.line_id IN (po_line_ids)` 且 `COALESCE(received_qty,0) > 0`，或 `receipt_lines rl JOIN purchase_order_schedules s ON s.id=rl.schedule_id` 且 `qty_received > 0` → 409 `REOPEN_RECEIPT_EXISTS`。
   - 发票：`vendor_invoice_lines.order_line_id IN (po_line_ids) JOIN vendor_invoices vi ON vi.id=invoice_id` 且 `vi.status NOT IN ('cancelled','reversed')` → 409 `REOPEN_INVOICE_EXISTS`。
   - 合同：`purchase_contracts.source_negotiation_id=?`；状态 ∉ `draft/cancelled` → 409 `REOPEN_CONTRACT_ACTIVE`。
4. 事务内按序执行：
   - 将本谈判**仍为 draft 的 PO** 置 `status='cancelled'`（已 cancelled 的不动），并对这些 PO 的寻源行调用 `reverse_edges_by_target(..., 'SOURCING_TO_PO', 'purchase_order_line', line_id, ref_id='reopen:{negotiation_id}:{stamp}:{line_id}')`；
   - 将本谈判产出且**仍为 draft 的合同**置 `status='cancelled'`，同样补偿 `SOURCING_TO_CONTRACT` 边；
   - 重置响应行：`award_status='none', awarded_qty=0, award_reason=NULL, awarded_at=NULL`；
   - 重置响应头：本谈判内 `status IN ('awarded','partially_awarded','lost')` → `status='submitted', awarded_at=NULL`；
   - 删除本寻源价格事实：先 `DELETE FROM rate_records WHERE source_response_line_id IN (...)`，再 `DELETE FROM rate_tables WHERE source_negotiation_id=?`；
   - 谈判回 `status='evaluating', awarded_at=NULL`；
   - 审计 `supplier_negotiation` / `action='reopen_award'`，extra 含 `reason`、`reset_line_count`、`cancelled_po_ids`、`cancelled_contract_ids`、`deleted_rate_table_count`。
5. 返回 `{negotiation_id, status:'evaluating', reset_line_count, cancelled_po_ids, cancelled_contract_ids, deleted_rate_table_count}`。

配套改造（保证重授标可重新建单）：
- `_suppliers_needing_po` 与 `create_po_drafts` 的“已存在”判定改为 join `purchase_orders` 且 `po.status <> 'cancelled'`；
- `_suppliers_needing_contract` 增加 `purchase_contracts.status <> 'cancelled'` 过滤。

API：`POST /api/v2/supplier-sourcing/negotiations/<id>/award/reopen`（沿用现有蓝图前缀；原文 `/api/v2/supplier-negotiations/...` 按实现口径修正），权限 `supplier_negotiation:award`，请求体可选 `reason`。

验收：reopen 成功后谈判为 `evaluating`、响应行/头复位、价格事实清空、draft PO/合同转 `cancelled`；存在有效 PO/收货/发票时 409 且无任何写入。

#### 17.5.3 并发授标

实现文件：`meta/services/supplier_award_service.py`。

- 前置状态放宽为 `status IN ('closed','evaluating')`（原文 §17.5 口径）；
- 事务内**第一条**执行：

```sql
UPDATE supplier_negotiations
   SET status = 'awarded', awarded_at = ?, updated_at = ?
 WHERE id = ? AND status IN ('closed','evaluating')
```

- `cursor.rowcount == 0` → 抛 `SupplierSourcingError('CONCURRENT_AWARD', ..., status_code=409)`，事务回滚；
- 删除原先事务尾部无条件写 `status='awarded'` 的 UPDATE，避免二次状态写。

验收：正常授标仍成功；预检通过但库内状态已被他处改变时返回 409 `CONCURRENT_AWARD`，无任何授标副作用。

#### 17.5.4 测试

新增 `meta/tests/test_supplier_award_reopen.py`（复用 `test_supplier_sourcing.py` 的 `build_db / create_negotiation / response_line_id_of`）：

1. reopen 成功：授标（po）→ reopen → 断言谈判 `evaluating`、响应行 `award_status='none'/awarded_qty=0`、响应头 `submitted`、`rate_tables/rate_records` 清空、draft PO 为 `cancelled`。
2. reopen 被有效 PO 拒绝：把 PO 置 `approved` → `REOPEN_DOWNSTREAM_PO_ACTIVE`。
3. reopen 被收货拒绝：建 `purchase_order_schedules` 并写入 `received_qty>0` → `REOPEN_RECEIPT_EXISTS`。
4. 并发：monkeypatch `supplier_award_service._load` 返回过期的 `status='evaluating'` 快照、库内实为 `cancelled` → `CONCURRENT_AWARD`。
5. 无中标 close：publish → close(conclusion/reason) → 行 `cancelled`，审计含结论/原因。
6. cancel：审计 extra 含 `conclusion`。

执行：`python d:\filework\test.py --single meta/tests/test_supplier_award_reopen.py`，并回归 `test_supplier_award.py` / `test_supplier_sourcing.py`。不新增测试登记（`env_flags.py` 无需改动）。

### 17.6 验收（E2E）

1. 请购审批 → 转寻源（生成谈判 + 追溯边）→ 邀请供应商 → 发布。
2. 两家供应商提交（不同币种、不同 UOM）→ 比价显示折算价与统一 UOM。
3. 拆分授标 → 价格事实、合同（draft）生成；合同提交审批并生效。
4. 请购转 PO → 自动匹配 active 合同、带出合同价、维护释放边。
5. `doc-flow/trace` 能完整展示请购→寻源→授标→合同→PO。
6. 负例：过期报价被拒、超量被拒、UOM 无换算被拒、Reopen 时有已收货 PO 被拒。

### 17.7 P1 任务清单

- [x] P1-1 通用写面恢复 + 守卫拦截器（§17.3.1）
- [x] P1-2 组合创建 BO action + 页面新建（§17.3.1）
- [x] P1-3 请购转寻源 BO action（§17.3.2）——BO action + REST 薄适配均已落地（§19.1）
- [x] P1-4 v327 单据流规则 + 覆盖投影 + 历史回填（§17.3.3、§18.3）
- [x] P1-5 合同生效与消费链路（§17.3.4、§16.1）——授标产出合同草稿已落地；生效/消费沿用采购合同既有链路
- [x] P1-6 有效期/多币种/UOM/税/价格有效期（§17.4）
- [ ] P1-7 单源收敛：授标状态投影 + 最优价后端化（§17.4、§17.8）——最优价已后端化，授标状态投影待做
- [x] P1-8 无中标 / Reopen Award / 并发（§17.5）
- [x] P1-9 E2E 与负例测试（§17.6）
- [x] P1-10 Excel 导入（§16.2）
- [ ] P2-1 `supplier_award` 决策对象（§17.8）

### 17.8 单一事实与元数据对齐（设计决策）

| 事实 | 唯一归属 | 其它表示 | 规则 |
|---|---|---|---|
| 授标决策 | `supplier_response_lines.award_status/awarded_qty` | 响应/谈判状态、合同、PO、价格事实均为投影 | 只允许 award 服务写入；状态用 SQL 派生，不再二次 UPDATE |
| 请购关联 | `doc_flow_edges`（数量与消耗） | 行级 `requisition_line_id`、头级 `requisition_id` | 行级 FK 是不可变来源快照；头级字段废弃；数量只读边 |
| 已寻源数量 | `v_doc_flow_consumed_qty` | 请购行终态 | 不加 `sourced_qty`；关闭是投影，由边写入事件触发一次 |
| 参考价 | `rate_tables/rate_records` | PO/合同行价格 | 参考价可过期、可取价；交易单据价格是不可变快照 |
| 状态机 | YAML `states` + `rules.state_transition` | 服务校验、DB CHECK | 服务从元数据构建允许转移表；CHECK 仅兜底；不再硬编码 |
| 动作与权限 | `bo_action_registrations` + `permissions` | REST 路由、前端按钮 | 动作先注册再暴露；REST 只做薄适配；按钮由动作元数据派生 |
| 审批 | `approval_policies` + `tasks` | `approval_status` 字段 | 只经审批引擎；字段是投影 |
| 最优价 | `build_comparison` 返回的 `is_best/best_price_base` | 前端渲染 | 业务计算只在后端一处 |

**强制约束**

- R1 决策单写：除 award 服务外，任何代码不得写 `award_status/awarded_qty`。
- R2 数量单算：不得新增覆盖数量列；覆盖率统一查视图。
- R3 状态单一来源：服务不得出现硬编码 `from -> to` 列表；从 `meta_obj.states/rules` 读取。
- R4 能力注册：新增动作必须先注册 BO action，再决定是否需要 REST 适配。
- R5 计算后置：前端不做价格比较、折算、覆盖率计算。
- R6 审批唯一：不得用 `approval_status` 代替审批任务。
- R7 快照边界：跨单据复制价格必须显式注明“快照”，并保留来源字段。

**P1 / P2 边界**

- **前置依赖**：寻源服务当前忽略租户作用域（裸 SQL 绕过 `TenantIsolationInterceptor`，写入依赖 `DEFAULT 1`）。修复项已登记在 [TODOS.md 的 P0 条目](file:///d:/filework/excel-to-diagram/docs/TODOS.md#L168)，**完成前不得推进“读时 SQL 派生状态”**。
- P1 用“响应行为唯一事实 + 投影”满足单源要求，不新增表。
- P2 若出现“同一报价行分别授给不同用途/合同”或多方案对比，才建 `supplier_award` / `supplier_award_line`，届时合同、PO、价格事实改为其投影；需单独评审。

## 18. 实现方案

### 18.1 实施顺序

| 阶段 | 内容 | 依赖 | 产出 |
|---|---|---|---|
| Phase 0 | 元数据对齐：守卫拦截器、`generic_api_mode: full`、动作注册、统一取号、状态图加载 | 无 | 写面回归平台，行为不变 |
| Phase 1 | 创建与转换：`create`、`create_from_requisition`、v327 规则与回填 | Phase 0 | 链路有起点、追溯可见 |
| Phase 2 | 单源收敛：去掉二次状态写、状态投影、最优价后端化 | Phase 1 | 同一事实一处写入 |
| Phase 3 | 正确性：有效期、汇率、UOM、税、价格有效期、无物料行 | Phase 2 | 比价/授标金额可信 |
| Phase 4 | 合同产出与生效：v326、合同建单、激活、消费 | Phase 3 | `contract` outcome 可用 |
| Phase 5 | 异常闭环：无中标、Reopen Award、并发 409 | Phase 4 | 可纠错 |
| Phase 6 | 导入与 E2E 验收 | Phase 5 | 全链路可演示 |

原则：每个 Phase 单独可发布；Phase 0 不改业务行为，只换实现路径，便于回滚。

### 18.2 文件级改动

新增：

| 文件 | 作用 |
|---|---|
| `meta/core/interceptors/supplier_negotiation_guard_interceptor.py` | draft-only、字段白名单、父单/组织校验 |
| `meta/migrations/v326__supplier_award_contract.py` | `award_outcome` CHECK 重建、合同来源列、索引 |
| `meta/migrations/v327__supplier_sourcing_flow.py` | 三条 `doc_flow_rule`、控制参数、历史边回填 |
| `meta/tests/test_supplier_negotiation_create.py` | 创建/编辑/守卫 |
| `meta/tests/test_supplier_requisition_sourcing.py` | 转换、分组、追溯边 |
| `meta/tests/test_supplier_single_source.py` | 状态投影、最优价、数量视图 |
| `meta/tests/test_supplier_award_contract.py` | 合同产出与生效（§16.1） |

修改：

| 文件 | 改动 |
|---|---|
| `meta/schemas/supplier_negotiation.yaml` | `full`、字段白名单提示、`award_outcome` 加 `contract` |
| `meta/services/bo_action_registrations.py` | 注册 create / create_from_requisition / reopen 等动作 |
| `meta/services/supplier_negotiation_service.py` | 创建/转换、状态投影、状态图加载、取号改 `DocumentNumberService` |
| `meta/services/supplier_response_service.py` | 有效期过滤、UOM/汇率校验 |
| `meta/services/supplier_compare_service.py` | 折算、最优价、UOM 统一 |
| `meta/services/supplier_award_service.py` | 去掉二次状态写、税/价格有效期、合同产出 |
| `src/components/common/ObjectPage/BidComparison.vue` | 删除最优价本地计算，改用后端字段 |
| `src/views/ObjectDetailPage.vue` | 合同「待生效」提示与激活入口 |

### 18.3 迁移与回填

- **v326**：重建 `supplier_negotiations` 扩展 CHECK；`purchase_contracts.source_negotiation_id`；`purchase_contract_lines.source_response_line_id` + 唯一索引。
- **v327**：
  - 三条 `doc_flow_rule`（幂等 UPSERT）；
  - 控制参数 `supplier_sourcing.allow_expired_award`（默认 0）、`supplier_sourcing.fx_rate_type`；
  - **历史回填**：按现有 `supplier_negotiation_lines.requisition_line_id` 与已授标行生成缺失的边，按 `(rule_id, source_id, target_id)` 幂等，重复执行不新增。
- 两个迁移均需 `verify` 校验规则数、列存在、索引存在、回填条数。

### 18.3.1 v327 实现决策（决策完成，可直接编码）

| 项 | 决策（含与上文表格的差异） |
|---|---|
| 写边入口 | 统一用 `meta/core/doc_flow_attach.py::attach_edge`（内部走派生引擎 attach 模式），**不手写 `INSERT INTO doc_flow_edges`**；存量迁移的回填是唯一例外（迁移层只有裸连接） |
| 规则源/目标 | `REQ_TO_SOURCING`：`requisition_line` → `supplier_negotiation_line`，`qty` → `qty`，pool=`sourcing`；`SOURCING_TO_PO`：`supplier_negotiation_line` → `purchase_order_line`，pool=`po`；`SOURCING_TO_CONTRACT`：`supplier_negotiation_line` → `purchase_contract_line`，`contract_qty`，pool=`contract` |
| 源数量字段修正 | `supplier_negotiation_line` 无 `awarded_qty` 列（§2 决策 3 禁止新增），故 `SOURCING_TO_PO` / `SOURCING_TO_CONTRACT` 的 `source_qty_field` 取 `qty`；"已转 PO / 已转合同"数量改由 `v_doc_flow_consumed_qty` 的 `po` / `contract` 池读取，调用方以授标量作为本次边数量。与 §17.3.3 表格的 `awarded_qty` 差异在此生效 |
| 写入点 | `supplier_negotiation_service.create_negotiation` 行写入事务内按 `line['requisition_line_id']` 写 `REQ_TO_SOURCING`；`supplier_award_service` 生成 PO 行后按 `(negotiation_line_id, po_line_id)` 写 `SOURCING_TO_PO`；合同产出（Phase 4）同理 |
| 回填范围 | `REQ_TO_SOURCING`：按 `supplier_negotiation_lines.requisition_line_id`；`SOURCING_TO_PO`：按 `purchase_order_lines.source_quotation_line_id` → `supplier_response_lines.negotiation_line_id`；`SOURCING_TO_CONTRACT` 仅在 `purchase_contract_lines.source_response_line_id` 列存在时回填（v326 未落地则跳过） |
| 回填幂等 | `INSERT OR IGNORE`，唯一键 `uq_doc_flow_idem`（7 元组），重复执行不新增 |
| 控制参数 | 仅补 `supplier_sourcing.allow_expired_award`（bool，默认 0）与 `supplier_sourcing.fx_rate_type`（text，默认 `spot`）；其余已在 v325 |
| 验证 | 迁移连跑两次：第二次全部 `[SKIP]`；`verify` 校验规则数=3、回填条数 ≥0；测试断言转换后 `list_edges(requisition_line)` 可见、重复转换同边不新增、PO 产出后 `SOURCING_TO_PO` 边存在 |

新增测试文件：`meta/tests/test_supplier_sourcing_flow.py`；运行 `python d:\filework\test.py --single meta/tests/test_supplier_sourcing_flow.py`。

### 18.4 测试矩阵

| 层 | 覆盖 |
|---|---|
| 服务单测 | 创建原子性、转换分组、状态投影、最优价、汇率/UOM/税、有效期 |
| 迁移测试 | 二次执行全 `[SKIP]`、CHECK 生效、回填幂等 |
| API 契约 | 动作权限、409 守卫、返回结构 |
| E2E | §17.6 六步 + 四类负例 |

### 18.5 风险与回滚

| 风险 | 缓解 |
|---|---|
| `full` 打开后绕过业务校验 | 先注册拦截器并跑守卫测试，再切换；异常时可回退 `read_only` |
| 状态投影改动导致页面状态不一致 | Phase 2 一次性切换写入点，测试覆盖读模型；保留旧字段值 |
| 历史数据无边 | v327 幂等回填，trace 对缺边数据降级显示 FK 链 |
| 合同激活依赖审批 | 授标结果显式提示；未激活不参与 PO 匹配，不阻塞其它流程 |

### 18.6 DoD

- 四个新测试文件全绿；`test_purchase_pricing_service.py` 回归通过；`npm run build` 通过。
- 全仓 Grep 校验：除 award 服务外无 `awarded_qty` 写入；无新增覆盖数量列；无硬编码状态转移列表。
- `doc-flow/trace` 可展示完整链路；迁移连跑两次幂等。
- 文档同步：§16/§17/§18 与本清单一致。

## 19. P1 剩余项实现细化（已批准，2026-11-21 实施完成）

> 前置事实（已核实）：P1-1 / P1-2 / P1-4 / P1-5 / P1-6 / P1-8 已落地；P1-3 已补 REST 薄适配；P1-7 受租户 P0 阻塞（§17.8），本阶段不动。

### 19.1 P1-3 请购转寻源：REST 薄适配（§17.3.2 收尾）

**现状**：`supplier_negotiation_service.create_from_requisition`（L398）与 BO action `supplier_negotiation.create_from_requisition`（`supplier_negotiation_action.py` L61，注册于 `bo_action_registrations.py` L1239）均已就绪；全仓无 `/to-sourcing` 路由。

**文件**：`meta/api/supplier_sourcing_api.py`（唯一改动文件，不新建模块）。

1. 新增第二蓝图（与 `supplier_sourcing_bp` 同文件）：

```python
requisition_sourcing_bp = Blueprint(
    'requisition_sourcing', __name__, url_prefix='/api/v2/requisitions')
```

2. 端点：

```python
@requisition_sourcing_bp.route('/<int:requisition_id>/to-sourcing', methods=['POST'])
@login_required
@require_permission('supplier_negotiation:create')
def to_sourcing(requisition_id: int): ...
```

3. 请求体与校验（api 层只做类型校验，业务校验留在服务层）：

| 字段 | 必填 | api 层动作 |
|---|---|---|
| `line_ids` | 是 | 必须为非空数组，逐项 `int` 转换 |
| `buyer_user_id` | 是 | `_req_int` |
| `due_at` | 是 | 非空字符串（格式由服务层 `_parse_datetime` 校验） |
| `negotiation_type` / `supplier_ids` / `visibility_mode` / `title` / `currency_id` / `award_outcome` / `remarks` | 否 | 原样透传 |
| `requisition_id` | — | **由路径注入并覆盖 body 同名值** |

4. 调用与响应：

```python
payload = dict(body or {})
payload['requisition_id'] = requisition_id
data = create_from_requisition(_ds(), payload, user_id=_user_id())
return ok({
    'negotiation_ids': [data['negotiation_id']],
    'negotiation_id': data['negotiation_id'],
    'negotiation_no': data['negotiation_no'],
    'line_ids': data['line_ids'],
    'supplier_ids': data['supplier_ids'],
    'status': data['status'],
    'requisition_id': data['requisition_id'],
})
```

异常统一走 `_fail`（`SupplierSourcingError` 原码返回；`_ParamError` → 400 `INVALID_PARAM`）。

5. 注册（两处启动路径各补一行，位置紧邻 `supplier_sourcing_bp`）：
   - `meta/server.py` L1289-1290 之后：import 两个蓝图并 `app.register_blueprint(requisition_sourcing_bp)`。
   - `meta/core/app_builder.py` L566 import、L656 register 同址补齐。

6. 测试：并入 §19.2 的 `test_supplier_sourcing_e2e.py`，用 Flask test client 断言：approved 请购 200 且返回 `negotiation_ids` 长度 1；`draft` 请购返回 422 `VALIDATION_FAILED`；`line_ids` 为空返回 400 `INVALID_PARAM`；无权限返回 403。

### 19.2 P1-9 E2E 与负例测试（§17.6）

**文件**：`meta/tests/test_supplier_sourcing_e2e.py`（新增，不改 `env_flags.py`）。

**夹具**：复用 `meta/tests/test_supplier_sourcing.py` 的 `build_db(tmp_path, name)` / `create_negotiation` / `response_line_id_of`，并按需补充 `create_requisition(ds)`（approved + 3 行）与 `create_response(ds, ...)`。

**用例（与 §17.6 六步一一对应）**：

| # | 用例 | 断言要点 |
|---|---|---|
| E1 | 请购→转寻源 | 调服务 `create_from_requisition` + REST 端点各一次；谈判 `draft`；`doc_flow_edges` 有 3 条 `REQ_TO_SOURCING`；重复转换同一行 → `INVALID_PARAM` |
| E2 | 发布 + 双供应商报价 | `publish` 成功；两家供应商 `submit_response`（币种不同，其中一行 UOM 不同且已插 `item_uom_conversions`）；`build_comparison` 返回 `price_base`/`fx_rate` 且 `uom` 统一为谈判 UOM |
| E3 | 拆分授标 | 一行拆两家；断言 `supplier_response_lines.award_status/awarded_qty`、`rate_tables.source_negotiation_id`、`rate_records.source_response_line_id`、PO 草稿数 |
| E4 | 合同链路口径 | 用 `award_outcome='contract'` 断言合同 `draft` + `activation_required`；不重复建合同 |
| E5 | 追溯 | `SOURCING_TO_PO` 边存在；`GET /api/v2/doc-flow/trace`（或 `list_edges`）能从请购行追到 PO 行 |
| E6 | 四类负例 | 见下 |

负例错误码（以服务层现值为准，已核实）：

| 场景 | 触发 | 期望 code |
|---|---|---|
| 过期报价 | `valid_to < now` 后授标 | `RESPONSE_EXPIRED` (422) |
| 超量 | 累计 `awarded_qty > line.qty` | `AWARD_OVER_QTY` (422) |
| UOM 无换算 | 响应 UOM ≠ 行 UOM 且无 `item_uom_conversions` | `UOM_CONVERSION_MISSING` (422) |
| Reopen 有收货 | `purchase_order_schedules.received_qty > 0` | `REOPEN_RECEIPT_EXISTS` (409) |
| 密封可见性 | `sealed` 且 `now < due_at` 调 comparison | `SEALED_BEFORE_DUE` (403) |
| 逾时报价 | `due_at` 已过且 `allow_late_response=false` | `LATE_RESPONSE_NOT_ALLOWED` (409) |

**执行**：`python d:\filework\test.py --single meta/tests/test_supplier_sourcing_e2e.py`，随后回归 `--single meta/tests/test_supplier_sourcing.py`。

### 19.3 P1-10 Excel 导入（§16.2）

**范围决策**：只开 `supplier_negotiation_line` 与 `supplier_negotiation_supplier`；头与报价对象不开。端点沿用实现口径前缀 `/api/v2/supplier-sourcing`（与 §17.5.2 的修正一致，不再用 §16.2 原文的 `/api/v1/supplier-negotiations`）。

#### 19.3.1 YAML 配置（2 个文件）

`meta/schemas/supplier_negotiation_line.yaml` 顶层追加：

```yaml
import_export:
  import_enabled: true
  export_enabled: true
  cascade_import: false
  conflict_strategy: upsert
  conflict_key: negotiation_id, line_no
```

`negotiation_id` 字段的 `semantics` 增 `parent_key: true` / `import_order: 1`；`line_no` 增 `import_order: 2`。

`meta/schemas/supplier_negotiation_supplier.yaml` 同理，`conflict_key: negotiation_id, supplier_party_id`。

#### 19.3.2 导入内核改动（`meta/services/import_export_service.py`）

1. `_import_sheet`：在每行 `record` 组装完成、进入 `_filter_import_record` / BO 写入之前，执行

```python
parent_fields = context.get('parent_fields') or {}
if parent_fields:
    record.update({k: v for k, v in parent_fields.items()
                   if k in {f.id for f in obj.fields}})
```

父键后写覆盖 Excel 同名列，避免被上传文件篡改父单据。`import_cascade` 已把 `context` 透传，无需改签名。
2. 不改 `import_rows`（该内核不注入 context，受限端点自行注入行数据）。

#### 19.3.3 受限导入端点（`meta/api/supplier_sourcing_api.py` + 新服务）

新增服务 `meta/services/supplier_sourcing_import_service.py`：

```python
LINE_OBJECT = 'supplier_negotiation_line'
SUPPLIER_OBJECT = 'supplier_negotiation_supplier'
LINE_FIELDS = {'line_no', 'line_type', 'item_id', 'item_code', 'description',
               'uom_id', 'uom_code', 'qty', 'need_date', 'target_price', 'remarks'}
SUPPLIER_FIELDS = {'supplier_party_id', 'supplier_code'}

def import_children(ds, negotiation_id, object_type, file_path, *,
                    mode='preview', conflict_strategy='upsert',
                    user_id=None) -> dict
```

执行顺序（任一步失败 → 整批不写）：
1. 加载谈判，`status != 'draft'` → `SupplierSourcingError('NEGOTIATION_NOT_DRAFT', '仅草稿谈判可导入', 409)`。
2. 校验 `object_type` ∈ {行, 供应商}；对象 `import_export.import_enabled` 为假 → `IMPORT_DISABLED` (400)。
3. 读工作簿首个 sheet：表头 `_auto_map_fields` 映射到字段 id。
4. 逐行：白名单过滤（表头不在白名单 → 行级错误 `FIELD_NOT_IMPORTABLE`）；`item_code`/`uom_code`/`supplier_code` 按 registry 元数据表名解析为 id（失败 `CODE_NOT_FOUND`）；注入 `negotiation_id`；丢弃任何 `status` / `award_status` / `awarded_qty` 列。
5. 全行预校验通过后，`ImportExportService(ds).import_rows(object_type, rows, import_mode='upsert', context={'parent_fields': {'negotiation_id': negotiation_id}})`。
   预校验失败抛 `IMPORT_VALIDATION_FAILED`（422，`extra.errors` 带行级错误），**整批不写**；写入阶段 `failed > 0` 时返回行级错误并标记 `rolled_back: true`。
6. 返回 `{mode, object_type, negotiation_id, total, success, failed, errors, created, updated, rolled_back}`。

端点（并入 `supplier_sourcing_bp`）：

```python
POST /api/v2/supplier-sourcing/negotiations/<id>/lines/import
POST /api/v2/supplier-sourcing/negotiations/<id>/suppliers/import
```

- 权限 `supplier_negotiation:update`；`multipart/form-data`：`file`（仅 `.xlsx`）、`mode=preview|execute`、`conflict_strategy`。
- 临时文件写入 `uploads/`（复用 `allowed_file` 同口径），处理完即删。
- 错误映射：服务异常 → `_fail`；缺文件 → 400 `INVALID_PARAM`。

#### 19.3.4 测试（`meta/tests/test_supplier_sourcing_import.py`）

| # | 用例 | 期望 |
|---|---|---|
| I1 | draft 谈判导入 2 行 | `success=2`；`line_no` 重复按 `upsert` 更新 |
| I2 | published 谈判导入 | `NEGOTIATION_NOT_DRAFT` (409)，无写入 |
| I3 | `item_code` 不存在 | `IMPORT_VALIDATION_FAILED` (422)，`extra.errors[0].code=CODE_NOT_FOUND`，无写入 |
| I4 | 请求 `supplier_response_line` 导入 | `IMPORT_DISABLED` (400) |
| I5 | Excel 含 `award_status/awarded_qty` 列 | 列被丢弃，库内两列保持默认 |
| I6 | 供应商导入 `supplier_code` 命中 | 创建邀请行；重复按 `upsert` 不新增 |

**执行**：`python d:\filework\test.py --single meta/tests/test_supplier_sourcing_import.py`；回归 `--single meta/tests/test_supplier_sourcing.py`。

### 19.4 P1-7 明确阻塞

租户作用域 P0（`docs/TODOS.md#L168`）完成前不推进读时 SQL 派生状态；本轮只在 tasks.md 标注依赖，不改代码。

### 19.5 审批与顺序

- 本节 §19.1 / §19.2 / §19.3 已于 2026-11-21 获用户批准并实施完成。
- 实施顺序：19.1（路由）→ 19.2（E2E，覆盖 19.1 端点）→ 19.3（导入）。
- 每步已跑对应 `test.py --single` 并勾选 tasks.md；未自动 git commit。
