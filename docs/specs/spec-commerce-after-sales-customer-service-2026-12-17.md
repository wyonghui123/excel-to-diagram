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

> 已过「单一事实 + 元数据模型驱动」审视（2026-12-17），修订点见 §14。

1. **事实真源**：线上退货 / 换货执行 = `sales_orders(document_category=return/exchange)` + `InventoryPostingService` + `SalesOrderRefundService`；`retail_returns` 仅线下 POS（store/register/shift）退货，线上不写；售后流程真源 = `case` + 既有 case 事件流（`omni_after_sale_service` 的 `STATE_*` / `omni.after_sale.*`）；`channel_after_sale` 仅平台外部字段镜像（G-CA-3）；举证 = 通用 `case_evidence`（文件走 `attachments` + `attachment_links`，可复用于 RMA 申诉 / 质量索赔 / 客服投诉）。
2. **不建**：`after_sale_rule`（复用 `order_processing_rule`）、`service_ticket`（复用 `case` / `case_type`）、`case_action` 之外的委托回执表、IM 引擎、第二套退货执行引擎、`cs_case_view` 物理表。
3. **状态单一事实**：流程状态只在 `case` 事件流；`channel_after_sale.status` 只反映平台上报；**不新增 `return_sub_status` 列**（展示由事件派生）。
4. **处置复用**：库存处置唯一真源 = 既有 `RETURN_DISPOSITIONS`（`restock / inspection / scrap / refurbish / quarantine / return_to_vendor`）+ `DISPOSITION_STOCK_STATUS`；退款门禁看既有 `after_sale_inspected` / `after_sale_early_refund` 事件；**不新建 disposition reason 枚举**。
5. **可退性统一出口**：`check_returnable(...)`，拒绝码为系统码（`AFTER_SALE_*`，锁定），登记 `error_codes` + message catalog；业务拒绝原因走 `enum_type`（extensible）。
6. **预估退款**：`estimate_refund(...)` 纯函数、只读；结果写入既有 `after_sale_prejudge` 事件快照，**不新增镜像列**；执行侧 `request_refund` 仍是金额真值。
7. **规则与参数**：店铺 / 渠道规则 = `order_processing_rule(rule_type='after_sale')`；缺省值走参数注册表 `parameter_reader.read_parameter`（把现有硬编码 `DEFAULT_WINDOW_DAYS=7`、`DEFAULT_PLATFORM_SLA_HOURS=48` 迁为参数码）；优先级 店铺规则 > 参数 > 代码兜底。
8. **动作台账**：复用 `case_action`（`action_code / status / approval_task_id / dedupe_key / amount / reason_code`）作为工作台委托动作唯一台账；`audit_logs` 仅审计。
9. **字典元数据**：业务字典（退货原因、客服拒绝原因、协商结果、close_codes）落 `enum_type` / `enum_value`（`mutability=extensible`），经 `case_type.reason_enum_type_id` 类引用；状态机枚举留 schema inline（locked）。
10. **客服内核复用**：`HelpdeskService` + `case_type.config`；`case_type.domain` 新增 `ecommerce` / `omni`（同步 `case_kernel DOMAIN_WHITELIST`）；新增 4 个 `cs_*` 种子（§2.5）。
11. **时限任务化**：`platform_deadline_at` / 仲裁 → `tasks`；超时沿用既有 `check_platform_sla` 与 `STATE_PLATFORM_OVERDUE`，不另造状态。
12. **读模型**：`cs_case_view` 为查询投影（BO view config + 现有 data permission），**不落表**；性能不足再物化并标 derived 可重建。
13. **权限**：角色 + 权限码走现有权限元数据；PII 沿用既有 `PII_KEY_HINTS` / pii 元数据脱敏口径。
14. **知识**：`kb_article` 复用；`kb_article_category` 增 `AFTER_SALE` / `CUSTOMER_SERVICE`；`case_type.config.kb_category` 映射；仅 `published` + 可见性 + `sensitivity` 前置过滤；一期不接 AI 生成。
15. **元数据登记**：任何新表 / 字段 / 枚举值须过 `sync_schema`、`gen_tenant_tables`、`gen_uid_type_codes`、message catalog、declaration gate、ui view config；`case_link.relation` 复用 `knowledge_article / service_request / work_order`，仅补 `sales_order / channel_after_sale / refund_record`。
16. **口径**：「不做客服 IM」= 不做实时会话引擎；异步 `case_message` + `channel_inbound_event(platform_message)` 落库转 case 属于范围（§1.3）。C-E-4：case 状态由 `CaseService` 驱动，事件流存储沿用现有实现，不新建并行事件表。
17. **落地顺序**：P0 = T1–T4（可退性 / 镜像核对与门禁 / 举证 / 时限任务）；P1 = T5–T10；P2 = 统计 / 模板 / AI / 平台会话。
18. **B2B 适用**：B2B 复用同一底座（`sales_order.sales_channel=b2b`、`contract_id → sales_contract`、`price_list_id`、`payment_term_id`、`customer_account_id`），走「内部发起」路径（无平台镜像）+ 规则 / 审批；退费默认红字（`credit_memo`）；差异仅作为规则条件（`sales_channel / customer_tier / contract_id`）与 RMA / 索赔扩展点，不新建 B2B 售后表 / 引擎 / domain（§1.4）。

---

## 1. 边界与定位

### 1.1 两条线

| 线 | 回答的问题 | 主对象 | 真源 |
|---|---|---|---|
| 售后执行（本文） | 能不能退 / 退多少 / 货收回没有 / 钱怎么退 | 退货单 / 退款 / 处置 / 镜像 `channel_after_sale` | `sales_orders(return/exchange)` + 库存 + 退款 + case 事件流 |
| 客服工作台（本文） | 谁接 / 多久首响 / 看得到单吗 / 能不能代客发起 | `case` / `case_message` / `case_type` / `task` / `kb_article` | 工单 + 消息 + 审计 |
| 服务域售后（另文档） | 保修吗 / 谁修 / 派工 / 备件 / 返修 | `entitlement` / `rma_order` / `work_order` / `work_order_cost` | 见 [spec-service-after-sales-2026-12-17.md](spec-service-after-sales-2026-12-17.md) |

