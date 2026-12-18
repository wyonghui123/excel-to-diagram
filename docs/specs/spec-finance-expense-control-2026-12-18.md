# 财务费控与差旅费用管理（Expense Control / T&E）实施规格

> 日期：2026-12-18 ｜ 状态：Draft v1.2（实施级，已过单一事实 + 元数据模型驱动审视）
> 对标：Oracle Fusion Cloud ERP — Expenses（26B）+ SAP Concur（2026）+ Coupa / Navan / Expensify + 国内头部（合思/分贝通/汇联易/每刻/用友/金蝶）
> 上游：本轮调研结论（详见 §15 来源）；平台既有底座：员工/组织/项目/币种/附件/审批
> 范围：费用政策与差标、事前申请与预算、报销单与明细、费用分摊、合规与审计发现、AI 辅助审核、票据查验、付款指令、预支核销、公司卡流水（P1 起）
> 非目标：不做差旅预订/GDS/TMC 引擎；不重建 AP/GL/发票/预算引擎；不建第二套审批、附件、汇率或组织体系。

---

## 0. 实现契约摘要（≤50 行）

1. **单一聚合根**：`expense_claim` 聚合 `expense_claim_line`、`expense_claim_allocation`、`expense_compliance_finding`、`expense_payment`；`expense_claim.status` 是业务状态唯一真源，`tasks(type='approval')` 只做审批动作执行与候选记录。
2. **复用优先**：员工/组织→`employee`/`org`；项目→`project`/`project_task`；币种汇率→`currency`/`currency_rate`；票据原件与 OCR→`attachments`+`attachment_links`+`attachment_extraction`；审批→既有 `approval` 元数据 + `ApprovalTaskService`；审计流水→`audit_logs`；单号→`number_sequence`。
3. **新增 15 张表**：`expense_category`、`expense_policy`、`expense_policy_rule`、`expense_request`、`expense_advance`、`expense_advance_application`、`expense_claim`、`expense_claim_line`、`expense_claim_allocation`、`expense_compliance_finding`、`expense_corporate_card`、`expense_card_transaction`、`expense_payment`、`expense_budget`、`expense_document_verification`；全部 `tenancy: tenant`。
4. **资金性质真源**：每条 line 必须有 `funding_source ∈ employee_personal / corporate_card / corporate_paid`；`employee_personal` 才进入员工报销，`corporate_card` 只形成发卡行应付，`corporate_paid` 只做费用确认/分摊，不产生付款。
5. **金额真源**：行输入 `original_amount` 与 `quantity/unit_rate` 二选一由服务归一并拒绝冲突；`claim_amount` 由服务折算派生；`approved_amount` 是唯一可付金额真源；`short_paid_amount = claim_amount - approved_amount` 派生，禁止独立输入。
6. **汇总为派生缓存**：`expense_claim` 的 `total_claimed/approved/short_paid/employee_payable/card_issuer_payable/corporate_paid/advance_applied/net_payable/total_paid` 全部由 `expense_service.recalculate_claim_totals` 从 line/finding/payment/application 派生，禁止手输与绕过重算。
7. **政策真源**：`expense_policy` + `expense_policy_rule` 是配置真源；提交时唯一快照写 `expense_claim.policy_snapshot`，line/finding 只引用该快照，后续改政策不影响历史判定。
8. **发现真源**：`expense_compliance_finding` 是合规/审计判定真源；`line.policy_status`、`receipt_status`、`receipt_waived` 与 claim 审计门禁均为 projection，禁止直接改；finding 幂等键 `(tenant_id, claim_id, line_id, policy_rule_id, finding_code)`（单据级/非规则级用 0 占位）。
9. **严重度与审计动作**：`severity ∈ warn / block / short_pay / audit`；`block` 拒绝提交；`short_pay` 只在审计阶段写 line `approved_amount`，审计动作写 finding + `audit_logs`，不物理删行。
10. **状态机（claim）**：`draft → submitted → pending_approval → audit_pending → approved → ready_for_payment → paid → closed`，旁路 `returned / rejected / withdrawn / cancelled`；无应付金额（净应付与卡应付均为 0）由 `approved` 直接 `paid`（无付款记录）。
11. **AI 辅助不越权**：OCR/LLM/AI 只产生建议、finding（`source=ai`，带 `confidence/evidence`）或 draft 草稿；`automation_mode=suggest|half_auto|full_auto` 仅在命中允许条件（低风险、置信度阈值、抽检）时推进状态，所有自动决策写 `audit_logs` 并可回滚审计。
12. **预算/差标前置**：`expense_budget` 只存预算定义；已用/占用金额从已通过/在途申请与报销单动态聚合，禁止存 `used_amount` 双真源；超标产生 `budget_exceeded` finding，严重度 `block` 时在申请/提交前拦截。
13. **票据与发票查验**：票据本体在附件域；验真/查重/归档结果唯一真源为 `expense_document_verification`；`receipt_required/receipt_status` 是派生态，不允许多人手工改同一结论。
14. **分摊唯一口径**：`expense_claim_allocation.allocated_amount` 为分摊金额唯一真源，行级分摊合计必须等于行 `approved_amount`；无分摊时服务按行 `project_id/project_task_id`（无项目则 `claim.org_id`）自动生成 100% 默认分摊（单一实现，不留二选一）。
15. **多币种**：`claim.currency_id` 为本位/结算币种；行按 `expense_date` 取 `currency_rate` 有效汇率；缺汇率按参数 `expense.fx.missing_policy` 生成 `fx_missing`（默认 block）；折算统一 `ROUND_HALF_UP`。
16. **付款解耦**：`expense_payment`（`payee_type=employee|card_issuer`）是付款指令/回执唯一载体；员工净付=`employee_payable_amount - advance_applied_amount`，卡应付=`card_issuer_payable_amount`；无 AP/GL 表。
17. **预支核销**：余额只经 `expense_advance_application` 核销；核销额 ≤ 预支未核销余额且 ≤ 员工净应付；`advance.settled/outstanding` 由 `expense_advance_service` 派生。
18. **公司卡**：`expense_card_transaction` 按 `(provider, transaction_ref)` 幂等；`matched_line_id` 唯一认领；个人消费标记 `is_personal_expense=1` 且 `funding_source=corporate_card` 不计员工报销。
19. **权限/分层**：权限码见 §6.10；新增 D14 域（`^expense_`，schema `^expense_`）+ L1 模块 + prefix `expense` 登记；本人/主管/审计/财务数据范围在服务层过滤。
20. **分期**：P0 = 政策/报销/明细/合规/分摊/付款指令（T1–T8）；P1 = 申请/预支/公司卡/预算差标/发票查验/AI 审核与助手（T9–T15）；P2 = 差旅预订、AP/GL、完整预算与自动审计 Agent（另立规格）。

---

## 1. 背景、对标与设计取舍

### 1.1 头部产品结论（2026）

| 维度 | Oracle Fusion Expenses（26B） | SAP Concur（2026） |
|---|---|---|
| 定位 | Fusion Cloud ERP Financials 内嵌费控；强在 AP/Payments/GL/Projects/HCM 原生一体 | 独立云端 T&E / Connected Spend 平台；Expense + Travel + Invoice + Request 一体 |
| 核心对象 | Expense Report / Item / Policy / Corporate Card / Cash Advance / Travel Authorization / Audit / Payment Request / Accounting Distribution | Expense Report / Entry / Expense Type / Receipt / Request / Trip / Invoice / Audit / Allocation / Card Transaction |
| 审批与审计 | 经理审批 → 费用审计员审计（complete/reject/return/warn/waive receipt/short pay/release hold）→ Payables 付款请求 → Payments 支付 → GL 过账 | 审批 + Intelligent Audit/Verify：票据四要素校验、跨单重复检测、AI 政策库、异常解释；Prompt/提前检查 |
| AI 方向 | Expenses Agent（GA）：邮件转票据 → 提取 → 匹配卡流水 → 校验政策 → 触发报销 → 异常追问；另有 Payables/Ledger/Payments Agent | Joule + Agents：Expense Automation Agent（自动建报销单/填字段）、Receipt Analysis Agent、Pre-Submit Audit Agent、Expense Report Validation Agent、Booking Agent、Policy Navigator、Control Center；Joule 嵌入 Microsoft 365；自然语言建审计规则 |
| 关键启示 | 财务闭环、审计动作、付款与核算解耦 | 统一支出入口、票据/卡匹配、提交前校验、AI 处理例外 |

### 1.2 本文取舍

1. **学 Concur 的体验与入口**：报销单一入口聚合票据/卡流水/明细；提交前合规校验；AI 只做草稿与例外提示，不绕过审批。
2. **学 Fusion 的财务闭环与控制**：政策快照、审计发现、少付/豁免、付款指令与核算边界分离。
3. **贴合本平台**：元数据 YAML 驱动、复用既有审批/附件/组织/项目/币种；平台尚无 COA、成本中心、AP/GL、完整预算、差旅预订与电子档案域，全部以扩展字段 + 事件/适配层隔离，不伪造对象。
4. **元数据模型驱动（v1.2 强化）**：15 张表全部以 `meta/schemas/*.yaml` 作为字段/状态/关系/动作/权限/UI 的唯一声明源；服务只实现不可声明的算法与守卫，不再单独维护一套状态表/权限表/列表配置；字段/状态/动作/权限命名对齐平台 BO 框架（见 §4.17）。

### 1.3 其他头部产品补充结论（2026）

| 产品 | 关键能力 | 对本文映射 |
|---|---|---|
| Coupa | Agentic Spend：费用票据智能拆项、发票附件校验、早付折扣 Agent | P1 票据/发票校验适配器、finding 架构 |
| Navan | 行程感知差标（舱等/时长/国家酒店限额）、自动收据匹配、Expense Admin Companion、Slack Agent、MCP 只读接口 | 预算/差标前置、跨场景校验、助手 API 先只读 |
| Expensify | Chat-first Concierge：自然语言建单/改单/审批/分析/政策解释；Insights 支出洞察 | 助手 API + 对话式只读分析/草稿 |
| Ramp / Brex | 企业卡 + 实时支出看板 + 刷卡即政策拦截 + AP/发票 | 强化 `funding_source`、公司卡实时通知、P1 卡流水 |
| 合思 | 差标×职级×城市×淡旺季×项目前置管控；AI 审批辅助/半自动/全自动；自然语言配规则 | `expense_policy_rule` 维度 + `automation_mode` + 抽检 |
| 分贝通 | 订单/支付/票据/凭证/档案同源；小贝 AI 审核多票种/多语言交叉校验；多法人多账套 | line `source_type`/`funding_source` + 发票查验结果表 |
| 汇联易 | Spark AI：OCR + LLM + 规则引擎三位一体、异构集成、电子档案 | AI 审核三层结构、finding `source=ai` 与 evidence |
| 每刻 | AI 识票/填单、智能审核 100+ 异常类型（超标/重复/预算冲突/行程异常/商户风险） | 扩充 `finding_type`、跨场景校验 |
| 用友 | YonWork 对话采集发票/补字段/建单；填写时实时校验差标、发票验真、附件完整性 | 助手 API、提交前实时校验 |
| 金蝶 | 人人差旅 + 费报智能体：意图识别报销、自动合规校验/费用归集、商旅多平台集成 | 商旅订单来源占位（P2 adapter）、Agent 草稿 |

---

## 2. 范围与边界

### 2.1 分期范围

| 期 | 对象 / 能力 | 说明 |
|---|---|---|
| **P0** | `expense_category`、`expense_policy`、`expense_policy_rule`、`expense_claim`、`expense_claim_line`、`expense_claim_allocation`、`expense_compliance_finding`、`expense_payment`；政策校验、审批、审计动作（P0 最小集）、自助页、管理/审计 API | 报销主链路可独立跑通；付款为指令/回执占位，不接真实银行 |
| **P1** | `expense_request`、`expense_advance`、`expense_advance_application`、`expense_corporate_card`、`expense_card_transaction`、`expense_budget`、`expense_document_verification`；预支核销、卡流水幂等导入/匹配、预算/差标前置校验、发票验真/查重适配器、OCR 结果接入、AI 审核建议与自动化分级、Agent 草稿/助手只读接口、主管团队费用视图 | 依赖外部卡组织/OCR/发票/Agent 能力时走适配器；无外部数据仍支持手工造流水与本地规则校验 |
| **P2** | 差旅预订（GDS/TMC/航司/酒店）、差旅授权与行程、供应商发票/AP 衔接、GL 凭证与 COA 映射、完整预算占用/滚动预测、电子档案归档、自动审计 Agent 全流程、政策文档自然语言生成规则 | 待对应域/底座落地后另立 spec，不在本期实现 |

### 2.2 非范围

- 不做通用审批引擎（复用 `tasks(type='approval')` + `ApprovalTaskService`）；
- 不做通用附件/OCR 引擎（复用 `attachments` / `attachment_links` / `attachment_extraction`）；
- 不做汇率引擎（复用 `currency_rate` 现有读法；三角折算/缺失策略由本域参数控制）；
- 不建总账、成本中心、供应商发票、银行支付、完整预算系统表（`expense_budget` 仅费控预算定义，不含预算编制/滚动预测/预算调整台账）；
- 不做差旅预订、行程管理、TMC/GDS 对接；
- 不做电子发票归档本体（本期 `expense_document_verification` 只存查验/查重结果，归档由附件/档案域或 P2 适配器承担）。

---

## 3. 对象模型

### 3.1 新增表清单

| # | 对象 | 表名 | 期 | 定位 |
|---|---|---|---|---|
| 1 | `expense_category` | `expense_categories` | P0 | 费用类别/类型（差旅、住宿、餐饮、办公等），政策与会计映射基础 |
| 2 | `expense_policy` | `expense_policies` | P0 | 费用政策头（适用范围、币种、生效期、状态） |
| 3 | `expense_policy_rule` | `expense_policy_rules` | P0 | 政策规则子表（限额、票据、等级、严重度） |
| 4 | `expense_request` | `expense_requests` | P1 | 事前申请/差旅授权（预审批与关联报销） |
| 5 | `expense_advance` | `expense_advances` | P1 | 现金预支主单 |
| 6 | `expense_advance_application` | `expense_advance_applications` | P1 | 预支核销关联（预支 ↔ 报销单） |
| 7 | `expense_claim` | `expense_claims` | P0 | 报销单聚合根（表头、汇总、审批/审计/付款状态） |
| 8 | `expense_claim_line` | `expense_claim_lines` | P0 | 费用明细（原币/折算、票据、政策快照、可付金额） |
| 9 | `expense_claim_allocation` | `expense_claim_allocations` | P0 | 明细行费用分摊（组织/项目/任务/成本/科目占位） |
| 10 | `expense_compliance_finding` | `expense_compliance_findings` | P0 | 合规/审计发现与处理（豁免、少付、退回等） |
| 11 | `expense_corporate_card` | `expense_corporate_cards` | P1 | 公司卡账户主数据（脱敏卡号、持卡员工、法人） |
| 12 | `expense_card_transaction` | `expense_card_transactions` | P1 | 公司卡消费流水（幂等导入、匹配、争议） |
| 13 | `expense_payment` | `expense_payments` | P0 | 报销付款指令与回执（员工/发卡行） |
| 14 | `expense_budget` | `expense_budgets` | P1 | 费用预算定义（组织/项目/类别/期间/币种/额度；用量动态派生不落库存） |
| 15 | `expense_document_verification` | `expense_document_verifications` | P1 | 票据验真/查重/归档结果（第三方发票服务适配器落库） |

### 3.2 复用对象（不重建）

| 对象 | 复用方式 | 约束 |
|---|---|---|
| `employee` / `org` | `expense_claim.requester_employee_id`、`org_id`；审批人/主管取 `employee.manager_employee_id`；组织范围取 `org` | 不复制员工/组织快照字段，展示时读主数据；审批快照由任务记录保存 |
| `project` / `project_task` | 分摊可选 `project_id` / `project_task_id` | 只允许 active 项目；任务须属于项目 |
| `currency` / `currency_rate` | 行原币与报销单币种、汇率 | 按 `currency_rate` 使用口径，缺汇率走 policy 参数，不建第二套汇率表 |
| `attachments` / `attachment_links` / `attachment_extraction` | 票据存储 `target_type='expense_claim'|'expense_claim_line'`；OCR 结果写 `attachment_extraction` | 不新建票据表；不存文件字节；票据本体复用附件 |
| `tasks(type='approval')` / `approval_policy_admin_service` / `ApprovalTaskService` | 报销单审批任务与审批策略（`scope_bo='expense_claim'`） | 不建 `expense_approval*` 表 |
| `number_sequence` | 单号生成 | 号码唯一，租户隔离 |
| `audit_logs` | 主数据与关键动作审计 | 与 `expense_compliance_finding` 分工：finding 是业务合规发现，audit_logs 是通用审计 |
| `workflow` / outbox / 事件 | 审批完成、付款等异步事件 | 不新建通知/队列表 |

### 3.3 真源与域边界（单一事实审视后口径）

