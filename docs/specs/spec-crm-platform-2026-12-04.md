# CRM 域构建方案（平台内落地，单一大事实源版）

> 版本：v2.3 / 2026-12-04
> 本次修订（相对 v1.0）：
> 1. 按 **单一事实源（SSOT）** 重排对象清单——删除 v1.0 重复建模的 `crm_quote(+line)`、`crm_collection_plan`、`crm_collection`；
> 2. 按 **元数据模型驱动** 逐条审查每个需求能否用平台既有 YAML 原语表达，不能表达的显式标注「需服务层守卫」；
> 3. 修正 `contract`（战略合同）被误当销售合同、`customer_invoice_schedule`（应收期次）被误当回款计划两处事实错误；
> 4. **联系人中立化**：`crm_contacts` → `contact`（表 `contacts`），锚点 `account_id` → `party_relation_id`，客户/供应商共用同一实体，归 L2 客商主数据。供应商联系人现由 `purchase_order.contact_party_id`（party(person)）+ 快照列承载，本对象落地后双向复用。
> 5. **活动中立化**：`crm_activities` → `activity`（表 `activities`），含 `planned → in_progress → completed/cancelled` 状态机与 5 个显式可空引用（线索/商机/联系人/客户/工单）；`activity_log` 只保留单据留言/轻量内部待办，`task` 只做流程任务，三者禁止双写。迁移号因 v458 已被占用，整体顺延至 v459 起。
> 依据：`research-cn-crm-2026-12-04.md`、`research-global-crm-2026-12-04.md`、`research-crm-fusion-2026-12-04.md`，以及本仓 `meta/schemas/*.yaml`、`meta/core/*`（均已逐文件核验）。
> 标注约定：**【事实】**=源码/规范可核验；**【决策】**=本方案建议；**【待定】**=需业务方拍板的开放项。

---

## 0. 实现契约摘要（< 50 行，实现期只读本节）

| 项 | 结论 |
|---|---|
| 客户主数据 | 复用 `party` + `party_relation` + `customer_account`，**不新建客户表**【决策】 |
| 联系人 | 新建中立 `contact`（表 `contacts`，客商共用：`party_relation_id` 必有，`party_id` 可空），**手机/邮箱落在本表**（承接 `person_profile` 的 TBD-2 迁出）【决策·待确认】 |
| 线索 | 新建 `crm_leads`【决策】 |
| 商机 | 新建 `crm_opportunities` + `crm_opportunity_lines`【决策】 |
| 活动 | 新建中立 `activity`（表 `activities`，状态机 `planned → in_progress → completed/cancelled`，显式引用线索/商机/联系人/客户/工单）；单据留言与轻量待办走 `activity_log`，流程任务走 `task`【决策】 |
| **报价** | **复用 `sales_quotation` + `sales_quotation_line` + `sales_quotation_conversion`**，状态机不重造；只复用已预留的 `opportunity_id` 字段【事实】 |
| 报价→商机 | 复用 `sales_quotation.opportunity_id`；**不建 DB FK**，用索引 + 服务层存在性校验 + 巡检兜底（D2）【决策】 |
| **合同** | **复用 `sales_contract` + `sales_contract_line`**（4 态：draft/active/closed/terminated）；`contract` 是**战略合同**，不用于销售合同【事实】 |
| 订单 | **不新建**，复用 `sales_order`；CRM 不维护订单状态机，只读履约状态；**允许受控直下单**（须关联商机/合同 + 折扣合规）【决策】 |
| 发票 | 复用 `customer_invoice`，CRM 只读【事实】 |
| 回款计划 | **不新建**：唯一载体是 `customer_invoice_schedule`（应收期次，挂发票），CRM 只读【事实】 |
| 回款单 | **不新建**：平台无收款单对象，收款/核销属 AR 域，本期不实现【事实】 |
| 工单 | 复用 `case`（已有 status + stage + `source_object_*` 多态）【事实】 |
| 关系原语 | 仅 `reference` / `parent_child`；`schema_generator.py` 只对 `parent_child` 与带 `source_field` 的 `reference` 建 FK【事实】 |
| 状态机 | 顶层 `states[]`(code/label/category/seq) + `transitions[]`(action/from/to)，只服务 `document.state_field` **单一字段**【事实】 |
| 双字段模型 | 商机 `status`（状态机）+ `stage`（普通字段 + 规则守卫）；平台无「一个对象两套状态机」语法【事实】 |
| 字段权限 | YAML 字段 `permission: {readable, writable, roles}` 可表达，后端 `field_permission_checker` 生效【事实】 |
| 数据权限 | `employee_data_scope.code` = `self/department/department_tree/organization` 四档【事实】 |
| 权限码 | `{bo}:{action}` 两段式，如 `crm_lead:convert`【事实】 |
| UI | 只改 YAML `ui_view_config`，不新增 Vue 页面；菜单由 `menu_auto_generator` 自动生成（仅需在 `menu_layering.py` 注册 `crm` 分组）【事实】 |
| 分层 | 联系人 → L2；线索/商机/活动 → L4；审批/任务/事件 → L1（复用）【事实】 |
| 表命名 | CRM 过程对象统一 `crm_` 前缀，避开 `receipt`（=收货单）；`contact` 例外——它是 L2 客商主数据（客商共用），与供应商联系人同一实体【决策】 |
| 交付顺序 | P0 线索→联系人→商机→活动 → P1 商机接报价 → P2 销售合同→订单→应收期次（只读） → P3 服务+360+AI【决策】 |

---

## 1. 两条设计原则

### 1.1 单一事实源（SSOT）

1. **一个业务实体只允许存在一个权威对象**。CRM 不复制、不派生、不镜像已有对象。
2. **写入权跟事实源走**：报价写 `sales_quotation`，销售合同写 `sales_contract`，订单写 `sales_order`，发票写 `customer_invoice`，应收期次写 `customer_invoice_schedule`；CRM 对这些对象默认**无写权限**。
3. **关联优先于新建**：CRM 与被复用对象之间用 `reference` 字段或 `contract_link` 边表衔接，**不新增平行表**。
4. **同一事实只读一处**：例如「报价是否已转订单/转过几次/累计数量」只能读 `sales_quotation_conversion`，**不得**用 `sales_order.quote_id` 反向统计（该表文件头已显式规定）。
5. **禁止隐式回写**：订单取消、发票作废、合同终止都**不得**回写商机状态；商机只能通过显式动作关闭。
6. **CRM 自建对象仅限「销售过程事实」**：线索、商机、商机行——这三类在平台内确实没有载体；`contact` 是客商共用的 L2 主数据对象，`activity` 是跨域通用的活动对象（销售先用，供应商拜访/服务上门复用），二者都不是 CRM 私有对象，其余一律复用。

### 1.2 元数据模型驱动

1. **先查 YAML 原语，再写代码**：能用 `fields` / `relations` / `states` / `transitions` / `numbering` / `document` / `permissions` / `ui_view_config` / `org_scope` 表达的，不得写服务层代码。
2. **表达不了的显式登记**：每条需求在 §6 审查表中标注「YAML 可表达 / 需服务层守卫 / 平台不支持」，禁止沉默跳过。
3. **不为单个对象新增 Vue 页面**：列表/详情由 `pageRegistry.js` → `GenericObjectList.vue` / `ObjectDetailPage.vue` 通用渲染。
4. **不改复用对象的状态机**：CRM 需求不得反向修改 `sales_quotation` / `sales_contract` / `sales_order` 的 `states/transitions`；确有缺口走独立 spec。
5. **默认安全**：新对象未声明 `permissions` 时按平台默认拒绝策略处理，不允许「先放开再补」。

---

## 2. 单一事实源矩阵

