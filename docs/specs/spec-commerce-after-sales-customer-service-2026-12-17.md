# Commerce 售后与客服（交易域）实施规格

> 日期：2026-12-17 ｜ 状态：Draft（实施级）
> 服务于：research-commerce-after-sales-customer-service-2026-12-17.md
> 上游：spec-b2c-ecommerce-module-scope-2026-12-15.md §0.12 / §1.4 / §3.5 / §7.3；spec-omnichannel-module-scope-2026-12-15.md §0.11 / §3.4 旅程 C / §5；spec-hcm-hr-helpdesk-b6-2026-12-14.md（HelpdeskService 复用）
> 范围：交易域售后（可退性 / 退货三段 / disposition / 协商仲裁 / 取消规则 / 预估退款 / 时限任务）+ 客服工作台（后台 BO 队列 / 详情侧栏读模型 / 委托动作 / 权限审批 / 知识挂接）。
> 非目标：不建第二套退货执行引擎（D-E19）；不建实时 IM 引擎（D-E15 / D-R15 / D-B6-10）；不建 `service_ticket`（复用 `case` / `HelpdeskService`）；不建交易域独立规则表（复用 `order_processing_rule`）；不做自建前端商城 / 支付网关 / 评价同步（P2 另议）；不做 AI 生成（一期仅字段与契约就绪，D-B6-16）。
> 配套：[spec-service-after-sales-2026-12-17.md](spec-service-after-sales-2026-12-17.md)（服务域售后，共享底座边界一致）。
> 置信度口径：引用厂商事实见研究文档；本文决策标「【决】」，推断标「【推】」。

---

## 0. 实现契约摘要（≤50 行）

1. **事实真源**：退货 / 换货执行 = `sales_orders(document_category=return/exchange)` + `retail_returns` + `InventoryPostingService`；退款 = `SalesOrderRefundService`（原路 / 离线 / 手工）；`channel_after_sale` 仅平台镜像（G-CA-3），`case` 仅工作流，`case_message` 仅消息线程。
2. **不建**：`after_sale_rule`（复用 `order_processing_rule` `rule_type='after_sale'`）、`service_ticket`（复用 `case` + `case_type`）、IM 引擎、第二套退货执行引擎。
3. **新增对象仅 1 张表**：`after_sale_evidence`（协商 / 仲裁 / 申诉举证，append-only）；其余为字段扩展 + 枚举 + 种子。
4. **可退性统一出口**：`omni_after_sale_service.check_returnable(...)`，返回 `returnable / code / lines[available_qty]`；拒绝码封闭枚举（§4.1），顾客自助、客服代申、平台镜像三处共用。
5. **预估退款**：`omni_after_sale_service.estimate_refund(...)`，只读、不进账；公式见 §4.2；执行侧 `request_refund` 仍为唯一金额真值。
6. **Disposition 决定库存**：枚举 `after_sale_disposition_reason` = `ACCEPTED / REJECTED / REJECTED_WITH_REFUND / REJECTED_WITHOUT_REFUND`；仅 `ACCEPTED` 回补库存；`require_inspection=true` 时未验货不退款；`early_refund_on_first_scan=true` 允许首扫先退、验货后对账。
7. **状态**：`channel_after_sale.status` 保留 8 态（`received/processing/approved/returning/refunding/completed/rejected/closed`）；新增子状态字段 `return_sub_status`（`none/awaiting_authorization/authorized/in_transit/received/inspecting/dispositioned`）；仅「内部执行完成 + 平台完成」才 `completed`，冲突进 `task`（F-E-7）。
8. **客服内核复用**：`HelpdeskService`（建单 / 消息 / 首响 / 认领 / 分派 / 升级 / 解决 / 关闭 / 重开 / CSAT / `scan_sla`）+ `case_type.config` 驱动；`case_type.domain` 新增 `ecommerce`、`omni`；新增 4 个 case_type 种子（§2.4）。
9. **委托动作**：工作台全部写动作走委托（`omni_after_sale_service` / `CaseService` / 退款 / 退货服务），工单只存动作回执与审计；调价 / 超阈退款 / 手工退款走 `approval`（`tasks(type=approval)`）。
10. **时限任务化**：`platform_deadline_at` / `arbitration_status` → `tasks`（kind `after_sale_deadline` / `after_sale_arbitration`），提前 `warn_before_hours` 提醒，超时升级；平台时限来自规则参数，不硬编码 36h。
11. **工作台读模型**：`cs_case_view`（可重建、只读、不双写）：case + 客户脱敏 + 订单摘要 + 售后摘要 + SLA 徽标 + CSAT；BO 页面 `cs_workbench`。
12. **权限**：新增角色 `cs_agent / cs_supervisor / after_sale_specialist / warehouse_receiver / cs_analyst`；权限码见 §6.1；调价 / 发起手工退款对齐 Oracle「仅 Agent Supervisor 权限」。
13. **知识**：`kb_article` 复用；`kb_article_category` 增 `AFTER_SALE`、`CUSTOMER_SERVICE`；`case_type.config.kb_category` 映射；仅 `published` + 可见性 + `sensitivity` 前置过滤；一期不接 AI 生成。
14. **口径**：「不做客服 IM」= 不做实时会话引擎；异步 `case_message` 线程 + `channel_inbound_event(platform_message)` 落库转 case 属于范围（§1.3）。
15. **C-E-4 收口**：`omni_after_sale` 的 case 状态投影从 `audit_logs` 迁到 `CaseService`（保留 `audit_logs` 事件投影，不双写状态真源）。
16. **落地顺序**：P0 = T1–T4（可退性 / 子状态与 disposition / 举证 / 时限任务）；P1 = T5–T10（取消规则与预估 / 种子与 CaseService 迁移 / 读模型与 BO / 委托动作与审批 / 批量与权限 / 知识）；P2 = 统计、模板、AI、平台会话。