### 1.2 共用底座契约（两份 spec 一致）

| 底座 | 交易域用法 | 服务域用法 | 约束 |
|---|---|---|---|
| 退货 / 退运执行 | `sales_orders(return/exchange)`（`retail_returns` 仅线下 POS） | `rma_order` + `sales_orders(return)`（如需退款） | 互不直写对方单据；只调底座服务 |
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

### 1.4 B2B 售后适用性【决】

- **订单底座已共用**：`sales_order` 有 `sales_channel` 枚举（含 `b2b`）、`contract_id → sales_contract`、`price_list_id`、`payment_term_id`、`customer_account_id / bill_to / ship_to / payer`；不建 B2B 专用订单 / 售后 / 证据表。
- **路径**：B2B 无平台镜像，走「内部发起」`create_after_sale`（`source=internal`）+ `order_processing_rule(rule_type='after_sale')` 条件加 `sales_channel / customer_tier / contract_id` + 审批；退货 / 退运执行复用 `sales_orders(return/exchange)`，需返修 / 授权走服务域 `rma_order`（Spec 2）。
- **退费**：B2B 默认红字 `customer_invoice(credit_memo, reversal_of_invoice_id=原发票)` 或贷记（与 Spec 2 服务退货口径一致），不默认原路退款。
- **专属扩展点（不阻塞一期）**：批量 RMA / 退货授权、批次 / 序列号、让步接收、质量索赔（8D / 责任判定）、rebate 回收、对账单调整——分别落 RMA / 发票 / `rebate_settlement` / QMS，不另建售后引擎。
- **域归属**：售后 / 退货用 `ecommerce` / `omni` 域（`case_type.domain` 扩展同步 `DOMAIN_WHITELIST`）；质量索赔用既有 `quality` 域；不新造 `b2b` domain。
- **边界**：B2B 合同账本（blanket / standing / call-off）在 `docs/TODOS.md` G-10 仍为「未立 spec」，属订单侧缺口，不影响售后复用。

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
| `sales_orders` / `InventoryPostingService` / `SalesOrderRefundService` / `case_action` | 执行与动作底座 | 唯一事实写入方（`retail_returns` 仅线下 POS，线上不用） |

### 2.2 `channel_after_sale`（平台镜像，只存外部事实）

已有字段复用（`external_after_sale_no / after_sale_type / status / platform_deadline_at / arbitration_status / items_mapping / actual_refund_amount / refund_request_ref / internal_*_order_id / 退货物流 / 收货 / 举证` 等；落地前 grep v592 与 schema 核对，已有则只读复用）。

- 只允许平台适配器 / 同步任务回填；内部服务不得反向写平台状态（G-CA-3）。
- 仅补 2 个外键（若缺）：`linked_case_id`（内部售后 case）、`linked_return_order_id`（内部退货单 `sales_orders` return）。
- **不新增** `return_sub_status / return_authorized_at / inspection_result / disposition_reason / disposition_at / disposition_by / negotiation_status / evidence_count / cancel_fee_amount / estimated_refund_amount`：这些是内部执行 / 派生数据，真源分别为 case 事件流、`sales_orders` 退货单、`case_evidence`、`estimate_refund` 返回值（写入既有 `after_sale_prejudge` 快照）。
- 平台完成与内部完成冲突 → `tasks(after_sale_conflict)`，不改写平台字段（F-E-7）。

### 2.3 新增表 `case_evidence`（通用举证元数据，append-only）

> 原 `after_sale_evidence` 泛化为 `case_evidence`：举证不是售后专属，RMA 申诉、质量索赔、客服投诉、平台仲裁 / chargeback 申诉共用同一张表；**文件本体不在本表**，走既有 `attachments` + `attachment_links`（`target_type='case_evidence'`，`link_role` / `visibility` 复用）。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | int PK | |
| `tenant_id` | int | |
| `case_id` | int null | 关联客服 / 售后 case |
| `subject_type` | enum(locked) | 多态主体：`case / channel_after_sale / rma_order / work_order / sales_order / customer_invoice` |
| `subject_id` | int null | 主体 ID（与 `case_id` 至少一个非空） |
| `scene` | enum_type（extensible） | 场景：`after_sale_negotiation / platform_arbitration / platform_appeal / chargeback_appeal / rma_appeal / quality_claim / complaint / inspection` |
| `evidence_type` | enum_type（extensible） | 证据类型：`TEXT / IMAGE / VIDEO / FILE / LOGISTICS_NO / RECEIPT / INSPECTION_REPORT / 8D`（渲染按 value 兜底） |
| `content` | text | 文本说明 / 物流单号 / 凭证号 |
| `submitted_by_type` | enum(locked) | `CUSTOMER / AGENT / PLATFORM / SUPPLIER` |
| `submitted_by_id` | int null | |
| `submitted_at` | datetime | |
| `result` | enum(locked) | `PENDING / ACCEPTED / REJECTED`（仅结果字段可更新） |
| `result_by` / `result_at` | int / datetime null | 判定人与时间 |
| `remark` | string(500) | |
| `created_at` | datetime | |

约束：`case_id` 与 `(subject_type, subject_id)` 至少一个非空；append-only（除 `result` / `result_by` / `result_at` / `remark`）；审计开启；索引 `(case_id)`、`(subject_type, subject_id, scene)`；文件经 `attachment_links` 关联，不设 `file_id` 单列。

### 2.4 字典 / 枚举分层（元数据驱动）

| 层 | 载体 | 取值 / 示例 | 扩展方式 |
|---|---|---|---|
| 状态机枚举（locked） | schema inline enum | `case.status`、`channel_after_sale.status`、`case_evidence.result` 等 | 改代码 + schema |
| 行为绑定枚举（locked） | 代码常量 + schema | 库存处置 `RETURN_DISPOSITIONS` + `DISPOSITION_STOCK_STATUS`（已有）；`after_sale_type`（已有） | 改代码 + schema |
| 业务字典（extensible） | `enum_type` / `enum_value` | 退货原因 `after_sale_return_reason`、客服拒绝原因 `after_sale_reject_reason`、协商结果 `after_sale_negotiation_result`、证据场景 `case_evidence_scene`、证据类型 `case_evidence_type`、关闭码 | 元数据新增，不改代码 |
| 系统错误码（locked） | `error_codes` + message catalog | `check_returnable` 拒绝码 `AFTER_SALE_*`（§4.1）、服务异常码 | 改代码 + 消息目录 |