| # | 业务实体 | 唯一事实源 | 归属域 | CRM 权限 | 证据 |
|---|---|---|---|---|---|
| 1 | 客户主体 | `party`（organization/person） | 主数据 | 读 + 有限写 | `party.yaml:21,64` |
| 2 | 客户关系 | `party_relation`（role=customer/vendor） | 主数据 | 读 + 有限写 | `party_relation.yaml:6,11` |
| 3 | 客户档案 | `customer_account`（1:1 挂 `relation_id`） | 主数据 | 读 + 有限写 | `customer_account.yaml:35,132,478` |
| 4 | 人员扩展 | `person_profile`（1:1 `party_id`，暂存 mobile/email） | 主数据 | 只读 | `person_profile.yaml` 头注（TBD-2：Contact 立项时迁出） |
| 5 | 联系人 + 联系方式 | **新建** `contact`（客商共用，锚 `party_relation_id`，含 mobile/email） | 客商主数据（L2） | 客户侧读写 / 供应商侧共用 | 本 spec §4.4 |
| 6 | 线索 | **新建** `crm_leads` | CRM | 读写 | 本 spec §4.4 |
| 7 | 商机 | **新建** `crm_opportunities` + `crm_opportunity_lines` | CRM | 读写 | 本 spec §4.4 |
| 8 | 活动记录 | **新建** `activity`（表 `activities`，含计划/完成，显式引用线索/商机/联系人/客户/工单） | 通用业务活动（L4） | 读写 | 本 spec §4.4 |
| 9 | 报价 | `sales_quotation` + `sales_quotation_line` | 商务（既有） | 读 + 走既有动作 | `sales_quotation.yaml` |
| 10 | 报价转化事实 | `sales_quotation_conversion`（一行一次转化） | 商务（既有） | 只读 | `sales_quotation_conversion.yaml:6-11` |
| 11 | 销售合同 | `sales_contract` + `sales_contract_line` | 商务（既有） | 读 + 走既有动作 | `sales_contract.yaml:27-110` |
| 12 | 战略/框架合同 | `contract`（10 态，`counterparty_type`） | 商务（既有） | 仅框架场景读写 | `contract.yaml:21,78,390` |
| 13 | 合同挂接 | `contract_link`（`target_bo`+`target_id`+`link_role`） | 商务（既有） | 读写边 | `contract_link.yaml:5,10,21` |
| 14 | 订单 | `sales_order` + `sales_order_line` | 履约/ERP | 只读（可发起草稿，待定） | `sales_order.yaml:334,1931` |
| 15 | 发票 | `customer_invoice` | 财务/AR | 只读 | `customer_invoice.yaml` |
| 16 | 回款计划 | `customer_invoice_schedule`（应收期次） | 财务/AR | 只读 | `customer_invoice_schedule.yaml` 头注 + R-INV-21/22/25 |
| 17 | 回款单/收款核销 | **平台不存在** | AR（未实现） | 无 | `customer_invoice_schedule.yaml` 头注「收款/核销由 AR 侧后续实现」 |
| 18 | 服务案例（工单） | `case` | 服务（既有） | 读写 | `case.yaml:142,268-304` |
| 19 | 价格/折扣 | `rate_table` / `pricing_determination` | ERP | 只读 | 平台既有 |
| 20 | 跟进待办 | `task`（11 态任务引擎） | 平台 | 读写（走任务接口） | `task.yaml` |

### 2.1 三处被纠正的重复建模

| v1.0 的错误写法 | 事实 | v2.0 处理 |
|---|---|---|
| 新建 `crm_quotes` + `crm_quote_lines`，自造 draft→pending→approved→sent→accepted→converted | `sales_quotation` 已存在完整 7 态与 8 个迁移动作，且 `opportunity_id` 早在 `sales_quotation.yaml:964-971` 预留 | 删除 `crm_quote*`；CRM 只读报价、只调用既有动作；不新增状态机、不新增表 |
| 新建 `crm_collection_plans`（计划）+ `crm_collections`（登记/核销） | 「回款计划」的真实载体是 `customer_invoice_schedule`（应收期次，父对象 `customer_invoice`，R-INV-21 Σ amount = 发票 gross）；收款单/核销在 AR 域尚未实现 | 删除两个对象；CRM 只读应收期次；回款事实不在 CRM |
| 复用 `contract` 作为「销售/框架合同」，`sales_contract` 当履约合同 | `contract` = 战略合同（`counterparty_type: customer/supplier/other`，10 态，定位「只记录文本/条款/版本/签署/归档，不承接释放语义」）；`sales_contract` = 销售合同（4 态，`document.line_object: sales_contract_line`，承诺单据） | 销售合同改用 `sales_contract`；`contract` 仅在战略/框架合同场景使用；两者可用 `contract_link` 互链，但不做字段同步 |

---

## 3. 现状盘点：能复用什么、必须补什么

### 3.1 可直接复用（不重复造轮子）

| 能力 | 载体 | 复用方式 | 证据 |
|---|---|---|---|
| 客户主体 | `party` | 客户 = party + customer 关系 | `party.yaml:21,64` |
| 客户关系 | `party_relation`（`role`/`group_id`/`internal_mark`/`status`） | 客户/供应商/集团关系边 | `party_relation.yaml:6-29` |
| 客户档案 | `customer_account`（1:1 挂 `relation_id`） | CRM 主账户表 | `customer_account.yaml:35,132,478` |
| 归属销售/组织 | `customer_salesperson_assignment`、`customer_sales_org` | 「负责人/所属部门」的数据权限落点 | 两文件头部说明 |
| 地址 | `party_address`（sold_to/ship_to/bill_to） | 联系人与开票/收货地址 | `party_address.yaml:67-219` |
| 集团层级 | `party_group.parent_id` | 客户树 / 部门树一致 | `party_group.yaml:126-196` |
| **报价** | **`sales_quotation`（7 态 + 8 动作 + 审批 + 只读规则）** | **CRM 报价唯一载体** | `sales_quotation.yaml:1314-1350` |
| **报价行** | `sales_quotation_line` | 价格快照 | 同文件 `document.line_object` |
| **报价转化** | `sales_quotation_conversion`（`order_id` 唯一） | 「是否已转化/几次/累计数量」唯一来源 | `sales_quotation_conversion.yaml:6-11` |
| **销售合同** | **`sales_contract`（4 态 + 审批 + 行余量规则）** | **CRM 销售合同唯一载体** | `sales_contract.yaml:27-116` |
| 战略合同 | `contract`（10 态 + 版本 + 义务） | 框架/战略合同场景 | `contract.yaml:21,78,390` |
| 合同关联 | `contract_link`（`contract_id`+`target_bo`+`target_id`+`link_role`） | 商机↔合同、销售合同↔战略合同 | `contract_link.yaml:5,10,21` |
| 订单 | `sales_order`（含 `contract_id`/`quote_id`/`customer_account_id`） | 履约与金额事实源 | `sales_order.yaml:334,1931` |
| 发票 | `customer_invoice` | 开票事实源 | `customer_invoice.yaml` |
| 回款计划 | `customer_invoice_schedule`（应收期次） | 只读展示账期与已核销金额 | `customer_invoice_schedule.yaml` |
| 工单/案例 | `case`（6 态 + `stage` 只前进 + `source_object_type/id`） | 服务请求/售后工单 | `case.yaml:142,268-304` |
| 审批 | `approval_flow`、`document_approval_gate`（YAML `approval:` 注册） | 报价/合同审批 | `sales_contract.yaml:112-116` |
| 规则/事件 | `rule_chain`、`change_event`、`change_subscription` | 校验与集成触发 | `meta/core/rule_chain.py` |
| 权限三层 | `permission_gate`、`field_permission_checker`、`data_permission_service` | 对象/字段/数据 | `meta/core/field_permission_checker.py:19-79` |
| 列表/详情 | `pageRegistry.js` → 通用列表/详情 | 零新增页面 | `src/router/pageRegistry.js:26-27` |
| 菜单 | `menu_auto_generator.py` + `menu_layering.py` | 新 BO 自动生成 `auto_generated=1` 菜单；分组由 `_BO_RULES` 决定 | `meta/services/menu_auto_generator.py:1-12`、`meta/core/menu_layering.py:57-114` |
| 编号 | YAML `numbering:` 块 | 线索号/商机号/活动号 | `contract.yaml:63-67` |

### 3.2 必须新建（缺口只有 5 个）

| 缺口 | 说明 | 优先级 |
|---|---|---|
| 线索 `crm_leads` | 平台无 lead 对象（已 grep 全量 schema 确认） | P0 |
| 联系人 `contact` | `person_profile` 是 party 的人员联系方式扩展，**无客商归属、无职务/决策角色/主联系人**；其文件头自认 Contact 为待立对象（TBD-2），立项后 mobile/email 迁入本表。联系人本质是「自然人 + 所属客商关系 + 职务/联系方式」，客户与供应商同类，故建中立表 `contacts`，锚 `party_relation_id`（客户/供应商通用），不叫 `crm_contacts` | P0 |
| 商机 `crm_opportunities` | 平台无 opportunity 对象 | P0 |
| 商机行 `crm_opportunity_lines` | 商机金额需按产品/服务拆行，供报价带入 | P0 |
| 活动 `activity` | 平台只有任务引擎 `task`（`skip_generic_api: true`，类型仅 story/automation/approval/review/notification）与 `activity_log`（留言/轻量内部待办），无「计划+已发生」的客户/供应商活动记录 | P0 |

### 3.3 复用对象上的改动（仅 1 处，且不建表）

| 对象 | 改动 | 说明 |
|---|---|---|
| `sales_quotation` | 复用已预留字段 `opportunity_id`（`sales_quotation.yaml:964-971`，注释「P2：CRM 商机预留（暂不建 FK；空 = 无商机）」） | 本期**不新增字段**；P1 评估是否为其声明 `reference` 并生成 FK，默认维持「暂不建 FK」避免跨模块迁移耦合【待定】 |

> 除此之外，`sales_quotation` / `sales_contract` / `sales_order` / `customer_invoice` / `customer_invoice_schedule` / `case` **零改动**。

---

## 4. 对象模型

### 4.1 分层落位