---

## 1. 边界与定位

### 1.1 两条线

| 线 | 回答的问题 | 主对象 | 真源 |
|---|---|---|---|
| 售后执行（本文） | 能不能退 / 退多少 / 货收回没有 / 钱怎么退 | 退货单 / 退款 / disposition / 镜像 `channel_after_sale` | `sales_orders` + `retail_returns` + 库存 + 退款 |
| 客服工作台（本文） | 谁接 / 多久首响 / 看得到单吗 / 能不能代客发起 | `case` / `case_message` / `case_type` / `task` / `kb_article` | 工单 + 消息 + 审计 |
| 服务域售后（另文档） | 保修吗 / 谁修 / 派工 / 备件 / 返修 | `entitlement` / `rma_order` / `work_order` / `work_order_cost` | 见 [spec-service-after-sales-2026-12-17.md](spec-service-after-sales-2026-12-17.md) |

### 1.2 共用底座契约（两份 spec 一致）

| 底座 | 交易域用法 | 服务域用法 | 约束 |
|---|---|---|---|
| 退货 / 退运执行 | `sales_orders(return/exchange)` + `retail_returns` | `rma_order` + `sales_orders(return)`（如需退款） | 互不直写对方单据；只调底座服务 |
| 库存 | `InventoryPostingService`（回补 / 隔离 / 报废） | 同 | 只有过账写库存 |
| 财务 | `SalesOrderRefundService` / `customer_invoice(credit_memo)` | 红字 `customer_invoice`（`reversal_of_invoice_id`） | 金额真值在财务单据 |
| 工单协同 | `case` + `case_message` + `HelpdeskService` | 同 | 工单只工作流，不写事实 |
| 规则容器 | `order_processing_rule(rule_type='after_sale')` | `sla_coverage` / `sla_coverage_rule` / `entitlement` | 规则按域分组，不跨域生效 |
| 任务 / 审批 | `tasks` + `approval` + `holds` | 同 | 超时 / 超阈必进任务 / 审批 |
| 知识 | `kb_article`（按分类 / sensitivity 隔离） | 同 | 不做跨域混检 |
| 审计 | `audit_logs` + `case_action` | `audit_logs` + `service_event` | 动作必留痕 |

### 1.3 「不做客服 IM」细化口径【决】

- **不做**：WebSocket 实时会话、在线状态、排队 / 转接 / 饱和排序、机器人对话引擎、自建商家聊天入口。
- **做**：`case_message` 异步线程（`PUBLIC` / `INTERNAL`）；平台咨询经 `channel_inbound_event(platform_message)` 落库（`channel_order_raw` / 镜像）并可一键转 `case`；工单内**只读看单 + 委托动作**；`/api/v1/self/help/*` 自助提交；`scan_sla` 时限扫描。
- 如未来接入飞鸽 / 千牛会话，按 `Q1` 单独裁决（P2）。

---

## 2. 对象模型

### 2.1 复用对象（不改语义）

| 对象 | 关键字段 / 能力 | 本文用法 |
|---|---|---|
| `case` | `case_no / case_type_id / domain / channel / status / priority / owner_user_id / first_response_due_at / first_responded_at / due_at / csat_score / csat_comment / csat_submitted_at / confidential` | 客服工单 + 售后 case 工作流 |
| `case_message` | `case_id / direction / visibility(PUBLIC/INTERNAL) / author / body / created_at` | 客服会话线程（异步） |
| `case_type` | `code / name / domain / stages / allowed_action_codes / default_action_by_reason / approval_rules / due_days / action_due_days / is_close_code_required / config` | 驱动 SLA / 动作 / 关闭码 / 知识分类 |
| `case_link` | `case_id / target_type / target_id / relation` | 关联订单 / 售后 / 退货 / 退款 / 知识 |
| `HelpdeskService` | `open_ticket / reply / claim / assign / escalate / resolve / close / reopen / submit_csat / scan_sla`（域无关） | 工单内核，不新建服务 |
| `kb_article` / `kb_article_feedback` | `category_code / sensitivity / status / visibility` | 售后政策 / 客服话术 |
| `channel_after_sale` | 见 2.2 | 平台售后镜像（只读回填） |
| `channel_inbound_event` | `after_sale_push / refund_push / platform_message` | 平台事件入口 |
| `order_processing_rule` | `rule_type='after_sale'`，`condition / action` DSL | 售后 / 取消规则 |
| `tasks` / `approval` / `holds` / `audit_logs` | 通用 | 时限 / 审批 / 审计 |
| `sales_orders` / `retail_returns` / `InventoryPostingService` / `SalesOrderRefundService` | 执行底座 | 唯一事实写入方 |