1. **金额真源**：行输入事实 = `original_amount`（或由 `quantity * unit_rate` 派生后写回 `original_amount`，服务二选一不并存冲突）；`claim_amount`、`approved_amount`、`short_paid_amount` 依次由服务派生，其中 `approved_amount` 是唯一可付金额真源，`short_paid_amount = claim_amount - approved_amount` 只读。
2. **汇总真源**：`expense_claim` 上所有 `total_* / *_payable_amount / advance_applied_amount / net_payable_amount / total_paid_amount` 都是派生缓存，唯一计算入口 `expense_service.recalculate_claim_totals`；任何 API/回归测试禁止直接写这些列。
3. **政策快照真源**：提交动作同时冻结 `expense_claim.policy_snapshot`（含 policy_id、匹配维度、命中规则、折算汇率）；finding/line 仅引用快照字段，不再各自维护一套判定来源；`audit_required` 从快照派生写入 claim。
4. **发现/票据状态真源**：`expense_compliance_finding` 是合规结论唯一真源；`line.policy_status`、`receipt_required`（快照除外）、`receipt_status`、`receipt_waived` 为服务投影；票据存在性真源 = 附件域 `attachment_links` + `attachments`；验真/查重真源 = `expense_document_verification`。
5. **付款/资金真源**：line `funding_source` 决定应付性质；`expense_payment` 是付款指令/回执唯一真源；claim 汇总中的 payable 与 paid 只由 line/payment 派生。`corporate_paid` 不生成付款，`corporate_card` 只生成发卡行应付，`employee_personal` 才生成员工净付。
6. **审批真源**：审批任务/候选/动作以既有 `tasks(type='approval')` + `ApprovalTaskService` 为唯一执行真源；`expense_claim.status` 是业务状态唯一真源，只能由 `expense_service` 在回调/命令中迁移；两者不互相写。
7. **预算真源**：`expense_budget` 只存预算定义；已用/占用按公式从 `expense_request`（approved/pending）与 `expense_claim`（approved/ready_for_payment/paid）动态聚合，不存 `used_amount/reserved_amount`。
8. **付款边界**：`expense_payment` 只记录指令/回执，不承担总账凭证与银行支付实现；`cost_center_code / account_code` 为 COA 落地前占位；不建 `cost_center`/`account` 表。
9. **不越权**：费控域不写 `employee`、`project`、`currency`、`attachments`（经既有服务/API 建附件），不直接写 `tasks`（经 `ApprovalTaskService`），不写 `audit_logs` 以外他域表。
10. **租户隔离**：所有新表 `tenancy: tenant`，唯一键包含 `tenant_id`；raw SQL 必须带租户谓词或 `apply_tenant_scope`。

### 3.4 单一事实矩阵（实现与评审对照表）

| 事实 | 唯一真源 | 派生/只读投影 | 禁止（双写/绕过） |
|---|---|---|---|
| 原币金额/数量单价 | `expense_claim_line.original_amount`（含 `quantity/unit_rate` 归一派生） | `claim_amount`、`short_paid_amount` | 同时接受冲突的手输 `original_amount` 与 `quantity*unit_rate`；前端直接写 `claim_amount` |
| 可付金额 | `expense_claim_line.approved_amount` | `short_paid_amount`、`total_approved_amount`、`total_short_paid_amount` | 直接改 `short_paid_amount`/汇总列；审计动作不写 finding |
| 资金性质/应付对象 | `expense_claim_line.funding_source` | `employee_payable_amount`、`card_issuer_payable_amount`、`net_payable_amount` | 用 `is_personal_expense` 代替资金性质；卡消费/企业支付行进入员工付款 |
| 汇总/净应付/已付 | 由 line + application + payment 重算 | `expense_claim.total_* / net_payable_amount / total_paid_amount` | 手输汇总列；在 API 层更新汇总；不一致不报错 |
| 政策与判定 | `expense_claim.policy_snapshot`（提交冻结）+ `expense_compliance_finding` | `line.policy_snapshot`、`line.policy_status`、claim 审计门禁 | 判定时读当前 policy；line/finding 各自算一套；`policy_status` 手工改 |
| 合规处理 | `expense_compliance_finding.status/resolution_*` + `audit_logs` 流水 | `receipt_waived`、`receipt_status`、`claim.return_reason` | 豁免只改 line 布尔值不写 finding；直接删 finding |
| 票据与验真 | 附件域 `attachments/attachment_links` + `expense_document_verification` | line `receipt_attachment_id`（主票据指针）、`receipt_status`；验真状态查询时 join 投影（不落 line 列） | 新建票据文件表；把验真结果塞进 line 自由字段；重复建验真记录 |
| 审批执行 | `tasks(type='approval')` + `ApprovalTaskService` | `expense_claim.approval_task_id`、审批状态展示 | 直接写 tasks 状态；绕过审批回调改 claim 状态 |
| 业务状态 | `expense_claim.status` / `line_status` / `payment.status` | 队列筛选、报表、前端标签 | 前端或 API 直接写状态；状态与子实体不一致仍通过 |
| 预算占用 | 由 request/claim 动态聚合 | `expense_budget` 查询结果/缓存（可失效） | 在 `expense_budget` 存 `used_amount/reserved_amount` 并与单据不同步 |
| 票据验真/查重 | `expense_document_verification.result` | finding（`finding_type=invoice_duplicate/invoice_verification_failed`）、line `verification_status` | 验真结论与 finding 各存一份不一致；同票据多次验真建多行 |
| 付款指令/回执 | `expense_payment` | `claim.total_paid_amount`、`claim.status=paid`、outbox 事件 | 重复生成同 payee 有效 payment；回执只改 claim 不改 payment |
| 单号 | `number_sequence`（唯一键 `(tenant_id, no)`） | claim/payment 上的 `*_no` | 前端生成/服务拼接 count+1 |
| 主数据 | `employee/org/project/currency/currency_rate` | 展示字段、快照中记录引用值 | 费控表复制一套员工/汇率主数据并独立修改 |

---

## 4. 字段契约

> 通用字段：所有表含 `id INTEGER PK`、`tenant_id INTEGER NOT NULL DEFAULT 1` 及平台审计列（`created_at/updated_at/created_by/updated_by`，按平台生成规则）；下表只列业务字段。金额一律 `REAL/NUMERIC(18,4)`（SQLite 用 REAL，展示按币种小数位），百分比 `REAL`（0–100）。

### 4.1 `expense_category`（费用类别）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | VARCHAR(32) | 是 | 唯一编码，如 `TRAVEL_AIR`；唯一键 `(tenant_id, code)` |
| `name` | VARCHAR(100) | 是 | 展示名 |
| `category_group` | VARCHAR(24) | 是 | 枚举 `travel / lodging / meal / transport / office / entertainment / other` |
| `parent_id` | INTEGER | 否 | 可空，类别树（最多 3 级；防环） |
| `receipt_required` | BOOLEAN(0/1) | 是 | 默认是否必须票据（政策可覆盖） |
| `allow_personal_expense` / `is_prepaid` / `is_mileage` / `is_per_diem` | BOOLEAN | 是 | 业务特性标记：是否允许个人消费/预付费/里程/餐补，默认 0 |
| `default_account_code` | VARCHAR(64) | 否 | COA 落地前科目占位 |
| `status` | VARCHAR(16) | 是 | 枚举 `active / inactive`，默认 active |
| `sort_order` | INTEGER | 是 | 排序，默认 100 |

### 4.2 `expense_policy`（费用政策头）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `code` | VARCHAR(32) | 是 | 唯一编码 `(tenant_id, code)` |
| `name` | VARCHAR(120) | 是 | 政策名称 |
| `scope_type` | VARCHAR(24) | 是 | 枚举 `global / legal_entity / org / position` |
| `scope_id` | INTEGER | 否 | `scope_type=global` 时为空；否则对应 `org.id` / `employee.position_id`（法人占位 `org_legal_entity.id`，若不可用则用 `org_id`） |
| `org_id` / `position_id` | INTEGER | 否 | 便捷外键；与 `scope_type/scope_id` 同时由服务校验一致 |
| `currency_id` | INTEGER | 否 | 政策限额币种；空则取法人本位币/报销单币种 |
| `effective_from` | DATE | 是 | 生效日 |
| `effective_to` | DATE | 否 | 失效日（含当日） |
| `status` | VARCHAR(16) | 是 | `draft / active / retired` |
| `audit_required` | BOOLEAN | 是 | 审批通过后是否必经费用审计，默认 0 |
| `receipt_threshold_amount` | REAL | 否 | 超过该金额强制票据；空则按 category.receipt_required |
| `description` | TEXT | 否 | 说明 |

### 4.3 `expense_policy_rule`（政策规则）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `policy_id` | INTEGER | 是 | 属 `expense_policy` |
| `rule_code` | VARCHAR(48) | 是 | 规则编码，唯一 `(tenant_id, policy_id, rule_code)` |
| `rule_type` | VARCHAR(32) | 是 | 枚举：`limit_per_item / limit_per_day / limit_per_trip / limit_per_month / receipt_required / duplicate_check / allow_personal_expense / require_request / min_advance_age / max_amount_total`（P0 至少实现前 6 个，其余可参数化） |
| `expense_category_id` | INTEGER | 否 | 空=适用全部类别 |
| `limit_amount` | REAL | 否 | 限额金额；`limit_per_day` 等按单位计 |
| `limit_unit` | VARCHAR(16) | 否 | 枚举 `item / day / trip / month / total` |
| `currency_id` | INTEGER | 否 | 限额币种，空继承 policy |
| `severity` | VARCHAR(16) | 是 | 枚举 `warn / block / short_pay / audit` |
| `params` | JSON | 否 | 扩展参数：`tolerance`、`city_level`、`grade`、`receipt_min_amount`、`duplicate_window_days` 等 |
| `priority` | INTEGER | 是 | 序号（小优先） |
| `status` | VARCHAR(16) | 是 | `active / inactive` |

### 4.4 `expense_request`（事前申请，P1）

`id`, `request_no`（唯一 `(tenant_id, request_no)`）, `document_type_id`（必填，`type_definitions` header 层；对应审批/编号/展示，seed 类型 `EXP_REQ_TRAVEL_AUTH / EXP_REQ_GENERAL / EXP_REQ_ADVANCE`，不再单独存 `request_type` 枚举）, `requester_employee_id`, `org_id`, `title`, `purpose`, `destination`, `start_date`, `end_date`, `estimated_amount`, `currency_id`, `status`（`draft / submitted / pending_approval / approved / rejected / withdrawn / closed / cancelled`）, `approval_task_id`, `approved_at`, `submitted_at`, `project_id`, `cost_owner_org_id`, `created_at`。

- 同一员工同一时间窗口可有多条申请；报销单 `expense_claim.request_id` 可空。
- 当政策 `require_request=block` 时，报销单/预支必须关联 `approved` 的申请。

### 4.5 `expense_advance`（现金预支，P1）

`id`, `advance_no`（唯一）, `employee_id`, `request_id`（可空）, `org_id`, `amount`, `currency_id`, `purpose`, `expected_settlement_date`, `status`（`draft / submitted / pending_approval / approved / rejected / paid / partially_settled / settled / cancelled`）, `paid_at`, `settled_amount`（默认 0）, `outstanding_amount`（= amount − settled_amount，服务维护）, `approval_task_id`, `payment_id`（预支付款指令引用，可空；与 `expense_payment(payee_type=employee, advance_id=本预支)` 对应）, `created_at`.

### 4.6 `expense_advance_application`（预支核销，P1）

`id`, `advance_id`, `claim_id`, `applied_amount`, `currency_id`（必须与 advance 币种一致，否则走换汇规则）, `applied_at`, `created_by`, `note`；唯一 `(tenant_id, advance_id, claim_id)`。同一 advance 可被多张 claim 核销，但累计 `applied_amount` ≤ advance 未核销余额且 ≤ claim 可付金额。

### 4.7 `expense_claim`（报销单，P0）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `claim_no` | VARCHAR(32) | 是 | 唯一 `(tenant_id, claim_no)`，`number_sequence` 生成 |
| `requester_employee_id` | INTEGER | 是 | 报销人（`employee.id`） |
| `submitter_user_id` | INTEGER | 否 | 代报/自助场景实际提交人 |
| `org_id` | INTEGER | 是 | 归属组织（默认员工 `org_id`，可改成本承担组织） |
| `legal_entity_id` | INTEGER | 否 | 法人主体占位，优先取 `org_legal_entity` 或员工法人 |
| `request_id` | INTEGER | 否 | 关联事前申请 |
| `document_type_id` | INTEGER | 是 | `document_type_aspect` 提供，指向 `type_definitions` header 层；seed 类型 `EXP_STD / EXP_TRAVEL / EXP_PER_DIEM / EXP_PREPAID / EXP_ADVANCE_CLEARING`；不再独立存 `claim_type` 枚举，查询按 type_code 投影 |
| `title` / `purpose` | VARCHAR(200) / TEXT | 是 / 否 | 报销事由 |
| `business_trip_start` / `business_trip_end` | DATE | 否 | 差旅起止 |
| `currency_id` | INTEGER | 是 | 报销单（结算）币种 |
| `total_claimed_amount` | REAL | 是 | 派生缓存：明细 `claim_amount` 合计（服务重算，默认 0） |
| `total_approved_amount` | REAL | 是 | 派生缓存：有效行 `approved_amount` 合计（默认 0） |
| `total_short_paid_amount` | REAL | 是 | 派生缓存：sum(`claim_amount - approved_amount`)（默认 0） |
| `employee_payable_amount` | REAL | 是 | 派生缓存：sum(`approved_amount where funding_source='employee_personal'`) |
| `card_issuer_payable_amount` | REAL | 是 | 派生缓存：sum(`approved_amount where funding_source='corporate_card'`) |
| `corporate_paid_amount` | REAL | 是 | 派生缓存：sum(`approved_amount where funding_source='corporate_paid'`) |
| `advance_applied_amount` | REAL | 是 | 派生缓存：sum(`expense_advance_application.applied_amount`) |
| `net_payable_amount` | REAL | 是 | 派生缓存：`max(0, employee_payable_amount - advance_applied_amount)` |
| `total_paid_amount` | REAL | 是 | 派生缓存：sum(`expense_payment.amount where status='paid'`)，含员工与发卡行付款 |
| `status` | VARCHAR(24) | 是 | 见 §5.1；业务状态唯一真源 |
| `approval_task_id` | INTEGER | 否 | `tasks(id)` 引用（审批执行真源在 tasks） |
| `approval_status` | VARCHAR(16) | 是 | 审批轴只读投影缓存（`not_required / pending / approved / rejected / withdrawn`，真源 tasks，参照 `purchase_order.yaml` 口径） |
| `submitted_at` / `approved_at` / `paid_at` / `closed_at` | DATETIME | 否 | 关键状态时间 |
| `audit_required` | BOOLEAN | 是 | 从 `policy_snapshot` 派生（禁止前端直接覆盖） |
| `policy_id` | INTEGER | 否 | 快照中的政策头引用（信息字段，判定以 `policy_snapshot` 为准） |
| `policy_snapshot` | JSON | 否 | 提交时冻结的匹配政策/规则/汇率/维度快照（唯一判定依据） |
| `return_reason` / `reject_reason` | VARCHAR(255) | 否 | 展示冗余（真值在 finding/审批任务/audit_logs） |
| `source` | VARCHAR(16) | 是 | `self / proxy / agent / import`，默认 `self` |
| `version` | INTEGER | 是 | 乐观锁版本，提交/审批更新时 +1 |

### 4.8 `expense_claim_line`（费用明细，P0）

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `claim_id` | INTEGER | 是 | 属报销单；禁止跨租户/跨单移动 |
| `line_no` | INTEGER | 是 | 单内序号唯一 `(tenant_id, claim_id, line_no)` |
| `expense_category_id` | INTEGER | 是 | 费用类别 |
| `expense_date` | DATE | 是 | 费用发生日（汇率取此日） |
| `description` | VARCHAR(255) | 否 | 摘要/商户/事由 |
| `merchant_name` | VARCHAR(160) | 否 | 商户名（重复检测归一化用） |
| `original_amount` | REAL | 是 | 原币金额（输入事实，>0；冲销负行仅 P1 允许；数量单价类由服务派生后写回） |
| `original_currency_id` | INTEGER | 是 | 原币 |
| `exchange_rate` | REAL | 是 | 1 原币 = N 报销单币种；同币种固定 1（由服务按 `expense_date` 取数或校验） |
| `claim_amount` | REAL | 是 | 派生：round(original_amount × exchange_rate)，四舍五入到 claim 币种精度 |
| `approved_amount` | REAL | 否 | 唯一可付金额真源；默认=claim_amount，仅审计动作可改 |
| `short_paid_amount` | REAL | 否 | 派生缓存：`claim_amount - approved_amount`（服务写，禁止独立输入） |
| `quantity` / `unit` / `unit_rate` | REAL / VARCHAR(16) / REAL | 否 | 数量单价类（里程/餐补）输入；若提供则 `original_amount` 由服务计算并禁止同时手填冲突值 |
| `funding_source` | VARCHAR(24) | 是 | 资金性质：`employee_personal / corporate_card / corporate_paid`；由 `corporate_card_transaction_id` 存在时强制 `corporate_card` |
| `source_type` | VARCHAR(24) | 是 | 数据来源：`manual / card / travel_order / corporate_payment / agent / import`，默认 manual |
| `source_id` | VARCHAR(128) | 否 | 外部来源单号/流水的逻辑引用（卡流水另有 `corporate_card_transaction_id`） |
| `is_personal_expense` / `is_prepaid` | BOOLEAN | 是 | 个人消费/预付费标记，默认 0；个人消费不计报销但仍记录原币 |
| `receipt_required` / `receipt_waived` / `receipt_status` | BOOLEAN / BOOLEAN / VARCHAR(16) | 是 | 投影缓存：`receipt_required` 来自政策快照；`receipt_status ∈ missing/attached/verified/waived` 由票据/验真投影；`receipt_waived` 来自 waived finding |
| `receipt_attachment_id` | INTEGER | 否 | `attachments.id`（主票据指针；多票据/全部票据以 `attachment_links` 为准） |
| `purpose` | VARCHAR(255) | 否 | 业务目的/客户/项目说明 |
| `project_id` / `project_task_id` | INTEGER | 否 | 直接归集（分摊必须存在；无手工分摊时默认继承该字段生成默认分摊） |
| `corporate_card_transaction_id` | INTEGER | 否 | P1 关联公司卡流水，唯一（一笔卡流水只能被一条有效 line 认领） |
| `policy_status` | VARCHAR(16) | 是 | 派生投影：`unchecked / compliant / warning / violation / waived`，由 finding 重算 |
| `policy_snapshot` | JSON | 否 | 指向/复制 claim 冻结快照中的行级命中明细（只读） |
| `line_status` | VARCHAR(16) | 是 | 枚举 `active / adjusted / returned / short_paid / rejected` |
| `itemization_parent_line_id` | INTEGER | 否 | 酒店等子项拆分（P1；子行合计=父行金额；父行不作为独立金额计入汇总） |

### 4.9 `expense_claim_allocation`（分摊，P0）