| 层 | 对象 | 依据 |
|---|---|---|
| L2 主数据 | `contact`、`party`/`party_relation`/`customer_account`（既有） | `layering_baseline.json` L2 定义 |
| L4 商务履约 | `crm_leads`、`crm_opportunities(_lines)`、`activity`、`sales_quotation`（既有）、`sales_contract`（既有）、`sales_order`（既有）、`customer_invoice(_schedule)`（既有） | L4 定义（销售/发运/发票匹配） |
| L1 业务平台 | 审批、任务、事件（复用，不新增） | L1 定义 |

> **约束**：不得新增任务类表（白名单 `tasks/task_groups/warehouse_tasks/production_tasks/asset_tasks/task_exceptions`）。跟进**待办**与**已发生**的对客/对商活动统一落 `activity`（含状态机）；`activity_log` 只做单据留言与轻量内部待办；`task` 只做流程任务，三者禁止双写。

### 4.2 对象关系图

```text
party ──1:1── person_profile            party ──1:1── customer_account ──< customer_salesperson_assignment
  │                                                    │
  │                                                    ├──< contact ──reference──> party_relation（客商共用）/ party（可选）
  │                                                    ├──< crm_leads ──转化──> contact / crm_opportunities
  │                                                    ├──< crm_opportunities ──< crm_opportunity_lines
  │                                                    │        │
  │                                                    │        └──reference──> sales_quotation.opportunity_id
  │                                                    │                              └──< sales_quotation_line
  │                                                    │                              └──< sales_quotation_conversion ──> sales_order
  │                                                    ├──< sales_contract ──< sales_contract_line
  │                                                    │        └──contract_link──> contract（战略/框架，可选）
  │                                                    ├──< sales_order ──< customer_invoice ──< customer_invoice_schedule
  │                                                    └──< case
  │
activity ──reference(typed)──> lead | opportunity | contact | account | case
```

### 4.3 关系原语映射（平台只有两种）

| 业务关系 | 原语 | 落地 | 生成 FK |
|---|---|---|---|
| 联系人 → 客商关系 | `reference` N:1 | `contact.party_relation_id → party_relation.id` | 是（有 `source_field`） |
| 联系人 → 人员 | `reference` N:1 | `contact.party_id → party.id`（可空） | 是 |
| 线索 → 客户/联系人/商机 | `reference` N:1 | `converted_account_id` / `converted_contact_id` / `converted_opportunity_id` | 是 |
| 商机 → 客户 | `reference` N:1 | `crm_opportunities.account_id → customer_account.id` | 是 |
| 商机 → 主联系人 | `reference` N:1 | `crm_opportunities.primary_contact_id → contact.id` | 是 |
| 商机 → 商机行 | `parent_child` 1:N | `crm_opportunity_lines.opportunity_id` | 是（级联删除） |
| 商机 → 报价 | `reference` 1:N（反向） | `sales_quotation.opportunity_id`（既有预留字段） | P1 待定 |
| 报价 → 订单 | 既有事实表 | `sales_quotation_conversion.order_id`（唯一） | 已存在 |
| 商机 ↔ 销售合同 | 不建 FK，用边表 | `contract_link(target_bo='crm_opportunity', link_role='sales')` | 否 |
| 活动 → 线索/商机/联系人/客户/工单 | 多个可空 `reference` | `activity.lead_id / opportunity_id / contact_id / account_id / case_id`，至少一个非空（服务层守卫） | 是（各 `source_field` 建 FK） |

> 说明：`schema_generator.py` 仅对 `parent_child` 与带 `source_field` 的 `reference` 生成 FK；多态关联没有原语，只能服务层守卫。

### 4.4 新对象字段契约

#### `crm_leads`（销售线索）

```yaml
name: 销售线索
table: crm_leads
document:
  number_field: lead_no
  business_date_field: created_at
  state_field: status
org_scope: {mode: direct, field: org_id, write_check: true}
numbering: {no_field: lead_no, date_field: created_at, type_table: null}
fields:              # 只列关键字段，审计字段由平台统一注入
  - {id: lead_no, type: string, length: 32, unique: true}
  - {id: name, type: string, length: 200, required: true}
  - {id: contact_name, type: string, length: 100}
  - {id: mobile, type: string, length: 32}
  - {id: email, type: string, length: 200}
  - {id: source, type: string, enum_type_id: crm_lead_source, required: true}
  - {id: industry, type: string, length: 100}
  - {id: region, type: string, length: 100}
  - {id: estimated_amount, type: decimal, precision: 18, scale: 2}
  - {id: currency_id, type: integer}
  - {id: owner_user_id, type: integer, required: true}
  - {id: pool_status, type: string}          # private / public
  - {id: next_follow_at, type: datetime}
  - {id: last_activity_at, type: datetime}
  - {id: converted_account_id, type: integer}
  - {id: converted_contact_id, type: integer}
  - {id: converted_opportunity_id, type: integer}
  - {id: status, type: string, state_field: true}
relations:
  - {id: crm_lead_to_owner, type: reference, target: employee, source_field: owner_user_id, target_field: id, cardinality: N:1}
  - {id: crm_lead_to_org, type: reference, target: org, source_field: org_id, target_field: id, cardinality: N:1}
  - {id: crm_lead_to_account, type: reference, target: customer_account, source_field: converted_account_id, target_field: id, cardinality: N:1}
```

#### 其余 4 个对象的字段清单

| 对象 | 关键字段 | 约束 |
|---|---|---|
| `contact` | `contact_no, party_relation_id, party_id?, name, title, department, decision_role, is_primary, mobile, email, owner_user_id, org_id, status` | 中立表 `contacts`，客商共用（客户侧 CRM 读写，供应商侧共用）；`party_relation_id` 必有、`party_id`（自然人 party）可空；**手机/邮箱落在本表**（按 TBD-2 从 `person_profile` 迁入，迁移期以本表为准）；`decision_role` 枚举 economic/technical/user/coach；`(party_relation_id, party_id)` 唯一；每客商关系至多一个 `is_primary`（服务层守卫）；客户侧列表可按 `party_relation_id IN (SELECT relation_id FROM customer_accounts)` 过滤，无需重复存 `account_id` |
| `crm_opportunities` | `opp_no, name, account_id, primary_contact_id, stage, status, amount, currency_id, probability, expected_close_date, actual_close_date, source_lead_id, owner_user_id, org_id, sales_org_id, salesperson_id, competitor, win_reason, loss_reason, forecast_category, close_reason` | `status` 走状态机；`stage` 普通字段（§5.3）；`forecast_category`：pipeline/best_case/commit/omitted；`amount` 与行合计一致性由服务层校验 |
| `crm_opportunity_lines` | `opportunity_id, product_id?, item_name_text, quantity, uom_id, unit_price, discount_rate, amount` | `parent_child` 挂商机；`item_name_text` 允许服务/定制等非物料项 |
| `activity` | `activity_no, activity_type, subject, content, status, scheduled_at, occurred_at, duration_min, direction, result, next_step, owner_user_id, org_id, lead_id?, opportunity_id?, contact_id?, account_id?, case_id?` | 通用活动（L4），表 `activities`；`activity_type`：visit/call/email/meeting/wechat/other；`status` 状态机 `planned → in_progress → completed / cancelled`；`scheduled_at` 计划时间、`occurred_at` 实际发生时间；五个关联至少一个非空（服务层守卫）；`completed` 后事实字段只读 |

> 所有新对象统一补齐：`org_scope`、`ui_view_config`（list/form/detail 三态）、操作 `permissions`、`display_field`、`searchFields`。

---

## 5. 状态机

### 5.1 平台机制与三条硬约束

- **机制**【事实】：顶层 `states[]` 定义 `code/label/category(initial|normal|terminal)/seq`；`transitions[]` 定义 `action/from[]/to`；`document.state_field` 指定唯一状态字段（`sales_quotation.yaml:1314-1350`）。
- **约束 A**【事实】：一个对象只有**一套** `states/transitions`，只服务一个状态字段；平台没有「同一对象两套状态机」的语法。
- **约束 B**【决策】：**不得跨对象回写父状态**。订单取消不得把商机改回 lost；发票作废不得改合同状态。
- **约束 C**【决策】：**不得修改复用对象的状态机**。CRM 需要的「报价审批/合同生效」必须调用 `sales_quotation` / `sales_contract` 已有动作，不新增状态码。

### 5.2 线索 `crm_leads.status`

```text
new(待分配) → assigned(已分配) → following(跟进中) → qualified(已确认) → converted(已转化)
                    ↑                   ↓                ↓
                 recycled(已回收) ←──────┘          disqualified(已关闭/无效)
```

| action | from | to | permission |
|---|---|---|---|
| assign | new, recycled | assigned | `crm_lead:assign` |
| start_follow | assigned | following | `crm_lead:update` |
| qualify | following | qualified | `crm_lead:qualify` |
| convert | qualified | converted | `crm_lead:convert` |
| disqualify | new, assigned, following | disqualified | `crm_lead:close` |
| recycle | assigned, following | recycled | `crm_lead:recycle` |
| reopen | disqualified, recycled | assigned | `crm_lead:assign` |

**转化事务契约**【决策】（对齐 D365：资格化可「选已有」也可「新建」，且查重可阻断）：

