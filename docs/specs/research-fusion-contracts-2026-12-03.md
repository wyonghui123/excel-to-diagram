# Oracle Fusion 合同管理（Contracts）深度研究（2026-12-03）

> 目的：补齐平台在「合同全生命周期」方向的产品对标，为合同域（销售合同 / 采购合同 / 项目合同）的能力规划与分层归属提供事实依据。
> 范围：Oracle Fusion Cloud——Procurement Contracts（买方向）、Enterprise Contracts / Customer Contracts（卖方向）、Project Contracts（项目计费方向），以及合同与 Purchasing、Receivables、Projects、Revenue Management、Order Management、电子签、审批流的接缝。
> 来源口径：只采用 `docs.oracle.com` 官方文档；官方未明确的条目标注「未找到官方来源」，不臆造。标注 **【确定】/【基本确定】** 区分证据强度。本文所有 URL 见文末「附录：来源」。

---

## 0. 结论先行

1. **Fusion 没有「一个合同模块」，而是三套能力共用一套合同内核**：Procurement Contracts（buy intent，采购/供应商侧）、Enterprise Contracts / Customer Contracts（sell intent，客户/销售侧）、Project Contracts（sell intent + 项目计费/收入）。三者共享合同类型、状态机、条款库、审批、签署，差异体现在「履约」还是「计费」【确定】。
2. **合同类型（Contract Type）是配置模板，不是代码枚举**；其中 **Intent（Buy / Sell）创建后不可修改**，决定了合同后续能做什么（履约建 PO / 计费开票）【确定】。
3. **合同状态机是预定义、不可新增的**（Draft / Pending approval / Pending signature / Sent for signature / Active / Hold / Under amendment / Closed / Expired / Canceled）；可配置的是「用户状态与转换」，只能在预定义状态之上做扩展【确定】。
4. **版本与修订是合同域的核心机制**：Amend 进入 `Under amendment`，可 Create New Version / Revert；启用「无版本修订」时直接改当前版本，旧版本只在 History 中可查【确定】。
5. **合同内容治理由四件套组成**：条款库（Clause Library）→ 合同条款模板（Contract Terms Template）→ Contract Expert（按变量/问卷推荐条款）→ 偏差（Deviations，条款偏差 + 政策偏差）【确定】。
6. **审批与签署是两条独立轨道**：审批走 BPM（Approve / Reject / Request Information / Delegate / Reassign），签署走手工或电子签（DocuSign / OneSpan）；需要签署时审批通过后进入 `Pending signature`，由 `Track Electronic Signature Status` 进程回写 `Active`【确定】。
7. **采购侧合同的价值在「履约 + 承诺」**：履约行（Contract Fulfillment）按 contractual / noncontractual、inbound / outbound 分类，据此创建 PO / Blanket Purchase Agreement / Contract Purchase Agreement；合同金额可作为承诺（Commitments），Encumbrance Level 可选 Agreement 或 Release【确定】。
8. **客户/项目侧合同的价值在「计费 + 收入」**：Bill Plan 管开票、Revenue Plan 管收入确认，二者可跨行复用但每行只能各挂一个；Billing Controls 分 Hard limit（阻止超额）与 Soft limit（仅告警）；发票生成走 Create Billing Transactions → Create Invoice → Receivables【确定】。
9. **合同交付物（Contract Deliverables）是跨产品对象**：企业合同、采购单据、寻源都可挂交付物；支持 contractual/noncontractual、一次性/重复、固定/相对到期日与通知【确定】。
10. **对本平台**：已有「合同承诺单据」骨架（`sales_contract` / `purchase_contract` + 行 + 期次），**缺五块能力**——合同类型模板、条款库与偏差、版本/修订、履约与承诺联动、计费计划（Bill Plan / Revenue Plan）与里程碑驱动开票。建议按 L4 主承载、L1/L2 提供配置与规则、L0 提供编号/模板渲染/电子签适配的方式补齐（详见 §12–§13）。