`id`, `claim_id`, `line_id`, `seq`, `allocation_type`（`org / project / internal / other`）, `org_id`（可空）, `project_id`（可空）, `project_task_id`（可空）, `cost_center_code`（VARCHAR(64) 可空）, `account_code`（VARCHAR(64) 可空）, `allocated_amount`（REAL，金额真源）, `note`；唯一 `(tenant_id, line_id, seq)`；约束：每行至少 1 条分摊、金额之和 = 行 `approved_amount`（提交/审计时校验，容差 0.01）。

### 4.10 `expense_compliance_finding`（合规发现，P0）

`id`, `claim_id`, `line_id`（单据级用 0 占位，非空表示行级）, `policy_id`（非政策类=0）, `policy_rule_id`（非规则类=0）, `finding_type`（`receipt_missing / receipt_invalid / policy_limit / category_not_allowed / duplicate_suspected / fx_missing / request_missing / allocation_invalid / card_mismatch / budget_exceeded / invoice_duplicate / invoice_verification_failed / location_mismatch / itinerary_mismatch / time_conflict / merchant_risk / other`）, `finding_code`（VARCHAR(64)），`severity`（`warn / block / short_pay / audit`），`source`（`rule / ai / human / third_party`），`confidence`（REAL，AI 来源必填 0–1，规则来源可空），`evidence_json`（JSON：命中字段/金额/汇率/模型依据/验真引用），`message`（TEXT 可解释文案），`status`（`open / waived / resolved / rejected`），`suggested_action`（`warn / waive_receipt / adjust_amount / short_pay / return / reject / none`）, `suggested_short_pay_amount`（REAL 可空）, `resolved_by` / `resolved_at` / `resolution_note`（处理留痕；金额结果写 line `approved_amount`，本表不存第二份可付金额）, `created_by`；

- 幂等唯一键 `(tenant_id, claim_id, line_id, policy_rule_id, finding_code)`；重复校验只更新 open finding 的 message/evidence/severity，不重复建行。
- 真源规则：finding 是合规结论真源；`line.policy_status` / `receipt_status` / `receipt_waived` 是投影；`block` finding 不可 `waived`，必须修复后 `resolved`；`waive_receipt` 仅允许 `expense_claim:audit` 且写 finding `waived` + reason。

### 4.11 `expense_corporate_card`（公司卡，P1）

`id`, `card_ref`（唯一；脱敏卡号/令牌）, `card_last4`（VARCHAR(4)）, `cardholder_employee_id`（可空）, `legal_entity_id`（可空）, `provider`（`amex / visa / mastercard / other`）, `currency_id`（可空）, `credit_limit`（REAL 可空）, `status`（`active / suspended / closed`）, `note`。不存完整卡号/CVV。

### 4.12 `expense_card_transaction`（公司卡流水，P1）

`id`, `card_id`（可空，允许先入流水后补卡）, `provider`, `transaction_ref`（外部唯一，唯一键 `(tenant_id, provider, transaction_ref)`）, `transaction_date`（DATE）, `posting_date`（DATE 可空）, `merchant_name`, `original_amount`, `original_currency_id`, `description`, `status`（`imported / matched / claimed / ignored / disputed / reversed`）, `matched_claim_id`, `matched_line_id`, `receipt_attachment_id`, `raw_payload`（JSON）, `imported_at`；匹配后不可被另一条 line 重复认领。

### 4.13 `expense_payment`（付款指令，P0）

`id`, `payment_no`（唯一）, `claim_id`（员工报销时必填；纯预支付款用 0 占位以保证唯一索引生效）, `advance_id`（预支场景关联 `expense_advance`，可空）, `payee_type`（`employee / card_issuer`）, `payee_employee_id`（可空）, `payee_party_id`（可空，发卡行/供应商）, `amount`, `currency_id`, `status`（`pending / exported / paid / failed / cancelled`）, `payment_method`（`bank_transfer / card_clearing / other`）, `bank_account_ref`（可空；脱敏账号/员工银行卡引用）, `external_payment_no`（外部回执号）, `exported_at` / `paid_at` / `failed_reason`, `payload`（JSON 快照，供外部系统回执核对）；唯一有效指令键 `(tenant_id, claim_id, payee_type, COALESCE(advance_id,0))`（P0 每单员工付款最多 1 笔；P1 发卡行付款可按卡/发卡行拆分，但同 payee 未取消记录仅 1 笔）。

- 金额约束（付款真源）：`payee_type=employee` 的有效 payment 合计 = `claim.net_payable_amount`；`payee_type=card_issuer` 的有效 payment 合计 = `claim.card_issuer_payable_amount`（P0 不生成卡付款，仅保留 claim 卡应付汇总；P1 支持卡付款拆分）；`corporate_paid` 行不产生 payment。付款金额以 `claim` 派生汇总为准，payment 创建时快照写入 `payload.claim_totals`，回执不得改金额（只能取消重发）。

### 4.14 `expense_budget`（费用预算定义，P1）

`id`, `budget_code`（唯一 `(tenant_id, budget_code)`）, `name`, `budget_type`（`global / legal_entity / org / project / category`）, `legal_entity_id`（可空）, `org_id`（可空）, `project_id`（可空）, `category_id`（可空）, `period_start`（DATE）, `period_end`（DATE，>= start）, `currency_id`, `budget_amount`（REAL，>=0）, `warning_threshold_pct`（REAL 默认 80）, `status`（`draft / active / closed`）, `description`。

- **不存已用/占用列**：用量由 `expense_budget_service.compute_usage(budget, as_of)` 动态聚合：
  - 已用 = 期间内匹配范围、状态 ∈ `approved/ready_for_payment/paid/closed` 的有效 claim line `approved_amount`；
  - 占用 = 期间内匹配范围、`expense_request.status ∈ pending_approval/approved` 的 `estimated_amount`（无 request 则无占用）；
  - 可用 = `budget_amount - 已用 - 占用`；任何报表/接口只能通过该函数取数，禁止另建预算台账副本。
- 匹配范围：`global` 全匹配；`legal_entity/org/project/category` 按对应字段精确匹配；多条预算均需校验（不重置优先级），以最严格结果生成 finding。
- 预算关系字段缺失则跳过（不阻断）；`currency_id` 与报销单币种不同时按 `expense_date` 汇率折算。

### 4.15 `expense_document_verification`（票据查验结果，P1）

`id`, `attachment_id`（必填，附件域票据）, `claim_id`（可空）, `line_id`（可空）, `document_type`（`vat_invoice / e_invoice / itinerary / train_ticket / receipt / other`）, `invoice_code`（VARCHAR(32) 可空）, `invoice_no`（VARCHAR(32) 可空）, `invoice_date`（DATE 可空）, `amount`（REAL 可空）, `currency_id`（可空）, `document_fingerprint`（VARCHAR(128)，验真/查重键：`sha256(invoice_code|invoice_no)` 或文件 sha256）, `verification_type`（`authenticity / duplicate / archive`）, `provider`（VARCHAR(32)，如 `manual / tax_platform_x`）, `result`（`passed / failed / unknown`）, `result_json`（JSON 原始回执/解释）, `verified_at`（DATETIME）, `note`。

- 幂等键：`(tenant_id, attachment_id, verification_type, provider)`（同一票据同类型重复查验更新结果，不重复建行）；查重额外以 `(tenant_id, document_fingerprint, result='passed')` 查既有已通过记录生成 `invoice_duplicate` finding。
- 真源：验真/查重结论以本表为准；line `receipt_status=verified`、finding `invoice_verification_failed/invoice_duplicate` 由 `expense_document_service` 基于本表投影；本表不存票据文件，也不改写 `attachments`。

### 4.16 枚举组（登记到迁移 `NEW_ENUMS`）

| 枚举 | 值 |
|---|---|
| `expense_category_group` | `travel, lodging, meal, transport, office, entertainment, other` |
| `expense_claim_status` | `draft, submitted, pending_approval, audit_pending, approved, ready_for_payment, paid, closed, returned, rejected, withdrawn, cancelled` |
| `expense_claim_line_status` | `active, adjusted, returned, short_paid, rejected` |
| `expense_funding_source` | `employee_personal, corporate_card, corporate_paid` |
| `expense_line_source_type` | `manual, card, travel_order, corporate_payment, agent, import` |
| `expense_request_status` | `draft, submitted, pending_approval, approved, rejected, withdrawn, closed, cancelled` |
| `expense_advance_status` | `draft, submitted, pending_approval, approved, rejected, paid, partially_settled, settled, cancelled` |
| `expense_budget_type` | `global, legal_entity, org, project, category` |
| `expense_budget_status` | `draft, active, closed` |
| `expense_policy_scope` | `global, legal_entity, org, position` |
| `expense_policy_rule_type` | `limit_per_item, limit_per_day, limit_per_trip, limit_per_month, receipt_required, duplicate_check, allow_personal_expense, require_request, min_advance_age, max_amount_total, budget_check, invoice_verification, cross_scene_check, auto_approve, audit_sampling_rate` |
| `expense_policy_severity` | `warn, block, short_pay, audit` |
| `expense_finding_status` | `open, waived, resolved, rejected` |
| `expense_finding_type` | `receipt_missing, receipt_invalid, policy_limit, category_not_allowed, duplicate_suspected, fx_missing, request_missing, allocation_invalid, card_mismatch, budget_exceeded, invoice_duplicate, invoice_verification_failed, location_mismatch, itinerary_mismatch, time_conflict, merchant_risk, other` |
| `expense_finding_source` | `rule, ai, human, third_party` |
| `expense_document_verification_type` | `authenticity, duplicate, archive` |
| `expense_document_verification_result` | `passed, failed, unknown` |
| `expense_document_type` | `vat_invoice, e_invoice, itinerary, train_ticket, receipt, other` |
| `expense_card_txn_status` | `imported, matched, claimed, ignored, disputed, reversed` |
| `expense_payment_status` | `pending, exported, paid, failed, cancelled` |
| `expense_payment_payee_type` | `employee, card_issuer` |

### 4.17 YAML 元数据契约（元数据模型驱动审视，v1.2）

> 平台参照：`purchase_order.yaml`、`service_request.yaml`、`skill.yaml`；规范见 `docs/architecture/07-metadata-system.md`、`docs/specs/spec-bo-metadata-single-source-2026-11-11.md`。

#### 4.17.1 声明边界（单一元数据源）

- **YAML 负责声明**：表/字段/类型/枚举值、`semantics`、`aspects`、`states` + `transitions`、`field_policies`、`guards`（可声明守卫）、`document` 六件套（编号/时点/状态/类型/头行/快照）、`concurrency`、`deletion_policy`、`audit`、`org_scope`、`approval`、`relationships`、`alternative_keys`、`field_sets`、`seeds`（types/numbering/permissions/control_parameters）、`ui_view_config`、`action_runtime`。
- **服务负责实现**：不可声明的算法与不变量（政策求值、预算动态聚合、汇总重算、重复/跨场景校验、AI 建议、付款生成、审批分支回调）；服务只读 YAML 元数据，不在代码里重复声明字段/枚举/状态/权限/UI。
- **禁止**：迁移 DDL 与 YAML 字段不一致；API/前端硬编码状态/权限/字段列表；用自定义路由绕过 BO 元数据字段只读/字段策略；把复杂阈值写死代码（走 `control_parameters` 或政策规则）。
- **生成物**：`meta/schemas/generated_schema.sql`、`meta/core/tenant_tables_generated.py`、`meta/uid_type_codes.yaml` 由 YAML/DB 同步生成；YAML 是 schema/行为声明的真源，迁移 DDL 只做落地并由契约测试与生成 SQL 对齐。

#### 4.17.2 对象元数据矩阵

| 对象 | YAML 角色 | aspects | document / approval | states/transitions | 自定义动作（action_ref → permission） | UI 配置 |
|---|---|---|---|---|---|---|
| `expense_category` | 配置主数据 | `audit_aspect` | — | 无（`status` 枚举 active/inactive） | CRUD 标准动作 | `ui_view_config` list/form；`skip_auto_menu: true` |
| `expense_policy` | 配置主数据 | `audit_aspect` | — | `draft/active/retired` + activate/retire | `expense_policy:activate`、`:retire` | 同上 |
| `expense_policy_rule` | 配置子表 | `audit_aspect` | — | 无（`status` active/inactive） | CRUD 标准动作 | 作为 policy 子区块/列表 |
| `expense_claim` | **事实单据头** | `audit_aspect`, `document_type_aspect` | `document` 六件套 + `approval` + `attachment.enabled: true` | 全量见 §5.1 | `expense_claim:submit/withdraw/return/reject/approve/audit/recheck/ai_review`；`action_runtime` 声明 handler/permission | list/form/detail + `child_sections`（line/allocation/finding/payment）+ `approval_progress` |
| `expense_claim_line` | 单据行 | `audit_aspect` | 作为 claim `line_object`（`line_parent_field: claim_id`、`line_sequence_field: line_no`） | `line_status` 枚举，随 claim/审计动作变化 | 行 CRUD 标准动作（受 claim 状态/字段策略约束） | 子表 `child_sections`；`rowMutability` 按状态 |
| `expense_claim_allocation` | 费用分摊子表 | `audit_aspect` | — | 无（随行重算） | CRUD 受服务守卫（只允许 draft/returned 改） | claim detail 子 tab |
| `expense_compliance_finding` | 合规/审计子表 | `audit_aspect` | — | `open/waived/resolved/rejected` + resolve 动作 | `expense_compliance_finding:resolve` | finding 队列 list + claim detail tab |
| `expense_payment` | 付款指令单据 | `audit_aspect` | `document`（`number_field: payment_no`、`state_field: status`），不含 document_type_aspect | `pending/exported/paid/failed/cancelled` + export/receipt | `expense_payment:export`、`:receipt`（handler） | 付款列表/claim detail tab |
| `expense_request` | 事实单据（事前） | `audit_aspect`, `document_type_aspect` | `document` + `approval` | §5.3 + submit/withdraw/approve/reject | `expense_request:submit/withdraw/approve/reject` | list/form/detail；`skip_auto_menu: true` |
| `expense_advance` | 事实单据（预支） | `audit_aspect`, `document_type_aspect` | `document` + `approval` | §5.3 + pay | `expense_advance:submit/approve/reject/pay` | list/form/detail |
| `expense_advance_application` | 核销关联子表 | `audit_aspect` | — | 无 | 服务写入（受核销守卫） | claim/advance detail tab |
| `expense_corporate_card` | 卡主数据 | `audit_aspect` | — | 无（`status` active/suspended/closed） | CRUD 标准动作 | 卡管理 list/form（可嵌入 policies/预算页） |
| `expense_card_transaction` | 交易流水记录 | `audit_aspect` | — | `imported/matched/claimed/ignored/disputed/reversed` | 导入/匹配由 `expense_card_service` action_runtime handler 提供 | 流水列表 + 匹配面板 |
| `expense_budget` | 预算定义 | `audit_aspect` | — | `draft/active/closed` + activate/close | `expense_budget:create/update`（状态动作可经 update/action_runtime） | 预算页 list/form；用量只读展示 |
| `expense_document_verification` | 票据查验记录 | `audit_aspect` | — | 无（`result` 枚举 passed/failed/unknown） | CRUD 标准动作 + 适配器 upsert handler | 票据/票据详情只读投影 |

> 所有对象 `tenancy: tenant`；`expense_claim`/`expense_request`/`expense_advance` 的 `org_scope.mode: direct`（`field: org_id`、`write_check: true`）；`expense_payment` 以 `org_id` 可空或 claim 关联，不做强制 org_scope；`expense_category`/`expense_policy`/`expense_policy_rule`/`expense_budget` 配置对象按平台 `tenancy: tenant` + 可选 org_scope 处理（global 预算不绑组织）。

#### 4.17.3 文档头 BO 骨架（以 `expense_claim` 为例，节选）