1. 同一事务内完成：①查重（名称 + 统一社会信用代码/手机号）→ ②选已有客户或新建 `customer_account` → ③建/复用 `contact` → ④可选建 `crm_opportunities` → ⑤写三个 `converted_*_id` → ⑥置 `converted`；
2. `converted_*_id` 非空即视为已转化，重复调用直接返回既有结果（**幂等**），不得产生第二组记录；
3. 任一步失败整体回滚；
4. 转化后线索只读，不允许改回未转化；需重开则新建线索。

### 5.3 商机：`status`（状态机）× `stage`（字段）

**【决策】** 双字段保留（对齐 Dynamics 365 `statecode` + BPF stage）：

- `status` 走状态机：`open → won / lost`；`open ⇄ suspended`；`won/lost → open` 仅通过 `reopen`。
- `stage` 普通字段：`qualify(资格确认) → develop(需求发展) → propose(方案报价) → negotiate(商务谈判) → close(成交)`。

```yaml
states:
  - {code: open,      label: 进行中, category: initial,  seq: 1}
  - {code: suspended, label: 已暂停, category: normal,   seq: 2}
  - {code: won,       label: 赢单,   category: terminal, seq: 3}
  - {code: lost,      label: 输单,   category: terminal, seq: 4}
transitions:
  - {action: suspend, from: [open],           to: suspended}
  - {action: resume,  from: [suspended],      to: open}
  - {action: win,     from: [open],           to: won}
  - {action: lose,    from: [open, suspended], to: lost}
  - {action: reopen,  from: [won, lost],      to: open}
```

`stage` 由于平台无第二套状态机（§5.1 约束 A），只能用「字段 + 校验」表达：

| 规则 | 表达方式 | 守卫位置 |
|---|---|---|
| 只能前进一格或回退一格，禁止跳阶 | 服务层比对 `seq`（`field_policies` 不能比较两个字段值） | 服务层（`crm_opportunity` 守卫） |
| 回退需权限 `crm_opportunity:regress_stage` + 必填 `close_reason` + 写审计 | 动作 + `change_event` | 服务层 |
| `status ∈ {won, lost}` 时 `stage/amount/probability/expected_close_date` 只读 | `field_policies`（`when: {state: [won, lost]}` + `effect: readonly`）+ 服务层 | YAML + 服务层 |
| 重开必须 `reopen` 动作并留痕 | `transitions.reopen` + `change_event` | YAML + 服务层 |
| **禁止**订单/合同状态隐式回写商机 | —— | 服务层（无回写代码） |

### 5.4 报价：复用 `sales_quotation` 既有 7 态（不自造）

| 状态 | 语义 | category |
|---|---|---|
| `draft` | 草稿 | initial |
| `submitted` | 已提交客户 | normal |
| `accepted` | 客户接受（`posting_state: accepted`） | normal |
| `rejected` | 已拒绝 | terminal |
| `expired` | 已过期 | normal |
| `revised` | 被新版本替代 | terminal |
| `cancelled` | 已取消 | terminal |

既有迁移动作（**CRM 只调用，不改写**）：`submit_quotation` / `accept_quotation` / `reject_quotation` / `withdraw_quotation` / `expire_quotation` / `cancel_quotation` / `revise_quotation` / `renew_quotation`。

| CRM 需求 | 做法 |
|---|---|
| 商机下看报价列表 | 按 `sales_quotation.opportunity_id` 过滤（字段已预留） |
| 报价审批 | 复用 `sales_quotation` 既有 `approval_status` 与审批注册，不新建审批流 |
| 报价→订单 | 走既有 `sales_quotation.convert`（产出 `sales_quotation_conversion`），CRM 不直接建订单 |
| 是否已转化 / 转化次数 / 累计数量 | **只读** `sales_quotation_conversion`，不读 `sales_order.quote_id` 反推 |
| 多版本 | 由既有 `revise_quotation` / `renew_quotation` 处理，CRM 不引入 `version_no` 平行体系 |

> **禁止**：CRM 侧新增 `pending/approved/sent/converted` 等状态码，或另建「有效版本唯一」之外的版本表。

### 5.5 合同：复用 `sales_contract` 4 态（`contract` 不是销售合同）

| 状态 | 语义 | category |
|---|---|---|
| `draft` | 草稿 | initial |
| `active` | 生效（`C-R5`：审批须 approved） | normal |
| `closed` | 已关闭（`C-R6`：全部行余量为 0 或强制关闭） | terminal |
| `terminated` | 已终止 | terminal |

| 场景 | 做法 |
|---|---|
| CRM 销售合同 | 直接用 `sales_contract`（含 `approval:` 金额口径 `net_amount`/`gross_amount`） |
| 商机赢单生成合同 | 生成 `sales_contract(status=draft, customer_account_id=...)`，**不自动提交审批** |
| 框架/战略合同 | 仅在确实需要时用 `contract`（10 态），通过 `contract_link` 与 `sales_contract` 互链 |
| 履约进度 | 不写回合同状态；详情页只读汇总订单/发票/应收期次 |

> 定位引用：`sales_contract` = 「承诺」；`sales_order` = 「执行」；合同只提供默认值与被引用额度，不做库存移动与金额过账。

### 5.6 订单：复用 `sales_order`，CRM 不维护状态机

- 订单由 `sales_quotation.convert`、ERP 或**受控直下单**产生；CRM 只读展示 `sales_order` 状态与金额。
- CRM **不新增**订单状态码、不改订单状态、不做订单→商机回写。
- **直下单**（D3）：SAP `VA01` 允许无报价直接建单、D365 `SalesOrder.quoteid` 为可空 Lookup，故**不禁止**，但必须同时满足：①关联商机或销售合同（二选一必填）；②价格取自价目表，折扣超阈值走审批；③标记 `source=direct` 进入审计报表；④商机可在下单时显式关闭（不隐式回写）。

### 5.7 回款：只读 `customer_invoice_schedule`（应收期次）

| 项 | 事实 |
|---|---|
| 对象定位 | 应收期次，`parent_object: customer_invoice`，`hierarchy.parent_field: invoice_id` |
| 金额约束 | `R-INV-21` Σ amount = 发票 gross；`R-INV-25` 头不设已收金额，`amount_applied` 本波不写 |
| 只读约束 | `R-INV-22` posted 后期次不可改 |
| 收款/核销 | 文件头明确「收款/核销由 AR 侧后续实现」，本期无 CRM 写入口 |
| 关键字段 | `invoice_id, schedule_no, payment_term_line_id, ratio_percent, due_date, amount, amount_applied, status` |

> CRM 侧只做「合同 → 订单 → 发票 → 应收期次」的只读下钻；**不得**新建回款计划、回款单、核销记录。

### 5.8 工单：复用 `case`

- `case_type` 配置工单类型；`stage` 已支持只前进，无需新状态机。
- `case_link` 关联订单/发票/合同；`source_object_type/id` 承载来源。
- **不做**：把工单塞进商机/合同子表。

### 5.9 活动 `activity.status`（通用对象，含待办）

`activity` 同时承载**计划中**与**已发生**的对客/对商活动，状态机 4 态：

```
planned ──schedule/start──> in_progress ──complete──> completed
   │                            │
   └────────cancel──────────────┴────cancel──────────> cancelled
```

| 状态 | 含义 | 可编辑字段 |
|---|---|---|
| `planned` | 已计划（有 `scheduled_at`） | 全部 |
| `in_progress` | 进行中 | 事实字段可补录 |
| `completed` | 已完成（`occurred_at` 必填） | 仅 `result` / `next_step` / 附件，事实字段只读 |
| `cancelled` | 已取消 | 只读 |

- `transitions` 用平台顶层 `states[] + transitions[]` + `document.state_field: status` 表达，无需服务层状态机。
- `completed` 时 `occurred_at` 必填、`scheduled_at` 可空；`planned` 时 `scheduled_at` 必填——由 `activity_service` 守卫（YAML 无条件必填）。
- `complete` 动作要求 5 个关联至少一个非空；`cancel` 需 `reason`。
- 与 `activity_log` 边界：`activity_log.kind=note` = 单据留言，`kind=activity` = 单据级轻量内部待办（assignee/due/open-done）；`activity` = 客户/供应商活动（渠道/方向/时长/结果）。**同一业务事实只写一处**。
- 与 `task` 边界：`task` 是流程任务（story/automation/approval/review/notification），不承载对客活动。

---

## 6. 元数据可表达性审查（逐条）