| # | 结论 | 对本项目的直接影响 |
|---|---|---|
| C1 | 三套合同共用内核、按 Intent 分流 | 不建三套合同表；用合同类型 + Intent 区分销售/采购/项目 |
| C2 | 合同类型是模板，Intent 不可变 | `type_definitions` 需扩展 contract 专属属性，且 Intent 落库后只读 |
| C3 | 状态机预定义不可扩展 | 现有四态需扩充，且不能允许业务自定义新状态码 |
| C4 | 版本/修订是核心 | 合同表需加版本轴与 amendment 状态 |
| C5 | 条款库 + 模板 + Expert + 偏差 | 需新增条款主数据与合同条款快照 |
| C6 | 审批与签署分离 | 现有审批需增加「待签署」阶段与签署回写 |
| C7 | 采购合同 → 履约 → PO/BPA/CPA | 采购合同需补履约行与释放控制 |
| C8 | 销售/项目合同 → Bill Plan / Revenue Plan | 销售合同行需补计费计划与收入计划 |
| C9 | 交付物跨单据 | 交付物作为独立子对象，不绑定单一合同类型 |
| C10 | 现有骨架可复用 | 不推翻 `sales_contract` / `purchase_contract`，增量补齐 |

---

## 1. 能力地图：三套合同能力的边界

| 能力 | 产品域 / 文档 | Intent | 典型单据 | 核心价值 |
|---|---|---|---|---|
| Procurement Contracts | Sales > Contract Management（采购合同授权）【确定】 | Buy | 采购合同、Base Contract、Contract Purchase Agreement、Blanket Purchase Agreement | 把「谈定的采购条件」转成可执行履约与承诺 |
| Enterprise Contracts / Customer Contracts | Sales > Enterprise Contracts【确定】 | Sell | 客户合同、销售协议、服务合同 | 管合同内容、审批、签署与版本 |
| Project Contracts | Project Management > Project Contracts【确定】 | Sell | 项目合同、计费合同 | 把合同行转成 Bill Plan / Revenue Plan，驱动开票与收入 |

### 1.1 三者的共用与差异

- **共用**：合同类型、合同状态机、条款库、条款模板、Contract Expert、偏差、审批、电子签、交付物、关联合同、合同风险、版本/修订【确定】。
- **差异**：
  - 采购合同独有 **Contract Fulfillment**（创建 PO / BPA / CPA）与 **Commitments**（承诺/保留）【确定】。
  - 客户/项目合同独有 **Bill Plan / Revenue Plan / Billing Controls / Milestone Billing** 与项目计费选项【确定】。
- **Base Contract**：一种特殊合同，**没有 primary party、不能激活**，用于先沉淀合同内容、后续再派生具体合同【确定】。

> 结论：**合同内核（类型/状态/条款/审批/签署/版本）应当共享；履约与计费是两条按 Intent 分流的能力。** 若把履约与计费都塞进一个合同服务，会导致买卖双方语义互相污染。

---

## 2. 合同类型与数据模型

### 2.1 Contract Type 的关键属性

| 属性 | 作用 | 约束 / 备注 |
|---|---|---|
| Class | 合同大类：Enterprise Contract / Agreement / Partner Agreement【确定】 | 决定合同在哪些业务流程中可用 |
| Intent | Buy / Sell【确定】 | **创建后不可修改**【确定】 |
| Allow lines | 是否允许合同行【确定】 | 无行的合同（如部分协议）可关闭 |
| Line Class | 行类型：Project / Service / Warranty 等【确定】 | 决定行可用的计费/履约行为 |
| Requires Signature | 是否需要签署【确定】 | 影响审批通过后的状态 |
| Enable Electronic Signature | 是否启用电子签【确定】 | 决定是否走 DocuSign / OneSpan |
| Numbering | 合同编号方案【确定】 | 与合同类型绑定 |
| Buyer / Seller 角色 | 合同双方角色定义【确定】 | 与 Party 模型对接 |
| Layout Template | 合同输出布局模板【确定】 | 影响 PDF/打印 |
| Notifications | 合同通知配置【确定】 | 事件驱动 |
| Project Billing Options | 项目计费相关选项【确定】 | 仅 sell intent + 项目场景 |
| 高级授权开关 | 风险、关联合同、条款授权等【确定】 | 控制页面/能力可见性 |

### 2.2 行类型（Line Class）

| Line Class | 语义 | 典型用途 |
|---|---|---|
| Project | 项目行【确定】 | 项目合同、里程碑计费 |
| Service | 服务行【确定】 | 服务合同、T&M / 固定价 |
| Warranty | 质保行【确定】 | 质保服务、售后承诺 |

> 行类型是合同类型上的「可用集合」，不是全局枚举；同一合同类型可允许多种行类型【基本确定】。

### 2.3 合同数据模型（逻辑对象）