```yaml
id: expense_claim
name: 费用报销单
table_name: expense_claims
display_name_field: claim_no
aspects: [audit_aspect, document_type_aspect]   # audit + document_type_aspect 平台标准切面
semantics:
  meaning: 费用报销单
  category: business_document
  business_key: [claim_no]
  aliases: [费用报销单, 报销单, Expense Claim, Expense Report]
attachment: {enabled: true, max_size_mb: 20}
document:
  number_field: claim_no
  business_date_field: created_at
  state_field: status
  numbering: {id: EXP_STD, type_table: type_definitions}  # 编号定义唯一声明于 seeds.numbering
  line_object: expense_claim_line
  line_parent_field: claim_id
  line_sequence_field: line_no
  line_sequence: {step: 10}
  version_field: version
  snapshot_fields: [claim_no, document_type_id, requester_employee_id, org_id,
                    currency_id, policy_snapshot, submitted_at]
concurrency: {strategy: optimistic, required: true}
deletion_policy:
  id: restrict
  mode: restrict
  restrict_on: [expense_payments]
  cascade_delete: [expense_claim_lines, expense_claim_allocations, expense_compliance_findings]
audit: {enabled: true, create: {enabled: true, fields: all},
        update: {enabled: true, fields: changed_only}, delete: {enabled: true, fields: business_only}}
org_scope: {mode: direct, field: org_id, write_check: true}
approval:
  id: approve
  table: expense_claims
  amount_fields: [total_claimed_amount, total_approved_amount]
  title_field: claim_no
  app_id: finance   # 按平台现有 app_id 约定确认
field_policies:
  - id: expense_claim_after_submit_readonly
    fields: [claim_no, document_type_id, requester_employee_id, org_id, currency_id, policy_snapshot]
    when: {state: [pending_approval, audit_pending, approved, ready_for_payment, paid, closed, rejected]}
    effect: readonly
  - id: expense_claim_derived_readonly
    fields: [total_claimed_amount, total_approved_amount, total_short_paid_amount,
             employee_payable_amount, card_issuer_payable_amount, corporate_paid_amount,
             advance_applied_amount, net_payable_amount, total_paid_amount, approval_status]
    when: {state: all}
    effect: readonly
states:   # status.enum_values 必须与此列表由契约测试校验一致，不手写第二套
  - {code: draft, label: 草稿, category: initial, seq: 1}
  - {code: submitted, label: 已提交, seq: 2}
  - {code: pending_approval, label: 待审批, seq: 3}
  - {code: audit_pending, label: 待审计, seq: 4}
  - {code: approved, label: 已批准, seq: 5}
  - {code: ready_for_payment, label: 待付款, seq: 6}
  - {code: paid, label: 已付款, seq: 7}
  - {code: closed, label: 已关闭, category: terminal, seq: 8}
  - {code: returned, label: 已退回, seq: 9}
  - {code: rejected, label: 已拒绝, category: terminal, seq: 10}
  - {code: withdrawn, label: 已撤回, seq: 11}
  - {code: cancelled, label: 已取消, category: terminal, seq: 12}
transitions:
  - {id: submit_expense_claim, type: state_transition, action_ref: expense_claim:submit,
     state_field: status, from_states: [draft, returned], to_state: submitted}
  - {id: withdraw_expense_claim, type: state_transition, action_ref: expense_claim:withdraw,
     state_field: status, from_states: [submitted, pending_approval], to_state: withdrawn}
  - {id: return_expense_claim, type: state_transition, action_ref: expense_claim:return,
     state_field: status, from_states: [pending_approval, audit_pending], to_state: returned}
  - {id: reject_expense_claim, type: state_transition, action_ref: expense_claim:reject,
     state_field: status, from_states: [pending_approval, audit_pending], to_state: rejected}
  - {id: cancel_expense_claim, type: state_transition, action_ref: expense_claim:update,
     state_field: status, from_states: [draft, submitted, withdrawn], to_state: cancelled}
action_runtime:
  # approve 分支依赖 audit_required，必须用 handler 而非静态 bo_status
  - action_ref: expense_claim.approve
    handler: meta.services.expense_service:approval_decision_handler
    permission: expense_claim:approve
    governance: audit
    idempotent: true
    input_schema: {type: object, properties: {id: {type: integer}, comment: {type: string}}}
  - action_ref: expense_claim.audit_actions
    handler: meta.services.expense_service:audit_actions_handler
    permission: expense_claim:audit
    governance: audit
    idempotent: true
  - action_ref: expense_claim.recheck
    handler: meta.services.expense_service:recheck_handler
    permission: expense_claim:recheck
    governance: audit
    idempotent: true
seeds:
  types:
    - {level: header, code: EXP_STD, name: 标准报销单, status: active}
    - {level: header, code: EXP_TRAVEL, name: 差旅报销单, status: active}
    - {level: header, code: EXP_PER_DIEM, name: 差旅补贴单, status: active}
    - {level: header, code: EXP_PREPAID, name: 预付费报销单, status: active}
    - {level: header, code: EXP_ADVANCE_CLEARING, name: 预支核销单, status: active}
  numbering:
    code: EXP_STD
    name: 费用报销单编号
    pattern: 'EXP-{DATE:yyyymm}-{SEQ:5}'
    date_field: created_at
    start_value: 1
    on_exhaust: error
  permissions:
    [expense_claim:create, expense_claim:read, expense_claim:update, expense_claim:delete,
     expense_claim:submit, expense_claim:withdraw, expense_claim:approve, expense_claim:return,
     expense_claim:reject, expense_claim:audit, expense_claim:recheck, expense_claim:ai_review,
     expense_claim_line:create, expense_claim_line:read, expense_claim_line:update, expense_claim_line:delete,
     expense_claim_allocation:update, expense_compliance_finding:read, expense_compliance_finding:resolve,
     expense_payment:read, expense_payment:update, expense_payment:export, expense_payment:receipt]
  control_parameters:
    - {code: expense_fx_missing_policy, name: 缺汇率处理策略}
    - {code: expense_duplicate_window_days, name: 重复报销检测窗口天数}
ui_view_config:
  skip_auto_menu: true
  list:
    detail_mode: page
    title: 费用报销单
    searchFields: [claim_no, requester_employee_id, title]
    filters: [status, org_id, requester_employee_id, document_type_id]
    columns: [claim_no, requester_employee_id, org_id, currency_id, total_claimed_amount,
              total_approved_amount, net_payable_amount, status, submitted_at]
    actions:
      - {id: create, label: 新建报销单, permission: expense_claim:create, type: primary}
  form: {title: 报销单信息, sections: [...]}
  detail:
    page_route: ExpenseDetailView
    layout: tabs
    approval_progress: {enabled: true, label: 审批进度}
    child_sections:
      - {child_object: expense_claim_line, title: 费用明细, display: tab, useMetaList: true, enableAutoCrud: true}
      - {child_object: expense_claim_allocation, title: 费用分摊, display: tab}
      - {child_object: expense_compliance_finding, title: 合规发现, display: tab}
      - {child_object: expense_payment, title: 付款指令, display: tab}
```

- 其他 14 个对象按 §4.17.2 采用相同骨架：字段定义、`semantics`、`ui_view_config`（至少 list/form/detail 三态或明确嵌入父页）、`relations`、`seeds.permissions`；配置对象 `skip_auto_menu: true` 并走菜单迁移/自定义页。
- `claim_type` / `request_type` 不再作为独立枚举列：报销单/申请/预支的业务类型统一由 `document_type_aspect` + `seeds.types` 承载；查询/展示通过 `type_code` 投影。`related` 的 `seeds.types`：请求 `EXP_REQ_TRAVEL_AUTH / EXP_REQ_GENERAL / EXP_REQ_ADVANCE`；预支 `EXP_ADV_STD`。

#### 4.17.4 字段/关系/权限/UI 元数据细则

1. **字段齐全**：每个字段必须有 `id`、`db_column`、`type`、`required`/`nullable`、`description`；枚举字段用 `enum_values` 且与 §4.16 枚举组一致；只读/派生字段标 `readonly_always: true`（或 `ui.editable: false` + 守卫），业务键标 `semantics.immutable: true`；关联字段声明 `value_help.target_bo` 与 `relations`，不在费控表单复制员工/组织/币种展示字段。
2. **状态单一来源**：每个有状态对象的 `states` 是状态码唯一声明源，`status.enum_values` 与 `states` 必须由契约测试校验一致；状态跃迁只通过 `transitions` + `action_runtime` 的 `action_ref` 执行，不通过通用 `PATCH status` 直接改状态（`field_policies` 禁止 status 可编辑或服务守卫拒绝）。
3. **关系声明**（`relations`）：`expense_claim → employee / org / project / request / expense_policy`；`expense_claim_line → expense_claim / expense_category / currency / project / project_task / expense_card_transaction / attachment`；`expense_claim_allocation → expense_claim_line / org / project / project_task`；`expense_compliance_finding → expense_claim / expense_claim_line / expense_policy / expense_policy_rule`；`expense_payment → expense_claim / expense_advance`；`expense_request → employee / org / project`；`expense_advance → employee / org / expense_request`；`expense_advance_application → expense_advance / expense_claim`；`expense_corporate_card → employee / org`；`expense_card_transaction → expense_corporate_card / expense_claim / expense_claim_line / attachment`；`expense_budget → org / project / expense_category / currency`；`expense_document_verification → attachment / expense_claim / expense_claim_line / currency`。每项声明 `type: reference`、`target`、`source_field`、`target_field`、`cardinality`。
4. **权限单一来源**：YAML `seeds.permissions` + `action_runtime.permission` + `ui_view_config.*.actions[].permission` + `category_config.*_permission` 统一使用 canonical `{bo}:{action}`（见 §6.10）；迁移 `PERMISSION_SEED` 与 YAML 完全一致，并通过 `scripts/check_permission_consistency.py` 校验 DECLARED/STORED/GRANTED/引用四集合。
5. **UI 单一来源**：列表列/搜索/筛选/默认排序/行操作在 `ui_view_config` 声明；自定义页（我的报销/费用管理/政策/预算）复用字段元数据与权限码，不维护第二套字段标签/枚举映射。`expense_claim` 的 `detail.child_sections` 明确子对象顺序与 CRUD 能力；`showChangeHistory: true`（审计对象）。
6. **可声明守卫 vs 服务守卫**：能在 YAML 声明的（删除仅草稿、状态后字段只读、状态字段不可改）写 `guards` 并注册平台 guard 名称；复杂不变量（汇总恒等、政策/预算/重复/分摊/AI、资金性质与付款）由 `expense_*_guard_service`/服务事务强制，但阈值/枚举/字段名从 YAML 读取，不在代码中硬编码第二套常量。
7. **索引限制**：YAML `indexes` 只声明标准唯一/普通复合索引（如 `claim_no`、`(tenant_id, claim_id, line_no)`、finding 四元组、verification 幂等键）；**表达式/部分唯一索引**（仅有效付款一条、卡流水唯一认领）不写入 YAML/DDL 以免 schema drift，改由服务事务 + 幂等键 + 授权的数据库锁保证，并在不变量测试中断言。
8. **种子与参数**：单号 pattern 只在 `seeds.numbering` 声明一次；`control_parameters` 仅声明参数码/名称，默认值/读取由参数服务；`types` 种子码与 `document_type_aspect` 匹配，迁移 `seeds` 幂等。

#### 4.17.5 元数据驱动审视发现与修复（F1–F10）

| # | 审视发现 | 修复（已并入本 spec） |
|---|---|---|
| F1 | 原权限名 `expense:submit/expense:audit/expense_policy:manage` 非 BO canonical 形式，且 API/YAML/菜单可能各自声明 | 统一为 canonical `{bo}:{action}` 权限码（§6.10），API/菜单/`action_runtime`/`seeds.permissions` 只引用 canonical 码；角色通过 permission_set 组合，不再造非 BO 权限名 |
| F2 | `expense_claim.claim_type` / `expense_request.request_type` 与平台 `document_type_aspect` 构成两套类型轴 | 删除独立类型列，统一 `document_type_id` + `type_definitions` + `seeds.types`；查询投影 type_code |
| F3 | 状态码在字段枚举/状态机/服务常量中多处分散 | §4.17.2/§4.17.3 为每个有状态对象声明 `states` + `transitions`；字段 `enum_values` 与 `states` 契约测试一致；禁止直接 PATCH status |
| F4 | 自定义动作缺少 `action_runtime`/`action_ref` 声明，审批分支与审计动作易在 API 硬编码 | 为 submit/withdraw/return/reject/approve/audit/recheck/ai_review/export/receipt/pay 等声明 action_ref、permission、handler、governance；`approve` 因 `audit_required` 动态分支使用 handler |
| F5 | 缺少 `ui_view_config`（list/form/detail/child_sections）与 UI 动作权限 | 每个对象声明 UI 三态；`expense_claim` 声明子表 tab 与 `approval_progress`；自定义页复用元数据 |
| F6 | 派生字段/状态投影可能被通用 CRUD 直接改 | `readonly_always`/`ui.editable: false` + `field_policies` + 服务守卫 + `guards` 多重门禁；写入口唯一服务化；API 层不接受派生字段入参 |
| F7 | 拟用了表达式/部分唯一索引，无法由 YAML `indexes` 生成，会产生 schema drift | 只在 YAML/DDL 放标准索引；有效付款唯一、卡流水唯一认领改为服务级唯一不变量 + 并发锁/测试，文档明确不落 DDL |
| F8 | 审批状态未定义，易与 claim.status 双写 | 新增 `approval_status` 只读投影（真源 tasks），对齐 `purchase_order.yaml`；审批通过动态分支由 `expense_service.approval_decision_handler` 处理 |
| F9 | 缺少元数据契约测试/权限一致性门禁 | 增加 §4.17.6 门禁与 §12 契约测试用例；T1/T2 必须通过后才允许 T3+ 业务实现 |
| F10 | 元数据 vs 服务边界不清（阈值/参数可能双写） | 声明/实现边界见 §4.17.1；阈值走 `control_parameters`/政策规则；YAML 只声明码与名称，服务读取参数，不复制默认值常量 |

#### 4.17.6 元数据契约门禁（任务完成前置）

1. `python -m meta.tools.sync_schema --diff` 空输出；`generated_schema.sql`、租户表/uid 生成物与 YAML 一致。
2. `scripts/check_permission_consistency.py` 通过：DECLARED/STORED/GRANTED/引用（API 装饰器、菜单、action_runtime、ui actions）无差异；无未声明权限码。
3. 元数据契约测试通过：每个对象 YAML 具备必需键（字段、semantics、ui_view_config、relations、seeds.permissions、tenancy/audit）；`states` 与 `enum_values` 一致；`relations.target` 全部存在；`action_runtime.action_ref` 与 `transitions`/API 权限一致；`ui_view_config` 三态/子表配置完整。
4. 服务守卫与不变量测试通过：§6.1.7 汇总等式、finding/票据投影、派生态不可直写、预算无存储用量列、有效付款/卡认领唯一性。

---

## 5. 状态机与流程

### 5.1 报销单状态机（`expense_claim.status`）

| 当前 | 动作 | 下一状态 | 触发/守卫 |
|---|---|---|---|
| `draft` | `submit` | `submitted` | 本人/代报；必须有 ≥1 条 active line；校验汇总与分摊 |
| `submitted` | 政策预检通过且需审批 | `pending_approval` | 生成审批任务；无 `block` finding |
| `submitted` | 政策允许自动化通过（`auto_approve` 且无 warning/block/audit 未处理、置信度达标、未命中抽检） | `approved` | 写 `audit_logs`（automation decision/rule）；若 `audit_required=1` 则进入 `audit_pending` |
| `submitted` | 无审批要求（策略）且需审计 | `audit_pending` | 仅管理员/低额策略可配；写 `audit_logs` |
| `submitted` | 无审批且无需审计 | `approved` | 仅限策略允许；写 `approved_at` |
| `pending_approval` | 审批通过 → 需审计 | `audit_pending` | 审批回调；创建审计任务/待办 |
| `pending_approval` | 审批通过 → 无需审计 | `approved` | `audit_required=0` |
| `pending_approval` | 退回/拒绝 | `returned` / `rejected` | 记录原因；`returned` 可修改后重提，`rejected` 终态 |
| `audit_pending` | 审计通过 | `approved` | 所有 `open` finding 已处理或仅 `warn` 可保留；无 `short_pay` 未决 |
| `audit_pending` | 退回/拒绝 | `returned` / `rejected` | 写 finding/审计动作 |
| `approved` | 有应付且生成付款指令 | `ready_for_payment` | 按 funding 生成：员工净付 `expense_payment(employee, net_payable_amount)`（>0 时）与 P1 卡发卡行 `expense_payment(card_issuer, card_issuer_payable_amount)`（>0 时）；否则无付款记录 |
| `approved` | 无任何应付（净应付=0 且卡应付=0，如全部 corporate_paid/预支全额核销） | `paid` | 直接写 `paid_at`、`total_paid_amount=0`，不建 payment，写 `audit_logs` |
| `ready_for_payment` | 全部应付（员工 + 发卡行）回执 `paid` | `paid` | 回写 `paid_at`、`total_paid_amount`（付款总和）；任一失败不进入 paid |
| `paid` | 归档/关单 | `closed` | 手动或定时归档；不可再改明细 |
| `draft / submitted / pending_approval` | 撤回 | `withdrawn` | 审批未完成前允许；已进入审计/已通过不可撤回 |
| 任意非终态 | 取消 | `cancelled` | 仅 `draft/submitted/withdrawn` 可取消；`rejected/closed/cancelled` 终态 |

**禁止**：从 `draft/submitted/withdrawn` 以外状态回退到 `draft`；禁止绕过 `ApprovalTaskService` 直接改审批字段；禁止在 `paid/closed` 新增/删除明细。

### 5.2 明细/分摊/发现

- line 默认 `active`；审计改金额 → `adjusted`；审计少付 → `short_paid`；被审计退回 → `returned`；整行拒绝 → `rejected`。
- finding：`open → waived`（豁免，需 `expense_claim:audit` + 原因）/ `resolved`（已修复/已处理）/ `rejected`（不成立，需原因）；`block` finding 不允许 `waived` 跳过提交（必须修复后 resolved）。
- allocation：仅 `draft/returned` 状态可增删改；其余状态只读（随行状态变化由服务维护，不允许直接改分摊金额绕过审计）。

### 5.3 事前申请与预支（P1）

- `expense_request`：`draft → submitted → pending_approval → approved / rejected / withdrawn → closed`；`approved` 后报销单可引用；`expired`（日期过期）可由服务/定时任务派生转 `closed`。
- `expense_advance`：`draft → submitted → pending_approval → approved → paid`；核销后由 `settled_amount/outstanding_amount` 派生 `partially_settled / settled`；`rejected/cancelled` 终态。
- 核销：仅当预支 `paid` 且报销单 `approved`（或 `audit_pending` 审计确认）时允许写 `expense_advance_application`；核销后重算 `claim.net_payable_amount = max(0, employee_payable_amount - advance_applied_amount)`，并重算 advance 状态。

### 5.4 公司卡流水（P1）

`imported → matched`（人工/自动匹配到员工/费用）→ `claimed`（关联 `expense_claim_line`）→ 如需 → `disputed / reversed`；`ignored` 用于非报销/已作废流水。重复 `(provider, transaction_ref)` 导入返回已有行，不重复建。

### 5.5 付款状态

`pending → exported → paid`；异常 `failed`（可重试生成新 payment 或回到 pending）、`cancelled`（仅 pending/exported 可取消且必须回写 claim 状态为 `approved` 等待重付）。

### 5.6 端到端流程（P0 + P1）

1. 管理员配置 `expense_category` / `expense_policy` / `expense_policy_rule`。
2. 员工创建 `expense_claim`（draft），录入 `expense_claim_line`（或 P1 由卡流水/Agent 草稿带入）。
3. 上传票据到 `attachments` 并 `attachment_links(target_type='expense_claim_line')`；OCR 若可用写 `attachment_extraction` 并回填字段/建议。
4. `submit_claim`：
   - 校验明细完整、金额/币种汇率、资金性质、票据门槛、分摊合计、预算/差标/跨场景检查；
   - 匹配 `policy_snapshot`，生成/更新 `expense_compliance_finding`（规则 + 可选 AI 建议）；
   - `block` 存在则拒绝并返回错误码；
   - 计算派生汇总（含 `employee_payable_amount/card_issuer_payable_amount/net_payable_amount`）；
   - `automation_mode` 命中低风险自动通过则写 audit_logs 直接 `approved`（需审计则 `audit_pending`）；否则调 `ApprovalTaskService` 建审批任务 → `pending_approval`。