### 2.2 `channel_after_sale` 字段扩展（已存在则复用，缺失则补）

> 落地前先 grep 核对 v592 迁移与 schema，避免重名。

| 字段 | 类型 | 说明 |
|---|---|---|
| `return_sub_status` | string(enum) | `none / awaiting_authorization / authorized / in_transit / received / inspecting / dispositioned` |
| `return_authorized_at` | datetime | 授权时间（给退货号 / 面单 / 指引） |
| `return_tracking_no` / `return_carrier` | string | 退货物流（已有则复用） |
| `return_received_at` / `return_received_by` | datetime / int | 仓库收货确认 |
| `inspection_result` | string(enum) | `pass / fail / partial` |
| `disposition_reason` | string(enum) | 引用 `after_sale_disposition_reason` |
| `disposition_at` / `disposition_by` | datetime / int | 处置时间 / 人 |
| `negotiation_status` | string(enum) | `none / negotiating / resolved / escalated` |
| `evidence_count` | int | 举证材料数（冗余，可重建） |
| `cancel_fee_amount` | decimal | 取消手续费（仅未发货取消） |
| `estimated_refund_amount` | decimal | 预估退款快照（只读，非真值） |

新增枚举（字典 / enum_type）：
- `after_sale_disposition_reason`：`ACCEPTED / REJECTED / REJECTED_WITH_REFUND / REJECTED_WITHOUT_REFUND`
- `after_sale_refusal_code`：§4.1 清单
- `after_sale_return_sub_status`：上表
- `after_sale_negotiation_status`：上表

### 2.3 新增表 `after_sale_evidence`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `case_id` | int null | 关联客服 / 售后 case |
| `channel_after_sale_id` | int null | 关联平台镜像 |
| `phase` | enum | `negotiation / arbitration / appeal / inspection` |
| `evidence_type` | enum | `TEXT / IMAGE / VIDEO / FILE / LOGISTICS_NO / RECEIPT` |
| `content` | text | 文本说明 / 物流单号 / 凭证号 |
| `file_id` | int null | 复用平台文件 / 附件 |
| `submitted_by_type` | enum | `CUSTOMER / AGENT / PLATFORM` |
| `submitted_by_id` | int null | |
| `submitted_at` | datetime | |
| `result` | enum | `PENDING / ACCEPTED / REJECTED`（仅结果字段可更新） |
| `remark` | string(500) | |
| `created_at` | datetime | |

约束：`case_id` 与 `channel_after_sale_id` 至少一个非空；append-only（除 `result` / `remark`）；审计开启；索引 `(case_id)`、`(channel_after_sale_id, phase)`。

### 2.4 `case_type` 枚举与种子

- `case_type.domain` 新增：`ecommerce`、`omni`（现有 `quality/delivery/service/audit/compliance/maintenance/hr/generic` 不变）。
- 种子（v5xx 迁移；`config` 键沿用 B6：`first_response_hours / close_after_days / reopen_days / csat_enabled / close_codes / kb_category / reply_templates / work_calendar / allowed_actions`）：

| code | 名称 | domain | first_response_hours | due_days | csat | kb_category | close_codes |
|---|---|---|---|---|---|---|---|
| `cs_inquiry` | 商品 / 订单咨询 | ecommerce | 2 | 1 | true | CUSTOMER_SERVICE | `answered / transferred / no_response` |
| `cs_logistics` | 物流催查 | ecommerce | 2 | 1 | true | CUSTOMER_SERVICE | `resolved / compensated / escalated` |
| `cs_complaint` | 投诉与纠纷 | ecommerce | 1 | 2 | true | AFTER_SALE | `resolved / compensated / escalated` |
| `cs_after_sale_help` | 售后咨询与代申 | ecommerce / omni | 2 | 2 | true | AFTER_SALE | `submitted / guided / refused` |
| `omni_after_sale` | 全渠道售后（已有 v591） | omni | 沿用 | 平台时限 | true | AFTER_SALE | `completed / cancelled / arbitrated` |

### 2.5 其他扩展

- `case_link.relation`（若缺）：新增 `sales_order`、`channel_after_sale`、`retail_return`、`refund_record`、`kb_article`。
- `kb_article_category` 枚举新增：`AFTER_SALE`、`CUSTOMER_SERVICE`。
- `order_processing_rule` `rule_type='after_sale'` 动作白名单（已有 10 个）新增：`allow_cancel`、`apply_cancel_fee`；`allow_return` / `apply_return_fee` 支持参数（§4.4）。

---

## 3. 状态机

### 3.1 `channel_after_sale` 镜像状态 × 退货子状态

```
平台推送 → received → processing → approved → returning → refunding → completed
                    ├→ rejected → closed（可协商 / 仲裁）
                    └→ closed（平台关闭）
退货子状态（return_sub_status）：
none → awaiting_authorization → authorized → in_transit → received → inspecting → dispositioned
```