| 对象 | 说明 | 关系 |
|---|---|---|
| Contract Header | 合同头：类型、Intent、双方、金额、状态、版本、日期【确定】 | 1:N 行 |
| Contract Line | 合同行：行类型、物料/服务、数量、价格、计费方式【确定】 | N:1 头；1:N 期次/履约行 |
| Contract Party | 合同参与方与角色【确定】 | N:1 头 |
| Contract Terms | 合同条款快照（条款、章节、变量、偏差）【确定】 | 1:N 头 |
| Contract Deliverables | 合同交付物（承诺项）【确定】 | 1:N 头/行 |
| Contract Fulfillment | 履约行（仅 buy intent）【确定】 | 1:N 行 |
| Bill Plan | 开票计划（sell intent）【确定】 | N:1 行，可跨行复用 |
| Revenue Plan | 收入计划（sell intent）【确定】 | N:1 行，可跨行复用 |
| Contract Risk | 合同风险【确定】 | N:1 头 |
| Related Contracts | 关联合同【确定】 | N:N |
| Version / History | 版本与历史快照【确定】 | N:1 头 |

> 说明：Bill Plan / Revenue Plan **可以跨合同行复用**，但**每一行只能关联一个 Bill Plan 和一个 Revenue Plan**【确定】。这决定了数据模型是「计划主数据 + 行引用」，不是「行内嵌计划」。

### 2.4 Base Contract 的特殊性

- 没有 primary party【确定】。
- 不能激活（不能进入 Active）【确定】。
- 用途：先建合同内容（条款、模板、条款库沉淀），后续派生为正式合同【基本确定】。

---

## 3. 生命周期与状态机

### 3.1 预定义状态

| 状态 | 语义 | 是否终态 |
|---|---|---|
| Draft | 草稿【确定】 | 否 |
| Pending approval | 审批中【确定】 | 否 |
| Pending signature | 待签署（需要签署时）【确定】 | 否 |
| Sent for signature | 已发送电子签【确定】 | 否 |
| Active | 生效【确定】 | 否 |
| Hold | 挂起【确定】 | 否 |
| Under amendment | 修订中【确定】 | 否 |
| Closed | 已关闭【确定】 | 是【基本确定】 |
| Expired | 已过期【确定】 | 是【基本确定】 |
| Canceled | 已取消【确定】 | 是【基本确定】 |

> **预定义状态不可新增**；可配置的是「用户状态与转换（user statuses and transitions）」，在预定义状态之上做业务扩展【确定】。

### 3.2 主要动作与状态迁移

| 动作 | 起始状态 | 目标状态 | 证据 |
|---|---|---|---|
| Submit for Approval | Draft | Pending approval | 【确定】 |
| Approve | Pending approval | Active；需要签署时 → Pending signature | 【确定】 |
| Reject | Pending approval | Draft 或 Under amendment | 【确定】 |
| Amend | Active | Under amendment | 【确定】 |
| Create New Version | Under amendment | Under amendment（新版本） | 【确定】 |
| Revert | Under amendment | 上一版本 | 【确定】 |
| Send for Signature | Pending signature | Sent for signature | 【确定】 |
| Track Electronic Signature Status | Sent for signature | Active（签署完成回写） | 【确定】 |
| Hold / Remove Hold | Active ↔ Hold | 对应状态 | 【基本确定】 |
| Close | Active | Closed | 【基本确定】 |
| Expire | Active | Expired | 【基本确定】 |
| Cancel | 非终态 | Canceled | 【基本确定】 |

> 迁移明细以官方 `Contract Actions and Status Changes` 为准；上表为流程归纳，标注【基本确定】的行为需在实现前二次核对。

### 3.3 状态机的设计要点

1. **状态与审批状态是两套字段**：`Pending approval` 是合同状态，审批明细另有审批实例状态；不要用一套状态字段混装【基本确定】。
2. **签署是审批后的独立阶段**：需要签署时，审批通过不等于生效【确定】。
3. **修订期间合同仍可被引用**：`Under amendment` 是「可编辑的生效合同」，不是失效【基本确定】。
4. **终态不可复活**：Closed / Expired / Canceled 不应提供回到 Active 的动作；若业务需要「重开」，应新建合同或走明确的重开流程【基本确定】。

---

## 4. 版本、修订与续约

### 4.1 修订（Amendment）与版本（Version）

| 机制 | 行为 | 备注 |
|---|---|---|
| Amend | Active → Under amendment，产生可编辑副本【确定】 | 审批通过后回到 Active |
| Create New Version | 在 Under amendment 中创建新版本【确定】 | 版本号递增 |
| Revert | 回退到上一版本【确定】 | 丢弃当前修订 |
| 无版本修订 | 允许 Amend 不产生新版本，直接改当前版本【确定】 | 旧值只在 History 可查【确定】 |
| 历史查询 | 旧版本只在 History 中可查【确定】 | 不作为当前合同使用 |