| # | 需求 | YAML 可表达 | 机制 / 原语 | 需服务层守卫 | 平台不支持 |
|---|---|---|---|---|---|
| 1 | 线索/商机状态机 | ✅ | `states[]` + `transitions[]` + `document.state_field` | 否 | — |
| 2 | 商机 `stage` 单步前进/回退 | ⚠️ 部分 | `fields.stage` + `field_policies`（按 status 锁） | **是**：单步比对、回退权限、审计 | 无第二套状态机 |
| 3 | 商机行/报价行级联 | ✅ | `parent_child` + `document.line_object` | 否 | — |
| 4 | 商机→客户/联系人 | ✅ | `reference` + `source_field`（建 FK） | 否 | — |
| 5 | 商机→报价 | ✅（弱） | 复用 `sales_quotation.opportunity_id` | **是**：存在性校验 + 孤儿巡检 | 不建 FK（D2），字段在对方表 |
| 6 | 活动关联多目标 | ✅（弱） | 5 个可空 `reference` + `source_field`（各建 FK） | **是**：至少一个非空 + 归属一致性 | 无多态字段（用显式引用替代） |
| 7 | 线索转化（查重/选已有/幂等） | ❌ | —— | **是**：事务 + 幂等键 + 查重 | — |
| 8 | 每客商关系唯一主联系人 | ⚠️ 部分 | `is_primary` + 唯一索引不支持条件唯一 | **是** | 无 partial unique |
| 9 | 编号（线索/商机/活动） | ✅ | `numbering:` | 否 | — |
| 10 | 字段级权限 | ✅ | 字段 `permission: {readable, writable, roles}` → `PermissionAnnotation` | 否 | — |
| 11 | 对象权限码 | ✅ | `permissions:` / `{bo}:{action}` | 否 | — |
| 12 | 数据权限四档 | ✅ | `employee_data_scope.code` + `org_scope` | 否 | — |
| 13 | 公海回收 | ⚠️ 部分 | `owner_user_id` 置空 + `pool_status` | **是**：放行谓词 + 定时回收 + `change_event` | 无池对象 |
| 14 | 金额守恒（商机≥报价≥合同≥订单≥发票≥期次） | ❌ | —— | **是**：跨对象校验 + 阻断 | 无跨对象约束 |
| 15 | 有效报价唯一 | ❌ | —— | **是** | 无跨行条件唯一 |
| 16 | 只读 ERP 对象 | ✅ | 不授予 `create/update/delete`，UI 不配动作 | 否（权限层即可） | — |
| 17 | 订单/合同不回写商机 | ✅ | 不写代码即满足 | 否 | — |
| 18 | 客户 360 聚合 | ✅ | `ui_view_config.detail.facets` + 关联分区 | 否 | — |

> 结论：**18 条需求中 11 条纯 YAML 可表达、7 条需服务层守卫（其中「跨对象金额约束」属平台能力空缺）**——守卫必须集中在服务层实现并配测试，不能散落在 API 层。活动不再使用多态字段，改为 5 个显式可空引用，列表/详情可直接显示名称。

---

## 7. 权限设计

### 7.1 对象权限

| 对象 | 标准动作 | 业务动作 |
|---|---|---|
| `crm_leads` | create/read/update/delete/export/import | assign、qualify、convert、close、recycle、reopen |
| `contact` | create/read/update/delete/export | set_primary、merge |
| `crm_opportunities` | create/read/update/delete/export | win、lose、suspend、resume、reopen、regress_stage |
| `crm_opportunity_lines` | create/read/update/delete | —— |
| `activity` | create/read/update/export | schedule、start、complete、cancel、reschedule |
| `sales_quotation` | 既有 | 既有（submit/accept/reject/withdraw/cancel/revise/renew/convert） |
| `sales_contract` | 既有 | 既有（activate/close/terminate） |
| `sales_order` / `customer_invoice` / `customer_invoice_schedule` | **只授予 read/export** | —— |
| `case` | 既有 | 既有 |

权限码统一 `{bo}:{action}`（如 `crm_opportunity:regress_stage`），由平台随对象创建自动生成。

### 7.2 字段权限（已核实可表达）

| 字段 | 规则 |
|---|---|
| `crm_opportunities.amount` / `probability` / `win_reason` / `loss_reason` | 一线销售可写；协同角色只读（`permission.roles`） |
| `crm_opportunities.stage`（终态后） | `field_policies: {when: {state: [won, lost]}, effect: readonly}` |
| `crm_leads.owner_user_id` | 仅主管/管理员可写（`permission.writable` + 动作权限） |
| `sales_quotation` 折扣/价格类字段 | 沿用既有只读规则（`sales_quotation_submitted_readonly` 等 7 条），CRM **不新增**字段规则 |
| `customer_invoice_schedule.amount` / `amount_applied` | 只读（不授予写权限） |
| `activity.*` | `planned/in_progress` 可改；`completed` 后事实字段（`occurred_at/channel/direction/duration_min/result`）只读，`next_step` 可改；`cancelled` 全只读 |

> 事实依据：字段 `permission:` 由 `yaml_loader.py:2421` 解析为 `PermissionAnnotation(readable, writable, roles)`，由 `field_permission_checker.py:19-79` 在读写两侧生效；`person_profile.yaml` 头注中「平台元模型无字段级权限位（D3b/TBD-9）」的表述**已过时**，建议在后续文档维护中订正（不在本 spec 落地范围）。

### 7.3 数据权限（四档 + 公海）

- 四档枚举【事实】：`self` / `department` / `department_tree` / `organization`（`employee_data_scope.yaml:30`）。
- 落点：线索/商机/联系人/活动均有 `owner_user_id + org_id`，用 `employee_data_scope` 生成过滤谓词。
- **公海**【决策】：不新建池表。规则 = ①`owner_user_id` 置空 ②`pool_status='public'` ③数据权限对公海记录放行 `organization` 读 ④回收动作写 `change_event` 留痕；定时回收复用 `workflow_schedule_scheduler`（满足「不新增任务表」）。
- 主管视图：`department_tree` + `org_scope` 组合。

### 7.4 越权兜底

- 详情页不可见字段，后端 `field_permission_checker` 必须同样拒绝（不能只靠前端隐藏）。
- 转化、赢单、阶段回退、合同生效四类动作必须同时校验：对象权限 + 数据权限 + 状态前置条件。
- 只读 ERP 对象在 API 层同样拒绝写请求，不能只靠「UI 不配按钮」。

---

## 8. UI 配置（零新增 Vue 页面）

| 项 | 做法 |
|---|---|
| 菜单 | 由 `menu_auto_generator` 按 BO 自动生成（`auto_generated=1`，不受 stale 清理）；`crm_*` 需在 `menu_layering.py` 加 `^crm_` 规则并新增 `crm` 分组；`contact` 规则指向 `party-master`；`activity` 规则指向 `project-task-center`（与 task/case 同组，体现通用性） |
| 列表 | YAML `ui_view_config.list`：`columns`（禁裸 id / 审计字段）、`searchFields`、`actions`（用 `{bo}:{action}` 权限码）、`detail_mode: drawer` |
| 表单 | `ui_view_config.form.sections`；线索转化后用 `field_policies` 置只读；商机终态后锁金额/阶段 |
| 详情 | `ui_view_config.detail.facets`：客户 360 挂「联系人 / 商机 / 报价 / 销售合同 / 订单 / 发票 / 应收期次 / 工单」只读分区 |
| 看板 | 销售漏斗用 `page_type: dashboard`，数据源为商机 `stage × amount`，不新增表 |
| 校验 | 提交前跑 `meta/tests/api/test_lint_ui_config.py` 与 `test_ui_view_config_schema.py` |

> 注意：`customer_account` 的前车之鉴——只写 `skip_auto_menu` 不写 `list.columns` 会导致裸 ID 列与编辑态空白。新对象必须三态齐全。

---

## 9. ERP 边界与集成契约

### 9.1 事实源归属

| 数据 | 事实源 | CRM 权限 |
|---|---|---|
| 客户/联系人主数据 | `party` / `party_relation` / `customer_account` / `contact` / `person_profile` | 读写（合并以 party 为准；`contact` 客商共用，CRM 只写客户侧） |
| 活动/互动 | `activity`（表 `activities`） | 读写（销售先用；供应商拜访/服务上门后续复用） |
| 价格表 / 折扣政策 | `rate_table` / `pricing_determination` | 只读引用 |
| 库存可用量 / 信用额度 | ERP | 只读（下单时校验） |
| 报价版本与审批 | `sales_quotation` | 读写（走既有动作） |
| 销售合同 | `sales_contract` | 读写（走既有动作） |
| 战略/框架合同 | `contract` | 按需读写 |
| 订单/发货 | `sales_order` / `delivery` | 只读；受控直下单除外（§5.6） |
| 发票 | `customer_invoice` | 只读 |
| 应收期次 | `customer_invoice_schedule` | 只读 |
| 回款/核销 | AR（未实现） | 无 |
| 工单 | `case` | 读写 |

### 9.2 五条集成契约

1. **不复制价格**：报价行只存价格快照；下单时用 ERP 价目表重算，差异超阈值阻断并回退报价。
2. **不复制客户编码**：一切客户引用走 `customer_account_id` 或 `party_id`，不新建「CRM 客户编号」。
3. **转化事实只读一处**：是否已转化 / 次数 / 累计数量读 `sales_quotation_conversion`，不读订单头 `quote_id`。
4. **状态解耦**：商机赢单 → 合同草稿；订单取消/发票作废/合同终止**不回写**商机。
5. **幂等与留痕**：跨域写操作带业务幂等键（`quote_no`/`opp_no`），并写 `change_event` 便于对账。