规则：
- 平台状态与内部执行状态**分开存**；`completed` 需满足：内部退货 / 退款执行完成 **且** 平台侧状态完成；否则保持 `refunding` 并挂 `task`（F-E-7 不伪造完成）。
- 冲突（平台拒绝但内部已发货 / 平台已退款但内部未退款）→ 不覆盖，建 `task`（kind `after_sale_conflict`）+ `audit_logs`。
- 换货：`after_sale_type='exchange'` → 退货单（return）+ 替换单（exchange，`replacement_of_order_id`）+ 差价 credit / debit memo（沿用全渠道 G7）。

### 3.2 `case` 工作流（复用 HelpdeskService）

```
draft → open → in_progress → resolved → closed
                  ↑              │
                  └── reopened ←─┘（reopen_days 内）
任意未关闭态 → cancelled
```

- 动作通过 `case_type.allowed_action_codes` 白名单校验；关闭必须有 `close_code`（`is_close_code_required=true` 时）。
- `omni_after_sale` 类型的 case：状态由 `CaseService` 驱动（C-E-4 迁移后），`audit_logs` 只做事件投影（`omni.after_sale.*`）。

### 3.3 三段映射（平台态 ↔ 内部执行 ↔ 库存 ↔ 退款）

| 段 | 平台镜像 | 内部执行 | 库存 | 退款 |
|---|---|---|---|---|
| 申请 / 审核 | `received / processing` | 可退性校验 + 预估退款 | — | — |
| 授权 | `approved` + `authorized` | 生成退货单 / 退货指引 | — | — |
| 退货在途 | `returning` + `in_transit` | 退货物流回填 | — | — |
| 收货验货 | `returning` + `received / inspecting` | 收货确认 + 验货 | 待 disposition | 未验货不退（除非 early refund） |
| 处置 | `approved` / `returning` + `dispositioned` | `assign_disposition` | `ACCEPTED` 回库；其余不回库 | `ACCEPTED` / `REJECTED_WITH_REFUND` 可退 |
| 退款 | `refunding` | `request_refund` → 财务 | — | 幂等 `case_id + refund_seq` |
| 完成 | `completed` | 退货单 / 退款完成 | — | 回执回填 |

---

## 4. 规则与算法

### 4.1 可退性判定 `check_returnable`【决】

输入：`order_id`、`line_ids[]`、`channel`、`shop_id`、`at`（默认 now）、`request_seq`。
输出：`{ returnable, code, lines: [{line_id, available_qty, returnable, code}] }`。

判定顺序：
1. 订单存在且 `document_category` 为销售单，状态 ∈ `{fulfilled, partially_fulfilled}`；否则 `ORDER_NOT_FULFILLED`。
2. 行属于该订单；`available_qty = shipped_qty − returned_qty − reserved_qty`；超量 → `QTY_EXCEEDED`。
3. 不可退：`non_shippable` / `assetable` / 品类禁退 / 标签禁退 → `NON_SHIPPABLE_ITEM` / `ASSETABLE_ITEM` / `LINE_NOT_RETURNABLE`。
4. 附加项绑定：子行（`parent_line_id` 非空）在主行未整行退完时不可单独退 → `ADDON_BUNDLED_WITH_PARENT`。
5. 时间窗：`fulfilled_at + allow_return.window_hours < at` → `AFTER_SALE_WINDOW_EXPIRED`（默认窗口取平台 / 店铺规则，不硬编码）。
6. 平台限制：平台规则不允许（如平台仅退款关闭）→ `PLATFORM_NOT_ALLOWED`。
7. 进行中：同行已有未结售后单（幂等键命中）→ 返回既有单（不报错）或 `ALREADY_IN_PROGRESS`。
8. 仲裁中 → `ARBITRATION_IN_PROGRESS`；已全额退款 → `ALREADY_REFUNDED`；换货不允许 → `EXCHANGE_NOT_ALLOWED`。

拒绝码封闭枚举：`ORDER_NOT_FULFILLED / LINE_NOT_RETURNABLE / NON_SHIPPABLE_ITEM / ASSETABLE_ITEM / ADDON_BUNDLED_WITH_PARENT / QTY_EXCEEDED / AFTER_SALE_WINDOW_EXPIRED / PLATFORM_NOT_ALLOWED / EXCHANGE_NOT_ALLOWED / ALREADY_REFUNDED / ALREADY_IN_PROGRESS / ARBITRATION_IN_PROGRESS / CANCEL_NOT_ALLOWED`。

### 4.2 预估退款 `estimate_refund`【决】

```
line_paid_share   = 行实付金额（行金额 − 优惠分摊 + 税费分摊，按行分摊口径取整到分）
restocking_fee    = apply_return_fee：rate% × line_paid_share，或 fixed，受 min/max 约束；无规则 = 0
line_refundable   = max(0, line_paid_share − already_refunded − restocking_fee)
total_refundable  = Σ line_refundable（按支付方式 / 币种汇总）
```