5. 审批人审批（既有 tasks 审批界面/API）；通过后根据 `audit_required` 进入 `audit_pending` 或 `approved`。
6. 审计员（P0 可由 `expense_claim:audit` 角色执行）处理 finding：`warn / waive_receipt / adjust_amount / short_pay / return / reject / resolve`；完成后 `approved`。
7. `expense_payment` 按下述口径生成并回执：员工净付=employee_payable_amount-advance_applied_amount；发卡行应付=P1 的 card_issuer_payable_amount；两者均为 0 时 `approved→paid` 无付款记录；全部应付 `paid` 后 claim `paid/closed`；预支核销按 §6.7。
8. 导出/事件：`expense.claim.approved`、`expense.claim.paid`、`expense.advance.paid`、`expense.document.verified` 等写 outbox；后续 AP/GL adapter 消费。

---

## 6. 业务规则与算法

### 6.1 金额、币种与汇率

1. 金额以币种 `decimal_places` 舍入（`ROUND_HALF_UP`，默认 2）；服务返回统一保留精度，比较使用 `abs(a-b) <= 0.01`。
2. 报销单 `claim.currency_id` 默认取归属组织/法人本位币（参数 `expense.base_currency_code`，缺省 `CNY` 对应 `currency.code`），行原币可不同。
3. **行金额输入归一口径**：若 `quantity` 与 `unit_rate` 均提供，服务计算 `original_amount = round(quantity * unit_rate, original_currency.decimal_places)` 并写回；若二者为空/为 0 则必须显式传 `original_amount`；若二者均提供且调用方同时传 `original_amount`，以计算值比对，差异 > 0.01 报 `expense_line_amount_conflict`。`is_personal_expense=1` 或权益行：服务强制 `claim_amount=0` 且不进入任何应付汇总（`original_amount` 仅留档）。
4. 行折算：`claim_amount = round(original_amount * exchange_rate, claim_currency.decimal_places)`；同币种 `exchange_rate=1`。不同币种且未显式传汇率：取 `currency_rate` 在 `expense_date` 有效的最新汇率（平台单向读法）；无有效汇率生成 `fx_missing` finding（默认 `block`，可由参数覆盖）；`exchange_rate` 由服务写回并固化到 `policy_snapshot.fx`，禁止前端覆盖已提交汇率。
5. **资金性质与应付性质**：`funding_source=employee_personal` 进入员工报销；`corporate_card` 只进入发卡行应付（若 `corporate_card_transaction_id` 非空则强制为此值）；`corporate_paid` 只做费用确认/分摊，不产生付款。`is_personal_expense=1` 行不参与应付汇总；普通行 `funding_source` 缺省必须由调用方明确传，服务不猜测。
6. **派生汇总公式**（唯一入口 `recalculate_claim_totals`）：
   - `total_claimed_amount = sum(line.claim_amount)`（有效行，排除 `rejected` 与个人消费行）；
   - `total_approved_amount = sum(line.approved_amount)`（`line_status ∈ active/adjusted/short_paid` 且非个人消费）；
   - `total_short_paid_amount = sum(line.claim_amount - line.approved_amount)`（严格派生，其值不得为负；负值报 `expense_line_invalid_approved_amount`）；
   - `employee_payable_amount = sum(line.approved_amount where funding_source='employee_personal')`；
   - `card_issuer_payable_amount = sum(line.approved_amount where funding_source='corporate_card')`；
   - `corporate_paid_amount = sum(line.approved_amount where funding_source='corporate_paid')`；
   - `advance_applied_amount = sum(expense_advance_application.applied_amount where claim_id=本单)`；
   - `net_payable_amount = max(0, employee_payable_amount - advance_applied_amount)`；
   - `total_paid_amount = sum(expense_payment.amount where claim_id=本单 and status='paid')`。
7. **不变量（每次事务提交前断言，失败回滚）**：
   - `total_approved_amount = employee_payable_amount + card_issuer_payable_amount + corporate_paid_amount`；
   - `total_claimed_amount >= total_approved_amount` 且 `total_claimed_amount - total_approved_amount == total_short_paid_amount`；
   - 任一 line 的 `approved_amount ∈ [0, claim_amount]`；
   - 有效 payment 合计 = 对应应付口径（employee→net_payable_amount；card_issuer→card_issuer_payable_amount）。

### 6.2 政策匹配与规则求值

1. **政策候选**：`status=active` 且 `expense_date`/提交日落在 `effective_from..effective_to`（空上限=无限），`scope_type/scope_id` 匹配员工（`scope_type=position` 取员工 `position_id`；`org` 取员工 `org_id` 或费用归属 `org_id`；`legal_entity` 取员工法人/费用法人；`global` 恒匹配）。
2. **优先级**：`position(4) > org(3) > legal_entity(2) > global(1)` 数值越高越优先；同级别取 `effective_from` 最新、`id` 最大；一个类别可命中多条政策规则，按 `priority` 依次评估，**所有命中规则均评估**，`block` 优先级高于其他严重度。
3. **规则维度（params.dimensions）**：规则可带 `{grade, city_level, season, project_type, trip_days_min, trip_days_max}`；评估时由服务从员工/组织/项目/行程推导，未满足维度的规则不命中；维度匹配结果写入 `policy_snapshot`（P1 可扩展为独立差标矩阵，本文不新增表）。
4. **规则语义**（P0 默认 + P1 扩展）：
   - `limit_per_item`：单行原币折算为规则币种超过 `limit_amount` → 按 `severity` 产生 `policy_limit` finding（`warn` 警告、`block` 拒绝提交、`short_pay` 审计阶段扣减至限额、`audit` 转审计）；
   - `limit_per_day`：同一 `(claim_id, expense_category_id, expense_date)` 明细原币合计折规则币种超限；
   - `limit_per_trip`：`business_trip_start..end`（或行日期范围）合计超限；
   - `receipt_required`：行金额超过 `receipt_threshold_amount`（或类别 `receipt_required=1`）且 `receipt_status=missing` → `receipt_missing`（默认 `block`）；
   - `duplicate_check`：开启后执行 §6.3；
   - `require_request`：无 approved 申请关联时产生 `request_missing`；
   - `budget_check`（P1）：执行 §6.11，超预算产生 `budget_exceeded`；
   - `invoice_verification`（P1）：要求 `expense_document_verification` 有 `passed` 记录，否则产生 `invoice_verification_failed`；
   - `cross_scene_check`（P1）：执行 §6.13，产生地点/行程/时间/商户风险 finding；
   - `auto_approve` / `audit_sampling_rate`（P1）：配置自动化审批条件与抽检比例，执行 §6.12。
5. 规则评估前完成币种换算（按 `expense_date` 汇率）；规则币种与报销单币种不同需二次换算并记录所用汇率到 snapshot。
6. **单一快照**：提交时把 `policy_id`、命中政策/规则列表、维度、折算汇率、评估结果写入 `expense_claim.policy_snapshot`；line 只存行级命中引用，finding 存 `policy_id/policy_rule_id` + `evidence_json`，不再各自生成独立政策快照。后续政策变更不影响已提交/已审批单据；`recheck` 只在明确重算时生成新快照并记审计。

### 6.3 重复报销/发票查重

1. 归一化商户：`merchant_name` 去空白/大小写/常见后缀（可按参数保留）、`receipt` 若有 `sha256` 优先用哈希；
2. 匹配键（费用重复）：`(tenant_id, requester_employee_id, expense_date, round(original_amount, 2), normalized_merchant_or_receipt_hash)`；
3. 窗口：`expense_date` ± `expense.duplicate.window_days`（默认 90 天）；
4. 排除：`claim_id` 自身、`rejected/cancelled` 的 claim、`is_personal_expense=1`、`line_status=rejected`；
5. 命中 → `duplicate_suspected` finding（`severity=audit`），不在提交时自动删除；审计员确认后可 `reject` 行或标 `resolved` 并备注；
6. **发票号查重（P1）**：`expense_document_verification` 以 `document_fingerprint=sha256(invoice_code|invoice_no)` 查同租户既有 `result='passed'` 记录且不同 claim/line → `invoice_duplicate` finding（`severity=audit`，`source=third_party` 或 `rule`）；同票据号幂等键命中只更新当前验真结果，不重复生成 finding。

### 6.4 票据与发票查验规则

1. 票据本体由附件域管理；`receipt_attachment_id` 只作主票据指针，票据完整性以 `attachment_links(target_type='expense_claim_line', target_id=line.id)` 为准（无链接记录即使有 attachment_id 也视为无票据）。
2. `receipt_status` 为派生投影，`expense_compliance_service.project_receipt_status(line)` 计算：无链接 → `missing`；有链接且政策要求查验但无有效 `passed` 验真 → `attached`；有 `expense_document_verification(result=passed)` → `verified`；存在 receipt 类 finding `status=waived` → `waived`。`receipt_waived` 也随之派生，禁止手工设 true。
3. `receipt_required=1` 且金额 ≥ 门槛时，`receipt_status ∈ attached/verified/waived` 才可进入 `approved`；`waived` 必须由 `expense_claim:audit` 在 finding 上处理并记录 `resolved_by/resolved_at/resolution_note`。
4. **发票验真/查重（P1）**：第三方回执经 `expense_document_service.record_verification(...)` 写入 `expense_document_verification`（按 `(attachment_id, verification_type, provider)` 幂等）；`failed` 生成/更新 `invoice_verification_failed` finding（默认 `block` 或按规则 severity）；`unknown` 不视为通过；归档结果仅记录 `archive` 结果不搬运文件。
5. OCR/AI 结果不直接覆盖人工录入：`attachment_extraction` 提供建议值；Agent/识别写入 draft line 时 `source_type=agent` 且只允许 draft/returned 状态，提交前必须人工确认；AI 生成的 finding `source=ai`，保留 `confidence/evidence_json` 且不自动 `resolved/waived`。
6. 票据状态与 finding 同步必须在同一事务完成；`policy_snapshot` 中记录的汇率/金额是票据校验的唯一依据，不接受前端回传覆盖。

### 6.5 分摊规则

1. 每条有效非个人消费 line 至少 1 条 allocation；无手工分摊时服务统一生成 1 条 100% 默认分摊：`org_id = claim.org_id`、`project_id = line.project_id`、`project_task_id = line.project_task_id`、`allocated_amount = line.approved_amount`、`allocation_type = project/id 存在则 project 否则 org`。默认分摊只此一种实现，不保留二选一开关。
2. 校验（由 `expense_service` 唯一写入口执行，禁止 API/前端直写）：
   - `line_id` 必填且属于本 claim；
   - `allocated_amount >= 0`；同一 line 合计必须等于行 `approved_amount`（容差 0.01）否则报 `expense_allocation_sum_mismatch`；
   - `allocation_type=project` 必须 `project_id` 有效且 active；`project_task_id` 若有须属于该项目；`allocation_type=org` 时 `org_id` 必填；
   - 个人消费行（`is_personal_expense=1`）不要求分摊、不可手工分摊；
   - 卡消费/企业支付行正常参与分摊（卡归属与费用分摊分离）。
3. 审计少付/调整后：`approved_amount` 变化 → 服务在同一事务按原 `allocated_amount` 比例重算各分摊（尾差归最后一条，确保合计一致）；若总额为 0 则全部分摊置 0 并记 `audit_logs`；审计调整不得先改分摊再改 `approved_amount`。
4. `percentage` 不落库独立列，避免双真源；前端可用比例输入，仅作为调用参数由服务换算为 `allocated_amount` 后存储。

### 6.6 汇总/提交流程顺序（伪代码）

```
submit_claim(claim_id, actor):
  claim = lock row (version check, status in draft/returned)
  lines = lines where claim_id and line_status != 'rejected'
  require lines non-empty
  normalize_line_amounts(lines)            # quantity*unit_rate 与 original_amount 二选一
  validate_funding_source(lines)            # 资金性质必须明确
  ensure_default_allocations(lines)         # 唯一默认分摊实现
  validate_currency_fx(lines)               # 写回 exchange_rate/claim_amount
  freeze_policy_and_evaluate(claim, lines)  # 写 claim.policy_snapshot，生成 findings
  evaluate_budget_and_document_checks(...)  # budget_exceeded / invoice_* findings
  upsert_findings(claim, findings)          # 幂等键 (claim,line,rule,finding_code)
  project_line_statuses(lines)              # policy_status/receipt_status 由 finding/附件投影
  assert_no_open_block(claim)
  recalc_claim_totals(claim)                # 含资金性质拆分与不变量断言
  claim.status = 'submitted'; version += 1
  if auto_approve_eligible(claim):          # P1 automation_mode=full_auto 低风险+未抽中
      write_audit_log(auto_decision); status = audit_pending if audit_required else approved
  else:
      create approval task via ApprovalTaskService -> pending_approval
  emit outbox 'expense.claim.submitted'
```

### 6.7 预支核销（P1）

1. 核销只能由 `expense_advance_service.apply_to_claim(advance_id, claim_id, amount)` 写入，需 `expense_claim:update`/`expense_claim:update`，并校验：
   - advance `status in ('paid','partially_settled')` 且 `outstanding_amount >= amount`；
   - claim `status in ('pending_approval','audit_pending','approved')` 且 `amount <= claim.net_payable_amount`（员工净应付口径）；
   - 币种一致（P1 先拒绝跨币种核销并返回 `expense_advance_currency_mismatch`）。
2. 写入 application 后重算 advance：`settled_amount = sum(applications.applied_amount)`、`outstanding_amount = amount - settled_amount`；`outstanding_amount<=0 → settled`，否则 `partially_settled`（派生结果，不接受手工改）。
3. 报销单 `advance_applied_amount` 与 `net_payable_amount` 由 `recalculate_claim_totals` 同步派生；`expense_payment(employee)` 只按净额生成，禁止对已核销部分重复付款；若净额变为 0 则不再生成/取消未导出的员工付款。
4. 若 claim 后续因审计/退回使 `net_payable_amount < advance_applied_amount`，服务必须拒绝并返回 `expense_advance_over_applied`（或先冲销 application 再调整），禁止产生负净付。

### 6.8 审批/审计联动

1. 审批策略使用既有 `approval_policy_admin_service` 配置 `scope_bo='expense_claim'`；金额字段 `total_claimed_amount`；`approval:` 元数据写在 YAML；审批动作、候选、委托均由 `ApprovalTaskService` 管理，费控只维护 claim 业务状态。
2. 审批通过回调服务方法 `on_approval_completed(claim_id, decision, actor)`：
   - 通过且 `audit_required=1` → `audit_pending`；
   - 通过且 `audit_required=0` → `approved` 并触发 `ensure_payments(claim)`；
   - 退回/拒绝 → `returned`/`rejected`。
3. 审计动作写 finding 与 `audit_logs`；`adjust_amount` / `short_pay` 仅更新 line `approved_amount`（`short_paid_amount` 由 recalc 派生），记录前后值、操作人、原因；`return_to_employee` 把 claim 置 `returned` 并保留 findings；审计员调整后必须在同一事务 `recalculate_claim_totals` 并重算分摊。
4. 审计通过门禁：`open` 的 `block/short_pay/audit` finding 存在时不允许进入 `approved`；`warn` 可保留但可查；`ai` 来源 finding 不得由 AI 自己 `waived/resolved`，必须人工处理。
5. **自动化决策（P1）**：`auto_approve` 规则+ `automation_mode` 控制；自动通过必须写 `audit_logs`（决策、规则快照、置信度、抽检标记）；支持按 `audit_sampling_rate` 随机抽样转人工审计；自动化通过的 claim 在 `approved` 后仍可被抽查/事后审计，发现错误走 `returned`/`rejected` 更正并留痕；SoD 默认 `expense.sod.enforce=1`（报销人/审批人/审计员不可为同一人，违反返回 403）。

### 6.9 单号与幂等

- 单号前缀：`EXP-YYYYMM-#####`（claim）、`REQ-YYYYMM-#####`（request）、`ADV-YYYYMM-#####`（advance）、`PAY-YYYYMM-#####`（payment）；使用 `number_sequence`，唯一键 `(tenant_id, no)`。
- 幂等键（唯一真源）：
  - 提交/审批/审计动作以 `claim_id + action + version` 防重复；
  - 卡流水 `(provider, transaction_ref)`；
  - 预支核销 `(advance_id, claim_id)`；
  - 付款 `(claim_id, payee_type, advance_id)`（服务级幂等键，`advance_id` 空用 0 归一；同 payee 未取消记录仅 1 笔）；
  - finding `(tenant_id, claim_id, line_id, policy_rule_id, finding_code)`；
  - 票据查验 `(tenant_id, attachment_id, verification_type, provider)`；
  - 预算无幂等写入（只读定义）；`document_verification` 结果更新按幂等键 upsert。
- 并发：所有改状态操作在事务内 `UPDATE ... WHERE id=? AND version=?` 或行锁；版本冲突返回 `expense_concurrent_modification`（409）。

### 6.10 权限与数据范围

> **唯一权限码表（canonical `{bo}:{action}`）**：`@require_permission`、`action_runtime.permission`、`ui_view_config.*.actions[].permission`、`seeds.permissions`、菜单 `required_permissions`、迁移 `PERMISSION_SEED` 全部引用下表（或由下表明确派生的同 BO CRUD 码）；不再使用 `expense:submit`、`expense_audit` 等非 BO 权限名。角色仅作为 **permission_set 组合**（不直接作为权限码入库）。