- 业务字典由 `case_type.reason_enum_type_id` 一类字段引用；`case_type.config.close_codes` 存 enum_value code。
- 不在 Python 里新写与 `enum_type` 并行的常量表（既有 `RETURN_DISPOSITIONS` 等行为枚举除外）。
- 现有 `omni_after_sale_service` 硬编码 `DEFAULT_WINDOW_DAYS=7`、`DEFAULT_PLATFORM_SLA_HOURS=48` 属待清理债，T1 迁为参数码（§4.4）。

### 2.5 `case_type` 枚举与种子

- `case_type.domain` 新增：`ecommerce`、`omni`（现有 `quality/delivery/service/audit/compliance/maintenance/hr/generic` 不变）；schema 注释要求与 `case_kernel DOMAIN_WHITELIST` 同步，两处同改。
- 种子（v5xx 迁移；`config` 键沿用 B6：`first_response_hours / close_after_days / reopen_days / csat_enabled / close_codes / kb_category / reply_templates / work_calendar / allowed_actions`）：

| code | 名称 | domain | first_response_hours | due_days | csat | kb_category | close_codes |
|---|---|---|---|---|---|---|---|
| `cs_inquiry` | 商品 / 订单咨询 | ecommerce | 2 | 1 | true | CUSTOMER_SERVICE | `answered / transferred / no_response` |
| `cs_logistics` | 物流催查 | ecommerce | 2 | 1 | true | CUSTOMER_SERVICE | `resolved / compensated / escalated` |
| `cs_complaint` | 投诉与纠纷 | ecommerce | 1 | 2 | true | AFTER_SALE | `resolved / compensated / escalated` |
| `cs_after_sale_help` | 售后咨询与代申 | ecommerce | 2 | 2 | true | AFTER_SALE | `submitted / guided / refused` |
| `omni_after_sale` | 全渠道售后（已有 v591） | omni | 沿用 | 平台时限 | true | AFTER_SALE | `completed / cancelled / arbitrated` |

- 关闭码（`close_codes`）若作为业务字典管理，种子值写入对应 `enum_type`；不在代码中枚举校验。

### 2.6 其他扩展与元数据登记

- `case_link.relation`（已有：`counterparty_document / finance_document / claim / inventory_txn / service_request / work_order / knowledge_article / other`）：复用 `knowledge_article`、`service_request`、`work_order`；仅新增 `sales_order`、`channel_after_sale`、`refund_record`。
- `kb_article_category` 增 `AFTER_SALE`、`CUSTOMER_SERVICE`（inline enum 改 schema）。
- 业务字典种子：`case_evidence_scene`、`case_evidence_type`（extensible，`enum_type` / `enum_value`）；`case_evidence` 文件经 `attachment_links(target_type='case_evidence')` 关联，不另建文件表。
- `order_processing_rule` `rule_type='after_sale'` 动作白名单（已有 10 个）新增：`allow_cancel`、`apply_cancel_fee`；`allow_return` / `apply_return_fee` 参数扩展（§4.4）；条件白名单补 `sales_channel / customer_tier / contract_id`（B2B，§1.4）。
- **元数据登记清单**（每个新表 / 字段 / 枚举值落地必过）：
  1. schema YAML → `python -m meta.tools.sync_schema`（DDL 同步）；
  2. `python tools/gen_tenant_tables.py`（租户表注册）；
  3. `python tools/gen_uid_type_codes.py`（uid 类型码）；
  4. message catalog（`meta/messages/*.yaml`，新错误码 / 文案）；
  5. declaration gate（`meta/tools/declaration_gate.py`：schema 键 + consumers 登记）；
  6. ui view config（`meta/tools/validate_ui_view_config.py`：新字段展示配置）；
  7. 权限元数据（新权限码 / 角色）。

---

## 3. 状态机

### 3.1 售后流程状态（单一真源 = case 事件流）

既有 `omni_after_sale_service` 状态事件（沿用，不新建并行状态字段）：

```
after_sale_prejudge → after_sale_approved / after_sale_rejected
                         → after_sale_inspected → after_sale_disposition
                         → after_sale_refund_requested → after_sale_early_refund
                         → after_sale_platform_sync / after_sale_platform_overdue
                         → after_sale_chargeback
```

`channel_after_sale.status`（平台上报，8 态）只作镜像参考，不作为内部状态真源：

| 内部事件（真源） | 平台镜像（参考） | 内部单据 |
|---|---|---|
| `after_sale_prejudge` | `received / processing` | 可退性校验 + `estimate_refund` 快照 |
| `after_sale_approved` | `approved` | 生成退货单（`sales_orders` return） |
| `after_sale_inspected` | `returning` | 收货验货（`RETURN_DISPOSITIONS` 映射库存状态） |
| `after_sale_disposition` | `approved / returning` | `InventoryPostingService` 过账 |
| `after_sale_refund_requested` / `after_sale_early_refund` | `refunding` | `SalesOrderRefundService` |
| `after_sale_rejected` | `rejected` | 无下游 |
| `after_sale_platform_sync` 成功 + 内部完成 | `completed` | 回执回填 |
| `after_sale_platform_overdue` | 超时 | `tasks` + 升级 |

规则：
- `completed` 需满足：内部退货 / 退款执行完成 **且** 平台侧同步完成；否则保持 `refunding` 并挂 `task`（F-E-7 不伪造完成）。
- 冲突（平台拒绝但内部已发货 / 平台已退款但内部未退款）→ 不覆盖平台字段，建 `task(after_sale_conflict)` + `audit_logs`。
- 换货：`after_sale_type='exchange'` → 退货单（return）+ 替换单（exchange，`replacement_of_order_id`）+ 差价 credit / debit memo（沿用全渠道 G7）。
- **不新增 `return_sub_status`**：退货在途 / 收货 / 验货进度由事件 + 内部退货单状态派生展示。

### 3.2 `case` 工作流（复用 HelpdeskService）