### 9.3 金额守恒链（修正版）

```
商机 amount
  ≥ 有效报价 total_amount（sales_quotation 当前有效版本）
  ≥ 销售合同 net_amount/gross_amount（sales_contract）
  ≥ Σ 订单 amount（sales_order）
  ≥ Σ 开票 amount（customer_invoice）
  ≥ Σ 应收期次 amount（customer_invoice_schedule）
```

任一层超出即阻断，并提示回到上一层走审批。**回款不在此链**——CRM 无回款对象，`amount_applied` 由 AR 侧维护。

---

## 10. 分期与验收

| 期 | 范围 | 新建 | 复用 | 验收标准（可测） |
|---|---|---|---|---|
| **P0 销售过程** | 线索 → 客户/联系人 → 商机 → 活动 | `crm_leads`、`contact`（客商共用）、`crm_opportunities(_lines)`、`activity`（通用活动） | `party`、`party_relation`、`customer_account`、`person_profile`、`task`、`activity_log`、审批、四档数据权限 | ①线索转化在一事务内完成且可回滚；②重复转化幂等、不产生第二组记录；③转化后线索只读；④商机 `stage` 跳阶被拒、回退需权限+原因；⑤`won/lost` 后金额/阶段只读；⑥销售 A 看不到销售 B 的线索（self 档），主管看得到（department_tree 档）；⑦列表/详情无裸 ID；⑧联系人手机/邮箱落 `contact` 且每客商关系唯一主联系人；⑨活动 `planned → in_progress → completed/cancelled` 状态机生效，`completed` 必填 `occurred_at`，五个关联至少一个非空；⑩同一业务事实不双写 `activity_log` |
| **P1 商机接报价** | 商机下看/建报价，转化读事实表 | 无（零新表） | `sales_quotation(_line)`、`sales_quotation_conversion`、`document_approval_gate` | ①商机详情按 `opportunity_id` 列出报价；②报价状态只能经既有 8 个动作迁移（新增状态码=0）；③已转订单数 = `sales_quotation_conversion` 行数；④`order_id` 唯一冲突被拒 |
| **P2 合同/订单/应收** | 赢单生成销售合同；订单/发票/期次只读；受控直下单 | 无（零新表） | `sales_contract`、`contract_link`、`sales_order`、`customer_invoice(_schedule)` | ①除受控直下单外，CRM 写接口对 `sales_order`/`customer_invoice`/`customer_invoice_schedule` 全部 403；②直下单缺关联或折扣超限被拒；③销售合同仅 4 态，新增状态码=0；④应收期次 Σ = 发票 gross（R-INV-21）可校验；⑤金额守恒链可查询验证 |
| **P3 服务与洞察** | 工单 + 客户 360 + AI 建议 | 仅 `case_type` 配置 | `case`、`case_link`、`change_event`、dashboard | ①工单可从合同/订单发起并回链；②客户 360 一屏看到联系人/商机/报价/合同/订单/发票/期次/工单；③AI 建议只读，需人工确认才触发动作 |

> 每期结束必须：`python d:\filework\test.py --all` → 再跑 `--failed` 确认；新增 YAML 必须补对应 `meta/migrations/vNNN__*.py` 并通过 `test_schema_migration_drift.py` / `test_schema_single_source.py`。

---

## 11. 风险与缺口

| 风险 | 影响 | 缓解 |
|---|---|---|
| CRM 需求反向改复用对象状态机 | 影响 ERP/财务既有流程 | 写死「零改动」约束；CI 比对 `sales_quotation`/`sales_contract`/`sales_order` 的 `states` 块哈希 |
| 商机 `stage` 非状态机，校验遗漏 | 跳阶、终态被改 | 服务层单点守卫 + 单测覆盖「跳阶/回退/终态锁」 |
| 活动引用多目标 | 孤儿记录、至少一个关联被漏校验 | 5 个可空 `reference` 各建 FK + 服务层「至少一个非空」+ 定时巡检
| 联系方式迁移期 `contact` 与 `person_profile` 并存 | 手机/邮箱漂移 | 迁移脚本回填 + 读取统一走 `contact`；`person_profile` 停止新增写入，双写期只保留一条主记录 |
| 应收期次挂发票而非合同 | 合同→回款链路需经发票 | 360 按「合同→订单→发票→期次」下钻，不做合同直连期次 |
| 有效报价唯一/公海/金额守恒无法 YAML 表达 | 规则散落 | 统一落 `meta/services/crm_*`，禁写进 API 层 |
| `sales_quotation.opportunity_id` 未建 FK（D2） | 可写入不存在的商机 | 建索引 + 服务层存在性校验 + 定时巡检孤儿值 |
| `person_profile` 头注「无字段级权限」过时 | 后续设计误判 | 以 `field_permission_checker.py` 为准，另开文档订正 |
| 权限码误用三段式 | 按钮不显示 | 统一 `{bo}:{action}` 两段 |

---

## 12. 交付清单

| 类型 | 文件 |
|---|---|
| 新增 schema（5 个） | `meta/schemas/crm_lead.yaml`、`contact.yaml`（表 `contacts`）、`crm_opportunity.yaml`、`crm_opportunity_line.yaml`、`activity.yaml`（表 `activities`） |
| 复用对象改动 | 无（仅复用 `sales_quotation.opportunity_id` 预留字段，不加列） |
| 枚举 | `crm_lead_source`、`crm_opportunity_stage`、`activity_type`、`crm_decision_role` |
| 迁移 | 每表一个 `meta/migrations/vNNN__*.py`（起始 **v459**；v458 已被 `wms_count_mobile` 占用），DDL 由 `python -m meta.tools.sync_schema --diff` 生成后逐字搬运；另加 `v465__contact_info_backfill.py`（`person_profile.mobile/email` → `contact`，按 `party_id` 匹配） |
| 菜单 | 改 `meta/core/menu_layering.py`：`GROUPS` 增 `crm`（「客户经营」，sort 15）+ `_BO_RULES` 增 `^crm_`；`contact` 规则指向 `party-master`；`activity` 规则指向 `project-task-center`；菜单由自动生成器建，**不写 migration**。报价/合同/订单/发票/期次放「客户 360」关联分区，不单独建菜单 |
| 服务 | `crm_lead_service`（转化事务+幂等+查重）、`crm_opportunity_service`（stage 守卫+金额一致性）、`activity_service`（关联/时间/状态守卫）、`contact_service`（主联系人唯一）；全部落 `meta/services/` |
| 测试 | 转化事务与幂等、stage 跳阶/回退/终态锁、活动状态机/关联完整性、主联系人唯一、四档数据权限、只读 ERP 对象 403、金额守恒 |
| 分层 | 新增文件落 L2（联系人）/ L4（线索/商机/活动）；跑 `test_capability_layer_lint.py` + `layering_baseline.json` 校验 |

---

## 13. 待决策 / 待定（已按头部产品校准）

> 结论速览：D1 维持薄表；D2 维持不建 FK（平台约束，非产品惯例）；**D3 由「禁止」改为「受控允许」**；D4 建表但行可选；**D5 由「不存」改为「迁入」**（对齐平台自身 TBD-2）；**D6 活动对象中立化为 `activity`（含待办）**。

| # | 事项 | 头部产品事实 | 建议 | 理由 / 落地 |
|---|---|---|---|---|
| D1 | 联系人载体 | D365 `Contact` 是独立表，`parentcustomerid` 挂 account/contact，自带 `jobtitle`、`department`；HubSpot Contact↔Company 为默认关联类型；Zoho Contact 挂 Account；供应商侧同护照样是自然人的职务/联系方式 | **A. 薄表 `contact`（客商共用）** | 四家均为独立对象；客户联系人与供应商联系人同类，统一建中立表 `contacts`、锚 `party_relation_id`，避免 `crm_contacts` 与供应商联系人分裂成两套；`person_profile` 是 1:1 联系方式，无法表达同一人在多客商的职务/角色 |
| D2 | `sales_quotation.opportunity_id` 建 FK？ | D365 `Quote.opportunityid` 是 Lookup（RequiredLevel=None，1:N `opportunity_quotes`），产品上是真关系且可空 | **不建 DB FK**（+ 索引 + 服务层存在性校验 + 孤儿巡检） | 平台 SQLite 对已有列加 `REFERENCES` 需整表重建，报价为核心大表；这是平台约束下的偏离，不是产品惯例 |
| D3 | 无报价直下单 | SAP `VA01` 可直接建单、报价可选；D365 `SalesOrder.quoteid` 为 RequiredLevel=None | **受控允许**：必须关联商机或销售合同 + 价目表取价 + 折扣超限审批 + `source=direct` 审计 | 全面禁止会与 ERP/行业惯例冲突；放开的代价用四条守卫控制 |
| D4 | 商机行是否 P0 | D365 `OpportunityProduct` 为标准表且支持 write-in（非目录）产品；Zoho Deals 子表单含数量/价格/折扣/金额；HubSpot line items 可挂 deal | **P0 建表 + UI 子表，但数据可空** | 允许仅有预估金额的轻量商机；有行时金额 = Σ 行（服务层计算），兼顾规范与效率 |
| D5 | 手机/邮箱放哪 | 行业联系方式均挂在 Contact（D365/HubSpot/Zoho 一致）；平台 `person_profile` 头注 TBD-2 已声明「Contact 立项时迁出」 | **迁入 `contact`**，`person_profile` 停止新增写入 | 避免 SSOT 分裂；迁移脚本按 `party_id` 回填到对应客商关系，缺客商关系无法归属的保留原值 |
| D6 | 活动对象命名/语义 | D365 Activity、Salesforce Task/Event、SAP Activity 均**同时承载计划与完成**（statecode/status + scheduled/actual 时间）；`interaction` 只表示已发生 | **中立 `activity`（表 `activities`）** | `interaction` 缺待办语义；`crm_activities` 把通用对象锁进 CRM；`activity_log` 仅留言/轻量内部待办，保持不动，仅把界面标签改为「留言与待办」 |