- 输出 `breakdown`：`lines[]`（`line_id / paid_share / restocking_fee / already_refunded / refundable`）+ `total` + `currency` + `rule_refs[]`。
- 只读，不写库；`channel_after_sale.estimated_refund_amount` 可存快照用于展示。
- 多支付方式：按支付占比分摊（原路退）；混合币种 / 应退 > 应扣时按 Oracle 口径转手工退款（§4.5）。

### 4.3 Disposition 与库存【决】

- 枚举：`ACCEPTED / REJECTED / REJECTED_WITH_REFUND / REJECTED_WITHOUT_REFUND`。
- `ACCEPTED` → `InventoryPostingService` 回补至退货地点（`route_return_location` 命中结果 / 默认仓）。
- 其余三种 → **不回补库存**（可选隔离 / 报废过账，取决于 disposition 参数）。
- 退款门禁：`require_inspection=true` 时，退款仅在 `disposition ∈ {ACCEPTED, REJECTED_WITH_REFUND}` 后允许；`REJECTED_WITHOUT_REFUND` 拒绝退款；`early_refund_on_first_scan=true` 允许首扫先退，验货后按 disposition 对账（差异进 `task`）。
- 重复处置：只允许一次终态处置；修正走审批 + 审计，不覆盖历史。

### 4.4 规则扩展（`order_processing_rule` `rule_type='after_sale'`）【决】

| action.type | 参数 | 语义 |
|---|---|---|
| `allow_return`（已有） | `window_hours / exclude_categories / exclude_tags / non_returnable_flags` | 可退性时间窗与品类 |
| `apply_return_fee`（已有） | `rate / fixed / min / max / free_above_amount` | 退货手续费 |
| `allow_cancel`（新） | `window_hours / exclude_statuses` | 未发货取消（仅 `draft/submitted/confirmed` 且未开始履约） |
| `apply_cancel_fee`（新） | `rate / fixed / min / max` | 取消手续费 |
| 其余已有 | `deny_return / route_return_location / refund_mode / require_inspection / allow_exchange / chargeback_deduction / early_refund_on_first_scan / assign_disposition` | 不变 |

- 命中记录写 `rule_hit_log`；无命中走默认（店铺 / 平台 / 全局默认）。
- 规则按 `channel / shop_id / priority` 作用域；服务域规则不得命中交易域（以 `rule_type` 隔离）。

### 4.5 退款与审批【决】

- 退款模式：`original`（原路，自动）/ `offline`（线下）/ `manual`（手工登记）。
- 触发审批：`refund_adjust`（调整预估 / 实退金额）、`manual_refund`（手工退款）、`refund_amount > 阈值`（阈值参数化：全局默认 + 店铺覆盖，存配置 / `approval_rules`，不硬编码）。
- 审批走 `tasks(type=approval)` + `approval`；通过后由 `SalesOrderRefundService` 执行；回执（退款单号 / 状态）回填 `channel_after_sale.refund_request_ref`。
- 幂等：退款 `after_sale_case_id + refund_seq`；重复请求返回既有结果。

### 4.6 时限与仲裁【决】

- `platform_deadline_at` → `tasks`（kind `after_sale_deadline`，`due_at = platform_deadline_at`，`warn_before_hours` 参数化默认 12h）；超时 → 升级（`escalate`）并记 `audit_logs`。
- 平台消息 `platform_message` → 可一键转 `case`（`source = platform_message`），保留 `external_id` 幂等。
- 协商 / 仲裁：`negotiation_status` 驱动；`arbitration_status` 变更建 `tasks`（kind `after_sale_arbitration`）；举证走 `after_sale_evidence`；拒绝 / 超时必须带 `reason_code`。
- 平台时限数值来自平台 / 规则配置（如抖店 36h 作为配置项），代码不写死。

---

## 5. 接口清单

### 5.1 服务层（`meta/services/`）

| 方法 | 服务 | 说明 |
|---|---|---|
| `check_returnable(order_id, line_ids, channel, shop_id, at)` | `omni_after_sale_service` | 可退性（新） |
| `estimate_refund(order_id, lines, channel, shop_id)` | 同上 | 预估退款（新） |
| `create_after_sale(payload, actor)` | 同上（已有） | 入口统一：入口策略 + 幂等键 |
| `approve_after_sale / reject_after_sale` | 同上（已有） | 审核（拒绝必带码） |
| `inspect_after_sale / assign_disposition` | 同上（已有） | 验货 / 处置（写 disposition + 库存约束） |
| `request_refund / early_refund_on_first_scan` | 同上（已有） | 退款（门禁 + 幂等） |
| `record_platform_sync / check_platform_sla` | 同上（已有） | 平台回填 / SLA（补建 task） |
| `submit_evidence / list_evidence` | `after_sale_evidence_service`（新，或并入 omni_after_sale_service） | 举证 |
| `open_negotiation / resolve_negotiation` | `omni_after_sale_service` | 协商（新） |
| `delegate_action(case_id, action_code, payload, actor)` | `case_service`（新） | 工作台委托动作统一入口（校验 case_type 白名单 + 权限 + 审批） |
| `open_ticket / reply / claim / assign / escalate / resolve / close / reopen / submit_csat / scan_sla` | `HelpdeskService`（已有） | 工单内核 |