```
draft → open → in_progress → resolved → closed
                  ↑              │
                  └── reopened ←─┘（reopen_days 内）
任意未关闭态 → cancelled
```

- 动作通过 `case_type.allowed_action_codes` 白名单校验；关闭必须有 `close_code`（`is_close_code_required=true` 时）。
- `omni_after_sale` 类型：C-E-4 迁移后 case 状态由 `CaseService` 驱动；事件流存储沿用现有实现（`audit_logs` / case event），不新建并行事件表。

### 3.3 三段映射（平台态 ↔ 内部执行 ↔ 库存 ↔ 退款）

| 段 | 平台镜像（参考） | 内部事件（真源） | 库存 | 退款 |
|---|---|---|---|---|
| 申请 / 审核 | `received / processing` | `after_sale_prejudge` → `approved / rejected` | — | — |
| 授权 / 在途 | `approved / returning` | `approved` + 退货单创建 | — | — |
| 收货验货 | `returning` | `after_sale_inspected` | 按 `DISPOSITION_STOCK_STATUS` | 未验货不退（`after_sale_early_refund` 例外） |
| 处置 | `approved / returning` | `after_sale_disposition` | `restock`→unrestricted；`scrap`→不回库；其余→inspection/blocked | 验货后且处置已定可退 |
| 退款 | `refunding` | `after_sale_refund_requested` | — | `SalesOrderRefundService`（幂等沿用 `_ledger_by_event_key`） |
| 完成 | `completed` | 平台同步成功 + 内部完成 | — | 回执回填 |

---

## 4. 规则与算法

### 4.1 可退性判定 `check_returnable`【决】

输入：`order_id`、`line_ids[]`、`channel`、`shop_id`、`at`（默认 now）、`request_seq`。
输出：`{ returnable, code, lines: [{line_id, available_qty, returnable, code}] }`。

判定顺序：
1. 订单存在且为销售单，状态 ∈ `{fulfilled, partially_fulfilled}`；否则 `AFTER_SALE_ORDER_NOT_FULFILLED`。
2. 行属于该订单；`available_qty = shipped_qty − returned_qty − reserved_qty`；超量 → `AFTER_SALE_QTY_EXCEEDED`。
3. 不可退：`non_shippable` / `assetable` / 品类禁退 / 标签禁退 → `AFTER_SALE_NON_SHIPPABLE_ITEM` / `AFTER_SALE_ASSETABLE_ITEM` / `AFTER_SALE_LINE_NOT_RETURNABLE`。
4. 附加项绑定：子行（`parent_line_id` 非空）在主行未整行退完时不可单独退 → `AFTER_SALE_ADDON_BUNDLED`。
5. 时间窗：`fulfilled_at + window < at` → `AFTER_SALE_WINDOW_EXPIRED`（`window` 取 §4.4 优先级结果，不硬编码）。
6. 平台限制 → `AFTER_SALE_PLATFORM_NOT_ALLOWED`。
7. 进行中：同行已有未结售后（幂等命中）→ 返回既有单；否则 `AFTER_SALE_ALREADY_IN_PROGRESS`。
8. 仲裁中 → `AFTER_SALE_ARBITRATION_IN_PROGRESS`；已全额退款 → `AFTER_SALE_ALREADY_REFUNDED`；换货不允许 → `AFTER_SALE_EXCHANGE_NOT_ALLOWED`；未发货取消不允许 → `AFTER_SALE_CANCEL_NOT_ALLOWED`。

拒绝码（系统码，locked）：`AFTER_SALE_ORDER_NOT_FULFILLED / AFTER_SALE_LINE_NOT_RETURNABLE / AFTER_SALE_NON_SHIPPABLE_ITEM / AFTER_SALE_ASSETABLE_ITEM / AFTER_SALE_ADDON_BUNDLED / AFTER_SALE_QTY_EXCEEDED / AFTER_SALE_WINDOW_EXPIRED / AFTER_SALE_PLATFORM_NOT_ALLOWED / AFTER_SALE_EXCHANGE_NOT_ALLOWED / AFTER_SALE_ALREADY_REFUNDED / AFTER_SALE_ALREADY_IN_PROGRESS / AFTER_SALE_ARBITRATION_IN_PROGRESS / AFTER_SALE_CANCEL_NOT_ALLOWED`。
- 登记：`meta/core/error_codes.py` + message catalog（每个码一条文案）。
- 与业务字典分离：坐席填写的拒绝原因走 `enum_type` `after_sale_reject_reason`（extensible），不写入系统码枚举。

### 4.2 预估退款 `estimate_refund`【决】

```
line_paid_share   = 行实付金额（行金额 − 优惠分摊 + 税费分摊，按行分摊口径取整到分）
restocking_fee    = apply_return_fee：rate% × line_paid_share，或 fixed，受 min/max 约束；无规则 = 0
line_refundable   = max(0, line_paid_share − already_refunded − restocking_fee)
total_refundable  = Σ line_refundable（按支付方式 / 币种汇总）
```

- 输出 `breakdown`：`lines[]`（`line_id / paid_share / restocking_fee / already_refunded / refundable`）+ `total` + `currency` + `rule_refs[]`。
- **纯函数、只读**；不落新列。需要留痕时写入既有 `after_sale_prejudge` 事件快照；执行侧 `request_refund` 金额为准。
- 多支付方式：按支付占比分摊（原路退）；混合币种 / 应退 > 应扣时转手工退款（§4.5）。

### 4.3 处置与库存（复用既有枚举）【决】

- 库存处置唯一真源 = 既有 `RETURN_DISPOSITIONS`：`restock / inspection / scrap / refurbish / quarantine / return_to_vendor`；库存状态映射 = `DISPOSITION_STOCK_STATUS`（不在别处复制映射）：
  - `restock` → `unrestricted`（回库可售）
  - `inspection / refurbish / quarantine` → `inspection`
  - `return_to_vendor` → `blocked`
  - `scrap` → 不回库（`None`）