> 设计含义：**合同表需要「当前版本 + 版本历史」两层**；不能只靠 audit 日志代替版本，因为版本要能整体回退与对比。

### 4.2 续约（Renewal）

| 续约方式 | 行为 |
|---|---|
| Automatic | 到期自动续约【确定】 |
| Manual | 到期提示，人工发起续约【确定】 |
| Do not renew | 不续约【确定】 |

- 自动续约由进程 `Automatically Renew Eligible Contracts and Contract Lines` 执行【确定】。
- 续约模板需启用 **mark-up / mark-down / reprice** 能力，才能按规则调整续约价格【确定】。
- 续约合同初始状态由 **Customer Acceptance / Internal Approval** 配置决定【确定】。
- 续约可按合同头或合同行粒度执行【基本确定】。

---

## 5. 条款库、模板与 Contract Expert

### 5.1 Clause 对象模型

| 对象 / 属性 | 说明 |
|---|---|
| Standard Clause | 标准条款，可被模板引用【确定】 |
| Include by Reference | 引用式条款（buy intent 常用）【确定】 |
| Provision Clause | 供应条款（buy intent）【确定】 |
| Mandatory | 必选条款【确定】 |
| Protected | 受保护条款，业务不可改【确定】 |
| Alternate | 备选条款【确定】 |
| Incompatible | 互斥条款【确定】 |
| Global | 全局条款，可跨 BU 采纳【确定】 |
| Sections | 条款章节【确定】 |
| Folders | 条款库目录【确定】 |
| Numbering | 条款编号方案【确定】 |
| Layout Template | 条款/合同输出布局【确定】 |
| Adoption / Translation | 跨 BU 采纳与多语言翻译【确定】 |

### 5.2 Contract Terms Template

- 模板绑定 **合同类型 / 采购单据类型**【确定】。
- 模板由 **Sections + Clauses + Deliverables** 组成【确定】。
- 可启用 **Contract Expert**【确定】。
- 模板选择规则优先于默认模板【确定】。
- 模板决定合同初始条款集合与章节结构【确定】。

### 5.3 Contract Expert

- 依据 **变量值 / 问卷答案** 执行业务规则，推荐附加条款【确定】。
- 可设置 **Expert Clauses Mandatory**，强制保留推荐条款【确定】。
- **重复运行会移除上次插入的条款**（不会移除被改为非标准条款的内容）【确定】。
- 设计含义：Expert 插入的条款需要打「来源标记」，否则重复运行无法精确清理【基本确定】。

### 5.4 偏差（Deviations）

| 偏差类型 | 判定 | 处理 |
|---|---|---|
| Clause Deviation | 条款缺失 / 非标准 / 无效【确定】 | 标记并要求说明或审批 |
| Policy Deviation | 变量值与问卷答案对比公司政策不一致【确定】 | 触发额外审批规则 |
| Generate for Approval | 生成偏差 PDF 附到审批通知【确定】 | 审批人可见 |
| 审批规则联动 | 可基于偏差配置额外审批规则【确定】 | 偏差越大审批层级越高 |

### 5.5 条款治理的闭环

```
条款库（Clause Library）
   → 合同条款模板（Template：sections + clauses + deliverables）
      → Contract Expert（按变量/问卷推荐）
         → 合同条款快照（Contract Terms）
            → 偏差检测（clause / policy）
               → 审批（含偏差 PDF）
                  → 签署 → 生效
```

> 关键设计：**合同条款必须是「快照」而不是「引用」**。条款库后续修改不能改变已生效合同的内容，否则版本与审计失效【基本确定】。

---

## 6. 审批与签署

### 6.1 审批

- 流程：Validate → Submit → Pending approval【确定】。
- 审批人可：Approve / Reject / Request Information / Delegate / Reassign / 加签【确定】。
- 审批策略支持审批人组、并行审批【确定】。
- 审批通过：进入 Active，或需要签署时进入 Pending signature【确定】。
- 审批拒绝：回到 Draft 或 Under amendment【确定】。

### 6.2 签署

| 方式 | 行为 |
|---|---|
| 手工签署 | 线下签署后在系统标记【确定】 |
| 电子签 | 集成 DocuSign / OneSpan【确定】 |
| 发送签署 | Pending signature → Sent for signature【确定】 |
| 状态回写 | `Track Electronic Signature Status` 进程把签署结果回写为 Active【确定】 |

### 6.3 客户接受（Customer Acceptance）