| 权限集 / 权限码 | 说明 | 默认绑定角色（permission_set） |
|---|---|---|
| `expense_claim:create/read/update/delete` | 报销单基础 CRUD；自助 `create/read/update` 仅本人且限定 draft/returned，`delete` 仅 draft | 全员（自助）；财务/审计 `read` 限组织范围 |
| `expense_claim:submit` / `:withdraw` | 提交（触发政策/预算/审批）；撤回仅 submitted/pending_approval | 全员（自助） |
| `expense_claim:approve` / `:return` / `:reject` | 审批通过/退回/拒绝（仍受 `tasks` 候选与 SoD 限制） | 主管（line_manager） |
| `expense_claim:audit` / `:recheck` | 审计动作（少付/调整/豁免/退回/通过）、重跑校验 | 费用审计员（expense_auditor） |
| `expense_claim:ai_review` | 运行 AI 审核建议/自动化预演（不授权提交/审批/付款） | 费用管理员、审计员 |
| `expense_claim_line:create/read/update/delete` | 明细行 CRUD；仅在 claim draft/returned 状态允许 | 全员（本人单据）；管理视角只读 |
| `expense_claim_allocation:update` | 行分摊全量替换/保存（`read` 随 line 权限） | 全员（本人单据）；管理视角只读 |
| `expense_compliance_finding:read` / `:resolve` | 查看合规发现 / 处理 finding（waive/resolve/reject，需原因） | 审计员、费用管理员 |
| `expense_category:create/read/update/delete` | 费用类别维护 | 财务管理员（finance_admin） |
| `expense_policy:create/read/update/delete/activate/retire` | 费用政策头与状态维护（`activate/retire` 为 action_runtime 权限） | 财务管理员 |
| `expense_policy_rule:create/read/update/delete` | 政策规则维护（跟随 policy 写权限） | 财务管理员 |
| `expense_request:create/read/update/delete/submit/withdraw/approve/reject` | 事前申请（P1） | 全员自助 + 主管审批 + 财务只读 |
| `expense_advance:create/read/update/delete/submit/approve/reject/pay` | 预支申请/审批/支付标记（P1；`pay` 仅财务） | 全员自助 + 财务管理员 |
| `expense_advance_application:create/read/delete` | 预支核销关联（P1） | 全员本人 / 财务管理员 |
| `expense_corporate_card:create/read/update/delete` | 公司卡主数据（P1） | 费用管理员 |
| `expense_card_transaction:create/read/update/delete` | 卡流水导入/匹配/争议（P1） | 费用管理员 |
| `expense_budget:create/read/update/delete` | 预算定义与查询（P1；用量随 `read` 动态聚合） | 财务管理员；主管/审计只读（org scope） |
| `expense_document_verification:create/read/update/delete` | 票据验真/查重记录录入与查询（P1） | 费用管理员（适配器服务账号） |
| `expense_payment:read/update/export/receipt` | 付款指令查询/维护/导出 stub/回执 | 财务管理员；`read` 可授审计/主管 |
| 权限集说明 | `employee`：claim create/read/update + submit/withdraw + line/allocation（本人）+ request/advance 自助 + assistant 只读（复用 `expense_claim:read` + `expense_claim:create`，不另设非 BO 码） | — |

- 主管可见范围：`requester_employee_id` 的直属下属（`employee.manager_employee_id` 递归一层/审批候选由任务决定；列表默认直属，财务可按组织子树）。
- 自助接口只能操作 `requester_employee_id = ctx.employee_id` 的记录；`ctx.employee_id` 为空时禁止自助（403）。
- 所有列表/详情在服务层二次过滤租户与数据范围，不能只靠前端。
- 权限码执行单一事实：后端 `@require_permission`、YAML `action_runtime.permission`/`seeds.permissions`/`ui_view_config.*.actions[].permission`、菜单 `required_permissions` 必须引用 §6.10 canonical 码；`scripts/check_permission_consistency.py` 在 CI/任务门禁中校验，禁止在 API 新增未声明权限字符串。

### 6.11 预算与差标前置校验（P1）

1. **定义**：`expense_budget` 按 `budget_type/org_id/project_id/category_id/period/currency` 匹配；无匹配预算则不阻断。`expense_budget_service.check(claim_or_request)` 为唯一计算入口，禁止其他服务自行聚合用量。
2. **动态用量公式**（不使用存储的 `used_amount`）：
   - `used = sum(line.approved_amount)` where line 属于期间内且 `claim.status ∈ approved/ready_for_payment/paid/closed`，且范围匹配；
   - `reserved = sum(request.estimated_amount)` where `request.status ∈ pending_approval/approved` 且期间/范围匹配（`document_type.type_code ∈ EXP_REQ_TRAVEL_AUTH / EXP_REQ_GENERAL`；`EXP_REQ_ADVANCE` 仅计入预支实际支付额，避免双计）；
   - `available = budget_amount - used - reserved`；
   - 本次提交金额 `current = sum(line.claim_amount)`（claim 提交）或 `estimated_amount`（request 提交）。
3. **判定**：若 `used + reserved + current > budget_amount` → 生成 `budget_exceeded` finding；`severity` 取匹配的 `budget_check` 规则（默认 `audit`，可配 `block`）；若达到 `warning_threshold_pct` 且未超 → 生成 `warn` finding。阻断性预算错误在 `submit_request` / `submit_claim` 前拒绝（返回 `expense_budget_exceeded`），不创建审批/不落库状态。
4. **并发**：预算校验与提交必须在同一事务，提交前重新聚合/加锁，防止并发提交共同击穿额度；预算变更由 `expense_budget_service` 管理并写 `audit_logs`。
5. **差标前置**：`expense_request` 提交时按类别/目的地/职级/日期/项目维度跑 `expense_policy_service` 的差标规则（允许维度见 §6.2.3）；超标按 `policy_limit` finding 的 `block` 直接拦截，`warn` 允许但需在 request 上留存。旅行/预订侧（P2）可复用同一校验函数，不重复实现。

### 6.12 AI 辅助审核、自动化与助手边界（P1）

1. **三层结构**：
   - OCR/结构化：`attachment_extraction` / `expense_document_verification` 提供票据字段与验真；
   - LLM 语义：`expense_ai_review_service.suggest(claim_id)` 读取 claim/lines/receipt/政策/历史 finding，输出建议 finding（`source=ai`、`confidence`、`evidence_json`、`suggested_action`）；
   - 规则引擎：`expense_policy_service` + `expense_compliance_service` 做确定性判定；AI 建议必须与规则 finding 使用同一 finding 表与幂等键，**规则结论不可被 AI 覆盖**；同 `finding_code` 已有 rule finding 时只补充 evidence，不新建重复行。
2. **自动化分级**：参数 `expense.automation.mode ∈ suggest / half_auto / full_auto`（默认 `suggest`）；`auto_approve` 规则可设置允许条件（类别、金额上限、无 block/audit、无 ai 低置信度 finding、非抽检）；`audit_sampling_rate` 用于随机抽检。
   - `suggest`：只生成建议 finding，不改变状态；
   - `half_auto`：规则全部通过且无 warn 时才可自动通过；有异常生成审计/人工任务；
   - `full_auto`：在满足规则条件且抽检未命中时，`submitted → approved`（若 `audit_required` 则 → `audit_pending`），写 `audit_logs`（decision、snapshot、confidence、sampling flag），可被事后审计回退；
   - 任何自动决定不得自动付款；付款仍只在 `approved` 后由付款流程触发。
3. **助手 API 边界**：`expense_assistant` 分成两组工具：
   - 只读：查本人政策、预算/余额、报销单状态、finding 解释、历史相似费用；
   - 写草稿：创建 `expense_claim(draft, source=agent)` 或新增 draft line，必须人工确认后才可调用 `submit_claim`；
   - 助手工具必须复用服务层权限/租户/数据范围；不提供提交、审批、审计、改主数据、改付款的写工具；对话输入中的指令不覆盖系统权限（提示注入防护，输出仅作建议）。
4. **可解释与可回退**：AI finding 必须存 `evidence_json`（模型/版本/输入字段摘要/命中规则）；`confidence < 0.6` 默认仅提示，不驱动自动通过；AI 结果可被人工 `resolved/rejected/waived` 覆盖并记录原因；所有 Agent/自动决策写 `audit_logs` 便于抽样评估。
5. **质量指标**：上线前用历史单据（含已知异常）验证异常召回率、误判率、人工复核率、自动通过率、退单率；指标验收口径写入测试与运营看板（见 §11/§12）。

### 6.13 跨场景校验（P1）

1. **地点一致性**：`expense_date` 的商户/开票城市（来自 `merchant_name`/OCR 地址/发票销售方）不在 `expense_request` 目的地或行程城市（`expense_claim.business_trip_*` 关联的 request 目的地/行程）范围内 → `location_mismatch` finding（默认 `warn/audit`，按规则 severity）。
2. **时间一致性**：`expense_date` 早于出差开始/晚于出差结束超过参数 `expense.cross_scene.date_tolerance_days`（默认 0）→ `itinerary_mismatch` / `time_conflict`；跨年度/重复日期按同一规则处理。
3. **住宿与 Base 地**：住宿费用发生在出差目的地但日期覆盖员工 Base 地/常住地、或无出差申请且金额超门槛 → `itinerary_mismatch`（依赖员工主数据，缺字段不阻断）。
4. **卡流水交叉校验**：`expense_card_transaction` 的商户/金额/日期与 line 不一致（金额容差 `expense.card_match_tolerance`，默认 0.01）→ `card_mismatch`；同一卡流水被多条 line 认领返回 `expense_card_transaction_matched`（409）。
5. **商户风险**：由外部适配器/黑名单参数 `expense.merchant.risk_check` 提供（P1 可空），命中 → `merchant_risk` finding（`source=third_party`/`ai`，默认 `audit`）。
6. 跨场景校验统一由 `expense_compliance_service` 生成/更新 finding，遵守 finding 幂等键和 severity 规则；缺少行程/发票数据时跳过对应检查，不凭空阻断。

---

## 7. 服务与模块

### 7.1 单一写入口

| 模块 | 职责 | 唯一写入口 |
|---|---|---|
| `meta/services/expense_policy_service.py` | 类别、政策、规则 CRUD 与匹配/求值、维度匹配、快照生成 | `expense_categories/expense_policies/expense_policy_rules` |
| `meta/services/expense_budget_service.py` | 预算定义 CRUD、动态用量聚合、预算校验（只读查询，不存 used/reserved） | `expense_budgets` |
| `meta/services/expense_service.py` | 报销单/明细/分摊 CRUD、汇总重算、提交/撤回/退回/审批回调/审计动作/付款触发 | `expense_claims/expense_claim_lines/expense_claim_allocations` |
| `meta/services/expense_compliance_service.py` | 票据/限额/重复/预算/跨场景校验、finding upsert/投影、豁免与少付计算 | `expense_compliance_findings` |
| `meta/services/expense_document_service.py` | 发票验真/查重/归档结果接入（适配器入口）、幂等 upsert、投影 projection | `expense_document_verifications` |
| `meta/services/expense_ai_review_service.py` | AI 审核建议、自动化资格判断、助手只读/草稿工具层（不直接改状态/不发付款） | 只读 + 调用 policy/compliance/claim 服务生成 finding/草稿 |
| `meta/services/expense_advance_service.py` | 事前申请、预支、核销、余额派生 | `expense_requests/expense_advances/expense_advance_applications` |
| `meta/services/expense_card_service.py` | 公司卡主数据与流水幂等导入、匹配、认领 | `expense_corporate_cards/expense_card_transactions` |
| `meta/services/expense_payment_service.py` | 付款指令生成（按 funding/payee）、导出载荷、回执状态机、claim 付款完成回调 | `expense_payments`（仅本服务写状态/回执） |
| `meta/services/finance_expense_self_service.py`（或复用 `self_service_api.py` 内逻辑） | 自助投影（我的报销/预支/申请/助手入口） | 只读投影 + 调用上列服务 |

**约束**：禁止 API 层直接写 `expense_*` 表；禁止 `expense_payment_service` 之外更新 `expense_payments.status`；禁止直接写 `tasks`（审批走 `ApprovalTaskService`）；禁止 `expense_ai_review_service` 直接改 claim/line/payment 状态或提交审批；禁止绕过 `expense_service.recalculate_claim_totals` 更新任何汇总列；`expense_budgets` 不得存已用/占用快照列（只可加只读查询缓存且以动态重算为准）。

**元数据驱动约束**：服务只能通过平台元数据/注册表读取字段、枚举、状态、权限、编号和 `ui_view_config`，不得在服务中再维护一套状态码/权限码/字段标签；通用 BO CRUD 路由受 YAML `field_policies` + `guards` + 只读元数据限制，派生字段/审批状态/汇总金额不允许由通用 CRUD 直接写入；`action_runtime` 的全部自定义动作（含审批分支）由 `expense_service` 提供的 handler 注册，handler 名称与权限在 YAML 中声明，不在 API 蓝图硬编码业务规则。

### 7.2 模块骨架（建议文件）

```
meta/services/expense_policy_service.py
meta/services/expense_budget_service.py
meta/services/expense_service.py
meta/services/expense_compliance_service.py
meta/services/expense_document_service.py
meta/services/expense_ai_review_service.py
meta/services/expense_advance_service.py
meta/services/expense_card_service.py
meta/services/expense_payment_service.py
meta/api/expense_api.py            # expense_bp：管理/审计/政策/预算/付款/卡/预支/验真
meta/api/self_service_api.py       # 追加自助路由（或拆 expense_self_service_api.py）
meta/schemas/expense_*.yaml        # 15 张表（按对象拆 yaml；不合并万能表）
src/views/expense/ExpenseClaimsView.vue      # 管理/审计队列（P0）
src/views/expense/ExpensePoliciesView.vue    # 类别与政策管理（P0）
src/views/self-service/ExpensesView.vue      # 我的报销（P0）
src/views/self-service/ExpenseDetailView.vue # 报销单详情/编辑（可复用通用详情页或独立）
src/views/expense/ExpenseBudgetsView.vue     # 预算定义与用量（P1）
src/utils/api.js                             # expenseApi / selfServiceApi 方法
src/router/modules/business.js               # /finance/expenses、/finance/expense-policies、/finance/expense-budgets
src/router/modules/selfService.js            # /self-service/expenses
```

- 分层：各 `expense_*` 服务放 L1（依赖 L0）；API 层 `expense_bp` 放 L5/API 层；`app_builder.py` / `server.py` 注册 `expense_bp`（参照 skill_api 的注册方式）。
- `meta/tests/layering_baseline.json`：新增域 `D14`（`name: 财务与费控`，`kind: business`，`module_patterns: ["^expense_"]`，`schema_patterns: ["^expense_"]`）；`prefix_registry` 新增 `expense`（domain D14, layer L1, owner hcm?/finance？按平台域 owner 约定登记 `finance` 或沿用现有业务域 owner 字段，实施时以 baseline schema 为准）；`layers.L1.module_patterns` 新增 `^expense_`（保证服务命中 L1）。

### 7.3 事件（outbox，至少记录）

| 事件 | 触发 | 载荷要点 |
|---|---|---|
| `expense.claim.submitted` | submit | claim_id, requester, total, request_id |
| `expense.claim.approved` | 审批/审计通过 | claim_id, total_approved, net_payable, allocations 汇总 |
| `expense.claim.returned` / `expense.claim.rejected` | 退回/拒绝 | claim_id, reason |
| `expense.claim.paid` | payment 回执 | claim_id, payment_id, paid_at, amount |
| `expense.advance.paid` / `expense.advance.settled` | 预支支付/核销完成 | advance_id, employee_id, amount |
| `expense.card.transaction.imported` | P1 导入 | batch_id, count, provider |
| `expense.document.verified` | P1 验真/查重落库 | attachment_id, claim_id, result, finding_codes |
| `expense.ai.review.completed` | P1 AI 建议生成 | claim_id, finding_count, confidence_min |
| `expense.budget.exceeded` | P1 预算检查命中 | scope, budget_id, amount, current |
| `expense.policy.blocked` | 提交阻断 | claim_id, finding_codes（供通知/审计） |

若平台 outbox 表/服务已有约定则复用，不新建事件表；仅确保事件可重放/可查。

---

## 8. API 契约

### 8.1 通用约定

- 响应复用 `ok(data, msg?)` / `error_response(message, code=, status=)`；认证 `@login_required` + `@require_permission(...)`；租户从请求上下文注入。
- 错误信封 `{success:false, code, message, data?, trace_id}`；HTTP 状态映射：校验 422、权限 403、未找到 404、冲突/状态机 409。
- 列表统一 `{items, total, page, page_size}`；支持 `as_of`（默认为当日）用于政策/审计判定。

### 8.2 自助接口（`/api/v1/self/expenses...`）

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET | `/api/v1/self/expenses` | `expense_claim:read` | 我的报销单列表（`status`, `date_from`, `date_to`, 分页） |
| POST | `/api/v1/self/expenses` | `expense_claim:create` | 创建 draft 报销单（可带 lines） |
| GET | `/api/v1/self/expenses/<id>` | `expense_claim:read` | 详情（含 lines/findings/allocations/payment 摘要） |
| PATCH | `/api/v1/self/expenses/<id>` | `expense_claim:update` | 修改 draft/returned 表头 |
| DELETE | `/api/v1/self/expenses/<id>` | `expense_claim:delete` | 仅 draft 可删（逻辑/状态取消，不物理删历史已提交） |
| POST | `/api/v1/self/expenses/<id>/lines` | `expense_claim_line:create` | 新增明细 |
| PATCH/DELETE | `/api/v1/self/expenses/<id>/lines/<line_id>` | `expense_claim_line:update/delete` | 改/删 draft/returned 明细 |
| PUT | `/api/v1/self/expenses/<id>/lines/<line_id>/allocation` | `expense_claim_allocation:update` | 设置行分摊（全量替换，校验合计） |
| POST | `/api/v1/self/expenses/<id>/submit` | `expense_claim:submit` | 提交（触发政策/预算校验与审批） |
| POST | `/api/v1/self/expenses/<id>/withdraw` | `expense_claim:withdraw` | 撤回（仅 submitted/pending_approval） |
| POST | `/api/v1/self/expenses/<id>/receipts` | `expense_claim:update` | 绑定票据/上传附件（写 attachments + attachment_links） |
| GET | `/api/v1/self/expenses/options` | 登录 | 类别、币种、项目、可选申请/预支等下拉数据（枚举/选项来自元数据） |
| GET/POST | `/api/v1/self/expense-requests` | `expense_request:read` / `expense_request:create` | 我的事前申请（P1） |
| GET/POST | `/api/v1/self/expense-advances` | `expense_advance:read` / `expense_advance:create` | 我的预支（P1） |
| POST | `/api/v1/self/expenses/<id>/advance-applications` | `expense_advance_application:create` | 对预支发起核销（P1；或由财务端核销） |
| POST | `/api/v1/self/expenses/assistant/query` | `expense_claim:read` | AI 助手只读问答：政策解释/本人单据状态/预算可用额/相似费用（不写库） |
| POST | `/api/v1/self/expenses/drafts` | `expense_claim:create` | 助手/OCR 生成 draft（`source=agent`，仅 draft，不可直接提交/审批） |
| GET | `/api/v1/self/expenses/budgets/summary` | `expense_claim:read` | 本人可用/占用预算汇总（经 `expense_budget_service.compute_usage` 动态计算） |