- 验货沿用 `inspect_after_sale`（sellable / defective / hold 数量 + `defective_disposition ∈ {scrap, inspection}`），事件 `after_sale_inspected`。
- 退款门禁：`require_inspection=true` 时须已有 `after_sale_inspected` 且处置已定；`early_refund_on_first_scan=true` 允许 `after_sale_early_refund` 先退，验货后差异进 `task`。
- 拒绝 / 部分拒绝：`after_sale_rejected` 事件 + 业务字典 `after_sale_reject_reason`；**不新建 disposition reason 枚举**。
- 重复处置：只允许一次终态处置；修正走审批 + 审计，不覆盖历史。

### 4.4 规则与参数（单一真源与优先级）【决】

- 店铺 / 渠道规则：`order_processing_rule(rule_type='after_sale')`，命中写 `rule_hit_log`。
- 缺省参数：`parameter_reader.read_parameter(data_source, code, default)` 参数注册表；现有硬编码迁移：

| 参数码 | 默认 | 替代现有硬编码 |
|---|---|---|
| `after_sale.window_days` | 7 | `DEFAULT_WINDOW_DAYS` |
| `after_sale.platform_sla_hours` | 48 | `DEFAULT_PLATFORM_SLA_HOURS` |
| `after_sale.platform_warn_hours` | 12 | 新增 |
| `after_sale.refund_approval_amount` | 配置 | 超阈审批 |
| `after_sale.cancel_fee_rate` / `after_sale.cancel_fee_fixed` | 0 | 取消手续费 |

- 优先级：店铺 / 渠道 `order_processing_rule` > 参数注册表 > 代码兜底；禁止在业务分支再写一份阈值。
- 动作白名单：已有 10 个（`allow_return / deny_return / route_return_location / refund_mode / require_inspection / allow_exchange / apply_return_fee / chargeback_deduction / early_refund_on_first_scan / assign_disposition`）+ 新增 `allow_cancel / apply_cancel_fee`；`allow_return` 支持 `window_days / exclude_categories / exclude_tags`；`apply_return_fee` 支持 `rate / fixed / min / max`（费类复用 `RETURN_FEE_TYPES`：`restocking / return_shipping / manual`）。
- 规则按 `rule_type` 隔离，服务域规则不得命中交易域。

### 4.5 退款与审批（复用 `case_action` 台账）【决】

- 退款模式沿用 `refund_mode`：`original` / `offline` / `manual`。
- 触发审批：`refund_adjust`、`manual_refund`、`refund_amount > after_sale.refund_approval_amount` → 建 `case_action(status=approval_pending, approval_task_id=...)`；通过后 `executing → executed / failed`。
- 执行方：`SalesOrderRefundService`；回执回填 `channel_after_sale.refund_request_ref` 与 `case_action` 结果。
- 幂等：沿用 `_ledger_by_event_key`；`case_action.dedupe_key` 唯一；重复请求返回既有动作行。
- 不新建委托回执表；`audit_logs` 只记审计，不承担幂等 / 审批关联。

### 4.6 时限与仲裁（复用既有 SLA 扫描）【决】

- 既有 `check_platform_sla` / `STATE_PLATFORM_OVERDUE` 保留；补 `tasks`（kind `after_sale_deadline` / `after_sale_arbitration`，`due_at` 来自 `platform_deadline_at`，提前量 `after_sale.platform_warn_hours`），超时升级并记 `audit_logs`。
- 平台消息 `platform_message` → 一键转 `case`（`source=platform_message`），`channel + external_message_id` 幂等。
- 协商 / 仲裁：平台事实看 `channel_after_sale.arbitration_status`，内部动作走 case 事件，不新增 `negotiation_status` 列；举证写 `case_evidence`（`scene=platform_arbitration / platform_appeal`）；拒绝 / 超时必须带业务字典原因。
- 平台时限数值来自参数 / 平台配置，代码不写死。

---

## 5. 接口清单

### 5.1 服务层（`meta/services/`）

| 方法 | 服务 | 说明 |
|---|---|---|
| `check_returnable(order_id, line_ids, channel, shop_id, at)` | `omni_after_sale_service` | 可退性（新，系统码见 §4.1） |
| `estimate_refund(order_id, lines, channel, shop_id)` | 同上 | 预估退款（新，纯函数） |
| `create_after_sale(payload, actor)` | 同上（已有） | 入口统一：入口策略 + 幂等键 |
| `approve_after_sale / reject_after_sale` | 同上（已有） | 审核（拒绝必带业务字典原因） |
| `inspect_after_sale / assign_disposition` | 同上（已有） | 验货 / 处置（复用 `RETURN_DISPOSITIONS` + 库存过账） |
| `request_refund / early_refund_on_first_scan` | 同上（已有） | 退款（门禁 + 幂等） |
| `record_platform_sync / check_platform_sla` | 同上（已有） | 平台回填 / SLA（补建 task，不另造状态） |
| `submit_evidence / list_evidence / set_result` | `case_evidence_service`（新，通用；RMA / 索赔 / 投诉共用） | 通用举证元数据（文件走 `attachment_links`） |
| `record_negotiation_event` | `omni_after_sale_service` | 协商 / 仲裁内部动作写 case 事件 + 举证，不新增状态列 |
| `propose_case_action / execute_case_action` | `case_action` 服务（已有则复用；缺则补薄服务） | 工作台委托动作统一台账（`case_action`，不另建表） |
| `open_ticket / reply / claim / assign / escalate / resolve / close / reopen / submit_csat / scan_sla` | `HelpdeskService`（已有） | 工单内核 |

### 5.2 HTTP（前缀沿用现有路由风格）

- 售后：`GET /api/v1/omni/after-sales/returnable`、`POST /api/v1/omni/after-sales/estimate-refund`、`GET/POST /api/v1/omni/after-sales`、`GET /api/v1/omni/after-sales/{id}`、`POST /api/v1/omni/after-sales/{id}/{approve|reject|inspect|disposition|refund|early-refund|platform-sync|platform-sla}`、`GET/POST /api/v1/omni/after-sales/{id}/evidence`、`POST /api/v1/omni/after-sales/{id}/negotiation`。
- 工作台：`GET /api/v1/cs/workbench/cases`（查询投影列表）、`GET /api/v1/cs/workbench/cases/{id}`（详情 + 侧栏）、`POST /api/v1/cs/workbench/cases/{id}/actions/{action}`（写 `case_action`）、`POST /api/v1/cs/workbench/cases/{id}/batch`（批量，逐条回执）。
- 复用：`/api/v1/helpdesk/*`、`/api/v1/self/help/*`。