- 部分场景（尤其续约/销售合同）需要客户接受后才进入下一状态【确定】。
- Customer Acceptance 与 Internal Approval 可组合决定合同初始状态【确定】。

---

## 7. 采购侧履约与承诺

### 7.1 履约类型（Contract Fulfillment）

| 维度 | 取值 | 说明 |
|---|---|---|
| 承诺性 | Contractual / Noncontractual【确定】 | 是否形成可执行承诺 |
| 方向 | Inbound / Outbound【确定】 | 采购收货 / 销售发货方向 |
| 生成方式 | 手工或 Autocreate Fulfillment Lines【确定】 | 由合同行自动派生履约行 |

### 7.2 从履约行创建采购单据

| 履约目标 | 生成单据 | 状态回写 |
|---|---|---|
| 标准采购 | Purchase Order【确定】 | PO Created【确定】 |
| 长期协议 | Blanket Purchase Agreement【确定】 | Agreement Created【确定】 |
| 合同协议 | Contract Purchase Agreement【确定】 | Agreement Created【确定】 |
| 跟踪 | `Track Purchasing Activity`【确定】 | 回写已执行数量/金额 |

### 7.3 承诺与金额控制

- 合同金额可作为 **Commitments**（承诺/保留）【确定】。
- **Encumbrance Level** 可选 **Agreement** 或 **Release**【确定】：
  - Agreement：在协议层保留金额【确定】。
  - Release：在释放单层保留金额【确定】。
- 合同历史显示 buy intent 的 **agreed amount**、sell intent agreement 的 **committed amount**【确定】。
- 采购合同可配置金额上限、最小释放金额、超释放模式（对应本平台 `amount_limit` / `min_release_amount` / `over_release_mode`）【基本确定】。

### 7.4 关键限制

- 合同进入 **amendment** 后，**不能新增/编辑履约行**【确定】。
- 履约行与采购单据之间需要幂等与回写，避免重复建单【基本确定】。

---

## 8. 客户 / 项目侧计费与收入

### 8.1 Bill Plan 与 Revenue Plan

| 计划 | 作用 | 关键属性 |
|---|---|---|
| Bill Plan | 决定何时开票、开多少【确定】 | Invoice Method、Billing Extensions、Schedules & Overrides【确定】 |
| Revenue Plan | 决定何时确认收入、确认多少【确定】 | Revenue Method、收入计划【确定】 |
| 复用 | 可跨合同行复用【确定】 | 每行只能关联一个 Bill Plan / 一个 Revenue Plan【确定】 |
| Hold | 可挂起计划【确定】 | 挂起期间不生成交易 |

- 计划组件（Bill Plan / Revenue Plan Components）共同决定金额、日期、方法【确定】。
- Rate-based 计划支持 **Schedules & Overrides**【确定】。

### 8.2 Billing Controls

| 控制 | 行为 |
|---|---|
| Hard Limit | 达到上限**阻止**超额开票【确定】 |
| Soft Limit | 达到上限**仅告警**，仍可开票【确定】 |

### 8.3 发票生成流程

```
Create Billing Transactions
  → 校验合同/行/计划
  → 映射计费事件
  → 更新合同行已用资金
Create Invoice
  → 生成发票行与分配
  → 进入 Receivables
```

- 支持并行实例（2–5）以提高吞吐【确定】。
- 计费交易与发票生成需幂等，避免重复开票【基本确定】。

### 8.4 里程碑计费（Milestone Billing）

- 里程碑在**合同审批后**进入项目计划【确定】。
- 里程碑完成后审批触发开票或收入事件【确定】。
- 可用于固定价合同，也可用于 T&M 奖金【确定】。
- 设计含义：里程碑是「合同 ↔ 项目」的桥，必须有独立对象与状态机【基本确定】。

### 8.5 项目计费选项

| 选项 | 说明 |
|---|---|
| Intercompany | 跨法人计费【确定】 |
| Interproject | 跨项目计费【确定】 |
| Billing Controls | Hard / Soft 限额【确定】 |

---

## 9. 合同交付物（Contract Deliverables）

| 维度 | 取值 | 说明 |
|---|---|---|
| 承诺性 | Contractual / Noncontractual【确定】 | 是否形成合同义务 |
| 频次 | One-time / Repeating【确定】 | 一次性 / 重复 |
| 到期日 | Fixed / Relative【确定】 | 固定日期 / 相对日期 |
| 通知 | 支持到期通知【确定】 | 事件驱动 |
| 文档仓库 | 可作为谈判到签约的文档仓库【确定】 | 附件管理 |
| 适用范围 | 企业合同、采购单据、寻源【确定】 | 跨产品 |