### 5.2 HTTP（前缀沿用现有路由风格）

- 售后：`GET /api/v1/omni/after-sales/returnable`、`POST /api/v1/omni/after-sales/estimate-refund`、`GET/POST /api/v1/omni/after-sales`、`GET /api/v1/omni/after-sales/{id}`、`POST /api/v1/omni/after-sales/{id}/{approve|reject|inspect|disposition|refund|early-refund|platform-sync|platform-sla}`、`GET/POST /api/v1/omni/after-sales/{id}/evidence`、`POST /api/v1/omni/after-sales/{id}/negotiation`。
- 工作台：`GET /api/v1/cs/workbench/cases`（读模型列表）、`GET /api/v1/cs/workbench/cases/{id}`（详情 + 侧栏）、`POST /api/v1/cs/workbench/cases/{id}/actions/{action}`（委托）、`POST /api/v1/cs/workbench/cases/{id}/batch`（批量，逐条回执）。
- 复用：`/api/v1/helpdesk/*`、`/api/v1/self/help/*`。

### 5.3 幂等键

- 售后单：`platform_after_sale_no`（平台来源）或 `(order_id, line_id, request_seq)`（内部发起）。
- 退款：`after_sale_case_id + refund_seq`。
- 委托动作：`(case_id, action_code, idempotency_key)`。
- 平台消息：`channel + external_message_id`。

---

## 6. 权限 / PII / 审计

### 6.1 角色与权限码

| 角色 | 权限码 |
|---|---|
| `cs_agent` | `cs_workbench:view`、`cs_case:reply`、`cs_case:claim`、`cs_case:close`、`cs_after_sale:submit`、`cs_evidence:submit` |
| `cs_supervisor` | 上述全部 + `cs_case:assign`、`cs_case:escalate`、`cs_after_sale:review`、`cs_after_sale:refund_request`、`cs_after_sale:refund_adjust`、`cs_compensate`、`cs_stats:view` |
| `after_sale_specialist` | `cs_workbench:view`、`cs_after_sale:review`、`cs_after_sale:refund_request`、`cs_after_sale:disposition`、`cs_evidence:submit` |
| `warehouse_receiver` | `cs_after_sale:receive`、`cs_after_sale:disposition` |
| `cs_analyst` | `cs_workbench:view`、`cs_stats:view`（只读） |

- 调价（`refund_adjust`）与手工退款（`manual_refund`）仅 `cs_supervisor` 且走审批（对齐 Oracle Agent Supervisor）。
- 权限点注册到现有权限体系；BO 菜单 `cs_workbench`（`skip_auto_menu: true` 视现有约定）。

### 6.2 PII

- 顾客手机号 / 地址 / 收货人默认脱敏（如 `138****0000`）；`pii:view` 权限才可看明文；查看明文写审计。
- 导出（CSV / 批量）需 `cs_workbench:export` + 审计；默认不含 PII 明文字段。

### 6.3 审计

- 所有委托动作写 `audit_logs`（`action_code`、`case_id`、`after_sale_id`、`ref`、`actor`、`before/after` 摘要）；case 动作另写 `case_action`（如已有）。
- 禁止工作台直接 UPDATE `sales_orders` / 库存 / 退款表。

---

## 7. 客服工作台（后台 BO）

### 7.1 读模型 `cs_case_view`（可重建、只读）

字段：`case_id / case_no / case_type_code / domain / channel / status / priority / shop_id / assignee / first_response_due_at / first_response_breached / due_at / due_breached / platform_deadline_at / platform_deadline_breached / csat_score / customer_id / customer_name / order_no / order_status / after_sale_type / after_sale_status / return_sub_status / arbitration_status / updated_at`。
构建：`case` + `case_link`（订单 / 售后 / 退货 / 退款）+ `channel_after_sale` + 客户脱敏投影；不双写事实，可整表重建。

### 7.2 队列页（`cs_workbench` 列表）

- 筛选：`domain / case_type / status / priority / shop_id / assignee / sla_breached / keyword（case_no / 订单号 / 售后单号 / 手机号后四位）`。
- 默认排序：`platform_deadline_at ASC NULLS LAST` → `first_response_due_at ASC` → `priority DESC` → `updated_at DESC`。
- 徽标：首响超时、处理超时、平台截止、仲裁中、低分 CSAT（≤2）。
- 批量动作（仅委托类）：分派 / 标记 / 关闭（需 close_code）；平台售后批量同意仅限 `status ∈ {received, processing}`、可退性通过、无仲裁，逐笔独立事务 + 逐条回执。

### 7.3 详情页布局

- 左：`CaseMessageTimeline`（PUBLIC / INTERNAL 切换、回复、回复模板）；顶部状态条 + 动作按钮。
- 右（侧栏 Tab）：**订单**（订单 / 支付 / 履约 / 物流）/ **售后**（`channel_after_sale` + 退货单 + 退款记录 + disposition）/ **证据**（`after_sale_evidence` 列表 + 上传）/ **知识**（按 `case_type.config.kb_category` 匹配的已发布文章 + 反馈）。
- 只读展示；动作按钮按权限 + `allowed_action_codes` 动态显示。