### 5.3 幂等键（全部落在既有唯一约束 / 台账，不另造）

- 售后单：`platform_after_sale_no`（平台来源）或 `(order_id, line_id, request_seq)`（内部发起）。
- 退款：沿用 `_ledger_by_event_key`（事件键）。
- 委托动作：`case_action.dedupe_key`（唯一）。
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
- 权限码 / 角色 / BO 菜单走现有权限元数据注册（不在代码里硬编码角色判断）；菜单 `cs_workbench`（`skip_auto_menu: true` 视现有约定）。

### 6.2 PII

- 沿用既有 pii 元数据 + `PII_KEY_HINTS`（`address / phone / mobile / contact_name / receiver_name / id_card`）：默认脱敏；`pii:view` 权限才可看明文；查看明文写审计。
- 导出（CSV / 批量）需 `cs_workbench:export` + 审计；默认不含 PII 明文字段。

### 6.3 审计

- 所有委托动作写 `audit_logs`（`action_code`、`case_id`、`after_sale_id`、`ref`、`actor`、`before/after` 摘要）；case 动作另写 `case_action`（如已有）。
- 禁止工作台直接 UPDATE `sales_orders` / 库存 / 退款表。

---

## 7. 客服工作台（后台 BO）

### 7.1 读模型 `cs_case_view`（查询投影，不落表）

字段：`case_id / case_no / case_type_code / domain / channel / status / priority / shop_id / assignee / first_response_due_at / first_response_breached / due_at / due_breached / platform_deadline_at / platform_deadline_breached / csat_score / customer_id / customer_name / order_no / order_status / after_sale_type / after_sale_status / arbitration_status / updated_at`。
- 投影来源：`case` + `case_link`（订单 / 售后 / 退款）+ `channel_after_sale`（仅平台字段）+ 客户脱敏投影；**不建物理表、不双写**。
- 实现：BO 查询 / view config（`meta/tools/validate_ui_view_config.py` 校验）+ 现有 data permission（组织 / 店铺范围）；`first_response_breached` 等派生列在查询表达式中计算。
- 若性能不足需物化：单独裁决，标注 derived、可重建、禁止作为写入源。
- 退货在途 / 收货 / 验货展示由 case 事件派生（无 `return_sub_status` 列）。

### 7.2 队列页（`cs_workbench` 列表）

- 筛选：`domain / case_type / status / priority / shop_id / assignee / sla_breached / keyword（case_no / 订单号 / 售后单号 / 手机号后四位）`。
- 默认排序：`platform_deadline_at ASC NULLS LAST` → `first_response_due_at ASC` → `priority DESC` → `updated_at DESC`。
- 徽标：首响超时、处理超时、平台截止、仲裁中、低分 CSAT（≤2）。
- 批量动作（仅委托类）：分派 / 标记 / 关闭（需 close_code）；平台售后批量同意仅限 `status ∈ {received, processing}`、可退性通过、无仲裁，逐笔独立事务 + 逐条回执。

### 7.3 详情页布局

- 左：`CaseMessageTimeline`（PUBLIC / INTERNAL 切换、回复、回复模板）；顶部状态条 + 动作按钮。
- 右（侧栏 Tab）：**订单**（订单 / 支付 / 履约 / 物流）/ **售后**（`channel_after_sale` + 退货单 + 退款记录 + disposition）/ **证据**（`case_evidence` 列表 + 上传，文件走 `attachment_links`）/ **知识**（按 `case_type.config.kb_category` 匹配的已发布文章 + 反馈）。
- 只读展示；动作按钮按权限 + `allowed_action_codes` 动态显示。

### 7.4 动作矩阵