> 设计含义：交付物**不应挂在单一合同表下**，应作为可挂接到「合同 / 采购单据 / 寻源」的独立对象【基本确定】。

---

## 10. REST API 与关键字段

| 场景 | 资源 | 说明 |
|---|---|---|
| 销售/企业合同 | `POST /fscmRestApi/resources/11.13.18.05/contracts`【确定】 | 合同主资源 |
| 合同行 | `contracts/{id}/child/ContractLine`【确定】 | 行子资源 |
| 开票计划 | `contracts/{id}/child/BillPlan`【确定】 | Bill Plan 子资源 |
| 合同参与方 | `contracts/{id}/child/ContractParty`【确定】 | 参与方 |
| 合同条款 | `contracts/{id}/child/ContractTerms`【确定】 | 条款快照 |
| 采购单据合同文档 | `purchaseOrders/{id}/child/contractDocuments`【确定】 | 采购合同文档 |
| 采购单据模板使用 | `draftPurchaseOrders/{id}/child/templateUsages/.../Clause`【确定】 | 条款模板 |
| 采购协议 | `draftPurchaseAgreements` / `purchaseAgreementLines`【确定】 | 协议与协议行 |
| 寻源应用模板 | `supplierNegotiations/{id}/action/applyLatestTemplate`【确定】 | 寻源套用最新模板 |

> 版本号（11.13.18.05）随季度更新，落地时以实际环境 `/fscmRestApi/resources/latest` 或对应版本文档为准【基本确定】。

---

## 11. 集成点

| 集成对象 | 方向 | 说明 |
|---|---|---|
| Purchasing | 合同 → PO/BPA/CPA【确定】 | 履约行创建采购单据，回写状态 |
| Receivables | 合同 → 发票【确定】 | 计费交易生成发票 |
| Projects | 合同 ↔ 项目【确定】 | 里程碑、Bill Plan / Revenue Plan |
| Revenue Management | 合同 → 收入【确定】 | Revenue Plan 驱动收入确认 |
| Order Management | 合同 ↔ 订单【基本确定】 | 销售协议/合同带出订单默认值 |
| CPQ | 报价 → 合同【基本确定】 | 报价转合同 |
| DocuSign / OneSpan | 合同 → 签署【确定】 | 电子签 |
| BPM / SOA | 合同 → 审批【确定】 | 审批流 |
| BI Publisher | 合同 → PDF【确定】 | 布局模板渲染 |
| Commitments / GL | 合同 → 承诺/保留【确定】 | Encumbrance |

---

## 12. 与本平台 L0–L5 的映射与差距

### 12.1 分层归属建议

| 能力 | 建议层 | 理由 |
|---|---|---|
| 合同头/行/版本/修订/履约/计费 | **L4 商务履约** | 直接产生商务承诺与执行单据 |
| 合同类型、条款库、条款模板、交付物定义 | **L2 主数据** | 配置型主数据，被 L4 引用 |
| 审批流、通知、Contract Expert 规则 | **L1 业务平台** | 规则与流程能力 |
| 编号、布局/PDF 渲染、电子签适配、REST | **L0 技术平台** | 通用技术能力 |
| 偏差校验（政策合规） | **L5 横切** | 被合同调用、不依赖 L3/L4 |

> 依赖方向遵循现有铁律：L4 可依赖 L0–L2 + L5；L2 不依赖 L4；L5 不依赖 L3/L4。

### 12.2 现有 BO 能力盘点

| BO | 已有能力 | 缺口 |
|---|---|---|
| `sales_contract` | 四态（draft/active/closed/terminated）、编号、审批金额口径、org 范围、服务层不变量 C-R1~C-R6【确定】 | 无 Pending approval / Pending signature / Hold / Under amendment / Expired；无版本/修订；无合同类型专属属性；无条款快照 |
| `sales_contract_line` | 行类型、物料、数量、价格、税、`billing_method`（fixed_price / time_and_material / milestone）、服务起止日、已释放/余量【确定】 | 无 Bill Plan / Revenue Plan 引用；无计费控制（hard/soft limit）；无收入计划 |
| `sales_contract_schedule` | 期次区间、期次量/比例【确定】 | 无期次状态、无发票关联、无计费触发【确定】 |
| `purchase_contract` | 四态 + activate/approve/close/terminate/reopen、`amount_limit` / `min_release_amount` / `over_release_mode`、`previous_contract_id`、`source_negotiation_id`【确定】 | 无履约行；无承诺/Encumbrance；无条款快照；无版本/修订 |
| `purchase_contract_line` | 行类型、物料、数量、价格、税【确定】 | 无履约目标（PO/BPA/CPA）；无释放记录 |
| `purchase_contract_schedule` | 期次区间、期次量/比例、`milestone_type`（advance/milestone/final）、期次状态、发票关联与生成迁移【确定】 | 无收入侧对应物；无自动续约 |
| `rebate_contract` | 返利合同（独立类型）【确定】 | 与主合同体系的条款/版本能力未打通【基本确定】 |