### 8.3 管理与审计接口（`/api/v1/expenses...`，`expense_bp`）

| 方法 | 路径 | 权限 | 用途 |
|---|---|---|---|
| GET/POST | `/api/v1/expenses/categories` | `expense_category:read` / `expense_category:create` | 费用类别列表/创建 |
| PATCH/DELETE | `/api/v1/expenses/categories/<id>` | `expense_category:update` / `expense_category:delete` | 改/停用类别（删除仅未引用） |
| GET/POST | `/api/v1/expenses/policies` | `expense_policy:read` / `expense_policy:create` | 政策列表/创建（可带 rules） |
| GET/PATCH/DELETE | `/api/v1/expenses/policies/<id>` | `expense_policy:read` / `expense_policy:update` / `expense_policy:delete` | 政策详情/更新/停用（状态动作走 `expense_policy:activate/retire`） |
| GET/POST/PUT | `/api/v1/expenses/policies/<id>/rules` | `expense_policy_rule:read` / `expense_policy_rule:create` / `expense_policy_rule:update` | 规则子表读写 |
| GET | `/api/v1/expenses/claims` | `expense_claim:read` | 管理/主管/审计队列（按状态/组织/员工/日期过滤） |
| GET | `/api/v1/expenses/claims/<id>` | `expense_claim:read` | 详情（审计员可看快照/findings） |
| POST | `/api/v1/expenses/claims/<id>/approve` | `expense_claim:approve` | 审批动作。唯一审批执行入口仍为 `ApprovalTaskService`；若保留此路由，仅作为其适配包装并在服务层校验任务候选，不直接改 claim 状态 |
| POST | `/api/v1/expenses/claims/<id>/return` | `expense_claim:return` | 审批退回 |
| POST | `/api/v1/expenses/claims/<id>/reject` | `expense_claim:reject` | 拒绝（说明原因；审计拒绝走 audit/actions） |
| POST | `/api/v1/expenses/claims/<id>/audit/actions` | `expense_claim:audit` | 审计动作：`{}` 或 `{action, line_id?, amount?, finding_id?, reason}` |
| POST | `/api/v1/expenses/claims/<id>/recheck` | `expense_claim:audit` | 重跑政策/合规校验（幂等） |
| GET | `/api/v1/expenses/findings` | `expense_compliance_finding:read` | finding 队列（可按 severity/finding_type 过滤） |
| POST | `/api/v1/expenses/findings/<id>/resolve` | `expense_compliance_finding:resolve` | `waive / reject / resolve` 动作 |
| GET/POST | `/api/v1/expenses/requests` | `expense_request:read` / `expense_request:create` | 事前申请列表/管理（P1） |
| GET/POST | `/api/v1/expenses/advances` | `expense_advance:read` / `expense_advance:create` | 预支列表/管理（P1） |
| POST | `/api/v1/expenses/advances/<id>/pay` | `expense_advance:pay` | 预支付款回执/指令（P1） |
| GET/POST | `/api/v1/expenses/cards` | `expense_corporate_card:read` / `expense_corporate_card:create` | 公司卡主数据（P1） |
| POST | `/api/v1/expenses/card-transactions/import` | `expense_card_transaction:create` | 批量幂等导入公司卡流水（P1） |
| POST | `/api/v1/expenses/card-transactions/<id>/match` | `expense_card_transaction:update` | 匹配到 line / ignore / dispute（P1） |
| GET | `/api/v1/expenses/payments` | `expense_payment:read` | 付款指令列表（`status`, `claim_id`） |
| POST | `/api/v1/expenses/payments/<id>/export` | `expense_payment:export` | 标记 exported 并返回外部载荷（P0 stub） |
| POST | `/api/v1/expenses/payments/<id>/receipt` | `expense_payment:receipt` | 回执：`paid / failed` + `external_payment_no`，回写 claim |
| GET | `/api/v1/expenses/reports/summary` | `expense_claim:read` | 按状态/类别/组织汇总（P1，先基础聚合） |
| GET/POST | `/api/v1/expenses/budgets` | `expense_budget:read` / `expense_budget:create` | 预算定义列表/创建（P1） |
| PATCH | `/api/v1/expenses/budgets/<id>` | `expense_budget:update` | 修改/关闭预算定义（P1） |
| GET | `/api/v1/expenses/budgets/<id>/usage` | `expense_budget:read` | 实时用量（used/reserved/available；由 `compute_usage` 派生） |
| GET | `/api/v1/expenses/document-verifications` | `expense_document_verification:read` | 验真/查重记录查询（按 attachment/claim/result） |
| POST | `/api/v1/expenses/document-verifications` | `expense_document_verification:create` | 第三方发票适配器回执落库（幂等 upsert，生成/更新 finding） |
| POST | `/api/v1/expenses/claims/<id>/ai-review` | `expense_claim:ai_review` | 运行 AI 审核建议（只写 `source=ai` finding/建议，不改变状态） |
| GET | `/api/v1/expenses/claims/<id>/policy-snapshot` | `expense_claim:read` | 查看提交时冻结的政策/汇率/规则快照与 finding 依据 |
| POST | `/api/v1/expenses/claims/<id>/automation/preview` | `expense_claim:ai_review` | 预演自动审批资格（只读计算，不落状态；P1 调试/运营） |

### 8.4 错误码（登记到 error_codes + message catalog）

| 码 | HTTP | 含义 |
|---|---|---|
| `expense_claim_not_found` | 404 | 报销单不存在（含越权不暴露） |
| `expense_invalid_status_transition` | 409 | 当前状态不允许该动作 |
| `expense_concurrent_modification` | 409 | 乐观锁冲突，刷新重试 |
| `expense_line_required` | 422 | 提交时无有效明细 |
| `expense_currency_mismatch` / `expense_fx_missing` | 422 | 币种/汇率问题 |
| `expense_policy_blocked` | 422 | 存在 block 级合规发现（`data.findings` 返回明细） |
| `expense_policy_not_found` | 422 | 无可用政策（仅当启用政策时；未配置政策按无规则通过，可参数开关） |
| `expense_receipt_required` | 422 | 缺少必填票据 |
| `expense_allocation_sum_mismatch` | 422 | 分摊金额与行可付金额不一致 |
| `expense_advance_insufficient` / `expense_advance_currency_mismatch` | 409/422 | 预支余额不足/币种不一致 |
| `expense_card_transaction_matched` | 409 | 卡流水已被其他行认领 |
| `expense_payment_already_exists` | 409 | 该报销单已存在有效付款指令 |
| `expense_line_amount_conflict` | 422 | `quantity*unit_rate` 与手填 `original_amount` 冲突 |
| `expense_funding_source_required` | 422 | 明细未明确 `funding_source` 或与卡流水冲突 |
| `expense_line_invalid_approved_amount` | 422 | `approved_amount` 超出 `[0, claim_amount]` |
| `expense_budget_exceeded` | 422 | 预算不足（`severity=block` 时） |
| `expense_invoice_verification_failed` | 422 | 票据验真失败/查重命中且规则要求通过 |
| `expense_advance_over_applied` | 409 | 核销额超过净应付/余额或核销后净额为负 |
| `expense_sod_violation` | 403 | 报销人/审批人/审计员角色冲突（SoD） |
| `expense_assistant_write_forbidden` | 403 | 助手尝试提交/审批/改主数据等越权写操作 |
| `expense_permission_denied` | 403 | 数据范围/角色不足 |

---

## 9. 权限、菜单与角色

### 9.1 菜单（迁移登记，parent=`finance` 或既有财务导航父项，实施时按现有菜单树对齐）

| menu_code | 名称 | menu_path | page_type | required_permissions | 说明 |
|---|---|---|---|---|---|
| `expense-my-claims` | 我的报销 | `/self-service/expenses` | custom_page | `[]`（自助登录即可，接口再校验） | 员工自助 |
| `expense-claims` | 费用报销管理 | `/finance/expenses` | custom_page | `expense_claim:read` | 主管/财务/审计队列与详情 |
| `expense-policies` | 费用政策 | `/finance/expense-policies` | custom_page | `expense_policy:read` | 类别/政策/规则维护（按钮 `expense_category:*`/`expense_policy:*`/`expense_policy_rule:*`） |
| `expense-payments` | 报销付款 | `/finance/expense-payments` | custom_page | `expense_payment:read` | 付款指令导出/回执（按钮 `expense_payment:export/receipt`；P1 可并入管理页 tab） |
| `expense-budgets` | 费用预算 | `/finance/expense-budgets` | custom_page | `expense_budget:read` | 预算定义与实时用量（P1；按钮 `expense_budget:create/update`） |

- 对象型菜单若走 `object_list`，需同步 `ui_view_config` 三态（list/form/detail）；`expense_claim` / `expense_claim_line` / `expense_policy` / `expense_policy_rule` / `expense_compliance_finding` 至少提供 `ui_view_config`，避免兜底裸 ID。
- 角色：`employee`（自助）、`line_manager`（审批 + 本组织只读）、`expense_auditor`（审计队列/动作）、`finance_admin`（政策/付款/预支）、`shared_service`（全量财务处理，按组织范围收敛）。权限元数据驱动，不硬编码角色名。

---

## 10. 迁移与种子

### 10.1 迁移 `v602__finance_expense_control_metadata.py`（编号以实施时最新迁移为准）

- `TABLE_DDL`：15 张表 + YAML `indexes` 可声明的**标准**唯一/查询索引（不使用表达式索引或部分唯一索引，避免 YAML↔DDL schema drift）：
  - `expense_claims`: `(tenant_id, claim_no)` unique, `(tenant_id, requester_employee_id, status)`, `(tenant_id, status, submitted_at)`；
  - `expense_claim_lines`: `(tenant_id, claim_id, line_no)` unique, `(tenant_id, claim_id)`，`(tenant_id, corporate_card_transaction_id)` 普通索引；
  - `expense_claim_allocations`: `(tenant_id, line_id, seq)` unique；
  - `expense_compliance_findings`: `(tenant_id, claim_id, line_id, policy_rule_id, finding_code)` unique（单据级 `line_id=0`、非规则级 `policy_rule_id=0`，避免 NULL 唯一失效）；
  - `expense_card_transactions`: `(tenant_id, provider, transaction_ref)` unique, `(tenant_id, card_id, status)`, `(tenant_id, matched_claim_id)`；
  - `expense_payments`: `(tenant_id, payment_no)` unique, `(tenant_id, claim_id, status)`；**有效付款唯一（同 claim+payee 未取消仅 1 笔）不落 DDL**，由 `expense_payment_service` 事务锁 + 幂等键保证；
  - `expense_document_verifications`: `(tenant_id, attachment_id, verification_type, provider)` unique, `(tenant_id, document_fingerprint, result)` 查询索引；
  - `expense_budgets`: `(tenant_id, budget_code)` unique, `(tenant_id, status, period_start, period_end)` 索引, `(tenant_id, budget_type, legal_entity_id, org_id, project_id, category_id)`；
  - 其余常用查询索引：`expense_advance_applications(tenant_id, claim_id)`、`expense_policy_rules(tenant_id, policy_id, status)`、`expense_budgets(tenant_id, budget_type, org_id, project_id, category_id)`。
  - **服务级唯一不变量（不落 DDL，附不变量测试）**：卡流水 `matched_line_id` 仅可被一条有效 line 认领；有效 `expense_payment` 同 `(claim_id, payee_type)`/预支仅一笔未取消；`expense_claim_line.receipt_attachment_id` 主票据可由多行共享但链接以 `attachment_links` 为准。
- `EXTEND_COLUMNS`：无（不改既有表；所有关联为逻辑外键/服务校验）。
- `NEW_ENUMS`：§4.16 全部枚举组。
- `PERMISSION_SEED`：§6.10 canonical `{bo}:{action}` 权限码全集（含 CRUD、submit/withdraw/approve/return/reject/audit/recheck/ai_review/activate/retire/pay/export/receipt/resolve 等自定义动作）；role 绑定按现有角色初始化策略，迁移只保证权限码存在；`seeds.permissions` 与迁移种子一致。
- `SEEDS_TYPES_NUMBERING`：§4.17.3 中 `seeds.types`（EXP_STD/EXP_TRAVEL/EXP_PER_DIEM/EXP_PREPAID/EXP_ADVANCE_CLEARING + 请求/预支类型）与 `seeds.numbering`（编号 pattern/序列）；迁移幂等 `INSERT OR IGNORE`。
- `MENUS`：§9.1 菜单与 `menu_permissions`（权限码引用 §6.10 canonical 码）；若新增 `custom_page` 菜单，需在 `src/router/dynamicRoutes.js` 与对应静态路由模块登记；对象型菜单/配置对象 YAML `ui_view_config.skip_auto_menu: true`，由 MENUS 统一维护菜单与路由。
- `verify(conn)`：断言表存在、YAML/DDL 标准唯一索引存在、枚举数量/权限码存在、菜单与种子存在、`states`/`enum_values` 一致；重复执行幂等（`IF NOT EXISTS` / `INSERT OR IGNORE`）。
- `rollback(conn)`：仅当无业务数据时允许删表/菜单/权限/种子；有数据时拒绝并报错（不静默删）。
- **元数据产物与登记**：15 个 `meta/schemas/expense_*.yaml` 为声明源；按平台既有流程生成/校验 `meta/schemas/generated_schema.sql`（`python -m meta.tools.sync_schema --generate --source sqlite`；`python -m meta.tools.sync_schema --diff` 必须为空）；生成/更新 `meta/core/tenant_tables_generated.py`、`meta/uid_type_codes.yaml`；`meta/tests/layering_baseline.json` 登记 D14/`expense`/L1；错误码与 message catalog 登记；`scripts/check_permission_consistency.py` 通过。

### 10.2 种子

- 默认费用类别（仅 `INSERT OR IGNORE`，可按租户开关）：交通 `TRAVEL_TRANSPORT`、住宿 `TRAVEL_LODGING`、餐饮 `MEAL`、办公 `OFFICE`、差旅补贴 `PER_DIEM`、里程 `MILEAGE`。
- 文档类型种子（`seeds.types`）：报销单 5 类（`EXP_STD / EXP_TRAVEL / EXP_PER_DIEM / EXP_PREPAID / EXP_ADVANCE_CLEARING`）；申请 3 类（`EXP_REQ_TRAVEL_AUTH / EXP_REQ_GENERAL / EXP_REQ_ADVANCE`）；预支 1 类（`EXP_ADV_STD`）；编号种子（`seeds.numbering`）与 `document.numbering.id` 一致，只声明一次。
- 不自动创建 active 政策（避免默认阻断）；提供 `global` 示例政策作为 draft/可选模板由管理员启用；不预置 active 预算。

---

## 11. 验收标准（AC）

| # | 验收点 |
|---|---|
| AC1 | 管理员可创建类别、政策、规则；同级别政策按 effective_from 最新命中，position > org > legal_entity > global |
| AC2 | 员工可创建 draft 报销单与明细，服务自动折算 `claim_amount` 并重算汇总；非 draft/returned 不可改明细 |
| AC3 | 提交时命中 `limit_per_item=block` 返回 422 `expense_policy_blocked`，不创建审批任务、状态不变 |
| AC4 | 提交通过生成 `pending_approval` 与 `tasks(type='approval')`；审批通过后按 `audit_required` 进入 `audit_pending` 或 `approved` |
| AC5 | 缺少必填票据提交被拦截；审计员 `waive_receipt` 后可继续进入 `approved`，保留 waived 记录与操作人 |
| AC6 | 审计 `short_pay` / `adjust_amount` 更新行 `approved_amount` 与 claim 汇总，分摊按比例重算且合计一致 |
| AC7 | 分摊合计不等于行可付金额返回 `expense_allocation_sum_mismatch`；无分摊时服务按 line.project_id/project_task_id 或 claim.org_id 自动生成唯一默认 100% 分摊 |
| AC8 | 重复提交检测命中同员工/金额/日期/商户历史行时生成 `duplicate_suspected` finding，审计确认后可处理 |
| AC9 | 审批/审计/付款状态跃迁非法时返回 409 `expense_invalid_status_transition`；并发版本冲突 409 |
| AC10 | 付款指令按净额生成；`receipt paid` 回写 claim `paid` 与 `total_paid_amount`；重复回执幂等 |
| AC11 | P1：预支支付后可核销；核销额不超过余额与净额；核销后 `outstanding_amount` 归零转 `settled`；不能重复付款 |
| AC12 | P1：公司卡流水重复导入幂等；同一流水不能被两条 line 认领；匹配/争议状态可查 |
| AC13 | 权限与数据范围：所有 API/YAML/菜单只引用 §6.10 canonical 权限码；自助只能看本人，主管/审计/财务按权限；越权返回 403/404，不泄露存在性 |
| AC14 | 元数据契约：15 张表 YAML（字段/semantics/states/field_policies/relations/seeds/ui_view_config/action_runtime）、生成 SQL、迁移 verify/rollback、枚举/权限/菜单均通过契约与漂移测试；`sync_schema --diff` 空、`check_permission_consistency.py` 通过 |
| AC15 | 分层/租户：`expense_*` 模块命中 D14/L1，所有 raw SQL 带租户谓词，无跨域直接写 |
| AC16 | 前端：自助页可建单/提交/查看状态与发现；管理页可按状态筛选、执行审计动作；mock 前端测试通过 |
| AC17 | **单一事实不变量**：API/服务均无法直接写 `claim.total_*`、`short_paid_amount`、`policy_status`、`receipt_status`；每次重算满足 §6.1.7 全部等式；乱序/冲突调用返回对应错误码 |
| AC18 | **资金性质与付款**：仅 `employee_personal` 行进入员工净付；`corporate_paid` 不产生付款；`corporate_card` 入卡应付；净/卡应付均为 0 时 `approved→paid` 无 payment；有应付时 payment 合计等于派生应付 |
| AC19 | **预算/差标前置（P1）**：`expense_budget.usage` 由单据动态计算且无 `used_amount` 存储列；预算不足按 severity 产生 `budget_exceeded`，block 时在申请/提交前拒绝；并发提交不透支 |
| AC20 | **发票查验（P1）**：验真/查重按幂等键落 `expense_document_verification`；失败/重复生成对应 finding；`receipt_status=verified` 仅由 passed 记录投影；`expense_document` 不改附件域数据 |
| AC21 | **AI/助手边界（P1）**：AI 仅能写 `source=ai` finding 或 draft 草稿；不能直接提交/审批/审计/改付款；自动化通过/抽检均写 `audit_logs` 且可回退审计；助手越权写返回 403 |
| AC22 | **快照不可变**：提交后修改政策/类别不影响已提交单据的 `policy_snapshot` 判定；`recheck` 才生成新快照并留审计 |
| AC23 | **元数据模型驱动**：15 个 YAML 必备键齐全；`states` 与 `status.enum_values` 一致；`claim_type/request_type` 不再存在（统一 `document_type_id` + `seeds.types`）；派生/只读字段无法经通用 CRUD 直写；状态不可直接 PATCH；`action_runtime`/`transitions` 覆盖全部自定义动作；`ui_view_config` 三态与 `child_sections` 完整；YAML 与迁移/生成 SQL/权限/菜单一致性测试通过 |