### 7.4 动作矩阵

| 动作 | 权限 | 委托服务 | 审批 | 回执 / 留痕 |
|---|---|---|---|---|
| 回复 / 内部备注 | `cs_case:reply` | `HelpdeskService.reply` | 否 | `case_message` |
| 认领 / 分派 / 转交 | `cs_case:claim` / `assign` | `HelpdeskService` | 否 | `case` 字段 + 审计 |
| 升级 | `cs_case:escalate` | `HelpdeskService.escalate` | 否 | 审计 |
| 代申售后（退货 / 仅退款 / 换货） | `cs_after_sale:submit` | `omni_after_sale_service.create_after_sale`（先 `check_returnable`） | 否 | 售后单号回填 `case_link` |
| 审核同意 / 拒绝平台售后 | `cs_after_sale:review` | `approve_after_sale` / `reject_after_sale` | 否（拒绝需码） | 平台同步 + 审计 |
| 发起退款请求 | `cs_after_sale:refund_request` | `request_refund` → `SalesOrderRefundService` | 超阈需审批 | 退款单号回填 |
| 调整退款金额 | `cs_after_sale:refund_adjust` | `request_refund`（带调整） | **是** | 审批单 + 审计 |
| 手工退款登记 | `cs_after_sale:refund_request` | `SalesOrderRefundService`（manual） | **是** | 退款记录 + 审计 |
| 收货确认 / 验货 / disposition | `cs_after_sale:receive` / `disposition` | `inspect_after_sale` / `assign_disposition` | 否 | 库存过账引用 |
| 上传举证 / 发起协商 | `cs_evidence:submit` | `after_sale_evidence_service` / `open_negotiation` | 否 | `after_sale_evidence` |
| 补偿（发券 / 权益） | `cs_compensate` | 权益 / 券服务（不直写） | 超阈需审批 | 引用 + 审计 |
| 关闭 / 重开 | `cs_case:close` / `reopen` | `HelpdeskService` | 否（关闭需 close_code） | 审计 |

---

## 8. 知识挂接

- `kb_article` 新增分类 `AFTER_SALE`（退换规则、退款时效、平台规则）、`CUSTOMER_SERVICE`（话术、FAQ、SOP）。
- `case_type.config.kb_category` 决定详情侧栏推荐分类（不硬编码）。
- 检索前置过滤沿用 B6：`status=published` + `sensitivity` 允许 + 可见性；`kb_article_feedback` 记录有用 / 无用。
- 售后政策文章与 `order_processing_rule.rule_key` 在正文互相引用（暂不加字段）；规则变更时提示同步文章（P2 自动化）。
- 一期不做 AI 生成 / 向量检索；字段保持 AI 就绪（D-B6-16）。

---

## 9. 分期与任务卡

| 卡 | 期 | 内容 | 涉及文件 | 验收 |
|---|---|---|---|---|
| **T1** | P0 | `check_returnable` + 拒绝码枚举 + `estimate_refund` | `meta/services/omni_after_sale_service.py`、API、单测 | 用例覆盖 §4.1 全部拒绝码；直接查 DB / 调 API 验证 |
| **T2** | P0 | `channel_after_sale` 字段扩展 + 枚举 + disposition 库存约束 + 退款门禁 | `meta/schemas/channel_after_sale.yaml`、迁移（序号顺延）、服务 | 非 ACCEPTED 不回库；未验货退款被拒（除 early refund）；查 DB 验证 |
| **T3** | P0 | `after_sale_evidence` 表 + 服务 + API（协商 / 仲裁 / 申诉） | 新 schema、迁移、服务、路由 | 举证可增查；仅 result 可更新；审计有记录 |
| **T4** | P0 | 平台时限任务化（`platform_deadline_at` / `arbitration_status` → `tasks`）+ 平台消息转 case | `omni_after_sale_service`、`channel_ingest_service` / 适配器 | 任务生成 / 提醒 / 升级可查；不伪造完成 |
| **T5** | P1 | 取消规则（`allow_cancel` / `apply_cancel_fee`）+ 预估退款接入下单取消 | `order_processing_rule` 白名单、`sales_order` 取消路径 | 未发货取消走规则 + 自动退款；有手续费 |
| **T6** | P1 | `case_type.domain` 扩展 + 种子 + `kb_article_category` / `case_link.relation` 扩展 + C-E-4 迁 `CaseService` | 迁移、`case_executors/omni_after_sale.py`、`case_service.py` | 新类型可开单；case 状态由 CaseService 驱动；`audit_logs` 仅投影 |
| **T7** | P1 | 读模型 `cs_case_view` + 工作台列表 / 详情 BO + 前端路由 | 新读模型服务、`meta/business_objects`、`src/views` | 列表 / 详情 / 侧栏可读；重建不双写；G-07 部分闭环 |
| **T8** | P1 | `delegate_action` + 动作矩阵 + 审批阈值 | `case_service.py`、`approval` / `tasks` | 每动作走委托；调价 / 手工退款需审批；审计完整 |
| **T9** | P1 | 批量动作 + 权限角色 / 权限码 + PII 脱敏 / 导出审计 | 权限种子、路由、前端 | 批量逐条回执；无权限 403；PII 脱敏 |
| **T10** | P1 | 知识分类挂接 + 侧栏推荐 + 反馈 | `kb_article` 迁移、工作台 API | 按 `kb_category` 推荐；仅已发布可见 |
| **T11** | P2 | 坐席统计（首响达标 / 解决时长 / CSAT / 按类型店铺坐席） | 读模型 / 报表 | 指标可重建、只读 |
| **T12** | P2 | 回复模板 / 快捷动作 + AI 草稿（引用 + 审批） | `case_type.config.reply_templates`、AI 接口 | 模板可用；AI 带引用且人工确认 |