### 12.3 差距清单（按能力块）

| # | 差距 | 影响 | 优先级 |
|---|---|---|---|
| G1 | 合同类型模板缺失（Class / Intent / Line Class / 签署 / 编号 / 布局） | 无法按业务类型差异化合同行为 | P0 |
| G2 | 状态机不完整（无审批中/待签/挂起/修订中/过期） | 审批与签署无法落在合同状态上 | P0 |
| G3 | 无版本/修订 | 生效合同无法合规变更与回退 | P0 |
| G4 | 无条款库/条款模板/条款快照 | 合同内容无法治理，无法审计 | P1 |
| G5 | 无 Contract Expert / 偏差 | 无法自动推荐条款与触发差异审批 | P2 |
| G6 | 采购合同无履约行与 PO/BPA/CPA 联动 | 合同签了但执行靠手工 | P1 |
| G7 | 销售合同无 Bill Plan / Revenue Plan | 合同无法驱动开票与收入 | P1 |
| G8 | 无 Billing Controls（hard/soft） | 超额开票无控制 | P1 |
| G9 | 无里程碑独立对象 | 里程碑计费只能靠期次近似 | P1 |
| G10 | 无续约机制 | 到期合同靠人工重建 | P2 |
| G11 | 无交付物独立对象 | 交付承诺散落附件 | P2 |
| G12 | 无电子签适配 | 签署靠线下 | P2 |

### 12.4 设计建议（关键取舍）

1. **不建三套合同表**：用 `contract_type` + `intent`（buy/sell）+ `line_class` 区分；采购/销售合同可共基表或保持两表但共用类型/条款/版本子模型【建议】。
2. **合同类型扩展现有 `type_definitions`**：增加合同专属属性（intent、allow_lines、requires_signature、layout_template、number_sequence），避免新建平行枚举【建议】。
3. **状态机按预定义集合收敛**：只允许在预定义状态之上配置用户状态，不允许新增状态码；迁移用显式 transition 表【建议】。
4. **版本轴独立**：合同头保存 `current_version_id`，版本表保存快照；修订期间合同仍可被引用，但执行单据只认「已生效版本」【建议】。
5. **条款快照落库**：合同审批时把条款内容快照到 `contract_terms`，条款库后续变更不影响已生效合同【建议】。
6. **履约与计费分流**：采购合同走 `contract_fulfillment` → PO/BPA/CPA；销售/项目合同走 `bill_plan` / `revenue_plan` → 发票/收入；两条线都从合同行派生【建议】。
7. **计费控制前置**：开票前校验 hard limit，soft limit 只告警；控制结果落审计【建议】。
8. **里程碑独立对象**：`contract_milestone` 与项目任务关联，完成审批触发计费事件【建议】。
9. **交付物独立对象**：`contract_deliverable` 可挂合同/采购单据/寻源，避免重复建模【建议】。
10. **REST 先读后写**：先提供合同查询/条款查询，再开放创建与动作，降低一致性风险【建议】。

---

## 13. 分期落地建议

### 第一期（P0）：合同内核可用

- 合同类型模板（Class / Intent / Line Class / 签署 / 编号 / 布局）【P0】。
- 状态机补齐：Pending approval / Pending signature / Sent for signature / Hold / Under amendment / Expired【P0】。
- 版本/修订：Amend / New Version / Revert / 无版本修订 + History【P0】。
- 合同条款快照（最小集：条款文本、章节、必选/受保护标记）【P0】。

### 第二期（P1）：履约与计费打通

- 采购侧：履约行 → PO / BPA / CPA；承诺/Encumbrance；金额上限与释放控制【P1】。
- 销售/项目侧：Bill Plan / Revenue Plan；Billing Controls（hard/soft）；里程碑对象与计费触发【P1】。
- 条款模板 + 基础偏差检测（缺失/非标准）【P1】。

### 第三期（P2）：治理与自动化