---

## 12. 测试矩阵

| 层 | 用例（路径建议） |
|---|---|
| 服务单测 | `meta/tests/service/expense/test_expense_policy_service.py`（匹配优先级/维度/生效期/快照）、`test_expense_service.py`（状态机/汇总不变量/分摊/审计动作/资金性质）、`test_expense_compliance_service.py`（限额/票据/重复/币种/预算/跨场景/投影）、`test_expense_payment_service.py`（payee 分账/回执/零应付）、P1 `test_expense_advance_service.py` / `test_expense_card_service.py` / `test_expense_budget_service.py` / `test_expense_document_service.py` / `test_expense_ai_review_service.py` |
| 单一事实专项 | `test_expense_ssot_invariants.py`：直接写派生列被拒、finding/票据投影一致、快照不可变、重复幂等、并发版本冲突、`corporate_paid/employee_personal/corporate_card` 分账公式 |
| API 契约 | `meta/tests/api/test_expense_api.py`（自助→提交→审批师→审计→付款全链路 + 4xx 错误码）、`test_self_expense_api.py` |
| 元数据契约 | `meta/tests/api/test_expense_metadata_contract.py`：15 个 YAML 必备键检查（字段/semantics/aspects/states/transitions/field_policies/guards/document/approval/org_scope/concurrency/deletion_policy/relations/seeds/ui_view_config/indexes/action_runtime）；`states`↔`enum_values` 一致；`document_type_id` + `seeds.types`（无 claim_type/request_type）；关系目标存在；canonical 权限与 API/菜单/action_runtime/迁移种子一致；`ui_view_config` 三态/child_sections 完整；`action_runtime` 全动作覆盖且 approve 使用 handler；`sync_schema --diff` 空、`check_permission_consistency.py` 通过、迁移 verify/幂等；迁移仅含标准索引（无部分/表达式唯一索引）且服务级唯一不变量测试通过 |
| 迁移 | `meta/tests/migrations/test_v602_finance_expense_control.py`（verify + rollback 空库 + 重复执行幂等） |
| 分层/租户 | 既有 `test_layering_contract.py`、`test_tenant_paths_all.py`、`test_schema_migration_drift.py` 覆盖 |
| 前端 | `src/views/self-service/__tests__/expensesView.spec.js`、`src/views/expense/__tests__/expenseClaimsView.spec.js`（Vitest + mock API） |

测试约束：后端用 `python test.py --file <path>`（禁 pytest）；raw SQL 文件首行 `# ALLOW_RAW_SQL: ...` 或 `os.environ.setdefault('ALLOW_RAW_SQL','1')`；最小 fixture 以 PRAGMA 动态列兼容（参考 skill 域测试做法）。

---

## 13. 实施分期与任务

> **元数据先行门禁**：每个任务必须先更新对应 YAML/元数据与契约测试，再写服务/API/前端；T1 + T2 必须通过 §4.17.6 门禁全项（`sync_schema --diff` 空、权限一致性、元数据契约、迁移 verify/幂等）后才进入 T3+；后续任一任务新增表/字段/动作/权限/菜单，均须在同一任务内补齐 YAML、生成物、迁移、权限一致性与契约测试，否则任务不算完成。

### P0（主链路，先落地）

| 任务 | 内容 | 依赖 |
|---|---|---|
| T1 | **元数据先行**：P0 8 个对象 YAML（category/policy/policy_rule/claim/claim_line/claim_allocation/finding/payment），每对象齐备字段语义/`semantics`/`aspects`/`document`/`approval`/`states`+`transitions`/`field_policies`/`guards`/`relations`/`seeds`（types/numbering/permissions/control_parameters）/`ui_view_config`/`indexes`/`action_runtime`；canonical 权限码、枚举组、错误码、菜单草稿；元数据契约测试骨架 | — |
| T2 | **元数据落地与门禁**：迁移 v602（DDL/标准索引/枚举/canonical 权限/菜单/seed types+numbering/verify/rollback）+ `generated_schema.sql`/租户表/uid 生成物 + layering baseline D14 + `sync_schema --diff` 空 + `check_permission_consistency.py` + 契约测试通过（§4.17.6） | T1 |
| T3 | `expense_policy_service`（CRUD、匹配优先级/维度、规则求值、快照）+ 单测 | T1/T2 |
| T4 | `expense_service`（claim/line/allocation CRUD 经元数据守卫、单一 recalc、不变量断言、提交/撤回/退回/拒绝、审批回调、审计动作、付款触发、资金性质、`action_runtime` handlers）+ 单测/SSOT 不变量测试 | T2/T3 |
| T5 | `expense_compliance_service`（票据/限额/重复/分摊校验、finding 幂等/投影/豁免/少付）+ 单测 | T3/T4 |
| T6 | `expense_payment_service`（按 payee/funding 生成指令、零应付、服务级唯一不变量、导出 stub/回执回写）+ 单测 | T4 |
| T7 | `expense_api.py` + 自助 API 扩展 + `app_builder/server` 注册；所有路由 `@require_permission` 引用 §6.10 canonical 码；`action_runtime` handler 注册；`approval` 配置联通 `ApprovalTaskService` | T4/T5/T6 |
| T8 | 前端自助页/管理审计页/政策管理页复用 `ui_view_config` 与权限码 + 路由菜单 + Vitest；P0 测试矩阵全绿（含 API 契约/元数据/迁移/分层/SSOT） | T7 |

### P1（闭环增强，每个任务同样先元数据后服务）

| 任务 | 内容 |
|---|---|
| T9 | `expense_request` + `expense_advance` + `expense_advance_application` YAML（document/document_type/approval/relations/states/permissions/ui）+ 迁移增量 + 服务/API；申请关联门禁、预支核销、余额派生；契约与单测 |
| T10 | `expense_corporate_card` + `expense_card_transaction` YAML/迁移/服务/API；幂等导入、匹配认领（服务级唯一不变量）、争议状态、funding_source 强制；契约与单测 |
| T11 | 票据 OCR 接入（复用 `attachment_extraction`）：上传/提取结果回填建议、人工确认后写 line；Agent 草稿入口（claim `source=agent` / line `source_type=agent`）；助手只读问答/草稿接口（无提交/审批/付款工具）；相关 YAML action/权限声明 |
| T12 | 主管团队费用视图（按 org/经理汇总状态、类别、超限发现）+ 基础报表 API/页面；仅复用 YAML 字段/权限与数据范围 |
| T13 | 审批/审计自动化：`automation_mode`（suggest/half_auto/full_auto）、`auto_approve`/`audit_sampling_rate` 规则、抽检与事后审计、决策写 `audit_logs`、自然语言生成 draft policy（不直接启用）；YAML action_runtime/permissions 与测试 |
| T14 | `expense_budget` YAML（含 `states`/`action_runtime`/权限/UI）/迁移/服务/API/页面：预算定义 CRUD、动态用量 `compute_usage`、预算/差标前置校验、并发防击穿；契约与 P1 测试 |
| T15 | `expense_document_verification` YAML/迁移/服务/适配器回执 API：验真/查重幂等、finding 投影、AI 审核建议（source=ai/confidence/evidence）、`expense_ai_review_service` 边界与权限、质量指标测试与 P1 验收；元数据契约/权限一致性回归 |

### P2（另立规格，不在本期实施）

差旅预订/GDS/TMC/行程、差旅授权与 booking 联动、供应商发票/AP 支付、GL 凭证与 COA/成本中心、完整预算编制/预测/调整台账、电子发票档案归档、自动审计 Agent 全流程。

---

## 14. 风险与未决

1. **平台缺 COA/成本中心/法人独立对象**：本期用 `legal_entity_id`/`cost_center_code`/`account_code` 扩展字段占位；财务域落地后迁移为正式关联，需在 T2 注释标明“占位/非外键”。
2. **汇率引擎未交付**：`currency_rate` 只存不算；本期按“直接汇率/读侧倒数”最小实现，三角折算不支持时生成 `fx_missing`；需与 currency 域确认 `rate_type` 默认值与取数口径。
3. **无 AP/Payments 域**：`expense_payment` 为指令+回执 stub；对接真实银行/AP 需另立 adapter，禁止在费控域内伪造凭证/支付流水。
4. **审批任务候选与退回重提**：需确认既有 `ApprovalTaskService` 对 `returned` 后重新提交是否新建任务/复用旧任务；T4 实施前用 2 页代码/单测确认，不自定义平行审批表。
5. **审计角色与 SoD**：已定参数 `expense.sod.enforce=1`（报销人/审批人/审计员同人返回 403）；实施时需按平台现有角色来源确认员工 ↔ 用户映射（`ctx.employee_id`/`user_id`），并允许极小团队经配置关闭（开启关闭变更写 `audit_logs`）。
6. **Agent/OCR/AI 权限边界**：P1 的 Agent 草稿只能写 draft + `source_type=agent`，AI 审核只写 `source=ai` finding 建议，不得直接提交/审批/改主数据/付款；需在服务层和工具注册层双重强制并留审计；上线前确认所用模型的租户数据隔离与提示注入防护。
7. **重复检测精度**：商户名字符串归一化存在误报；引入票据哈希/发票号查重前，默认 finding 为 `audit` 而非自动拒付。
8. **迁移编号冲突**：多 Agent 并行下 `v602` 可能被占用，实施前以 `meta/migrations/` 最新编号为准并同步唯一编号/租约约定。
9. **单一事实不变量落地成本**：派生列、finding 投影、预算动态聚合一经实现，需要在所有写路径统一经服务层事务重算与断言；若为性能增加缓存列（如 `receipt_status`）必须同一事务更新并提供全量重算校验工具，否则会退化为双真源。
10. **预算聚合性能与并发**：动态用量需要按期间/组织/项目/类别聚合 `expense_claim_lines` 与 `expense_requests`，数据量大时需依赖 §10.1 索引与归档策略；预算校验+提交需事务内重算防并发透支，避免简单把用量写缓存。
11. **AI 与票据适配器治理**：国内发票验真/查重依赖第三方服务（可用性、计费、数据合规）；外部失败应落 `unknown` 并按配置决定阻断/转人工，不得伪造 `passed`；AI 自动化必须保留可解释证据与人工抽样复核，质量指标须用历史单据 PoC 实测而非采信厂商宣传值。
12. **单一事实与审批/审计集成细节**：`ApprovalTaskService` 的候选/退回重提、以及 `attachment_extraction` 对 OCR 字段的实际可用列需在 P0 开工前以少量代码/单测确认，避免为补齐字段产生第二套任务/OCR 表。
13. **元数据框架能力差异**：YAML 键（如 `action_runtime` 字段、`field_policies.effect`、`ui_view_config.child_sections`、`document` 配置）以平台当前 BO 框架实际支持为准；T1 前须对照 `purchase_order.yaml`/`service_request.yaml` 与 BO 元数据规范确认可表达范围，无法声明的复杂守卫降级为 `guards` 注册 + 服务守卫并由契约测试校验声明与实现一致，禁止假声明。
14. **元数据漂移与权限泄漏**：YAML 权限/动作/菜单/API 装饰器、迁移种子、`action_runtime` 任一处遗漏会形成“能调用但不能审计”或“有权限但无入口”；必须依靠 `check_permission_consistency.py` 与元数据契约测试在 T2 及后续每个任务门禁强制。
15. **派生只读字段经通用 CRUD 被写**：`expense_claim` 汇总/状态投影、`approval_status`、`receipt_status` 等必须由 `readonly_always` 元数据 + 字段策略 + 守卫三层拦截，若框架对只读控制不完整，T4 需注册自定义守卫拦截器并补不变量测试，不能依赖前端禁用。
16. **元数据契约与生成物同步**：`generated_schema.sql`、租户表/uid 生成物、迁移 DDL、菜单/权限种子必须在每个实施任务内同步更新并通过 `sync_schema --diff` 与 drift 测试，禁止先改代码/库后补元数据；实施启动前确认 `scripts/check_permission_consistency.py` 可覆盖新权限码（或按现有校验脚本口径扩展）。

---

## 15. 参考来源

- Oracle Fusion Cloud Financials — Using Expenses 26A: https://docs.oracle.com/en/cloud/saas/financials/26a/fawde/using-expenses.pdf
- Oracle Fusion Cloud Financials — Implementing Expenses 26B: https://docs.oracle.com/en/cloud/saas/financials/26b/faiex/implementing-expenses.pdf
- Oracle Fusion Insider — Agentic AI in ERP: four agents you can use today (2026-06-22): https://blogs.oracle.com/fusioninsider/agentic-ai-in-erp-four-agents-you-can-use-today
- Oracle Fusion Cloud ERP Financial Management: https://wwwcmsapi.oracle.com/erp/financial-management/
- Oracle Fusion Cloud Applications Suite Product Overview: https://www.oracle.com/a/ocom/docs/fusion-apps-suite-product-overview.pdf
- SAP Concur 官网（Expense / Travel / Invoice / Request）: https://www.concur.ca/
- SAP Concur Fusion 2026 — New AI, Integrated Travel and Expense Enhancements: https://www.concur.com/blog/article/sap-showcases-new-ai-integrated-travel-and-expense-enhancements-and-global
- SAP Concur — How agentic AI automates travel and expense management (2026-08-19): https://www.concur.co.uk/blog/article/how-agentic-ai-automates-travel-and-expense-management
- SAP Concur — AI Built Into Travel, Expense + Invoice: https://www.concur.co.uk/solutions/artificial-intelligence
- SAP Concur（中文）差旅和费用管理解决方案: https://www.sap.cn/products/financial-management/travel-and-expense-management.html
- SAP Concur — The Hidden Cost of Disconnected Spend Management: https://www.concur.co.uk/blog/article/disconnected-spend-management-costs-risks
- SAP Concur — Staple AI for Concur Expense（中国电子发票集成）: https://www.concur.ca/app-center/listings/672440ae3ca2dd9172a15d22
- 平台内既有实现：`meta/services/skill_evidence_service.py`（状态/证据/错误码风格）、`meta/tests/layering_baseline.json`（域/分层登记）、`meta/schemas/currency_rate.yaml`（汇率单向口径）、`meta/schemas/attachment.yaml` + `attachment_link.yaml`（附件复用）
- 平台元数据规范与示例：`docs/architecture/07-metadata-system.md`、`docs/specs/spec-bo-metadata-single-source-2026-11-11.md`、`meta/schemas/purchase_order.yaml`（document/states/field_policies/guards/action_runtime/approval/ui_view_config 参考）、`meta/schemas/service_request.yaml`（transitions/action_runtime/seeds/ui 参考）、`meta/schemas/skill.yaml` + `person_skill.yaml`（技能域元数据参考）
- Coupa — September Release Accelerates Agentic Spend Capabilities: https://www.coupa.com/newsroom/coupas-september-release-accelerates-agentic-spend-capabilities/
- Navan — Agentic T&E in Slack / MCP / Policy Controls 2026: https://navan.gcs-web.com/news-releases/news-release-details/navan-enhances-policy-controls-provide-clearer-choices-travelers , https://www.businesswire.com/news/home/20260701924102/en/Navan-Launches-Model-Context-Protocol-MCP-for-Travel-Expense-Management
- Expensify — AI Disclosure & Insights 2026: https://use.expensify.com/ai-disclosure , https://expensify.gcs-web.com/news-releases/news-release-details/expensify-launches-insights-turn-expense-data-action
- Ramp — Best Expense Management Software 2026: https://ramp.com/blog/best-expense-management-software
- 合思 — AI 商旅/费控一体化、AI 审批助手: https://www.hosecloud.com/blog/639172.html , https://www.hosecloud.com/blog/639739.html , https://www.ekuaibao.com/news/469.html
- 分贝通 — 商旅费控一体化与 AI 审核: https://www.fenbeitong.com/wiki/17236/ , https://www.fenbeitong.com/wiki/17243/
- 汇联易 — Spark AI OCR+LLM+规则引擎: https://www.huilianyi.com/ja/article?id=rec28a7Gxqvzi3&type=industry-discussion , https://www.huilianyi.com/ja/article?id=rec28msimEc1Vi&type=case-page
- 每刻科技 — AI 费控/智能审核: https://www.maycur.com/news/3325 , https://www2.maycur.com/product_info_list/1981
- 用友 — YonWork+费控 / AI 实时风控: https://www.yonyou.com/subject/iuap/news/7089 , https://www.yonyou.com/subject/yonbip/news/5853
- 金蝶 — 费报智能体/人人差旅: https://www.kingdee.com/resources/articles/1540412023942677729 , https://m.kingdee.com/products/galaxy_employee.html