| 动作 | 权限 | 委托服务 | 审批（`case_action.approval_task_id`） | 台账 / 留痕 |
|---|---|---|---|---|
| 回复 / 内部备注 | `cs_case:reply` | `HelpdeskService.reply` | 否 | `case_message` |
| 认领 / 分派 / 转交 | `cs_case:claim` / `assign` | `HelpdeskService` | 否 | `case` 字段 + 审计 |
| 升级 | `cs_case:escalate` | `HelpdeskService.escalate` | 否 | 审计 |
| 代申售后（退货 / 仅退款 / 换货） | `cs_after_sale:submit` | `create_after_sale`（先 `check_returnable`） | 否 | `case_action` + `case_link` |
| 审核同意 / 拒绝平台售后 | `cs_after_sale:review` | `approve_after_sale` / `reject_after_sale` | 否（拒绝带业务字典原因） | `case_action` + 事件 |
| 发起退款请求 | `cs_after_sale:refund_request` | `request_refund` → `SalesOrderRefundService` | 超阈（`after_sale.refund_approval_amount`） | `case_action` + `refund_request_ref` |
| 调整退款金额 | `cs_after_sale:refund_adjust` | `request_refund`（带调整） | **是** | `case_action`（approval_task_id） |
| 手工退款登记 | `cs_after_sale:refund_request` | `SalesOrderRefundService`（manual） | **是** | `case_action` + 退款记录 |
| 收货确认 / 验货 / 处置 | `cs_after_sale:receive` / `disposition` | `inspect_after_sale` / `assign_disposition`（复用 `RETURN_DISPOSITIONS`） | 否 | `case_action` + 库存过账引用 |
| 上传举证 / 发起协商 | `cs_evidence:submit` | `case_evidence_service` / `record_negotiation_event` | 否 | `case_evidence` + case 事件 |
| 补偿（发券 / 权益） | `cs_compensate` | 权益 / 券服务（不直写） | 超阈需审批 | `case_action` + 引用 |
| 关闭 / 重开 | `cs_case:close` / `reopen` | `HelpdeskService` | 否（关闭需 close_code） | `case_action` + 审计 |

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
| **T1** | P0 | `check_returnable` + 系统拒绝码 + `estimate_refund`；`DEFAULT_WINDOW_DAYS` / `DEFAULT_PLATFORM_SLA_HOURS` 迁参数码；错误码 / message catalog 登记 | `omni_after_sale_service.py`、参数元数据、`error_codes` / messages、API、单测 | §4.1 全部拒绝码用例；窗口 / SLA 可参数覆盖；错误码有文案 |
| **T2** | P0 | 镜像核对：只补 `linked_case_id` / `linked_return_order_id`（若缺），不扩内部字段；退款门禁复用 `after_sale_inspected` / `after_sale_early_refund`；处置复用 `RETURN_DISPOSITIONS` + `DISPOSITION_STOCK_STATUS`；核对线上路径不写 `retail_returns` | `channel_after_sale.yaml`、迁移、服务 | 镜像无内部状态列；`scrap` 不回库；未验货退款被拒；元数据登记完成 |
| **T3** | P0 | `case_evidence` 表 + 通用服务 + API（协商 / 仲裁 / 申诉 / 投诉，RMA / 质量索赔复用） | 新 schema、迁移、服务、路由、七项元数据登记 | 多态 subject 可增查；文件经 `attachment_links`；仅 result 可更新；审计有记录 |
| **T4** | P0 | 时限任务化（`platform_deadline_at` / 仲裁 → `tasks`，复用 `check_platform_sla` / `STATE_PLATFORM_OVERDUE`）+ 平台消息转 case | `omni_after_sale_service`、`channel_ingest_service` / 适配器 | 任务生成 / 提醒 / 升级可查；不伪造完成 |
| **T5** | P1 | 取消规则（`allow_cancel` / `apply_cancel_fee`）+ 预估退款接入下单取消 + 参数码 | `order_processing_rule` 白名单、`sales_order` 取消路径 | 未发货取消走规则 + 自动退款；有手续费 |
| **T6** | P1 | `case_type.domain` 扩展（同步 `DOMAIN_WHITELIST`）+ 种子 + `kb_article_category` / `case_link.relation` 扩展 + 业务字典 `enum_type` 种子 + C-E-4 迁 `CaseService` | 迁移、`case_executors/omni_after_sale.py`、`case_service.py` | 新类型可开单；字典元数据可扩；case 状态由 CaseService 驱动 |
| **T7** | P1 | `cs_case_view` 查询投影（BO view config + data permission，不落表）+ 工作台列表 / 详情 BO + 前端路由 | BO 配置、`meta/business_objects`、`src/views` | 列表 / 详情 / 侧栏可读；无物理读模型表；G-07 部分闭环 |
| **T8** | P1 | 复用 `case_action` 台账 + 动作矩阵 + 审批阈值参数化 | `case_action` 服务 / `case_service.py`、`approval` / `tasks` | 每动作落 `case_action`；调价 / 手工退款需审批；`dedupe_key` 幂等 |
| **T9** | P1 | 批量动作 + 权限元数据（角色 / 权限码）+ PII 脱敏 / 导出审计 | 权限元数据、路由、前端 | 批量逐条回执；无权限 403；PII 脱敏 |
| **T10** | P1 | 知识分类挂接 + 侧栏推荐 + 反馈 | `kb_article` 迁移、工作台 API | 按 `kb_category` 推荐；仅已发布可见 |
| **T11** | P2 | 坐席统计（首响达标 / 解决时长 / CSAT / 按类型店铺坐席） | 查询投影 / 报表 | 指标可重建、只读 |
| **T12** | P2 | 回复模板 / 快捷动作 + AI 草稿（引用 + 审批） | `case_type.config.reply_templates`、AI 接口 | 模板可用；AI 带引用且人工确认 |

依赖：T2 依赖 T1；T3 可并行；T7 依赖 T6；T8 依赖 T6；T9 依赖 T8。所有 schema 改动卡必须附 §2.6 七项元数据登记。

---

## 10. 验收与测试点（统一走 `python d:\filework\test.py`）

1. 可退性：每拒绝码 1 正 1 反；可退量 = 已发 − 已退 − 占用；拒绝码有 message catalog 文案。
2. 预估退款：含手续费 / 优惠分摊 / 部分退 / 多行；与执行侧退款金额一致（差异为 0）；不留新列。
3. Disposition：`restock` 回库可查库存流水；`inspection / refurbish / quarantine` 进 inspection；`return_to_vendor` 进 blocked；`scrap` 不回库；`DISPOSITION_STOCK_STATUS` 唯一映射。
4. 幂等：同平台售后单号重复推送只 1 条；同事件键只 1 笔退款；同 `case_action.dedupe_key` 只 1 条动作。
5. 工单：`cs_*` 类型可开单、首响 / 解决 SLA 扫描生效、CSAT 可提交。
6. 委托：工作台动作后查事实表确认由领域服务写入；`case_action` 有动作行、`audit_logs` 有审计。
7. 审批：调价 / 手工退款 / 超阈未审批不可执行（`case_action.status=approval_pending`）。
8. 时限：`platform_deadline_at` 到点前提醒、到点升级、任务可查；阈值可由参数覆盖。
9. 投影：`cs_case_view` 查询结果与事实一致；无物理读模型表；无事实表被工作台直接写。
10. 口径：无实时 IM / WebSocket 端点；`case_message` 公开 / 内部可见性正确；镜像表无内部状态列。

---

## 11. 不变量