- Contract Expert（变量/问卷 → 推荐条款）【P2】。
- 政策偏差 + 偏差驱动审批规则【P2】。
- 自动续约（Automatic / Manual / Do not renew）【P2】。
- 电子签（DocuSign / OneSpan）与签署状态回写【P2】。
- 交付物独立对象与到期通知【P2】。

---

## 14. 待核实与边界

| # | 待核实项 | 说明 |
|---|---|---|
| T1 | 预定义状态是否允许「Closed → Active」重开 | Fusion 采购合同有 reopen；企业合同是否允许需核对【未找到官方来源（企业合同重开）】 |
| T2 | Hold 的精确迁移集合 | 是否允许 Hold → Under amendment 需核对【基本确定】 |
| T3 | Bill Plan / Revenue Plan 的复用粒度 | 官方明确「可跨行复用、每行一个」，跨合同复用是否允许需核对【基本确定】 |
| T4 | 里程碑与期次的关系 | Fusion 里程碑是否等价于期次，还是独立对象【基本确定：独立对象】 |
| T5 | 条款快照的不可变边界 | 审批后哪些字段仍可改（如变量值）需核对【未找到官方来源】 |
| T6 | 电子签供应商的字段映射 | DocuSign / OneSpan 回调字段与合同状态映射【未找到官方来源】 |
| T7 | REST 版本与字段可用性 | 不同季度版本资源/字段有差异，以目标环境为准【基本确定】 |
| T8 | 采购合同与寻源的衔接 | `source_negotiation_id` 已存在，但 Fusion 的寻源→合同字段映射需核对【基本确定】 |

**范围边界**：

- 本文只覆盖合同管理的「对象、状态、条款、审批、签署、履约、计费、续约、交付物、REST」，不展开合同定价算法（见返利/定价研究）、不展开 BI Publisher 模板语法、不展开 BPM 工作流引擎实现。
- 本文不评价 Oracle 产品优劣，只抽取可落地的对象与流程约束。

---

## 附录：来源

> 以下为本次研究实际查阅的 `docs.oracle.com` 页面（按主题分组）。

**能力总览与合同类型**

- https://docs.oracle.com/en/cloud/saas/sales/fascc/overview-of-contracts.html
- https://docs.oracle.com/en/cloud/saas/sales/oacts/contract-types.html
- https://docs.oracle.com/en/cloud/saas/sales/fasca/base-contracts.html
- https://docs.oracle.com/en/cloud/saas/sales/facup/how-authoring-a-customer-contract-works.html

**状态机 / 审批 / 签署**

- https://docs.oracle.com/en/cloud/saas/sales/facup/contract-actions-and-status-changes.html
- https://docs.oracle.com/en/cloud/saas/procurement/23a/fasca/how-contract-approval-works.html
- https://docs.oracle.com/en/cloud/saas/sales/facup/how-accepting-a-contract-works.html

**条款库 / 模板 / Contract Expert / 偏差**

- https://docs.oracle.com/en/cloud/saas/sales/fascc/contract-terms-library-clauses.html
- https://docs.oracle.com/en/cloud/saas/sales/fascc/how-contract-terms-templates-work.html
- https://docs.oracle.com/en/cloud/saas/sales/facup/how-contract-expert-works-during-authoring.html
- https://docs.oracle.com/en/cloud/saas/sales/facup/how-reviewing-contract-deviations-work.html

**采购合同 / 履约 / 承诺**

- https://docs.oracle.com/en/cloud/saas/sales/fasca/how-you-author-a-procurement-contract.html
- https://docs.oracle.com/en/cloud/saas/sales/fasca/how-contract-fulfillment-works.html
- https://docs.oracle.com/en/cloud/saas/sales/fasca/types-of-contract-fulfillment.html

**项目合同 / 计费 / 收入**

- https://docs.oracle.com/en/cloud/saas/project-management/25d/oapjb/how-bill-plan-and-revenue-plan-components-work-together.html
- https://docs.oracle.com/en/cloud/saas/project-management/25d/oapjb/project-billing-options-for-contract-types.html
- https://docs.oracle.com/en/cloud/saas/project-management/25d/oapjb/milestone-billing-and-revenue-recognition.html
- https://docs.oracle.com/en/cloud/saas/project-management/25d/oapjb/how-invoices-are-generated.html

**续约**

- https://docs.oracle.com/en/cloud/saas/sales/fascc/basic-automated-contract-renewal.html

**REST**

- http://docs.oracle.com/en/cloud/saas/sales/faaps/op-contracts-post.html
- http://docs.oracle.com/en/cloud/saas/procurement/26d/fapra/toc.htm