> 外部依据（2026-12-04 核验）：Dynamics 365 [Contact](https://learn.microsoft.com/en-US/dynamics365/sales/developer/entities/contact)、[Quote](https://learn.microsoft.com/en-US/dynamics365/sales/developer/entities/quote)、[SalesOrder](https://learn.microsoft.com/en-gb/dynamics365/developer/reference/entities/salesorder)、[OpportunityProduct](https://learn.microsoft.com/en-us/dynamics365/sales/developer/entities/opportunityproduct)；SAP `VA01` 可无报价建单（[Guru99](https://www.guru99.com/sales-order-detail-header-item-schedule.html)）；HubSpot [Contact↔Company 关联](https://developers.hubspot.com/docs/api-reference/latest/crm/associations/associate-records/guide)；Zoho [子表单](https://www.zoho.com.cn/crm/help/customization/subforms.html)。

---

## 14. 实现方案与任务分解（可执行）

### 14.0 实现期修正（写代码前必须知道）

| # | 修正 | 事实依据 | 对方案的影响 |
|---|---|---|---|
| A1 | **菜单不写 migration**：新 BO 的菜单由 `menu_auto_generator` 自动落库（`auto_generated=1`），且 stale 清理只删 `auto_generated=0` | `meta/services/menu_auto_generator.py:1-18`、`meta/scripts/init_menu_permissions.py:3434-3441` | 只需改 `meta/core/menu_layering.py`：`GROUPS` 增 `crm` 分组 + `_BO_RULES` 增 `^crm_` 规则（不加会落入默认 `platform-integration`）；`contact` 规则指向 `party-master`；`activity` 规则指向 `project-task-center`（与 task/case 同组）。仅「客户 360」这类聚合页才需 migration + `MIGRATION_OWNED_MENUS` 登记 |
| A2 | `activity` / `activity_log` / `task` **三者职责必须切清** | `meta/core/activity_log.py` 头注、`meta/api/bo/activity.py`、`task.yaml` | `activity` = 对客/对商活动（计划+已发生，渠道/方向/时长/结果）；`activity_log` = 单据留言（note）+ 单据级轻量内部待办（activity，open/done）；`task` = 流程任务（story/automation/approval/review/notification）。**禁止双写**；详情页可同时挂 `activity_timeline`（留言）与活动子表 |
| A3 | 迁移起始号 = **v459**（v458 已被 `wms_count_mobile` 占用） | `meta/migrations/` | 每表一个迁移；提交前 rebase 复核最大号（以目录实际文件为准），避免与其他 Agent 撞号 |
| A4 | `readonly_when` 不是平台原语 | 全仓 schema 无该键 | 用 `field_policies[].when` + `effect: readonly`；「字段值比较」类条件（如 `close_date` 非空锁金额）由服务层守卫 |
| A5 | 菜单是「数据」，权限码是「声明派生」 | `menu_auto_generator.py:9-17` | 新 BO 的 `crm_*:action` 权限由 YAML `actions` 派生；菜单由自动生成器写 `menus`，分组靠 `menu_layering`；仅聚合页需 `permission_set_menu_permissions` 关联 |

> A2 的判定标准：一条记录若回答「销售/供应商那边发生了什么、计划什么时候发生」（拜访/电话/邮件/会议 + 时间 + 结果），进 `activity`；若回答「同事说了什么/谁要做什么」，进 `activity_log`/`task`。

### 14.1 执行约束

1. 测试唯一入口 `python d:\filework\test.py --file <path>`；阶段收尾先 `--all` 再 `--failed` 复核并发假失败（禁 pytest）。
2. 独立 worktree + `scripts/agent_bootstrap.ps1 -AgentName crm -Port 301x`；禁在主工作树 commit/stash（AGENTS.md §1）。
3. DDL 由元数据推导：写 YAML → `python -m meta.tools.sync_schema --diff --against snapshot` → 把生成的 DDL **逐字**搬进 migration；禁手写列类型。
4. 迁移模板 = `v410__activity_log.py`：`MIGRATION_NAME`、`IF NOT EXISTS`、`migrate(db_path, skip_backup)`、回滚注释；连跑两次必须 `[SKIP]` 且终态一致。
5. 权限码单段 `{bo}:{action}`；写按钮前先查 `permissions` 表实际值（v249 已收敛）。
6. UI 零新增 Vue 页面：只补 `ui_view_config` 三态（list/form/detail）+ `child_sections` + `activity_timeline`。

### 14.2 依赖顺序

```text
v459 枚举种子
  └─ contact ─┬─ crm_leads ──────┐
                   └─ crm_opportunities ─ crm_opportunity_lines
                                        └─ activity
  └─ 菜单分组注册（menu_layering，非迁移）
       └─ 服务守卫（contact / lead / opportunity / activity）
            └─ UI 三态 + 活动时间线
                 └─ 测试与 P0 验收
```

> 先建全部表，再写服务：线索转化要在**同一事务**里写 contact + opportunity + lead 三张表。

### 14.3 P0 任务卡

| ID | 任务 | 产出文件 | 依赖 | 完成判据 |
|---|---|---|---|---|
| P0-01 | 4 组枚举种子 | `meta/migrations/v459__crm_enums.py` | — | `enum_types`×4（`crm_lead_source` / `crm_opportunity_stage` / `activity_type` / `crm_decision_role`）可查；重复执行为 SKIP（照 `meta/migrations/` 中最近一例枚举种子迁移） |
| P0-02 | 联系人对象（客商共用） | `meta/schemas/contact.yaml`（表 `contacts`）、`v460__contacts.py` | P0-01 | `(party_relation_id, party_id)` 唯一索引存在；`mobile/email` 列存在；列表无裸 ID |
| P0-03 | 线索对象 | `crm_lead.yaml`、`v461__crm_leads.py` | P0-01 | 7 态状态机与 7 个动作生效；`converted_*_id` 三列可空；取号连续 |
| P0-04 | 商机头 | `crm_opportunity.yaml`、`v462__crm_opportunities.py` | P0-02 | `status` 4 态 + 5 动作；`stage` 5 值普通字段；`owner_user_id/org_id/sales_org_id` 齐备 |
| P0-05 | 商机行 | `crm_opportunity_line.yaml`、`v463__crm_opportunity_lines.py` | P0-04 | `parent_child` 生成 FK；`item_name_text` 允许非目录项 |
| P0-06 | 活动对象（通用，含待办） | `activity.yaml`（表 `activities`）、`v464__activities.py` | P0-04 | `status` 4 态 + `schedule/start/complete/cancel/reschedule` 5 动作；`activity_type` 6 值；5 个可空引用列 + FK；`completed` 后事实字段只读 |
| P0-07 | 菜单分组 | `meta/core/menu_layering.py`（`GROUPS` + `_BO_RULES`） | P0-02..06 | `crm_leads/crm_opportunities/crm_opportunity_lines` 落在 CRM 分组；`contact` 落「客商主数据」；`activity` 落「项目与任务中心」；`auto_generated=1`；重启后仍在；`test_menu_layering*` 分组计数断言同步更新 |
| P0-08 | 联系人服务 | `meta/services/contact_service.py` | P0-02 | 同一 party_relation 主联系人唯一；并发写第二个主联系人被拒（`CONTACT_PRIMARY_CONFLICT`） |
| P0-09 | 线索转化服务 | `meta/services/crm_lead_service.py`；`meta/api/crm_lead_api.py`（`POST .../crm_leads/{id}/convert`，路径按现有 `/api/` 约定）；`app_builder.py` 注册 Blueprint | P0-03/08 | 单事务四步（查重→客户→联系人→可选商机）；重复调用返回首次结果（`already_converted=true`）；任一步失败全回滚；转化后线索只读 |
| P0-10 | 商机守卫 | `meta/services/crm_opportunity_service.py` | P0-04/05 | 跳阶拒绝（`CRM_STAGE_SKIP`）；回退需 `crm_opportunity:regress_stage` + `close_reason`；`won/lost` 后金额/阶段/概率/预计成交日只读；有行时 `amount = Σ line.amount`（`CRM_AMOUNT_MISMATCH`） |
| P0-11 | 活动守卫 | `meta/services/activity_service.py` | P0-06 | 五个关联至少一个非空（`ACTIVITY_REF_REQUIRED`）；`planned` 需 `scheduled_at`、`completed` 需 `occurred_at`（`ACTIVITY_TIME_REQUIRED`）；`completed/cancelled` 后事实字段只读（`ACTIVITY_TERMINAL_LOCKED`）；禁止写 `activity_log` |
| P0-12 | UI 三态与时间线 | 5 份 YAML 的 `ui_view_config` | P0-02..06 | list/form/detail 三态齐全；商机详情含 `crm_opportunity_lines` 子表 + `activity_timeline`（留言）；线索详情含转化按钮；活动详情含状态动作按钮 |
| P0-13 | 测试与验收 | `meta/tests/service/test_crm_*.py`、`meta/tests/service/test_activity_*.py`、`meta/tests/api/test_crm_*.py` | 全部 | §10 P0 的 10 条验收逐条有对应用例；`test_schema_single_source.py` / `test_schema_migration_drift.py` 通过 |
| P0-14 | 联系方式回填 | `meta/migrations/v465__contact_info_backfill.py` | P0-02 | 按 `party_id` 把 `person_profile.mobile/email` 回填到 `contact`；无客商关系可归属的保留原值并计入报告；重复执行为 SKIP |
| P0-15 | `activity_log` 界面词消歧 | `activity_timeline` 相关文案（前端组件 + 测试快照） | P0-06 | 单据详情的「留言与活动」改为「留言与待办」；不出现与 `activity` 的「活动」同名入口 |

**任务卡外的硬性动作**

- `crm_lead.yaml` 的 `actions` 只放 `convert`（`type: action`）+ 7 个状态动作；CRUD 由平台自动生成。
- `crm_opportunity_line.yaml` 用 `parent_child`（`parent_field: opportunity_id`），不手写 FK。
- 所有新对象 `deletion_policy`：线索 `restrict`（转化后不可删）、商机 `restrict`（有行）、联系人 `restrict`（有商机引用）、活动 `restrict`（用 `cancelled` 代替删除，保留审计痕迹）。

### 14.4 服务层接口契约（签名即约定）

```python
# meta/services/crm_lead_service.py
def convert_lead(ds, lead_id: int, payload: dict, actor: str) -> dict:
    """单事务转化。返回 {lead, account_id, contact_id, opportunity_id, already_converted}。
    错误码：CRM_LEAD_NOT_FOUND / CRM_LEAD_STATE_INVALID / CRM_LEAD_DUPLICATE /
            CRM_LEAD_CONVERT_FAILED。幂等键 = converted_opportunity_id（为空才执行）。"""

# meta/services/crm_opportunity_service.py
def validate_stage_change(ds, opp_id: int, old_stage: str, new_stage: str,
                          has_regress_permission: bool, close_reason: str | None) -> None:
    """跳阶→CRM_STAGE_SKIP；回退无权限/无原因→CRM_STAGE_REGRESS_DENIED；终态→CRM_OPP_TERMINAL_LOCKED。"""

def recompute_amount(ds, opp_id: int) -> Decimal:
    """有行时回写 amount = Σ line.amount；无行保持手填。"""

# meta/services/contact_service.py
def ensure_single_primary(ds, party_relation_id: int, contact_id: int) -> None:
    """同 party_relation 仅一个 is_primary=1；冲突→CONTACT_PRIMARY_CONFLICT。"""

# meta/services/activity_service.py
def validate_refs(ds, payload: dict) -> None:
    """lead_id/opportunity_id/contact_id/account_id/case_id 至少一个非空；
    各非空引用做存在性校验；不合法→ACTIVITY_REF_REQUIRED / ACTIVITY_REF_INVALID。"""

def validate_times(status: str, scheduled_at, occurred_at) -> None:
    """planned 需 scheduled_at；completed 需 occurred_at；
    否则→ACTIVITY_TIME_REQUIRED。"""

def ensure_editable(ds, activity_id: int, changed_fields: set[str]) -> None:
    """completed/cancelled 后事实字段只读；违规→ACTIVITY_TERMINAL_LOCKED。
    允许例外：next_step、附件、owner_user_id。"""
```

**挂接点**：状态动作走 YAML `rules[type=state_transition]`；跨字段/跨表校验由 `meta/api/wiring.py` 的 before-update hook 调 service（照该文件现有 hook 注册方式）；转化是独立 Blueprint，不经通用 CRUD。

### 14.5 P1–P3 任务卡

| ID | 任务 | 产出 | 完成判据 |
|---|---|---|---|
| P1-01 | `opportunity_id` 索引 + 存在性校验 | `v466__quotation_opportunity_index.py`、`crm_quotation_guard.py` | 商机不存在时建报价被拒；索引存在；D2 维持不建 FK |
| P1-02 | 商机详情报价分区 | `crm_opportunity.yaml` `related_sections`（按 `opportunity_id` 过滤） | 详情页可列报价；状态只能走既有 8 动作 |
| P1-03 | 转化事实只读 | 报价转化分区（读 `sales_quotation_conversion`） | 已转订单数/次数/累计数量与本表一致；不读 `sales_order.quote_id` |
| P2-01 | 赢单生成销售合同草稿 | `crm_contract_service.py` | 生成 `sales_contract(status=draft)` + `contract_link`；不自动提交审批 |
| P2-02 | 受控直下单守卫 | `crm_order_guard_service.py` | 缺商机/合同、无价目表、折扣超限→拒绝；`source=direct` 落审计 |
| P2-03 | ERP 对象只读 | 角色权限 + 服务层 403 | `sales_order`/`customer_invoice`/`customer_invoice_schedule` 写接口除受控直下单外 403 |
| P2-04 | 客户 360 | `customer_account.yaml` `related_sections` | 一屏：联系人/商机/报价/合同/订单/发票/期次/工单 |
| P3-01 | 工单接入 | `case` 的 `case_type` 种子 + `case_link` | 合同/订单可发起工单并回链 |
| P3-02 | 看板与 AI 建议 | `ui_view_config.report` + 只读建议 API | 建议不直接改数据，需人工确认 |

### 14.6 测试矩阵

| 验收点 | 用例文件 | 类型 |
|---|---|---|
| 线索转化事务/幂等/查重 | `meta/tests/service/test_crm_lead_convert.py` | service |
| 商机 stage 跳阶/回退/终态锁/金额一致 | `meta/tests/service/test_crm_opportunity_guard.py` | service |
| 主联系人唯一 | `meta/tests/service/test_contact_primary.py` | service |
| 活动状态机/关联完整性/终态锁 | `meta/tests/service/test_activity_guard.py` | service |
| 对象/字段/数据权限（self vs department_tree） | `meta/tests/api/test_crm_permissions.py` | api |
| Schema 单源/迁移漂移 | `meta/tests/architecture/test_schema_single_source.py`、`test_schema_migration_drift.py` | arch |
| 分层（L2/L4） | `meta/tests/architecture/test_capability_layer_lint.py` | arch |
| 菜单不消失 | 重启后查 `menus.is_active` + `menu_permissions` 无孤儿 | 手工/脚本 |

### 14.7 每期完成定义（DoD）

```
□ 本任务卡全部完成判据逐条打勾
□ python d:\filework\test.py --all；再跑 --failed 无非预期失败
□ python -m meta.tools.sync_schema --check 无漂移
□ migration 连跑两次终态一致（幂等）
□ 新菜单重启服务后仍在（不被 stale 清理）
□ 权限码已查 permissions 表确认（单段式）
□ 复用对象 states/transitions 零改动（git diff 仅新增文件）
```

---

## CHANGELOG

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-04 | v2.0 | 按 SSOT + 元数据驱动重写；删除重复建模；头部产品校准 D1–D5 |
| 2026-12-04 | v2.1 | 新增 §14 实现方案与任务分解：A1–A5 实现期修正、P0 13 张任务卡、服务契约、P1–P3 任务、测试矩阵、DoD |
| 2026-12-04 | v2.2 | 联系人中立化：`crm_contacts` → `contact`（表 `contacts`），锚点 `account_id` → `party_relation_id`，归 L2 客商主数据、客商共用；同步修订 §0/§2/§3.2/§4/§6/§9.1/§12/§13/§14 与菜单分组 |
| 2026-12-04 | v2.3 | 活动中立化：`crm_activities` → `activity`（表 `activities`），4 态状态机 + 5 个显式可空引用 + 服务层「至少一个关联/时间/终态只读」守卫；新增 D6（活动对象命名）与 §5.9；`activity_log` 界面词改「留言与待办」；迁移号因 v458 被占整体顺延（P0 从 v459 起、P1-01 → v466）；同步修订 §0/§1/§2/§3/§4/§6/§7/§8/§9/§10/§11/§12/§13/§14 |