- **I-1** `channel_after_sale` 只存外部事实，唯一键 `(tenant_id, shop_id, external_after_sale_no)`；内部 / 派生字段不进镜像（G-CA-3）。
- **I-2** 平台完成 ≠ 内部完成；冲突不伪造完成（F-E-7）。
- **I-3** 工作台所有写动作必须委托领域服务（O-GEN-3 / C-E-3）；不得直写订单 / 库存 / 退款。
- **I-4** 退款金额以 `SalesOrderRefundService` 与财务单据为准；`estimate_refund` 纯函数只读。
- **I-5** 未验货不退款（除非 `early_refund_on_first_scan`）；库存状态只按 `DISPOSITION_STOCK_STATUS` 映射。
- **I-6** 不做实时 IM 引擎；不做第二套退货执行引擎；线上退货写 `sales_orders`，不写 `retail_returns`（线下 POS）。
- **I-7** 规则按 `rule_type` 隔离，服务域规则不得命中交易域。
- **I-8** 所有动作留审计；PII 沿用 `PII_KEY_HINTS` 脱敏。
- **I-9** 流程状态唯一真源 = `case` 事件流（`after_sale_*` 事件）；不新增 `return_sub_status` / `negotiation_status` / disposition reason 枚举。
- **I-10** 处置枚举唯一真源 = `RETURN_DISPOSITIONS`；费类唯一真源 = `RETURN_FEE_TYPES`。
- **I-11** 委托动作台账唯一真源 = `case_action`（`dedupe_key` 幂等、`approval_task_id` 关联审批）；不另建回执表。
- **I-12** 阈值 / 窗口 / SLA 数值唯一真源 = 规则或参数注册表（`parameter_reader`）；业务代码不写死数字。
- **I-13** 字典分层：状态机 / 行为绑定枚举 locked inline；业务字典 extensible `enum_type`；系统码进 `error_codes` + message catalog。
- **I-14** `cs_case_view` 为查询投影，不落表、不双写。
- **I-15** 引用单向：下游持 source ref（`case_link` / `sales_order` / `case_action`），镜像与 case 不反向存下游明细状态。
- **I-16** 举证唯一真源 = `case_evidence` 元数据 + `attachment_links(target_type='case_evidence')` 文件链接；不建售后 / RMA / 索赔专属举证表，不在业务表存文件本体。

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
| Q9 | 线上路径是否仍调用 `_create_retail_return` | 落地前 grep 核对；线上一律写 `sales_orders(return/exchange)`，`retail_returns` 仅线下 POS |
| Q10 | 现有 `case_action` 服务是否可直接复用 | 先查 `meta/services` 既有实现；缺则补薄封装，不建新表 |
| Q11 | `case_evidence_scene / case_evidence_type` 种子范围 | 先按 §2.3 初始值建 extensible 字典；RMA / 质量索赔 / 考勤等场景按需加值，不改代码 |
| Q12 | B2B 质量索赔（8D / 责任判定）归属 | 走既有 `quality` 域 + `case_evidence(scene=quality_claim)`；售后只做退货 / 退费，不新建 QMS |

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
| 2026-12-17 | 「单一事实 + 元数据模型驱动」审视修订：镜像不扩内部字段；线上退货真源改 `sales_orders`；复用 `RETURN_DISPOSITIONS` / `case_action` / case 事件流；阈值迁 `parameter_reader`；字典分层与七项元数据登记；读模型改查询投影；新增 I-9..I-15 |
| 2026-12-17 | 证据通用化：`after_sale_evidence` → `case_evidence`（多态 subject、`scene` / `evidence_type` 走 extensible `enum_type`、文件走 `attachment_links`、通用 `case_evidence_service`）；补 B2B 售后适用性（§1.4）与规则条件扩展点；新增 I-16、Q11/Q12、R12/R13 |

---

## 14. 审视修订点（单一事实 + 元数据模型驱动）

| # | 原稿问题 | 修订 |
|---|---|---|
| R1 | 镜像表 `channel_after_sale` 混入 `return_sub_status / inspection_result / disposition_reason / disposition_at / negotiation_status / cancel_fee_amount / evidence_count / estimated_refund_amount` | 镜像只存外部事实；仅补 `linked_case_id / linked_return_order_id`；内部状态走 case 事件与执行单据 |
| R2 | 线上退货底座写 `retail_returns` | `retail_returns` 为线下 POS 表；线上执行真源 = `sales_orders`（return / exchange），库存走 `InventoryPostingService` |
| R3 | 新造 `after_sale_disposition_reason`（ACCEPTED 等）、`return_sub_status`、`negotiation_status` | 复用 `RETURN_DISPOSITIONS` / `DISPOSITION_STOCK_STATUS` / `RETURN_FEE_TYPES` / `STATE_*` 事件；拒绝原因走 `enum_type` `after_sale_reject_reason`（extensible） |
| R4 | `delegate_action` 新回执表 / 仅 `audit_logs` | 复用 `case_action`（`status` 生命周期、`approval_task_id`、`dedupe_key`） |
| R5 | `DEFAULT_WINDOW_DAYS=7` / `DEFAULT_PLATFORM_SLA_HOURS=48` 仍硬编码 | 迁参数码 `after_sale.window_days` / `after_sale.platform_sla_hours` / `after_sale.platform_warn_hours`，统一 `parameter_reader.read_parameter`；优先级：规则 > 参数 > 兜底 |
| R6 | 拒绝码无前缀、未登记 message catalog | 系统码统一 `AFTER_SALE_*`，登记 `error_codes` + message catalog；与业务字典分离 |
| R7 | `cs_case_view` 易被理解为落表 | 改为 BO 查询投影 + view config + data permission，不落表 |
| R8 | `case_link.relation` 新值写 `kb_article` / `retail_return` | 复用既有 `knowledge_article / service_request / work_order`；仅补 `sales_order / channel_after_sale / refund_record` |
| R9 | 未写元数据登记步骤 | 补 6 项登记清单（sync_schema / gen_tenant_tables / gen_uid_type_codes / message catalog / declaration gate / ui view config） |
| R10 | 字典与状态枚举混写 | 四层分层：状态机 / 行为绑定 locked inline、业务字典 extensible `enum_type`、系统码 `error_codes` + message catalog |
| R11 | `case_type.domain` 扩展未提同步点 | 明确同步 `case_kernel DOMAIN_WHITELIST`；`close_codes` 进 `enum_type` |
| R12 | `after_sale_evidence` 仅售后专用、`phase` / `evidence_type` 写死 locked、`file_id` 单列 | 泛化 `case_evidence`：多态 `subject_type/subject_id`（与 `case_id` 二选一）+ `scene` / `evidence_type` extensible `enum_type`；文件走 `attachments` + `attachment_links(target_type='case_evidence')`；`result` locked；通用 `case_evidence_service` |
| R13 | 未说明 B2B 适用性 | §1.4：复用 `sales_order(sales_channel=b2b)` + `sales_contract` / `price_list` / `payment_term`，内部发起路径，红字优先，规则条件扩展 `sales_channel / customer_tier / contract_id`，不建 B2B 专属售后表 / domain |