依赖：T2 依赖 T1（枚举 / 字段）；T7 依赖 T6；T8 依赖 T6；T9 依赖 T8。

---

## 10. 验收与测试点（统一走 `python d:\filework\test.py`）

1. 可退性：每拒绝码 1 正 1 反；可退量 = 已发 − 已退 − 占用。
2. 预估退款：含手续费 / 优惠分摊 / 部分退 / 多行；与执行侧退款金额一致（差异为 0）。
3. Disposition：`ACCEPTED` 回库可查库存流水；其余三种不回库；`REJECTED_WITHOUT_REFUND` 不能退款。
4. 幂等：同平台售后单号重复推送只 1 条；同 `refund_seq` 只 1 笔退款。
5. 工单：`cs_*` 类型可开单、首响 / 解决 SLA 扫描生效、CSAT 可提交。
6. 委托：工作台动作后查事实表确认由领域服务写入；`audit_logs` 有 `action_code`。
7. 审批：调价 / 手工退款 / 超阈未审批不可执行。
8. 时限：`platform_deadline_at` 到点前提醒、到点升级、任务可查。
9. 读模型：重建 `cs_case_view` 后数据一致；无事实表被工作台直接写。
10. 口径：无实时 IM / WebSocket 端点；`case_message` 公开 / 内部可见性正确。

---

## 11. 不变量

- **I-1** `channel_after_sale` 只读镜像，唯一键 `(tenant_id, shop_id, external_after_sale_no)`；不得被内部状态反向覆盖（G-CA-3）。
- **I-2** 平台完成 ≠ 内部完成；冲突不伪造完成（F-E-7）。
- **I-3** 工作台所有写动作必须委托领域服务（O-GEN-3 / C-E-3）；不得直写订单 / 库存 / 退款。
- **I-4** 退款金额以 `SalesOrderRefundService` 与财务单据为准；预估只读。
- **I-5** 未验货不退款（除非 `early_refund_on_first_scan`）；非 `ACCEPTED` 不回补库存。
- **I-6** 不做实时 IM 引擎；不做第二套退货执行引擎；不建 `service_ticket`。
- **I-7** 规则按 `rule_type` 隔离，服务域规则不得命中交易域。
- **I-8** 所有动作留审计；PII 默认脱敏。

---

## 12. 待裁决问题

| # | 问题 | 建议 |
|---|---|---|
| Q1 | 是否接入飞鸽 / 千牛双向会话 | P2 再决；一期只做 `platform_message` 落库 + 转 case |
| Q2 | 一期是否接 AI 客服 | 跟随 D-B6-16：二期做草稿 + 引用 + 人工确认 |
| Q3 | 工作台是独立 BO 还是 case 通用详情加分区 | 独立只读 BO + 委托 API，避免两套 UI 状态 |
| Q4 | 客服工单与 `omni_after_sale` 是否合流 | 分类型、共内核；`channel_after_sale` 来源仍以 `omni_after_sale` 为入口 |
| Q5 | 客服 SLA 是否用 `sla_milestone` | 不混用；沿用 `case.due_at / first_response_due_at` + `scan_sla` |
| Q6 | 调价 / 手工退款审批阈值 | 角色（supervisor）+ 金额比例双层阈值，参数化配置 |
| Q7 | 退货面单 / 取件 | 复用全渠道 §0.25 v0.3 范围，commerce 不重造 |
| Q8 | 评价 / 口碑同步 | 保持 TODOS G-10 P2 |

---

## 13. 关联文档与变更记录

- [research-commerce-after-sales-customer-service-2026-12-17.md](research-commerce-after-sales-customer-service-2026-12-17.md)
- [spec-b2c-ecommerce-module-scope-2026-12-15.md](spec-b2c-ecommerce-module-scope-2026-12-15.md)
- [spec-omnichannel-module-scope-2026-12-15.md](spec-omnichannel-module-scope-2026-12-15.md)
- [spec-hcm-hr-helpdesk-b6-2026-12-14.md](spec-hcm-hr-helpdesk-b6-2026-12-14.md)
- [spec-service-after-sales-2026-12-17.md](spec-service-after-sales-2026-12-17.md)

| 日期 | 变更 |
|---|---|
| 2026-12-17 | 首版：交易域售后 + 客服工作台实施规格（P0/P1/P2 任务卡） |
